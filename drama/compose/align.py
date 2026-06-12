"""conform：逐镜规整（音画对齐 + 统一规格），8GB 内存安全的第一层。

主路径已在生成端解决（voice 前置定帧数），这里只处理残差和兜底：
- deficit ≤ 1.5s：tpad 定格尾帧延长（不用 minterpolate——慢且脸部扭曲）
- deficit > 1.5s：标 needs_regen 回 review（帧数算错或台词改长了，该重生成而非硬拉）
- 音轨 = clip 自带环境音 -12dB 底 + voice 对位 amix；无台词镜只留环境音
每镜一个独立 ffmpeg 小进程，峰值内存恒定。
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from ..state import Script, Series
from ..stages.clip import LEAD_S, probe_video

MAX_PAD_S = 1.5


def conform_shot(series: Series, script: Script, shot: dict, out_dir: Path, log=print) -> dict:
    """返回 {id, path, duration_s, needs_regen}"""
    sdir = script.shot_dir(shot)
    arts = shot.get("artifacts", {})
    clip_art = arts.get("synced") or arts.get("clip")
    if not clip_art:
        return {"id": shot["id"], "path": None, "needs_regen": True, "reason": "无 clip 产物"}

    src = sdir / clip_art["path"]
    clip_dur = clip_art.get("duration_s") or probe_video(src)["duration_s"]
    voice_art = arts.get("voice")
    voice_dur = voice_art["duration_s"] if voice_art else 0.0

    # 有台词的镜：台词时长决定节奏（片段已按台词生成），不被 duration_hint 强行拉长
    #   ——2.5s 旁白配 5s 画面会拖沓；只在片段比台词需要的还短时才补。
    # 无台词的镜：用 duration_hint 作目标。
    if voice_art:
        target = max(clip_dur, voice_dur + LEAD_S + 0.35)
    else:
        target = max(clip_dur, shot.get("duration_hint", 0) or 0)
    deficit = round(target - clip_dur, 2)
    if deficit > MAX_PAD_S:
        return {"id": shot["id"], "path": None, "needs_regen": True,
                "reason": f"片段 {clip_dur}s 比目标 {target}s 短 {deficit}s（>1.5s 上限）"}

    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"{shot['id']}.mp4"
    w, h = series.style["resolution"]
    fps = series.style.get("fps", 24)
    # 输出统一规格（合成基准分辨率；超分在 GPU 机做，这里只规整）
    vf = [f"scale={w}:{h}:force_original_aspect_ratio=decrease",
          f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2", f"fps={fps}"]
    if deficit > 0:
        vf.append(f"tpad=stop_mode=clone:stop_duration={deficit}")

    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(src)]
    if voice_art:
        cmd += ["-i", str(sdir / voice_art["path"])]
        # clip 自带环境音作底（-12dB），台词对位混入；clip 无音轨时只用台词
        if _has_audio(src):
            afilter = (f"[0:a]volume=-12dB[amb];"
                       f"[1:a]adelay={int(LEAD_S*1000)}|{int(LEAD_S*1000)}[v];"
                       f"[amb][v]amix=inputs=2:duration=longest:normalize=0[a]")
        else:
            afilter = f"[1:a]adelay={int(LEAD_S*1000)}|{int(LEAD_S*1000)},apad[a]"
        cmd += ["-filter_complex", f"[0:v]{','.join(vf)}[v0];{afilter}",
                "-map", "[v0]", "-map", "[a]"]
    else:
        if _has_audio(src):
            cmd += ["-vf", ",".join(vf), "-map", "0:v", "-map", "0:a"]
        else:
            cmd += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                    "-vf", ",".join(vf), "-map", "0:v", "-map", "2:a", "-shortest"]
    total = round(max(target, clip_dur), 2)
    cmd += ["-t", str(total), "-r", str(fps),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", str(dest)]
    subprocess.run(cmd, check=True)
    return {"id": shot["id"], "path": str(dest), "duration_s": total, "needs_regen": False}


def _has_audio(path: Path) -> bool:
    out = subprocess.run(
        ["ffprobe", "-v", "quiet", "-select_streams", "a", "-show_entries",
         "stream=codec_type", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True)
    return "audio" in out.stdout

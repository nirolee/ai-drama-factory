"""三层装配（8GB 内存核心做法）：
1. conform 逐镜规整（align.py，独立小进程）
2. segment：每 10 镜一段，段内 xfade 链；段边界强制硬切 → 段间可无损拼接
3. final：concat demuxer -c copy 拼段 → 最后一次重编码 pass 同时烧 ASS 字幕 + BGM ducking

绝不做 60 路输入的单条 filtergraph。
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from ..state import Script, Series
from .align import conform_shot
from .subtitles import build_ass

SEGMENT_SIZE = 10
XFADE_MAP = {
    "dissolve": "fade",
    "fadeblack": "fadeblack",
    "wipeleft": "wipeleft",
    "wiperight": "wiperight",
    "slideup": "slideup",
}
DEFAULT_XFADE_DUR = 0.5


def _transition(shot: dict, defaults: dict) -> tuple[str | None, float]:
    """返回 (xfade 名 / None=硬切, duration)"""
    t = shot.get("transition_out") or defaults.get("transition") or {"type": "cut"}
    name = XFADE_MAP.get(t.get("type", "cut"))
    return name, float(t.get("duration", DEFAULT_XFADE_DUR))


def _xfade_segment(items: list[dict], transitions: list, out: Path, fps: int) -> float:
    """段内 xfade 级联。items=conform 结果（含 duration_s）。返回段时长。"""
    if len(items) == 1:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", items[0]["path"],
                        "-c", "copy", str(out)], check=True)
        return items[0]["duration_s"]

    cmd = ["ffmpeg", "-y", "-v", "error"]
    for it in items:
        cmd += ["-i", it["path"]]
    # 时间基归一：concat 把流归一到 AVTB，但原始输入是编码器时间基，
    # 直接 concat→xfade 会因时间基不一致报错。先把每个输入统一到 AVTB。
    norm = []
    for i in range(len(items)):
        # settb 必须放最后：fps 滤镜会把时间基改成 1/fps，settb=AVTB 再统一回 1/1000000
        # （与 concat 输出的时间基一致），否则 concat→xfade 仍会时间基不匹配
        norm.append(f"[{i}:v]fps={fps},format=yuv420p,settb=AVTB[nv{i}]")
        norm.append(f"[{i}:a]aresample=44100,asettb=AVTB[na{i}]")
    vf, af = [], []
    vprev, aprev = "[nv0]", "[na0]"
    offset = 0.0
    for i in range(1, len(items)):
        name, dur = transitions[i - 1]
        vout, aout = f"[v{i}]", f"[a{i}]"
        if name:
            offset += items[i - 1]["duration_s"] - dur
            vf.append(f"{vprev}[nv{i}]xfade=transition={name}:duration={dur}:offset={offset:.3f}{vout}")
            af.append(f"{aprev}[na{i}]acrossfade=d={dur}{aout}")
        else:
            offset += items[i - 1]["duration_s"]
            vf.append(f"{vprev}[nv{i}]concat=n=2:v=1:a=0{vout}")
            af.append(f"{aprev}[na{i}]concat=n=2:v=0:a=1{aout}")
        vprev, aprev = vout, aout
    total = offset + items[-1]["duration_s"]
    cmd += ["-filter_complex", ";".join(norm + vf + af), "-map", vprev, "-map", aprev,
            "-r", str(fps), "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-c:a", "aac", "-b:a", "160k", str(out)]
    subprocess.run(cmd, check=True)
    return total


def compose_episode(series: Series, episode: int, log=print) -> dict:
    """返回 {video, needs_regen:[...], duration_s}"""
    script = Script.for_episode(series, episode)
    ep_dir = series.episode_dir(episode)
    comp = ep_dir / "compose"
    seg_dir = comp / "segments"
    conf_dir = comp / "conformed"
    comp.mkdir(parents=True, exist_ok=True)
    fps = series.style.get("fps", 24)
    defaults = script.data.get("defaults", {})

    # 1) conform
    conformed, needs_regen = [], []
    for shot in script.shots:
        r = conform_shot(series, script, shot, conf_dir, log=log)
        if r["needs_regen"]:
            needs_regen.append(r)
            log(f"  [{r['id']}] 跳过合成: {r['reason']}")
        else:
            conformed.append({**r, "shot": shot})
    if not conformed:
        raise SystemExit("没有可合成的镜头")
    if needs_regen:
        log(f"⚠ {len(needs_regen)} 镜需重生成，本次合成跳过它们")

    # 2) 时间轴 + 字幕（xfade 重叠扣除）
    timeline, t = [], 0.0
    for i, item in enumerate(conformed):
        timeline.append({"shot": item["shot"], "start_s": t})
        name, dur = _transition(item["shot"], defaults)
        t += item["duration_s"] - (dur if (name and i < len(conformed) - 1) else 0)
    ass = build_ass(series, timeline, comp / f"ep{episode:03d}.ass")

    # 3) 分段 xfade（段边界强制硬切）
    seg_dir.mkdir(exist_ok=True)
    seg_files = []
    for si in range(0, len(conformed), SEGMENT_SIZE):
        chunk = conformed[si:si + SEGMENT_SIZE]
        trans = []
        for j in range(len(chunk) - 1):
            trans.append(_transition(chunk[j]["shot"], defaults))
        seg = seg_dir / f"seg_{si // SEGMENT_SIZE:03d}.mp4"
        _xfade_segment(chunk, trans, seg, fps)
        seg_files.append(seg)
        log(f"  段 {si // SEGMENT_SIZE + 1}/{(len(conformed) + SEGMENT_SIZE - 1) // SEGMENT_SIZE} ✓")

    # 4) concat -c copy
    lst = comp / "segments.txt"
    lst.write_text("".join(f"file '{f.resolve()}'\n" for f in seg_files), encoding="utf-8")
    nobgm = comp / f"ep{episode:03d}_nobgm.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                    "-i", str(lst), "-c", "copy", str(nobgm)], check=True)

    # 5) 最终 pass：字幕烧录 + BGM ducking（一次重编码）
    final = comp / f"ep{episode:03d}_portrait.mp4"
    bgm = script.data.get("bgm")
    ass_arg = str(ass).replace("'", r"\'")
    if bgm and (series.workspace / bgm["file"]).exists():
        bgm_path = series.workspace / bgm["file"]
        gain = bgm.get("gain_db", -16)
        duck = ("[bg][0:a]sidechaincompress=threshold=0.05:ratio=8:attack=20:release=500[duck];"
                "[0:a][duck]amix=inputs=2:duration=first:normalize=0[a]"
                if bgm.get("ducking", True) else
                "[0:a][bg]amix=inputs=2:duration=first:normalize=0[a]")
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(nobgm),
             "-stream_loop", "-1", "-i", str(bgm_path),
             "-filter_complex",
             f"[1:a]volume={gain}dB[bg];{duck};[0:v]ass='{ass_arg}'[v]",
             "-map", "[v]", "-map", "[a]", "-shortest",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
             "-c:a", "aac", "-b:a", "192k", str(final)],
            check=True)
    else:
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(nobgm),
             "-vf", f"ass='{ass_arg}'",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
             "-c:a", "copy", str(final)],
            check=True)

    log(f"成片: {final}")
    return {"video": final, "needs_regen": needs_regen, "duration_s": round(t, 1)}

"""clip stage：keyframe 图 → LTX-2 视频片段。

口型镜（lipsync=true 且有台词）走 IA2V 模板（台词音频作为生成条件，口型同步）；
规避镜走普通 I2V。帧数由台词音频时长决定：frames = 8n+1 ≥ (voice_dur + 0.6s) * fps，
从源头消除"片段比台词短"。
"""

from __future__ import annotations

import json
import math
import subprocess

from ..comfy.templates import WorkflowTemplate
from ..state import fingerprint, now_iso
from .base import Stage

LEAD_S = 0.25   # 台词前留白
TAIL_S = 0.35   # 台词后留白
MIN_FRAMES = 81


def frames_8n1(seconds: float, fps: int) -> int:
    """LTX 系帧数约束 8n+1，向上取整，下限 81。"""
    need = max(MIN_FRAMES, math.ceil(seconds * fps))
    return ((need - 1 + 7) // 8) * 8 + 1


def probe_video(path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json",
         "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, check=True)
    info = json.loads(out.stdout)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    return {
        "duration_s": float(info["format"]["duration"]),
        "frames": int(v.get("nb_frames") or 0),
        "width": int(v["width"]),
        "height": int(v["height"]),
    }


class ClipStage(Stage):
    name = "clip"
    WORKFLOW_I2V = "ltx2_i2v"
    WORKFLOW_IA2V = "ltx2_ia2v"
    TIMEOUT = 900

    def _is_lipsync(self, shot: dict) -> bool:
        return bool(shot.get("lipsync")) and bool(shot.get("dialogue"))

    def _workflow_name(self, shot: dict) -> str:
        if shot.get("workflow") and shot["workflow"].startswith(("ltx", "wan")):
            return shot["workflow"]
        return self.WORKFLOW_IA2V if self._is_lipsync(shot) else self.WORKFLOW_I2V

    def _target_frames(self, shot: dict) -> int:
        fps = self.series.style.get("fps", 24)
        voice = shot.get("artifacts", {}).get("voice")
        if voice and voice.get("duration_s"):
            return frames_8n1(voice["duration_s"] + LEAD_S + TAIL_S, fps)
        return frames_8n1(shot.get("duration_hint", 5.0), fps)

    def fingerprint(self, shot: dict) -> str:
        tpl = WorkflowTemplate(self._workflow_name(shot))
        kf = shot.get("artifacts", {}).get("keyframe") or {}
        voice = shot.get("artifacts", {}).get("voice") or {}
        return fingerprint(
            shot["motion_prompt"],
            kf.get("fingerprint", ""),
            voice.get("fingerprint", "") if self._is_lipsync(shot) else "",
            self._target_frames(shot),
            self.series.style["resolution"],
            tpl.fingerprint_part(),
            shot.get("seed") or 0,
        )

    def run(self, shot: dict) -> dict:
        sdir = self.shot_dir(shot)
        tpl_name = self._workflow_name(shot)
        tpl = WorkflowTemplate(tpl_name)
        fps = self.series.style.get("fps", 24)
        frames = self._target_frames(shot)

        kf = shot["artifacts"]["keyframe"]
        image_ref = self.comfy.upload_input(sdir / kf["path"])
        w, h = self.series.style["resolution"]
        kwargs = dict(
            motion_prompt=shot["motion_prompt"],
            image=image_ref,
            width=w, height=h,
            frames=frames,
            fps=fps,
            seed=shot.get("seed") or 1,
        )
        if self._is_lipsync(shot):
            # audio2v 模式要求音频时长与 frames/fps 严格相等：
            # 前导静音 LEAD_S + 台词 + 尾部静音补齐（口型起点与合成时 adelay 对位）
            voice = shot["artifacts"]["voice"]
            padded = sdir / "voice_padded.wav"
            total = frames / fps
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(sdir / voice["path"]),
                 "-af", f"adelay={int(LEAD_S*1000)}|{int(LEAD_S*1000)},apad",
                 "-t", f"{total:.4f}", "-ar", "48000", str(padded)],
                check=True)
            kwargs["audio"] = self.comfy.upload_input(padded)

        def reseed(api_prompt, attempt):
            kwargs["seed"] = kwargs["seed"] + attempt
            return tpl.build(**kwargs)

        files = self.comfy.run(tpl.build(**kwargs), sdir,
                               timeout=self.TIMEOUT, on_retry=reseed, log=self.log)
        vid = next(f for f in files if f.suffix in (".mp4", ".webm"))
        dest = sdir / f"clip{vid.suffix}"
        vid.replace(dest)
        meta = probe_video(dest)
        return {
            "path": dest.name,
            "duration_s": round(meta["duration_s"], 2),
            "frames": meta["frames"] or frames,
            "seed": kwargs["seed"],
            "workflow": tpl.fingerprint_part(),
            "fingerprint": self.fingerprint(shot),
            "at": now_iso(),
        }

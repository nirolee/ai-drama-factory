"""lipsync stage：口型修补（降级链 L1）。

主路线是 clip stage 的 IA2V（生成时口型已同步），本 stage 默认 passthrough；
只有 shot 被标记 needs_lipsync_fix 时才走 LatentSync 修补 workflow
（workflows/latentsync_fix.{json,patch.yaml} 就位后可用）。
passthrough 保证管线在没有对口型能力时也完整出片（降级链 L3 漫剧形态）。
"""

from __future__ import annotations

from ..comfy.templates import WorkflowTemplate
from ..state import fingerprint, now_iso
from .base import Stage


class LipsyncStage(Stage):
    name = "lipsync"
    WORKFLOW = "latentsync_fix"
    TIMEOUT = 600

    def applies(self, shot: dict) -> bool:
        return bool(shot.get("needs_lipsync_fix"))

    def fingerprint(self, shot: dict) -> str:
        clip = shot.get("artifacts", {}).get("clip") or {}
        voice = shot.get("artifacts", {}).get("voice") or {}
        return fingerprint(clip.get("fingerprint", ""), voice.get("fingerprint", ""))

    def run(self, shot: dict) -> dict:
        sdir = self.shot_dir(shot)
        tpl = WorkflowTemplate(self.WORKFLOW)
        video_ref = self.comfy.upload_input(sdir / shot["artifacts"]["clip"]["path"])
        audio_ref = self.comfy.upload_input(sdir / shot["artifacts"]["voice"]["path"])
        files = self.comfy.run(tpl.build(video=video_ref, audio=audio_ref),
                               sdir, timeout=self.TIMEOUT, log=self.log)
        vid = next(f for f in files if f.suffix in (".mp4", ".webm"))
        dest = sdir / f"synced{vid.suffix}"
        vid.replace(dest)
        return {
            "path": dest.name,
            "workflow": tpl.fingerprint_part(),
            "fingerprint": self.fingerprint(shot),
            "at": now_iso(),
        }

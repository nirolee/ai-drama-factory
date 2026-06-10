"""voice stage：台词 → 角色音色音频。在 clip 之前跑——音频时长决定 LTX-2 帧数。

provider 按 series.json characters[].voice.provider 路由：
- edge-tts：Linux 本地直接跑（免费、秒级），P1 起步/旁白兜底
- indextts2：走 GPU 机 ComfyUI（音色克隆 + 情绪控制），P3 接入，
  workflows/indextts2_voice.{json,patch.yaml} 就位后自动可用
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

from ..comfy.templates import WorkflowTemplate
from ..state import fingerprint, now_iso
from .base import Stage

# edge-tts 中文音色速查（性别/气质），写角色卡时参考
EDGE_VOICES = {
    "young_female": "zh-CN-XiaoxiaoNeural",
    "young_male": "zh-CN-YunxiNeural",
    "mature_male": "zh-CN-YunjianNeural",
    "boy": "zh-CN-YunyangNeural",
    "gentle_female": "zh-CN-XiaoyiNeural",
}


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", str(path)],
        capture_output=True, text=True, check=True)
    return float(json.loads(out.stdout)["format"]["duration"])


class VoiceStage(Stage):
    name = "voice"

    def applies(self, shot: dict) -> bool:
        return bool(shot.get("dialogue"))

    def _voice_cfg(self, shot: dict) -> dict:
        speaker = shot["dialogue"]["speaker"]
        ch = self.series.character(speaker)
        return ch.get("voice") or {"provider": "edge-tts", "voice_id": EDGE_VOICES["young_female"]}

    def fingerprint(self, shot: dict) -> str:
        return fingerprint(shot["dialogue"], self._voice_cfg(shot))

    def run(self, shot: dict) -> dict:
        cfg = self._voice_cfg(shot)
        out = self.shot_dir(shot) / "voice.mp3"
        if cfg["provider"] == "edge-tts":
            self._run_edge(shot, cfg, out)
        elif cfg["provider"] == "indextts2":
            self._run_indextts(shot, cfg, out)
        else:
            raise ValueError(f"未知 voice provider: {cfg['provider']}")
        dur = probe_duration(out)
        return {
            "path": out.name,
            "duration_s": round(dur, 2),
            "fingerprint": self.fingerprint(shot),
            "at": now_iso(),
        }

    def _run_edge(self, shot: dict, cfg: dict, out: Path) -> None:
        import edge_tts

        async def _gen():
            kwargs = {}
            if cfg.get("rate"):
                kwargs["rate"] = cfg["rate"]
            if cfg.get("pitch"):
                kwargs["pitch"] = cfg["pitch"]
            tts = edge_tts.Communicate(shot["dialogue"]["text"],
                                       cfg.get("voice_id", EDGE_VOICES["young_female"]),
                                       **kwargs)
            await tts.save(str(out))

        asyncio.run(_gen())
        # 响度归一化到 -16 dBFS（旁白标准，沿用旧项目 generate_audio.py 的做法）
        norm = out.with_suffix(".norm.mp3")
        subprocess.run(
            ["ffmpeg", "-y", "-v", "quiet", "-i", str(out),
             "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", str(norm)],
            check=True)
        norm.replace(out)

    def _run_indextts(self, shot: dict, cfg: dict, out: Path) -> None:
        if self.comfy is None:
            raise RuntimeError("indextts2 需要 ComfyUI（GPU 机），但未配置 comfy client")
        tpl = WorkflowTemplate("indextts2_voice")
        ref = cfg.get("ref_audio")
        ref_name = self.comfy.upload_input(self.series.workspace / ref) if ref else None
        prompt = tpl.build(
            text=shot["dialogue"]["text"],
            ref_audio=ref_name,
            emotion=shot["dialogue"].get("emotion", cfg.get("emotion_default", "neutral")),
        )
        files = self.comfy.run(prompt, out.parent, timeout=300, log=self.log)
        audio = next((f for f in files if f.suffix in (".wav", ".mp3", ".flac")), None)
        if audio is None:
            raise RuntimeError("indextts2 workflow 没有输出音频")
        if audio != out:
            audio.replace(out.with_suffix(audio.suffix))

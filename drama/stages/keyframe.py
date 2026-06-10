"""keyframe stage：FLUX 生成每镜首帧图（挂角色 LoRA + 场景参考）。"""

from __future__ import annotations

import random

from ..comfy.templates import WorkflowTemplate
from ..state import fingerprint, now_iso
from .base import Stage


class KeyframeStage(Stage):
    name = "keyframe"
    WORKFLOW = "flux_keyframe_lora"
    TIMEOUT = 240

    def _expanded_prompt(self, shot: dict) -> str:
        text = self.series.expand_prompt(shot, self.script.episode)
        # review_note 拼进修正提示（reject --note 的去处）
        if shot.get("review_note"):
            text += f" ({shot['review_note']})"
        return text

    def _lora(self, shot: dict) -> dict | None:
        """单角色镜挂该角色 LoRA；多角色同框只挂第一个（主角），其余靠 anchor prompt。"""
        for cid in shot.get("characters", []):
            ch = self.series.character(cid)
            if ch and ch.get("lora"):
                return ch["lora"]
        return None

    def _seed(self, shot: dict) -> int:
        if shot.get("seed") is None:
            shot["seed"] = random.randint(1, 2**31)
            self.script.save()
        return shot["seed"]

    def fingerprint(self, shot: dict) -> str:
        tpl = WorkflowTemplate(shot.get("workflow") or self.WORKFLOW)
        lora = self._lora(shot)
        return fingerprint(
            self._expanded_prompt(shot),
            self.series.style.get("negative_prompt", ""),
            self.series.style["resolution"],
            f"{lora['name']}@v{lora['version']}" if lora else "no-lora",
            tpl.fingerprint_part(),
            self._seed(shot),
        )

    def run(self, shot: dict) -> dict:
        tpl = WorkflowTemplate(shot.get("workflow") or self.WORKFLOW)
        w, h = self.series.style["resolution"]
        lora = self._lora(shot)
        kwargs = dict(
            prompt=self._expanded_prompt(shot),
            negative=self.series.style.get("negative_prompt"),
            width=w, height=h,
            seed=self._seed(shot),
        )
        if lora:
            kwargs.update(lora_name=lora["name"], lora_strength=lora.get("weight", 0.85))

        def reseed(api_prompt, attempt):
            shot["seed"] = shot["seed"] + 1
            self.script.save()
            return tpl.build(**{**kwargs, "seed": shot["seed"]})

        out_dir = self.shot_dir(shot)
        files = self.comfy.run(tpl.build(**kwargs), out_dir,
                               timeout=self.TIMEOUT, on_retry=reseed, log=self.log)
        img = next(f for f in files if f.suffix in (".png", ".jpg", ".webp"))
        dest = out_dir / f"keyframe{img.suffix}"
        img.replace(dest)
        return {
            "path": dest.name,
            "seed": shot["seed"],
            "workflow": tpl.fingerprint_part(),
            "fingerprint": self.fingerprint(shot),
            "at": now_iso(),
        }

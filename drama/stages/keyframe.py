"""keyframe stage：FLUX 生成每镜首帧图。

一致性三档（自动选择，优先级从高到低）：
1. 角色 LoRA（P3，最强）→ flux_keyframe_lora
2. 角色官方脸（CCDB 参考图模式）→ flux_keyframe_ref，ReferenceLatent 锁脸
3. 纯 prompt 锚点（无资产兜底）→ flux_portfolio

角色镜用主角官方脸当参考（背景靠 prompt 锚点 + 色调纪律）；
无角色的空镜用场景板当参考。参考图内容变了（重挑脸）→ 指纹变 → 自动重生成。
"""

from __future__ import annotations

import hashlib
import random
from pathlib import Path

from ..comfy.templates import WorkflowTemplate
from ..state import fingerprint, now_iso
from .base import Stage


def _file_tag(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes()[:65536])
    return f"{path.name}:{h.hexdigest()[:12]}"


class KeyframeStage(Stage):
    name = "keyframe"
    WORKFLOW_LORA = "flux_keyframe_lora"
    WORKFLOW_REF = "flux_keyframe_ref"
    WORKFLOW_PLAIN = "flux_portfolio"
    TIMEOUT = 600

    def _expanded_prompt(self, shot: dict) -> str:
        text = self.series.expand_prompt(shot, self.script.episode)
        if shot.get("review_note"):
            text += f" ({shot['review_note']})"
        return text

    def _lora(self, shot: dict) -> dict | None:
        for cid in shot.get("characters", []):
            ch = self.series.character(cid)
            if ch and ch.get("lora"):
                return ch["lora"]
        return None

    def _ref(self, shot: dict) -> tuple[str, Path] | None:
        """返回 (来源标签, 参考图绝对路径)。角色脸优先于场景板。"""
        for cid in shot.get("characters", []):
            ch = self.series.character(cid)
            if ch and not ch.get("lora"):
                canon = (ch.get("refs") or {}).get("canonical_image")
                if canon and (p := self.series.workspace / canon).exists():
                    return (f"face:{cid}", p)
        loc = shot.get("location")
        if loc:
            l = self.series.location(loc)
            if l and l.get("ref_images"):
                p = self.series.workspace / l["ref_images"][0]
                if p.exists():
                    return (f"scene:{loc}", p)
        return None

    def _plan(self, shot: dict) -> tuple[str, dict, Path | None]:
        """决定本镜用哪个模板。返回 (workflow_name, extra_kwargs, ref_path|None)。"""
        if shot.get("workflow"):
            return shot["workflow"], {}, None
        lora = self._lora(shot)
        if lora:
            return self.WORKFLOW_LORA, {"lora_name": lora["name"],
                                        "lora_strength": lora.get("weight", 0.85)}, None
        ref = self._ref(shot)
        if ref:
            return self.WORKFLOW_REF, {}, ref[1]
        return self.WORKFLOW_PLAIN, {}, None

    def _seed(self, shot: dict) -> int:
        if shot.get("seed") is None:
            shot["seed"] = random.randint(1, 2**31)
            self.script.save()
        return shot["seed"]

    def fingerprint(self, shot: dict) -> str:
        wf, extra, ref = self._plan(shot)
        tpl = WorkflowTemplate(wf)
        ref_tag = _file_tag(ref) if ref else "no-ref"
        lora = self._lora(shot)
        return fingerprint(
            self._expanded_prompt(shot),
            self.series.style.get("negative_prompt", ""),
            self.series.style["resolution"],
            f"{lora['name']}@v{lora['version']}" if lora else "no-lora",
            ref_tag,
            tpl.fingerprint_part(),
            self._seed(shot),
        )

    def run(self, shot: dict) -> dict:
        wf, extra, ref = self._plan(shot)
        tpl = WorkflowTemplate(wf)
        w, h = self.series.style["resolution"]
        kwargs = dict(
            prompt=self._expanded_prompt(shot),
            width=w, height=h,
            seed=self._seed(shot),
            **extra,
        )
        # negative 仅 lora 模板有；ref/plain 模板没有该参数
        if "negative" in tpl.params:
            kwargs["negative"] = self.series.style.get("negative_prompt")
        if ref is not None:
            kwargs["ref_image"] = self.comfy.upload_input(ref)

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
            "ref": ref.name if ref else None,
            "fingerprint": self.fingerprint(shot),
            "at": now_iso(),
        }

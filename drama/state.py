"""script.json / series.json 读写、状态机、指纹去重、原子写。

所有进度状态都持久化在 script.json 里，这是断点续跑的唯一机制：
每个 stage 完成后回填 artifacts.<stage> 并原子写回（临时文件 + rename）。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

import jsonschema

SCHEMA_DIR = Path(__file__).parent / "schema"

# stage 顺序：voice 在 clip 之前 —— 台词音频时长决定 LTX-2 帧数，
# 且 IA2V 口型路线要求音频作为生成条件输入
STAGE_ORDER = ["keyframe", "voice", "clip", "lipsync"]

# stage 完成后 shot.status 的值（lipsync 完成 = synced）
STAGE_DONE_STATUS = {
    "keyframe": "keyframe",
    "voice": "voiced",
    "clip": "clip",
    "lipsync": "synced",
}

# stage → artifacts 字段名
STAGE_ARTIFACT = {
    "keyframe": "keyframe",
    "voice": "voice",
    "clip": "clip",
    "lipsync": "synced",
}


def _load_schema(name: str) -> dict:
    return json.loads((SCHEMA_DIR / f"{name}.schema.json").read_text(encoding="utf-8"))


def atomic_write_json(path: Path, data: dict) -> None:
    """临时文件 + rename，避免写一半被打断损坏唯一的 checkpoint 文件。"""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def fingerprint(*parts) -> str:
    """stage 输入指纹。任何参与生成的输入变了 → 指纹变 → 重生成。"""
    h = hashlib.sha256()
    for p in parts:
        if isinstance(p, (dict, list)):
            p = json.dumps(p, sort_keys=True, ensure_ascii=False)
        h.update(str(p).encode("utf-8"))
        h.update(b"\x00")
    return "sha256:" + h.hexdigest()[:24]


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Series:
    """series.json 包装：故事圣经，跨集一致性唯一真源。"""

    def __init__(self, workspace: Path):
        self.workspace = Path(workspace)
        self.path = self.workspace / "series.json"
        self.data = json.loads(self.path.read_text(encoding="utf-8"))

    def validate(self) -> list[str]:
        errors = []
        validator = jsonschema.Draft202012Validator(_load_schema("series"))
        for e in validator.iter_errors(self.data):
            errors.append(f"series.json {'/'.join(map(str, e.path))}: {e.message}")
        return errors

    def save(self) -> None:
        atomic_write_json(self.path, self.data)

    # ---- 查询 ----
    def character(self, cid: str) -> dict | None:
        return next((c for c in self.data.get("characters", []) if c["id"] == cid), None)

    def location(self, lid: str) -> dict | None:
        return next((l for l in self.data.get("locations", []) if l["id"] == lid), None)

    def costume_fragment(self, cid: str, episode: int) -> str | None:
        for c in self.data.get("continuity", {}).get("costumes", []):
            if c["character"] == cid and episode in c["episodes"]:
                return c["prompt_fragment"]
        return None

    @property
    def style(self) -> dict:
        return self.data["style_guide"]

    def episode_dir(self, episode: int) -> Path:
        return self.workspace / "episodes" / f"ep{episode:03d}"

    # ---- prompt 占位符展开 ----
    def expand_prompt(self, shot: dict, episode: int) -> str:
        """展开 {location:x} {costume:x} {prop:x} {style} 占位符。

        Claude 写脚本时不复制长 prompt，连续性由 series.json 数据保证。
        """
        text = shot["keyframe_prompt"]
        for ch in self.data.get("characters", []):
            text = text.replace("{character:%s}" % ch["id"], ch["appearance_anchor"])
        for loc in self.data.get("locations", []):
            text = text.replace("{location:%s}" % loc["id"], loc["anchor_prompt"])
        for ch in self.data.get("characters", []):
            frag = self.costume_fragment(ch["id"], episode)
            text = text.replace("{costume:%s}" % ch["id"], frag or "")
        for prop in self.data.get("continuity", {}).get("props", []):
            text = text.replace("{prop:%s}" % prop["id"], prop.get("prompt_fragment", ""))
        text = text.replace("{style}", self.style["visual_anchor"])
        # 清理重复逗号/空格
        return " ".join(text.replace(" ,", ",").split())


class Script:
    """script.json 包装：每集分镜 + 状态机，编排器唯一 checkpoint。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.data = json.loads(self.path.read_text(encoding="utf-8"))

    @classmethod
    def for_episode(cls, series: Series, episode: int) -> "Script":
        return cls(series.episode_dir(episode) / "script.json")

    @property
    def episode(self) -> int:
        return self.data["episode"]

    @property
    def shots(self) -> list[dict]:
        return self.data["shots"]

    def shot(self, shot_id: str) -> dict | None:
        return next((s for s in self.shots if s["id"] == shot_id), None)

    def save(self) -> None:
        atomic_write_json(self.path, self.data)

    def shot_dir(self, shot: dict) -> Path:
        return self.path.parent / "shots" / shot["id"]

    # ---- 校验 ----
    def validate(self, series: Series | None = None) -> list[str]:
        errors = []
        validator = jsonschema.Draft202012Validator(_load_schema("script"))
        for e in validator.iter_errors(self.data):
            loc = "/".join(map(str, e.path)) or "(root)"
            errors.append(f"schema {loc}: {e.message}")

        seen_ids = set()
        for i, s in enumerate(self.shots):
            tag = s.get("id", f"shots[{i}]")
            if s.get("id") in seen_ids:
                errors.append(f"{tag}: shot id 重复")
            seen_ids.add(s.get("id"))
            if series:
                loc = s.get("location")
                if loc and not series.location(loc):
                    errors.append(f"{tag}: location '{loc}' 未在 series.json 注册")
                for cid in s.get("characters", []):
                    if not series.character(cid):
                        errors.append(f"{tag}: character '{cid}' 未在 series.json 注册")
                d = s.get("dialogue")
                if d:
                    if not series.character(d["speaker"]):
                        errors.append(f"{tag}: speaker '{d['speaker']}' 未在 series.json 注册")
                    if len(d["text"]) > 20:
                        errors.append(f"{tag}: 台词 {len(d['text'])} 字超过 20 字，5 秒说不完（警告）")
                if s.get("lipsync") and not d:
                    errors.append(f"{tag}: lipsync=true 但没有 dialogue")
        return errors

    # ---- 状态机 ----
    def stage_done(self, shot: dict, stage: str) -> bool:
        art = shot.get("artifacts", {}).get(STAGE_ARTIFACT[stage])
        if not art:
            return False
        p = self.shot_dir(shot) / Path(art["path"]).name
        return p.exists()

    def set_artifact(self, shot: dict, stage: str, artifact: dict) -> None:
        shot.setdefault("artifacts", {})[STAGE_ARTIFACT[stage]] = artifact
        shot["status"] = STAGE_DONE_STATUS[stage]
        shot["error"] = None
        self.save()

    def mark_failed(self, shot: dict, stage: str, error: str) -> None:
        shot["status"] = "failed"
        shot["error"] = f"{stage}: {error}"
        shot["retries"] = shot.get("retries", 0) + 1
        self.save()

    def reject(self, shot: dict, stage: str, note: str | None = None) -> None:
        """打回到指定 stage：该 stage 及下游 artifacts 作废，旧产物移入 _rejected/ 留底。"""
        idx = STAGE_ORDER.index(stage)
        sdir = self.shot_dir(shot)
        rejected = sdir / "_rejected"
        rejected.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%m%d%H%M%S")
        for st in STAGE_ORDER[idx:]:
            art = shot.get("artifacts", {}).get(STAGE_ARTIFACT[st])
            if art:
                src = sdir / Path(art["path"]).name
                if src.exists():
                    shutil.move(str(src), str(rejected / f"{stamp}_{src.name}"))
                shot["artifacts"][STAGE_ARTIFACT[st]] = None
        # 回退 status 到被打回 stage 的前一完成态
        shot["status"] = "pending" if idx == 0 else STAGE_DONE_STATUS[STAGE_ORDER[idx - 1]]
        if note:
            shot["review_note"] = note
        shot["error"] = None
        self.save()

    def reset_failed(self) -> int:
        """failed 镜重置回上一个完成 stage，供 --retry-failed 重跑。"""
        n = 0
        for s in self.shots:
            if s.get("status") == "failed":
                done = [st for st in STAGE_ORDER if self.stage_done(s, st)]
                s["status"] = STAGE_DONE_STATUS[done[-1]] if done else "pending"
                s["error"] = None
                n += 1
        if n:
            self.save()
        return n

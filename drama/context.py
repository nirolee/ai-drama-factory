"""剧情连续性：写第 N 集的上下文包拼装 + 集摘要结构化回写。

原则：Claude 不直接啃 series.json——平台拼好 context.md 给它读；
Claude 写完集摘要（frontmatter 结构化声明）——平台校验后合并回 bible。
关键事实（伏笔/道具/角色状态）全走结构化字段，散文摘要只供读语感。
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from .state import Series

RECENT_FULL = 3  # 近 N 集给完整摘要，更早的每集一行

WRITING_RULES = """## 写作要求（硬约束）
- 输出为 episodes/ep{ep:03d}/script.json，schema 见 drama/schema/script.schema.json
- 镜头数预算 55-70（5 分钟集）；每镜 duration_hint 4-6 秒
- 单镜台词 ≤ 20 字（5 秒说不完更长的）；长对话拆多镜
- 真口型镜头（lipsync: true）占比 < 30%：仅近景/正脸或≤30°侧脸/单人/关键情感台词
- 其余对话用正反打（说话人画外+听者反应镜头 lipsync:false）、背影、过肩、空镜+V.O.
- 多角色同框尽量避免（双 LoRA 互污染），优先一镜一人正反打
- keyframe_prompt 用占位符引用资产：{{location:<id>}} {{costume:<角色id>}} {{prop:<id>}} {{style}}，不要手写长描述
- motion_prompt 描述镜头运动+人物动作（英文）；说话镜要含 "speaking, lips moving"
- transition_out.type 枚举: cut / dissolve / fadeblack / wipeleft / wiperight / slideup
- 可用角色 id: {char_ids}
- 可用地点 id: {loc_ids}
"""

SUMMARY_TEMPLATE = """---
episode: {ep}
foreshadowing_planted: []   # [{{id: fs-XXX, shot: EXX-SXXX, desc: "...", payoff_planned_episode: N}}]
foreshadowing_paid: []      # [fs-001]
props_changed: []           # [{{id: prop-X, holder: <角色id>, note: "..."}}]
character_state: {{}}        # {{<角色id>: "一句话当前状态"}}
costume_changes: []
---
## 剧情摘要（叙事体，关键事实须引用 shot id 佐证）

（Claude 在此写 300-500 字摘要）
"""


def build_context(series: Series, episode: int) -> Path:
    s = series.data
    parts = [f"# 《{s['title']}》第 {episode} 集 写作上下文包", ""]

    # 1) 总纲
    parts += [f"**Logline**: {s.get('logline', '')}", ""]
    wv = series.workspace / s.get("worldview_doc", "bible/worldview.md")
    if wv.exists():
        parts += ["## 世界观", wv.read_text(encoding="utf-8"), ""]
    parts += ["## 视觉风格", f"- 锚点: {s['style_guide']['visual_anchor']}",
              f"- 画幅: {s['style_guide']['aspect_ratio']}", ""]

    # 2) 角色表
    parts.append("## 角色（当前状态）")
    for ch in s.get("characters", []):
        costume = series.costume_fragment(ch["id"], episode)
        parts.append(f"- **{ch['name']}** (`{ch['id']}`)"
                     + (f"，本集服装: {costume}" if costume else "")
                     + (f"\n  - 当前状态: {ch.get('current_state', '（无）')}"))
    parts.append("")

    # 3) 前情（金字塔：近 3 集全文 + 远集一行）
    summaries = s.get("episode_summaries", {})
    if summaries:
        parts.append("## 前情")
        done = sorted(int(k) for k in summaries)
        for ep_n in done:
            if ep_n >= episode:
                continue
            path = series.workspace / summaries[str(ep_n)]
            if episode - ep_n <= RECENT_FULL and path.exists():
                body = re.sub(r"^---.*?---\s*", "", path.read_text(encoding="utf-8"),
                              flags=re.DOTALL)
                parts += [f"### 第 {ep_n} 集（完整摘要）", body.strip(), ""]
            else:
                outline = next((o for o in s.get("outline", []) if o["episode"] == ep_n), {})
                parts.append(f"- 第 {ep_n} 集: {outline.get('planned_summary', '(无摘要)')}")
        parts.append("")

    # 4) 连续性台账
    cont = s.get("continuity", {})
    open_fs = [f for f in cont.get("foreshadowing", []) if f.get("status") == "open"]
    if open_fs:
        parts.append("## 未回收伏笔")
        for f in open_fs:
            due = f.get("payoff_planned_episode")
            flag = " 🔴**本集应回收**" if due and due <= episode else ""
            parts.append(f"- `{f['id']}` {f['desc']}（埋于 {f.get('planted', '?')}，"
                         f"计划第 {due} 集回收）{flag}")
        parts.append("")
    props = cont.get("props", [])
    if props:
        parts.append("## 在场道具")
        for p in props:
            parts.append(f"- `{p['id']}` {p['name']}，持有者: {p.get('holder', '?')}"
                         + (f"，prompt 片段可用 {{prop:{p['id']}}}" if p.get("prompt_fragment") else ""))
        parts.append("")

    # 5) 本集任务 + 写作要求
    outline = next((o for o in s.get("outline", []) if o["episode"] == episode), None)
    if outline:
        parts += ["## 本集大纲", f"**{outline['title']}**: {outline.get('planned_summary', '')}", ""]
    parts.append(WRITING_RULES.format(
        ep=episode,
        char_ids=", ".join(c["id"] for c in s.get("characters", [])),
        loc_ids=", ".join(l["id"] for l in s.get("locations", []))))

    ep_dir = series.episode_dir(episode)
    ep_dir.mkdir(parents=True, exist_ok=True)
    out = ep_dir / "context.md"
    out.write_text("\n".join(parts), encoding="utf-8")
    return out


def summary_template(series: Series, episode: int) -> Path:
    out = series.workspace / "bible" / "summaries" / f"ep{episode:03d}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    if not out.exists():
        out.write_text(SUMMARY_TEMPLATE.format(ep=episode), encoding="utf-8")
    return out


def merge_summary(series: Series, episode: int) -> list[str]:
    """解析集摘要 frontmatter → 校验 → 合并进 series.json。返回错误列表（空=成功）。"""
    path = series.workspace / "bible" / "summaries" / f"ep{episode:03d}.md"
    if not path.exists():
        return [f"摘要文件不存在: {path}"]
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\s*(.*?)\s*---", text, flags=re.DOTALL)
    if not m:
        return ["摘要缺少 frontmatter"]
    try:
        fm = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as e:
        return [f"frontmatter YAML 解析失败: {e}"]

    s = series.data
    cont = s.setdefault("continuity", {})
    errors = []

    char_ids = {c["id"] for c in s.get("characters", [])}
    for cid, state in (fm.get("character_state") or {}).items():
        if cid not in char_ids:
            errors.append(f"character_state: 角色 '{cid}' 未注册")

    fs_index = {f["id"]: f for f in cont.get("foreshadowing", [])}
    for fid in fm.get("foreshadowing_paid") or []:
        if fid not in fs_index:
            errors.append(f"foreshadowing_paid: '{fid}' 不存在")
    prop_index = {p["id"]: p for p in cont.get("props", [])}
    for pc in fm.get("props_changed") or []:
        if pc["id"] not in prop_index:
            errors.append(f"props_changed: '{pc['id']}' 不存在")
        if pc.get("holder") and pc["holder"] not in char_ids:
            errors.append(f"props_changed: holder '{pc['holder']}' 未注册")
    if errors:
        return errors

    # ---- 合并 ----
    for f in fm.get("foreshadowing_planted") or []:
        fs_index.setdefault(f["id"], {})
        fs_index[f["id"]].update({**f, "status": "open"})
    cont["foreshadowing"] = list(fs_index.values())
    for fid in fm.get("foreshadowing_paid") or []:
        fs_index[fid]["status"] = "paid"
    for pc in fm.get("props_changed") or []:
        prop_index[pc["id"]].update({k: v for k, v in pc.items() if k != "note"})
    for cid, state in (fm.get("character_state") or {}).items():
        next(c for c in s["characters"] if c["id"] == cid)["current_state"] = state
    for o in s.get("outline", []):
        if o["episode"] == episode and o.get("status") not in ("published",):
            o["status"] = "done"
    s.setdefault("episode_summaries", {})[str(episode)] = \
        str(path.relative_to(series.workspace))
    series.save()
    return []

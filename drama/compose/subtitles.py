"""ASS 字幕生成：每角色一个 Style，时间轴按合成时间线（xfade 重叠已扣除）。"""

from __future__ import annotations

from pathlib import Path

from ..state import Series
from ..stages.clip import LEAD_S

HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{styles}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

# 主角金边、配角灰边、旁白斜体
STYLE_MAIN = "Style: {name},{font},{size},&H00FFFFFF,&H000000FF,&H00125ED4,&H80000000,-1,0,0,0,100,100,0,0,1,2.2,1,2,40,40,{mv},1"
STYLE_SUPPORT = "Style: {name},{font},{size},&H00FFFFFF,&H000000FF,&H00444444,&H80000000,-1,0,0,0,100,100,0,0,1,2.2,1,2,40,40,{mv},1"
STYLE_NARRATOR = "Style: {name},{font},{size},&H00DDDDDD,&H000000FF,&H00222222,&H80000000,0,-1,0,0,100,100,0,0,1,2,1,2,40,40,{mv},1"


def _ts(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int(seconds % 3600 // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def build_ass(series: Series, timeline: list[dict], out_path: Path) -> Path:
    """timeline: [{shot, start_s}]，由 assemble 计算（含 xfade 重叠扣除）。"""
    w, h = series.style["resolution"]
    # 字幕按成片分辨率的 4x 设计基准（超分后烧录也成立，这里用相对尺寸）
    font = Path(series.style.get("subtitle_font", "")).stem or "Noto Sans CJK SC"
    size = max(28, int(h * 0.045))
    mv = int(h * 0.08)

    styles, seen = [], set()
    for ch in series.data.get("characters", []):
        tpl = STYLE_MAIN if ch.get("role") == "protagonist" else STYLE_SUPPORT
        styles.append(tpl.format(name=ch["id"], font=font, size=size, mv=mv))
        seen.add(ch["id"])
    styles.append(STYLE_NARRATOR.format(name="narrator", font=font, size=size, mv=mv))

    lines = []
    for item in timeline:
        shot = item["shot"]
        d = shot.get("dialogue")
        if not d or not shot.get("subtitle", True):
            continue
        voice = shot.get("artifacts", {}).get("voice") or {}
        start = item["start_s"] + LEAD_S
        end = start + voice.get("duration_s", min(4.0, len(d["text"]) * 0.3))
        style = d["speaker"] if d["speaker"] in seen else "narrator"
        text = d["text"].replace("\n", "\\N")
        lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},{style},{d['speaker']},0,0,0,,{text}")

    out_path.write_text(
        HEADER.format(w=w, h=h, styles="\n".join(styles)) + "\n".join(lines) + "\n",
        encoding="utf-8")
    return out_path

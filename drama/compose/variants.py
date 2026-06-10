"""横屏版派生：竖屏成片 → 16:9 模糊背景 pillarbox（B站/YouTube），不重跑生成。"""

from __future__ import annotations

import subprocess
from pathlib import Path


def derive_landscape(portrait: Path, out: Path | None = None,
                     width: int = 1920, height: int = 1080) -> Path:
    out = out or portrait.with_name(portrait.name.replace("_portrait", "_landscape"))
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(portrait),
         "-filter_complex",
         f"[0:v]split[a][b];"
         f"[a]scale={width}:{height}:force_original_aspect_ratio=increase,"
         f"crop={width}:{height},boxblur=24:8[bg];"
         f"[b]scale=-2:{height}[fg];"
         f"[bg][fg]overlay=(W-w)/2:0[v]",
         "-map", "[v]", "-map", "0:a",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
         "-c:a", "copy", str(out)],
        check=True)
    return out

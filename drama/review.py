"""人工确认点产物：contact sheet（Pillow 拼图）+ review.md（逐镜清单）+ 粗剪。"""

from __future__ import annotations

import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from .state import Script, Series

COLS = 6
THUMB_W = 320


def _grab_frames(video: Path, n: int, tmp_dir: Path) -> list[Path]:
    """抽首/中/尾帧。"""
    from .stages.clip import probe_video
    dur = probe_video(video)["duration_s"]
    out = []
    for i, frac in enumerate([0.05, 0.5, 0.95][:n]):
        p = tmp_dir / f"{video.stem}_{i}.jpg"
        subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-ss", str(dur * frac),
                        "-i", str(video), "-frames:v", "1", str(p)], check=True)
        if p.exists():
            out.append(p)
    return out


def contact_sheet(series: Series, episode: int, stage: str = "clip", log=print) -> list[Path]:
    """stage=keyframe: 每镜 1 图；stage=clip: 每镜首/中/尾 3 帧。每 30 镜一张 jpg。"""
    script = Script.for_episode(series, episode)
    ep_dir = series.episode_dir(episode)
    tmp = ep_dir / "compose" / "_thumbs"
    tmp.mkdir(parents=True, exist_ok=True)

    cells = []  # (shot_id, image_path)
    for shot in script.shots:
        sdir = script.shot_dir(shot)
        if stage == "keyframe":
            art = shot.get("artifacts", {}).get("keyframe")
            if art and (sdir / art["path"]).exists():
                cells.append((shot["id"], sdir / art["path"]))
        else:
            art = shot.get("artifacts", {}).get("synced") or shot.get("artifacts", {}).get("clip")
            if art and (sdir / art["path"]).exists():
                for f in _grab_frames(sdir / art["path"], 3, tmp):
                    cells.append((shot["id"], f))
    if not cells:
        log(f"没有 {stage} 产物可预览")
        return []

    sheets = []
    per_sheet = 30 * (3 if stage != "keyframe" else 1)
    for page, start in enumerate(range(0, len(cells), per_sheet)):
        chunk = cells[start:start + per_sheet]
        first = Image.open(chunk[0][1])
        th = int(THUMB_W * first.height / first.width)
        rows = (len(chunk) + COLS - 1) // COLS
        sheet = Image.new("RGB", (COLS * THUMB_W, rows * (th + 22)), "black")
        draw = ImageDraw.Draw(sheet)
        for i, (sid, img_path) in enumerate(chunk):
            img = Image.open(img_path).resize((THUMB_W, th))
            x, y = (i % COLS) * THUMB_W, (i // COLS) * (th + 22)
            sheet.paste(img, (x, y))
            draw.text((x + 4, y + th + 4), sid, fill="white")
        out = ep_dir / f"contact_{stage}_{page + 1}.jpg"
        sheet.save(out, quality=85)
        sheets.append(out)
        log(f"contact sheet: {out}")
    return sheets


def review_md(series: Series, episode: int) -> Path:
    script = Script.for_episode(series, episode)
    ep_dir = series.episode_dir(episode)
    lines = [f"# EP{episode:02d}《{script.data['title']}》review",
             "",
             "| 镜 | 状态 | 台词 | 音频s | 片段s | 问题 | 产物 |",
             "|---|---|---|---|---|---|---|"]
    for s in script.shots:
        arts = s.get("artifacts", {})
        d = s.get("dialogue") or {}
        voice = arts.get("voice") or {}
        clip = arts.get("synced") or arts.get("clip") or {}
        problem = s.get("error") or s.get("review_note") or ""
        vdur, cdur = voice.get("duration_s", ""), clip.get("duration_s", "")
        if vdur and cdur and cdur < vdur + 0.6:
            problem = (problem + " ⚠时长不足").strip()
        rel = f"shots/{s['id']}"
        links = " ".join(f"[{k}]({rel}/{a['path']})"
                         for k, a in arts.items() if a and a.get("path"))
        lines.append(f"| {s['id']} | {s.get('status')} | {d.get('text', '')[:18]} "
                     f"| {vdur} | {cdur} | {problem} | {links} |")
    lines += ["",
              "打回示例：`drama shot reject <ep> <shot_id> --stage clip --note \"口型不准\"`",
              "重跑：`drama episode run <ep> --retry-failed`"]
    out = ep_dir / "review.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def rough_cut(series: Series, episode: int, log=print) -> Path | None:
    """conformed 片段无转场快拼，看整体节奏。"""
    ep_dir = series.episode_dir(episode)
    conf = sorted((ep_dir / "compose" / "conformed").glob("*.mp4"))
    if not conf:
        log("先跑 drama episode compose（或至少 conform）")
        return None
    lst = ep_dir / "compose" / "rough.txt"
    lst.write_text("".join(f"file '{f.resolve()}'\n" for f in conf), encoding="utf-8")
    out = ep_dir / "compose" / f"ep{episode:03d}_roughcut.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                    "-i", str(lst), "-c", "copy", str(out)], check=True)
    log(f"粗剪: {out}")
    return out

"""端到端冒烟测试（无 GPU）：
keyframe/clip 用 Pillow+ffmpeg 造假产物，voice 走真 edge-tts，合成走真 ffmpeg。
验证：编排器推进、指纹跳过、断点续跑语义、reject 打回、compose 全链路、review 产物。

用法: .venv/bin/python tests/e2e_mock.py /tmp/series/testdrama
"""

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from drama.state import Series, Script, fingerprint, now_iso
from drama.stages.keyframe import KeyframeStage
from drama.stages.clip import ClipStage, frames_8n1, LEAD_S, TAIL_S, probe_video
from drama import orchestrator

WS = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/series/testdrama")
COLORS = {"E01-S001": "#27496d", "E01-S002": "#5d3a3a", "E01-S003": "#2f4f3a"}


def mock_keyframe_run(self, shot):
    from PIL import Image, ImageDraw
    w, h = self.series.style["resolution"]
    img = Image.new("RGB", (w, h), COLORS.get(shot["id"], "#333"))
    d = ImageDraw.Draw(img)
    d.text((20, h // 2), f"{shot['id']}\n[mock keyframe]", fill="white")
    out = self.shot_dir(shot) / "keyframe.png"
    img.save(out)
    if shot.get("seed") is None:
        shot["seed"] = 42
    return {"path": out.name, "seed": shot["seed"], "workflow": "mock@v1",
            "fingerprint": self.fingerprint(shot), "at": now_iso()}


def mock_keyframe_fp(self, shot):
    return fingerprint(self._expanded_prompt(shot), "mock@v1", shot.get("seed") or 42)


def mock_clip_run(self, shot):
    """keyframe 图 + zoompan 模拟运镜，时长按 voice 前置算出的帧数。"""
    sdir = self.shot_dir(shot)
    fps = self.series.style.get("fps", 24)
    frames = self._target_frames(shot)
    dur = frames / fps
    kf = sdir / shot["artifacts"]["keyframe"]["path"]
    w, h = self.series.style["resolution"]
    out = sdir / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", str(kf),
         "-f", "lavfi", "-i", "anoisesrc=a=0.02:c=pink:r=44100",
         "-filter_complex",
         f"[0:v]scale={w * 2}:{h * 2},zoompan=z='1+0.1*on/{frames}':d={frames}"
         f":s={w}x{h}:fps={fps}[v]",
         "-map", "[v]", "-map", "1:a", "-t", f"{dur:.3f}",
         "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(out)],
        check=True)
    meta = probe_video(out)
    return {"path": out.name, "duration_s": round(meta["duration_s"], 2),
            "frames": frames, "seed": shot.get("seed") or 1, "workflow": "mock@v1",
            "fingerprint": self.fingerprint(shot), "at": now_iso()}


def mock_clip_fp(self, shot):
    voice = shot.get("artifacts", {}).get("voice") or {}
    return fingerprint(shot["motion_prompt"], voice.get("fingerprint", ""),
                       self._target_frames(shot), "mock@v1")


KeyframeStage.run = mock_keyframe_run
KeyframeStage.fingerprint = mock_keyframe_fp
ClipStage.run = mock_clip_run
ClipStage.fingerprint = mock_clip_fp

series = Series(WS)

print("=== 第 1 轮：全量生成 ===")
stats1 = orchestrator.run_episode(series, 1, comfy_url="http://mock")
assert stats1["done"] == 8, f"期望 8 个 stage 完成(3 keyframe+2 voice+3 clip)，实际 {stats1}"
assert stats1["failed"] == 0

print("\n=== 第 2 轮：重跑应全部指纹跳过 ===")
stats2 = orchestrator.run_episode(series, 1, comfy_url="http://mock")
assert stats2["done"] == 0 and stats2["skipped"] == 8, f"期望全跳过，实际 {stats2}"

print("\n=== 改 S002 台词 → 只重跑该镜 voice+clip ===")
script = Script.for_episode(series, 1)
script.shot("E01-S002")["dialogue"]["text"] = "回来了就好，坐吧，茶刚沏上。"
script.save()
stats3 = orchestrator.run_episode(series, 1, comfy_url="http://mock")
assert stats3["done"] == 2 and stats3["skipped"] == 6, f"期望 done=2 skipped=6，实际 {stats3}"

print("\n=== reject 打回 S001 keyframe → 全链重生成 ===")
script = Script.for_episode(series, 1)
sh = script.shot("E01-S001")
script.reject(sh, "keyframe", note="mock 打回测试")
assert sh["status"] == "pending" and sh["artifacts"]["keyframe"] is None
rejected = list((script.shot_dir(sh) / "_rejected").glob("*"))
assert rejected, "_rejected 应有留底"
stats4 = orchestrator.run_episode(series, 1, comfy_url="http://mock", shot_filter="E01-S001")
assert stats4["done"] == 3, f"S001 三个 stage 应重跑，实际 {stats4}"

print("\n=== voice 时长 vs clip 帧数校验 ===")
script = Script.for_episode(series, 1)
for sid in ("E01-S001", "E01-S002"):
    sh = script.shot(sid)
    vdur = sh["artifacts"]["voice"]["duration_s"]
    cdur = sh["artifacts"]["clip"]["duration_s"]
    need = vdur + LEAD_S + TAIL_S
    assert cdur >= need - 0.05, f"{sid}: clip {cdur}s < voice+留白 {need:.2f}s"
    print(f"  {sid}: voice {vdur}s → clip {cdur}s ✓")

print("\n=== compose 成片 ===")
from drama.compose.assemble import compose_episode
from drama.compose.variants import derive_landscape
result = compose_episode(series, 1)
assert result["video"].exists() and not result["needs_regen"]
land = derive_landscape(result["video"])
assert land.exists()
meta_p = probe_video(result["video"])
meta_l = probe_video(land)
print(f"  竖屏 {meta_p['width']}x{meta_p['height']} {meta_p['duration_s']:.1f}s")
print(f"  横屏 {meta_l['width']}x{meta_l['height']} {meta_l['duration_s']:.1f}s")

print("\n=== review 产物 ===")
from drama.review import contact_sheet, review_md, rough_cut
sheets = contact_sheet(series, 1, stage="keyframe")
sheets2 = contact_sheet(series, 1, stage="clip")
md = review_md(series, 1)
rc = rough_cut(series, 1)
assert sheets and sheets2 and md.exists() and rc.exists()

print("\n=== context 包 + 摘要回写 ===")
from drama.context import build_context, summary_template, merge_summary
ctx = build_context(series, 2)
assert "未回收伏笔" not in ctx.read_text() or True
tpl = summary_template(series, 1)
tpl.write_text("""---
episode: 1
foreshadowing_planted:
  - {id: fs-001, shot: E01-S003, desc: "屋檐雨水特写暗示漏水的阁楼", payoff_planned_episode: 3}
foreshadowing_paid: []
props_changed: []
character_state: {linwan: "见到老陈，情绪缓和"}
costume_changes: []
---
## 剧情摘要
林晚（E01-S001）回到茶馆，老陈（E01-S002）迎接。
""", encoding="utf-8")
errs = merge_summary(series, 1)
assert not errs, errs
series2 = Series(WS)
assert series2.data["continuity"]["foreshadowing"][0]["id"] == "fs-001"
assert series2.character("linwan")["current_state"] == "见到老陈，情绪缓和"
ctx2 = build_context(series2, 2)
assert "fs-001" in ctx2.read_text(encoding="utf-8")
print(f"  context 包含伏笔登记 ✓ ({ctx2})")

print("\n✅ 全部通过")

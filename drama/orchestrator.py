"""批量编排器：一集 60+ 镜的挂机执行。

设计要点（对应 2000+ 镜规模）：
- 串行队列（单 GPU），按镜按 stage 推进
- 每 stage 完成原子写回 script.json → Ctrl-C / 断电后重跑天然幂等续跑
- 指纹去重：没改的 stage 跳过，改了 prompt 的 stage 及下游自动重生成
- 失败镜标 failed 不阻塞后续，--retry-failed 重跑
- --stages keyframe,voice 支持先批量出关键帧人审，再挂机跑最贵的 clip
"""

from __future__ import annotations

from .comfy.client import ComfyClient
from .state import STAGE_ARTIFACT, STAGE_ORDER, Script, Series
from .stages.clip import ClipStage
from .stages.keyframe import KeyframeStage
from .stages.lipsync import LipsyncStage
from .stages.voice import VoiceStage

STAGE_CLASSES = {
    "keyframe": KeyframeStage,
    "voice": VoiceStage,
    "clip": ClipStage,
    "lipsync": LipsyncStage,
}


def parse_shot_filter(expr: str | None) -> "callable":
    """--shots E01-S001..S020 / E01-S001,E01-S005 / None=全部"""
    if not expr:
        return lambda s: True
    if ".." in expr:
        start, end = expr.split("..")
        if "-" not in end:  # 简写 E01-S001..S020
            end = start.rsplit("-", 1)[0] + "-" + end
        return lambda s, a=start, b=end: a <= s["id"] <= b
    ids = set(x.strip() for x in expr.split(","))
    return lambda s: s["id"] in ids


def run_episode(series: Series, episode: int,
                stages: list[str] | None = None,
                shot_filter: str | None = None,
                retry_failed: bool = False,
                comfy_url: str | None = None,
                log=print) -> dict:
    script = Script.for_episode(series, episode)
    wanted = stages or STAGE_ORDER
    match = parse_shot_filter(shot_filter)

    if retry_failed:
        n = script.reset_failed()
        log(f"重置 {n} 个 failed 镜")

    needs_gpu = any(s in wanted for s in ("keyframe", "clip", "lipsync"))
    comfy = ComfyClient(comfy_url) if (comfy_url and needs_gpu) else None
    if needs_gpu and comfy is None:
        raise SystemExit("本次包含 GPU stage，但未配置 ComfyUI 地址（configs/machines.yaml 或 --comfy-url）")

    stage_objs = {name: STAGE_CLASSES[name](series, script, comfy=comfy, log=log)
                  for name in STAGE_ORDER}

    stats = {"done": 0, "skipped": 0, "failed": 0, "na": 0}
    plan = [s for s in script.shots if s.get("status") != "approved" and match(s)]
    log(f"EP{episode:02d}: {len(plan)}/{len(script.shots)} 镜进入执行")

    for shot in plan:
        if shot.get("status") == "failed":
            stats["failed"] += 1
            continue
        for stage_name in STAGE_ORDER:
            if stage_name not in wanted:
                continue
            stage = stage_objs[stage_name]
            if not stage.applies(shot):
                continue
            art = shot.get("artifacts", {}).get(STAGE_ARTIFACT[stage_name])
            if (art and art.get("fingerprint") == stage.fingerprint(shot)
                    and script.stage_done(shot, stage_name)):
                stats["skipped"] += 1
                continue
            log(f"  [{shot['id']}] {stage_name} …")
            try:
                artifact = stage.run(shot)
                script.set_artifact(shot, stage_name, artifact)
                stats["done"] += 1
                log(f"  [{shot['id']}] {stage_name} ✓ {artifact.get('path')}"
                    + (f" ({artifact['duration_s']}s)" if artifact.get("duration_s") else ""))
            except KeyboardInterrupt:
                if comfy:
                    comfy.interrupt()
                script.save()
                log("\n已保存进度。重跑同一条命令即可续跑。")
                raise SystemExit(130)
            except Exception as e:
                script.mark_failed(shot, stage_name, str(e))
                stats["failed"] += 1
                log(f"  [{shot['id']}] {stage_name} ✗ {e}")
                break  # 本镜后续 stage 跳过，不阻塞下一镜

    log(f"\n完成 {stats['done']}  跳过(指纹未变) {stats['skipped']}  失败 {stats['failed']}")
    failed = [s["id"] for s in script.shots if s.get("status") == "failed"]
    if failed:
        log("失败镜: " + ", ".join(failed) + "\n用 --retry-failed 重跑，或 drama shot show 查原因")
    return stats

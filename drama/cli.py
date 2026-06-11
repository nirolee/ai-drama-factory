"""drama CLI 入口。

工作区定位：--workspace 或 DRAMA_WORKSPACE 环境变量或当前目录（含 series.json）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import click
import yaml

from .comfy.resolve import resolve_comfy_url

from .state import Script, Series, STAGE_ORDER

REPO_DIR = Path(__file__).parent.parent


def _machines() -> dict:
    p = REPO_DIR / "configs" / "machines.yaml"
    return yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}


def _workspace(ctx) -> Path:
    ws = ctx.obj.get("workspace") or os.environ.get("DRAMA_WORKSPACE") or "."
    ws = Path(ws).expanduser()
    if not (ws / "series.json").exists():
        raise SystemExit(f"{ws} 下没有 series.json（用 --workspace 指定，或 cd 进系列目录）")
    return ws


def _series(ctx) -> Series:
    return Series(_workspace(ctx))


@click.group()
@click.option("--workspace", "-w", default=None, help="系列工作区目录（含 series.json）")
@click.pass_context
def main(ctx, workspace):
    """AI 连载短剧创作平台"""
    ctx.ensure_object(dict)
    ctx.obj["workspace"] = workspace


# ---------------- series ----------------
@main.group()
def series():
    """系列（故事圣经）管理"""


@series.command("init")
@click.argument("series_id")
@click.option("--dir", "base_dir", default="~/series", help="系列存放根目录")
def series_init(series_id, base_dir):
    """创建系列工作区骨架 + series.json 模板"""
    ws = Path(base_dir).expanduser() / series_id
    if (ws / "series.json").exists():
        raise SystemExit(f"{ws} 已存在")
    for d in ["bible/summaries", "characters", "assets/locations", "assets/bgm",
              "assets/fonts", "episodes", "output"]:
        (ws / d).mkdir(parents=True, exist_ok=True)
    template = {
        "schema_version": "1.0",
        "series_id": series_id,
        "title": "（系列名）",
        "logline": "（一句话故事）",
        "total_episodes_planned": 24,
        "worldview_doc": "bible/worldview.md",
        "style_guide": {
            "visual_anchor": "cinematic Chinese drama, muted palette, soft light, 35mm film grain",
            "negative_prompt": "cartoon, deformed hands, extra fingers, text, watermark",
            "aspect_ratio": "9:16",
            "resolution": [512, 896],
            "fps": 24,
            "subtitle_font": "assets/fonts/SourceHanSansSC-Bold.otf",
        },
        "characters": [],
        "locations": [],
        "outline": [],
        "continuity": {"foreshadowing": [], "props": [], "costumes": []},
        "episode_summaries": {},
    }
    (ws / "series.json").write_text(
        json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8")
    (ws / "bible" / "worldview.md").write_text(
        f"# {series_id} 世界观\n\n（Claude 在对话中完善）\n", encoding="utf-8")
    click.echo(f"已创建 {ws}\n下一步：在 Claude Code 对话里完善 series.json（角色/地点/大纲）和 bible/worldview.md")


@series.command("context")
@click.option("--episode", "-e", type=int, required=True)
@click.pass_context
def series_context(ctx, episode):
    """生成写第 N 集的上下文包 context.md"""
    from .context import build_context
    out = build_context(_series(ctx), episode)
    click.echo(f"上下文包: {out}\n让 Claude 读它，然后写 episodes/ep{episode:03d}/script.json")


@series.command("summarize")
@click.option("--episode", "-e", type=int, required=True)
@click.option("--template", "make_template", is_flag=True, help="只生成摘要模板，不合并")
@click.pass_context
def series_summarize(ctx, episode, make_template):
    """集摘要回写 bible（先 --template 出模板让 Claude 填，再不带参数合并）"""
    from .context import merge_summary, summary_template
    s = _series(ctx)
    if make_template:
        click.echo(f"摘要模板: {summary_template(s, episode)}")
        return
    errors = merge_summary(s, episode)
    if errors:
        for e in errors:
            click.echo(f"✗ {e}")
        raise SystemExit(1)
    click.echo("已合并进 series.json（伏笔/道具/角色状态/大纲状态）")


@series.command("validate")
@click.pass_context
def series_validate(ctx):
    errors = _series(ctx).validate()
    for e in errors:
        click.echo(f"✗ {e}")
    click.echo("series.json OK" if not errors else f"{len(errors)} 个问题")
    if errors:
        raise SystemExit(1)


# ---------------- character ----------------
@main.group()
def character():
    """角色资产管线"""


@character.command("new")
@click.argument("char_id")
@click.pass_context
def character_new(ctx, char_id):
    """登记新角色骨架（细节在对话里让 Claude 填）"""
    s = _series(ctx)
    if s.character(char_id):
        raise SystemExit(f"角色 {char_id} 已存在")
    cdir = s.workspace / "characters" / char_id
    for d in ["portfolio", "picked", "dataset", "lora", "voice"]:
        (cdir / d).mkdir(parents=True, exist_ok=True)
    s.data["characters"].append({
        "id": char_id, "name": char_id, "role": "support",
        "appearance_anchor": f"{char_id}_person, (Claude 补外观锚点)",
        "trigger_word": f"{char_id}_person",
        "lora": None,
        "voice": {"provider": "edge-tts", "voice_id": "zh-CN-XiaoxiaoNeural"},
        "refs": {"canonical_image": f"characters/{char_id}/canonical.png",
                 "portfolio_dir": f"characters/{char_id}/portfolio/"},
        "bio_doc": f"characters/{char_id}/card.md",
        "current_state": "",
    })
    s.save()
    (cdir / "card.md").write_text(f"# {char_id}\n\n（人设/bio/arc，Claude 在对话中完善）\n",
                                  encoding="utf-8")
    click.echo(f"已登记 {char_id}，目录 {cdir}\n完善 card.md 和 series.json 里的外观锚点后跑 portfolio")


@character.command("portfolio")
@click.argument("char_id")
@click.option("--count", default=36, help="定妆图张数")
@click.option("--comfy-url", default=None)
@click.pass_context
def character_portfolio(ctx, char_id, count, comfy_url):
    """FLUX 批量生成定妆图集（多角度×多表情×多景别）"""
    from .comfy.client import ComfyClient
    from .comfy.templates import WorkflowTemplate
    import itertools, random
    s = _series(ctx)
    ch = s.character(char_id)
    if not ch:
        raise SystemExit(f"角色 {char_id} 不存在")
    url = comfy_url or resolve_comfy_url()
    if not url:
        raise SystemExit("未配置 ComfyUI 地址（configs/machines.yaml gpu_host）")
    client = ComfyClient(url)
    tpl = WorkflowTemplate("flux_portfolio")
    out_dir = s.workspace / "characters" / char_id / "portfolio"

    angles = ["front view", "three-quarter left view", "three-quarter right view",
              "side profile", "slight low angle"]
    emotions = ["neutral expression", "gentle smile", "angry", "sad, teary eyes",
                "surprised", "determined"]
    framings = ["close-up portrait", "upper body shot", "full body shot"]
    combos = list(itertools.product(angles, emotions, framings))
    random.shuffle(combos)
    for i, (a, e, f) in enumerate(combos[:count]):
        prompt = (f"{ch['appearance_anchor']}, {a}, {e}, {f}, "
                  f"plain grey studio background, even soft lighting")
        click.echo(f"[{i + 1}/{count}] {a} / {e} / {f}")
        files = client.run(tpl.build(prompt=prompt, seed=random.randint(1, 2**31)),
                           out_dir, timeout=240)
        for fp in files:
            fp.replace(out_dir / f"{char_id}_{i:03d}{fp.suffix}")
    click.echo(f"完成。人工挑 20-30 张复制进 characters/{char_id}/picked/ 再跑 dataset")


@character.command("dataset")
@click.argument("char_id")
@click.pass_context
def character_dataset(ctx, char_id):
    """picked/ 打包成 LoRA 训练集（caption 含 trigger word，刻意不描述五官）"""
    s = _series(ctx)
    ch = s.character(char_id)
    picked = s.workspace / "characters" / char_id / "picked"
    dataset = s.workspace / "characters" / char_id / "dataset"
    imgs = sorted(p for p in picked.glob("*") if p.suffix.lower() in (".png", ".jpg", ".webp"))
    if len(imgs) < 10:
        raise SystemExit(f"picked/ 只有 {len(imgs)} 张（建议 ≥20）")
    dataset.mkdir(exist_ok=True)
    trigger = ch.get("trigger_word", f"{char_id}_person")
    for i, img in enumerate(imgs):
        dst = dataset / f"{char_id}_{i:03d}{img.suffix}"
        dst.write_bytes(img.read_bytes())
        dst.with_suffix(".txt").write_text(f"{trigger}, a photo", encoding="utf-8")
    click.echo(f"{len(imgs)} 张已打包到 {dataset}\n"
               f"传到 GPU 机用 ai-toolkit 训练（dim/alpha 32, lr 1e-4, 1500-2500 步, quantize 8bit）\n"
               f"训完: drama character register-lora {char_id} <lora文件名> --version 1")


@character.command("register-lora")
@click.argument("char_id")
@click.argument("lora_name")
@click.option("--weight", default=0.85)
@click.option("--version", default=1, type=int)
@click.pass_context
def character_register_lora(ctx, char_id, lora_name, weight, version):
    """LoRA 注册回角色卡（版本号参与指纹，换版本自动触发重生成）"""
    from .state import now_iso
    s = _series(ctx)
    ch = s.character(char_id)
    if not ch:
        raise SystemExit(f"角色 {char_id} 不存在")
    ch["lora"] = {"name": lora_name, "base_model": "flux1-dev",
                  "weight": weight, "version": version, "trained_at": now_iso()}
    s.save()
    click.echo(f"已注册 {char_id} → {lora_name} v{version}（LoRA 文件留在 GPU 机 models/loras/）")


# ---------------- episode ----------------
@main.group()
def episode():
    """单集制作"""


@episode.command("validate")
@click.argument("ep", type=int)
@click.pass_context
def episode_validate(ctx, ep):
    s = _series(ctx)
    script = Script.for_episode(s, ep)
    errors = script.validate(s)
    for e in errors:
        click.echo(f"✗ {e}")
    if errors:
        raise SystemExit(1)
    total = sum(sh.get("duration_hint", 5) for sh in script.shots)
    n_lip = sum(1 for sh in script.shots if sh.get("lipsync"))
    click.echo(f"OK：{len(script.shots)} 镜，预计 {total / 60:.1f} 分钟，"
               f"口型镜 {n_lip} 个（{n_lip / len(script.shots):.0%}）")


@episode.command("run")
@click.argument("ep", type=int)
@click.option("--stages", default=None, help="逗号分隔: keyframe,voice,clip,lipsync")
@click.option("--shots", "shot_filter", default=None, help="E01-S001..S020 或逗号分隔 id")
@click.option("--retry-failed", is_flag=True)
@click.option("--comfy-url", default=None)
@click.pass_context
def episode_run(ctx, ep, stages, shot_filter, retry_failed, comfy_url):
    """批量执行生成管线（可挂机，Ctrl-C 续跑）"""
    from .orchestrator import run_episode
    stage_list = [s.strip() for s in stages.split(",")] if stages else None
    if stage_list and (bad := set(stage_list) - set(STAGE_ORDER)):
        raise SystemExit(f"未知 stage: {bad}，可用 {STAGE_ORDER}")
    run_episode(_series(ctx), ep, stages=stage_list, shot_filter=shot_filter,
                retry_failed=retry_failed,
                comfy_url=comfy_url or resolve_comfy_url())


@episode.command("review")
@click.argument("ep", type=int)
@click.option("--stage", default="clip", type=click.Choice(["keyframe", "clip"]))
@click.option("--rough-cut", is_flag=True)
@click.pass_context
def episode_review(ctx, ep, stage, rough_cut):
    """出 contact sheet + review.md（+可选粗剪）"""
    from .review import contact_sheet, review_md, rough_cut as rc
    s = _series(ctx)
    contact_sheet(s, ep, stage=stage)
    click.echo(f"review 清单: {review_md(s, ep)}")
    if rough_cut:
        rc(s, ep)


@episode.command("show")
@click.argument("ep", type=int)
@click.pass_context
def episode_show(ctx, ep):
    """紧凑分镜表速览"""
    script = Script.for_episode(_series(ctx), ep)
    click.echo(f"EP{ep:02d}《{script.data['title']}》 {len(script.shots)} 镜")
    for sh in script.shots:
        d = sh.get("dialogue") or {}
        lip = "唇" if sh.get("lipsync") else "  "
        click.echo(f"  {sh['id']} [{sh.get('status', 'pending'):8}] {lip} "
                   f"{(sh.get('location') or ''):12} "
                   f"{','.join(sh.get('characters', [])):12} {d.get('text', '')[:20]}")


@episode.command("compose")
@click.argument("ep", type=int)
@click.option("--profile", default="both", type=click.Choice(["portrait", "landscape", "both"]))
@click.pass_context
def episode_compose(ctx, ep, profile):
    """ffmpeg 合成成片（转场+字幕+BGM ducking），横屏版从竖屏派生"""
    from .compose.assemble import compose_episode
    from .compose.variants import derive_landscape
    result = compose_episode(_series(ctx), ep)
    if profile in ("landscape", "both"):
        out = derive_landscape(result["video"])
        click.echo(f"横屏版: {out}")
    click.echo(f"总时长 {result['duration_s']}s"
               + (f"，{len(result['needs_regen'])} 镜需重生成" if result["needs_regen"] else ""))


# ---------------- shot ----------------
@main.group()
def shot():
    """单镜操作"""


@shot.command("reject")
@click.argument("ep", type=int)
@click.argument("shot_id")
@click.option("--stage", required=True, type=click.Choice(STAGE_ORDER))
@click.option("--note", default=None, help="问题描述，会拼进重生成 prompt")
@click.pass_context
def shot_reject(ctx, ep, shot_id, stage, note):
    """打回单镜到指定 stage（旧产物移入 _rejected/ 留底）"""
    script = Script.for_episode(_series(ctx), ep)
    sh = script.shot(shot_id)
    if not sh:
        raise SystemExit(f"{shot_id} 不存在")
    script.reject(sh, stage, note)
    click.echo(f"{shot_id} 已打回 {stage}，重跑: drama episode run {ep} --shots {shot_id}")


@shot.command("approve")
@click.argument("ep", type=int)
@click.argument("shot_ids", nargs=-1)
@click.pass_context
def shot_approve(ctx, ep, shot_ids):
    script = Script.for_episode(_series(ctx), ep)
    for sid in shot_ids:
        sh = script.shot(sid)
        if sh:
            sh["status"] = "approved"
    script.save()
    click.echo(f"已 approve {len(shot_ids)} 镜")


@shot.command("show")
@click.argument("ep", type=int)
@click.argument("shot_id")
@click.pass_context
def shot_show(ctx, ep, shot_id):
    script = Script.for_episode(_series(ctx), ep)
    sh = script.shot(shot_id)
    if not sh:
        raise SystemExit(f"{shot_id} 不存在")
    click.echo(json.dumps(sh, ensure_ascii=False, indent=2))


# ---------------- status / publish ----------------
@main.command("status")
@click.argument("ep", type=int, required=False)
@click.pass_context
def status(ctx, ep):
    """全局/单集进度"""
    s = _series(ctx)
    eps = [ep] if ep else sorted(
        int(p.name[2:]) for p in (s.workspace / "episodes").glob("ep*")
        if (p / "script.json").exists())
    for n in eps:
        script = Script.for_episode(s, n)
        counts: dict = {}
        for sh in script.shots:
            counts[sh.get("status", "pending")] = counts.get(sh.get("status", "pending"), 0) + 1
        summary = "  ".join(f"{k}:{v}" for k, v in sorted(counts.items()))
        click.echo(f"EP{n:02d}《{script.data['title']}》[{script.data.get('status', '?')}] {summary}")


@main.command("publish")
@click.argument("ep", type=int)
@click.option("--platform", default="xhs", help="逗号分隔: xhs,bili,yt")
@click.option("--dry-run", is_flag=True)
@click.pass_context
def publish(ctx, ep, platform, dry_run):
    """分发（P4：xhs 走小红书 MCP / bili 走 biliup / yt 走 Data API）"""
    from .publish.base import get_publisher
    s = _series(ctx)
    for name in platform.split(","):
        pub = get_publisher(name.strip())
        pub.publish(s, ep, dry_run=dry_run)


if __name__ == "__main__":
    main()

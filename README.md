# drama-factory — AI 连载短剧创作平台

一个长故事 → 20-30 集 → 每集 5-10 分钟 → 每集几十个 ~5 秒 AI 视频片段。

**架构**：Linux 主机 = 大脑和装配厂（状态机/编排/TTS 兜底/ffmpeg 合成/分发）；
局域网 Windows GPU 机 = 纯算力（ComfyUI HTTP API :8188，生图 / I2V / IA2V / TTS / 超分）；
Claude Code 对话 = 创作界面（写剧本、改分镜、review 都在对话里）。

底层视频模型为 LTX-2.3（含 audio2v 音频驱动口型），生图为 FLUX.2 Klein。
一个长故事的连续一致性（角色脸 / 角色声音 / 剧情伏笔）由 `series.json` 故事圣经统一维护。

## 创作循环

```bash
drama series init <id>                      # 一次性：建系列，对话里完善故事圣经
drama character new <id> → portfolio → 挑图 → dataset → GPU机训LoRA → register-lora

drama series context -e N                   # ① 生成上下文包（前情+伏笔+写作要求）
#   Claude 读 context.md → 对话打磨 → 写 episodes/epNNN/script.json
drama episode validate N                    # ② schema+引用校验
drama episode run N --stages keyframe,voice # ③ 先出关键帧（便宜）
drama episode review N --stage keyframe     #    contact sheet 人审
drama shot reject N E0X-SXXX --stage keyframe --note "脸不像"   # 打回单镜
drama episode run N                         # ④ 挂机跑 clip（一晚一集，Ctrl-C 可续）
drama episode review N --rough-cut          # ⑤ 看片 gate
drama episode compose N                     # ⑥ 成片（转场+字幕+BGM，横竖双版本）
drama series summarize -e N --template      # ⑦ 摘要模板 → Claude 填 → 去掉 --template 合并回圣经
drama publish N --platform xhs              # ⑧ 分发（P4）
```

## 关键机制

- **script.json 是唯一 checkpoint**：每 stage 完成原子写回；重跑同命令=断点续跑
- **指纹去重**：改了 prompt/台词/LoRA 版本的镜自动重生成，没改的跳过
- **voice 在 clip 之前**：台词音频时长决定 LTX-2 帧数（8n+1），口型镜走 IA2V（音频驱动生成）
- **连续性**：伏笔/道具/服装/角色状态走 series.json 结构化台账，不靠散文摘要
- **8GB 内存安全合成**：逐镜 conform → 10 镜一段 xfade → concat -c copy → 最后单次重编码烧字幕+BGM ducking

## 前置：GPU 机 P0 清单（ComfyUI 侧）

1. 官方/Kijai LTX-2.3 节点装上，IA2V workflow（图+台词音频→口型同步视频）在 16GB 跑通 ⚠ 最高风险项
2. 实测 512×896 竖屏生成
3. ComfyUI 启动加 `--listen 0.0.0.0`，防火墙放行 8188，把 IP 填进 `configs/machines.yaml`
4. 每个 workflow 调好后 **Save (API Format)** 导出到 `workflows/`，按 `workflows/README.md` 写 patch 表
5. （P3）装 IndexTTS-2 节点（角色音色克隆）、ai-toolkit（LoRA 训练）

## 测试

```bash
.venv/bin/python tests/e2e_mock.py /tmp/series/testdrama   # 无 GPU 全链路冒烟
```

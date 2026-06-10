# workflow 模板规范

每个模板一对文件：
- `<name>.json` — ComfyUI 菜单 **Save (API Format)** 导出（千万不要存 UI 格式）
- `<name>.patch.yaml` — 参数 → 节点映射表

需要的模板（P0/P1 在 GPU 机 ComfyUI 调好后导出放进来）：

| 名称 | 用途 | 必备参数 |
|---|---|---|
| flux_keyframe_lora | 每镜首帧生图（挂角色 LoRA） | prompt, negative, width, height, seed, lora_name, lora_strength |
| flux_portfolio | 角色定妆图集（无 LoRA） | prompt, seed |
| ltx2_i2v | 普通图生视频（规避镜） | motion_prompt, image, frames, fps, seed |
| ltx2_ia2v | 音频驱动口型（口型镜，官方/Kijai 节点） | motion_prompt, image, audio, frames, fps, seed |
| indextts2_voice | 角色音色 TTS（P3） | text, ref_audio, emotion |
| latentsync_fix | 口型修补（降级链 L1，可选） | video, audio |

patch.yaml 示例：

```yaml
template: ltx2_i2v.json
version: 1          # 模板调整后 +1，会触发受影响镜重生成
params:
  motion_prompt: {node: "6",  input: "text"}
  image:         {node: "12", input: "image"}
  frames:        {node: "20", input: "length"}
  fps:           {node: "20", input: "fps"}
  seed:          {node: "3",  input: "seed"}
```
节点 id 看导出 JSON 的顶层 key；input 名看该节点 inputs 里的字段。

"""workflow 模板加载 + patch 应用。

模板 = ComfyUI 菜单 "Save (API Format)" 导出的 API 格式 JSON（不要存 UI 格式）。
patch 表 = 同名 .patch.yaml，把语义参数名映射到 {node, input}：

    template: ltx2_i2v.json
    version: 1                      # 参与指纹，模板改了触发重生成
    params:
      motion_prompt: {node: "6",  input: "text"}
      image:         {node: "12", input: "image"}
      frames:        {node: "20", input: "length"}
      seed:          {node: "3",  input: "seed"}

新增模型（如 WAN 2.2）= 新增一对 json+yaml，上层代码零改动。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import yaml

WORKFLOWS_DIR = Path(__file__).parent.parent.parent / "workflows"


class WorkflowTemplate:
    def __init__(self, name: str, workflows_dir: Path | None = None):
        d = Path(workflows_dir or WORKFLOWS_DIR)
        spec_path = d / f"{name}.patch.yaml"
        if not spec_path.exists():
            raise FileNotFoundError(
                f"找不到 {spec_path}。先在 ComfyUI 里调好 workflow，"
                f"用 'Save (API Format)' 导出到 {d}/{name}.json 并写 patch 表。")
        self.name = name
        self.spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
        self.version = self.spec.get("version", 1)
        tpl_path = d / self.spec["template"]
        self.template = json.loads(tpl_path.read_text(encoding="utf-8"))
        self.params: dict = self.spec.get("params", {})

    def build(self, **values) -> dict:
        """套用参数生成可提交的 API prompt。未知参数报错，缺参用模板默认值。"""
        prompt = copy.deepcopy(self.template)
        for key, value in values.items():
            if value is None:
                continue
            if key not in self.params:
                raise KeyError(f"workflow '{self.name}' 没有参数 '{key}'，"
                               f"可用: {sorted(self.params)}")
            mappings = self.params[key]
            if isinstance(mappings, dict):  # 单目标或多目标（如 fps 同时进 LATENTS 和 CreateVideo）
                mappings = [mappings]
            for mapping in mappings:
                node, inp = str(mapping["node"]), mapping["input"]
                if node not in prompt:
                    raise KeyError(f"workflow '{self.name}' patch 表指向不存在的节点 {node}")
                prompt[node]["inputs"][inp] = value
        return prompt

    def fingerprint_part(self) -> str:
        return f"{self.name}@v{self.version}"

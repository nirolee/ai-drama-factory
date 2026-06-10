"""Stage 抽象：每个 stage 负责一种产物（keyframe 图 / 台词音频 / 视频片段 / 口型修补）。

约定：
- fingerprint(shot) 返回该 stage 的输入指纹；指纹没变且产物文件在 → 编排器跳过
- run(shot) 生成产物，返回 artifact dict（path 为相对 shot 目录的文件名）
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ..state import Script, Series


class Stage(ABC):
    name: str = ""

    def __init__(self, series: Series, script: Script, comfy=None, log=print):
        self.series = series
        self.script = script
        self.comfy = comfy
        self.log = log

    def shot_dir(self, shot: dict) -> Path:
        d = self.script.shot_dir(shot)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def applies(self, shot: dict) -> bool:
        """该 shot 是否需要本 stage（如无台词镜跳过 voice/lipsync）。"""
        return True

    @abstractmethod
    def fingerprint(self, shot: dict) -> str: ...

    @abstractmethod
    def run(self, shot: dict) -> dict: ...

"""分发层接口（P4 实装）。每平台一个 Publisher，元数据来自 episodes/epN/publish/meta.json。"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path

from ..state import Series


class Publisher(ABC):
    name: str = ""
    profile: str = "portrait"  # 取哪个成片

    def meta(self, series: Series, episode: int) -> dict:
        p = series.episode_dir(episode) / "publish" / "meta.json"
        if not p.exists():
            raise SystemExit(f"先准备 {p}（标题/简介/标签/封面/合集，简介需含 AI 生成声明）")
        return json.loads(p.read_text(encoding="utf-8"))

    def video_path(self, series: Series, episode: int) -> Path:
        v = series.episode_dir(episode) / "compose" / f"ep{episode:03d}_{self.profile}.mp4"
        if not v.exists():
            raise SystemExit(f"成片不存在: {v}（先 drama episode compose）")
        return v

    def publish(self, series: Series, episode: int, dry_run: bool = False) -> None:
        meta = self.meta(series, episode)
        video = self.video_path(series, episode)
        plat_meta = {**meta.get("common", {}), **meta.get("platforms", {}).get(self.name, {})}
        if errs := self.validate(plat_meta):
            raise SystemExit(f"[{self.name}] 元数据问题: {errs}")
        if dry_run:
            print(f"[{self.name}] dry-run: 将上传 {video.name}，标题《{plat_meta.get('title')}》")
            return
        self.upload(video, plat_meta)

    @abstractmethod
    def validate(self, meta: dict) -> list[str]: ...

    @abstractmethod
    def upload(self, video: Path, meta: dict) -> None: ...


def get_publisher(name: str) -> Publisher:
    if name == "xhs":
        from .xhs import XhsPublisher
        return XhsPublisher()
    if name == "bili":
        from .bilibili import BiliPublisher
        return BiliPublisher()
    if name == "yt":
        from .youtube import YoutubePublisher
        return YoutubePublisher()
    raise SystemExit(f"未知平台 {name}（可用: xhs, bili, yt）")

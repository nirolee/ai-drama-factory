"""xhs publisher（P4 实装）。"""
from pathlib import Path
from .base import Publisher


class XhsPublisher(Publisher):
    name = "xhs"

    def validate(self, meta):
        return [] if meta.get("title") else ["缺 title"]

    def upload(self, video: Path, meta: dict):
        raise SystemExit("xhs publisher 尚未实装（P4）。先手动上传，或用小红书 MCP 在对话里发")

"""youtube publisher（P4 实装）。"""
from pathlib import Path
from .base import Publisher


class YoutubePublisher(Publisher):
    name = "youtube"

    def validate(self, meta):
        return [] if meta.get("title") else ["缺 title"]

    def upload(self, video: Path, meta: dict):
        raise SystemExit("youtube publisher 尚未实装（P4）。先手动上传，或用小红书 MCP 在对话里发")

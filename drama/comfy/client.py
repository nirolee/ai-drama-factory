"""ComfyUI HTTP API 客户端：提交 workflow、轮询、取产物、容错。

GPU 机是纯算力外包：本模块是平台与它的唯一通道。
挂机批量的关键容错：ComfyUI 不可达 → 等待循环而不是崩；
prompt 既不在 queue 也不在 history → WorkerLost（ComfyUI 崩了/重启了）。
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

import requests


class ComfyError(Exception):
    pass


class WorkerLost(ComfyError):
    """ComfyUI 崩溃/重启，任务丢失。"""


class ComfyTimeout(ComfyError):
    pass


class ComfyClient:
    def __init__(self, base_url: str, poll_interval: float = 2.0):
        self.base = base_url.rstrip("/")
        self.poll_interval = poll_interval
        self.client_id = uuid.uuid4().hex

    # ---- 基础 ----
    def ping(self, timeout: float = 5) -> dict | None:
        try:
            r = requests.get(f"{self.base}/system_stats", timeout=timeout)
            r.raise_for_status()
            return r.json()
        except requests.RequestException:
            return None

    def wait_until_up(self, check_interval: float = 30, log=print) -> None:
        """ComfyUI 不可达时进入等待循环——挂机批量不崩。"""
        first = True
        while self.ping() is None:
            if first:
                log(f"[comfy] {self.base} 不可达，每 {check_interval}s 重试（去看看 GPU 机？）")
                first = False
            time.sleep(check_interval)

    # ---- 输入上传（keyframe 喂 I2V、参考图、台词音频）----
    def upload_input(self, path: Path, subfolder: str = "") -> str:
        path = Path(path)
        with open(path, "rb") as f:
            r = requests.post(
                f"{self.base}/upload/image",
                files={"image": (path.name, f)},
                data={"overwrite": "true", "subfolder": subfolder},
                timeout=120,
            )
        r.raise_for_status()
        info = r.json()
        name = info["name"]
        return f"{info['subfolder']}/{name}" if info.get("subfolder") else name

    # ---- 提交 / 轮询 ----
    def submit(self, api_prompt: dict) -> str:
        r = requests.post(
            f"{self.base}/prompt",
            json={"prompt": api_prompt, "client_id": self.client_id},
            timeout=30,
        )
        if r.status_code != 200:
            raise ComfyError(f"submit 失败 HTTP {r.status_code}: {r.text[:500]}")
        return r.json()["prompt_id"]

    def _in_queue(self, prompt_id: str) -> bool:
        try:
            q = requests.get(f"{self.base}/queue", timeout=10).json()
        except requests.RequestException:
            return True  # 网络抖动当作还在队列，下轮再看
        for key in ("queue_running", "queue_pending"):
            for item in q.get(key, []):
                if len(item) > 1 and item[1] == prompt_id:
                    return True
        return False

    def wait(self, prompt_id: str, timeout: float) -> dict:
        """轮询 /history 直到完成。返回该 prompt 的 history 条目。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = requests.get(f"{self.base}/history/{prompt_id}", timeout=10)
                r.raise_for_status()
                hist = r.json()
            except requests.RequestException:
                time.sleep(self.poll_interval)
                continue
            if prompt_id in hist:
                entry = hist[prompt_id]
                status = entry.get("status", {})
                if status.get("status_str") == "error":
                    msgs = [m for m in status.get("messages", []) if m[0] == "execution_error"]
                    detail = msgs[0][1].get("exception_message", "?") if msgs else "?"
                    raise ComfyError(f"workflow 执行出错: {detail}")
                return entry
            if not self._in_queue(prompt_id):
                # 不在 queue 也不在 history → ComfyUI 崩了/重启了
                raise WorkerLost(f"prompt {prompt_id} 丢失（ComfyUI 可能重启了）")
            time.sleep(self.poll_interval)
        raise ComfyTimeout(f"等待 {timeout}s 超时")

    def interrupt(self) -> None:
        try:
            requests.post(f"{self.base}/interrupt", timeout=10)
        except requests.RequestException:
            pass

    # ---- 产物下载 ----
    def fetch_outputs(self, history_entry: dict, out_dir: Path,
                      exts: tuple = (".png", ".jpg", ".webp", ".mp4", ".webm", ".wav", ".mp3", ".flac")) -> list[Path]:
        """扫描 history 的 outputs（images / gifs / videos / audio 各键都查），经 /view 下载。"""
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        saved = []
        for node_out in history_entry.get("outputs", {}).values():
            for key in ("images", "gifs", "videos", "audio"):
                for item in node_out.get(key, []):
                    fname = item.get("filename", "")
                    if not fname.lower().endswith(exts):
                        continue
                    if item.get("type") == "temp":
                        continue
                    params = {
                        "filename": fname,
                        "subfolder": item.get("subfolder", ""),
                        "type": item.get("type", "output"),
                    }
                    r = requests.get(f"{self.base}/view", params=params, stream=True, timeout=300)
                    r.raise_for_status()
                    dest = out_dir / fname
                    with open(dest, "wb") as f:
                        for chunk in r.iter_content(1 << 20):
                            f.write(chunk)
                    saved.append(dest)
        return saved

    # ---- 一站式 ----
    def run(self, api_prompt: dict, out_dir: Path, timeout: float,
            retries: int = 2, on_retry=None, log=print) -> list[Path]:
        """submit → wait → fetch，超时/WorkerLost 重试（重试前可经 on_retry 改 prompt，如换 seed）。"""
        attempt = 0
        while True:
            self.wait_until_up(log=log)
            try:
                pid = self.submit(api_prompt)
                entry = self.wait(pid, timeout)
                files = self.fetch_outputs(entry, out_dir)
                if not files:
                    raise ComfyError("workflow 完成但没有可下载产物（检查输出节点）")
                return files
            except (ComfyTimeout, WorkerLost, ComfyError) as e:
                attempt += 1
                if attempt > retries:
                    raise
                log(f"[comfy] 第 {attempt} 次失败（{e}），重试…")
                if on_retry:
                    api_prompt = on_retry(api_prompt, attempt)
                time.sleep(5)

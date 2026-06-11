"""GPU 机 IP 自动发现：家里 Windows 的 IP 会漂移，不写死。

优先级：环境变量 DRAMA_COMFY_URL > 从存活的 SMB 挂载读真实 IP > machines.yaml。
SMB 挂载那条长连接的对端地址就是 GPU 机当前真实 IP，最可靠。
"""
from __future__ import annotations
import os, re, subprocess
from pathlib import Path
import yaml

PORT = 8188


def _ip_from_mount(keyword: str = "home_niro") -> str | None:
    try:
        out = subprocess.run(["mount"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return None
    for line in out.splitlines():
        if keyword in line:
            m = re.search(r"addr=([0-9.]+)", line)
            if m:
                return m.group(1)
    return None


def resolve_comfy_url(repo_dir: Path | None = None) -> str | None:
    if os.environ.get("DRAMA_COMFY_URL"):
        return os.environ["DRAMA_COMFY_URL"].rstrip("/")
    ip = _ip_from_mount()
    if ip:
        return f"http://{ip}:{PORT}"
    repo_dir = repo_dir or Path(__file__).parent.parent.parent
    p = repo_dir / "configs" / "machines.yaml"
    if p.exists():
        cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        if cfg.get("gpu_host"):
            return cfg["gpu_host"].rstrip("/")
    return None

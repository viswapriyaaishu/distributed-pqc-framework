"""Machine/environment capture stored with every result."""
from __future__ import annotations

import os
import platform
import socket
import sys
from importlib import metadata

import psutil


def _cpu_model() -> str:
    try:
        if sys.platform.startswith("win"):
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        if os.path.exists("/proc/cpuinfo"):
            for line in open("/proc/cpuinfo", encoding="utf-8", errors="ignore"):
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor() or platform.machine()


def _ver(pkg: str) -> str:
    try:
        return metadata.version(pkg)
    except metadata.PackageNotFoundError:
        return "not-installed"


def machine_info() -> dict:
    return {
        "hostname": socket.gethostname(),
        "os": platform.platform(),
        "cpu_model": _cpu_model(),
        "cpu_count_logical": os.cpu_count() or 0,
        "cpu_count_physical": psutil.cpu_count(logical=False),
        "ram_total_mb": int(psutil.virtual_memory().total / 1024 / 1024),
        "python": sys.version.split()[0],
        "libraries": {p: _ver(p) for p in ("cryptography", "pqcrypto", "fastapi", "uvicorn", "httpx", "pydantic")},
    }


def detect_local_ip(target_host: str = "8.8.8.8", target_port: int = 80) -> str:
    """Address of the interface that would be used to reach ``target_host``.
    Uses a UDP 'connect' (sends no packets)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((target_host, target_port))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"

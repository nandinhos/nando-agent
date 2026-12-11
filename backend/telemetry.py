"""Coletor de telemetria Linux OBSERVED (CPU, RAM, CLIs locais e estado do motor)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from backend.config import load_gemini_api_key
from backend.providers import discover_binary

_LAST_CPU_TOTAL = 0
_LAST_CPU_IDLE = 0


def _read_cpu_percent() -> float:
    """Calcula uso percentual de CPU via delta em /proc/stat."""
    global _LAST_CPU_TOTAL, _LAST_CPU_IDLE
    try:
        line = Path("/proc/stat").read_text(encoding="utf-8").splitlines()[0]
        parts = [int(x) for x in line.split()[1:]]
        idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
        total = sum(parts)
        if _LAST_CPU_TOTAL == 0:
            _LAST_CPU_TOTAL = total
            _LAST_CPU_IDLE = idle
            return 0.0
        delta_total = total - _LAST_CPU_TOTAL
        delta_idle = idle - _LAST_CPU_IDLE
        _LAST_CPU_TOTAL = total
        _LAST_CPU_IDLE = idle
        if delta_total <= 0:
            return 0.0
        usage = (1.0 - (delta_idle / delta_total)) * 100.0
        return round(max(0.0, min(100.0, usage)), 1)
    except Exception:
        return 0.0


def _read_memory_stats() -> dict[str, Any]:
    """Lê /proc/meminfo para calcular RAM usada e total em GB."""
    try:
        info: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            num = int(v.strip().split()[0])
            info[k.strip()] = num
        total_kb = info.get("MemTotal", 0)
        avail_kb = info.get("MemAvailable", info.get("MemFree", 0))
        used_kb = max(0, total_kb - avail_kb)
        pct = round((used_kb / total_kb) * 100.0, 1) if total_kb else 0.0
        return {
            "used_gb": round(used_kb / (1024 * 1024), 2),
            "total_gb": round(total_kb / (1024 * 1024), 2),
            "percent": pct,
        }
    except Exception:
        return {"used_gb": 0.0, "total_gb": 0.0, "percent": 0.0}


def detect_connections() -> dict[str, bool]:
    """Verifica disponibilidade real dos binários e credenciais locais."""
    return {
        "gemini-cli": discover_binary("gemini") is not None,
        "gemini_key": bool(load_gemini_api_key()),
        "agy": discover_binary("agy") is not None,
        "claude": discover_binary("claude") is not None,
        "codex": discover_binary("codex") is not None,
        "opencode": discover_binary("opencode") is not None,
        "ollama": discover_binary("ollama") is not None,
        "rtk": discover_binary("rtk") is not None,
        "sqlite3": discover_binary("sqlite3") is not None,
    }


def collect_telemetry(
    *,
    session_turns: int = 0,
    last_latency_ms: int | None = None,
    active_engine: str = "fallback-deterministic",
    token_usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Retorna snapshot completo de telemetria real OBSERVED."""
    mem = _read_memory_stats()
    conns = detect_connections()
    online_count = sum(1 for v in conns.values() if v)
    try:
        load_1m = round(os.getloadavg()[0], 2)
    except OSError:
        load_1m = 0.0

    return {
        "cpu_percent": _read_cpu_percent(),
        "memory": mem,
        "load_1m": load_1m,
        "connections": conns,
        "connections_online": online_count,
        "connections_total": len(conns),
        "session_turns": session_turns,
        "last_latency_ms": last_latency_ms,
        "active_engine": active_engine,
        "token_usage": token_usage or {},
    }

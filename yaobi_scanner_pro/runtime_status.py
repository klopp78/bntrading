from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict


def runtime_status_path() -> Path:
    return Path(
        os.environ.get(
            "YAOBI_RUNTIME_STATUS_FILE",
            "logs/runtime_status.json",
        )
    )


def write_runtime_status(payload: Dict[str, Any]) -> None:
    path = runtime_status_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    state = _load_raw_status()
    state.update(payload)
    state["updated_at"] = datetime.now(timezone.utc).isoformat()

    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(
        json.dumps(state, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    tmp_path.replace(path)


def load_runtime_status() -> Dict[str, Any]:
    state = _load_raw_status()
    interval = _env_int("YAOBI_SCAN_INTERVAL_SECONDS", 60)
    grace_seconds = max(45, interval * 2 + 30)
    updated_at = _parse_dt(state.get("updated_at"))
    is_fresh = False
    if updated_at is not None:
        is_fresh = datetime.now(timezone.utc) - updated_at <= timedelta(
            seconds=grace_seconds
        )

    process_type = str(state.get("process_type") or "signal_scanner")
    status = str(state.get("status") or "unknown")
    online = process_type == "signal_scanner" and status == "running" and is_fresh

    status_text = "离线"
    if online:
        status_text = "独立扫描在线"
    elif status == "error":
        status_text = "信号进程异常"
    elif status == "starting":
        status_text = "信号进程启动中"
    elif status == "stopped":
        status_text = "信号进程已停止"

    return {
        "online": online,
        "status": status,
        "status_text": status_text,
        "process_type": process_type,
        "updated_at": state.get("updated_at", ""),
        "started_at": state.get("started_at", ""),
        "last_scan_at": state.get("last_scan_at", ""),
        "last_error": state.get("last_error", ""),
        "pid": state.get("pid"),
        "scan_interval_seconds": interval,
        "last_result": state.get("last_result", {}),
    }


def _load_raw_status() -> Dict[str, Any]:
    path = runtime_status_path()
    if not path.exists():
        return {}

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}

    if not isinstance(data, dict):
        return {}
    return data


def _parse_dt(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from yaobi_scanner_pro.models import Decision, Opportunity


def record_closed_trade(
    *,
    symbol: str,
    side: str,
    closed_at: str,
    close_price: float,
    wall_price: float,
    reason: str,
    pnl_pct: float,
    open_score: float,
    opened_at: str,
) -> None:
    symbol = symbol.upper().strip()
    side = side.strip()
    if not symbol or side not in {Decision.LONG.value, Decision.SHORT.value}:
        return

    data = _load()
    records = data.setdefault("records", {})
    records[f"{symbol}:{side}"] = {
        "symbol": symbol,
        "side": side,
        "closed_at": closed_at or datetime.now(timezone.utc).isoformat(),
        "close_price": float(close_price or 0.0),
        "wall_price": float(wall_price or close_price or 0.0),
        "reason": reason,
        "pnl_pct": float(pnl_pct or 0.0),
        "open_score": float(open_score or 0.0),
        "opened_at": opened_at,
    }
    _save(data)


def signal_block_reason(
    opportunity: Opportunity,
    side: Decision,
    now: datetime | None = None,
) -> str:
    token = opportunity.token
    record = _load().get("records", {}).get(f"{token.symbol.upper()}:{side.value}")
    if not isinstance(record, dict):
        return ""

    closed_at = _parse_dt(record.get("closed_at"))
    if closed_at is None:
        return ""
    now = now or datetime.now(timezone.utc)
    age_seconds = (now.astimezone(timezone.utc) - closed_at).total_seconds()
    ttl_seconds = max(0.0, _env_float("YAOBI_SIGNAL_GRAVEYARD_HOURS", 4.0)) * 3600.0
    if age_seconds >= ttl_seconds:
        return ""

    wall = _safe_float(record.get("wall_price"), 0.0)
    if wall <= 0:
        wall = _safe_float(record.get("close_price"), 0.0)
    if wall <= 0:
        return ""

    price = token.ticker.price
    buffer_pct = _env_float("YAOBI_SIGNAL_GRAVEYARD_BREAK_BUFFER_BPS", 0.0) / 10_000.0
    score_premium = _env_float("YAOBI_SIGNAL_GRAVEYARD_SCORE_PREMIUM", 6.0)
    previous_score = _safe_float(record.get("open_score"), 0.0)
    pnl_pct = _safe_float(record.get("pnl_pct"), 0.0)

    if side == Decision.LONG:
        required = wall * (1.0 + buffer_pct)
        if price <= required:
            return f"graveyard_long_wall:{required:.8f}"
    else:
        required = wall * (1.0 - buffer_pct)
        if price >= required:
            return f"graveyard_short_wall:{required:.8f}"

    if pnl_pct <= 0 and previous_score > 0:
        required_score = previous_score + score_premium
        if token.score.final_score < required_score:
            return f"graveyard_score:{required_score:.2f}"

    return ""


def _path() -> Path:
    return Path(os.environ.get("YAOBI_SIGNAL_GRAVEYARD_FILE", "logs/signal_graveyard.json"))


def _load() -> Dict[str, Any]:
    path = _path()
    if not path.exists():
        return {"records": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"records": {}}
    if not isinstance(data, dict):
        return {"records": {}}
    if not isinstance(data.get("records"), dict):
        data["records"] = {}
    return data


def _save(data: Dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    tmp_path.replace(path)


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


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _safe_float(value: object, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default

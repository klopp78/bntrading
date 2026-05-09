from __future__ import annotations

import json
import os
from datetime import timezone
from pathlib import Path
from typing import Any, Dict, List

from yaobi_scanner_pro.models import Opportunity, ScanResult


def history_path() -> Path:
    return Path(os.environ.get("YAOBI_HISTORY_FILE", "logs/scan_history.json"))


def load_scan_history(limit: int | None = None) -> List[Dict[str, Any]]:
    path = history_path()
    if not path.exists():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(rows, list):
        return []
    return rows[-limit:] if limit else rows


def append_scan_history(result: ScanResult) -> None:
    path = history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = load_scan_history()
    rows.append(_serialize_scan(result))

    max_scans = _env_int("YAOBI_HISTORY_MAX_SCANS", 200)
    if len(rows) > max_scans:
        rows = rows[-max_scans:]

    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(
        json.dumps(rows, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    tmp_path.replace(path)


def symbol_history(
    symbol: str,
    rows: List[Dict[str, Any]] | None = None,
    limit: int = 20,
) -> List[Dict[str, Any]]:
    target = symbol.upper()
    source_rows = rows if rows is not None else load_scan_history()
    points: List[Dict[str, Any]] = []
    for row in source_rows:
        for item in row.get("opportunities", []):
            if str(item.get("symbol", "")).upper() != target:
                continue
            points.append(
                {
                    "time": row.get("generated_at_text") or row.get("generated_at"),
                    "price": _safe_float(item.get("price")),
                    "score_final": _safe_float(item.get("score", {}).get("final")),
                    "score_volume": _safe_float(item.get("score", {}).get("volume")),
                    "score_oi": _safe_float(item.get("score", {}).get("oi")),
                    "score_social": _safe_float(item.get("score", {}).get("social")),
                    "score_turnover": _safe_float(item.get("score", {}).get("turnover")),
                    "score_momentum": _safe_float(item.get("score", {}).get("momentum")),
                    "score_market_cap": _safe_float(item.get("score", {}).get("market_cap")),
                    "score_intraday": _safe_float(item.get("score", {}).get("intraday_position")),
                    "score_sentiment": _safe_float(item.get("score", {}).get("sentiment")),
                    "oi_change_pct": _safe_float(item.get("oi_change_pct")),
                    "large_order_net_inflow": _safe_float(
                        item.get("large_order_net_inflow")
                    ),
                    "heat_score": _safe_float(item.get("heat_score")),
                }
            )
            break
    return points[-limit:]


def previous_opportunity(
    symbol: str,
    rows: List[Dict[str, Any]],
    current_generated_at: str,
) -> Dict[str, Any] | None:
    target = symbol.upper()
    for row in reversed(rows):
        if row.get("generated_at") == current_generated_at:
            continue
        for item in row.get("opportunities", []):
            if str(item.get("symbol", "")).upper() == target:
                return item
    return None


def _serialize_scan(result: ScanResult) -> Dict[str, Any]:
    generated_utc = result.generated_at.astimezone(timezone.utc)
    generated_local = result.generated_at.astimezone()
    return {
        "generated_at": generated_utc.isoformat(),
        "generated_at_text": generated_local.strftime("%Y-%m-%d %H:%M:%S"),
        "candidate_count": result.candidate_count,
        "demon_count": result.demon_count,
        "opportunities": [
            _serialize_opportunity(opportunity)
            for opportunity in result.opportunities
        ],
    }


def _serialize_opportunity(opportunity: Opportunity) -> Dict[str, Any]:
    token = opportunity.token
    reasoning = opportunity.reasoning
    return {
        "symbol": token.symbol,
        "price": token.ticker.price,
        "price_change_24h": token.ticker.price_change_24h,
        "quote_volume_24h": token.ticker.quote_volume_24h,
        "volume_zscore": token.ticker.volume_zscore,
        "high_price_24h": token.ticker.high_price_24h,
        "low_price_24h": token.ticker.low_price_24h,
        "price_change_5m": token.ticker.price_change_5m,
        "price_change_15m": token.ticker.price_change_15m,
        "price_change_1h": token.ticker.price_change_1h,
        "recent_volume_ratio": token.ticker.recent_volume_ratio,
        "pullback_from_1h_high_pct": token.ticker.pullback_from_1h_high_pct,
        "rebound_from_1h_low_pct": token.ticker.rebound_from_1h_low_pct,
        "range_position_1h_pct": token.ticker.range_position_1h_pct,
        "last_candle_close_position_pct": token.ticker.last_candle_close_position_pct,
        "oi_change_pct": token.holding.oi_change_pct,
        "large_order_net_inflow": token.holding.large_order_net_inflow,
        "long_short_ratio": token.holding.long_short_ratio,
        "funding_rate": token.holding.funding_rate,
        "heat_score": token.sentiment.heat_score,
        "resonance_score": token.sentiment.resonance_score,
        "score": {
            "volume": token.score.volume_component,
            "oi": token.score.oi_component,
            "social": token.score.social_component,
            "turnover": token.score.turnover_component,
            "momentum": token.score.momentum_component,
            "market_cap": token.score.market_cap_component,
            "intraday_position": token.score.intraday_position_component,
            "sentiment": token.score.sentiment_component,
            "final": token.score.final_score,
        },
        "decision": reasoning.decision.value,
        "tags": [tag.value for tag in reasoning.tags],
        "insight": reasoning.insight,
        "risk_note": reasoning.risk_note,
        "keywords": token.sentiment.keywords,
        "source_breakdown": token.sentiment.source_breakdown,
        "analysis_source": reasoning.analysis_source,
        "analysis_model": reasoning.analysis_model,
    }


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _safe_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0

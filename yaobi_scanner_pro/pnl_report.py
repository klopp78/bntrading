from __future__ import annotations

import html
import math
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List
from zoneinfo import ZoneInfo

from yaobi_scanner_pro.config import ExecutionConfig
from yaobi_scanner_pro.execution import load_execution_state_summary_live
from yaobi_scanner_pro.models import Decision


async def build_today_pnl_report(
    *,
    state_file: str,
    config: ExecutionConfig,
    timezone_name: str,
) -> str:
    tz = _load_timezone(timezone_name)
    now = datetime.now(tz)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    summary = await load_execution_state_summary_live(
        state_file=state_file,
        config=config,
        page=1,
        page_size=200,
    )
    events = _events_for_today(summary.get("closed_records", []), day_start, tz)
    positions = _positions_for_today(summary.get("positions", []), day_start, tz)
    opened_events = _open_events_for_today(summary.get("last_event"), day_start, tz)

    opened_keys = {
        _trade_key(item)
        for item in [*events, *positions, *opened_events]
        if _trade_key(item)
    }
    realized_pnl = sum(_event_pnl(item) for item in events)
    floating_pnl = sum(_safe_float(item.get("unrealized_profit")) for item in positions)
    total_pnl = realized_pnl + floating_pnl

    closed_groups = _group_closed_events(events)
    wins = sum(1 for pnl in closed_groups.values() if pnl > 0)
    losses = sum(1 for pnl in closed_groups.values() if pnl < 0)
    closed_count = len(closed_groups)
    win_rate = wins / closed_count * 100 if closed_count else 0.0

    lines: List[str] = [
        "<b>今日开仓盈亏报告</b>",
        f"时间：<code>{html.escape(now.strftime('%Y-%m-%d %H:%M:%S %Z'))}</code>",
        "",
        (
            f"今日开仓：<code>{len(opened_keys)}</code> ｜ "
            f"已平仓：<code>{closed_count}</code> ｜ "
            f"持仓中：<code>{len(positions)}</code>"
        ),
        (
            f"已实现：<code>{_money(realized_pnl)}</code> ｜ "
            f"浮动：<code>{_money(floating_pnl)}</code> ｜ "
            f"合计：<code>{_money(total_pnl)}</code>"
        ),
        f"胜负：<code>{wins}胜/{losses}负</code> ｜ 胜率：<code>{win_rate:.1f}%</code>",
    ]

    if not opened_keys:
        lines.extend(["", "今日暂无开仓。"])
        return "\n".join(lines)

    if positions:
        lines.extend(["", "<b>持仓中</b>"])
        for index, item in enumerate(positions[:8], start=1):
            lines.extend(_render_open_position(index, item))

    if closed_groups:
        lines.extend(["", "<b>已平仓</b>"])
        for index, (key, pnl) in enumerate(list(closed_groups.items())[:8], start=1):
            sample = next(item for item in events if _trade_key(item) == key)
            lines.extend(_render_closed_trade(index, sample, pnl))

    risks = _risk_lines(positions)
    if risks:
        lines.extend(["", "<b>风险检查</b>", *risks])
    else:
        lines.extend(["", "<b>风险检查</b>", "当前持仓止损字段正常。"])

    return "\n".join(lines)


def _events_for_today(
    records: Any,
    day_start: datetime,
    tz: ZoneInfo,
) -> List[Dict[str, Any]]:
    if not isinstance(records, list):
        return []
    return [
        item
        for item in records
        if isinstance(item, dict)
        and item.get("status") in {"PARTIAL", "CLOSED"}
        and _is_today(item.get("opened_at"), day_start, tz)
    ]


def _positions_for_today(
    positions: Any,
    day_start: datetime,
    tz: ZoneInfo,
) -> List[Dict[str, Any]]:
    if not isinstance(positions, list):
        return []
    return [
        item
        for item in positions
        if isinstance(item, dict)
        and item.get("status") == "OPEN"
        and _is_today(item.get("opened_at"), day_start, tz)
    ]


def _open_events_for_today(
    last_event: Any,
    day_start: datetime,
    tz: ZoneInfo,
) -> List[Dict[str, Any]]:
    if not isinstance(last_event, dict):
        return []
    if last_event.get("status") != "OPEN":
        return []
    return [last_event] if _is_today(last_event.get("opened_at"), day_start, tz) else []


def _render_open_position(index: int, item: Dict[str, Any]) -> List[str]:
    symbol = html.escape(str(item.get("symbol", "")))
    side = html.escape(str(item.get("decision", item.get("side", ""))))
    entry = _safe_float(item.get("entry_price"))
    mark = _safe_float(item.get("mark_price") or item.get("close_price"))
    pnl = _safe_float(item.get("unrealized_profit"))
    pnl_pct = _safe_float(item.get("pnl_pct"))
    phase = html.escape(str(item.get("phase", "")) or "-")
    return [
        (
            f"{index}. <b>{symbol}</b> {side} ｜ "
            f"盈亏 <code>{_money(pnl)}</code> / <code>{pnl_pct:+.2f}%</code>"
        ),
        (
            f"   开仓 <code>{entry:.8g}</code> ｜ "
            f"现价 <code>{mark:.8g}</code> ｜ 状态 <code>{phase}</code>"
        ),
    ]


def _render_closed_trade(index: int, item: Dict[str, Any], pnl: float) -> List[str]:
    symbol = html.escape(str(item.get("symbol", "")))
    side = html.escape(str(item.get("side", "")))
    reason = html.escape(str(item.get("reason", "")) or "-")
    close_price = _safe_float(item.get("close_price"))
    return [
        (
            f"{index}. <b>{symbol}</b> {side} ｜ "
            f"盈亏 <code>{_money(pnl)}</code> ｜ 原因 <code>{reason}</code>"
        ),
        f"   平仓价 <code>{close_price:.8g}</code>",
    ]


def _risk_lines(positions: Iterable[Dict[str, Any]]) -> List[str]:
    risks: List[str] = []
    for item in positions:
        symbol = html.escape(str(item.get("symbol", "")))
        stop = _safe_float(item.get("stop_loss_price"))
        if stop <= 0:
            risks.append(f"- {symbol} 缺少止损价")
    return risks


def _group_closed_events(events: List[Dict[str, Any]]) -> Dict[str, float]:
    grouped: Dict[str, float] = {}
    for item in events:
        key = _trade_key(item)
        if not key:
            continue
        grouped[key] = grouped.get(key, 0.0) + _event_pnl(item)
    return grouped


def _event_pnl(item: Dict[str, Any]) -> float:
    qty = _safe_float(item.get("quantity"))
    entry = _safe_float(item.get("entry_price"))
    close = _safe_float(item.get("close_price"))
    if qty <= 0 or entry <= 0 or close <= 0:
        return 0.0
    side = str(item.get("side", ""))
    sign = -1.0 if side == Decision.SHORT.value else 1.0
    return qty * (close - entry) * sign


def _trade_key(item: Dict[str, Any]) -> str:
    symbol = str(item.get("symbol", "")).upper()
    side = str(item.get("side", item.get("decision", "")))
    opened_at = str(item.get("opened_at", ""))
    return f"{symbol}|{side}|{opened_at}" if symbol and opened_at else ""


def _is_today(value: Any, day_start: datetime, tz: ZoneInfo) -> bool:
    parsed = _parse_datetime(value)
    if parsed is None:
        return False
    local = parsed.astimezone(tz)
    return day_start <= local < day_start.replace(hour=23, minute=59, second=59, microsecond=999999)


def _parse_datetime(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _safe_float(value: Any) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return 0.0
    return result if math.isfinite(result) else 0.0


def _money(value: float) -> str:
    return f"{value:+.3f} USDT"


def _load_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo("UTC")

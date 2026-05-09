from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from yaobi_scanner_pro.graveyard import signal_block_reason
from yaobi_scanner_pro.models import Decision, LogicTag, Opportunity, ScanResult


@dataclass(frozen=True)
class TradeSignal:
    """可推送的开仓级信号。

    这里不会自动下单，只把“观察结论”进一步过滤成可以人工执行的
    条件单方案。
    """

    opportunity: Opportunity
    side: Decision
    trigger: str
    invalidation: str
    risk_plan: str
    reason: str


def build_trade_signals(result: ScanResult) -> List[TradeSignal]:
    """从 Top 队列中筛出真正可推送的开仓信号。"""

    signals: List[TradeSignal] = []
    for opportunity in result.opportunities:
        signal = _build_signal(opportunity, result.generated_at)
        if signal is not None:
            signals.append(signal)
    return signals


def select_pushable_signals(result: ScanResult) -> List[TradeSignal]:
    """应用全局与单币冷却，避免同一信号反复刷屏。"""

    candidates = build_trade_signals(result)
    if not candidates:
        return []

    state = _load_state()
    now = result.generated_at.astimezone(timezone.utc)
    global_cooldown = _env_int("YAOBI_SIGNAL_GLOBAL_COOLDOWN_SECONDS", 300)
    symbol_cooldown = _env_int("YAOBI_SIGNAL_SYMBOL_COOLDOWN_SECONDS", 1800)

    global_last = _parse_dt(state.get("global_last_sent_at"))
    if global_last and (now - global_last).total_seconds() < global_cooldown:
        return []

    selected: List[TradeSignal] = []
    sent_by_key = state.setdefault("signals", {})
    for signal in candidates:
        key = _signal_key(signal)
        last_sent = _parse_dt(sent_by_key.get(key))
        if last_sent and (now - last_sent).total_seconds() < symbol_cooldown:
            continue
        selected.append(signal)
        if len(selected) >= _env_int("YAOBI_SIGNAL_MAX_PER_PUSH", 2):
            break

    if not selected:
        return []

    return selected


def mark_signals_sent(
    signals: List[TradeSignal],
    sent_at: datetime,
) -> None:
    if not signals:
        return

    state = _load_state()
    sent_by_key = state.setdefault("signals", {})
    if not isinstance(sent_by_key, dict):
        sent_by_key = {}
        state["signals"] = sent_by_key

    timestamp = sent_at.astimezone(timezone.utc).isoformat()
    state["global_last_sent_at"] = timestamp
    for signal in signals:
        sent_by_key[_signal_key(signal)] = timestamp
    _save_state(state)


def _build_signal(
    opportunity: Opportunity,
    generated_at: datetime | None = None,
) -> TradeSignal | None:
    token = opportunity.token
    reasoning = opportunity.reasoning

    if reasoning.decision == Decision.LONG and _passes_long_gate(opportunity):
        if signal_block_reason(opportunity, Decision.LONG, generated_at):
            return None
        return TradeSignal(
            opportunity=opportunity,
            side=Decision.LONG,
            trigger="突破最近 5m 高点，或回踩不破后再次放量。",
            invalidation="15m 转跌、跌破 1h 结构低位，或 OI 连续回落。",
            risk_plan="单笔账户风险 0.3%-0.5%，采用动态空间止损、两段止盈和尾仓动量保护，不市价追高。",
            reason=(
                f"评分 {token.score.final_score:.0f}，换手/持仓/社交同时通过，"
                f"5m {token.ticker.price_change_5m:+.2f}%，"
                f"15m {token.ticker.price_change_15m:+.2f}%。"
            ),
        )

    if reasoning.decision == Decision.SHORT and _passes_short_gate(opportunity):
        if signal_block_reason(opportunity, Decision.SHORT, generated_at):
            return None
        return TradeSignal(
            opportunity=opportunity,
            side=Decision.SHORT,
            trigger="跌破最近 5m 低点并放量，或反抽失败后再进。",
            invalidation="重新站回 1h 区间上沿，或大单净流入明显转正。",
            risk_plan="单笔账户风险 0.3%-0.5%，采用动态空间止损、两段止盈和尾仓动量保护，不在低位急跌后追空。",
            reason=(
                f"评分 {token.score.final_score:.0f}，高位回落/拥挤风险通过，"
                f"1h 高点回撤 {token.ticker.pullback_from_1h_high_pct:.1f}%。"
            ),
        )

    return None


def _passes_long_gate(opportunity: Opportunity) -> bool:
    token = opportunity.token
    tags = set(opportunity.reasoning.tags)
    min_score = _env_float("YAOBI_SIGNAL_MIN_LONG_SCORE", 60.0)

    if token.score.final_score < min_score:
        return False
    if token.holding.large_order_net_inflow <= 0 or token.holding.oi_change_pct <= 0:
        return False
    if not _fresh_long_activation(opportunity):
        return False
    if LogicTag.BLOWOFF_REVERSAL in tags and (
        token.ticker.price_change_5m <= 0
        or token.ticker.price_change_15m <= 0
        or token.ticker.pullback_from_1h_high_pct >= 5
    ):
        return False
    if LogicTag.CROWDING_RISK in tags and (
        token.holding.long_short_ratio >= 1.8
        or token.holding.funding_rate >= 0.0008
        or (
            token.ticker.price_change_5m <= 0
            and token.ticker.price_change_15m <= 0
        )
    ):
        return False
    if token.score.volume_component < 58 or token.score.social_component < 50:
        return False
    if token.score.momentum_component < 42 and token.ticker.price_change_15m < 0:
        return False
    if (
        token.score.oi_component < 35
        and token.holding.large_order_net_inflow <= 0
        and token.holding.oi_change_pct <= 0
    ):
        return False
    if token.ticker.price_change_5m <= -2.2 or token.ticker.price_change_15m <= -4.5:
        return False
    if token.ticker.pullback_from_1h_high_pct >= 15:
        return False
    if _is_short_term_chase_blocked(opportunity, Decision.LONG):
        return False
    return True


def _passes_short_gate(opportunity: Opportunity) -> bool:
    token = opportunity.token
    tags = set(opportunity.reasoning.tags)
    min_score = _env_float("YAOBI_SIGNAL_MIN_SHORT_SCORE", 60.0)

    if token.score.final_score < min_score:
        return False
    if not _fresh_short_activation(opportunity):
        return False
    if LogicTag.LOW_BASE_REBOUND in tags:
        return False

    has_short_structure = (
        LogicTag.BLOWOFF_REVERSAL in tags
        or LogicTag.CROWDING_RISK in tags
        or token.holding.long_short_ratio >= 1.8
        or token.holding.funding_rate >= 0.0008
    )
    if not has_short_structure:
        return False

    has_price_confirm = (
        token.ticker.price_change_5m <= 0
        or token.ticker.price_change_15m <= -0.8
        or token.ticker.pullback_from_1h_high_pct >= 10
    )
    if not has_price_confirm:
        return False

    if token.ticker.rebound_from_1h_low_pct >= 8 and token.ticker.price_change_15m > 0:
        return False
    if _is_short_term_chase_blocked(opportunity, Decision.SHORT):
        return False

    return True


def _is_short_term_chase_blocked(
    opportunity: Opportunity,
    side: Decision,
) -> bool:
    ticker = opportunity.token.ticker
    if side == Decision.LONG:
        range_top = _env_float("YAOBI_FOMO_LONG_RANGE_1H_MIN", 92.0)
        fast_5m = _env_float("YAOBI_FOMO_LONG_5M_MAX", 2.0)
        fast_15m = _env_float("YAOBI_FOMO_LONG_15M_MAX", 4.5)
        high_pullback = _env_float("YAOBI_FOMO_LONG_HIGH_PULLBACK_MAX", 0.5)
        high_5m = _env_float("YAOBI_FOMO_LONG_HIGH_5M_MIN", 0.8)
        return (
            ticker.range_position_1h_pct >= range_top
            and (
                ticker.price_change_5m >= fast_5m
                or ticker.price_change_15m >= fast_15m
            )
        ) or (
            ticker.pullback_from_1h_high_pct <= high_pullback
            and ticker.price_change_5m >= high_5m
        )

    if side == Decision.SHORT:
        range_floor = _env_float("YAOBI_FOMO_SHORT_RANGE_1H_MAX", 8.0)
        fast_5m = _env_float("YAOBI_FOMO_SHORT_5M_MIN", -2.0)
        fast_15m = _env_float("YAOBI_FOMO_SHORT_15M_MIN", -4.5)
        low_rebound = _env_float("YAOBI_FOMO_SHORT_LOW_REBOUND_MAX", 0.5)
        low_5m = _env_float("YAOBI_FOMO_SHORT_LOW_5M_MAX", -0.8)
        return (
            ticker.range_position_1h_pct <= range_floor
            and (
                ticker.price_change_5m <= fast_5m
                or ticker.price_change_15m <= fast_15m
            )
        ) or (
            ticker.rebound_from_1h_low_pct <= low_rebound
            and ticker.price_change_5m <= low_5m
        )

    return False


def _fresh_long_activation(opportunity: Opportunity) -> bool:
    token = opportunity.token
    ticker = token.ticker
    holding = token.holding
    if _is_sideways(ticker):
        return False
    has_price_impulse = (
        (ticker.price_change_5m >= 0.25 and ticker.price_change_15m >= 0.35)
        or ticker.price_change_15m >= 1.0
        or (
            ticker.price_change_1h >= 2.0
            and ticker.range_position_1h_pct >= 60
        )
    )
    has_volume = ticker.recent_volume_ratio >= 1.05 or token.score.volume_component >= 55
    has_flow = holding.oi_change_pct > 0 or holding.large_order_net_inflow > 0
    not_late_chase = not (
        ticker.price_change_24h >= 45
        and ticker.price_change_15m <= 0.8
    )
    return has_price_impulse and has_volume and has_flow and not_late_chase


def _fresh_short_activation(opportunity: Opportunity) -> bool:
    token = opportunity.token
    ticker = token.ticker
    holding = token.holding
    if _is_sideways(ticker):
        return False
    has_price_impulse = (
        (ticker.price_change_5m <= -0.25 and ticker.price_change_15m <= -0.35)
        or ticker.price_change_15m <= -1.0
        or (
            ticker.price_change_1h <= -2.0
            and ticker.range_position_1h_pct <= 40
        )
    )
    has_volume = ticker.recent_volume_ratio >= 1.05 or token.score.volume_component >= 55
    has_flow = holding.oi_change_pct < 0 or holding.large_order_net_inflow < 0
    not_late_dump = not (
        ticker.price_change_24h <= -45
        and ticker.price_change_15m >= -0.8
    )
    return has_price_impulse and has_volume and has_flow and not_late_dump


def _is_sideways(ticker: Any) -> bool:
    return (
        abs(ticker.price_change_5m) < 0.35
        and abs(ticker.price_change_15m) < 0.6
        and abs(ticker.price_change_1h) < 1.2
    )


def _signal_key(signal: TradeSignal) -> str:
    return f"{signal.opportunity.token.symbol}:{signal.side.value}"


def _state_path() -> Path:
    return Path(os.environ.get("YAOBI_SIGNAL_STATE_FILE", "logs/signal_state.json"))


def _load_state() -> Dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return {"signals": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"signals": {}}
    if not isinstance(data, dict):
        return {"signals": {}}
    if not isinstance(data.get("signals"), dict):
        data["signals"] = {}
    return data


def _save_state(state: Dict[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(
        json.dumps(state, ensure_ascii=False, separators=(",", ":")),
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


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return default

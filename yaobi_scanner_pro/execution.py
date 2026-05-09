from __future__ import annotations

import hashlib
import hmac
import json
import logging
import asyncio
import math
import os
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN, ROUND_UP
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import urlencode

import aiohttp

from yaobi_scanner_pro.config import ExecutionConfig
from yaobi_scanner_pro.exchange import fetch_binance_futures_tradable_symbols
from yaobi_scanner_pro.graveyard import record_closed_trade
from yaobi_scanner_pro.models import (
    Decision,
    LogicTag,
    MarketTicker,
    Opportunity,
    ScanResult,
)
from yaobi_scanner_pro.signal_engine import TradeSignal, build_trade_signals


logger = logging.getLogger(__name__)

_TREND_PROFILE = {
    "name": "trend",
    "min_space_pct": 2.5,
    "max_space_pct": 3.2,
    "tp1_r": 2.5,
    "tp2_r": 5.0,
    "tp1_fraction": 0.25,
    "tp2_fraction": 0.25,
    "tp1_stop_r": 0.8,
    "tp2_stop_r": 1.5,
    "trail_ratio": 0.20,
}
_STANDARD_PROFILE = {
    "name": "standard",
    "min_space_pct": 2.0,
    "max_space_pct": 2.6,
    "tp1_r": 1.8,
    "tp2_r": 4.0,
    "tp1_fraction": 0.25,
    "tp2_fraction": 0.25,
    "tp1_stop_r": 0.5,
    "tp2_stop_r": 1.5,
    "trail_ratio": 0.20,
}
_CROWDED_PROFILE = {
    "name": "crowded",
    "min_space_pct": 2.0,
    "max_space_pct": 3.5,
    "tp1_r": 3.0,
    "tp2_r": 6.0,
    "tp1_fraction": 0.25,
    "tp2_fraction": 0.25,
    "tp1_stop_r": 0.8,
    "tp2_stop_r": 1.5,
    "trail_ratio": 0.20,
}


@dataclass(frozen=True)
class ExecutionRecord:
    symbol: str
    side: str
    status: str
    mode: str
    reason: str
    quantity: float
    entry_price: float
    stop_loss_price: float
    take_profit_price: float
    opened_at: str
    timestamp: str = ""
    closed_at: str = ""
    close_price: float = 0.0
    pnl_pct: float = 0.0
    order_id: str = ""
    remaining_quantity: float = 0.0
    strategy: str = ""
    phase: str = ""
    open_score: float = 0.0
    peak_price: float = 0.0
    trough_price: float = 0.0
    reentry_wall_price: float = 0.0
    audit_tag: str = ""


class ExecutionEngine:
    async def process_scan(
        self,
        result: ScanResult,
        tickers: List[MarketTicker],
    ) -> set[str]:
        return set()

    async def process_positions_once(self) -> None:
        return None

    async def close(self) -> None:
        return None


class NullExecutionEngine(ExecutionEngine):
    pass


class BinanceFuturesExecutionEngine(ExecutionEngine):
    def __init__(self, config: ExecutionConfig) -> None:
        self._config = config
        self._session: aiohttp.ClientSession | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._exchange_info_cache: Dict[str, Dict[str, float]] = {}
        self._time_offset_ms = 0
        self._require_exchange_protection = _env_bool("YAOBI_REQUIRE_EXCHANGE_PROTECTION", True)
        self._momentum_trim_fraction = _clamp(
            _env_float("YAOBI_MOMENTUM_TRIM_FRACTION", 0.25),
            0.1,
            0.9,
        )
        self._momentum_exit_warning_threshold = max(
            1,
            _env_int("YAOBI_MOMENTUM_EXIT_WARNING_THRESHOLD", 3),
        )
        self._momentum_exit_high_score = _clamp(
            _env_float("YAOBI_MOMENTUM_EXIT_HIGH_SCORE", 75.0),
            0.0,
            100.0,
        )
        self._momentum_exit_high_score_warning_threshold = max(
            self._momentum_exit_warning_threshold,
            _env_int("YAOBI_MOMENTUM_EXIT_WARNING_THRESHOLD_HIGH_SCORE", 4),
        )
        self._momentum_exit_oi_drop_ratio = _clamp(
            _env_float("YAOBI_MOMENTUM_EXIT_OI_DROP_RATIO", 0.35),
            0.0,
            0.95,
        )
        self._momentum_trim_oi_drop_ratio = _clamp(
            _env_float("YAOBI_MOMENTUM_TRIM_OI_DROP_RATIO", 0.35),
            0.0,
            0.95,
        )
        self._momentum_exit_require_price_oi_confirm = _env_bool(
            "YAOBI_MOMENTUM_EXIT_REQUIRE_PRICE_OI_CONFIRM",
            True,
        )
        self._momentum_trim_require_price_oi_confirm = _env_bool(
            "YAOBI_MOMENTUM_TRIM_REQUIRE_PRICE_OI_CONFIRM",
            True,
        )
        self._tp1_stop_min_gap_bps = _clamp(
            _env_float("YAOBI_TP1_STOP_MIN_GAP_BPS", 8.0),
            2.0,
            80.0,
        )
        self._stop_confirm_seconds = max(
            0,
            _env_int("YAOBI_EXECUTION_STOP_CONFIRM_SECONDS", 60),
        )
        self._min_stop_distance_pct = _clamp(
            _env_float("YAOBI_EXECUTION_MIN_STOP_DISTANCE_PCT", 1.5),
            0.0,
            10.0,
        )
        self._reentry_wall_buffer_bps = _clamp(
            _env_float("YAOBI_REENTRY_WALL_BUFFER_BPS", 0.0),
            0.0,
            200.0,
        )
        self._exchange_emergency_stop_extra_pct = _clamp(
            _env_float("YAOBI_EXCHANGE_EMERGENCY_STOP_EXTRA_PCT", 1.0),
            0.0,
            10.0,
        )
        self._place_exchange_take_profit = _env_bool(
            "YAOBI_PLACE_EXCHANGE_TAKE_PROFIT",
            False,
        )

    async def process_scan(
        self,
        result: ScanResult,
        tickers: List[MarketTicker],
    ) -> set[str]:
        state = _load_state(self._config.state_file)
        state["environment"] = self._config.environment
        state["mode"] = (
            "test_order" if self._config.use_test_order else self._config.environment
        )
        opened_symbols: set[str] = set()
        ticker_by_symbol = {ticker.symbol: ticker for ticker in tickers}
        opportunity_by_symbol = {
            opportunity.token.symbol: opportunity for opportunity in result.opportunities
        }

        await self._sync_positions_with_exchange(
            state=state,
            ticker_by_symbol=ticker_by_symbol,
            events=state.setdefault("events", []),
        )
        await self._update_open_positions(
            state,
            ticker_by_symbol,
            opportunity_by_symbol,
        )

        signals = build_trade_signals(result)
        supported_symbols: set[str] | None = None
        try:
            supported_symbols = await fetch_binance_futures_tradable_symbols(
                base_url=self._config.base_url,
            )
        except Exception as exc:
            logger.warning(
                "Execution tradable symbol precheck unavailable; proceeding without symbol gate: %s",
                exc,
            )
        open_positions = {
            symbol: payload
            for symbol, payload in state.get("positions", {}).items()
            if payload.get("status") == "OPEN"
        }
        for signal in signals:
            symbol = signal.opportunity.token.symbol.upper()
            if supported_symbols is not None and symbol not in supported_symbols:
                logger.info(
                    "Execution skipped: unsupported Binance futures symbol (%s)",
                    symbol,
                )
                continue

            if len(open_positions) >= self._config.max_open_positions:
                logger.info(
                    "Execution skipped: max_open_positions reached (%s), pending_signal=%s",
                    self._config.max_open_positions,
                    symbol,
                )
                break

            if symbol in open_positions:
                logger.info(
                    "Execution skipped: symbol already open (%s)",
                    symbol,
                )
                continue

            if not _execution_cooldown_passed(state, signal, self._config):
                logger.info(
                    "Execution skipped: symbol cooldown active (%s)",
                    symbol,
                )
                continue
            ticker = ticker_by_symbol.get(symbol)
            if ticker is None or ticker.price <= 0:
                continue
            allowed, block_reason = self._allow_symbol_reentry(
                state=state,
                symbol=symbol,
                side=signal.side,
                current_price=ticker.price,
            )
            if not allowed:
                logger.info(
                    "Execution skipped: symbol risk gate active (%s) reason=%s",
                    symbol,
                    block_reason,
                )
                continue

            try:
                created = await self._open_position(signal, ticker, state)
            except Exception as exc:
                logger.error(
                    "Execution open skipped for %s: %s",
                    signal.opportunity.token.symbol,
                    exc,
                )
                continue
            if created is None:
                continue
            open_positions[created["symbol"]] = created
            opened_symbols.add(str(created["symbol"]).upper())

        _trim_events(state)
        _save_state(self._config.state_file, state)
        return opened_symbols

    async def process_positions_once(self) -> None:
        state = _load_state(self._config.state_file)
        state["environment"] = self._config.environment
        state["mode"] = (
            "test_order" if self._config.use_test_order else self._config.environment
        )
        open_positions = {
            str(symbol).upper(): payload
            for symbol, payload in state.get("positions", {}).items()
            if isinstance(payload, dict) and payload.get("status") == "OPEN"
        }
        if not open_positions:
            return

        ticker_by_symbol = await self._fetch_position_tickers(open_positions)
        if not ticker_by_symbol:
            logger.warning("Execution position monitor skipped: no live prices for open positions.")
            return

        await self._sync_positions_with_exchange(
            state=state,
            ticker_by_symbol=ticker_by_symbol,
            events=state.setdefault("events", []),
        )
        await self._update_open_positions(
            state=state,
            ticker_by_symbol=ticker_by_symbol,
            opportunity_by_symbol={},
        )
        _trim_events(state)
        _save_state(self._config.state_file, state)

    async def _fetch_position_tickers(
        self,
        open_positions: Mapping[str, Dict[str, Any]],
    ) -> Dict[str, MarketTicker]:
        details = await self.fetch_exchange_open_positions_detail()
        by_symbol = {str(item.get("symbol", "")).upper(): item for item in details}
        tickers: Dict[str, MarketTicker] = {}
        now = datetime.now(timezone.utc)
        for symbol, position in open_positions.items():
            detail = by_symbol.get(symbol)
            price = _safe_finite_float(
                detail.get("mark_price") if detail is not None else None,
                0.0,
            )
            if price <= 0:
                price = _safe_finite_float(position.get("entry_price"), 0.0)
            if price <= 0:
                continue
            previous_peak = _safe_finite_float(position.get("peak_price"), price)
            previous_trough = _safe_finite_float(position.get("trough_price"), price)
            tickers[symbol] = MarketTicker(
                symbol=symbol,
                price=price,
                price_change_24h=0.0,
                quote_volume_24h=0.0,
                volume_zscore=0.0,
                high_price_24h=max(price, previous_peak),
                low_price_24h=min(price, previous_trough),
                updated_at=now,
            )
        return tickers

    async def _sync_positions_with_exchange(
        self,
        state: Dict[str, Any],
        ticker_by_symbol: Mapping[str, MarketTicker],
        events: List[Dict[str, Any]],
    ) -> None:
        positions = state.setdefault("positions", {})
        open_symbols = [
            symbol
            for symbol, payload in positions.items()
            if payload.get("status") == "OPEN"
        ]
        if not open_symbols or self._config.use_test_order:
            return

        exchange_positions = await self._fetch_exchange_positions()
        closed_symbols: List[str] = []
        for symbol in open_symbols:
            local_position = positions.get(symbol)
            if not local_position:
                continue

            actual_qty = abs(float(exchange_positions.get(symbol, 0.0)))
            local_qty = float(local_position.get("quantity", 0.0))
            filters = await self._symbol_filters(symbol)
            min_qty = float(filters.get("min_qty", 0.0))
            tolerance = max(min_qty * 0.5, 1e-8)

            if actual_qty <= tolerance:
                await self._mark_position_synced_closed(
                    position=local_position,
                    current_price=float(
                        ticker_by_symbol.get(symbol).price
                        if ticker_by_symbol.get(symbol) is not None
                        else local_position.get("entry_price", 0.0)
                    ),
                    reason="exchange_sync_close",
                    events=events,
                )
                closed_symbols.append(symbol)
                continue

            if abs(actual_qty - local_qty) <= tolerance:
                continue

            if actual_qty < local_qty:
                self._mark_position_synced_partial(
                    position=local_position,
                    actual_quantity=actual_qty,
                    current_price=float(
                        ticker_by_symbol.get(symbol).price
                        if ticker_by_symbol.get(symbol) is not None
                        else local_position.get("entry_price", 0.0)
                    ),
                    reason="exchange_sync_partial",
                    events=events,
                )
                continue

            local_position["quantity"] = round(actual_qty, 8)
            local_position["remaining_quantity"] = round(actual_qty, 8)

        for symbol in closed_symbols:
            positions.pop(symbol, None)

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()

    async def _open_position(
        self,
        signal: TradeSignal,
        ticker: MarketTicker,
        state: Dict[str, Any],
    ) -> Dict[str, Any] | None:
        symbol = signal.opportunity.token.symbol
        side = "BUY" if signal.side == Decision.LONG else "SELL"
        quantity = await self._calculate_order_quantity(symbol, ticker.price)
        if quantity <= 0:
            logger.warning("Execution skipped for %s: quantity resolved to zero.", symbol)
            return None

        opened_at = datetime.now(timezone.utc).isoformat()
        entry_price = ticker.price
        order_id = ""
        mode = "test_order" if self._config.use_test_order else self._config.environment
        reason = "validated"

        if self._config.use_test_order:
            await self._signed_request(
                "POST",
                "/fapi/v1/order/test",
                {
                    "symbol": symbol,
                    "side": side,
                    "type": "MARKET",
                    "quantity": _format_decimal(quantity),
                    "newOrderRespType": "RESULT",
                },
            )
        else:
            await self._prepare_symbol(symbol)
            response = await self._signed_request(
                "POST",
                "/fapi/v1/order",
                {
                    "symbol": symbol,
                    "side": side,
                    "type": "MARKET",
                    "quantity": _format_decimal(quantity),
                    "newOrderRespType": "RESULT",
                },
            )
            reason = "opened"
            order_id = str(response.get("orderId", ""))
            average_price = float(response.get("avgPrice") or 0.0)
            if average_price > 0:
                entry_price = average_price

        risk_state = _build_dynamic_risk_state(signal, entry_price)
        stop_loss_price = risk_state["stop_loss_price"]
        take_profit_price = risk_state["next_take_profit_price"]
        exchange_stop_order_id = ""
        exchange_tp_order_id = ""
        protection_error = ""
        if not self._config.use_test_order:
            try:
                emergency_stop_price = _exchange_emergency_stop_price(
                    decision=signal.side,
                    entry_price=entry_price,
                    logical_stop_price=stop_loss_price,
                    extra_pct=self._exchange_emergency_stop_extra_pct,
                )
                (
                    exchange_stop_order_id,
                    exchange_tp_order_id,
                ) = await self._place_protection_orders(
                    symbol=symbol,
                    decision=signal.side,
                    entry_price=entry_price,
                    stop_loss_price=emergency_stop_price,
                    take_profit_price=take_profit_price,
                )
            except Exception as exc:
                logger.warning(
                    "Execution protection placement failed for %s: %s",
                    symbol,
                    exc,
                )
                protection_error = str(exc)
            if self._require_exchange_protection and not exchange_stop_order_id:
                await self._force_flat_unprotected_position(
                    symbol=symbol,
                    side=side,
                    quantity=quantity,
                )
                logger.error(
                    "Execution aborted for %s: missing exchange protection stop=%s tp=%s error=%s",
                    symbol,
                    bool(exchange_stop_order_id),
                    bool(exchange_tp_order_id),
                    protection_error or "n/a",
                )
                return None
        position = {
            "symbol": symbol,
            "decision": signal.side.value,
            "side": side,
            "status": "OPEN",
            "quantity": quantity,
            "initial_quantity": quantity,
            "remaining_quantity": quantity,
            "entry_price": entry_price,
            "stop_loss_price": stop_loss_price,
            "take_profit_price": take_profit_price,
            "tp1_price": risk_state["tp1_price"],
            "tp2_price": risk_state["tp2_price"],
            "tp1_stop_price": risk_state["tp1_stop_price"],
            "tp2_stop_price": risk_state["tp2_stop_price"],
            "tp1_fraction": risk_state["tp1_fraction"],
            "tp2_fraction": risk_state["tp2_fraction"],
            "tp1_hit": False,
            "tp2_hit": False,
            "break_even_price": risk_state["break_even_price"],
            "trail_ratio": risk_state["trail_ratio"],
            "trail_active": False,
            "strategy": "dynamic_space_momentum",
            "risk_profile": risk_state["profile"],
            "risk_space_pct": risk_state["space_pct"],
            "phase": "stage_1",
            "peak_price": entry_price,
            "trough_price": entry_price,
            "stop_breach_since": "",
            "heat_peak": signal.opportunity.token.sentiment.heat_score,
            "heat_floor": signal.opportunity.token.sentiment.heat_score,
            "oi_peak": signal.opportunity.token.score.oi_component,
            "oi_floor": signal.opportunity.token.score.oi_component,
            "momentum_trim_done": False,
            "opened_at": opened_at,
            "trigger": signal.trigger,
            "invalidation": signal.invalidation,
            "risk_plan": risk_state["risk_plan"],
            "exchange_stop_order_id": exchange_stop_order_id,
            "exchange_tp_order_id": exchange_tp_order_id,
            "mode": mode,
            "order_id": order_id,
            "open_score": round(
                float(signal.opportunity.token.score.final_score),
                2,
            ),
        }
        state.setdefault("positions", {})[symbol] = position
        state.setdefault("last_opened_at", {})[_signal_key(signal)] = opened_at
        _append_execution_event(
            events=state.setdefault("events", []),
            symbol=symbol,
            side=signal.side.value,
            status="OPEN",
            mode=mode,
            reason=reason,
            quantity=quantity,
            entry_price=entry_price,
            stop_loss_price=stop_loss_price,
            take_profit_price=take_profit_price,
            opened_at=opened_at,
            order_id=order_id,
            remaining_quantity=quantity,
            strategy="dynamic_space_momentum",
            phase="stage_1",
            open_score=round(
                float(signal.opportunity.token.score.final_score),
                2,
            ),
        )
        logger.info(
            "Execution %s created for %s side=%s qty=%s entry=%s",
            reason,
            symbol,
            signal.side.value,
            quantity,
            entry_price,
        )
        return position

    async def _update_open_positions(
        self,
        state: Dict[str, Any],
        ticker_by_symbol: Mapping[str, MarketTicker],
        opportunity_by_symbol: Mapping[str, Opportunity],
    ) -> None:
        positions = state.setdefault("positions", {})
        events = state.setdefault("events", [])
        closed_symbols: List[str] = []

        for symbol, position in list(positions.items()):
            if position.get("status") != "OPEN":
                continue

            ticker = ticker_by_symbol.get(symbol)
            if ticker is None or ticker.price <= 0:
                continue

            opportunity = opportunity_by_symbol.get(symbol)
            if position.get("strategy") != "dynamic_space_momentum":
                _bootstrap_legacy_position(position, ticker, opportunity)

            self._refresh_position_context(position, ticker, opportunity)

            fully_closed = await self._handle_stage_targets(
                position=position,
                current_price=ticker.price,
                state=state,
                events=events,
            )
            if fully_closed:
                closed_symbols.append(symbol)
                continue

            self._update_trailing_stop(position, ticker.price)

            momentum_warnings = _momentum_warning_count(position, ticker, opportunity)
            momentum_exit_threshold = _momentum_exit_threshold(
                position=position,
                base_threshold=self._momentum_exit_warning_threshold,
                high_score=float(self._momentum_exit_high_score),
                high_score_threshold=self._momentum_exit_high_score_warning_threshold,
            )
            momentum_exit_price_oi_confirmed = _momentum_exit_price_oi_confirmed(
                position=position,
                ticker=ticker,
                opportunity=opportunity,
                oi_drop_ratio=self._momentum_exit_oi_drop_ratio,
            )
            momentum_trim_price_oi_confirmed = _momentum_exit_price_oi_confirmed(
                position=position,
                ticker=ticker,
                opportunity=opportunity,
                oi_drop_ratio=self._momentum_trim_oi_drop_ratio,
            )
            if (
                momentum_warnings >= momentum_exit_threshold
                and position.get("trail_active", False)
                and (
                    not self._momentum_exit_require_price_oi_confirm
                    or momentum_exit_price_oi_confirmed
                )
            ):
                fully_closed = await self._close_position_quantity(
                    position=position,
                    close_quantity=float(position.get("quantity", 0.0)),
                    current_price=ticker.price,
                    reason="momentum_exit",
                    status="CLOSED",
                    events=events,
                )
                if fully_closed:
                    closed_symbols.append(symbol)
                    continue
            elif (
                momentum_warnings >= momentum_exit_threshold
                and position.get("trail_active", False)
                and self._momentum_exit_require_price_oi_confirm
                and not momentum_exit_price_oi_confirmed
            ):
                logger.info(
                    "Execution momentum_exit gated for %s: warning=%s threshold=%s",
                    symbol,
                    momentum_warnings,
                    momentum_exit_threshold,
                )
            elif (
                momentum_warnings >= 2
                and position.get("tp1_hit", False)
                and not position.get("momentum_trim_done", False)
                and _position_pnl_pct(
                    str(position.get("decision", "")),
                    float(position.get("entry_price", 0.0)),
                    ticker.price,
            ) > 0
                and (
                    not self._momentum_trim_require_price_oi_confirm
                    or momentum_trim_price_oi_confirmed
                )
            ):
                fully_closed = await self._close_position_fraction(
                    position=position,
                    fraction=self._momentum_trim_fraction,
                    current_price=ticker.price,
                    reason="momentum_trim",
                    events=events,
                )
                position["momentum_trim_done"] = True
                self._tighten_stop_after_momentum_trim(position)
                self._enforce_min_stop_distance(position, ticker.price)
                if fully_closed:
                    closed_symbols.append(symbol)
                    continue
            elif (
                momentum_warnings >= 2
                and position.get("tp1_hit", False)
                and not position.get("momentum_trim_done", False)
                and self._momentum_trim_require_price_oi_confirm
                and not momentum_trim_price_oi_confirmed
            ):
                logger.info(
                    "Execution momentum_trim gated for %s: warning=%s",
                    symbol,
                    momentum_warnings,
                )

            if self._stop_confirmed(position, ticker.price):
                fully_closed = await self._close_position_quantity(
                    position=position,
                    close_quantity=float(position.get("quantity", 0.0)),
                    current_price=ticker.price,
                    reason="stop_loss",
                    status="CLOSED",
                    events=events,
                )
                if fully_closed:
                    closed_symbols.append(symbol)
                    continue

            await self._ensure_exchange_stop_order(position)

        for symbol in closed_symbols:
            positions.pop(symbol, None)

    async def _handle_stage_targets(
        self,
        position: Dict[str, Any],
        current_price: float,
        state: Dict[str, Any],
        events: List[Dict[str, Any]],
    ) -> bool:
        del state

        if (
            not position.get("tp1_hit", False)
            and _target_reached(position, current_price, float(position.get("tp1_price", 0.0)))
        ):
            fully_closed = await self._close_position_initial_fraction(
                position=position,
                fraction=float(position.get("tp1_fraction", 0.30)),
                current_price=current_price,
                reason="tp1",
                events=events,
            )
            if fully_closed:
                return True
            position["tp1_hit"] = True
            position["phase"] = "stage_2"
            position["stop_loss_price"] = _tighten_stop(
                str(position.get("decision", "")),
                float(position.get("stop_loss_price", 0.0)),
                float(position.get("tp1_stop_price", position.get("break_even_price", 0.0))),
            )
            self._enforce_min_stop_distance(position, current_price)
            position["take_profit_price"] = float(position.get("tp2_price", 0.0))

        if (
            not position.get("tp2_hit", False)
            and _target_reached(position, current_price, float(position.get("tp2_price", 0.0)))
        ):
            fully_closed = await self._close_position_initial_fraction(
                position=position,
                fraction=float(position.get("tp2_fraction", 0.40)),
                current_price=current_price,
                reason="tp2",
                events=events,
            )
            if fully_closed:
                return True
            position["tp2_hit"] = True
            position["trail_active"] = True
            position["phase"] = "trail"
            position["stop_loss_price"] = _tighten_stop(
                str(position.get("decision", "")),
                float(position.get("stop_loss_price", 0.0)),
                float(position.get("tp2_stop_price", 0.0)),
            )
            self._enforce_min_stop_distance(position, current_price)
            position["take_profit_price"] = 0.0

        return False

    def _refresh_position_context(
        self,
        position: Dict[str, Any],
        ticker: MarketTicker,
        opportunity: Opportunity | None,
    ) -> None:
        current_price = ticker.price
        position["peak_price"] = max(
            float(position.get("peak_price", current_price)),
            current_price,
        )
        position["trough_price"] = min(
            float(position.get("trough_price", current_price)),
            current_price,
        )

        if opportunity is None:
            return

        heat_score = opportunity.token.sentiment.heat_score
        oi_component = opportunity.token.score.oi_component
        position["heat_peak"] = max(float(position.get("heat_peak", heat_score)), heat_score)
        position["heat_floor"] = min(float(position.get("heat_floor", heat_score)), heat_score)
        position["oi_peak"] = max(float(position.get("oi_peak", oi_component)), oi_component)
        position["oi_floor"] = min(float(position.get("oi_floor", oi_component)), oi_component)

    def _update_trailing_stop(self, position: Dict[str, Any], current_price: float) -> None:
        if not position.get("trail_active", False):
            return

        decision = str(position.get("decision", ""))
        entry_price = float(position.get("entry_price", 0.0))
        trail_ratio = float(position.get("trail_ratio", 0.30))
        stop_loss_price = float(position.get("stop_loss_price", 0.0))

        if decision == Decision.LONG.value:
            peak_price = float(position.get("peak_price", entry_price))
            floating = max(0.0, peak_price - entry_price)
            if floating <= 0:
                return
            trail_stop = peak_price - floating * trail_ratio
        else:
            trough_price = float(position.get("trough_price", entry_price))
            floating = max(0.0, entry_price - trough_price)
            if floating <= 0:
                return
            trail_stop = trough_price + floating * trail_ratio

        position["stop_loss_price"] = _tighten_stop(
            decision,
            stop_loss_price,
            round(trail_stop, 8),
        )
        self._enforce_min_stop_distance(position, current_price)

    def _tighten_stop_after_momentum_trim(self, position: Dict[str, Any]) -> None:
        decision = str(position.get("decision", ""))
        entry_price = float(position.get("entry_price", 0.0))
        peak_price = float(position.get("peak_price", entry_price))
        trough_price = float(position.get("trough_price", entry_price))
        stop_loss_price = float(position.get("stop_loss_price", 0.0))

        if decision == Decision.LONG.value:
            anchor = entry_price + max(0.0, peak_price - entry_price) * 0.60
        else:
            anchor = entry_price - max(0.0, entry_price - trough_price) * 0.60

        position["stop_loss_price"] = _tighten_stop(
            decision,
            stop_loss_price,
            round(anchor, 8),
        )

    def _stop_confirmed(self, position: Dict[str, Any], current_price: float) -> bool:
        if not _stop_hit(position, current_price):
            position["stop_breach_since"] = ""
            return False

        if self._stop_confirm_seconds <= 0:
            return True

        now = datetime.now(timezone.utc)
        raw_since = str(position.get("stop_breach_since", "")).strip()
        if not raw_since:
            position["stop_breach_since"] = now.isoformat()
            return False

        try:
            since = datetime.fromisoformat(raw_since)
        except ValueError:
            position["stop_breach_since"] = now.isoformat()
            return False
        if since.tzinfo is None:
            since = since.replace(tzinfo=timezone.utc)
        return (now - since.astimezone(timezone.utc)).total_seconds() >= self._stop_confirm_seconds

    def _enforce_min_stop_distance(
        self,
        position: Dict[str, Any],
        current_price: float,
    ) -> None:
        if self._min_stop_distance_pct <= 0 or current_price <= 0:
            return

        decision = str(position.get("decision", ""))
        stop_loss_price = _safe_finite_float(position.get("stop_loss_price"), 0.0)
        if stop_loss_price <= 0:
            return

        distance = self._min_stop_distance_pct / 100.0
        if decision == Decision.LONG.value:
            min_allowed_stop = current_price * (1.0 - distance)
            if stop_loss_price > min_allowed_stop:
                position["stop_loss_price"] = round(min_allowed_stop, 8)
        elif decision == Decision.SHORT.value:
            max_allowed_stop = current_price * (1.0 + distance)
            if stop_loss_price < max_allowed_stop:
                position["stop_loss_price"] = round(max_allowed_stop, 8)
        self._enforce_locked_profit_stop(position)

    def _enforce_locked_profit_stop(self, position: Dict[str, Any]) -> None:
        decision = str(position.get("decision", ""))
        locked_stop = _locked_profit_stop_price(position)
        if locked_stop <= 0:
            return

        stop_loss_price = _safe_finite_float(position.get("stop_loss_price"), 0.0)
        if stop_loss_price <= 0:
            position["stop_loss_price"] = round(locked_stop, 8)
            return

        if decision == Decision.LONG.value and stop_loss_price < locked_stop:
            position["stop_loss_price"] = round(locked_stop, 8)
            return

        if decision == Decision.SHORT.value and stop_loss_price > locked_stop:
            position["stop_loss_price"] = round(locked_stop, 8)

    def _enforce_tp1_stop_gap(self, position: Dict[str, Any]) -> None:
        decision = str(position.get("decision", ""))
        entry_price = _safe_finite_float(position.get("entry_price"), 0.0)
        tp1_price = _safe_finite_float(position.get("tp1_price"), 0.0)
        stop_loss_price = _safe_finite_float(position.get("stop_loss_price"), 0.0)
        if entry_price <= 0 or tp1_price <= 0 or stop_loss_price <= 0:
            return

        gap_pct = self._tp1_stop_min_gap_bps / 10_000.0
        if decision == Decision.LONG.value:
            protective_cap = tp1_price * (1.0 - gap_pct)
            if protective_cap <= 0:
                return
            if stop_loss_price > protective_cap:
                position["stop_loss_price"] = round(protective_cap, 8)
            return

        if decision == Decision.SHORT.value:
            protective_floor = tp1_price * (1.0 + gap_pct)
            if stop_loss_price < protective_floor:
                position["stop_loss_price"] = round(protective_floor, 8)

    async def _force_flat_unprotected_position(
        self,
        symbol: str,
        side: str,
        quantity: float,
    ) -> None:
        if self._config.use_test_order:
            return
        if quantity <= 0:
            return
        close_side = "SELL" if side == "BUY" else "BUY"
        try:
            await self._signed_request(
                "POST",
                "/fapi/v1/order",
                {
                    "symbol": symbol,
                    "side": close_side,
                    "type": "MARKET",
                    "quantity": _format_decimal(quantity),
                    "reduceOnly": "true",
                    "newOrderRespType": "RESULT",
                },
            )
        except Exception as exc:
            logger.error(
                "Execution emergency flatten failed for %s qty=%s: %s",
                symbol,
                quantity,
                exc,
            )
            raise

    def _allow_symbol_reentry(
        self,
        state: Dict[str, Any],
        symbol: str,
        side: Decision,
        current_price: float,
    ) -> tuple[bool, str]:
        events = state.get("events", [])
        if not isinstance(events, list) or not events:
            return True, ""

        for event in reversed(events):
            if not isinstance(event, dict):
                continue
            if str(event.get("symbol", "")).upper() != symbol.upper():
                continue
            if str(event.get("side", "")) != side.value:
                continue
            if str(event.get("status", "")) != "CLOSED":
                continue
            wall_price = _event_reentry_wall(event)
            if wall_price <= 0:
                return True, ""

            buffer_pct = self._reentry_wall_buffer_bps / 10_000.0
            if side == Decision.LONG:
                required = wall_price * (1.0 + buffer_pct)
                if current_price <= required:
                    return False, f"long_reentry_wall:{required:.8f}"
                return True, ""

            if side == Decision.SHORT:
                required = wall_price * (1.0 - buffer_pct)
                if current_price >= required:
                    return False, f"short_reentry_wall:{required:.8f}"
                return True, ""
        return True, ""

    async def _close_position_fraction(
        self,
        position: Dict[str, Any],
        fraction: float,
        current_price: float,
        reason: str,
        events: List[Dict[str, Any]],
    ) -> bool:
        remaining_qty = float(position.get("quantity", 0.0))
        close_quantity = await self._resolve_close_quantity(
            symbol=str(position.get("symbol", "")),
            remaining_quantity=remaining_qty,
            requested_quantity=remaining_qty * max(0.0, min(1.0, fraction)),
            force_full=False,
            reference_price=current_price,
        )
        if close_quantity <= 0:
            return False
        return await self._close_position_quantity(
            position=position,
            close_quantity=close_quantity,
            current_price=current_price,
            reason=reason,
            status="PARTIAL",
            events=events,
        )

    async def _close_position_initial_fraction(
        self,
        position: Dict[str, Any],
        fraction: float,
        current_price: float,
        reason: str,
        events: List[Dict[str, Any]],
    ) -> bool:
        initial_qty = float(
            position.get("initial_quantity")
            or position.get("remaining_quantity")
            or position.get("quantity")
            or 0.0
        )
        requested_quantity = initial_qty * max(0.0, min(1.0, fraction))
        return await self._close_position_quantity(
            position=position,
            close_quantity=requested_quantity,
            current_price=current_price,
            reason=reason,
            status="PARTIAL",
            events=events,
        )

    async def _close_position_quantity(
        self,
        position: Dict[str, Any],
        close_quantity: float,
        current_price: float,
        reason: str,
        status: str,
        events: List[Dict[str, Any]],
    ) -> bool:
        symbol = str(position.get("symbol", ""))
        remaining_quantity = float(position.get("quantity", 0.0))
        close_quantity = await self._resolve_close_quantity(
            symbol=symbol,
            remaining_quantity=remaining_quantity,
            requested_quantity=close_quantity,
            force_full=status == "CLOSED",
            reference_price=current_price,
        )
        if close_quantity <= 0:
            return False

        order_id = ""
        if not self._config.use_test_order:
            close_side = "SELL" if str(position.get("side", "")) == "BUY" else "BUY"
            response = await self._signed_request(
                "POST",
                "/fapi/v1/order",
                {
                    "symbol": symbol,
                    "side": close_side,
                    "type": "MARKET",
                    "quantity": _format_decimal(close_quantity),
                    "reduceOnly": "true",
                    "newOrderRespType": "RESULT",
                },
            )
            order_id = str(response.get("orderId", ""))

        next_remaining = max(0.0, round(remaining_quantity - close_quantity, 8))
        entry_price = float(position.get("entry_price", 0.0))
        pnl_pct = round(
            _position_pnl_pct(str(position.get("decision", "")), entry_price, current_price),
            2,
        )
        event_reason = _effective_close_reason(reason=reason, pnl_pct=pnl_pct)
        closed_at = datetime.now(timezone.utc).isoformat()

        if next_remaining <= 0:
            if not self._config.use_test_order:
                await self._cancel_protection_orders(position)
            position["status"] = "CLOSED"
            position["closed_at"] = closed_at
            position["close_price"] = current_price
            position["pnl_pct"] = pnl_pct
            event_status = "CLOSED"
        else:
            position["quantity"] = next_remaining
            position["remaining_quantity"] = next_remaining
            event_status = "PARTIAL"

        reentry_wall_price = 0.0
        if event_status == "CLOSED":
            reentry_wall_price = _position_reentry_wall(position)

        _append_execution_event(
            events=events,
            symbol=symbol,
            side=str(position.get("decision", "")),
            status=event_status,
            mode=str(position.get("mode", "")),
            reason=event_reason,
            quantity=close_quantity,
            entry_price=entry_price,
            stop_loss_price=float(position.get("stop_loss_price", 0.0)),
            take_profit_price=float(position.get("take_profit_price", 0.0)),
            opened_at=str(position.get("opened_at", "")),
            closed_at=closed_at,
            close_price=current_price,
            pnl_pct=pnl_pct,
            order_id=order_id,
            remaining_quantity=next_remaining,
            strategy=str(position.get("strategy", "")),
            phase=str(position.get("phase", "")),
            open_score=float(position.get("open_score", 0.0)),
            peak_price=float(position.get("peak_price", 0.0)),
            trough_price=float(position.get("trough_price", 0.0)),
            reentry_wall_price=reentry_wall_price,
        )
        if event_status == "CLOSED":
            record_closed_trade(
                symbol=symbol,
                side=str(position.get("decision", "")),
                closed_at=closed_at,
                close_price=current_price,
                wall_price=reentry_wall_price,
                reason=event_reason,
                pnl_pct=pnl_pct,
                open_score=float(position.get("open_score", 0.0)),
                opened_at=str(position.get("opened_at", "")),
            )
        logger.info(
            "Execution position %s for %s reason=%s qty=%s remaining=%s pnl=%.2f%%",
            event_status.lower(),
            symbol,
            event_reason,
            close_quantity,
            next_remaining,
            pnl_pct,
        )
        return next_remaining <= 0

    async def _place_protection_orders(
        self,
        symbol: str,
        decision: Decision,
        entry_price: float,
        stop_loss_price: float,
        take_profit_price: float,
    ) -> tuple[str, str]:
        close_side = "SELL" if decision == Decision.LONG else "BUY"
        stop_trigger = await self._normalize_trigger_price(
            symbol=symbol,
            decision=decision,
            entry_price=entry_price,
            raw_price=stop_loss_price,
            kind="stop",
        )
        tp_trigger = await self._normalize_trigger_price(
            symbol=symbol,
            decision=decision,
            entry_price=entry_price,
            raw_price=take_profit_price,
            kind="take_profit",
        )

        stop_order_id = ""
        tp_order_id = ""
        if stop_trigger > 0:
            stop_resp = await self._signed_request(
                "POST",
                "/fapi/v1/algoOrder",
                {
                    "algoType": "CONDITIONAL",
                    "symbol": symbol,
                    "side": close_side,
                    "type": "STOP_MARKET",
                    "triggerPrice": _format_decimal(stop_trigger),
                    "closePosition": "true",
                    "workingType": "MARK_PRICE",
                    "priceProtect": "TRUE",
                    "newOrderRespType": "RESULT",
                },
                ignore_codes={-2021},
            )
            stop_order_id = _extract_order_id(stop_resp)
            if not stop_order_id:
                logger.warning(
                    "Execution protection stop not accepted for %s: %s",
                    symbol,
                    _response_error(stop_resp),
                )

        if self._place_exchange_take_profit and tp_trigger > 0:
            tp_resp = await self._signed_request(
                "POST",
                "/fapi/v1/algoOrder",
                {
                    "algoType": "CONDITIONAL",
                    "symbol": symbol,
                    "side": close_side,
                    "type": "TAKE_PROFIT_MARKET",
                    "triggerPrice": _format_decimal(tp_trigger),
                    "closePosition": "true",
                    "workingType": "MARK_PRICE",
                    "priceProtect": "TRUE",
                    "newOrderRespType": "RESULT",
                },
                ignore_codes={-2021},
            )
            tp_order_id = _extract_order_id(tp_resp)
            if not tp_order_id:
                logger.warning(
                    "Execution protection take-profit not accepted for %s: %s",
                    symbol,
                    _response_error(tp_resp),
                )

        return stop_order_id, tp_order_id

    async def _cancel_protection_orders(self, position: Dict[str, Any]) -> None:
        symbol = str(position.get("symbol", "")).upper()
        if not symbol:
            return
        for key in ("exchange_stop_order_id", "exchange_tp_order_id"):
            order_id = str(position.get(key, "")).strip()
            if not order_id:
                continue
            try:
                if order_id.startswith("algo:"):
                    await self._signed_request(
                        "DELETE",
                        "/fapi/v1/algoOrder",
                        {
                            "algoId": order_id.removeprefix("algo:"),
                        },
                        ignore_codes={-2011, -2021},
                    )
                else:
                    await self._signed_request(
                        "DELETE",
                        "/fapi/v1/order",
                        {
                            "symbol": symbol,
                            "orderId": order_id,
                        },
                        ignore_codes={-2011, -2021},
                    )
            except Exception as exc:
                logger.warning(
                    "Execution protection cancel failed for %s order=%s: %s",
                    symbol,
                    order_id,
                    exc,
                )
            position[key] = ""

    async def _ensure_exchange_stop_order(self, position: Dict[str, Any]) -> None:
        if self._config.use_test_order:
            return

        symbol = str(position.get("symbol", "")).upper()
        decision_raw = str(position.get("decision", ""))
        stop_loss_price = float(position.get("stop_loss_price", 0.0))
        entry_price = float(position.get("entry_price", 0.0))
        if not symbol or stop_loss_price <= 0 or entry_price <= 0:
            return

        try:
            decision = Decision(decision_raw)
        except ValueError:
            return

        try:
            desired_trigger = await self._normalize_trigger_price(
                symbol=symbol,
                decision=decision,
                entry_price=entry_price,
                raw_price=stop_loss_price,
                kind="stop",
            )
            if desired_trigger <= 0:
                return

            open_stops = await self._fetch_open_stop_algo_orders(symbol)
            matching_stop = _find_matching_stop_algo(open_stops, desired_trigger)
            if matching_stop is not None:
                position["exchange_stop_order_id"] = _algo_order_id(matching_stop)
                position["exchange_stop_price"] = desired_trigger
                return

            for order in open_stops:
                await self._cancel_algo_order_id(_algo_order_id(order))

            stop_order_id, _ = await self._place_protection_orders(
                symbol=symbol,
                decision=decision,
                entry_price=entry_price,
                stop_loss_price=stop_loss_price,
                take_profit_price=0.0,
            )
            if stop_order_id:
                position["exchange_stop_order_id"] = stop_order_id
                position["exchange_stop_price"] = desired_trigger
                logger.info(
                    "Execution exchange stop ensured for %s stop=%s order=%s",
                    symbol,
                    desired_trigger,
                    stop_order_id,
                )
            else:
                logger.warning("Execution exchange stop ensure failed for %s", symbol)
        except Exception as exc:
            logger.warning("Execution exchange stop ensure failed for %s: %s", symbol, exc)

    async def _fetch_open_stop_algo_orders(self, symbol: str) -> List[Dict[str, Any]]:
        response = await self._signed_request(
            "GET",
            "/fapi/v1/openAlgoOrders",
            {"symbol": symbol},
            ignore_codes={-2011, -2013},
        )
        if not isinstance(response, list):
            return []
        return [
            item
            for item in response
            if isinstance(item, dict)
            and str(item.get("symbol", "")).upper() == symbol.upper()
            and str(item.get("orderType", item.get("type", ""))).upper() == "STOP_MARKET"
        ]

    async def _cancel_algo_order_id(self, order_id: str) -> None:
        if not order_id.startswith("algo:"):
            return
        await self._signed_request(
            "DELETE",
            "/fapi/v1/algoOrder",
            {"algoId": order_id.removeprefix("algo:")},
            ignore_codes={-2011, -2021},
        )

    async def _normalize_trigger_price(
        self,
        symbol: str,
        decision: Decision,
        entry_price: float,
        raw_price: float,
        kind: str,
    ) -> float:
        if entry_price <= 0:
            return 0.0
        filters = await self._symbol_filters(symbol)
        tick_size = float(filters.get("tick_size", 0.0001))

        target = max(0.0, float(raw_price))
        if decision == Decision.LONG and kind == "stop":
            target = target or entry_price * 0.99
            return float(_floor_to_step(target, tick_size))
        if decision == Decision.LONG and kind == "take_profit":
            target = max(target or entry_price * 1.01, entry_price * 1.002)
            return float(_ceil_to_step(target, tick_size))
        if decision == Decision.SHORT and kind == "stop":
            target = target or entry_price * 1.01
            return float(_ceil_to_step(target, tick_size))
        if decision == Decision.SHORT and kind == "take_profit":
            target = min(target or entry_price * 0.99, entry_price * 0.998)
            return float(_floor_to_step(target, tick_size))
        return 0.0

    async def _mark_position_synced_closed(
        self,
        position: Dict[str, Any],
        current_price: float,
        reason: str,
        events: List[Dict[str, Any]],
    ) -> None:
        remaining_quantity = float(position.get("quantity", 0.0))
        if remaining_quantity <= 0:
            return

        current_price, order_id, synced_reason, audit_tag = await self._resolve_synced_close_fill(
            position=position,
            fallback_price=current_price,
        )
        entry_price = float(position.get("entry_price", 0.0))
        pnl_pct = round(
            _position_pnl_pct(str(position.get("decision", "")), entry_price, current_price),
            2,
        )
        event_reason = (
            _effective_close_reason(synced_reason, pnl_pct)
            if synced_reason
            else reason
        )
        closed_at = datetime.now(timezone.utc).isoformat()
        position["status"] = "CLOSED"
        position["closed_at"] = closed_at
        position["close_price"] = current_price
        position["pnl_pct"] = pnl_pct
        position["quantity"] = 0.0
        position["remaining_quantity"] = 0.0

        reentry_wall_price = _position_reentry_wall(position)
        _append_execution_event(
            events=events,
            symbol=str(position.get("symbol", "")),
            side=str(position.get("decision", "")),
            status="CLOSED",
            mode=str(position.get("mode", "")),
            reason=event_reason,
            quantity=remaining_quantity,
            entry_price=entry_price,
            stop_loss_price=float(position.get("stop_loss_price", 0.0)),
            take_profit_price=float(position.get("take_profit_price", 0.0)),
            opened_at=str(position.get("opened_at", "")),
            closed_at=closed_at,
            close_price=current_price,
            pnl_pct=pnl_pct,
            order_id=order_id,
            remaining_quantity=0.0,
            strategy=str(position.get("strategy", "")),
            phase=str(position.get("phase", "")),
            open_score=float(position.get("open_score", 0.0)),
            peak_price=float(position.get("peak_price", 0.0)),
            trough_price=float(position.get("trough_price", 0.0)),
            reentry_wall_price=reentry_wall_price,
            audit_tag=audit_tag,
        )
        record_closed_trade(
            symbol=str(position.get("symbol", "")),
            side=str(position.get("decision", "")),
            closed_at=closed_at,
            close_price=current_price,
            wall_price=reentry_wall_price,
            reason=event_reason,
            pnl_pct=pnl_pct,
            open_score=float(position.get("open_score", 0.0)),
            opened_at=str(position.get("opened_at", "")),
        )
        logger.info(
            "Execution position closed by exchange sync for %s remaining=%s audit_tag=%s",
            position.get("symbol", ""),
            remaining_quantity,
            audit_tag or "exchange_sync_unknown",
        )

    async def _resolve_synced_close_fill(
        self,
        position: Dict[str, Any],
        fallback_price: float,
    ) -> tuple[float, str, str, str]:
        if self._config.use_test_order:
            return fallback_price, "", "", ""

        symbol = str(position.get("symbol", "")).upper()
        if not symbol:
            return fallback_price, "", "", ""
        close_side = "SELL" if str(position.get("side", "")) == "BUY" else "BUY"
        start_ms = _iso_to_ms(str(position.get("opened_at", "")))
        params: Dict[str, Any] = {"symbol": symbol, "limit": 100}
        if start_ms > 0:
            params["startTime"] = max(0, start_ms - 60_000)

        try:
            algo_orders = await self._signed_request(
                "GET",
                "/fapi/v1/allAlgoOrders",
                params,
                ignore_codes={-2011, -2013},
            )
        except Exception as exc:
            logger.warning("Execution sync close fill lookup failed for %s algo orders: %s", symbol, exc)
            algo_orders = []
        if isinstance(algo_orders, list):
            stop_orders = [
                item
                for item in algo_orders
                if isinstance(item, dict)
                and str(item.get("symbol", "")).upper() == symbol
                and str(item.get("side", "")).upper() == close_side
                and str(item.get("algoStatus", "")).upper() == "FINISHED"
                and str(item.get("orderType", "")).upper() == "STOP_MARKET"
                and _safe_finite_float(item.get("actualPrice"), 0.0) > 0
            ]
            if stop_orders:
                latest = max(stop_orders, key=lambda item: _safe_finite_float(item.get("updateTime"), 0.0))
                return (
                    _safe_finite_float(latest.get("actualPrice"), fallback_price),
                    str(latest.get("actualOrderId") or ""),
                    "stop_loss",
                    "exchange_algo_stop_market",
                )

        try:
            orders = await self._signed_request(
                "GET",
                "/fapi/v1/allOrders",
                params,
                ignore_codes={-2011, -2013},
            )
        except Exception as exc:
            logger.warning("Execution sync close fill lookup failed for %s orders: %s", symbol, exc)
            orders = []
        if isinstance(orders, list):
            filled_orders = [
                item
                for item in orders
                if isinstance(item, dict)
                and str(item.get("symbol", "")).upper() == symbol
                and str(item.get("side", "")).upper() == close_side
                and str(item.get("status", "")).upper() == "FILLED"
                and _safe_finite_float(item.get("avgPrice"), 0.0) > 0
                and (
                    str(item.get("reduceOnly", "")).lower() == "true"
                    or str(item.get("closePosition", "")).lower() == "true"
                )
            ]
            if filled_orders:
                latest = max(filled_orders, key=lambda item: _safe_finite_float(item.get("updateTime") or item.get("time"), 0.0))
                return (
                    _safe_finite_float(latest.get("avgPrice"), fallback_price),
                    str(latest.get("orderId") or ""),
                    "",
                    _classify_exchange_close_audit_tag(latest),
                )

        return fallback_price, "", "", "exchange_sync_unknown"

    def _mark_position_synced_partial(
        self,
        position: Dict[str, Any],
        actual_quantity: float,
        current_price: float,
        reason: str,
        events: List[Dict[str, Any]],
    ) -> None:
        previous_quantity = float(position.get("quantity", 0.0))
        reduced_quantity = max(0.0, round(previous_quantity - actual_quantity, 8))
        if reduced_quantity <= 0:
            position["quantity"] = round(actual_quantity, 8)
            position["remaining_quantity"] = round(actual_quantity, 8)
            return

        position["quantity"] = round(actual_quantity, 8)
        position["remaining_quantity"] = round(actual_quantity, 8)

        entry_price = float(position.get("entry_price", 0.0))
        pnl_pct = round(
            _position_pnl_pct(str(position.get("decision", "")), entry_price, current_price),
            2,
        )
        closed_at = datetime.now(timezone.utc).isoformat()
        _append_execution_event(
            events=events,
            symbol=str(position.get("symbol", "")),
            side=str(position.get("decision", "")),
            status="PARTIAL",
            mode=str(position.get("mode", "")),
            reason=reason,
            quantity=reduced_quantity,
            entry_price=entry_price,
            stop_loss_price=float(position.get("stop_loss_price", 0.0)),
            take_profit_price=float(position.get("take_profit_price", 0.0)),
            opened_at=str(position.get("opened_at", "")),
            closed_at=closed_at,
            close_price=current_price,
            pnl_pct=pnl_pct,
            order_id="",
            remaining_quantity=actual_quantity,
            strategy=str(position.get("strategy", "")),
            phase=str(position.get("phase", "")),
            open_score=float(position.get("open_score", 0.0)),
        )
        logger.info(
            "Execution position partially synced for %s local=%s actual=%s",
            position.get("symbol", ""),
            previous_quantity,
            actual_quantity,
        )

    async def _resolve_close_quantity(
        self,
        symbol: str,
        remaining_quantity: float,
        requested_quantity: float,
        force_full: bool,
        reference_price: float,
    ) -> float:
        if force_full:
            return max(0.0, remaining_quantity)

        filters = await self._symbol_filters(symbol)
        requested = max(0.0, min(remaining_quantity, requested_quantity))
        close_quantity = float(_floor_to_step(requested, filters["step_size"]))
        if close_quantity <= 0:
            return 0.0

        next_remaining = remaining_quantity - close_quantity
        min_notional = float(filters.get("min_notional", 5.0))
        if next_remaining * max(reference_price, 0.0) < min_notional:
            return max(0.0, remaining_quantity)
        if next_remaining < filters["min_qty"] * 1.01:
            return max(0.0, remaining_quantity)
        return close_quantity

    async def _fetch_exchange_positions(self) -> Dict[str, float]:
        response = await self._signed_request(
            "GET",
            "/fapi/v2/positionRisk",
            {},
            timeout_seconds=8,
        )
        if not isinstance(response, list):
            return {}

        positions: Dict[str, float] = {}
        for item in response:
            if not isinstance(item, dict):
                continue
            symbol = str(item.get("symbol", "")).upper()
            if not symbol:
                continue
            positions[symbol] = _safe_finite_float(item.get("positionAmt"), 0.0)
        return positions

    async def _fetch_mark_price_snapshot(self) -> Dict[str, float]:
        url = f"{self._config.base_url.rstrip('/')}/fapi/v1/premiumIndex"
        session = await self._get_session()
        async with session.get(url, timeout=8) as response:
            body = await response.text()
            if response.status >= 400:
                raise RuntimeError(
                    f"Execution premiumIndex failed: HTTP {response.status}: {body[:240]}"
                )
            payload = json.loads(body)

        rows = payload if isinstance(payload, list) else [payload]
        snapshot: Dict[str, float] = {}
        for item in rows:
            if not isinstance(item, dict):
                continue
            symbol = str(item.get("symbol", "")).upper()
            if not symbol:
                continue
            mark = _safe_finite_float(item.get("markPrice"), 0.0)
            if mark > 0:
                snapshot[symbol] = mark
        return snapshot

    async def fetch_exchange_open_positions_detail(self) -> List[Dict[str, Any]]:
        response = await self._signed_request(
            "GET",
            "/fapi/v2/positionRisk",
            {},
            timeout_seconds=8,
        )
        if not isinstance(response, list):
            return []
        mark_snapshot: Dict[str, float] = {}
        try:
            mark_snapshot = await self._fetch_mark_price_snapshot()
        except Exception:
            mark_snapshot = {}

        positions: List[Dict[str, Any]] = []
        for item in response:
            if not isinstance(item, dict):
                continue
            symbol = str(item.get("symbol", "")).upper()
            if not symbol:
                continue
            raw_amt = _safe_finite_float(item.get("positionAmt"), 0.0)
            entry_price = _safe_finite_float(item.get("entryPrice"), 0.0)
            mark_price = _safe_finite_float(item.get("markPrice"), 0.0)
            if mark_price <= 0:
                mark_price = _safe_finite_float(mark_snapshot.get(symbol), 0.0)
            liquidation_price = _safe_finite_float(item.get("liquidationPrice"), 0.0)
            unrealized_profit = _safe_finite_float(item.get("unRealizedProfit"), 0.0)
            leverage = int(_safe_finite_float(item.get("leverage"), 0.0))

            quantity = abs(raw_amt)
            if quantity <= 1e-12:
                continue

            decision = Decision.LONG.value if raw_amt > 0 else Decision.SHORT.value
            side = "BUY" if raw_amt > 0 else "SELL"
            pnl_pct = _position_pnl_pct(decision, entry_price, mark_price)
            positions.append(
                {
                    "symbol": symbol,
                    "decision": decision,
                    "side": side,
                    "status": "OPEN",
                    "quantity": round(quantity, 8),
                    "remaining_quantity": round(quantity, 8),
                    "entry_price": entry_price,
                    "mark_price": mark_price,
                    "unrealized_profit": unrealized_profit,
                    "pnl_pct": pnl_pct,
                    "leverage": leverage,
                    "liquidation_price": liquidation_price,
                    "stop_loss_price": None,
                    "take_profit_price": None,
                    "phase": "exchange_live",
                    "mode": self._config.environment,
                    "opened_at": _exchange_ms_to_iso(item.get("updateTime")),
                    "open_score": 0.0,
                }
            )

        positions.sort(
            key=lambda item: _iso_to_timestamp(str(item.get("opened_at", ""))),
            reverse=True,
        )
        return positions

    async def _prepare_symbol(self, symbol: str) -> None:
        await self._signed_request(
            "POST",
            "/fapi/v1/marginType",
            {
                "symbol": symbol,
                "marginType": self._config.margin_type,
            },
            ignore_codes={-4046},
        )
        await self._signed_request(
            "POST",
            "/fapi/v1/leverage",
            {
                "symbol": symbol,
                "leverage": str(self._config.leverage),
            },
        )

    async def _calculate_order_quantity(self, symbol: str, price: float) -> float:
        filters = await self._symbol_filters(symbol)
        raw_quantity = self._config.position_size_usdt / max(price, 1e-9)
        quantity = _floor_to_step(raw_quantity, filters["step_size"])
        if quantity < filters["min_qty"]:
            quantity = filters["min_qty"]
        min_notional = filters.get("min_notional", 5.0)
        if float(quantity) * price < min_notional:
            quantity = _floor_to_step(
                min_notional / max(price, 1e-9) + filters["step_size"],
                filters["step_size"],
            )
        return float(quantity)

    async def _symbol_filters(self, symbol: str) -> Dict[str, float]:
        cached = self._exchange_info_cache.get(symbol)
        if cached is not None:
            return cached

        url = f"{self._config.base_url.rstrip('/')}/fapi/v1/exchangeInfo"
        session = await self._get_session()
        async with session.get(url, timeout=15) as response:
            body = await response.text()
            if response.status >= 400:
                raise RuntimeError(f"Execution exchangeInfo failed: HTTP {response.status}: {body[:240]}")
            data = json.loads(body)

        for item in data.get("symbols", []):
            if str(item.get("symbol", "")).upper() != symbol.upper():
                continue
            step_size = 0.001
            min_qty = 0.001
            tick_size = 0.0001
            min_notional = 50.0 if self._config.environment == "demo" else 5.0
            for filter_item in item.get("filters", []):
                filter_type = str(filter_item.get("filterType", ""))
                if filter_type == "LOT_SIZE":
                    step_size = float(filter_item.get("stepSize", step_size))
                    min_qty = float(filter_item.get("minQty", min_qty))
                elif filter_type == "PRICE_FILTER":
                    tick_size = float(filter_item.get("tickSize", tick_size))
                elif filter_type in {"MIN_NOTIONAL", "NOTIONAL"}:
                    min_notional = float(
                        filter_item.get("notional", filter_item.get("minNotional", min_notional))
                    )
            filters = {
                "step_size": step_size,
                "min_qty": min_qty,
                "tick_size": tick_size,
                "min_notional": min_notional,
            }
            self._exchange_info_cache[symbol] = filters
            return filters

        raise RuntimeError(f"Execution symbol filters not found for {symbol}")

    async def _signed_request(
        self,
        method: str,
        path: str,
        params: Mapping[str, str],
        ignore_codes: set[int] | None = None,
        timeout_seconds: float = 20,
    ) -> Any:
        await self._sync_server_time()
        payload = {
            **params,
            "timestamp": str(int(time.time() * 1000) + self._time_offset_ms),
            "recvWindow": str(self._config.recv_window_ms),
        }
        query = urlencode(payload)
        signature = hmac.new(
            str(self._config.api_secret).encode("utf-8"),
            query.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        url = f"{self._config.base_url.rstrip('/')}{path}?{query}&signature={signature}"
        headers = {"X-MBX-APIKEY": str(self._config.api_key)}

        session = await self._get_session()
        async with session.request(
            method.upper(),
            url,
            headers=headers,
            timeout=timeout_seconds,
        ) as response:
            text = await response.text()
            if not text.strip():
                return {}
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"Execution non-JSON response: {text[:240]}") from exc

            if response.status >= 400:
                error_code = int(data.get("code", 0)) if isinstance(data, dict) else 0
                if error_code == -1021:
                    await self._refresh_time_offset()
                    return await self._signed_request(
                        method,
                        path,
                        params,
                        ignore_codes=ignore_codes,
                        timeout_seconds=timeout_seconds,
                    )
                if ignore_codes and error_code in ignore_codes:
                    return data
                raise RuntimeError(
                    f"Execution request failed: HTTP {response.status} code={error_code} body={text[:240]}"
                )
            return data

    async def _sync_server_time(self) -> None:
        if self._time_offset_ms != 0:
            return
        await self._refresh_time_offset()

    async def _refresh_time_offset(self) -> None:
        url = f"{self._config.base_url.rstrip('/')}/fapi/v1/time"
        session = await self._get_session()
        async with session.get(url, timeout=10) as response:
            text = await response.text()
            if response.status >= 400:
                raise RuntimeError(
                    f"Execution server time failed: HTTP {response.status}: {text[:240]}"
                )
            data = json.loads(text)
        server_time = int(data.get("serverTime", 0))
        local_time = int(time.time() * 1000)
        self._time_offset_ms = server_time - local_time

    async def _get_session(self) -> aiohttp.ClientSession:
        current_loop = asyncio.get_running_loop()
        if (
            self._session is None
            or self._session.closed
            or self._loop is not current_loop
        ):
            if self._session is not None and not self._session.closed:
                await self._session.close()
            trust_env = os.environ.get(
                "YAOBI_EXECUTION_TRUST_ENV",
                "0",
            ).strip().lower() in {"1", "true", "yes", "on"}
            self._session = aiohttp.ClientSession(trust_env=trust_env)
            self._loop = current_loop
        return self._session


def build_execution_engine(config: ExecutionConfig) -> ExecutionEngine:
    if not config.is_ready:
        if config.enabled:
            logger.warning("Execution is enabled but credentials or environment are incomplete.")
        return NullExecutionEngine()
    return BinanceFuturesExecutionEngine(config)


async def manual_close_position(
    state_file: str,
    config: ExecutionConfig,
    symbol: str,
    reason: str = "manual_close",
    current_price: float | None = None,
) -> Dict[str, Any]:
    target = str(symbol or "").upper().strip()
    if not target:
        return {"ok": False, "error": "missing_symbol"}

    state = _load_state(state_file)
    positions = state.get("positions", {})
    position = positions.get(target)
    if not isinstance(position, dict) or position.get("status") != "OPEN":
        return {"ok": False, "error": "position_not_open", "symbol": target}

    events = state.setdefault("events", [])
    price = _safe_finite_float(current_price, 0.0)
    engine: BinanceFuturesExecutionEngine | None = None

    try:
        if config.is_ready:
            runtime_engine = build_execution_engine(config)
            if isinstance(runtime_engine, BinanceFuturesExecutionEngine):
                engine = runtime_engine

        if price <= 0 and engine is not None:
            try:
                live = await engine.fetch_exchange_open_positions_detail()
                detail = next(
                    (item for item in live if str(item.get("symbol", "")).upper() == target),
                    None,
                )
                price = _safe_finite_float(
                    detail.get("mark_price") if isinstance(detail, dict) else None,
                    0.0,
                )
            except Exception:
                price = 0.0

        if price <= 0:
            price = _safe_finite_float(position.get("mark_price"), 0.0)
        if price <= 0:
            price = _safe_finite_float(position.get("entry_price"), 0.0)
        if price <= 0:
            return {"ok": False, "error": "invalid_price", "symbol": target}

        if engine is not None:
            closed = await engine._close_position_quantity(
                position=position,
                close_quantity=float(position.get("quantity", 0.0)),
                current_price=price,
                reason=reason,
                status="CLOSED",
                events=events,
            )
            if not closed:
                return {"ok": False, "error": "close_failed", "symbol": target}
        else:
            quantity = _safe_finite_float(position.get("quantity"), 0.0)
            entry = _safe_finite_float(position.get("entry_price"), 0.0)
            if quantity <= 0 or entry <= 0:
                return {"ok": False, "error": "invalid_position", "symbol": target}
            pnl_pct = round(
                _position_pnl_pct(str(position.get("decision", "")), entry, price),
                2,
            )
            closed_at = datetime.now(timezone.utc).isoformat()
            position["status"] = "CLOSED"
            position["closed_at"] = closed_at
            position["close_price"] = price
            position["pnl_pct"] = pnl_pct
            _append_execution_event(
                events=events,
                symbol=target,
                side=str(position.get("decision", "")),
                status="CLOSED",
                mode=str(position.get("mode", "")),
                reason=_effective_close_reason(reason=reason, pnl_pct=pnl_pct),
                quantity=quantity,
                entry_price=entry,
                stop_loss_price=float(position.get("stop_loss_price", 0.0)),
                take_profit_price=float(position.get("take_profit_price", 0.0)),
                opened_at=str(position.get("opened_at", "")),
                closed_at=closed_at,
                close_price=price,
                pnl_pct=pnl_pct,
                remaining_quantity=0.0,
                strategy=str(position.get("strategy", "")),
                phase=str(position.get("phase", "")),
                open_score=float(position.get("open_score", 0.0)),
                peak_price=float(position.get("peak_price", 0.0)),
                trough_price=float(position.get("trough_price", 0.0)),
                reentry_wall_price=_position_reentry_wall(position),
            )

        _trim_events(state)
        _save_state(state_file, state)
        return {"ok": True, "symbol": target, "price": price}
    finally:
        if engine is not None:
            try:
                await engine.close()
            except Exception:
                pass


def load_execution_state_summary(
    state_file: str,
    page: int = 1,
    page_size: int = 40,
    search: str = "",
) -> Dict[str, Any]:
    state = _load_state(state_file)
    positions = list(state.get("positions", {}).values())
    events = state.get("events", [])
    last_event = events[-1] if events else {}
    closed_records_all = [
        item
        for item in reversed(events)
        if item.get("status") in {"PARTIAL", "CLOSED"}
    ]
    query = str(search or "").strip().upper()
    if query:
        closed_records_filtered = [
            item
            for item in closed_records_all
            if query in str(item.get("symbol", "")).upper()
        ]
    else:
        closed_records_filtered = closed_records_all
    page_size = max(5, min(200, int(page_size)))
    total_records = len(closed_records_filtered)
    total_pages = max(1, math.ceil(total_records / page_size)) if total_records else 1
    page = max(1, min(int(page), total_pages))
    start = (page - 1) * page_size
    end = start + page_size
    closed_records = closed_records_filtered[start:end]
    closed_stats = _build_closed_trade_stats(closed_records_all)
    closed_insights = _build_closed_insights(closed_records_all)
    summary = {
        "enabled": bool(
            state.get("environment")
            or state.get("mode")
            or positions
            or events
        ),
        "environment": state.get("environment", ""),
        "mode": state.get("mode", ""),
        "open_positions": len([item for item in positions if item.get("status") == "OPEN"]),
        "closed_events": len([item for item in events if item.get("status") == "CLOSED"]),
        "last_event": last_event,
        "positions": positions,
        "closed_records": closed_records,
        "closed_pagination": {
            "page": page,
            "page_size": page_size,
            "total_records": total_records,
            "total_pages": total_pages,
            "search": query,
        },
        "closed_stats": closed_stats,
        "closed_insights": closed_insights,
        "source": "local_state",
    }
    _attach_open_position_reduction_metrics(summary, closed_records_all)
    return _sanitize_json_payload(summary)


async def load_execution_state_summary_live(
    state_file: str,
    config: ExecutionConfig,
    page: int = 1,
    page_size: int = 40,
    search: str = "",
) -> Dict[str, Any]:
    """Return execution summary with exchange account positions as source of truth."""

    summary = load_execution_state_summary(
        state_file=state_file,
        page=page,
        page_size=page_size,
        search=search,
    )
    if not config.is_ready:
        return _sanitize_json_payload(summary)

    # Default is single environment (config.environment) to avoid dual timeouts.
    # Optional override:
    #   YAOBI_EXECUTION_VIEW_ENV=demo
    #   YAOBI_EXECUTION_VIEW_ENV=prod,testnet
    view_env_raw = os.environ.get("YAOBI_EXECUTION_VIEW_ENV", "").strip().lower()
    candidate_envs: List[str] = []
    if view_env_raw:
        for env_name in (part.strip() for part in view_env_raw.split(",")):
            if env_name in {"demo", "testnet", "prod"} and env_name not in candidate_envs:
                candidate_envs.append(env_name)
    if not candidate_envs:
        candidate_envs.append(config.environment)

    errors: List[str] = []
    for env_name in candidate_envs:
        live_config = replace(config, environment=env_name)
        engine = BinanceFuturesExecutionEngine(live_config)
        try:
            live_positions = await engine.fetch_exchange_open_positions_detail()
            local_positions = {
                str(item.get("symbol", "")).upper(): item
                for item in (summary.get("positions") or [])
                if isinstance(item, dict)
            }
            for position in live_positions:
                symbol = str(position.get("symbol", "")).upper()
                local = local_positions.get(symbol)
                if not local:
                    continue
                for key in (
                    "initial_quantity",
                    "remaining_quantity",
                    "tp1_hit",
                    "tp2_hit",
                    "tp1_fraction",
                    "tp2_fraction",
                    "momentum_trim_done",
                    "trail_active",
                    "reduced_quantity_total",
                    "reduced_pct_total",
                    "stop_loss_price",
                    "take_profit_price",
                    "tp1_price",
                    "tp2_price",
                    "phase",
                    "strategy",
                    "risk_profile",
                    "opened_at",
                    "open_score",
                ):
                    if key in local and local.get(key) not in (None, ""):
                        position[key] = local.get(key)
            summary["environment"] = live_config.environment
            summary["mode"] = "exchange_live"
            summary["open_positions"] = len(live_positions)
            summary["positions"] = live_positions
            summary["source"] = "exchange"
            if errors:
                summary["exchange_sync_warning"] = " | ".join(errors)
            return _sanitize_json_payload(summary)
        except Exception as exc:
            errors.append(f"{env_name}: {str(exc) or exc.__class__.__name__}")
        finally:
            await engine.close()

    summary["source"] = "local_state"
    summary["exchange_sync_error"] = " | ".join(errors) if errors else "unknown"
    return _sanitize_json_payload(summary)


def _attach_open_position_reduction_metrics(
    summary: Dict[str, Any],
    closed_records_all: List[Dict[str, Any]],
) -> None:
    positions = summary.get("positions")
    if not isinstance(positions, list):
        return
    reduced_by_group: Dict[str, float] = {}
    for item in closed_records_all:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status", "")).upper()
        if status != "PARTIAL":
            continue
        key = _event_group_key(item)
        if not key:
            continue
        qty = _safe_finite_float(item.get("quantity"), 0.0)
        if qty <= 0:
            continue
        reduced_by_group[key] = reduced_by_group.get(key, 0.0) + qty

    for position in positions:
        if not isinstance(position, dict):
            continue
        key = _event_group_key(position)
        reduced_qty = max(0.0, reduced_by_group.get(key, 0.0))
        init_qty = _safe_finite_float(position.get("initial_quantity"), 0.0)
        reduced_pct = (reduced_qty / init_qty * 100.0) if init_qty > 0 else 0.0
        position["reduced_quantity_total"] = round(reduced_qty, 8)
        position["reduced_pct_total"] = round(reduced_pct, 4)


def _load_state(path_text: str) -> Dict[str, Any]:
    path = Path(path_text)
    if not path.exists():
        return {"positions": {}, "events": [], "last_opened_at": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"positions": {}, "events": [], "last_opened_at": {}}

    if not isinstance(data, dict):
        return {"positions": {}, "events": [], "last_opened_at": {}}
    data.setdefault("positions", {})
    data.setdefault("events", [])
    data.setdefault("last_opened_at", {})
    return data


def _save_state(path_text: str, state: Dict[str, Any]) -> None:
    path = Path(path_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(
        json.dumps(state, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    tmp_path.replace(path)


def _execution_cooldown_passed(
    state: Dict[str, Any],
    signal: TradeSignal,
    config: ExecutionConfig,
) -> bool:
    key = _signal_key(signal)
    last_opened_at = state.get("last_opened_at", {}).get(key)
    if not last_opened_at:
        return True
    try:
        opened = datetime.fromisoformat(str(last_opened_at))
    except ValueError:
        return True
    if opened.tzinfo is None:
        opened = opened.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    return (now - opened.astimezone(timezone.utc)).total_seconds() >= config.symbol_cooldown_seconds


def _signal_key(signal: TradeSignal) -> str:
    return f"{signal.opportunity.token.symbol}:{signal.side.value}"


def _trim_events(state: Dict[str, Any]) -> None:
    events = state.setdefault("events", [])
    max_events = max(200, _env_int("YAOBI_EXECUTION_EVENT_MAX", 2000))
    if len(events) <= max_events:
        return

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    key_order: List[str] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        key = _event_group_key(event)
        if key not in grouped:
            grouped[key] = []
        grouped[key].append(event)
    for event in reversed(events):
        if not isinstance(event, dict):
            continue
        key = _event_group_key(event)
        if key not in key_order:
            key_order.append(key)

    kept: List[Dict[str, Any]] = []
    total = 0
    for key in key_order:
        batch = grouped.get(key, [])
        batch_size = len(batch)
        if batch_size <= 0:
            continue
        if total == 0 and batch_size > max_events:
            kept = batch[-max_events:]
            total = len(kept)
            break
        if total + batch_size > max_events:
            break
        kept = batch + kept
        total += batch_size

    if not kept:
        kept = events[-max_events:]
    state["events"] = kept


def _build_dynamic_risk_state(
    signal: TradeSignal,
    entry_price: float,
) -> Dict[str, float | str]:
    opportunity = signal.opportunity
    ticker = opportunity.token.ticker
    profile = _select_risk_profile(signal)
    base_space_pct = (
        abs(ticker.price_change_15m) * 0.45
        + abs(ticker.price_change_1h) * 0.35
        + max(ticker.pullback_from_1h_high_pct, ticker.rebound_from_1h_low_pct) * 0.20
    )
    atr_space_pct = max(0.0, ticker.atr_15m_pct) * 1.8
    structural_space_pct = _structural_stop_space_pct(signal.side, ticker, entry_price)
    max_space_pct = max(
        float(profile["max_space_pct"]),
        min(
            _env_float("YAOBI_EXECUTION_MAX_STRUCTURAL_STOP_PCT", 5.5),
            max(atr_space_pct, structural_space_pct),
        ),
    )
    space_pct = _clamp(
        max(base_space_pct, atr_space_pct, structural_space_pct),
        float(profile["min_space_pct"]),
        max_space_pct,
    )

    tp1_pct = space_pct * float(profile["tp1_r"])
    tp2_pct = space_pct * float(profile["tp2_r"])
    tp1_stop_pct = space_pct * float(profile["tp1_stop_r"])
    tp2_stop_pct = space_pct * float(profile["tp2_stop_r"])

    if signal.side == Decision.LONG:
        stop_loss_price = entry_price * (1 - space_pct / 100)
        tp1_price = entry_price * (1 + tp1_pct / 100)
        tp2_price = entry_price * (1 + tp2_pct / 100)
        tp1_stop_price = entry_price * (1 + tp1_stop_pct / 100)
        tp2_stop_price = entry_price * (1 + tp2_stop_pct / 100)
    else:
        stop_loss_price = entry_price * (1 + space_pct / 100)
        tp1_price = entry_price * (1 - tp1_pct / 100)
        tp2_price = entry_price * (1 - tp2_pct / 100)
        tp1_stop_price = entry_price * (1 - tp1_stop_pct / 100)
        tp2_stop_price = entry_price * (1 - tp2_stop_pct / 100)

    return {
        "profile": str(profile["name"]),
        "space_pct": round(space_pct, 2),
        "stop_loss_price": round(stop_loss_price, 8),
        "tp1_price": round(tp1_price, 8),
        "tp2_price": round(tp2_price, 8),
        "break_even_price": round(tp1_stop_price, 8),
        "tp1_stop_price": round(tp1_stop_price, 8),
        "tp2_stop_price": round(tp2_stop_price, 8),
        "tp1_fraction": float(profile["tp1_fraction"]),
        "tp2_fraction": float(profile["tp2_fraction"]),
        "trail_ratio": float(profile["trail_ratio"]),
        "next_take_profit_price": round(tp1_price, 8),
        "risk_plan": _render_dynamic_risk_plan(
            profile_name=str(profile["name"]),
            space_pct=space_pct,
            tp1_r=float(profile["tp1_r"]),
            tp2_r=float(profile["tp2_r"]),
            trail_ratio=float(profile["trail_ratio"]),
        ),
    }


def _structural_stop_space_pct(
    side: Decision,
    ticker: MarketTicker,
    entry_price: float,
) -> float:
    if entry_price <= 0:
        return 0.0
    atr_abs = entry_price * max(0.0, ticker.atr_15m_pct) / 100.0
    buffer_abs = atr_abs * _env_float("YAOBI_EXECUTION_STRUCTURE_ATR_BUFFER", 0.45)
    if side == Decision.LONG:
        structure_low = _safe_finite_float(ticker.structure_low_15m, 0.0)
        if structure_low <= 0 or structure_low >= entry_price:
            return 0.0
        stop = max(0.0, structure_low - buffer_abs)
        return ((entry_price - stop) / entry_price) * 100

    structure_high = _safe_finite_float(ticker.structure_high_15m, 0.0)
    if structure_high <= entry_price:
        return 0.0
    stop = structure_high + buffer_abs
    return ((stop - entry_price) / entry_price) * 100


def _select_risk_profile(signal: TradeSignal) -> Dict[str, float | str]:
    opportunity = signal.opportunity
    token = opportunity.token
    tags = set(opportunity.reasoning.tags)
    crowded_tags = {
        LogicTag.BLOWOFF_REVERSAL,
        LogicTag.CROWDING_RISK,
        LogicTag.WHALE_WASH,
    }
    is_crowded = any(tag in tags for tag in crowded_tags)
    flow_aligned = _flow_is_aligned(signal.side, opportunity)
    is_trend = (
        token.score.final_score >= 78
        and token.sentiment.heat_score >= 70
        and token.score.oi_component >= 55
        and flow_aligned
        and not is_crowded
    )

    if is_crowded:
        return _CROWDED_PROFILE
    if is_trend:
        return _TREND_PROFILE
    return _STANDARD_PROFILE


def _flow_is_aligned(side: Decision, opportunity: Opportunity) -> bool:
    holding = opportunity.token.holding
    if side == Decision.LONG:
        return (
            holding.large_order_net_inflow > 0
            and opportunity.token.score.oi_component >= 45
        )
    return (
        holding.large_order_net_inflow < 0
        or LogicTag.BLOWOFF_REVERSAL in set(opportunity.reasoning.tags)
        or LogicTag.CROWDING_RISK in set(opportunity.reasoning.tags)
    )


def _render_dynamic_risk_plan(
    profile_name: str,
    space_pct: float,
    tp1_r: float,
    tp2_r: float,
    trail_ratio: float,
) -> str:
    profile_label = {
        "trend": "趋势推进",
        "standard": "标准突破",
        "crowded": "拥挤回落",
    }.get(profile_name, profile_name)
    return (
        f"动态空间 {space_pct:.2f}% | {profile_label} | "
        f"分批止盈 {tp1_r:.1f}R / {tp2_r:.1f}R | "
        f"尾仓回撤保护 {trail_ratio * 100:.0f}%"
    )


def _momentum_warning_count(
    position: Dict[str, Any],
    ticker: MarketTicker,
    opportunity: Opportunity | None,
) -> int:
    if opportunity is None:
        return 0

    decision = str(position.get("decision", ""))
    holding = opportunity.token.holding
    heat_score = opportunity.token.sentiment.heat_score
    oi_component = opportunity.token.score.oi_component
    tags = set(opportunity.reasoning.tags)
    warnings = 0

    if decision == Decision.LONG.value:
        warnings += int(ticker.price_change_5m <= -0.8)
        warnings += int(ticker.price_change_15m <= -1.8)
        warnings += int(holding.large_order_net_inflow < 0)
        warnings += int(
            float(position.get("oi_peak", oi_component)) >= 50
            and oi_component <= max(15.0, float(position.get("oi_peak", oi_component)) * 0.65)
        )
        warnings += int(heat_score <= float(position.get("heat_peak", heat_score)) - 12.0)
        warnings += int(
            LogicTag.BLOWOFF_REVERSAL in tags or LogicTag.CROWDING_RISK in tags
        )
    else:
        warnings += int(ticker.price_change_5m >= 0.8)
        warnings += int(ticker.price_change_15m >= 1.8)
        warnings += int(holding.large_order_net_inflow > 0)
        warnings += int(
            float(position.get("oi_peak", oi_component)) >= 50
            and oi_component <= max(15.0, float(position.get("oi_peak", oi_component)) * 0.65)
        )
        warnings += int(heat_score >= float(position.get("heat_floor", heat_score)) + 12.0)
        warnings += int(LogicTag.LOW_BASE_REBOUND in tags)

    return warnings


def _momentum_exit_threshold(
    *,
    position: Dict[str, Any],
    base_threshold: int,
    high_score: float,
    high_score_threshold: int,
) -> int:
    score = _safe_finite_float(position.get("open_score"), 0.0)
    if score > high_score:
        return max(base_threshold, high_score_threshold)
    return max(1, base_threshold)


def _momentum_exit_price_oi_confirmed(
    *,
    position: Dict[str, Any],
    ticker: MarketTicker,
    opportunity: Opportunity | None,
    oi_drop_ratio: float,
) -> bool:
    if opportunity is None:
        return False

    decision = str(position.get("decision", ""))
    if decision == Decision.LONG.value:
        price_weakened = ticker.price_change_5m <= -0.8 or ticker.price_change_15m <= -1.8
    else:
        price_weakened = ticker.price_change_5m >= 0.8 or ticker.price_change_15m >= 1.8
    if not price_weakened:
        return False

    current_oi_component = _safe_finite_float(opportunity.token.score.oi_component, 0.0)
    oi_peak = _safe_finite_float(position.get("oi_peak"), current_oi_component)
    if oi_peak <= 0:
        return False
    oi_floor = max(15.0, oi_peak * (1.0 - _clamp(oi_drop_ratio, 0.0, 0.95)))
    return current_oi_component <= oi_floor


def _bootstrap_legacy_position(
    position: Dict[str, Any],
    ticker: MarketTicker,
    opportunity: Opportunity | None,
) -> None:
    entry_price = float(position.get("entry_price", ticker.price))
    stop_loss_price = float(position.get("stop_loss_price", entry_price))
    decision = Decision(str(position.get("decision", Decision.WATCH.value)))
    if decision == Decision.LONG:
        space_pct = ((entry_price - stop_loss_price) / max(entry_price, 1e-9)) * 100
    else:
        space_pct = ((stop_loss_price - entry_price) / max(entry_price, 1e-9)) * 100
    space_pct = _clamp(space_pct, 1.0, 5.5)
    oi_component = opportunity.token.score.oi_component if opportunity else 50.0
    heat_score = opportunity.token.sentiment.heat_score if opportunity else 50.0

    position.setdefault("initial_quantity", float(position.get("quantity", 0.0)))
    position.setdefault("remaining_quantity", float(position.get("quantity", 0.0)))
    position.setdefault("tp1_price", float(position.get("take_profit_price", entry_price)))
    position.setdefault("tp2_price", float(position.get("take_profit_price", entry_price)))
    position.setdefault("tp1_stop_price", entry_price)
    position.setdefault("tp2_stop_price", entry_price)
    position.setdefault("tp1_fraction", _STANDARD_PROFILE["tp1_fraction"])
    position.setdefault("tp2_fraction", _STANDARD_PROFILE["tp2_fraction"])
    position.setdefault("tp1_hit", False)
    position.setdefault("tp2_hit", False)
    position.setdefault("break_even_price", entry_price)
    position.setdefault("trail_ratio", _STANDARD_PROFILE["trail_ratio"])
    position.setdefault("trail_active", False)
    position.setdefault("strategy", "dynamic_space_momentum")
    position.setdefault("risk_profile", "legacy")
    position.setdefault("risk_space_pct", round(space_pct, 2))
    position.setdefault("phase", "legacy")
    position.setdefault("peak_price", entry_price)
    position.setdefault("trough_price", entry_price)
    position.setdefault("stop_breach_since", "")
    position.setdefault("heat_peak", heat_score)
    position.setdefault("heat_floor", heat_score)
    position.setdefault("oi_peak", oi_component)
    position.setdefault("oi_floor", oi_component)
    position.setdefault("momentum_trim_done", False)


def _target_reached(position: Dict[str, Any], current_price: float, target_price: float) -> bool:
    if target_price <= 0:
        return False
    decision = str(position.get("decision", ""))
    if decision == Decision.LONG.value:
        return current_price >= target_price
    return current_price <= target_price


def _stop_hit(position: Dict[str, Any], current_price: float) -> bool:
    stop_loss_price = float(position.get("stop_loss_price", 0.0))
    if stop_loss_price <= 0:
        return False
    decision = str(position.get("decision", ""))
    if decision == Decision.LONG.value:
        return current_price <= stop_loss_price
    return current_price >= stop_loss_price


def _locked_profit_stop_price(position: Dict[str, Any]) -> float:
    decision = str(position.get("decision", ""))
    entry_price = _safe_finite_float(position.get("entry_price"), 0.0)
    if entry_price <= 0:
        return 0.0

    raw_locked_stop = 0.0
    if bool(position.get("tp2_hit")) or bool(position.get("trail_active")):
        raw_locked_stop = _safe_finite_float(position.get("tp2_stop_price"), 0.0)
    elif bool(position.get("tp1_hit")):
        raw_locked_stop = max(
            _safe_finite_float(position.get("tp1_stop_price"), 0.0),
            _safe_finite_float(position.get("break_even_price"), 0.0),
        )
    else:
        return 0.0

    if raw_locked_stop <= 0:
        return round(entry_price, 8)

    if decision == Decision.LONG.value:
        return round(max(entry_price, raw_locked_stop), 8)
    if decision == Decision.SHORT.value:
        return round(min(entry_price, raw_locked_stop), 8)
    return 0.0


def _position_reentry_wall(position: Dict[str, Any]) -> float:
    decision = str(position.get("decision", ""))
    if decision == Decision.LONG.value:
        wall = _safe_finite_float(position.get("peak_price"), 0.0)
    elif decision == Decision.SHORT.value:
        wall = _safe_finite_float(position.get("trough_price"), 0.0)
    else:
        wall = 0.0
    if wall <= 0:
        wall = _safe_finite_float(position.get("close_price"), 0.0)
    if wall <= 0:
        wall = _safe_finite_float(position.get("entry_price"), 0.0)
    return round(wall, 8)


def _event_reentry_wall(event: Dict[str, Any]) -> float:
    wall = _safe_finite_float(event.get("reentry_wall_price"), 0.0)
    if wall > 0:
        return wall
    side = str(event.get("side", ""))
    if side == Decision.LONG.value:
        wall = _safe_finite_float(event.get("peak_price"), 0.0)
    elif side == Decision.SHORT.value:
        wall = _safe_finite_float(event.get("trough_price"), 0.0)
    if wall <= 0:
        wall = _safe_finite_float(event.get("close_price"), 0.0)
    if wall <= 0:
        wall = _safe_finite_float(event.get("entry_price"), 0.0)
    return round(wall, 8)


def _exchange_emergency_stop_price(
    decision: Decision,
    entry_price: float,
    logical_stop_price: float,
    extra_pct: float,
) -> float:
    if entry_price <= 0 or logical_stop_price <= 0:
        return logical_stop_price
    extra = max(0.0, extra_pct) / 100.0
    if decision == Decision.LONG:
        return round(min(logical_stop_price, entry_price * (1.0 - extra)), 8)
    return round(max(logical_stop_price, entry_price * (1.0 + extra)), 8)


def _tighten_stop(decision: str, current_stop: float, new_stop: float) -> float:
    if current_stop <= 0:
        return round(new_stop, 8)
    if decision == Decision.LONG.value:
        return round(max(current_stop, new_stop), 8)
    return round(min(current_stop, new_stop), 8)


def _position_pnl_pct(decision: str, entry_price: float, current_price: float) -> float:
    if entry_price <= 0:
        return 0.0
    if decision == Decision.LONG.value:
        return ((current_price - entry_price) / entry_price) * 100
    return ((entry_price - current_price) / entry_price) * 100


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _safe_finite_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(result):
        return default
    return result


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, str(default)).strip()
    try:
        return float(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if not normalized:
        return default
    return normalized in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, str(default)).strip()
    try:
        return int(raw)
    except ValueError:
        return default


def _event_group_key(event: Dict[str, Any]) -> str:
    symbol = str(event.get("symbol", "")).upper()
    side = _normalized_group_side(event)
    opened_at = str(event.get("opened_at", ""))
    return f"{symbol}|{side}|{opened_at}"


def _normalized_group_side(event: Dict[str, Any]) -> str:
    side = str(event.get("side", "")).strip()
    if side in {Decision.LONG.value, Decision.SHORT.value}:
        return side
    normalized = side.upper()
    if normalized == "BUY":
        return Decision.LONG.value
    if normalized == "SELL":
        return Decision.SHORT.value
    decision = str(event.get("decision", "")).strip()
    if decision in {Decision.LONG.value, Decision.SHORT.value}:
        return decision
    return side


def _event_timestamp(event: Dict[str, Any]) -> datetime | None:
    raw = (
        str(event.get("timestamp", "")).strip()
        or str(event.get("closed_at", "")).strip()
        or str(event.get("opened_at", "")).strip()
    )
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_loss_stop_event(event: Dict[str, Any]) -> bool:
    if str(event.get("status", "")) != "CLOSED":
        return False
    reason = str(event.get("reason", ""))
    if reason not in {"stop_loss", "protective_stop", "momentum_exit"}:
        return False
    pnl_pct = _safe_finite_float(event.get("pnl_pct"), 0.0)
    return pnl_pct <= 0.0


def _effective_close_reason(reason: str, pnl_pct: float) -> str:
    if reason == "stop_loss" and pnl_pct > 0:
        return "protective_stop"
    return reason


def _append_execution_event(
    events: List[Dict[str, Any]],
    *,
    symbol: str,
    side: str,
    status: str,
    mode: str,
    reason: str,
    quantity: float,
    entry_price: float,
    stop_loss_price: float,
    take_profit_price: float,
    opened_at: str,
    closed_at: str = "",
    close_price: float = 0.0,
    pnl_pct: float = 0.0,
    order_id: str = "",
    remaining_quantity: float = 0.0,
    strategy: str = "",
    phase: str = "",
    open_score: float = 0.0,
    peak_price: float = 0.0,
    trough_price: float = 0.0,
    reentry_wall_price: float = 0.0,
    audit_tag: str = "",
) -> None:
    event_time = closed_at or opened_at or datetime.now(timezone.utc).isoformat()
    events.append(
        asdict(
            ExecutionRecord(
                symbol=symbol,
                side=side,
                status=status,
                mode=mode,
                reason=reason,
                quantity=quantity,
                entry_price=entry_price,
                stop_loss_price=stop_loss_price,
                take_profit_price=take_profit_price,
                opened_at=opened_at,
                timestamp=event_time,
                closed_at=closed_at,
                close_price=close_price,
                pnl_pct=pnl_pct,
                order_id=order_id,
                remaining_quantity=remaining_quantity,
                strategy=strategy,
                phase=phase,
                open_score=open_score,
                peak_price=peak_price,
                trough_price=trough_price,
                reentry_wall_price=reentry_wall_price,
                audit_tag=audit_tag,
            )
        )
    )


def _classify_exchange_close_audit_tag(order: Mapping[str, Any]) -> str:
    order_type = str(order.get("type", "")).upper()
    close_position = str(order.get("closePosition", "")).lower() == "true"
    reduce_only = str(order.get("reduceOnly", "")).lower() == "true"
    client_order_id = str(order.get("clientOrderId", "")).lower()
    if order_type == "MARKET" and close_position and reduce_only:
        if "autoclose" in client_order_id:
            return "exchange_force_close"
        return "exchange_close_position_market"
    if order_type == "STOP_MARKET":
        return "exchange_stop_market"
    if order_type == "TAKE_PROFIT_MARKET":
        return "exchange_take_profit_market"
    if reduce_only:
        return "exchange_reduce_only_fill"
    return "exchange_sync_order_fill"


def _exchange_ms_to_iso(value: Any) -> str:
    raw = _safe_finite_float(value, 0.0)
    if raw <= 0:
        return ""
    try:
        return datetime.fromtimestamp(raw / 1000.0, tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


def _iso_to_timestamp(value: str) -> float:
    text = str(value or "").strip()
    if not text:
        return 0.0
    normalized = text.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized).timestamp()
    except ValueError:
        return 0.0


def _iso_to_ms(value: str) -> int:
    timestamp = _iso_to_timestamp(value)
    return int(timestamp * 1000) if timestamp > 0 else 0


def _sanitize_json_payload(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: _sanitize_json_payload(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_sanitize_json_payload(item) for item in value]
    return value


def _build_closed_trade_stats(records: List[Dict[str, Any]]) -> Dict[str, float | int]:
    grouped: Dict[str, Dict[str, float]] = {}
    for item in records:
        if not isinstance(item, dict):
            continue
        symbol = str(item.get("symbol", "")).upper()
        side = str(item.get("side", ""))
        opened_at = str(item.get("opened_at", ""))
        key = f"{symbol}|{side}|{opened_at}"
        group = grouped.setdefault(
            key,
            {"pnl": 0.0, "entry_value": 0.0},
        )
        qty = _safe_finite_float(item.get("quantity"), 0.0)
        entry = _safe_finite_float(item.get("entry_price"), 0.0)
        exit_price = _safe_finite_float(item.get("close_price"), 0.0)
        if qty <= 0 or entry <= 0:
            continue
        side_sign = -1.0 if side == Decision.SHORT.value else 1.0
        pnl = qty * (exit_price - entry) * side_sign
        group["pnl"] += pnl
        group["entry_value"] += qty * entry

    wins = 0
    losses = 0
    total_pnl = 0.0
    total_entry = 0.0
    for payload in grouped.values():
        pnl = float(payload.get("pnl", 0.0))
        entry_value = float(payload.get("entry_value", 0.0))
        total_pnl += pnl
        total_entry += entry_value
        if pnl > 0:
            wins += 1
        elif pnl < 0:
            losses += 1

    total_count = len(grouped)
    total_pct = (total_pnl / total_entry * 100.0) if total_entry > 0 else 0.0
    return {
        "count": total_count,
        "wins": wins,
        "losses": losses,
        "total_pnl": round(total_pnl, 6),
        "total_pct": round(total_pct, 6),
    }


def _build_closed_insights(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    day_seconds = 24 * 60 * 60
    recent_pnl = 0.0
    recent_entry = 0.0
    recent_count = 0
    by_symbol: Dict[str, float] = {}

    for item in records:
        if not isinstance(item, dict):
            continue
        symbol = str(item.get("symbol", "")).upper() or "--"
        side = str(item.get("side", ""))
        qty = _safe_finite_float(item.get("quantity"), 0.0)
        entry = _safe_finite_float(item.get("entry_price"), 0.0)
        close_price = _safe_finite_float(item.get("close_price"), 0.0)
        if qty <= 0 or entry <= 0:
            continue
        side_sign = -1.0 if side == Decision.SHORT.value else 1.0
        pnl = qty * (close_price - entry) * side_sign
        entry_value = qty * entry
        by_symbol[symbol] = by_symbol.get(symbol, 0.0) + pnl

        event_dt = _event_timestamp(item)
        if event_dt is None:
            continue
        if (now - event_dt).total_seconds() <= day_seconds:
            recent_pnl += pnl
            recent_entry += entry_value
            recent_count += 1

    recent_pct = (recent_pnl / recent_entry * 100.0) if recent_entry > 0 else 0.0
    symbol_rows = sorted(by_symbol.items(), key=lambda pair: pair[1], reverse=True)
    best = symbol_rows[0] if symbol_rows else None
    worst = symbol_rows[-1] if symbol_rows else None

    return {
        "recent_24h": {
            "pnl": round(recent_pnl, 6),
            "pct": round(recent_pct, 6),
            "count": recent_count,
        },
        "symbol_pnl": {
            "best_symbol": best[0] if best else "--",
            "best_pnl": round(float(best[1]), 6) if best else 0.0,
            "worst_symbol": worst[0] if worst else "--",
            "worst_pnl": round(float(worst[1]), 6) if worst else 0.0,
        },
    }


def _floor_to_step(value: float, step_size: float) -> Decimal:
    if step_size <= 0:
        return Decimal(str(value))
    value_decimal = Decimal(str(value))
    step_decimal = Decimal(str(step_size))
    steps = (value_decimal / step_decimal).to_integral_value(rounding=ROUND_DOWN)
    return steps * step_decimal


def _ceil_to_step(value: float, step_size: float) -> Decimal:
    if step_size <= 0:
        return Decimal(str(value))
    value_decimal = Decimal(str(value))
    step_decimal = Decimal(str(step_size))
    steps = (value_decimal / step_decimal).to_integral_value(rounding=ROUND_UP)
    return steps * step_decimal


def _extract_order_id(response: Any) -> str:
    if not isinstance(response, dict):
        return ""
    if "algoId" in response:
        try:
            return f"algo:{int(response['algoId'])}"
        except (TypeError, ValueError):
            return ""
    if "orderId" not in response:
        return ""
    try:
        return str(int(response["orderId"]))
    except (TypeError, ValueError):
        return ""


def _algo_order_id(order: Dict[str, Any]) -> str:
    try:
        return f"algo:{int(order.get('algoId'))}"
    except (TypeError, ValueError):
        return ""


def _find_matching_stop_algo(
    orders: List[Dict[str, Any]],
    trigger_price: float,
) -> Dict[str, Any] | None:
    tolerance = max(abs(trigger_price) * 0.000001, 1e-12)
    for order in orders:
        order_trigger = _safe_finite_float(order.get("triggerPrice"), 0.0)
        if abs(order_trigger - trigger_price) <= tolerance:
            return order
    return None


def _response_error(response: Any) -> str:
    if isinstance(response, dict):
        code = response.get("code")
        message = response.get("msg") or response.get("message")
        if code or message:
            return f"code={code} msg={message}"
        return json.dumps(response, ensure_ascii=False)[:180]
    return str(response)


def _format_decimal(value: float) -> str:
    return format(Decimal(str(value)).normalize(), "f")

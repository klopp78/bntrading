from __future__ import annotations

import asyncio
import unittest
from dataclasses import replace

from yaobi_scanner_pro.config import ExecutionConfig
from yaobi_scanner_pro.execution import (
    BinanceFuturesExecutionEngine,
    _build_dynamic_risk_state,
    _effective_close_reason,
    _event_reentry_wall,
    _extract_order_id,
    _floor_to_step,
    _momentum_exit_price_oi_confirmed,
    _momentum_exit_threshold,
    _momentum_warning_count,
    _tighten_stop,
    _trim_events,
)
from yaobi_scanner_pro.models import (
    Decision,
    DemonToken,
    HoldingAnalysis,
    LogicTag,
    MarketSentiment,
    MarketTicker,
    Opportunity,
    ReasoningResult,
    ScoreBreakdown,
)
from yaobi_scanner_pro.signal_engine import TradeSignal


def build_opportunity(
    *,
    decision: Decision = Decision.LONG,
    tags: list[LogicTag] | None = None,
    score_final: float = 82.0,
    oi_component: float = 68.0,
    heat_score: float = 76.0,
    inflow: float = 2_500_000.0,
) -> Opportunity:
    ticker = MarketTicker(
        symbol="TESTUSDT",
        price=100.0,
        price_change_24h=12.0,
        quote_volume_24h=100_000_000.0,
        volume_zscore=6.0,
        high_price_24h=108.0,
        low_price_24h=95.0,
        price_change_5m=0.4,
        price_change_15m=2.1,
        price_change_1h=3.6,
        recent_volume_ratio=1.2,
        pullback_from_1h_high_pct=2.5,
        rebound_from_1h_low_pct=4.0,
        range_position_1h_pct=72.0,
        last_candle_close_position_pct=80.0,
    )
    sentiment = MarketSentiment(
        symbol="TESTUSDT",
        heat_score=heat_score,
        resonance_score=82.0,
        source_breakdown={},
        keywords=["#okx-radar"],
    )
    holding = HoldingAnalysis(
        symbol="TESTUSDT",
        oi_change_pct=18.0,
        large_order_net_inflow=inflow,
        long_short_ratio=1.22,
        funding_rate=0.0002,
    )
    score = ScoreBreakdown(
        volume_component=88.0,
        oi_component=oi_component,
        social_component=74.0,
        final_score=score_final,
    )
    reasoning = ReasoningResult(
        symbol="TESTUSDT",
        decision=decision,
        tags=tags or [LogicTag.NARRATIVE_CATALYST, LogicTag.MOMENTUM_RELAY],
        insight="x",
        risk_note="y",
    )
    return Opportunity(
        token=DemonToken(
            symbol="TESTUSDT",
            ticker=ticker,
            holding=holding,
            sentiment=sentiment,
            alpha_signal=None,
            score=score,
        ),
        reasoning=reasoning,
    )


class DynamicExecutionStrategyTests(unittest.TestCase):
    def build_engine(self) -> BinanceFuturesExecutionEngine:
        return BinanceFuturesExecutionEngine(
            ExecutionConfig(
                enabled=True,
                exchange="binance_futures",
                environment="demo",
                use_test_order=False,
                api_key="k",
                api_secret="s",
                position_size_usdt=50.0,
                leverage=3,
                margin_type="ISOLATED",
                stop_loss_pct=3.0,
                take_profit_pct=6.0,
                max_open_positions=3,
                symbol_cooldown_seconds=3600,
                recv_window_ms=5000,
                state_file="logs/test_execution_state.json",
            )
        )

    def test_trend_profile_uses_wider_space_and_two_targets(self) -> None:
        opportunity = build_opportunity()
        signal = TradeSignal(
            opportunity=opportunity,
            side=Decision.LONG,
            trigger="t",
            invalidation="i",
            risk_plan="r",
            reason="ok",
        )

        risk_state = _build_dynamic_risk_state(signal, 100.0)

        self.assertEqual(risk_state["profile"], "trend")
        self.assertGreater(risk_state["tp2_price"], risk_state["tp1_price"])
        self.assertGreater(risk_state["tp1_price"], 100.0)

    def test_crowded_profile_uses_late_profit_ladder(self) -> None:
        trend_opportunity = build_opportunity()
        crowded_opportunity = build_opportunity(
            tags=[LogicTag.BLOWOFF_REVERSAL, LogicTag.CROWDING_RISK],
        )
        trend_signal = TradeSignal(
            opportunity=trend_opportunity,
            side=Decision.LONG,
            trigger="t",
            invalidation="i",
            risk_plan="r",
            reason="ok",
        )
        crowded_signal = TradeSignal(
            opportunity=crowded_opportunity,
            side=Decision.LONG,
            trigger="t",
            invalidation="i",
            risk_plan="r",
            reason="ok",
        )

        trend_risk = _build_dynamic_risk_state(trend_signal, 100.0)
        crowded_risk = _build_dynamic_risk_state(crowded_signal, 100.0)

        self.assertEqual(crowded_risk["profile"], "crowded")
        self.assertGreaterEqual(crowded_risk["space_pct"], trend_risk["space_pct"])
        self.assertGreater(crowded_risk["tp1_price"], trend_risk["tp1_price"])

    def test_momentum_warnings_stack_for_long_position(self) -> None:
        opportunity = build_opportunity(
            tags=[LogicTag.BLOWOFF_REVERSAL],
            score_final=60.0,
            oi_component=30.0,
            heat_score=60.0,
            inflow=-1_000.0,
        )
        warning_ticker = MarketTicker(
            symbol="TESTUSDT",
            price=101.0,
            price_change_24h=10.0,
            quote_volume_24h=100_000_000.0,
            volume_zscore=6.0,
            price_change_5m=-1.2,
            price_change_15m=-2.4,
            price_change_1h=-1.0,
            recent_volume_ratio=1.0,
            pullback_from_1h_high_pct=5.0,
            rebound_from_1h_low_pct=1.0,
            range_position_1h_pct=40.0,
            last_candle_close_position_pct=30.0,
        )
        position = {
            "decision": Decision.LONG.value,
            "heat_peak": 76.0,
            "heat_floor": 76.0,
            "oi_peak": 68.0,
            "oi_floor": 68.0,
        }

        warnings = _momentum_warning_count(position, warning_ticker, opportunity)

        self.assertGreaterEqual(warnings, 3)

    def test_momentum_exit_threshold_raises_for_high_score(self) -> None:
        threshold = _momentum_exit_threshold(
            position={"open_score": 76.0},
            base_threshold=3,
            high_score=75.0,
            high_score_threshold=4,
        )
        self.assertEqual(threshold, 4)

    def test_momentum_exit_threshold_keeps_default_for_normal_score(self) -> None:
        threshold = _momentum_exit_threshold(
            position={"open_score": 72.0},
            base_threshold=3,
            high_score=75.0,
            high_score_threshold=4,
        )
        self.assertEqual(threshold, 3)

    def test_momentum_exit_requires_price_and_oi_weakening(self) -> None:
        opportunity = build_opportunity(
            score_final=78.0,
            oi_component=40.0,
            heat_score=65.0,
            inflow=-1_000.0,
        )
        warning_ticker = MarketTicker(
            symbol="TESTUSDT",
            price=101.0,
            price_change_24h=10.0,
            quote_volume_24h=100_000_000.0,
            volume_zscore=6.0,
            price_change_5m=-1.1,
            price_change_15m=-2.2,
            price_change_1h=-1.0,
            recent_volume_ratio=1.0,
            pullback_from_1h_high_pct=5.0,
            rebound_from_1h_low_pct=1.0,
            range_position_1h_pct=40.0,
            last_candle_close_position_pct=30.0,
        )
        position = {
            "decision": Decision.LONG.value,
            "oi_peak": 68.0,
        }
        self.assertTrue(
            _momentum_exit_price_oi_confirmed(
                position=position,
                ticker=warning_ticker,
                opportunity=opportunity,
                oi_drop_ratio=0.35,
            )
        )

    def test_momentum_exit_rejects_when_oi_not_weak(self) -> None:
        opportunity = build_opportunity(
            score_final=78.0,
            oi_component=62.0,
            heat_score=65.0,
            inflow=-1_000.0,
        )
        warning_ticker = MarketTicker(
            symbol="TESTUSDT",
            price=101.0,
            price_change_24h=10.0,
            quote_volume_24h=100_000_000.0,
            volume_zscore=6.0,
            price_change_5m=-1.1,
            price_change_15m=-2.2,
            price_change_1h=-1.0,
            recent_volume_ratio=1.0,
            pullback_from_1h_high_pct=5.0,
            rebound_from_1h_low_pct=1.0,
            range_position_1h_pct=40.0,
            last_candle_close_position_pct=30.0,
        )
        position = {
            "decision": Decision.LONG.value,
            "oi_peak": 68.0,
        }
        self.assertFalse(
            _momentum_exit_price_oi_confirmed(
                position=position,
                ticker=warning_ticker,
                opportunity=opportunity,
                oi_drop_ratio=0.35,
            )
        )

    def test_tighten_stop_never_widens_long_risk(self) -> None:
        self.assertEqual(_tighten_stop(Decision.LONG.value, 97.0, 101.5), 101.5)
        self.assertEqual(_tighten_stop(Decision.LONG.value, 101.5, 99.0), 101.5)

    def test_exchange_sync_close_clears_local_open_position(self) -> None:
        engine = self.build_engine()
        position = {
            "symbol": "ORCAUSDT",
            "decision": Decision.LONG.value,
            "mode": "demo",
            "strategy": "dynamic_space_momentum",
            "phase": "stage_2",
            "quantity": 22.5,
            "remaining_quantity": 22.5,
            "entry_price": 1.578,
            "stop_loss_price": 1.58,
            "take_profit_price": 1.71,
            "opened_at": "2026-04-26T07:40:36+00:00",
        }
        events: list[dict] = []

        asyncio.run(
            engine._mark_position_synced_closed(
                position=position,
                current_price=1.716,
                reason="exchange_sync_close",
                events=events,
            )
        )

        self.assertEqual(position["status"], "CLOSED")
        self.assertEqual(position["quantity"], 0.0)
        self.assertEqual(position["remaining_quantity"], 0.0)
        self.assertEqual(events[-1]["reason"], "exchange_sync_close")
        self.assertEqual(events[-1]["status"], "CLOSED")

    def test_exchange_sync_partial_reduces_local_quantity(self) -> None:
        engine = self.build_engine()
        position = {
            "symbol": "ORCAUSDT",
            "decision": Decision.LONG.value,
            "mode": "demo",
            "strategy": "dynamic_space_momentum",
            "phase": "stage_2",
            "quantity": 22.5,
            "remaining_quantity": 22.5,
            "entry_price": 1.578,
            "stop_loss_price": 1.58,
            "take_profit_price": 1.71,
            "opened_at": "2026-04-26T07:40:36+00:00",
        }
        events: list[dict] = []

        engine._mark_position_synced_partial(
            position=position,
            actual_quantity=12.9,
            current_price=1.687,
            reason="exchange_sync_partial",
            events=events,
        )

        self.assertEqual(position["quantity"], 12.9)
        self.assertEqual(position["remaining_quantity"], 12.9)
        self.assertEqual(events[-1]["quantity"], 9.6)
        self.assertEqual(events[-1]["reason"], "exchange_sync_partial")
        self.assertEqual(events[-1]["status"], "PARTIAL")

    def test_floor_to_step_respects_integer_contract_step(self) -> None:
        self.assertEqual(float(_floor_to_step(3623.1884, 1.0)), 3623.0)
        self.assertEqual(float(_floor_to_step(324.6753, 1.0)), 324.0)

    def test_floor_to_step_respects_decimal_contract_step(self) -> None:
        self.assertEqual(float(_floor_to_step(32.1884, 0.1)), 32.1)
        self.assertEqual(float(_floor_to_step(32.1884, 0.001)), 32.188)

    def test_effective_close_reason_marks_profitable_stop_as_protective(self) -> None:
        self.assertEqual(_effective_close_reason("stop_loss", 1.25), "protective_stop")
        self.assertEqual(_effective_close_reason("stop_loss", -0.25), "stop_loss")
        self.assertEqual(_effective_close_reason("tp1", 1.25), "tp1")

    def test_trim_events_keeps_whole_trade_lifecycle(self) -> None:
        state = {
            "events": [
                *[
                {
                    "symbol": f"X{i}USDT",
                    "side": "SHORT",
                    "opened_at": f"2026-01-01T00:00:{i:02d}+00:00",
                    "status": "OPEN",
                }
                for i in range(300)
                ],
                {
                    "symbol": "AAAUSDT",
                    "side": "LONG",
                    "opened_at": "2026-01-01T00:00:00+00:00",
                    "status": "OPEN",
                },
                {
                    "symbol": "AAAUSDT",
                    "side": "LONG",
                    "opened_at": "2026-01-01T00:00:00+00:00",
                    "status": "PARTIAL",
                },
                {
                    "symbol": "AAAUSDT",
                    "side": "LONG",
                    "opened_at": "2026-01-01T00:00:00+00:00",
                    "status": "CLOSED",
                },
            ],
        }
        _trim_events(state)
        keys = [
            f"{item.get('symbol')}|{item.get('side')}|{item.get('opened_at')}"
            for item in state.get("events", [])
            if item.get("symbol") == "AAAUSDT"
        ]
        self.assertEqual(
            keys,
            [
                "AAAUSDT|LONG|2026-01-01T00:00:00+00:00",
                "AAAUSDT|LONG|2026-01-01T00:00:00+00:00",
                "AAAUSDT|LONG|2026-01-01T00:00:00+00:00",
            ],
        )

    def test_tp1_gap_guard_for_short_avoids_stop_too_close(self) -> None:
        engine = self.build_engine()
        position = {
            "decision": Decision.SHORT.value,
            "entry_price": 0.0038984,
            "tp1_price": 0.00385162,
            "stop_loss_price": 0.00385292,
        }
        engine._enforce_tp1_stop_gap(position)
        self.assertGreater(
            float(position["stop_loss_price"]),
            0.00385162,
        )

    def test_trailing_stop_never_falls_below_tp2_locked_profit_for_long(self) -> None:
        engine = self.build_engine()
        position = {
            "decision": Decision.LONG.value,
            "entry_price": 100.0,
            "peak_price": 110.0,
            "stop_loss_price": 108.0,
            "tp2_stop_price": 103.0,
            "tp2_hit": True,
            "trail_active": True,
            "trail_ratio": 0.20,
        }

        engine._update_trailing_stop(position, 101.0)

        self.assertEqual(float(position["stop_loss_price"]), 103.0)

    def test_tp1_stop_never_falls_below_break_even_for_long(self) -> None:
        engine = self.build_engine()
        position = {
            "decision": Decision.LONG.value,
            "entry_price": 100.0,
            "stop_loss_price": 101.5,
            "tp1_stop_price": 101.5,
            "break_even_price": 101.5,
            "tp1_hit": True,
        }

        engine._enforce_min_stop_distance(position, 99.0)

        self.assertEqual(float(position["stop_loss_price"]), 101.5)

    def test_new_standard_ladder_uses_wider_stop_and_later_tp(self) -> None:
        opportunity = build_opportunity(score_final=60.0, oi_component=40.0, heat_score=50.0)
        signal = TradeSignal(
            opportunity=opportunity,
            side=Decision.LONG,
            trigger="t",
            invalidation="i",
            risk_plan="r",
            reason="ok",
        )

        risk_state = _build_dynamic_risk_state(signal, 100.0)

        self.assertEqual(risk_state["profile"], "standard")
        self.assertGreaterEqual(risk_state["space_pct"], 2.0)
        self.assertEqual(risk_state["tp1_fraction"], 0.25)
        self.assertEqual(risk_state["tp2_fraction"], 0.25)
        self.assertGreaterEqual(risk_state["tp1_price"], 103.6)
        self.assertGreaterEqual(risk_state["tp2_price"], 108.0)

    def test_initial_stop_uses_structure_and_atr_when_wider_than_percent(self) -> None:
        opportunity = build_opportunity(score_final=60.0, oi_component=40.0, heat_score=50.0)
        ticker = replace(
            opportunity.token.ticker,
            atr_15m_pct=1.0,
            structure_low_15m=95.0,
        )
        opportunity = replace(
            opportunity,
            token=replace(opportunity.token, ticker=ticker),
        )
        signal = TradeSignal(
            opportunity=opportunity,
            side=Decision.LONG,
            trigger="t",
            invalidation="i",
            risk_plan="r",
            reason="ok",
        )

        risk_state = _build_dynamic_risk_state(signal, 100.0)

        self.assertGreaterEqual(risk_state["space_pct"], 5.0)
        self.assertLess(risk_state["stop_loss_price"], 95.1)

    def test_reentry_wall_blocks_same_side_until_breakout(self) -> None:
        engine = self.build_engine()
        state = {
            "events": [
                {
                    "symbol": "PENGUUSDT",
                    "side": Decision.LONG.value,
                    "status": "CLOSED",
                    "opened_at": "2026-04-28T01:00:00+00:00",
                    "close_price": 0.010,
                    "peak_price": 0.011,
                    "reentry_wall_price": 0.011,
                }
            ]
        }

        allowed, reason = engine._allow_symbol_reentry(
            state,
            "PENGUUSDT",
            Decision.LONG,
            0.0109,
        )

        self.assertFalse(allowed)
        self.assertIn("long_reentry_wall", reason)
        allowed, _ = engine._allow_symbol_reentry(
            state,
            "PENGUUSDT",
            Decision.LONG,
            0.0111,
        )
        self.assertTrue(allowed)

    def test_event_reentry_wall_falls_back_to_close_price(self) -> None:
        self.assertEqual(
            _event_reentry_wall(
                {
                    "side": Decision.LONG.value,
                    "close_price": 1.23,
                    "entry_price": 1.0,
                }
            ),
            1.23,
        )

    def test_tp_ladder_closes_initial_quantity_not_remaining_quantity(self) -> None:
        engine = BinanceFuturesExecutionEngine(
            ExecutionConfig(
                enabled=True,
                exchange="binance_futures",
                environment="demo",
                use_test_order=True,
                api_key="k",
                api_secret="s",
                position_size_usdt=50.0,
                leverage=3,
                margin_type="ISOLATED",
                stop_loss_pct=3.0,
                take_profit_pct=6.0,
                max_open_positions=3,
                symbol_cooldown_seconds=3600,
                recv_window_ms=5000,
                state_file="logs/test_execution_state.json",
            )
        )

        async def fake_filters(symbol: str) -> dict[str, float]:
            del symbol
            return {
                "step_size": 1.0,
                "min_qty": 1.0,
                "tick_size": 0.0001,
                "min_notional": 5.0,
            }

        engine._symbol_filters = fake_filters  # type: ignore[method-assign]
        position = {
            "symbol": "TESTUSDT",
            "side": "BUY",
            "decision": Decision.LONG.value,
            "quantity": 75.0,
            "remaining_quantity": 75.0,
            "initial_quantity": 100.0,
            "entry_price": 100.0,
            "stop_loss_price": 95.0,
            "take_profit_price": 120.0,
            "opened_at": "2026-04-28T00:00:00+00:00",
            "mode": "test_order",
        }
        events: list[dict] = []

        asyncio.run(
            engine._close_position_initial_fraction(
                position=position,
                fraction=0.25,
                current_price=110.0,
                reason="tp2",
                events=events,
            )
        )

        self.assertEqual(position["quantity"], 50.0)
        self.assertEqual(events[-1]["quantity"], 25.0)
        self.assertEqual(events[-1]["remaining_quantity"], 50.0)

    def test_extract_order_id_supports_algo_order_ids(self) -> None:
        self.assertEqual(_extract_order_id({"algoId": 12345}), "algo:12345")
        self.assertEqual(_extract_order_id({"orderId": 67890}), "67890")

    def test_normalize_stop_allows_protective_stop_above_long_entry(self) -> None:
        engine = self.build_engine()

        async def fake_filters(symbol: str) -> dict[str, float]:
            del symbol
            return {
                "step_size": 1.0,
                "min_qty": 1.0,
                "tick_size": 0.00001,
                "min_notional": 5.0,
            }

        engine._symbol_filters = fake_filters  # type: ignore[method-assign]

        trigger = asyncio.run(
            engine._normalize_trigger_price(
                symbol="SWARMSUSDT",
                decision=Decision.LONG,
                entry_price=0.02242,
                raw_price=0.02303655,
                kind="stop",
            )
        )

        self.assertEqual(trigger, 0.02303)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timezone
import json

from yaobi_scanner_pro.models import (
    Decision,
    DemonToken,
    HoldingAnalysis,
    LogicTag,
    MarketSentiment,
    MarketTicker,
    Opportunity,
    ReasoningResult,
    ScanResult,
    ScoreBreakdown,
)
from yaobi_scanner_pro.runtime_status import load_runtime_status
from yaobi_scanner_pro.graveyard import record_closed_trade
from yaobi_scanner_pro.signal_engine import (
    build_trade_signals,
    mark_signals_sent,
    select_pushable_signals,
)


def build_opportunity(
    *,
    symbol: str = "BSBUSDT",
    decision: Decision = Decision.LONG,
    score_final: float = 72.6,
    tags: list[LogicTag] | None = None,
    oi_change_pct: float = 3.75,
    inflow: float = 1_018_143.0,
    long_short_ratio: float = 0.88,
    funding_rate: float = 0.00017,
    price_change_5m: float = -0.29,
    price_change_15m: float = 14.97,
    price_change_1h: float = 0.91,
    pullback_from_1h_high_pct: float = 5.43,
    rebound_from_1h_low_pct: float = 42.06,
    range_position_1h_pct: float = 63.0,
) -> Opportunity:
    ticker = MarketTicker(
        symbol=symbol,
        price=0.7478,
        price_change_24h=72.97,
        quote_volume_24h=50_000_000.0,
        volume_zscore=5.4,
        high_price_24h=0.80,
        low_price_24h=0.40,
        price_change_5m=price_change_5m,
        price_change_15m=price_change_15m,
        price_change_1h=price_change_1h,
        recent_volume_ratio=1.35,
        pullback_from_1h_high_pct=pullback_from_1h_high_pct,
        rebound_from_1h_low_pct=rebound_from_1h_low_pct,
        range_position_1h_pct=range_position_1h_pct,
        last_candle_close_position_pct=58.0,
    )
    sentiment = MarketSentiment(
        symbol=symbol,
        heat_score=63.9,
        resonance_score=66.0,
        source_breakdown={},
        keywords=["#bsb", "#kol-signal"],
    )
    holding = HoldingAnalysis(
        symbol=symbol,
        oi_change_pct=oi_change_pct,
        large_order_net_inflow=inflow,
        long_short_ratio=long_short_ratio,
        funding_rate=funding_rate,
    )
    score = ScoreBreakdown(
        volume_component=100.0,
        oi_component=58.5,
        social_component=63.9,
        final_score=score_final,
    )
    reasoning = ReasoningResult(
        symbol=symbol,
        decision=decision,
        tags=tags or [LogicTag.MOMENTUM_RELAY, LogicTag.POSITION_GAME],
        insight="x",
        risk_note="y",
    )
    return Opportunity(
        token=DemonToken(
            symbol=symbol,
            ticker=ticker,
            holding=holding,
            sentiment=sentiment,
            alpha_signal=None,
            score=score,
        ),
        reasoning=reasoning,
    )


class SignalEngineRuntimeTests(unittest.TestCase):
    def test_bullish_candidate_can_become_trade_signal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            previous = os.environ.get("YAOBI_SIGNAL_GRAVEYARD_FILE")
            os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = os.path.join(
                tmpdir,
                "signal_graveyard.json",
            )
            try:
                result = ScanResult(
                    generated_at=datetime.now(timezone.utc),
                    opportunities=[build_opportunity()],
                    candidate_count=100,
                    demon_count=8,
                )

                signals = build_trade_signals(result)
            finally:
                if previous is None:
                    os.environ.pop("YAOBI_SIGNAL_GRAVEYARD_FILE", None)
                else:
                    os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = previous

        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0].side, Decision.LONG)

    def test_long_signal_requires_positive_flow_and_oi(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            previous = os.environ.get("YAOBI_SIGNAL_GRAVEYARD_FILE")
            os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = os.path.join(
                tmpdir,
                "signal_graveyard.json",
            )
            try:
                result = ScanResult(
                    generated_at=datetime.now(timezone.utc),
                    opportunities=[
                        build_opportunity(
                            symbol="NOFLOWUSDT",
                            decision=Decision.LONG,
                            score_final=72.0,
                            oi_change_pct=-0.6,
                            inflow=250_000.0,
                            price_change_5m=0.45,
                            price_change_15m=1.8,
                            price_change_1h=2.2,
                            rebound_from_1h_low_pct=1.8,
                        )
                    ],
                    candidate_count=100,
                    demon_count=8,
                )

                signals = build_trade_signals(result)
            finally:
                if previous is None:
                    os.environ.pop("YAOBI_SIGNAL_GRAVEYARD_FILE", None)
                else:
                    os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = previous

        self.assertEqual(signals, [])

    def test_long_signal_blocks_fast_move_near_1h_top(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            previous = os.environ.get("YAOBI_SIGNAL_GRAVEYARD_FILE")
            os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = os.path.join(
                tmpdir,
                "signal_graveyard.json",
            )
            try:
                result = ScanResult(
                    generated_at=datetime.now(timezone.utc),
                    opportunities=[
                        build_opportunity(
                            symbol="CHASEUSDT",
                            decision=Decision.LONG,
                            price_change_5m=2.1,
                            price_change_15m=3.0,
                            range_position_1h_pct=92.5,
                            pullback_from_1h_high_pct=1.2,
                        )
                    ],
                    candidate_count=100,
                    demon_count=8,
                )

                signals = build_trade_signals(result)
            finally:
                if previous is None:
                    os.environ.pop("YAOBI_SIGNAL_GRAVEYARD_FILE", None)
                else:
                    os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = previous

        self.assertEqual(signals, [])

    def test_long_signal_blocks_tiny_pullback_from_1h_high(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            previous = os.environ.get("YAOBI_SIGNAL_GRAVEYARD_FILE")
            os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = os.path.join(
                tmpdir,
                "signal_graveyard.json",
            )
            try:
                result = ScanResult(
                    generated_at=datetime.now(timezone.utc),
                    opportunities=[
                        build_opportunity(
                            symbol="NEEDPAUSEUSDT",
                            decision=Decision.LONG,
                            price_change_5m=0.9,
                            price_change_15m=1.4,
                            range_position_1h_pct=88.0,
                            pullback_from_1h_high_pct=0.4,
                        )
                    ],
                    candidate_count=100,
                    demon_count=8,
                )

                signals = build_trade_signals(result)
            finally:
                if previous is None:
                    os.environ.pop("YAOBI_SIGNAL_GRAVEYARD_FILE", None)
                else:
                    os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = previous

        self.assertEqual(signals, [])

    def test_short_signal_accepts_bearish_flow_with_crowding_structure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            previous = os.environ.get("YAOBI_SIGNAL_GRAVEYARD_FILE")
            os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = os.path.join(
                tmpdir,
                "signal_graveyard.json",
            )
            try:
                result = ScanResult(
                    generated_at=datetime.now(timezone.utc),
                    opportunities=[
                        build_opportunity(
                            symbol="CROWDUSDT",
                            decision=Decision.SHORT,
                            score_final=74.0,
                            tags=[LogicTag.CROWDING_RISK, LogicTag.POSITION_GAME],
                            oi_change_pct=-1.4,
                            inflow=-1_450_000.0,
                            long_short_ratio=1.92,
                            funding_rate=0.0011,
                            price_change_5m=-0.62,
                            price_change_15m=-1.75,
                            price_change_1h=-2.8,
                            pullback_from_1h_high_pct=13.2,
                            rebound_from_1h_low_pct=1.4,
                        )
                    ],
                    candidate_count=100,
                    demon_count=8,
                )

                signals = build_trade_signals(result)
            finally:
                if previous is None:
                    os.environ.pop("YAOBI_SIGNAL_GRAVEYARD_FILE", None)
                else:
                    os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = previous

        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0].side, Decision.SHORT)

    def test_short_signal_blocks_fast_move_near_1h_floor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            previous = os.environ.get("YAOBI_SIGNAL_GRAVEYARD_FILE")
            os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = os.path.join(
                tmpdir,
                "signal_graveyard.json",
            )
            try:
                result = ScanResult(
                    generated_at=datetime.now(timezone.utc),
                    opportunities=[
                        build_opportunity(
                            symbol="DUMPCHASEUSDT",
                            decision=Decision.SHORT,
                            score_final=74.0,
                            tags=[LogicTag.CROWDING_RISK, LogicTag.POSITION_GAME],
                            oi_change_pct=-1.4,
                            inflow=-1_450_000.0,
                            long_short_ratio=1.92,
                            funding_rate=0.0011,
                            price_change_5m=-2.1,
                            price_change_15m=-3.0,
                            price_change_1h=-3.8,
                            pullback_from_1h_high_pct=18.0,
                            rebound_from_1h_low_pct=1.2,
                            range_position_1h_pct=7.5,
                        )
                    ],
                    candidate_count=100,
                    demon_count=8,
                )

                signals = build_trade_signals(result)
            finally:
                if previous is None:
                    os.environ.pop("YAOBI_SIGNAL_GRAVEYARD_FILE", None)
                else:
                    os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = previous

        self.assertEqual(signals, [])

    def test_short_signal_blocks_tiny_rebound_from_1h_low(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            previous = os.environ.get("YAOBI_SIGNAL_GRAVEYARD_FILE")
            os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = os.path.join(
                tmpdir,
                "signal_graveyard.json",
            )
            try:
                result = ScanResult(
                    generated_at=datetime.now(timezone.utc),
                    opportunities=[
                        build_opportunity(
                            symbol="NEEDBOUNCEUSDT",
                            decision=Decision.SHORT,
                            score_final=74.0,
                            tags=[LogicTag.CROWDING_RISK, LogicTag.POSITION_GAME],
                            oi_change_pct=-1.4,
                            inflow=-1_450_000.0,
                            long_short_ratio=1.92,
                            funding_rate=0.0011,
                            price_change_5m=-0.9,
                            price_change_15m=-1.5,
                            price_change_1h=-2.8,
                            pullback_from_1h_high_pct=18.0,
                            rebound_from_1h_low_pct=0.4,
                            range_position_1h_pct=12.0,
                        )
                    ],
                    candidate_count=100,
                    demon_count=8,
                )

                signals = build_trade_signals(result)
            finally:
                if previous is None:
                    os.environ.pop("YAOBI_SIGNAL_GRAVEYARD_FILE", None)
                else:
                    os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = previous

        self.assertEqual(signals, [])

    def test_graveyard_blocks_same_side_until_structure_break(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            previous = os.environ.get("YAOBI_SIGNAL_GRAVEYARD_FILE")
            os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = os.path.join(
                tmpdir,
                "signal_graveyard.json",
            )
            try:
                record_closed_trade(
                    symbol="BSBUSDT",
                    side=Decision.LONG.value,
                    closed_at=datetime.now(timezone.utc).isoformat(),
                    close_price=0.72,
                    wall_price=0.80,
                    reason="stop_loss",
                    pnl_pct=-1.0,
                    open_score=70.0,
                    opened_at="2026-04-29T00:00:00+00:00",
                )
                result = ScanResult(
                    generated_at=datetime.now(timezone.utc),
                    opportunities=[build_opportunity(score_final=72.6)],
                    candidate_count=100,
                    demon_count=8,
                )

                signals = build_trade_signals(result)
            finally:
                if previous is None:
                    os.environ.pop("YAOBI_SIGNAL_GRAVEYARD_FILE", None)
                else:
                    os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = previous

        self.assertEqual(signals, [])

    def test_runtime_status_marks_stale_process_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            status_path = os.path.join(tmpdir, "runtime_status.json")
            previous = os.environ.get("YAOBI_RUNTIME_STATUS_FILE")
            os.environ["YAOBI_RUNTIME_STATUS_FILE"] = status_path
            try:
                with open(status_path, "w", encoding="utf-8") as handle:
                    json.dump(
                        {
                            "process_type": "signal_scanner",
                            "status": "running",
                            "updated_at": "2000-01-01T00:00:00+00:00",
                        },
                        handle,
                        ensure_ascii=False,
                    )
                status = load_runtime_status()
            finally:
                if previous is None:
                    os.environ.pop("YAOBI_RUNTIME_STATUS_FILE", None)
                else:
                    os.environ["YAOBI_RUNTIME_STATUS_FILE"] = previous

        self.assertFalse(status["online"])

    def test_signal_cooldown_is_recorded_only_after_success_mark(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            previous_state = os.environ.get("YAOBI_SIGNAL_STATE_FILE")
            previous_graveyard = os.environ.get("YAOBI_SIGNAL_GRAVEYARD_FILE")
            previous_global = os.environ.get("YAOBI_SIGNAL_GLOBAL_COOLDOWN_SECONDS")
            previous_symbol = os.environ.get("YAOBI_SIGNAL_SYMBOL_COOLDOWN_SECONDS")
            os.environ["YAOBI_SIGNAL_STATE_FILE"] = os.path.join(
                tmpdir,
                "signal_state.json",
            )
            os.environ["YAOBI_SIGNAL_GRAVEYARD_FILE"] = os.path.join(
                tmpdir,
                "signal_graveyard.json",
            )
            os.environ["YAOBI_SIGNAL_GLOBAL_COOLDOWN_SECONDS"] = "300"
            os.environ["YAOBI_SIGNAL_SYMBOL_COOLDOWN_SECONDS"] = "1800"
            try:
                result = ScanResult(
                    generated_at=datetime.now(timezone.utc),
                    opportunities=[build_opportunity()],
                    candidate_count=100,
                    demon_count=8,
                )

                first = select_pushable_signals(result)
                second_before_mark = select_pushable_signals(result)
                mark_signals_sent(first, result.generated_at)
                third_after_mark = select_pushable_signals(result)
            finally:
                for name, value in {
                    "YAOBI_SIGNAL_STATE_FILE": previous_state,
                    "YAOBI_SIGNAL_GRAVEYARD_FILE": previous_graveyard,
                    "YAOBI_SIGNAL_GLOBAL_COOLDOWN_SECONDS": previous_global,
                    "YAOBI_SIGNAL_SYMBOL_COOLDOWN_SECONDS": previous_symbol,
                }.items():
                    if value is None:
                        os.environ.pop(name, None)
                    else:
                        os.environ[name] = value

        self.assertEqual(len(first), 1)
        self.assertEqual(len(second_before_mark), 1)
        self.assertEqual(third_after_mark, [])


if __name__ == "__main__":
    unittest.main()

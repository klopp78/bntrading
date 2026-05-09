from __future__ import annotations

import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from yaobi_scanner_pro.ai_reasoner import (
    YaobiReasoner,
    _DECISION_MEMORY,
    _apply_stability_context_guard,
    _enforce_direction_lock,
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


def build_token(
    *,
    symbol: str = "BSBUSDT",
    price_change_24h: float = 72.97,
    price_change_5m: float = -0.37,
    price_change_15m: float = -2.0,
    price_change_1h: float = 0.91,
    rebound_from_1h_low_pct: float = 3.9,
    pullback_from_1h_high_pct: float = 2.2,
    oi_change_pct: float = 3.75,
    inflow: float = 1_300_000.0,
    score_final: float = 54.0,
) -> DemonToken:
    ticker = MarketTicker(
        symbol=symbol,
        price=0.7478,
        price_change_24h=price_change_24h,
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
        range_position_1h_pct=63.0,
        last_candle_close_position_pct=58.0,
    )
    sentiment = MarketSentiment(
        symbol=symbol,
        heat_score=63.9,
        resonance_score=66.0,
        source_breakdown={},
        keywords=["#bsb", "#smart-money"],
    )
    holding = HoldingAnalysis(
        symbol=symbol,
        oi_change_pct=oi_change_pct,
        large_order_net_inflow=inflow,
        long_short_ratio=1.08,
        funding_rate=0.001247,
    )
    score = ScoreBreakdown(
        volume_component=100.0,
        oi_component=11.0,
        social_component=64.0,
        final_score=score_final,
    )
    return DemonToken(
        symbol=symbol,
        ticker=ticker,
        holding=holding,
        sentiment=sentiment,
        alpha_signal=None,
        score=score,
    )


class AIReasonerStabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        _DECISION_MEMORY.clear()

    def tearDown(self) -> None:
        _DECISION_MEMORY.clear()

    def test_previous_short_is_downgraded_when_bullish_reversal_is_active(self) -> None:
        token = build_token()

        guarded = _apply_stability_context_guard(
            token=token,
            previous=Decision.SHORT,
            current=Decision.WATCH,
            stabilized=Decision.SHORT,
        )

        self.assertEqual(guarded, Decision.WATCH)

    def test_stability_rebuilds_text_when_previous_short_is_retained(self) -> None:
        token = build_token(
            symbol="TESTUSDT",
            price_change_24h=6.0,
            price_change_5m=0.2,
            price_change_15m=0.4,
            price_change_1h=0.6,
            rebound_from_1h_low_pct=1.2,
            pullback_from_1h_high_pct=7.5,
            oi_change_pct=-1.8,
            inflow=-800_000.0,
            score_final=58.0,
        )
        opportunity = Opportunity(
            token=token,
            reasoning=ReasoningResult(
                symbol=token.symbol,
                decision=Decision.LONG,
                tags=[LogicTag.SENTIMENT_BOOST, LogicTag.SMART_MONEY],
                insight="多头资金与热度同步增强，短线仍有继续冲高条件",
                risk_note="原始风险提示",
            ),
        )
        _DECISION_MEMORY[token.symbol] = (
            Decision.SHORT,
            56.0,
            datetime.now(timezone.utc) - timedelta(seconds=120),
        )

        stabilized = YaobiReasoner()._apply_stability([opportunity])[0]

        self.assertEqual(stabilized.reasoning.decision, Decision.SHORT)
        self.assertTrue(stabilized.reasoning.insight.startswith("延续风控修正："))
        self.assertIn("高位情绪开始分化", stabilized.reasoning.insight)

    def test_crowding_risk_tag_can_unlock_short_bias(self) -> None:
        token = build_token(
            symbol="CROWDUSDT",
            price_change_24h=24.0,
            price_change_5m=-0.8,
            price_change_15m=-1.4,
            price_change_1h=-2.6,
            rebound_from_1h_low_pct=1.0,
            pullback_from_1h_high_pct=12.0,
            oi_change_pct=6.0,
            inflow=-1_500_000.0,
            score_final=71.0,
        )
        token = DemonToken(
            symbol=token.symbol,
            ticker=token.ticker,
            holding=HoldingAnalysis(
                symbol=token.symbol,
                oi_change_pct=token.holding.oi_change_pct,
                large_order_net_inflow=token.holding.large_order_net_inflow,
                long_short_ratio=1.92,
                funding_rate=0.0011,
            ),
            sentiment=token.sentiment,
            alpha_signal=token.alpha_signal,
            score=token.score,
        )

        reasoning = YaobiReasoner()._reason_one(token)

        self.assertIn(LogicTag.CROWDING_RISK, reasoning.tags)
        self.assertEqual(reasoning.decision, Decision.SHORT)

    def test_rule_lock_keeps_strong_short_when_ai_tries_to_downgrade(self) -> None:
        token = build_token(
            symbol="LOCKSHORTUSDT",
            price_change_24h=19.0,
            price_change_5m=-1.2,
            price_change_15m=-2.4,
            price_change_1h=-3.1,
            rebound_from_1h_low_pct=1.1,
            pullback_from_1h_high_pct=14.8,
            oi_change_pct=-3.6,
            inflow=-2_200_000.0,
            score_final=73.0,
        )

        decision = _enforce_direction_lock(
            token=token,
            fallback=Decision.SHORT,
            proposed=Decision.WATCH,
        )

        self.assertEqual(decision, Decision.SHORT)

    def test_positive_momentum_without_flow_is_downgraded_to_watch(self) -> None:
        token = build_token(
            symbol="NOFLOWUSDT",
            price_change_24h=15.0,
            price_change_5m=0.7,
            price_change_15m=1.6,
            price_change_1h=3.2,
            rebound_from_1h_low_pct=2.4,
            pullback_from_1h_high_pct=4.1,
            oi_change_pct=-0.8,
            inflow=-400_000.0,
            score_final=71.0,
        )

        reasoning = YaobiReasoner()._reason_one(token)

        self.assertEqual(reasoning.decision, Decision.WATCH)

    def test_pullback_guard_overrides_smart_money_long_fast_path(self) -> None:
        token = build_token(
            symbol="PULLBACKUSDT",
            price_change_24h=40.0,
            price_change_5m=0.7,
            price_change_15m=1.4,
            price_change_1h=2.4,
            rebound_from_1h_low_pct=2.0,
            oi_change_pct=8.0,
            inflow=2_000_000.0,
            score_final=80.0,
        )
        ticker = replace(
            token.ticker,
            price=0.70,
            high_price_24h=1.00,
            low_price_24h=0.40,
        )
        token = replace(token, ticker=ticker)

        reasoning = YaobiReasoner()._reason_one(token)

        self.assertIn(LogicTag.BLOWOFF_REVERSAL, reasoning.tags)
        self.assertEqual(reasoning.decision, Decision.WATCH)


if __name__ == "__main__":
    unittest.main()

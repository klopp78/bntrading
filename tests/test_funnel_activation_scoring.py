from __future__ import annotations

import unittest

from yaobi_scanner_pro.funnel import FunnelEngine
from yaobi_scanner_pro.models import HoldingAnalysis, MarketSentiment, MarketTicker


class FunnelActivationScoringTests(unittest.TestCase):
    def test_sideways_hot_token_is_penalized_below_fresh_impulse(self) -> None:
        engine = FunnelEngine(min_volume_zscore=2.5, min_score=45)
        sentiment = MarketSentiment(
            symbol="TESTUSDT",
            heat_score=96.0,
            resonance_score=98.0,
            source_breakdown={},
            keywords=["#okx-radar"],
        )
        holding = HoldingAnalysis(
            symbol="TESTUSDT",
            oi_change_pct=8.0,
            large_order_net_inflow=1_000_000.0,
            long_short_ratio=1.1,
            funding_rate=0.0001,
        )
        sideways = MarketTicker(
            symbol="TESTUSDT",
            price=1.0,
            price_change_24h=1.0,
            quote_volume_24h=500_000_000.0,
            volume_zscore=9.0,
            price_change_5m=0.08,
            price_change_15m=0.12,
            price_change_1h=-0.2,
            recent_volume_ratio=0.9,
        )
        impulse = MarketTicker(
            symbol="TESTUSDT",
            price=1.0,
            price_change_24h=8.0,
            quote_volume_24h=120_000_000.0,
            volume_zscore=5.0,
            price_change_5m=0.7,
            price_change_15m=1.8,
            price_change_1h=3.4,
            recent_volume_ratio=2.4,
            range_position_1h_pct=82.0,
            last_candle_close_position_pct=78.0,
        )

        sideways_score = engine._score_candidate(sideways, None, sentiment, holding)
        impulse_score = engine._score_candidate(impulse, None, sentiment, holding)

        self.assertLess(sideways_score.final_score, 60)
        self.assertGreater(impulse_score.final_score, sideways_score.final_score)


if __name__ == "__main__":
    unittest.main()

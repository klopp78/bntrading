from __future__ import annotations

import asyncio
import json
import unittest
from datetime import datetime, timezone

from yaobi_scanner_pro import web_server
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


def build_signal_result() -> ScanResult:
    ticker = MarketTicker(
        symbol="LIVEUSDT",
        price=1.0,
        price_change_24h=12.0,
        quote_volume_24h=100_000_000.0,
        volume_zscore=6.0,
        high_price_24h=1.08,
        low_price_24h=0.92,
        price_change_5m=0.7,
        price_change_15m=1.8,
        price_change_1h=3.4,
        recent_volume_ratio=1.4,
        pullback_from_1h_high_pct=2.0,
        rebound_from_1h_low_pct=3.0,
        range_position_1h_pct=72.0,
        last_candle_close_position_pct=80.0,
    )
    sentiment = MarketSentiment(
        symbol="LIVEUSDT",
        heat_score=76.0,
        resonance_score=82.0,
        source_breakdown={},
        keywords=["#bsb"],
    )
    holding = HoldingAnalysis(
        symbol="LIVEUSDT",
        oi_change_pct=18.0,
        large_order_net_inflow=2_500_000.0,
        long_short_ratio=1.22,
        funding_rate=0.0002,
    )
    score = ScoreBreakdown(
        volume_component=88.0,
        oi_component=68.0,
        social_component=74.0,
        final_score=82.0,
    )
    opportunity = Opportunity(
        token=DemonToken(
            symbol="LIVEUSDT",
            ticker=ticker,
            holding=holding,
            sentiment=sentiment,
            alpha_signal=None,
            score=score,
        ),
        reasoning=ReasoningResult(
            symbol="LIVEUSDT",
            decision=Decision.LONG,
            tags=[LogicTag.NARRATIVE_CATALYST, LogicTag.MOMENTUM_RELAY],
            insight="x",
            risk_note="y",
        ),
    )
    return ScanResult(
        generated_at=datetime.now(timezone.utc),
        opportunities=[opportunity],
        candidate_count=100,
        demon_count=8,
    )


class FakeScanService:
    def __init__(self, result: ScanResult) -> None:
        self._result = result
        self._cached = None

    async def get_scan_result(self, force: bool = False) -> ScanResult:
        del force
        self._cached = self._result
        return self._result


class FakeRequest:
    def __init__(self, result: ScanResult) -> None:
        self.query = {}
        self.app = {"scan_service": FakeScanService(result)}


class WebServerScanTests(unittest.TestCase):
    def test_scan_endpoint_prefers_live_result_when_history_exists(self) -> None:
        previous_load_history = web_server.load_scan_history
        previous_execution_summary = web_server.load_execution_state_summary
        previous_runtime_status = web_server.load_runtime_status
        web_server.load_scan_history = lambda limit=200: [  # type: ignore[assignment]
            {
                "generated_at": "2026-04-29T00:00:00+00:00",
                "candidate_count": 1,
                "demon_count": 1,
                "opportunities": [],
            }
        ]
        web_server.load_execution_state_summary = (  # type: ignore[assignment]
            lambda *args, **kwargs: {"positions": []}
        )
        web_server.load_runtime_status = lambda: {"last_result": {}}  # type: ignore[assignment]
        try:
            response = asyncio.run(web_server.handle_scan(FakeRequest(build_signal_result())))
        finally:
            web_server.load_scan_history = previous_load_history
            web_server.load_execution_state_summary = previous_execution_summary
            web_server.load_runtime_status = previous_runtime_status

        payload = json.loads(response.text)

        self.assertEqual(response.status, 200)
        self.assertEqual(payload["opportunities"][0]["symbol"], "LIVEUSDT")
        self.assertTrue(payload["opportunities"][0]["trade_signal"])
        self.assertEqual(payload["trade_signal_count"], 1)


if __name__ == "__main__":
    unittest.main()

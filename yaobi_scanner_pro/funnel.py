from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional

from yaobi_scanner_pro.models import (
    AlphaSignal,
    Candidate,
    DemonToken,
    HoldingAnalysis,
    MarketSentiment,
    MarketTicker,
    ScoreBreakdown,
)


class FunnelEngine:
    """三层过滤漏斗。"""

    def __init__(self, min_volume_zscore: float, min_score: float) -> None:
        self._min_volume_zscore = min_volume_zscore
        self._min_score = min_score

    def build_candidate_pool(
        self,
        tickers: Iterable[MarketTicker],
        alpha_signals: Iterable[AlphaSignal],
    ) -> List[Candidate]:
        """L1 候选池：成交量异常或 Skills 初筛命中的币种。"""

        alpha_by_symbol = {signal.symbol: signal for signal in alpha_signals}
        candidates: List[Candidate] = []

        for ticker in tickers:
            alpha = alpha_by_symbol.get(ticker.symbol)
            zscore = max(
                ticker.volume_zscore,
                alpha.volume_zscore if alpha else 0.0,
            )
            if zscore >= self._min_volume_zscore:
                candidates.append(
                    Candidate(
                        symbol=ticker.symbol,
                        ticker=ticker,
                        alpha_signal=alpha,
                    )
                )

        return candidates

    def build_demon_pool(
        self,
        candidates: Iterable[Candidate],
        sentiments: Dict[str, MarketSentiment],
        holdings: Dict[str, HoldingAnalysis],
    ) -> List[DemonToken]:
        """L2 妖币池：合并三类数据并按公式评分。"""

        demon_pool: List[DemonToken] = []

        for candidate in candidates:
            sentiment = sentiments.get(candidate.symbol)
            holding = holdings.get(candidate.symbol)
            if sentiment is None or holding is None:
                continue

            score = self._score_candidate(
                ticker=candidate.ticker,
                alpha_signal=candidate.alpha_signal,
                sentiment=sentiment,
                holding=holding,
            )
            if score.final_score >= self._min_score:
                demon_pool.append(
                    DemonToken(
                        symbol=candidate.symbol,
                        ticker=candidate.ticker,
                        holding=holding,
                        sentiment=sentiment,
                        alpha_signal=candidate.alpha_signal,
                        score=score,
                    )
                )

        demon_pool.sort(key=lambda item: item.score.final_score, reverse=True)
        return demon_pool

    def top_queue(self, demon_pool: Iterable[DemonToken], top_n: int) -> List[DemonToken]:
        """L3 机会队列：取分数最高的 Top N。"""

        return sorted(
            demon_pool,
            key=lambda item: item.score.final_score,
            reverse=True,
        )[:top_n]

    def _score_candidate(
        self,
        ticker: MarketTicker,
        alpha_signal: Optional[AlphaSignal],
        sentiment: MarketSentiment,
        holding: HoldingAnalysis,
    ) -> ScoreBreakdown:
        volume_zscore = ticker.volume_zscore
        if alpha_signal is not None:
            volume_zscore = max(volume_zscore, alpha_signal.volume_zscore)

        turnover_component = _turnover_score(ticker, volume_zscore)
        fresh_volume_component = _fresh_volume_score(ticker, volume_zscore)
        momentum_component = _momentum_score(ticker)
        market_cap_component = _execution_quality_score(ticker)
        intraday_position_component = _intraday_position_score(ticker)
        social_component = _clamp(
            sentiment.heat_score * 0.55 + sentiment.resonance_score * 0.45
        )
        sentiment_component = _sentiment_direction_score(sentiment)
        oi_component = _oi_alignment_score(ticker, holding)
        crowding_component = _crowding_quality_score(holding, sentiment)

        final_score = (
            fresh_volume_component * 0.25
            + momentum_component * 0.2
            + intraday_position_component * 0.15
            + oi_component * 0.15
            + social_component * 0.1
            + crowding_component * 0.1
            + market_cap_component * 0.05
        )
        final_score = _apply_price_action_penalty(ticker, final_score)
        final_score = _apply_activation_penalty(ticker, holding, final_score)

        return ScoreBreakdown(
            # Keep legacy fields for signal gate compatibility.
            volume_component=round(fresh_volume_component, 2),
            oi_component=round(oi_component, 2),
            social_component=round(social_component, 2),
            final_score=round(_clamp(final_score), 2),
            turnover_component=round(turnover_component, 2),
            momentum_component=round(momentum_component, 2),
            market_cap_component=round(market_cap_component, 2),
            intraday_position_component=round(intraday_position_component, 2),
            sentiment_component=round(sentiment_component, 2),
        )


def _holding_score(holding: HoldingAnalysis) -> float:
    """把 OI、大单净流入、多空比压缩成 0-100。

    OI 权重最高；大单净流入代表主动资金；多空比过高会被视为拥挤风险。
    """

    oi_score = _clamp(abs(holding.oi_change_pct) / 35.0 * 100.0)

    if holding.large_order_net_inflow >= 0:
        inflow_score = _clamp(holding.large_order_net_inflow / 15_000_000 * 100.0)
    else:
        inflow_score = _clamp(abs(holding.large_order_net_inflow) / 8_000_000 * 55.0)

    ratio_distance = abs(holding.long_short_ratio - 1.0)
    ratio_score = _clamp(ratio_distance / 1.2 * 100.0)

    return _clamp(oi_score * 0.55 + inflow_score * 0.3 + ratio_score * 0.15)


def _turnover_score(ticker: MarketTicker, volume_zscore: float) -> float:
    zscore_component = _clamp((volume_zscore / 6.0) * 100.0)
    recent_volume_component = _clamp((ticker.recent_volume_ratio / 2.2) * 100.0)
    quote_liquidity_component = _quote_liquidity_score(ticker.quote_volume_24h)
    return _clamp(
        zscore_component * 0.55
        + recent_volume_component * 0.35
        + quote_liquidity_component * 0.10
    )


def _fresh_volume_score(ticker: MarketTicker, volume_zscore: float) -> float:
    recent = ticker.recent_volume_ratio
    if recent <= 0:
        return _clamp((volume_zscore / 8.0) * 45.0)
    recent_score = _clamp((recent - 0.8) / 2.2 * 100.0)
    zscore_score = _clamp((volume_zscore / 8.0) * 100.0)
    return _clamp(recent_score * 0.72 + zscore_score * 0.28)


def _momentum_score(ticker: MarketTicker) -> float:
    upward = (
        ticker.price_change_5m * 1.8
        + ticker.price_change_15m * 1.25
        + ticker.price_change_1h * 0.65
    )
    downward = (
        -ticker.price_change_5m * 1.8
        - ticker.price_change_15m * 1.25
        - ticker.price_change_1h * 0.65
    )
    impulse = max(upward, downward)
    score = _clamp((impulse + 0.6) / 8.0 * 100.0)
    if _is_sideways(ticker):
        score *= 0.35
    if abs(ticker.price_change_24h) > 45 and impulse < 5:
        score *= 0.62
    return _clamp(score)


def _execution_quality_score(ticker: MarketTicker) -> float:
    quote_volume = max(1.0, ticker.quote_volume_24h)
    log_volume = math.log10(quote_volume)
    center = math.log10(220_000_000.0)
    sigma = 0.95
    bell = math.exp(-((log_volume - center) ** 2) / (2 * sigma * sigma))
    score = 35.0 + 65.0 * bell

    if quote_volume < 5_000_000:
        score *= 0.55
    elif quote_volume > 2_000_000_000:
        score *= 0.72
    return _clamp(score)


def _intraday_position_score(ticker: MarketTicker) -> float:
    long_breakout = (
        _clamp(ticker.range_position_1h_pct) * 0.65
        + _clamp(ticker.last_candle_close_position_pct) * 0.35
    )
    short_breakdown = (
        (100.0 - _clamp(ticker.range_position_1h_pct)) * 0.65
        + (100.0 - _clamp(ticker.last_candle_close_position_pct)) * 0.35
    )
    score = max(long_breakout, short_breakdown)
    if ticker.pullback_from_1h_high_pct >= 18:
        score *= 0.6
    elif ticker.pullback_from_1h_high_pct >= 10:
        score *= 0.78
    return _clamp(score)


def _sentiment_direction_score(sentiment: MarketSentiment) -> float:
    keywords = {keyword.lower() for keyword in sentiment.keywords}
    directional_bias = 0.0
    if {"#bullish", "#bsb", "#sentiment-boost", "#smart-money"} & keywords:
        directional_bias += 12.0
    if {"#neutral", "#fallback"} & keywords:
        directional_bias -= 10.0
    if {"#risk-off", "#bearish"} & keywords:
        directional_bias -= 14.0
    resonance_spread = (sentiment.resonance_score - sentiment.heat_score) * 1.4
    return _clamp(50.0 + resonance_spread + directional_bias)


def _oi_alignment_score(ticker: MarketTicker, holding: HoldingAnalysis) -> float:
    direction = _activation_direction(ticker)
    oi_score = _clamp(abs(holding.oi_change_pct) / 22.0 * 100.0)
    inflow_scale = 12_000_000.0
    if direction >= 0:
        flow_score = _clamp(holding.large_order_net_inflow / inflow_scale * 100.0)
        if holding.oi_change_pct < 0 and holding.large_order_net_inflow <= 0:
            oi_score *= 0.35
    else:
        flow_score = _clamp(abs(min(holding.large_order_net_inflow, 0.0)) / inflow_scale * 100.0)
        if holding.oi_change_pct < 0 and holding.large_order_net_inflow >= 0:
            oi_score *= 0.45
    return _clamp(oi_score * 0.58 + flow_score * 0.42)


def _crowding_quality_score(
    holding: HoldingAnalysis,
    sentiment: MarketSentiment,
) -> float:
    ratio_penalty = _clamp((abs(holding.long_short_ratio - 1.0) - 0.45) / 1.2 * 70.0)
    funding_penalty = _clamp(abs(holding.funding_rate) / 0.0025 * 45.0)
    heat_penalty = 0.0
    if sentiment.heat_score >= 88 and sentiment.resonance_score <= sentiment.heat_score:
        heat_penalty = min(35.0, sentiment.heat_score - 82.0)
    return _clamp(100.0 - ratio_penalty - funding_penalty - heat_penalty)


def _quote_liquidity_score(quote_volume_24h: float) -> float:
    if quote_volume_24h <= 0:
        return 0.0
    return _clamp(math.log10(quote_volume_24h + 10.0) * 12.5)


def _apply_price_action_penalty(ticker: MarketTicker, score: float) -> float:
    pullback = _pullback_from_high_pct(ticker)
    range_position = _range_position_pct(ticker)

    if ticker.price_change_5m <= -5 or ticker.price_change_15m <= -10:
        score *= 0.62
    elif ticker.price_change_15m <= -6 or ticker.price_change_1h <= -8:
        score *= 0.78

    if ticker.pullback_from_1h_high_pct >= 18 and ticker.range_position_1h_pct <= 45:
        score *= 0.82

    if ticker.price_change_24h >= 40 and pullback >= 30:
        return score * 0.62

    if ticker.price_change_24h >= 25 and pullback >= 22:
        return score * 0.72

    if ticker.price_change_24h >= 12 and pullback >= 18 and range_position <= 45:
        return score * 0.82

    return score


def _apply_activation_penalty(
    ticker: MarketTicker,
    holding: HoldingAnalysis,
    score: float,
) -> float:
    if _is_sideways(ticker):
        score *= 0.58

    fresh_volume_missing = ticker.recent_volume_ratio <= 0.95
    weak_recent_move = (
        abs(ticker.price_change_5m) < 0.35
        and abs(ticker.price_change_15m) < 0.75
    )
    if fresh_volume_missing and weak_recent_move:
        score *= 0.72

    if ticker.price_change_24h >= 45 and ticker.pullback_from_1h_high_pct >= 6:
        score *= 0.68
    elif ticker.price_change_24h >= 30 and ticker.price_change_15m <= 0:
        score *= 0.78

    direction = _activation_direction(ticker)
    if direction > 0 and holding.oi_change_pct < 0 and holding.large_order_net_inflow <= 0:
        score *= 0.72
    if direction < 0 and holding.oi_change_pct < 0 and holding.large_order_net_inflow >= 0:
        score *= 0.78
    return score


def _activation_direction(ticker: MarketTicker) -> int:
    impulse = (
        ticker.price_change_5m * 1.8
        + ticker.price_change_15m * 1.25
        + ticker.price_change_1h * 0.65
    )
    if impulse >= 0:
        return 1
    return -1


def _is_sideways(ticker: MarketTicker) -> bool:
    return (
        abs(ticker.price_change_5m) < 0.35
        and abs(ticker.price_change_15m) < 0.6
        and abs(ticker.price_change_1h) < 1.2
    )


def _pullback_from_high_pct(ticker: MarketTicker) -> float:
    if ticker.high_price_24h <= 0:
        return 0.0
    return _clamp((ticker.high_price_24h - ticker.price) / ticker.high_price_24h * 100)


def _range_position_pct(ticker: MarketTicker) -> float:
    price_range = ticker.high_price_24h - ticker.low_price_24h
    if price_range <= 0:
        return 50.0
    return _clamp((ticker.price - ticker.low_price_24h) / price_range * 100)


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Dict, List, Optional


class Decision(str, Enum):
    """最终观察建议。"""

    LONG = "Long"
    SHORT = "Short"
    WATCH = "Watch"


class LogicTag(str, Enum):
    """AI 透视使用的固定逻辑标签。"""

    POSITION_GAME = "合约仓位博弈"
    NARRATIVE_CATALYST = "事件驱动/叙事催化"
    LOW_ATTENTION_BREAKOUT = "低关注度突破"
    WHALE_WASH = "大单深度洗盘"
    MOMENTUM_RELAY = "量价共振接力"
    CROWDING_RISK = "拥挤交易风险"
    BLOWOFF_REVERSAL = "冲高回落风险"
    LOW_BASE_REBOUND = "低位拉升保护"
    # 新增 OKX 高级情报标签
    KOL_RADAR = "KOL 信号雷达"
    SMART_MONEY = "聪明钱流入"
    SENTIMENT_BOOST = "情绪爆发加速"
    NARRATIVE_FOMO = "叙事狂热阶段"


@dataclass(frozen=True)
class AlphaSignal:
    """Skills 层给出的量价异常初筛结果。"""

    symbol: str
    volume_zscore: float
    price_change_24h: float
    reason: str
    detected_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class MarketSentiment:
    """币安广场与 X 的热度和情绪数据。"""

    symbol: str
    heat_score: float
    resonance_score: float
    source_breakdown: Dict[str, float]
    keywords: List[str]
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class HoldingAnalysis:
    """持仓、资金与多空结构。"""

    symbol: str
    oi_change_pct: float
    large_order_net_inflow: float
    long_short_ratio: float
    funding_rate: float
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class MarketTicker:
    """交易所行情快照。"""

    symbol: str
    price: float
    price_change_24h: float
    quote_volume_24h: float
    volume_zscore: float
    high_price_24h: float = 0.0
    low_price_24h: float = 0.0
    price_change_5m: float = 0.0
    price_change_15m: float = 0.0
    price_change_1h: float = 0.0
    recent_volume_ratio: float = 0.0
    pullback_from_1h_high_pct: float = 0.0
    rebound_from_1h_low_pct: float = 0.0
    range_position_1h_pct: float = 50.0
    last_candle_close_position_pct: float = 50.0
    atr_15m_pct: float = 0.0
    structure_high_15m: float = 0.0
    structure_low_15m: float = 0.0
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class Candidate:
    """L1 候选池中的代币。"""

    symbol: str
    ticker: MarketTicker
    alpha_signal: Optional[AlphaSignal]


@dataclass(frozen=True)
class ScoreBreakdown:
    """L2 评分拆解，所有子分数均压到 0-100。"""

    volume_component: float
    oi_component: float
    social_component: float
    final_score: float
    turnover_component: float = 0.0
    momentum_component: float = 0.0
    market_cap_component: float = 0.0
    intraday_position_component: float = 0.0
    sentiment_component: float = 0.0


@dataclass(frozen=True)
class DemonToken:
    """L2 妖币池结果。"""

    symbol: str
    ticker: MarketTicker
    holding: HoldingAnalysis
    sentiment: MarketSentiment
    alpha_signal: Optional[AlphaSignal]
    score: ScoreBreakdown


@dataclass(frozen=True)
class ReasoningResult:
    """L3 AI 透视结果。"""

    symbol: str
    decision: Decision
    tags: List[LogicTag]
    insight: str
    risk_note: str
    analysis_source: str = "rule"
    analysis_model: str = ""


@dataclass(frozen=True)
class Opportunity:
    """最终推送给用户的机会条目。"""

    token: DemonToken
    reasoning: ReasoningResult


@dataclass(frozen=True)
class ScanResult:
    """单轮扫描结果。"""

    generated_at: datetime
    opportunities: List[Opportunity]
    candidate_count: int
    demon_count: int

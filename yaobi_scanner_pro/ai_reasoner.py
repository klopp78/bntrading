from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import replace
from datetime import datetime, timezone
from typing import List

import aiohttp

from yaobi_scanner_pro.config import AIConfig
from yaobi_scanner_pro.models import (
    Decision,
    DemonToken,
    LogicTag,
    Opportunity,
    ReasoningResult,
)


logger = logging.getLogger(__name__)
_DECISION_MEMORY: dict[str, tuple[Decision, float, datetime]] = {}


class YaobiReasoner:
    """把结构化数据转成清晰的 AI 透视文字。"""

    _SECONDARY_MODEL = "gemini-3.1-pro-preview"

    # OKX 高级情报标签识别矩阵
    _KOL_TAGS = {"#kol-signal", "#okx-radar", "#alpha-alpha"}
    _BSB_TAGS = {"#bsb", "#sentiment-boost"}
    _SMART_MONEY_TAGS = {"#smart-money", "#whale-buy"}
    _FOMO_TAGS = {"#fomo", "#meme-frenzy"}
    def __init__(self, ai_config: AIConfig | None = None) -> None:
        self._ai_config = ai_config
        self._POOL_SCORE = _env_float("YAOBI_MIN_SCORE", 55.0)
        self._EXEC_LONG_SCORE = _env_float("YAOBI_SIGNAL_MIN_LONG_SCORE", 65.0)
        self._EXEC_SHORT_SCORE = _env_float("YAOBI_SIGNAL_MIN_SHORT_SCORE", 65.0)

    async def reason(self, tokens: List[DemonToken]) -> List[Opportunity]:
        fallback = self._rule_reason(tokens)
        if not self._ai_config or not self._ai_config.is_ready or not tokens:
            return self._apply_stability(fallback)

        primary_model = self._ai_config.model.strip()
        models_to_try: List[str] = []
        if primary_model:
            models_to_try.append(primary_model)
        if self._SECONDARY_MODEL.lower() != primary_model.lower():
            models_to_try.append(self._SECONDARY_MODEL)

        for model_name in models_to_try:
            try:
                opportunities = await self._model_reason(
                    tokens=tokens,
                    fallback=fallback,
                    model_name=model_name,
                )
                return self._apply_stability(opportunities)
            except Exception as exc:
                logger.warning("AI model unavailable: %s (%s)", model_name, exc)

        logger.warning("All AI models failed, fallback to rules.")
        return self._apply_stability(fallback)

    def _rule_reason(self, tokens: List[DemonToken]) -> List[Opportunity]:
        opportunities: List[Opportunity] = []
        for token in tokens:
            reasoning = self._reason_one(token)
            opportunities.append(Opportunity(token=token, reasoning=reasoning))
        return opportunities

    def _apply_stability(self, opportunities: List[Opportunity]) -> List[Opportunity]:
        now = datetime.now(timezone.utc)
        stabilized: List[Opportunity] = []

        for opportunity in opportunities:
            opportunity, hard_guarded = _apply_price_action_guard(opportunity)
            token = opportunity.token
            reasoning = opportunity.reasoning
            previous = _DECISION_MEMORY.get(token.symbol)

            if previous is None or hard_guarded:
                _DECISION_MEMORY[token.symbol] = (
                    reasoning.decision,
                    token.score.final_score,
                    now,
                )
                stabilized.append(opportunity)
                continue

            prev_decision, prev_score, prev_seen = previous
            age_seconds = (now - prev_seen).total_seconds()
            final_decision = _stabilize_decision(
                previous=prev_decision,
                current=reasoning.decision,
                score=token.score.final_score,
                prev_score=prev_score,
                age_seconds=age_seconds,
            )
            final_decision = _apply_stability_context_guard(
                token=token,
                previous=prev_decision,
                current=reasoning.decision,
                stabilized=final_decision,
            )

            if final_decision != reasoning.decision:
                reasoning = replace(
                    reasoning,
                    decision=final_decision,
                    insight=_rebuild_stabilized_insight(
                        token=token,
                        tags=reasoning.tags,
                        decision=final_decision,
                    ),
                    risk_note=_rebuild_stabilized_risk_note(
                        token=token,
                        decision=final_decision,
                    ),
                )

            _DECISION_MEMORY[token.symbol] = (
                reasoning.decision,
                token.score.final_score,
                now,
            )
            stabilized.append(
                replace(opportunity, reasoning=reasoning)
            )

        return stabilized

    async def _model_reason(
        self,
        tokens: List[DemonToken],
        fallback: List[Opportunity],
        model_name: str,
    ) -> List[Opportunity]:
        if self._ai_config is None:
            return fallback

        payload = {
            "model": model_name,
            "temperature": 0.2,
            "max_tokens": 1800,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "你是一位极度敏锐的加密货币冲量博弈专家（Momentum Specialist）。"
                        "你的任务不是追逐热度，而是根据发力分、成交量加速度、短线动能和资金切入时点，"
                        "识别正在启动的真突破与真砸盘，同时过滤所有假突破、尾段接力和情绪诱导。"
                        "你只基于用户给出的结构化数据分析，不要编造新闻、项目基本面或链上事件。"
                        "输出必须是严格 JSON，不要 Markdown，不要代码块。"
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "task": "为 Top 8 交易对生成偏短线、偏冲量的 AI 透视，重点识别正在发力还是已经衰减。",
                            "score_guide": {
                                "volume_component": "表示成交量加速度与最近成交量放大，不是单纯24h大成交额。",
                                "momentum_component": "表示5m/15m/1h短线动能共振，越高说明越可能正在发力。",
                                "oi_component": "表示OI与大单净流入是否和当前方向同向确认。",
                                "social_component": "表示情绪共振强度，不可单独作为开仓依据。",
                                "final_score": "是综合发力分，分数越高说明当前时刻越像真启动或真回落，而不是纯热闹。",
                            },
                            "required_schema": {
                                "items": [
                                    {
                                        "symbol": "string",
                                        "decision": "Long|Short|Watch",
                                        "tags": [
                                            "合约仓位博弈",
                                            "事件驱动/叙事催化",
                                            "低关注度突破",
                                            "大单深度洗盘",
                                            "量价共振接力",
                                            "拥挤交易风险",
                                            "冲高回落风险",
                                            "低位拉升保护",
                                            "KOL 信号雷达",
                                            "聪明钱流入",
                                            "情绪爆发加速",
                                            "叙事狂热阶段"
                                        ],
                                        "insight": "中文，50-90字",
                                        "risk_note": "中文，20-45字",
                                    }
                                ]
                            },
                            "rules": [
                                "decision 只能是 Long、Short、Watch，并且判断必须果断。",
                                "tags 只能从给定标签中选择，最多 3 个。",
                                "评分<55必须给 Watch。",
                                "55<=评分<65属于强观察区，可以写偏多观察或偏空观察，但不得给可执行方向。",
                                "只有评分>=65时，才允许给可执行 Long 或 Short。",
                                "如果5m/15m价格动能与volume_component代表的成交量加速度不一致，必须优先判定为Watch。",
                                "如果24h涨幅已经过大，而15m走平、转弱或1h回撤加深，必须优先给Watch或Short，不得继续追多。",
                                "如果OI和大单净流入没有确认当前方向，不得把单纯热度解释成可执行信号。",
                                "必须优先识别此时此刻资金是否正在暴力切入，而不是解释过去24h已经发生过的上涨。",
                                "如果数据方向不一致，优先 Watch。",
                                "必须优先解读带有 # 前缀的情报标签。",
                                "风险提示必须具体，不要写空泛免责声明。",
                            ],
                            "tokens": [
                                _token_payload(token, fallback[index].reasoning)
                                for index, token in enumerate(tokens)
                            ],
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
        }
        headers = {
            "Authorization": f"Bearer {self._ai_config.api_key}",
            "Content-Type": "application/json",
        }
        timeout = aiohttp.ClientTimeout(total=self._ai_config.timeout_seconds)
        url = f"{self._ai_config.base_url}/chat/completions"

        async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
            async with session.post(url, headers=headers, json=payload) as response:
                body = await response.text()
                if response.status >= 400:
                    raise RuntimeError(f"AI HTTP {response.status}: {body[:300]}")

        raw = json.loads(body)
        content = raw["choices"][0]["message"]["content"]
        decoded = _loads_json_object(content)
        items = decoded.get("items", [])
        by_symbol = {
            str(item.get("symbol", "")).upper(): item
            for item in items
            if isinstance(item, dict)
        }

        opportunities: List[Opportunity] = []
        for fallback_item in fallback:
            token = fallback_item.token
            ai_item = by_symbol.get(token.symbol)
            if ai_item is None:
                opportunities.append(fallback_item)
                continue
            ai_decision = _coerce_decision(
                ai_item.get("decision"),
                fallback_item.reasoning.decision,
            )
            final_decision = _enforce_direction_lock(
                token=token,
                fallback=fallback_item.reasoning.decision,
                proposed=ai_decision,
            )
            insight_fallback = fallback_item.reasoning.insight
            risk_fallback = fallback_item.reasoning.risk_note
            analysis_source = "ai"
            if final_decision != ai_decision:
                analysis_source = "rule_lock"
            opportunities.append(
                Opportunity(
                    token=token,
                    reasoning=ReasoningResult(
                        symbol=token.symbol,
                        decision=final_decision,
                        tags=_coerce_tags(
                            ai_item.get("tags"),
                            fallback_item.reasoning.tags,
                        ),
                        insight=_coerce_text(
                            ai_item.get("insight"),
                            insight_fallback,
                            220,
                        ),
                        risk_note=_coerce_text(
                            ai_item.get("risk_note"),
                            risk_fallback,
                            120,
                        ),
                        analysis_source=analysis_source,
                        analysis_model=model_name,
                    ),
                )
            )
        return opportunities

    def _reason_one(self, token: DemonToken) -> ReasoningResult:
        tags = self._select_tags(token)
        decision = self._select_decision(token, tags)
        insight = self._build_insight(token, tags, decision)
        risk_note = self._build_risk_note(token, decision)

        return ReasoningResult(
            symbol=token.symbol,
            decision=decision,
            tags=tags,
            insight=insight,
            risk_note=risk_note,
        )

    def _select_tags(self, token: DemonToken) -> List[LogicTag]:
        tags: List[LogicTag] = []
        keywords = set(k.lower() for k in token.sentiment.keywords)

        # 1. 优先处理 OKX 高级情报标签
        if any(tag in keywords for tag in self._KOL_TAGS):
            tags.append(LogicTag.KOL_RADAR)
        
        if any(tag in keywords for tag in self._SMART_MONEY_TAGS):
            tags.append(LogicTag.SMART_MONEY)
            
        if any(tag in keywords for tag in self._BSB_TAGS):
            tags.append(LogicTag.SENTIMENT_BOOST)
            
        if any(tag in keywords for tag in self._FOMO_TAGS):
            tags.append(LogicTag.NARRATIVE_FOMO)

        # 2. 基础逻辑判断
        if abs(token.holding.oi_change_pct) >= 18:
            tags.append(LogicTag.POSITION_GAME)

        if token.sentiment.heat_score >= 72 and (keywords or token.sentiment.keywords):
            tags.append(LogicTag.NARRATIVE_CATALYST)

        if (
            token.ticker.volume_zscore >= 4.0
            and token.sentiment.heat_score < 68
        ):
            tags.append(LogicTag.LOW_ATTENTION_BREAKOUT)

        if (
            token.holding.large_order_net_inflow < 0
            and token.ticker.price_change_24h > 0
        ):
            tags.append(LogicTag.WHALE_WASH)

        if (
            token.holding.long_short_ratio >= 1.7
            or token.holding.funding_rate >= 0.0008
            or (
                token.sentiment.heat_score >= 80
                and token.ticker.price_change_24h >= 20
                and token.ticker.price_change_15m <= 1.0
            )
        ):
            tags.insert(0, LogicTag.CROWDING_RISK)

        if _price_action_guard_decision(token) is not None:
            tags.insert(0, LogicTag.BLOWOFF_REVERSAL)

        if _is_low_base_rebound(token):
            tags.insert(0, LogicTag.LOW_BASE_REBOUND)

        if not tags:
            tags.append(LogicTag.LOW_ATTENTION_BREAKOUT)

        unique_tags: List[LogicTag] = []
        for tag in tags:
            if tag not in unique_tags:
                unique_tags.append(tag)

        return unique_tags[:3]

    def _select_decision(
        self,
        token: DemonToken,
        tags: List[LogicTag],
    ) -> Decision:
        score = token.score.final_score
        keywords = set(k.lower() for k in token.sentiment.keywords)
        momentum_up = _momentum_up(token)
        momentum_down = _momentum_down(token)
        sideways = _is_sideways(token)

        if score < self._POOL_SCORE:
            return Decision.WATCH

        if score < min(self._EXEC_LONG_SCORE, self._EXEC_SHORT_SCORE):
            return Decision.WATCH

        guarded_decision = _price_action_guard_decision(token)
        if guarded_decision is not None:
            return guarded_decision

        # 针对高级情报的决策优化
        if (
            LogicTag.KOL_RADAR in tags
            and score >= max(self._EXEC_LONG_SCORE, 75.0)
            and "#neutral" not in keywords
            and momentum_up
        ):
            return Decision.LONG
        
        if (
            LogicTag.SMART_MONEY in tags
            and token.holding.large_order_net_inflow > 0
            and score >= self._EXEC_LONG_SCORE
            and momentum_up
            and _has_long_flow(token)
        ):
            return Decision.LONG

        # 基础决策
        if (
            score >= self._EXEC_LONG_SCORE
            and _allow_long_entry(token, tags)
            and momentum_up
            and not sideways
        ):
            return Decision.LONG

        if "#neutral" in keywords and score < 82:
            return Decision.WATCH

        if (
            score >= self._EXEC_SHORT_SCORE
            and _allow_short_entry(token, tags)
            and momentum_down
            and not _is_low_base_rebound(token)
        ):
            return Decision.SHORT

        return Decision.WATCH

    def _build_insight(
        self,
        token: DemonToken,
        tags: List[LogicTag],
        decision: Decision,
    ) -> str:
        tag_text = "、".join(tag.value for tag in tags)
        keywords = set(k.lower() for k in token.sentiment.keywords)
        
        # 情报解读核心逻辑
        intel_parts = []
        if LogicTag.KOL_RADAR in tags:
            intel_parts.append("全网核心 KOL 正在密集点名，叙事源头活跃")
        if LogicTag.SENTIMENT_BOOST in tags:
            intel_parts.append("情绪进入加速爆发期 (BSB 信号激活)")
        if LogicTag.SMART_MONEY in tags:
            intel_parts.append("监测到职业聪明钱正在同步布局")
        if "#neutral" in keywords:
            intel_parts.append("虽然关注度高，但多空分歧大，情绪偏中性")
        
        intel_text = "；".join(intel_parts) or "量价结构进入监控区"
        
        score = token.score.final_score
        tier_text = _score_tier_text(
            score=score,
            pool_score=self._POOL_SCORE,
            long_score=self._EXEC_LONG_SCORE,
            short_score=self._EXEC_SHORT_SCORE,
        )
        direction_text = {
            Decision.LONG: "多头资金与热度同步增强，满足执行阈值",
            Decision.SHORT: "高位情绪开始分化，满足执行阈值",
            Decision.WATCH: "异动已成立但未满足执行条件，继续观察",
        }[decision]

        return (
            f"【{tag_text}】{intel_text}。成交量偏离 {token.ticker.volume_zscore:.1f}，"
            f"OI 变化 {token.holding.oi_change_pct:+.1f}%。{tier_text}，{direction_text}。"
        )

    def _build_risk_note(self, token: DemonToken, decision: Decision) -> str:
        keywords = set(k.lower() for k in token.sentiment.keywords)
        score = token.score.final_score
        exec_floor = min(self._EXEC_LONG_SCORE, self._EXEC_SHORT_SCORE)

        if decision == Decision.WATCH and score < exec_floor:
            return (
                f"当前评分 {score:.0f} 未达到开仓分 {exec_floor:.0f}，"
                "仅保留观察，不执行下单。"
            )
        if decision == Decision.WATCH:
            reasons = _watch_block_reasons(token)
            if reasons:
                return "未执行原因：" + "；".join(reasons[:3]) + "。"

        if "#fomo" in keywords:
            return "散户情绪已进入恐慌性买入(FOMO)阶段，切勿在高位重仓追涨。"
        if "#neutral" in keywords:
            return "当前情绪偏中性且无方向指引，避免在震荡区间强行开仓。"
        
        pullback = _pullback_from_high_pct(token)
        if pullback >= 18:
            return f"注意高点回撤风险：已从高点回落 {pullback:.1f}%，需观察承接力度。"
            
        return "若大单净流入转负或 KOL 讨论热度迅速降温，需警惕虚假异动。"


def _env_float(key: str, default: float) -> float:
    try:
        return float(os.environ.get(key, "").strip() or default)
    except (TypeError, ValueError):
        return default


def _score_tier_text(score: float, pool_score: float, long_score: float, short_score: float) -> str:
    exec_floor = min(long_score, short_score)
    if score < pool_score:
        return f"评分 {score:.0f} 低于入池线 {pool_score:.0f}"
    if score < exec_floor:
        return f"评分 {score:.0f} 已入池但未到开仓线 {exec_floor:.0f}"
    return f"评分 {score:.0f} 达到开仓线 {exec_floor:.0f}"


def _momentum_up(token: DemonToken) -> bool:
    return (
        token.ticker.price_change_5m >= 0.2
        and token.ticker.price_change_15m >= 0.6
        and token.ticker.price_change_1h >= 1.0
    )


def _momentum_down(token: DemonToken) -> bool:
    return (
        token.ticker.price_change_5m <= -0.2
        and token.ticker.price_change_15m <= -0.6
        and token.ticker.price_change_1h <= -1.0
    )


def _has_long_flow(token: DemonToken) -> bool:
    return (
        token.holding.large_order_net_inflow > 0
        and token.holding.oi_change_pct > 0
    )


def _has_short_flow(token: DemonToken) -> bool:
    return (
        token.holding.large_order_net_inflow < 0
        or token.holding.oi_change_pct < 0
    )


def _allow_long_entry(token: DemonToken, tags: List[LogicTag]) -> bool:
    if not _has_long_flow(token):
        return False
    if LogicTag.CROWDING_RISK in tags and token.holding.oi_change_pct <= 0:
        return False
    if LogicTag.BLOWOFF_REVERSAL in tags:
        return False
    if token.holding.large_order_net_inflow <= 0:
        return False
    return True


def _allow_short_entry(token: DemonToken, tags: List[LogicTag]) -> bool:
    has_structure = (
        LogicTag.BLOWOFF_REVERSAL in tags
        or LogicTag.CROWDING_RISK in tags
        or token.holding.funding_rate >= 0.0008
        or token.holding.long_short_ratio >= 1.55
        or token.ticker.pullback_from_1h_high_pct >= 10
    )
    if not has_structure:
        return False
    return _has_short_flow(token)


def _strong_long_bias(token: DemonToken) -> bool:
    return (
        _momentum_up(token)
        and _has_long_flow(token)
        and not _is_sideways(token)
        and token.ticker.pullback_from_1h_high_pct <= 8
    )


def _strong_short_bias(token: DemonToken) -> bool:
    return (
        _momentum_down(token)
        and _allow_short_entry(token, [])
        and not _is_low_base_rebound(token)
    )


def _enforce_direction_lock(
    token: DemonToken,
    fallback: Decision,
    proposed: Decision,
) -> Decision:
    if fallback == Decision.SHORT and proposed != Decision.SHORT and _strong_short_bias(token):
        return Decision.SHORT
    if fallback == Decision.LONG and proposed != Decision.LONG and _strong_long_bias(token):
        return Decision.LONG
    return proposed


def _watch_block_reasons(token: DemonToken) -> List[str]:
    reasons: List[str] = []
    if not _momentum_up(token) and not _momentum_down(token):
        reasons.append("短线动能方向不完整")
    if token.holding.large_order_net_inflow <= 0 and token.holding.oi_change_pct <= 0:
        reasons.append("资金流与 OI 未确认")
    if _is_low_base_rebound(token):
        reasons.append("处在低位反抽保护区")
    if token.ticker.pullback_from_1h_high_pct >= 10:
        reasons.append("高位回撤后仍缺二次确认")
    if token.holding.funding_rate >= 0.0008 or token.holding.long_short_ratio >= 1.55:
        reasons.append("仓位结构过于拥挤")
    return reasons


def _is_sideways(token: DemonToken) -> bool:
    return (
        abs(token.ticker.price_change_5m) <= 0.3
        and abs(token.ticker.price_change_15m) <= 0.8
        and abs(token.ticker.price_change_1h) <= 1.6
    )


def _token_payload(token: DemonToken, fallback: ReasoningResult) -> dict:
    return {
        "symbol": token.symbol,
        "price": token.ticker.price,
        "price_change_24h_pct": token.ticker.price_change_24h,
        "high_price_24h": token.ticker.high_price_24h,
        "low_price_24h": token.ticker.low_price_24h,
        "pullback_from_24h_high_pct": round(_pullback_from_high_pct(token), 2),
        "range_position_24h_pct": round(_range_position_pct(token), 2),
        "price_change_5m_pct": token.ticker.price_change_5m,
        "price_change_15m_pct": token.ticker.price_change_15m,
        "price_change_1h_pct": token.ticker.price_change_1h,
        "recent_volume_ratio": token.ticker.recent_volume_ratio,
        "pullback_from_1h_high_pct": token.ticker.pullback_from_1h_high_pct,
        "rebound_from_1h_low_pct": token.ticker.rebound_from_1h_low_pct,
        "range_position_1h_pct": token.ticker.range_position_1h_pct,
        "last_candle_close_position_pct": token.ticker.last_candle_close_position_pct,
        "quote_volume_24h": token.ticker.quote_volume_24h,
        "volume_zscore": token.ticker.volume_zscore,
        "oi_change_pct": token.holding.oi_change_pct,
        "large_order_net_inflow": token.holding.large_order_net_inflow,
        "long_short_ratio": token.holding.long_short_ratio,
        "funding_rate": token.holding.funding_rate,
        "heat_score": token.sentiment.heat_score,
        "resonance_score": token.sentiment.resonance_score,
        "keywords": token.sentiment.keywords[:5],
        "score": {
            "volume": token.score.volume_component,
            "oi": token.score.oi_component,
            "social": token.score.social_component,
            "turnover": token.score.turnover_component,
            "momentum": token.score.momentum_component,
            "market_cap": token.score.market_cap_component,
            "intraday_position": token.score.intraday_position_component,
            "sentiment": token.score.sentiment_component,
            "final": token.score.final_score,
        },
        "rule_fallback": {
            "decision": fallback.decision.value,
            "tags": [tag.value for tag in fallback.tags],
            "insight": fallback.insight,
            "risk_note": fallback.risk_note,
        },
    }


def _apply_price_action_guard(
    opportunity: Opportunity,
) -> tuple[Opportunity, bool]:
    token = opportunity.token
    rebound_guard = _low_base_rebound_guard_decision(token, opportunity.reasoning)
    if rebound_guard is not None:
        return rebound_guard, True

    guarded_decision = _price_action_guard_decision(token)
    if guarded_decision is None:
        return opportunity, False

    pullback = _pullback_from_high_pct(token)
    range_position = _range_position_pct(token)
    
    reasoning = opportunity.reasoning
    tags = [LogicTag.BLOWOFF_REVERSAL]
    if _is_low_base_rebound(token):
        tags.append(LogicTag.LOW_BASE_REBOUND)
    for tag in reasoning.tags:
        if tag not in tags:
            tags.append(tag)

    guarded_reasoning = replace(
        reasoning,
        decision=guarded_decision,
        tags=tags[:3],
        insight=(
            f"价格已从24h高点回落 {pullback:.1f}%，当前处在24h区间"
            f" {range_position:.1f}% 位置。该形态优先按冲高回落处理，"
            f"最近5m/15m/1h分别为 {token.ticker.price_change_5m:+.2f}%/"
            f"{token.ticker.price_change_15m:+.2f}%/"
            f"{token.ticker.price_change_1h:+.2f}%。不再给做多信号。"
        ),
        risk_note=f"高点回撤 {pullback:.1f}% 后追多风险过高，等待重新站回强势区。",
    )
    return replace(opportunity, reasoning=guarded_reasoning), True


def _low_base_rebound_guard_decision(
    token: DemonToken,
    reasoning: ReasoningResult,
) -> Opportunity | None:
    if reasoning.decision != Decision.SHORT or not _is_low_base_rebound(token):
        return None

    tags = [LogicTag.LOW_BASE_REBOUND]
    for tag in reasoning.tags:
        if tag not in tags:
            tags.append(tag)

    guarded_reasoning = replace(
        reasoning,
        decision=Decision.WATCH,
        tags=tags[:3],
        insight=(
            f"价格已从1小时低点反弹 {token.ticker.rebound_from_1h_low_pct:.1f}%，"
            f"最近5m/15m/1h为 {token.ticker.price_change_5m:+.2f}%/"
            f"{token.ticker.price_change_15m:+.2f}%/"
            f"{token.ticker.price_change_1h:+.2f}%。低位拉升阶段不再给做空信号。"
        ),
        risk_note="低位急拉时追空风险高，等待反抽衰竭确认。",
    )
    return Opportunity(token=token, reasoning=guarded_reasoning)


def _price_action_guard_decision(token: DemonToken) -> Decision | None:
    pullback = _pullback_from_high_pct(token)
    range_position = _range_position_pct(token)
    price_change = token.ticker.price_change_24h

    if token.ticker.price_change_5m <= -5 or token.ticker.price_change_15m <= -10:
        if token.holding.oi_change_pct > 10 and token.ticker.pullback_from_1h_high_pct >= 18:
            return Decision.SHORT
        return Decision.WATCH

    if (
        token.ticker.price_change_15m <= -6
        and token.ticker.pullback_from_1h_high_pct >= 12
    ):
        return Decision.WATCH

    if price_change >= 35 and pullback >= 28:
        if (
            range_position <= 38
            and token.holding.oi_change_pct < 0
            and not _is_low_base_rebound(token)
        ):
            return Decision.SHORT
        return Decision.WATCH

    if price_change >= 18 and pullback >= 22 and range_position <= 50:
        return Decision.WATCH

    return None


def _is_low_base_rebound(token: DemonToken) -> bool:
    ticker = token.ticker
    return (
        ticker.rebound_from_1h_low_pct >= 8
        or ticker.price_change_15m >= 5
        or ticker.price_change_1h >= 8
    )


def _pullback_from_high_pct(token: DemonToken) -> float:
    high_price = token.ticker.high_price_24h
    if high_price <= 0:
        return 0.0
    return max(0.0, min(100.0, (high_price - token.ticker.price) / high_price * 100))


def _range_position_pct(token: DemonToken) -> float:
    high_price = token.ticker.high_price_24h
    low_price = token.ticker.low_price_24h
    price_range = high_price - low_price
    if price_range <= 0:
        return 50.0
    value = (token.ticker.price - low_price) / price_range * 100
    return max(0.0, min(100.0, value))


def _loads_json_object(content: str) -> dict:
    cleaned = content.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        decoded = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.S)
        if not match:
            raise
        decoded = json.loads(match.group(0))
    if not isinstance(decoded, dict):
        raise ValueError("AI response must be a JSON object")
    return decoded


def _coerce_decision(value: object, fallback: Decision) -> Decision:
    normalized = str(value or "").strip().lower()
    mapping = {
        "long": Decision.LONG,
        "做多": Decision.LONG,
        "short": Decision.SHORT,
        "做空": Decision.SHORT,
        "watch": Decision.WATCH,
        "观察": Decision.WATCH,
    }
    return mapping.get(normalized, fallback)


def _coerce_tags(value: object, fallback: List[LogicTag]) -> List[LogicTag]:
    if not isinstance(value, list):
        return fallback

    allowed = {tag.value: tag for tag in LogicTag}
    tags: List[LogicTag] = []
    for item in value:
        tag = allowed.get(str(item).strip())
        if tag is not None and tag not in tags:
            tags.append(tag)

    return tags[:3] or fallback


def _coerce_text(value: object, fallback: str, max_chars: int) -> str:
    text = str(value or "").strip()
    if not text:
        return fallback
    return text[:max_chars]


def _stabilize_decision(
    previous: Decision,
    current: Decision,
    score: float,
    prev_score: float,
    age_seconds: float,
) -> Decision:
    if age_seconds > 1800:
        return current

    score_delta = abs(score - prev_score)

    if previous == current:
        return current

    if previous == Decision.LONG:
        if score >= 70 and score_delta < 12:
            return Decision.LONG
        if score >= 62:
            return Decision.WATCH
        return current

    if previous == Decision.SHORT:
        if score <= 72 and score_delta < 12:
            return Decision.SHORT
        if score <= 80:
            return Decision.WATCH
        return current

    if current == Decision.LONG and score >= 66:
        return Decision.LONG
    if current == Decision.SHORT and score <= 60:
        return Decision.SHORT
    return Decision.WATCH


def _apply_stability_context_guard(
    token: DemonToken,
    previous: Decision,
    current: Decision,
    stabilized: Decision,
) -> Decision:
    if previous == stabilized:
        if previous == Decision.SHORT and _bullish_reversal_active(token):
            return Decision.WATCH
        if previous == Decision.LONG and _bearish_reversal_active(token):
            return Decision.WATCH

    if stabilized == Decision.SHORT and _is_low_base_rebound(token):
        return Decision.WATCH
    if stabilized == Decision.LONG and _price_action_guard_decision(token) == Decision.SHORT:
        return Decision.WATCH

    return stabilized


def _rebuild_stabilized_insight(
    token: DemonToken,
    tags: List[LogicTag],
    decision: Decision,
) -> str:
    reasoner = YaobiReasoner(ai_config=None)
    return f"延续风控修正：{reasoner._build_insight(token, tags, decision)}"


def _rebuild_stabilized_risk_note(
    token: DemonToken,
    decision: Decision,
) -> str:
    reasoner = YaobiReasoner(ai_config=None)
    return reasoner._build_risk_note(token, decision)


def _bullish_reversal_active(token: DemonToken) -> bool:
    return (
        token.ticker.price_change_24h >= 20
        and token.holding.oi_change_pct > 0
        and token.holding.large_order_net_inflow > 0
        and (
            token.ticker.rebound_from_1h_low_pct >= 3
            or token.ticker.price_change_15m >= -1
            or token.ticker.price_change_1h >= 0
        )
    )


def _bearish_reversal_active(token: DemonToken) -> bool:
    return (
        token.ticker.pullback_from_1h_high_pct >= 12
        and token.holding.large_order_net_inflow < 0
        and (
            token.ticker.price_change_5m <= -1
            or token.ticker.price_change_15m <= -3
            or token.ticker.price_change_1h <= -2
        )
    )

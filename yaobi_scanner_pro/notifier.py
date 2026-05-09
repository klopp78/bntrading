from __future__ import annotations

import html
import asyncio
import logging
import os
import json
from abc import ABC, abstractmethod
from pathlib import Path
from datetime import datetime, timezone
from typing import List

import aiohttp

from yaobi_scanner_pro.config import TelegramConfig
from yaobi_scanner_pro.exchange import fetch_binance_futures_tradable_symbols
from yaobi_scanner_pro.models import Opportunity, ScanResult
from yaobi_scanner_pro.signal_engine import (
    TradeSignal,
    mark_signals_sent,
    select_pushable_signals,
)


logger = logging.getLogger(__name__)


class Notifier(ABC):
    """消息推送抽象层。"""

    @abstractmethod
    async def send_scan_result(self, result: ScanResult) -> None:
        """发送扫描结果。"""

    @abstractmethod
    async def send_text(self, text: str) -> bool:
        """发送纯文本消息。"""


class ConsoleNotifier(Notifier):
    """未配置 Telegram 时输出到控制台。"""

    async def send_scan_result(self, result: ScanResult) -> None:
        print(render_yaobi_message(result))
        logger.info(
            "Scan result printed to console: opportunities=%s",
            len(result.opportunities),
        )

    async def send_text(self, text: str) -> bool:
        print(text)
        return True


class TelegramNotifier(Notifier):
    """Telegram Bot 推送。"""

    def __init__(self, config: TelegramConfig) -> None:
        if not config.is_ready:
            raise ValueError("Telegram config is incomplete")
        self._bot_token = config.bot_token
        self._chat_id = config.chat_id
        self._session: aiohttp.ClientSession | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    async def send_scan_result(self, result: ScanResult) -> None:
        signals: List[TradeSignal] = []
        if _env_bool("YAOBI_TELEGRAM_SIGNAL_ONLY", True):
            signals = select_pushable_signals(result)
            signals = await self._filter_supported_execution_signals(signals)
            if not signals:
                logger.info("Telegram push skipped: no executable trade signal.")
                return
            text = render_yaobi_signal_message(result, signals)
        else:
            text = render_yaobi_message(result)

        delivered = await self.send_text(text)
        if delivered and signals:
            mark_signals_sent(signals, result.generated_at)

    async def send_text(self, text: str) -> bool:
        url = f"https://api.telegram.org/bot{self._bot_token}/sendMessage"
        payload = {
            "chat_id": self._chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }

        for attempt in range(1, 4):
            try:
                session = await self._get_session()
                async with session.post(url, json=payload, timeout=30) as response:
                    if response.status >= 400:
                        body = await response.text()
                        raise RuntimeError(
                            f"Telegram push failed: HTTP {response.status}: {body}"
                        )
                    body = await response.json(content_type=None)
                    message_id = body.get("result", {}).get("message_id", "-")
                    logger.info(
                        "Telegram push delivered: chat_id=%s message_id=%s opportunities=%s",
                        self._chat_id,
                        message_id,
                        text.count("\n") + 1,
                    )
                return True
            except Exception as exc:
                if attempt == 3:
                    logger.error("Telegram push dropped after retries: %s", exc)
                    return False
                logger.warning(
                    "Telegram push attempt %s failed, retrying: %s",
                    attempt,
                    exc,
                )
                await asyncio.sleep(attempt * 2)
        return False

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()

    async def _get_session(self) -> aiohttp.ClientSession:
        current_loop = asyncio.get_running_loop()
        if (
            self._session is None
            or self._session.closed
            or self._loop is not current_loop
        ):
            if self._session is not None and not self._session.closed:
                await self._session.close()
            self._session = aiohttp.ClientSession(trust_env=True)
            self._loop = current_loop
        return self._session

    async def _filter_supported_execution_signals(
        self,
        signals: List[TradeSignal],
    ) -> List[TradeSignal]:
        if not signals:
            return signals
        if not _env_bool("YAOBI_EXECUTION_ENABLED", False):
            return signals
        if os.environ.get("YAOBI_EXECUTION_EXCHANGE", "binance_futures") != "binance_futures":
            return signals

        supported = await fetch_binance_futures_tradable_symbols()
        filtered: List[TradeSignal] = []
        for signal in signals:
            symbol = signal.opportunity.token.symbol.upper()
            if symbol not in supported:
                logger.warning(
                    "Telegram signal suppressed for unsupported Binance futures symbol: %s",
                    symbol,
                )
                continue
            filtered.append(signal)
        return self._filter_by_execution_capacity(filtered)

    def _filter_by_execution_capacity(
        self,
        signals: List[TradeSignal],
    ) -> List[TradeSignal]:
        if not signals:
            return signals
        try:
            max_positions = int(os.environ.get("YAOBI_EXECUTION_MAX_OPEN_POSITIONS", "3"))
        except ValueError:
            max_positions = 3
        state_path = Path(
            os.environ.get(
                "YAOBI_EXECUTION_STATE_FILE",
                "logs/execution_state.json",
            )
        )
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            return signals

        positions = state.get("positions", {}) if isinstance(state, dict) else {}
        if not isinstance(positions, dict):
            return signals
        events = state.get("events", []) if isinstance(state, dict) else []
        if not isinstance(events, list):
            events = []

        push_on_open_window_seconds = _env_int(
            "YAOBI_SIGNAL_PUSH_ON_OPEN_WINDOW_SECONDS",
            180,
        )
        recent_open_symbols = _collect_recent_open_symbols(
            events=events,
            window_seconds=max(0, push_on_open_window_seconds),
        )
        open_symbols = {
            str(symbol).upper()
            for symbol, payload in positions.items()
            if isinstance(payload, dict) and payload.get("status") == "OPEN"
        }

        executable: List[TradeSignal] = []
        incoming_new_slots = 0
        for signal in signals:
            symbol = signal.opportunity.token.symbol.upper()
            if symbol in open_symbols:
                if symbol in recent_open_symbols:
                    executable.append(signal)
                    logger.info(
                        "Telegram signal allowed for freshly-opened symbol (%s).",
                        symbol,
                    )
                    continue
                logger.info(
                    "Telegram signal suppressed: symbol already open (%s).",
                    symbol,
                )
                continue
            if len(open_symbols) + incoming_new_slots >= max_positions:
                logger.info(
                    "Telegram signal suppressed: max_open_positions reached (%s).",
                    max_positions,
                )
                continue
            incoming_new_slots += 1
            executable.append(signal)
        return executable


def _collect_recent_open_symbols(
    events: List[dict],
    window_seconds: int,
) -> set[str]:
    if window_seconds <= 0:
        return set()
    now = datetime.now(timezone.utc)
    symbols: set[str] = set()
    for item in reversed(events):
        if not isinstance(item, dict):
            continue
        if str(item.get("status", "")).upper() != "OPEN":
            continue
        symbol = str(item.get("symbol", "")).upper()
        if not symbol:
            continue
        opened_at = _parse_iso_datetime(item.get("opened_at"))
        if opened_at is None:
            continue
        age_seconds = (now - opened_at).total_seconds()
        if age_seconds <= window_seconds:
            symbols.add(symbol)
        if age_seconds > window_seconds:
            break
    return symbols


def _parse_iso_datetime(raw: object) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def build_notifier(config: TelegramConfig) -> Notifier:
    if config.is_ready:
        logger.info("Telegram notifier enabled: chat_id=%s", config.chat_id)
        return TelegramNotifier(config)
    if config.enabled:
        logger.warning(
            "Telegram is enabled but token/chat_id is incomplete; using console notifier."
        )
    else:
        logger.info("Telegram notifier disabled; using console notifier.")
    return ConsoleNotifier()


def render_yaobi_message(result: ScanResult) -> str:
    generated = result.generated_at.astimezone(timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )
    lines: List[str] = [
        "<b>YAOBI SCANNER</b>",
        f"Time: <code>{generated}</code>",
        f"Candidate Pool: <code>{result.candidate_count}</code>",
        f"Demon Pool: <code>{result.demon_count}</code>",
        "",
    ]

    if not result.opportunities:
        lines.append("No qualified opportunities in this scan.")
        return "\n".join(lines)

    for rank, opportunity in enumerate(result.opportunities, start=1):
        lines.extend(_render_opportunity(rank, opportunity))
        if rank != len(result.opportunities):
            lines.append("")

    return "\n".join(lines)


def render_yaobi_signal_message(
    result: ScanResult,
    signals: List[TradeSignal],
) -> str:
    generated = result.generated_at.astimezone(timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )
    leverage = _env_int("YAOBI_EXECUTION_LEVERAGE", 10)
    position_size = _env_int("YAOBI_EXECUTION_POSITION_SIZE_USDT", 500)
    lines: List[str] = [
        "<b>币安妖币监控平台｜开仓信号</b>",
        f"时间：<code>{generated}</code>",
        (
            f"候选池：<code>{result.candidate_count}</code> ｜ "
            f"妖币池：<code>{result.demon_count}</code> ｜ "
            f"信号数：<code>{len(signals)}</code>"
        ),
        "",
    ]

    for rank, signal in enumerate(signals, start=1):
        lines.extend(
            _render_trade_signal(
                rank=rank,
                signal=signal,
                leverage=leverage,
                position_size_usdt=position_size,
            )
        )
        if rank != len(signals):
            lines.append("")

    return "\n".join(lines)


def _render_trade_signal(
    rank: int,
    signal: TradeSignal,
    leverage: int,
    position_size_usdt: int,
) -> List[str]:
    opportunity = signal.opportunity
    token = opportunity.token
    reasoning = opportunity.reasoning
    
    side_emoji = "🟢【冲量启动】" if signal.side.value == "Long" else "🔴【动能破位】"
    vol_spike = token.ticker.recent_volume_ratio
    # 冲量等级视觉可视化
    vol_emoji = "🚀" * min(3, max(1, int(vol_spike * 0.8))) if vol_spike > 1.2 else "⚡️"
    
    tags = " / ".join(tag.value for tag in reasoning.tags[:3])
    entry_price = token.ticker.price
    
    return [
        f"<b>#信号{rank}｜{side_emoji} {html.escape(token.symbol)}</b> {vol_emoji}",
        f"━━━━━━━━━━━━━━",
        (
            f"🔥 <b>爆发评分:</b> <code>{token.score.final_score:.0f}</code> "
            f"(发力: <code>{token.score.volume_component:.0f}</code>)"
        ),
        f"📊 <b>成交加速:</b> <code>{vol_spike:.2f}x</code> (近期/均值)",
        (
            f"⏱ <b>动能共振:</b> 5m: <code>{token.ticker.price_change_5m:+.2f}%</code> | "
            f"15m: <code>{token.ticker.price_change_15m:+.2f}%</code>"
        ),
        (
            f"💎 <b>大单净流:</b> <code>{token.holding.large_order_net_inflow/10000:.1f}万</code> | "
            f"OI: <code>{token.holding.oi_change_pct:+.2f}%</code>"
        ),
        f"━━━━━━━━━━━━━━",
        f"💵 <b>现价进场:</b> <code>{entry_price:.6g}</code>",
        f"🎯 <b>确认逻辑:</b> <code>{html.escape(signal.trigger)}</code>",
        f"⚠️ <b>止损失效:</b> {html.escape(signal.invalidation)}",
        f"🛡 <b>风险梯度:</b> {html.escape(signal.risk_plan)}",
        f"💡 <b>AI 冲量透视:</b> <i>{html.escape(_truncate_text(reasoning.insight, 120))}</i>",
        f"━━━━━━━━━━━━━━",
        f"💰 <b>预设规模:</b> <code>{position_size_usdt} USDT（{leverage}x）</code>",
    ]


def _render_opportunity(rank: int, opportunity: Opportunity) -> List[str]:
    token = opportunity.token
    reasoning = opportunity.reasoning
    tags = " / ".join(tag.value for tag in reasoning.tags)

    return [
        f"<b>#{rank} {html.escape(token.symbol)}</b>",
        (
            f"Price: <code>{token.ticker.price:g}</code> | "
            f"24h: <code>{token.ticker.price_change_24h:+.2f}%</code>"
        ),
        (
            f"24h High Pullback: "
            f"<code>{_pullback_from_high_pct(opportunity):.2f}%</code>"
        ),
        (
            f"5m/15m/1h: "
            f"<code>{token.ticker.price_change_5m:+.2f}%</code> / "
            f"<code>{token.ticker.price_change_15m:+.2f}%</code> / "
            f"<code>{token.ticker.price_change_1h:+.2f}%</code>"
        ),
        (
            f"1h High Pullback: "
            f"<code>{token.ticker.pullback_from_1h_high_pct:.2f}%</code> | "
            f"1h Low Rebound: "
            f"<code>{token.ticker.rebound_from_1h_low_pct:.2f}%</code> | "
            f"5m Close Pos: "
            f"<code>{token.ticker.last_candle_close_position_pct:.2f}%</code>"
        ),
        (
            f"OI: <code>{token.holding.oi_change_pct:+.2f}%</code> | "
            f"Score: <code>{token.score.final_score:.2f}</code> | "
            f"Decision: <b>{reasoning.decision.value}</b>"
        ),
        f"Logic: <code>{html.escape(tags)}</code>",
        f"AI: {html.escape(reasoning.insight)}",
        f"Risk: {html.escape(reasoning.risk_note)}",
    ]


def _pullback_from_high_pct(opportunity: Opportunity) -> float:
    ticker = opportunity.token.ticker
    if ticker.high_price_24h <= 0:
        return 0.0
    return max(0.0, min(100.0, (ticker.high_price_24h - ticker.price) / ticker.high_price_24h * 100))


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, str(default)).strip()
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, str(default)).strip()
    try:
        return float(raw)
    except ValueError:
        return default


def _signal_tier_text(score: float, pool_floor: float, execution_floor: float) -> str:
    if score < pool_floor:
        return f"淘汰层(<{pool_floor:.0f})"
    if score < execution_floor:
        return f"观察层({pool_floor:.0f}-{execution_floor - 1:.0f})"
    return f"执行层(>={execution_floor:.0f})"


def _truncate_text(text: str, limit: int) -> str:
    content = str(text or "").strip()
    if len(content) <= limit:
        return content
    return f"{content[:limit - 1]}…"

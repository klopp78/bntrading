from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import time
import aiohttp
from abc import ABC, abstractmethod
from collections import deque
from datetime import datetime, timezone
from typing import AsyncIterator, Deque, Dict, Iterable, List, Set

from yaobi_scanner_pro.http_client import fetch_json
from yaobi_scanner_pro.models import MarketTicker
from yaobi_scanner_pro.rate_limit import BackoffState
from yaobi_scanner_pro.symbols import is_yaobi_symbol


logger = logging.getLogger(__name__)
_TRADABLE_FUTURES_SYMBOLS: Set[str] = set()
_TRADABLE_FUTURES_FETCHED_AT: datetime | None = None
_TRADABLE_FUTURES_LOCK = asyncio.Lock()
_RECENT_MARKET_CACHE: Dict[str, tuple[float, dict[str, float]]] = {}
_RECENT_MARKET_CACHE_LOCK = asyncio.Lock()


class MarketDataProvider(ABC):
    """行情数据源抽象层。"""

    @abstractmethod
    async def stream_tickers(self) -> AsyncIterator[List[MarketTicker]]:
        """持续输出行情快照。"""


class MockMarketDataProvider(MarketDataProvider):
    """本地模拟行情，生成可重复但带轻微波动的数据。"""

    def __init__(self, interval_seconds: float = 0.2) -> None:
        self._interval_seconds = interval_seconds
        self._symbols = [
            "1000PEPEUSDT",
            "WIFUSDT",
            "ONDOUSDT",
            "TIAUSDT",
            "SEIUSDT",
            "ALTUSDT",
            "JUPUSDT",
            "ORDIUSDT",
            "SUIUSDT",
            "ENAUSDT",
            "PYTHUSDT",
            "MEMEUSDT",
            "BTCUSDT",
            "ETHUSDT",
            "BNBUSDT",
        ]

    async def stream_tickers(self) -> AsyncIterator[List[MarketTicker]]:
        round_id = 0
        while True:
            random.seed(20260424 + round_id)
            tickers: List[MarketTicker] = []
            for index, symbol in enumerate(self._symbols):
                base_price = 0.002 + index * 0.37
                if symbol == "BTCUSDT":
                    base_price = 64000
                elif symbol == "ETHUSDT":
                    base_price = 3200
                elif symbol == "BNBUSDT":
                    base_price = 590

                price_change = random.uniform(-9, 32)
                volume_zscore = random.uniform(1.1, 6.8)
                if index in {0, 2, 5, 8, 10, 11}:
                    volume_zscore += random.uniform(0.9, 2.4)

                price = round(base_price * random.uniform(0.92, 1.15), 8)
                high_price = round(price * random.uniform(1.01, 1.18), 8)
                low_price = round(price * random.uniform(0.82, 0.99), 8)
                tickers.append(
                    MarketTicker(
                        symbol=symbol,
                        price=price,
                        price_change_24h=round(price_change, 2),
                        quote_volume_24h=round(
                            random.uniform(18_000_000, 420_000_000),
                            2,
                        ),
                        volume_zscore=round(volume_zscore, 2),
                        high_price_24h=high_price,
                        low_price_24h=low_price,
                        updated_at=datetime.now(timezone.utc),
                    )
                )

            round_id += 1
            yield tickers
            await asyncio.sleep(self._interval_seconds)


class BinanceFuturesWebSocketProvider(MarketDataProvider):
    """Binance U 本位合约全市场 ticker WebSocket 数据源。

    该类包含完整断线重连逻辑。网络、服务端断开、JSON 解析异常都会触发重连，
    重连采用指数退避并带随机抖动，避免在交易所抖动时形成请求风暴。
    """

    def __init__(self, ws_url: str, quote_asset: str) -> None:
        self._ws_url = ws_url
        self._quote_asset = quote_asset.upper()
        self._previous_quote_volume: Dict[str, float] = {}
        self._volume_delta_history: Dict[str, Deque[float]] = {}
        self._memory_snapshot: Dict[str, MarketTicker] = {}
        self._memory_snapshot_updated_at = 0.0
        self._volume_window_size = 120
        self._min_zscore_samples = 20
        self._message_timeout_seconds = _env_float(
            "YAOBI_WS_MESSAGE_TIMEOUT_SECONDS",
            15.0,
        )
        self._snapshot_max_age_seconds = _env_float(
            "YAOBI_WS_SNAPSHOT_MAX_AGE_SECONDS",
            30.0,
        )

    async def stream_tickers(self) -> AsyncIterator[List[MarketTicker]]:
        try:
            import websockets
        except ImportError as exc:
            raise RuntimeError(
                "websockets package is required for binance_ws mode"
            ) from exc

        backoff = BackoffState(base_delay=1.0, max_delay=45.0)

        while True:
            try:
                async with websockets.connect(
                    self._ws_url,
                    ping_interval=20,
                    ping_timeout=20,
                    close_timeout=10,
                    max_queue=8,
                ) as websocket:
                    backoff.reset()
                    while True:
                        raw_message = await asyncio.wait_for(
                            websocket.recv(),
                            timeout=max(5.0, self._message_timeout_seconds),
                        )
                        tickers = self._parse_ticker_payload(raw_message)
                        if tickers:
                            yield tickers
                        else:
                            logger.debug(
                                "Binance WebSocket packet parsed with no tradable yaobi symbols."
                            )
            except asyncio.TimeoutError:
                delay = backoff.next_delay()
                logger.warning(
                    "Binance WebSocket produced no message for %.1fs, reconnecting in %.1fs.",
                    self._message_timeout_seconds,
                    delay,
                )
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                delay = backoff.next_delay()
                logger.warning(
                    "Binance WebSocket disconnected, reconnecting in %.1fs: %s",
                    delay,
                    exc,
                )
                await asyncio.sleep(delay)

    def _parse_ticker_payload(self, raw_message: str) -> List[MarketTicker]:
        payload = json.loads(raw_message)
        items = payload if isinstance(payload, list) else [payload]
        tickers: List[MarketTicker] = []

        for item in items:
            symbol = str(item.get("s", "")).upper()
            if not symbol.endswith(self._quote_asset) or not is_yaobi_symbol(symbol):
                continue

            quote_volume = _safe_float(item.get("q"))
            base_volume = _safe_float(item.get("v"))
            price = _safe_float(item.get("c"))
            price_change = _safe_float(item.get("P"))
            high_price = _safe_float(item.get("h"))
            low_price = _safe_float(item.get("l"))

            tickers.append(
                MarketTicker(
                    symbol=symbol,
                    price=price,
                    price_change_24h=price_change,
                    quote_volume_24h=quote_volume,
                    volume_zscore=self._estimate_volume_zscore(
                        symbol=symbol,
                        quote_volume=quote_volume,
                        base_volume=base_volume,
                    ),
                    high_price_24h=high_price,
                    low_price_24h=low_price,
                    updated_at=datetime.now(timezone.utc),
                )
            )

        if tickers:
            for ticker in tickers:
                self._memory_snapshot[ticker.symbol] = ticker
            self._memory_snapshot_updated_at = time.monotonic()

        return tickers

    async def get_current_snapshot(self) -> List[MarketTicker]:
        """Return the current in-memory ticker snapshot without REST weight."""

        if not self._memory_snapshot:
            return []
        if self.snapshot_age_seconds() > self._snapshot_max_age_seconds:
            return []
        snapshot = list(self._memory_snapshot.values())
        snapshot.sort(key=lambda item: item.quote_volume_24h, reverse=True)
        return snapshot

    def snapshot_age_seconds(self) -> float:
        if self._memory_snapshot_updated_at <= 0:
            return float("inf")
        return time.monotonic() - self._memory_snapshot_updated_at

    def _estimate_volume_zscore(
        self,
        symbol: str,
        quote_volume: float,
        base_volume: float,
    ) -> float:
        previous = self._previous_quote_volume.get(symbol)
        self._previous_quote_volume[symbol] = quote_volume

        if previous is None:
            return _estimate_volume_zscore(
                quote_volume=quote_volume,
                base_volume=base_volume,
            )

        current_delta = max(0.0, quote_volume - previous)
        history = self._volume_delta_history.setdefault(
            symbol,
            deque(maxlen=self._volume_window_size),
        )

        if len(history) < self._min_zscore_samples:
            history.append(current_delta)
            return _estimate_volume_zscore(
                quote_volume=quote_volume,
                base_volume=base_volume,
            )

        mean = sum(history) / len(history)
        variance = sum((value - mean) ** 2 for value in history) / len(history)
        stdev = variance ** 0.5
        history.append(current_delta)

        if stdev <= 1e-9:
            if mean <= 0:
                return 0.0
            stdev = max(mean * 0.1, 1.0)

        return round(min(12.0, max(0.0, (current_delta - mean) / stdev)), 2)


class BinanceFuturesRestProvider(MarketDataProvider):
    """Binance futures REST polling provider."""

    async def stream_tickers(self) -> AsyncIterator[List[MarketTicker]]:
        while True:
            yield await fetch_binance_futures_snapshot()


def _safe_float(value: object, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _estimate_volume_zscore(quote_volume: float, base_volume: float) -> float:
    """实时流缺少历史窗口时，用成交额与成交量给出保守估算。

    生产环境建议替换为 Redis 或时序数据库中的滚动均值与标准差。
    """

    if quote_volume <= 0:
        return 0.0

    liquidity_boost = min(quote_volume / 100_000_000, 4.5)
    activity_boost = min(base_volume / 10_000_000, 2.5)
    return round(1.2 + liquidity_boost + activity_boost, 2)


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, str(default)).strip()
    try:
        return float(raw)
    except ValueError:
        return default


def merge_latest_tickers(ticker_batches: Iterable[List[MarketTicker]]) -> Dict[str, MarketTicker]:
    latest: Dict[str, MarketTicker] = {}
    for batch in ticker_batches:
        for ticker in batch:
            latest[ticker.symbol] = ticker
    return latest


def build_market_provider(
    mode: str,
    ws_url: str,
    quote_asset: str,
) -> MarketDataProvider:
    normalized = mode.strip().lower()
    if normalized == "mock":
        return MockMarketDataProvider()
    if normalized == "binance_ws":
        return BinanceFuturesWebSocketProvider(ws_url=ws_url, quote_asset=quote_asset)
    if normalized == "binance_rest":
        return BinanceFuturesRestProvider()

    raise ValueError("Unsupported market mode. Use: mock, binance_ws, binance_rest.")


async def fetch_binance_futures_snapshot(
    base_url: str = "https://fapi.binance.com",
) -> List[MarketTicker]:
    """Fetch a single real Binance futures snapshot via REST.

    This is used as a fallback for one-shot scans when the WebSocket first
    packet is slow or unavailable.
    """

    url = f"{base_url.rstrip('/')}/fapi/v1/ticker/24hr"
    data = await fetch_json(url, timeout_seconds=12)

    tickers = [
        item
        for item in data
        if is_yaobi_symbol(str(item.get("symbol", "")))
        and float(item.get("quoteVolume", 0.0)) > 0
    ]
    quote_volumes = [float(item.get("quoteVolume", 0.0)) for item in tickers]
    mean = sum(quote_volumes) / max(len(quote_volumes), 1)
    variance = sum((value - mean) ** 2 for value in quote_volumes) / max(
        len(quote_volumes),
        1,
    )
    stdev = variance ** 0.5 or 1.0

    snapshot: List[MarketTicker] = []
    for item in tickers:
        quote_volume = float(item.get("quoteVolume", 0.0))
        zscore = (quote_volume - mean) / stdev
        snapshot.append(
            MarketTicker(
                symbol=str(item["symbol"]),
                price=float(item.get("lastPrice", 0.0)),
                price_change_24h=float(item.get("priceChangePercent", 0.0)),
                quote_volume_24h=quote_volume,
                volume_zscore=round(max(0.0, zscore + 3.0), 2),
                high_price_24h=float(item.get("highPrice", 0.0)),
                low_price_24h=float(item.get("lowPrice", 0.0)),
                updated_at=datetime.now(timezone.utc),
            )
        )

    snapshot.sort(key=lambda item: item.quote_volume_24h, reverse=True)
    return snapshot


async def fetch_binance_recent_market_metrics(
    symbol: str,
    base_url: str = "https://fapi.binance.com",
    ttl_seconds: float | None = None,
) -> dict[str, float]:
    normalized_symbol = symbol.upper()
    effective_ttl = _recent_market_cache_ttl() if ttl_seconds is None else max(0.0, ttl_seconds)
    now = time.monotonic()
    cached = _RECENT_MARKET_CACHE.get(normalized_symbol)
    if effective_ttl > 0 and cached is not None and now - cached[0] <= effective_ttl:
        return cached[1]

    url = f"{base_url.rstrip('/')}/fapi/v1/klines"
    rows = await fetch_json(
        url,
        params={"symbol": symbol, "interval": "5m", "limit": "13"},
        timeout_seconds=8,
    )
    metrics = _build_recent_market_metrics(rows)
    if metrics:
        if effective_ttl > 0:
            async with _RECENT_MARKET_CACHE_LOCK:
                _RECENT_MARKET_CACHE[normalized_symbol] = (time.monotonic(), metrics)
    return metrics


async def fetch_binance_klines(
    symbol: str,
    interval: str = "15m",
    limit: int = 96,
    base_url: str = "https://fapi.binance.com",
) -> list[dict[str, float | int]]:
    url = f"{base_url.rstrip('/')}/fapi/v1/klines"
    rows = await fetch_json(
        url,
        params={"symbol": symbol, "interval": interval, "limit": str(limit)},
        timeout_seconds=10,
    )
    candles: list[dict[str, float | int]] = []
    for row in rows:
        candles.append(
            {
                "time": int(row[0]) // 1000,
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
            }
        )
    return candles


async def fetch_binance_major_quotes(
    symbols: list[str] | None = None,
    base_url: str = "https://fapi.binance.com",
) -> list[dict[str, float | str]]:
    target_symbols = symbols or ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT"]
    url = f"{base_url.rstrip('/')}/fapi/v1/ticker/24hr"

    async def fetch_one(symbol: str) -> dict[str, float | str] | None:
        row = await fetch_json(
            url,
            params={"symbol": symbol.upper()},
            timeout_seconds=8,
        )
        if not isinstance(row, dict):
            return None
        normalized = str(row.get("symbol", "")).upper()
        if not normalized:
            return None
        return {
            "symbol": normalized,
            "price": float(row.get("lastPrice", 0.0)),
            "price_change_24h": float(row.get("priceChangePercent", 0.0)),
        }

    rows = await asyncio.gather(
        *(fetch_one(symbol) for symbol in target_symbols),
        return_exceptions=True,
    )
    items: list[dict[str, float | str]] = [
        row for row in rows if isinstance(row, dict)
    ]
    order = {symbol.upper(): index for index, symbol in enumerate(target_symbols)}
    items.sort(key=lambda item: order.get(str(item["symbol"]), 999))
    return items


async def fetch_binance_mark_prices(
    symbols: list[str] | None = None,
    base_url: str = "https://fapi.binance.com",
) -> list[dict[str, float | str]]:
    normalized = [symbol.upper() for symbol in (symbols or []) if str(symbol).strip()]
    wanted = set(normalized)
    rows = await fetch_json(
        f"{base_url.rstrip('/')}/fapi/v1/premiumIndex",
        timeout_seconds=10,
    )
    if not isinstance(rows, list):
        return []
    items: list[dict[str, float | str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol", "")).upper()
        if wanted and symbol not in wanted:
            continue
        if not symbol:
            continue
        items.append(
            {
                "symbol": symbol,
                "mark_price": float(row.get("markPrice", 0.0)),
                "index_price": float(row.get("indexPrice", 0.0)),
                "funding_rate": float(row.get("lastFundingRate", 0.0)),
            }
        )
    if normalized:
        order = {symbol: index for index, symbol in enumerate(normalized)}
        items.sort(key=lambda item: order.get(str(item["symbol"]), 999999))
    return items


async def fetch_binance_futures_tradable_symbols(
    base_url: str = "https://fapi.binance.com",
    ttl_seconds: int = 1800,
) -> Set[str]:
    global _TRADABLE_FUTURES_FETCHED_AT

    now = datetime.now(timezone.utc)
    if (
        _TRADABLE_FUTURES_SYMBOLS
        and _TRADABLE_FUTURES_FETCHED_AT is not None
        and (now - _TRADABLE_FUTURES_FETCHED_AT).total_seconds() <= ttl_seconds
    ):
        return set(_TRADABLE_FUTURES_SYMBOLS)

    async with _TRADABLE_FUTURES_LOCK:
        now = datetime.now(timezone.utc)
        if (
            _TRADABLE_FUTURES_SYMBOLS
            and _TRADABLE_FUTURES_FETCHED_AT is not None
            and (now - _TRADABLE_FUTURES_FETCHED_AT).total_seconds() <= ttl_seconds
        ):
            return set(_TRADABLE_FUTURES_SYMBOLS)

        payload = await fetch_json(
            f"{base_url.rstrip('/')}/fapi/v1/exchangeInfo",
            timeout_seconds=20,
        )
        symbols: Set[str] = set()
        for item in payload.get("symbols", []):
            if not isinstance(item, dict):
                continue
            if str(item.get("status", "")).upper() != "TRADING":
                continue
            symbol = str(item.get("symbol", "")).upper()
            contract_type = str(item.get("contractType", "")).upper()
            if symbol and contract_type in {"PERPETUAL", "CURRENT_QUARTER", "NEXT_QUARTER"}:
                symbols.add(symbol)

        _TRADABLE_FUTURES_SYMBOLS.clear()
        _TRADABLE_FUTURES_SYMBOLS.update(symbols)
        _TRADABLE_FUTURES_FETCHED_AT = datetime.now(timezone.utc)
        return set(_TRADABLE_FUTURES_SYMBOLS)


async def stream_binance_major_quotes_ws(
    symbols: list[str] | None = None,
    ws_base_url: str = "wss://fstream.binance.com/stream",
) -> AsyncIterator[list[dict[str, float | str]]]:
    target_symbols = symbols or ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT"]
    normalized = [symbol.upper() for symbol in target_symbols]
    stream_names = "/".join(f"{symbol.lower()}@ticker" for symbol in normalized)
    ws_url = f"{ws_base_url.rstrip('/')}" + f"?streams={stream_names}"
    latest: dict[str, dict[str, float | str]] = {
        symbol: {
            "symbol": symbol,
            "price": 0.0,
            "price_change_24h": 0.0,
        }
        for symbol in normalized
    }
    message_timeout_seconds = max(
        5.0,
        _env_float("YAOBI_MAJORS_WS_MESSAGE_TIMEOUT_SECONDS", 15.0),
    )

    while True:
        try:
            timeout = aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=None)
            async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
                async with session.ws_connect(
                    ws_url,
                    heartbeat=20,
                    autoping=True,
                    compress=0,
                ) as websocket:
                    while True:
                        message = await asyncio.wait_for(
                            websocket.receive(),
                            timeout=message_timeout_seconds,
                        )
                        if message.type != aiohttp.WSMsgType.TEXT:
                            if message.type in {
                                aiohttp.WSMsgType.CLOSED,
                                aiohttp.WSMsgType.CLOSE,
                                aiohttp.WSMsgType.ERROR,
                            }:
                                break
                            continue

                        payload = json.loads(message.data)
                        data = payload.get("data", payload)
                        symbol = str(data.get("s", "")).upper()
                        if symbol not in latest:
                            continue

                        latest[symbol] = {
                            "symbol": symbol,
                            "price": float(data.get("c", 0.0)),
                            "price_change_24h": float(data.get("P", 0.0)),
                        }
                        yield [latest[item] for item in normalized]
        except asyncio.TimeoutError:
            logger.warning(
                "Major quotes WebSocket produced no message for %.1fs, reconnecting.",
                message_timeout_seconds,
            )
            await asyncio.sleep(2)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Major quotes WebSocket reconnecting after error: %s", exc)
            await asyncio.sleep(2)


def _build_recent_market_metrics(rows: list[list[object]]) -> dict[str, float]:
    candles = [
        {
            "open": _safe_float(row[1]),
            "high": _safe_float(row[2]),
            "low": _safe_float(row[3]),
            "close": _safe_float(row[4]),
            "quote_volume": _safe_float(row[7]) if len(row) > 7 else _safe_float(row[5]),
        }
        for row in rows
        if len(row) >= 6
    ]
    if not candles:
        return {}

    last = candles[-1]
    close = last["close"]
    high_1h = max(item["high"] for item in candles)
    low_1h = min(item["low"] for item in candles)
    recent_structure = candles[-3:] if len(candles) >= 3 else candles
    structure_high_15m = max(item["high"] for item in recent_structure)
    structure_low_15m = min(item["low"] for item in recent_structure)
    previous_volumes = [item["quote_volume"] for item in candles[:-1]]
    average_volume = sum(previous_volumes) / max(len(previous_volumes), 1)
    true_ranges = [
        max(
            item["high"] - item["low"],
            abs(item["high"] - candles[index - 1]["close"]) if index > 0 else 0.0,
            abs(item["low"] - candles[index - 1]["close"]) if index > 0 else 0.0,
        )
        for index, item in enumerate(candles[-12:])
    ]
    atr = sum(true_ranges) / max(len(true_ranges), 1)

    return {
        "price_change_5m": round(_change_pct(last["open"], close), 2),
        "price_change_15m": round(_window_change_pct(candles, 3), 2),
        "price_change_1h": round(_window_change_pct(candles, 12), 2),
        "recent_volume_ratio": round(
            last["quote_volume"] / average_volume if average_volume > 0 else 0.0,
            2,
        ),
        "pullback_from_1h_high_pct": round(
            _change_pct(high_1h, close) * -1 if high_1h > close else 0.0,
            2,
        ),
        "rebound_from_1h_low_pct": round(
            _change_pct(low_1h, close) if close > low_1h else 0.0,
            2,
        ),
        "range_position_1h_pct": round(_range_position(low_1h, high_1h, close), 2),
        "last_candle_close_position_pct": round(
            _range_position(last["low"], last["high"], close),
            2,
        ),
        "atr_15m_pct": round((atr / close * 100) if close > 0 else 0.0, 2),
        "structure_high_15m": round(structure_high_15m, 8),
        "structure_low_15m": round(structure_low_15m, 8),
    }


def _window_change_pct(candles: list[dict[str, float]], periods: int) -> float:
    if len(candles) < periods:
        return 0.0
    return _change_pct(candles[-periods]["open"], candles[-1]["close"])


def _change_pct(start: float, end: float) -> float:
    if start <= 0:
        return 0.0
    return (end - start) / start * 100


def _range_position(low: float, high: float, price: float) -> float:
    price_range = high - low
    if price_range <= 0:
        return 50.0
    return max(0.0, min(100.0, (price - low) / price_range * 100))


def _recent_market_cache_ttl() -> float:
    raw = os.environ.get("YAOBI_RECENT_MARKET_CACHE_TTL", "20").strip()
    try:
        value = float(raw)
    except ValueError:
        value = 20.0
    return max(5.0, min(180.0, value))

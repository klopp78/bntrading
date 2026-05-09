from __future__ import annotations

import asyncio
import collections
import json
import logging
import math
import os
import random
import re
import time
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Sequence

import aiohttp

from yaobi_scanner_pro.http_client import JsonHttpClient
from yaobi_scanner_pro.models import AlphaSignal, HoldingAnalysis, MarketSentiment
from yaobi_scanner_pro.rate_limit import RateLimitError
from yaobi_scanner_pro.symbols import is_yaobi_symbol


logger = logging.getLogger(__name__)


class SemanticSkillsProvider(ABC):
    """Semantic data layer used by the scanner."""

    @abstractmethod
    async def get_market_sentiment(
        self,
        symbols: List[str] | None = None,
    ) -> Dict[str, MarketSentiment]:
        """Return sentiment and attention scores per symbol."""

    @abstractmethod
    async def get_holding_analysis(
        self,
        symbols: List[str] | None = None,
    ) -> Dict[str, HoldingAnalysis]:
        """Return OI, large-order flow, and long/short data per symbol."""

    @abstractmethod
    async def get_alpha_signals(self, symbols: List[str] | None = None) -> List[AlphaSignal]:
        """Return symbols that passed the anomaly pre-screen."""


class MockSemanticSkillsProvider(SemanticSkillsProvider):
    """Deterministic local data for offline verification."""

    _symbols = [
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
    ]

    async def get_market_sentiment(
        self,
        symbols: List[str] | None = None,
    ) -> Dict[str, MarketSentiment]:
        await asyncio.sleep(0.05)
        random.seed(20260424)
        wanted = set(symbols or self._symbols)

        keyword_map = {
            "1000PEPEUSDT": ["meme", "community", "short squeeze"],
            "WIFUSDT": ["meme rotation", "solana beta"],
            "ONDOUSDT": ["rwa", "institution"],
            "TIAUSDT": ["modular", "unlock"],
            "SEIUSDT": ["parallel evm", "ecosystem"],
            "ALTUSDT": ["airdrop", "restaking"],
            "JUPUSDT": ["solana defi", "governance"],
            "ORDIUSDT": ["btc ecosystem", "inscription"],
            "SUIUSDT": ["move", "gaming"],
            "ENAUSDT": ["synthetic dollar", "yield"],
            "PYTHUSDT": ["oracle", "data"],
            "MEMEUSDT": ["meme", "launchpad"],
        }

        result: Dict[str, MarketSentiment] = {}
        for index, symbol in enumerate(self._symbols):
            if symbol not in wanted:
                continue
            base = 45 + (index * 7) % 40
            heat = min(100.0, base + random.uniform(-8, 12))
            resonance = min(100.0, heat * random.uniform(0.75, 1.15))
            result[symbol] = MarketSentiment(
                symbol=symbol,
                heat_score=round(heat, 2),
                resonance_score=round(resonance, 2),
                source_breakdown={
                    "binance_square": round(heat * random.uniform(0.8, 1.1), 2),
                    "x": round(resonance * random.uniform(0.75, 1.2), 2),
                },
                keywords=keyword_map.get(symbol, [symbol.replace("USDT", "").lower()]),
            )
        return result

    async def get_holding_analysis(
        self,
        symbols: List[str] | None = None,
    ) -> Dict[str, HoldingAnalysis]:
        await asyncio.sleep(0.05)
        random.seed(20260425)
        wanted = set(symbols or self._symbols)

        result: Dict[str, HoldingAnalysis] = {}
        for index, symbol in enumerate(self._symbols):
            if symbol not in wanted:
                continue
            oi_change = random.uniform(-12, 38) + index * 0.9
            inflow = random.uniform(-3_000_000, 18_000_000)
            long_short = random.uniform(0.68, 2.35)
            funding = random.uniform(-0.0008, 0.0018)
            result[symbol] = HoldingAnalysis(
                symbol=symbol,
                oi_change_pct=round(oi_change, 2),
                large_order_net_inflow=round(inflow, 2),
                long_short_ratio=round(long_short, 3),
                funding_rate=round(funding, 6),
            )
        return result

    async def get_alpha_signals(self, symbols: List[str] | None = None) -> List[AlphaSignal]:
        await asyncio.sleep(0.05)
        random.seed(20260426)
        wanted = set(symbols or self._symbols)

        signals: List[AlphaSignal] = []
        for index, symbol in enumerate(self._symbols):
            if symbol not in wanted:
                continue
            zscore = 2.3 + random.random() * 4.8
            price_change = random.uniform(-8, 35)
            if index in {0, 3, 5, 8, 10}:
                zscore += 1.2
            signals.append(
                AlphaSignal(
                    symbol=symbol,
                    volume_zscore=round(zscore, 2),
                    price_change_24h=round(price_change, 2),
                    reason="Volume anomaly passed the pre-screen threshold",
                )
            )
        signals.sort(key=lambda signal: signal.volume_zscore, reverse=True)
        return signals


class BinancePublicClient:
    """Binance futures public REST fallback client."""

    def __init__(self, base_url: str = "https://fapi.binance.com") -> None:
        self._base_url = base_url.rstrip("/")
        self._http = JsonHttpClient()

    async def _get_json(self, path: str, params: Dict[str, str] | None = None):
        url = f"{self._base_url}{path}"
        try:
            return await self._http.fetch_json(
                url,
                params=params or {},
                timeout_seconds=12,
            )
        except RateLimitError as exc:
            raise RateLimitError(f"Binance rate limited: {path}") from exc

    async def close(self) -> None:
        await self._http.close()

    async def ticker_24h(self) -> list[dict]:
        return await self._get_json("/fapi/v1/ticker/24hr")

    async def ticker_24h_symbol(self, symbol: str) -> dict:
        return await self._get_json("/fapi/v1/ticker/24hr", {"symbol": symbol.upper()})

    async def klines(
        self,
        symbol: str,
        interval: str = "5m",
        limit: int = 36,
    ) -> list[list]:
        return await self._get_json(
            "/fapi/v1/klines",
            {"symbol": symbol, "interval": interval, "limit": str(limit)},
        )


class BinanceSquareFeedClient:
    """Public Binance Square feed reader used as the social sentiment source."""

    _feed_endpoint = "/bapi/composite/v4/friendly/pgc/feed/news/list"
    _positive_words = {
        "airdrop",
        "breakout",
        "bullish",
        "launch",
        "listing",
        "meme",
        "pump",
        "rally",
        "trend",
        "whale",
        "上涨",
        "突破",
        "拉升",
        "上线",
        "利好",
        "热度",
    }
    _risk_words = {
        "crash",
        "dump",
        "exploit",
        "hack",
        "lawsuit",
        "risk",
        "rug",
        "scam",
        "sell-off",
        "unlock",
        "下跌",
        "暴跌",
        "砸盘",
        "解锁",
        "风险",
    }
    _keyword_stop_words = {
        "about",
        "after",
        "amid",
        "and",
        "binance",
        "crypto",
        "from",
        "into",
        "news",
        "the",
        "this",
        "with",
    }

    def __init__(self, base_url: str = "https://www.binance.com") -> None:
        self._base_url = base_url.rstrip("/")
        self._http = JsonHttpClient()
        self._cache: list[dict[str, Any]] = []
        self._cache_at = 0.0
        self._cache_ttl = self._env_int("YAOBI_SQUARE_CACHE_TTL", 120, 30, 900)
        self._page_size = self._env_int("YAOBI_SQUARE_FEED_PAGE_SIZE", 20, 5, 50)
        self._pages = self._env_int("YAOBI_SQUARE_FEED_PAGES", 3, 1, 8)
        self._languages = self._env_list("YAOBI_SQUARE_LANGS", "en,zh-CN")
        self._enabled = os.environ.get("YAOBI_BINANCE_SQUARE_ENABLED", "true").lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        self._cache_lock = asyncio.Lock()

    async def get_sentiment(
        self,
        symbols: List[str],
    ) -> Dict[str, MarketSentiment]:
        if not self._enabled:
            return {}

        target_symbols = [
            symbol.upper()
            for symbol in symbols
            if is_yaobi_symbol(symbol.upper())
        ]
        if not target_symbols:
            return {}

        items = await self._feed_items()
        return self._score_symbols(target_symbols, items)

    async def close(self) -> None:
        await self._http.close()

    async def _feed_items(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        if self._cache and now - self._cache_at <= self._cache_ttl:
            return self._cache

        async with self._cache_lock:
            now = time.monotonic()
            if self._cache and now - self._cache_at <= self._cache_ttl:
                return self._cache

            rows: list[dict[str, Any]] = []
            for language in self._languages:
                for page_index in range(1, self._pages + 1):
                    rows.extend(await self._fetch_feed_page(page_index, language))

            self._cache = self._dedupe_items(rows)
            self._cache_at = time.monotonic()
            return self._cache

    async def _fetch_feed_page(
        self,
        page_index: int,
        language: str,
    ) -> list[dict[str, Any]]:
        data = await self._http.fetch_json(
            f"{self._base_url}{self._feed_endpoint}",
            params={
                "pageIndex": str(page_index),
                "pageSize": str(self._page_size),
                "strategy": "6",
                "tagId": "0",
                "featured": "false",
            },
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0",
                "clienttype": "web",
                "lang": language,
            },
            timeout_seconds=18,
        )
        if str(data.get("code")) != "000000":
            raise RuntimeError(f"Binance Square feed error: {data.get('message')}")

        payload = data.get("data") or {}
        rows = payload.get("vos") or payload.get("list") or payload.get("items") or []
        return [row for row in rows if isinstance(row, dict)]

    def _score_symbols(
        self,
        symbols: List[str],
        items: list[dict[str, Any]],
    ) -> Dict[str, MarketSentiment]:
        matched: dict[str, list[dict[str, Any]]] = {symbol: [] for symbol in symbols}
        for item in items:
            text = self._post_text(item)
            linked_pairs = self._post_linked_pairs(item)
            for symbol in symbols:
                if symbol in linked_pairs or self._mentions_symbol(text, symbol):
                    matched[symbol].append(item)

        result: Dict[str, MarketSentiment] = {}
        for symbol, posts in matched.items():
            if not posts:
                continue
            result[symbol] = self._build_sentiment(symbol, posts)
        return result

    def _build_sentiment(
        self,
        symbol: str,
        posts: list[dict[str, Any]],
    ) -> MarketSentiment:
        now = time.time()
        authors = {
            str(post.get("squareAuthorId") or post.get("authorName") or "")
            for post in posts
        }
        authors.discard("")

        total_views = 0.0
        total_engagement = 0.0
        recency_scores: list[float] = []
        positive_hits = 0
        risk_hits = 0
        keywords: set[str] = {symbol.replace("USDT", "").lower(), "binance-square"}

        for post in posts:
            views = self._safe_float(post.get("viewCount"))
            likes = self._safe_float(post.get("likeCount"))
            comments = self._safe_float(post.get("commentCount")) + self._safe_float(
                post.get("replyCount")
            )
            shares = self._safe_float(post.get("shareCount"))
            quotes = self._safe_float(post.get("quoteCount"))
            total_views += views
            total_engagement += views * 0.08 + likes + comments * 2.5 + shares * 3 + quotes * 2

            published_at = self._post_timestamp(post)
            age_hours = max(0.0, (now - published_at) / 3600.0) if published_at else 24.0
            recency_scores.append(max(0.0, 100.0 - age_hours * 10.0))

            post_text = self._post_text(post)
            lowered = post_text.lower()
            positive_hits += sum(1 for word in self._positive_words if word in lowered)
            risk_hits += sum(1 for word in self._risk_words if word in lowered)
            keywords.update(self._extract_keywords(post_text))

        post_score = min(100.0, len(posts) * 22.0)
        author_score = min(100.0, len(authors) * 18.0)
        engagement_score = min(100.0, math.log10(total_engagement + 10.0) * 31.0)
        recency_score = sum(recency_scores) / max(len(recency_scores), 1)

        heat = (
            post_score * 0.25
            + engagement_score * 0.35
            + recency_score * 0.25
            + author_score * 0.15
        )
        resonance = heat + min(12.0, positive_hits * 3.0) - min(18.0, risk_hits * 4.0)

        return MarketSentiment(
            symbol=symbol,
            heat_score=round(self._clamp(heat), 2),
            resonance_score=round(self._clamp(resonance), 2),
            source_breakdown={
                "binance_square_posts": float(len(posts)),
                "binance_square_authors": float(len(authors)),
                "binance_square_views": round(total_views, 2),
                "binance_square_engagement": round(total_engagement, 2),
                "binance_square_recency": round(recency_score, 2),
                "binance_square_risk_hits": float(risk_hits),
            },
            keywords=sorted(keywords)[:10],
        )

    def _post_text(self, item: dict[str, Any]) -> str:
        parts: list[str] = []
        for field in ("title", "subTitle", "content", "summary", "aiSummary"):
            value = item.get(field)
            if value:
                parts.append(str(value))

        translated = item.get("translatedData")
        if isinstance(translated, dict):
            for value in translated.values():
                if isinstance(value, str):
                    parts.append(value)

        hashtag_rows = item.get("hashtagList") or item.get("hashtagIdentifyList") or []
        if isinstance(hashtag_rows, list):
            for row in hashtag_rows:
                if isinstance(row, dict):
                    tag = row.get("hashtagName") or row.get("tagName") or row.get("name")
                    if tag:
                        parts.append(str(tag))

        return " ".join(parts)

    def _post_linked_pairs(self, item: dict[str, Any]) -> set[str]:
        pairs: set[str] = set()
        for field in (
            "tradingPairs",
            "coinPairList",
            "tradingPairsV2",
            "userInputTradingPairs",
        ):
            self._collect_pair_values(item.get(field), pairs)
        return pairs

    def _collect_pair_values(self, value: Any, pairs: set[str]) -> None:
        if isinstance(value, dict):
            for nested in value.values():
                self._collect_pair_values(nested, pairs)
        elif isinstance(value, list):
            for nested in value:
                self._collect_pair_values(nested, pairs)
        elif isinstance(value, str):
            normalized = re.sub(r"[^A-Z0-9]", "", value.upper())
            if normalized.endswith("USDT"):
                pairs.add(normalized)

    def _mentions_symbol(self, text: str, symbol: str) -> bool:
        normalized_text = text.upper()
        base = symbol.replace("USDT", "")
        aliases = [base]
        if base.startswith("1000") and len(base) > 4:
            aliases.append(base[4:])

        for alias in aliases:
            pattern = rf"(?<![A-Z0-9])[$#]?{re.escape(alias)}(?:USDT)?(?![A-Z0-9])"
            if re.search(pattern, normalized_text):
                return True
        return False

    def _extract_keywords(self, text: str) -> set[str]:
        keywords: set[str] = set()
        for raw_word in re.findall(r"[$#]?[A-Za-z][A-Za-z0-9]{1,24}", text):
            word = raw_word.strip("$#").lower()
            if word and word not in self._keyword_stop_words:
                keywords.add(word)
            if len(keywords) >= 12:
                break
        return keywords

    def _post_timestamp(self, item: dict[str, Any]) -> float:
        value = (
            item.get("date")
            or item.get("releaseDate")
            or item.get("publishTime")
            or item.get("createTime")
        )
        timestamp = self._safe_float(value)
        if timestamp > 10_000_000_000:
            timestamp /= 1000.0
        return timestamp

    def _dedupe_items(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        result: list[dict[str, Any]] = []
        for row in rows:
            key = str(row.get("id") or row.get("code") or row.get("webLink") or "")
            if not key:
                key = self._post_text(row)[:160]
            if key in seen:
                continue
            seen.add(key)
            result.append(row)
        return result

    @staticmethod
    def _safe_float(value: Any) -> float:
        try:
            return float(value or 0.0)
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _clamp(value: float) -> float:
        return max(0.0, min(100.0, value))

    @staticmethod
    def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
        try:
            value = int(os.environ.get(name, str(default)))
        except ValueError:
            value = default
        return max(minimum, min(maximum, value))

    @staticmethod
    def _env_list(name: str, default: str) -> list[str]:
        raw = os.environ.get(name, default)
        values = [item.strip() for item in raw.split(",") if item.strip()]
        return values or [item.strip() for item in default.split(",") if item.strip()]


class BinanceHoldingWsClient:
    """Binance futures holding metrics from WS streams.

    Streams:
    - markPrice@1s for funding rate
    - openInterest@1s for OI变化
    - aggTrade for主动买卖成交额净流
    """

    def __init__(self, ws_base_url: str = "wss://fstream.binance.com/stream") -> None:
        self._ws_base_url = ws_base_url.rstrip("/")
        self._capture_seconds = self._env_float(
            "YAOBI_HOLDING_WS_CAPTURE_SECONDS",
            2.2,
            minimum=0.8,
            maximum=6.0,
        )
        self._window_seconds = self._env_float(
            "YAOBI_HOLDING_WS_WINDOW_SECONDS",
            180.0,
            minimum=30.0,
            maximum=1200.0,
        )
        self._funding_rate: Dict[str, float] = {}
        self._open_interest_history: Dict[str, collections.deque[tuple[float, float]]] = {}
        self._trade_notional_history: Dict[str, collections.deque[tuple[float, float]]] = {}

    async def collect(
        self,
        symbols: List[str],
    ) -> Dict[str, HoldingAnalysis]:
        target_symbols = [
            symbol.upper()
            for symbol in symbols
            if symbol.upper().endswith("USDT") and is_yaobi_symbol(symbol.upper())
        ]
        if not target_symbols:
            return {}

        await self._capture_once(target_symbols)
        return self._build_holding_snapshot(target_symbols)

    async def close(self) -> None:
        return None

    async def _capture_once(self, symbols: List[str]) -> None:
        stream_names: List[str] = []
        for symbol in symbols:
            normalized = symbol.lower()
            stream_names.extend(
                [
                    f"{normalized}@markPrice@1s",
                    f"{normalized}@openInterest@1s",
                    f"{normalized}@aggTrade",
                ]
            )
        ws_url = f"{self._ws_base_url}?streams={'/'.join(stream_names)}"
        wanted = set(symbols)
        deadline = time.monotonic() + self._capture_seconds

        try:
            timeout = aiohttp.ClientTimeout(
                total=max(8.0, self._capture_seconds + 5.0),
                sock_connect=6.0,
                sock_read=2.0,
            )
            async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
                async with session.ws_connect(
                    ws_url,
                    heartbeat=20,
                    autoping=True,
                    compress=0,
                ) as websocket:
                    while time.monotonic() < deadline:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        try:
                            message = await websocket.receive(timeout=min(1.0, max(0.2, remaining)))
                        except asyncio.TimeoutError:
                            continue

                        if message.type == aiohttp.WSMsgType.TEXT:
                            self._apply_ws_message(message.data, wanted)
                            continue
                        if message.type in {
                            aiohttp.WSMsgType.CLOSE,
                            aiohttp.WSMsgType.CLOSED,
                            aiohttp.WSMsgType.ERROR,
                        }:
                            break
        except Exception as exc:
            logger.warning("Holding WS unavailable, fallback to direct HTTP: %s", exc)

    def _apply_ws_message(self, raw: str, wanted: set[str]) -> None:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return
        data = payload.get("data", payload)
        if not isinstance(data, dict):
            return

        symbol = str(data.get("s", "")).upper()
        if symbol not in wanted:
            return

        event_type = str(data.get("e", ""))
        now = time.time()

        if event_type in {"markPriceUpdate", "markPrice"}:
            self._funding_rate[symbol] = self._safe_float(data.get("r"))
            return

        if event_type == "openInterest":
            oi_value = self._safe_float(data.get("o"))
            if oi_value > 0:
                history = self._open_interest_history.setdefault(
                    symbol,
                    collections.deque(maxlen=800),
                )
                history.append((now, oi_value))
                self._trim_history(history, now)
            return

        if event_type == "aggTrade":
            price = self._safe_float(data.get("p"))
            quantity = self._safe_float(data.get("q"))
            if price <= 0 or quantity <= 0:
                return
            signed_notional = price * quantity * (-1.0 if bool(data.get("m")) else 1.0)
            history = self._trade_notional_history.setdefault(
                symbol,
                collections.deque(maxlen=2500),
            )
            history.append((now, signed_notional))
            self._trim_history(history, now)

    def _build_holding_snapshot(self, symbols: List[str]) -> Dict[str, HoldingAnalysis]:
        result: Dict[str, HoldingAnalysis] = {}
        now = time.time()

        for symbol in symbols:
            oi_change_pct = self._oi_change_pct(symbol, now)
            net_inflow, long_short_ratio = self._flow_metrics(symbol, now)
            funding_rate = float(self._funding_rate.get(symbol, 0.0))

            if oi_change_pct == 0.0 and net_inflow == 0.0 and funding_rate == 0.0:
                continue

            result[symbol] = HoldingAnalysis(
                symbol=symbol,
                oi_change_pct=round(oi_change_pct, 2),
                large_order_net_inflow=round(net_inflow, 2),
                long_short_ratio=round(long_short_ratio, 3),
                funding_rate=round(funding_rate, 6),
            )

        return result

    def _oi_change_pct(self, symbol: str, now: float) -> float:
        history = self._open_interest_history.get(symbol)
        if not history:
            return 0.0
        self._trim_history(history, now)
        if len(history) < 2:
            return 0.0
        first = history[0][1]
        last = history[-1][1]
        if first <= 0:
            return 0.0
        return ((last - first) / first) * 100.0

    def _flow_metrics(self, symbol: str, now: float) -> tuple[float, float]:
        history = self._trade_notional_history.get(symbol)
        if not history:
            return 0.0, 1.0
        self._trim_history(history, now)
        if not history:
            return 0.0, 1.0
        net_inflow = sum(value for _, value in history)
        buy_notional = sum(value for _, value in history if value > 0)
        sell_notional = abs(sum(value for _, value in history if value < 0))
        ratio = (buy_notional + 1.0) / (sell_notional + 1.0)
        ratio = max(0.5, min(2.5, ratio))
        return net_inflow, ratio

    def _trim_history(
        self,
        history: collections.deque[tuple[float, float]],
        now: float,
    ) -> None:
        threshold = now - self._window_seconds
        while history and history[0][0] < threshold:
            history.popleft()

    @staticmethod
    def _safe_float(value: Any) -> float:
        try:
            return float(value or 0.0)
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _env_float(name: str, default: float, minimum: float, maximum: float) -> float:
        raw = os.environ.get(name, str(default)).strip()
        try:
            value = float(raw)
        except ValueError:
            value = default
        return max(minimum, min(maximum, value))


class SkillCliClient:
    """Wrapper for okx/binance CLI commands."""

    def __init__(self) -> None:
        self.okx_profile = os.environ.get("YAOBI_OKX_PROFILE", "live")
        self.binance_profile = os.environ.get("YAOBI_BINANCE_PROFILE", "").strip()

    async def run_okx(self, args: Sequence[str], timeout_sec: int = 20):
        command = ["okx", "--profile", self.okx_profile, *args]
        return await self._run_json_command(command, timeout_sec=timeout_sec)

    async def run_binance(self, args: Sequence[str], timeout_sec: int = 20):
        command = ["binance-cli", *args]
        if self.binance_profile:
            command.extend(["--profile", self.binance_profile])
        return await self._run_json_command(command, timeout_sec=timeout_sec)

    async def _run_json_command(self, command: Sequence[str], timeout_sec: int):
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(),
                timeout=timeout_sec,
            )
        except asyncio.TimeoutError as exc:
            process.kill()
            raise TimeoutError(f"Command timeout: {' '.join(command)}") from exc

        out = (stdout or b"").decode("utf-8", errors="replace").strip()
        err = (stderr or b"").decode("utf-8", errors="replace").strip()

        if process.returncode != 0:
            raise RuntimeError(f"Command failed: {' '.join(command)}; {err or out}")
        if out.startswith("Error:") or "requires API credentials" in out:
            raise RuntimeError(out)

        try:
            return json.loads(out)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Invalid JSON from command: {' '.join(command)}; {out[:200]}") from exc


class RealSemanticSkillsProvider(SemanticSkillsProvider):
    """Primary provider using OKX/Binance skills CLI with fallback."""

    def __init__(self) -> None:
        self._cli = SkillCliClient()
        self._fallback = BinancePublicClient()
        self._square = BinanceSquareFeedClient()
        self._ticker_cache: Optional[list[dict]] = None
        self._ticker_cache_at = 0.0
        self._ticker_cache_ttl = self._env_float("YAOBI_TICKER_CACHE_TTL", 20.0)
        self._ticker_direct_symbol_limit = self._env_int(
            "YAOBI_TICKER_DIRECT_SYMBOL_LIMIT",
            30,
            minimum=4,
            maximum=120,
        )
        self._ticker_symbol_cache: Dict[str, tuple[float, dict]] = {}
        self._holding_semaphore = asyncio.Semaphore(
            self._env_int("YAOBI_HOLDING_CONCURRENCY", 2, minimum=1, maximum=8)
        )
        self._holding_cache_ttl = self._env_float("YAOBI_HOLDING_CACHE_TTL", 20.0)
        self._holding_cache: Dict[str, tuple[float, HoldingAnalysis]] = {}
        self._holding_cache_lock = asyncio.Lock()
        self._mark_price_cache_ttl = self._env_float("YAOBI_MARK_PRICE_CACHE_TTL", 15.0)
        self._mark_price_cache_at = 0.0
        self._mark_price_cache: Dict[str, Dict[str, float]] = {}
        self._allow_all_market_ticker = self._env_bool(
            "YAOBI_ALLOW_ALL_MARKET_REST_FALLBACK",
            False,
        )
        self._holding_period = os.environ.get("YAOBI_HOLDING_PERIOD", "5m").strip() or "5m"
        active_symbols = self._env_list("YAOBI_ACTIVE_SYMBOLS", "")
        self._active_symbols = [
            symbol.upper()
            for symbol in active_symbols
            if symbol.upper().endswith("USDT") and is_yaobi_symbol(symbol.upper())
        ]
        self._okx_sentiment_radar_supported: Optional[bool] = None

    async def get_market_sentiment(
        self,
        symbols: List[str] | None = None,
    ) -> Dict[str, MarketSentiment]:
        target_symbols = [
            symbol.upper()
            for symbol in (symbols or await self._top_binance_symbols(limit=12))
            if is_yaobi_symbol(symbol.upper())
        ]
        result: Dict[str, MarketSentiment] = {}

        okx_l0_sentiment = await self._try_okx_sentiment_radar(target_symbols)
        square_sentiment = await self._try_binance_square_sentiment(target_symbols)

        for symbol in target_symbols:
            okx_item = okx_l0_sentiment.get(symbol)
            square_item = square_sentiment.get(symbol)
            if okx_item is not None and square_item is not None:
                result[symbol] = self._fuse_l0_l1_sentiment(okx_item, square_item)
            elif okx_item is not None:
                result[symbol] = self._mark_single_source_sentiment(okx_item, "okx_l0")
            elif square_item is not None:
                result[symbol] = self._mark_single_source_sentiment(square_item, "binance_square_l1")

        missing_symbols = [symbol for symbol in target_symbols if symbol not in result]
        if missing_symbols:
            fallback_sentiment = await self._fallback_market_sentiment(missing_symbols)
            result.update(fallback_sentiment)

        return result

    async def get_holding_analysis(
        self,
        symbols: List[str] | None = None,
    ) -> Dict[str, HoldingAnalysis]:
        target_symbols = [
            symbol.upper()
            for symbol in (
                symbols
                or self._active_symbols[:8]
                or await self._top_binance_symbols(limit=8)
            )
            if is_yaobi_symbol(symbol.upper())
        ]
        if not target_symbols:
            return {}

        aggregated: Dict[str, HoldingAnalysis] = {}
        missing: List[str] = []

        for symbol in target_symbols:
            cached = await self._get_cached_holding(symbol)
            if cached is not None:
                aggregated[symbol] = cached
            else:
                missing.append(symbol)

        if missing:
            fallback_items = await asyncio.gather(
                *[self._safe_holding_for_symbol(symbol) for symbol in missing],
            )
            for item in fallback_items:
                if item is not None:
                    aggregated[item.symbol] = item

        return {
            symbol: aggregated[symbol]
            for symbol in target_symbols
            if symbol in aggregated
        }

    async def get_alpha_signals(self, symbols: List[str] | None = None) -> List[AlphaSignal]:
        try:
            rows = await self._cli.run_okx(
                [
                    "market",
                    "oi-change",
                    "--instType",
                    "SWAP",
                    "--bar",
                    "1H",
                    "--sortBy",
                    "oiDeltaPct",
                    "--sortOrder",
                    "desc",
                    "--limit",
                    "30",
                    "--json",
                ]
            )
            wanted = {symbol.upper() for symbol in (symbols or [])}
            signals: List[AlphaSignal] = []
            for row in rows:
                inst_id = str(row.get("instId", ""))
                symbol = self._okx_swap_to_binance_symbol(inst_id)
                if not symbol or not is_yaobi_symbol(symbol):
                    continue
                if wanted and symbol not in wanted:
                    continue
                oi_delta_pct = abs(float(row.get("oiDeltaPct", 0.0)))
                px_chg = float(row.get("pxChgPct", 0.0))
                zscore = min(8.0, 2.0 + oi_delta_pct / 18.0 + abs(px_chg) / 25.0)
                signals.append(
                    AlphaSignal(
                        symbol=symbol,
                        volume_zscore=round(zscore, 2),
                        price_change_24h=round(px_chg, 2),
                        reason="OKX OI-change ranking + price change composite anomaly",
                    )
                )
            signals.sort(key=lambda item: item.volume_zscore, reverse=True)
            if signals:
                return signals[:12]
        except Exception as exc:
            logger.warning("OKX alpha signal fallback triggered: %s", exc)

        return await self._fallback_alpha_signals(symbols)

    async def _try_okx_sentiment_radar(
        self,
        symbols: List[str],
    ) -> Dict[str, MarketSentiment]:
        coin_csv = ",".join(sorted({symbol.replace("USDT", "") for symbol in symbols}))
        if not coin_csv:
            return {}

        if self._okx_sentiment_radar_supported is not False:
            try:
                data = await self._cli.run_okx(
                    [
                        "news",
                        "sentiment-radar",
                        "--coins",
                        coin_csv,
                        "--json",
                    ],
                    timeout_sec=25,
                )
                result = self._parse_okx_sentiment_rows(
                    data,
                    requested_symbols=set(symbols),
                    source_label="okx-sentiment-radar",
                )
                if result:
                    self._okx_sentiment_radar_supported = True
                    logger.info(
                        "OKX L0 sentiment-radar matched %s/%s symbols",
                        len(result),
                        len(symbols),
                    )
                    return result
            except Exception as exc:
                if "Unknown news command: sentiment-radar" in str(exc):
                    self._okx_sentiment_radar_supported = False
                logger.info(
                    "OKX sentiment-radar unavailable, using coin-sentiment compatibility path: %s",
                    exc,
                )

        return await self._try_okx_news_sentiment(symbols)

    async def _try_okx_news_sentiment(
        self,
        symbols: List[str] | None,
    ) -> Dict[str, MarketSentiment]:
        target = symbols or await self._top_binance_symbols(limit=8)
        coin_csv = ",".join(sorted({symbol.replace("USDT", "") for symbol in target}))
        if not coin_csv:
            return {}
        try:
            data = await self._cli.run_okx(
                [
                    "news",
                    "coin-sentiment",
                    "--coins",
                    coin_csv,
                    "--json",
                ],
                timeout_sec=25,
            )
            result = self._parse_okx_sentiment_rows(
                data,
                requested_symbols={symbol.upper() for symbol in target},
                source_label="okx-coin-sentiment",
            )
            if result:
                logger.info(
                    "OKX L0 coin-sentiment matched %s/%s symbols",
                    len(result),
                    len(target),
                )
        except Exception as exc:
            logger.warning("OKX sentiment unavailable, using fallback: %s", exc)
            return {}
        return result

    def _parse_okx_sentiment_rows(
        self,
        data: Any,
        requested_symbols: set[str],
        source_label: str,
    ) -> Dict[str, MarketSentiment]:
        result: Dict[str, MarketSentiment] = {}
        for row in self._iter_okx_sentiment_rows(data):
            coin = self._extract_okx_coin(row)
            if not coin:
                continue

            symbol = coin if coin.endswith("USDT") else f"{coin}USDT"
            symbol = symbol.replace("-", "").upper()
            if symbol not in requested_symbols or not is_yaobi_symbol(symbol):
                continue

            sentiment = row.get("sentiment") if isinstance(row.get("sentiment"), dict) else {}
            bullish = self._ratio_to_unit(
                self._first_present(row, sentiment, ("bullishRatio", "bullish", "bullishPct"))
            )
            bearish = self._ratio_to_unit(
                self._first_present(row, sentiment, ("bearishRatio", "bearish", "bearishPct"))
            )
            neutral = self._ratio_to_unit(
                self._first_present(row, sentiment, ("neutralRatio", "neutral", "neutralPct"))
            )
            mentions = self._safe_float(
                self._first_present(
                    row,
                    sentiment,
                    ("mentionCount", "mentionCnt", "mentions", "hotMentionCnt"),
                )
            )
            if mentions <= 0:
                mentions = (
                    self._safe_float(self._first_present(row, sentiment, ("bullishCnt",)))
                    + self._safe_float(self._first_present(row, sentiment, ("bearishCnt",)))
                    + self._safe_float(self._first_present(row, sentiment, ("neutralCnt",)))
                )

            x_mentions = self._safe_float(
                self._first_present(row, sentiment, ("xMentionCnt", "xMentionCount"))
            )
            news_mentions = self._safe_float(
                self._first_present(row, sentiment, ("newsMentionCnt", "newsMentionCount"))
            )
            kol_mentions = self._safe_float(
                self._first_present(
                    row,
                    sentiment,
                    (
                        "kolMentionCnt",
                        "kolMentionCount",
                        "influencerMentionCnt",
                        "influencerMentionCount",
                        "smartMoneyMentionCnt",
                    ),
                )
            )
            kol_proxy = kol_mentions if kol_mentions > 0 else x_mentions
            heat = self._okx_heat_score(row, mentions, kol_proxy, news_mentions)
            resonance = self._okx_resonance_score(row, heat, bullish, bearish)
            label = str(self._first_present(row, sentiment, ("label", "sentimentLabel")) or "")
            keywords = ["okx-radar", "kol-signal", coin.lower()]
            if label:
                keywords.append(label.lower())

            result[symbol] = MarketSentiment(
                symbol=symbol,
                heat_score=round(heat, 2),
                resonance_score=round(resonance, 2),
                source_breakdown={
                    "okx_l0_available": 1.0,
                    "okx_l0_heat": round(heat, 2),
                    "okx_l0_resonance": round(resonance, 2),
                    "okx_l0_mentions": round(mentions, 2),
                    "okx_l0_x_mentions": round(x_mentions, 2),
                    "okx_l0_news_mentions": round(news_mentions, 2),
                    "okx_l0_kol_mentions": round(kol_mentions, 2),
                    "okx_l0_kol_proxy": round(kol_proxy, 2),
                    "okx_l0_bullish_ratio": round(bullish, 4),
                    "okx_l0_bearish_ratio": round(bearish, 4),
                    "okx_l0_neutral_ratio": round(neutral, 4),
                    "okx_l0_kol_signal": round(min(100.0, math.log10(kol_proxy + 10.0) * 28.0), 2),
                    f"{source_label}_available": 1.0,
                },
                keywords=keywords,
            )
        return result

    def _iter_okx_sentiment_rows(self, data: Any):
        if isinstance(data, list):
            for item in data:
                yield from self._iter_okx_sentiment_rows(item)
            return

        if not isinstance(data, dict):
            return

        if self._extract_okx_coin(data):
            yield data

        for key in (
            "details",
            "coins",
            "items",
            "list",
            "rows",
            "data",
            "result",
            "rank",
            "rankings",
        ):
            nested = data.get(key)
            if isinstance(nested, (dict, list)):
                yield from self._iter_okx_sentiment_rows(nested)

    def _extract_okx_coin(self, row: dict[str, Any]) -> str:
        raw = (
            row.get("coin")
            or row.get("ccy")
            or row.get("symbol")
            or row.get("baseCcy")
            or row.get("currency")
            or row.get("token")
        )
        coin = str(raw or "").upper().strip()
        if not coin:
            return ""
        coin = coin.replace("-USDT", "USDT")
        if coin.endswith("USDT"):
            return coin
        return re.sub(r"[^A-Z0-9]", "", coin)

    def _okx_heat_score(
        self,
        row: dict[str, Any],
        mentions: float,
        kol_proxy: float,
        news_mentions: float,
    ) -> float:
        direct_score = self._safe_float(
            row.get("heatScore")
            or row.get("hotScore")
            or row.get("score")
            or row.get("rankScore")
        )
        if direct_score > 0:
            return self._clamp_score(direct_score if direct_score <= 100 else direct_score / 10)

        mention_score = math.log10(mentions + 10.0) * 26.0
        kol_score = math.log10(kol_proxy + 10.0) * 11.0
        news_score = math.log10(news_mentions + 10.0) * 6.0
        return self._clamp_score(18.0 + mention_score + kol_score + news_score)

    def _okx_resonance_score(
        self,
        row: dict[str, Any],
        heat: float,
        bullish: float,
        bearish: float,
    ) -> float:
        direct_score = self._safe_float(
            row.get("resonanceScore")
            or row.get("sentimentScore")
            or row.get("emotionScore")
        )
        if direct_score > 0:
            return self._clamp_score(direct_score if direct_score <= 100 else direct_score / 10)

        return self._clamp_score(heat + (bullish - bearish) * 42.0)

    def _fuse_l0_l1_sentiment(
        self,
        okx_item: MarketSentiment,
        square_item: MarketSentiment,
    ) -> MarketSentiment:
        okx_weight = 0.6
        square_weight = 0.4
        heat = okx_item.heat_score * okx_weight + square_item.heat_score * square_weight
        resonance = (
            okx_item.resonance_score * okx_weight
            + square_item.resonance_score * square_weight
        )
        breakdown = {
            **okx_item.source_breakdown,
            **square_item.source_breakdown,
            "fusion_okx_l0_weight": okx_weight,
            "fusion_binance_square_l1_weight": square_weight,
            "fusion_l0_l1_sources": 2.0,
            "fusion_kol_component": round(okx_item.resonance_score, 2),
            "fusion_community_component": round(square_item.resonance_score, 2),
            "fusion_kol_community_gap": round(
                okx_item.resonance_score - square_item.resonance_score,
                2,
            ),
        }
        keywords = self._merge_keywords(okx_item.keywords, square_item.keywords)
        return MarketSentiment(
            symbol=okx_item.symbol,
            heat_score=round(self._clamp_score(heat), 2),
            resonance_score=round(self._clamp_score(resonance), 2),
            source_breakdown=breakdown,
            keywords=keywords,
        )

    def _mark_single_source_sentiment(
        self,
        item: MarketSentiment,
        source_name: str,
    ) -> MarketSentiment:
        breakdown = dict(item.source_breakdown)
        if source_name == "okx_l0":
            breakdown["fusion_okx_l0_weight"] = 1.0
            breakdown["fusion_binance_square_l1_weight"] = 0.0
            breakdown["fusion_l0_l1_sources"] = 1.0
            breakdown["fusion_kol_component"] = round(item.resonance_score, 2)
            breakdown["fusion_community_component"] = 0.0
        else:
            breakdown["fusion_okx_l0_weight"] = 0.0
            breakdown["fusion_binance_square_l1_weight"] = 1.0
            breakdown["fusion_l0_l1_sources"] = 1.0
            breakdown["fusion_kol_component"] = 0.0
            breakdown["fusion_community_component"] = round(item.resonance_score, 2)
        return MarketSentiment(
            symbol=item.symbol,
            heat_score=item.heat_score,
            resonance_score=item.resonance_score,
            source_breakdown=breakdown,
            keywords=item.keywords,
        )

    async def _try_binance_square_sentiment(
        self,
        symbols: List[str],
    ) -> Dict[str, MarketSentiment]:
        if not symbols:
            return {}
        try:
            result = await self._square.get_sentiment(symbols)
            if result:
                logger.info(
                    "Binance Square sentiment matched %s/%s symbols",
                    len(result),
                    len(symbols),
                )
            return result
        except Exception as exc:
            logger.warning("Binance Square sentiment unavailable, using fallback: %s", exc)
            return {}

    async def _holding_for_symbol(self, symbol: str) -> HoldingAnalysis:
        period = self._holding_period
        oi_hist, ls_hist, taker_hist, mark = await asyncio.gather(
            self._fallback._get_json(
                "/futures/data/openInterestHist",
                {"symbol": symbol, "period": period, "limit": "2"},
            ),
            self._fallback._get_json(
                "/futures/data/globalLongShortAccountRatio",
                {"symbol": symbol, "period": period, "limit": "2"},
            ),
            self._fallback._get_json(
                "/futures/data/takerlongshortRatio",
                {"symbol": symbol, "period": period, "limit": "2"},
            ),
            self._mark_price_for_symbol(symbol),
        )

        oi_change_pct = self._calc_binance_oi_change_pct(oi_hist)
        long_short_ratio = self._extract_latest(ls_hist, "longShortRatio", default=1.0)
        buy_vol = self._extract_latest(taker_hist, "buyVol", default=0.0)
        sell_vol = self._extract_latest(taker_hist, "sellVol", default=0.0)
        net_inflow = buy_vol - sell_vol
        funding_rate = float(mark.get("lastFundingRate", 0.0))

        return HoldingAnalysis(
            symbol=symbol,
            oi_change_pct=round(oi_change_pct, 2),
            large_order_net_inflow=round(net_inflow, 2),
            long_short_ratio=round(long_short_ratio, 3),
            funding_rate=round(funding_rate, 6),
        )

    async def _safe_holding_for_symbol(
        self,
        symbol: str,
    ) -> Optional[HoldingAnalysis]:
        cached = await self._get_cached_holding(symbol)
        if cached is not None:
            return cached

        async with self._holding_semaphore:
            cached = await self._get_cached_holding(symbol)
            if cached is not None:
                return cached
            try:
                analysis = await self._holding_for_symbol(symbol)
                await self._set_cached_holding(symbol, analysis)
                return analysis
            except Exception as exc:
                logger.warning("Holding analysis failed for %s: %s", symbol, exc)
                return None

    async def _fallback_market_sentiment(
        self,
        symbols: List[str] | None,
    ) -> Dict[str, MarketSentiment]:
        tickers = await self._ticker_24h_cached(symbols=symbols)
        shortlist = self._filter_symbols(tickers, symbols, limit=12)
        result: Dict[str, MarketSentiment] = {}
        for item in shortlist:
            symbol = item["symbol"]
            base = symbol.replace("USDT", "")
            price_change = float(item.get("priceChangePercent", 0.0))
            quote_volume = float(item.get("quoteVolume", 0.0))
            volume_score = min(100.0, math.log10(quote_volume + 10.0) * 14.0)
            momentum_score = min(100.0, abs(price_change) * 3.2)
            heat = min(100.0, 0.65 * volume_score + 0.35 * momentum_score)
            resonance = min(100.0, heat * (0.82 + min(abs(price_change), 18.0) / 100.0))
            result[symbol] = MarketSentiment(
                symbol=symbol,
                heat_score=round(heat, 2),
                resonance_score=round(resonance, 2),
                source_breakdown={
                    "volume_proxy": round(volume_score, 2),
                    "price_change_proxy": round(price_change, 2),
                },
                keywords=[base.lower(), "fallback", "momentum"],
            )
        return result

    async def _fallback_alpha_signals(self, symbols: List[str] | None) -> List[AlphaSignal]:
        tickers = await self._ticker_24h_cached(symbols=symbols)
        shortlist = self._filter_symbols(tickers, symbols, limit=8)
        signals: List[AlphaSignal] = []
        for item in shortlist:
            klines = await self._fallback.klines(item["symbol"], interval="5m", limit=36)
            volumes = [float(row[5]) for row in klines]
            if len(volumes) < 10:
                continue
            mean = sum(volumes[:-1]) / max(len(volumes) - 1, 1)
            variance = sum((value - mean) ** 2 for value in volumes[:-1]) / max(
                len(volumes) - 1,
                1,
            )
            stdev = math.sqrt(variance) or 1.0
            zscore = (volumes[-1] - mean) / stdev
            if zscore >= 2.5:
                signals.append(
                    AlphaSignal(
                        symbol=item["symbol"],
                        volume_zscore=round(zscore, 2),
                        price_change_24h=round(float(item.get("priceChangePercent", 0.0)), 2),
                        reason="Fallback 5m candle volume anomaly",
                    )
                )
        signals.sort(key=lambda item: item.volume_zscore, reverse=True)
        return signals

    async def _top_binance_symbols(self, limit: int) -> List[str]:
        tickers = await self._ticker_24h_cached(symbols=self._active_symbols or None)
        filtered = self._filter_symbols(tickers, None, limit=limit)
        return [item["symbol"] for item in filtered]

    async def _ticker_24h_cached(
        self,
        symbols: List[str] | None = None,
    ) -> list[dict]:
        target_symbols = [
            symbol.upper()
            for symbol in (
                symbols
                or self._active_symbols
            )
            if symbol.upper().endswith("USDT") and is_yaobi_symbol(symbol.upper())
        ]
        if target_symbols and len(target_symbols) <= self._ticker_direct_symbol_limit:
            direct_rows = await self._ticker_24h_for_symbols(target_symbols)
            if direct_rows:
                return direct_rows
            if not self._allow_all_market_ticker:
                return []

        if not self._allow_all_market_ticker:
            logger.warning(
                "Skipped all-market ticker REST fallback. Provide symbols from WS or set "
                "YAOBI_ALLOW_ALL_MARKET_REST_FALLBACK=true."
            )
            return []

        all_rows = await self._ticker_24h_all_cached()
        if target_symbols:
            wanted = set(target_symbols)
            rows = [
                row
                for row in all_rows
                if str(row.get("symbol", "")).upper() in wanted
            ]
            rows.sort(key=lambda item: float(item.get("quoteVolume", 0.0)), reverse=True)
            return rows
        return all_rows

    async def _ticker_24h_all_cached(self) -> list[dict]:
        now = time.monotonic()
        if (
            self._ticker_cache is not None
            and now - self._ticker_cache_at <= self._ticker_cache_ttl
        ):
            return self._ticker_cache

        self._ticker_cache = await self._fallback.ticker_24h()
        self._ticker_cache_at = time.monotonic()
        return self._ticker_cache

    async def _ticker_24h_for_symbols(self, symbols: List[str]) -> list[dict]:
        now = time.monotonic()
        unique_symbols = list(dict.fromkeys(symbols))
        rows: list[dict] = []
        missing: list[str] = []
        for symbol in unique_symbols:
            cached = self._ticker_symbol_cache.get(symbol)
            if cached and now - cached[0] <= self._ticker_cache_ttl:
                rows.append(cached[1])
            else:
                missing.append(symbol)

        if missing:
            semaphore = asyncio.Semaphore(6)

            async def fetch_one(symbol: str) -> dict | None:
                async with semaphore:
                    try:
                        row = await self._fallback.ticker_24h_symbol(symbol)
                    except Exception:
                        return None
                if isinstance(row, dict) and row.get("symbol"):
                    self._ticker_symbol_cache[symbol] = (time.monotonic(), row)
                    return row
                return None

            fetched = await asyncio.gather(*(fetch_one(symbol) for symbol in missing))
            rows.extend([item for item in fetched if item is not None])

        rows.sort(key=lambda item: float(item.get("quoteVolume", 0.0)), reverse=True)
        return rows

    async def _mark_price_for_symbol(self, symbol: str) -> dict:
        normalized = symbol.upper()
        now = time.monotonic()
        cached = self._mark_price_cache.get(normalized)
        if cached and now - self._mark_price_cache_at <= self._mark_price_cache_ttl:
            return cached

        row = await self._fallback._get_json(
            "/fapi/v1/premiumIndex",
            {"symbol": normalized},
        )
        funding = self._safe_float(row.get("lastFundingRate", 0.0)) if isinstance(row, dict) else 0.0
        parsed = {"lastFundingRate": funding}
        self._mark_price_cache[normalized] = parsed
        self._mark_price_cache_at = time.monotonic()
        return parsed

    async def _mark_price_snapshot(self) -> Dict[str, Dict[str, float]]:
        now = time.monotonic()
        if (
            self._mark_price_cache
            and now - self._mark_price_cache_at <= self._mark_price_cache_ttl
        ):
            return self._mark_price_cache

        data = await self._fallback._get_json("/fapi/v1/premiumIndex")
        snapshot: Dict[str, Dict[str, float]] = {}
        if isinstance(data, list):
            for row in data:
                if not isinstance(row, dict):
                    continue
                symbol = str(row.get("symbol", "")).upper()
                if not symbol:
                    continue
                snapshot[symbol] = {
                    "lastFundingRate": self._safe_float(row.get("lastFundingRate", 0.0)),
                }
        self._mark_price_cache = snapshot
        self._mark_price_cache_at = time.monotonic()
        return self._mark_price_cache

    async def _get_cached_holding(self, symbol: str) -> Optional[HoldingAnalysis]:
        now = time.monotonic()
        async with self._holding_cache_lock:
            cached = self._holding_cache.get(symbol.upper())
            if not cached:
                return None
            if now - cached[0] > self._holding_cache_ttl:
                return None
            return cached[1]

    async def _set_cached_holding(self, symbol: str, analysis: HoldingAnalysis) -> None:
        async with self._holding_cache_lock:
            self._holding_cache[symbol.upper()] = (time.monotonic(), analysis)

    async def close(self) -> None:
        await self._square.close()
        await self._fallback.close()

    def _filter_symbols(
        self,
        tickers: list[dict],
        symbols: List[str] | None,
        limit: int,
    ) -> list[dict]:
        filtered = [
            item
            for item in tickers
            if is_yaobi_symbol(str(item.get("symbol", "")))
            and float(item.get("quoteVolume", 0.0)) > 0
        ]
        filtered.sort(key=lambda item: float(item.get("quoteVolume", 0.0)), reverse=True)
        if symbols:
            wanted = {symbol.upper() for symbol in symbols}
            filtered = [item for item in filtered if item.get("symbol", "").upper() in wanted]
        return filtered[:limit]

    def _okx_swap_to_binance_symbol(self, inst_id: str) -> str | None:
        # Example: APE-USDT-SWAP -> APEUSDT
        parts = inst_id.split("-")
        if len(parts) < 3 or parts[-1] != "SWAP":
            return None
        symbol = f"{parts[0]}{parts[1]}"
        return symbol.upper()

    def _calc_binance_oi_change_pct(self, rows: list[dict]) -> float:
        if len(rows) < 2:
            return 0.0
        prev_value = float(rows[0].get("sumOpenInterestValue", 0.0))
        last_value = float(rows[-1].get("sumOpenInterestValue", 0.0))
        if prev_value <= 0:
            return 0.0
        return ((last_value - prev_value) / prev_value) * 100.0

    def _extract_latest(self, rows: list[dict], field: str, default: float) -> float:
        if not rows:
            return default
        latest = rows[-1]
        try:
            return float(latest.get(field, default))
        except (TypeError, ValueError):
            return default

    def _first_present(
        self,
        row: dict[str, Any],
        nested: dict[str, Any],
        keys: Sequence[str],
    ) -> Any:
        for key in keys:
            if key in row and row.get(key) is not None:
                return row.get(key)
            if key in nested and nested.get(key) is not None:
                return nested.get(key)
        return None

    def _ratio_to_unit(self, value: Any) -> float:
        if value is None:
            return 0.0
        if isinstance(value, str):
            value = value.strip().rstrip("%")
        try:
            ratio = float(value)
        except (TypeError, ValueError):
            return 0.0
        if ratio > 1:
            ratio /= 100.0
        return max(0.0, min(1.0, ratio))

    def _safe_float(self, value: Any) -> float:
        try:
            return float(value or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def _clamp_score(self, value: float) -> float:
        return max(0.0, min(100.0, value))

    def _merge_keywords(self, *groups: List[str]) -> List[str]:
        result: List[str] = []
        for group in groups:
            for keyword in group:
                normalized = str(keyword).strip()
                if normalized and normalized not in result:
                    result.append(normalized)
        return result[:12]

    @staticmethod
    def _env_float(name: str, default: float) -> float:
        raw = os.environ.get(name, str(default)).strip()
        try:
            return float(raw)
        except ValueError:
            return default

    @staticmethod
    def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
        raw = os.environ.get(name, str(default)).strip()
        try:
            value = int(raw)
        except ValueError:
            value = default
        return max(minimum, min(maximum, value))

    @staticmethod
    def _env_bool(name: str, default: bool) -> bool:
        raw = os.environ.get(name)
        if raw is None:
            return default
        return raw.strip().lower() in {"1", "true", "yes", "on"}

    @staticmethod
    def _env_list(name: str, default: str) -> List[str]:
        raw = os.environ.get(name, default)
        return [item.strip() for item in raw.split(",") if item.strip()]


def build_skills_provider(mode: str) -> SemanticSkillsProvider:
    """Create a skills provider from config."""

    normalized = mode.strip().lower()
    if normalized == "mock":
        return MockSemanticSkillsProvider()
    if normalized in {"real", "hermes", "skills"}:
        return RealSemanticSkillsProvider()

    raise ValueError("Unsupported skills mode. Use: mock, real, hermes, skills.")

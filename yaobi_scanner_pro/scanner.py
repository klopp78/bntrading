from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import List
from zoneinfo import ZoneInfo

from yaobi_scanner_pro.ai_reasoner import YaobiReasoner
from yaobi_scanner_pro.config import ScannerConfig
from yaobi_scanner_pro.exchange import (
    MarketDataProvider,
    fetch_binance_recent_market_metrics,
    fetch_binance_futures_tradable_symbols,
    fetch_binance_futures_snapshot,
)
from yaobi_scanner_pro.execution import ExecutionEngine, NullExecutionEngine
from yaobi_scanner_pro.funnel import FunnelEngine
from yaobi_scanner_pro.models import Candidate, DemonToken, MarketTicker, ScanResult
from yaobi_scanner_pro.notifier import Notifier
from yaobi_scanner_pro.rate_limit import AdaptiveRateLimiter, call_with_retries
from yaobi_scanner_pro.skills import SemanticSkillsProvider
from yaobi_scanner_pro.history import append_scan_history
from yaobi_scanner_pro.pnl_report import build_today_pnl_report
from yaobi_scanner_pro.runtime_status import write_runtime_status
from yaobi_scanner_pro.signal_engine import build_trade_signals


logger = logging.getLogger(__name__)


class YaobiScannerPro:
    """Main scanner orchestration."""

    def __init__(
        self,
        config: ScannerConfig,
        market_provider: MarketDataProvider,
        skills_provider: SemanticSkillsProvider,
        notifier: Notifier,
        execution_engine: ExecutionEngine | None = None,
        runtime_tracking: bool = True,
    ) -> None:
        self._config = config
        self._market_provider = market_provider
        self._skills_provider = skills_provider
        self._notifier = notifier
        self._limiter = AdaptiveRateLimiter(config.requests_per_minute)
        self._funnel = FunnelEngine(
            min_volume_zscore=config.min_volume_zscore,
            min_score=config.min_score,
        )
        self._reasoner = YaobiReasoner(config.ai)
        self._execution_engine = execution_engine or NullExecutionEngine()
        self._runtime_tracking = runtime_tracking
        self._execution_lock = asyncio.Lock()

    async def run_once(self) -> ScanResult:
        """Execute one scan cycle."""

        try:
            ws_timeout_seconds = _env_float("YAOBI_WS_FIRST_PACKET_TIMEOUT_SECONDS", 15.0)
            ticker_batch = await self._snapshot_from_memory()
            try:
                if not ticker_batch:
                    ticker_batch = await asyncio.wait_for(
                        self._get_one_ticker_batch(),
                        timeout=max(1.0, ws_timeout_seconds),
                    )
                ticker_batch = await self._snapshot_for_scan(ticker_batch)
            except asyncio.TimeoutError:
                ticker_batch = await self._snapshot_from_memory()
                if ticker_batch:
                    logger.info(
                        "One-shot scan using WS memory snapshot: symbols=%s",
                        len(ticker_batch),
                    )
                elif _env_bool("YAOBI_ALLOW_ALL_MARKET_REST_FALLBACK", False):
                    ticker_batch = await fetch_binance_futures_snapshot()
                else:
                    logger.warning(
                        "WebSocket first packet timed out; waiting again without "
                        "all-market REST fallback."
                    )
                    ticker_batch = await asyncio.wait_for(
                        self._get_one_ticker_batch(),
                        timeout=max(20.0, ws_timeout_seconds * 2),
                    )
                    ticker_batch = await self._snapshot_for_scan(ticker_batch)

            if not ticker_batch:
                if _env_bool("YAOBI_ALLOW_ALL_MARKET_REST_FALLBACK", False):
                    ticker_batch = await fetch_binance_futures_snapshot()
                else:
                    raise RuntimeError("No ticker data available from WS memory or stream.")

            result = await self._scan_from_tickers(ticker_batch)
            opened_symbols = await self._process_execution(result, ticker_batch)
            await self._send_scan_result(result, opened_symbols=opened_symbols)
            self._record_runtime_success(result)
            return result
        except Exception as exc:
            self._record_runtime_error(exc)
            raise
        finally:
            await self._close_resources()

    async def run_forever(self) -> None:
        """Run continuously with latest-value-overwrite semantics."""

        position_monitor = self._start_execution_position_monitor()
        pnl_reporter = self._start_hourly_pnl_reporter()
        if self._config.market_mode.strip().lower() == "binance_rest":
            try:
                await self._run_polling_forever()
                return
            finally:
                await self._stop_background_task(position_monitor)
                await self._stop_background_task(pnl_reporter)

        queue: asyncio.Queue[List[MarketTicker]] = asyncio.Queue(maxsize=1)

        async def produce_latest() -> None:
            async for ticker_batch in self._market_provider.stream_tickers():
                if queue.full():
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                queue.put_nowait(ticker_batch)

        producer = asyncio.create_task(produce_latest())
        try:
            while True:
                try:
                    ticker_batch = await asyncio.wait_for(
                        queue.get(),
                        timeout=max(
                            20.0,
                            _env_float("YAOBI_LIVE_QUEUE_TIMEOUT_SECONDS", 35.0),
                        ),
                    )
                except asyncio.TimeoutError:
                    ticker_batch = await self._snapshot_from_memory()
                    if ticker_batch:
                        logger.info(
                            "No new WS batch; scanning current memory snapshot: symbols=%s",
                            len(ticker_batch),
                        )
                    elif not _env_bool("YAOBI_ALLOW_ALL_MARKET_REST_FALLBACK", False):
                        logger.warning(
                            "No WebSocket ticker batch received; REST fallback disabled."
                        )
                        continue
                    else:
                        logger.warning(
                            "No WebSocket ticker batch received; using one REST snapshot fallback."
                        )
                        ticker_batch = await fetch_binance_futures_snapshot()

                if not ticker_batch:
                    if not _env_bool("YAOBI_ALLOW_ALL_MARKET_REST_FALLBACK", False):
                        logger.warning(
                            "Ticker batch is empty; REST fallback disabled."
                        )
                        continue
                    logger.warning("Ticker batch is empty; using one REST snapshot fallback.")
                    ticker_batch = await fetch_binance_futures_snapshot()

                while True:
                    try:
                        ticker_batch = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break

                ticker_batch = await self._snapshot_for_scan(ticker_batch)
                result = await self._scan_from_tickers(ticker_batch)
                opened_symbols = await self._process_execution(result, ticker_batch)
                await self._send_scan_result(result, opened_symbols=opened_symbols)
                self._record_runtime_success(result)
                await asyncio.sleep(self._config.scan_interval_seconds)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._record_runtime_error(exc)
            raise
        finally:
            producer.cancel()
            try:
                await producer
            except asyncio.CancelledError:
                logger.debug("Market data producer stopped.")
            await self._stop_background_task(position_monitor)
            await self._stop_background_task(pnl_reporter)
            await self._close_resources()

    async def _run_polling_forever(self) -> None:
        """Run REST mode as explicit polling instead of a websocket-style queue."""

        try:
            while True:
                try:
                    ticker_batch = await asyncio.wait_for(
                        self._get_one_ticker_batch(),
                        timeout=35,
                    )
                    result = await self._scan_from_tickers(ticker_batch)
                    opened_symbols = await self._process_execution(result, ticker_batch)
                    await self._send_scan_result(result, opened_symbols=opened_symbols)
                    self._record_runtime_success(result)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self._record_runtime_error(exc)
                    logger.exception("Scan cycle failed; next cycle will retry.")

                await asyncio.sleep(self._config.scan_interval_seconds)
        finally:
            await self._close_resources()

    async def _get_one_ticker_batch(self) -> List[MarketTicker]:
        async for ticker_batch in self._market_provider.stream_tickers():
            return ticker_batch
        return []

    async def _snapshot_for_scan(
        self,
        fallback_batch: List[MarketTicker],
    ) -> List[MarketTicker]:
        snapshot = await self._snapshot_from_memory()
        if snapshot:
            logger.debug(
                "Scanning with WS memory snapshot: symbols=%s fallback_batch=%s",
                len(snapshot),
                len(fallback_batch),
            )
            return snapshot
        return fallback_batch

    async def _snapshot_from_memory(self) -> List[MarketTicker]:
        getter = getattr(self._market_provider, "get_current_snapshot", None)
        if getter is None:
            return []
        try:
            snapshot = await getter()
        except Exception as exc:
            logger.warning("WS memory snapshot unavailable: %s", exc)
            return []
        if not snapshot:
            return []
        return snapshot

    async def _scan_from_tickers(self, tickers: List[MarketTicker]) -> ScanResult:
        tickers = await self._filter_tradable_tickers(tickers)

        preliminary_symbols = [
            ticker.symbol
            for ticker in sorted(
                tickers,
                key=lambda item: (
                    item.volume_zscore,
                    item.quote_volume_24h,
                ),
                reverse=True,
            )
            if ticker.volume_zscore >= self._config.min_volume_zscore
        ][:18]

        alpha_signals = await call_with_retries(
            lambda: self._skills_provider.get_alpha_signals(preliminary_symbols),
            self._limiter,
            self._config.max_retries,
        )
        candidates = self._funnel.build_candidate_pool(tickers, alpha_signals)
        candidates = await self._enrich_candidate_market_context(candidates)

        candidate_symbols = [
            candidate.symbol
            for candidate in sorted(
                candidates,
                key=_candidate_activation_key,
                reverse=True,
            )[: _env_int("YAOBI_SEMANTIC_SYMBOL_LIMIT", 12)]
        ]
        sentiments_task = asyncio.create_task(
            call_with_retries(
                lambda: self._skills_provider.get_market_sentiment(candidate_symbols),
                self._limiter,
                self._config.max_retries,
            )
        )
        holdings_task = asyncio.create_task(
            call_with_retries(
                lambda: self._skills_provider.get_holding_analysis(candidate_symbols),
                self._limiter,
                self._config.max_retries,
            )
        )
        sentiments, holdings = await asyncio.gather(sentiments_task, holdings_task)

        demon_pool = self._funnel.build_demon_pool(
            candidates=candidates,
            sentiments=sentiments,
            holdings=holdings,
        )
        top_tokens = self._funnel.top_queue(demon_pool, self._config.top_n)
        top_tokens = await self._enrich_recent_market_context(top_tokens)
        opportunities = await self._reasoner.reason(top_tokens)

        return ScanResult(
            generated_at=datetime.now(timezone.utc),
            opportunities=opportunities,
            candidate_count=len(candidates),
            demon_count=len(demon_pool),
        )

    async def _enrich_candidate_market_context(
        self,
        candidates: List[Candidate],
    ) -> List[Candidate]:
        if not candidates or self._config.market_mode.strip().lower() == "mock":
            return candidates

        limit = _env_int("YAOBI_CANDIDATE_ENRICH_LIMIT", 30)
        selected: dict[str, Candidate] = {}
        for candidate in sorted(
            candidates,
            key=lambda item: (
                item.ticker.volume_zscore,
                item.ticker.quote_volume_24h,
            ),
            reverse=True,
        )[:limit]:
            selected[candidate.symbol] = candidate

        semaphore = asyncio.Semaphore(6)

        async def enrich(candidate: Candidate) -> Candidate:
            async with semaphore:
                try:
                    metrics = await fetch_binance_recent_market_metrics(
                        candidate.symbol,
                    )
                except Exception as exc:
                    logger.debug(
                        "Candidate recent context unavailable for %s: %s",
                        candidate.symbol,
                        exc,
                    )
                    return candidate
            if not metrics:
                return candidate
            return replace(candidate, ticker=replace(candidate.ticker, **metrics))

        enriched = await asyncio.gather(
            *(enrich(candidate) for candidate in selected.values())
        )
        enriched_by_symbol = {candidate.symbol: candidate for candidate in enriched}
        return [
            enriched_by_symbol.get(candidate.symbol, candidate)
            for candidate in candidates
        ]

    async def _send_scan_result(
        self,
        result: ScanResult,
        opened_symbols: set[str] | None = None,
    ) -> None:
        top_symbols = ",".join(
            opportunity.token.symbol for opportunity in result.opportunities
        )
        logger.info(
            "Scan cycle completed: candidates=%s demons=%s opportunities=%s top=%s",
            result.candidate_count,
            result.demon_count,
            len(result.opportunities),
            top_symbols or "-",
        )
        try:
            append_scan_history(result)
        except Exception:
            logger.exception("Scan history append failed.")
        push_result = result
        if (
            self._config.execution.enabled
            and _env_bool("YAOBI_TELEGRAM_ONLY_EXECUTED_SIGNALS", True)
        ):
            executed = opened_symbols or set()
            push_result = replace(
                result,
                opportunities=[
                    opportunity
                    for opportunity in result.opportunities
                    if opportunity.token.symbol.upper() in executed
                ],
            )
        await self._notifier.send_scan_result(push_result)

    def _record_runtime_success(self, result: ScanResult) -> None:
        if not self._runtime_tracking:
            return
        write_runtime_status(
            {
                "status": "running",
                "last_error": "",
                "last_scan_at": result.generated_at.astimezone(timezone.utc).isoformat(),
                "last_result": {
                    "candidate_count": result.candidate_count,
                    "demon_count": result.demon_count,
                    "opportunity_count": len(result.opportunities),
                    "trade_signal_count": len(build_trade_signals(result)),
                    "top_symbols": [
                        opportunity.token.symbol
                        for opportunity in result.opportunities[: self._config.top_n]
                    ],
                },
            }
        )

    def _record_runtime_error(self, exc: Exception) -> None:
        if not self._runtime_tracking:
            return
        write_runtime_status(
            {
                "status": "error",
                "last_error": str(exc) or exc.__class__.__name__,
            }
        )

    async def _enrich_recent_market_context(
        self,
        tokens: List[DemonToken],
    ) -> List[DemonToken]:
        if not tokens or self._config.market_mode.strip().lower() == "mock":
            return tokens

        semaphore = asyncio.Semaphore(4)

        async def enrich(token: DemonToken) -> DemonToken:
            async with semaphore:
                try:
                    metrics = await fetch_binance_recent_market_metrics(token.symbol)
                except Exception as exc:
                    logger.warning(
                        "Recent market context unavailable for %s: %s",
                        token.symbol,
                        exc,
                    )
                    return token

            if not metrics:
                return token

            ticker = replace(token.ticker, **metrics)
            score = replace(
                token.score,
                final_score=round(
                    _apply_recent_market_score_guard(
                        token.score.final_score,
                        ticker,
                    ),
                    2,
                ),
            )
            return replace(
                token,
                ticker=ticker,
                score=score,
            )

        enriched_tokens = await asyncio.gather(*(enrich(token) for token in tokens))
        filtered_tokens = [
            token
            for token in enriched_tokens
            if token.score.final_score >= self._config.min_score
        ]
        filtered_tokens.sort(key=lambda item: item.score.final_score, reverse=True)
        return filtered_tokens[: self._config.top_n]

    async def _filter_tradable_tickers(
        self,
        tickers: List[MarketTicker],
    ) -> List[MarketTicker]:
        if not tickers:
            return tickers
        if not _env_bool("YAOBI_FILTER_TRADABLE_SYMBOLS", True):
            return tickers
        if not self._config.execution.enabled:
            return tickers
        if self._config.execution.exchange != "binance_futures":
            return tickers

        try:
            tradable_symbols = await fetch_binance_futures_tradable_symbols(
                base_url=self._config.execution.base_url,
            )
        except Exception as exc:
            logger.warning("Tradable symbol filter unavailable, skip this round: %s", exc)
            return tickers

        filtered = [
            ticker for ticker in tickers if ticker.symbol.upper() in tradable_symbols
        ]
        if not filtered:
            logger.warning("Tradable symbol filter removed all tickers, using raw batch.")
            return tickers

        removed = len(tickers) - len(filtered)
        if removed > 0:
            logger.debug("Tradable symbol filter removed %s symbols this round.", removed)
        return filtered

    async def _close_resources(self) -> None:
        for resource in (
            self._skills_provider,
            self._market_provider,
            self._notifier,
            self._execution_engine,
        ):
            close = getattr(resource, "close", None)
            if close is not None:
                await close()

    async def _process_execution(
        self,
        result: ScanResult,
        tickers: List[MarketTicker],
    ) -> set[str]:
        try:
            async with self._execution_lock:
                return await self._execution_engine.process_scan(result, tickers)
        except Exception:
            logger.exception("Execution engine failed; scan result will still be delivered.")
            return set()

    def _start_execution_position_monitor(self) -> asyncio.Task[None] | None:
        if not self._config.execution.enabled:
            return None
        if not _env_bool("YAOBI_EXECUTION_POSITION_MONITOR_ENABLED", True):
            return None
        interval = max(
            1.0,
            _env_float("YAOBI_EXECUTION_POSITION_MONITOR_INTERVAL_SECONDS", 2.0),
        )
        return asyncio.create_task(self._run_execution_position_monitor(interval))

    async def _run_execution_position_monitor(self, interval_seconds: float) -> None:
        logger.info(
            "Execution position monitor started: interval=%ss",
            interval_seconds,
        )
        try:
            while True:
                try:
                    async with self._execution_lock:
                        await self._execution_engine.process_positions_once()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Execution position monitor cycle failed.")
                await asyncio.sleep(interval_seconds)
        finally:
            logger.info("Execution position monitor stopped.")

    def _start_hourly_pnl_reporter(self) -> asyncio.Task[None] | None:
        if not self._config.telegram.is_ready:
            return None
        if not self._config.execution.enabled:
            return None
        if not _env_bool("YAOBI_TG_HOURLY_PNL_REPORT_ENABLED", False):
            return None
        return asyncio.create_task(self._run_hourly_pnl_reporter())

    async def _run_hourly_pnl_reporter(self) -> None:
        timezone_name = os.environ.get(
            "YAOBI_TG_HOURLY_PNL_REPORT_TIMEZONE",
            "Asia/Shanghai",
        ).strip() or "Asia/Shanghai"
        state_path = Path(
            os.environ.get(
                "YAOBI_TG_HOURLY_PNL_REPORT_STATE_FILE",
                "logs/hourly_pnl_report_state.json",
            )
        )
        poll_seconds = max(
            30,
            _env_int("YAOBI_TG_HOURLY_PNL_REPORT_POLL_SECONDS", 60),
        )
        logger.info("Hourly PnL reporter started: timezone=%s", timezone_name)
        try:
            while True:
                try:
                    hour_key = _current_hour_key(timezone_name)
                    state = _load_report_state(state_path)
                    if state.get("last_hour_key") != hour_key:
                        text = await build_today_pnl_report(
                            state_file=self._config.execution.state_file,
                            config=self._config.execution,
                            timezone_name=timezone_name,
                        )
                        delivered = await self._notifier.send_text(text)
                        if delivered:
                            state["last_hour_key"] = hour_key
                            state["last_sent_at"] = datetime.now(timezone.utc).isoformat()
                            _save_report_state(state_path, state)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Hourly PnL reporter cycle failed.")
                await asyncio.sleep(poll_seconds)
        finally:
            logger.info("Hourly PnL reporter stopped.")

    async def _stop_background_task(self, task: asyncio.Task[None] | None) -> None:
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def _apply_recent_market_score_guard(score: float, ticker: MarketTicker) -> float:
    if ticker.price_change_5m <= -5 or ticker.price_change_15m <= -10:
        score *= 0.62
    elif ticker.price_change_15m <= -6 or ticker.price_change_1h <= -8:
        score *= 0.78

    if ticker.pullback_from_1h_high_pct >= 18 and ticker.range_position_1h_pct <= 45:
        score *= 0.82

    return max(0.0, min(100.0, score))


def _candidate_activation_key(candidate: Candidate) -> tuple[float, float, float, float]:
    ticker = candidate.ticker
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
    range_edge = max(ticker.range_position_1h_pct, 100.0 - ticker.range_position_1h_pct)
    stale_penalty = 0.0
    if (
        abs(ticker.price_change_5m) < 0.35
        and abs(ticker.price_change_15m) < 0.6
        and abs(ticker.price_change_1h) < 1.2
    ):
        stale_penalty = 20.0
    if abs(ticker.price_change_24h) >= 45 and impulse < 4:
        stale_penalty += 12.0
    return (
        max(0.0, impulse - stale_penalty),
        ticker.recent_volume_ratio,
        range_edge,
        ticker.volume_zscore,
    )


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, str(default)).strip()
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, str(default)).strip()
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _current_hour_key(timezone_name: str) -> str:
    try:
        tz = ZoneInfo(timezone_name)
    except Exception:
        tz = ZoneInfo("UTC")
    return datetime.now(tz).strftime("%Y-%m-%dT%H")


def _load_report_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _save_report_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

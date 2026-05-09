from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiohttp
from aiohttp import web

from yaobi_scanner_pro.config import ScannerConfig
from yaobi_scanner_pro.exchange import (
    build_market_provider,
    fetch_binance_klines,
    fetch_binance_mark_prices,
    fetch_binance_major_quotes,
    fetch_binance_recent_market_metrics,
)
from yaobi_scanner_pro.http_client import fetch_json
from yaobi_scanner_pro.execution import (
    load_execution_state_summary,
    load_execution_state_summary_live,
    manual_close_position,
)
from yaobi_scanner_pro.history import (
    load_scan_history,
    previous_opportunity,
    symbol_history,
)
from yaobi_scanner_pro.models import Opportunity, ScanResult
from yaobi_scanner_pro.notifier import Notifier, TelegramNotifier
from yaobi_scanner_pro.runtime_status import load_runtime_status
from yaobi_scanner_pro.scanner import YaobiScannerPro
from yaobi_scanner_pro.signal_engine import TradeSignal, build_trade_signals
from yaobi_scanner_pro.skills import build_skills_provider


class SilentNotifier(Notifier):
    """Web 页面读取扫描结果时不触发 Telegram 推送。"""

    async def send_scan_result(self, result: ScanResult) -> None:
        return None

    async def send_text(self, text: str) -> bool:
        return True


class WebScanService:
    """Web 只读取扫描缓存，趋势数据从持久化历史中生成。"""

    def __init__(self, config: ScannerConfig, cache_ttl_seconds: int = 15) -> None:
        self._config = config
        self._cache_ttl_seconds = cache_ttl_seconds
        self._scan_lock = asyncio.Lock()
        self._majors_lock = asyncio.Lock()
        self._refresh_task: Optional[asyncio.Task[None]] = None
        self._cached: Optional[ScanResult] = None
        self._cached_monotonic = 0.0
        self._majors_cache: List[Dict[str, Any]] = []
        self._majors_cache_monotonic = 0.0
        self._mark_price_cache: Dict[str, Dict[str, Any]] = {}
        self._mark_price_cache_monotonic = 0.0
        self._majors_health: Dict[str, Any] = {
            "status": "booting",
            "source": "none",
            "last_tick_at": "",
            "last_tick_age_seconds": None,
            "tick_count": 0,
            "reconnect_count": 0,
            "last_error": "",
            "stale_threshold_seconds": 20,
            "alert_sent_at": "",
            "last_recovery_at": "",
        }

    async def get_scan_result(self, force: bool = False) -> ScanResult:
        now_monotonic = asyncio.get_running_loop().time()
        is_expired = (
            self._cached is None
            or now_monotonic - self._cached_monotonic > self._cache_ttl_seconds
        )

        if not force and not is_expired and self._cached is not None:
            return self._cached

        # 有历史缓存时不阻塞页面请求，后台刷新即可。
        if not force and is_expired and self._cached is not None:
            self._ensure_background_refresh()
            return self._cached

        return await self._refresh_scan_now()

    def _ensure_background_refresh(self) -> None:
        if self._refresh_task is not None and not self._refresh_task.done():
            return
        self._refresh_task = asyncio.create_task(self._refresh_scan_safely())

    async def _refresh_scan_safely(self) -> None:
        try:
            await self._refresh_scan_now()
        except Exception:
            return

    async def _refresh_scan_now(self) -> ScanResult:
        async with self._scan_lock:
            scanner = YaobiScannerPro(
                config=self._config,
                market_provider=build_market_provider(
                    mode=self._config.market_mode,
                    ws_url=self._config.binance_ws_url,
                    quote_asset=self._config.symbol_quote,
                ),
                skills_provider=build_skills_provider(self._config.skills_mode),
                notifier=SilentNotifier(),
                runtime_tracking=False,
            )
            result = await scanner.run_once()
            self._cached = result
            self._cached_monotonic = asyncio.get_running_loop().time()
            return result

    async def get_major_quotes(self, force: bool = False) -> List[Dict[str, Any]]:
        now_monotonic = asyncio.get_running_loop().time()
        async with self._majors_lock:
            is_expired = (
                not self._majors_cache
                or now_monotonic - self._majors_cache_monotonic > 8
            )
            if not force and not is_expired:
                return self._majors_cache

            majors = await fetch_binance_major_quotes()
            self._majors_cache = majors
            self._majors_cache_monotonic = now_monotonic
            self._majors_health["source"] = "rest"
            return majors

    def update_major_quotes_from_probe(self, items: List[Dict[str, Any]]) -> None:
        self._majors_cache = items
        self._majors_cache_monotonic = asyncio.get_running_loop().time()
        self._majors_health["source"] = "rest"

    def majors_health_snapshot(self) -> Dict[str, Any]:
        return dict(self._majors_health)

    async def get_mark_prices(self, symbols: List[str], force: bool = False) -> List[Dict[str, Any]]:
        now_monotonic = asyncio.get_running_loop().time()
        normalized = [symbol.upper() for symbol in symbols if str(symbol).strip()]
        if (
            not force
            and self._mark_price_cache
            and now_monotonic - self._mark_price_cache_monotonic <= 2.5
        ):
            return [
                self._mark_price_cache[symbol]
                for symbol in normalized
                if symbol in self._mark_price_cache
            ]

        rows = await fetch_binance_mark_prices(symbols=normalized or None)
        self._mark_price_cache = {
            str(item.get("symbol", "")).upper(): item
            for item in rows
            if isinstance(item, dict) and str(item.get("symbol", "")).upper()
        }
        self._mark_price_cache_monotonic = now_monotonic
        return [
            self._mark_price_cache[symbol]
            for symbol in normalized
            if symbol in self._mark_price_cache
        ]


def create_app(env_file: str = ".env") -> web.Application:
    config = ScannerConfig.from_env(env_file)
    service = WebScanService(
        config=config,
        cache_ttl_seconds=max(20, min(config.scan_interval_seconds, 180)),
    )
    static_dir = Path(__file__).resolve().parent.parent / "web"

    app = web.Application()
    app["scan_service"] = service
    app["config"] = config
    app["execution_summary_cache_map"] = {}
    app["execution_summary_lock"] = asyncio.Lock()
    app["symbol_detail_cache"] = {}
    app["symbol_detail_lock"] = asyncio.Lock()
    app["majors_ws_active_total"] = 0
    app["majors_ws_active_by_ip"] = {}
    app["majors_probe_task"] = None
    app["majors_watchdog_task"] = None
    app["majors_alert_notifier"] = None
    app.on_startup.append(_start_background_tasks)
    app.on_cleanup.append(_stop_background_tasks)
    app.router.add_get("/api/health", handle_health)
    app.router.add_get("/api/scan", handle_scan)
    app.router.add_get("/api/execution", handle_execution)
    app.router.add_get("/api/execution/analyze", handle_execution_analyze)
    app.router.add_post("/api/execution/close", handle_execution_close)
    app.router.add_get("/api/majors", handle_majors)
    app.router.add_get("/api/mark-prices", handle_mark_prices)
    app.router.add_get("/api/symbol-detail", handle_symbol_detail)
    app.router.add_get("/api/klines", handle_klines)
    app.router.add_get("/ws/majors", handle_majors_ws)
    app.router.add_get("/", handle_index)
    app.router.add_static("/", static_dir, show_index=False)
    return app


async def handle_health(request: web.Request) -> web.Response:
    service: WebScanService = request.app["scan_service"]
    return web.json_response(
        {
            "ok": True,
            "service": "币安妖币监控平台",
            "signal_runtime": load_runtime_status(),
            "majors_health": service.majors_health_snapshot(),
        }
    )


async def handle_scan(request: web.Request) -> web.Response:
    service: WebScanService = request.app["scan_service"]
    force = request.query.get("force", "").lower() in {"1", "true", "yes"}
    history_rows = load_scan_history(limit=200)

    timeout_seconds = 15 if force else 10
    try:
        # Shield prevents timeout from cancelling the in-flight scan,
        # so the result can still populate cache for subsequent requests.
        current = await asyncio.wait_for(
            asyncio.shield(service.get_scan_result(force=force)),
            timeout=timeout_seconds,
        )
        return web.json_response(serialize_scan_result(current, history_rows))
    except Exception as exc:
        fallback = service._cached
        if fallback is not None:
            payload = serialize_scan_result(fallback, history_rows)
        else:
            payload = serialize_scan_fallback(history_rows)
        if fallback is None:
            payload["scan_error"] = str(exc) or exc.__class__.__name__
        else:
            payload["scan_warning"] = str(exc) or exc.__class__.__name__
        return web.json_response(payload, status=200)


async def handle_majors(request: web.Request) -> web.Response:
    service: WebScanService = request.app["scan_service"]
    force = request.query.get("force", "").lower() in {"1", "true", "yes"}
    try:
        items = await service.get_major_quotes(force=force)
        return web.json_response(
            {
                "items": items,
                "health": service.majors_health_snapshot(),
            }
        )
    except Exception as exc:
        message = str(exc) or exc.__class__.__name__
        raise web.HTTPBadGateway(text=f"主流行情读取失败：{message}") from exc


async def handle_mark_prices(request: web.Request) -> web.Response:
    service: WebScanService = request.app["scan_service"]
    force = request.query.get("force", "").lower() in {"1", "true", "yes"}
    raw_symbols = str(request.query.get("symbols", "")).strip()
    symbols = [
        item.upper().strip()
        for item in raw_symbols.split(",")
        if item.strip()
    ]
    if not symbols:
        return web.json_response({"items": []})
    try:
        items = await service.get_mark_prices(symbols=symbols, force=force)
        return web.json_response({"items": items})
    except Exception as exc:
        message = str(exc) or exc.__class__.__name__
        raise web.HTTPBadGateway(text=f"标记价格读取失败：{message}") from exc


async def handle_execution(request: web.Request) -> web.Response:
    config: ScannerConfig = request.app["config"]
    force = request.query.get("force", "").lower() in {"1", "true", "yes"}
    try:
        page = max(1, int(request.query.get("page", "1")))
    except ValueError:
        page = 1
    try:
        page_size = max(5, min(200, int(request.query.get("page_size", "40"))))
    except ValueError:
        page_size = 40
    search_query = str(request.query.get("search", "")).strip()
    cache_key = f"{page}:{page_size}:{search_query.upper()}"
    state_file = os.environ.get(
        "YAOBI_EXECUTION_STATE_FILE",
        "logs/execution_state.json",
    )
    loop = asyncio.get_running_loop()
    now_monotonic = loop.time()
    cache_ttl_seconds = max(
        3,
        min(30, int(os.environ.get("YAOBI_EXECUTION_SUMMARY_TTL_SECONDS", "12"))),
    )
    timeout_seconds = max(
        1.0,
        min(
            12.0,
            float(
                os.environ.get(
                    "YAOBI_EXECUTION_SUMMARY_TIMEOUT_SECONDS",
                    "3.0",
                )
            ),
        ),
    )

    cache_map: dict[str, tuple[float, dict[str, Any]]] = request.app["execution_summary_cache_map"]
    cached_entry = cache_map.get(cache_key)
    cached = cached_entry[1] if cached_entry else None
    cached_monotonic = float(cached_entry[0] if cached_entry else 0.0)
    if (
        not force
        and isinstance(cached, dict)
        and now_monotonic - cached_monotonic <= cache_ttl_seconds
    ):
        return web.json_response(cached)

    lock: asyncio.Lock = request.app["execution_summary_lock"]
    async with lock:
        # Re-check cache after lock acquisition to avoid duplicate upstream calls.
        cache_map = request.app["execution_summary_cache_map"]
        cached_entry = cache_map.get(cache_key)
        cached = cached_entry[1] if cached_entry else None
        cached_monotonic = float(cached_entry[0] if cached_entry else 0.0)
        if (
            not force
            and isinstance(cached, dict)
            and now_monotonic - cached_monotonic <= cache_ttl_seconds
        ):
            return web.json_response(cached)

        try:
            live_task = asyncio.create_task(
                load_execution_state_summary_live(
                    state_file,
                    config.execution,
                    page=page,
                    page_size=page_size,
                    search=search_query,
                )
            )
            done, _ = await asyncio.wait({live_task}, timeout=timeout_seconds)
            if live_task not in done:
                live_task.cancel()

                def _swallow_late_exception(task: asyncio.Task[Any]) -> None:
                    try:
                        _ = task.exception()
                    except asyncio.CancelledError:
                        return
                    except Exception:
                        return

                live_task.add_done_callback(_swallow_late_exception)
                raise asyncio.TimeoutError()

            summary = live_task.result()
            cache_map[cache_key] = (loop.time(), summary)
            return web.json_response(summary)
        except Exception as exc:
            message = str(exc) or exc.__class__.__name__
            if isinstance(cached, dict):
                payload = dict(cached)
                payload["exchange_sync_warning"] = (
                    f"live_timeout_fallback: {message}"
                )
                payload["source"] = str(payload.get("source") or "cache")
                cache_map[cache_key] = (loop.time(), payload)
                return web.json_response(payload)

            payload = load_execution_state_summary(
                state_file=state_file,
                page=page,
                page_size=page_size,
                search=search_query,
            )
            payload["source"] = "local_state"
            payload["exchange_sync_error"] = f"live_timeout_fallback: {message}"
            cache_map[cache_key] = (loop.time(), payload)
            return web.json_response(payload)


async def handle_klines(request: web.Request) -> web.Response:
    symbol = str(request.query.get("symbol", "")).upper().strip()
    interval = str(request.query.get("interval", "15m")).strip() or "15m"
    try:
        limit = max(32, min(240, int(request.query.get("limit", "96"))))
    except ValueError:
        limit = 96

    if not symbol:
        raise web.HTTPBadRequest(text="缺少 symbol")

    try:
        candles = await fetch_binance_klines(symbol=symbol, interval=interval, limit=limit)
        return web.json_response(
            {
                "symbol": symbol,
                "interval": interval,
                "items": candles,
            }
        )
    except Exception as exc:
        message = str(exc) or exc.__class__.__name__
        raise web.HTTPBadGateway(text=f"K 线读取失败：{message}") from exc


async def handle_symbol_detail(request: web.Request) -> web.Response:
    symbol = str(request.query.get("symbol", "")).upper().strip()
    if not symbol:
        raise web.HTTPBadRequest(text="missing symbol")

    payload, status = await _load_symbol_detail_snapshot(request.app, symbol)
    return web.json_response(payload, status=status)


async def handle_execution_analyze(request: web.Request) -> web.Response:
    symbol = str(request.query.get("symbol", "")).upper().strip()
    if not symbol:
        raise web.HTTPBadRequest(text="missing symbol")
    detail_payload, status = await _load_symbol_detail_snapshot(request.app, symbol)
    detail = detail_payload.get("detail") if isinstance(detail_payload, dict) else None
    if not isinstance(detail, dict):
        raise web.HTTPBadGateway(text="持仓分析快照不可用")

    config: ScannerConfig = request.app["config"]
    position = await _load_position_for_analysis(config, symbol)
    analysis = await _build_execution_analysis(
        detail=detail,
        position=position,
        ai_config=config.ai,
    )
    payload = {
        "symbol": symbol,
        "analysis": analysis,
        "detail_generated_at": detail.get("detail_generated_at", ""),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    return web.json_response(payload, status=200 if status < 500 else 503)


async def _load_symbol_detail_snapshot(
    app: web.Application,
    symbol: str,
) -> tuple[Dict[str, Any], int]:
    cache_ttl_seconds = max(
        2.0,
        min(15.0, float(os.environ.get("YAOBI_SYMBOL_DETAIL_CACHE_TTL_SECONDS", "5"))),
    )
    now_monotonic = asyncio.get_running_loop().time()
    cache_key = symbol.upper()
    cache_map: Dict[str, tuple[float, Dict[str, Any], int]] = app["symbol_detail_cache"]
    cached_entry = cache_map.get(cache_key)
    if cached_entry and now_monotonic - float(cached_entry[0]) <= cache_ttl_seconds:
        return cached_entry[1], int(cached_entry[2])

    lock: asyncio.Lock = app["symbol_detail_lock"]
    async with lock:
        cached_entry = cache_map.get(cache_key)
        if cached_entry and now_monotonic - float(cached_entry[0]) <= cache_ttl_seconds:
            return cached_entry[1], int(cached_entry[2])
        payload, status = await _fetch_symbol_detail_snapshot(app, cache_key)
        cache_map[cache_key] = (asyncio.get_running_loop().time(), payload, status)
        return payload, status


async def _fetch_symbol_detail_snapshot(
    app: web.Application,
    symbol: str,
) -> tuple[Dict[str, Any], int]:
    service: WebScanService = app["scan_service"]
    rows = load_scan_history(limit=200)
    cached = service._cached
    generated_at = datetime.now(timezone.utc).isoformat()
    context_detail: Dict[str, Any] | None = None

    if cached is not None:
        cached_generated_at = cached.generated_at.astimezone(timezone.utc).isoformat()
        signal_by_symbol = {
            signal.opportunity.token.symbol: signal
            for signal in build_trade_signals(cached)
        }
        for opportunity in cached.opportunities:
            if str(opportunity.token.symbol).upper() != symbol:
                continue
            context_detail = serialize_opportunity(
                opportunity,
                rows,
                cached_generated_at,
                signal_by_symbol.get(opportunity.token.symbol),
            )
            break

    config: ScannerConfig = app["config"]
    base_url = "https://fapi.binance.com"
    ticker_result, recent_result, holding_result = await asyncio.gather(
        _fetch_live_ticker_24h(symbol, base_url),
        fetch_binance_recent_market_metrics(symbol, base_url, ttl_seconds=0),
        _fetch_live_holding_metrics(symbol, base_url),
        return_exceptions=True,
    )

    ticker = ticker_result if isinstance(ticker_result, dict) else {}
    recent_metrics = recent_result if isinstance(recent_result, dict) else {}
    holding_metrics = holding_result if isinstance(holding_result, dict) else {}

    if not ticker and not recent_metrics and not holding_metrics:
        return (
            {
                "symbol": symbol,
                "detail": _build_live_unavailable_detail(symbol, context_detail, rows),
                "source": "live_unavailable",
                "generated_at": generated_at,
            },
            503,
        )

    detail = _merge_live_symbol_detail(
        symbol=symbol,
        context_detail=context_detail,
        history_rows=rows,
        generated_at=generated_at,
        ticker=ticker,
        recent_metrics=recent_metrics,
        holding_metrics=holding_metrics,
    )
    return (
        {
            "symbol": symbol,
            "detail": detail,
            "source": detail.get("detail_source", "live_rest"),
            "generated_at": generated_at,
        },
        200,
    )


async def _fetch_live_ticker_24h(symbol: str, base_url: str) -> Dict[str, Any]:
    payload = await fetch_json(
        f"{base_url.rstrip('/')}/fapi/v1/ticker/24hr",
        params={"symbol": symbol.upper()},
        timeout_seconds=8,
    )
    if not isinstance(payload, dict):
        return {}
    return {
        "symbol": str(payload.get("symbol", "")).upper(),
        "price": _safe_float(payload.get("lastPrice")),
        "price_change_24h": _safe_float(payload.get("priceChangePercent")),
        "high_price_24h": _safe_float(payload.get("highPrice")),
        "low_price_24h": _safe_float(payload.get("lowPrice")),
        "quote_volume_24h": _safe_float(payload.get("quoteVolume")),
    }


def _build_live_unavailable_detail(
    symbol: str,
    context_detail: Dict[str, Any] | None,
    history_rows: List[Dict[str, Any]],
) -> Dict[str, Any]:
    detail = _empty_live_detail(symbol, history_rows)
    if context_detail:
        detail.update(context_detail)
    detail["detail_source"] = "live_unavailable"
    detail["detail_generated_at"] = ""
    return detail


async def _fetch_live_holding_metrics(symbol: str, base_url: str) -> Dict[str, Any]:
    base = base_url.rstrip("/")
    oi_hist, ls_hist, taker_hist, premium_rows = await asyncio.gather(
        fetch_json(
            f"{base}/futures/data/openInterestHist",
            params={"symbol": symbol.upper(), "period": "15m", "limit": "2"},
            timeout_seconds=8,
        ),
        fetch_json(
            f"{base}/futures/data/globalLongShortAccountRatio",
            params={"symbol": symbol.upper(), "period": "15m", "limit": "2"},
            timeout_seconds=8,
        ),
        fetch_json(
            f"{base}/futures/data/takerlongshortRatio",
            params={"symbol": symbol.upper(), "period": "15m", "limit": "2"},
            timeout_seconds=8,
        ),
        fetch_json(
            f"{base}/fapi/v1/premiumIndex",
            params={"symbol": symbol.upper()},
            timeout_seconds=8,
        ),
    )
    return {
        "oi_change_pct": _calc_oi_change_pct(oi_hist if isinstance(oi_hist, list) else []),
        "long_short_ratio": _extract_latest_float(
            ls_hist if isinstance(ls_hist, list) else [],
            "longShortRatio",
            None,
        ),
        "large_order_net_inflow": _calc_net_inflow(
            taker_hist if isinstance(taker_hist, list) else [],
        ),
        "funding_rate": _safe_float(
            premium_rows.get("lastFundingRate") if isinstance(premium_rows, dict) else None
        ),
    }


def _merge_live_symbol_detail(
    *,
    symbol: str,
    context_detail: Dict[str, Any] | None,
    history_rows: List[Dict[str, Any]],
    generated_at: str,
    ticker: Dict[str, Any],
    recent_metrics: Dict[str, Any],
    holding_metrics: Dict[str, Any],
) -> Dict[str, Any]:
    detail = _empty_live_detail(symbol, history_rows)
    if context_detail:
        detail.update(context_detail)

    detail.update(
        {
            "symbol": symbol,
            "price": ticker.get("price"),
            "price_change_24h": ticker.get("price_change_24h"),
            "high_price_24h": ticker.get("high_price_24h"),
            "low_price_24h": ticker.get("low_price_24h"),
            "price_change_5m": recent_metrics.get("price_change_5m"),
            "price_change_15m": recent_metrics.get("price_change_15m"),
            "price_change_1h": recent_metrics.get("price_change_1h"),
            "recent_volume_ratio": recent_metrics.get("recent_volume_ratio"),
            "pullback_from_1h_high_pct": recent_metrics.get("pullback_from_1h_high_pct"),
            "rebound_from_1h_low_pct": recent_metrics.get("rebound_from_1h_low_pct"),
            "range_position_1h_pct": recent_metrics.get("range_position_1h_pct"),
            "last_candle_close_position_pct": recent_metrics.get("last_candle_close_position_pct"),
            "oi_change_pct": holding_metrics.get("oi_change_pct"),
            "large_order_net_inflow": holding_metrics.get("large_order_net_inflow"),
            "long_short_ratio": holding_metrics.get("long_short_ratio"),
            "funding_rate": holding_metrics.get("funding_rate"),
            "detail_source": "live_rest",
            "detail_generated_at": generated_at,
        }
    )
    return detail


def _empty_live_detail(symbol: str, history_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "symbol": symbol,
        "price": None,
        "price_change_24h": None,
        "high_price_24h": None,
        "low_price_24h": None,
        "pullback_from_high_pct": None,
        "range_position_pct": None,
        "score_delta": None,
        "heat_delta": None,
        "oi_delta": None,
        "heat_score": None,
        "resonance_score": None,
        "score": {
            "volume": None,
            "oi": None,
            "social": None,
            "turnover": None,
            "momentum": None,
            "market_cap": None,
            "intraday_position": None,
            "sentiment": None,
            "final": None,
        },
        "decision": "Watch",
        "decision_text": "观察",
        "tags": [],
        "insight": "仅显示实时市场细节；未混入历史快照。",
        "risk_note": "实时数据缺失时直接留空，避免旧数据误导。",
        "analysis_source": "live",
        "analysis_model": "",
        "trade_signal": False,
        "signal_side": "",
        "signal_trigger": "",
        "signal_invalidation": "",
        "signal_risk_plan": "",
        "keywords": [],
        "source_breakdown": {},
        "volume_zscore": None,
        "oi_change_pct": None,
        "large_order_net_inflow": None,
        "long_short_ratio": None,
        "funding_rate": None,
        "price_change_5m": None,
        "price_change_15m": None,
        "price_change_1h": None,
        "pullback_from_1h_high_pct": None,
        "rebound_from_1h_low_pct": None,
        "recent_volume_ratio": None,
        "range_position_1h_pct": None,
        "last_candle_close_position_pct": None,
        "history": symbol_history(symbol, history_rows, limit=20),
    }


async def _load_position_for_analysis(
    config: ScannerConfig,
    symbol: str,
) -> Dict[str, Any] | None:
    try:
        if config.execution.is_ready:
            summary = await load_execution_state_summary_live(
                state_file=config.execution.state_file,
                config=config.execution,
                page=1,
                page_size=200,
            )
        else:
            summary = load_execution_state_summary(
                state_file=config.execution.state_file,
                page=1,
                page_size=200,
            )
    except Exception:
        return None
    for item in summary.get("positions") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("symbol", "")).upper() == symbol:
            return item
    return None


async def _build_execution_analysis(
    *,
    detail: Dict[str, Any],
    position: Dict[str, Any] | None,
    ai_config: Any,
) -> Dict[str, Any]:
    fallback = _fallback_execution_analysis(detail=detail, position=position)
    if not ai_config or not getattr(ai_config, "is_ready", False):
        return fallback
    try:
        ai_result = await _request_execution_analysis_ai(
            detail=detail,
            position=position,
            ai_config=ai_config,
            fallback=fallback,
        )
        return ai_result
    except Exception:
        return fallback


def _fallback_execution_analysis(
    *,
    detail: Dict[str, Any],
    position: Dict[str, Any] | None,
) -> Dict[str, Any]:
    price_15m = _safe_float(detail.get("price_change_15m"))
    price_1h = _safe_float(detail.get("price_change_1h"))
    oi_change = _safe_float(detail.get("oi_change_pct"))
    net_inflow = _safe_float(detail.get("large_order_net_inflow"))
    funding_rate = _safe_float(detail.get("funding_rate"))
    rebound = _safe_float(detail.get("rebound_from_1h_low_pct"))
    pullback = _safe_float(detail.get("pullback_from_1h_high_pct"))
    side = str(position.get("decision", detail.get("decision", "Watch"))) if isinstance(position, dict) else str(detail.get("decision", "Watch"))
    entry_price = _safe_float(position.get("entry_price")) if isinstance(position, dict) else 0.0
    current_price = _safe_float(detail.get("price"))
    if current_price <= 0 and isinstance(position, dict):
        current_price = _safe_float(position.get("mark_price"))
    pnl_pct = _position_side_pnl_pct(side, entry_price, current_price)
    trail_active = bool(position.get("trail_active")) if isinstance(position, dict) else False
    tp1_hit = bool(position.get("tp1_hit")) if isinstance(position, dict) else False

    reasons: List[str] = []
    action = "watch"
    summary = "等待更多确认，暂不扩大动作。"
    action_hint = "维持当前计划，盯 15m 动量和 OI 是否同步转弱。"

    if side == "Long":
        if price_15m > 0 and price_1h > 0 and oi_change >= 0 and net_inflow >= 0:
            action = "hold"
            summary = "结构仍偏强，仓位可以继续拿。"
            action_hint = "不追高加仓，优先让已有止盈和移动止损继续工作。"
            reasons = [
                "15m 与 1h 仍在同向发力",
                "OI 没有明显流失",
                "大单净流未转负",
            ]
        elif price_15m < 0 and oi_change < 0 and net_inflow < 0:
            action = "defend"
            summary = "短线转弱已成型，当前更适合防守。"
            action_hint = "优先看止损保护是否需要上移，不建议继续加仓。"
            reasons = [
                "15m 动量已经转负",
                "OI 同步回落",
                "大单净流转弱",
            ]
        elif pnl_pct > 6 and price_15m < 0 and oi_change <= 0:
            action = "trim"
            summary = "利润已在手，动能开始松，适合保守处理。"
            action_hint = "更适合守利润，不适合继续追仓。"
            reasons = [
                "当前已有浮盈缓冲",
                "15m 动量放缓",
                "OI 没继续配合",
            ]
        else:
            reasons = [
                "短线方向还不够一致",
                "OI 与价格未形成明确共振",
                "更适合等下一轮确认",
            ]
    elif side == "Short":
        if price_15m < 0 and price_1h < 0 and oi_change >= 0 and net_inflow <= 0:
            action = "hold"
            summary = "空头结构仍完整，可以继续按计划持有。"
            action_hint = "不急着补仓，优先让原有保护单继续执行。"
            reasons = [
                "15m 与 1h 仍偏空",
                "OI 未见衰减",
                "大单没有回补多头",
            ]
        elif price_15m > 0 and oi_change < 0 and net_inflow > 0:
            action = "defend"
            summary = "空头节奏被打断，先防守更稳。"
            action_hint = "不建议继续加空，优先确认保护位是否足够。"
            reasons = [
                "15m 已经反抽",
                "OI 没继续支持空头",
                "大单净流开始转多",
            ]
        else:
            reasons = [
                "空头优势没有完全丢，但也不够干净",
                "先观察 15m 是否继续反抽",
                "等 OI 和净流给出一致方向",
            ]
    else:
        reasons = [
            "当前没有明确方向偏置",
            "更适合继续观察实时盘口",
            "等待下一个结构确认",
        ]

    if trail_active and action in {"hold", "watch"}:
        reasons.append("移动止损已启动，回撤保护已经在工作")
    elif tp1_hit and action in {"hold", "watch"}:
        reasons.append("第一阶段止盈已完成，仓位风险已较开仓时下降")

    if funding_rate > 0.003 and side == "Long":
        reasons.append("资金费率偏高，继续上冲时要防拥挤")
    if pullback > 8:
        reasons.append("距离 1h 高点已有明显回撤，追单性价比下降")
    elif rebound > 6 and side == "Short":
        reasons.append("低位反弹幅度已经放大，空头容错降低")

    return {
        "status": action,
        "summary": summary,
        "reasons": reasons[:3],
        "action_hint": action_hint,
        "source": "rules",
        "model": "",
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


async def _request_execution_analysis_ai(
    *,
    detail: Dict[str, Any],
    position: Dict[str, Any] | None,
    ai_config: Any,
    fallback: Dict[str, Any],
) -> Dict[str, Any]:
    payload = {
        "model": ai_config.model,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是合约持仓诊断助手。"
                    "只基于提供的实时市场快照和持仓信息，输出 JSON。"
                    "禁止复述模板话，禁止给出不确定废话。"
                    "JSON 必须包含 status, summary, reasons, action_hint。"
                    "status 只能是 hold, watch, defend, trim。"
                    "summary 一句话。reasons 最多 3 条。action_hint 一句话。"
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "position": {
                            "symbol": detail.get("symbol"),
                            "side": position.get("decision") if isinstance(position, dict) else detail.get("decision"),
                            "entry_price": position.get("entry_price") if isinstance(position, dict) else None,
                            "current_price": detail.get("price"),
                            "peak_price": position.get("peak_price") if isinstance(position, dict) else None,
                            "opened_at": position.get("opened_at") if isinstance(position, dict) else None,
                            "tp1_hit": position.get("tp1_hit") if isinstance(position, dict) else None,
                            "tp2_hit": position.get("tp2_hit") if isinstance(position, dict) else None,
                            "trail_active": position.get("trail_active") if isinstance(position, dict) else None,
                            "reduced_pct_total": position.get("reduced_pct_total") if isinstance(position, dict) else None,
                        },
                        "market_snapshot": {
                            "price_change_15m": detail.get("price_change_15m"),
                            "price_change_1h": detail.get("price_change_1h"),
                            "price_change_24h": detail.get("price_change_24h"),
                            "oi_change_pct": detail.get("oi_change_pct"),
                            "large_order_net_inflow": detail.get("large_order_net_inflow"),
                            "funding_rate": detail.get("funding_rate"),
                            "heat_score": detail.get("heat_score"),
                            "pullback_from_1h_high_pct": detail.get("pullback_from_1h_high_pct"),
                            "rebound_from_1h_low_pct": detail.get("rebound_from_1h_low_pct"),
                            "tags": detail.get("tags"),
                        },
                    },
                    ensure_ascii=False,
                ),
            },
        ],
    }
    headers = {
        "Authorization": f"Bearer {ai_config.api_key}",
        "Content-Type": "application/json",
    }
    timeout = aiohttp.ClientTimeout(total=ai_config.timeout_seconds)
    url = f"{ai_config.base_url}/chat/completions"
    async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
        async with session.post(url, headers=headers, json=payload) as response:
            body = await response.text()
            if response.status >= 400:
                raise RuntimeError(f"AI HTTP {response.status}: {body[:300]}")
    raw = json.loads(body)
    content = raw["choices"][0]["message"]["content"]
    decoded = json.loads(content)
    status = str(decoded.get("status", fallback["status"])).strip().lower()
    if status not in {"hold", "watch", "defend", "trim"}:
        status = fallback["status"]
    reasons = decoded.get("reasons")
    if not isinstance(reasons, list):
        reasons = fallback["reasons"]
    reasons = [str(item).strip() for item in reasons if str(item).strip()][:3] or fallback["reasons"]
    return {
        "status": status,
        "summary": str(decoded.get("summary") or fallback["summary"]).strip(),
        "reasons": reasons,
        "action_hint": str(decoded.get("action_hint") or fallback["action_hint"]).strip(),
        "source": "ai",
        "model": ai_config.model,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def _position_side_pnl_pct(side: str, entry_price: float, current_price: float) -> float:
    if entry_price <= 0 or current_price <= 0:
        return 0.0
    if side == "Short":
        return ((entry_price - current_price) / entry_price) * 100.0
    return ((current_price - entry_price) / entry_price) * 100.0


async def handle_execution_close(request: web.Request) -> web.Response:
    _enforce_origin(request)
    config: ScannerConfig = request.app["config"]
    state_file = os.environ.get(
        "YAOBI_EXECUTION_STATE_FILE",
        "logs/execution_state.json",
    )
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    symbol = str((payload or {}).get("symbol", "")).upper().strip()
    price_raw = (payload or {}).get("price")
    try:
        current_price = float(price_raw) if price_raw is not None else None
    except (TypeError, ValueError):
        current_price = None

    if not symbol:
        raise web.HTTPBadRequest(text="缺少 symbol")

    remote = request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or (request.remote or "")
    agent = request.headers.get("User-Agent", "").strip()
    reason = f"manual_close:{remote or 'unknown'}:{agent[:48] or 'unknown'}"
    result = await manual_close_position(
        state_file=state_file,
        config=config.execution,
        symbol=symbol,
        reason=reason,
        current_price=current_price,
    )
    if not result.get("ok"):
        return web.json_response(result, status=400)

    request.app["execution_summary_cache_map"] = {}
    return web.json_response(result)


async def handle_majors_ws(request: web.Request) -> web.StreamResponse:
    _enforce_origin(request)
    client_ip = _client_ip(request)
    _reserve_ws_slot(request.app, client_ip)
    ws = web.WebSocketResponse(heartbeat=20)
    try:
        await ws.prepare(request)

        try:
            initial_items = await request.app["scan_service"].get_major_quotes(force=True)
            await ws.send_json({"items": initial_items})
        except Exception as exc:
            await ws.send_json({"items": [], "error": str(exc) or exc.__class__.__name__})

        relay_task = asyncio.create_task(_relay_major_quotes(request.app, ws))
        try:
            async for message in ws:
                if message.type == web.WSMsgType.ERROR:
                    break
        finally:
            relay_task.cancel()
            try:
                await relay_task
            except asyncio.CancelledError:
                pass
    finally:
        _release_ws_slot(request.app, client_ip)

    return ws


async def _relay_major_quotes(app: web.Application, ws: web.WebSocketResponse) -> None:
    service: WebScanService = app["scan_service"]
    while not ws.closed:
        items = await service.get_major_quotes(force=True)
        if ws.closed:
            return
        await ws.send_json({"items": items, "health": service.majors_health_snapshot()})
        await asyncio.sleep(2)


async def handle_index(request: web.Request) -> web.FileResponse:
    static_dir = Path(__file__).resolve().parent.parent / "web"
    response = web.FileResponse(static_dir / "index.html")
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


async def _start_background_tasks(app: web.Application) -> None:
    config: ScannerConfig = app["config"]
    notifier: TelegramNotifier | None = None
    if config.telegram.is_ready:
        try:
            notifier = TelegramNotifier(config.telegram)
        except Exception:
            notifier = None
    app["majors_alert_notifier"] = notifier
    app["majors_probe_task"] = asyncio.create_task(_majors_probe_loop(app))
    app["majors_watchdog_task"] = asyncio.create_task(_majors_watchdog_loop(app))


async def _stop_background_tasks(app: web.Application) -> None:
    for key in ("majors_probe_task", "majors_watchdog_task"):
        task = app.get(key)
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
    notifier: TelegramNotifier | None = app.get("majors_alert_notifier")
    if notifier is not None:
        try:
            await notifier.close()
        except Exception:
            pass


async def _majors_probe_loop(app: web.Application) -> None:
    service: WebScanService = app["scan_service"]
    health = service._majors_health
    poll_seconds = max(
        1.0,
        min(10.0, float(os.environ.get("YAOBI_MAJORS_REST_POLL_SECONDS", "2.0"))),
    )
    while True:
        try:
            items = await fetch_binance_major_quotes()
            now = datetime.now(timezone.utc)
            health["status"] = "online"
            health["source"] = "rest"
            health["last_tick_at"] = now.isoformat()
            health["last_tick_age_seconds"] = 0
            health["tick_count"] = int(health.get("tick_count", 0)) + 1
            health["last_error"] = ""
            service._majors_cache = items
            service._majors_cache_monotonic = asyncio.get_running_loop().time()
            await asyncio.sleep(poll_seconds)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            health["status"] = "error"
            health["last_error"] = str(exc) or exc.__class__.__name__
            await asyncio.sleep(2)


async def _majors_watchdog_loop(app: web.Application) -> None:
    service: WebScanService = app["scan_service"]
    health = service._majors_health
    notifier: TelegramNotifier | None = app.get("majors_alert_notifier")
    stale_threshold = max(
        10,
        int(os.environ.get("YAOBI_MAJORS_STALE_ALERT_SECONDS", "20")),
    )
    cooldown_seconds = max(
        60,
        int(os.environ.get("YAOBI_MAJORS_ALERT_COOLDOWN_SECONDS", "900")),
    )
    health["stale_threshold_seconds"] = stale_threshold

    while True:
        await asyncio.sleep(5)
        last_tick_at = str(health.get("last_tick_at") or "").strip()
        if not last_tick_at:
            continue
        try:
            last_tick_dt = datetime.fromisoformat(last_tick_at)
        except ValueError:
            continue
        if last_tick_dt.tzinfo is None:
            last_tick_dt = last_tick_dt.replace(tzinfo=timezone.utc)
        age_seconds = int((datetime.now(timezone.utc) - last_tick_dt).total_seconds())
        health["last_tick_age_seconds"] = max(0, age_seconds)

        if age_seconds >= stale_threshold:
            if health.get("status") != "stalled":
                health["status"] = "stalled"
                health["last_error"] = f"majors_rest_stalled_{age_seconds}s"
            if _should_send_majors_alert(health, cooldown_seconds):
                await _send_majors_alert(
                    notifier,
                    f"主流行情 REST 轮询异常：已 {age_seconds}s 未收到新数据。",
                )
                health["alert_sent_at"] = datetime.now(timezone.utc).isoformat()
        elif health.get("status") == "stalled":
            health["status"] = "online"
            health["last_recovery_at"] = datetime.now(timezone.utc).isoformat()
            await _send_majors_alert(
                notifier,
                "主流行情 REST 轮询已恢复：重新收到新数据。",
            )


def _should_send_majors_alert(health: Dict[str, Any], cooldown_seconds: int) -> bool:
    alert_sent_at = str(health.get("alert_sent_at") or "").strip()
    if not alert_sent_at:
        return True
    try:
        sent_dt = datetime.fromisoformat(alert_sent_at)
    except ValueError:
        return True
    if sent_dt.tzinfo is None:
        sent_dt = sent_dt.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - sent_dt).total_seconds() >= cooldown_seconds


async def _send_majors_alert(notifier: TelegramNotifier | None, text: str) -> None:
    if notifier is None:
        return
    try:
        await notifier.send_text(text)
    except Exception:
        return


def _client_ip(request: web.Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return forwarded or (request.remote or "unknown")


def _normalized_origin(origin: str) -> str:
    return origin.rstrip("/").lower()


def _allowed_origins(request: web.Request) -> set[str]:
    configured = os.environ.get("YAOBI_ALLOWED_ORIGINS", "").strip()
    if configured:
        return {
            _normalized_origin(item.strip())
            for item in configured.split(",")
            if item.strip()
        }
    scheme = request.headers.get("X-Forwarded-Proto", request.scheme or "http").split(",")[0].strip()
    host = request.headers.get("X-Forwarded-Host", request.host or "").split(",")[0].strip()
    origins = set()
    if host:
        origins.add(_normalized_origin(f"{scheme}://{host}"))
    origins.add("http://127.0.0.1:8766")
    origins.add("http://localhost:8766")
    return origins


def _enforce_origin(request: web.Request) -> None:
    origin = _normalized_origin(request.headers.get("Origin", "").strip())
    if not origin:
        raise web.HTTPForbidden(text="Origin required")
    if origin not in _allowed_origins(request):
        raise web.HTTPForbidden(text="Origin not allowed")


def _reserve_ws_slot(app: web.Application, client_ip: str) -> None:
    max_total = max(1, int(os.environ.get("YAOBI_MAJORS_WS_MAX_TOTAL", "32")))
    max_per_ip = max(1, int(os.environ.get("YAOBI_MAJORS_WS_MAX_PER_IP", "6")))
    active_total = int(app["majors_ws_active_total"])
    active_by_ip: Dict[str, int] = app["majors_ws_active_by_ip"]
    current_ip = int(active_by_ip.get(client_ip, 0))
    if active_total >= max_total:
        raise web.HTTPTooManyRequests(text="WS total connection limit reached")
    if current_ip >= max_per_ip:
        raise web.HTTPTooManyRequests(text="WS per-IP connection limit reached")
    app["majors_ws_active_total"] = active_total + 1
    active_by_ip[client_ip] = current_ip + 1


def _release_ws_slot(app: web.Application, client_ip: str) -> None:
    active_total = max(0, int(app["majors_ws_active_total"]) - 1)
    active_by_ip: Dict[str, int] = app["majors_ws_active_by_ip"]
    current_ip = max(0, int(active_by_ip.get(client_ip, 0)) - 1)
    app["majors_ws_active_total"] = active_total
    if current_ip <= 0:
        active_by_ip.pop(client_ip, None)
    else:
        active_by_ip[client_ip] = current_ip


def serialize_scan_result(
    result: ScanResult,
    history_rows: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    generated_local = result.generated_at.astimezone()
    rows = history_rows or []
    generated_at = result.generated_at.astimezone(timezone.utc).isoformat()
    signal_by_symbol = {
        signal.opportunity.token.symbol: signal
        for signal in build_trade_signals(result)
    }
    return {
        "generated_at": generated_at,
        "generated_at_text": generated_local.strftime("%H:%M:%S"),
        "candidate_count": result.candidate_count,
        "demon_count": result.demon_count,
        "trade_signal_count": len(signal_by_symbol),
        "execution": load_execution_state_summary(
            os.environ.get(
                "YAOBI_EXECUTION_STATE_FILE",
                "logs/execution_state.json",
            )
        ),
        "signal_runtime": load_runtime_status(),
        "opportunities": [
            serialize_opportunity(
                opportunity,
                rows,
                generated_at,
                signal_by_symbol.get(opportunity.token.symbol),
            )
            for opportunity in result.opportunities
        ],
    }


def serialize_scan_fallback(
    history_rows: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    local_now = now.astimezone()
    rows = history_rows or load_scan_history(limit=200)
    runtime = load_runtime_status()
    latest_row = rows[-1] if rows else {}
    latest_opportunities = (
        latest_row.get("opportunities", []) if isinstance(latest_row, dict) else []
    )

    if latest_opportunities:
        generated_at = str(latest_row.get("generated_at") or now.isoformat())
        generated_at_text_raw = str(latest_row.get("generated_at_text") or "")
        generated_at_text = (
            generated_at_text_raw.split(" ")[-1]
            if " " in generated_at_text_raw
            else generated_at_text_raw[-8:] or local_now.strftime("%H:%M:%S")
        )
        opportunities = [
            _history_item_to_opportunity_payload(item, rows, generated_at)
            for item in latest_opportunities
        ]
    else:
        generated_at = now.isoformat()
        generated_at_text = local_now.strftime("%H:%M:%S")
        opportunities = []

    last_result = runtime.get("last_result", {}) if isinstance(runtime, dict) else {}
    return {
        "generated_at": generated_at,
        "generated_at_text": generated_at_text,
        "candidate_count": int(
            latest_row.get("candidate_count", 0) if isinstance(latest_row, dict) else 0
        )
        or int(last_result.get("candidate_count", 0) or 0),
        "demon_count": int(
            latest_row.get("demon_count", 0) if isinstance(latest_row, dict) else 0
        )
        or int(last_result.get("demon_count", 0) or 0),
        "trade_signal_count": int(last_result.get("trade_signal_count", 0) or 0),
        "execution": load_execution_state_summary(
            os.environ.get(
                "YAOBI_EXECUTION_STATE_FILE",
                "logs/execution_state.json",
            )
        ),
        "signal_runtime": runtime,
        "opportunities": opportunities,
    }


def _history_item_to_opportunity_payload(
    item: Dict[str, Any],
    history_rows: List[Dict[str, Any]],
    current_generated_at: str,
) -> Dict[str, Any]:
    symbol = str(item.get("symbol", "")).upper()
    previous = previous_opportunity(symbol, history_rows, current_generated_at)

    score_final = _nested_float(item, ("score", "final"))
    heat_score = _safe_float(item.get("heat_score"))
    oi_change_pct = _safe_float(item.get("oi_change_pct"))
    prev_score = _nested_float(previous, ("score", "final")) if previous else None
    prev_heat = _safe_float(previous.get("heat_score")) if previous else None
    prev_oi = _safe_float(previous.get("oi_change_pct")) if previous else None

    decision_value = str(item.get("decision") or "Watch")
    decision_value = decision_value if decision_value in {"Long", "Short", "Watch"} else "Watch"

    score_payload = _history_score_payload(item)

    return {
        "symbol": symbol,
        "price": _safe_float(item.get("price")),
        "price_change_24h": _safe_float(item.get("price_change_24h")),
        "high_price_24h": _safe_float(item.get("high_price_24h")),
        "low_price_24h": _safe_float(item.get("low_price_24h")),
        "pullback_from_high_pct": _safe_float(item.get("pullback_from_high_pct")),
        "range_position_pct": _safe_float(item.get("range_position_pct", 50.0)),
        "score_delta": _delta(score_final, prev_score),
        "heat_delta": _delta(heat_score, prev_heat),
        "oi_delta": _delta(oi_change_pct, prev_oi),
        "heat_score": heat_score,
        "resonance_score": _safe_float(item.get("resonance_score")),
        "score": {
            "volume": score_payload["volume"],
            "oi": score_payload["oi"],
            "social": score_payload["social"],
            "turnover": score_payload["turnover"],
            "momentum": score_payload["momentum"],
            "market_cap": score_payload["market_cap"],
            "intraday_position": score_payload["intraday_position"],
            "sentiment": score_payload["sentiment"],
            "final": score_final,
        },
        "decision": decision_value,
        "decision_text": {
            "Long": "做多",
            "Short": "做空",
            "Watch": "观察",
        }.get(decision_value, "观察"),
        "tags": item.get("tags", []),
        "insight": item.get("insight") or "独立扫描进程已返回最新结果，等待下一轮刷新。",
        "risk_note": item.get("risk_note") or "按当前盘口和合约数据观察，不满足开仓条件时不会推送。",
        "analysis_source": item.get("analysis_source", "rules"),
        "analysis_model": item.get("analysis_model", ""),
        "trade_signal": False,
        "signal_side": "",
        "signal_trigger": "",
        "signal_invalidation": "",
        "signal_risk_plan": "",
        "keywords": item.get("keywords", []),
        "source_breakdown": item.get("source_breakdown", {}),
        "volume_zscore": _safe_float(item.get("volume_zscore")),
        "oi_change_pct": oi_change_pct,
        "large_order_net_inflow": _safe_float(item.get("large_order_net_inflow")),
        "long_short_ratio": _safe_float(item.get("long_short_ratio")),
        "funding_rate": _safe_float(item.get("funding_rate")),
        "price_change_5m": _safe_float(item.get("price_change_5m")),
        "price_change_15m": _safe_float(item.get("price_change_15m")),
        "price_change_1h": _safe_float(item.get("price_change_1h")),
        "pullback_from_1h_high_pct": _safe_float(item.get("pullback_from_1h_high_pct")),
        "rebound_from_1h_low_pct": _safe_float(item.get("rebound_from_1h_low_pct")),
        "recent_volume_ratio": _safe_float(item.get("recent_volume_ratio")),
        "range_position_1h_pct": _safe_float(item.get("range_position_1h_pct", 50.0)),
        "last_candle_close_position_pct": _safe_float(
            item.get("last_candle_close_position_pct")
        ),
        "history": symbol_history(symbol, history_rows, limit=20),
    }


def serialize_opportunity(
    opportunity: Opportunity,
    history_rows: List[Dict[str, Any]],
    current_generated_at: str,
    trade_signal: Optional[TradeSignal] = None,
) -> Dict[str, Any]:
    token = opportunity.token
    reasoning = opportunity.reasoning
    previous = previous_opportunity(
        token.symbol,
        history_rows,
        current_generated_at,
    )

    prev_score = _nested_float(previous, ("score", "final")) if previous else None
    prev_heat = _safe_float(previous.get("heat_score")) if previous else None
    prev_oi = _safe_float(previous.get("oi_change_pct")) if previous else None

    score_delta = _delta(token.score.final_score, prev_score)
    heat_delta = _delta(token.sentiment.heat_score, prev_heat)
    oi_delta = _delta(token.holding.oi_change_pct, prev_oi)

    return {
        "symbol": token.symbol,
        "price": token.ticker.price,
        "price_change_24h": token.ticker.price_change_24h,
        "high_price_24h": token.ticker.high_price_24h,
        "low_price_24h": token.ticker.low_price_24h,
        "pullback_from_high_pct": _pullback_from_high_pct(opportunity),
        "range_position_pct": _range_position_pct(opportunity),
        "score_delta": score_delta,
        "heat_delta": heat_delta,
        "oi_delta": oi_delta,
        "heat_score": token.sentiment.heat_score,
        "resonance_score": token.sentiment.resonance_score,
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
        "decision": reasoning.decision.value,
        "decision_text": {
            "Long": "做多",
            "Short": "做空",
            "Watch": "观察",
        }.get(reasoning.decision.value, "观察"),
        "tags": [tag.value for tag in reasoning.tags],
        "insight": reasoning.insight,
        "risk_note": reasoning.risk_note,
        "analysis_source": reasoning.analysis_source,
        "analysis_model": reasoning.analysis_model,
        "trade_signal": trade_signal is not None,
        "signal_side": trade_signal.side.value if trade_signal else "",
        "signal_trigger": trade_signal.trigger if trade_signal else "",
        "signal_invalidation": trade_signal.invalidation if trade_signal else "",
        "signal_risk_plan": trade_signal.risk_plan if trade_signal else "",
        "keywords": token.sentiment.keywords,
        "source_breakdown": token.sentiment.source_breakdown,
        # 核心行情字段
        "volume_zscore": token.ticker.volume_zscore,
        "oi_change_pct": token.holding.oi_change_pct,
        "large_order_net_inflow": token.holding.large_order_net_inflow,
        "long_short_ratio": token.holding.long_short_ratio,
        "funding_rate": token.holding.funding_rate,
        "price_change_5m": token.ticker.price_change_5m,
        "price_change_15m": token.ticker.price_change_15m,
        "price_change_1h": token.ticker.price_change_1h,
        "pullback_from_1h_high_pct": token.ticker.pullback_from_1h_high_pct,
        "rebound_from_1h_low_pct": token.ticker.rebound_from_1h_low_pct,
        "recent_volume_ratio": token.ticker.recent_volume_ratio,
        "range_position_1h_pct": token.ticker.range_position_1h_pct,
        "last_candle_close_position_pct": token.ticker.last_candle_close_position_pct,
        "history": symbol_history(token.symbol, history_rows, limit=20),
    }


def _pullback_from_high_pct(opportunity: Opportunity) -> float:
    ticker = opportunity.token.ticker
    if ticker.high_price_24h <= 0:
        return 0.0
    value = (ticker.high_price_24h - ticker.price) / ticker.high_price_24h * 100
    return max(0.0, min(100.0, value))


def _range_position_pct(opportunity: Opportunity) -> float:
    ticker = opportunity.token.ticker
    price_range = ticker.high_price_24h - ticker.low_price_24h
    if price_range <= 0:
        return 50.0
    value = (ticker.price - ticker.low_price_24h) / price_range * 100
    return max(0.0, min(100.0, value))


def _safe_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _extract_latest_float(
    rows: List[Dict[str, Any]],
    field: str,
    default: float | None = 0.0,
) -> float | None:
    if not rows:
        return default
    try:
        return float(rows[-1].get(field, default))
    except (TypeError, ValueError, AttributeError):
        return default


def _calc_oi_change_pct(rows: List[Dict[str, Any]]) -> float | None:
    if len(rows) < 2:
        return None
    prev_value = _safe_float(rows[0].get("sumOpenInterestValue"))
    last_value = _safe_float(rows[-1].get("sumOpenInterestValue"))
    if prev_value <= 0:
        return None
    return round(((last_value - prev_value) / prev_value) * 100.0, 2)


def _calc_net_inflow(rows: List[Dict[str, Any]]) -> float | None:
    if not rows:
        return None
    buy_vol = _extract_latest_float(rows, "buyVol", None)
    sell_vol = _extract_latest_float(rows, "sellVol", None)
    if buy_vol is None or sell_vol is None:
        return None
    return round(buy_vol - sell_vol, 2)


def _nested_float(row: Dict[str, Any], path: tuple[str, ...]) -> float:
    value: Any = row
    for key in path:
        if not isinstance(value, dict):
            return 0.0
        value = value.get(key)
    return _safe_float(value)


def _delta(current: float, previous: float | None) -> float:
    if previous is None:
        return 0.0
    return round(current - previous, 2)


def _history_score_payload(item: Dict[str, Any]) -> Dict[str, float]:
    score = item.get("score")
    score_map = score if isinstance(score, dict) else {}
    turnover = _safe_float(score_map.get("turnover")) or _safe_float(score_map.get("volume"))
    momentum = _safe_float(score_map.get("momentum"))
    if momentum <= 0:
        momentum = _fallback_momentum_score(item)
    market_cap = _safe_float(score_map.get("market_cap"))
    if market_cap <= 0:
        market_cap = _fallback_market_cap_score(item)
    intraday_position = _safe_float(score_map.get("intraday_position"))
    if intraday_position <= 0:
        intraday_position = _fallback_intraday_position_score(item)
    sentiment = _safe_float(score_map.get("sentiment"))
    if sentiment <= 0:
        sentiment = _fallback_sentiment_score(item)

    return {
        "volume": _safe_float(score_map.get("volume")),
        "oi": _safe_float(score_map.get("oi")),
        "social": _safe_float(score_map.get("social")),
        "turnover": turnover,
        "momentum": momentum,
        "market_cap": market_cap,
        "intraday_position": intraday_position,
        "sentiment": sentiment,
    }


def _fallback_momentum_score(item: Dict[str, Any]) -> float:
    change_24h = _safe_float(item.get("price_change_24h"))
    if change_24h < -10:
        base = 5.0
    elif change_24h < 0:
        base = 35.0 + (change_24h + 10.0) * 4.0
    elif change_24h <= 30:
        base = 100.0 - min(45.0, abs(change_24h - 12.0) * 2.8)
    elif change_24h <= 60:
        base = 56.0 - (change_24h - 30.0) * 1.4
    else:
        base = 14.0 - (change_24h - 60.0) * 0.4

    acceleration = (
        _clamp(50.0 + _safe_float(item.get("price_change_5m")) * 4.5) * 0.2
        + _clamp(50.0 + _safe_float(item.get("price_change_15m")) * 3.5) * 0.2
        + _clamp(50.0 + _safe_float(item.get("price_change_1h")) * 2.0) * 0.1
    )
    return round(_clamp(base * 0.5 + acceleration), 2)


def _fallback_market_cap_score(item: Dict[str, Any]) -> float:
    quote_volume = max(1.0, _safe_float(item.get("quote_volume_24h")))
    log_volume = math.log10(quote_volume)
    center = math.log10(80_000_000.0)
    sigma = 0.72
    bell = math.exp(-((log_volume - center) ** 2) / (2 * sigma * sigma))
    score = 25.0 + 75.0 * bell
    if quote_volume < 5_000_000:
        score *= 0.55
    elif quote_volume > 1_200_000_000:
        score *= 0.58
    return round(_clamp(score), 2)


def _fallback_intraday_position_score(item: Dict[str, Any]) -> float:
    range_position = _safe_float(item.get("range_position_1h_pct"))
    close_position = _safe_float(item.get("last_candle_close_position_pct"))

    if range_position <= 0:
        high = _safe_float(item.get("high_price_24h"))
        low = _safe_float(item.get("low_price_24h"))
        price = _safe_float(item.get("price"))
        span = high - low
        if span > 0:
            range_position = _clamp((price - low) / span * 100.0)
        else:
            range_position = 50.0
    if close_position <= 0:
        close_position = range_position

    score = range_position * 0.65 + close_position * 0.35
    pullback = _safe_float(item.get("pullback_from_1h_high_pct"))
    if pullback >= 18:
        score *= 0.6
    elif pullback >= 10:
        score *= 0.78
    return round(_clamp(score), 2)


def _fallback_sentiment_score(item: Dict[str, Any]) -> float:
    heat = _safe_float(item.get("heat_score"))
    resonance = _safe_float(item.get("resonance_score"))
    raw_keywords = item.get("keywords")
    keywords = {
        str(keyword).lower()
        for keyword in raw_keywords
        if isinstance(raw_keywords, list)
    }
    directional_bias = 0.0
    if {"#bullish", "#bsb", "#sentiment-boost", "#smart-money"} & keywords:
        directional_bias += 12.0
    if {"#neutral", "#fallback"} & keywords:
        directional_bias -= 10.0
    if {"#risk-off", "#bearish"} & keywords:
        directional_bias -= 14.0
    resonance_spread = (resonance - heat) * 1.4
    return round(_clamp(50.0 + resonance_spread + directional_bias), 2)


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def main() -> None:
    parser = argparse.ArgumentParser(prog="YAOBI_Web", description="Web Server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--env-file", default=".env")
    args = parser.parse_args()
    app = create_app(env_file=args.env_file)
    web.run_app(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()

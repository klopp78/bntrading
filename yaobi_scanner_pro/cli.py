from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from yaobi_scanner_pro.config import ScannerConfig
from yaobi_scanner_pro.exchange import build_market_provider
from yaobi_scanner_pro.execution import build_execution_engine
from yaobi_scanner_pro.notifier import build_notifier
from yaobi_scanner_pro.runtime_status import write_runtime_status
from yaobi_scanner_pro.scanner import YaobiScannerPro
from yaobi_scanner_pro.skills import build_skills_provider


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="YAOBI_Scanner_Pro",
        description="异步妖币监控系统",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="只扫描一次，适合测试和定时任务",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=None,
        help="覆盖扫描间隔，单位秒",
    )
    parser.add_argument(
        "--env-file",
        default=".env",
        help="配置文件路径",
    )
    return parser


def configure_logging() -> None:
    log_file = Path(os.environ.get("YAOBI_LOG_FILE", "logs/yaobi_scanner.log"))
    log_file.parent.mkdir(parents=True, exist_ok=True)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(sys.stderr),
        ],
    )


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    config = ScannerConfig.from_env(args.env_file)
    configure_logging()
    if args.interval is not None:
        config = ScannerConfig(
            skills_mode=config.skills_mode,
            market_mode=config.market_mode,
            scan_interval_seconds=args.interval,
            top_n=config.top_n,
            min_volume_zscore=config.min_volume_zscore,
            min_score=config.min_score,
            symbol_quote=config.symbol_quote,
            binance_ws_url=config.binance_ws_url,
            requests_per_minute=config.requests_per_minute,
            max_retries=config.max_retries,
            telegram=config.telegram,
            ai=config.ai,
            execution=config.execution,
        )

    scanner = YaobiScannerPro(
        config=config,
        market_provider=build_market_provider(
            mode=config.market_mode,
            ws_url=config.binance_ws_url,
            quote_asset=config.symbol_quote,
        ),
        skills_provider=build_skills_provider(config.skills_mode),
        notifier=build_notifier(config.telegram),
        execution_engine=build_execution_engine(config.execution),
    )

    try:
        write_runtime_status(
            {
                "process_type": "signal_scanner",
                "status": "starting",
                "started_at": datetime.now(timezone.utc).isoformat(),
                "pid": os.getpid(),
                "last_error": "",
            }
        )
        logging.getLogger(__name__).info(
            "Scanner starting: mode=%s market=%s interval=%ss telegram_ready=%s ai_ready=%s execution_ready=%s",
            config.skills_mode,
            config.market_mode,
            config.scan_interval_seconds,
            config.telegram.is_ready,
            config.ai.is_ready,
            config.execution.is_ready,
        )
        if args.once:
            asyncio.run(scanner.run_once())
        else:
            asyncio.run(scanner.run_forever())
    except KeyboardInterrupt:
        write_runtime_status({"status": "stopped"})
        print("Scanner stopped by user.")
    except Exception as exc:
        write_runtime_status(
            {
                "status": "error",
                "last_error": str(exc) or exc.__class__.__name__,
            }
        )
        print(f"Scanner failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

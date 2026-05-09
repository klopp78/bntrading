from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


def _load_dotenv(path: Path) -> None:
    """轻量读取 .env，避免强制依赖 python-dotenv。"""

    if not path.exists():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def _env_str(name: str, default: str) -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class TelegramConfig:
    """Telegram Bot 推送配置。"""

    enabled: bool
    bot_token: Optional[str]
    chat_id: Optional[str]

    @property
    def is_ready(self) -> bool:
        return bool(self.enabled and self.bot_token and self.chat_id)


@dataclass(frozen=True)
class AIConfig:
    """OpenAI-compatible model configuration."""

    enabled: bool
    base_url: str
    api_key: Optional[str]
    model: str
    timeout_seconds: int

    @property
    def is_ready(self) -> bool:
        return bool(self.enabled and self.base_url and self.api_key and self.model)


@dataclass(frozen=True)
class ExecutionConfig:
    """Binance 模拟/实盘执行配置。"""

    enabled: bool
    exchange: str
    environment: str
    use_test_order: bool
    api_key: Optional[str]
    api_secret: Optional[str]
    position_size_usdt: float
    leverage: int
    margin_type: str
    stop_loss_pct: float
    take_profit_pct: float
    max_open_positions: int
    symbol_cooldown_seconds: int
    recv_window_ms: int
    state_file: str

    @property
    def is_ready(self) -> bool:
        return bool(
            self.enabled
            and self.exchange == "binance_futures"
            and self.environment in {"demo", "testnet", "prod"}
            and self.api_key
            and self.api_secret
        )

    @property
    def base_url(self) -> str:
        if self.environment == "demo":
            return "https://demo-fapi.binance.com"
        if self.environment == "testnet":
            return "https://testnet.binancefuture.com"
        return "https://fapi.binance.com"


@dataclass(frozen=True)
class ScannerConfig:
    """系统运行参数。"""

    skills_mode: str
    market_mode: str
    scan_interval_seconds: int
    top_n: int
    min_volume_zscore: float
    min_score: float
    symbol_quote: str
    binance_ws_url: str
    requests_per_minute: int
    max_retries: int
    telegram: TelegramConfig
    ai: AIConfig
    execution: ExecutionConfig

    def __post_init__(self) -> None:
        if self.scan_interval_seconds < 1:
            raise ValueError("YAOBI_SCAN_INTERVAL_SECONDS must be at least 1")
        if not 1 <= self.top_n <= 20:
            raise ValueError("YAOBI_TOP_N must be between 1 and 20")
        if self.min_volume_zscore < 0:
            raise ValueError("YAOBI_MIN_VOLUME_ZSCORE must be non-negative")
        if not 0 <= self.min_score <= 100:
            raise ValueError("YAOBI_MIN_SCORE must be between 0 and 100")
        if not 1 <= self.requests_per_minute <= 1200:
            raise ValueError("YAOBI_REQUESTS_PER_MINUTE must be between 1 and 1200")
        if self.max_retries < 0:
            raise ValueError("YAOBI_MAX_RETRIES must be non-negative")
        if self.ai.timeout_seconds < 1:
            raise ValueError("YAOBI_AI_TIMEOUT_SECONDS must be at least 1")
        if self.execution.enabled:
            if self.execution.position_size_usdt <= 0:
                raise ValueError("YAOBI_EXECUTION_POSITION_SIZE_USDT must be positive")
            if not 1 <= self.execution.leverage <= 125:
                raise ValueError("YAOBI_EXECUTION_LEVERAGE must be between 1 and 125")
            if self.execution.margin_type not in {"ISOLATED", "CROSSED"}:
                raise ValueError(
                    "YAOBI_EXECUTION_MARGIN_TYPE must be ISOLATED or CROSSED"
                )
            if self.execution.stop_loss_pct <= 0:
                raise ValueError("YAOBI_EXECUTION_STOP_LOSS_PCT must be positive")
            if self.execution.take_profit_pct <= 0:
                raise ValueError("YAOBI_EXECUTION_TAKE_PROFIT_PCT must be positive")
            if self.execution.max_open_positions < 1:
                raise ValueError(
                    "YAOBI_EXECUTION_MAX_OPEN_POSITIONS must be at least 1"
                )
            if self.execution.symbol_cooldown_seconds < 0:
                raise ValueError(
                    "YAOBI_EXECUTION_SYMBOL_COOLDOWN_SECONDS must be non-negative"
                )
            if self.execution.recv_window_ms < 1:
                raise ValueError("YAOBI_EXECUTION_RECV_WINDOW_MS must be at least 1")

    @classmethod
    def from_env(cls, env_file: str = ".env") -> "ScannerConfig":
        _load_dotenv(Path(env_file))

        telegram = TelegramConfig(
            enabled=_env_bool("YAOBI_TELEGRAM_ENABLED", False),
            bot_token=os.environ.get("TELEGRAM_BOT_TOKEN"),
            chat_id=os.environ.get("TELEGRAM_CHAT_ID"),
        )
        ai = AIConfig(
            enabled=_env_bool("YAOBI_AI_ENABLED", False),
            base_url=_env_str("YAOBI_AI_BASE_URL", "").rstrip("/"),
            api_key=os.environ.get("YAOBI_AI_API_KEY"),
            model=_env_str("YAOBI_AI_MODEL", "gpt-5.4-mini"),
            timeout_seconds=_env_int("YAOBI_AI_TIMEOUT_SECONDS", 45),
        )
        execution = ExecutionConfig(
            enabled=_env_bool("YAOBI_EXECUTION_ENABLED", False),
            exchange=_env_str("YAOBI_EXECUTION_EXCHANGE", "binance_futures"),
            environment=_env_str(
                "YAOBI_EXECUTION_ENV",
                _env_str("BINANCE_API_ENV", "demo"),
            ).lower(),
            use_test_order=_env_bool("YAOBI_EXECUTION_USE_TEST_ORDER", True),
            api_key=os.environ.get("BINANCE_API_KEY"),
            api_secret=os.environ.get("BINANCE_SECRET_KEY"),
            position_size_usdt=_env_float("YAOBI_EXECUTION_POSITION_SIZE_USDT", 50.0),
            leverage=_env_int("YAOBI_EXECUTION_LEVERAGE", 3),
            margin_type=_env_str("YAOBI_EXECUTION_MARGIN_TYPE", "ISOLATED").upper(),
            stop_loss_pct=_env_float("YAOBI_EXECUTION_STOP_LOSS_PCT", 3.0),
            take_profit_pct=_env_float("YAOBI_EXECUTION_TAKE_PROFIT_PCT", 6.0),
            max_open_positions=_env_int("YAOBI_EXECUTION_MAX_OPEN_POSITIONS", 3),
            symbol_cooldown_seconds=_env_int(
                "YAOBI_EXECUTION_SYMBOL_COOLDOWN_SECONDS",
                3600,
            ),
            recv_window_ms=_env_int("YAOBI_EXECUTION_RECV_WINDOW_MS", 5000),
            state_file=_env_str(
                "YAOBI_EXECUTION_STATE_FILE",
                "logs/execution_state.json",
            ),
        )

        return cls(
            skills_mode=_env_str("YAOBI_SKILLS_MODE", "skills"),
            market_mode=_env_str("YAOBI_MARKET_MODE", "binance_rest"),
            scan_interval_seconds=_env_int("YAOBI_SCAN_INTERVAL_SECONDS", 60),
            top_n=_env_int("YAOBI_TOP_N", 8),
            min_volume_zscore=_env_float("YAOBI_MIN_VOLUME_ZSCORE", 2.5),
            min_score=_env_float("YAOBI_MIN_SCORE", 45.0),
            symbol_quote=_env_str("YAOBI_SYMBOL_QUOTE", "USDT"),
            binance_ws_url=_env_str(
                "YAOBI_BINANCE_WS_URL",
                "wss://fstream.binance.com/ws/!ticker@arr",
            ),
            requests_per_minute=_env_int("YAOBI_REQUESTS_PER_MINUTE", 90),
            max_retries=_env_int("YAOBI_MAX_RETRIES", 5),
            telegram=telegram,
            ai=ai,
            execution=execution,
        )

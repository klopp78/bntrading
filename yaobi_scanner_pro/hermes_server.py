from __future__ import annotations

import logging
import os
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from enum import Enum
from typing import Any, Awaitable, Callable

from fastmcp import FastMCP

from yaobi_scanner_pro.skills import (
    MockSemanticSkillsProvider,
    SemanticSkillsProvider,
    build_skills_provider,
)


logger = logging.getLogger(__name__)

mcp = FastMCP("yaobi-scanner-pro")
_provider = build_skills_provider(
    os.environ.get("YAOBI_SKILLS_MODE")
    or os.environ.get("YAOBISKILLSMODE")
    or "skills"
)
_fallback_provider = MockSemanticSkillsProvider()


@mcp.tool
async def get_market_sentiment() -> dict:
    """Return symbol sentiment and public attention proxy."""

    return await _call_provider(
        tool_name="get_market_sentiment",
        provider_call=lambda provider: provider.get_market_sentiment(),
        empty_data={},
    )


@mcp.tool
async def get_holding_analysis() -> dict:
    """Return OI, long/short, funding, and depth imbalance data."""

    return await _call_provider(
        tool_name="get_holding_analysis",
        provider_call=lambda provider: provider.get_holding_analysis(),
        empty_data={},
    )


@mcp.tool
async def get_alpha_signals() -> dict:
    """Return anomaly-screened symbols."""

    return await _call_provider(
        tool_name="get_alpha_signals",
        provider_call=lambda provider: provider.get_alpha_signals(),
        empty_data=[],
    )


async def _call_provider(
    tool_name: str,
    provider_call: Callable[[SemanticSkillsProvider], Awaitable[Any]],
    empty_data: Any,
) -> dict:
    try:
        data = await provider_call(_provider)
        return {
            "ok": True,
            "source": _provider.__class__.__name__,
            "data": _serialize(data),
        }
    except Exception as exc:
        logger.warning("%s failed, trying mock fallback: %s", tool_name, exc)
        try:
            fallback_data = await provider_call(_fallback_provider)
            return {
                "ok": False,
                "source": _fallback_provider.__class__.__name__,
                "fallback": True,
                "error": f"{exc.__class__.__name__}: {exc}",
                "data": _serialize(fallback_data),
            }
        except Exception as fallback_exc:
            logger.exception("%s fallback failed: %s", tool_name, fallback_exc)
            return {
                "ok": False,
                "source": _provider.__class__.__name__,
                "fallback": False,
                "error": f"{exc.__class__.__name__}: {exc}",
                "fallback_error": (
                    f"{fallback_exc.__class__.__name__}: {fallback_exc}"
                ),
                "data": empty_data,
            }


def _serialize(value: Any) -> Any:
    if is_dataclass(value):
        return _serialize(asdict(value))
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(key): _serialize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_serialize(item) for item in value]
    return value


if __name__ == "__main__":
    mcp.run()

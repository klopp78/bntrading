from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Mapping
from urllib.parse import urlencode

import aiohttp

from yaobi_scanner_pro.rate_limit import RateLimitError


async def fetch_json(
    url: str,
    params: Mapping[str, str] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout_seconds: int = 30,
) -> Any:
    """Fetch JSON with aiohttp first, then curl as a network compatibility fallback."""

    try:
        return await _fetch_json_with_aiohttp(
            url=url,
            params=params,
            headers=headers,
            timeout_seconds=timeout_seconds,
        )
    except RateLimitError:
        raise
    except Exception as aiohttp_error:
        try:
            return await _fetch_json_with_curl(
                url=url,
                params=params,
                headers=headers,
                timeout_seconds=timeout_seconds,
            )
        except Exception as curl_error:
            raise RuntimeError(
                "HTTP JSON fetch failed. "
                f"aiohttp={aiohttp_error.__class__.__name__}: {aiohttp_error}; "
                f"curl={curl_error.__class__.__name__}: {curl_error}"
            ) from curl_error


class JsonHttpClient:
    """Reusable JSON HTTP client with curl fallback for proxy edge cases."""

    def __init__(self) -> None:
        self._session: aiohttp.ClientSession | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    async def fetch_json(
        self,
        url: str,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout_seconds: int = 30,
    ) -> Any:
        try:
            return await self._fetch_json_with_aiohttp(
                url=url,
                params=params,
                headers=headers,
                timeout_seconds=timeout_seconds,
            )
        except RateLimitError:
            raise
        except Exception as aiohttp_error:
            try:
                return await _fetch_json_with_curl(
                    url=url,
                    params=params,
                    headers=headers,
                    timeout_seconds=timeout_seconds,
                )
            except Exception as curl_error:
                raise RuntimeError(
                    "HTTP JSON fetch failed. "
                    f"aiohttp={aiohttp_error.__class__.__name__}: {aiohttp_error}; "
                    f"curl={curl_error.__class__.__name__}: {curl_error}"
                ) from curl_error

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()

    async def _fetch_json_with_aiohttp(
        self,
        url: str,
        params: Mapping[str, str] | None,
        headers: Mapping[str, str] | None,
        timeout_seconds: int,
    ) -> Any:
        timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        session = await self._get_session()
        async with session.get(
            url,
            params=params or {},
            headers=headers,
            timeout=timeout,
        ) as response:
            if response.status == 429:
                raise RateLimitError(f"Rate limited: {url}")
            if response.status >= 400:
                body = await response.text()
                raise RuntimeError(f"HTTP {response.status}: {body[:240]}")
            return await response.json()

    async def _get_session(self) -> aiohttp.ClientSession:
        current_loop = asyncio.get_running_loop()
        if (
            self._session is None
            or self._session.closed
            or self._loop is not current_loop
        ):
            if self._session is not None and not self._session.closed:
                await self._session.close()
            trust_env = _http_trust_env()
            self._session = aiohttp.ClientSession(trust_env=trust_env)
            self._loop = current_loop
        return self._session


async def _fetch_json_with_aiohttp(
    url: str,
    params: Mapping[str, str] | None,
    headers: Mapping[str, str] | None,
    timeout_seconds: int,
) -> Any:
    timeout = aiohttp.ClientTimeout(total=timeout_seconds)
    async with aiohttp.ClientSession(
        timeout=timeout,
        trust_env=_http_trust_env(),
    ) as session:
        async with session.get(url, params=params or {}, headers=headers) as response:
            if response.status == 429:
                raise RateLimitError(f"Rate limited: {url}")
            if response.status >= 400:
                body = await response.text()
                raise RuntimeError(
                    f"HTTP {response.status}: {body[:240]}"
                )
            return await response.json()


async def _fetch_json_with_curl(
    url: str,
    params: Mapping[str, str] | None,
    headers: Mapping[str, str] | None,
    timeout_seconds: int,
) -> Any:
    full_url = _append_query(url, params)
    command = [
        "curl",
        "-sS",
        "--fail",
        "--max-time",
        str(timeout_seconds),
    ]
    if not _http_trust_env():
        command.extend(["--noproxy", "*"])
    if _http_force_ipv4():
        command.append("-4")
    for key, value in (headers or {}).items():
        command.extend(["-H", f"{key}: {value}"])
    command.append(full_url)

    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    if process.returncode != 0:
        error_text = (stderr or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(error_text or f"curl exited with {process.returncode}")

    text = (stdout or b"").decode("utf-8", errors="replace")
    return json.loads(text)


def _append_query(url: str, params: Mapping[str, str] | None) -> str:
    if not params:
        return url
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}{urlencode(params)}"


def _http_trust_env() -> bool:
    raw = os.environ.get("YAOBI_HTTP_TRUST_ENV", "0").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _http_force_ipv4() -> bool:
    raw = os.environ.get("YAOBI_HTTP_FORCE_IPV4", "1").strip().lower()
    return raw in {"1", "true", "yes", "on"}

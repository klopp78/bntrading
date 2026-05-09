from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, TypeVar


T = TypeVar("T")


class RateLimitError(RuntimeError):
    """外部接口返回限流时抛出。"""


@dataclass
class BackoffState:
    """指数退避状态。"""

    base_delay: float = 1.0
    max_delay: float = 60.0
    attempt: int = 0

    def next_delay(self) -> float:
        delay = min(self.base_delay * (2 ** self.attempt), self.max_delay)
        jitter = random.uniform(0, delay * 0.2)
        self.attempt += 1
        return delay + jitter

    def reset(self) -> None:
        self.attempt = 0


class AdaptiveRateLimiter:
    """自适应令牌桶限流器。

    目标不是追求极限吞吐，而是在外部接口不稳定时自动降速，避免持续触发封禁。
    """

    def __init__(self, requests_per_minute: int) -> None:
        if requests_per_minute <= 0:
            raise ValueError("requests_per_minute must be positive")

        self._capacity = float(requests_per_minute)
        self._tokens = float(requests_per_minute)
        self._fill_rate = float(requests_per_minute) / 60.0
        self._last_refill = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                self._refill()
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return

                missing = 1.0 - self._tokens
                wait_seconds = missing / self._fill_rate
                await asyncio.sleep(max(wait_seconds, 0.05))

    def punish(self) -> None:
        """收到限流信号后降低瞬时速率。"""

        self._fill_rate = max(self._fill_rate * 0.7, 0.1)
        self._tokens = min(self._tokens, self._capacity * 0.2)

    def reward(self) -> None:
        """连续成功后缓慢恢复速率。"""

        normal_rate = self._capacity / 60.0
        self._fill_rate = min(normal_rate, self._fill_rate * 1.05)

    def _refill(self) -> None:
        now = time.monotonic()
        elapsed = now - self._last_refill
        self._last_refill = now
        self._tokens = min(self._capacity, self._tokens + elapsed * self._fill_rate)


async def call_with_retries(
    action: Callable[[], Awaitable[T]],
    limiter: AdaptiveRateLimiter,
    max_retries: int,
) -> T:
    """带限流与重试的异步调用包装。"""

    backoff = BackoffState()
    last_error: Exception | None = None

    for _ in range(max_retries + 1):
        await limiter.acquire()
        try:
            result = await action()
            limiter.reward()
            backoff.reset()
            return result
        except RateLimitError as exc:
            last_error = exc
            limiter.punish()
            await asyncio.sleep(backoff.next_delay())
        except TimeoutError as exc:
            last_error = exc
            await asyncio.sleep(backoff.next_delay())

    if last_error is not None:
        raise last_error
    raise RuntimeError("retry loop ended without result")


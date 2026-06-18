"""Async HTTP client with a global rate limiter, bounded concurrency and retries."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from .config import Config


class RateLimiter:
    """Simple async token bucket: at most `rate` requests per second."""

    def __init__(self, rate: float):
        self.rate = max(rate, 0.1)
        self._tokens = self.rate
        self._updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                self._tokens = min(self.rate, self._tokens + (now - self._updated) * self.rate)
                self._updated = now
                if self._tokens >= 1:
                    self._tokens -= 1
                    return
                await asyncio.sleep((1 - self._tokens) / self.rate)


class Client:
    """Thin wrapper around httpx.AsyncClient tailored for Polymarket's public APIs."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._limiter = RateLimiter(cfg.rate_limit)
        self._sem = asyncio.Semaphore(cfg.concurrency)
        self._http = httpx.AsyncClient(
            timeout=cfg.timeout,
            headers={"User-Agent": cfg.user_agent, "Accept": "application/json"},
            follow_redirects=True,
        )

    async def __aenter__(self) -> "Client":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._http.aclose()

    async def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        """GET with retry/backoff. Returns parsed JSON or raises after exhausting retries."""
        attempt = 0
        while True:
            attempt += 1
            await self._limiter.acquire()
            try:
                async with self._sem:
                    resp = await self._http.get(url, params=params)
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                if attempt > self.cfg.max_retries:
                    raise
                await asyncio.sleep(self._backoff(attempt))
                continue

            if resp.status_code == 200:
                try:
                    return resp.json()
                except ValueError:
                    return None

            # Rate limited / transient server errors -> backoff & retry.
            if resp.status_code in (429, 500, 502, 503, 504) and attempt <= self.cfg.max_retries:
                retry_after = resp.headers.get("Retry-After")
                delay = float(retry_after) if retry_after and retry_after.isdigit() else self._backoff(attempt)
                await asyncio.sleep(delay)
                continue

            # 404 / 4xx (other than 429): treat as "no data" rather than fatal.
            if 400 <= resp.status_code < 500:
                return None

            resp.raise_for_status()

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(2.0 ** attempt, 30.0)

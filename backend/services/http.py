"""Shared HTTP plumbing: client-side rate limiting, retries with exponential backoff, call logging."""
from __future__ import annotations

import logging
import random
import threading
import time
from collections import deque
from typing import Any, Callable

import httpx

log = logging.getLogger("solscope.http")

RETRY_STATUSES = {429, 500, 502, 503, 504}


class AuthError(RuntimeError):
    pass


class RateLimiter:
    """Sliding-window limiter: at most `rpm` calls in any 60s window."""

    def __init__(self, rpm: int):
        self.rpm = max(1, rpm)
        self._calls: deque[float] = deque()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                while self._calls and now - self._calls[0] >= 60:
                    self._calls.popleft()
                if len(self._calls) < self.rpm:
                    self._calls.append(now)
                    return
                wait = 60 - (now - self._calls[0]) + 0.05
            time.sleep(wait)


# Hook signature: (provider, endpoint, status_code|None, latency_ms, error|None)
CallLogger = Callable[[str, str, int | None, float, str | None], None]


class ApiClient:
    def __init__(self, provider: str, base_url: str, headers: dict[str, str], rpm: int,
                 call_logger: CallLogger | None = None, max_retries: int = 5, timeout: float = 30.0):
        self.provider = provider
        self.base_url = base_url.rstrip("/")
        self.limiter = RateLimiter(rpm)
        self.call_logger = call_logger
        self.max_retries = max_retries
        self._http = httpx.Client(headers=headers, timeout=timeout)
        self.calls_made = 0

    def _log(self, endpoint: str, status: int | None, latency_ms: float, err: str | None) -> None:
        self.calls_made += 1
        if self.call_logger:
            try:
                self.call_logger(self.provider, endpoint, status, latency_ms, err)
            except Exception:  # logging must never break collection
                log.exception("call logger failed")

    def request(self, method: str, path: str, endpoint_label: str | None = None, **kw: Any) -> Any:
        url = path if path.startswith("http") else f"{self.base_url}/{path.lstrip('/')}"
        label = endpoint_label or path
        last_err: str | None = None
        for attempt in range(self.max_retries + 1):
            self.limiter.acquire()
            t0 = time.perf_counter()
            try:
                r = self._http.request(method, url, **kw)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last_err = f"{type(e).__name__}: {e}"
                self._log(label, None, (time.perf_counter() - t0) * 1000, last_err)
            else:
                ms = (time.perf_counter() - t0) * 1000
                if r.status_code in (401, 403):
                    self._log(label, r.status_code, ms, "auth")
                    raise AuthError(f"{self.provider} {r.status_code} on {label}: {r.text[:300]}")
                if r.status_code in RETRY_STATUSES:
                    last_err = f"HTTP {r.status_code}"
                    self._log(label, r.status_code, ms, last_err)
                    retry_after = r.headers.get("retry-after")
                    if retry_after and retry_after.isdigit():
                        time.sleep(min(int(retry_after), 120))
                        continue
                else:
                    self._log(label, r.status_code, ms, None if r.is_success else r.text[:300])
                    r.raise_for_status()
                    return r.json()
            if attempt < self.max_retries:
                delay = min(60.0, (2 ** attempt) * 1.5) + random.uniform(0, 1)
                log.warning("%s %s failed (%s); retry %d in %.1fs", self.provider, label, last_err, attempt + 1, delay)
                time.sleep(delay)
        raise RuntimeError(f"{self.provider} {label} failed after {self.max_retries + 1} attempts: {last_err}")

    def close(self) -> None:
        self._http.close()

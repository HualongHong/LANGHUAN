"""Budget-aware JSON HTTP GET helper for interactive literature metadata APIs.

Unlike batch :func:`agentkit.fetch.fetch` (which may sleep >=900s on HTTP 429 for
daily quota windows), this helper enforces a caller-supplied wall-clock sleep
budget (``max_wait_seconds``). If honoring ``Retry-After`` or backoff would
exceed the remaining budget, it raises :class:`SourceError` immediately so the
caller can fall back to another source or record the failure in a coverage
matrix instead of hanging an interactive session.

Pure stdlib; transport, sleeper and clock are injectable for offline tests.
Disk caching is opt-in via ``agentkit.cache.CacheManager``; no default cache
file is created in the current working directory.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

from agentkit.cache import CacheManager
from agentkit.fetch import FetchError, RawResponse, default_transport
from agentkit.quota import QuotaTracker

__all__ = [
    "SourceError",
    "JsonFetchResult",
    "get_json",
    "header_value",
]

DEFAULT_MAX_BYTES = 16 * 1024 * 1024
_REDIRECT_CODES = {301, 302, 303, 307, 308}


class SourceError(Exception):
    """Structured upstream source failure suitable for coverage reports."""

    def __init__(
        self,
        source: str,
        message: str,
        *,
        status_code: Optional[int] = None,
        retryable: bool = False,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(f"{source}: {message}")
        self.source = source
        self.message = message
        self.status_code = status_code
        self.retryable = retryable
        self.retry_after = retry_after

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "status_code": self.status_code,
            "reason": self.message,
            "retryable": self.retryable,
            "retry_after": self.retry_after,
        }


@dataclass(frozen=True)
class JsonFetchResult:
    data: Any
    status: int
    from_cache: bool
    url: str
    attempts: int


def header_value(headers: Mapping[str, Any], name: str) -> Optional[str]:
    if not headers:
        return None
    target = name.lower()
    for key, value in headers.items():
        if str(key).lower() == target:
            return str(value)
    return None


def _retry_after_seconds(headers: Mapping[str, Any]) -> Optional[float]:
    raw = header_value(headers, "Retry-After")
    if raw is None:
        return None
    try:
        value = float(raw.strip())
    except ValueError:
        return None
    return max(0.0, value) if value >= 0 else None


def _cache_key(url: str, headers: Mapping[str, str]) -> str:
    relevant = {k.lower(): v for k, v in headers.items() if k.lower() in ("accept", "user-agent")}
    raw = json.dumps([url, sorted(relevant.items())], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_json(
    url: str,
    *,
    source: str = "http",
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = 20.0,
    max_wait_seconds: float = 15.0,
    max_retries: int = 2,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_redirects: int = 5,
    transport: Optional[Callable[[str, Mapping[str, str], float], RawResponse]] = None,
    sleeper: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    cache: Optional[CacheManager] = None,
    tracker: Optional[QuotaTracker] = None,
    credits_used: int = 0,
) -> JsonFetchResult:
    """GET ``url`` and decode JSON with bounded backoff and optional caching.

    ``max_wait_seconds`` bounds the total time spent sleeping between retries
    (not the per-request socket timeout). Redirects are followed explicitly up
    to ``max_redirects`` and ``Authorization`` headers are never forwarded to a
    different origin.
    """
    if max_wait_seconds < 0:
        raise ValueError("max_wait_seconds must be >= 0")
    if max_retries < 0:
        raise ValueError("max_retries must be >= 0")
    request_headers = {
        "Accept": "application/json",
        **{str(k): str(v) for k, v in (headers or {}).items()},
    }

    def fetch_once(current_url: str) -> tuple[RawResponse, str]:
        current = current_url
        redirects = 0
        seen = {current}
        while True:
            send_headers = request_headers
            if transport is not None:
                raw = transport(current, send_headers, timeout)
            else:
                raw = default_transport(current, send_headers, timeout, max_bytes)
            if len(raw.body) > max_bytes:
                raise SourceError(source, f"响应体超过 {max_bytes} 字节上限", status_code=raw.status)
            if raw.status in _REDIRECT_CODES:
                location = header_value(raw.headers, "Location")
                if not location:
                    return raw, current
                target = urllib.parse.urljoin(current, location)
                parsed_a = urllib.parse.urlsplit(current)
                parsed_b = urllib.parse.urlsplit(target)
                if parsed_a.scheme not in ("http", "https") or parsed_b.scheme not in ("http", "https"):
                    raise SourceError(source, f"拒绝非 http(s) 重定向: {target}", status_code=raw.status)
                if (parsed_a.scheme, parsed_a.netloc) != (parsed_b.scheme, parsed_b.netloc):
                    request_headers.pop("Authorization", None)
                if redirects >= max_redirects or target in seen:
                    raise SourceError(source, f"重定向超限或循环: {target}", status_code=raw.status)
                seen.add(target)
                redirects += 1
                current = target
                continue
            return raw, current

    ckey = _cache_key(url, request_headers)
    if cache is not None:
        cached = cache.get(ckey)
        if cached is not None:
            try:
                return JsonFetchResult(json.loads(cached), 200, True, url, 0)
            except json.JSONDecodeError:
                cache.delete(ckey)

    started = clock()
    slept = 0.0
    attempt = 0
    current_url = url

    while True:
        try:
            raw, final_url = fetch_once(current_url)
        except FetchError as exc:
            raw = None
            network_error = str(exc)
        except OSError as exc:
            raw = None
            network_error = f"网络/超时错误: {exc}"
        else:
            network_error = ""

        status = raw.status if raw is not None else None
        ok_status = raw is not None and 200 <= status < 300

        if ok_status:
            if tracker is not None:
                tracker.record(credits_used=credits_used, headers=raw.headers)
            try:
                data = json.loads(raw.body.decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise SourceError(source, f"响应不是合法 JSON: {exc}", status_code=status) from exc
            if cache is not None:
                try:
                    cache.set(ckey, json.dumps(data, ensure_ascii=False))
                except Exception:
                    pass
            return JsonFetchResult(data, status, False, final_url, attempt + 1)

        retryable = (
            status in (429, 403)
            or (status is not None and 500 <= status <= 599)
            or raw is None
        )
        remaining = max(0.0, max_wait_seconds - max(slept, clock() - started))
        delay: Optional[float] = None
        retry_after: Optional[float] = None
        if retryable and attempt < max_retries:
            retry_after = _retry_after_seconds(raw.headers) if raw is not None else None
            if retry_after is not None:
                delay = retry_after
            elif status is not None and status >= 500:
                delay = min(2.0 * (2 ** attempt), 8.0)
            else:
                delay = min(3.0 * (2 ** attempt), 12.0)

        if raw is not None and tracker is not None:
            tracker.record(credits_used=0, headers=raw.headers)
            if tracker.should_stop():
                raise SourceError(
                    source,
                    "远端配额余量低于安全阈值，停止继续请求",
                    status_code=status,
                    retryable=True,
                    retry_after=retry_after,
                )

        if not retryable or delay is None or delay > remaining or remaining <= 0:
            reason = (
                f"HTTP {status}"
                if status is not None
                else network_error or "网络请求失败"
            )
            if delay is not None and delay > remaining:
                reason += f"（所需退避 {delay:.1f}s 超出剩余等待预算 {remaining:.1f}s，转入降级）"
            raise SourceError(
                source,
                reason,
                status_code=status,
                retryable=retryable,
                retry_after=retry_after if retry_after is not None else delay,
            )

        if delay > 0:
            sleeper(delay)
            slept += delay
        attempt += 1

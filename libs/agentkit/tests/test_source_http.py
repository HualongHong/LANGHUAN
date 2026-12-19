from __future__ import annotations

import json

import pytest

from agentkit.cache import CacheManager
from agentkit.fetch import FetchError, RawResponse
from agentkit.source_http import SourceError, get_json


def _json_resp(payload, status=200, headers=None):
    return RawResponse(status=status, headers=headers or {}, body=json.dumps(payload).encode("utf-8"))


def test_retry_429_within_budget_sleeps_and_succeeds():
    calls = []
    sleeps = []

    def transport(url, headers, timeout):
        calls.append(url)
        if len(calls) == 1:
            return _json_resp({}, status=429, headers={"Retry-After": "2"})
        return _json_resp({"ok": True})

    result = get_json("https://api.example.org/x", transport=transport, sleeper=sleeps.append)
    assert result.data == {"ok": True} and result.attempts == 2 and not result.from_cache
    assert sleeps == [2.0]


def test_retry_after_exceeding_budget_fails_fast_without_sleeping():
    sleeps = []

    def transport(url, headers, timeout):
        return _json_resp({}, status=429, headers={"Retry-After": "900"})

    with pytest.raises(SourceError) as exc_info:
        get_json("https://api.example.org/x", source="openalex", transport=transport, sleeper=sleeps.append, max_wait_seconds=15)
    err = exc_info.value
    assert err.status_code == 429 and err.retryable and err.retry_after == 900.0
    assert "超出剩余等待预算" in err.message
    assert sleeps == []
    assert err.to_dict()["status_code"] == 429


def test_network_error_retries_then_raises_source_error():
    calls = []

    def transport(url, headers, timeout):
        calls.append(1)
        raise FetchError("connection reset")

    with pytest.raises(SourceError) as exc_info:
        get_json("https://api.example.org/x", transport=transport, sleeper=lambda s: None, max_retries=1)
    assert len(calls) == 2 and exc_info.value.status_code is None and exc_info.value.retryable


def test_cache_hit_avoids_network(tmp_path):
    cache = CacheManager(tmp_path / "cache.sqlite")
    calls = []

    def transport(url, headers, timeout):
        calls.append(1)
        return _json_resp({"n": 1})

    first = get_json("https://api.example.org/a", transport=transport, cache=cache)
    second = get_json("https://api.example.org/a", transport=transport, cache=cache)
    assert not first.from_cache and second.from_cache and second.data == {"n": 1}
    assert len(calls) == 1


def test_cross_origin_redirect_strips_authorization_and_blocks_non_http():
    seen = []

    def transport(url, headers, timeout):
        seen.append((url, dict(headers)))
        if url == "https://a.example.org/x":
            return RawResponse(302, {"Location": "https://b.example.org/y"}, b"")
        return _json_resp({"ok": 1})

    result = get_json("https://a.example.org/x", headers={"Authorization": "Bearer secret"}, transport=transport)
    assert result.data == {"ok": 1}
    assert "Authorization" in seen[0][1] and "Authorization" not in seen[1][1]

    def bad_redirect(url, headers, timeout):
        return RawResponse(302, {"Location": "file:///etc/passwd"}, b"")

    with pytest.raises(SourceError, match="非 http"):
        get_json("https://a.example.org/x", transport=bad_redirect)

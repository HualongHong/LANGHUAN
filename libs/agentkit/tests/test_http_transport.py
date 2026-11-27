"""Redirect policy shared by authenticated stdlib HTTP clients."""

from __future__ import annotations

import importlib

import pytest


class _RedirectResponse:
    status = 302
    headers = {"Location": "https://unexpected.example/landing"}
    body = b""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self, size=-1):
        return self.body if size < 0 else self.body[:size]


class _RecordingOpener:
    def __init__(self, response=None):
        self.calls = []
        self.response = response or _RedirectResponse()

    def open(self, request, timeout):
        self.calls.append((request.full_url, timeout))
        return self.response


@pytest.mark.parametrize("module_name", ["agentkit.mineru", "agentkit.dianshi", "agentkit.sciverse"])
def test_default_transport_surfaces_redirect_without_following(module_name, monkeypatch):
    module = importlib.import_module(module_name)
    opener = _RecordingOpener()
    monkeypatch.setattr(module, "_OPENER", opener)
    response = module.default_transport(
        "GET",
        "https://api.example/resource",
        {"Authorization": "Bearer not-forwarded"},
        None,
        3.0,
    )
    assert response.status == 302
    assert response.headers["Location"] == "https://unexpected.example/landing"
    assert opener.calls == [("https://api.example/resource", 3.0)]


class _LargeResponse(_RedirectResponse):
    status = 200
    headers = {}
    body = b"12345"

    def __init__(self):
        self.requested_size = None

    def read(self, size=-1):
        self.requested_size = size
        return super().read(size)


@pytest.mark.parametrize(
    "module_name",
    ["agentkit.fetch", "agentkit.mineru", "agentkit.dianshi", "agentkit.sciverse"],
)
def test_default_transport_caps_body_reads(module_name, monkeypatch):
    module = importlib.import_module(module_name)
    response = _LargeResponse()
    monkeypatch.setattr(module, "_OPENER", _RecordingOpener(response))

    if module_name == "agentkit.fetch":
        call = lambda: module.default_transport("https://api.example/resource", {}, 3.0, max_bytes=4)
    else:
        call = lambda: module.default_transport(
            "GET", "https://api.example/resource", {}, None, 3.0, max_bytes=4,
        )
    with pytest.raises((ConnectionError, importlib.import_module("agentkit.mineru").MinerUError)):
        call()
    assert response.requested_size == 5

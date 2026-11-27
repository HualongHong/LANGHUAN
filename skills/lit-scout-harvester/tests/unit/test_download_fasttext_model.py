"""Tests for scripts/download_fasttext_model.py helpers."""

from __future__ import annotations

import hashlib
from pathlib import Path
from urllib.error import URLError

import pytest

import scripts.download_fasttext_model as downloader
from scripts.download_fasttext_model import MODELS, update_config


def test_models_dict_has_ftz_and_bin():
    assert "ftz" in MODELS
    assert "bin" in MODELS
    for key in ("ftz", "bin"):
        assert "filename" in MODELS[key]
        assert "url" in MODELS[key]
        assert "size_mb" in MODELS[key]
        assert "max_bytes" in MODELS[key]
        assert len(MODELS[key]["sha256"]) == 64
        assert MODELS[key]["url"].startswith("https://")


def test_update_config_inserts_language_model_path(tmp_path):
    config_path = tmp_path / "test.yaml"
    config_path.write_text(
        "global:\n  batch_size: 10\nskeleton:\n  language_detection: true\n",
        encoding="utf-8",
    )
    update_config(config_path, Path("data/cache/lid.176.ftz"))
    text = config_path.read_text(encoding="utf-8")
    assert "language_model_path: data/cache/lid.176.ftz" in text


def test_update_config_updates_existing_path(tmp_path):
    config_path = tmp_path / "test.yaml"
    config_path.write_text(
        "skeleton:\n  language_detection: true\n  language_model_path: old/path.ftz\n",
        encoding="utf-8",
    )
    update_config(config_path, Path("data/cache/lid.176.bin"))
    text = config_path.read_text(encoding="utf-8")
    assert "language_model_path: data/cache/lid.176.bin" in text
    assert "old/path.ftz" not in text


class FakeResponse:
    def __init__(self, chunks, headers=None, final_url="https://cdn.example/model"):
        self.chunks = list(chunks)
        self.headers = headers or {}
        self.final_url = final_url

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def geturl(self):
        return self.final_url

    def read(self, _size):
        if not self.chunks:
            return b""
        chunk = self.chunks.pop(0)
        if isinstance(chunk, Exception):
            raise chunk
        return chunk


def install_fake_urlopen(monkeypatch, response):
    calls = []
    def fake_urlopen(url, timeout):
        calls.append((url, timeout))
        return response
    monkeypatch.setattr(downloader, "urlopen", fake_urlopen)
    return calls


def test_download_success_is_hashed_and_atomic(tmp_path, monkeypatch):
    payload = b"valid model bytes"
    response = FakeResponse([payload[:5], payload[5:]], {"Content-Length": str(len(payload))})
    install_fake_urlopen(monkeypatch, response)
    dest = tmp_path / "model.ftz"

    downloader.download_file(
        "https://example.com/model", dest,
        max_bytes=100,
        expected_sha256=hashlib.sha256(payload).hexdigest(),
    )

    assert dest.read_bytes() == payload
    assert not list(tmp_path.glob("*.tmp"))


def test_download_oversize_preserves_existing_model(tmp_path, monkeypatch):
    install_fake_urlopen(monkeypatch, FakeResponse([b"123", b"456"]))
    dest = tmp_path / "model.ftz"
    dest.write_bytes(b"known-good")

    with pytest.raises(downloader.DownloadError, match="exceeds"):
        downloader.download_file("https://example.com/model", dest, max_bytes=5)

    assert dest.read_bytes() == b"known-good"
    assert not list(tmp_path.glob("*.tmp"))


def test_download_hash_mismatch_preserves_existing_model(tmp_path, monkeypatch):
    install_fake_urlopen(monkeypatch, FakeResponse([b"corrupt"]))
    dest = tmp_path / "model.ftz"
    dest.write_bytes(b"known-good")

    with pytest.raises(downloader.DownloadError, match="mismatch"):
        downloader.download_file(
            "https://example.com/model", dest,
            max_bytes=100,
            expected_sha256="0" * 64,
        )

    assert dest.read_bytes() == b"known-good"
    assert not list(tmp_path.glob("*.tmp"))


def test_download_interruption_preserves_existing_model(tmp_path, monkeypatch):
    install_fake_urlopen(monkeypatch, FakeResponse([b"partial", URLError("disconnected")]))
    dest = tmp_path / "model.ftz"
    dest.write_bytes(b"known-good")

    with pytest.raises(URLError):
        downloader.download_file("https://example.com/model", dest, max_bytes=100)

    assert dest.read_bytes() == b"known-good"
    assert not list(tmp_path.glob("*.tmp"))


def test_download_rejects_https_downgrade(tmp_path, monkeypatch):
    install_fake_urlopen(
        monkeypatch,
        FakeResponse([b"model"], final_url="http://insecure.example/model"),
    )
    dest = tmp_path / "model.ftz"
    dest.write_bytes(b"known-good")

    with pytest.raises(downloader.DownloadError, match="non-HTTPS"):
        downloader.download_file("https://example.com/model", dest)

    assert dest.read_bytes() == b"known-good"


def test_download_rejects_http_before_network(tmp_path, monkeypatch):
    calls = install_fake_urlopen(monkeypatch, FakeResponse([]))
    with pytest.raises(downloader.DownloadError, match="Only HTTPS"):
        downloader.download_file("http://example.com/model", tmp_path / "model.ftz")
    assert calls == []


def test_existing_corrupt_model_fails_without_network(tmp_path, monkeypatch):
    calls = install_fake_urlopen(monkeypatch, FakeResponse([]))
    dest = tmp_path / "lid.176.ftz"
    dest.write_bytes(b"corrupt")

    assert downloader.main(["--output-dir", str(tmp_path)]) == 1
    assert calls == []

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RecordingStream:
    def __init__(self):
        self.calls = []

    def reconfigure(self, **kwargs):
        self.calls.append(kwargs)


def test_build_entrypoints_reconfigure_console_to_utf8(monkeypatch):
    build_plugin = load_module("langhuan_build_plugin", ROOT / "build_plugin.py")
    build_host = load_module("langhuan_build_host", ROOT / "scripts/build_host_plugin.py")
    check_secrets = load_module("langhuan_check_secrets", ROOT / "scripts/check_dist_secrets.py")
    for module in (build_plugin, build_host, check_secrets):
        stdout, stderr = RecordingStream(), RecordingStream()
        monkeypatch.setattr(sys, "stdout", stdout)
        monkeypatch.setattr(sys, "stderr", stderr)
        module._configure_stdio()
        assert stdout.calls == [{"encoding": "utf-8", "errors": "replace"}]
        assert stderr.calls == [{"encoding": "utf-8", "errors": "replace"}]

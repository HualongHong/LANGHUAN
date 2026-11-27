"""Regression tests for WorkBuddy configuration preservation."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from sync_workbuddy_models import build_entries, main, read_existing_models  # noqa: E402


def test_corrupt_existing_models_is_fatal_and_preserves_file(tmp_path, capsys):
    providers = tmp_path / "providers.json"
    providers.write_text(json.dumps({"providers": []}), encoding="utf-8")
    env = tmp_path / "langhuan.env"
    env.write_text("DEEPSEEK_API_KEY=\n", encoding="utf-8")
    models = tmp_path / "models.json"
    original = "{not valid json\n"
    models.write_text(original, encoding="utf-8")

    rc = main([
        "sync_workbuddy_models.py",
        "--providers", str(providers),
        "--env", str(env),
        "--models", str(models),
    ])

    assert rc == 1
    assert models.read_text(encoding="utf-8") == original
    assert not (tmp_path / "models.json.bak").exists()
    assert "已中止同步以避免覆盖原配置" in capsys.readouterr().out


def test_missing_existing_models_starts_empty(tmp_path):
    assert read_existing_models(tmp_path / "missing.json") == ([], "missing")


def provider(provider_id="custom", model="model-a"):
    return {
        "id": provider_id,
        "type": "openai_compatible",
        "enabled": True,
        "reserved": False,
        "operator": "Custom",
        "base_url": "https://example.com/v1",
        "api_key_env": "CUSTOM_API_KEY",
        "models": [model],
    }


def test_sanitized_workbuddy_id_collision_is_fatal():
    providers = [provider("a b"), provider("a?b")]
    with pytest.raises(ValueError, match="ID 冲突"):
        build_entries(providers, {"CUSTOM_API_KEY": "dummy"})


def test_workbuddy_backup_is_atomic_and_private(tmp_path):
    providers = tmp_path / "providers.json"
    providers.write_text(json.dumps({"providers": [provider()]}), encoding="utf-8")
    env = tmp_path / "langhuan.env"
    env.write_text("CUSTOM_API_KEY=dummy\n", encoding="utf-8")
    models = tmp_path / "models.json"
    original = '[{"id": "user-model", "apiKey": "dummy-user"}]\n'
    models.write_text(original, encoding="utf-8")
    models.chmod(0o644)

    rc = main([
        "sync_workbuddy_models.py", "--providers", str(providers),
        "--env", str(env), "--models", str(models),
    ])

    assert rc == 0
    backup = tmp_path / "models.json.bak"
    assert backup.read_text(encoding="utf-8") == original
    assert not list(tmp_path.glob("*.tmp"))
    if os.name != "nt":
        assert (models.stat().st_mode & 0o777) == 0o600
        assert (backup.stat().st_mode & 0o777) == 0o600


def test_workbuddy_collision_preserves_existing_config_without_backup(tmp_path):
    providers = tmp_path / "providers.json"
    providers.write_text(
        json.dumps({"providers": [provider("a b"), provider("a?b")]}),
        encoding="utf-8",
    )
    env = tmp_path / "langhuan.env"
    env.write_text("CUSTOM_API_KEY=dummy\n", encoding="utf-8")
    models = tmp_path / "models.json"
    original = '[{"id": "user-model"}]\n'
    models.write_text(original, encoding="utf-8")

    rc = main([
        "sync_workbuddy_models.py", "--providers", str(providers),
        "--env", str(env), "--models", str(models),
    ])

    assert rc == 1
    assert models.read_text(encoding="utf-8") == original
    assert not (tmp_path / "models.json.bak").exists()

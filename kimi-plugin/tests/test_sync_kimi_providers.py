from __future__ import annotations

import importlib.util
import json
import os
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "langhuan_sync_kimi_providers", ROOT / "scripts/sync_kimi_providers.py"
)
sync = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync)


def provider(**overrides):
    data = {
        "id": "custom",
        "type": "openai_compatible",
        "enabled": True,
        "reserved": False,
        "operator": "Custom",
        "base_url": "https://example.com/v1",
        "api_key_env": "CUSTOM_API_KEY",
        "models": ["model-a"],
    }
    data.update(overrides)
    return data


def write_providers(path: Path, providers: list[dict]) -> None:
    path.write_text(json.dumps({"providers": providers}), encoding="utf-8")


def test_malicious_fields_cannot_escape_toml_tables_or_comments():
    pid = 'x"]\n[providers.injected]'
    model = 'm"]\n[models.injected]'
    entry = provider(
        id=pid,
        models=[model],
        operator="operator\n[providers.operator_injected]",
    )

    block = sync.build_block([entry])
    parsed = tomllib.loads(block)

    provider_id = f"langhuan-{pid}"
    model_id = f"{provider_id}--{model}"
    assert list(parsed["providers"]) == [provider_id]
    assert list(parsed["models"]) == [model_id]
    assert parsed["models"][model_id]["provider"] == provider_id
    assert "injected" not in parsed["providers"]
    assert "operator_injected" not in parsed["providers"]
    assert "\n[providers.injected]" not in block


def test_duplicate_provider_and_model_ids_fail_before_write():
    with pytest.raises(ValueError, match="provider id 重复"):
        sync.build_block([provider(), provider()])
    with pytest.raises(ValueError, match="model id 重复"):
        sync.build_block([provider(models=["model-a", "model-a"])])


def test_models_must_be_string_arrays():
    with pytest.raises(ValueError, match="字符串数组"):
        sync.select_providers({"providers": [provider(models="model-a")]})


def run_main(monkeypatch, providers: Path, home: Path):
    monkeypatch.setattr(sys, "argv", [
        "sync_kimi_providers.py", "--providers", str(providers), "--kimi-home", str(home),
    ])
    return sync.main()


def test_main_writes_private_config_and_atomic_backup(tmp_path, monkeypatch):
    providers = tmp_path / "providers.json"
    write_providers(providers, [provider()])
    home = tmp_path / "kimi"
    home.mkdir()
    target = home / "config.toml"
    original = "# user configuration\n"
    target.write_text(original, encoding="utf-8")
    target.chmod(0o644)

    assert run_main(monkeypatch, providers, home) == 0

    parsed = tomllib.loads(target.read_text(encoding="utf-8"))
    assert "langhuan-custom" in parsed["providers"]
    assert (home / "config.toml.bak").read_text(encoding="utf-8") == original
    assert not list(home.glob("*.tmp"))
    if os.name != "nt":
        assert (target.stat().st_mode & 0o777) == 0o600
        assert ((home / "config.toml.bak").stat().st_mode & 0o777) == 0o600


def test_duplicate_input_is_fatal_and_preserves_existing_config(tmp_path, monkeypatch):
    providers = tmp_path / "providers.json"
    write_providers(providers, [provider(), provider()])
    home = tmp_path / "kimi"
    home.mkdir()
    target = home / "config.toml"
    original = "# keep me\n"
    target.write_text(original, encoding="utf-8")

    assert run_main(monkeypatch, providers, home) == 1
    assert target.read_text(encoding="utf-8") == original
    assert not (home / "config.toml.bak").exists()

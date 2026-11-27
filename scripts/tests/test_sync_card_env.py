from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("langhuan_sync_card_env", ROOT / "scripts/sync_card_env.py")
sync_card_env = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync_card_env)


def write_providers(path: Path, env_name: object) -> None:
    path.write_text(
        json.dumps({"providers": [{"id": "custom", "api_key_env": env_name}]}),
        encoding="utf-8",
    )


@pytest.mark.parametrize("name", ["KEY=OTHER", "KEY\nINJECTED=1", "1KEY", "KEY-WITH-DASH", 42])
def test_invalid_env_name_is_fatal_and_preserves_central_env(tmp_path, capsys, name):
    providers = tmp_path / "providers.json"
    central = tmp_path / "langhuan.env"
    original = "# credentials\nDEEPSEEK_API_KEY=\n"
    write_providers(providers, name)
    central.write_text(original, encoding="utf-8")

    rc = sync_card_env.main([
        "sync_card_env.py",
        "--providers", str(providers),
        "--env", str(central),
    ])

    assert rc == 1
    assert central.read_text(encoding="utf-8") == original
    assert "[ERROR]" in capsys.readouterr().out


def test_valid_env_name_appends_only_empty_slot(tmp_path):
    providers = tmp_path / "providers.json"
    central = tmp_path / "langhuan.env"
    write_providers(providers, "CUSTOM_API_KEY")
    central.write_text("DEEPSEEK_API_KEY=\n", encoding="utf-8")

    rc = sync_card_env.main([
        "sync_card_env.py",
        "--providers", str(providers),
        "--env", str(central),
    ])

    assert rc == 0
    text = central.read_text(encoding="utf-8")
    assert "DEEPSEEK_API_KEY=\n" in text
    assert "CUSTOM_API_KEY=\n" in text

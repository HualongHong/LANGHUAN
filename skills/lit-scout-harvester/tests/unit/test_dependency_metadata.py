from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def poetry_dependencies() -> dict:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return data["tool"]["poetry"]["dependencies"]


def test_python_and_pandas_support_current_baseline():
    dependencies = poetry_dependencies()
    assert dependencies["python"] == ">=3.14,<4.0"
    assert dependencies["pandas"] == ">=2.3,<3.0"
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "pandas>=2.3,<3\n" in requirements


def test_fasttext_is_optional_in_wheel_and_requirements():
    dependencies = poetry_dependencies()
    assert dependencies["fasttext-wheel"]["optional"] is True
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["tool"]["poetry"]["extras"]["fasttext"] == ["fasttext-wheel"]
    for name in ("requirements.txt", "requirements-agent.txt"):
        active_lines = [
            line for line in (ROOT / name).read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        assert not any(line.startswith("fasttext-wheel") for line in active_lines)


def test_agent_requirements_reuse_core_manifest():
    agent = (ROOT / "requirements-agent.txt").read_text(encoding="utf-8")
    assert "-r requirements.txt" in agent.splitlines()

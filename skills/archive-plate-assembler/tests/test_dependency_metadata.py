from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_opencv_dependency_is_headless_in_requirements_and_wheel():
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    active = [line.split("#", 1)[0].strip() for line in requirements.splitlines()]
    assert "opencv-python-headless>=4.8" in active
    assert not any(line.startswith("opencv-python>=") for line in active)
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "opencv-python-headless>=4.8" in project["project"]["dependencies"]
    assert "opencv-python>=4.8" not in project["project"]["dependencies"]

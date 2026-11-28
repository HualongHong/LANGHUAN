from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("langhuan_report_log_tail", ROOT / "scripts/report_log_tail.py")
reporter = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reporter)


def test_log_tail_reporter_is_bounded(tmp_path, capsys):
    log = tmp_path / "build.log"
    log.write_text("x" * 5000 + " final-error", encoding="utf-8")
    assert reporter.main([str(log)]) == 1
    out = capsys.readouterr().out
    assert "::error::Log tail (build.log):" in out
    assert "final-error" in out
    assert len(out) < 4300


def test_log_tail_reporter_handles_missing_file(tmp_path, capsys):
    assert reporter.main([str(tmp_path / "missing.log")]) == 1
    assert "cannot read" in capsys.readouterr().out

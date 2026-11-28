from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "langhuan_report_junit_failure", ROOT / "scripts/report_junit_failure.py"
)
reporter = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reporter)


def test_reporter_emits_public_failure_annotation(tmp_path, capsys):
    report = tmp_path / "junit.xml"
    report.write_text(
        """<testsuite><testcase classname="pkg.test_x" name="test_bad">
        <failure message="assert 1 == 2">trace</failure></testcase></testsuite>""",
        encoding="utf-8",
    )
    assert reporter.main([str(report)]) == 1
    out = capsys.readouterr().out
    assert "::error::pkg.test_x::test_bad: assert 1 == 2" in out


def test_reporter_handles_missing_report(tmp_path, capsys):
    assert reporter.main([str(tmp_path / "missing.xml")]) == 1
    assert "Cannot read JUnit report" in capsys.readouterr().out

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import agent_run
from conftest import make_valid_report

AGENT_RUN = Path(__file__).resolve().parents[1] / "scripts" / "agent_run.py"


def test_lint_subcommand_direct_call_ok(valid_report: Path, capsys):
    rc = agent_run.main(["--workdir", str(valid_report.parent), "lint", str(valid_report)])
    out = capsys.readouterr().out
    summary = json.loads(out)
    assert rc == 0
    assert summary["ok"] is True
    assert summary["subcommand"] == "lint"
    assert summary["errors"] == 0


def test_lint_subcommand_via_real_subprocess_json_contract(tmp_path: Path, valid_report: Path):
    bad = tmp_path / "bad.md"
    bad.write_text(make_valid_report().replace("├── 置信度: 80%\n", "", 1), encoding="utf-8")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", DEEPSEEK_API_KEY="dummy")
    proc = subprocess.run(
        [sys.executable, "-B", str(AGENT_RUN), "--workdir", str(tmp_path), "lint", str(bad)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=str(tmp_path),
        timeout=30,
        check=False,
    )
    assert proc.returncode == 1
    summary = json.loads(proc.stdout)
    assert summary["ok"] is False and summary["exit_code"] == 1 and summary["errors"] >= 1
    assert "FIELD-8" in proc.stderr

    ok_proc = subprocess.run(
        [sys.executable, "-B", str(AGENT_RUN), "--workdir", str(tmp_path), "lint", str(valid_report)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=str(tmp_path),
        timeout=30,
        check=False,
    )
    assert ok_proc.returncode == 0
    assert json.loads(ok_proc.stdout)["ok"] is True


def test_export_tasks_confirmed_only(tmp_path: Path, capsys):
    report = tmp_path / "phase2.md"
    report.write_text(make_valid_report(), encoding="utf-8")
    rc = agent_run.main(["--workdir", str(tmp_path), "export-tasks", str(report)])
    summary = json.loads(capsys.readouterr().out)
    assert rc == 0 and summary["ok"] is True and summary["entries"] == 1
    package = json.loads(Path(summary["output"]).read_text(encoding="utf-8"))
    assert package["metadata"]["total_tasks"] == 1
    assert package["tasks"][0]["source_url"] == "https://example.org/std/1"


def test_argparse_missing_subcommand_returns_2(capsys):
    rc = agent_run.main(["--workdir", "."])
    assert rc == 2
    capsys.readouterr()

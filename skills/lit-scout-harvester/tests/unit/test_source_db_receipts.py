"""Tests for Chinese export source_db labeling, RIS/VIP/Wanfang parsing and LSH run receipts."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from lit_scout_harvester.parsers.cnki_parser import parse_cnki_plaintext_to_list
from lit_scout_harvester.parsers.data_source import detect_datasource, detect_source_db

SKILL_ROOT = Path(__file__).resolve().parents[2]
AGENT_RUN = SKILL_ROOT / "scripts" / "agent_run.py"
CNKI_FIXTURE = SKILL_ROOT / "tests" / "fixtures" / "sample.cnki.refworks"
WOS_FIXTURE = SKILL_ROOT / "tests" / "fixtures" / "sample.wos"


def test_fullwidth_colon_labels_detected_as_cnki(tmp_path: Path):
    f = tmp_path / "vip_custom.txt"
    f.write_text(
        "题名：互花米草除治区乡土植被快速恢复\n作者：谭芳林; 林某\n作者单位：福建省林业科学研究院\n"
        "刊名：福建林业科技\n出版年：2024\n摘要：目的方法结论。\n关键词：互花米草; 植被恢复\n",
        encoding="utf-8",
    )
    assert detect_datasource(str(f)) == "cnki"
    assert detect_source_db(str(f), "auto_detect") == "CNKI"
    assert detect_source_db(str(f), "auto_detect", explicit="维普") == "维普"


def test_wanfang_labels_affiliation_not_author(tmp_path: Path):
    f = tmp_path / "wanfang.txt"
    f.write_text(
        "作者单位：福建省林业科学研究院\n题名：互花米草治理一\n作者：谭芳林; 张三\n刊名：林业科学\n出版年：2024\n\n"
        "作者单位：厦门大学\n题名：互花米草治理二\n作者：李四\n刊名：生态学报\n出版年：2023\n",
        encoding="utf-8",
    )
    recs = parse_cnki_plaintext_to_list(str(f))
    assert len(recs) == 2
    assert recs[0]["AU"] == ["谭芳林", "张三"]
    assert recs[0]["AF"] == ["福建省林业科学研究院"]
    assert recs[0]["PY"] == "2024"
    assert recs[0]["TI"] == "互花米草治理一"


def test_ris_export_parsing_and_detection(tmp_path: Path):
    f = tmp_path / "export.ris"
    f.write_text(
        "TY  - JOUR\nAU  - 谭芳林\nAD  - 福建省林业科学研究院\nTI  - 互花米草治理技术\nPY  - 2024/06/01\n"
        "JO  - 福建林业\nKW  - 互花米草\nKW  - 治理\nDO  - https://doi.org/10.1/ris1\nER  - \n\n"
        "TY  - JOUR\nAU  - 王五\nTI  - 乡土植物恢复\nPY  - 2022\nER  - \n",
        encoding="utf-8",
    )
    assert detect_datasource(str(f)) == "cnki"
    assert detect_source_db(str(f), "auto_detect") == "RIS"
    assert detect_source_db(str(f), "auto_detect", explicit="wanfang") == "万方"
    recs = parse_cnki_plaintext_to_list(str(f))
    assert len(recs) == 2
    assert recs[0]["PY"] == "2024" and recs[0]["DI"] == "10.1/ris1" and recs[0]["DE"] == ["互花米草", "治理"]


def test_watermark_source_db_detection(tmp_path: Path):
    f = tmp_path / "wf_wm.txt"
    f.write_text("# 万方数据知识服务平台\nRT Journal Article\nSR 1\nT1 测试\n", encoding="utf-8")
    assert detect_source_db(str(f), "auto_detect") == "万方"


def _run_lsh(args, cwd: Path, empty_key_env: bool = False):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    if empty_key_env:
        env["DEEPSEEK_API_KEY"] = ""
    else:
        env.pop("DEEPSEEK_API_KEY", None)
    proc = subprocess.run(
        [sys.executable, "-B", str(AGENT_RUN)] + [str(a) for a in args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    return proc


@pytest.mark.skipif(not CNKI_FIXTURE.is_file(), reason="CNKI fixture missing")
def test_lsh_agent_run_writes_success_receipt_and_per_source_copy(tmp_path: Path):
    workdir = tmp_path / "work"
    external_cwd = tmp_path / "caller-cwd"
    workdir.mkdir()
    external_cwd.mkdir()

    proc = _run_lsh([
        "--input", CNKI_FIXTURE,
        "--config", SKILL_ROOT / "config" / "cnki.yaml",
        "--parse-only", "--limit", "5",
        "--source-db", "CNKI",
        "--workdir", workdir,
    ], cwd=external_cwd)

    assert proc.returncode == 0, f"stderr tail:\n{proc.stderr[-2000:]}"
    summary = json.loads(proc.stdout)
    assert summary["ok"] is True
    assert summary["records"] == summary["chinese_records"] or summary["records"] >= 1
    assert summary["source_db"] == "CNKI" and summary["source_db_declared"] is True

    rdir = workdir / "receipts"
    canonical = json.loads((rdir / "langhuan-lit-scout-harvester.json").read_text(encoding="utf-8"))
    per_source = json.loads((rdir / "langhuan-lit-scout-harvester-CNKI.json").read_text(encoding="utf-8"))
    for rec in (canonical, per_source):
        assert rec["skill"] == "langhuan-lit-scout-harvester"
        assert rec["status"] == "success" and rec["mode"] == "direct"
        assert rec["record_count"] == summary["records"]
        assert rec["source_db"] == "CNKI"
        assert rec["extra"]["chinese_records"] == summary["chinese_records"]
    assert list(external_cwd.iterdir()) == [], "caller cwd must stay clean; all runtime writes belong in --workdir"


@pytest.mark.skipif(not WOS_FIXTURE.is_file(), reason="WOS fixture missing")
def test_lsh_dry_run_and_failed_run_receipt_statuses(tmp_path: Path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    dry = _run_lsh([
        "--input", WOS_FIXTURE, "--config", SKILL_ROOT / "config" / "default.yaml",
        "--dry-run", "--parse-only", "--workdir", workdir,
    ], cwd=tmp_path)
    assert dry.returncode == 0, dry.stderr[-1000:]
    dry_rec = json.loads((workdir / "receipts" / "langhuan-lit-scout-harvester.json").read_text(encoding="utf-8"))
    assert dry_rec["status"] == "dry-run"

    missing = tmp_path / "missing.wos"
    fail = _run_lsh([
        "--input", missing, "--config", SKILL_ROOT / "config" / "default.yaml",
        "--parse-only", "--workdir", workdir,
    ], cwd=tmp_path)
    assert fail.returncode == 1
    assert json.loads(fail.stdout)["ok"] is False
    fail_rec = json.loads((workdir / "receipts" / "langhuan-lit-scout-harvester.json").read_text(encoding="utf-8"))
    assert fail_rec["status"] == "failed" and fail_rec.get("error")


@pytest.mark.skipif(not CNKI_FIXTURE.is_file(), reason="CNKI fixture missing")
def test_parse_only_succeeds_when_deepseek_key_present_but_empty(tmp_path: Path):
    workdir = tmp_path / "work-empty-env"
    workdir.mkdir()
    proc = _run_lsh([
        "--input", CNKI_FIXTURE,
        "--config", SKILL_ROOT / "config" / "cnki.yaml",
        "--parse-only", "--limit", "3", "--source-db", "CNKI", "--workdir", workdir,
    ], cwd=tmp_path, empty_key_env=True)
    assert proc.returncode == 0, proc.stdout[-1000:] + proc.stderr[-1000:]
    summary = json.loads(proc.stdout)
    assert summary["ok"] is True and summary["records"] >= 1
    rec = json.loads((workdir / "receipts" / "langhuan-lit-scout-harvester.json").read_text(encoding="utf-8"))
    assert rec["status"] == "success" and rec["record_count"] == summary["records"]

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import agent_run
import lint_report
from agentkit.receipt import write_receipt
from conftest import make_valid_report
from report_blocks import BLOCK_START

SUITE_ROOT = Path(__file__).resolve().parents[3]
LSH_AGENT_RUN = SUITE_ROOT / "skills" / "lit-scout-harvester" / "scripts" / "agent_run.py"
CNKI_FIXTURE = SUITE_ROOT / "skills" / "lit-scout-harvester" / "tests" / "fixtures" / "sample.cnki.refworks"


def _run_lsh_parse(input_path: Path, source_db: str, workdir: Path) -> dict:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    env.pop("DEEPSEEK_API_KEY", None)
    proc = subprocess.run(
        [
            sys.executable, "-B", str(LSH_AGENT_RUN),
            "--input", str(input_path),
            "--config", str(SUITE_ROOT / "skills" / "lit-scout-harvester" / "config" / "cnki.yaml"),
            "--parse-only", "--limit", "5", "--source-db", source_db,
            "--workdir", str(workdir),
        ],
        capture_output=True, text=True, encoding="utf-8", env=env, timeout=120, check=False,
    )
    assert proc.returncode == 0, proc.stderr[-1500:] + proc.stdout[-1500:]
    return json.loads(proc.stdout)


def _wanfang_export(tmp_path: Path) -> Path:
    p = tmp_path / "wanfang_export.txt"
    p.write_text(
        "作者单位：福建省林业科学研究院\n题名：互花米草除治与乡土植被配置\n作者：谭芳林; 陈某\n"
        "刊名：林业科学研究\n出版年：2024\n关键词：互花米草; 乡土植被\n摘要：恢复试验。\nDOI：10.1/wf-a\n\n"
        "作者单位：福建师范大学\n题名：红树林与互花米草竞争关系\n作者：林某\n刊名：生态学报\n出版年：2022\n",
        encoding="utf-8",
    )
    return p


def _base_report(with_sd5: bool = False) -> str:
    body = make_valid_report()
    header = "# 示例合作评估报告"
    replacement = "# Phase 4 合作评估报告\n\n## 0. 报告元信息\n\n| 字段 | 内容 |\n|---|---|\n| 本团队 | 团队 A |\n"
    text = body.replace(header, replacement, 1)
    if with_sd5:
        text = text.replace("\n## 失信记录\n", "\n\n| 编号 | 内容 |\n|---|---|\n| SD-05 | 既有上游委托 |\n\n## 失信记录\n", 1)
    return text


def _write_openalex_source_json(tmp_path: Path, count: int = 23) -> Path:
    p = tmp_path / "openalex_result.json"
    p.write_text(json.dumps({
        "source": "OpenAlex",
        "source_reports": [{
            "source": "OpenAlex", "category": "英文源", "status": "已运行成功",
            "record_count": count, "note": "author.id 查询成功", "sd_id": "",
        }],
    }, ensure_ascii=False), encoding="utf-8")
    return p


@pytest.mark.skipif(not CNKI_FIXTURE.is_file(), reason="LSH CNKI fixture missing")
def test_full_dual_skill_and_chinese_coverage_flow_passes_strict_lint(tmp_path: Path, capsys):
    workdir = tmp_path / "work"
    workdir.mkdir()
    s1 = _run_lsh_parse(CNKI_FIXTURE, "CNKI", workdir)
    s2 = _run_lsh_parse(_wanfang_export(tmp_path), "万方", workdir)
    assert s1["ok"] and s2["ok"]

    report = workdir / "phase4-swot-final.md"
    report.write_text(_base_report(), encoding="utf-8")
    oa_json = _write_openalex_source_json(tmp_path)

    rc = agent_run.main([
        "--workdir", str(workdir), "coverage",
        "--source-json", str(oa_json), "--report", str(report), "--sd-author", "谭芳林",
    ])
    summary = json.loads(capsys.readouterr().out)
    assert rc == 0 and summary["ok"] is True and summary["exit_code"] == 0
    assert summary["meets_target"] is True and summary["zh_ok_count"] == 2 and summary["en_ok_count"] == 1
    assert summary["sd_ids"] == []

    text = report.read_text(encoding="utf-8")
    assert text.count(BLOCK_START) == 1
    assert text.index(BLOCK_START) < text.index("## 维度 1"), "证据区块必须在正文前的首页位置"
    assert "中文文献覆盖缺口" in text[: text.index("## 维度 1")]

    rc_lint = agent_run.main([
        "--workdir", str(workdir), "lint", str(report),
        "--require-skill", "langhuan-lit-scout-harvester",
        "--require-skill", "langhuan-peer-collab-strategizer",
        "--require-coverage", "--json-out", "output/lint-full.json",
    ])
    lint_summary = json.loads(capsys.readouterr().out)
    assert rc_lint == 0 and lint_summary["ok"] is True and lint_summary["errors"] == 0
    full_json = json.loads((workdir / "output" / "lint-full.json").read_text(encoding="utf-8"))
    assert full_json["ok"] is True and full_json["issues"] == []

    rc_vr = agent_run.main(["--workdir", str(workdir), "verify-receipts"])
    vr = json.loads(capsys.readouterr().out)
    assert rc_vr == 0 and vr["ok"] is True
    assert set(vr["verified"]) == {"langhuan-peer-collab-strategizer", "langhuan-lit-scout-harvester"}


@pytest.mark.skipif(not CNKI_FIXTURE.is_file(), reason="LSH CNKI fixture missing")
def test_coverage_update_is_idempotent_and_tamper_detected(tmp_path: Path, capsys):
    workdir = tmp_path / "work"
    workdir.mkdir()
    _run_lsh_parse(CNKI_FIXTURE, "CNKI", workdir)
    _run_lsh_parse(_wanfang_export(tmp_path), "万方", workdir)
    report = workdir / "final.md"
    report.write_text(_base_report(), encoding="utf-8")
    oa = _write_openalex_source_json(tmp_path)

    args = ["--workdir", str(workdir), "coverage", "--source-json", str(oa), "--report", str(report)]
    assert agent_run.main(args) == 0
    capsys.readouterr()
    assert agent_run.main(args) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["report_updated"] is False, "第二次无输入变化时不应重写报告"
    assert report.read_text(encoding="utf-8").count(BLOCK_START) == 1

    text = report.read_text(encoding="utf-8")
    import re
    tampered, n = re.subn(r"(\|\s*CNKI\s*\|\s*中文源\s*\|\s*已运行成功\s*\|\s*)(\d+)", lambda m: m.group(1) + str(int(m.group(2)) + 999), text, count=1)
    assert n == 1
    report.write_text(tampered, encoding="utf-8")
    findings, _ = lint_report.lint_file(str(report), workdir=workdir, require_coverage=True)
    cov_errors = [f for f in findings if f[2] == "SOURCE-COVERAGE" and f[1] == lint_report.ERROR]
    assert cov_errors and any("不一致" in f[3] for f in cov_errors)


def test_zero_chinese_sources_honest_gap_sd_sequence_and_lint_semantics(tmp_path: Path, capsys):
    workdir = tmp_path / "work"
    workdir.mkdir()
    report = workdir / "phase4-final-honest.md"
    report.write_text(_base_report(with_sd5=True), encoding="utf-8")
    oa = _write_openalex_source_json(tmp_path)

    rc = agent_run.main([
        "--workdir", str(workdir), "coverage", "--source-json", str(oa), "--report", str(report),
        "--sd-author", "谭芳林", "--sd-affiliation", "福建省林业科学研究院", "--sd-topic", "互花米草",
    ])
    summary = json.loads(capsys.readouterr().out)
    assert rc == 0 and summary["ok"] is True
    assert summary["meets_target"] is False and summary["zh_ok_count"] == 0
    assert summary["sd_ids"] == ["SD-06", "SD-07"], summary["sd_ids"]

    text = report.read_text(encoding="utf-8")
    front = text[: text.index("## 维度 1")]
    assert "中文文献覆盖缺口" in front and "未运行" in front
    assert "SD-06" in front and "SD-07" in front
    sd_file = Path(summary["out"]).parent / "chinese-coverage-sd.md"
    sd_text = sd_file.read_text(encoding="utf-8")
    assert "SD-06" in sd_text and "福建省林业科学研究院" in sd_text and "--parse-only" in sd_text

    # 诚实写明缺口与 SD 后：覆盖完整性 lint 通过（不要求突破付费墙），但强制 LSH 门禁与双回执核验拒绝放行。
    assert lint_report.main([
        "lint_report.py", str(report), "--workdir", str(workdir), "--require-coverage", "--json",
    ]) == 0
    cov_json = json.loads(capsys.readouterr().out)
    assert cov_json["total_errors"] == 0

    assert agent_run.main([
        "--workdir", str(workdir), "lint", str(report), "--require-skill", "langhuan-lit-scout-harvester",
    ]) == 1
    lsum = json.loads(capsys.readouterr().out)
    assert lsum["ok"] is False and lsum["errors"] >= 1

    assert agent_run.main(["--workdir", str(workdir), "verify-receipts"]) == 1
    vsum = json.loads(capsys.readouterr().out)
    assert vsum["ok"] is False and len(vsum["problems"]) == 1 and "langhuan-lit-scout-harvester" in vsum["problems"][0]

    assert agent_run.main(["--workdir", str(workdir), "coverage", "--strict"]) == 1
    strict_sum = json.loads(capsys.readouterr().out)
    assert strict_sum["ok"] is False and strict_sum["exit_code"] == 1

    # 虚假声称「中文文献已全量覆盖」即使缺口表在也必须 ERROR
    report.write_text(report.read_text(encoding="utf-8") + "\n综上，中文文献已全量覆盖。\n", encoding="utf-8")
    findings, _ = lint_report.lint_file(str(report), workdir=workdir, require_coverage=True)
    assert any(f[2] == "SOURCE-COVERAGE" and "全量" in f[3] for f in findings)


def test_receipt_traversal_dry_run_and_fake_pcs_modes_rejected(tmp_path: Path):
    workdir = tmp_path / "work"
    (workdir / "receipts").mkdir(parents=True)
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"skill": "langhuan-lit-scout-harvester", "status": "success"}), encoding="utf-8")

    report = tmp_path / "r.md"
    base = _base_report()
    block = (
        "| 技能名 | 状态 | 回执路径 | 输入规模/记录数 | 未运行原因 |\n|---|---|---|---|---|\n"
        "| langhuan-lit-scout-harvester | 已运行 | ../outside.json | 5 | - |\n\n"
    )
    report.write_text(base.replace("## 维度 1", block + "## 维度 1", 1), encoding="utf-8")
    findings, _ = lint_report.lint_file(str(report), workdir=workdir)
    assert any(f[2] == "SKILL-RECEIPT" and "越出" in f[3] for f in findings)

    # dry-run 回执不能支撑「已运行」
    write_receipt(workdir, "langhuan-lit-scout-harvester", status="dry-run", mode="direct", source_db="CNKI")
    report.write_text(report.read_text(encoding="utf-8").replace("../outside.json", "receipts/langhuan-lit-scout-harvester.json"), encoding="utf-8")
    findings2, _ = lint_report.lint_file(str(report), workdir=workdir, require_skills=("langhuan-lit-scout-harvester",))
    assert any(f[2] == "SKILL-RECEIPT" and f[1] == lint_report.ERROR for f in findings2)

    # PCS 仅跑过 lint 工具（mode=lint）不能冒充分析「已运行」
    write_receipt(workdir, "langhuan-peer-collab-strategizer", status="success", mode="lint")
    report.write_text(
        base.replace(
            "## 维度 1",
            "| 技能名 | 状态 | 回执路径 | 输入规模/记录数 | 未运行原因 |\n|---|---|---|---|---|\n"
            "| langhuan-peer-collab-strategizer | 已运行 | receipts/langhuan-peer-collab-strategizer.json | - | - |\n\n## 维度 1",
            1,
        ),
        encoding="utf-8",
    )
    findings3, _ = lint_report.lint_file(str(report), workdir=workdir)
    assert any(f[2] == "SKILL-RECEIPT" and "分析/编排模式" in f[3] for f in findings3)


def test_templates_and_skill_contract_synced():
    root = Path(__file__).resolve().parents[1]
    skill_md = (root / "SKILL.md").read_text(encoding="utf-8")
    assert "双技能协同与运行回执" in skill_md and "--parse-only" in skill_md and "verify-receipts" in skill_md
    for rel in ("phase4-swot-draft.md", "phase4-swot-final.md"):
        t = (root / "peer-collab-strategizer" / "templates" / rel).read_text(encoding="utf-8")
        assert BLOCK_START in t and "来源覆盖矩阵" in t and "回执路径" in t
    p2 = (root / "peer-collab-strategizer" / "templates" / "phase2-peer.md").read_text(encoding="utf-8")
    assert BLOCK_START in p2 and "身份消歧候选表" in p2 and "空壳降级" in p2


def test_coverage_always_lists_rg_and_chinese_dbs_even_without_lsh_or_enrich(tmp_path: Path):
    import build_coverage_matrix

    cov, block, _ = build_coverage_matrix.build_coverage(tmp_path)
    names = [r["source"] for r in cov["sources"]]
    assert {"CNKI", "万方", "维普", "ResearchGate"} <= set(names)
    rg = next(r for r in cov["sources"] if r["source"] == "ResearchGate")
    assert rg["status"] == "仅人工核验" and rg["category"] == "其他"
    assert "ResearchGate" in block and "仅人工核验" in block


def test_custom_out_places_sd_sidecar_beside_out_file(tmp_path: Path, capsys):
    import build_coverage_matrix

    custom_out = tmp_path / "custom" / "sub" / "my-coverage.json"
    rc = build_coverage_matrix.main([
        "--workdir", str(tmp_path), "--out", str(custom_out), "--sd-author", "谭芳林",
    ])
    summary = json.loads(capsys.readouterr().out)
    assert rc == 0 and Path(summary["out"]) == custom_out
    sd_p = custom_out.parent / "chinese-coverage-sd.md"
    assert sd_p.is_file() and summary["sd_file"].endswith("chinese-coverage-sd.md")
    assert "谭芳林" in sd_p.read_text(encoding="utf-8")

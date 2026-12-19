from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

import agent_run
import build_deliverables
import extract_evidence_sections


def _noisy_paginated_text() -> str:
    return (
        "--- Page 1 ---\n"
        "## 一、绿竹产业发展概况\n\n"
        "2024 年报奖材料第一部分为绿竹产业，绿竹种植面积与产量数据如下。绿竹年产值 0.91 亿元。\n\n"
        "--- Page 2 ---\n"
        "## 一、绿竹产业发展概况（续）\n\n"
        "绿竹病虫害防治与绿竹加工基地建设情况。绿竹机械化率为 0.91。\n\n"
        "--- Page 5 ---\n"
        "## 三、互花米草除治示范与成效\n\n"
        "互花米草除治区采用乡土植被快速恢复技术，互花米草治理成活率达 87.5%，3 亩/小时作业效率显著。"
        "乡土植被恢复保存率 0.53，互花米草复发率显著下降。\n"
    )


def test_toc_then_targeted_extract_skips_bamboo_noise_and_keeps_pages():
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "award_report.txt"
        p.write_text(_noisy_paginated_text(), encoding="utf-8")

        toc = extract_evidence_sections.extract(p, toc=True)
        assert toc["mode"] == "toc" and toc["total_pages"] == 3
        assert 1 <= len(toc["sections"]) <= toc["total_passages"] and all(s["pages"] for s in toc["sections"])
        assert any("互花米草" in s["section"] and 5 in s["pages"] for s in toc["sections"])

        res = extract_evidence_sections.extract(
            p, queries=["互花米草 成活率"], top_k=3, max_chars=1200, context_chars=300,
        )
        assert res["items"], res
        first = res["items"][0]
        assert first["page"] == 5, f"首条命中必须落在互花米草第 5 页而非绿竹页: {first}"
        assert "互花米草" in first["text"] and "87.5%" in first["text"]
        assert res["total_chars_emitted"] <= 1200 and sum(len(i["text"]) for i in res["items"]) <= 1200
        assert first["section"] and first["source"] == "award_report.txt"

        tiny = extract_evidence_sections.extract(p, queries=["成活率"], top_k=3, max_chars=220)
        assert tiny["total_chars_emitted"] <= 220
        assert all(i["page"] == 5 and i["section"] for i in tiny["items"])

        none = extract_evidence_sections.extract(p, queries=["量子引力波不存在词"], top_k=3, max_chars=1000)
        assert none["items"] == [] and "未检索到" in none["message"]


def test_mineru_json_page_idx_and_missing_pdf_dep_message(tmp_path: Path):
    jf = tmp_path / "mineru_content_list.json"
    jf.write_text(json.dumps([
        {"type": "text", "text": "前言绿竹部分", "page_idx": 0},
        {"type": "text", "text": "互花米草治理专节内容", "page_idx": 7},
    ], ensure_ascii=False), encoding="utf-8")
    res = extract_evidence_sections.extract(jf, queries=["互花米草"], max_chars=500)
    assert res["items"] and res["items"][0]["page"] == 8

    has_pdf_lib = importlib.util.find_spec("fitz") is not None or importlib.util.find_spec("pypdf") is not None
    if not has_pdf_lib:
        pdf = tmp_path / "dummy.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        with pytest.raises(RuntimeError, match="pymupdf"):
            extract_evidence_sections.extract(pdf, queries=["互花米草"])
        assert extract_evidence_sections.main(["--input", str(pdf), "--query", "互花米草"]) == 2


def _entry(eid: str, title: str, conf: int = 85, grade: str = "A", url: str = "", manual: str = "否", page: int | None = None) -> str:
    vp = f"{url} 检索于 2026-12-19" if url else "内部访谈核验"
    pg_text = f"（见原文第 {page} 页）" if page else ""
    return (
        "```text\n"
        f"{eid}: {title}{pg_text}\n"
        f"├── 信源等级: {grade}\n"
        f"├── 置信度: {conf}%\n"
        "├── 数据类别归属: D1\n"
        "├── 互补性贡献: ★★★★☆\n"
        "├── 独立性影响评估: 低\n"
        f"├── 需人工验证: {manual}\n"
        f"├── 验证路径: {vp}\n"
        "└── 时效性/衰退风险: 12 个月\n"
        "```\n\n"
    )


def _rich_final_report() -> str:
    parts = [
        "# SWOT × 合作模式终稿\n\n## 0. 报告元信息\n\n| 字段 | 内容 |\n|---|---|\n| 本团队 | 团队 A |\n\n",
        "## 1. 合作点与风险\n\n",
        _entry("SWOT-S-01", "互花米草除治区乡土植被恢复方法互补最强", conf=90, grade="A", url="https://doi.org/10.1/s1", manual="是", page=5),
        _entry("SWOT-S-02", "生态监测平台与恢复示范地互补", conf=86, grade="B", url="https://example.org/s2"),
        _entry("SWOT-S-03", "标准评价体系可互补嵌入", conf=82, grade="B", url="https://example.org/s3"),
        _entry("SWOT-T-01", "第三方署名撞车风险需预先约定规则", conf=78, grade="B", url="https://example.org/t1"),
        _entry("SWOT-T-02", "经费拨付周期错配风险", conf=70, grade="C", url="", manual="是"),
        _entry("SWOT-W-01", "跨区域长期观测数据积累不足", conf=65, grade="C", url=""),
        "| GAP-02 | 未闭合缺口示例 |\n|---|---|\n",
        "## 失信记录\n\n无\n",
    ]
    # GAP table row must form a valid table block
    text = "".join(parts).replace(
        "| GAP-02 | 未闭合缺口示例 |\n|---|---|\n",
        "\n| 编号 | 说明 |\n|---|---|\n| GAP-02 | 未闭合缺口示例 |\n\n",
    )
    return text


def test_three_piece_bundle_via_agent_run_budget_hashes_and_fixed_seed(tmp_path: Path, capsys):
    workdir = tmp_path / "work"
    workdir.mkdir()
    report = workdir / "phase4-swot-final.md"
    report.write_text(_rich_final_report(), encoding="utf-8")

    rc = agent_run.main([
        "--workdir", str(workdir), "bundle", str(report),
        "--out-dir", "output/bundle", "--max-summary-chars", "900", "--top-k", "3",
    ])
    summary = json.loads(capsys.readouterr().out)
    assert rc == 0 and summary["ok"] is True
    out_dir = workdir / "output" / "bundle"
    summary_path = Path(summary["summary"])
    evidence_path = Path(summary["evidence_json"])
    report_copy = Path(summary["report_copy"])
    manifest_path = Path(summary["manifest"])
    audit_path = Path(summary["audit_sample"])
    for p in (summary_path, evidence_path, report_copy, manifest_path, audit_path):
        assert p.is_file(), p

    # 完整报告副本逐字节一致（CRLF/换行原样保留）
    assert report_copy.read_bytes() == report.read_bytes()

    s_text = summary_path.read_text(encoding="utf-8")
    assert len(s_text) <= 900 and summary["summary_budget_ok"] is True
    for heading in ("## 最强合作点", "## 最大风险", "## 下一步", "## 来源覆盖与技能运行"):
        assert heading in s_text
    assert "待人工确认" in s_text and "SWOT-S-01" in s_text

    ev = json.loads(evidence_path.read_text(encoding="utf-8"))
    m = ev["metrics"]
    assert m["anchor_total"] == 6
    assert m["with_url_count"] == 4 and m["with_url_ratio"] == round(4 / 6, 4)
    assert m["grade_distribution"]["A"] == 1 and m["grade_distribution"]["B"] == 3
    assert "不等于事实准确率" in m["metrics_note"]
    e1 = next(x for x in ev["entries"] if x["entry_id"] == "SWOT-S-01")
    assert e1["page"] == 5 and len(e1["fields"]) >= 8 and e1["urls"]

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert hashlib.sha256(evidence_path.read_bytes()).hexdigest() == manifest["files"]["evidence_json"]["sha256"]
    assert hashlib.sha256(report_copy.read_bytes()).hexdigest() == manifest["source_report_sha256"]

    # 固定种子抽检可复现
    audit1 = json.loads(audit_path.read_text(encoding="utf-8"))
    ids1 = [x["entry_id"] for x in audit1["items"]]
    assert audit1["seed"] == 20261219 and len(ids1) == 6 and all(x["human_verdict"] == "" for x in audit1["items"])
    again = build_deliverables.build_bundle(
        report_path=report, workdir=workdir, out_dir=out_dir, max_summary_chars=900,
    )
    audit2 = json.loads(Path(again["audit_sample"]).read_text(encoding="utf-8"))
    assert [x["entry_id"] for x in audit2["items"]] == ids1

    # out-dir 越出 workdir 拒绝写入
    with pytest.raises(ValueError, match="workdir"):
        build_deliverables.build_bundle(report_path=report, workdir=workdir, out_dir=tmp_path / "outside")


def test_bundle_summary_tiny_but_valid_budget_still_has_four_sections(tmp_path: Path):
    report = tmp_path / "r.md"
    report.write_text(_rich_final_report(), encoding="utf-8")
    res = build_deliverables.build_bundle(
        report_path=report, workdir=tmp_path, out_dir=tmp_path / "out_small",
        max_summary_chars=320, top_k=3,
    )
    s = Path(res["summary"]).read_text(encoding="utf-8")
    assert len(s) <= 320
    for h in ("## 最强合作点", "## 最大风险", "## 下一步"):
        assert h in s

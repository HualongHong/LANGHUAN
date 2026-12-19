from __future__ import annotations

from pathlib import Path

import pytest

import lint_report
from conftest import make_valid_report


def rules_of(findings):
    return [f[2] for f in findings]


def test_valid_report_has_zero_findings(valid_report: Path):
    findings, _ = lint_report.lint_file(str(valid_report))
    assert findings == []
    assert lint_report.main(["lint_report.py", str(valid_report)]) == 0


def test_field_8_reports_missing_fields_with_line_number(tmp_path: Path):
    text = make_valid_report().replace("├── 置信度: 80%\n", "", 1)
    path = tmp_path / "missing_field.md"
    path.write_text(text, encoding="utf-8")
    findings, _ = lint_report.lint_file(str(path))
    matched = [f for f in findings if f[2] == "FIELD-8" and f[1] == lint_report.ERROR]
    assert len(matched) == 1
    assert matched[0][0] > 1
    assert lint_report.main(["lint_report.py", str(path)]) == 1


def test_d3456_requires_manual_verification(tmp_path: Path):
    text = make_valid_report().replace("数据类别归属: D1", "数据类别归属: D3", 1).replace(
        "需人工验证: 否（D1 公开事实，抽检即可）", "需人工验证: 否", 1
    )
    path = tmp_path / "d3.md"
    path.write_text(text, encoding="utf-8")
    findings, _ = lint_report.lint_file(str(path))
    assert "D3456-VERIFY" in rules_of(findings)


def test_low_confidence_requires_unavailable_marker(tmp_path: Path):
    text = make_valid_report().replace("置信度: 80%", "置信度: 35%", 1)
    path = tmp_path / "low_conf.md"
    path.write_text(text, encoding="utf-8")
    findings, _ = lint_report.lint_file(str(path))
    assert "CONF-50" in rules_of(findings)


def test_swot_tier3_requires_independence_clause(tmp_path: Path):
    entry = (
        "SWOT-S-01: 联合申报\n"
        "├── 信源等级: B\n"
        "├── 置信度: 80%\n"
        "├── 数据类别归属: D1\n"
        "├── 互补性贡献: ★★★\n"
        "├── 独立性影响评估: 中\n"
        "├── 需人工验证: 是\n"
        "├── 验证路径: https://example.org/a 检索于 2026-12-19\n"
        "├── 合作模式档位: 3\n"
        "└── 时效性/衰退风险: 6 个月\n"
    )
    text = "# 终稿\n\n```text\n" + entry + "```\n\n## 失信记录\n\n无\n"
    path = tmp_path / "swot.md"
    path.write_text(text, encoding="utf-8")
    findings, _ = lint_report.lint_file(str(path))
    assert "INDEP-CLAUSE" in rules_of(findings)


def test_num_dup_in_same_table_block_is_error(tmp_path: Path):
    text = (
        "# 表\n\n| 编号 | 说明 |\n|---|---|\n| GAP-01 | a |\n| GAP-01 | b |\n\n## 失信记录\n\n无\n"
    )
    path = tmp_path / "dup.md"
    path.write_text(text, encoding="utf-8")
    findings, max_num = lint_report.lint_file(str(path))
    assert "NUM-DUP" in rules_of(findings)
    assert max_num["GAP"] == 1


def test_missing_veto_section_is_warn_and_exit_zero(tmp_path: Path):
    text = make_valid_report().replace("## 失信记录\n\n无\n", "")
    path = tmp_path / "no_veto.md"
    path.write_text(text, encoding="utf-8")
    findings, _ = lint_report.lint_file(str(path))
    assert rules_of(findings) == ["VETO-SECTION"]
    assert lint_report.main(["lint_report.py", str(path)]) == 0


def test_missing_file_and_empty_args_exit_codes(tmp_path: Path):
    assert lint_report.main(["lint_report.py"]) == 2
    assert lint_report.main(["lint_report.py", str(tmp_path / "nope.md")]) == 1


@pytest.mark.parametrize("bad_id", ["BAD-01", "X-1:"])
def test_non_entry_ids_ignored(bad_id: str, tmp_path: Path):
    text = f"# 测试\n\n```text\n{bad_id} 普通文本\n```\n\n## 失信记录\n\n无\n"
    path = tmp_path / "plain.md"
    path.write_text(text, encoding="utf-8")
    findings, _ = lint_report.lint_file(str(path))
    assert "FIELD-8" not in rules_of(findings)

from __future__ import annotations

import json
from pathlib import Path

import lint_report
from conftest import make_valid_report


def _entry_block(eid: str, with_url: bool = True) -> str:
    url_line = "https://example.org/ref 检索于 2026-12-19" if with_url else "内部专家访谈（未附公开链接）"
    return (
        "```text\n"
        f"{eid}: 示例锚点内容\n"
        "├── 信源等级: B\n"
        "├── 置信度: 80%\n"
        "├── 数据类别归属: D1\n"
        "├── 互补性贡献: ★★☆\n"
        "├── 独立性影响评估: 低\n"
        "├── 需人工验证: 否\n"
        f"├── 验证路径: {url_line}\n"
        "└── 时效性/衰退风险: 12 个月\n"
        "```\n\n"
    )


def test_lint_json_hints_line_numbers_and_untruncated_json_out(tmp_path: Path, capsys):
    text = "# 多错报告\n\n## 已确认事实\n\n" + "".join(_entry_block(f"P-事实-{i:02d}", with_url=False) for i in range(1, 13))
    # 无失信记录节 -> 另有 VETO-SECTION WARN
    p = tmp_path / "many_errors.md"
    p.write_text(text, encoding="utf-8")
    jout = tmp_path / "nested" / "full.json"

    rc = lint_report.main([
        "lint_report.py", str(p), "--json", "--max-findings", "3", "--json-out", str(jout),
    ])
    out = capsys.readouterr().out
    data = json.loads(out)
    assert rc == 1 and data["ok"] is False
    assert data["total_errors"] >= 12 and data["findings_total"] > 3
    assert len(data["findings"]) == 3 and data["truncated"] is True
    for item in data["findings"]:
        assert set(("rule", "level", "file", "line", "message", "hint")) <= set(item)
        assert item["line"] >= 1 and item["hint"]

    saved = json.loads(jout.read_text(encoding="utf-8"))
    assert len(saved["findings"]) == saved["findings_total"] == data["findings_total"]
    assert saved["truncated"] is False, "--json-out 必须保留完整未截断发现列表"
    assert any(f["rule"] == "VETO-SECTION" for f in saved["findings"])


def test_fix_dry_run_then_apply_never_fabricates_facts_and_keeps_backup(tmp_path: Path, capsys):
    text = "# 缺事实要素报告\n\n## 已确认事实\n\n" + _entry_block("P-事实-01", with_url=False)
    # 再加行尾空白测试空白修复
    text = text.replace("├── 信源等级: B\n", "├── 信源等级: B   \n", 1)
    p = tmp_path / "report_to_fix.md"
    p.write_text(text, encoding="utf-8")
    before_bytes = p.read_bytes()

    rc_dry = lint_report.main(["lint_report.py", str(p), "--fix"])
    assert rc_dry == 1  # 事实性错误仍在，退出码保持 1
    assert p.read_bytes() == before_bytes, "dry-run 绝不能写盘"

    capsys.readouterr()
    rc_apply = lint_report.main(["lint_report.py", str(p), "--fix", "--apply", "--json"])
    out_json = json.loads(capsys.readouterr().out)
    assert rc_apply == 1 and out_json["files"][0]["fix"]["applied"] is True

    after_text = p.read_text(encoding="utf-8")
    assert "## 失信记录" in after_text
    assert "├── 信源等级: B\n" in after_text  # 行尾空白已去
    assert "https://" not in after_text, "--fix 严禁编造 URL"
    assert "P-事实-01" in after_text and "置信度: 80%" in after_text

    findings, _ = lint_report.lint_file(str(p))
    rules = [f[2] for f in findings]
    assert "VETO-SECTION" not in rules and "FACT-CARD" in rules

    # 备份目录存在且备份文件与修复前字节完全一致
    backups = list(tmp_path.glob(".lint-backup-*/report_to_fix.md"))
    assert len(backups) == 1 and backups[0].read_bytes() == before_bytes

    # 再次 --fix 幂等：无新变化
    fixed_bytes = p.read_bytes()
    assert lint_report.main(["lint_report.py", str(p), "--fix"]) in (1, 0)
    assert p.read_bytes() == fixed_bytes


def test_fix_dry_run_prints_diff_and_json_fix_payload(tmp_path: Path, capsys):
    p = tmp_path / "noveto.md"
    p.write_text(make_valid_report().replace("## 失信记录\n\n无\n", ""), encoding="utf-8")
    rc = lint_report.main(["lint_report.py", str(p), "--fix"])
    out = capsys.readouterr().out
    assert rc == 0  # 原本只有 WARN，修脚手架后 WARN 消除 -> 0
    assert "--- a/" in out and "+++ b/" in out and "[dry-run]" in out

    rc2 = lint_report.main(["lint_report.py", str(p), "--fix", "--apply", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc2 == 0 and data["ok"] is True
    assert data["files"][0]["fix"]["applied"] is True and data["files"][0]["fix"]["backup"]


def test_disambig_warn_for_zero_works_orcid_row_and_resolves_with_note(tmp_path: Path):
    table = (
        "| ORCID iD | 成员 | works 总数 | 处理 |\n|---|---|---|---|\n"
        "| 0000-0002-1111-2222 | 张三 | 0 | 直接采用 |\n"
    )
    p = tmp_path / "orcid.md"
    p.write_text("# 画像\n\n" + table + "\n## 失信记录\n\n无\n", encoding="utf-8")
    findings, _ = lint_report.lint_file(str(p))
    warns = [f for f in findings if f[2] == "DISAMBIG-WARN" and f[1] == lint_report.WARN]
    assert len(warns) == 1 and warns[0][0] == 5

    p.write_text("# 画像\n\n" + table.replace("直接采用", "空壳降级转 OpenAlex 交叉验证") + "\n## 失信记录\n\n无\n", encoding="utf-8")
    findings2, _ = lint_report.lint_file(str(p))
    assert not [f for f in findings2 if f[2] == "DISAMBIG-WARN"]

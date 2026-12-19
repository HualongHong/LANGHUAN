"""Markdown 表格解析与「运行回执 + 来源覆盖」首页区块渲染/幂等更新（纯标准库）。"""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

BLOCK_START = "<!-- LANGHUAN:EVIDENCE-SUMMARY-START -->"
BLOCK_END = "<!-- LANGHUAN:EVIDENCE-SUMMARY-END -->"

RECEIPT_HEADERS = ["技能名", "状态", "回执路径", "输入规模/记录数", "未运行原因"]
COVERAGE_HEADERS = ["数据源", "类别", "状态", "有效记录数", "证据/回执路径", "说明", "关联 SD 编号"]

SEP_CELL_RE = re.compile(r"^:?-+:?$")


def escape_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def split_md_row(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped.startswith("|"):
        return []
    parts = re.split(r"(?<!\\)\|", stripped)
    if parts and not parts[0].strip():
        parts = parts[1:]
    if parts and not parts[-1].strip():
        parts = parts[:-1]
    return [p.strip().replace("\\|", "|") for p in parts]


def is_separator_cells(cells: list[str]) -> bool:
    return bool(cells) and all(SEP_CELL_RE.match(c.replace(" ", "")) for c in cells)


def iter_tables(lines: list[str]) -> list[dict[str, Any]]:
    tables: list[dict[str, Any]] = []
    i = 0
    n = len(lines)
    in_code = False
    while i < n:
        if lines[i].strip().startswith("```"):
            in_code = not in_code
            i += 1
            continue
        if in_code or not lines[i].strip().startswith("|"):
            i += 1
            continue
        start = i
        block: list[tuple[int, list[str]]] = []
        while i < n and lines[i].strip().startswith("|"):
            block.append((i + 1, split_md_row(lines[i])))
            i += 1
        if len(block) >= 2 and is_separator_cells(block[1][1]):
            headers = block[0][1]
            rows = [(ln, cells) for ln, cells in block[2:]]
            tables.append({"start_line": start + 1, "headers": headers, "rows": rows})
    return tables


def _col_index(headers: list[str], *keyword_groups: tuple[str, ...]) -> Optional[int]:
    for idx, h in enumerate(headers):
        if all(any(k in h for k in group) for group in keyword_groups):
            return idx
    return None


def find_receipt_table(lines: list[str]) -> Optional[dict[str, Any]]:
    for table in iter_tables(lines):
        headers = table["headers"]
        s = _col_index(headers, ("技能",))
        st = _col_index(headers, ("状态", "结论"))
        r = _col_index(headers, ("回执",))
        if s is not None and st is not None and r is not None:
            table["cols"] = {
                "skill": s,
                "status": st,
                "receipt": r,
                "reason": _col_index(headers, ("未运行原因", "原因", "说明")) if _col_index(headers, ("未运行原因", "原因", "说明")) is not None else 4,
            }
            return table
    return None


def find_coverage_table(lines: list[str]) -> Optional[dict[str, Any]]:
    for table in iter_tables(lines):
        headers = table["headers"]
        s = _col_index(headers, ("数据源",))
        cat = _col_index(headers, ("类别",))
        st = _col_index(headers, ("状态",))
        if s is not None and cat is not None and st is not None:
            cols = {
                "source": s,
                "category": cat,
                "status": st,
                "count": _col_index(headers, ("记录数", "数量")) if _col_index(headers, ("记录数", "数量")) is not None else 3,
                "evidence": _col_index(headers, ("证据", "回执")),
                "note": _col_index(headers, ("说明", "原因", "缺口")),
                "sd": _col_index(headers, ("SD",)),
            }
            if None in (cols["count"], cols["sd"]):
                continue
            table["cols"] = cols
            return table
    return None


def render_markdown_table(headers: list[str], rows: Iterable[Iterable[Any]]) -> str:
    out = [
        "| " + " | ".join(escape_cell(h) for h in headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
    ]
    for row in rows:
        cells = list(row)
        if len(cells) < len(headers):
            cells += [""] * (len(headers) - len(cells))
        out.append("| " + " | ".join(escape_cell(c) for c in cells[: len(headers)]) + " |")
    return "\n".join(out)


def render_evidence_block(receipt_rows: list[dict[str, Any]], coverage: dict[str, Any]) -> str:
    r_table_rows = []
    for r in receipt_rows:
        r_table_rows.append([
            r.get("skill", ""),
            r.get("status", ""),
            r.get("receipt", ""),
            r.get("records", "-"),
            r.get("reason", ""),
        ])
    c_table_rows = []
    for c in coverage.get("sources", []):
        c_table_rows.append([
            c.get("source", ""),
            c.get("category", "其他"),
            c.get("status", ""),
            c.get("record_count", 0),
            c.get("evidence", ""),
            c.get("note", ""),
            c.get("sd_id", ""),
        ])

    zh_names = coverage.get("zh_ok_sources") or []
    en_names = coverage.get("en_ok_sources") or []
    summary = coverage.get("summary_text") or (
        f"已覆盖中文源 {len(zh_names)} 个（{'、'.join(zh_names) or '无'}）、英文源 {len(en_names)} 个"
        f"（{'、'.join(en_names) or '无'}）；中文文献覆盖缺口："
        + (coverage.get("gap_text") or ("无（达到 ≥2 中文源 + ≥1 英文源目标）" if coverage.get("meets_target") else "未达标，见未运行/失败项与 SD 代检编号"))
    )
    parts = [
        BLOCK_START,
        "### 0.A 实际使用/未使用技能（运行回执）",
        "",
        render_markdown_table(RECEIPT_HEADERS, r_table_rows),
        "",
        "### 0.B 来源覆盖矩阵（中文文献覆盖缺口与信源状态）",
        "",
        render_markdown_table(COVERAGE_HEADERS, c_table_rows),
        "",
        f"> 来源覆盖结论：{escape_cell(summary)}",
        BLOCK_END,
    ]
    return "\n".join(parts)


def upsert_evidence_block(text: str, block_md: str) -> str:
    has_start = BLOCK_START in text
    has_end = BLOCK_END in text
    if has_start != has_end:
        raise ValueError("报告含单边 LANGHUAN:EVIDENCE-SUMMARY 标记，已中止以防误覆盖正文")
    if has_start and has_end:
        start = text.index(BLOCK_START)
        end = text.index(BLOCK_END, start) + len(BLOCK_END)
        return text[:start] + block_md + text[end:]

    lines = text.splitlines()
    insert_idx = None
    for i, line in enumerate(lines):
        if line.startswith("## ") and re.match(r"^##\s+0[.、\s]", line):
            insert_idx = i + 1
            break
    if insert_idx is None:
        for i, line in enumerate(lines):
            if line.startswith("# "):
                insert_idx = i + 1
                break
    if insert_idx is None:
        insert_idx = 0
    new_lines = lines[:insert_idx] + ["", block_md, ""] + lines[insert_idx:]
    return "\n".join(new_lines) + ("\n" if text.endswith("\n") else "")

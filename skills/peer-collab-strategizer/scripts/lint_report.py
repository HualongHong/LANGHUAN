#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lint_report.py — PCS 报告合规校验脚本（八字段锚点 + 编排回执 + 覆盖矩阵 + 消歧 + JSON/安全修复）

用法:
    python scripts/lint_report.py output/*.md [更多报告文件...]
    python scripts/lint_report.py output/final.md --workdir . --require-skill langhuan-lit-scout-harvester --require-coverage
    python scripts/lint_report.py output/final.md --json --max-findings 20 --json-out lint.json
    python scripts/lint_report.py output/final.md --fix            # dry-run，仅打印 diff
    python scripts/lint_report.py output/final.md --fix --apply     # 备份后原子写回安全结构修复

基础规则（原有八规则，默认行为向后兼容）:
    FIELD-8 / FACT-CARD / D3456-VERIFY / CONF-50 / INDEP-CLAUSE / NUM-DUP (ERROR)，ADAPT-RULE / VETO-SECTION (WARN)

新增规则:
    SKILL-RECEIPT   (ERROR/WARN) 「实际使用/未使用技能」回执表一致性；标称已运行须有 workdir 内有效回执；
                  --require-skill 强制指定技能已运行成功；--strict-receipt 强制要求表存在。
                  缺表默认在非终稿静默、终稿 WARN，保持旧报告兼容。
    SOURCE-COVERAGE (ERROR/WARN) 来源覆盖矩阵：成功源记录数非负整数、证据文件存在且 LSH 回执记录数一致、
                  中文库成功行与 LSH 技能状态不矛盾、不得虚假声称中文已全量覆盖；--require-coverage 强制要求表存在。
                  中文源 < --min-zh（默认 2）时须给出缺口原因或 SD 编号（不强迫突破付费墙，只禁止静默缺口）。
    DISAMBIG-WARN   (WARN) ORCID 聚合表中 works 总数为 0 的空壳记录未在同行注明降级/排除处理。

--fix 安全边界：只追加「失信记录」空小节脚手架（带人工填写提示，不代写事实结论）与去除行尾空白；
绝不自动添加/修改 URL、检索日期、置信度、数据类别或核验结论。默认 dry-run 输出 unified diff，
加 --apply 才写回并先备份到 <报告目录>/.lint-backup-<时间戳>/。

Python 3.14+（兼容 3.12 语法），纯标准库，零第三方依赖。
"""

from __future__ import annotations

import argparse
import difflib
import io
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

# ---------------------------------------------------------------------------
# 常量与正则
# ---------------------------------------------------------------------------

REQUIRED_FIELDS = [
    "信源等级",
    "置信度",
    "数据类别归属",
    "互补性贡献",
    "独立性影响评估",
    "需人工验证",
    "验证路径",
    "时效性/衰退风险",
]

ENTRY_RE = re.compile(r"^(?:SWOT|S|P|L)-(?:[^\s:：]+-)*\d+\s*[:：]")
SD_BLOCK_RE = re.compile(r"^SD-\d+\s*[:：]")

HEADING_RE = re.compile(r"^#{1,6}\s")
FIELD_RE = re.compile(r"^[├└]──\s*([^\s:：]+)\s*[:：]")

URL_RE = re.compile(r"https?://")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
CONF_RE = re.compile(r"(\d+)\s*%")
D3456_RE = re.compile(r"D[3456]")

ID_PREFIXES = ("GAP", "VT", "SD", "VETO")
ID_ANY_RE = re.compile(r"((?:GAP|VT|SD|VETO))-(\d+)")
ID_TABLE_HEAD_RE = re.compile(r"^\s*\|\s*\**((?:GAP|VT|SD|VETO)-\d+)")
ID_BOLD_RE = re.compile(r"\*\*((?:GAP|VT|SD|VETO)-\d+)")
SD_ID_RE = re.compile(r"\bSD-\d+\b")

ADAPT_KEYWORDS = ("团队适配度结论", "合作模式推荐")
ADAPT_NEGATIONS = ("未", "不", "禁止", "仅", "草稿禁止", "不含")

TIER_FIELD = "合作模式档位"
INDEP_CLAUSE_FIELD = "独立性保障条款"
TIER_NUM_RE = re.compile(r"\d+")

ERROR = "ERROR"
WARN = "WARN"
INFO = "INFO"

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

try:
    from report_blocks import find_coverage_table, find_receipt_table
except ImportError:  # pragma: no cover - 打包后 scripts 平级时上面已可导入
    find_coverage_table = None
    find_receipt_table = None

RULE_HINTS = {
    "FIELD-8": "补齐代码块内八字段（信源等级/置信度/数据类别归属/互补性贡献/独立性影响评估/需人工验证/验证路径/时效性·衰退风险），格式用 ├── 字段: 值",
    "FACT-CARD": "在「已确认事实」条目内补充原始 http(s) 证据链接与检索日期（YYYY-MM-DD 或写明“检索于”），未核实条目移出该小节",
    "D3456-VERIFY": "D3/D4/D5/D6 类内部/隐性数据无法由 LLM 直接证实，把该行改为「需人工验证: 是」并在验证路径写明人工核验方式",
    "CONF-50": "置信度低于 50% 的假设须在条目正文中显式标注「不可用」，或经人工验证提升置信度并注明依据",
    "ADAPT-RULE": "草稿阶段不得下团队适配度结论或模式推荐；改为描述线索锚点，或加否定/禁止说明并在人工终稿阶段再下结论",
    "INDEP-CLAUSE": "合作模式档位 ≥3 的 SWOT 条目须在「独立性保障条款」字段按编号引用 IC-01~IC-05 等具体条款",
    "NUM-DUP": "同一张 Markdown 表格内 GAP/VT/SD/VETO 编号重复定义：合并重复行或重排为跨表不冲突的新编号",
    "VETO-SECTION": "补充「## 失信记录」小节；确认无失信/否决事件时由人工填写「无」，可先用 --fix 生成空小节脚手架",
    "IO": "检查文件路径与读写权限；确认相对路径相对当前目录或 --workdir 可解析",
    "SKILL-RECEIPT": "在报告第 0 节放入「实际使用/未使用技能」表；已运行行填 workdir 内真实回执相对路径（由 agent_run.py 自动生成），未运行行写明具体原因",
    "SOURCE-COVERAGE": "用 scripts/build_coverage_matrix.py 从 LSH 回执与采集 JSON 生成覆盖矩阵并 --report 回写首页；人工核对中文源计数与证据路径，不手填未运行的源",
    "DISAMBIG-WARN": "该 ORCID 公开成果为 0（疑似空壳），改用 OpenAlex 作者 ID + 机构/代表作交叉验证，并在该行注明「空壳降级」或排除理由",
}


def hint_for(rule: str) -> str:
    return RULE_HINTS.get(rule, "按规则描述修正对应行内容后重新运行 lint")


# ---------------------------------------------------------------------------
# 解析（与原实现保持一致）
# ---------------------------------------------------------------------------

class Entry(object):
    def __init__(self, entry_id, start_line):
        self.entry_id = entry_id
        self.start_line = start_line
        self.lines = []
        self.confirmed = False

    @property
    def text(self):
        return "\n".join(self.lines)

    def fields(self):
        result = {}
        for line in self.lines:
            m = FIELD_RE.match(line.strip())
            if m:
                name = m.group(1)
                value = line.strip()[m.end():].strip()
                result[name] = value
        return result

    def field_line(self, name):
        for offset, line in enumerate(self.lines):
            m = FIELD_RE.match(line.strip())
            if m and m.group(1) == name:
                return self.start_line + offset
        return self.start_line


def parse_entries(lines):
    entries = []
    in_code = False
    current = None
    in_confirmed = False

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not in_code and HEADING_RE.match(stripped):
            in_confirmed = "已确认事实" in stripped
        if stripped.startswith("```"):
            if in_code:
                if current is not None:
                    entries.append(current)
                    current = None
                in_code = False
            else:
                in_code = True
            continue
        if in_code:
            if current is None:
                if ENTRY_RE.match(stripped):
                    entry_id = re.split(r"[:：]", stripped, maxsplit=1)[0].strip()
                    current = Entry(entry_id, idx + 1)
                    current.confirmed = in_confirmed
                    current.lines.append(line)
            else:
                current.lines.append(line)
    if current is not None:
        entries.append(current)
    return entries


# ---------------------------------------------------------------------------
# 原有八规则（保持不变）
# ---------------------------------------------------------------------------

def check_field_8(entry, findings):
    fields = entry.fields()
    missing = [f for f in REQUIRED_FIELDS if f not in fields]
    if missing:
        findings.append((
            entry.start_line, ERROR, "FIELD-8",
            "条目 %s 缺少必填字段: %s" % (entry.entry_id, "、".join(missing)),
        ))


def check_fact_card(entry, findings):
    if not entry.confirmed:
        return
    text = entry.text
    has_url = bool(URL_RE.search(text))
    has_date = bool("检索于" in text or DATE_RE.search(text))
    if not (has_url and has_date):
        lack = []
        if not has_url:
            lack.append("http(s) URL")
        if not has_date:
            lack.append("检索日期（YYYY-MM-DD 或“检索于”）")
        findings.append((
            entry.start_line, ERROR, "FACT-CARD",
            "“已确认事实”条目 %s 缺少事实卡要素: %s" % (entry.entry_id, "、".join(lack)),
        ))


def check_d3456_verify(entry, findings):
    fields = entry.fields()
    category = fields.get("数据类别归属", "")
    if D3456_RE.search(category):
        verify = fields.get("需人工验证", "")
        if not verify.startswith("是"):
            findings.append((
                entry.field_line("需人工验证"), ERROR, "D3456-VERIFY",
                "条目 %s 数据类别归属含 D3/D4/D5/D6（%s），但需人工验证为“%s”，应为“是”"
                % (entry.entry_id, category, verify or "缺失"),
            ))


def check_conf_50(entry, findings):
    fields = entry.fields()
    conf = fields.get("置信度", "")
    m = CONF_RE.search(conf)
    if not m:
        return
    if int(m.group(1)) < 50 and "不可用" not in entry.text:
        findings.append((
            entry.field_line("置信度"), ERROR, "CONF-50",
            "条目 %s 置信度 %s%% <50%%，但条目文本中未标记“不可用”（触发规则1）"
            % (entry.entry_id, m.group(1)),
        ))


def check_adapt_rule(path, lines, findings):
    base = os.path.basename(path).lower()
    is_draft = ("draft" in base) or ("草稿" in base)
    if not is_draft:
        head = "\n".join(lines[:15])
        is_draft = ("draft" in head.lower()) or ("草稿" in head)
    if not is_draft:
        return
    for idx, line in enumerate(lines, 1):
        if any(kw in line for kw in ADAPT_KEYWORDS):
            if not any(neg in line for neg in ADAPT_NEGATIONS):
                findings.append((
                    idx, WARN, "ADAPT-RULE",
                    "草稿文件中出现团队适配度结论/合作模式推荐相关表述且同行未见否定词，"
                    "请人工确认未输出团队适配度结论/合作模式推荐（铁律）",
                ))


def check_indep_clause(entry, findings):
    if not entry.entry_id.startswith("SWOT-"):
        return
    fields = entry.fields()
    tier_raw = fields.get(TIER_FIELD, "")
    tiers = [int(n) for n in TIER_NUM_RE.findall(tier_raw)]
    if not tiers or max(tiers) < 3:
        return
    clause = fields.get(INDEP_CLAUSE_FIELD, "").strip()
    if not clause:
        findings.append((
            entry.field_line(TIER_FIELD), ERROR, "INDEP-CLAUSE",
            "条目 %s 合作模式档位 %d ≥3（%s），必须附独立性保障条款引用"
            "（字段 %s，见 methodology 独立性保障清单），缺即不合规"
            % (entry.entry_id, max(tiers), tier_raw, INDEP_CLAUSE_FIELD),
        ))


def check_num_dup(path, lines, findings):
    def_lines = {}
    max_num = {}

    block_id = 0
    in_table = False
    for idx, line in enumerate(lines, 1):
        if line.strip().startswith("|"):
            if not in_table:
                block_id += 1
                in_table = True
            seen_here = set()
            m = ID_TABLE_HEAD_RE.match(line)
            if m:
                seen_here.add(m.group(1))
            for b in ID_BOLD_RE.findall(line):
                seen_here.add(b)
            for ident in seen_here:
                def_lines.setdefault(ident, {}).setdefault(block_id, []).append(idx)
        else:
            in_table = False
        for m_id in ID_ANY_RE.finditer(line):
            if line[m_id.end():].lstrip().startswith("起"):
                continue
            prefix, num = m_id.group(1), m_id.group(2)
            n = int(num)
            if n > max_num.get(prefix, 0):
                max_num[prefix] = n

    for ident in sorted(def_lines):
        for locs in def_lines[ident].values():
            if len(locs) > 1:
                findings.append((
                    locs[0], ERROR, "NUM-DUP",
                    "编号 %s 在同一表格块内出现 %d 次（行 %s），编号定义应唯一"
                    % (ident, len(locs), "、".join(str(n) for n in locs)),
                ))
    return max_num


def check_veto_section(lines, findings):
    for line in lines:
        if HEADING_RE.match(line.strip()) and "失信记录" in line:
            return
    findings.append((
        1, WARN, "VETO-SECTION",
        "文件无“失信记录”小节；按本技能 methodology/fact-verification.md §4，"
        "无否决事件时也应保留该节并写“无”",
    ))


# ---------------------------------------------------------------------------
# 新增规则：回执一致性、来源覆盖一致性、空壳 ORCID 消歧提醒
# ---------------------------------------------------------------------------

PLACEHOLDER_MARKERS = ("<填", "<待", "TODO")


def _has_placeholder(text: str) -> bool:
    return any(m in text for m in PLACEHOLDER_MARKERS)


def _cell(cells: list[str], idx) -> str:
    if idx is None or idx < 0 or idx >= len(cells):
        return ""
    return str(cells[idx]).strip()


def _resolve_inside_workdir(ref: str, workdir: Path) -> Path:
    raw = Path(ref.strip().strip("`")).expanduser()
    base = Path(workdir).expanduser().resolve()
    candidate = raw if raw.is_absolute() else (base / raw)
    resolved = candidate.resolve()
    if not resolved.is_relative_to(base):
        raise ValueError(f"路径越出 --workdir（已拒绝读取）: {ref}")
    return resolved


def _is_final_report(path: str) -> bool:
    base = os.path.basename(path).lower()
    return "final" in base or "终稿" in base


def _receipt_table_status(text: str) -> str | None:
    s = text.strip()
    if s.startswith(("未运行", "未使用")):
        return "未运行"
    if s.startswith("已运行"):
        return "已运行"
    if s.startswith("部分"):
        return "部分运行"
    return None


def check_skill_receipts(path, lines, workdir, require_skills, strict_receipt, findings):
    info: dict = {"present": False, "skills": {}}
    table = find_receipt_table(lines) if find_receipt_table is not None else None
    base = Path(workdir or Path(path).resolve().parent).expanduser().resolve()
    if table is None:
        if require_skills or strict_receipt:
            findings.append((1, ERROR, "SKILL-RECEIPT", "缺少「实际使用/未使用技能」回执表（已由参数强制要求）"))
        elif _is_final_report(path):
            findings.append((1, WARN, "SKILL-RECEIPT", "终稿缺少「实际使用/未使用技能」回执表，建议补充或用 --strict-receipt 强制"))
        return info

    info["present"] = True
    cols = table["cols"]
    data_rows = [(ln, cells) for ln, cells in table["rows"] if any(c.strip() for c in cells)]
    if not data_rows:
        findings.append((table["start_line"], ERROR, "SKILL-RECEIPT", "回执表没有任何技能行"))
        return info

    for line_no, cells in data_rows:
        skill = _cell(cells, cols.get("skill")).strip("`").strip()
        status_raw = _cell(cells, cols.get("status"))
        receipt_ref = _cell(cells, cols.get("receipt")).strip("`")
        reason = _cell(cells, cols.get("reason"))
        if _has_placeholder(skill) or _has_placeholder(status_raw) or _has_placeholder(receipt_ref) or _has_placeholder(reason):
            findings.append((line_no, ERROR, "SKILL-RECEIPT", f"回执表第 {line_no} 行含未填写的模板占位符（<填...>）"))
            continue
        if not skill:
            findings.append((line_no, ERROR, "SKILL-RECEIPT", "回执表技能名为空"))
            continue
        status = _receipt_table_status(status_raw)
        if status is None:
            findings.append((line_no, ERROR, "SKILL-RECEIPT", f"技能 {skill} 状态须为「已运行/部分运行/未运行」之一，实际为 {status_raw!r}"))
            continue

        if status == "未运行":
            if not reason or reason in ("-", "—"):
                findings.append((line_no, ERROR, "SKILL-RECEIPT", f"技能 {skill} 声明「未运行」但未在「未运行原因」列写明原因"))
            info["skills"][skill] = status
            continue

        if not receipt_ref or receipt_ref in ("-", "—"):
            findings.append((line_no, ERROR, "SKILL-RECEIPT", f"技能 {skill} 声明「{status}」但未填写回执路径"))
            continue
        try:
            receipt_path = _resolve_inside_workdir(receipt_ref, base)
        except ValueError as exc:
            findings.append((line_no, ERROR, "SKILL-RECEIPT", str(exc)))
            continue
        if not receipt_path.is_file():
            findings.append((line_no, ERROR, "SKILL-RECEIPT", f"技能 {skill} 标称{status}，但回执文件不存在: {receipt_ref}"))
            continue
        try:
            rec = json.loads(receipt_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            findings.append((line_no, ERROR, "SKILL-RECEIPT", f"回执 JSON 无法解析（{receipt_ref}）: {exc}"))
            continue
        if not isinstance(rec, dict) or rec.get("skill") != skill:
            findings.append((line_no, ERROR, "SKILL-RECEIPT", f"回执内 skill={rec.get('skill') if isinstance(rec, dict) else None} 与表中技能 {skill} 不一致"))
            continue
        rec_status = rec.get("status")
        rec_mode = rec.get("mode")
        if status == "已运行" and skill == "langhuan-peer-collab-strategizer" and rec_mode not in ("synthesize", "orchestration", "pipeline", "manual", "orchestrate", "coverage"):
            findings.append((line_no, ERROR, "SKILL-RECEIPT", f"PCS 声明「已运行」，但回执 mode={rec_mode} 不是分析/编排模式（lint 等工具运行不能冒充分析执行）"))
            continue
        if status == "已运行" and (rec_status != "success" or rec_mode == "collect"):
            findings.append((line_no, ERROR, "SKILL-RECEIPT", f"技能 {skill} 声明「已运行」，但回执 status={rec_status}、mode={rec_mode}（须为正式运行且 success）"))
            continue
        if status == "部分运行" and rec_status not in ("success", "partial"):
            findings.append((line_no, ERROR, "SKILL-RECEIPT", f"技能 {skill} 回执 status={rec_status} 不支持「部分运行」声明"))
            continue
        info["skills"][skill] = status

    for req in require_skills or ():
        req_name = str(req).strip()
        if info["skills"].get(req_name) != "已运行":
            findings.append((
                table["start_line"], ERROR, "SKILL-RECEIPT",
                f"强制要求技能 {req_name} 已运行成功（已运行 + success 回执），但表中状态为 {info['skills'].get(req_name) or '未列出'}",
            ))
    return info


def _cov_status(text: str) -> str | None:
    s = text.strip()
    if s == "已运行成功":
        return "success"
    if s == "部分成功":
        return "partial"
    if s == "失败":
        return "failed"
    if s == "未运行":
        return "not_run"
    if s == "无权限":
        return "no_access"
    if s == "仅人工核验":
        return "manual_only"
    return None


def check_source_coverage(path, lines, workdir, require_coverage, min_zh, receipt_info, findings):
    info: dict = {"present": False, "zh_ok": [], "en_ok": []}
    table = find_coverage_table(lines) if find_coverage_table is not None else None
    base = Path(workdir or Path(path).resolve().parent).expanduser().resolve()
    if table is None:
        if require_coverage:
            findings.append((1, ERROR, "SOURCE-COVERAGE", "缺少首页「来源覆盖矩阵」（已由 --require-coverage 强制要求）"))
        elif _is_final_report(path):
            findings.append((1, WARN, "SOURCE-COVERAGE", "终稿缺少「来源覆盖矩阵」，建议用 build_coverage_matrix.py --report 生成"))
        return info

    info["present"] = True
    cols = table["cols"]
    zh_ok: set[str] = set()
    en_ok: set[str] = set()
    sd_ids_in_table: list[str] = []
    chinese_gap_explained = False
    chinese_rows_seen = 0

    for line_no, cells in table["rows"]:
        if not any(c.strip() for c in cells):
            continue
        source = _cell(cells, cols.get("source"))
        cat = _cell(cells, cols.get("category"))
        st_raw = _cell(cells, cols.get("status"))
        count_raw = _cell(cells, cols.get("count"))
        evidence = _cell(cells, cols.get("evidence"))
        note = _cell(cells, cols.get("note"))
        sd_cell = _cell(cells, cols.get("sd"))

        if any(_has_placeholder(v) for v in (source, cat, st_raw, count_raw)):
            findings.append((line_no, ERROR, "SOURCE-COVERAGE", f"覆盖矩阵第 {line_no} 行含未填写占位符（<填...>）"))
            continue
        st = _cov_status(st_raw)
        if st is None:
            findings.append((line_no, ERROR, "SOURCE-COVERAGE", f"数据源 {source} 状态须为「已运行成功/部分成功/失败/未运行/无权限/仅人工核验」，实际 {st_raw!r}"))
            continue
        try:
            count = int(count_raw)
            if count < 0:
                raise ValueError
        except ValueError:
            findings.append((line_no, ERROR, "SOURCE-COVERAGE", f"数据源 {source} 的有效记录数须为非负整数，实际 {count_raw!r}"))
            continue

        is_zh = cat.startswith("中文")
        is_en = cat.startswith("英文")
        if is_zh:
            chinese_rows_seen += 1
        if st in ("success", "partial"):
            if is_zh:
                zh_ok.add(source)
            elif is_en:
                en_ok.add(source)

            looks_like_file = bool(evidence) and (
                evidence.endswith((".json", ".csv", ".jsonl")) or "/" in evidence or "\\" in evidence
            )
            if looks_like_file:
                try:
                    ev_path = _resolve_inside_workdir(evidence, base)
                except ValueError as exc:
                    findings.append((line_no, ERROR, "SOURCE-COVERAGE", str(exc)))
                    continue
                if not ev_path.is_file():
                    findings.append((line_no, ERROR, "SOURCE-COVERAGE", f"数据源 {source} 标为成功，但证据文件不存在: {evidence}"))
                elif evidence.endswith(".json") and "langhuan-lit-scout-harvester" in ev_path.name:
                    try:
                        lsh_rec = json.loads(ev_path.read_text(encoding="utf-8"))
                        rec_n = lsh_rec.get("record_count")
                        if isinstance(rec_n, int) and rec_n != count:
                            findings.append((line_no, ERROR, "SOURCE-COVERAGE", f"数据源 {source} 表中记录数 {count} 与 LSH 回执 record_count={rec_n} 不一致"))
                        if lsh_rec.get("status") not in ("success", "partial"):
                            findings.append((line_no, ERROR, "SOURCE-COVERAGE", f"数据源 {source} 证据回执状态为 {lsh_rec.get('status')}，非成功/部分成功"))
                    except (OSError, json.JSONDecodeError) as exc:
                        findings.append((line_no, ERROR, "SOURCE-COVERAGE", f"LSH 证据回执无法解析: {exc}"))
            elif not evidence and not note:
                findings.append((line_no, ERROR, "SOURCE-COVERAGE", f"数据源 {source} 标为成功但缺证据路径或说明"))
            elif is_zh and (source in ("CNKI", "万方", "维普")) and receipt_info.get("skills", {}).get("langhuan-lit-scout-harvester") == "未运行":
                findings.append((line_no, ERROR, "SOURCE-COVERAGE", f"中文源 {source} 标称已运行成功，但技能回执表标 LSH 未运行，前后矛盾"))
        else:
            if not note or note in ("-", "—"):
                findings.append((line_no, ERROR, "SOURCE-COVERAGE", f"未成功运行的数据源 {source}（{st_raw}）须在「说明」列写明失败/未用/无权限原因"))
            elif note:
                chinese_gap_explained = chinese_gap_explained or is_zh

        for sid in SD_ID_RE.findall(sd_cell):
            if sid not in sd_ids_in_table:
                sd_ids_in_table.append(sid)

    info["zh_ok"] = sorted(zh_ok)
    info["en_ok"] = sorted(en_ok)
    info["sd_ids"] = sd_ids_in_table

    claim_full = any(
        ("中文文献已全量" in ln or "中文文献已全覆盖" in ln or "中文文献全覆盖" in ln)
        and not any(neg in ln for neg in ("未", "不", "尚未"))
        for ln in lines
    )
    if claim_full and (len(zh_ok) < 2 or len(en_ok) < 1):
        findings.append((1, ERROR, "SOURCE-COVERAGE", f"报告声称中文文献已全量/全覆盖，但矩阵实际成功中文源仅 {len(zh_ok)} 个、英文源 {len(en_ok)} 个"))

    has_sd = bool(sd_ids_in_table)
    if chinese_rows_seen >= 0 and len(zh_ok) < min_zh and not has_sd and not chinese_gap_explained:
        level = ERROR if require_coverage else WARN
        findings.append((
            table["start_line"], level, "SOURCE-COVERAGE",
            f"成功覆盖中文源 {len(zh_ok)} 个（目标 ≥{min_zh}），但矩阵未给出未达标中文行的缺口原因或 SD 代检编号",
        ))
    return info


def check_disambiguation(lines, findings):
    if find_receipt_table is None:
        return
    # 直接扫描含 ORCID 与 works 列表头的 Markdown 表（不依赖证据区块辅助函数，避免误匹配）
    from report_blocks import iter_tables
    for table in iter_tables(lines):
        headers = table["headers"]
        works_col = next((i for i, h in enumerate(headers) if "works" in h.lower() and ("总数" in h or "数" in h or h.lower() == "works")), None)
        orcid_col = next((i for i, h in enumerate(headers) if "orcid" in h.lower()), None)
        if works_col is None or orcid_col is None:
            continue
        for line_no, cells in table["rows"]:
            count_val = _cell(cells, works_col).replace("*", "").strip()
            if count_val == "0":
                row_text = " ".join(cells)
                if not any(k in row_text for k in ("降级", "空壳", "排除", "不采用", "交叉验证", "不采信")):
                    findings.append((
                        line_no, WARN, "DISAMBIG-WARN",
                        f"ORCID {_cell(cells, orcid_col)} 的 works 总数为 0（疑似空壳），未在同行注明降级或交叉验证处理",
                    ))


# ---------------------------------------------------------------------------
# 主分析入口（兼容旧 lint_file 二元返回值）
# ---------------------------------------------------------------------------

def analyze_file(path, *, workdir=None, require_skills=(), require_coverage=False, strict_receipt=False, min_zh=2):
    with io.open(path, "r", encoding="utf-8") as f:
        lines = f.read().splitlines()

    findings: list[tuple[int, str, str, str]] = []
    entries = parse_entries(lines)

    for entry in entries:
        check_field_8(entry, findings)
        check_fact_card(entry, findings)
        check_d3456_verify(entry, findings)
        check_conf_50(entry, findings)
        check_indep_clause(entry, findings)

    check_adapt_rule(path, lines, findings)
    max_num = check_num_dup(path, lines, findings)
    check_veto_section(lines, findings)
    check_disambiguation(lines, findings)
    receipt_info = check_skill_receipts(path, lines, workdir, require_skills, strict_receipt, findings)
    cov_info = check_source_coverage(path, lines, workdir, require_coverage, min_zh, receipt_info, findings)

    findings.sort(key=lambda x: (x[0], x[2]))
    return {
        "path": str(path),
        "findings": findings,
        "max_num": max_num,
        "receipts": receipt_info,
        "coverage": cov_info,
        "entries": len(entries),
    }


def lint_file(path, workdir=None, require_skills=(), require_coverage=False, strict_receipt=False, min_zh=2):
    """校验单个文件，返回 (findings, max_num)。findings: (行号, 级别, 规则, 描述)。"""
    res = analyze_file(
        path, workdir=workdir, require_skills=require_skills,
        require_coverage=require_coverage, strict_receipt=strict_receipt, min_zh=min_zh,
    )
    return res["findings"], res["max_num"]


def finding_to_dict(path: str, item: tuple[int, str, str, str]) -> dict:
    line, level, rule, msg = item
    return {"rule": rule, "level": level, "file": str(path), "line": line, "message": msg, "hint": hint_for(rule)}


# ---------------------------------------------------------------------------
# 安全结构修复（--fix：默认 dry-run，--apply 写回前备份）
# ---------------------------------------------------------------------------

def compute_fixes(raw_text: str) -> tuple[str, list[str]]:
    has_crlf = "\r\n" in raw_text
    text = raw_text.replace("\r\n", "\n")
    changes: list[str] = []
    lines = text.split("\n")
    stripped_lines = []
    removed_ws = 0
    for ln in lines:
        new_ln = ln.rstrip(" \t")
        if new_ln != ln:
            removed_ws += 1
        stripped_lines.append(new_ln)
    if removed_ws:
        changes.append(f"去除 {removed_ws} 行尾多余空白字符（不改字段值）")
    new_text = "\n".join(stripped_lines)

    has_veto_heading = any(HEADING_RE.match(ln.strip()) and "失信记录" in ln for ln in stripped_lines)
    if not has_veto_heading:
        suffix = new_text.rstrip("\n")
        scaffold = (
            "\n\n## 失信记录\n\n"
            "> 待人工填写：请确认是否存在失信/一票否决事件；确认无后在此写「无」，如有请补充 VETO 表。\n"
        )
        new_text = suffix + scaffold
        changes.append("追加「## 失信记录」空小节脚手架与人工填写提示（未代写事实结论）")

    if has_crlf and changes:
        new_text = new_text.replace("\n", "\r\n")
    return new_text, changes


def _atomic_write_text(path: Path, text: str) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _apply_fix(path_str: str, apply: bool) -> dict:
    p = Path(path_str)
    raw_bytes = p.read_bytes()
    raw_text = raw_bytes.decode("utf-8")
    fixed_text, changes = compute_fixes(raw_text)
    result: dict = {
        "changed": fixed_text != raw_text,
        "applied": False,
        "changes": changes,
        "diff": "",
        "backup": "",
    }
    if fixed_text == raw_text:
        return result

    diff_lines = difflib.unified_diff(
        raw_text.splitlines(keepends=True),
        fixed_text.splitlines(keepends=True),
        fromfile=f"a/{p.name}",
        tofile=f"b/{p.name}",
    )
    result["diff"] = "".join(diff_lines)

    if apply:
        from datetime import datetime
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup_dir = p.resolve().parent / f".lint-backup-{stamp}"
        backup_dir.mkdir(parents=True, exist_ok=False)
        backup_file = backup_dir / p.name
        shutil.copy2(p, backup_file)
        _atomic_write_text(p, fixed_text)
        result["applied"] = True
        result["backup"] = str(backup_file)
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lint_report.py",
        description="PCS 报告合规校验（八字段锚点、回执、覆盖矩阵、消歧、JSON 与安全结构修复）",
    )
    parser.add_argument("files", nargs="*", help="待校验报告 Markdown 文件路径（可多个）")
    parser.add_argument("--workdir", type=Path, default=None, help="回执/证据相对路径的基准目录（默认各报告所在目录）")
    parser.add_argument("--require-skill", action="append", default=[], help="强制要求指定技能在表中为「已运行」且回执 success（可多次）")
    parser.add_argument("--require-coverage", action="store_true", help="强制要求来源覆盖矩阵存在且完整")
    parser.add_argument("--strict-receipt", action="store_true", help="缺少回执表时报 ERROR 而非 WARN/静默")
    parser.add_argument("--min-zh", type=int, default=2, help="目标成功中文源数量（默认 2，用于判断缺口是否已说明）")
    parser.add_argument("--json", action="store_true", dest="as_json", help="stdout 仅输出机器可读 JSON（退出码规则不变）")
    parser.add_argument("--json-out", type=Path, default=None, help="把完整未截断 JSON 报告写入指定路径")
    parser.add_argument("--max-findings", type=int, default=None, help="文本模式每文件最多打印的发现条数（完整结果用 --json-out 查看）")
    parser.add_argument("--fix", action="store_true", help="执行安全结构修复预览（默认 dry-run 仅输出 diff）")
    parser.add_argument("--apply", action="store_true", help="配合 --fix 实际写回（自动备份；单独给 --apply 也视为启用 --fix）")
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    raw_argv = list(sys.argv if argv is None else argv)
    ns = build_arg_parser().parse_args(raw_argv[1:])
    if ns.max_findings is not None and ns.max_findings < 0:
        sys.stderr.write("--max-findings 须为非负整数\n")
        return 2
    do_fix = bool(ns.fix or ns.apply)

    if not ns.files:
        sys.stderr.write("用法: python scripts/lint_report.py <报告.md> [更多报告...] [--json] [--require-skill 技能名]\n")
        return 2

    total_error = 0
    total_warn = 0
    all_finding_dicts: list[dict] = []
    files_payload: list[dict] = []

    for path_str in ns.files:
        if not os.path.isfile(path_str):
            fix_info = {"changed": False, "applied": False, "changes": [], "diff": "", "backup": ""}
            item = (0, ERROR, "IO", "文件不存在或不可读: %s" % path_str)
            fdict = finding_to_dict(path_str, item)
            all_finding_dicts.append(fdict)
            total_error += 1
            files_payload.append({
                "file": path_str, "errors": 1, "warns": 0, "max_ids": {},
                "findings": [fdict], "findings_total": 1, "truncated": False, "fix": fix_info,
            })
            continue

        fix_info = _apply_fix(path_str, apply=ns.apply) if do_fix else {
            "changed": False, "applied": False, "changes": [], "diff": "", "backup": "",
        }

        res = analyze_file(
            path_str,
            workdir=ns.workdir,
            require_skills=ns.require_skill,
            require_coverage=ns.require_coverage,
            strict_receipt=ns.strict_receipt,
            min_zh=ns.min_zh,
        )
        findings = res["findings"]
        n_err = sum(1 for f in findings if f[1] == ERROR)
        n_warn = sum(1 for f in findings if f[1] == WARN)
        total_error += n_err
        total_warn += n_warn

        fdicts = [finding_to_dict(path_str, f) for f in findings]
        all_finding_dicts.extend(fdicts)
        if ns.max_findings is not None:
            shown = fdicts[: ns.max_findings]
            truncated = len(fdicts) > ns.max_findings
        else:
            shown = fdicts
            truncated = False

        files_payload.append({
            "file": path_str,
            "errors": n_err,
            "warns": n_warn,
            "entries": res["entries"],
            "max_ids": {k: f"{k}-{v:02d}" for k, v in sorted(res["max_num"].items())},
            "receipts": res["receipts"],
            "coverage": res["coverage"],
            "findings": shown,
            "findings_total": len(fdicts),
            "truncated": truncated,
            "fix": fix_info,
        })

    if ns.max_findings is not None:
        # 顶层 findings 同步遵守每文件截断后的列表
        shown_top: list[dict] = []
        for fp in files_payload:
            shown_top.extend(fp["findings"])
    else:
        shown_top = list(all_finding_dicts)

    report_obj = {
        "ok": total_error == 0,
        "total_errors": total_error,
        "total_warns": total_warn,
        "files_total": len(files_payload),
        "findings_total": len(all_finding_dicts),
        "shown_findings": len(shown_top),
        "truncated": len(shown_top) < len(all_finding_dicts),
        "files": files_payload,
        "findings": shown_top,
    }

    if ns.json_out:
        out_path = ns.json_out.expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        full_obj = dict(report_obj)
        full_obj["findings"] = all_finding_dicts
        full_obj["shown_findings"] = len(all_finding_dicts)
        full_obj["truncated"] = False
        full_files = []
        for fp in files_payload:
            q = dict(fp)
            q["findings"] = [d for d in all_finding_dicts if d["file"] == fp["file"]]
            q["truncated"] = False
            full_files.append(q)
        full_obj["files"] = full_files
        tmp_fd, tmp_name = tempfile.mkstemp(dir=str(out_path.resolve().parent), prefix=".lint-json-", suffix=".tmp")
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(full_obj, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, out_path.resolve())
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    if ns.as_json:
        print(json.dumps(report_obj, ensure_ascii=False, indent=2))
        return 1 if total_error > 0 else 0

    for fp in files_payload:
        path = fp["file"]
        fix_info = fp["fix"]
        if fix_info["diff"]:
            print(fix_info["diff"])
        if fix_info["applied"]:
            print(f"已安全修复并写回: {path}（原文件备份: {fix_info['backup']}）")
        elif fix_info["changed"] and do_fix:
            print(f"[dry-run] 可安全修复 {len(fix_info['changes'])} 类结构问题: {'；'.join(fix_info['changes'])}（加 --apply 写回）")

        print("=" * 72)
        print("校验文件: %s（%d 条发现）" % (path, fp["findings_total"]))
        print("=" * 72)
        if not fp["findings_total"]:
            print("  （无发现）")
        for d in fp["findings"]:
            print("%s:%d [%s] %s %s" % (d["file"], d["line"], d["level"], d["rule"], d["message"]))
            if d["rule"] in RULE_HINTS and fp["findings_total"] <= 30:
                print("    建议: %s" % d["hint"])
        if fp["truncated"]:
            omitted = fp["findings_total"] - len(fp["findings"])
            print("  ... 其余 %d 条发现已省略显示，完整清单见 --json / --json-out 输出" % omitted)
        print("")

    print("=" * 72)
    print("汇总")
    print("=" * 72)
    for fp in files_payload:
        max_num = {k: int(v.split("-")[1]) for k, v in fp["max_ids"].items()}
        max_str = "；".join(
            "%s 最大编号 %s-%02d" % (p, p, max_num[p])
            for p in ("GAP", "VT", "SD", "VETO") if p in max_num
        ) or "无 GAP/VT/SD/VETO 编号"
        print("%s: ERROR=%d WARN=%d | %s（供人工核对编号连续性）" % (fp["file"], fp["errors"], fp["warns"], max_str))
    print("-" * 72)
    print("总计: ERROR=%d WARN=%d" % (total_error, total_warn))
    return 1 if total_error > 0 else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

"""CNKI / 万方 / 维普 plaintext parser.

Supports three common Chinese-database export formats (official export files only):
- **Refworks** tag-based format (RT / A1 / T1 / JF / YR / K1 / AB / ...).
- **Custom** Chinese-label format (``【题名】`` / ``【作者】`` 或带冒号的 ``题名：`` / ``作者单位：`` 等万方、维普标签).
- **RIS** tag-based format (``TY  - JOUR`` / ``AU  -`` / ``TI  -`` / ``ER  -``，万方/维普/NoteExpress 常见导出).

Records are yielded as dictionaries keyed by the same internal field codes used
for WOS records (``TI``, ``AU``, ``AB``, ``SO``, ``PY``, ...). CNKI-specific
fields such as fund and Chinese Library Classification are preserved with a
``raw_`` prefix.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Union


class CNKIParseError(Exception):
    """Raised when a CNKI plaintext file cannot be parsed."""


# ---------------------------------------------------------------------------
# Refworks format
# ---------------------------------------------------------------------------

_REFWORKS_TAG_RE = re.compile(r"^([A-Z][A-Z0-9]{1,2}) (.*)$")

_REFWORKS_TAG_MAP = {
    "RT": "PT",  # reference type, mapped to publication type
    "A1": "AU",  # author
    "AD": "AF",  # affiliation
    "T1": "TI",  # title
    "JF": "SO",  # source
    "YR": "PY",  # year
    "FD": "PD",  # full date
    "K1": "DE",  # keywords
    "AB": "AB",  # abstract
    "LA": "LA",  # language
    "SN": "SN",  # ISSN
    "CN": "cn",  # CN domestic serial number (output layer will prefix raw_)
    "DO": "DI",  # DOI
    "CF": "raw_fund",  # funding
    "CLC": "raw_clc_class",  # Chinese Library Classification
}

_REFWORKS_LIST_TAGS = {"AU", "AF"}


# ---------------------------------------------------------------------------
# Custom Chinese-label format
# ---------------------------------------------------------------------------

def _label_re(labels: tuple) -> re.Pattern:
    alt = "|".join(re.escape(x) for x in labels)
    # 括号形式（【题名】xxx）冒号可省；裸标签（题名：xxx）必须紧跟冒号，避免「作者单位：」被「作者」前缀吞掉。
    return re.compile(
        rf"^[\s]*(?:[【\[]\s*(?:{alt})\s*[】\]]\s*[:：]?\s*|(?:{alt})\s*[:：]\s*)(.*)$",
        re.UNICODE,
    )


_CUSTOM_LABEL_PATTERNS = [
    # 复合标签在前，避免与「作者」「单位」等前缀重叠
    (_label_re(("作者单位", "作者机构", "通讯作者单位", "通讯作者机构")), "AF"),
    (_label_re(("机构", "单位", "作者地址", "通讯地址")), "AF"),
    (_label_re(("题名", "标题", "篇名", "论文题目")), "TI"),
    (_label_re(("作者",)), "AU"),
    (_label_re(("期刊名称", "期刊来源", "文献来源", "期刊", "刊名", "来源", "出处")), "SO"),
    (_label_re(("出版年", "发表年份", "年份", "年")), "PY"),
    (_label_re(("关键词",)), "DE"),
    (_label_re(("摘要",)), "AB"),
    (_label_re(("语言", "语种")), "LA"),
    (_label_re(("基金项目", "资助基金", "基金")), "raw_fund"),
    (_label_re(("中图分类号",)), "raw_clc_class"),
    (_label_re(("DOI", "doi")), "DI"),
]


# ---------------------------------------------------------------------------
# RIS format (万方 / 维普 / NoteExpress 常见导出)
# ---------------------------------------------------------------------------

_RIS_TAG_RE = re.compile(r"^([A-Z][A-Z0-9])\s{0,2}-\s?(.*)$")
_RIS_TAG_MAP = {
    "TY": "PT", "AU": "AU", "A1": "AU", "AF": "AF", "AD": "AF",
    "TI": "TI", "T1": "TI", "JF": "SO", "JO": "SO", "JA": "SO", "T2": "SO",
    "PY": "PY", "Y1": "PY", "DA": "PD", "AB": "AB", "N2": "AB",
    "KW": "DE", "DO": "DI", "SN": "SN", "LA": "LA",
}
_RIS_LIST_FIELDS = {"AU", "AF", "DE"}


def _parse_ris(lines: List[str]) -> Iterator[Dict[str, Any]]:
    record: Dict[str, Any] = {}
    current_field: Optional[str] = None

    for raw_line in lines:
        line = raw_line.rstrip("\r\n")
        if not line.strip():
            continue
        m = _RIS_TAG_RE.match(line)
        if not m:
            if current_field and current_field in record:
                cont = line.strip()
                if current_field in _RIS_LIST_FIELDS and record[current_field]:
                    record[current_field][-1] = f"{record[current_field][-1]} {cont}"
                elif current_field in _RIS_LIST_FIELDS:
                    record[current_field] = [cont]
                else:
                    record[current_field] = f"{record.get(current_field, '')} {cont}".strip()
            continue

        tag, value = m.group(1), m.group(2).strip()
        if tag == "TY":
            if record:
                yield from _emit_ris_record(record)
            record = {}
            current_field = None
        elif tag == "ER":
            yield from _emit_ris_record(record)
            record = {}
            current_field = None
            continue

        field = _RIS_TAG_MAP.get(tag)
        current_field = field
        if field is None:
            continue
        if tag in ("PY", "Y1"):
            ym = re.search(r"(\d{4})", value)
            value = ym.group(1) if ym else value
        elif tag == "DO":
            for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
                if value.lower().startswith(prefix):
                    value = value[len(prefix):].strip()
                    break
        if field in _RIS_LIST_FIELDS:
            record.setdefault(field, []).append(value)
        elif field in ("TI", "AB") and field in record and record[field]:
            record[field] = f"{record[field]} {value}".strip()
        else:
            record[field] = value

    if record:
        yield from _emit_ris_record(record)


def _emit_ris_record(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    cleaned = {k: v for k, v in record.items() if not (isinstance(v, list) and not v)}
    if not cleaned or not (cleaned.get("TI") or cleaned.get("AU")):
        return []
    return [_post_process(cleaned)]


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _split_authors(value: str) -> List[str]:
    """Split a Chinese author string into individual names."""
    value = value.strip()
    if not value:
        return []
    # CNKI commonly uses semicolons or commas.
    if ";" in value:
        return [v.strip() for v in value.split(";") if v.strip()]
    if "，" in value:
        return [v.strip() for v in value.split("，") if v.strip()]
    if "," in value:
        return [v.strip() for v in value.split(",") if v.strip()]
    # Single author.
    return [value]


def _split_keywords(value: str) -> List[str]:
    """Split a keyword string into a list."""
    value = value.strip()
    if not value:
        return []
    # CNKI keywords are typically separated by semicolons or Chinese semicolons.
    separators = (";", "；", "，", ",")
    for sep in separators:
        if sep in value:
            return [v.strip() for v in value.split(sep) if v.strip()]
    return [value]


def _post_process(record: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize parsed CNKI values."""
    # Authors: ensure list.
    if "AU" in record and isinstance(record["AU"], str):
        record["AU"] = _split_authors(record["AU"])
    # Affiliations: ensure list.
    if "AF" in record and isinstance(record["AF"], str):
        record["AF"] = _split_authors(record["AF"])
    # Keywords: ensure list.
    if "DE" in record and isinstance(record["DE"], str):
        record["DE"] = _split_keywords(record["DE"])
    # Language normalization.
    if "LA" in record and isinstance(record["LA"], str):
        la = record["LA"].strip().lower()
        if "中" in la or la in ("chinese", "zh", "chi"):
            record["LA"] = "zh"
        elif la in ("english", "en", "eng"):
            record["LA"] = "en"
    return record


# ---------------------------------------------------------------------------
# Refworks parser
# ---------------------------------------------------------------------------

def _detect_format(lines: List[str]) -> str:
    """Detect whether the file is refworks or custom format."""
    for line in lines[:50]:
        stripped = line.strip()
        if not stripped:
            continue
        if _RIS_TAG_RE.match(stripped) and stripped[:2] == "TY":
            return "ris"
        if stripped.startswith("RT ") or stripped.startswith("SR "):
            return "refworks"
        if stripped.startswith("【") or stripped.startswith("["):
            return "custom"
    return "custom"


def _parse_refworks(lines: List[str]) -> Iterator[Dict[str, Any]]:
    """Parse a CNKI Refworks export."""
    record: Dict[str, Any] = {}
    current_tag: Optional[str] = None

    for raw_line in lines:
        line = raw_line.rstrip("\n").rstrip("\r")
        if not line.strip():
            continue

        if not line[0].isspace():
            match = _REFWORKS_TAG_RE.match(line)
            if not match:
                continue
            tag, value = match.groups()
            if tag == "RT":
                # Start of a new record. Yield the previous one first.
                if record:
                    yield _post_process(record)
                    record = {}

            current_tag = tag
            internal = _REFWORKS_TAG_MAP.get(tag)
            if internal is None:
                continue
            if internal in _REFWORKS_LIST_TAGS:
                record.setdefault(internal, []).append(value)
            else:
                record[internal] = value
        else:
            # Continuation line for the current tag.
            if current_tag is None:
                continue
            internal = _REFWORKS_TAG_MAP.get(current_tag)
            if internal is None:
                continue
            continuation = line.strip()
            if internal in _REFWORKS_LIST_TAGS:
                record[internal][-1] = record[internal][-1] + " " + continuation
            else:
                record[internal] = record.get(internal, "") + " " + continuation

    if record:
        yield _post_process(record)


# ---------------------------------------------------------------------------
# Custom parser
# ---------------------------------------------------------------------------

def _parse_custom(lines: List[str]) -> Iterator[Dict[str, Any]]:
    """Parse CNKI custom export with Chinese or English labels."""
    record: Dict[str, Any] = {}
    current_field: Optional[str] = None

    def flush():
        nonlocal record, current_field
        if current_field is not None and current_field in record:
            value = record[current_field]
            if isinstance(value, list):
                value = " ".join(value)
            if current_field in ("AU", "AF"):
                record[current_field] = _split_authors(value)
            elif current_field == "DE":
                record[current_field] = _split_keywords(value)
            else:
                record[current_field] = value
        current_field = None

    for raw_line in lines:
        line = raw_line.rstrip("\n").rstrip("\r")
        if not line.strip():
            continue

        matched = False
        for pattern, field in _CUSTOM_LABEL_PATTERNS:
            m = pattern.match(line)
            if m:
                flush()
                # If we already have this field, start a new record.
                if field in record:
                    yield _post_process(record)
                    record = {}
                current_field = field
                record[field] = [m.group(1).strip()]
                matched = True
                break

        if matched:
            continue

        # Blank-line-separated records heuristic: a line that looks like a new
        # record title without a label starts a new record.
        if current_field is None and line.strip():
            # If we already have a title, assume a new record begins.
            if "TI" in record:
                yield _post_process(record)
                record = {}
            current_field = "TI"
            record["TI"] = [line.strip()]
            continue

        if current_field is not None:
            record[current_field].append(line.strip())

    flush()
    if record:
        yield _post_process(record)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def parse_cnki_plaintext(
    file_path: Union[str, Path],
    encoding: str = "utf-8",
) -> Iterator[Dict[str, Any]]:
    """Stream-parse a CNKI plaintext export.

    Args:
        file_path: Path to the exported ``.txt`` file.
        encoding: File encoding. CNKI custom exports are often GBK/GB2312;
            the parser falls back to ``gbk`` if UTF-8 decoding fails.

    Yields:
        One dictionary per record, keyed by internal field codes.
    """
    path = Path(file_path)
    if not path.exists():
        raise CNKIParseError(f"File not found: {path}")

    try:
        # 必须先严格解码：errors="replace" 会把 GBK 字节静默替换成乱码，
        # 导致下面的 GBK 回退永远无法触发。
        text = path.read_text(encoding=encoding)
    except UnicodeDecodeError:
        text = path.read_text(encoding="gbk", errors="replace")

    lines = text.splitlines()
    fmt = _detect_format(lines)
    if fmt == "refworks":
        yield from _parse_refworks(lines)
    elif fmt == "ris":
        yield from _parse_ris(lines)
    else:
        yield from _parse_custom(lines)


def parse_cnki_plaintext_to_list(
    file_path: Union[str, Path],
    encoding: str = "utf-8",
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Parse a CNKI plaintext file and return records as a list."""
    records = []
    for idx, record in enumerate(parse_cnki_plaintext(file_path, encoding)):
        if limit is not None and idx >= limit:
            break
        records.append(record)
    return records

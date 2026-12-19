"""作者身份消歧评分、候选表渲染与空壳 ORCID 检测（反馈 §7.3，纯 stdlib + agentkit 预算 HTTP）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path

_sys.dont_write_bytecode = True

SCRIPTS_DIR = Path(__file__).resolve().parent
_HERE = Path(__file__).resolve()
for _cand in (_HERE.parents[3] / "libs", _HERE.parents[1]):
    if (_cand / "agentkit").is_dir() and str(_cand) not in _sys.path:
        _sys.path.insert(0, str(_cand))
if str(SCRIPTS_DIR) not in _sys.path:
    _sys.path.insert(0, str(SCRIPTS_DIR))

import re
from typing import Any, Iterable

from agentkit.source_http import SourceError, get_json
from report_blocks import escape_cell

ORCID_API = "https://pub.orcid.org/v3.0"


def _norm_name(name: str) -> str:
    s = str(name or "").strip().casefold()
    if re.search(r"[一-鿿]", s):
        return re.sub(r"\s+", "", s)
    tokens = [t for t in re.split(r"[^a-z0-9]+", s) if t]
    return " ".join(sorted(tokens))


def _alias_overlap(a_text: str, aliases: Iterable[str]) -> bool:
    a = str(a_text or "").strip().casefold()
    if not a:
        return False
    compact_a = re.sub(r"\s+", "", a)
    for alias in aliases or ():
        b = str(alias or "").strip().casefold()
        if not b:
            continue
        compact_b = re.sub(r"\s+", "", b)
        min_len = 2 if re.search(r"[一-鿿]", b) else 4
        if len(b) >= min_len and (b in a or a in b):
            return True
        if len(compact_b) >= (min_len + 1) and (compact_b in compact_a or compact_a in compact_b):
            return True
    return False


def _topic_overlap(candidate_topics: Iterable[str], target_topics: Iterable[str]) -> list[str]:
    cand = [str(t).casefold() for t in candidate_topics or () if t]
    hits: list[str] = []
    for t in target_topics or ():
        raw = str(t).strip()
        if not raw:
            continue
        tl = raw.casefold()
        for c in cand:
            if tl in c or c in tl or (len(raw) >= 2 and raw in c):
                if raw not in hits:
                    hits.append(raw)
    return hits


def score_author_candidate(candidate: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    """Score an author candidate against target profile; return candidate + confidence/decision/reason."""
    target_name = str(target.get("name") or "").strip()
    cand_name = str(candidate.get("name") or candidate.get("display_name") or "").strip()
    t_affs = list(target.get("affiliations") or ([target["affiliation"]] if target.get("affiliation") else []))
    c_affs = list(candidate.get("affiliations") or candidate.get("institutions") or [])
    t_topics = list(target.get("topics") or target.get("theme") or [])

    score = 0
    reasons: list[str] = []

    t_orcid = str(target.get("orcid") or "").strip().lower().rstrip("/").rsplit("/", 1)[-1]
    c_orcid = str(candidate.get("orcid") or "").strip().lower().rstrip("/").rsplit("/", 1)[-1]
    orcid_conflict = False
    if t_orcid and c_orcid:
        if t_orcid == c_orcid:
            score += 45
            reasons.append("ORCID 完全一致")
        else:
            orcid_conflict = True
            reasons.append(f"ORCID 不一致（目标 {t_orcid} vs 候选 {c_orcid}）")

    if target_name:
        tn, cn = _norm_name(target_name), _norm_name(cand_name)
        if tn and cn and tn == cn:
            score += 25
            reasons.append("姓名匹配（含西式倒序归一）")
        elif target_name in cand_name or cand_name in target_name:
            score += 14
            reasons.append("姓名部分匹配")
        else:
            score -= 15
            reasons.append(f"姓名不符（候选为 {cand_name or '未知'}）")

    if t_affs:
        if _alias_overlap(" ".join(c_affs), t_affs) or any(_alias_overlap(a, t_affs) for a in c_affs):
            score += 25
            reasons.append("机构匹配")
        elif c_affs:
            score -= 15
            reasons.append(f"机构不符（候选机构：{'、'.join(c_affs[:3])}）")
        else:
            reasons.append("候选机构缺失，待官网核验")

    hits = _topic_overlap(candidate.get("topics") or [], t_topics)
    if hits:
        score += min(20, len(hits) * 15)
        reasons.append(f"主题重叠 {len(hits)} 项（{'、'.join(hits[:3])}）")
    elif t_topics and (candidate.get("topics") is not None):
        reasons.append("主题标签无重叠")

    works_count = candidate.get("works_count")
    if works_count is None and candidate.get("orcid_works") is not None:
        works_count = candidate.get("orcid_works")
    orcid_source = bool(c_orcid) and (candidate.get("from_orcid") or works_count is not None and not candidate.get("openalex_id") and candidate.get("orcid_only"))
    empty_shell = bool(candidate.get("empty_shell")) or (
        isinstance(works_count, int) and works_count == 0 and bool(c_orcid) and candidate.get("works_zero_confirmed", True)
    )
    if orcid_source and not isinstance(works_count, int):
        empty_shell = bool(candidate.get("empty_shell"))

    confidence = max(0, min(100, int(score)))
    if orcid_conflict and not (candidate.get("works_zero_confirmed") and works_count == 0):
        decision = "同名排除"
        confidence = min(confidence, 20)
    elif empty_shell:
        decision = "空壳降级"
        confidence = min(confidence, 35)
        reasons.append("ORCID 公开成果为 0（空壳记录），降级转 OpenAlex/机构官网/代表作交叉验证")
    elif confidence >= 65 and not orcid_conflict:
        decision = "主候选"
    elif confidence >= 40:
        decision = "备选待核"
    else:
        decision = "同名排除" if orcid_conflict else "低置信候选"
        reasons.append("未达高置信阈值，需人工确认或排除")

    out = dict(candidate)
    out["name"] = cand_name or target_name
    out["affiliations"] = c_affs
    out["topics"] = list(candidate.get("topics") or [])
    out["orcid"] = c_orcid
    out["openalex_id"] = str(candidate.get("openalex_id") or "").replace("https://openalex.org/", "")
    out["works_count"] = works_count if isinstance(works_count, int) else candidate.get("works_count")
    out["confidence"] = confidence
    out["decision"] = decision
    out["reason"] = "；".join(reasons)
    return out


def rank_author_candidates(candidates: list[dict[str, Any]], target: dict[str, Any]) -> list[dict[str, Any]]:
    scored = [score_author_candidate(c, target) for c in candidates]
    decision_order = {"主候选": 0, "备选待核": 1, "空壳降级": 2, "低置信候选": 3, "同名排除": 4}
    scored.sort(key=lambda c: (decision_order.get(c["decision"], 5), -c["confidence"]))
    return scored


def candidate_table_markdown(scored_candidates: list[dict[str, Any]]) -> str:
    headers = ["姓名", "机构", "研究主题", "ORCID", "OpenAlex ID", "works/成果数", "置信度", "结论与排除/降级理由"]
    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
    ]
    for c in scored_candidates:
        wc = c.get("works_count")
        wc_s = str(wc) if isinstance(wc, int) else "未知"
        conf = c.get("confidence")
        row = [
            c.get("name", ""),
            "；".join((c.get("affiliations") or [])[:3]) or "未知",
            "、".join((c.get("topics") or [])[:4]) or "未知",
            c.get("orcid", "") or "无",
            c.get("openalex_id", "") or "无",
            wc_s,
            f"{conf}%" if isinstance(conf, int) else "未知",
            f"{c.get('decision', '')}：{c.get('reason', '')}",
        ]
        lines.append("| " + " | ".join(escape_cell(x) for x in row) + " |")
    return "\n".join(lines)


def check_orcid_empty_shell(
    orcid: str,
    *,
    timeout: float = 15.0,
    max_wait: float = 10.0,
    transport=None,
    sleeper=None,
) -> dict[str, Any]:
    """Query public ORCID works count; only confirmed 200 with 0 groups is an empty shell.

    API failures (429/timeout) return status='error' and empty_shell=False — a failed
    API call must never be misreported as a confirmed empty ORCID.
    """
    iid = str(orcid).strip().rstrip("/").rsplit("/", 1)[-1].upper()
    kwargs: dict[str, Any] = {}
    if sleeper is not None:
        kwargs["sleeper"] = sleeper
    try:
        res = get_json(
            f"{ORCID_API}/{iid}/works",
            source="orcid",
            headers={"Accept": "application/json", "User-Agent": "langhuan-pcs/0.1 (ORCID public API)"},
            timeout=timeout,
            max_wait_seconds=max_wait,
            max_retries=1,
            transport=transport,
            **kwargs,
        )
    except SourceError as exc:
        return {
            "orcid": iid, "works_count": None, "works_groups": None,
            "empty_shell": False, "status": "error", "reason": exc.message, "status_code": exc.status_code,
        }
    data = res.data if isinstance(res.data, dict) else {}
    groups = data.get("group") or []
    summaries = sum(len(g.get("work-summary") or []) for g in groups if isinstance(g, dict))
    wc = len(groups) if groups else (summaries if summaries else 0)
    return {
        "orcid": iid,
        "works_count": wc,
        "works_groups": len(groups),
        "empty_shell": wc == 0,
        "status": "ok",
        "status_code": res.status,
        "reason": "ORCID 公开 works=0（空壳记录）" if wc == 0 else f"ORCID 公开作品 {wc} 组",
    }

"""fetch_team_orcid.py — 团队 ORCID 成果聚合（Phase 2 结构化锚点底稿）。

输入团队成员 ORCID iD 列表，经 ORCID 公共 API（pub.orcid.org/v3.0，免 key）
聚合成果：成员信息、按 DOI 去重的作品清单、年份/期刊分布、标题主题词。
输出 JSON 全部落盘（--out），纯只读公开接口。

用法：
    python fetch_team_orcid.py --iid 0000-0003-4284-8096 0000-0002-6002-8086 \
        --out <workdir>/team-orcid.json [--timeout 30]

边界说明：合作者网络边列表需逐 put-code 拉取作品详情，v0.1 不做；
跨团队共同 DOI 由两份聚合 JSON 对比得出（本脚本对单团队聚合，
同团队多成员间的 shared_dois 会自动计算）。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.dont_write_bytecode = True


def _bootstrap_agentkit() -> None:
    here = _Path(__file__).resolve()
    for cand in (here.parents[3] / "libs", here.parents[1]):
        if (cand / "agentkit").is_dir() and str(cand) not in _sys.path:
            _sys.path.insert(0, str(cand))


_bootstrap_agentkit()

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

from agentkit.receipt import write_json_atomic
from agentkit.source_http import SourceError, get_json

API = "https://pub.orcid.org/v3.0"
UA = "langhuan-pcs/0.1 (ORCID public API aggregation; polite pool)"
_ORCID_TRANSPORT = None  # 测试可注入 transport(url, headers, timeout) -> RawResponse

_STOP = {
    "the", "of", "and", "in", "a", "to", "from", "across", "by", "with",
    "on", "for", "an", "is", "are", "as", "at", "be", "may", "using", "use",
    "based", "via", "their", "between", "into", "under", "over", "during",
}


def _get(path: str, timeout: int, transport=None, sleeper=None) -> Dict[str, Any]:
    """Fetch ORCID JSON via budgeted shared HTTP layer (no unhandled tracebacks)."""
    t = transport if transport is not None else _ORCID_TRANSPORT
    kwargs: Dict[str, Any] = {"transport": t} if t is not None else {}
    if sleeper is not None:
        kwargs["sleeper"] = sleeper
    res = get_json(
        f"{API}{path}",
        source="orcid",
        headers={"Accept": "application/json", "User-Agent": UA},
        timeout=timeout,
        max_wait_seconds=min(float(timeout), 15.0),
        max_retries=2,
        **kwargs,
    )
    if isinstance(res.data, dict):
        return res.data
    raise SourceError("orcid", "ORCID 返回非 JSON 对象响应")


def member_profile(iid: str, timeout: int, getter=None) -> Dict[str, Any]:
    call = getter or (lambda path, t: _get(path, t))
    rec = call(f"/{iid}/record", timeout)
    name = rec.get("name") or {}
    given = ((name.get("given-names") or {}).get("value")) or ""
    family = ((name.get("family-name") or {}).get("value")) or ""
    affiliations = []
    for group in (rec.get("activities-summary", {}).get("employments", {}).get("affiliation-group") or []):
        for s in group.get("summaries") or []:
            e = s.get("employment-summary") or {}
            org = ((e.get("organization") or {}).get("name")) or ""
            if org:
                affiliations.append(org)
    return {"iid": iid, "name": f"{given} {family}".strip() or iid,
            "affiliations": affiliations}


def member_works(iid: str, timeout: int, getter=None) -> List[Dict[str, Any]]:
    call = getter or (lambda path, t: _get(path, t))
    data = call(f"/{iid}/works", timeout)
    items: List[Dict[str, Any]] = []
    for group in data.get("group") or []:
        ext = {e.get("external-id-type"): (e.get("external-id-value") or "").lower()
               for e in (group.get("external-ids", {}).get("external-id") or [])}
        doi = ext.get("doi", "")
        for ws in group.get("work-summary") or []:
            title = (((ws.get("title") or {}).get("title") or {}).get("value")) or "(无题)"
            year = (((ws.get("publication-date") or {}).get("year") or {}).get("value")) or "?"
            journal = ((ws.get("journal-title") or {}).get("value")) or ""
            items.append({
                "iid": iid, "title": title, "year": year, "journal": journal,
                "doi": doi, "type": (ws.get("type") or ""),
            })
    return items


def aggregate(members: List[Dict[str, Any]], items: List[Dict[str, Any]]) -> Dict[str, Any]:
    by_doi: Dict[str, Dict[str, Any]] = {}
    no_doi: List[Dict[str, Any]] = []
    for it in items:
        if it["doi"]:
            cur = by_doi.get(it["doi"])
            if cur is None or (it["year"].isdigit() and (not cur["year"].isdigit() or it["year"] > cur["year"])):
                by_doi[it["doi"]] = it
        else:
            no_doi.append(it)
    works = sorted(by_doi.values(), key=lambda x: x["year"], reverse=True)

    by_year = Counter(w["year"] for w in works if w["year"].isdigit())
    by_journal = Counter(w["journal"] for w in works if w["journal"])
    words = Counter()
    for w in works:
        for word in re.findall(r"[A-Za-z][a-z-]{4,}", w["title"].lower()):
            if word not in _STOP:
                words[word] += 1

    iid_sets = {m["iid"]: set() for m in members}
    for it in items:
        if it["doi"]:
            iid_sets[it["iid"]].add(it["doi"])
    shared = set.intersection(*iid_sets.values()) if len(members) > 1 else set()

    return {
        "team": {
            "members": members,
            "member_count": len(members),
            "works_total_records": len(items),
            "works_unique_doi": len(works),
            "works_without_doi": len(no_doi),
            "shared_dois_within_team": sorted(shared),
        },
        "by_year": dict(sorted(by_year.items(), reverse=True)),
        "by_journal_top20": dict(by_journal.most_common(20)),
        "top_keywords": [w for w, _ in words.most_common(30)],
        "works": works,
    }


def run(args: argparse.Namespace, transport=None, sleeper=None) -> Dict[str, Any]:
    members: List[Dict[str, Any]] = []
    items: List[Dict[str, Any]] = []
    failed_members: List[Dict[str, Any]] = []

    def getter(path: str, t: int):
        return _get(path, t, transport=transport, sleeper=sleeper)

    use_injected = transport is not None or sleeper is not None
    for iid in args.iid:
        sys.stderr.write(f"[fetch] {iid} ...\n")
        try:
            if use_injected:
                m = member_profile(iid, args.timeout, getter=getter)
                w = member_works(iid, args.timeout, getter=getter)
            else:
                m = member_profile(iid, args.timeout)
                w = member_works(iid, args.timeout)
            members.append(m)
            items.extend(w)
        except SourceError as exc:
            failed_members.append({"iid": iid, "error": exc.to_dict()})
        except Exception as exc:
            failed_members.append({"iid": iid, "error": {"source": "orcid", "reason": f"{type(exc).__name__}: {exc}"}})

    result = aggregate(members, items)
    t = result["team"]
    if not failed_members:
        status = "已运行成功"
        ok = True
        exit_code = 0
    elif members:
        status = "部分成功"
        ok = True
        exit_code = 0
    else:
        status = "失败"
        ok = False
        exit_code = 1

    notes = f"{t['member_count']} 成员成功，{len(failed_members)} 成员失败"
    for fm in failed_members[:3]:
        notes += f"；{fm['iid']}: {fm['error'].get('reason', '')}"
    result["ok"] = ok
    result["status"] = "success" if ok and not failed_members else ("partial" if ok else "failed")
    result["failed_members"] = failed_members
    result["source_reports"] = [{
        "source": "ORCID",
        "category": "其他",
        "status": status,
        "record_count": t["works_unique_doi"],
        "evidence": "",
        "note": notes[:500] + "（ORCID 为作者标识库，文献覆盖计数另看文献库）",
        "sd_id": "",
    }]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(args.out, result)
    sys.stderr.write(
        f"[done] {t['member_count']} 成员 | 原始 {t['works_total_records']} 条 | "
        f"去重 {t['works_unique_doi']} DOI | 失败 {len(failed_members)} | 输出 {args.out}\n"
    )
    return {
        "ok": ok, "status": result["status"], "partial": bool(failed_members and members),
        "out": str(args.out), "unique_dois": t["works_unique_doi"],
        "failed_members": len(failed_members), "exit_code": exit_code,
    }


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="聚合团队 ORCID 成果为结构化 JSON（单成员失败隔离与源状态报告）")
    parser.add_argument("--iid", nargs="+", required=True, help="团队成员 ORCID iD（一个或多个）")
    parser.add_argument("--out", required=True, type=Path, help="输出 JSON 路径")
    parser.add_argument("--timeout", type=int, default=30)
    args = parser.parse_args(argv)
    summary = run(args)
    print(json.dumps(summary, ensure_ascii=False))
    return int(summary["exit_code"])


if __name__ == "__main__":
    sys.exit(main())

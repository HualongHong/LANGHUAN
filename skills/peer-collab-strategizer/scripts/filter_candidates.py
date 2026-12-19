"""候选文献相关性过滤器：在候选进入报告前做机构/作者/主题交叉核验（反馈 P1 相关性差）。

核心纪律：
- 仅作者姓名命中但主题零命中（标题与摘要均不含目标主题词）→ 一律拒绝（`reject`），
  绝不因「检索工具返回了」就硬塞进候选清单（水稻轮作混入互花米草查询的根因对策）；
- 被拒候选完整保留在 `rejected_low_relevance` 并附逐项排除理由（不静默丢弃、可审计）；
- 当无候选达标时，`summary.status_message` 明确为「无可靠结果」，调用方应改走精确 author.id 或登记 SD 代检。
"""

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

import argparse
import json
import re
from typing import Any, Optional

from agentkit.receipt import write_json_atomic


def _norm_latin_tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", str(text or "").casefold()) if t]


def _person_name_matches(person: str, target_names: list[str]) -> bool:
    p = str(person or "").strip().casefold()
    if not p:
        return False
    p_compact = re.sub(r"\s+", "", p)
    p_tokens = sorted(_norm_latin_tokens(p))
    for target in target_names:
        t = str(target or "").strip().casefold()
        if not t:
            continue
        if p == t or re.sub(r"\s+", "", t) == p_compact:
            return True
        t_tokens = sorted(_norm_latin_tokens(t))
        if t_tokens and p_tokens and t_tokens == p_tokens:
            return True
        if p_compact and len(t) >= 2 and (t in p or p in t) and re.search(r"[一-鿿]", t):
            return True
    return False


def _extract_authors_and_affs(work: dict[str, Any]) -> tuple[list[str], list[str], Optional[bool], list[int]]:
    raw_authors = work.get("authors") or work.get("author")
    author_names: list[str] = []
    affs: list[str] = []

    if isinstance(raw_authors, list) and raw_authors and isinstance(raw_authors[0], dict):
        for entry in raw_authors:
            name = str(entry.get("name") or entry.get("display_name") or "")
            if name:
                author_names.append(name)
            insts = entry.get("institutions") or []
            if isinstance(insts, list):
                for inst in insts:
                    inst_name = inst if isinstance(inst, str) else (inst or {}).get("display_name")
                    if inst_name:
                        affs.append(str(inst_name))
    elif isinstance(raw_authors, list):
        author_names = [str(a) for a in raw_authors if a]
    elif isinstance(raw_authors, str):
        author_names = [a.strip() for a in re.split(r"[;；,，]", raw_authors) if a.strip()]

    extra_affs = work.get("affiliations") or work.get("affiliation") or []
    if isinstance(extra_affs, str):
        extra_affs = [a.strip() for a in re.split(r"[;；]", extra_affs) if a.strip()]
    for a in extra_affs:
        if a and str(a) not in affs:
            affs.append(str(a))

    positions: list[int] = []
    # 若输入显式给 matched_author_names 或 target_name，外部再填；这里只解析结构
    return author_names, affs, (bool(author_names) if author_names else None), positions


def _topic_hits(text: str, topics: list[str]) -> list[str]:
    low = str(text or "").casefold()
    compact_low = re.sub(r"\s+", "", low)
    hits: list[str] = []
    for raw in topics or ():
        t = str(raw or "").strip().casefold()
        if not t:
            continue
        if t in low or (len(t) >= 2 and re.sub(r"\s+", "", t) in compact_low):
            if str(raw) not in hits:
                hits.append(str(raw))
    return hits


def score_work_relevance(
    work: dict[str, Any],
    profile: dict[str, Any],
    *,
    min_score: int = 45,
    allow_zero_topic: bool = False,
) -> dict[str, Any]:
    title = str(work.get("title") or work.get("TI") or "")
    abstract = str(work.get("abstract") or work.get("AB") or "")
    name = str(profile.get("name") or "")
    name_aliases = [n for n in [name] + list(profile.get("name_aliases") or []) if n]
    target_affs = list(profile.get("affiliations") or [])
    topics = list(profile.get("topics") or [])
    excl = list(profile.get("exclude_keywords") or [])

    author_names, affs, authors_known, _ = _extract_authors_and_affs(work)

    matched_positions: list[int] = []
    author_matched: Optional[bool] = None
    if name_aliases and author_names:
        author_matched = False
        for idx, person in enumerate(author_names):
            if _person_name_matches(person, name_aliases):
                author_matched = True
                matched_positions.append(idx)
    # author_names 为空说明候选未提供作者列表，保持 None（未知），由主题/机构得分决定，不误判为同名他人

    # 机构命中（支持 author 级 institutions 或整体 affiliations；双向子串但防过短词误配）
    aff_matched = False
    matched_affs: list[str] = []
    if target_affs and affs:
        for cand_aff in affs:
            cl = cand_aff.casefold()
            c_compact = re.sub(r"\s+", "", cl)
            for alias in target_affs:
                al = str(alias).strip().casefold()
                if not al:
                    continue
                a_compact = re.sub(r"\s+", "", al)
                min_l = 2 if re.search(r"[一-鿿]", al) else 4
                if (len(al) >= min_l and (al in cl or cl in al)) or (len(a_compact) >= min_l + 1 and (a_compact in c_compact or c_compact in a_compact)):
                    aff_matched = True
                    if cand_aff not in matched_affs:
                        matched_affs.append(cand_aff)

    title_hits = _topic_hits(title, topics)
    abs_hits = _topic_hits(abstract, topics)
    excl_title_hits = _topic_hits(title, excl) if excl else []
    excl_abs_hits = _topic_hits(abstract, excl) if excl else []

    topic_score = min(55, len(title_hits) * 22 + len(abs_hits) * 10)
    aff_score = 25 if aff_matched else 0
    if author_matched is True:
        # 第一/通信/唯一作者略加分（位置 0 或列表末位视作主要贡献位）
        primary = 0 in matched_positions or (author_names and len(author_names) - 1 in matched_positions)
        author_score = 20 if primary else 16
    elif author_matched is None:
        author_score = 8
    else:
        author_score = 0
    penalty = min(35, len(excl_title_hits) * 20 + len(excl_abs_hits) * 5)
    score = max(0, min(100, topic_score + aff_score + author_score - penalty))

    reasons: list[str] = []
    if title_hits:
        reasons.append(f"标题命中主题词：{'、'.join(title_hits)}")
    if abs_hits:
        reasons.append(f"摘要命中主题词：{'、'.join(abs_hits[:5])}")
    if aff_matched:
        reasons.append(f"机构匹配：{'、'.join(matched_affs[:2])}")
    elif target_affs and affs:
        reasons.append("机构未命中目标别名清单")
    if author_matched is True:
        reasons.append("作者列表含目标姓名")
    elif author_matched is False and name_aliases:
        reasons.append("作者列表未含目标姓名")
    if excl_title_hits:
        reasons.append(f"标题命中排除词（扣分）：{'、'.join(excl_title_hits)}")

    # 硬门禁判定顺序
    if name_aliases and author_matched is False:
        reasons.insert(0, f"作者列表明确不含目标作者「{name}」，排除同名他人成果")
        decision = "reject"
    elif not title_hits and not abs_hits and not allow_zero_topic:
        reasons.insert(0, "主题词在标题与摘要中零命中（仅姓名/机构或检索工具返回不构成主题相关），拒绝硬塞")
        decision = "reject"
    elif score >= min_score:
        decision = "accept"
        reasons.append(f"相关性得分 {score} ≥ 阈值 {min_score}，进入可靠候选")
    else:
        decision = "reject"
        reasons.append(f"相关性得分 {score} 低于阈值 {min_score}（{topic_score}+{aff_score}+{author_score}-{penalty}），暂不采用")

    return {
        "score": score,
        "decision": decision,
        "title_hits": title_hits,
        "abstract_hits": abs_hits,
        "affiliation_matched": aff_matched,
        "author_matched": author_matched,
        "reasons": reasons,
    }


def filter_candidates(
    candidates: list[dict[str, Any]],
    profile: dict[str, Any],
    *,
    min_score: int = 45,
    allow_zero_topic: bool = False,
) -> dict[str, Any]:
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for item in candidates:
        if not isinstance(item, dict):
            continue
        rel = score_work_relevance(item, profile, min_score=min_score, allow_zero_topic=allow_zero_topic)
        enriched = dict(item)
        enriched["relevance"] = rel
        if rel["decision"] == "accept":
            accepted.append(enriched)
        else:
            rejected.append(enriched)
    accepted.sort(key=lambda x: -x["relevance"]["score"])
    no_reliable = len(accepted) == 0
    msg = (
        f"无可靠结果：共 {len(candidates)} 条候选均未通过作者/机构/主题相关性门槛（阈值 {min_score}），"
        "已拒绝把低相关结果硬塞进报告；建议改用精确 ORCID/OpenAlex author.id 重检、收窄查询或登记 SD 人工代检。"
        if no_reliable else
        f"从 {len(candidates)} 条候选中筛出 {len(accepted)} 条可靠候选（拒绝 {len(rejected)} 条低相关/同名异人结果，详见 rejected_low_relevance）。"
    )
    return {
        "schema_version": 1,
        "profile": profile,
        "min_score": min_score,
        "accepted": accepted,
        "rejected_low_relevance": rejected,
        "summary": {
            "total": len(candidates),
            "accepted_count": len(accepted),
            "rejected_count": len(rejected),
            "no_reliable_result": no_reliable,
            "status_message": msg,
        },
    }


def _load_candidates_file(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for key in ("candidates", "results", "works", "accepted"):
            if isinstance(data.get(key), list):
                return [x for x in data[key] if isinstance(x, dict)]
    raise ValueError(f"无法从 {path} 解析候选列表（应为数组或含 candidates/results/works 键的对象）")


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (_sys.stdout, _sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="候选文献相关性过滤（机构/作者/主题门槛，拒绝硬塞低相关结果）")
    parser.add_argument("--input", type=Path, required=True, help="候选 JSON 文件路径（不支持 '-' stdin）")
    parser.add_argument("--profile", type=Path, default=None, help="画像 JSON（name/name_aliases/affiliations/topics/exclude_keywords）")
    parser.add_argument("--name", default="", help="目标作者姓名（未传 --profile 时使用）")
    parser.add_argument("--name-alias", action="append", default=[], help="姓名别名/拼音（可多次）")
    parser.add_argument("--affiliation", action="append", default=[], help="机构别名（可多次）")
    parser.add_argument("--topic", action="append", default=[], help="主题词（可多次）")
    parser.add_argument("--exclude", action="append", default=[], help="排除干扰词（可多次）")
    parser.add_argument("--min-score", type=int, default=45)
    parser.add_argument("--allow-zero-topic", action="store_true", help="仅身份核对等特殊场景允许零主题命中（默认拒绝）")
    parser.add_argument("--out", type=Path, default=None, help="完整过滤结果 JSON 输出路径")
    args = parser.parse_args(argv)

    if str(args.input) == "-":
        _sys.stderr.write("本脚本为保持非交互契约不读 stdin，请传文件路径\n")
        return 2
    if args.profile:
        profile = json.loads(args.profile.read_text(encoding="utf-8"))
    else:
        profile = {
            "name": args.name,
            "name_aliases": args.name_alias,
            "affiliations": args.affiliation,
            "topics": args.topic,
            "exclude_keywords": args.exclude,
        }
    if not profile.get("topics"):
        print(json.dumps({"ok": False, "error": "必须提供 topics/--topic 用于相关性判定"}, ensure_ascii=False))
        return 2

    candidates = _load_candidates_file(args.input)
    result = filter_candidates(
        candidates, profile, min_score=args.min_score, allow_zero_topic=args.allow_zero_topic,
    )
    summary_block = result["summary"]
    if args.out:
        write_json_atomic(args.out, result)
        out_summary = {
            "ok": True,
            "out": str(args.out.resolve()),
            **summary_block,
            "accepted": [w.get("doi") or w.get("title") for w in result["accepted"]],
        }
        print(json.dumps(out_summary, ensure_ascii=False))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    _sys.exit(main())

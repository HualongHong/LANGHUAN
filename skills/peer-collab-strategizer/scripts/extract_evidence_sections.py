"""按页/按节证据片段抽取器：先出目录（--toc），再按关键词定位片段（保留页码与节标题，严格受 --max-chars 预算约束）。

解决的痛点（反馈 P2 PDF/网页噪声）：
- 抓回报奖/论文 PDF 后首段是别的项目（如「绿竹」），整篇塞进上下文导致噪声与截断；
- 本工具先切分为带页码/节标题定位的段落块，按查询词命中密度排序，只返回高分命中片段；
- 无命中时返回空 `items` 与「未检索到匹配」说明，**绝不拿文件第一段无关内容凑数**；
- 网页请先用宿主 FetchURL/浏览器另存为本地 `.md`/`.txt`/`.html` 后传入（本脚本不主动抓 URL，避免 SSRF 与截断）。

输入支持：分页文本（`--- Page N ---` / `第 N 页` / 换页符 `\\f`）、Markdown、HTML、`.json`（MinerU content_list 或分页数组），以及可选 `.pdf`（懒加载 `pymupdf`/`pypdf`，未安装时给清晰提示并退出码 2，不崩溃）。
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
import html
import json
import re
from typing import Any, Optional

from agentkit.receipt import write_json_atomic

_MD_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*#*$")
_CN_HEADING_RE = re.compile(r"^(?:第[一二三四五六七八九十百0-9]+[章节篇部]|\d+(?:\.\d+){0,2}[、.\s]+)\s*[^\n]{1,60}$")
_PAGE_MARKER_RE = re.compile(r"^\s*(?:---\s*Page\s+(\d+)\s*---|===\s*第?\s*(\d+)\s*页\s*===)\s*$", re.I)


def _strip_html(raw: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw)

    def _open_h(m):
        level = int(m.group(1))
        return "\n\n" + ("#" * level) + " "

    text = re.sub(r"(?i)<h([1-6])[^>]*>", _open_h, text)
    text = re.sub(r"(?i)</h[1-6]>", "\n\n", text)
    text = re.sub(r"(?i)</?(?:p|div|br|li|tr|section|article)[^>]*>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text)


def _read_pages(path: Path) -> list[tuple[int, str]]:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        try:
            import fitz  # type: ignore

            doc = fitz.open(str(path))
            try:
                return [(i + 1, page.get_text("text") or "") for i, page in enumerate(doc)]
            finally:
                doc.close()
        except ImportError:
            try:
                from pypdf import PdfReader  # type: ignore

                reader = PdfReader(str(path))
                return [(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]
            except ImportError as exc:
                raise RuntimeError(
                    "解析 PDF 需安装可选依赖 pymupdf 或 pypdf（在隔离 venv 内 pip install pymupdf），"
                    "或先经 MinerU 转为 Markdown/JSON 后传入；也可直接传入分页文本（--- Page N --- 分隔）"
                ) from exc

    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list) and data and isinstance(data[0], dict) and "page_idx" in data[0]:
            by_page: dict[int, list[str]] = {}
            for item in data:
                if isinstance(item, dict):
                    pg = int(item.get("page_idx", 0)) + 1
                    txt = item.get("text") or item.get("content") or ""
                    if txt:
                        by_page.setdefault(pg, []).append(str(txt))
            return [(pg, "\n\n".join(by_page[pg])) for pg in sorted(by_page)]
        if isinstance(data, list) and data and isinstance(data[0], dict) and ("page" in data[0] or "text" in data[0]):
            return [(int(item.get("page", i + 1)), str(item.get("text", ""))) for i, item in enumerate(data) if isinstance(item, dict)]
        raise ValueError("JSON 输入须为 [{page, text}, ...] 或 MinerU content_list（含 page_idx/text）")

    raw = None
    for enc in ("utf-8", "gbk"):
        try:
            raw = path.read_text(encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    if raw is None:
        raw = path.read_text(encoding="utf-8", errors="replace")
    if suffix in (".html", ".htm"):
        raw = _strip_html(raw)

    # 显式页码标记或 \f 分页
    if "\f" in raw:
        parts = raw.split("\f")
        return [(i + 1, p) for i, p in enumerate(parts) if p.strip()] or [(1, "")]

    lines = raw.splitlines()
    pages: list[tuple[int, list[str]]] = []
    cur_num = 1
    cur_lines: list[str] = []
    saw_marker = False
    for line in lines:
        m = _PAGE_MARKER_RE.match(line)
        if m:
            if cur_lines and "".join(cur_lines).strip():
                pages.append((cur_num, cur_lines))
            cur_num = int(m.group(1) or m.group(2))
            cur_lines = []
            saw_marker = True
        else:
            cur_lines.append(line)
    if cur_lines or not pages:
        pages.append((cur_num, cur_lines))
    if saw_marker:
        return [(pg, "\n".join(ls)) for pg, ls in pages]
    return [(1, raw)]


def _looks_like_heading(line: str) -> Optional[str]:
    s = line.strip()
    if not s or len(s) > 65:
        return None
    m = _MD_HEADING_RE.match(s)
    if m:
        return m.group(1).strip()
    if _CN_HEADING_RE.match(s):
        return s
    return None


def _build_passages(pages: list[tuple[int, str]], chunk_size: int = 700) -> list[dict[str, Any]]:
    passages: list[dict[str, Any]] = []
    current_section = "(正文)"
    buf: list[str] = []
    buf_page: Optional[int] = None
    buf_char_start = 0
    char_cursor = 0

    def flush():
        nonlocal buf, buf_page, buf_char_start
        if not buf or buf_page is None:
            return
        text = "\n".join(x for x in buf if x.strip()).strip()
        if text:
            passages.append({
                "id": len(passages),
                "page": buf_page,
                "section": current_section,
                "char_start": buf_char_start,
                "text": text,
            })
        buf = []

    for page_no, page_text in pages:
        paras = re.split(r"\n\s*\n", page_text)
        for para in paras:
            p_strip = para.strip()
            if not p_strip:
                continue
            heading = None
            lines_p = p_strip.splitlines()
            if len(lines_p) == 1 and _looks_like_heading(lines_p[0]):
                heading = _looks_like_heading(lines_p[0])
            if heading is not None:
                flush()
                current_section = heading
                char_cursor += len(p_strip) + 2
                continue
            # 处理单段内混有标题行的情况
            if len(lines_p) > 1 and _looks_like_heading(lines_p[0]):
                flush()
                current_section = _looks_like_heading(lines_p[0]) or current_section
                p_strip = "\n".join(lines_p[1:]).strip()
            if not p_strip:
                continue
            if buf and sum(len(x) for x in buf) + len(p_strip) > chunk_size:
                flush()
            if not buf:
                buf_page = page_no
                buf_char_start = char_cursor
            buf.append(p_strip)
            char_cursor += len(p_strip) + 2
        flush()
        char_cursor += 50  # 页间偏移余量，仅用于审计定位参考
    return passages


def _terms_from_queries(queries: list[str]) -> list[str]:
    terms: list[str] = []
    for q in queries or []:
        for part in re.split(r"[\s,，、;；]+", str(q or "").strip()):
            if part and part not in terms:
                terms.append(part)
    return terms


def extract(
    input_path: Path,
    *,
    toc: bool = False,
    queries: Optional[list[str]] = None,
    section_filter: str = "",
    top_k: int = 3,
    max_chars: int = 3000,
    context_chars: int = 350,
) -> dict[str, Any]:
    path = Path(input_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"输入文件不存在: {input_path}")
    if max_chars < 100:
        raise ValueError("max_chars 须 >= 100，确保至少能返回一段带定位的有效片段")
    pages = _read_pages(path)
    passages = _build_passages(pages)

    if toc:
        sections: dict[str, dict[str, Any]] = {}
        for p in passages:
            s = sections.setdefault(p["section"], {"section": p["section"], "pages": set(), "char_count": 0, "preview": p["text"][:80]})
            s["pages"].add(p["page"])
            s["char_count"] += len(p["text"])
        sec_list = [
            {"section": v["section"], "pages": sorted(v["pages"]), "char_count": v["char_count"], "preview": v["preview"]}
            for v in sections.values()
        ]
        return {
            "ok": True,
            "mode": "toc",
            "source": path.name,
            "total_pages": len(pages),
            "total_passages": len(passages),
            "total_chars": sum(len(p["text"]) for p in passages),
            "sections": sec_list,
        }

    terms = _terms_from_queries(queries or [])
    if not terms and not section_filter:
        raise ValueError("检索模式须提供 --query 关键词（或 --section 节名过滤；仅查看索引请用 --toc）")

    scored: list[tuple[float, dict[str, Any], int]] = []
    for p in passages:
        if section_filter and section_filter not in p["section"]:
            continue
        body_hits = sum(p["text"].count(t) for t in terms)
        head_hits = sum(p["section"].count(t) * 3 for t in terms)
        score = body_hits + head_hits
        if score > 0:
            first_pos = min((p["text"].find(t) for t in terms if p["text"].find(t) >= 0), default=0)
            scored.append((score, p, max(0, first_pos)))
    scored.sort(key=lambda x: (-x[0], x[1]["id"]))

    items: list[dict[str, Any]] = []
    emitted = 0
    for score, p, hit_pos in scored[: max(1, int(top_k))]:
        remaining = max_chars - emitted
        if remaining <= 0:
            break
        text = p["text"]
        # 围绕首个命中词开窗；不超预算
        win_start = max(0, hit_pos - max(0, int(context_chars)) // 2)
        if win_start + remaining < hit_pos and remaining < len(text):
            win_start = max(0, min(win_start, len(text) - remaining))
        snippet = text[win_start: win_start + min(len(text), remaining)]
        snippet_truncated = (win_start > 0) or (win_start + len(snippet) < len(text))
        items.append({
            "passage_id": p["id"],
            "page": p["page"],
            "section": p["section"],
            "source": path.name,
            "char_start": p["char_start"] + win_start,
            "match_score": score,
            "truncated": snippet_truncated,
            "text": snippet,
        })
        emitted += len(snippet)

    total_matched_passages = len(scored)
    msg = (
        f"命中 {total_matched_passages} 个段落块，按预算返回 {len(items)} 段（共 {emitted}/{max_chars} 字），均带页码与节标题。"
        if items else
        "未检索到与查询词匹配的章节/页片段（未拿开头无关段落凑数）；建议先用 --toc 查看目录后调整关键词或 --section。"
    )
    return {
        "ok": True,
        "mode": "search",
        "source": path.name,
        "queries": list(queries or []),
        "terms": terms,
        "section_filter": section_filter,
        "total_matched_passages": total_matched_passages,
        "returned": len(items),
        "total_chars_emitted": emitted,
        "max_chars": max_chars,
        "items": items,
        "message": msg,
    }


def run(args: argparse.Namespace) -> dict[str, Any]:
    raw_in = Path(args.input)
    if str(args.input) == "-":
        raise ValueError("本脚本不读 stdin，请传入本地文件路径")
    result = extract(
        raw_in,
        toc=bool(args.toc),
        queries=list(args.query or []),
        section_filter=args.section or "",
        top_k=int(args.top_k),
        max_chars=int(args.max_chars),
        context_chars=int(args.context_chars),
    )
    if args.out:
        out = Path(args.out).expanduser()
        if not out.is_absolute():
            workdir = Path(args.workdir).expanduser().resolve() if args.workdir else Path.cwd()
            out = workdir / out
        workdir = Path(args.workdir).expanduser().resolve() if args.workdir else out.resolve().parent
        out = out.resolve()
        if not out.is_relative_to(workdir):
            raise ValueError(f"--out 须位于 --workdir 内: {out}")
        write_json_atomic(out, result)
        summary = {
            "ok": True, "mode": result["mode"], "out": str(out),
            "source": result["source"],
        }
        if result["mode"] == "toc":
            summary.update({"sections": len(result["sections"]), "total_pages": result["total_pages"]})
        else:
            summary.update({
                "returned": result["returned"],
                "total_chars_emitted": result["total_chars_emitted"],
                "message": result["message"],
            })
        return summary
    return result


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="按页/节证据片段抽取（--toc 先出目录；查询片段保留页码且受字符预算约束）")
    p.add_argument("--input", required=True, help="本地文本/Markdown/HTML/分页文本/JSON/PDF 路径（不读 stdin）")
    p.add_argument("--toc", action="store_true", help="只输出目录与页码索引")
    p.add_argument("--query", action="append", default=[], help="查询关键词（可多次；同次内空格分词）")
    p.add_argument("--section", default="", help="限定节标题包含的子串")
    p.add_argument("--top-k", type=int, default=3, help="最多返回的段落块数（默认 3）")
    p.add_argument("--max-chars", type=int, default=3000, help="返回正文总字符硬预算（默认 3000）")
    p.add_argument("--context-chars", type=int, default=350, help="命中点单侧上下文参考字符数（默认 350）")
    p.add_argument("--out", type=Path, default=None, help="可选：结果 JSON 落盘路径（在 --workdir 内）")
    p.add_argument("--workdir", type=Path, default=None)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (_sys.stdout, _sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    try:
        result = run(args)
    except RuntimeError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    except (ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2 if not args.out else None))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    _sys.exit(main())

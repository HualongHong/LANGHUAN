"""Tested OpenAlex query builders and client helpers (Python 3.14+, stdlib core).

Design notes:
- Canonical works filter key for authors is ``author.id`` (the documented first
  choice). ``authorships.author.id`` is also accepted as input and normalized to
  ``author.id`` so callers get canonical URLs. Filter keys go through an explicit
  allowlist with URL encoding so host ad-hoc URL concatenation typos do not happen.
- Reuses :mod:`agentkit.source_http` (budgeted retries, optional cache) and
  :class:`agentkit.quota.QuotaTracker` (OpenAlex 0/1/10 credit discipline and
  ``X-RateLimit-*`` tracking). Search endpoints cost 10 credits and require
  explicit ``allow_search=True``.
- All network functions accept an injectable ``transport`` for offline tests.
"""

from __future__ import annotations

import os
import re
import urllib.parse
from typing import Any, Callable, Iterable, Mapping, Optional

from agentkit.quota import QuotaTracker
from agentkit.source_http import JsonFetchResult, get_json

__all__ = [
    "BASE_URL",
    "OpenAlexFilterError",
    "normalize_author_id",
    "normalize_orcid",
    "build_author_works_url",
    "build_works_search_url",
    "summarize_author",
    "summarize_work",
    "abstract_from_inverted_index",
    "get_author_by_orcid",
    "search_authors",
    "author_works",
    "search_works",
]

BASE_URL = "https://api.openalex.org"
_AUTHOR_SHORT_RE = re.compile(r"^A\d+$", re.IGNORECASE)
_ORCID_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[0-9X]$")

ALLOWED_WORK_FILTERS = frozenset(
    {
        "author.id",
        "authorships.author.id",
        "publication_year",
        "publication_date",
        "primary_location.source.id",
        "primary_location.source.issn",
        "locations.country_code",
        "topics.id",
        "type",
        "language",
        "is_oa",
        "doi",
    }
)

Transport = Callable[[str, Mapping[str, str], float], Any]


class OpenAlexFilterError(ValueError):
    """Raised when a filter key or value violates OpenAlex works syntax rules."""


def normalize_author_id(value: str) -> str:
    """Normalize ``https://openalex.org/A123`` or ``a123`` to short ``A123``."""
    raw = str(value or "").strip().rstrip("/")
    short = raw.rsplit("/", 1)[-1] if "/" in raw else raw
    short = short.split("?", 1)[0].split("#", 1)[0]
    if not _AUTHOR_SHORT_RE.match(short):
        raise OpenAlexFilterError(f"非法 OpenAlex 作者 ID: {value!r}（应为 A 加数字，如 A5112741499）")
    return short.upper()


def normalize_orcid(value: str) -> str:
    raw = str(value or "").strip().rstrip("/")
    iid = raw.rsplit("/", 1)[-1] if "/" in raw else raw
    iid = iid.upper()
    if not _ORCID_RE.match(iid):
        raise ValueError(f"非法 ORCID iD: {value!r}（应为 0000-0000-0000-0000 形式）")
    return iid


def _default_mailto() -> str:
    value = os.environ.get("AGENTKIT_OPENALEX_MAILTO", "").strip()
    return value if value and "@" in value and "placeholder" not in value.lower() else ""


def _validate_year(value: Optional[int], name: str) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是整数年份")
    if not (1000 <= value <= 2100):
        raise ValueError(f"{name} 超出合理年份范围: {value}")
    return value


def validate_work_filters(filters: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    if not filters:
        return {}
    validated: dict[str, Any] = {}
    for raw_key, value in filters.items():
        key = "author.id" if raw_key == "authorships.author.id" else raw_key
        if key in validated:
            raise OpenAlexFilterError(f"filter 键 {key!r} 重复指定（含别名归并后冲突）")
        if key not in ALLOWED_WORK_FILTERS:
            raise OpenAlexFilterError(
                f"不允许的 OpenAlex works filter 键 {key!r}；允许键: {sorted(ALLOWED_WORK_FILTERS)}"
            )
        if value is None or (isinstance(value, str) and not value.strip()):
            raise OpenAlexFilterError(f"filter {key!r} 的值不能为空")
        validated[key] = value
    return validated


def _encode_query(params: Mapping[str, Any]) -> str:
    return urllib.parse.urlencode(params, safe="*")


def build_author_works_url(
    author_id: str,
    *,
    year_from: Optional[int] = None,
    year_to: Optional[int] = None,
    per_page: int = 200,
    cursor: str = "*",
    extra_filters: Optional[Mapping[str, Any]] = None,
    mailto: Optional[str] = None,
    base_url: str = BASE_URL,
) -> str:
    aid = normalize_author_id(author_id)
    yf = _validate_year(year_from, "year_from")
    yt = _validate_year(year_to, "year_to")
    if yf is not None and yt is not None and yf > yt:
        raise ValueError(f"year_from ({yf}) 不能晚于 year_to ({yt})")
    if isinstance(per_page, bool) or not isinstance(per_page, int) or not (1 <= per_page <= 200):
        raise ValueError("per_page 必须是 1..200 的整数")
    if not cursor:
        raise ValueError("cursor 不能为空")

    filters = [f"author.id:{aid}"]
    if yf is not None and yt is not None:
        filters.append(f"publication_year:{yf}" if yf == yt else f"publication_year:{yf}-{yt}")
    elif yf is not None:
        filters.append(f"publication_year:>{yf - 1}")
    elif yt is not None:
        filters.append(f"publication_year:<{yt + 1}")

    for key, value in validate_work_filters(extra_filters).items():
        if key == "author.id":
            raise OpenAlexFilterError("extra_filters 不得覆盖 author.id（请用第一个位置参数指定作者）")
        filters.append(f"{key}:{value}")

    params: dict[str, Any] = {
        "filter": ",".join(filters),
        "per-page": per_page,
        "cursor": cursor,
    }
    resolved_mailto = mailto if mailto is not None else _default_mailto()
    if resolved_mailto:
        params["mailto"] = resolved_mailto
    return f"{base_url.rstrip('/')}/works?{_encode_query(params)}"


def build_works_search_url(
    query: str,
    *,
    per_page: int = 25,
    cursor: str = "*",
    allow_search: bool = False,
    extra_filters: Optional[Mapping[str, Any]] = None,
    mailto: Optional[str] = None,
    base_url: str = BASE_URL,
) -> str:
    if not allow_search:
        raise OpenAlexFilterError("OpenAlex search 端点每次请求计 10 credits，须显式 allow_search=True 开启")
    text = str(query or "").strip()
    if not text:
        raise ValueError("search 查询词不能为空")
    if isinstance(per_page, bool) or not isinstance(per_page, int) or not (1 <= per_page <= 200):
        raise ValueError("per_page 必须是 1..200 的整数")
    params: dict[str, Any] = {"search": text, "per-page": per_page, "cursor": cursor or "*"}
    filters = [f"{k}:{v}" for k, v in validate_work_filters(extra_filters).items()]
    if filters:
        params["filter"] = ",".join(filters)
    resolved_mailto = mailto if mailto is not None else _default_mailto()
    if resolved_mailto:
        params["mailto"] = resolved_mailto
    return f"{base_url.rstrip('/')}/works?{_encode_query(params)}"


def abstract_from_inverted_index(index: Optional[Mapping[str, Iterable[int]]]) -> str:
    if not isinstance(index, Mapping) or not index:
        return ""
    positions: dict[int, str] = {}
    for word, positions_iter in index.items():
        for pos in positions_iter:
            if isinstance(pos, int) and pos >= 0:
                positions.setdefault(pos, str(word))
    return " ".join(positions[i] for i in sorted(positions)) if positions else ""


def _short_openalex_id(url: Any) -> str:
    text = str(url or "")
    return text.rstrip("/").rsplit("/", 1)[-1] if text else ""


def summarize_author(raw: Mapping[str, Any]) -> dict[str, Any]:
    affiliations: list[str] = []
    for inst in raw.get("last_known_institutions") or []:
        name = (inst or {}).get("display_name")
        if name and name not in affiliations:
            affiliations.append(str(name))
    for aff in raw.get("affiliations") or []:
        name = ((aff or {}).get("institution") or {}).get("display_name")
        if name and name not in affiliations:
            affiliations.append(str(name))
    topics = [
        t["display_name"]
        for t in (raw.get("topics") or [])
        if isinstance(t, Mapping) and t.get("display_name")
    ][:8]
    orcid_url = raw.get("orcid") or ""
    return {
        "openalex_id": _short_openalex_id(raw.get("id")),
        "openalex_url": raw.get("id") or "",
        "orcid": orcid_url.rstrip("/").rsplit("/", 1)[-1] if orcid_url else "",
        "display_name": raw.get("display_name") or "",
        "affiliations": affiliations,
        "topics": topics,
        "works_count": raw.get("works_count", 0),
        "cited_by_count": raw.get("cited_by_count", 0),
    }


def summarize_work(raw: Mapping[str, Any]) -> dict[str, Any]:
    authors = []
    affiliations: list[str] = []
    for authorship in raw.get("authorships") or []:
        if not isinstance(authorship, Mapping):
            continue
        author = authorship.get("author") or {}
        name = author.get("display_name") or ""
        insts = [
            i.get("display_name")
            for i in (authorship.get("institutions") or [])
            if isinstance(i, Mapping) and i.get("display_name")
        ]
        for inst in insts:
            if inst not in affiliations:
                affiliations.append(inst)
        authors.append({"name": name, "position": authorship.get("author_position"), "institutions": insts})
    doi_url = raw.get("doi") or ""
    doi = doi_url[len("https://doi.org/"):] if str(doi_url).lower().startswith("https://doi.org/") else str(doi_url)
    primary = raw.get("primary_location") or {}
    landing = (primary.get("landing_page_url") if isinstance(primary, Mapping) else None) or raw.get("id") or ""
    return {
        "openalex_id": _short_openalex_id(raw.get("id")),
        "title": raw.get("display_name") or raw.get("title") or "",
        "abstract": abstract_from_inverted_index(raw.get("abstract_inverted_index")),
        "year": raw.get("publication_year"),
        "doi": doi.lower(),
        "url": landing,
        "type": raw.get("type") or "",
        "language": raw.get("language") or "",
        "cited_by_count": raw.get("cited_by_count", 0),
        "authors": authors,
        "affiliations": affiliations,
        "topics": [
            t["display_name"] for t in (raw.get("topics") or []) if isinstance(t, Mapping) and t.get("display_name")
        ][:10],
    }


class OpenAlexClient:
    """Small stateful client holding quota ledger, cache and retry budget."""

    def __init__(
        self,
        *,
        timeout: float = 20.0,
        max_wait_seconds: float = 15.0,
        max_retries: int = 2,
        transport: Optional[Transport] = None,
        sleeper: Optional[Callable[[float], None]] = None,
        cache=None,
        tracker: Optional[QuotaTracker] = None,
        mailto: Optional[str] = None,
        base_url: str = BASE_URL,
    ) -> None:
        self.timeout = float(timeout)
        self.max_wait_seconds = float(max_wait_seconds)
        self.max_retries = int(max_retries)
        self.transport = transport
        self.sleeper = sleeper
        self.cache = cache
        self.tracker = tracker if tracker is not None else QuotaTracker()
        self.mailto = mailto
        self.base_url = base_url.rstrip("/")

    def _get(self, url: str, credits: int) -> JsonFetchResult:
        kwargs: dict[str, Any] = {}
        if self.sleeper is not None:
            kwargs["sleeper"] = self.sleeper
        return get_json(
            url,
            source="openalex",
            headers={"User-Agent": "langhuan-agentkit/0.1 (OpenAlex API client)"},
            timeout=self.timeout,
            max_wait_seconds=self.max_wait_seconds,
            max_retries=self.max_retries,
            transport=self.transport,
            cache=self.cache,
            tracker=self.tracker,
            credits_used=credits,
            **kwargs,
        )

    def get_author_by_orcid(self, orcid: str) -> dict[str, Any]:
        iid = normalize_orcid(orcid)
        result = self._get(f"{self.base_url}/authors/orcid:{iid}", credits=0)
        summary = summarize_author(result.data)
        summary["from_cache"] = result.from_cache
        return summary

    def search_authors(self, name: str, affiliation: Optional[str] = None, per_page: int = 10) -> dict[str, Any]:
        text = " ".join(str(name or "").split())
        if not text:
            raise ValueError("作者姓名不能为空")
        params: dict[str, Any] = {"search": text, "per-page": max(1, min(int(per_page), 50))}
        resolved_mailto = self.mailto if self.mailto is not None else _default_mailto()
        if resolved_mailto:
            params["mailto"] = resolved_mailto
        url = f"{self.base_url}/authors?{_encode_query(params)}"
        result = self._get(url, credits=10)
        data = result.data if isinstance(result.data, Mapping) else {}
        authors = [summarize_author(a) for a in (data.get("results") or []) if isinstance(a, Mapping)]
        if affiliation and str(affiliation).strip():
            needle = str(affiliation).strip().casefold()
            for item in authors:
                item["affiliation_hint_match"] = any(
                    needle in aff.casefold() or aff.casefold() in needle for aff in item["affiliations"]
                )
        else:
            for item in authors:
                item["affiliation_hint_match"] = None
        return {
            "query": text,
            "affiliation_hint": affiliation or "",
            "count": int((data.get("meta") or {}).get("count") or len(authors)),
            "authors": authors,
            "from_cache": result.from_cache,
        }

    def author_works(
        self,
        author_id: str,
        *,
        year_from: Optional[int] = None,
        year_to: Optional[int] = None,
        per_page: int = 200,
        max_pages: int = 1,
        extra_filters: Optional[Mapping[str, Any]] = None,
    ) -> dict[str, Any]:
        if isinstance(max_pages, bool) or not isinstance(max_pages, int) or not (1 <= max_pages <= 100):
            raise ValueError("max_pages 必须是 1..100 的整数")
        aid = normalize_author_id(author_id)
        cursor = "*"
        works: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        pages_fetched = 0
        total_count: Optional[int] = None
        from_cache_pages = 0
        partial = False
        last_url = ""

        for page_index in range(max_pages):
            if page_index > 0 and self.tracker.should_stop():
                partial = True
                break
            url = build_author_works_url(
                aid,
                year_from=year_from,
                year_to=year_to,
                per_page=per_page,
                cursor=cursor,
                extra_filters=extra_filters,
                mailto=self.mailto,
                base_url=self.base_url,
            )
            last_url = url
            result = self._get(url, credits=1)
            data = result.data if isinstance(result.data, Mapping) else {}
            meta = data.get("meta") or {}
            if total_count is None:
                total_count = int(meta.get("count") or 0)
            if result.from_cache:
                from_cache_pages += 1
            page_items = [summarize_work(w) for w in (data.get("results") or []) if isinstance(w, Mapping)]
            for item in page_items:
                key = item["openalex_id"] or item["doi"] or item["title"]
                if key and key not in seen_ids:
                    seen_ids.add(key)
                    works.append(item)
            pages_fetched += 1
            next_cursor = meta.get("next_cursor")
            if not page_items or not next_cursor or (total_count is not None and len(works) >= total_count):
                break
            cursor = str(next_cursor)
            if page_index == max_pages - 1 and total_count is not None and len(works) < total_count:
                partial = True

        return {
            "author_id": aid,
            "works": works,
            "total_count": total_count if total_count is not None else len(works),
            "fetched": len(works),
            "pages_fetched": pages_fetched,
            "partial": partial,
            "from_cache_pages": from_cache_pages,
            "url": last_url,
        }

    def search_works(self, query: str, *, per_page: int = 25, allow_search: bool = False, extra_filters=None) -> dict[str, Any]:
        url = build_works_search_url(
            query, per_page=per_page, allow_search=allow_search, extra_filters=extra_filters,
            mailto=self.mailto, base_url=self.base_url,
        )
        result = self._get(url, credits=10)
        data = result.data if isinstance(result.data, Mapping) else {}
        return {
            "query": query,
            "count": int((data.get("meta") or {}).get("count") or 0),
            "works": [summarize_work(w) for w in (data.get("results") or []) if isinstance(w, Mapping)],
            "from_cache": result.from_cache,
        }


def get_author_by_orcid(orcid: str, **kwargs: Any) -> dict[str, Any]:
    return OpenAlexClient(**kwargs).get_author_by_orcid(orcid)


def search_authors(name: str, affiliation: Optional[str] = None, **kwargs: Any) -> dict[str, Any]:
    return OpenAlexClient(**kwargs).search_authors(name, affiliation)


def author_works(author_id: str, **kwargs: Any) -> dict[str, Any]:
    client_keys = {"timeout", "max_wait_seconds", "max_retries", "transport", "sleeper", "cache", "tracker", "mailto", "base_url"}
    client_kwargs = {k: v for k, v in kwargs.items() if k in client_keys}
    call_kwargs = {k: v for k, v in kwargs.items() if k not in client_keys}
    return OpenAlexClient(**client_kwargs).author_works(author_id, **call_kwargs)


def search_works(query: str, **kwargs: Any) -> dict[str, Any]:
    client_keys = {"timeout", "max_wait_seconds", "max_retries", "transport", "sleeper", "cache", "tracker", "mailto", "base_url"}
    client_kwargs = {k: v for k, v in kwargs.items() if k in client_keys}
    call_kwargs = {k: v for k, v in kwargs.items() if k not in client_keys}
    return OpenAlexClient(**client_kwargs).search_works(query, **call_kwargs)

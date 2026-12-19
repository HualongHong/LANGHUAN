from __future__ import annotations

import json
import urllib.parse

import pytest

from agentkit.fetch import RawResponse
from agentkit.openalex import (
    OpenAlexClient,
    OpenAlexFilterError,
    abstract_from_inverted_index,
    author_works,
    build_author_works_url,
    build_works_search_url,
    normalize_author_id,
    normalize_orcid,
    validate_work_filters,
)


def _resp(payload, status=200, headers=None):
    return RawResponse(status=status, headers=headers or {}, body=json.dumps(payload).encode("utf-8"))


def _query_of(url: str) -> dict[str, str]:
    parsed = urllib.parse.urlsplit(url)
    qs = urllib.parse.parse_qs(parsed.query)
    return {k: v[0] for k, v in qs.items()}


def test_normalize_ids_and_reject_invalid():
    assert normalize_author_id("https://openalex.org/A5112741499") == "A5112741499"
    assert normalize_author_id("a123") == "A123"
    assert normalize_orcid("https://orcid.org/0000-0003-4284-8096") == "0000-0003-4284-8096"
    with pytest.raises(OpenAlexFilterError):
        normalize_author_id("B123")
    with pytest.raises(ValueError):
        normalize_orcid("123")


def test_author_works_url_uses_author_dot_id_not_authorships():
    url = build_author_works_url("A5112741499", year_from=2020, year_to=2026, per_page=50, mailto="me@example.org")
    qs = _query_of(url)
    assert "filter=author.id:A5112741499,publication_year:2020-2026" == f"filter={qs['filter']}"
    assert "authorships.author.id" not in qs["filter"]
    assert qs["per-page"] == "50" and qs["mailto"] == "me@example.org"

    single = _query_of(build_author_works_url("https://openalex.org/A9", year_from=2024, year_to=2024))
    assert single["filter"] == "author.id:A9,publication_year:2024"
    only_from = _query_of(build_author_works_url("A9", year_from=2022))
    assert only_from["filter"] == "author.id:A9,publication_year:>2021"


def test_filter_whitelist_rejects_bad_keys_with_clear_hint():
    # Live OpenAlex (2026-12-19) returns 200 for both keys; helper normalizes alias to canonical author.id.
    assert validate_work_filters({"authorships.author.id": "A5112741499"}) == {"author.id": "A5112741499"}
    with pytest.raises(OpenAlexFilterError, match="重复指定"):
        build_author_works_url("A5112741499", extra_filters={"author.id": "A2", "authorships.author.id": "A3"})
    with pytest.raises(OpenAlexFilterError):
        validate_work_filters({"not_a_filter": "1"})
    with pytest.raises(ValueError):
        build_author_works_url("A1", year_from=2026, year_to=2020)
    with pytest.raises(ValueError):
        build_author_works_url("A1", per_page=0)


def test_search_url_requires_explicit_opt_in():
    with pytest.raises(OpenAlexFilterError, match="allow_search"):
        build_works_search_url("互花米草")
    url = build_works_search_url("Spartina alterniflora", per_page=10, allow_search=True)
    assert _query_of(url)["search"] == "Spartina alterniflora"


def test_abstract_from_inverted_index_reconstructs_order():
    assert abstract_from_inverted_index({"world": [1], "hello": [0]}) == "hello world"
    assert abstract_from_inverted_index(None) == ""


def test_client_author_works_paginates_cursor_and_summarizes(monkeypatch):
    urls = []

    def transport(url, headers, timeout):
        urls.append(url)
        qs = _query_of(url)
        if qs["cursor"] == "*":
            return _resp({
                "meta": {"count": 2, "next_cursor": "CUR2"},
                "results": [{
                    "id": "https://openalex.org/W1",
                    "display_name": "互花米草除治研究",
                    "doi": "https://doi.org/10.1/ABC",
                    "publication_year": 2024,
                    "cited_by_count": 5,
                    "abstract_inverted_index": {"互花米草": [0], "恢复": [1]},
                    "authorships": [{"author_position": "first", "author": {"display_name": "谭芳林"}, "institutions": [{"display_name": "福建省林业科学研究院"}]}],
                    "topics": [{"display_name": "湿地恢复"}],
                }],
            })
        assert qs["cursor"] == "CUR2"
        return _resp({
            "meta": {"count": 2, "next_cursor": None},
            "results": [{
                "id": "https://openalex.org/W2", "display_name": "Second", "doi": None, "publication_year": 2025,
            }],
        })

    client = OpenAlexClient(transport=transport, sleeper=lambda s: None)
    result = client.author_works("A5112741499", max_pages=5)
    assert len(urls) == 2 and result["pages_fetched"] == 2 and result["fetched"] == 2
    assert result["partial"] is False
    w1 = result["works"][0]
    assert w1["doi"] == "10.1/abc" and w1["abstract"] == "互花米草 恢复"
    assert w1["authors"][0]["name"] == "谭芳林" and w1["affiliations"] == ["福建省林业科学研究院"]
    assert all("author.id%3AA5112741499" in u or "author.id:A5112741499" in u for u in urls)


def test_client_author_works_respects_max_pages_partial_flag():
    def transport(url, headers, timeout):
        return _resp({
            "meta": {"count": 500, "next_cursor": "NEXT"},
            "results": [{"id": f"https://openalex.org/W{len(url)}_{i}", "display_name": str(i)} for i in range(200)],
        })

    client = OpenAlexClient(transport=transport, sleeper=lambda s: None)
    result = client.author_works("A1", max_pages=1)
    assert result["partial"] is True and result["fetched"] == 200


def test_client_author_id_filter_failure_returns_source_error_without_crash():
    def transport(url, headers, timeout):
        return _resp({"error": "invalid filter"}, status=400)

    client = OpenAlexClient(transport=transport, sleeper=lambda s: None, max_retries=2)
    with pytest.raises(Exception) as exc_info:
        client.author_works("A123")
    assert "400" in str(exc_info.value)


def test_module_level_author_works_helper_accepts_transport():
    def transport(url, headers, timeout):
        assert _query_of(url)["filter"] == "author.id:A77"
        return _resp({"meta": {"count": 0, "next_cursor": None}, "results": []})

    out = author_works("A77", transport=transport)
    assert out["fetched"] == 0 and out["author_id"] == "A77"


def test_get_author_by_orcid_and_search_authors():
    def transport(url, headers, timeout):
        if "/authors/orcid:" in url:
            return _resp({
                "id": "https://openalex.org/A100", "orcid": "https://orcid.org/0000-0003-4284-8096",
                "display_name": "Hualong Hong", "works_count": 42, "cited_by_count": 100,
                "last_known_institutions": [{"display_name": "Xiamen University"}], "topics": [],
            })
        return _resp({"meta": {"count": 1}, "results": [{
            "id": "https://openalex.org/A101", "display_name": "Tan Fanglin", "works_count": 80, "cited_by_count": 50,
            "last_known_institutions": [{"display_name": "Fujian Academy of Forestry"}], "topics": [],
        }]})

    client = OpenAlexClient(transport=transport, sleeper=lambda s: None)
    author = client.get_author_by_orcid("0000-0003-4284-8096")
    assert author["openalex_id"] == "A100" and author["orcid"] == "0000-0003-4284-8096"
    found = client.search_authors("Tan Fanglin", affiliation="Fujian Academy of Forestry")
    assert found["authors"][0]["affiliation_hint_match"] is True

from __future__ import annotations

import json
from pathlib import Path

import fetch_team_orcid


def _synthetic_record(given: str, family: str, org: str) -> dict:
    return {
        "name": {"given-names": {"value": given}, "family-name": {"value": family}},
        "activities-summary": {
            "employments": {
                "affiliation-group": [
                    {"summaries": [{"employment-summary": {"organization": {"name": org}}}]}
                ]
            }
        },
    }


def _synthetic_works(dois: list[str], extra_no_doi: int = 0) -> dict:
    groups = []
    for i, doi in enumerate(dois):
        summary = {
            "title": {"title": {"value": f"Ecological restoration and mangrove methods {i}"}},
            "publication-date": {"year": {"value": str(2023 + (i % 3))}},
            "journal-title": {"value": "Restoration Ecology"},
        }
        ext = [{"external-id-type": "doi", "external-id-value": doi.upper()}] if doi else []
        groups.append(
            {
                "external-ids": {"external-id": ext},
                "work-summary": [summary],
            }
        )
    for j in range(extra_no_doi):
        groups.append(
            {
                "external-ids": {"external-id": []},
                "work-summary": [
                    {
                        "title": {"title": {"value": f"Local technical report {j}"}},
                        "publication-date": {"year": {"value": "2022"}},
                        "journal-title": {"value": ""},
                    }
                ],
            }
        )
    return {"group": groups}


def test_member_profile_and_works_parse_and_aggregate(monkeypatch):
    def fake_get(path: str, timeout: int):
        assert timeout == 7
        if path.endswith("/record"):
            return _synthetic_record("Fanglin", "Tan", "Fujian Academy of Forestry")
        if path.endswith("/works"):
            return _synthetic_works(["10.1/a", "10.1/shared"], extra_no_doi=1)
        raise AssertionError(f"unexpected path {path}")

    monkeypatch.setattr(fetch_team_orcid, "_get", fake_get)
    m1 = fetch_team_orcid.member_profile("0000-0001-1111-1111", 7)
    m2 = fetch_team_orcid.member_profile("0000-0002-2222-2222", 7)
    w1 = fetch_team_orcid.member_works("0000-0001-1111-1111", 7)
    w2 = [dict(w) for w in w1]
    w2[0]["doi"] = "10.1/other"
    w2[1]["iid"] = m2["iid"]
    w2[0]["iid"] = m2["iid"]
    w2.append({"iid": m2["iid"], "title": "Extra", "year": "2024", "journal": "", "doi": "10.1/shared2", "type": "article"})
    for w in w1:
        w["iid"] = m1["iid"]

    result = fetch_team_orcid.aggregate([m1, m2], w1 + w2)
    t = result["team"]
    assert m1["affiliations"] == ["Fujian Academy of Forestry"]
    assert t["member_count"] == 2
    assert t["works_without_doi"] == 2
    assert t["shared_dois_within_team"] == ["10.1/shared"]
    dois = [w["doi"] for w in result["works"]]
    assert len(dois) == len(set(dois))
    assert all(d == d.lower() for d in dois)
    assert "the" not in [k.lower() for k in result["top_keywords"]]


def test_aggregate_shared_dois_between_two_members():
    members = [{"iid": "a"}, {"iid": "b"}]
    items = [
        {"iid": "a", "title": "Paper", "year": "2024", "journal": "J", "doi": "10.1/x", "type": "article"},
        {"iid": "b", "title": "Paper", "year": "2024", "journal": "J", "doi": "10.1/x", "type": "article"},
    ]
    result = fetch_team_orcid.aggregate(members, items)
    assert result["team"]["shared_dois_within_team"] == ["10.1/x"]
    assert result["team"]["works_unique_doi"] == 1


def test_main_writes_json_and_prints_single_summary(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(fetch_team_orcid, "member_profile", lambda iid, timeout: {"iid": iid, "name": iid, "affiliations": []})
    monkeypatch.setattr(
        fetch_team_orcid,
        "member_works",
        lambda iid, timeout: [{"iid": iid, "title": "Wetland restoration", "year": "2025", "journal": "J", "doi": "10.1/d", "type": "article"}],
    )
    out = tmp_path / "nested" / "team.json"
    rc = fetch_team_orcid.main(["--iid", "0000-0003-0000-0001", "--out", str(out)])
    captured = capsys.readouterr()
    assert rc == 0
    summary = json.loads(captured.out)
    assert summary["ok"] is True and summary["unique_dois"] == 1
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["team"]["works_unique_doi"] == 1

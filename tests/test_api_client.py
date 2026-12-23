from pathlib import Path

import fedharv.api as api_module
from fedharv.api import APIClient


class DummyConfig:
    def __init__(self, cache_dir, openalex_key="", include_closed=True):
        self.CACHE_DIR = str(cache_dir)
        self.EMAIL_CONTACT = "test@example.org"
        self.CROSSREF_TOKEN = ""
        self.SCOPUS_KEY = ""
        self.OPENALEX_KEY = openalex_key
        self.INCLUDE_CLOSED_ACCESS = include_closed


class FakeResponse:
    def __init__(self, status_code, payload=None, headers=None, text=""):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}
        self.text = text

    def json(self):
        return self._payload


def _new_client(tmp_path: Path, openalex_key=""):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return APIClient(DummyConfig(cache_dir, openalex_key=openalex_key))


def test_fetch_crossref_data_parses_core_fields(tmp_path, monkeypatch):
    client = _new_client(tmp_path)

    payload = {
        "message": {
            "publisher": "Example Publisher",
            "author": [
                {
                    "family": "Doe",
                    "given": "Jane",
                    "affiliation": [{"name": "Example University"}],
                }
            ],
            "funder": [{"name": "Grant Org", "award": ["A-1"]}],
            "license": [{"URL": "https://creativecommons.org/licenses/by/4.0/"}],
            "link": [
                {
                    "content-type": "application/pdf",
                    "URL": "https://example.org/paper.pdf",
                    "intended-application": "text-mining",
                }
            ],
        }
    }

    monkeypatch.setattr(
        client.SESSION,
        "get",
        lambda *_args, **_kwargs: FakeResponse(200, payload=payload),
    )

    data = client.fetch_crossref_data("10.1000/test-parse")

    assert data["publisher"] == "Example Publisher"
    assert data["crossref_pdf"] == "https://example.org/paper.pdf"
    assert data["authors"] == ["Doe, Jane"]
    assert data["affiliations"] == ["Example University"]
    assert data["funders"] == ["Grant Org (Award: A-1)"]


def test_fetch_crossref_data_retries_once_on_429(tmp_path, monkeypatch):
    client = _new_client(tmp_path)

    calls = {"count": 0, "slept": 0}

    def _fake_get(*_args, **_kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            return FakeResponse(429, headers={"Retry-After": "1"})
        return FakeResponse(200, payload={"message": {"publisher": "Retry OK"}})

    monkeypatch.setattr(client.SESSION, "get", _fake_get)
    monkeypatch.setattr(api_module.time, "sleep", lambda sec: calls.__setitem__("slept", sec))

    data = client.fetch_crossref_data("10.1000/test-429")

    assert calls["count"] == 2
    assert calls["slept"] == 1.0
    assert data["publisher"] == "Retry OK"


def test_fetch_crossref_data_returns_empty_dict_on_non_200(tmp_path, monkeypatch):
    client = _new_client(tmp_path)

    monkeypatch.setattr(
        client.SESSION,
        "get",
        lambda *_args, **_kwargs: FakeResponse(404, payload={"status": "not found"}),
    )

    assert client.fetch_crossref_data("10.1000/test-404") == {}


def test_fetch_unpaywall_data_uses_safe_json_dict_for_list_payload(tmp_path, monkeypatch):
    client = _new_client(tmp_path)

    monkeypatch.setattr(
        client.SESSION,
        "get",
        lambda *_args, **_kwargs: FakeResponse(200, payload=[{"oa_status": "gold"}]),
    )

    data = client.fetch_unpaywall_data("10.1000/test-upw")
    assert data == {"oa_status": "gold"}


def test_harvest_crossref_handles_empty_lists_safely(tmp_path, monkeypatch):
    client = _new_client(tmp_path)
    payload = {
        "message": {
            "items": [
                {
                    "DOI": "10.1000/EmptyLists",
                    "title": [],
                    "container-title": [],
                    "ISSN": [],
                    "published-print": {"date-parts": [[]]},
                }
            ],
            "next-cursor": "*",
        }
    }
    monkeypatch.setattr(client.SESSION, "get", lambda *_a, **_kw: FakeResponse(200, payload=payload))

    results = client.harvest_crossref("2026-01-01", "2026-01-31", "Example University")
    assert len(results) == 1
    assert results[0]["doi"] == "10.1000/emptylists"
    assert results[0]["title"] == "No Title"
    assert results[0]["date"] == "2026-01-01"


def test_harvest_openalex_passes_api_key_when_configured(tmp_path, monkeypatch):
    client = _new_client(tmp_path, openalex_key="secret-oa-key")
    seen_params = []

    def _fake_get(url, params=None, **_kw):
        seen_params.append((url, dict(params or {})))
        return FakeResponse(200, payload={"results": [], "meta": {}})

    monkeypatch.setattr(client.SESSION, "get", _fake_get)
    client.harvest_openalex("2026-01-01", "2026-01-31", "Example University")

    assert seen_params
    assert all(p.get("api_key") == "secret-oa-key" for _, p in seen_params)
    works_filters = [p["filter"] for url, p in seen_params if "works" in url]
    assert works_filters
    assert "conference-paper" in works_filters[0]
    assert "proceedings-article" not in works_filters[0]
    assert "is_oa:true" not in works_filters[0]

    oa_only_client = APIClient(DummyConfig(tmp_path / "cache2", include_closed=False))
    oa_only_params = []
    monkeypatch.setattr(
        oa_only_client.SESSION,
        "get",
        lambda url, params=None, **_kw: (oa_only_params.append((url, dict(params or {}))) or FakeResponse(200, payload={"results": [], "meta": {}})),
    )
    oa_only_client.harvest_openalex("2026-01-01", "2026-01-31", "Example University")
    oa_only_filters = [p["filter"] for url, p in oa_only_params if "works" in url]
    assert "is_oa:true" in oa_only_filters[0]


def test_harvest_openalex_extracts_author_pids_metrics_leiden_topics_and_unsdgs(tmp_path, monkeypatch):
    client = _new_client(tmp_path)
    work_payload = {
        "results": [
            {
                "id": "https://openalex.org/W4200000001",
                "doi": "https://doi.org/10.1000/oa-rich",
                "display_name": "Clean Energy Microgrids",
                "publication_date": "2026-04-15",
                "type": "review",
                "open_access": {"oa_status": "gold"},
                "primary_location": {
                    "source": {"display_name": "Energy Reviews", "host_organization_name": "OpenPub", "issn_l": "1111-2222"}
                },
                "best_oa_location": {"pdf_url": "https://example.org/microgrids.pdf", "license": "cc-by"},
                "biblio": {"volume": "10", "issue": "2", "first_page": "e100", "last_page": "e100"},
                "fwci": 2.34567,
                "cited_by_count": 19,
                "authorships": [
                    {
                        "author": {
                            "id": "https://openalex.org/A5023888391",
                            "display_name": "Jane Doe",
                            "orcid": "https://orcid.org/0000-0001-2345-6789",
                        },
                        "institutions": [{"display_name": "Example University"}],
                    }
                ],
                "topics": [
                    {"id": "https://openalex.org/T10001", "display_name": "Microgrid Control and Optimization", "score": 0.99},
                    {"id": "https://openalex.org/T10002", "display_name": "Distributed Solar Photovoltaics", "score": 0.81},
                ],
                "sustainable_development_goals": [
                    {"id": "https://metadata.un.org/sdg/7", "display_name": "Affordable and clean energy", "score": 0.88},
                    {"id": "https://metadata.un.org/sdg/13", "display_name": "Climate action", "score": 0.25},
                ],
            }
        ],
        "meta": {"next_cursor": None},
    }

    def _fake_get(url, **_kw):
        if "institutions" in url:
            return FakeResponse(200, payload={"results": [{"id": "https://openalex.org/I123", "display_name": "Example University"}]})
        return FakeResponse(200, payload=work_payload)

    monkeypatch.setattr(client.SESSION, "get", _fake_get)
    results = client.harvest_openalex("2026-01-01", "2026-06-30", "Example University")

    assert len(results) == 1
    rec = results[0]
    assert rec["openalex_id"] == "W4200000001"
    assert rec["raw_type"] == "review"
    assert rec["pages"] == "e100"
    assert rec["fwci"] == 2.3457
    assert rec["cited_by_count"] == 19
    assert rec["norm_authors"] == [
        {"name": "Jane Doe", "orcid": "0000-0001-2345-6789", "openalex_id": "A5023888391"}
    ]
    assert rec["leiden_topics"] == ["Microgrid Control and Optimization", "Distributed Solar Photovoltaics"]
    assert rec["unsdgs"] == ["SDG 7: Affordable and Clean Energy"]


def test_parse_retry_after_handles_numeric_and_http_date():
    assert api_module._parse_retry_after("3", 1) == 3.0
    assert api_module._parse_retry_after("999", 1) == 60.0
    # Past HTTP-date clamps to minimum 0.5s rather than raising
    assert api_module._parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT", 5) == 0.5
    assert api_module._parse_retry_after("not-a-date", 5) == 5


def test_session_adapter_disables_unbounded_urllib3_retry_after_and_fast_exits_daily_quota(tmp_path, monkeypatch):
    client = _new_client(tmp_path)
    https_adapter = client.SESSION.get_adapter("https://api.openalex.org")
    assert https_adapter.max_retries.respect_retry_after_header is False

    slept = []
    monkeypatch.setattr(api_module.time, "sleep", lambda s: slept.append(s))
    quota_429 = FakeResponse(
        429,
        payload={"error": "Rate limit exceeded"},
        headers={
            "Retry-After": "614",
            "X-RateLimit-Remaining": "0",
            "X-RateLimit-Reset": "614",
        },
    )
    calls = []

    def _fake_get(url, **_kw):
        calls.append(url)
        return quota_429

    monkeypatch.setattr(client.SESSION, "get", _fake_get)
    resp = api_module.rate_limited_get("https://api.openalex.org/authors", session=client.SESSION)
    assert resp.status_code == 429
    assert len(calls) == 1
    assert slept == []


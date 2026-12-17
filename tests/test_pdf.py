import fedharv.pdf as pdf_module
from fedharv.pdf import (
    PDFDownloader,
    apply_publisher_heuristics,
    detect_department_from_pdf,
    download_file_stream,
    fetch_html_meta_pdf_link,
)


class DummyConfig:
    SCOPUS_KEY = ""


class DummyAPIClient:
    def __init__(self):
        self.SESSION = object()
        self.config = DummyConfig()
        self.BROWSER_HEADERS = {"User-Agent": "test-agent"}


class FakeHtmlResponse:
    def __init__(self, status_code=200, text="", url="https://mdpi.com/abc"):
        self.status_code = status_code
        self.text = text
        self.url = url


class FakeSession:
    def __init__(self, response):
        self._response = response

    def get(self, *_args, **_kwargs):
        return self._response


def _new_downloader(tmp_path=None):
    patterns_path = str(tmp_path / "patterns.json") if tmp_path else ""
    return PDFDownloader(DummyAPIClient(), patterns_file=patterns_path)


def test_apply_publisher_heuristics_prefers_learned_pattern_over_static_doi_pattern():
    doi = "10.1007/example.1"
    learned = {"10.1007": "https://learned.example/{doi}"}

    url = apply_publisher_heuristics("https://link.springer.com/article/x", doi=doi, learned_patterns=learned)

    assert url == "https://learned.example/10.1007/example.1"


def test_apply_publisher_heuristics_domain_transforms_avoid_double_pdf():
    sage = apply_publisher_heuristics("https://journals.sagepub.com/doi/full/10.1177/123", doi="10.5555/no-match")
    assert sage == "https://journals.sagepub.com/doi/pdf/10.1177/123"

    wiley = apply_publisher_heuristics("https://onlinelibrary.wiley.com/doi/full/10.1002/abc", doi=None)
    assert wiley == "https://onlinelibrary.wiley.com/doi/pdf/10.1002/abc"

    cdn = apply_publisher_heuristics("https://cdnsciencepub.com/doi/abs/10.1139/xyz", doi=None)
    assert cdn == "https://cdnsciencepub.com/doi/pdf/10.1139/xyz"

    scielo_no_q = apply_publisher_heuristics("https://www.scielo.br/j/abc/a/123/", doi=None)
    assert scielo_no_q.endswith("?format=pdf")

    scielo_with_q = apply_publisher_heuristics("https://www.scielo.br/j/abc/a/123/?lang=en", doi=None)
    assert scielo_with_q.endswith("&format=pdf")

    cambridge = apply_publisher_heuristics("https://www.cambridge.org/core/journals/x/article/ABC123/?foo=1", doi=None)
    assert cambridge.endswith("/ABC123/ABC123.pdf")


def test_fetch_html_meta_pdf_link_extracts_citation_pdf_url_for_target_domain():
    html = '<html><head><meta name="citation_pdf_url" content="https://example.org/file.pdf"></head></html>'
    session = FakeSession(FakeHtmlResponse(status_code=200, text=html))

    url = fetch_html_meta_pdf_link("https://mdpi.com/abc", session)

    assert url == "https://example.org/file.pdf"


def test_fetch_pdf_with_waterfall_returns_openalex_before_other_sources(monkeypatch):
    downloader = _new_downloader()
    calls = []

    def _fake_download(url, _path, _session, extra_headers=None):
        calls.append((url, extra_headers))
        return url == "https://openalex.example/file.pdf"

    monkeypatch.setattr(pdf_module, "download_file_stream", _fake_download)

    item = {"pdf_url": "https://openalex.example/file.pdf", "doi": "10.1000/abc", "publisher": "X"}
    enrich = {"crossref_pdf": "https://crossref.example/file.pdf"}
    upw = {"best_oa_location": {"url_for_pdf": "https://upw.example/file.pdf"}}

    ok, source = downloader.fetch_pdf_with_waterfall(item, enrich, upw, "https://landing.example", "temp.pdf")

    assert ok is True
    assert source == "OpenAlex"
    assert calls == [("https://openalex.example/file.pdf", None)]


def test_fetch_pdf_with_waterfall_handles_null_best_oa_location(monkeypatch):
    downloader = _new_downloader()
    monkeypatch.setattr(pdf_module, "download_file_stream", lambda *_a, **_kw: False)
    monkeypatch.setattr(pdf_module, "fetch_html_meta_pdf_link", lambda *_a, **_kw: None)

    item = {"pdf_url": None, "doi": "10.9999/null-test", "publisher": "X"}
    ok, source = downloader.fetch_pdf_with_waterfall(item, {}, {"best_oa_location": None}, None, "temp.pdf")

    assert ok is False
    assert source == "None"


def test_fetch_pdf_with_waterfall_falls_through_to_doi_heuristics(monkeypatch):
    downloader = _new_downloader()

    monkeypatch.setattr(
        pdf_module, "download_file_stream", lambda *_args, **_kwargs: _args[0] == "https://heur.example/doi.pdf"
    )
    monkeypatch.setattr(pdf_module, "fetch_html_meta_pdf_link", lambda *_args, **_kwargs: None)

    def _fake_heuristics(landing_url, doi=None, learned_patterns=None):
        if landing_url is None:
            return "https://heur.example/doi.pdf"
        return None

    monkeypatch.setattr(pdf_module, "apply_publisher_heuristics", _fake_heuristics)

    item = {"pdf_url": None, "doi": "10.9999/x", "publisher": "X"}
    enrich = {"crossref_pdf": None}
    upw = {"best_oa_location": {}}

    ok, source = downloader.fetch_pdf_with_waterfall(item, enrich, upw, "https://landing.example", "temp.pdf")

    assert ok is True
    assert source == "DOI Heuristics"


def test_learn_pattern_from_url_deduces_doi_placeholder_and_skips_bad_urls(tmp_path):
    downloader = _new_downloader(tmp_path)
    downloader.patterns = {}

    downloader.learn_pattern_from_url("10.1234/5678", "https://publisher.com/pdf/10.1234/5678.pdf")
    assert downloader.patterns.get("10.1234") == "https://publisher.com/pdf/{doi}.pdf"

    downloader.patterns = {}
    downloader.learn_pattern_from_url("10.1234/5678", "https://publisher.com/download/5678/document.pdf")
    assert downloader.patterns.get("10.1234") == "https://publisher.com/download/{doi_suffix}/document.pdf"

    # Must not overwrite curated DOI_PDF_PATTERNS (e.g. 10.1007/)
    downloader.patterns = {}
    downloader.learn_pattern_from_url("10.1007/abc", "https://other.example/10.1007/abc.pdf")
    assert "10.1007" not in downloader.patterns

    # Must not learn issue-specific URLs like Erudit 2025-v117-n1
    downloader.learn_pattern_from_url(
        "10.7202/123456ar",
        "https://www.erudit.org/fr/revues/onhistory/2025-v117-n1-onhistory09996/123456ar.pdf",
    )
    assert "10.7202" not in downloader.patterns


def test_download_file_stream_rejects_unsafe_scheme_and_oversized_pdf(tmp_path):
    class _OversizedResp:
        status_code = 200
        headers = {"Content-Length": str(200 * 1024 * 1024)}

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def iter_content(self, chunk_size=65536):
            yield b"%PDF-1.7"

    assert download_file_stream("file:///etc/passwd", str(tmp_path / "a.pdf"), FakeSession(_OversizedResp())) is False
    assert download_file_stream("https://example.org/huge.pdf", str(tmp_path / "b.pdf"), FakeSession(_OversizedResp())) is False


def test_download_file_stream_leaves_no_partial_file_on_mid_stream_error(tmp_path):
    class _BrokenStreamResp:
        status_code = 200
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def iter_content(self, chunk_size=65536):
            yield b"%PDF-1.7 partial"
            raise ConnectionError("stream reset")

    dest = tmp_path / "article.pdf"
    assert download_file_stream("https://example.org/broken.pdf", str(dest), FakeSession(_BrokenStreamResp())) is False
    assert not dest.exists()
    assert not (tmp_path / "article.pdf.part").exists()


def test_process_playwright_queue_does_not_double_finalize_on_mid_batch_error():
    import sys
    import types

    downloader = _new_downloader()
    calls = []

    class _FakePage:
        url = "https://example.org/p"

        def goto(self, _url, **_kw):
            pass

        def wait_for_load_state(self, *_a, **_kw):
            pass

        def locator(self, *_a, **_kw):
            return types.SimpleNamespace(get_attribute=lambda *_a, **_kw: None, count=lambda: 0)

        def close(self):
            pass

    class _CloseCrashBrowser:
        def new_context(self, **_kw):
            return types.SimpleNamespace(new_page=lambda: _FakePage())

        def close(self):
            raise RuntimeError("close failure")

    class _FakePW:
        def __enter__(self):
            return types.SimpleNamespace(chromium=types.SimpleNamespace(launch=lambda **_kw: _CloseCrashBrowser()))

        def __exit__(self, *_a):
            return False

    fake_sync_api = types.SimpleNamespace(sync_playwright=lambda: _FakePW())
    fake_pw = types.SimpleNamespace(sync_api=fake_sync_api)
    old_pw = sys.modules.get("playwright")
    old_sa = sys.modules.get("playwright.sync_api")
    sys.modules["playwright"] = fake_pw
    sys.modules["playwright.sync_api"] = fake_sync_api
    try:
        queue = [
            {"idx": 0, "landing_url": "https://example.org/a", "temp_pdf": "t0.pdf", "item": {"doi": "10.1/a"}},
            {"idx": 1, "landing_url": "https://example.org/b", "temp_pdf": "t1.pdf", "item": {"doi": "10.1/b"}},
        ]
        downloader.process_playwright_queue(queue, lambda task, ok, src: calls.append((task["idx"], ok, src)))
    finally:
        if old_pw is None:
            sys.modules.pop("playwright", None)
        else:
            sys.modules["playwright"] = old_pw
        if old_sa is None:
            sys.modules.pop("playwright.sync_api", None)
        else:
            sys.modules["playwright.sync_api"] = old_sa

    assert [c[0] for c in calls] == [0, 1]


def test_apply_publisher_heuristics_transforms_ojs_galley_view_to_download():
    ojs_view = "https://jtl.uwindsor.ca/index.php/jtl/article/view/11397/6285"
    assert (
        apply_publisher_heuristics(ojs_view)
        == "https://jtl.uwindsor.ca/index.php/jtl/article/download/11397/6285"
    )


def test_host_circuit_breaker_trips_after_consecutive_connect_timeouts(tmp_path):
    import requests

    class _TimeoutSession:
        def __init__(self):
            self.calls = 0

        def get(self, *_a, **_kw):
            self.calls += 1
            raise requests.exceptions.ConnectTimeout("timed out")

    session = _TimeoutSession()
    api_client = DummyAPIClient()
    api_client.SESSION = session
    downloader = PDFDownloader(api_client, patterns_file="")

    for i in range(5):
        item = {"pdf_url": f"https://jtl.uwindsor.ca/index.php/jtl/article/download/{i}/1", "doi": None, "publisher": "OJS"}
        ok, _ = downloader.fetch_pdf_with_waterfall(item, {}, {}, None, str(tmp_path / f"t{i}.pdf"))
        assert ok is False

    # Should trip after 3 consecutive connect timeouts and skip items 3 and 4
    assert session.calls == 3
    assert downloader.is_host_tripped("https://jtl.uwindsor.ca/index.php/jtl/article/view/999") is True


def _write_minimal_text_pdf(path, pages_lines):
    """Build a minimal valid multi-page PDF with Helvetica text readable by pypdf."""
    objects = []
    # 1: Catalog, 2: Pages, 3: Font, then pairs of (Page, Content)
    num_pages = len(pages_lines)
    page_ids = [4 + 2 * i for i in range(num_pages)]
    kids_str = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append("1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    objects.append(f"2 0 obj\n<< /Type /Pages /Kids [{kids_str}] /Count {num_pages} >>\nendobj\n")
    objects.append("3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n")

    for i, lines in enumerate(pages_lines):
        page_id = 4 + 2 * i
        content_id = page_id + 1
        stream_cmds = ["BT", "/F1 11 Tf", "50 750 Td", "14 TL"]
        for line in lines:
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream_cmds.append(f"({escaped}) Tj T*")
        stream_cmds.append("ET")
        stream_bytes = "\n".join(stream_cmds).encode("latin-1")
        objects.append(
            f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>\nendobj\n"
        )
        objects.append(
            f"{content_id} 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n"
            + stream_bytes.decode("latin-1")
            + "\nendstream\nendobj\n"
        )

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj.encode("latin-1"))
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    path.write_bytes(bytes(out))


def test_detect_department_from_pdf_extracts_anchored_affiliation_and_ignores_body(tmp_path):
    pdf_path = tmp_path / "sample.pdf"
    _write_minimal_text_pdf(
        pdf_path,
        [
            [
                "A Federated Learning Paper",
                "1. Department of Chemistry, University of Toronto, Toronto, ON",
                "2. School of Computer Science, University of Windsor, Windsor, ON, Canada",
                "Abstract",
                "This paper discusses law and business policy implications.",
            ]
        ],
    )
    unit_map = {
        "chemistry": "Faculty_of_Science_Chemistry_Biochemistry",
        "computer science": "School_of_Computer_Science",
        "law": "Faculty_of_Law",
        "business": "Odette_School_of_Business",
    }
    dept, snippets = detect_department_from_pdf(str(pdf_path), unit_map, "University of Windsor")
    assert dept == "School_of_Computer_Science"
    assert snippets and "School of Computer Science" in snippets[0]


def test_detect_department_from_pdf_checks_back_page_author_bio(tmp_path):
    pdf_path = tmp_path / "ieee_style.pdf"
    _write_minimal_text_pdf(
        pdf_path,
        [
            ["Title on Page 1", "Jane Doe, Member, IEEE", "Abstract: Battery modeling."],
            ["Page 2 body text about physics and chemistry."],
            ["Page 3 body text."],
            [
                "Author Biographies",
                "Jane Doe is with the Department of Electrical and Computer Engineering, University of Windsor, Canada.",
            ],
        ],
    )
    unit_map = {
        "electrical": "Faculty_of_Engineering_Electrical_Computer",
        "physics": "Faculty_of_Science_Physics",
        "chemistry": "Faculty_of_Science_Chemistry_Biochemistry",
    }
    dept, _snippets = detect_department_from_pdf(str(pdf_path), unit_map, "University of Windsor")
    assert dept == "Faculty_of_Engineering_Electrical_Computer"

from pathlib import Path

import fedharv.core as core_module
from fedharv.core import HarvesterEngine


def _write_test_config(tmp_path: Path) -> Path:
    output_dir = (tmp_path / "output").as_posix()
    cache_dir = (tmp_path / "cache").as_posix()
    config_text = f"""
[Authentication]
ScopusKey =
CrossrefPlusToken =
OpenAlexKey =

[General]
Email = test@example.org
OutputDir = {output_dir}
CacheDir = {cache_dir}

[Search]
Affiliation = Example University
StrictAffiliationMatch = yes
StartDate = 2026-01-01
EndDate = 2026-01-31

[DSpace]
CheckDuplicates = no
ApiUrl =
AdminEmail = admin@example.org
BinPath = /dspace/bin/dspace
DefaultCollectionHandle = 123456789/0
""".strip()
    cfg = tmp_path / "config.ini"
    cfg.write_text(config_text, encoding="utf-8")
    return cfg


def test_run_dry_run_skips_process_items_and_cleanup(tmp_path, monkeypatch):
    cfg = _write_test_config(tmp_path)
    harvester = HarvesterEngine(config_path=str(cfg))

    marker = Path(harvester.config.OUTPUT_DIR) / "keep.txt"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("keep", encoding="utf-8")

    called = {"process_items": False, "cleanup": False}
    monkeypatch.setattr(core_module, "robust_cleanup_output_dir", lambda *_a, **_kw: called.__setitem__("cleanup", True))
    monkeypatch.setattr(harvester, "discover", lambda: ([{"doi": "10.1/a"}], []))
    monkeypatch.setattr(harvester, "deduplicate_and_merge", lambda oa, cr: oa)
    monkeypatch.setattr(harvester, "process_items", lambda _items: called.__setitem__("process_items", True))

    harvester.run(dry_run=True, resume=False)

    assert called["process_items"] is False
    assert called["cleanup"] is False
    assert marker.exists()
    assert not (Path(harvester.config.OUTPUT_DIR) / "import_batch.sh").exists()


def test_run_resume_does_not_call_cleanup(tmp_path, monkeypatch):
    cfg = _write_test_config(tmp_path)
    harvester = HarvesterEngine(config_path=str(cfg))

    marker = Path(harvester.config.OUTPUT_DIR) / "keep.txt"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("keep", encoding="utf-8")

    called = {"cleanup": False}
    monkeypatch.setattr(core_module, "robust_cleanup_output_dir", lambda *_a, **_kw: called.__setitem__("cleanup", True))
    monkeypatch.setattr(harvester, "discover", lambda: ([], []))
    monkeypatch.setattr(harvester, "deduplicate_and_merge", lambda oa, cr: [])
    monkeypatch.setattr(harvester, "process_items", lambda _items: None)

    harvester.run(dry_run=False, resume=True)

    assert called["cleanup"] is False
    assert marker.exists()


def test_run_fresh_calls_cleanup_with_cache_preservation(tmp_path, monkeypatch):
    cfg = _write_test_config(tmp_path)
    harvester = HarvesterEngine(config_path=str(cfg))

    called = {"cleanup": False, "output": None, "preserve": None}

    def _cleanup(output_dir, preserve_path=None):
        called["cleanup"] = True
        called["output"] = output_dir
        called["preserve"] = preserve_path

    monkeypatch.setattr(core_module, "robust_cleanup_output_dir", _cleanup)
    monkeypatch.setattr(harvester, "discover", lambda: ([], []))
    monkeypatch.setattr(harvester, "deduplicate_and_merge", lambda oa, cr: [])
    monkeypatch.setattr(harvester, "process_items", lambda _items: None)

    harvester.run(dry_run=False, resume=False)

    assert called["cleanup"] is True
    assert called["output"] == harvester.config.OUTPUT_DIR
    assert called["preserve"] == harvester.config.CACHE_DIR


def test_deduplicate_and_merge_is_case_insensitive_on_doi(tmp_path):
    cfg = _write_test_config(tmp_path)
    harvester = HarvesterEngine(config_path=str(cfg))

    oa = [{"doi": "10.1000/AbC", "title": "Paper A", "source": "openalex"}]
    cr = [
        {"doi": "https://doi.org/10.1000/abc", "title": "Paper A", "source": "crossref"},
        {"doi": "10.1000/DEF", "title": "Paper B", "source": "crossref"},
    ]

    merged = harvester.deduplicate_and_merge(oa, cr)
    assert [item["doi"] for item in merged] == ["10.1000/abc", "10.1000/def"]


def test_classify_route_green_oa_checks_url_for_pdf(tmp_path):
    cfg = _write_test_config(tmp_path)
    harvester = HarvesterEngine(config_path=str(cfg))

    folder, has_pdf = harvester._classify_route(
        {"oa_status": "Green"},
        {"oa_status": "green", "best_oa_location": {"url_for_pdf": "https://repo.example/paper.pdf"}},
    )
    assert folder == "Green"
    assert has_pdf is True

    folder2, has_pdf2 = harvester._classify_route(
        {"oa_status": "Green"},
        {"oa_status": "green", "best_oa_location": {"url_for_pdf": "https://doi.org/10.1000/x"}},
    )
    assert folder2 == "Green"
    assert has_pdf2 is False


def test_process_items_generates_import_batch_after_creating_items(tmp_path):
    cfg = _write_test_config(tmp_path)
    harvester = HarvesterEngine(config_path=str(cfg))
    out_dir = Path(harvester.config.OUTPUT_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Simulate an existing item folder created during process_item
    def _fake_process_item(idx, _item):
        item_dir = out_dir / "Items_With_PDF" / "Example_University" / f"item_{idx:03d}"
        item_dir.mkdir(parents=True, exist_ok=True)
        (item_dir / "dublin_core.xml").write_text("<dublin_core/>", encoding="utf-8")

    harvester.process_item = _fake_process_item
    harvester.process_items([{"title": "Item 0"}])

    import_script = (out_dir / "import_batch.sh").read_text(encoding="utf-8")
    assert "Example_University" in import_script
    assert "set -euo pipefail" in import_script


def test_generate_summary_serializes_nested_counters_to_json(tmp_path):
    import json

    cfg = _write_test_config(tmp_path)
    harvester = HarvesterEngine(config_path=str(cfg))
    out_dir = Path(harvester.config.OUTPUT_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)

    harvester.STATS["pdf_success"] = 3
    harvester.STATS["pdf_sources"]["OpenAlex"] += 2
    harvester.STATS["pdf_sources"]["Browser Click-Bot"] += 1
    harvester.STATS["dept_breakdown"]["Faculty_of_Law"]["Gold"] += 2
    harvester.STATS["dept_publisher_breakdown"]["Faculty_of_Law"]["Springer"] += 2
    harvester.STATS["author_db"]["Doe, Jane"]["depts"].add("Faculty of Law")

    harvester.generate_summary()

    summary = json.loads((out_dir / "harvest_summary.txt").read_text(encoding="utf-8"))
    assert summary["pdf_success"] == 3
    assert summary["dept_breakdown"] == {"Faculty_of_Law": {"Gold": 2}}
    assert summary["dept_publisher_breakdown"] == {"Faculty_of_Law": {"Springer": 2}}
    assert summary["unique_authors"] == 1
    assert (out_dir / harvester.config.AUTHOR_REGISTRY_FILE).exists()


def test_finalize_item_reroutes_generic_dept_using_pdf_affiliation(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.ini"
    out_dir = tmp_path / "output"
    cache_dir = tmp_path / "cache"
    cfg_path.write_text(
        f"""
[General]
Email = test@example.org
OutputDir = {out_dir.as_posix()}
CacheDir = {cache_dir.as_posix()}

[Search]
Affiliation = University of Windsor
StrictAffiliationMatch = yes
StartDate = 2026-01-01
EndDate = 2026-01-31

[Mappings]
nursing = Faculty_of_Nursing
""".strip(),
        encoding="utf-8",
    )
    harvester = HarvesterEngine(config_path=str(cfg_path))
    out_dir.mkdir(parents=True, exist_ok=True)

    temp_pdf = out_dir / "temp_0.pdf"
    temp_pdf.write_bytes(b"%PDF-1.4 dummy")

    monkeypatch.setattr(
        core_module,
        "detect_department_from_pdf",
        lambda *_a, **_kw: ("Faculty_of_Nursing", ["Faculty of Nursing, University of Windsor"]),
    )

    harvester.metadata_exporter.open_handles()
    try:
        task = {
            "idx": 0,
            "item": {"doi": "10.1000/nurs", "title": "Palliative Care Study", "source": "openalex", "oa_status": "Gold"},
            "landing_url": None,
            "temp_pdf": str(temp_pdf),
            "dest_pdf": str(out_dir / "Items_With_PDF" / "University_of_Windsor" / "item_000" / "article.pdf"),
            "item_dir": str(out_dir / "Items_With_PDF" / "University_of_Windsor" / "item_000"),
            "target_folder": "Items_With_PDF",
            "is_green_with_pdf": False,
            "dept": "University_of_Windsor",
            "pub_name": "TestPub",
            "md": [{"schema": "dc", "element": "title", "qualifier": None, "value": "Palliative Care Study"}],
            "enrich": {},
            "doctype": "Article",
        }
        harvester.finalize_item(task, pdf_success=True, source="OpenAlex")
    finally:
        harvester.metadata_exporter.close_handles()

    rerouted_pdf = out_dir / "Items_With_PDF" / "Faculty_of_Nursing" / "item_000" / "article.pdf"
    assert rerouted_pdf.exists()
    assert harvester.STATS["dept_resolved_from_pdf"] == 1
    assert harvester.STATS["dept_breakdown"]["Faculty_of_Nursing"]["Gold"] == 1
    assert "University_of_Windsor" not in harvester.STATS["dept_breakdown"]


def test_process_item_backfills_openalex_pids_metrics_topics_and_sdgs_for_crossref_item(tmp_path, monkeypatch):
    import xml.etree.ElementTree as ET

    cfg = _write_test_config(tmp_path)
    harvester = HarvesterEngine(config_path=str(cfg))
    out_dir = Path(harvester.config.OUTPUT_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)

    oa_work = {
        "id": "https://openalex.org/W999999",
        "type": "article",
        "open_access": {"oa_status": "gold"},
        "best_oa_location": {"license": "https://openalex.org/licenses/cc-by"},
        "fwci": 1.625,
        "cited_by_count": 7,
        "authorships": [
            {
                "author": {
                    "id": "https://openalex.org/A5000111222",
                    "display_name": "Jane Doe",
                    "orcid": "https://orcid.org/0000-0002-1111-2222",
                },
                "institutions": [{"display_name": "Example University"}],
                "raw_affiliation_strings": ["Department of Computer Science, Example University"],
            }
        ],
        "topics": [{"display_name": "Federated Repository Harvesting", "score": 0.95}],
        "sustainable_development_goals": [
            {"id": "https://metadata.un.org/sdg/4", "display_name": "Quality education", "score": 0.72}
        ],
    }

    monkeypatch.setattr(harvester.api_client, "fetch_openalex_work", lambda _doi: oa_work)
    monkeypatch.setattr(harvester.api_client, "fetch_unpaywall_data", lambda _doi: {"oa_status": "gold"})
    monkeypatch.setattr(harvester.api_client, "fetch_doaj_data", lambda _issn: {"is_doaj": False})
    monkeypatch.setattr(harvester.api_client, "fetch_datacite_data", lambda _doi: {})
    monkeypatch.setattr(harvester.pdf_downloader, "fetch_pdf_with_waterfall", lambda *_a, **_kw: (False, "None"))

    cr_item = {
        "source": "crossref",
        "raw_type": "journal-article",
        "doi": "10.1000/cr-backfill",
        "title": "Backfilled Crossref Article",
        "date": "2026-01-15",
        "journal": "Journal of Open Repositories",
        "publisher": "OpenSci",
        "oa_status": "Unknown",
        "norm_authors": [{"name": "Jane Doe", "orcid": None, "openalex_id": None}],
        "raw": {
            "DOI": "10.1000/cr-backfill",
            "publisher": "OpenSci",
            "author": [{"given": "Jane", "family": "Doe", "affiliation": [{"name": "Example University"}]}],
        },
        "doctype": "Article",
    }

    harvester.process_items([cr_item])

    item_dir = out_dir / "Items_Only_Link" / "Example_University" / "item_000"
    assert (item_dir / "dublin_core.xml").exists()
    assert (item_dir / "metadata_oaire.xml").exists()
    assert (item_dir / "metadata_person.xml").exists()
    assert (item_dir / "metadata_local.xml").exists()

    person_xml = ET.parse(item_dir / "metadata_person.xml").getroot()
    person_vals = {(el.attrib["element"], el.attrib["qualifier"]): el.text for el in person_xml.findall("dcvalue")}
    assert person_vals[("identifier", "orcid")] == "0000-0002-1111-2222"
    assert person_vals[("identifier", "openalex")] == "A5000111222"

    local_xml = ET.parse(item_dir / "metadata_local.xml").getroot()
    local_vals = {(el.attrib["element"], el.attrib["qualifier"]): el.text for el in local_xml.findall("dcvalue")}
    assert local_vals[("subject", "sdg")] == "SDG 4: Quality Education"
    assert local_vals[("metric", "fwci")] == "1.625"
    assert local_vals[("metric", "citations")] == "7"

    oaire_xml = ET.parse(item_dir / "metadata_oaire.xml").getroot()
    oaire_vals = {(el.attrib["element"], el.attrib["qualifier"]): el.text for el in oaire_xml.findall("dcvalue")}
    assert oaire_vals[("resourceType", "none")] == "http://purl.org/coar/resource_type/c_6501"
    assert oaire_vals[("licenseCondition", "none")] == "https://creativecommons.org/licenses/by/4.0/"

    author_reg = (out_dir / harvester.config.AUTHOR_REGISTRY_FILE).read_text(encoding="utf-8")
    assert "A5000111222" in author_reg
    assert "0000-0002-1111-2222" in author_reg


def test_process_items_routes_closed_and_bronze_with_vor_to_metadata_only_and_skips_ris(tmp_path, monkeypatch):
    import csv
    import xml.etree.ElementTree as ET

    cfg = _write_test_config(tmp_path)
    harvester = HarvesterEngine(config_path=str(cfg))
    out_dir = Path(harvester.config.OUTPUT_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "citations.ris").write_text("", encoding="utf-8")

    pdf_calls = []
    monkeypatch.setattr(
        harvester.pdf_downloader,
        "fetch_pdf_with_waterfall",
        lambda *_a, **_kw: (pdf_calls.append(1) or (False, "None")),
    )
    monkeypatch.setattr(
        harvester.api_client,
        "fetch_crossref_data",
        lambda doi: (
            {
                "publisher": "Elsevier",
                "vor_url": "https://www.sciencedirect.com/science/article/pii/S999",
                "abstract": "<jats:p>Closed paper abstract.</jats:p>",
                "raw_type": "journal-article",
                "affiliations": ["Example University"],
            }
            if doi == "10.1016/closed.1"
            else {}
        ),
    )
    monkeypatch.setattr(
        harvester.api_client,
        "fetch_unpaywall_data",
        lambda doi: {"oa_status": "closed" if doi == "10.1016/closed.1" else "bronze"},
    )
    monkeypatch.setattr(harvester.api_client, "fetch_doaj_data", lambda _issn: {"is_doaj": False})
    monkeypatch.setattr(harvester.api_client, "fetch_datacite_data", lambda _doi: {})
    monkeypatch.setattr(harvester.api_client, "lookup_doi_by_title", lambda _title: None)

    closed_with_vor = {
        "source": "openalex",
        "raw_type": "article",
        "doi": "10.1016/closed.1",
        "title": "Closed Access Paywalled Study",
        "date": "2026-01-10",
        "journal": "Closed Journal",
        "publisher": "Elsevier",
        "oa_status": "Closed",
        "raw_oa_status": "closed",
        "norm_authors": [{"name": "Jane Doe", "orcid": None, "openalex_id": "A5012345678"}],
        "raw": {
            "type": "article",
            "open_access": {"oa_status": "closed"},
            "primary_location": {"landing_page_url": "https://doi.org/10.1016/closed.1"},
            "authorships": [
                {
                    "author": {"id": "https://openalex.org/A5012345678", "display_name": "Jane Doe"},
                    "institutions": [{"display_name": "Example University"}],
                }
            ],
        },
        "doctype": "Article",
    }

    bronze_with_landing_only = {
        "source": "openalex",
        "raw_type": "book-chapter",
        "doi": None,
        "title": "Bronze Chapter With Publisher Landing URL",
        "date": "2026-01-12",
        "publisher": "University Press",
        "oa_status": "Bronze",
        "raw_oa_status": "bronze",
        "norm_authors": [{"name": "Alex Smith", "orcid": None, "openalex_id": None}],
        "raw": {
            "type": "book-chapter",
            "open_access": {"oa_status": "bronze"},
            "primary_location": {"landing_page_url": "https://press.example.org/chapter/12"},
            "authorships": [
                {
                    "author": {"display_name": "Alex Smith"},
                    "institutions": [{"display_name": "Example University"}],
                }
            ],
        },
        "doctype": "Book Chapter",
    }

    closed_without_vor = {
        "source": "openalex",
        "raw_type": "article",
        "doi": None,
        "title": "Unlinked Citation Stub",
        "date": "2026-01-14",
        "oa_status": "Closed",
        "raw_oa_status": "closed",
        "raw": {
            "type": "article",
            "open_access": {"oa_status": "closed"},
            "primary_location": {},
            "authorships": [{"institutions": [{"display_name": "Example University"}]}],
        },
        "doctype": "Article",
    }

    harvester.process_items([closed_with_vor, bronze_with_landing_only, closed_without_vor])

    # No PDF downloads should ever be attempted for Metadata_Only items
    assert pdf_calls == []
    assert harvester.STATS["processed_metadata_only"] == 2
    assert harvester.STATS["skipped_closed_no_vor"] == 1

    # Excluded from citations.ris so Zotero doesn't fetch subscription PDFs
    assert (out_dir / "citations.ris").read_text(encoding="utf-8").strip() == ""

    item0_dir = out_dir / "Metadata_Only" / "Example_University" / "item_000"
    item1_dir = out_dir / "Metadata_Only" / "Example_University" / "item_001"
    assert item0_dir.exists()
    assert item1_dir.exists()
    assert (item0_dir / "contents").read_text(encoding="utf-8") == ""
    assert "VoR: https://www.sciencedirect.com/science/article/pii/S999" in (item0_dir / "link.txt").read_text(encoding="utf-8")
    assert (item1_dir / "link.txt").read_text(encoding="utf-8").strip() == "VoR: https://press.example.org/chapter/12"

    dc0 = ET.parse(item0_dir / "dublin_core.xml").getroot()
    dc0_vals = {(el.attrib["element"], el.attrib["qualifier"]): el.text for el in dc0.findall("dcvalue")}
    assert dc0_vals[("rights", "none")] == "metadata only access"
    assert dc0_vals[("identifier", "uri")] == "https://doi.org/10.1016/closed.1"
    assert dc0_vals[("relation", "uri")] == "https://www.sciencedirect.com/science/article/pii/S999"
    assert dc0_vals[("description", "abstract")] == "Closed paper abstract."

    dc1 = ET.parse(item1_dir / "dublin_core.xml").getroot()
    dc1_vals = {(el.attrib["element"], el.attrib["qualifier"]): el.text for el in dc1.findall("dcvalue")}
    assert dc1_vals[("rights", "none")] == "metadata only access"
    assert dc1_vals[("identifier", "uri")] == "https://press.example.org/chapter/12"
    assert dc1_vals[("relation", "uri")] == "https://press.example.org/chapter/12"

    # Included in import_batch.sh and CSV report
    assert "Metadata_Only" in (out_dir / "import_batch.sh").read_text(encoding="utf-8")
    with open(harvester.csv_file, "r", encoding="utf-8", newline="") as cf:
        rows = list(csv.DictReader(cf))
    assert len(rows) == 2
    assert {r["Folder_Type"] for r in rows} == {"Metadata_Only"}
    assert {r["COAR_Access_Right"] for r in rows} == {"metadata only access"}

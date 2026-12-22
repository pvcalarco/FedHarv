import csv

from fedharv.export import (
    MetadataExporter,
    generate_import_scripts,
    generate_ris_block,
    map_to_dublin_core,
    write_saf,
)


def _field_values(md, schema, element, qualifier=None):
    return [
        x["value"]
        for x in md
        if x["schema"] == schema
        and x["element"] == element
        and x["qualifier"] == qualifier
    ]


def test_map_to_dublin_core_uses_fallback_doi_and_coar_mappings():
    item = {
        "title": "Sample Work",
        "source": "crossref",
        "raw_type": "proceedings-article",
        "raw": {"DOI": "10.1234/example"},
        "oa_status": "Gold",
        "norm_authors": ["Doe, Jane"],
        "doctype": "Conference Paper",
    }
    enrich = {"funders": []}

    md = map_to_dublin_core(
        item,
        enrich,
        ["Example University"],
        ["0000-0001-2345-6789"],
        paper_openalex_ids=["https://openalex.org/A5023888391"],
    )

    assert "10.1234/example" in _field_values(md, "dc", "identifier", "doi")
    assert "https://doi.org/10.1234/example" in _field_values(md, "dc", "identifier", "uri")
    assert _field_values(md, "dc", "type", None) == ["conference paper"]
    assert _field_values(md, "oaire", "resourceType", None) == ["http://purl.org/coar/resource_type/c_5794"]
    assert _field_values(md, "dc", "rights", None) == ["open access"]
    assert _field_values(md, "person", "identifier", "orcid") == ["0000-0001-2345-6789"]
    assert _field_values(md, "person", "identifier", "openalex") == ["A5023888391"]


def test_map_to_dublin_core_emits_coar_access_and_openaire_license_condition():
    item = {
        "title": "Licensed Work",
        "source": "openalex",
        "raw_type": "article",
        "doi": "10.9999/abc",
        "oa_status": "Gold",
        "norm_authors": [],
        "doctype": "Article",
    }
    enrich = {
        "license": "https://openalex.org/licenses/cc-by",
        "funders": [],
    }

    md = map_to_dublin_core(item, enrich, [], [])

    assert _field_values(md, "dc", "rights", None) == ["open access"]
    assert _field_values(md, "dc", "rights", "uri") == ["https://creativecommons.org/licenses/by/4.0/"]
    assert _field_values(md, "oaire", "licenseCondition", None) == ["https://creativecommons.org/licenses/by/4.0/"]
    assert _field_values(md, "dc", "type", None) == ["journal article"]
    assert _field_values(md, "oaire", "resourceType", None) == ["http://purl.org/coar/resource_type/c_6501"]


def test_map_to_dublin_core_does_not_fabricate_cc_by_for_diamond_without_license():
    item = {
        "title": "Diamond Work",
        "source": "openalex",
        "raw_type": "article",
        "doi": "10.1590/abc",
        "oa_status": "Diamond",
        "norm_authors": [],
        "doctype": "Article",
    }
    enrich = {"license": "other-oa", "funders": []}

    md = map_to_dublin_core(item, enrich, [], [])

    assert _field_values(md, "dc", "rights", None) == ["open access"]
    assert _field_values(md, "dc", "rights", "uri") == []
    assert _field_values(md, "oaire", "licenseCondition", None) == []


def test_map_to_dublin_core_handles_closed_and_bronze_metadata_only_with_vor_links():
    closed_item = {
        "title": "Closed Publisher Article",
        "source": "openalex",
        "raw_type": "article",
        "doi": "10.1016/j.closed.2026.01",
        "oa_status": "Bronze",
        "is_metadata_only": True,
        "norm_authors": ["Doe, Jane"],
        "doctype": "Article",
    }
    enrich = {"vor_url": "https://www.sciencedirect.com/science/article/pii/S12345"}
    md = map_to_dublin_core(closed_item, enrich, ["Example University"], [])

    assert _field_values(md, "dc", "rights", None) == ["metadata only access"]
    assert _field_values(md, "dc", "identifier", "uri") == ["https://doi.org/10.1016/j.closed.2026.01"]
    assert _field_values(md, "dc", "relation", "uri") == ["https://www.sciencedirect.com/science/article/pii/S12345"]

    no_doi_closed = {
        "title": "Closed Chapter Without DOI",
        "source": "openalex",
        "raw_type": "book-chapter",
        "doi": None,
        "oa_status": "Closed",
        "is_metadata_only": True,
        "raw": {"primary_location": {"landing_page_url": "https://press.example.org/chapter-9"}},
    }
    md_no_doi = map_to_dublin_core(no_doi_closed, {}, [], [])
    assert _field_values(md_no_doi, "dc", "identifier", "uri") == ["https://press.example.org/chapter-9"]
    assert _field_values(md_no_doi, "dc", "relation", "uri") == ["https://press.example.org/chapter-9"]


def test_map_to_dublin_core_exports_metrics_leiden_topics_and_unsdgs_and_honors_overrides():
    item = {
        "title": "Battery Sustainability Study",
        "source": "openalex",
        "raw_type": "article",
        "doi": "10.3390/en14144074",
        "oa_status": "Gold",
        "fwci": 0.0,
        "cited_by_count": 0,
        "leiden_topics": [
            "State of Charge Estimation in Lithium-Ion Batteries",
            "Grid-Scale Energy Storage Systems",
        ],
        "unsdgs": [
            "SDG 7: Affordable and Clean Energy",
            "SDG 13: Climate Action",
        ],
    }
    md = map_to_dublin_core(item, {}, [], [])
    assert _field_values(md, "dc", "subject", None) == [
        "State of Charge Estimation in Lithium-Ion Batteries",
        "Grid-Scale Energy Storage Systems",
    ]
    assert _field_values(md, "local", "subject", "sdg") == [
        "SDG 7: Affordable and Clean Energy",
        "SDG 13: Climate Action",
    ]
    assert _field_values(md, "local", "metric", "fwci") == ["0.0"]
    assert _field_values(md, "local", "metric", "citations") == ["0"]

    # Non-literature dataset suppresses article UNSDG badges while keeping Leiden topics and metrics
    dataset_item = dict(item, raw_type="dataset", doctype="Dataset", fwci=2.15, cited_by_count=14)
    dataset_md = map_to_dublin_core(dataset_item, {}, [], [])
    assert _field_values(dataset_md, "local", "subject", "sdg") == []
    assert _field_values(dataset_md, "local", "metric", "fwci") == ["2.15"]
    assert _field_values(dataset_md, "local", "metric", "citations") == ["14"]

    # Custom field mapping & disabling FWCI
    custom_md = map_to_dublin_core(
        item,
        {},
        [],
        [],
        metadata_fields={"sdg": "dc.subject.sdg", "fwci": "none"},
    )
    assert _field_values(custom_md, "dc", "subject", "sdg") == [
        "SDG 7: Affordable and Clean Energy",
        "SDG 13: Climate Action",
    ]
    assert _field_values(custom_md, "local", "metric", "fwci") == []


def test_generate_ris_block_uses_conf_type_for_conference_and_has_ur():
    item = {
        "doctype": "Conference Paper",
        "title": "Conference Title",
        "norm_authors": ["Smith, Alex"],
        "journal": "Proceedings Journal",
        "date": "2026-05-20",
        "doi": "10.7777/conf",
    }
    enrich = {}

    ris = generate_ris_block(item, enrich)

    assert "TY  - CONF" in ris
    assert "UR  - https://doi.org/10.7777/conf" in ris
    assert "PY  - 2026/05/20" in ris


def test_generate_import_scripts_quotes_shell_arguments_and_writes_lf(tmp_path):
    dept_dir = tmp_path / "Items_With_PDF" / "Dept $(whoami) 'quoted'" / "item_001"
    dept_dir.mkdir(parents=True)

    generate_import_scripts(
        str(tmp_path),
        "/dspace/bin/dspace",
        "admin@example.org",
        default_collection_handle="123456789/0",
    )

    script_bytes = (tmp_path / "import_batch.sh").read_bytes()
    assert b"\r\n" not in script_bytes
    script_text = script_bytes.decode("utf-8")
    assert "set -euo pipefail" in script_text
    assert "'--source=" not in script_text  # --source= precedes quoted path
    assert "'\"'\"'quoted'\"'\"'" in script_text


def test_write_saf_writes_utf8_xml_declaration_and_multiple_schemas(tmp_path):
    md = [
        {"schema": "dc", "element": "title", "qualifier": None, "value": "Café Study"},
        {"schema": "local", "element": "subject", "qualifier": "sdg", "value": "SDG 13: Climate Action"},
        {"schema": "person", "element": "identifier", "qualifier": "openalex", "value": "A5023888391"},
    ]
    write_saf(md, str(tmp_path), "article.pdf")

    xml_text = (tmp_path / "dublin_core.xml").read_text(encoding="utf-8")
    assert "encoding='utf-8'" in xml_text or 'encoding="utf-8"' in xml_text
    assert "Café Study" in xml_text
    assert "SDG 13: Climate Action" in (tmp_path / "metadata_local.xml").read_text(encoding="utf-8")
    assert "A5023888391" in (tmp_path / "metadata_person.xml").read_text(encoding="utf-8")
    assert (tmp_path / "contents").read_text(encoding="utf-8") == "article.pdf"


def test_metadata_exporter_neutralizes_csv_formula_and_writes_openalex_author_registry(tmp_path):
    csv_file = tmp_path / "report.csv"
    author_file = tmp_path / "authors.txt"
    exporter = MetadataExporter(
        output_dir=str(tmp_path),
        csv_file=str(csv_file),
        ris_file=str(tmp_path / "citations.ris"),
        author_file=str(author_file),
        publisher_report_file=str(tmp_path / "pubs.csv"),
        institution_name="Example University",
    )
    exporter.open_handles()
    exporter.write_csv_row({
        "DOI": "10.1/a",
        "Title": "=CMD|'/C calc'!A0",
        "COAR_Resource_Type": "journal article",
        "Cited_By_Count": 12,
        "FWCI": 1.75,
        "Leiden_Topics": "Quantum Optics",
        "UNSDGs": "SDG 9: Industry, Innovation and Infrastructure",
    })
    exporter.close_handles()

    with open(csv_file, "r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["Title"] == "'=CMD|'/C calc'!A0"
    assert rows[0]["COAR_Resource_Type"] == "journal article"
    assert rows[0]["Cited_By_Count"] == "12"
    assert rows[0]["FWCI"] == "1.75"

    exporter.generate_author_registry({
        "Doe, Jane": {
            "depts": {"School of Computer Science"},
            "emails": set(),
            "orcids": {"0000-0001-2345-6789"},
            "openalex_ids": {"A5023888391"},
        }
    })
    reg_text = author_file.read_text(encoding="utf-8")
    assert "Doe, Jane : School of Computer Science : N/A : 0000-0001-2345-6789 : A5023888391" in reg_text

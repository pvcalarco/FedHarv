import xml.etree.ElementTree as ET
from pathlib import Path

from fedharv.config import ConfigManager
from fedharv.export import generate_ris_block
from ris_to_saf import build_saf_from_ris, parse_ris_file, ris_record_to_item


def _make_config(tmp_path: Path) -> ConfigManager:
    cfg_path = tmp_path / "config.ini"
    cfg_path.write_text(
        f"""
[General]
Email = test@example.org
OutputDir = {(tmp_path / 'out').as_posix()}
CacheDir = {(tmp_path / 'cache').as_posix()}

[Search]
Affiliation = University of Windsor
StrictAffiliationMatch = yes
StartDate = 2026-01-01
EndDate = 2026-12-31

[DSpace]
AdminEmail = admin@example.org
BinPath = /dspace/bin/dspace
DefaultCollectionHandle = 123456789/0

[Mappings]
computer science = School_of_Computer_Science
nursing = Faculty_of_Nursing
""".strip(),
        encoding="utf-8",
    )
    return ConfigManager(str(cfg_path))


def test_ris_roundtrip_matches_generate_ris_block(tmp_path):
    original_item = {
        "doctype": "Conference Paper",
        "title": "Edge AI for Repositories",
        "norm_authors": ["Doe, Jane", "Smith, Alex"],
        "journal": "Proc. Digital Libraries",
        "date": "2026-05-14",
        "volume": "12",
        "issue": "3",
        "pages": "101-115",
        "issn": "1234-5678",
        "doi": "10.1000/edge.1",
        "publisher": "ACM",
    }
    original_enrich = {"abstract": "Line one of abstract.\nLine two of abstract."}

    ris_file = tmp_path / "citations.ris"
    ris_file.write_text(generate_ris_block(original_item, original_enrich), encoding="utf-8")

    records = parse_ris_file(str(ris_file))
    assert len(records) == 1
    item, enrich, _affs, _atts = ris_record_to_item(records[0])

    assert item["doctype"] == "Conference Paper"
    assert item["title"] == "Edge AI for Repositories"
    assert item["norm_authors"] == ["Doe, Jane", "Smith, Alex"]
    assert item["journal"] == "Proc. Digital Libraries"
    assert item["date"] == "2026-05-14"
    assert item["volume"] == "12"
    assert item["issue"] == "3"
    assert item["pages"] == "101-115"
    assert item["issn"] == "1234-5678"
    assert item["doi"] == "10.1000/edge.1"
    assert item["publisher"] == "ACM"
    assert "Line one of abstract." in enrich["abstract"]
    assert "Line two of abstract." in enrich["abstract"]


def test_build_saf_from_ris_uses_sibling_report_and_writes_dublin_core(tmp_path):
    cfg = _make_config(tmp_path)
    ris_dir = tmp_path / "run"
    ris_dir.mkdir()

    ris_path = ris_dir / "citations.ris"
    ris_path.write_text(
        "\n".join([
            "TY  - JOUR",
            "TI  - Clinical Nursing Study",
            "AU  - Jane Doe",
            "JO  - Journal of Nursing",
            "PY  - 2026/02/10",
            "VL  - 4",
            "IS  - 2",
            "SP  - 10",
            "EP  - 22",
            "SN  - 2000-1111",
            "DO  - 10.1000/nurs.2",
            "PB  - Wiley",
            "ER  - ",
        ]) + "\n",
        encoding="utf-8",
    )

    report_path = ris_dir / "harvest_report_20260101_20261231.csv"
    report_path.write_text(
        "DOI,Title,ISSN,Doc_Type,Source,Folder_Type,Dept,PDF_Status,PDF_Source,OA_Status\n"
        "10.1000/nurs.2,Clinical Nursing Study,2000-1111,Article,openalex,Items_Only_Link,Faculty_of_Nursing,Missing,None,Gold\n",
        encoding="utf-8",
    )

    out_dir = tmp_path / "saf_out"
    stats = build_saf_from_ris(str(ris_path), str(out_dir), cfg)

    assert stats["written"] == 1
    assert stats["link_only"] == 1

    item_dir = out_dir / "Faculty_of_Nursing" / "item_000"
    assert (item_dir / "dublin_core.xml").exists()
    assert (item_dir / "metadata_oaire.xml").exists()
    assert (item_dir / "link.txt").read_text(encoding="utf-8").strip() == "DOI: https://doi.org/10.1000/nurs.2"
    assert (out_dir / "import_batch.sh").exists()

    dc_root = ET.parse(item_dir / "dublin_core.xml").getroot()
    dc_values = {(el.attrib["element"], el.attrib["qualifier"]): el.text for el in dc_root.findall("dcvalue")}
    assert dc_values[("title", "none")] == "Clinical Nursing Study"
    assert dc_values[("date", "issued")] == "2026-02-10"
    assert dc_values[("identifier", "doi")] == "10.1000/nurs.2"
    assert dc_values[("identifier", "uri")] == "https://doi.org/10.1000/nurs.2"
    assert dc_values[("rights", "none")] == "open access"
    assert dc_values[("type", "none")] == "journal article"
    assert dc_values[("language", "iso")] == "en_CA"

    oaire_root = ET.parse(item_dir / "metadata_oaire.xml").getroot()
    oaire_values = {(el.attrib["element"], el.attrib["qualifier"]): el.text for el in oaire_root.findall("dcvalue")}
    assert oaire_values[("resourceType", "none")] == "http://purl.org/coar/resource_type/c_6501"
    assert oaire_values[("citation", "title")] == "Journal of Nursing"
    assert oaire_values[("citation", "startPage")] == "10"
    assert oaire_values[("citation", "endPage")] == "22"


def test_build_saf_from_ris_attaches_safe_pdf_and_blocks_traversal(tmp_path):
    cfg = _make_config(tmp_path)
    ris_dir = tmp_path / "zotero_export"
    pdf_file = ris_dir / "files" / "10" / "paper.pdf"
    pdf_file.parent.mkdir(parents=True)
    pdf_file.write_bytes(b"%PDF-1.4 sample")

    outside_secret = tmp_path / "secret.pdf"
    outside_secret.write_bytes(b"%PDF-1.4 secret")

    ris_path = ris_dir / "citations.ris"
    ris_path.write_text(
        "\n".join([
            "TY  - JOUR",
            "TI  - Safe Attachment Paper",
            "DO  - 10.1000/safe.1",
            "AD  - School of Computer Science, University of Windsor",
            "L1  - files/10/paper.pdf",
            "ER  - ",
            "",
            "TY  - JOUR",
            "TI  - Traversal Attempt",
            "DO  - 10.1000/bad.2",
            "L1  - ../secret.pdf",
            "ER  - ",
        ]) + "\n",
        encoding="utf-8",
    )

    out_dir = tmp_path / "saf_out"
    stats = build_saf_from_ris(str(ris_path), str(out_dir), cfg)

    assert stats["with_pdf"] == 1
    assert stats["link_only"] == 1

    good_dir = out_dir / "School_of_Computer_Science" / "item_000"
    assert (good_dir / "article.pdf").read_bytes() == b"%PDF-1.4 sample"
    assert (good_dir / "contents").read_text(encoding="utf-8") == "article.pdf"
    assert not (good_dir / "link.txt").exists()

    bad_dir = out_dir / "University_of_Windsor" / "item_001"
    assert not (bad_dir / "article.pdf").exists()
    assert (bad_dir / "link.txt").exists()

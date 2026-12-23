import csv
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import faculty_to_dspace_persons as persons_mod
from faculty_to_dspace_persons import (
    _author_name_match_quality,
    generate_dspace_person_packages,
    is_current_affiliated_openalex_author,
    load_orgunit_uuid_index,
    parse_and_validate_faculty_csv,
    resolve_orgunit_uuid,
    validate_orcid_checksum,
)
from fedharv.config import ConfigManager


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
StartDate = 2026-01-01
EndDate = 2026-12-31

[DSpace]
AdminEmail = admin@uwindsor.ca
BinPath = /dspace/bin/dspace
DefaultCollectionHandle = 123456789/0

[Collections]
Faculty_of_Nursing = 123456789/11
Faculty_of_Engineering_Mechanical_Automotive_Materials = 123456789/12

[Mappings]
automotive = Automotive_Research_and_Development_Centre
nursing = Faculty_of_Nursing
mechanical, automotive = Faculty_of_Engineering_Mechanical_Automotive_Materials
mechanical = Faculty_of_Engineering_Mechanical_Automotive_Materials
odette = Odette_School_of_Business
""".strip(),
        encoding="utf-8",
    )
    return ConfigManager(str(cfg_path))


def test_validate_orcid_checksum_enforces_iso_7064_mod_11_2():
    assert validate_orcid_checksum("0000-0001-9126-9651") == ("0000-0001-9126-9651", None)
    assert validate_orcid_checksum("https://orcid.org/0000-0002-7870-760x") == ("0000-0002-7870-760X", None)
    assert validate_orcid_checksum("0009-0008-5954-7023") == ("0009-0008-5954-7023", None)

    oid_short, err_short = validate_orcid_checksum("0000-0002-6590-425")
    assert oid_short is None
    assert err_short == "invalid_orcid_format"

    oid_bad, err_bad = validate_orcid_checksum("0000-0001-9126-9652")
    assert oid_bad is None
    assert "invalid_orcid_checksum" in err_bad


def test_parse_and_validate_quarantines_duplicate_and_malformed_orcids_and_strips_honorific(tmp_path):
    csv_file = tmp_path / "faculty.csv"
    csv_file.write_text(
        "\n".join([
            "GivenName,Surname,UserPrincipalName,Department,ORCID",
            "Dr. Abdul-Fattah,Asfour,asfour@uwindsor.ca,Civil and Environmental Engineering,0009-0003-3865-0623",
            "Maria,Giannotti,mgiannot@uwindsor.ca,Faculty of Nursing,0000-0002-6904-439X",
            "Natalie,Giannotti,natalieg@uwindsor.ca,Faculty of Nursing,0000-0002-6904-439X",
            "Juanita,Stephen,jstephen@uwindsor.ca,Interdisciplinary Studies,0000-0002-6590-425",
            "Seyed Pouyan,Eslami,eslami@uwindsor.ca,Odette School Of Business,0000-0002-5885-7969",
        ]) + "\n",
        encoding="utf-8",
    )

    records, warnings = parse_and_validate_faculty_csv(str(csv_file))
    assert len(records) == 5

    by_email = {r["email"]: r for r in records}
    assert by_email["asfour@uwindsor.ca"]["given_name"] == "Abdul-Fattah"
    assert by_email["asfour@uwindsor.ca"]["orcid"] == "0009-0003-3865-0623"

    # Both claimants of the duplicate ORCID have their ORCID quarantined
    assert by_email["mgiannot@uwindsor.ca"]["orcid"] is None
    assert by_email["natalieg@uwindsor.ca"]["orcid"] is None
    assert by_email["jstephen@uwindsor.ca"]["orcid"] is None
    assert by_email["eslami@uwindsor.ca"]["department"] == "Odette School of Business"

    issues = {w["Issue"] for w in warnings}
    assert "cleaned_honorific" in issues
    assert "duplicate_orcid_quarantined" in issues
    assert "invalid_orcid_format" in issues


def test_generate_dspace_person_packages_writes_saf_batch_csv_zips_and_openalex_enrichment(tmp_path, monkeypatch):
    cfg = _make_config(tmp_path)
    csv_file = tmp_path / "faculty.csv"
    csv_file.write_text(
        "\n".join([
            "GivenName,Surname,UserPrincipalName,Department,ORCID",
            "Jamie,Crawley,jcrawley@uwindsor.ca,Faculty of Nursing,0000-0002-5067-0753",
            "Jalal,Ahamed,jahamed@uwindsor.ca,\"Mechanical, Automotive & Materials Engineering\",",
            "Ambiguous,Author,ambig@uwindsor.ca,Faculty of Nursing,",
        ]) + "\n",
        encoding="utf-8",
    )

    class FakeAPIClient:
        def __init__(self, _cfg):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def lookup_openalex_institution_id(self, _affil):
            return "I12345"

        def fetch_openalex_author_by_orcid(self, orcid):
            assert orcid == "0000-0002-5067-0753"
            return {"id": "https://openalex.org/A5000000001"}

        def search_openalex_authors(self, query_key):
            if query_key.startswith("Jalal Ahamed|"):
                return [
                    {
                        "id": "https://openalex.org/A5000000002",
                        "display_name": "Jalal Ahamed",
                        "orcid": "https://orcid.org/0000-0002-3346-6187",
                    }
                ]
            return [
                {"id": "https://openalex.org/A1", "display_name": "Ambiguous Author"},
                {"id": "https://openalex.org/A2", "display_name": "Ambiguous Author"},
            ]

    monkeypatch.setattr(persons_mod, "APIClient", FakeAPIClient)

    out_dir = tmp_path / "person_out"
    summary = generate_dspace_person_packages(
        csv_path=str(csv_file),
        output_dir=str(out_dir),
        config=cfg,
        enrich_openalex=True,
        overwrite=True,
    )

    assert summary["exported"] == 3
    assert summary["with_orcid"] == 2
    assert summary["with_openalex_id"] == 2
    assert summary["zip_packages"] == 2

    # Verify Mechanical, Automotive & Materials Engineering mapped correctly (not to Automotive Research Centre)
    mame_item = out_dir / "SAF" / "Faculty_of_Engineering_Mechanical_Automotive_Materials" / "item_0001"
    assert mame_item.exists()
    assert (mame_item / "contents").read_text(encoding="utf-8") == ""

    dspace_xml = ET.parse(mame_item / "metadata_dspace.xml").getroot()
    dspace_vals = {(el.attrib["element"], el.attrib["qualifier"]): el.text for el in dspace_xml.findall("dcvalue")}
    assert dspace_vals[("entity", "type")] == "Person"

    dc_xml = ET.parse(mame_item / "dublin_core.xml").getroot()
    dc_vals = {(el.attrib["element"], el.attrib["qualifier"]): el.text for el in dc_xml.findall("dcvalue")}
    assert dc_vals[("title", "none")] == "Ahamed, Jalal"

    person_xml = ET.parse(mame_item / "metadata_person.xml").getroot()
    person_vals = [(el.attrib["element"], el.attrib["qualifier"], el.text) for el in person_xml.findall("dcvalue")]
    assert ("familyName", "none", "Ahamed") in person_vals
    assert ("givenName", "none", "Jalal") in person_vals
    assert ("email", "none", "jahamed@uwindsor.ca") in person_vals
    assert ("affiliation", "name", "Mechanical, Automotive & Materials Engineering") in person_vals
    assert ("affiliation", "name", "University of Windsor") in person_vals
    assert ("identifier", "orcid", "0000-0002-3346-6187") in person_vals
    assert ("identifier", "openalex", "A5000000002") in person_vals

    # Verify DSpace 10 Batch Metadata Import CSV keeps literal '+' in id column
    with open(out_dir / "dspace_person_entities_import.csv", "r", encoding="utf-8", newline="") as f:
        batch_rows = list(csv.DictReader(f))
    assert len(batch_rows) == 3
    assert all(r["id"] == "+" for r in batch_rows)
    assert all(r["dspace.entity.type"] == "Person" for r in batch_rows)
    assert batch_rows[0]["collection"] == "123456789/11"
    assert batch_rows[1]["collection"] == "123456789/12"
    assert batch_rows[1]["person.identifier.orcid"] == "0000-0002-3346-6187"
    assert batch_rows[1]["person.identifier.openalex"] == "A5000000002"

    # Verify --flat + --orcid-only mode (--no-openalex equivalent) and clean ZIP naming
    flat_out = tmp_path / "flat_out"
    flat_summary = generate_dspace_person_packages(
        csv_path=str(csv_file),
        output_dir=str(flat_out),
        config=cfg,
        orcid_only=True,
        flat=True,
        collection_override="123456789/99",
        enrich_openalex=False,
        overwrite=True,
    )
    assert flat_summary["exported"] == 1
    flat_zip = flat_out / "SAF_Packages" / "SAF.zip"
    assert flat_zip.exists()
    with zipfile.ZipFile(flat_zip) as zf:
        assert "item_0000/metadata_dspace.xml" in zf.namelist()
        assert "item_0000/metadata_person.xml" in zf.namelist()
        assert "item_0000/contents" in zf.namelist()


def test_generate_dspace_person_packages_writes_orgunit_relationships_in_saf_zips_and_csv(tmp_path):
    cfg = _make_config(tmp_path)
    csv_file = tmp_path / "faculty.csv"
    csv_file.write_text(
        "\n".join([
            "GivenName,Surname,UserPrincipalName,Department,ORCID",
            "Mir Munir,Rahim,rahim5@uwindsor.ca,Biology,0000-0002-4622-1082",
            "Jalal,Ahamed,jahamed@uwindsor.ca,\"Mechanical, Automotive & Materials Engineering\",0000-0002-3346-6187",
            "Peter,Frise,pfrise@uwindsor.ca,,",
        ]) + "\n",
        encoding="utf-8",
    )

    orgunits_file = tmp_path / "orgunits.csv"
    orgunits_file.write_text(
        "\n".join([
            "id,collection,dspace.entity.type,organization.legalName",
            "\"e899a101-e787-4268-a1e9-c9e796ef8cfd\",\"123456789/2\",\"OrgUnit\",\"Department of Integrative Biology\"",
            "\"59974cc6-e37a-46d2-a86b-7145d6fc26ba\",\"123456789/2\",\"OrgUnit\",\"Department of Mechanical, Automotive and Materials Engineering\"",
            "\"44aa8b69-b4e1-4e99-a8fd-4193ddfd7fef\",\"123456789/2\",\"OrgUnit\",\"University of Windsor\"",
        ]) + "\n",
        encoding="utf-8",
    )

    org_index = load_orgunit_uuid_index(str(orgunits_file))
    assert resolve_orgunit_uuid("Biology", "University of Windsor", org_index) == (
        "e899a101-e787-4268-a1e9-c9e796ef8cfd",
        "Department of Integrative Biology",
    )
    assert resolve_orgunit_uuid(None, "University of Windsor", org_index) == (
        "44aa8b69-b4e1-4e99-a8fd-4193ddfd7fef",
        "University of Windsor",
    )

    out_dir = tmp_path / "person_rel_out"
    summary = generate_dspace_person_packages(
        csv_path=str(csv_file),
        output_dir=str(out_dir),
        config=cfg,
        orgunits_csv_path=str(orgunits_file),
        flat=True,
        overwrite=True,
    )
    assert summary["exported"] == 3
    assert summary["with_orgunit_relation"] == 3

    zip_path = out_dir / "SAF_Packages" / "SAF.zip"
    with zipfile.ZipFile(zip_path) as zf:
        assert zf.read("item_0000/relationships").decode("utf-8") == (
            "relation.isOrgUnitOfPerson e899a101-e787-4268-a1e9-c9e796ef8cfd\n"
        )
        assert zf.read("item_0001/relationships").decode("utf-8") == (
            "relation.isOrgUnitOfPerson 59974cc6-e37a-46d2-a86b-7145d6fc26ba\n"
        )
        assert zf.read("item_0002/relationships").decode("utf-8") == (
            "relation.isOrgUnitOfPerson 44aa8b69-b4e1-4e99-a8fd-4193ddfd7fef\n"
        )

    with open(out_dir / "dspace_person_entities_import.csv", "r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert [r["relation.isOrgUnitOfPerson"] for r in rows] == [
        "e899a101-e787-4268-a1e9-c9e796ef8cfd",
        "59974cc6-e37a-46d2-a86b-7145d6fc26ba",
        "44aa8b69-b4e1-4e99-a8fd-4193ddfd7fef",
    ]


def test_openalex_currency_and_name_disambiguation_rejects_alumni_and_wrong_given_names():
    # Current UWindsor researcher
    current_prof = {
        "id": "https://openalex.org/A5001",
        "display_name": "Balakumar Balasingam",
        "last_known_institutions": [{"id": "https://openalex.org/I74413500", "display_name": "University of Windsor"}],
        "affiliations": [
            {"institution": {"id": "https://openalex.org/I74413500", "display_name": "University of Windsor"}, "years": [2026, 2025]},
        ],
    }
    assert is_current_affiliated_openalex_author(current_prof, "I74413500", "University of Windsor", reference_year=2026) is True
    assert _author_name_match_quality(current_prof, "Bala", "Balasingam") == "full"

    # Former UWindsor student who moved to University of Toronto in 2020-2026
    former_student = {
        "id": "https://openalex.org/A5002",
        "display_name": "Zhuo Wang",
        "orcid": "https://orcid.org/0000-0001-5109-3700",
        "last_known_institutions": [{"id": "https://openalex.org/I185261750", "display_name": "University of Toronto"}],
        "affiliations": [
            {"institution": {"id": "https://openalex.org/I185261750", "display_name": "University of Toronto"}, "years": [2026, 2024, 2022]},
            {"institution": {"id": "https://openalex.org/I74413500", "display_name": "University of Windsor"}, "years": [2016, 2015]},
        ],
    }
    assert is_current_affiliated_openalex_author(former_student, "I74413500", "University of Windsor", reference_year=2026) is False

    # Conflicting given name ('Jichang Wang' vs 'Zhuo Wang') and substring trap ('Brooke Wuerch' vs 'Dan Wu')
    jichang = {"display_name": "Jichang Wang", "display_name_alternatives": ["J. Wang"]}
    assert _author_name_match_quality(jichang, "Zhuo", "Wang") is None
    wuerch = {"display_name": "Brooke Wuerch"}
    assert _author_name_match_quality(wuerch, "Dan", "Wu") is None
    dave = {"display_name": "David M. Andrews"}
    assert _author_name_match_quality(dave, "Dave", "Andrews") == "full"

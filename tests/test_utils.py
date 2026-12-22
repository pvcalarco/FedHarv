from pathlib import Path

import pytest

from fedharv.config import ConfigError, ConfigManager, parse_metadata_field
from fedharv.utils import (
    affiliation_matches_target,
    clean_openalex_author_id,
    clean_orcid,
    clean_text,
    deep_get,
    determine_primary_department,
    encode_doi_for_url,
    ensure_list_of_dicts,
    extract_leiden_topics,
    extract_openalex_work_details,
    extract_target_affiliations,
    extract_unsdg_badges,
    load_from_cache,
    normalize_doctype,
    normalize_oa_status,
    resolve_vor_links,
    save_to_cache,
)


def test_deep_get_handles_list_of_dicts():
    payload = {"outer": [{"inner": {"value": 42}}]}
    assert deep_get(payload, ["outer", "inner", "value"]) == 42


def test_ensure_list_of_dicts_filters_non_dict_items():
    data = [{"a": 1}, "x", 4, {"b": 2}]
    assert ensure_list_of_dicts(data) == [{"a": 1}, {"b": 2}]


def test_normalize_oa_status_for_scielo_prefix_forces_diamond():
    assert normalize_oa_status("gold", doi="10.1590/abcd.123") == "Diamond"
    assert normalize_oa_status("closed") == "Closed"
    assert normalize_oa_status("unknown") == "Unknown"


def test_normalize_doctype_maps_book_section_to_book_chapter():
    assert normalize_doctype("book-section") == "Book Chapter"


def test_affiliation_matches_target_is_case_insensitive_and_rejects_generic_substrings():
    assert affiliation_matches_target(["University of Windsor, Faculty of Law"], "university of windsor") is True
    assert affiliation_matches_target(["University"], "University of Windsor") is False
    assert affiliation_matches_target(["Windsor"], "University of Windsor") is False


def test_cache_isolates_cache_dirs_and_persists_empty_dict(tmp_path: Path):
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"

    save_to_cache("datacite", "10.1/missing", {}, str(dir_a))
    assert load_from_cache("datacite", "10.1/missing", str(dir_a)) == {}
    assert load_from_cache("datacite", "10.1/missing", str(dir_b)) is None


def test_config_manager_uses_env_fallback_for_blank_ini_and_strips_email_brackets(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOPUS_API_KEY", "env-scopus")
    monkeypatch.setenv("CROSSREF_TOKEN", "env-crossref")
    monkeypatch.setenv("OPENALEX_API_KEY", "env-oa")

    cfg_path = tmp_path / "config.ini"
    cfg_path.write_text(
        f"""
[Authentication]
ScopusKey =
CrossrefPlusToken =
OpenAlexKey =

[General]
Email = [user@example.org]
OutputDir = {(tmp_path / 'out').as_posix()}
CacheDir = {(tmp_path / 'cache').as_posix()}

[Search]
Affiliation = Example University
StartDate = 2026-01-01
EndDate = 2026-01-31
""".strip(),
        encoding="utf-8",
    )

    cfg = ConfigManager(str(cfg_path))
    assert cfg.SCOPUS_KEY == "env-scopus"
    assert cfg.CROSSREF_TOKEN == "env-crossref"
    assert cfg.OPENALEX_KEY == "env-oa"
    assert cfg.EMAIL_CONTACT == "user@example.org"


def test_config_manager_raises_config_error_for_inverted_dates(tmp_path):
    cfg_path = tmp_path / "bad.ini"
    cfg_path.write_text(
        """
[General]
Email = user@example.org

[Search]
Affiliation = Example University
StartDate = 2026-05-01
EndDate = 2026-01-01
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(ConfigError):
        ConfigManager(str(cfg_path))


def test_clean_text_preserves_math_and_unescapes_html_entities():
    raw = "<jats:p>Results showed p < 0.05 and q > 0.01 for AT&amp;T&#x2019;s <i>model</i>.</jats:p>"
    assert clean_text(raw) == "Results showed p < 0.05 and q > 0.01 for AT&T\u2019s model."


def test_encode_doi_for_url_encodes_reserved_chars_but_preserves_slash():
    assert encode_doi_for_url("10.1002/a#b?c") == "10.1002/a%23b%3Fc"


def test_config_manager_resolves_relative_output_dir_from_src_parent(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    cfg_path = src_dir / "config.ini"
    cfg_path.write_text(
        f"""
[General]
Email = user@example.org
OutputDir = Output-{{StartYear}}
CacheDir = {(tmp_path / 'cache').as_posix()}

[Search]
Affiliation = Example University
StartDate = 2026-01-01
EndDate = 2026-01-31
""".strip(),
        encoding="utf-8",
    )
    cfg = ConfigManager(str(cfg_path))
    assert Path(cfg.OUTPUT_DIR) == tmp_path / "Output-2026"


def test_determine_primary_department_uses_word_boundaries_and_math_stem():
    unit_map = {
        "law": "Faculty_of_Law",
        "environment": "School_of_the_Environment",
        "civil": "Faculty_of_Engineering_Civil_Environmental",
        "math": "Faculty_of_Science_Mathematics_Statistics",
    }
    # 'Lawrence' must NOT match 'law'
    assert (
        determine_primary_department(
            ["Lawrence Technological University", "University of Windsor"], unit_map, "University of Windsor"
        )
        == "University_of_Windsor"
    )
    # 'Environmental' must NOT steal 'Civil and Environmental Engineering'
    assert (
        determine_primary_department(
            ["Department of Civil and Environmental Engineering, University of Windsor"],
            unit_map,
            "University of Windsor",
        )
        == "Faculty_of_Engineering_Civil_Environmental"
    )
    # 'math' stem still matches 'Mathematics'
    assert (
        determine_primary_department(
            ["Department of Mathematics and Statistics, University of Windsor"],
            unit_map,
            "University of Windsor",
        )
        == "Faculty_of_Science_Mathematics_Statistics"
    )


def test_extract_target_affiliations_excludes_external_coauthors():
    item = {
        "source": "openalex",
        "raw": {
            "authorships": [
                {
                    "institutions": [{"display_name": "University of Toronto"}],
                    "raw_affiliation_strings": ["Department of Chemistry, University of Toronto"],
                },
                {
                    "institutions": [{"display_name": "University of Windsor"}],
                    "raw_affiliation_strings": ["Faculty of Nursing, University of Windsor, Windsor, ON"],
                },
            ]
        },
    }
    cr = {
        "affiliations": [
            "Department of Physics, McGill University",
            "Faculty of Nursing, University of Windsor",
        ]
    }
    target_affs = extract_target_affiliations(item, cr, "University of Windsor")
    assert all("Windsor" in a for a in target_affs)
    assert not any("Chemistry" in a or "Physics" in a for a in target_affs)


def test_clean_pid_helpers_and_metadata_field_parser():
    assert clean_orcid("https://orcid.org/0000-0002-1825-0097/") == "0000-0002-1825-0097"
    assert clean_openalex_author_id("https://openalex.org/A5023888391") == "A5023888391"
    assert clean_openalex_author_id("a5023888391") == "A5023888391"
    assert clean_openalex_author_id("https://openalex.org/W12345") is None

    assert parse_metadata_field("dc.subject") == ("dc", "subject", None)
    assert parse_metadata_field("local.subject.sdg") == ("local", "subject", "sdg")
    assert parse_metadata_field("none") is None
    with pytest.raises(ConfigError):
        parse_metadata_field("invalid_single_token")


def test_extract_openalex_leiden_topics_unsdgs_and_metrics():
    raw_work = {
        "id": "https://openalex.org/W123456789",
        "type": "article",
        "open_access": {"oa_status": "hybrid"},
        "fwci": 0.0,
        "cited_by_count": 0,
        "topics": [
            {"display_name": "Lower Ranked Topic", "score": 0.65},
            {"display_name": "Top Granular Leiden Topic", "score": 0.98},
        ],
        "sustainable_development_goals": [
            {"id": "https://metadata.un.org/sdg/13", "display_name": "Climate action", "score": 0.75},
            {"id": "https://openalex.org/sdgs/7", "display_name": "Affordable and clean energy", "score": 0.91},
            {"id": "https://metadata.un.org/sdg/1", "display_name": "No poverty", "score": 0.15},
        ],
    }
    assert extract_leiden_topics(raw_work) == ["Top Granular Leiden Topic", "Lower Ranked Topic"]
    assert extract_unsdg_badges(raw_work, min_score=0.4) == [
        "SDG 7: Affordable and Clean Energy",
        "SDG 13: Climate Action",
    ]
    details = extract_openalex_work_details(raw_work, sdg_min_score=0.4)
    assert details["openalex_id"] == "W123456789"
    assert details["fwci"] == 0.0
    assert details["cited_by_count"] == 0


def test_resolve_vor_links_distinguishes_published_vor_from_missing_or_preprint():
    closed_with_doi_and_pub = {
        "source": "openalex",
        "doi": "10.1016/j.example.2026.01",
        "raw_type": "article",
        "raw": {"primary_location": {"landing_page_url": "https://doi.org/10.1016/j.example.2026.01"}},
    }
    cr = {"vor_url": "https://linkinghub.elsevier.com/retrieve/pii/S0001", "raw_type": "journal-article"}
    res1 = resolve_vor_links(closed_with_doi_and_pub, cr_data=cr)
    assert res1["has_vor"] is True
    assert res1["doi_uri"] == "https://doi.org/10.1016/j.example.2026.01"
    assert res1["publisher_vor_url"] == "https://linkinghub.elsevier.com/retrieve/pii/S0001"

    no_doi_with_landing = {
        "source": "openalex",
        "doi": None,
        "raw_type": "book-chapter",
        "raw": {"primary_location": {"landing_page_url": "https://press.example.org/books/ch4"}},
    }
    res2 = resolve_vor_links(no_doi_with_landing)
    assert res2["has_vor"] is True
    assert res2["doi_uri"] is None
    assert res2["publisher_vor_url"] == "https://press.example.org/books/ch4"

    no_links = {"source": "openalex", "doi": None, "raw_type": "article", "raw": {"primary_location": {}}}
    assert resolve_vor_links(no_links)["has_vor"] is False

    preprint_only = {
        "source": "openalex",
        "doi": "10.48550/arxiv.2601.00001",
        "raw_type": "preprint",
        "raw": {
            "type": "preprint",
            "primary_location": {
                "landing_page_url": "https://arxiv.org/abs/2601.00001",
                "version": "submittedVersion",
                "source": {"type": "repository"},
            },
        },
    }
    assert resolve_vor_links(preprint_only)["has_vor"] is False

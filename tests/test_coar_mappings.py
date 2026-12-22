from fedharv.coar_access_rights import (
    COAR_EMBARGOED_ACCESS,
    COAR_METADATA_ONLY,
    COAR_OPEN_ACCESS,
    COAR_RESTRICTED_ACCESS,
    resolve_access_right,
    resolve_license_uri,
)
from fedharv.coar_resource_types import COAR_OTHER, resolve_coar_type


def test_resolve_access_right_maps_oa_statuses_and_overrides():
    assert resolve_access_right("diamond") == COAR_OPEN_ACCESS
    assert resolve_access_right("Gold") == COAR_OPEN_ACCESS
    assert resolve_access_right("hybrid") == COAR_OPEN_ACCESS
    assert resolve_access_right("green") == COAR_OPEN_ACCESS
    assert resolve_access_right("bronze") == COAR_OPEN_ACCESS
    assert resolve_access_right("Open Access") == COAR_OPEN_ACCESS
    assert resolve_access_right("closed") == COAR_METADATA_ONLY
    assert resolve_access_right(None) == COAR_METADATA_ONLY
    assert resolve_access_right("gold", is_embargoed=True) == COAR_EMBARGOED_ACCESS
    assert resolve_access_right("gold", is_restricted=True) == COAR_RESTRICTED_ACCESS
    assert resolve_access_right("Bronze", is_metadata_only=True) == COAR_METADATA_ONLY


def test_resolve_license_uri_normalizes_openalex_cc_and_pseudo_licenses():
    assert resolve_license_uri("cc-by") == "https://creativecommons.org/licenses/by/4.0/"
    assert resolve_license_uri("https://openalex.org/licenses/cc-by-nc-nd") == (
        "https://creativecommons.org/licenses/by-nc-nd/4.0/"
    )
    assert resolve_license_uri("CC BY 4.0") == "https://creativecommons.org/licenses/by/4.0/"
    assert resolve_license_uri("cc-by-3.0") == "https://creativecommons.org/licenses/by/3.0/"
    assert resolve_license_uri("http://creativecommons.org/licenses/by-sa/4.0") == (
        "https://creativecommons.org/licenses/by-sa/4.0/"
    )
    assert resolve_license_uri("cc0") == "https://creativecommons.org/publicdomain/zero/1.0/"
    assert resolve_license_uri("public-domain") == "https://creativecommons.org/publicdomain/mark/1.0/"
    assert resolve_license_uri("https://publisher.example/open-license") == "https://publisher.example/open-license"
    assert resolve_license_uri("other-oa") is None
    assert resolve_license_uri("publisher-specific-oa") is None
    assert resolve_license_uri("implied-oa") is None
    assert resolve_license_uri(None) is None


def test_resolve_coar_type_covers_openalex_crossref_orcid_ris_and_fallback():
    oa_article = resolve_coar_type("article", source="openalex")
    assert oa_article.uri == "http://purl.org/coar/resource_type/c_6501"
    assert oa_article.label == "journal article"
    assert oa_article.general == "literature"

    oa_review = resolve_coar_type("review", source="openalex")
    assert oa_review.uri == "http://purl.org/coar/resource_type/c_dcae04bc"
    assert oa_review.label == "review article"

    oa_data_paper = resolve_coar_type("data-paper", source="openalex")
    assert oa_data_paper.uri == "http://purl.org/coar/resource_type/c_beb9"
    assert oa_data_paper.label == "data paper"

    cr_proc = resolve_coar_type("proceedings-article", source="crossref")
    assert cr_proc.uri == "http://purl.org/coar/resource_type/c_5794"
    assert cr_proc.label == "conference paper"

    cr_preprint = resolve_coar_type("posted-content", source="crossref")
    assert cr_preprint.uri == "http://purl.org/coar/resource_type/c_816b"
    assert cr_preprint.label == "preprint"

    orcid_dataset = resolve_coar_type("data-set", source="orcid")
    assert orcid_dataset.uri == "http://purl.org/coar/resource_type/c_ddb1"
    assert orcid_dataset.general == "dataset"

    ris_chap = resolve_coar_type("CHAP", source="ris")
    assert ris_chap.uri == "http://purl.org/coar/resource_type/c_3248"
    assert ris_chap.label == "book part"

    fallback = resolve_coar_type(None, source="openalex", fallback_doctype="Conference Paper")
    assert fallback.uri == "http://purl.org/coar/resource_type/c_5794"

    assert resolve_coar_type("unmapped-custom-genre", source="openalex") == COAR_OTHER

# SPDX-License-Identifier: AGPL-3.0-only
"""
COAR Resource Type Vocabulary mappings for FedHarv -> DSpace 10.0 (OpenAIRE v4).

Each mapping entry returns a COARResourceType(uri, label, general):
    (coar_uri, coar_label, resource_type_general)

Aligned with OpenAIRE Guidelines for Literature Repository Managers v4.0
and the COAR Resource Type Vocabulary.
"""

from typing import NamedTuple, Optional


class COARResourceType(NamedTuple):
    uri: str
    label: str
    general: str  # "literature" | "dataset" | "software" | "other research product"


# Canonical COAR Resource Type concepts reused across source vocabularies
COAR_JOURNAL_ARTICLE = COARResourceType(
    "http://purl.org/coar/resource_type/c_6501",
    "journal article",
    "literature",
)
COAR_REVIEW_ARTICLE = COARResourceType(
    "http://purl.org/coar/resource_type/c_dcae04bc",
    "review article",
    "literature",
)
COAR_CONTRIBUTION_TO_JOURNAL = COARResourceType(
    "http://purl.org/coar/resource_type/c_3e5a",
    "contribution to journal",
    "literature",
)
COAR_JOURNAL = COARResourceType(
    "http://purl.org/coar/resource_type/c_0640",
    "journal",
    "literature",
)
COAR_BOOK = COARResourceType(
    "http://purl.org/coar/resource_type/c_2f33",
    "book",
    "literature",
)
COAR_BOOK_PART = COARResourceType(
    "http://purl.org/coar/resource_type/c_3248",
    "book part",
    "literature",
)
COAR_BOOK_REVIEW = COARResourceType(
    "http://purl.org/coar/resource_type/c_ba08",
    "book review",
    "literature",
)
COAR_CONFERENCE_OBJECT = COARResourceType(
    "http://purl.org/coar/resource_type/c_c94f",
    "conference object",
    "literature",
)
COAR_CONFERENCE_PAPER = COARResourceType(
    "http://purl.org/coar/resource_type/c_5794",
    "conference paper",
    "literature",
)
COAR_CONFERENCE_POSTER = COARResourceType(
    "http://purl.org/coar/resource_type/c_6670",
    "conference poster",
    "literature",
)
COAR_CONFERENCE_PROCEEDINGS = COARResourceType(
    "http://purl.org/coar/resource_type/c_f744",
    "conference proceedings",
    "literature",
)
COAR_DATA_PAPER = COARResourceType(
    "http://purl.org/coar/resource_type/c_beb9",
    "data paper",
    "literature",
)
COAR_DATASET = COARResourceType(
    "http://purl.org/coar/resource_type/c_ddb1",
    "dataset",
    "dataset",
)
COAR_THESIS = COARResourceType(
    "http://purl.org/coar/resource_type/c_46ec",
    "thesis",
    "literature",
)
COAR_DOCTORAL_THESIS = COARResourceType(
    "http://purl.org/coar/resource_type/c_db06",
    "doctoral thesis",
    "literature",
)
COAR_EDITORIAL = COARResourceType(
    "http://purl.org/coar/resource_type/c_b239",
    "editorial",
    "literature",
)
COAR_LETTER = COARResourceType(
    "http://purl.org/coar/resource_type/c_0857",
    "letter",
    "literature",
)
COAR_REVIEW = COARResourceType(
    "http://purl.org/coar/resource_type/c_efa0",
    "review",
    "literature",
)
COAR_PREPRINT = COARResourceType(
    "http://purl.org/coar/resource_type/c_816b",
    "preprint",
    "literature",
)
COAR_WORKING_PAPER = COARResourceType(
    "http://purl.org/coar/resource_type/c_8042",
    "working paper",
    "literature",
)
COAR_REPORT = COARResourceType(
    "http://purl.org/coar/resource_type/c_93fc",
    "report",
    "literature",
)
COAR_TECHNICAL_REPORT = COARResourceType(
    "http://purl.org/coar/resource_type/c_18gh",
    "technical report",
    "literature",
)
COAR_TECHNICAL_DOCUMENTATION = COARResourceType(
    "http://purl.org/coar/resource_type/c_71bd",
    "technical documentation",
    "literature",
)
COAR_RESEARCH_PROPOSAL = COARResourceType(
    "http://purl.org/coar/resource_type/c_baaf",
    "research proposal",
    "other research product",
)
COAR_SOFTWARE = COARResourceType(
    "http://purl.org/coar/resource_type/c_5ce6",
    "software",
    "software",
)
COAR_PATENT = COARResourceType(
    "http://purl.org/coar/resource_type/c_15cd",
    "patent",
    "other research product",
)
COAR_INTERACTIVE_RESOURCE = COARResourceType(
    "http://purl.org/coar/resource_type/c_e9a0",
    "interactive resource",
    "other research product",
)
COAR_IMAGE = COARResourceType(
    "http://purl.org/coar/resource_type/c_c513",
    "image",
    "other research product",
)
COAR_MOVING_IMAGE = COARResourceType(
    "http://purl.org/coar/resource_type/c_8a7e",
    "moving image",
    "other research product",
)
COAR_SOUND = COARResourceType(
    "http://purl.org/coar/resource_type/c_18cc",
    "sound",
    "other research product",
)
COAR_LECTURE = COARResourceType(
    "http://purl.org/coar/resource_type/c_8544",
    "lecture",
    "other research product",
)
COAR_OTHER_LITERATURE = COARResourceType(
    "http://purl.org/coar/resource_type/c_1843",
    "other",
    "literature",
)

# Default fallback when an incoming type is missing or unrecognized
COAR_OTHER = COARResourceType(
    uri="http://purl.org/coar/resource_type/c_1843",
    label="other",
    general="other research product",
)

# ------------------------------------------------------------------------------
# 1. OpenAlex Work Types -> OpenAIRE v4 COAR Resource Type
# Reference: https://help.openalex.org/data/work-types/
# ------------------------------------------------------------------------------
OPENALEX_TO_COAR: dict[str, COARResourceType] = {
    "article": COAR_JOURNAL_ARTICLE,
    "book": COAR_BOOK,
    "book-chapter": COAR_BOOK_PART,
    "book-review": COAR_BOOK_REVIEW,
    "conference-abstract": COAR_CONFERENCE_OBJECT,
    "conference-paper": COAR_CONFERENCE_PAPER,
    "data-paper": COAR_DATA_PAPER,
    "dataset": COAR_DATASET,
    "dissertation": COAR_THESIS,
    "editorial": COAR_EDITORIAL,
    "erratum": COAR_OTHER_LITERATURE,
    "letter": COAR_LETTER,
    "libguides": COAR_TECHNICAL_DOCUMENTATION,
    "paratext": COAR_OTHER,
    "peer-review": COAR_REVIEW,
    "preprint": COAR_PREPRINT,
    "reference-entry": COAR_BOOK_PART,
    "report": COAR_REPORT,
    "retraction": COAR_OTHER_LITERATURE,
    "review": COAR_REVIEW_ARTICLE,
    "software": COAR_SOFTWARE,
    "software-paper": COAR_JOURNAL_ARTICLE,
    "standard": COAR_TECHNICAL_REPORT,
    "study-registration": COAR_RESEARCH_PROPOSAL,
    "supplementary-materials": COAR_OTHER,
    "other": COAR_OTHER,
}

# ------------------------------------------------------------------------------
# 2. CrossRef Work Types -> OpenAIRE v4 COAR Resource Type
# Reference: https://api.crossref.org/types
# ------------------------------------------------------------------------------
CROSSREF_TO_COAR: dict[str, COARResourceType] = {
    "journal-article": COAR_JOURNAL_ARTICLE,
    "journal-issue": COAR_CONTRIBUTION_TO_JOURNAL,
    "journal": COAR_JOURNAL,
    "book": COAR_BOOK,
    "edited-book": COAR_BOOK,
    "monograph": COAR_BOOK,
    "reference-book": COAR_BOOK,
    "book-chapter": COAR_BOOK_PART,
    "book-section": COAR_BOOK_PART,
    "book-part": COAR_BOOK_PART,
    "book-track": COAR_BOOK_PART,
    "reference-entry": COAR_BOOK_PART,
    "proceedings-article": COAR_CONFERENCE_PAPER,
    "conference-paper": COAR_CONFERENCE_PAPER,
    "proceedings": COAR_CONFERENCE_PROCEEDINGS,
    "posted-content": COAR_PREPRINT,
    "preprint": COAR_PREPRINT,
    "report": COAR_REPORT,
    "report-component": COAR_REPORT,
    "dataset": COAR_DATASET,
    "dissertation": COAR_THESIS,
    "peer-review": COAR_REVIEW,
    "standard": COAR_TECHNICAL_REPORT,
    "grant": COAR_RESEARCH_PROPOSAL,
    "software": COAR_SOFTWARE,
    "other": COAR_OTHER,
}

# ------------------------------------------------------------------------------
# 3. ORCID Work Types (API 3.0+ & Legacy) -> OpenAIRE v4 COAR Resource Type
# Reference: https://info.orcid.org/ufaqs/what-work-types-does-orcid-support/
# ------------------------------------------------------------------------------
ORCID_TO_COAR: dict[str, COARResourceType] = {
    # Academic Publications
    "journal-article": COAR_JOURNAL_ARTICLE,
    "journal-issue": COAR_CONTRIBUTION_TO_JOURNAL,
    "book": COAR_BOOK,
    "book-chapter": COAR_BOOK_PART,
    "edited-book": COAR_BOOK,
    "preprint": COAR_PREPRINT,
    "working-paper": COAR_WORKING_PAPER,
    "dissertation-thesis": COAR_THESIS,
    "dissertation": COAR_DOCTORAL_THESIS,
    # Conferences
    "conference-paper": COAR_CONFERENCE_PAPER,
    "conference-poster": COAR_CONFERENCE_POSTER,
    "conference-abstract": COAR_CONFERENCE_OBJECT,
    "conference-output": COAR_CONFERENCE_OBJECT,
    "conference-presentation": COAR_CONFERENCE_OBJECT,
    # Review, Editing & Reports
    "book-review": COAR_BOOK_REVIEW,
    "review": COAR_REVIEW,
    "report": COAR_REPORT,
    "research-technique": COAR_TECHNICAL_DOCUMENTATION,
    # Data, Software & Creative Outputs
    "data-set": COAR_DATASET,
    "software": COAR_SOFTWARE,
    "patent": COAR_PATENT,
    "online-resource": COAR_INTERACTIVE_RESOURCE,
    "image": COAR_IMAGE,
    "moving-image": COAR_MOVING_IMAGE,
    "sound": COAR_SOUND,
    "lecture-speech": COAR_LECTURE,
    "other": COAR_OTHER,
}

# ------------------------------------------------------------------------------
# 4. RIS & FedHarv Normalized DocTypes -> OpenAIRE v4 COAR Resource Type
# ------------------------------------------------------------------------------
RIS_TO_COAR: dict[str, COARResourceType] = {
    "jour": COAR_JOURNAL_ARTICLE,
    "ejour": COAR_JOURNAL_ARTICLE,
    "mgzn": COAR_CONTRIBUTION_TO_JOURNAL,
    "news": COAR_CONTRIBUTION_TO_JOURNAL,
    "chap": COAR_BOOK_PART,
    "book": COAR_BOOK,
    "ebook": COAR_BOOK,
    "edbook": COAR_BOOK,
    "conf": COAR_CONFERENCE_PAPER,
    "cpaper": COAR_CONFERENCE_PAPER,
    "data": COAR_DATASET,
    "rprt": COAR_REPORT,
    "thes": COAR_THESIS,
    "unpb": COAR_PREPRINT,
    "comp": COAR_SOFTWARE,
    "pat": COAR_PATENT,
}

DOCTYPE_TO_COAR: dict[str, COARResourceType] = {
    "article": COAR_JOURNAL_ARTICLE,
    "journal article": COAR_JOURNAL_ARTICLE,
    "review": COAR_REVIEW_ARTICLE,
    "review article": COAR_REVIEW_ARTICLE,
    "book": COAR_BOOK,
    "book chapter": COAR_BOOK_PART,
    "book part": COAR_BOOK_PART,
    "book review": COAR_BOOK_REVIEW,
    "conference paper": COAR_CONFERENCE_PAPER,
    "conference object": COAR_CONFERENCE_OBJECT,
    "conference poster": COAR_CONFERENCE_POSTER,
    "data paper": COAR_DATA_PAPER,
    "dataset": COAR_DATASET,
    "thesis": COAR_THESIS,
    "dissertation": COAR_THESIS,
    "editorial": COAR_EDITORIAL,
    "letter": COAR_LETTER,
    "preprint": COAR_PREPRINT,
    "working paper": COAR_WORKING_PAPER,
    "report": COAR_REPORT,
    "technical report": COAR_TECHNICAL_REPORT,
    "software": COAR_SOFTWARE,
    "patent": COAR_PATENT,
    "other": COAR_OTHER,
}

_SOURCE_MAPPINGS: dict[str, dict[str, COARResourceType]] = {
    "openalex": OPENALEX_TO_COAR,
    "crossref": CROSSREF_TO_COAR,
    "orcid": ORCID_TO_COAR,
    "ris": RIS_TO_COAR,
    "doctype": DOCTYPE_TO_COAR,
}


def resolve_coar_type(
    work_type: Optional[str],
    source: str = "openalex",
    fallback_doctype: Optional[str] = None,
) -> COARResourceType:
    """
    Resolve a raw work type string from OpenAlex, CrossRef, ORCID, RIS, or
    FedHarv's normalized doctype into a COARResourceType tuple.
    """
    mapping = _SOURCE_MAPPINGS.get((source or "openalex").strip().lower(), OPENALEX_TO_COAR)

    if work_type and isinstance(work_type, str):
        normalized = work_type.strip().lower()
        if normalized in mapping:
            return mapping[normalized]
        if normalized in DOCTYPE_TO_COAR:
            return DOCTYPE_TO_COAR[normalized]

    if fallback_doctype and isinstance(fallback_doctype, str):
        fb_norm = fallback_doctype.strip().lower()
        if fb_norm in DOCTYPE_TO_COAR:
            return DOCTYPE_TO_COAR[fb_norm]

    return COAR_OTHER

# SPDX-License-Identifier: AGPL-3.0-only
"""
COAR Access Rights & OpenAIRE v4 License Condition mappings
for FedHarv -> DSpace 10.0 (/server/oai/openaire4).

COAR Access Rights Vocabulary (mandatory in OpenAIRE v4):
  - open access:          http://purl.org/coar/access_right/c_abf2
  - embargoed access:     http://purl.org/coar/access_right/c_f1cf
  - restricted access:    http://purl.org/coar/access_right/c_16ec
  - metadata only access: http://purl.org/coar/access_right/c_14cb
"""

import re
from typing import NamedTuple, Optional


class COARAccessRight(NamedTuple):
    uri: str
    label: str


# Canonical COAR Access Right concepts (PURL URIs mandated by OpenAIRE v4)
COAR_OPEN_ACCESS = COARAccessRight(
    uri="http://purl.org/coar/access_right/c_abf2",
    label="open access",
)
COAR_EMBARGOED_ACCESS = COARAccessRight(
    uri="http://purl.org/coar/access_right/c_f1cf",
    label="embargoed access",
)
COAR_RESTRICTED_ACCESS = COARAccessRight(
    uri="http://purl.org/coar/access_right/c_16ec",
    label="restricted access",
)
COAR_METADATA_ONLY = COARAccessRight(
    uri="http://purl.org/coar/access_right/c_14cb",
    label="metadata only access",
)

# ------------------------------------------------------------------------------
# 1. OpenAlex / Unpaywall / FedHarv OA status -> COAR Access Rights
# Reference: https://help.openalex.org/data/works/open-access/
# ------------------------------------------------------------------------------
OPENALEX_OA_STATUS_TO_COAR: dict[str, COARAccessRight] = {
    "diamond": COAR_OPEN_ACCESS,      # Fully OA journal, no APC on record
    "gold": COAR_OPEN_ACCESS,         # Fully OA journal with APC (or open publisher record)
    "fullgold": COAR_OPEN_ACCESS,     # Legacy alias for Gold OA
    "hybrid": COAR_OPEN_ACCESS,       # Open license in a toll-access journal
    "green": COAR_OPEN_ACCESS,        # Free copy in a repository / preprint server
    "repository": COAR_OPEN_ACCESS,   # Repository-hosted Green OA alias
    "bronze": COAR_OPEN_ACCESS,       # Free-to-read on publisher page (no explicit license)
    "open access": COAR_OPEN_ACCESS,  # Generic FedHarv normalized OA label
    "embargoed": COAR_EMBARGOED_ACCESS,
    "embargoed access": COAR_EMBARGOED_ACCESS,
    "restricted": COAR_RESTRICTED_ACCESS,
    "restricted access": COAR_RESTRICTED_ACCESS,
    "closed": COAR_METADATA_ONLY,     # No free full-text copy available
    "metadata only access": COAR_METADATA_ONLY,
    "unknown": COAR_METADATA_ONLY,
}

# ------------------------------------------------------------------------------
# 2. License strings -> OpenAIRE v4 oaire:licenseCondition canonical URIs
# Reference: https://help.openalex.org/data/licenses/
# ------------------------------------------------------------------------------
OPENALEX_LICENSE_TO_URI: dict[str, Optional[str]] = {
    # Creative Commons 4.0 canonical HTTPS URIs
    "cc-by": "https://creativecommons.org/licenses/by/4.0/",
    "cc-by-sa": "https://creativecommons.org/licenses/by-sa/4.0/",
    "cc-by-nd": "https://creativecommons.org/licenses/by-nd/4.0/",
    "cc-by-nc": "https://creativecommons.org/licenses/by-nc/4.0/",
    "cc-by-nc-sa": "https://creativecommons.org/licenses/by-nc-sa/4.0/",
    "cc-by-nc-nd": "https://creativecommons.org/licenses/by-nc-nd/4.0/",
    # Public domain / waiver
    "cc0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "cc-0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "cc0-1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "public-domain": "https://creativecommons.org/publicdomain/mark/1.0/",
    "pd": "https://creativecommons.org/publicdomain/mark/1.0/",
    "pdm": "https://creativecommons.org/publicdomain/mark/1.0/",
    # OpenAlex catch-all / publisher-specific pseudo-licenses (no single deed URI)
    "publisher-specific-oa": None,
    "other-oa": None,
    "implied-oa": None,
    "unspecified": None,
}

_CC_VERSIONED_TOKEN_RE = re.compile(
    r"^cc[-\s]+(by(?:[-\s]+(?:nc|nd|sa))*)(?:[-\s]+(\d+\.\d+))?$",
    re.IGNORECASE,
)
_CC_URL_RE = re.compile(
    r"^https?://(?:www\.)?creativecommons\.org/(licenses|publicdomain)/([^?#]+)",
    re.IGNORECASE,
)


def resolve_access_right(
    oa_status: Optional[str],
    *,
    is_embargoed: bool = False,
    is_restricted: bool = False,
    is_metadata_only: bool = False,
) -> COARAccessRight:
    """
    Resolve an OpenAlex / Unpaywall / FedHarv OA status string to a COARAccessRight tuple.

    Optional overrides handle local repository bitstream states that
    OpenAlex cannot see directly (e.g., an embargoed accepted manuscript,
    a campus-only restricted item, or a metadata-only record with no local
    bitstream in DSpace 10).
    """
    if is_embargoed:
        return COAR_EMBARGOED_ACCESS
    if is_restricted:
        return COAR_RESTRICTED_ACCESS
    if is_metadata_only:
        return COAR_METADATA_ONLY
    if not oa_status or not isinstance(oa_status, str):
        return COAR_METADATA_ONLY

    return OPENALEX_OA_STATUS_TO_COAR.get(oa_status.strip().lower(), COAR_METADATA_ONLY)


def resolve_license_uri(license_str: Optional[str]) -> Optional[str]:
    """
    Convert an OpenAlex/Unpaywall/DOAJ license string (e.g., 'cc-by', 'CC BY 4.0',
    'cc-by-nc-nd'), an OpenAlex license ID ('https://openalex.org/licenses/cc-by'),
    or a full license deed URL to its canonical URI for dc.rights.uri and
    oaire:licenseCondition.
    """
    if not license_str or not isinstance(license_str, str):
        return None

    raw = license_str.strip()
    if not raw:
        return None

    normalized = raw.lower()
    if "/licenses/" in normalized and "openalex.org" in normalized:
        normalized = normalized.rsplit("/licenses/", 1)[-1].strip("/")

    # Normalize Creative Commons URLs consistently to canonical https://.../ trailing-slash form
    cc_url_match = _CC_URL_RE.match(raw)
    if cc_url_match and "openalex.org" not in normalized:
        kind = cc_url_match.group(1).lower()
        rest = cc_url_match.group(2).strip("/")
        return f"https://creativecommons.org/{kind}/{rest}/"

    # Keep any other explicit license deed URL intact
    if normalized.startswith(("http://", "https://")):
        return raw

    # Exact lookup in OpenAlex / short token map
    if normalized in OPENALEX_LICENSE_TO_URI:
        return OPENALEX_LICENSE_TO_URI[normalized]

    # Normalize space/underscore variants like "CC BY", "CC BY-NC 4.0", "cc-by-3.0"
    compact = re.sub(r"[\s_]+", "-", normalized).strip("-")
    if compact in OPENALEX_LICENSE_TO_URI:
        return OPENALEX_LICENSE_TO_URI[compact]

    m = _CC_VERSIONED_TOKEN_RE.match(normalized)
    if m:
        clauses = re.sub(r"[\s_]+", "-", m.group(1).lower())
        version = m.group(2) or "4.0"
        candidate_key = f"cc-{clauses}"
        if version == "4.0" and candidate_key in OPENALEX_LICENSE_TO_URI:
            return OPENALEX_LICENSE_TO_URI[candidate_key]
        if candidate_key in OPENALEX_LICENSE_TO_URI:
            return f"https://creativecommons.org/licenses/{clauses}/{version}/"

    return None

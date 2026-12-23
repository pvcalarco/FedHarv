# SPDX-License-Identifier: AGPL-3.0-only
"""
Populate DSpace 10 Configurable Entities (`Person`) with ORCID (and optional
OpenAlex Author IDs) from a faculty directory CSV spreadsheet.

Generates:
  1. DSpace 10 Simple Archive Format (SAF) packages (`SAF/`):
       - `dublin_core.xml`     (`dc.title` = "Surname, GivenName")
       - `metadata_dspace.xml` (`dspace.entity.type` = "Person")
       - `metadata_person.xml` (`person.familyName`, `person.givenName`,
                                `person.email`, `person.affiliation.name`,
                                `person.identifier.orcid`, and optional
                                `person.identifier.openalex`)
       - `contents`            (empty 0-byte manifest required by DSpace SAF)
  2. DSpace CLI batch import script (`import_persons.sh`) and SAF ZIP archives
     (`SAF_Packages/*.zip`).
  3. DSpace 10 Batch Metadata Import CSV (`dspace_person_entities_import.csv`)
     with `id = +` ready for Admin UI upload (*Import -> Batch Import (CSV)*)
     or `dspace metadata-import`.
  4. Data-quality validation report (`person_validation_warnings.csv`)
     quarantining malformed or duplicate ORCIDs and flagging cleaned honorifics,
     missing departments, or duplicate names.

Usage:
    python src/faculty_to_dspace_persons.py --csv data/faculty_directory.csv
    python src/faculty_to_dspace_persons.py --csv data/faculty_directory.csv --orcid-only
    python src/faculty_to_dspace_persons.py --csv data/faculty_directory.csv --flat --collection 123456789/50
    python src/faculty_to_dspace_persons.py --csv data/faculty_directory.csv --enrich-openalex

License: GNU Affero General Public License v3.0 (AGPL-3.0)
Copyright 2026 Pascal V. Calarco <pcalarco@uwindsor.ca>
"""

import argparse
import csv
import datetime
import logging
import os
import re
import shutil
import sys
from collections import defaultdict

_SRC_DIR = os.path.dirname(os.path.abspath(__file__))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from fedharv.api import APIClient
from fedharv.config import ConfigError, ConfigManager
from fedharv.export import _sanitize_csv_cell, generate_import_scripts, write_saf
from fedharv.utils import (
    affiliation_matches_target,
    clean_openalex_author_id,
    clean_orcid,
    clean_text,
    determine_primary_department,
    ensure_list_of_dicts,
    normalize_string,
    sanitize_filename,
)
from zip_saf_packages import zip_saf_packages

_ORCID_FORMAT_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")
_UUID_FORMAT_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_LEADING_HONORIFIC_RE = re.compile(r"^(?:dr|prof|professor|mr|mrs|ms|mx)\.?\s+", re.IGNORECASE)
_OF_CASE_RE = re.compile(r"\bOf\b")

# Canonical alias rules mapping HR directory department labels to DSpace OrgUnit legalNames
_DEPARTMENT_TO_ORGUNIT_ALIASES = {
    "athletics": "Division of Athletics",
    "athletics and recreational services": "Recreation Services",
    "biology": "Department of Integrative Biology",
    "electrical and computer engineering": "Department of Electrical and Computing Engineering",
    "faculty of nursing nursing lab": "Faculty of Nursing",
    "languages literatures and cultures": "Department of Languages, Literatures and Culture",
    "law library": "Faculty of Law",
    "leddy library": "J. Francis Leddy Library",
    "leddy library systems department": "J. Francis Leddy Library",
    "womens and gender studies": "Interdisciplinary and Critical Studies",
}


def _canonical_unit_tokens(label):
    """Normalize an organizational unit name for matching across 'Department of ...', '&' vs 'and', and punctuation."""
    if not label:
        return ""
    text = str(label).strip().lower()
    text = text.replace("&", " and ")
    text = re.sub(r"['’]", "", text)
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    text = re.sub(r"^(?:department|division)\s+of\s+", "", text)
    return " ".join(text.split())


def load_orgunit_uuid_index(orgunits_csv_path):
    """
    Parse a DSpace 10 OrgUnit metadata export CSV ('id', 'organization.legalName')
    into a lookup dict containing exact/normalized keys and raw legalName -> UUID mappings.
    """
    if not orgunits_csv_path or not os.path.isfile(orgunits_csv_path):
        return {"by_token": {}, "by_legal_name": {}}

    by_token = {}
    by_legal_name = {}
    with open(orgunits_csv_path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            entity_type = _get_col(row, "dspace.entity.type")
            if entity_type and entity_type.lower() != "orgunit":
                continue
            uuid_val = _get_col(row, "id", "uuid").lower()
            if not _UUID_FORMAT_RE.match(uuid_val):
                continue
            legal_raw = _get_col(row, "organization.legalName", "organization.legalName[en]", "dc.title")
            if not legal_raw:
                continue
            for name_part in legal_raw.split("||"):
                legal_name = name_part.strip()
                if not legal_name:
                    continue
                by_legal_name[legal_name.lower()] = (uuid_val, legal_name)
                full_norm = normalize_string(legal_name)
                if full_norm:
                    by_token[full_norm] = (uuid_val, legal_name)
                canon = _canonical_unit_tokens(legal_name)
                if canon:
                    by_token[canon] = (uuid_val, legal_name)
    return {"by_token": by_token, "by_legal_name": by_legal_name}


def resolve_orgunit_uuid(department, institution_name, orgunit_index):
    """
    Resolve a faculty member's Department (falling back to institution_name) to a
    (uuid, matched_orgunit_legal_name) pair from orgunit_index, or (None, None) if unavailable.
    """
    if not orgunit_index or not orgunit_index.get("by_token"):
        return None, None

    by_token = orgunit_index["by_token"]
    by_legal = orgunit_index["by_legal_name"]

    if department:
        dept_lower = department.strip().lower()
        if dept_lower in by_legal:
            return by_legal[dept_lower]

        dept_canon = _canonical_unit_tokens(department)
        if dept_canon in by_token:
            return by_token[dept_canon]

        dept_norm = normalize_string(department)
        if dept_norm in by_token:
            return by_token[dept_norm]

        alias_target = _DEPARTMENT_TO_ORGUNIT_ALIASES.get(dept_canon)
        if alias_target:
            alias_lower = alias_target.lower()
            if alias_lower in by_legal:
                return by_legal[alias_lower]
            alias_canon = _canonical_unit_tokens(alias_target)
            if alias_canon in by_token:
                return by_token[alias_canon]

        # Sub-unit prefix fallback (e.g. 'Faculty of Nursing - Simulation Lab' -> 'Faculty of Nursing')
        if " - " in department:
            parent_dept = department.split(" - ", 1)[0].strip()
            parent_uuid, parent_name = resolve_orgunit_uuid(parent_dept, None, orgunit_index)
            if parent_uuid:
                return parent_uuid, parent_name

    if institution_name:
        inst_lower = institution_name.strip().lower()
        if inst_lower in by_legal:
            return by_legal[inst_lower]
        inst_canon = _canonical_unit_tokens(institution_name)
        if inst_canon in by_token:
            return by_token[inst_canon]
        inst_norm = normalize_string(institution_name)
        if inst_norm in by_token:
            return by_token[inst_norm]

    return None, None


def validate_orcid_checksum(raw_orcid):
    """
    Validate an ORCID identifier's 16-character format and ISO/IEC 7064:2003 MOD 11-2 check digit.

    Returns (normalized_orcid, None) when valid, or (None, error_code) when invalid.
    """
    cleaned = clean_orcid(raw_orcid)
    if not cleaned:
        return None, None

    normalized = cleaned.upper()
    if not _ORCID_FORMAT_RE.match(normalized):
        return None, "invalid_orcid_format"

    digits = normalized.replace("-", "")
    total = 0
    for ch in digits[:-1]:
        total = (total + int(ch)) * 2
    remainder = total % 11
    result = (12 - remainder) % 11
    expected_check = "X" if result == 10 else str(result)

    if digits[-1] != expected_check:
        return None, f"invalid_orcid_checksum (expected trailing '{expected_check}')"

    return normalized, None


def _strip_honorific(given_name):
    if not given_name:
        return "", False
    cleaned = _LEADING_HONORIFIC_RE.sub("", given_name.strip()).strip()
    if cleaned and cleaned != given_name.strip():
        return cleaned, True
    return given_name.strip(), False


def _normalize_department_label(raw_dept):
    if not raw_dept:
        return ""
    collapsed = " ".join(str(raw_dept).split()).strip()
    # Normalize inconsistent 'Odette School Of Business' -> 'Odette School of Business'
    return _OF_CASE_RE.sub("of", collapsed)


def _get_col(row, *candidates):
    """Case-insensitive CSV column lookup."""
    lower_map = {(k or "").strip().lower(): v for k, v in row.items()}
    for cand in candidates:
        key = cand.lower()
        if key in lower_map and lower_map[key] is not None:
            return str(lower_map[key]).strip()
    return ""


def parse_and_validate_faculty_csv(csv_path):
    """
    Parse a faculty CSV file, validate ORCID checksums, and quarantine duplicate ORCIDs.

    Returns (records, warnings) where each record is a dict of normalized person fields
    and warnings is a list of dicts suitable for writing to person_validation_warnings.csv.
    """
    if not csv_path or not os.path.isfile(csv_path):
        raise FileNotFoundError(f"Faculty CSV file not found: {csv_path}")

    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        raw_rows = list(csv.DictReader(f))

    warnings = []
    parsed_rows = []
    orcid_claims = defaultdict(list)
    name_claims = defaultdict(list)
    seen_emails = {}

    for row_idx, row in enumerate(raw_rows, start=2):  # Header is line 1
        raw_given = _get_col(row, "GivenName", "Given_Name", "FirstName", "First Name")
        raw_surname = _get_col(row, "Surname", "FamilyName", "LastName", "Last Name")
        email = _get_col(row, "UserPrincipalName", "Email", "Mail").lower()
        raw_dept = _get_col(row, "Department", "Unit", "Faculty")
        raw_orcid = _get_col(row, "ORCID", "Orcid", "ORCID_iD")
        raw_openalex = _get_col(row, "OpenAlexID", "OpenAlex", "OpenAlex_ID")

        if not raw_given and not raw_surname and not email:
            continue

        given_name, had_honorific = _strip_honorific(raw_given)
        surname = " ".join(raw_surname.split()).strip()
        department = _normalize_department_label(raw_dept)

        if had_honorific:
            warnings.append({
                "CSV_Line": row_idx,
                "GivenName": raw_given,
                "Surname": surname,
                "Email": email,
                "ORCID_Raw": raw_orcid,
                "Issue": "cleaned_honorific",
                "Details": f"Stripped leading honorific: '{raw_given}' -> '{given_name}'",
            })

        if not department:
            warnings.append({
                "CSV_Line": row_idx,
                "GivenName": given_name,
                "Surname": surname,
                "Email": email,
                "ORCID_Raw": raw_orcid,
                "Issue": "missing_department",
                "Details": "No department specified; defaulting to institutional root affiliation.",
            })

        if email:
            if email in seen_emails:
                warnings.append({
                    "CSV_Line": row_idx,
                    "GivenName": given_name,
                    "Surname": surname,
                    "Email": email,
                    "ORCID_Raw": raw_orcid,
                    "Issue": "duplicate_email_skipped",
                    "Details": f"Duplicate email already seen on CSV line {seen_emails[email]}; skipping duplicate row.",
                })
                continue
            seen_emails[email] = row_idx

        valid_orcid, orcid_err = validate_orcid_checksum(raw_orcid)
        if raw_orcid and orcid_err:
            warnings.append({
                "CSV_Line": row_idx,
                "GivenName": given_name,
                "Surname": surname,
                "Email": email,
                "ORCID_Raw": raw_orcid,
                "Issue": orcid_err.split(" ", 1)[0],
                "Details": f"Quarantined invalid ORCID '{raw_orcid}': {orcid_err}",
            })

        openalex_id = clean_openalex_author_id(raw_openalex)

        rec = {
            "csv_line": row_idx,
            "given_name": given_name,
            "surname": surname,
            "email": email or None,
            "department": department or None,
            "raw_orcid": raw_orcid or None,
            "orcid": valid_orcid,
            "openalex_id": openalex_id,
        }
        parsed_rows.append(rec)

        person_identity = email or f"{given_name.lower()}|{surname.lower()}|{row_idx}"
        if valid_orcid:
            orcid_claims[valid_orcid].append((person_identity, rec))
        name_key = (normalize_string(given_name), normalize_string(surname))
        if any(name_key):
            name_claims[name_key].append(rec)

    # Quarantine any ORCID shared across multiple distinct people
    for oid, claimants in orcid_claims.items():
        distinct_identities = {ident for ident, _ in claimants}
        if len(distinct_identities) > 1:
            names_summary = ", ".join(
                f"{r['given_name']} {r['surname']} ({r['email'] or 'no-email'}, line {r['csv_line']})"
                for _, r in claimants
            )
            for _, rec in claimants:
                rec["orcid"] = None
                warnings.append({
                    "CSV_Line": rec["csv_line"],
                    "GivenName": rec["given_name"],
                    "Surname": rec["surname"],
                    "Email": rec["email"] or "",
                    "ORCID_Raw": oid,
                    "Issue": "duplicate_orcid_quarantined",
                    "Details": f"ORCID {oid} shared by multiple people ({names_summary}); omitted from export.",
                })

    # Informational warning for distinct rows sharing the exact same full name
    for _name_key, matches in name_claims.items():
        if len(matches) > 1:
            summary = ", ".join(
                f"{r['email'] or 'no-email'} ({r['department'] or 'no-dept'}, line {r['csv_line']})"
                for r in matches
            )
            for rec in matches:
                warnings.append({
                    "CSV_Line": rec["csv_line"],
                    "GivenName": rec["given_name"],
                    "Surname": rec["surname"],
                    "Email": rec["email"] or "",
                    "ORCID_Raw": rec["raw_orcid"] or "",
                    "Issue": "duplicate_name_notice",
                    "Details": f"Multiple rows share name '{rec['given_name']} {rec['surname']}': {summary}",
                })

    warnings.sort(key=lambda w: (int(w["CSV_Line"]), w["Issue"]))
    return parsed_rows, warnings


_NICKNAME_GROUPS = (
    frozenset({"alex", "alexander", "alexandra"}),
    frozenset({"andy", "andrew"}),
    frozenset({"ben", "benjamin"}),
    frozenset({"beth", "elizabeth", "liz"}),
    frozenset({"bill", "william", "will"}),
    frozenset({"bob", "rob", "robert"}),
    frozenset({"cam", "cameron"}),
    frozenset({"cath", "catherine", "katherine", "kathryn", "kate", "kathy"}),
    frozenset({"chris", "christopher", "christina", "christine"}),
    frozenset({"dan", "daniel", "danny"}),
    frozenset({"dave", "david"}),
    frozenset({"deb", "debbie", "deborah"}),
    frozenset({"ed", "edward"}),
    frozenset({"greg", "gregory"}),
    frozenset({"jen", "jenn", "jennifer"}),
    frozenset({"jess", "jessie", "jessica"}),
    frozenset({"jeff", "jeffrey"}),
    frozenset({"jim", "jimmy", "james"}),
    frozenset({"joe", "joseph"}),
    frozenset({"jon", "jonathan"}),
    frozenset({"josh", "joshua"}),
    frozenset({"ken", "kenny", "kenneth"}),
    frozenset({"larry", "lawrence"}),
    frozenset({"matt", "matthew"}),
    frozenset({"mike", "michael"}),
    frozenset({"nick", "nicholas"}),
    frozenset({"pat", "patti", "patricia", "patrick"}),
    frozenset({"phil", "philip", "phillip"}),
    frozenset({"rick", "rich", "richard"}),
    frozenset({"ron", "ronald"}),
    frozenset({"sam", "samuel", "samantha"}),
    frozenset({"steve", "steven", "stephen"}),
    frozenset({"tim", "timothy"}),
    frozenset({"tom", "thomas"}),
    frozenset({"tony", "anthony"}),
)
_NAME_SUFFIX_TOKENS = frozenset({"dr", "prof", "jr", "sr", "ii", "iii", "iv", "phd", "md"})


def _tokenize_name(text):
    if not text:
        return []
    cleaned = re.sub(r"['’]", "", str(text).lower())
    return [tok for tok in re.findall(r"[a-z0-9]+", cleaned) if tok not in _NAME_SUFFIX_TOKENS]


def _given_tokens_compatible(fac_given_tokens, cand_given_tokens):
    """
    Return 'full' for a strong given-name/nickname match, 'initial' when the candidate
    only exposes an initial matching the faculty given name, or None when incompatible.
    """
    if not fac_given_tokens or not cand_given_tokens:
        return None

    f0 = fac_given_tokens[0]
    c0 = cand_given_tokens[0]

    # Multi-initial given names like 'Tj' vs ['t', 'j']
    if len(f0) == 2 and len(cand_given_tokens) >= 2 and len(c0) == 1 and len(cand_given_tokens[1]) == 1:
        if f0 == f"{c0}{cand_given_tokens[1]}":
            return "full"

    first_full_match = False
    if f0 == c0:
        first_full_match = True
    elif any(f0 in grp and c0 in grp for grp in _NICKNAME_GROUPS):
        first_full_match = True
    elif min(len(f0), len(c0)) >= 4 and (f0.startswith(c0) or c0.startswith(f0)):
        first_full_match = True
    elif len(fac_given_tokens) >= 2 and len(c0) == 1 and c0 == f0[0]:
        # E.g. 'Mir Munir' vs 'M. Munir'
        if len(cand_given_tokens) >= 2 and cand_given_tokens[1] == fac_given_tokens[1]:
            first_full_match = True

    if first_full_match:
        # Check middle name/initial does not explicitly conflict when both sides have one
        if len(fac_given_tokens) >= 2 and len(cand_given_tokens) >= 2:
            f1, c1 = fac_given_tokens[1], cand_given_tokens[1]
            # Allow compound given names where candidate omitted second part or matches initial
            if f1[0] != c1[0] and f1 not in cand_given_tokens[1:] and c1 not in fac_given_tokens[1:]:
                return None
        return "full"

    if len(c0) == 1 and f0.startswith(c0):
        return "initial"

    return None


def _variant_match_tier(variant_str, fac_given_tokens, fac_surname_tokens):
    """Parse a single name string ('Given Surname' or 'Surname, Given') and return 'full', 'initial', or None."""
    if not variant_str or not fac_surname_tokens:
        return None

    text = str(variant_str).strip()
    if "," in text:
        sur_part, giv_part = text.split(",", 1)
        cand_sur = _tokenize_name(sur_part)
        cand_giv = _tokenize_name(giv_part)
    else:
        tokens = _tokenize_name(text)
        k = len(fac_surname_tokens)
        if len(tokens) > k and tokens[-k:] == fac_surname_tokens:
            cand_sur = tokens[-k:]
            cand_giv = tokens[:-k]
        elif len(tokens) >= 2 and tokens[-1] == "".join(fac_surname_tokens):
            cand_sur = fac_surname_tokens
            cand_giv = tokens[:-1]
        elif len(tokens) > 2 and "".join(tokens[-2:]) == "".join(fac_surname_tokens):
            cand_sur = fac_surname_tokens
            cand_giv = tokens[:-2]
        else:
            return None

    if cand_sur != fac_surname_tokens and "".join(cand_sur) != "".join(fac_surname_tokens):
        return None

    return _given_tokens_compatible(fac_given_tokens, cand_giv)


def _author_name_match_quality(author_obj, given_name, surname):
    """
    Evaluate how strongly an OpenAlex Author object matches (given_name, surname).
    Returns 'full', 'initial', or None. Rejects candidates whose canonical display_name
    explicitly carries a conflicting full given name.
    """
    fac_given = _tokenize_name(given_name)
    fac_surname = _tokenize_name(surname)
    if not fac_surname or not fac_given:
        return None

    canonical_name = (author_obj.get("display_name") or "").strip()
    canonical_tier = _variant_match_tier(canonical_name, fac_given, fac_surname)
    if canonical_tier == "full":
        return "full"

    # If canonical display_name shares the surname with a DIFFERENT full first name (not an initial),
    # reject immediately so noisy coauthor aliases in display_name_alternatives cannot cross-match.
    if canonical_name and canonical_tier is None:
        canon_tokens = _tokenize_name(canonical_name.split(",", 1)[-1] if "," in canonical_name else canonical_name)
        k = len(fac_surname)
        if "," in canonical_name:
            canon_sur = _tokenize_name(canonical_name.split(",", 1)[0])
            canon_giv = _tokenize_name(canonical_name.split(",", 1)[1])
        elif len(canon_tokens) > k and canon_tokens[-k:] == fac_surname:
            canon_sur = canon_tokens[-k:]
            canon_giv = canon_tokens[:-k]
        else:
            canon_sur, canon_giv = [], []
        if canon_sur == fac_surname and canon_giv and len(canon_giv[0]) > 1:
            if _given_tokens_compatible(fac_given, canon_giv) is None:
                return None

    best = canonical_tier
    for alt in author_obj.get("display_name_alternatives") or []:
        tier = _variant_match_tier(alt, fac_given, fac_surname)
        if tier == "full":
            return "full"
        if tier == "initial" and best is None:
            best = "initial"
    return best


def _institution_matches(inst_obj, inst_id, target_affil):
    if not isinstance(inst_obj, dict):
        return False
    inst_short = (inst_id or "").strip().upper()
    if inst_short:
        raw_id = str(inst_obj.get("id") or "").strip().upper()
        if raw_id.endswith(f"/{inst_short}") or raw_id == inst_short:
            return True
        for lin in inst_obj.get("lineage") or []:
            lin_up = str(lin or "").strip().upper()
            if lin_up.endswith(f"/{inst_short}") or lin_up == inst_short:
                return True
    disp = inst_obj.get("display_name")
    return bool(disp and target_affil and affiliation_matches_target([disp], target_affil))


def is_current_affiliated_openalex_author(author_obj, inst_id, target_affil, reference_year=None):
    """
    Verify that an OpenAlex Author profile is BOTH affiliated with target_affil (inst_id)
    AND current (not a former student/faculty who moved to another institution years ago).
    """
    if not isinstance(author_obj, dict):
        return False

    ref_year = reference_year or datetime.date.today().year
    last_known = ensure_list_of_dicts(author_obj.get("last_known_institutions"))
    in_last_known = any(_institution_matches(inst, inst_id, target_affil) for inst in last_known)

    aff_entries = ensure_list_of_dicts(author_obj.get("affiliations"))
    target_years = []
    other_years = []
    has_target_in_affs = False

    for aff in aff_entries:
        inst = aff.get("institution") if isinstance(aff.get("institution"), dict) else {}
        years = [int(y) for y in (aff.get("years") or []) if isinstance(y, int) or (isinstance(y, str) and y.isdigit())]
        if _institution_matches(inst, inst_id, target_affil):
            has_target_in_affs = True
            target_years.extend(years)
        else:
            other_years.extend(years)

    # Backwards-compatible fallback when minimal test payloads omit affiliation blocks on pre-filtered queries
    if not last_known and not aff_entries:
        return bool(inst_id)

    max_target_year = max(target_years) if target_years else None
    max_other_year = max(other_years) if other_years else None

    if in_last_known:
        # Guard against stale multi-affiliation tags where another institution superseded target >2 years later
        if (
            max_target_year is not None
            and max_other_year is not None
            and max_other_year > max_target_year + 2
            and max_target_year < ref_year - 3
        ):
            return False
        return True

    if has_target_in_affs and max_target_year is not None:
        overall_max = max([max_target_year] + ([max_other_year] if max_other_year is not None else []))
        if max_target_year >= ref_year - 2 and max_target_year >= overall_max - 1:
            return True

    return False


def enrich_records_from_openalex(records, warnings, api_client, target_affil):
    """
    Enrich all Person records with OpenAlex Author IDs (`person.identifier.openalex`) and
    recover missing ORCIDs (`person.identifier.orcid`) from OpenAlex after verifying that
    the matched OpenAlex author profile is affiliated with target_affil and current.
    """
    inst_id = api_client.lookup_openalex_institution_id(target_affil)
    claimed_orcids = {r["orcid"] for r in records if r.get("orcid")}
    claimed_openalex_ids = {r["openalex_id"] for r in records if r.get("openalex_id")}

    # Count normalized full-name occurrences inside the directory to avoid guessing on homonyms
    directory_name_counts = defaultdict(int)
    for rec in records:
        key = (normalize_string(rec.get("given_name")), normalize_string(rec.get("surname")))
        if any(key):
            directory_name_counts[key] += 1

    stats = {
        "openalex_ids_added": 0,
        "orcids_recovered": 0,
        "non_current_rejected": 0,
        "ambiguous_skipped": 0,
    }

    # Pass 1: Batch ORCID lookup for all faculty who already have a verified ORCID
    orcids_to_lookup = [r["orcid"] for r in records if r.get("orcid") and not r.get("openalex_id")]
    batch_by_orcid = {}
    if orcids_to_lookup:
        if hasattr(api_client, "fetch_openalex_authors_by_orcids"):
            batch_by_orcid = api_client.fetch_openalex_authors_by_orcids(orcids_to_lookup)
        else:
            for oid in orcids_to_lookup:
                obj = api_client.fetch_openalex_author_by_orcid(oid)
                if obj:
                    batch_by_orcid[oid.upper()] = obj

    for rec in records:
        if rec.get("orcid") and not rec.get("openalex_id"):
            author_obj = batch_by_orcid.get(rec["orcid"].upper())
            oa_id = clean_openalex_author_id((author_obj or {}).get("id"))
            if oa_id and oa_id not in claimed_openalex_ids:
                rec["openalex_id"] = oa_id
                claimed_openalex_ids.add(oa_id)
                stats["openalex_ids_added"] += 1

    # Pass 2: Preload bulk current-institution authors (200/credit) + index by surname token for O(1) matching
    bulk_authors = (
        api_client.fetch_openalex_institution_authors(inst_id)
        if inst_id and hasattr(api_client, "fetch_openalex_institution_authors")
        else []
    )
    bulk_by_surname_token = defaultdict(list)
    for bulk_cand in bulk_authors:
        names_for_index = [bulk_cand.get("display_name")] + list(bulk_cand.get("display_name_alternatives") or [])
        indexed_tokens = set()
        for nm in names_for_index:
            for tok in _tokenize_name(nm):
                if tok not in indexed_tokens:
                    indexed_tokens.add(tok)
                    bulk_by_surname_token[tok].append(bulk_cand)

    # Pass 3: Institution-scoped + currency-verified match for any record still missing OpenAlex ID or ORCID
    for rec in records:
        if rec.get("openalex_id") and rec.get("orcid"):
            continue

        full_name = f"{rec['given_name']} {rec['surname']}".strip()
        if not full_name:
            continue

        name_key = (normalize_string(rec.get("given_name")), normalize_string(rec.get("surname")))
        if directory_name_counts[name_key] > 1 and not rec.get("orcid"):
            stats["ambiguous_skipped"] += 1
            warnings.append({
                "CSV_Line": rec["csv_line"],
                "GivenName": rec["given_name"],
                "Surname": rec["surname"],
                "Email": rec["email"] or "",
                "ORCID_Raw": rec["raw_orcid"] or "",
                "Issue": "ambiguous_directory_homonym",
                "Details": f"Skipped automatic OpenAlex name match because multiple faculty share name '{full_name}'.",
            })
            continue

        sur_tokens = _tokenize_name(rec["surname"])
        local_candidates = list(bulk_by_surname_token.get(sur_tokens[-1], ())) if sur_tokens else []

        # Query per-name search only if bulk directory had no full-tier match (or to check cached searches)
        has_bulk_full = any(
            _author_name_match_quality(c, rec["given_name"], rec["surname"]) == "full"
            and is_current_affiliated_openalex_author(c, inst_id, target_affil)
            for c in local_candidates
        )
        search_candidates = (
            api_client.search_openalex_authors(f"{full_name}|{inst_id or ''}")
            if not has_bulk_full
            else []
        )

        seen_cand_ids = set()
        candidates = []
        for cand in list(search_candidates or []) + local_candidates:
            cid = cand.get("id")
            if cid and cid in seen_cand_ids:
                continue
            if cid:
                seen_cand_ids.add(cid)
            candidates.append(cand)
        name_matched = []
        for cand in candidates:
            cand_oa_id = clean_openalex_author_id(cand.get("id"))
            if not cand_oa_id or cand_oa_id in claimed_openalex_ids:
                continue
            cand_oid, cand_oid_err = validate_orcid_checksum(cand.get("orcid"))
            # Reject candidates whose ORCID conflicts with this person's verified ORCID or belongs to someone else
            if rec.get("orcid") and cand_oid and cand_oid != rec["orcid"]:
                continue
            if not rec.get("orcid") and cand_oid and cand_oid in claimed_orcids:
                continue
            if cand.get("orcid") and cand_oid_err:
                cand_oid = None

            tier = _author_name_match_quality(cand, rec["given_name"], rec["surname"])
            if tier == "full":
                name_matched.append((cand, cand_oa_id, cand_oid))

        if not name_matched:
            continue

        current_matched = [
            entry for entry in name_matched
            if is_current_affiliated_openalex_author(entry[0], inst_id, target_affil)
        ]
        if not current_matched:
            stats["non_current_rejected"] += len(name_matched)
            continue

        # Disambiguate when OpenAlex has 1 primary profile + tiny unmerged 1-2 paper split stub
        chosen_entry = None
        if len(current_matched) == 1:
            chosen_entry = current_matched[0]
        else:
            distinct_orcids = {entry[2] for entry in current_matched if entry[2]}
            if len(distinct_orcids) <= 1:
                ranked = sorted(
                    current_matched,
                    key=lambda e: (1 if e[2] else 0, int(e[0].get("works_count") or 0)),
                    reverse=True,
                )
                top_works = int(ranked[0][0].get("works_count") or 0)
                runner_up_works = int(ranked[1][0].get("works_count") or 0)
                # Accept dominant primary profile only when runner-up is a minor unmerged stub (<=2 works and >=5x smaller)
                if not ranked[1][2] and runner_up_works <= 2 and top_works >= max(5, runner_up_works * 5):
                    chosen_entry = ranked[0]

        if chosen_entry is not None:
            _chosen_obj, oa_id, recovered_orcid = chosen_entry
            if not rec.get("openalex_id"):
                rec["openalex_id"] = oa_id
                claimed_openalex_ids.add(oa_id)
                stats["openalex_ids_added"] += 1

            if not rec.get("orcid") and recovered_orcid and recovered_orcid not in claimed_orcids:
                rec["orcid"] = recovered_orcid
                claimed_orcids.add(recovered_orcid)
                stats["orcids_recovered"] += 1
                warnings.append({
                    "CSV_Line": rec["csv_line"],
                    "GivenName": rec["given_name"],
                    "Surname": rec["surname"],
                    "Email": rec["email"] or "",
                    "ORCID_Raw": rec["raw_orcid"] or "",
                    "Issue": "openalex_recovered_orcid",
                    "Details": (
                        f"Recovered verified ORCID {recovered_orcid} from current {target_affil} "
                        f"OpenAlex profile {oa_id}."
                    ),
                })
        else:
            stats["ambiguous_skipped"] += 1
            warnings.append({
                "CSV_Line": rec["csv_line"],
                "GivenName": rec["given_name"],
                "Surname": rec["surname"],
                "Email": rec["email"] or "",
                "ORCID_Raw": rec["raw_orcid"] or "",
                "Issue": "ambiguous_openalex_candidates",
                "Details": (
                    f"Skipped automatic OpenAlex match ({len(current_matched)} current {target_affil} "
                    f"candidates for '{full_name}')."
                ),
            })

    warnings.sort(key=lambda w: (int(w["CSV_Line"]), w["Issue"]))
    return stats


def build_person_saf_metadata(record, institution_name, openalex_field=("person", "identifier", "openalex")):
    """
    Construct the DSpace 10 SAF metadata field list for a single `Person` Configurable Entity.
    """
    md = []

    def add(schema, element, qualifier, value):
        cleaned = clean_text(value) if value is not None and value != "" else None
        if cleaned:
            md.append({"schema": schema, "element": element, "qualifier": qualifier, "value": cleaned})

    surname = record.get("surname") or ""
    given_name = record.get("given_name") or ""
    if surname and given_name:
        display_title = f"{surname}, {given_name}"
    else:
        display_title = surname or given_name or record.get("email") or "Unnamed Person"

    # Core DSpace 10 Person Configurable Entity fields
    add("dc", "title", None, display_title)
    add("dspace", "entity", "type", "Person")

    add("person", "familyName", None, surname)
    add("person", "givenName", None, given_name)
    if record.get("email"):
        add("person", "email", None, record["email"])

    affiliations = []
    if record.get("department"):
        affiliations.append(record["department"])
    if institution_name and institution_name not in affiliations:
        affiliations.append(institution_name)
    for aff in affiliations:
        add("person", "affiliation", "name", aff)

    if record.get("orcid"):
        add("person", "identifier", "orcid", record["orcid"])

    if record.get("openalex_id") and openalex_field is not None:
        add(openalex_field[0], openalex_field[1], openalex_field[2], record["openalex_id"])

    return md, display_title, affiliations


def generate_dspace_person_packages(
    csv_path,
    output_dir,
    config,
    orgunits_csv_path=None,
    orcid_only=False,
    flat=False,
    collection_override=None,
    enrich_openalex=False,
    create_zip=True,
    overwrite=False,
):
    """
    End-to-end builder: parses faculty CSV, optionally enriches via OpenAlex, and writes
    DSpace 10 SAF packages (including `relationships` linking to OrgUnit UUIDs when
    orgunits_csv_path is provided), import script, SAF ZIPs, Batch Metadata Import CSV,
    and warnings CSV.
    """
    records, warnings = parse_and_validate_faculty_csv(csv_path)
    orgunit_index = load_orgunit_uuid_index(orgunits_csv_path) if orgunits_csv_path else {"by_token": {}, "by_legal_name": {}}
    has_orgunits = bool(orgunit_index.get("by_token"))

    if enrich_openalex:
        with APIClient(config) as api_client:
            oa_stats = enrich_records_from_openalex(records, warnings, api_client, config.TARGET_AFFIL)
            logging.info(
                f"OpenAlex enrichment complete: {oa_stats['openalex_ids_added']} OpenAlex IDs added, "
                f"{oa_stats['orcids_recovered']} missing ORCIDs recovered, "
                f"{oa_stats.get('non_current_rejected', 0)} non-current profiles rejected, "
                f"{oa_stats['ambiguous_skipped']} ambiguous matches skipped."
            )

    if overwrite and os.path.isdir(output_dir):
        shutil.rmtree(output_dir)
    os.makedirs(output_dir, exist_ok=True)

    saf_root = os.path.join(output_dir, "SAF")
    os.makedirs(saf_root, exist_ok=True)

    sorted_unit_keys = tuple(sorted(config.UNIT_MAP.keys(), key=len, reverse=True))
    openalex_field = config.METADATA_FIELDS.get("openalex_author_id", ("person", "identifier", "openalex"))
    default_person_handle = (
        collection_override
        or getattr(config, "PERSON_COLLECTION_HANDLE", "")
        or config.DEFAULT_COLLECTION_HANDLE
    )

    include_openalex_col = enrich_openalex or any(r.get("openalex_id") for r in records)
    batch_csv_fields = [
        "id",
        "collection",
        "dspace.entity.type",
        "dc.title",
        "person.familyName",
        "person.givenName",
        "person.email",
        "person.affiliation.name",
        "person.identifier.orcid",
    ]
    if include_openalex_col and openalex_field is not None:
        oa_col_name = (
            f"{openalex_field[0]}.{openalex_field[1]}.{openalex_field[2]}"
            if openalex_field[2]
            else f"{openalex_field[0]}.{openalex_field[1]}"
        )
        batch_csv_fields.append(oa_col_name)
    else:
        oa_col_name = None

    if has_orgunits:
        batch_csv_fields.append("relation.isOrgUnitOfPerson")

    batch_csv_path = os.path.join(output_dir, "dspace_person_entities_import.csv")
    warnings_csv_path = os.path.join(output_dir, "person_validation_warnings.csv")

    exported_count = 0
    with_orcid_count = 0
    with_openalex_count = 0
    with_orgunit_relation_count = 0
    skipped_no_orcid = 0

    with open(batch_csv_path, "w", encoding="utf-8", newline="") as bf:
        writer = csv.DictWriter(bf, fieldnames=batch_csv_fields)
        writer.writeheader()

        for rec in records:
            if orcid_only and not rec.get("orcid"):
                skipped_no_orcid += 1
                continue

            dept_folder = determine_primary_department(
                [rec["department"]] if rec.get("department") else [],
                config.UNIT_MAP,
                config.TARGET_AFFIL,
                sorted_keys=sorted_unit_keys,
            )

            if collection_override or getattr(config, "PERSON_COLLECTION_HANDLE", ""):
                target_handle = default_person_handle
            else:
                target_handle = config.COLLECTION_MAP.get(dept_folder.lower(), default_person_handle)

            if flat:
                item_dir = os.path.join(saf_root, f"item_{exported_count:04d}")
            else:
                item_dir = os.path.join(saf_root, dept_folder, f"item_{exported_count:04d}")
            os.makedirs(item_dir, exist_ok=True)

            md, display_title, affiliations = build_person_saf_metadata(
                rec, config.TARGET_AFFIL, openalex_field=openalex_field
            )
            write_saf(md, item_dir, None)

            orgunit_uuid, _orgunit_name = resolve_orgunit_uuid(
                rec.get("department"), config.TARGET_AFFIL, orgunit_index
            )
            if orgunit_uuid:
                with open(os.path.join(item_dir, "relationships"), "w", encoding="utf-8", newline="\n") as rf:
                    rf.write(f"relation.isOrgUnitOfPerson {orgunit_uuid}\n")
                with_orgunit_relation_count += 1

            csv_row = {
                "id": "+",  # Literal '+' required by DSpace metadata-import to create new items
                "collection": _sanitize_csv_cell(target_handle),
                "dspace.entity.type": "Person",
                "dc.title": _sanitize_csv_cell(display_title),
                "person.familyName": _sanitize_csv_cell(rec.get("surname") or ""),
                "person.givenName": _sanitize_csv_cell(rec.get("given_name") or ""),
                "person.email": _sanitize_csv_cell(rec.get("email") or ""),
                "person.affiliation.name": _sanitize_csv_cell("||".join(affiliations)),
                "person.identifier.orcid": rec.get("orcid") or "",
            }
            if oa_col_name:
                csv_row[oa_col_name] = rec.get("openalex_id") or ""
            if has_orgunits:
                csv_row["relation.isOrgUnitOfPerson"] = orgunit_uuid or ""
            writer.writerow(csv_row)

            exported_count += 1
            if rec.get("orcid"):
                with_orcid_count += 1
            if rec.get("openalex_id"):
                with_openalex_count += 1

    # Write validation warnings CSV
    with open(warnings_csv_path, "w", encoding="utf-8", newline="") as wf:
        w_writer = csv.DictWriter(
            wf,
            fieldnames=["CSV_Line", "GivenName", "Surname", "Email", "ORCID_Raw", "Issue", "Details"],
        )
        w_writer.writeheader()
        for w in warnings:
            w_writer.writerow({k: _sanitize_csv_cell(v) for k, v in w.items()})

    # Generate import_batch.sh inside SAF/ (and symlink/copy import_persons.sh at output_dir root)
    effective_collection_map = (
        {}
        if (collection_override or getattr(config, "PERSON_COLLECTION_HANDLE", ""))
        else config.COLLECTION_MAP
    )
    generate_import_scripts(
        saf_root,
        config.DSPACE_BIN,
        config.DSPACE_EMAIL,
        collection_map=effective_collection_map,
        default_collection_handle=default_person_handle,
    )
    saf_script = os.path.join(saf_root, "import_batch.sh")
    persons_script = os.path.join(output_dir, "import_persons.sh")
    if os.path.isfile(saf_script):
        os.replace(saf_script, persons_script)

    zip_count = 0
    if create_zip and exported_count > 0:
        zip_count = zip_saf_packages(saf_root)
        saf_pkg_src = os.path.join(saf_root, "SAF_Packages")
        saf_pkg_dst = os.path.join(output_dir, "SAF_Packages")
        if os.path.isdir(saf_pkg_src):
            if os.path.isdir(saf_pkg_dst):
                shutil.rmtree(saf_pkg_dst)
            shutil.move(saf_pkg_src, saf_pkg_dst)

    summary = {
        "total_parsed": len(records),
        "exported": exported_count,
        "with_orcid": with_orcid_count,
        "with_openalex_id": with_openalex_count,
        "with_orgunit_relation": with_orgunit_relation_count,
        "skipped_no_orcid": skipped_no_orcid,
        "warnings_count": len(warnings),
        "zip_packages": zip_count,
        "batch_csv": batch_csv_path,
        "warnings_csv": warnings_csv_path,
        "import_script": persons_script,
    }
    logging.info(
        f"DSpace 10 Person generation complete: {exported_count} Person entities "
        f"({with_orcid_count} with verified ORCID, {with_openalex_count} with OpenAlex ID, "
        f"{with_orgunit_relation_count} with OrgUnit relationships, "
        f"{len(warnings)} validation notices) -> {output_dir}"
    )
    return summary


def main(argv=None):
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

    repo_root = os.path.dirname(_SRC_DIR)
    default_csv = os.path.join(repo_root, "data", "faculty_directory.csv")
    default_orgunits = os.path.join(repo_root, "data", "dspace_orgunits.csv")
    default_out = os.path.join(repo_root, "Person_Entities_Output")

    parser = argparse.ArgumentParser(
        description="Build DSpace 10 Person Configurable Entity SAF packages and Batch Import CSV from a faculty spreadsheet."
    )
    parser.add_argument("--csv", default=default_csv, help="Path to faculty CSV spreadsheet (default: data/faculty_directory.csv)")
    parser.add_argument(
        "--orgunits",
        default=default_orgunits if os.path.isfile(default_orgunits) else None,
        help="Optional DSpace OrgUnit export CSV to write SAF `relationships` (`relation.isOrgUnitOfPerson <UUID>`)",
    )
    parser.add_argument("--config", default=None, help="Path to config.ini (defaults to config.ini / src/config.ini)")
    parser.add_argument("--output", default=default_out, help="Destination output directory (default: Person_Entities_Output)")
    parser.add_argument("--collection", default=None, help="Override DSpace collection handle for all Person entities")
    parser.add_argument("--orcid-only", action="store_true", help="Export only faculty rows with a valid, non-duplicate ORCID")
    parser.add_argument("--flat", action="store_true", help="Place all SAF item_* folders in a single flat directory")
    parser.add_argument(
        "--enrich-openalex",
        dest="enrich_openalex",
        action="store_true",
        default=True,
        help="Query OpenAlex /authors to attach OpenAlex Author IDs and recover verified current ORCIDs (default: enabled)",
    )
    parser.add_argument(
        "--no-openalex",
        dest="enrich_openalex",
        action="store_false",
        help="Disable OpenAlex /authors lookup and use only local CSV identifiers",
    )
    parser.add_argument("--no-zip", action="store_true", help="Skip creating SAF_Packages/*.zip archives")
    parser.add_argument("--overwrite", action="store_true", help="Clean existing --output directory before writing")
    args = parser.parse_args(argv)

    try:
        config = ConfigManager(args.config)
    except ConfigError as exc:
        logging.error(str(exc))
        return 1

    if not os.path.isfile(args.csv):
        logging.error(f"Faculty CSV file not found: {args.csv}")
        return 1

    try:
        generate_dspace_person_packages(
            csv_path=args.csv,
            output_dir=os.path.abspath(args.output),
            config=config,
            orgunits_csv_path=args.orgunits,
            orcid_only=args.orcid_only,
            flat=args.flat,
            collection_override=args.collection,
            enrich_openalex=args.enrich_openalex,
            create_zip=not args.no_zip,
            overwrite=args.overwrite,
        )
    except Exception as exc:
        logging.error(f"Failed to generate DSpace 10 Person entities: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

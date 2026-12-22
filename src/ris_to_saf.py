# SPDX-License-Identifier: AGPL-3.0-only
"""
Convert a FedHarv (or Zotero) citations.ris file into DSpace Simple Archive
Format (SAF) packages using FedHarv's exact metadata mappings.

Usage:
    python src/ris_to_saf.py
    python src/ris_to_saf.py --ris Output-20261119/citations.ris
    python src/ris_to_saf.py --ris path/to/Exported Items.ris --enrich

License: GNU Affero General Public License v3.0 (AGPL-3.0)
Copyright 2026 Pascal V. Calarco <pcalarco@uwindsor.ca>
"""

import argparse
import csv
import glob
import logging
import os
import re
import shutil
import sys
from urllib.parse import unquote

# Allow running directly as `python src/ris_to_saf.py` from any working directory.
_SRC_DIR = os.path.dirname(os.path.abspath(__file__))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from fedharv.api import APIClient
from fedharv.coar_access_rights import resolve_license_uri
from fedharv.config import ConfigError, ConfigManager
from fedharv.export import generate_import_scripts, map_to_dublin_core, write_saf
from fedharv.pdf import detect_department_from_pdf
from fedharv.utils import (
    affiliation_matches_target,
    clean_openalex_author_id,
    clean_orcid,
    deep_get,
    determine_primary_department,
    ensure_list_of_dicts,
    extract_openalex_work_details,
    normalize_doi,
    normalize_license_uri,
    normalize_oa_status,
    parse_numeric_metric,
    reconstruct_openalex_abstract,
    resolve_vor_links,
    sanitize_filename,
)

RIS_TYPE_TO_DOCTYPE = {
    "JOUR": "Article",
    "EJOUR": "Article",
    "MGZN": "Article",
    "NEWS": "Article",
    "CHAP": "Book Chapter",
    "BOOK": "Book",
    "EBOOK": "Book",
    "EDBOOK": "Book",
    "CONF": "Conference Paper",
    "CPAPER": "Conference Paper",
    "DATA": "Dataset",
    "RPRT": "Report",
    "THES": "Thesis",
    "UNPB": "Preprint",
    "COMP": "Software",
}

_RIS_TAG_RE = re.compile(r"^([A-Z0-9]{2})\s{2}-\s?(.*)$")
_DOI_URL_RE = re.compile(r"https?://(?:dx\.)?doi\.org/(10\.\d{4,9}/\S+)", re.IGNORECASE)


def _normalize_ris_date(raw_date):
    """Convert RIS date strings like '2026/01/27' or '2026/01/27/' to 'YYYY-MM-DD'."""
    if not raw_date:
        return None
    parts = [p.strip() for p in str(raw_date).strip().strip("/").split("/") if p.strip()]
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        return f"{int(parts[0]):04d}-{int(parts[1]):02d}"
    if len(parts) >= 3 and all(p.isdigit() for p in parts[:3]):
        return f"{int(parts[0]):04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"
    return "-".join(parts)


def _resolve_contained_path(base_dir, rel_path):
    """Resolve rel_path strictly inside base_dir, blocking absolute paths and '..' traversal."""
    if not base_dir or not rel_path:
        return None
    normalized = rel_path.replace("/", os.sep).replace("\\", os.sep)
    if os.path.isabs(normalized):
        return None

    base_real = os.path.realpath(base_dir)
    candidate_real = os.path.realpath(os.path.join(base_real, normalized))
    try:
        if os.path.commonpath([base_real, candidate_real]) != base_real:
            return None
    except ValueError:
        return None
    return candidate_real


def parse_ris_file(ris_path):
    """Parse a RIS file into a list of raw tag dictionaries, supporting multi-line values."""
    if not ris_path or not os.path.isfile(ris_path):
        raise FileNotFoundError(f"RIS file not found: {ris_path}")

    records = []
    current = {}
    last_tag = None

    with open(ris_path, "r", encoding="utf-8-sig") as f:
        for raw_line in f:
            line = raw_line.rstrip("\r\n")
            match = _RIS_TAG_RE.match(line)
            if match:
                tag, value = match.group(1), match.group(2).strip()
                if tag == "TY":
                    if current:
                        records.append(current)
                    current = {"TY": [value]}
                    last_tag = "TY"
                elif tag == "ER":
                    if current:
                        records.append(current)
                    current = {}
                    last_tag = None
                else:
                    if current or value:
                        current.setdefault(tag, []).append(value)
                        last_tag = tag
            elif last_tag and current and line.strip():
                # Continuation line for multi-line tags (e.g., AB abstracts)
                current[last_tag][-1] = f"{current[last_tag][-1]} {line.strip()}".strip()

    if current:
        records.append(current)

    return records


def ris_record_to_item(record):
    """
    Convert a parsed RIS tag dict into FedHarv's (item, enrich, affiliations, attachments) tuple
    suitable for fedharv.export.map_to_dublin_core().
    """
    def first(*tags):
        for tag in tags:
            vals = record.get(tag)
            if vals:
                for v in vals:
                    if v and v.strip():
                        return v.strip()
        return None

    ty = (first("TY") or "JOUR").upper()
    doctype = RIS_TYPE_TO_DOCTYPE.get(ty, "Article")

    doi = normalize_doi(first("DO"))
    if not doi:
        for ur in record.get("UR") or []:
            m = _DOI_URL_RE.search(ur)
            if m:
                doi = normalize_doi(m.group(1))
                if doi:
                    break

    authors = []
    for tag in ("AU", "A1"):
        for val in record.get(tag) or []:
            if val and val.strip() and val.strip() not in authors:
                authors.append(val.strip())

    sp = first("SP")
    ep = first("EP")
    pages = f"{sp}-{ep}" if (sp and ep) else sp

    date_str = _normalize_ris_date(first("PY", "DA", "Y1"))

    abstract_parts = [v.strip() for tag in ("AB", "N2") for v in (record.get(tag) or []) if v and v.strip()]
    abstract = " ".join(abstract_parts) if abstract_parts else None

    affiliations = [v.strip() for v in (record.get("AD") or []) if v and v.strip()]
    attachments = [unquote(v.strip()) for v in (record.get("L1") or []) if v and v.strip()]

    item = {
        "source": "ris",
        "raw_type": ty,
        "doi": doi,
        "title": first("TI", "T1") or "Untitled",
        "date": date_str,
        "journal": first("JO", "JF", "T2"),
        "publisher": first("PB"),
        "oa_status": None,
        "norm_authors": authors,
        "volume": first("VL"),
        "issue": first("IS"),
        "pages": pages,
        "issn": first("SN"),
        "doctype": doctype,
    }
    enrich = {
        "publisher": item["publisher"],
        "license": None,
        "abstract": abstract,
        "funders": [],
    }
    return item, enrich, affiliations, attachments


def load_harvest_report_index(report_path):
    """Load DOI -> harvested report metadata lookup from a sibling harvest_report_*.csv."""
    if not report_path or not os.path.isfile(report_path):
        return {}
    index = {}
    try:
        with open(report_path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                doi = normalize_doi(row.get("DOI"))
                if doi:
                    raw_topics = (row.get("Leiden_Topics") or "").strip()
                    raw_sdgs = (row.get("UNSDGs") or "").strip()
                    index[doi] = {
                        "dept": (row.get("Dept") or "").strip() or None,
                        "oa_status": (row.get("OA_Status") or "").strip() or None,
                        "doctype": (row.get("Doc_Type") or "").strip() or None,
                        "license_uri": (row.get("License_URI") or "").strip() or None,
                        "vor_url": (row.get("VoR_URL") or "").strip() or None,
                        "cited_by_count": parse_numeric_metric(row.get("Cited_By_Count"), as_int=True),
                        "fwci": parse_numeric_metric(row.get("FWCI"), as_int=False),
                        "leiden_topics": [t.strip() for t in raw_topics.split(";") if t.strip()] if raw_topics else None,
                        "unsdgs": [s.strip() for s in raw_sdgs.split(";") if s.strip()] if raw_sdgs else None,
                    }
    except OSError as exc:
        logging.warning(f"Could not read harvest report '{report_path}': {exc}")
    return index


def _find_sibling_report(ris_dir):
    candidates = sorted(glob.glob(os.path.join(ris_dir, "harvest_report_*.csv")))
    return candidates[-1] if candidates else None


def _select_attachment_pdf(ris_dir, attachments):
    """Return the first safe, existing local PDF referenced by RIS L1 tags."""
    if not attachments:
        return None
    ordered = sorted(attachments, key=lambda p: (0 if p.lower().endswith(".pdf") else 1))
    for rel_path in ordered:
        resolved = _resolve_contained_path(ris_dir, rel_path)
        if resolved is None:
            logging.warning(f"Rejected unsafe RIS L1 path: '{rel_path}'")
            continue
        if os.path.isfile(resolved):
            return resolved
    return None


def _enrich_from_apis(api_client, item, enrich, affiliations, target_affil, sdg_min_score=0.4):
    """Optionally enrich item with OpenAlex, CrossRef & Unpaywall (using FedHarv's disk cache)."""
    doi = item.get("doi")
    if not doi:
        return [], [], affiliations

    oa_work = api_client.fetch_openalex_work(doi) or {}
    cr = api_client.fetch_crossref_data(doi) or {}
    upw = api_client.fetch_unpaywall_data(doi) or {}

    if oa_work:
        item["openalex_raw"] = oa_work
        details = extract_openalex_work_details(oa_work, sdg_min_score=sdg_min_score)
        if details["raw_type"]:
            item["raw_type"] = details["raw_type"]
            item["source"] = "openalex"
        if details["raw_oa_status"] and not item.get("oa_status"):
            item["oa_status"] = normalize_oa_status(details["raw_oa_status"], doi)
        if details["fwci"] is not None:
            item["fwci"] = details["fwci"]
        if details["cited_by_count"] is not None:
            item["cited_by_count"] = details["cited_by_count"]
        if details["leiden_topics"]:
            item["leiden_topics"] = details["leiden_topics"]
        if details["unsdgs"]:
            item["unsdgs"] = details["unsdgs"]
        if not enrich.get("abstract"):
            oa_abs = reconstruct_openalex_abstract(oa_work.get("abstract_inverted_index"))
            if oa_abs:
                enrich["abstract"] = oa_abs

    if cr.get("publisher") and not item.get("publisher"):
        item["publisher"] = cr["publisher"]
    if cr.get("publisher") and not enrich.get("publisher"):
        enrich["publisher"] = cr["publisher"]
    if cr.get("funders"):
        enrich["funders"] = cr["funders"]
    if not enrich.get("abstract") and cr.get("abstract"):
        enrich["abstract"] = cr["abstract"]
    if item.get("cited_by_count") is None and cr.get("cited_by_count") is not None:
        item["cited_by_count"] = cr["cited_by_count"]

    upw_status = upw.get("oa_status")
    if upw_status:
        item["oa_status"] = normalize_oa_status(upw_status, doi)

    vor_info = resolve_vor_links(item, cr_data=cr, upw_data=upw)
    if vor_info["publisher_vor_url"]:
        enrich["vor_url"] = vor_info["publisher_vor_url"]

    lic_candidates = [
        deep_get(upw, ["best_oa_location", "license"]),
        deep_get(oa_work, ["best_oa_location", "license"]),
        deep_get(oa_work, ["best_oa_location", "license_id"]),
        deep_get(oa_work, ["primary_location", "license"]),
        deep_get(oa_work, ["primary_location", "license_id"]),
        cr.get("license"),
    ]
    for cand in lic_candidates:
        if isinstance(cand, str) and cand.strip():
            resolved_lic = resolve_license_uri(cand)
            if resolved_lic:
                enrich["license"] = resolved_lic
                break
            if cand.strip().lower().startswith(("http://", "https://")):
                enrich["license"] = normalize_license_uri(cand.strip())
                break

    merged_affs = list(affiliations)
    if oa_work:
        for ship in ensure_list_of_dicts(oa_work.get("authorships")):
            for inst in ensure_list_of_dicts(ship.get("institutions")):
                disp = inst.get("display_name")
                if disp and disp not in merged_affs:
                    merged_affs.append(disp)
            for raw_aff in (ship.get("raw_affiliation_strings") or []):
                if isinstance(raw_aff, str) and raw_aff.strip() and raw_aff.strip() not in merged_affs:
                    merged_affs.append(raw_aff.strip())
    for aff in cr.get("affiliations") or []:
        if aff and aff not in merged_affs:
            merged_affs.append(aff)

    orcids = []
    openalex_ids = []
    if oa_work:
        for ship in ensure_list_of_dicts(oa_work.get("authorships")):
            inst_names = [i["display_name"] for i in ensure_list_of_dicts(ship.get("institutions")) if i.get("display_name")]
            raw_affs = [s for s in (ship.get("raw_affiliation_strings") or []) if isinstance(s, str)]
            if affiliation_matches_target(inst_names + raw_affs, target_affil):
                clean_oid = clean_orcid(deep_get(ship, ["author", "orcid"]))
                if clean_oid and clean_oid not in orcids:
                    orcids.append(clean_oid)
                clean_oa = clean_openalex_author_id(deep_get(ship, ["author", "id"]))
                if clean_oa and clean_oa not in openalex_ids:
                    openalex_ids.append(clean_oa)

    if cr.get("raw_message"):
        for auth in ensure_list_of_dicts(deep_get(cr, ["raw_message", "author"])):
            aff_names = [a["name"] for a in ensure_list_of_dicts(auth.get("affiliation")) if a.get("name")]
            if affiliation_matches_target(aff_names, target_affil):
                clean_oid = clean_orcid(auth.get("ORCID"))
                if clean_oid and clean_oid not in orcids:
                    orcids.append(clean_oid)

    return orcids, openalex_ids, merged_affs


def build_saf_from_ris(
    ris_path,
    output_dir,
    config,
    report_path=None,
    enrich_via_api=False,
    flat=False,
    overwrite=False,
):
    """Parse citations.ris and write DSpace SAF packages + import_batch.sh."""
    records = parse_ris_file(ris_path)
    ris_dir = os.path.dirname(os.path.abspath(ris_path))

    if report_path is None:
        report_path = _find_sibling_report(ris_dir)
    report_index = load_harvest_report_index(report_path) if report_path else {}
    if report_index:
        logging.info(f"Loaded {len(report_index)} DOI metadata records from {report_path}")

    if overwrite and os.path.isdir(output_dir):
        shutil.rmtree(output_dir)
    os.makedirs(output_dir, exist_ok=True)

    sorted_unit_keys = tuple(sorted(config.UNIT_MAP.keys(), key=len, reverse=True))
    default_dept = sanitize_filename(config.TARGET_AFFIL)

    api_client = APIClient(config) if enrich_via_api else None
    stats = {"total": len(records), "written": 0, "with_pdf": 0, "link_only": 0, "dept_from_pdf": 0}

    try:
        for idx, record in enumerate(records):
            item, enrich, ris_affs, attachments = ris_record_to_item(record)
            doi = item.get("doi")

            # Merge sibling harvest_report_*.csv metadata when available.
            report_meta = report_index.get(doi) if doi else None
            if report_meta:
                if report_meta.get("oa_status"):
                    item["oa_status"] = report_meta["oa_status"]
                if report_meta.get("doctype") and not record.get("TY"):
                    item["doctype"] = report_meta["doctype"]
                if report_meta.get("license_uri") and not enrich.get("license"):
                    enrich["license"] = report_meta["license_uri"]
                if report_meta.get("vor_url") and not enrich.get("vor_url"):
                    enrich["vor_url"] = report_meta["vor_url"]
                if report_meta.get("cited_by_count") is not None:
                    item["cited_by_count"] = report_meta["cited_by_count"]
                if report_meta.get("fwci") is not None:
                    item["fwci"] = report_meta["fwci"]
                if report_meta.get("leiden_topics"):
                    item["leiden_topics"] = report_meta["leiden_topics"]
                if report_meta.get("unsdgs"):
                    item["unsdgs"] = report_meta["unsdgs"]

            paper_orcids = []
            paper_openalex_ids = []
            all_affs = list(ris_affs)
            if api_client is not None:
                paper_orcids, paper_openalex_ids, all_affs = _enrich_from_apis(
                    api_client,
                    item,
                    enrich,
                    all_affs,
                    config.TARGET_AFFIL,
                    sdg_min_score=getattr(config, "SDG_MIN_SCORE", 0.4),
                )

            # Resolve department from target-institution affiliations, sibling report, or attached PDF.
            target_affs = [a for a in all_affs if affiliation_matches_target([a], config.TARGET_AFFIL)]
            dept = determine_primary_department(
                target_affs, config.UNIT_MAP, config.TARGET_AFFIL, sorted_keys=sorted_unit_keys
            )
            if dept == default_dept and report_meta and report_meta.get("dept"):
                dept = sanitize_filename(report_meta["dept"])

            pdf_source = _select_attachment_pdf(ris_dir, attachments)
            if not pdf_source and item.get("oa_status") in ("Closed", "Bronze", "Unknown"):
                item["is_metadata_only"] = True
            if pdf_source and dept == default_dept:
                pdf_dept, pdf_affs = detect_department_from_pdf(
                    pdf_source, config.UNIT_MAP, config.TARGET_AFFIL, sorted_keys=sorted_unit_keys
                )
                if pdf_dept:
                    dept = pdf_dept
                    stats["dept_from_pdf"] += 1
                    for a in pdf_affs:
                        if a not in all_affs:
                            all_affs.append(a)

            if flat:
                item_dir = os.path.join(output_dir, f"item_{str(idx).zfill(3)}")
            else:
                item_dir = os.path.join(output_dir, dept, f"item_{str(idx).zfill(3)}")
            os.makedirs(item_dir, exist_ok=True)

            md = map_to_dublin_core(
                item,
                enrich,
                all_affs,
                paper_orcids,
                paper_openalex_ids=paper_openalex_ids,
                metadata_fields=getattr(config, "METADATA_FIELDS", None),
                sdg_articles_only=getattr(config, "SDG_ARTICLES_ONLY", False),
            )

            if pdf_source:
                shutil.copy2(pdf_source, os.path.join(item_dir, "article.pdf"))
                write_saf(md, item_dir, "article.pdf")
                stats["with_pdf"] += 1
            else:
                write_saf(md, item_dir, None)
                link_text = f"DOI: https://doi.org/{doi}\n" if doi else f"Title: {item.get('title') or 'Untitled'}\n"
                with open(os.path.join(item_dir, "link.txt"), "w", encoding="utf-8") as lf:
                    lf.write(link_text)
                stats["link_only"] += 1

            stats["written"] += 1
    finally:
        if api_client is not None:
            api_client.close()

    generate_import_scripts(
        output_dir,
        config.DSPACE_BIN,
        config.DSPACE_EMAIL,
        collection_map=config.COLLECTION_MAP,
        default_collection_handle=config.DEFAULT_COLLECTION_HANDLE,
    )
    logging.info(
        f"RIS -> SAF complete: {stats['written']}/{stats['total']} items written "
        f"({stats['with_pdf']} with PDF, {stats['link_only']} link-only) -> {output_dir}"
    )
    return stats


def main(argv=None):
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

    parser = argparse.ArgumentParser(
        description="Build DSpace SAF packages from a FedHarv citations.ris file using FedHarv metadata mappings."
    )
    parser.add_argument("--config", default=None, help="Path to config.ini (defaults to config.ini / src/config.ini)")
    parser.add_argument("--ris", default=None, help="Path to citations.ris (defaults to <OutputDir>/citations.ris)")
    parser.add_argument(
        "--output",
        default=None,
        help="Destination directory for generated SAF packages (defaults to <ris_dir>/RIS_SAF_Packages)",
    )
    parser.add_argument(
        "--report",
        default=None,
        help="Optional harvest_report_*.csv for OA_Status/Dept lookup (auto-detected alongside citations.ris)",
    )
    parser.add_argument(
        "--enrich",
        action="store_true",
        help="Enrich DOIs via FedHarv cache / CrossRef & Unpaywall APIs (licenses, funders, affiliations, ORCIDs)",
    )
    parser.add_argument("--flat", action="store_true", help="Write item_* folders directly under --output without department subfolders")
    parser.add_argument("--overwrite", action="store_true", help="Delete existing --output directory before writing")
    args = parser.parse_args(argv)

    try:
        config = ConfigManager(args.config)
    except ConfigError as exc:
        logging.error(str(exc))
        return 1

    ris_path = args.ris or os.path.join(config.OUTPUT_DIR, "citations.ris")
    if not os.path.isfile(ris_path):
        logging.error(f"RIS file not found: {ris_path}")
        return 1

    output_dir = args.output or os.path.join(os.path.dirname(os.path.abspath(ris_path)), "RIS_SAF_Packages")

    try:
        build_saf_from_ris(
            ris_path=ris_path,
            output_dir=output_dir,
            config=config,
            report_path=args.report,
            enrich_via_api=args.enrich,
            flat=args.flat,
            overwrite=args.overwrite,
        )
    except Exception as exc:
        logging.error(f"Failed to build SAF packages from RIS: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

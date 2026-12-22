# SPDX-License-Identifier: AGPL-3.0-only
import functools
import hashlib
import html
import json
import logging
import os
import re
import tempfile
import threading
from collections import OrderedDict
from urllib.parse import quote, urlparse

from .coar_access_rights import resolve_license_uri
from .config import DOCTYPE_MAPPINGS, LICENSE_URI_MAPPINGS, OA_STATUS_MAPPINGS, UN_SDG_TITLES

cache_lock = threading.Lock()
MEMORY_CACHE_MAX_SIZE = 10000
MEMORY_CACHE = OrderedDict()

_SORTED_DOCTYPE_KEYS = tuple(sorted(DOCTYPE_MAPPINGS.keys(), key=len, reverse=True))
_SORTED_OA_STATUS_KEYS = tuple(sorted(OA_STATUS_MAPPINGS.keys(), key=len, reverse=True))
_SORTED_LICENSE_KEYS = tuple(sorted(LICENSE_URI_MAPPINGS.keys(), key=len, reverse=True))


def safe_call(default=None, log_errors=True, log_level=logging.WARNING):
    """Decorator for safe function calls with consistent error handling."""
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            try:
                return func(*args, **kwargs)
            except Exception as e:
                if log_errors:
                    logging.log(log_level, f"Error in {func.__name__}: {e}")
                return default() if callable(default) else (
                    default.copy() if isinstance(default, (dict, list, set)) else default
                )
        return wrapper
    return decorator


def cached_api_call(cache_prefix, cache_dir_attr="cache_dir"):
    """
    Decorator for API functions that automatically handles memory + disk caching.
    Place inside @safe_call so transient exceptions are never cached, while clean
    API responses (including empty 404 dicts) are cached.
    """
    def decorator(func):
        @functools.wraps(func)
        def wrapper(self, identifier, *args, **kwargs):
            if not identifier:
                return func(self, identifier, *args, **kwargs)

            cache_dir = getattr(self, cache_dir_attr, None)
            if not cache_dir:
                return func(self, identifier, *args, **kwargs)

            cached = load_from_cache(cache_prefix, identifier, cache_dir)
            if cached is not None:
                return cached

            result = func(self, identifier, *args, **kwargs)
            if result is not None:
                save_to_cache(cache_prefix, identifier, result, cache_dir)
            return result
        return wrapper
    return decorator


def normalize_value(raw_value, mappings, default=None, preprocess_func=None, sorted_keys=None):
    """Generic normalization function that maps raw values to standardized values."""
    if not raw_value:
        return default

    processed = preprocess_func(raw_value) if preprocess_func else raw_value

    if processed in mappings:
        return mappings[processed]

    keys = sorted_keys if sorted_keys is not None else sorted(mappings.keys(), key=len, reverse=True)
    for pattern in keys:
        if pattern in processed:
            return mappings[pattern]

    return default


def get_cache_path(prefix, identifier, cache_dir):
    safe_id = hashlib.md5(str(identifier).encode("utf-8"), usedforsecurity=False).hexdigest()
    return os.path.join(cache_dir, f"{prefix}_{safe_id}.json")


def _memory_cache_key(prefix, identifier, cache_dir):
    return (os.path.abspath(str(cache_dir)), prefix, str(identifier))


def _memory_cache_put(key, value):
    with cache_lock:
        MEMORY_CACHE[key] = value
        MEMORY_CACHE.move_to_end(key)
        while len(MEMORY_CACHE) > MEMORY_CACHE_MAX_SIZE:
            MEMORY_CACHE.popitem(last=False)


def load_from_cache(prefix, identifier, cache_dir):
    cache_key = _memory_cache_key(prefix, identifier, cache_dir)
    with cache_lock:
        if cache_key in MEMORY_CACHE:
            MEMORY_CACHE.move_to_end(cache_key)
            return MEMORY_CACHE[cache_key]

    path = get_cache_path(prefix, identifier, cache_dir)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        _memory_cache_put(cache_key, data)
        return data
    except (OSError, json.JSONDecodeError) as exc:
        logging.debug(f"Cache read failed for {path}: {exc}")
        return None


def save_to_cache(prefix, identifier, data, cache_dir):
    if data is None:
        return
    cache_key = _memory_cache_key(prefix, identifier, cache_dir)
    _memory_cache_put(cache_key, data)

    path = get_cache_path(prefix, identifier, cache_dir)
    tmp_path = None
    try:
        os.makedirs(cache_dir, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=cache_dir, prefix=f".{prefix}_", suffix=".tmp", delete=False
        ) as tmp_file:
            tmp_path = tmp_file.name
            json.dump(data, tmp_file)
        os.replace(tmp_path, path)
    except OSError as exc:
        logging.debug(f"Cache write failed for {path}: {exc}")
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def is_safe_http_url(url):
    """Return True if url is a valid http(s) URL with a non-empty network location."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def is_doi_resolver_url(url):
    """Return True when url points to a doi.org / dx.doi.org handle resolver."""
    if not is_safe_http_url(url):
        return False
    host = (urlparse(url.strip()).netloc or "").lower().split(":", 1)[0]
    return host == "doi.org" or host.endswith(".doi.org")


def resolve_vor_links(item, cr_data=None, upw_data=None):
    """
    Resolve Version of Record (VoR) links across OpenAlex, CrossRef, and Unpaywall.

    Returns a dict with:
      - has_vor: True when the work represents a published Version of Record with a
        resolvable DOI URI or publisher landing-page URL (rejecting unpublished
        preprints / submitted manuscripts that lack any published location).
      - doi_uri: Canonical 'https://doi.org/<doi>' URL if a DOI exists, else None.
      - publisher_vor_url: Direct non-doi.org publisher landing-page URL when available,
        else None.
      - best_vor_url: publisher_vor_url or doi_uri when has_vor is True, else None.
    """
    item = item or {}
    cr_data = cr_data or {}
    upw_data = upw_data or {}

    raw_oa = (
        item.get("raw")
        if item.get("source") == "openalex" and isinstance(item.get("raw"), dict)
        else (item.get("openalex_raw") if isinstance(item.get("openalex_raw"), dict) else {})
    ) or {}

    doi_value = item.get("doi")
    if not doi_value:
        if item.get("source") == "openalex":
            doi_value = raw_oa.get("doi")
        elif item.get("source") == "crossref" and isinstance(item.get("raw"), dict):
            doi_value = item["raw"].get("DOI")
    doi_value = normalize_doi(doi_value)
    doi_uri = f"https://doi.org/{doi_value}" if doi_value else None

    candidates = []
    has_published_location = False

    def _add_candidate(url):
        if isinstance(url, str):
            cleaned = url.strip()
            if is_safe_http_url(cleaned) and cleaned not in candidates:
                candidates.append(cleaned)

    # 1. OpenAlex primary_location and locations[]
    primary_loc = raw_oa.get("primary_location") if isinstance(raw_oa.get("primary_location"), dict) else {}
    primary_ver = (primary_loc.get("version") or "").strip()
    primary_source_type = (deep_get(primary_loc, ["source", "type"]) or "").strip().lower()
    if primary_ver == "publishedVersion":
        has_published_location = True
        _add_candidate(primary_loc.get("landing_page_url"))

    for loc in ensure_list_of_dicts(raw_oa.get("locations")):
        if (loc.get("version") or "").strip() == "publishedVersion":
            has_published_location = True
            _add_candidate(loc.get("landing_page_url"))

    if primary_ver not in ("submittedVersion", "acceptedVersion") and primary_source_type != "repository":
        _add_candidate(primary_loc.get("landing_page_url"))

    # 2. Explicit item landing_page_url / vor_url (when not an unpublished preprint)
    raw_type = (item.get("raw_type") or raw_oa.get("type") or "").strip().lower()
    cr_type = (cr_data.get("raw_type") or "").strip().lower()
    if raw_type not in ("preprint", "posted-content"):
        _add_candidate(item.get("vor_url"))
        if primary_ver not in ("submittedVersion", "acceptedVersion") and primary_source_type != "repository":
            _add_candidate(item.get("landing_page_url"))

    # 3. CrossRef primary resource resolution URL
    if cr_type != "posted-content":
        cr_vor = cr_data.get("vor_url") or deep_get(cr_data, ["raw_message", "resource", "primary", "URL"])
        if cr_vor:
            if cr_type:
                has_published_location = True
            _add_candidate(cr_vor)

    # 4. Unpaywall publisher-hosted locations
    best_upw = upw_data.get("best_oa_location") if isinstance(upw_data.get("best_oa_location"), dict) else {}
    for upw_loc in [best_upw] + ensure_list_of_dicts(upw_data.get("oa_locations")):
        if not upw_loc:
            continue
        if upw_loc.get("host_type") == "publisher" or upw_loc.get("version") == "publishedVersion":
            has_published_location = True
            _add_candidate(upw_loc.get("url_for_landing_page"))

    is_unpublished_only = (
        not has_published_location
        and (
            raw_type in ("preprint", "posted-content")
            or primary_ver in ("submittedVersion", "acceptedVersion")
        )
    )

    direct_publisher_urls = [u for u in candidates if not is_doi_resolver_url(u)]
    publisher_vor_url = direct_publisher_urls[0] if (direct_publisher_urls and not is_unpublished_only) else None

    if not doi_uri and not publisher_vor_url and not is_unpublished_only:
        # Fallback if a DOI resolver URL was present in landing_page_url even though item['doi'] was empty
        resolver_urls = [u for u in candidates if is_doi_resolver_url(u)]
        if resolver_urls:
            extracted_doi = normalize_doi(resolver_urls[0])
            if extracted_doi:
                doi_uri = f"https://doi.org/{extracted_doi}"

    has_vor = (not is_unpublished_only) and bool(doi_uri or publisher_vor_url)
    best_vor_url = (publisher_vor_url or doi_uri) if has_vor else None
    return {
        "has_vor": has_vor,
        "doi_uri": doi_uri,
        "publisher_vor_url": publisher_vor_url,
        "best_vor_url": best_vor_url,
    }


def normalize_doi(doi):
    """Normalize a DOI string to lowercase canonical form without URL resolver prefixes."""
    if not doi:
        return None
    cleaned = str(doi).strip()
    cleaned = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^doi:\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.strip().lower()
    return cleaned or None


def encode_doi_for_url(doi):
    """Percent-encode special URL characters in a DOI while keeping '/' path separators."""
    return quote(str(doi), safe="/")


_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")


def clean_text(text):
    if text:
        cleaned = _HTML_TAG_RE.sub("", str(text))
        cleaned = html.unescape(cleaned)
        cleaned = _HTML_TAG_RE.sub("", cleaned)
        return cleaned.encode("utf-8", "ignore").decode("utf-8").strip()
    return None


def normalize_string(text):
    if not text:
        return ""
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def sanitize_filename(name):
    if not name:
        return "General_Output"
    name = " ".join(str(name).split())
    clean = re.sub(r"[^\w\s-]", "", name)
    clean = clean.strip().replace(" ", "_")
    return clean[:64] or "General_Output"


def clean_abstract(text):
    if not text:
        return None
    text = clean_text(text)
    if not text:
        return None
    text = re.sub(r"^Copyright © \d{4}.*?\. ", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^© \d{4}.*?\. ", "", text, flags=re.IGNORECASE)
    text = re.sub(r"All rights reserved\.$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^Abstract\s*", "", text, flags=re.IGNORECASE)
    return text.strip()


@safe_call(default=None, log_errors=False)
def reconstruct_openalex_abstract(inverted_index):
    if not inverted_index or not isinstance(inverted_index, dict):
        return None
    word_list = []
    for word, positions in inverted_index.items():
        for pos in positions:
            word_list.append((pos, word))
    word_list.sort()
    return " ".join(w[1] for w in word_list)


def deep_get(d, keys, default=None):
    current = d
    for key in keys:
        if isinstance(current, list) and len(current) > 0:
            if isinstance(current[0], dict):
                current = current[0]
            else:
                return default
        if isinstance(current, dict):
            current = current.get(key)
        else:
            return default
        if current is None:
            return default
    return current


def safe_json_dict(data):
    if isinstance(data, dict):
        return data
    if isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict):
        return data[0]
    return {}


def ensure_list_of_dicts(data):
    if data is None:
        return []
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    return []


def normalize_doctype(raw_type):
    return normalize_value(
        raw_type,
        DOCTYPE_MAPPINGS,
        default="Article",
        preprocess_func=str.lower,
        sorted_keys=_SORTED_DOCTYPE_KEYS,
    )


def normalize_oa_status(raw_status, doi=None):
    if doi and "10.1590/" in doi:
        return "Diamond"
    return normalize_value(
        raw_status,
        OA_STATUS_MAPPINGS,
        default="Open Access",
        preprocess_func=str.lower,
        sorted_keys=_SORTED_OA_STATUS_KEYS,
    )


def normalize_license_uri(license_raw):
    if not license_raw:
        return None
    resolved = resolve_license_uri(license_raw)
    if resolved:
        return resolved
    if "creativecommons.org" in str(license_raw):
        return str(license_raw).strip()
    return normalize_value(
        license_raw,
        LICENSE_URI_MAPPINGS,
        default=license_raw,
        preprocess_func=lambda x: x.lower().strip(),
        sorted_keys=_SORTED_LICENSE_KEYS,
    )


_OPENALEX_AUTHOR_ID_RE = re.compile(
    r"^(?:https?://(?:www\.)?openalex\.org/(?:authors/)?)?(A\d+)/?$",
    re.IGNORECASE,
)
_OPENALEX_WORK_ID_RE = re.compile(
    r"^(?:https?://(?:www\.)?openalex\.org/(?:works/)?)?(W\d+)/?$",
    re.IGNORECASE,
)
_SDG_ID_NUM_RE = re.compile(r"/(?:sdgs?)/(\d{1,2})/?$", re.IGNORECASE)
_SDG_LABEL_NUM_RE = re.compile(r"^(?:UN\s*)?SDG\s*(\d{1,2})\b", re.IGNORECASE)


def clean_orcid(raw_orcid):
    """Strip http(s)://orcid.org/ prefix and return bare ORCID identifier, or None."""
    if not raw_orcid:
        return None
    cleaned = re.sub(r"^https?://(?:www\.)?orcid\.org/", "", str(raw_orcid).strip(), flags=re.IGNORECASE).strip("/")
    return cleaned or None


def clean_openalex_author_id(raw_id):
    """Normalize an OpenAlex Author URI or ID ('https://openalex.org/A5023888391') to 'A5023888391'."""
    if not raw_id:
        return None
    match = _OPENALEX_AUTHOR_ID_RE.match(str(raw_id).strip())
    return match.group(1).upper() if match else None


def clean_openalex_work_id(raw_id):
    """Normalize an OpenAlex Work URI or ID ('https://openalex.org/W2741809807') to 'W2741809807'."""
    if not raw_id:
        return None
    match = _OPENALEX_WORK_ID_RE.match(str(raw_id).strip())
    return match.group(1).upper() if match else None


def parse_numeric_metric(value, as_int=False):
    """Safely parse an int or rounded float metric value, preserving 0 / 0.0 and rejecting bools/NaNs."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num or num in (float("inf"), float("-inf")):  # Reject NaN / Inf
        return None
    if as_int:
        int_val = int(round(num))
        return int_val if int_val >= 0 else None
    return round(num, 4)


def extract_leiden_topics(raw_work):
    """
    Extract the most granular CWTS Leiden / OpenAlex subject categories ('topics[].display_name')
    ordered by descending classifier score, falling back to 'primary_topic' if 'topics' is absent.
    """
    if not isinstance(raw_work, dict):
        return []

    raw_topics = ensure_list_of_dicts(raw_work.get("topics"))
    if not raw_topics and isinstance(raw_work.get("primary_topic"), dict):
        raw_topics = [raw_work["primary_topic"]]

    scored = []
    for idx, topic in enumerate(raw_topics):
        name = (topic.get("display_name") or "").strip()
        if not name:
            continue
        score = parse_numeric_metric(topic.get("score"))
        scored.append((score if score is not None else -1.0, idx, name))

    scored.sort(key=lambda entry: (-entry[0], entry[1]))
    seen = set()
    topics = []
    for _score, _idx, name in scored:
        key = name.lower()
        if key not in seen:
            seen.add(key)
            topics.append(name)
    return topics


def extract_unsdg_badges(raw_work, min_score=0.4):
    """
    Extract UN Sustainable Development Goal badges from OpenAlex 'sustainable_development_goals',
    filtering by min_score and formatting consistently as 'SDG <N>: <Canonical Goal Title>'.
    """
    if not isinstance(raw_work, dict):
        return []

    raw_sdgs = ensure_list_of_dicts(raw_work.get("sustainable_development_goals"))
    scored = []
    for idx, sdg in enumerate(raw_sdgs):
        score = parse_numeric_metric(sdg.get("score"))
        if score is not None and score < min_score:
            continue

        goal_num = None
        sdg_id = str(sdg.get("id") or "").strip()
        id_match = _SDG_ID_NUM_RE.search(sdg_id)
        if id_match:
            goal_num = int(id_match.group(1))

        display_name = (sdg.get("display_name") or "").strip()
        if goal_num is None and display_name:
            lbl_match = _SDG_LABEL_NUM_RE.match(display_name)
            if lbl_match:
                goal_num = int(lbl_match.group(1))

        if goal_num in UN_SDG_TITLES:
            badge = f"SDG {goal_num}: {UN_SDG_TITLES[goal_num]}"
        elif goal_num is not None and display_name:
            badge = f"SDG {goal_num}: {display_name}"
        elif display_name:
            badge = display_name
        else:
            continue

        scored.append((score if score is not None else 1.0, idx, badge))

    scored.sort(key=lambda entry: (-entry[0], entry[1]))
    seen = set()
    badges = []
    for _score, _idx, badge in scored:
        key = badge.lower()
        if key not in seen:
            seen.add(key)
            badges.append(badge)
    return badges


def extract_openalex_work_details(raw_work, sdg_min_score=0.4):
    """Extract OpenAlex work PID, raw type/OA status, FWCI, citation count, Leiden topics, and UNSDGs."""
    if not isinstance(raw_work, dict) or not raw_work:
        return {
            "openalex_id": None,
            "raw_type": None,
            "raw_oa_status": None,
            "fwci": None,
            "cited_by_count": None,
            "leiden_topics": [],
            "unsdgs": [],
        }

    return {
        "openalex_id": clean_openalex_work_id(raw_work.get("id")),
        "raw_type": raw_work.get("type"),
        "raw_oa_status": deep_get(raw_work, ["open_access", "oa_status"]),
        "fwci": parse_numeric_metric(raw_work.get("fwci"), as_int=False),
        "cited_by_count": parse_numeric_metric(raw_work.get("cited_by_count"), as_int=True),
        "leiden_topics": extract_leiden_topics(raw_work),
        "unsdgs": extract_unsdg_badges(raw_work, min_score=sdg_min_score),
    }


def affiliation_matches_target(all_affiliations, target_affil):
    """Return True when any affiliation contains the configured target institution name."""
    target_clean = normalize_string(target_affil)
    if not target_clean:
        return False

    for aff in all_affiliations:
        aff_clean = normalize_string(aff)
        if aff_clean and target_clean in aff_clean:
            return True
    return False


@functools.lru_cache(maxsize=512)
def _compile_unit_key_regex(key):
    """Compile a word-boundary matcher for a [Mappings] key (avoiding e.g. 'law' in 'Lawrence')."""
    if key == "math":
        return re.compile(r"(?<!\w)math(?:ematics|ematical)?(?!\w)", re.IGNORECASE)
    escaped = re.escape(key)
    if key.endswith("s"):
        return re.compile(rf"(?<!\w){escaped}(?!\w)", re.IGNORECASE)
    return re.compile(rf"(?<!\w){escaped}s?(?!\w)", re.IGNORECASE)


def determine_primary_department(all_affiliations, unit_map, target_affil, sorted_keys=None):
    target_clean = normalize_string(target_affil)
    found_folders = set()
    keys = sorted_keys if sorted_keys is not None else sorted(unit_map.keys(), key=len, reverse=True)
    for aff in all_affiliations:
        if not aff or normalize_string(aff) == target_clean:
            continue
        aff_clean = aff.lower()
        for key in keys:
            if _compile_unit_key_regex(key).search(aff_clean):
                found_folders.add(sanitize_filename(unit_map[key]))
                break
    if len(found_folders) > 1:
        return "Multiple"
    if len(found_folders) == 1:
        return next(iter(found_folders))
    return sanitize_filename(target_affil)


def extract_target_affiliations(item, crossref_data, target_affil):
    """Extract only affiliation strings belonging to authors at target_affil."""
    target_affs = []
    seen = set()

    def _add(text):
        cleaned = text.strip() if isinstance(text, str) else ""
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            target_affs.append(cleaned)

    if item.get("source") == "openalex":
        for ship in ensure_list_of_dicts(deep_get(item, ["raw", "authorships"])):
            insts = ensure_list_of_dicts(ship.get("institutions"))
            inst_names = [inst["display_name"] for inst in insts if inst.get("display_name")]
            raw_affs = [s.strip() for s in (ship.get("raw_affiliation_strings") or []) if isinstance(s, str) and s.strip()]
            raw_single = ship.get("raw_affiliation_string")
            if isinstance(raw_single, str) and raw_single.strip() and raw_single.strip() not in raw_affs:
                raw_affs.append(raw_single.strip())

            matched_raw = [r for r in raw_affs if affiliation_matches_target([r], target_affil)]
            if matched_raw:
                for r in matched_raw:
                    _add(r)
            elif len(inst_names) == 1 and affiliation_matches_target(inst_names, target_affil):
                # Sole institution is the target; keep raw strings even if they omitted the university name.
                for r in raw_affs:
                    _add(r)

    if crossref_data:
        for aff in (crossref_data.get("affiliations") or []):
            if affiliation_matches_target([aff], target_affil):
                _add(aff)

    return target_affs


def extract_all_affiliations(item, crossref_data):
    affils = set()
    if item.get("source") == "openalex":
        for ship in ensure_list_of_dicts(deep_get(item, ["raw", "authorships"])):
            for inst in ensure_list_of_dicts(ship.get("institutions")):
                if inst.get("display_name"):
                    affils.add(inst["display_name"])
            for raw_aff in (ship.get("raw_affiliation_strings") or []):
                if isinstance(raw_aff, str) and raw_aff.strip():
                    affils.add(raw_aff.strip())
            raw_single = ship.get("raw_affiliation_string")
            if isinstance(raw_single, str) and raw_single.strip():
                affils.add(raw_single.strip())
    for a in (crossref_data.get("affiliations") or []):
        if a:
            affils.add(a)
    return list(affils)

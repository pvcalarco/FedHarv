# FedHarv: Federated Open Access Harvester

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](https://www.gnu.org/licenses/agpl-3.0)
[![Python 3.9+](https://img.shields.io/badge/python-3.9+-blue.svg)](https://www.python.org/downloads/)

FedHarv is a modular harvester for open access scholarly content. It discovers, enriches, and packages records (with PDFs when available) for DSpace workflows.

## Table of Contents

- [Overview](#overview)
- [Key Features](#key-features)
- [Architecture & Modularization](#architecture--modularization)
- [Installation](#installation)
- [Configuration](#configuration)
- [Usage](#usage)
- [PDF Discovery Pipeline](#pdf-discovery-pipeline)
- [Output Structure](#output-structure)
- [Technical Specifications](#technical-specifications)
- [Troubleshooting](#troubleshooting)
- [Contributing](#contributing)
- [License](#license)

## Overview

FedHarv is designed for institutional repositories and digital libraries that need repeatable OA harvesting. Its pipeline:

1. **Discovers** open access content using federated search across APIs (OpenAlex and CrossRef).
2. **Enriches** metadata through cross-referencing multiple data sources.
3. **Validates** open access status and licensing information.
4. **Locates** PDF files through a multi-tier waterfall approach.
5. **Generates** DSpace-compatible SAF (Simple Archive Format) packages.

The result is a DSpace-ready output bundle with consistent metadata and import helpers.

## Key Features

### 🔍 **Federated Discovery**

- **OpenAlex API**: Primary discovery source with comprehensive metadata.
- **Date Range Queries**: Precise temporal filtering using `YYYY-MM-DD` ranges.
- **Institutional Affiliation**: Target-specific institution content harvesting.
- **Duplicate Prevention**: Built-in deduplication across sources.

### 📊 **Metadata Enrichment**

- **OpenAlex Bibliometrics & Classification**: Harvests OpenAlex Author IDs (`person.identifier.openalex` alongside ORCID), Field-Weighted Citation Impact (`FWCI`), citation counts, most-granular CWTS Leiden subject categories (`topics`), and UN Sustainable Development Goal (`UNSDG`) badges.
- **COAR & OpenAIRE v4 Compliance**: Maps work genres to the COAR Resource Type Vocabulary (`dc.type` + `oaire.resourceType`) and OA/license states to the COAR Access Rights Vocabulary (`dc.rights`) and OpenAIRE v4 `oaire.licenseCondition` / `dc.rights.uri`.
- **CrossRef**: Author affiliations, funding information, and publisher data.
- **DataCite**: Abstracts, datasets, and extended metadata.
- **DOAJ**: Journal classification and APC information.
- **Unpaywall**: Comprehensive OA status and licensing data.

### 📄 **PDF Discovery Pipeline**

- **Multi-tier Waterfall**: OpenAlex → Unpaywall → CrossRef TDM → Scopus API (Elsevier) → Heuristics → HTML Meta-Scraper → DOI Heuristics.
- **Publisher-Specific Rules**: 25+ publisher-specific URL transformation patterns.
- **DOI-Based Heuristics**: Automatic PDF URL generation from DOI prefixes.
- **Browser Automation Fallback**: Playwright browser automation to scrape dynamic landing pages and handle complex JavaScript PDF downloads.
- **Pattern Support & Learning**: Load publisher patterns from `learned_patterns.json` at startup, and dynamically append newly learned templates during successful metadata scans.

### 🏗️ **Output Management**

- **Split Output Strategy**:
  - `Items_With_PDF/`: Complete SAF packages with open-access PDF files.
  - `Green/`: Green OA SAF packages (with PDFs when a direct repository PDF URL is available).
  - `Items_Only_Link/`: Open-access SAF packages where automated PDF download failed (written to `citations.ris` for Zotero full-text recovery).
  - `Metadata_Only/`: Metadata-only SAF packages (COAR `metadata only access`, no bitstream, excluded from `citations.ris`) for Closed and Bronze publications that have a Version of Record link (`dc.identifier.uri` / `dc.relation.uri`).
  - `citations.ris`: RIS format citations for OA link-only items.
- **DSpace Compatibility**: Full SAF (Simple Archive Format) support.
- **Batch Import Scripts**: Automated DSpace import script generation.

### 🔒 **Quality Assurance**
- **OA & Closed VoR Routing**: Routes Gold, Hybrid, Diamond, and Green OA bitstreams while packaging Closed/Bronze works with verified Version of Record links into `Metadata_Only/` (excluded from `citations.ris` to avoid subscription PDF harvesting; configurable via `[Search] IncludeClosedAccess`).
- **License Validation**: Creative Commons and publisher license verification.
- **Metadata Completeness**: Guaranteed minimum metadata requirements.
- **DSpace Duplicate Visibility**: Logs each DOI duplicate hit during processing when DSpace duplicate checking is enabled.
- **Error Resilience**: Comprehensive error handling and recovery.

---

## Architecture & Modularization

FedHarv is structured as a modular Python package divided into separate layers of concern:

```
FedHarv/
├── docs/
│   └── README.Zotero_Processor.md
├── src/
│   ├── run_harvester.py              # Entrypoint script
│   ├── config.example.FedHarv.ini    # Config template
│   ├── faculty_to_dspace_persons.py  # DSpace 10 Person entity SAF & Batch CSV builder
│   ├── process_zotero_pdfs.py        # Zotero RIS PDF merger
│   ├── process_zotero_rdf_to_folders.py # Zotero RDF PDF mover
│   ├── ris_to_saf.py                 # RIS-to-DSpace SAF converter
│   ├── zip_saf_packages.py           # DSpace SAF ZIP packager
│   └── fedharv/                      # Package directory
│       ├── __init__.py
│       ├── cli.py
│       ├── coar_access_rights.py
│       ├── coar_resource_types.py
│       ├── config.py
│       ├── utils.py
│       ├── api.py
│       ├── pdf.py
│       ├── export.py
│       └── core.py
```

### Module Responsibilities

1. **`config.py` (`ConfigManager`)**
   - Loads `.env` fallbacks and parses `config.ini` (raising `ConfigError` on invalid configuration).
   - Contains global normalization maps (`DOCTYPE_MAPPINGS`, `OA_STATUS_MAPPINGS`, `LICENSE_URI_MAPPINGS`, `CC_LICENSE_NAMES`).
   - Defines domain URL transformers (`DOMAIN_URL_TRANSFORMS`) and prefix heuristics (`DOI_PDF_PATTERNS`).

2. **`utils.py`**
   - Implements text cleaning, DOI normalization, and OpenAlex abstract reconstruction (`clean_text`, `normalize_doi`, `reconstruct_openalex_abstract`).
   - Implements thread-safe bounded LRU + atomic disk caching (`cached_api_call`, `load_from_cache`, `save_to_cache`).
   - Implements primary department and affiliation matching (`determine_primary_department`, `affiliation_matches_target`).

3. **`api.py` (`APIClient`)**
   - Sets up a pooled `requests.Session` with retry policies and per-host sliding-window rate limiting with `Retry-After` handling (`rate_limited_get`).
   - Queries OpenAlex, CrossRef, Unpaywall, DataCite, DOAJ, and DSpace duplicate checks (`check_dspace_duplicate`).

4. **`pdf.py` (`PDFDownloader`)**
   - Implements the waterfall download workflow with URL scheme validation and download size caps.
   - Runs publisher URL transformations and HTML meta-tag scrapers.
   - Runs sequential Playwright Chromium fallback (`process_playwright_queue`) for dynamic landing pages.

5. **`export.py` (`MetadataExporter`) & COAR Modules (`coar_access_rights.py`, `coar_resource_types.py`)**
   - Implements DSpace 10 / OpenAIRE v4 SAF mapper (`map_to_dublin_core`) backed by COAR Controlled Vocabularies for Resource Types and Access Rights.
   - Generates SAF XML packages (`dublin_core.xml`, `metadata_oaire.xml`, `metadata_person.xml`, `metadata_organization.xml`, `metadata_local.xml`, `contents`).
   - Outputs reports: CSV log files (with COAR types/rights, FWCI, citation counts, Leiden topics, and UNSDGs), RIS citation records, institution author registries (with ORCID and OpenAlex Author IDs), and publisher breakdowns.
   - Creates DSpace shell batch import scripts.

6. **`core.py` (`HarvesterEngine`)**
   - Acts as the main controller/orchestrator.
   - Initiates thread executors for discovery and processing.
   - Maintains the central state machine and program statistics.

---

## Installation

### Prerequisites

- **Python 3.8+**
- **Virtual Environment** (recommended)
- **Playwright dependencies** (for browser-based fallback harvesting)

### Setup

```text
# Clone the repository
git clone <repository-url>
cd FedHarv

# Create a virtual environment
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Install Playwright browser dependencies
playwright install chromium

# Copy config template
cp src/config.example.FedHarv.ini src/config.ini
```

---

## Configuration

### Environment Variables (`.env`)

Create a `.env` file in the root directory for secure credentials:

```bash
# Core authentication keys (used when corresponding config.ini fields are blank)
OPENALEX_EMAIL=your-email@example.com
OPENALEX_API_KEY=your-openalex-key        # Optional: OpenAlex API key
SCOPUS_API_KEY=your-elsevier-scopus-key   # Optional: For Scopus PDF extraction
CROSSREF_TOKEN=your-crossref-token        # Optional: CrossRef Plus API token
```

### Configuration File (`src/config.ini`)

Customize options in `src/config.ini`:

```ini
[Search]
StartDate=2025-01-01
EndDate=2025-03-31
Affiliation=University of Windsor

[Authentication]
ScopusKey=  # Overrides environment variable if set
CrossrefPlusToken=
OpenAlexKey=

[General]
Email=pcalarco@uwindsor.ca
OutputDir=FedHarv_Output
CacheDir=C:/Users/<you>/AppData/Local/FedHarv/cache  # Optional persistent cache
AuthorRegistryFile=your_institution_authors.txt      # Optional override

[DSpace]
CheckDuplicates=true
ApiUrl=https://scholar.uwindsor.ca/server/api
AdminEmail=admin@uwindsor.ca
BinPath=/dspace/bin/dspace
DefaultCollectionHandle=123456789/0

[Metadata]
CoarResourceTypeField=oaire.resourceType
LicenseConditionField=oaire.licenseCondition
OpenAlexAuthorIdField=person.identifier.openalex
LeidenTopicField=dc.subject
SdgField=local.subject.sdg
FwciField=local.metric.fwci
CitationCountField=local.metric.citations
VersionOfRecordField=dc.relation.uri
SdgMinScore=0.4
SdgArticlesOnly=no

[Collections]
School_of_Computer_Science=123456789/10

[Mappings]
# Mappings map affiliations keywords to target folders
glier = Great_Lakes_Institute_for_Environmental_Research
odette = Odette_School_of_Business
computer science = School_of_Computer_Science
chemistry = Faculty_of_Science_Chemistry_Biochemistry
```

---

## Usage

### Run Harvester

Execute the modular entrypoint script using either command:
```bash
python src/run_harvester.py

# Equivalent explicit form
python src/run_harvester.py --config src/config.ini
```

When no `--config` flag is provided, FedHarv looks for `config.ini` and also falls back to `src/config.ini`.

To specify a custom configuration file:

```bash
python src/run_harvester.py --config path/to/custom_config.ini
```

Useful runtime modes:

```bash
# Discover and deduplicate only; do not write output packages
python src/run_harvester.py --config src/config.ini --dry-run

# Resume without cleaning existing output tree
python src/run_harvester.py --config src/config.ini --resume
```

DSpace duplicate behavior:

- Duplicate checks run during normal processing and `--resume` runs when `DSpace.CheckDuplicates=true` and `DSpace.ApiUrl` is configured.
- `--dry-run` does not process items, so DSpace duplicate checks are not executed in dry-run mode.
- Duplicate hits are logged interactively as:

```text
[DUPLICATE] Found in DSpace: <doi> - <title>...
```

### Programmatic Usage
For integrations or wrappers, instantiate the engine directly:
```python
from fedharv import HarvesterEngine

harvester = HarvesterEngine(config_path="src/config.ini")
harvester.run()
```

### Populate DSpace 10 `Person` Configurable Entities from Faculty CSV

Generate DSpace 10 `Person` entity SAF packages, SAF ZIP archives, `import_persons.sh`, a DSpace Batch Metadata Import CSV (`dspace_person_entities_import.csv`), and an ORCID validation report (`person_validation_warnings.csv`):

```bash
# Export all faculty (looks up OpenAlex Author IDs, recovers verified current UWindsor ORCIDs, and links OrgUnit UUIDs by default)
python src/faculty_to_dspace_persons.py --csv data/faculty_directory.csv --orgunits data/dspace_orgunits.csv --overwrite

# Export only faculty with verified ORCIDs into a single flat Person collection
python src/faculty_to_dspace_persons.py --csv data/faculty_directory.csv --orcid-only --flat --collection 123456789/50

# Offline mode (skip OpenAlex /authors lookup and use only local CSV identifiers)
python src/faculty_to_dspace_persons.py --csv data/faculty_directory.csv --no-openalex --overwrite
```

---

## PDF Discovery Pipeline

### Waterfall Execution Priority
When resolving an item's PDF, FedHarv attempts the following sources sequentially:
1. **OpenAlex Direct PDF** link.
2. **Unpaywall best OA location** PDF link.
3. **CrossRef Direct PDF** link (if text-mining permissions allow).
4. **Scopus PDF API** (if an Elsevier item and Scopus key is configured).
5. **Publisher Heuristics** (Domain-specific URL replacement rules).
6. **Meta-Tag Scraper** (Grabs `<meta name="citation_pdf_url">` via static requests).
7. **DOI-Only Heuristics** (Prefixed publisher patterns).
8. **Playwright Browser Automation** (As a final fallback, launches chromium to simulate clicks and extract browser downloads).

Green OA download behavior:

- Green OA items are routed to the `Green/` collection and can now attempt PDF download via Unpaywall when a concrete PDF URL is present.
- If the Unpaywall URL is only a DOI resolver URL (for example `https://doi.org/...`), the download attempt is skipped for that Green item.
- Green items stay in `Green/` whether or not PDF download succeeds.

---

## Output Structure

The output directory contains:

```
FedHarv_Output/
├── Green/                               # Unpaywall Green OA routed here
├── Metadata_Only/                       # Closed/Bronze metadata-only SAF items with VoR link
├── Items_With_PDF/                      # Successful OA downloads sorted by dept
│   └── School_of_Computer_Science/
│       └── item_001/
│           ├── dublin_core.xml          # Core metadata
│           ├── metadata_oaire.xml       # Citation & pagination mappings
│           ├── contents                 # SAF bitstream manifest
│           └── article.pdf              # Harvested PDF file
├── Items_Only_Link/                     # PDF-missing items (links only)
│   └── School_of_Computer_Science/
│       └── item_002/
│           ├── dublin_core.xml
│           ├── contents
│           └── link.txt                 # Contains target DOI URI
├── citations.ris                        # RIS block references for Items_Only_Link
├── harvest_report_YYYYMMDD_YYYYMMDD.csv # Comprehensive spreadsheet mapping
├── import_batch.sh                      # Shell DSpace importing utility
├── <institution>_authors.txt            # Configurable author registry filename
└── department_publisher_report.csv      # Departmental output counts
```

---

## Technical Specifications

- **Parallel Processing**: Uses a `ThreadPoolExecutor` with up to 15 parallel workers for metadata processing and waterfall downloads.
- **Thread Safety**: Access to output files (CSV, RIS) and engine logs are safeguarded by individual thread locks.
- **Dual-Layer Caching**: Shared cache dictionaries are held in memory and serialized locally to a persistent cache directory (`General.CacheDir`, defaults outside `OutputDir`).
- **Rate-Limiting Compliance**: Handles 429 response limits gracefully with automatic backing-off and polite pool headers.

---

## Troubleshooting

- Ensure `src/config.ini` and `.env` are present and correctly populated.
- If running from repository root, `python src/run_harvester.py` will use `config.ini` and fall back to `src/config.ini` when needed.
- If browser fallback fails, reinstall Playwright dependencies with `playwright install chromium`.
- Verify API credentials (OpenAlex email/key, CrossRef token, Scopus key) when metadata or PDF discovery is incomplete.

---

## Contributing

Contributions are welcome! Please follow these guidelines:
- Fork the repository and create a feature branch.
- Write clear commit messages and update documentation.
- Submit pull requests with detailed descriptions of changes.

---

## License

This project is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0) - see the [LICENSE](LICENSE) file for details.

---
**Version**: 1.2.0  
**Maintainer**: Pascal V. Calarco  
**Contact**: pcalarco@uwindsor.ca

# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Changed
- Zenodo mapping rewritten field by field to follow the reviewed
  Zenodo → LTER-LIFE mapping workbook (V3): metadata date in UTC, version DOI,
  FDC-GDMT resource types (never defaulted to Dataset), contact points by role,
  licence and access-rights terms, file download links paired with their size,
  and fields the workbook says to leave empty. Uncertain values are left
  empty and flagged with a `review` note instead of guessed.
- Zenodo is harvested in its InvenioRDM JSON format; file download links are
  fetched when the search results leave them out.

## [0.1.0] - 2026-12-01

First tagged release. The harvester has been running as the operational
service at <https://lter-life-harvester.qcdis.org>.

### Features
- Web UI and FastAPI service to harvest metadata, follow a job's progress per
  phase, download JSON-LD and import records into the LTER-LIFE GeoNetwork
  catalogue in batches, skipping titles that already exist.
- Sources: DANS Data Stations and Dataverse (OAI-PMH), Datahuis Waddenzee and
  RIVM (CSW / ISO 19139), GBIF and Zenodo (REST APIs). STAC, GeoNetwork and
  OData harvesters are available for custom endpoints.
- Mapping of every source to the LTER-LIFE metadata schema, with coverage
  marking (`*` for partial matches, `-` for missing values).
- Basic (include/exclude terms) and advanced boolean (`AND`, `OR`, `NOT`,
  parentheses, phrases) filtering. Terms every match must contain are sent to
  CSW, GBIF and Zenodo as a server-side pre-filter.
- Optional LLM-assisted enrichment of missing fields from landing pages, with
  provenance tagging of LLM-filled values.
- Harvesting report per job (records found, pre-filtered, kept, mapped).

### Fixed
- Zenodo licence was never mapped.
- Zenodo locations and related identifiers were stored as Python dict text.
- GBIF creators were split into separate name parts and mixed with contacts.
- ISO 19139 titles included keyword-thesaurus and specification titles.
- GBIF harvesting failed on a single network error or 5xx response; it now
  retries with back-off like Zenodo.
- STAC harvesting downloaded the whole catalogue before applying the record
  limit.
- `pystac-client` was missing from `requirements.txt`.

### Changed
- Protocol handling moved into a registry (`protocols/registry.py`); adding a
  protocol no longer touches `run_harvest`.
- Harvest output folder is configurable with `HARVESTER_OUTPUT_DIR`.
- Removed superseded copies of the API, pipeline and detector scripts.

### Added
- Test suite (offline, recorded portal responses) and live checks
  (`pytest -m network`); GitHub Actions runs ruff and the tests on
  Python 3.11–3.13.
- MIT licence (copyright LTER-LIFE), `CITATION.cff`, `CONTRIBUTING.md`, and
  README sections on adding a data source and on the operational service.

[Unreleased]: https://github.com/LTER-LIFE/LTER-LIFE-MetadataHarvester/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/LTER-LIFE/LTER-LIFE-MetadataHarvester/releases/tag/v0.1.0

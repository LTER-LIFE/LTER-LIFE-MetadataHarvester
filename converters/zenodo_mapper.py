# converters/zenodo_mapper.py
"""
Zenodo -> LTER-LIFE mapping.

Implements the reviewed mapping workbook "Zenodo-LTER-LIFE-mapping V3" field by
field. Each LTER-LIFE field has its own extraction function that follows the
workbook note for that field: where to read the value in the Zenodo record,
how to normalise it, and when to leave the field empty.

Input: one Zenodo record in the InvenioRDM JSON format (the harvester asks
for it with the `application/vnd.inveniordm.v1+json` Accept header). When the
search response leaves out the file links, the harvester attaches the record's
file-list response as `record["file_list"]`.

Output contract (shared with the other mappers):
  {"value": ..., "raw_fields": [...]}  per LTER-LIFE field
  - exact match   -> value as-is
  - partial match -> every value prefixed with '*'
  - empty         -> "-" (also for every "No coverage" field)
Optional keys, only present when they apply:
  "review"        reasons a person should check this field (the workbook's
                  "flag for review"); the value is then usually "-".
  "uri"           URI of the vocabulary term, when known.
  "free_text"     License free-text field: "NA", or the licence name for
                  "Other (not listed)".
  "source_id"     the original Zenodo vocabulary ID (e.g. resource type).
  "unit"          unit of the Size value ("bytes").
  "distributions" one {"url", "size", "mimetype"} per file, so each Access URL
                  stays paired with its own size and format.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
from typing import Callable, Dict, List, Optional

# ---------------------------------------------------------------- field table
#
# Coverage follows the workbook's "Match status" column. "sources" lists the
# Zenodo fields each rule reads; it is reported as raw_fields.

ZENODO_MAPPING: Dict[str, Dict] = {
    "Date (metadata record)": {"sources": ["updated", "created"], "coverage": "partial"},
    "Language (metadata)": {"sources": ["metadata.additional_titles[].lang.id",
                                        "metadata.additional_descriptions[].lang.id"],
                            "coverage": "partial"},
    "Responsible party": {"sources": [], "coverage": "none"},
    "Email of the responsible organization or individual": {"sources": [], "coverage": "none"},
    "Landing page": {"sources": ["links.self_html"], "coverage": "exact"},
    "Title": {"sources": ["metadata.title"], "coverage": "exact"},
    "Description": {"sources": ["metadata.description"], "coverage": "exact"},
    "Identifier": {"sources": ["pids.doi.identifier"], "coverage": "exact"},
    "Resource type": {"sources": ["metadata.resource_type.id"], "coverage": "partial"},
    "Keyword": {"sources": ["metadata.subjects[].subject"], "coverage": "exact"},
    "Creator": {"sources": ["metadata.creators[].person_or_org.name"], "coverage": "exact"},
    "Contact point": {"sources": ["metadata.creators[].role.id", "metadata.contributors[].role.id"],
                      "coverage": "partial"},
    "Publisher": {"sources": ["metadata.publisher"], "coverage": "exact"},
    "spatialResolutionInMeters": {"sources": [], "coverage": "none"},
    "levelOfDetail": {"sources": [], "coverage": "none"},
    "Spatial coverage": {"sources": ["metadata.locations.features"], "coverage": "partial"},
    "Reference system": {"sources": [], "coverage": "none"},
    "Temporal coverage": {"sources": ["metadata.dates[].date", "metadata.dates[].type.id"],
                          "coverage": "partial"},
    "Temporal resolution": {"sources": [], "coverage": "none"},
    "License": {"sources": ["metadata.rights"], "coverage": "partial"},
    "Access rights": {"sources": ["access.status"], "coverage": "exact"},
    "Access URL": {"sources": ["files.entries[].links.content"], "coverage": "partial"},
    "Dataset format (distributionFormat)": {"sources": ["metadata.formats[]"], "coverage": "partial"},
    "Size (byte size)": {"sources": ["files.entries[].size"], "coverage": "exact"},
}

# ---------------------------------------------------------------- vocabularies

# Resource type: Zenodo resource_type.id -> FDC-GDMT Resource Type Category label.
# Taken from the workbook. Term URIs still to be supplied by LTER-LIFE.
RESOURCE_TYPES: Dict[str, str] = {
    "dataset": "Dataset",
    "event": "Event",
    "model": "Model",
    "workflow": "Workflow",
    "software": "Software",
    "physicalobject": "Physical Object",
    "video": "Audiovisual",
    "publication-datapaper": "Data Paper",
    "publication-annotationcollection": "Collection",
    "image": "Image",            # image-* subtypes are handled in _resource_type
    "lesson": "Interactive Resource",
}
RESOURCE_TYPE_URIS: Dict[str, str] = {}

# Licence: Zenodo rights id -> LTER-LIFE licence label (same licence and version).
# Check this list against the LTER-LIFE licence vocabulary; a Zenodo licence not
# listed here becomes "Other (not listed)" with its full name.
LICENSES: Dict[str, str] = {
    "cc0-1.0": "CC0 1.0",
    "cc-by-4.0": "CC BY 4.0",
    "cc-by-sa-4.0": "CC BY-SA 4.0",
    "cc-by-nc-4.0": "CC BY-NC 4.0",
    "cc-by-nc-sa-4.0": "CC BY-NC-SA 4.0",
    "cc-by-nd-4.0": "CC BY-ND 4.0",
    "cc-by-nc-nd-4.0": "CC BY-NC-ND 4.0",
}
LICENSE_URIS: Dict[str, str] = {
    "cc-by-4.0": "http://www.ebi.ac.uk/swo/license/SWO_1000065",  # SWO term named in the workbook
}
LICENSE_OTHER = "Other (not listed)"

# Access rights: Zenodo access.status -> LTER-LIFE label.
ACCESS_RIGHTS: Dict[str, str] = {
    "open": "Open access",
    "restricted": "Restricted access",
    "embargoed": "Embargoed access",
    "metadata-only": "Metadata only access",
}

# Dataset format: declared format (MIME type or name) -> LTER-LIFE format label.
# The workbook names CSV, XLS, XLSX and ZIP; term URIs still to be supplied.
FORMATS: Dict[str, str] = {
    "text/csv": "CSV", "csv": "CSV",
    "application/vnd.ms-excel": "XLS", "xls": "XLS",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "XLSX", "xlsx": "XLSX",
    "application/zip": "ZIP", "zip": "ZIP",
}
FORMAT_URIS: Dict[str, str] = {}

# ---------------------------------------------------------------- helpers


class _Result:
    """What one field rule found: values plus optional extras."""

    def __init__(self, values=None, review=None, **extra):
        self.values: List[str] = [v for v in (values or []) if v not in (None, "")]
        self.review: List[str] = list(review or [])
        self.extra = {k: v for k, v in extra.items() if v not in (None, [], "")}


def _get(data, path: str):
    """Follow a dotted path through nested dicts; None if any step is missing."""
    for key in path.split("."):
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _dedupe(values: List[str]) -> List[str]:
    seen, out = set(), []
    for v in values:
        key = v.casefold()
        if key not in seen:
            seen.add(key)
            out.append(v)
    return out


class _HTMLToText(HTMLParser):
    """Removes markup but keeps wording, paragraphs, list items and link text."""

    _BLOCKS = {"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol",
               "table", "tr", "blockquote", "pre"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in self._BLOCKS:
            self.parts.append("\n\n" if tag != "br" else "\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in self._BLOCKS and tag != "br":
            self.parts.append("\n\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)

    def text(self) -> str:
        raw = "".join(self.parts)
        lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in raw.split("\n")]
        joined = "\n".join(lines)
        return re.sub(r"\n{3,}", "\n\n", joined).strip()


def _html_to_text(value: str) -> str:
    if not re.search(r"<[a-zA-Z/!][^>]*>", value):
        return unescape(value).strip()          # plain text: copy as supplied
    parser = _HTMLToText()
    parser.feed(value)
    parser.close()
    return parser.text()


def _utc_date(value) -> Optional[str]:
    """ISO timestamp -> UTC YYYY-MM-DD; None when it is not a valid timestamp."""
    text = _text(value)
    if not text:
        return None
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc).date().isoformat()


def _person_or_org_name(entry: dict) -> str:
    po = entry.get("person_or_org") or {}
    name = _text(po.get("name"))
    if name:
        return name
    family, given = _text(po.get("family_name")), _text(po.get("given_name"))
    if family and given:
        return f"{family}, {given}"
    return family or given


def _file_entries(record: dict) -> List[dict]:
    """File entries with links: from the record itself, or from the file-list
    response the harvester attached when the search result had no links."""
    entries = _get(record, "files.entries")
    if isinstance(entries, dict):
        entries = list(entries.values())
    entries = entries if isinstance(entries, list) else []
    if any(_get(e, "links.content") for e in entries):
        return entries
    listed = _get(record, "file_list.entries")
    if isinstance(listed, list) and listed:
        return listed
    return entries


def _rect_bbox(coords) -> Optional[List[float]]:
    """[west, south, east, north] when a Polygon ring is an axis-aligned rectangle."""
    try:
        ring = coords[0]
        points = {(float(x), float(y)) for x, y in ring}
    except (TypeError, ValueError, IndexError):
        return None
    xs, ys = {p[0] for p in points}, {p[1] for p in points}
    if len(points) == 4 and len(xs) == 2 and len(ys) == 2:
        return [min(xs), min(ys), max(xs), max(ys)]
    return None

# ---------------------------------------------------------------- field rules


def _date(r: dict) -> _Result:
    # updated, or created if updated is unavailable; blank if neither is valid.
    for key in ("updated", "created"):
        day = _utc_date(r.get(key))
        if day:
            return _Result([day])
    return _Result()


def _language(r: dict) -> _Result:
    # The lang tags only cover single additional titles/descriptions. They are
    # evidence, not the overall metadata language, so the field stays blank and
    # the tags are reported for review.
    tags = []
    for path in ("metadata.additional_titles", "metadata.additional_descriptions"):
        for item in _get(r, path) or []:
            code = _text(_get(item, "lang.id"))
            if code:
                tags.append(code)
    tags = _dedupe(tags)
    if tags:
        return _Result(review=[f"Language tags on additional titles/descriptions: {', '.join(tags)}. "
                               "Fill in only if this is confirmed as the overall metadata language."])
    return _Result()


def _blank(r: dict) -> _Result:
    return _Result()


def _landing_page(r: dict) -> _Result:
    return _Result([_text(_get(r, "links.self_html"))])


def _title(r: dict) -> _Result:
    return _Result([_text(_get(r, "metadata.title"))])


def _description(r: dict) -> _Result:
    raw = _get(r, "metadata.description")
    return _Result([_html_to_text(raw)] if isinstance(raw, str) and raw.strip() else [])


def _identifier(r: dict) -> _Result:
    doi = _text(_get(r, "pids.doi.identifier"))
    if doi:
        return _Result([doi])
    # Fallback named in the workbook: the record's own public URL (one version).
    return _Result([_text(_get(r, "links.self_html"))])


def _resource_type(r: dict) -> _Result:
    type_id = _text(_get(r, "metadata.resource_type.id"))
    if not type_id:
        return _Result()
    key = "image" if type_id == "image" or type_id.startswith("image-") else type_id
    label = RESOURCE_TYPES.get(key)
    if not label:   # never default an unmatched type to Dataset
        return _Result(review=[f"Zenodo resource type '{type_id}' has no confirmed FDC-GDMT term."],
                       source_id=type_id)
    return _Result([label], uri=RESOURCE_TYPE_URIS.get(key), source_id=type_id)


def _keywords(r: dict) -> _Result:
    values, review = [], []
    for subject in _get(r, "metadata.subjects") or []:
        label = _text(subject.get("subject"))
        if label:
            values.append(label)
        elif _text(subject.get("id")):
            review.append(f"Subject '{subject['id']}' has no label; resolve it from its vocabulary.")
    return _Result(_dedupe(values), review)


def _creators(r: dict) -> _Result:
    return _Result([_person_or_org_name(c) for c in _get(r, "metadata.creators") or []])


def _contact_points(r: dict) -> _Result:
    names, seen = [], set()
    for path in ("metadata.creators", "metadata.contributors"):
        for entry in _get(r, path) or []:
            if _text(_get(entry, "role.id")) != "contactperson":
                continue
            name = _person_or_org_name(entry)
            if not name:
                continue
            ids = [f"{_text(i.get('scheme'))}:{_text(i.get('identifier'))}"
                   for i in _get(entry, "person_or_org.identifiers") or [] if _text(i.get("identifier"))]
            keys = set(ids) or {name.casefold()}
            if keys & seen:
                continue
            seen |= keys
            names.append(name)
    return _Result(names)


def _publisher(r: dict) -> _Result:
    return _Result([_text(_get(r, "metadata.publisher"))])


def _spatial_coverage(r: dict) -> _Result:
    values, review = [], []
    for feature in _get(r, "metadata.locations.features") or []:
        place = _text(feature.get("place"))
        if place:
            values.append(place)
        geometry = feature.get("geometry")
        if not isinstance(geometry, dict):
            continue
        gtype, coords = geometry.get("type"), geometry.get("coordinates")
        if gtype == "Point" and isinstance(coords, list) and len(coords) >= 2:
            lon, lat = coords[0], coords[1]          # GeoJSON order: longitude, latitude
            values.append(f"POINT ({lon} {lat})")
        elif gtype == "Polygon" and _rect_bbox(coords):
            w, s, e, n = _rect_bbox(coords)
            values.append(f"BBOX (west {w}, south {s}, east {e}, north {n})")
        else:
            review.append(f"Location geometry of type '{gtype}' needs review before conversion.")
    return _Result(_dedupe(values), review)


def _temporal_coverage(r: dict) -> _Result:
    candidates, review = [], []
    for entry in _get(r, "metadata.dates") or []:
        date, kind = _text(entry.get("date")), _text(_get(entry, "type.id"))
        if not date:
            continue
        if kind in ("collected", "valid"):
            candidates.append(date)                  # precision kept as supplied
        elif kind in ("created", "other"):
            review.append(f"A '{kind}' date ({date}) is present; use it only if the description says "
                          "it is the dataset's generation or coverage period.")
    candidates = _dedupe(candidates)
    if len(candidates) > 1:   # ambiguous or disjoint: flag, do not merge
        return _Result(review=review + [f"Several collected/valid periods: {', '.join(candidates)}."])
    return _Result(candidates, review)


def _license(r: dict) -> _Result:
    rights = _get(r, "metadata.rights") or []
    if not rights:
        return _Result()
    distinct = {(_text(x.get("id")) or _text(_get(x, "title.en"))).casefold() for x in rights}
    if len(distinct) > 1:
        names = ", ".join(_text(x.get("id")) or _text(_get(x, "title.en")) for x in rights)
        return _Result(review=[f"Several licences listed: {names}."])
    right = rights[0]
    rid, full_name = _text(right.get("id")).lower(), _text(_get(right, "title.en"))
    if rid in LICENSES:
        return _Result([LICENSES[rid]], uri=LICENSE_URIS.get(rid), free_text="NA", source_id=rid)
    if full_name or rid:
        return _Result([LICENSE_OTHER], free_text=full_name or rid, source_id=rid or None)
    return _Result(review=["Licence entry has neither an ID nor a name."])


def _access_rights(r: dict) -> _Result:
    status = _text(_get(r, "access.status"))
    if not status:
        return _Result()
    label = ACCESS_RIGHTS.get(status)
    if not label:
        return _Result(review=[f"Unknown access status '{status}'."], source_id=status)
    return _Result([label], source_id=status)


def _distributions(r: dict) -> List[dict]:
    out = []
    for entry in _file_entries(r):
        url = _text(_get(entry, "links.content"))
        if url:
            out.append({"url": url, "size": entry.get("size"), "mimetype": entry.get("mimetype")})
    return out


def _access_url(r: dict) -> _Result:
    dists = _distributions(r)
    if dists:
        return _Result([d["url"] for d in dists], distributions=dists)
    if _file_entries(r):
        reason = "Files are listed but have no download link."
    else:
        reason = "No downloadable files; check the record page for another access route."
    return _Result(review=[reason])


def _dataset_format(r: dict) -> _Result:
    declared = [_text(f) for f in _get(r, "metadata.formats") or [] if _text(f)]
    if not declared:
        return _Result(review=["No format declared in metadata.formats."])
    labels, unknown = [], []
    for fmt in declared:
        label = FORMATS.get(fmt.lower())
        (labels if label else unknown).append(label or fmt)
    labels = _dedupe(labels)
    if unknown:
        return _Result(review=[f"Format(s) without a confirmed LTER-LIFE term: {', '.join(unknown)}."])
    if len(labels) > 1:
        return _Result(review=[f"Several formats declared ({', '.join(labels)}); "
                               "one value only if it applies to the selected distribution."])
    return _Result(labels, uri=FORMAT_URIS.get(labels[0]))


def _size(r: dict) -> _Result:
    entries = _file_entries(r)
    sizes = [e.get("size") for e in entries]
    if not entries:
        return _Result()
    if len(entries) > 1:
        return _Result(review=[f"{len(entries)} files; one Size value needs a selected distribution."])
    size = sizes[0]
    if isinstance(size, int) and size >= 0:
        return _Result([str(size)], unit="bytes")
    return _Result(review=["File size is missing or not a non-negative integer."])


_RULES: Dict[str, Callable[[dict], _Result]] = {
    "Date (metadata record)": _date,
    "Language (metadata)": _language,
    "Responsible party": _blank,
    "Email of the responsible organization or individual": _blank,
    "Landing page": _landing_page,
    "Title": _title,
    "Description": _description,
    "Identifier": _identifier,
    "Resource type": _resource_type,
    "Keyword": _keywords,
    "Creator": _creators,
    "Contact point": _contact_points,
    "Publisher": _publisher,
    "spatialResolutionInMeters": _blank,
    "levelOfDetail": _blank,
    "Spatial coverage": _spatial_coverage,
    "Reference system": _blank,
    "Temporal coverage": _temporal_coverage,
    "Temporal resolution": _blank,
    "License": _license,
    "Access rights": _access_rights,
    "Access URL": _access_url,
    "Dataset format (distributionFormat)": _dataset_format,
    "Size (byte size)": _size,
}

# ---------------------------------------------------------------- entry point


def map_zenodo_record_to_lterlife(record: dict) -> Dict[str, dict]:
    """Map one Zenodo record (InvenioRDM JSON) to the LTER-LIFE schema."""
    record = record if isinstance(record, dict) else {}
    mapped: Dict[str, dict] = {}

    for field, cfg in ZENODO_MAPPING.items():
        result = _RULES[field](record)
        if result.values:
            values = [f"*{v}" if cfg["coverage"] == "partial" else v for v in result.values]
            entry = {"value": values if len(values) > 1 else values[0], "raw_fields": cfg["sources"]}
        else:
            entry = {"value": "-", "raw_fields": ["-"]}
        entry.update(result.extra)
        if result.review:
            entry["review"] = result.review
        mapped[field] = entry

    return mapped

# protocols/zenodo.py
import time
import requests

RDM_JSON = "application/vnd.inveniordm.v1+json"
FILE_LIST_RETRIES = 3
FILE_LIST_DELAY = 0.5


def _build_query(start_date=None, end_date=None, include_terms=None, clauses=None) -> str:
    """
    Builds the Zenodo search query string from keyword clauses and an
    optional date range.

    `clauses` is conjunctive form: [[a, b], [c]] -> ("a" OR "b") AND ("c").
    Without it, `include_terms` is a single OR clause. The clauses are a
    pre-filter only (positive terms); exclusions and the exact boolean query
    are applied client-side afterwards.

    Date range uses publication_date bracket syntax (verified to narrow hits).
    """
    if clauses is None:
        clauses = [list(include_terms)] if include_terms else []

    parts = []
    for clause in clauses:
        cleaned = [t.strip().replace('"', "") for t in clause if t and t.strip()]
        if cleaned:
            parts.append("(" + " OR ".join(f'"{t}"' for t in cleaned) + ")")

    if start_date or end_date:
        lo = start_date or "*"
        hi = end_date or "*"
        parts.append(f"publication_date:[{lo} TO {hi}]")

    return " AND ".join(parts)


def _count_all_records(api_url: str, headers: dict) -> int | None:
    """Best-effort total number of records in Zenodo (no query at all)."""
    try:
        resp = requests.get(api_url, params={"size": 1}, headers=headers, timeout=90)
        resp.raise_for_status()
        return int(resp.json().get("hits", {}).get("total"))
    except Exception as e:
        print(f"⚠️ Zenodo total count unavailable: {type(e).__name__}: {e}", flush=True)
        return None


def harvest_zenodo(api_url: str, max_records: int = None,
                    start_date=None, end_date=None,
                    include_terms: list[str] | None = None,
                    progress_cb=None,
                    stats: dict | None = None,
                    clauses: list[list[str]] | None = None) -> list[dict]:
    print(f"📚 Harvesting Zenodo from {api_url}")
    print(f"⏱ From: {start_date} | Until: {end_date}")
    print(f"🔎 Include terms: {include_terms}")

    def _emit(msg: str) -> None:
        if progress_cb:
            try:
                progress_cb(msg)
            except Exception:
                pass

    query = _build_query(start_date, end_date, include_terms, clauses)
    # Unauthenticated zenodo.org caps page size at 25 (400 otherwise).
    page_size = 25
    if max_records:
        page_size = max(1, min(page_size, int(max_records)))
    params = {"size": page_size, "page": 1}
    if query:
        params["q"] = query

    # InvenioRDM JSON: the format the Zenodo -> LTER-LIFE mapping is written for
    # (pids.doi, metadata.subjects, metadata.publisher, access.status, ...).
    headers = {"User-Agent": "LTER-LIFE-Harvester/1.0", "Accept": RDM_JSON}

    if stats is not None:
        stats["server_side_request"] = {
            "q": query or "(none)",
            "note": "Positive keyword terms (and the date range) are sent to the portal. "
                    "Exclude terms, NOT-parts and the exact boolean query are applied "
                    "after download.",
        }
        stats["records_found"] = _count_all_records(api_url, headers)
    results = []
    MAX_PAGES = 200
    REQUEST_DELAY = 1.0
    MAX_RETRIES_PER_PAGE = 5
    REQUEST_TIMEOUT = 90  # zenodo.org search can be slow (15-25s/page seen in practice)

    page_count = 0
    while page_count < MAX_PAGES:
        page_count += 1
        print(f"  → fetching page {params['page']} (collected so far: {len(results)})", flush=True)
        _emit(f"Zenodo: requesting page {params['page']} (collected {len(results)} so far).")

        retries = 0
        while True:
            try:
                resp = requests.get(api_url, params=params, headers=headers, timeout=REQUEST_TIMEOUT)
            except requests.exceptions.RequestException as e:
                retries += 1
                if retries > MAX_RETRIES_PER_PAGE:
                    print(f"⚠️ Giving up on page {params['page']} after {MAX_RETRIES_PER_PAGE} "
                          f"connection errors ({e}).", flush=True)
                    print(f"✅ Total Zenodo records harvested: {len(results)}")
                    return results
                wait = min(5 * retries, 30)
                print(f"🌐 Zenodo request error ({type(e).__name__}). Retrying page {params['page']} "
                      f"in {wait}s (attempt {retries}/{MAX_RETRIES_PER_PAGE})", flush=True)
                time.sleep(wait)
                continue

            # 429 rate limit or 5xx gateway/timeout errors from zenodo.org: back off and retry.
            if resp.status_code == 429 or resp.status_code in (500, 502, 503, 504):
                retries += 1
                if retries > MAX_RETRIES_PER_PAGE:
                    print(f"⚠️ Giving up on page {params['page']} after {MAX_RETRIES_PER_PAGE} retries "
                          f"(last status {resp.status_code}).", flush=True)
                    print(f"✅ Total Zenodo records harvested: {len(results)}")
                    return results

                retry_after = int(resp.headers.get("Retry-After", 0)) or min(5 * retries, 30)
                print(f"⏳ Zenodo returned {resp.status_code}. Waiting {retry_after}s before retrying "
                      f"page {params['page']} (attempt {retries}/{MAX_RETRIES_PER_PAGE})", flush=True)
                time.sleep(retry_after)
                continue

            resp.raise_for_status()
            break

        data = resp.json()

        if params["page"] == 1:
            total = data.get("hits", {}).get("total", "?")
            if stats is not None and isinstance(total, int):
                stats["after_server_side_filtering"] = total
            print(f"🔎 Query: {params.get('q', '(none)')} → total hits reported by Zenodo: {total}", flush=True)
            _emit(f"Zenodo reports {total} matching records for the current query.")

        hits = data.get("hits", {}).get("hits", [])
        if not hits:
            break

        results.extend(hits)
        _emit(f"Zenodo: {len(results)} records fetched.")

        if max_records and len(results) >= max_records:
            results = results[:max_records]
            break

        if not data.get("links", {}).get("next"):
            break

        params["page"] += 1
        time.sleep(REQUEST_DELAY)
    else:
        print(f"⚠️ Hit MAX_PAGES={MAX_PAGES} safety ceiling, stopping harvest early.", flush=True)

    _attach_file_lists(results, headers, _emit)
    print(f"✅ Total Zenodo records harvested: {len(results)}")
    return results


def _has_content_links(record: dict) -> bool:
    entries = (record.get("files") or {}).get("entries") or {}
    entries = entries.values() if isinstance(entries, dict) else entries
    return any(((e or {}).get("links") or {}).get("content") for e in entries)


def _attach_file_lists(records: list[dict], headers: dict, emit=None) -> None:
    """
    Search results list each file's key and size but not its download link.
    The mapping reads Access URL from the file-list response
    (entries[].links.content), so fetch it for every record that has files
    but no links, and attach it as record["file_list"]. A record whose file
    list cannot be fetched is kept; the mapper then flags Access URL for review.
    """
    todo = [r for r in records
            if isinstance(r, dict) and (r.get("files") or {}).get("count")
            and not _has_content_links(r) and (r.get("links") or {}).get("files")]
    if not todo:
        return
    if emit:
        emit(f"Zenodo: fetching file download links for {len(todo)} records.")

    # The file-list endpoint only serves plain JSON (406 for the RDM media type).
    list_headers = {**headers, "Accept": "application/json"}
    for record in todo:
        url = record["links"]["files"]
        for attempt in range(1, FILE_LIST_RETRIES + 1):
            try:
                resp = requests.get(url, headers=list_headers, timeout=60)
            except requests.exceptions.RequestException as e:
                print(f"🌐 File list for record {record.get('id')} failed ({type(e).__name__}).", flush=True)
                time.sleep(min(5 * attempt, 30))
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                time.sleep(int(resp.headers.get("Retry-After", 0)) or min(5 * attempt, 30))
                continue
            if resp.status_code < 400:
                record["file_list"] = resp.json()
            else:
                print(f"⚠️ File list for record {record.get('id')} returned {resp.status_code}.", flush=True)
            break
        time.sleep(FILE_LIST_DELAY)
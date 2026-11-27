"""
OpenAlex direct harvest (an alternative step-1 source).

The API is free but no longer anonymous in any useful sense: a request without a
key draws on one small daily budget shared by everything leaving the server's IP,
and a search costs ten credits a page. So the harvest spends the key of whoever
launched it (set in the profile, OPENALEX_API_KEY env as the server-wide
fallback) and goes out anonymous only when there is none. Boolean search
over title+abstract through the `title_and_abstract.search` filter; the year window
is applied as from/to_publication_date filters (not in the query string). Cursor
paging. Abstracts arrive as an inverted index and are reconstructed to plain text.
"""
import json as _json
import os
import time
from urllib.parse import urlencode

import urllib3

import harvest_common
from authors import join_authors

# OpenAlex answers a spent budget with 429 and a Retry-After; urllib3 would
# honour it three times over, silently, and the job would sit on "Searching…"
# for minutes. Refuse the wait and say why instead.
http = urllib3.PoolManager(
    timeout=urllib3.Timeout(connect=10, read=60),
    retries=urllib3.Retry(total=2, backoff_factor=1, status_forcelist=(500, 502, 503, 504),
                          respect_retry_after_header=False),
)
BASE = "https://api.openalex.org/works"
PER_PAGE = 200
RATE = 0.15

_TYPE_MAP = {"article": "article", "book": "book", "book-chapter": "book_chapter"}


def _reconstruct_abstract(inv: dict | None) -> str:
    if not inv:
        return ""
    positions = [(i, word) for word, idxs in inv.items() for i in idxs]
    positions.sort()
    return " ".join(w for _, w in positions)


def _parse(r: dict) -> dict:
    doi = (r.get("doi") or "").replace("https://doi.org/", "")
    authors = join_authors(
        (a.get("author") or {}).get("display_name", "")
        for a in r.get("authorships", []) if a.get("author"))
    mesh = [m.get("descriptor_name", "") for m in r.get("mesh", []) if m.get("descriptor_name")]
    kws = [k.get("display_name", "") for k in r.get("keywords", []) if k.get("display_name")]
    src = ((r.get("primary_location") or {}).get("source") or {}).get("display_name", "") or ""
    ptype = r.get("type", "") or ""
    rtype = _TYPE_MAP.get(ptype, "article" if ptype in ("article", "review", "preprint") else "grey")
    year = r.get("publication_year")
    return {
        "type": rtype,
        "authors": authors,
        "year": int(year) if year else None,
        "title": r.get("title") or r.get("display_name") or "",
        "abstract": _reconstruct_abstract(r.get("abstract_inverted_index")),
        "doi": doi,
        "url": f"https://doi.org/{doi}" if doi else (r.get("id", "") or ""),
        "source": src,
        "keywords": kws,
        "mesh": mesh,
        "language": r.get("language", "") or "",
        "database": "openalex",
    }


def _refusal(status: int, data: dict, has_key: bool) -> str:
    """One sentence a reviewer can act on. OpenAlex's own message is addressed to
    whoever holds the key, which on the anonymous path is nobody."""
    if status == 401:
        return ("OpenAlex refused your API key. Check it in your profile."
                if has_key else
                "OpenAlex asked for an API key. Add yours in your profile.")
    if status == 429:
        return ("OpenAlex: your key's daily budget is spent. It resets at midnight UTC."
                if has_key else
                "OpenAlex: the shared anonymous budget is spent for today. Add your own "
                "free OpenAlex key in your profile and run the harvest again.")
    msg = data.get("message") or data.get("error") or f"HTTP {status}"
    return f"OpenAlex rejected the query: {msg}"


def search(query: str, year_from: int, year_to: int, on_progress,
           api_key: str = "") -> list[dict]:
    filt = (f"title_and_abstract.search:{query},"
            f"from_publication_date:{year_from}-01-01,"
            f"to_publication_date:{year_to}-12-31")
    cursor, refs, total = "*", [], None
    mailto = os.environ.get("OPENALEX_MAILTO", "").strip()
    # A header, not api_key= in the query: the URL is what ends up in logs.
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    while True:
        params = {"filter": filt, "per-page": PER_PAGE, "cursor": cursor}
        if mailto:
            params["mailto"] = mailto
        url = f"{BASE}?{urlencode(params)}"
        resp = http.request("GET", url, headers=headers)
        try:
            data = _json.loads(resp.data.decode("utf-8"))
        except ValueError:
            data = {}
        if resp.status >= 400 or "error" in data:
            raise RuntimeError(_refusal(resp.status, data, bool(api_key)))
        meta = data.get("meta", {})
        if total is None:
            total = meta.get("count", 0)
            on_progress(status="downloading",
                        message=f"Found {total} records. Downloading…",
                        total=total, downloaded=0)
        results = data.get("results", [])
        for r in results:
            refs.append(_parse(r))
        on_progress(downloaded=len(refs))
        cursor = meta.get("next_cursor")
        if not results or not cursor:
            break
        time.sleep(RATE)
    return refs


def start(workspace_id: int, query: str, year_from: int, year_to: int, user_id: int | None,
          api_key: str = ""):
    def with_key(q, yf, yt, on_progress):
        return search(q, yf, yt, on_progress, api_key=api_key)
    harvest_common.start("openalex", workspace_id, query, year_from, year_to,
                         user_id, with_key, "OpenAlex")


def get_job(workspace_id: int) -> dict | None:
    return harvest_common.get_job("openalex", workspace_id)

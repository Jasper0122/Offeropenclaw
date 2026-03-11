"""
Tool: get_faculty_papers

Standalone Semantic Scholar API client — no phd_outreach dependency.
"""
import json
import re
import time
from datetime import datetime

import requests

import config

_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": "offeropenclaw-mail-agent/1.0"})
if config.SEMANTIC_SCHOLAR_API_KEY:
    _SESSION.headers.update({"x-api-key": config.SEMANTIC_SCHOLAR_API_KEY})

_SINCE_YEAR = datetime.now().year - 5
_MAX_PAPERS = 10
_REQUEST_DELAY = 0.5

SCHEMA = {
    "name": "get_faculty_papers",
    "description": (
        "Fetch a professor's recent research papers from Semantic Scholar. "
        "Returns title, year, abstract, venue, and citation count for up to 10 papers."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Professor's full name"},
            "affiliation": {"type": "string", "description": "University or institution name"},
        },
        "required": ["name", "affiliation"],
    },
}


def run(name: str, affiliation: str) -> str:
    try:
        papers = get_faculty_papers(name, affiliation)
        return json.dumps(papers, ensure_ascii=False)
    except Exception as exc:
        return json.dumps({"error": str(exc)})


def get_faculty_papers(name: str, affiliation: str) -> list[dict]:
    author_id = _find_author_id(name, affiliation)
    if author_id:
        papers = _fetch_author_papers(author_id)
    else:
        papers = _search_papers_by_name(name, affiliation)
    return papers[:_MAX_PAPERS]


def _find_author_id(name: str, affiliation: str) -> str | None:
    results = _s2_get(
        "/author/search",
        params={"query": f"{name} {affiliation}", "fields": "name,affiliations", "limit": 5},
    )
    if not results or not results.get("data"):
        return None
    candidate = _best_author_match(name, affiliation, results["data"])
    return candidate.get("authorId") if candidate else None


def _best_author_match(name: str, affiliation: str, candidates: list[dict]) -> dict | None:
    name_lower = name.lower()
    affil_lower = affiliation.lower()
    last_name = name_lower.split()[-1] if name_lower.split() else ""

    for c in candidates:
        c_name = (c.get("name") or "").lower()
        c_affils = " ".join(a.get("name", "") for a in (c.get("affiliations") or [])).lower()
        if last_name and last_name not in c_name:
            continue
        affil_words = [w for w in affil_lower.split() if len(w) > 3]
        if any(w in c_affils for w in affil_words):
            return c

    for c in candidates:
        c_name = (c.get("name") or "").lower()
        if last_name and last_name in c_name:
            return c
    return None


def _fetch_author_papers(author_id: str) -> list[dict]:
    results = _s2_get(
        f"/author/{author_id}/papers",
        params={"fields": "title,year,abstract,venue,citationCount,externalIds", "limit": 50},
    )
    if not results or not results.get("data"):
        return []
    papers = [_normalize(p) for p in results["data"] if (p.get("year") or 0) >= _SINCE_YEAR]
    return sorted(papers, key=lambda p: p["year"], reverse=True)


def _search_papers_by_name(name: str, affiliation: str) -> list[dict]:
    results = _s2_get(
        "/paper/search",
        params={
            "query": f"{name} {affiliation}",
            "fields": "title,year,abstract,venue,citationCount,authors",
            "limit": 20,
        },
    )
    if not results or not results.get("data"):
        return []
    name_lower = name.lower()
    last_name = name_lower.split()[-1] if name_lower else ""
    papers = []
    for p in results["data"]:
        if (p.get("year") or 0) < _SINCE_YEAR:
            continue
        authors = [a.get("name", "").lower() for a in (p.get("authors") or [])]
        if last_name and not any(last_name in a for a in authors):
            continue
        papers.append(_normalize(p))
    return sorted(papers, key=lambda p: p["year"], reverse=True)


def _normalize(raw: dict) -> dict:
    doi = (raw.get("externalIds") or {}).get("DOI", "")
    return {
        "title": raw.get("title") or "",
        "year": raw.get("year") or 0,
        "abstract": (raw.get("abstract") or "")[:1200],
        "venue": raw.get("venue") or "",
        "citation_count": raw.get("citationCount") or 0,
        "url": f"https://doi.org/{doi}" if doi else "",
    }


def _s2_get(path: str, params: dict) -> dict | None:
    time.sleep(_REQUEST_DELAY)
    try:
        resp = _SESSION.get(config.SEMANTIC_SCHOLAR_BASE + path, params=params, timeout=15)
        if resp.status_code == 429:
            time.sleep(30)
            resp = _SESSION.get(config.SEMANTIC_SCHOLAR_BASE + path, params=params, timeout=15)
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        print(f"[S2] Request failed {path}: {exc}")
        return None

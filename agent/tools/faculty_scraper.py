"""
Tool: scrape_faculty_page

Standalone faculty page scraper — no phd_outreach dependency.
Uses heuristic HTML parsing + Claude fallback when heuristics yield too few results.
"""
import json
import re
import time
from typing import Any

import requests
from bs4 import BeautifulSoup

import config

_SESSION = requests.Session()
_SESSION.headers.update({
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
})

_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
_JUNK_EMAILS = {"example@example.com", "email@domain.com"}
_FACULTY_KEYWORDS = ["faculty", "people", "professor", "member", "staff",
                     "person", "researcher", "directory", "team"]
_HEURISTIC_MIN = 5

SCHEMA = {
    "name": "scrape_faculty_page",
    "description": (
        "Scrape a university department faculty listing page to discover professors. "
        "Returns a JSON list of faculty with name, email, homepage, and research_description."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "university": {"type": "string", "description": "University name, e.g. 'MIT'"},
            "department": {"type": "string", "description": "Department name, e.g. 'EECS'"},
            "url": {"type": "string", "description": "Direct URL to the department faculty listing page"},
        },
        "required": ["university", "department", "url"],
    },
}


def run(university: str, department: str, url: str) -> str:
    try:
        faculty = scrape_department(university, department, url)
        slim = [
            {
                "name": f["name"],
                "email": f["email"],
                "homepage": f["homepage"],
                "research_description": f.get("research_description", ""),
                "university": university,
                "department": department,
            }
            for f in faculty
        ]
        return json.dumps(slim, ensure_ascii=False)
    except Exception as exc:
        return json.dumps({"error": str(exc)})


def scrape_department(university: str, department: str, url: str) -> list[dict]:
    html = _fetch_html(url)
    if not html:
        return []

    faculty = _heuristic_parse(html, university, department)

    non_empty = sum(1 for f in faculty if f.get("email") or f.get("homepage"))
    contact_ratio = (non_empty / len(faculty)) if faculty else 0.0

    if len(faculty) < _HEURISTIC_MIN or (len(faculty) >= 8 and contact_ratio < 0.2):
        print(f"  [scraper] Heuristics found {len(faculty)} — trying Claude extraction …")
        faculty_llm = _claude_extract(html, university, department)
        existing = {f["name"].lower() for f in faculty}
        for f in faculty_llm:
            if f["name"].lower() not in existing:
                faculty.append(f)
                existing.add(f["name"].lower())

    return faculty


# ── Heuristic parsing ──────────────────────────────────────────────────────────

def _heuristic_parse(html: str, university: str, department: str) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()

    by_email = _parse_mailto_anchors(soup, university, department)
    by_class = _parse_faculty_elements(soup, university, department)

    merged: dict[str, dict] = {}
    for f in by_email + by_class:
        key = f["email"] if f["email"] else f["name"].lower()
        if key and key not in merged:
            merged[key] = f
    return list(merged.values())


def _parse_mailto_anchors(soup: BeautifulSoup, university: str, department: str) -> list[dict]:
    results = []
    for a_tag in soup.find_all("a", href=re.compile(r"^mailto:")):
        email = a_tag["href"].replace("mailto:", "").strip().lower()
        if not _valid_email(email):
            continue
        block = a_tag.find_parent(["li", "tr", "div", "article", "section", "td"]) or a_tag.parent
        name = _extract_name(block)
        if name:
            results.append(_make_faculty(university, department, name, email,
                                         _extract_homepage(block), _extract_research(block)))
    return results


def _parse_faculty_elements(soup: BeautifulSoup, university: str, department: str) -> list[dict]:
    results = []
    seen: set[str] = set()
    for tag in soup.find_all(True):
        attrs = " ".join([" ".join(tag.get("class", [])), tag.get("id", "")]).lower()
        if not any(kw in attrs for kw in _FACULTY_KEYWORDS):
            continue
        text = tag.get_text(" ", strip=True)
        if len(text) < 10:
            continue
        name = _extract_name(tag)
        if not name or name.lower() in seen:
            continue
        m = _EMAIL_RE.search(text)
        email = m.group(0).lower() if m else ""
        if email and not _valid_email(email):
            email = ""
        seen.add(name.lower())
        results.append(_make_faculty(university, department, name, email,
                                     _extract_homepage(tag), _extract_research(tag)))
    return results


def _extract_name(block: Any) -> str:
    if block is None:
        return ""
    for tag in block.find_all(["h1", "h2", "h3", "h4", "strong", "b"]):
        text = tag.get_text(" ", strip=True)
        if _looks_like_name(text):
            return _clean_name(text)
    text = block.get_text(" ", strip=True)
    for candidate in re.findall(r"[A-Z][a-z]+(?: [A-Z][a-z\.]+){1,3}", text[:200]):
        if _looks_like_name(candidate):
            return _clean_name(candidate)
    return ""


def _extract_homepage(block: Any) -> str:
    if block is None:
        return ""
    for a in block.find_all("a", href=True):
        href = a["href"]
        if href.startswith(("http://", "https://")) and "mailto" not in href:
            return href
    return ""


def _extract_research(block: Any) -> str:
    if block is None:
        return ""
    for tag in block.find_all(["p", "span", "div"]):
        attrs = " ".join(tag.get("class", [])).lower()
        if any(kw in attrs for kw in ["research", "interest", "area", "bio", "description"]):
            text = tag.get_text(" ", strip=True)
            if len(text) > 20:
                return text[:500]
    paragraphs = block.find_all("p")
    if paragraphs:
        best = max(paragraphs, key=lambda p: len(p.get_text()))
        text = best.get_text(" ", strip=True)
        if len(text) > 20:
            return text[:500]
    return ""


def _looks_like_name(text: str) -> bool:
    text = text.strip()
    if not text or len(text) > 60:
        return False
    words = text.split()
    if not 2 <= len(words) <= 5:
        return False
    if not all(w[0].isupper() for w in words if w):
        return False
    bad = {"research", "interests", "contact", "email", "phone", "office"}
    if any(w.lower() in bad for w in words):
        return False
    return True


def _clean_name(name: str) -> str:
    name = re.sub(r"^(Prof\.?|Dr\.?|Professor|Associate|Assistant)\s+", "", name, flags=re.I)
    name = re.sub(r"[,;:].*$", "", name)
    return name.strip()


def _valid_email(email: str) -> bool:
    if not email or email in _JUNK_EMAILS:
        return False
    if not _EMAIL_RE.fullmatch(email):
        return False
    if any(email.endswith(ext) for ext in [".png", ".jpg", ".gif", ".css"]):
        return False
    return True


def _make_faculty(university, department, name, email, homepage, research_description) -> dict:
    return {
        "university": university, "department": department,
        "name": name, "email": email, "homepage": homepage,
        "research_description": research_description,
        "papers": [], "research_summary": "", "match_score": 0.0,
        "match_explanation": "", "key_overlaps": [],
        "email_subject": "", "email_body": "",
    }


# ── Claude fallback extraction ─────────────────────────────────────────────────

def _claude_extract(html: str, university: str, department: str) -> list[dict]:
    import anthropic

    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()

    blocks = _candidate_blocks(soup)
    links = _link_index(soup)

    blocks_text = "\n\n".join(f"BLOCK {i+1}:\n{b}" for i, b in enumerate(blocks[:30]))[:24000]
    links_text = "\n".join(links[:200])[:12000]

    prompt = f"""Extract faculty members from this university department page.

University: {university}
Department: {department}

Candidate blocks:
{blocks_text or "(none)"}

Link index:
{links_text or "(none)"}

Return ONLY a JSON array. Each element:
- "name": full name
- "email": email or ""
- "homepage": personal page URL or ""
- "research_description": research areas (≤300 chars)

Only include faculty (professors, researchers). Exclude admin, students, emeritus.
If none found, return [].
"""
    try:
        resp = client.messages.create(
            model=config.MODEL,
            max_tokens=4096,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = (resp.content[0].text or "").strip()
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        data = json.loads(raw)
        if not isinstance(data, list):
            return []
        return [
            _make_faculty(university, department,
                          item.get("name", ""), item.get("email", ""),
                          item.get("homepage", ""), item.get("research_description", ""))
            for item in data if isinstance(item, dict) and item.get("name")
        ]
    except Exception as exc:
        print(f"  [scraper] Claude extraction failed: {exc}")
        return []


def _candidate_blocks(soup: BeautifulSoup) -> list[str]:
    blocks: list[str] = []
    for a in soup.find_all("a", href=re.compile(r"^mailto:")):
        block = a.find_parent(["li", "tr", "div", "article", "section", "td"]) or a.parent
        if block:
            txt = block.get_text(" ", strip=True)
            if txt and len(txt) >= 12:
                blocks.append(str(block)[:2000])
    for kw in _FACULTY_KEYWORDS:
        for el in soup.select(f"[class*='{kw}'], [id*='{kw}']")[:25]:
            txt = el.get_text(" ", strip=True)
            if not txt or len(txt) < 20:
                continue
            if el.name in {"li", "tr", "article", "section"}:
                blocks.append(str(el)[:2000])
            else:
                for child in el.find_all(["li", "tr", "div", "article", "section"], limit=15):
                    c_txt = child.get_text(" ", strip=True)
                    if 20 <= len(c_txt) <= 1200:
                        blocks.append(str(child)[:2000])
    seen: set[str] = set()
    deduped = []
    for b in blocks:
        sig = re.sub(r"\s+", " ", BeautifulSoup(b, "lxml").get_text(" ", strip=True))[:180].lower()
        if sig and sig not in seen:
            seen.add(sig)
            deduped.append(b)
    return deduped


def _link_index(soup: BeautifulSoup) -> list[str]:
    out = []
    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        text = re.sub(r"\s+", " ", a.get_text(" ", strip=True))[:80]
        if href:
            out.append(f"- {text or '(no text)'} -> {href}")
    return out


def _fetch_html(url: str) -> str | None:
    time.sleep(0.5)
    try:
        resp = _SESSION.get(url, timeout=20, allow_redirects=True)
        resp.raise_for_status()
        return resp.text
    except Exception as exc:
        print(f"  [scraper] Failed to fetch {url}: {exc}")
        return None

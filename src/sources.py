"""Fetch jobs from public job-board APIs (Greenhouse and Lever)."""
from __future__ import annotations

import html
import re
from dataclasses import dataclass

import requests

TIMEOUT = 20
HEADERS = {"User-Agent": "job-agent/1.0 (personal job search tool)"}


class MissingKey(RuntimeError):
    """Raised when a source needs an API key that isn't configured; the whole source is skipped."""


@dataclass(frozen=True)
class Job:
    id: str
    title: str
    company: str
    location: str
    url: str
    description: str
    source: str

    @property
    def key(self) -> str:
        """Stable identifier used for de-duplication across runs."""
        return f"{self.source}:{self.company}:{self.id}"


def clean_html(raw: str) -> str:
    """Convert (possibly escaped) HTML into readable plain text."""
    text = html.unescape(raw or "")
    text = re.sub(r"(?i)<br\s*/?>|<p\b[^>]*>|</p>|</li>|</h\d>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def _company_name(token: str) -> str:
    return token.replace("-", " ").replace("_", " ").title()


def fetch_greenhouse(token: str) -> list[Job]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs"
    resp = requests.get(url, params={"content": "true"}, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    jobs = []
    for item in resp.json().get("jobs", []):
        jobs.append(
            Job(
                id=str(item["id"]),
                title=item.get("title", ""),
                company=_company_name(token),
                location=(item.get("location") or {}).get("name", ""),
                url=item.get("absolute_url", ""),
                description=clean_html(item.get("content", "")),
                source="greenhouse",
            )
        )
    return jobs


def fetch_lever(company: str) -> list[Job]:
    url = f"https://api.lever.co/v0/postings/{company}"
    resp = requests.get(url, params={"mode": "json"}, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    jobs = []
    for item in resp.json():
        parts = [item.get("descriptionPlain", "")]
        for section in item.get("lists", []) or []:
            parts.append(section.get("text", ""))
            parts.append(clean_html(section.get("content", "")))
        parts.append(item.get("additionalPlain", ""))
        jobs.append(
            Job(
                id=str(item["id"]),
                title=item.get("text", ""),
                company=_company_name(company),
                location=(item.get("categories") or {}).get("location", "") or "",
                url=item.get("hostedUrl", ""),
                description="\n".join(p for p in parts if p).strip(),
                source="lever",
            )
        )
    return jobs


def fetch_ashby(name: str) -> list[Job]:
    """Ashby job boards (jobs.ashbyhq.com/<name>)."""
    resp = requests.get(
        f"https://api.ashbyhq.com/posting-api/job-board/{name}",
        params={"includeCompensation": "false"}, headers=HEADERS, timeout=TIMEOUT,
    )
    resp.raise_for_status()
    jobs = []
    for item in resp.json().get("jobs", []):
        jobs.append(
            Job(
                id=str(item.get("id", item.get("jobUrl", ""))),
                title=item.get("title", ""),
                company=_company_name(name),
                location=item.get("location", "") or "",
                url=item.get("jobUrl", ""),
                description=item.get("descriptionPlain") or clean_html(item.get("descriptionHtml", "")),
                source="ashby",
            )
        )
    return jobs


def fetch_mycareersfuture(query: str) -> list[Job]:
    """Singapore government job portal, keyword search. Token = the search phrase."""
    last_exc = None
    for _ in range(2):  # the portal is slow; retry once with a longer timeout
        try:
            resp = requests.get(
                "https://api.mycareersfuture.gov.sg/v2/jobs",
                params={"search": query, "limit": 50, "page": 0, "sortBy": "new_posting_date"},
                headers=HEADERS, timeout=60,
            )
            resp.raise_for_status()
            break
        except requests.RequestException as exc:
            last_exc = exc
    else:
        raise last_exc
    jobs = []
    for item in resp.json().get("results", []):
        meta = item.get("metadata") or {}
        jobs.append(
            Job(
                id=str(item.get("uuid", "")),
                title=item.get("title", ""),
                company=(item.get("postedCompany") or {}).get("name", "Unknown"),
                location="Singapore",
                url=meta.get("jobDetailsUrl", ""),
                description=clean_html(item.get("description", "")),
                source="mycareersfuture",
            )
        )
    return jobs


def fetch_adzuna(token: str) -> list[Job]:
    """Adzuna aggregator. Token = '<country code>:<search phrase>', e.g. 'gb:graduate software engineer'.
    Needs free ADZUNA_APP_ID and ADZUNA_APP_KEY (developer.adzuna.com)."""
    import os

    country, _, query = token.partition(":")
    app_id, app_key = os.environ.get("ADZUNA_APP_ID"), os.environ.get("ADZUNA_APP_KEY")
    if not app_id or not app_key:
        raise MissingKey("ADZUNA_APP_ID / ADZUNA_APP_KEY not set")
    resp = requests.get(
        f"https://api.adzuna.com/v1/api/jobs/{country.strip()}/search/1",
        params={"app_id": app_id, "app_key": app_key, "results_per_page": 50,
                "what": query.strip(), "sort_by": "date", "content-type": "application/json"},
        headers=HEADERS, timeout=TIMEOUT,
    )
    resp.raise_for_status()
    jobs = []
    for item in resp.json().get("results", []):
        jobs.append(
            Job(
                id=str(item.get("id", "")),
                title=item.get("title", ""),
                company=(item.get("company") or {}).get("display_name", "Unknown"),
                location=(item.get("location") or {}).get("display_name", ""),
                url=item.get("redirect_url", ""),
                description=clean_html(item.get("description", "")),
                source="adzuna",
            )
        )
    return jobs


def fetch_remotive(query: str) -> list[Job]:
    """Remotive remote-jobs API (remotive.com). Token = search phrase."""
    resp = requests.get("https://remotive.com/api/remote-jobs",
                        params={"search": query, "limit": 100}, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    jobs = []
    for item in resp.json().get("jobs", []):
        loc = item.get("candidate_required_location") or "Worldwide"
        jobs.append(Job(
            id=str(item.get("id", "")), title=item.get("title", ""),
            company=item.get("company_name", "Unknown"), location=f"Remote ({loc})",
            url=item.get("url", ""), description=clean_html(item.get("description", "")),
            source="remotive"))
    return jobs


def fetch_remoteok(tag: str) -> list[Job]:
    """RemoteOK public API (remoteok.com). Token = a tag such as 'python' or 'junior'."""
    resp = requests.get("https://remoteok.com/api", params={"tag": tag}, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    jobs = []
    for item in resp.json():
        if not isinstance(item, dict) or "position" not in item:  # first element is a legal notice
            continue
        loc = item.get("location") or "Worldwide"
        jobs.append(Job(
            id=str(item.get("id", "")), title=item.get("position", ""),
            company=item.get("company", "Unknown"), location=f"Remote ({loc})",
            url=item.get("url", ""), description=clean_html(item.get("description", "")),
            source="remoteok"))
    return jobs


# ---------- aggregators ----------

def fetch_arbeitnow(mode: str) -> list[Job]:
    """Arbeitnow (Germany/Austria/EU, English-friendly). Token: 'visa' = only visa-sponsorship jobs,
    'all' = everything. No key needed. Reads the first 3 pages (newest first)."""
    params = {"visa_sponsorship": "true"} if mode.strip().lower() == "visa" else {}
    jobs = []
    for page in range(1, 4):
        resp = requests.get("https://www.arbeitnow.com/api/job-board-api",
                            params=dict(params, page=page), headers=HEADERS, timeout=TIMEOUT)
        resp.raise_for_status()
        data = resp.json().get("data", [])
        for item in data:
            loc = item.get("location", "") or ""
            if item.get("remote"):
                loc = f"{loc} (Remote)".strip()
            jobs.append(Job(
                id=str(item.get("slug", item.get("url", ""))), title=item.get("title", ""),
                company=item.get("company_name", "Unknown"), location=loc,
                url=item.get("url", ""), description=clean_html(item.get("description", "")),
                source="arbeitnow"))
        if not data:
            break
    return jobs


def fetch_hn_hiring(_: str = "") -> list[Job]:
    """Hacker News monthly 'Ask HN: Who is hiring?' thread (startups worldwide). No key needed.
    Each top-level comment is usually 'Company | Role | Location | REMOTE/VISA | ...'."""
    search = requests.get("https://hn.algolia.com/api/v1/search_by_date",
                          params={"tags": "story,author_whoishiring", "query": "who is hiring", "hitsPerPage": 5},
                          headers=HEADERS, timeout=TIMEOUT)
    search.raise_for_status()
    hits = [h for h in search.json().get("hits", []) if "who is hiring" in (h.get("title") or "").lower()]
    if not hits:
        return []
    story_id = hits[0]["objectID"]
    thread = requests.get(f"https://hn.algolia.com/api/v1/items/{story_id}", headers=HEADERS, timeout=60)
    thread.raise_for_status()
    jobs = []
    for c in thread.json().get("children", []) or []:
        text = clean_html(c.get("text") or "")
        if not text:
            continue
        first = text.split("\n", 1)[0]
        parts = [p.strip() for p in first.split("|")]
        company = parts[0][:80] if parts else "Unknown"
        title = parts[1][:120] if len(parts) > 1 else first[:120]
        location = " | ".join(parts[2:])[:200] if len(parts) > 2 else first[:200]
        jobs.append(Job(
            id=str(c.get("id")), title=title, company=company, location=location,
            url=f"https://news.ycombinator.com/item?id={c.get('id')}", description=text,
            source="hn"))
    return jobs


def fetch_jooble(token: str) -> list[Job]:
    """Jooble aggregator (70+ countries incl. Hong Kong, Thailand, Norway).
    Token = '<location>:<keywords>', e.g. 'Hong Kong:graduate software engineer'. Needs JOOBLE_API_KEY.
    Free keys have a limited request quota, so keep this list short."""
    import os
    key = os.environ.get("JOOBLE_API_KEY")
    if not key:
        raise MissingKey("JOOBLE_API_KEY not set")
    location, _, keywords = token.partition(":")
    resp = requests.post(f"https://jooble.org/api/{key}",
                         json={"keywords": keywords.strip(), "location": location.strip()},
                         headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    jobs = []
    for item in resp.json().get("jobs", []):
        jobs.append(Job(
            id=str(item.get("id", item.get("link", ""))), title=item.get("title", ""),
            company=item.get("company") or "Unknown", location=item.get("location", "") or location.strip(),
            url=item.get("link", ""), description=clean_html(item.get("snippet", "")),
            source="jooble"))
    return jobs


# ---------- more company job-board systems (popular with European startups) ----------

def fetch_recruitee(company: str) -> list[Job]:
    """Recruitee boards: <company>.recruitee.com (common in the Netherlands)."""
    resp = requests.get(f"https://{company}.recruitee.com/api/offers/", headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    jobs = []
    for item in resp.json().get("offers", []):
        loc = item.get("location") or ", ".join(x for x in [item.get("city"), item.get("country")] if x)
        if item.get("remote"):
            loc = f"{loc} (Remote)".strip()
        jobs.append(Job(
            id=str(item.get("id")), title=item.get("title", ""), company=_company_name(company),
            location=loc or "", url=item.get("careers_url", ""),
            description=clean_html((item.get("description") or "") + " " + (item.get("requirements") or "")),
            source="recruitee"))
    return jobs


def fetch_personio(company: str) -> list[Job]:
    """Personio boards: <company>.jobs.personio.de (common in Germany/Austria). XML feed."""
    import xml.etree.ElementTree as ET
    resp = requests.get(f"https://{company}.jobs.personio.de/xml", headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    root = ET.fromstring(resp.content)
    jobs = []
    for pos in root.iter("position"):
        pid = (pos.findtext("id") or "").strip()
        desc = " ".join(clean_html(d.findtext("value") or "") for d in pos.iter("jobDescription"))
        jobs.append(Job(
            id=pid, title=(pos.findtext("name") or "").strip(), company=_company_name(company),
            location=(pos.findtext("office") or "").strip(),
            url=f"https://{company}.jobs.personio.de/job/{pid}", description=desc, source="personio"))
    return jobs


def fetch_workable(account: str) -> list[Job]:
    """Workable boards: apply.workable.com/<account>."""
    resp = requests.get(f"https://apply.workable.com/api/v1/widget/accounts/{account}",
                        params={"details": "true"}, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    jobs = []
    for item in resp.json().get("jobs", []):
        loc = ", ".join(x for x in [item.get("city"), item.get("country")] if x)
        if item.get("telecommuting"):
            loc = f"{loc} (Remote)".strip()
        jobs.append(Job(
            id=str(item.get("shortcode", item.get("url", ""))), title=item.get("title", ""),
            company=_company_name(account), location=loc, url=item.get("url", ""),
            description=clean_html(item.get("description", "")), source="workable"))
    return jobs


def fetch_teamtailor(company: str) -> list[Job]:
    """Teamtailor boards: <company>.teamtailor.com (common in the Nordics). RSS feed."""
    import xml.etree.ElementTree as ET
    resp = requests.get(f"https://{company}.teamtailor.com/jobs.rss", headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    root = ET.fromstring(resp.content)
    jobs = []
    for item in root.iter("item"):
        link = (item.findtext("link") or "").strip()
        locs = [el.text for el in item.iter() if el.tag.endswith("city") or el.tag.endswith("country")]
        jobs.append(Job(
            id=link or (item.findtext("guid") or ""), title=(item.findtext("title") or "").strip(),
            company=_company_name(company), location=", ".join(x for x in locs if x),
            url=link, description=clean_html(item.findtext("description") or ""), source="teamtailor"))
    return jobs


def fetch_all(boards: dict) -> tuple[list[Job], list[str]]:
    """Fetch every configured board. Returns (jobs, warnings); never raises on one bad board."""
    jobs: list[Job] = []
    warnings: list[str] = []
    fetchers = {
        "greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby,
        "mycareersfuture": fetch_mycareersfuture, "adzuna": fetch_adzuna,
        "remotive": fetch_remotive, "remoteok": fetch_remoteok,
        "arbeitnow": fetch_arbeitnow, "hn_hiring": fetch_hn_hiring, "jooble": fetch_jooble,
        "recruitee": fetch_recruitee, "personio": fetch_personio, "workable": fetch_workable,
        "teamtailor": fetch_teamtailor,
    }
    for source, tokens in (boards or {}).items():
        fetch = fetchers.get(source)
        if fetch is None:
            warnings.append(f"Unknown source '{source}' skipped")
            continue
        for token in tokens or []:
            try:
                jobs.extend(fetch(token))
            except MissingKey as exc:  # no key: skip the rest of this source with one note
                warnings.append(f"{source} skipped: {exc}")
                break
            except Exception as exc:  # network error, bad token, bad JSON...
                warnings.append(f"{source}/{token}: {type(exc).__name__}: {str(exc)[:160]}")
    return jobs, warnings

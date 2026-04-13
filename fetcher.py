"""
fetcher.py — Tier 1: fetch PM jobs from all 5 job boards.
Returns normalised job dicts, deduplicated, plus unique companies.
"""
import logging
import re
from datetime import datetime, timezone

import requests
from dateutil import parser as dateparser

logger = logging.getLogger(__name__)

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; JobFinder/1.0; +https://github.com/remote-job-finder)"}
TIMEOUT = 15

PM_TITLE_KEYWORDS = [
    "product manager", "product management", "head of product",
    "vp of product", "vp product", "director of product", "product lead",
    "group product manager", "senior product manager", "principal product manager",
    "chief product officer", "cpo",
]


def _is_pm_title(title: str) -> bool:
    if not title:
        return False
    lower = title.lower()
    return any(kw in lower for kw in PM_TITLE_KEYWORDS)


def _extract_domain(url: str) -> str:
    if not url:
        return ""
    try:
        m = re.search(r"https?://(?:www\.)?([^/?#\s]+)", url)
        return m.group(1) if m else ""
    except Exception:
        return ""


def _parse_date(date_str) -> str:
    if not date_str:
        return ""
    try:
        dt = dateparser.parse(str(date_str))
        if dt and dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat() if dt else ""
    except Exception:
        return ""


def _make_job(job_title="", company="", company_domain="", location_requirement="",
              timezone_info="", description="", job_url="", date_posted="", source=""):
    return {
        "job_title": job_title or "",
        "company": company or "",
        "company_domain": company_domain or "",  # scorer derives this at runtime
        "location_requirement": location_requirement or "",
        "timezone_info": timezone_info or "",
        "description": description or "",
        "job_url": job_url or "",
        "date_posted": date_posted or "",
        "source": source or "",
        "ats_direct": False,
    }


# ── Source fetchers ────────────────────────────────────────────────────────────

def fetch_remotive() -> list:
    jobs = []
    try:
        # Remotive's category filter is unreliable — fetch broadly and filter by title
        resp = requests.get(
            "https://remotive.com/api/remote-jobs?limit=200",
            headers=HEADERS, timeout=TIMEOUT
        )
        resp.raise_for_status()
        raw = resp.json().get("jobs", [])
        for j in raw:
            title = j.get("title") or ""
            if not _is_pm_title(title):
                continue
            jobs.append(_make_job(
                job_title=title,
                company=j.get("company_name"),
                location_requirement=j.get("candidate_required_location", ""),
                description=j.get("description", ""),
                job_url=j.get("url"),
                date_posted=_parse_date(j.get("publication_date")),
                source="Remotive",
            ))
        logger.info(f"Remotive: {len(jobs)} PM jobs (filtered from {len(raw)} total)")
    except Exception as e:
        logger.warning(f"Remotive fetch failed: {e}")
    return jobs


def fetch_jobicy() -> list:
    jobs = []
    try:
        resp = requests.get(
            "https://jobicy.com/api/v2/remote-jobs?count=50&tag=product+manager",
            headers=HEADERS, timeout=TIMEOUT
        )
        resp.raise_for_status()
        raw = resp.json().get("jobs", [])
        for j in raw:
            title = j.get("jobTitle") or ""
            if not _is_pm_title(title):
                continue
            jobs.append(_make_job(
                job_title=title,
                company=j.get("companyName"),
                location_requirement=j.get("jobGeo", ""),
                description=j.get("jobDescription", ""),
                job_url=j.get("url"),
                date_posted=_parse_date(j.get("pubDate")),
                source="Jobicy",
            ))
        logger.info(f"Jobicy: {len(jobs)} PM jobs (filtered from {len(raw)} total)")
    except Exception as e:
        logger.warning(f"Jobicy fetch failed: {e}")
    return jobs


def fetch_remoteok() -> list:
    jobs = []
    try:
        resp = requests.get("https://remoteok.com/api", headers=HEADERS, timeout=TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        raw = data[1:] if isinstance(data, list) and len(data) > 1 else []
        for j in raw:
            title = j.get("position", "")
            tags_lower = " ".join(str(t).lower() for t in j.get("tags", []))
            if not _is_pm_title(title) and not any(kw in tags_lower for kw in PM_TITLE_KEYWORDS):
                continue
            jobs.append(_make_job(
                job_title=title,
                company=j.get("company"),
                location_requirement=j.get("location", "Remote"),
                description=j.get("description", ""),
                job_url=j.get("url"),
                date_posted=_parse_date(j.get("date")),
                source="RemoteOK",
            ))
        logger.info(f"RemoteOK: {len(jobs)} PM jobs (filtered from {len(raw)} total)")
    except Exception as e:
        logger.warning(f"RemoteOK fetch failed: {e}")
    return jobs


def fetch_themuse() -> list:
    jobs = []
    try:
        resp = requests.get(
            "https://www.themuse.com/api/public/jobs?category=Product&page=1",
            headers=HEADERS, timeout=TIMEOUT
        )
        resp.raise_for_status()
        raw_results = resp.json().get("results", [])
        for j in raw_results:
            title = j.get("name") or ""
            # TheMuse category filter is unreliable — filter PM titles client-side
            if not _is_pm_title(title):
                continue
            locations = j.get("locations", [])
            loc = ", ".join(l.get("name", "") for l in locations) if locations else ""
            company_data = j.get("company", {})
            jobs.append(_make_job(
                job_title=title,
                company=company_data.get("name") if isinstance(company_data, dict) else "",
                location_requirement=loc,
                description=j.get("contents", ""),
                job_url=j.get("refs", {}).get("landing_page"),
                date_posted=_parse_date(j.get("publication_date")),
                source="TheMuse",
            ))
        logger.info(f"TheMuse: {len(jobs)} PM jobs (filtered from {len(raw_results)} total)")
    except Exception as e:
        logger.warning(f"TheMuse fetch failed: {e}")
    return jobs


def fetch_arbeitnow() -> list:
    jobs = []
    try:
        resp = requests.get(
            "https://arbeitnow.com/api/job-board-api",
            headers=HEADERS, timeout=TIMEOUT
        )
        resp.raise_for_status()
        raw = resp.json().get("data", [])
        for j in raw:
            title = j.get("title", "")
            if not _is_pm_title(title):
                continue
            jobs.append(_make_job(
                job_title=title,
                company=j.get("company_name"),
                location_requirement=j.get("location", ""),
                description=j.get("description", ""),
                job_url=j.get("url"),
                date_posted=_parse_date(j.get("created_at")),
                source="Arbeitnow",
            ))
        logger.info(f"Arbeitnow: {len(jobs)} PM jobs (filtered from {len(raw)} total)")
    except Exception as e:
        logger.warning(f"Arbeitnow fetch failed: {e}")
    return jobs


# ── Dedup + company extraction ─────────────────────────────────────────────────

def _norm_str(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower().strip())


def deduplicate(jobs: list) -> tuple:
    seen_urls = set()
    seen_tc = set()
    unique, dupes = [], []
    for job in jobs:
        url = (job.get("job_url") or "").strip().lower()
        tc = f"{_norm_str(job.get('job_title'))}|{_norm_str(job.get('company'))}"

        if (url and url in seen_urls) or (tc != "|" and tc in seen_tc):
            dupes.append({**job, "exclusion_reason": "duplicate"})
            continue

        if url:
            seen_urls.add(url)
        if tc != "|":
            seen_tc.add(tc)
        unique.append(job)

    return unique, dupes


def extract_companies(jobs: list) -> dict:
    """Returns {company_name: domain} for all unique companies."""
    companies = {}
    for job in jobs:
        name = (job.get("company") or "").strip()
        if name and name not in companies:
            companies[name] = job.get("company_domain") or ""
    return companies


# ── Public entry point ─────────────────────────────────────────────────────────

def fetch_all() -> tuple:
    """Fetch all 5 sources. Returns (unique_jobs, dupe_jobs, companies_dict)."""
    raw = []
    raw.extend(fetch_remotive())
    raw.extend(fetch_jobicy())
    raw.extend(fetch_remoteok())
    raw.extend(fetch_themuse())
    raw.extend(fetch_arbeitnow())

    logger.info(f"Total raw jobs before dedup: {len(raw)}")
    unique, dupes = deduplicate(raw)
    logger.info(f"After dedup: {len(unique)} unique, {len(dupes)} duplicates removed")

    companies = extract_companies(unique)
    logger.info(f"Unique companies extracted: {len(companies)}")

    return unique, dupes, companies

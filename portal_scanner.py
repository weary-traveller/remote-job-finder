"""
portal_scanner.py — Tier 2: automated ATS portal discovery.

A. Slug-based direct probing   (zero SerpApi cost)
B. Weekly SerpApi bulk discovery (1 call/week = 4/month)

Supports: Greenhouse, Lever, Ashby
"""
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Optional

import requests

from cache import get_cached, set_cached

logger = logging.getLogger(__name__)

PROBE_TIMEOUT = 8
MAX_COMPANY_WORKERS = 15
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; JobFinder/1.0)"}
SEARCHAPI_BASE = "https://www.searchapi.io/api/v1/search"

PM_TITLE_KEYWORDS = [
    "product manager", "product management", "head of product",
    "vp of product", "vp product", "director of product", "product lead",
    "group product manager", "senior product manager", "principal product manager",
    "chief product officer", "cpo",
]

COMMON_SUFFIXES = {
    "inc", "ltd", "co", "corp", "corporation", "hq", "technologies", "technology",
    "labs", "ai", "io", "llc", "plc", "gmbh", "sas", "bv", "limited", "group",
}


@dataclass
class ATSResult:
    company: str
    ats_type: str
    slug: str
    url: str


# ── Slug generation ────────────────────────────────────────────────────────────

def generate_slugs(company_name: str) -> list:
    """Generate candidate ATS slugs from a company name."""
    def to_slug(text):
        text = re.sub(r"[^\w\s-]", "", text.lower().strip())
        return re.sub(r"\s+", "-", text).strip("-")

    base = to_slug(company_name)
    slugs = [base] if base else []

    # Progressively strip common suffixes
    parts = base.split("-")
    while len(parts) > 1 and parts[-1] in COMMON_SUFFIXES:
        parts = parts[:-1]
        candidate = "-".join(parts)
        if candidate and candidate not in slugs:
            slugs.append(candidate)

    # Also try stripping ALL suffix words from original
    words = company_name.lower().split()
    clean = [re.sub(r"[^\w]", "", w) for w in words if re.sub(r"[^\w]", "", w) not in COMMON_SUFFIXES]
    if clean:
        no_suffix = "-".join(clean)
        if no_suffix and no_suffix not in slugs:
            slugs.append(no_suffix)

    return [s for s in slugs if s]


def _normalise_company(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower().strip())


# ── ATS probe functions ────────────────────────────────────────────────────────

def _probe_greenhouse(slug: str) -> tuple:
    try:
        url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
        resp = requests.get(url, headers=HEADERS, timeout=PROBE_TIMEOUT)
        if resp.status_code == 200:
            data = resp.json()
            if "jobs" in data:
                return "Greenhouse", url, data.get("jobs", [])
    except Exception:
        pass
    return None, None, None


def _probe_lever(slug: str) -> tuple:
    try:
        url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
        resp = requests.get(url, headers=HEADERS, timeout=PROBE_TIMEOUT)
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, list) and len(data) > 0:
                return "Lever", url, data
    except Exception:
        pass
    return None, None, None


def _probe_ashby(slug: str) -> tuple:
    try:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
        resp = requests.get(url, headers=HEADERS, timeout=PROBE_TIMEOUT)
        if resp.status_code == 200:
            data = resp.json()
            if "jobs" in data:
                return "Ashby", url, data.get("jobs", [])
    except Exception:
        pass
    return None, None, None


# ── Job normalisation ──────────────────────────────────────────────────────────

def _is_pm_job(title: str) -> bool:
    if not title:
        return False
    lower = title.lower()
    return any(kw in lower for kw in PM_TITLE_KEYWORDS)


def _norm_greenhouse(jobs_data: list, company: str, slug: str) -> list:
    results = []
    for j in (jobs_data or []):
        title = j.get("title", "")
        if not _is_pm_job(title):
            continue
        loc = j.get("location", {})
        loc_str = loc.get("name", "Remote") if isinstance(loc, dict) else str(loc or "Remote")
        results.append({
            "job_title": title,
            "company": company,
            "company_domain": "",
            "location_requirement": loc_str,
            "timezone_info": "",
            "description": "",
            "job_url": j.get("absolute_url", ""),
            "date_posted": "",
            "source": "ATS:Greenhouse",
            "ats_direct": True,
            "ats_type": "Greenhouse",
            "ats_slug": slug,
        })
    return results


def _norm_lever(jobs_data: list, company: str, slug: str) -> list:
    results = []
    for j in (jobs_data or []):
        title = j.get("text", "")
        if not _is_pm_job(title):
            continue
        cats = j.get("categories", {})
        loc = cats.get("location", "Remote") if isinstance(cats, dict) else "Remote"
        results.append({
            "job_title": title,
            "company": company,
            "company_domain": "",
            "location_requirement": loc,
            "timezone_info": "",
            "description": j.get("descriptionPlain", ""),
            "job_url": j.get("hostedUrl", ""),
            "date_posted": "",
            "source": "ATS:Lever",
            "ats_direct": True,
            "ats_type": "Lever",
            "ats_slug": slug,
        })
    return results


def _norm_ashby(jobs_data: list, company: str, slug: str) -> list:
    results = []
    for j in (jobs_data or []):
        title = j.get("title", "")
        if not _is_pm_job(title):
            continue
        results.append({
            "job_title": title,
            "company": company,
            "company_domain": "",
            "location_requirement": j.get("location", "Remote"),
            "timezone_info": "",
            "description": "",
            "job_url": j.get("jobUrl", ""),
            "date_posted": "",
            "source": "ATS:Ashby",
            "ats_direct": True,
            "ats_type": "Ashby",
            "ats_slug": slug,
        })
    return results


def _normalise_jobs(ats_type: str, jobs_data: list, company: str, slug: str) -> list:
    if ats_type == "Greenhouse":
        return _norm_greenhouse(jobs_data, company, slug)
    elif ats_type == "Lever":
        return _norm_lever(jobs_data, company, slug)
    else:
        return _norm_ashby(jobs_data, company, slug)


# ── Single-company probe ───────────────────────────────────────────────────────

def probe_company(company_name: str) -> tuple:
    """Probe a company for ATS portals. Returns (ATSResult|None, jobs list)."""
    norm = _normalise_company(company_name)
    cache_key = f"ats_probe:{norm}"

    cached = get_cached(cache_key)
    if cached is not None:
        if not cached.get("found", False):
            return None, []
        ats_type = cached["ats_type"]
        slug = cached["slug"]
        url = cached["url"]
        result = ATSResult(company=company_name, ats_type=ats_type, slug=slug, url=url)
        job_cache_key = f"ats_jobs:{slug}"
        cached_jobs = get_cached(job_cache_key)
        if cached_jobs is not None:
            return result, cached_jobs
        # Cache has ATS info but jobs expired — re-fetch
        return result, _fetch_ats_jobs(ats_type, slug, company_name)

    slugs = generate_slugs(company_name)

    for slug in slugs:
        found_type, found_url, found_raw = _probe_slug_parallel(slug)
        if found_type:
            set_cached(cache_key, {
                "found": True, "ats_type": found_type,
                "slug": slug, "url": found_url,
            }, ttl_hours=7 * 24)

            jobs = _normalise_jobs(found_type, found_raw, company_name, slug)
            set_cached(f"ats_jobs:{slug}", jobs, ttl_hours=6)

            return ATSResult(company=company_name, ats_type=found_type, slug=slug, url=found_url), jobs

    set_cached(cache_key, {"found": False}, ttl_hours=7 * 24)
    return None, []


def _probe_slug_parallel(slug: str) -> tuple:
    """Probe all 3 ATS endpoints in parallel for a slug. Returns first hit."""
    probers = [_probe_greenhouse, _probe_lever, _probe_ashby]
    with ThreadPoolExecutor(max_workers=3) as ex:
        futures = {ex.submit(fn, slug): fn for fn in probers}
        for future in as_completed(futures):
            try:
                ats_type, url, raw = future.result()
                if ats_type is not None:
                    return ats_type, url, raw
            except Exception:
                pass
    return None, None, None


def _fetch_ats_jobs(ats_type: str, slug: str, company: str) -> list:
    """Fetch and cache fresh jobs for a known ATS."""
    try:
        if ats_type == "Greenhouse":
            _, _, raw = _probe_greenhouse(slug)
        elif ats_type == "Lever":
            _, _, raw = _probe_lever(slug)
        else:
            _, _, raw = _probe_ashby(slug)
        jobs = _normalise_jobs(ats_type, raw or [], company, slug)
        set_cached(f"ats_jobs:{slug}", jobs, ttl_hours=6)
        return jobs
    except Exception as e:
        logger.warning(f"Failed to re-fetch {ats_type} jobs for {slug}: {e}")
        return []


# ── Bulk company scan ──────────────────────────────────────────────────────────

def scan_all(companies: list) -> tuple:
    """Probe all companies. Returns (found_portals, all_jobs, stats_dict)."""
    all_jobs = []
    found_portals = []
    not_found = 0
    type_counts = {"Greenhouse": 0, "Lever": 0, "Ashby": 0}

    logger.info(f"ATS scan: probing {len(companies)} companies (max {MAX_COMPANY_WORKERS} concurrent)")

    with ThreadPoolExecutor(max_workers=MAX_COMPANY_WORKERS) as executor:
        future_to_co = {executor.submit(probe_company, co): co for co in companies}
        for future in as_completed(future_to_co):
            company = future_to_co[future]
            try:
                result, jobs = future.result()
                if result:
                    found_portals.append(result)
                    all_jobs.extend(jobs)
                    type_counts[result.ats_type] = type_counts.get(result.ats_type, 0) + 1
                    logger.info(f"  ATS found: {company} → {result.ats_type}/{result.slug} ({len(jobs)} PM jobs)")
                else:
                    not_found += 1
            except Exception as e:
                logger.warning(f"  ATS probe error for {company}: {e}")
                not_found += 1

    stats = {
        "probed": len(companies),
        "found": len(found_portals),
        "not_found": not_found,
        "greenhouse": type_counts["Greenhouse"],
        "lever": type_counts["Lever"],
        "ashby": type_counts["Ashby"],
        "jobs": len(all_jobs),
    }
    logger.info(
        f"ATS scan complete — found: {stats['found']} "
        f"({stats['greenhouse']} GH / {stats['lever']} LV / {stats['ashby']} AB), "
        f"not found: {not_found}, PM jobs: {len(all_jobs)}"
    )
    return found_portals, all_jobs, stats


# ── Weekly SerpApi bulk discovery ─────────────────────────────────────────────

def _extract_ats_from_url(url: str) -> tuple:
    if "boards.greenhouse.io" in url:
        m = re.search(r"boards\.greenhouse\.io/([^/?#\s]+)", url)
        return ("Greenhouse", m.group(1)) if m else (None, None)
    if "jobs.lever.co" in url:
        m = re.search(r"jobs\.lever\.co/([^/?#\s]+)", url)
        return ("Lever", m.group(1)) if m else (None, None)
    if "jobs.ashbyhq.com" in url:
        m = re.search(r"jobs\.ashbyhq\.com/([^/?#\s]+)", url)
        return ("Ashby", m.group(1)) if m else (None, None)
    return None, None


def run_weekly_discovery(serpapi_key: str) -> tuple:
    """
    Weekly SerpApi bulk discovery. Uses 1 call/week = 4/month.
    Returns (jobs, new_company_count, ran_today).
    """
    cache_key = "serpapi_ats_discovery"
    cached = get_cached(cache_key)

    if cached is not None:
        logger.info("[SERPAPI CACHE] ats_discovery: weekly ATS discovery (cached — skipping)")
        return [], 0, False

    if not serpapi_key:
        logger.warning("SERPAPI_KEY not set — skipping weekly ATS discovery")
        return [], 0, False

    logger.info('[SERPAPI LIVE] ats_discovery: "product manager" remote site:greenhouse/lever/ashby')

    try:
        resp = requests.get(SEARCHAPI_BASE, params={
            "engine": "google",
            "q": (
                '"product manager" remote '
                '(site:boards.greenhouse.io OR site:jobs.lever.co OR site:jobs.ashbyhq.com)'
            ),
            "num": 50,
        }, headers={"Authorization": f"Bearer {serpapi_key}"}, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        set_cached(cache_key, data, ttl_hours=7 * 24)
    except Exception as e:
        logger.warning(f"SerpApi weekly discovery failed: {e}")
        return [], 0, True

    # Parse discovered slugs
    discovered = {}
    for result in data.get("organic_results", []):
        url = result.get("link", "")
        ats_type, slug = _extract_ats_from_url(url)
        if ats_type and slug and slug not in discovered:
            discovered[slug] = ats_type

    logger.info(f"SerpApi discovery: found {len(discovered)} ATS slugs")

    all_jobs = []
    new_count = 0

    for slug, ats_type in discovered.items():
        job_cache_key = f"ats_jobs:{slug}"
        cached_jobs = get_cached(job_cache_key)
        if cached_jobs is not None:
            all_jobs.extend(cached_jobs)
            continue

        new_count += 1
        company_name = slug.replace("-", " ").title()
        jobs = _fetch_ats_jobs(ats_type, slug, company_name)
        if jobs:
            all_jobs.extend(jobs)
            logger.info(f"  Discovery: {slug} ({ats_type}) → {len(jobs)} PM jobs")

    return all_jobs, new_count, True

"""
scorer.py — Quality scoring (0–10) for each job listing.

Signals:
  +3  ats_direct
  +2  2+ Tier-1 sources
  +1  company domain resolves
  +2  Google Jobs SerpApi match
  +2  LinkedIn Jobs SerpApi match
  +1  description ≥ 300 chars

Run standalone: python scorer.py --test
"""
import logging
import os
import random
import re
import sys
import time

import requests

from cache import get_cached, set_cached

logger = logging.getLogger(__name__)

SEARCHAPI_BASE = "https://www.searchapi.io/api/v1/search"
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)

# Module-level call counters
_live_calls = 0
_cache_hits = 0


def get_serpapi_stats() -> tuple:
    return _live_calls, _cache_hits


# ── SerpApi fetch ──────────────────────────────────────────────────────────────

def fetch_serpapi_results(serpapi_key: str, skip_scoring: bool = False) -> dict:
    """
    Fetch Google Jobs + LinkedIn Jobs results once per day.
    Returns {"google_jobs": [...], "linkedin_jobs": [...]}.
    """
    global _live_calls, _cache_hits

    if skip_scoring or not serpapi_key:
        logger.info("Skipping SerpApi scoring calls (no key or --skip-scoring flag)")
        # _skip_scrape tells score_job to skip the LinkedIn public fallback too
        return {"google_jobs": [], "linkedin_jobs": [], "_skip_scrape": True}

    results = {}

    # Google Jobs
    gj_key = "serpapi_google_jobs"
    cached_gj = get_cached(gj_key)
    if cached_gj is not None:
        logger.info("[SERPAPI CACHE] google_jobs: product manager remote")
        _cache_hits += 1
        results["google_jobs"] = cached_gj
    else:
        try:
            logger.info("[SERPAPI LIVE] google_jobs: product manager remote")
            _live_calls += 1
            resp = requests.get(SEARCHAPI_BASE, params={
                "engine": "google_jobs",
                "q": "product manager remote",
            }, headers={"Authorization": f"Bearer {serpapi_key}"}, timeout=30)
            resp.raise_for_status()
            data = resp.json()
            gj_results = data.get("jobs", [])
            set_cached(gj_key, gj_results, ttl_hours=24)
            results["google_jobs"] = gj_results
        except Exception as e:
            logger.warning(f"Google Jobs SerpApi call failed: {e}")
            results["google_jobs"] = []

    # LinkedIn Jobs
    li_key = "serpapi_linkedin_jobs"
    cached_li = get_cached(li_key)
    if cached_li is not None:
        logger.info("[SERPAPI CACHE] linkedin_jobs: product manager remote")
        _cache_hits += 1
        results["linkedin_jobs"] = cached_li
    else:
        try:
            logger.info("[SERPAPI LIVE] linkedin_jobs: product manager remote")
            _live_calls += 1
            resp = requests.get(SEARCHAPI_BASE, params={
                "engine": "google_jobs",
                "q": "product manager remote site:linkedin.com/jobs",
            }, headers={"Authorization": f"Bearer {serpapi_key}"}, timeout=30)
            resp.raise_for_status()
            data = resp.json()
            li_results = data.get("jobs", [])
            set_cached(li_key, li_results, ttl_hours=24)
            results["linkedin_jobs"] = li_results
        except Exception as e:
            logger.warning(f"LinkedIn Jobs SerpApi call failed: {e}")
            results["linkedin_jobs"] = []

    return results


# ── Matching helpers ───────────────────────────────────────────────────────────

_STOP_WORDS = {"the", "a", "an", "and", "or", "of", "in", "at", "to", "for", "on", "with", "is"}


def _sig_words(text: str) -> set:
    return {w.lower() for w in re.findall(r"\w+", text or "")
            if w.lower() not in _STOP_WORDS and len(w) > 2}


def _matches_result_list(job: dict, result_list: list) -> bool:
    company = (job.get("company") or "").lower().strip()
    title_words = _sig_words(job.get("job_title") or "")

    for r in result_list:
        r_company = (r.get("company_name") or r.get("company") or "").lower().strip()
        r_title = r.get("title") or r.get("job_title") or ""

        if company and r_company and (company in r_company or r_company in company):
            if title_words & _sig_words(r_title):
                return True
    return False


# ── Domain resolution + check ──────────────────────────────────────────────────

def _check_domain(domain: str) -> bool:
    if not domain:
        return False
    try:
        resp = requests.head(f"https://{domain}", timeout=5, allow_redirects=True)
        return resp.status_code < 500
    except Exception:
        try:
            resp = requests.head(f"http://{domain}", timeout=5, allow_redirects=True)
            return resp.status_code < 500
        except Exception:
            return False


def _derive_domain(company_name: str, ats_slug: str = "") -> str:
    """
    Derive the most likely company domain from name/slug.
    Tries common TLDs in order; returns first that resolves, or "".
    Results are cached so each company is only probed once.
    """
    import re as _re

    # Normalise: lowercase, strip punctuation, collapse spaces
    slug = _re.sub(r"[^\w]", "", (ats_slug or company_name).lower().strip())
    if not slug:
        return ""

    cache_key = f"domain_derive:{slug}"
    cached = get_cached(cache_key)
    if cached is not None:
        return cached

    candidates = [
        f"{slug}.com",
        f"{slug}.io",
        f"{slug}.co",
        f"{slug}.ai",
        f"{slug}.app",
        f"{slug}.so",
    ]

    for domain in candidates:
        if _check_domain(domain):
            set_cached(cache_key, domain, ttl_hours=7 * 24)
            return domain

    set_cached(cache_key, "", ttl_hours=7 * 24)
    return ""


# ── LinkedIn public scrape (best effort, fallback) ─────────────────────────────

def _scrape_linkedin_public(job: dict) -> bool:
    """Anonymous LinkedIn public job search. Best effort — any failure is silently skipped."""
    try:
        time.sleep(random.uniform(2, 3))
        params = {
            "keywords": f"{job.get('job_title', '')} {job.get('company', '')}",
            "f_WT": "2",
            "f_TPR": "r2592000",
        }
        resp = requests.get(
            "https://www.linkedin.com/jobs/search/",
            params=params,
            headers={"User-Agent": _BROWSER_UA},
            timeout=10,
        )
        if resp.status_code == 200:
            body = resp.text.lower()
            company_lower = (job.get("company") or "").lower()
            if company_lower and company_lower in body:
                return True
    except Exception:
        pass
    return False


# ── Scoring ────────────────────────────────────────────────────────────────────

def score_job(job: dict, serpapi_results: dict, skip_domain_check: bool = False) -> tuple:
    """Score a single job. Returns (score: int, signals: dict)."""
    score = 0
    signals = {}

    # +3 ats_direct
    if job.get("ats_direct", False):
        score += 3
        signals["ats_direct"] = True
    else:
        signals["ats_direct"] = False

    # +2 found on 2+ Tier-1 sources
    try:
        source = job.get("source") or ""
        tier1_sources = [s.strip() for s in source.split("|") if s.strip() and not s.strip().startswith("ATS:")]
        if len(tier1_sources) >= 2:
            score += 2
            signals["multi_source"] = True
        else:
            signals["multi_source"] = False
    except Exception as e:
        logger.warning(f"Source count check failed: {e}")
        signals["multi_source"] = False

    # +1 domain resolves
    if skip_domain_check:
        signals["domain_verified"] = None
    else:
        try:
            domain = job.get("company_domain") or ""
            ats_slug = job.get("ats_slug") or ""
            company = job.get("company") or ""

            # Derive domain from company name/slug if not already known
            # or if it's a job board domain (remotive.com, jobicy.com, etc.)
            job_board_domains = {
                "remotive.com", "jobicy.com", "remoteok.com",
                "themuse.com", "arbeitnow.com",
                "boards.greenhouse.io", "api.lever.co", "api.ashbyhq.com",
            }
            if not domain or domain in job_board_domains:
                domain = _derive_domain(company, ats_slug)

            if domain:
                domain_cache_key = f"domain:{domain}"
                cached_domain = get_cached(domain_cache_key)
                if cached_domain is not None:
                    domain_ok = cached_domain
                else:
                    domain_ok = _check_domain(domain)
                    set_cached(domain_cache_key, domain_ok, ttl_hours=7 * 24)
                if domain_ok:
                    score += 1
                signals["domain_verified"] = domain_ok
            else:
                signals["domain_verified"] = False
        except Exception as e:
            logger.warning(f"Domain check failed for {job.get('company')}: {e}")
            signals["domain_verified"] = None

    # +2 Google Jobs match
    try:
        gj = serpapi_results.get("google_jobs", [])
        if gj:
            matched = _matches_result_list(job, gj)
            if matched:
                score += 2
            signals["google_jobs_match"] = matched
        else:
            signals["google_jobs_match"] = None
    except Exception as e:
        logger.warning(f"Google Jobs match failed: {e}")
        signals["google_jobs_match"] = None

    # +2 LinkedIn match (SerpApi first, then public scrape as fallback)
    try:
        li = serpapi_results.get("linkedin_jobs", [])
        skip_scrape = serpapi_results.get("_skip_scrape", False)
        if li:
            matched = _matches_result_list(job, li)
            if matched:
                score += 2
            signals["linkedin_match"] = matched
        elif not skip_scrape:
            # Fallback: anonymous public scrape when SerpApi LinkedIn is unavailable
            matched = _scrape_linkedin_public(job)
            if matched:
                score += 2
            signals["linkedin_match"] = matched if matched else None
        else:
            signals["linkedin_match"] = None
    except Exception as e:
        logger.warning(f"LinkedIn match failed: {e}")
        signals["linkedin_match"] = None

    # +1 description ≥ 300 chars
    try:
        desc = str(job.get("description") or "").strip()
        long_enough = len(desc) >= 300
        if long_enough:
            score += 1
        signals["long_description"] = long_enough
    except Exception as e:
        logger.warning(f"Description length check failed: {e}")
        signals["long_description"] = False

    return min(score, 10), signals


def get_score_label(score: int) -> str:
    if score >= 8:
        return "High Confidence"
    if score >= 5:
        return "Medium Confidence"
    if score >= 3:
        return "Low Confidence"
    return "Unverified"


def score_all_jobs(jobs: list, serpapi_results: dict, skip_domain_check: bool = False) -> list:
    """Score all jobs. Returns jobs with scoring fields added."""
    scored = []
    for job in jobs:
        try:
            sc, signals = score_job(job, serpapi_results, skip_domain_check)
            job = dict(job)
            job["quality_score"] = sc
            job["score_label"] = get_score_label(sc)
            job["domain_verified"] = signals.get("domain_verified")
            job["google_jobs_match"] = signals.get("google_jobs_match")
            job["linkedin_match"] = signals.get("linkedin_match")
        except Exception as e:
            logger.warning(f"Scoring failed for {job.get('job_title')} @ {job.get('company')}: {e}")
            job = dict(job)
            job["quality_score"] = 0
            job["score_label"] = "Unverified"
            job["domain_verified"] = None
            job["google_jobs_match"] = None
            job["linkedin_match"] = None
        scored.append(job)
    return scored


# ── Standalone test ────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Test scorer in isolation")
    parser.add_argument("--test", action="store_true", required=True)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s", stream=sys.stdout)

    from cache import load_cache, save_cache
    load_cache()

    mock_jobs = [
        {
            "job_title": "Senior Product Manager",
            "company": "Stripe",
            "company_domain": "stripe.com",
            "location_requirement": "Remote",
            "timezone_info": "",
            "description": "We are looking for a Senior Product Manager to join our payments platform team. "
                           "You will own the roadmap, work with engineering and design, and drive impact. " * 5,
            "job_url": "https://stripe.com/jobs/listing/pm-123",
            "date_posted": "2026-04-10T00:00:00+00:00",
            "source": "Remotive | Jobicy",
            "ats_direct": False,
        },
        {
            "job_title": "Product Manager, Growth",
            "company": "Notion",
            "company_domain": "notion.so",
            "location_requirement": "Worldwide",
            "timezone_info": "",
            "description": "Join Notion's growth team to drive user acquisition.",
            "job_url": "https://boards.greenhouse.io/notion/jobs/456",
            "date_posted": "2026-04-12T00:00:00+00:00",
            "source": "ATS:Greenhouse",
            "ats_direct": True,
        },
        {
            "job_title": "Head of Product",
            "company": "US-Only Startup",
            "company_domain": "",
            "location_requirement": "US only, EST",
            "timezone_info": "EST",
            "description": "Leading our PM team in Eastern Time.",
            "job_url": "https://example.com/jobs/head-pm",
            "date_posted": "2026-03-01T00:00:00+00:00",
            "source": "TheMuse",
            "ats_direct": False,
        },
    ]

    serpapi_key = os.environ.get("SERPAPI_KEY", "")
    print(f"SERPAPI_KEY present: {bool(serpapi_key)}")
    print(f"\nTesting {len(mock_jobs)} mock jobs (domain check enabled):")
    print("-" * 70)

    serpapi_results = {"google_jobs": [], "linkedin_jobs": []}

    for job in mock_jobs:
        sc, signals = score_job(job, serpapi_results, skip_domain_check=False)
        label = get_score_label(sc)
        print(f"\n  Job:     {job['job_title']} @ {job['company']}")
        print(f"  Score:   {sc}/10  →  {label}")
        print(f"  Signals: {signals}")

    save_cache()
    print("\nScorer test complete.")

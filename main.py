#!/usr/bin/env python3
"""
main.py — Remote PM Job Finder orchestrator.
Phases: fetch boards → probe ATS → merge → filter → score → export

Flags:
  --dry-run       Fetch boards only. No ATS, no scoring, no Excel.
  --skip-ats      Skip Tier 2 ATS probing (Tier 1 only).
  --skip-scoring  Skip all SerpApi scoring calls.
"""
import argparse
import logging
import os
import re
import sys
from datetime import datetime, timezone

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)

# Load .env file if present (local dev only — never committed)
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


# ── Merge helpers ──────────────────────────────────────────────────────────────

def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower().strip())


def merge_jobs(board_jobs: list, ats_jobs: list) -> list:
    """
    Combine board and ATS jobs. Prefer ATS version on conflict.
    Merge sources when the same job appears in both tiers.
    """
    all_jobs: list = []
    url_idx: dict = {}   # lowercase url → index in all_jobs
    tc_idx: dict = {}    # "title|company" → index in all_jobs

    def _norm_tc(job):
        return f"{_norm(job.get('job_title'))}|{_norm(job.get('company'))}"

    def _find(job) -> int:
        url = (job.get("job_url") or "").strip().lower()
        tc = _norm_tc(job)
        if url and url in url_idx:
            return url_idx[url]
        if tc != "|" and tc in tc_idx:
            return tc_idx[tc]
        return -1

    def _merge_sources(existing_src: str, new_src: str) -> str:
        parts = {s.strip() for s in (existing_src or "").split("|") if s.strip()}
        for s in (new_src or "").split("|"):
            if s.strip():
                parts.add(s.strip())
        return " | ".join(sorted(parts))

    def _add(job: dict, prefer: bool = False):
        idx = _find(job)
        if idx >= 0:
            existing = all_jobs[idx]
            merged_src = _merge_sources(existing.get("source"), job.get("source"))
            if prefer or job.get("ats_direct"):
                all_jobs[idx] = dict(job)
                all_jobs[idx]["source"] = merged_src
            else:
                existing["source"] = merged_src
            return

        job_copy = dict(job)
        new_idx = len(all_jobs)
        all_jobs.append(job_copy)

        url = (job.get("job_url") or "").strip().lower()
        tc = _norm_tc(job)
        if url:
            url_idx[url] = new_idx
        if tc != "|":
            tc_idx[tc] = new_idx

    for job in board_jobs:
        _add(job, prefer=False)
    for job in ats_jobs:
        _add(job, prefer=True)

    logger.info(f"Merge: {len(board_jobs)} board + {len(ats_jobs)} ATS → {len(all_jobs)} unique")
    return all_jobs


# ── Summary printer ────────────────────────────────────────────────────────────

def print_summary(
    date_str, board_jobs_count, companies_count, ats_stats,
    serpapi_weekly_ran, new_discovery_count,
    raw_total, ats_jobs_count, after_dedup,
    after_filters, excluded_count, filter_breakdown,
    score_counts, ats_direct_final,
    serpapi_live, serpapi_cached, serpapi_key_available,
):
    est_monthly = serpapi_live * 30
    budget_ok = est_monthly <= 90

    print("\n=== Job Finder Summary ===")
    print(f"Date: {date_str} SGT")
    print()
    print("--- Sources ---")
    print("Job boards fetched: Remotive, Jobicy, Remoteok, TheMuse, Arbeitnow")
    print(f"Companies extracted from boards: {companies_count}")
    print(f"ATS portals probed: {ats_stats.get('probed', 0)} companies")
    print(
        f"ATS portals found: {ats_stats.get('found', 0)} "
        f"({ats_stats.get('greenhouse', 0)} Greenhouse, "
        f"{ats_stats.get('lever', 0)} Lever, "
        f"{ats_stats.get('ashby', 0)} Ashby)"
    )
    print(f"ATS portals not found: {ats_stats.get('not_found', 0)} (cached, won't retry for 7d)")
    print(f"ATS jobs fetched: {ats_jobs_count}")
    print(f"SerpApi weekly discovery: {'ran today' if serpapi_weekly_ran else 'skipped (cached)'}")
    print(f"New companies via SerpApi discovery: {new_discovery_count}")
    print()
    print("--- Pipeline ---")
    print(f"Raw total: {raw_total} ({board_jobs_count} boards, {ats_jobs_count} ATS)")
    print(f"After dedup: {after_dedup}")
    print(f"After filters: {after_filters} included, {excluded_count} excluded")
    bd = filter_breakdown
    print(
        f"Excluded breakdown: "
        f"too old={bd.get('too old', 0)} "
        f"crypto={bd.get('crypto/web3', 0)} "
        f"timezone={bd.get('timezone mismatch', 0)} "
        f"missing={bd.get('missing data', 0)} "
        f"short={bd.get('short description', 0)} "
        f"dupes={bd.get('duplicate', 0)}"
    )
    print()
    print("--- Scores ---")
    print(
        f"High={score_counts.get('High Confidence', 0)} "
        f"Medium={score_counts.get('Medium Confidence', 0)} "
        f"Low={score_counts.get('Low Confidence', 0)} "
        f"Unverified={score_counts.get('Unverified', 0)}"
    )
    print(f"ATS direct jobs in final output: {ats_direct_final}")
    print()
    print("--- SerpApi Budget ---")
    if not serpapi_key_available:
        print("SERPAPI_KEY not set — all SerpApi calls skipped")
    else:
        calls_remaining = max(0, 100 - est_monthly)
        print(f"Live calls this run: {serpapi_live}")
        print(f"Cache hits this run: {serpapi_cached}")
        print(f"Estimated monthly calls: {est_monthly}")
        print(f"Budget warning: {'NO' if budget_ok else 'YES'}")
        print(
            f"SerpApi: {serpapi_live} live calls this run, "
            f"{serpapi_cached} cache hits, "
            f"{calls_remaining} calls remaining "
            f"(est. monthly: {est_monthly})"
        )
        if not budget_ok:
            logger.warning(
                f"BUDGET WARNING: estimated {est_monthly} SerpApi calls/month exceeds 90-call threshold!"
            )
    print("===========================\n")


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Remote PM Job Finder for Singapore-based job seekers")
    parser.add_argument("--dry-run", action="store_true",
                        help="Fetch job boards only. Skip ATS, scoring, and Excel output.")
    parser.add_argument("--skip-ats", action="store_true",
                        help="Skip Tier 2 ATS portal probing.")
    parser.add_argument("--skip-scoring", action="store_true",
                        help="Skip all SerpApi scoring calls (useful for budget testing).")
    args = parser.parse_args()

    dry_run      = args.dry_run
    skip_ats     = args.skip_ats or dry_run
    skip_scoring = args.skip_scoring or dry_run

    serpapi_key = os.environ.get("SERPAPI_KEY", "")
    serpapi_key_available = bool(serpapi_key)

    import cache as cache_module
    cache_module.load_cache()

    all_excluded = []

    try:
        # ── Phase 1: Job board fetching ────────────────────────────────────────
        logger.info("═══ Phase 1: Fetching job boards ═══")
        from fetcher import fetch_all
        board_jobs, board_dupes, companies = fetch_all()
        all_excluded.extend(board_dupes)

        board_counts_str = (
            f"Remotive + Jobicy + RemoteOK + TheMuse + Arbeitnow "
            f"→ {len(board_jobs)} jobs, {len(companies)} companies"
        )
        logger.info(board_counts_str)

        if dry_run:
            logger.info("--dry-run: stopping after Phase 1")
            print_summary(
                date_str=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                board_jobs_count=len(board_jobs),
                companies_count=len(companies),
                ats_stats={},
                serpapi_weekly_ran=False,
                new_discovery_count=0,
                raw_total=len(board_jobs),
                ats_jobs_count=0,
                after_dedup=len(board_jobs),
                after_filters=0,
                excluded_count=len(all_excluded),
                filter_breakdown={"duplicate": len(board_dupes)},
                score_counts={},
                ats_direct_final=0,
                serpapi_live=0,
                serpapi_cached=0,
                serpapi_key_available=serpapi_key_available,
            )
            return

        # ── Phase 2: ATS portal discovery ─────────────────────────────────────
        ats_stats = {"probed": 0, "found": 0, "not_found": 0, "greenhouse": 0, "lever": 0, "ashby": 0}
        ats_jobs = []
        serpapi_weekly_ran = False
        new_discovery_count = 0

        if not skip_ats:
            logger.info("═══ Phase 2: ATS Portal Discovery ═══")
            from portal_scanner import scan_all, run_weekly_discovery

            # Merge custom companies from custom_companies.txt into scan list
            custom_file = os.path.join(os.path.dirname(__file__), "custom_companies.txt")
            if os.path.exists(custom_file):
                with open(custom_file) as f:
                    for line in f:
                        name = line.strip()
                        if name and not name.startswith("#") and name not in companies:
                            companies[name] = ""
                            logger.info(f"Custom company added to scan: {name}")

            _, ats_jobs_from_boards, ats_stats = scan_all(list(companies.keys()))
            ats_jobs.extend(ats_jobs_from_boards)

            discovery_jobs, new_discovery_count, serpapi_weekly_ran = run_weekly_discovery(serpapi_key)
            ats_jobs.extend(discovery_jobs)
        else:
            logger.info("Skipping ATS probing (--skip-ats or --dry-run)")

        ats_jobs_count = len(ats_jobs)

        # ── Merge ──────────────────────────────────────────────────────────────
        logger.info("═══ Merging board and ATS results ═══")
        all_jobs = merge_jobs(board_jobs, ats_jobs)
        after_dedup = len(all_jobs)

        # ── Phase 3: Filtering ─────────────────────────────────────────────────
        logger.info("═══ Phase 3: Filtering ═══")
        from filter import apply_all_filters
        included_jobs, filter_excluded = apply_all_filters(all_jobs)
        all_excluded.extend(filter_excluded)

        filter_breakdown = {}
        for job in all_excluded:
            r = job.get("exclusion_reason", "unknown")
            filter_breakdown[r] = filter_breakdown.get(r, 0) + 1

        # ── Phase 4: Scoring ───────────────────────────────────────────────────
        logger.info("═══ Phase 4: Scoring ═══")
        from scorer import fetch_serpapi_results, score_all_jobs, get_serpapi_stats
        serpapi_results = fetch_serpapi_results(serpapi_key, skip_scoring=skip_scoring)
        scored_jobs = score_all_jobs(included_jobs, serpapi_results)

        score_counts: dict = {}
        for job in scored_jobs:
            lbl = job.get("score_label", "Unverified")
            score_counts[lbl] = score_counts.get(lbl, 0) + 1

        ats_direct_final = sum(1 for j in scored_jobs if j.get("ats_direct"))

        # ── Phase 5: Excel export ──────────────────────────────────────────────
        logger.info("═══ Phase 5: Excel Export ═══")
        from exporter import generate_included_excel, generate_excluded_excel
        inc_path = generate_included_excel(scored_jobs)
        exc_path = generate_excluded_excel(all_excluded)
        logger.info(f"Output: {inc_path}")
        logger.info(f"Output: {exc_path}")

        # ── Summary ────────────────────────────────────────────────────────────
        serpapi_live, serpapi_cached = get_serpapi_stats()
        print_summary(
            date_str=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
            board_jobs_count=len(board_jobs),
            companies_count=len(companies),
            ats_stats=ats_stats,
            serpapi_weekly_ran=serpapi_weekly_ran,
            new_discovery_count=new_discovery_count,
            raw_total=len(board_jobs) + ats_jobs_count,
            ats_jobs_count=ats_jobs_count,
            after_dedup=after_dedup,
            after_filters=len(included_jobs),
            excluded_count=len(all_excluded),
            filter_breakdown=filter_breakdown,
            score_counts=score_counts,
            ats_direct_final=ats_direct_final,
            serpapi_live=serpapi_live,
            serpapi_cached=serpapi_cached,
            serpapi_key_available=serpapi_key_available,
        )

    finally:
        cache_module.save_cache()


if __name__ == "__main__":
    main()

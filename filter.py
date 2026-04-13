"""
filter.py — Three-stage filtering pipeline.
  1. Quality filter  (age, URL, company, title, description)
  2. Crypto/Web3 exclusion
  3. Timezone compatibility (Singapore = UTC+8)
"""
import logging
import re
from datetime import datetime, timedelta, timezone

from dateutil import parser as dateparser

logger = logging.getLogger(__name__)

# Unambiguous crypto terms — checked in title, company, AND description
CRYPTO_KEYWORDS_ANYWHERE = [
    "cryptocurrency", "tokenomics", "solana", "ethereum", "bitcoin",
    "binance", "coinbase", "polygon", "avalanche", "metaverse",
    "play-to-earn", "p2e",
]

# High false-positive risk in descriptions (auth token, blockchain trends, etc.)
# Only checked in title and company name
CRYPTO_KEYWORDS_TITLE_ONLY = [
    "crypto", "blockchain", "web3", "web 3", "defi", "nft", "dao", "token",
]

# Patterns that indicate a US/Canada-only role — exclude for Singapore job seekers.
# Matches with or without "only" since "US Remote" / "United States - Remote"
# are just as restrictive as "US only".
_EXCLUDE_TZ_PATTERNS = [
    # United States — with or without "only"
    r"\bUnited\s*States\b",
    r"\bUSA?\b",                    # "US", "USA", "US Remote", "Remote-USA"

    # Canada
    r"\bCanada\b",

    # US timezones
    r"\bEST\b", r"\bCST\b", r"\bPST\b", r"\bMST\b",
    r"\bEastern\s*Time\b",
    r"\bPacific\s*Time\b",
    r"\bCentral\s*Time\b",
    r"\bMountain\s*Time\b",

    # Americas / North America catch-all
    r"\bAmericas?\b",
    r"\bNorth\s*America\b",
    r"\bLATAM\b",

    # US city + state pattern: "San Francisco, CA" / "Austin, TX"
    r",\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|"
    r"MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|"
    r"VT|VA|WA|WV|WI|WY|DC)\b",

    # Catch-all: any mention of US/USA/United States as a standalone location word
    # (covers "US-based", "US residents", "based in the US", etc.)
    r"\bU\.S\.\b",
    r"\bU\.S\.A\.\b",

    # Common US/Canada cities returned by ATS APIs (e.g. Ashby location field)
    r"\bNew\s*York\b", r"\bSan\s*Francisco\b", r"\bSeattle\b", r"\bChicago\b",
    r"\bBoston\b", r"\bAustin\b", r"\bLos\s*Angeles\b", r"\bDenver\b",
    r"\bAtlanta\b", r"\bDallas\b", r"\bPhoenix\b", r"\bPortland\b",
    r"\bToronto\b", r"\bVancouver\b", r"\bMontreal\b",

    # "East Coast" / "West Coast" without explicit country (Hopper uses this)
    r"\bEast\s*Coast\b", r"\bWest\s*Coast\b",
]
_EXCLUDE_TZ_RE = re.compile("|".join(_EXCLUDE_TZ_PATTERNS), re.IGNORECASE)


def _parse_date_safe(date_str):
    if not date_str:
        return None
    try:
        dt = dateparser.parse(str(date_str))
        if dt and dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def apply_quality_filter(jobs: list) -> tuple:
    included, excluded = [], []
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)

    for job in jobs:
        ats_direct = job.get("ats_direct", False)

        # URL check
        url = job.get("job_url") or ""
        if not url or not str(url).startswith("http"):
            excluded.append({**job, "exclusion_reason": "missing data"})
            continue

        # Company check
        if not (job.get("company") or "").strip():
            excluded.append({**job, "exclusion_reason": "missing data"})
            continue

        # Title check
        if not (job.get("job_title") or "").strip():
            excluded.append({**job, "exclusion_reason": "missing data"})
            continue

        # Age check
        date_str = job.get("date_posted")
        if date_str:
            dt = _parse_date_safe(date_str)
            if dt and dt < cutoff:
                excluded.append({**job, "exclusion_reason": "too old"})
                continue

        # Description length (ATS direct jobs exempt — APIs often omit description)
        if not ats_direct:
            desc = str(job.get("description") or "").strip()
            if len(desc) < 100:
                excluded.append({**job, "exclusion_reason": "short description"})
                continue

        included.append(job)

    return included, excluded


def apply_crypto_filter(jobs: list) -> tuple:
    included, excluded = [], []
    for job in jobs:
        title_company = " ".join([
            job.get("job_title") or "",
            job.get("company") or "",
        ]).lower()
        full_text = (title_company + " " + (job.get("description") or "")).lower()

        if (
            any(kw in full_text for kw in CRYPTO_KEYWORDS_ANYWHERE)
            or any(kw in title_company for kw in CRYPTO_KEYWORDS_TITLE_ONLY)
        ):
            excluded.append({**job, "exclusion_reason": "crypto/web3"})
        else:
            included.append(job)
    return included, excluded


def apply_timezone_filter(jobs: list) -> tuple:
    included, excluded = [], []
    for job in jobs:
        combined = " ".join([
            job.get("job_title") or "",
            job.get("location_requirement") or "",
            job.get("timezone_info") or "",
        ])
        if _EXCLUDE_TZ_RE.search(combined):
            excluded.append({**job, "exclusion_reason": "timezone mismatch"})
        else:
            included.append(job)
    return included, excluded


def _core_title(title: str) -> str:
    """Strip location hints from a job title for dedup purposes.
    e.g. 'Sr PM: Disruption (100% Remote - India)' → 'sr pm: disruption'
    """
    t = title or ""
    # Remove trailing parenthetical location hints
    t = re.sub(
        r"\s*\([^)]*(?:remote|location|region|country|apac|us|uk|eu|emea|india|"
        r"australia|singapore|canada|ireland|spain|germany|malaysia|korea|japan|"
        r"east coast|west coast|pacific|atlantic)[^)]*\)",
        "", t, flags=re.IGNORECASE
    )
    # Remove trailing " - Region" / " – Region"
    t = re.sub(
        r"\s*[-–]\s*(?:100%\s*)?remote.*$", "", t, flags=re.IGNORECASE
    )
    return t.strip().lower()


# Location preference order for Singapore job seeker (lower index = more preferred)
_LOC_PREFERENCE = [
    "remote",          # globally remote — best
    "apac", "asia",
    "singapore",
    "india", "malaysia", "philippines", "indonesia", "thailand",
    "europe", "uk", "germany", "ireland", "spain", "france",
    "australia", "new zealand",
    "middle east",
]


def _loc_score(location: str) -> int:
    """Lower score = more preferred for a Singapore-based job seeker."""
    loc = (location or "").lower()
    for i, keyword in enumerate(_LOC_PREFERENCE):
        if keyword in loc:
            return i
    return len(_LOC_PREFERENCE)  # unknown = least preferred


def deduplicate_by_role(jobs: list) -> tuple:
    """
    Collapse same-role-multiple-location postings to one entry per role.
    Groups by (company, core_title). Within each group, keeps the version
    with the most Singapore-compatible location (Remote > APAC > India > etc.).
    Discarded duplicates are returned as excluded with reason 'duplicate'.
    """
    seen: dict = {}   # key -> index in result
    result: list = []
    excluded: list = []

    for job in jobs:
        ct = _core_title(job.get("job_title") or "")
        company = (job.get("company") or "").lower().strip()
        key = f"{ct}|{company}"

        if key in seen:
            existing = result[seen[key]]
            # Replace existing if this location is more preferred
            if _loc_score(job.get("location_requirement")) < _loc_score(existing.get("location_requirement")):
                excluded.append({**existing, "exclusion_reason": "duplicate"})
                result[seen[key]] = job
            else:
                excluded.append({**job, "exclusion_reason": "duplicate"})
        else:
            seen[key] = len(result)
            result.append(job)

    if excluded:
        logger.info(f"Role dedup: collapsed {len(excluded)} same-role-multi-location entries")

    return result, excluded


def apply_all_filters(jobs: list) -> tuple:
    """Run all 3 filters + role dedup. Returns (included, excluded_with_reasons)."""
    excluded_all = []

    q_in, q_out = apply_quality_filter(jobs)
    excluded_all.extend(q_out)

    c_in, c_out = apply_crypto_filter(q_in)
    excluded_all.extend(c_out)

    tz_in, tz_out = apply_timezone_filter(c_in)
    excluded_all.extend(tz_out)

    # Collapse same job posted for multiple locations → keep best one for Singapore
    final, role_dupes = deduplicate_by_role(tz_in)
    excluded_all.extend(role_dupes)

    breakdown = {}
    for job in excluded_all:
        r = job.get("exclusion_reason", "unknown")
        breakdown[r] = breakdown.get(r, 0) + 1

    logger.info(f"Filters: {len(final)} included, {len(excluded_all)} excluded — {breakdown}")
    return final, excluded_all

# Remote PM Job Finder

Automated daily fetcher for **remote Product Management jobs**, built for job seekers based in Singapore. Runs on GitHub Actions, outputs color-coded Excel files as downloadable artifacts.

---

## What it does

1. **Fetches PM jobs** from 5 job boards every day (Remotive, Jobicy, RemoteOK, TheMuse, Arbeitnow)
2. **Discovers ATS portals** — for every company found on job boards, it checks if they post jobs directly on Greenhouse, Lever, or Ashby. No hardcoded company list needed.
3. **Filters out** stale jobs (>30 days), crypto/web3 roles, US-timezone-only roles, and low-quality listings
4. **Scores each job** 0–10 using signals like ATS direct posting, cross-source matches, and domain verification
5. **Exports two Excel files**: one for included jobs (color-coded by confidence), one for excluded jobs (with reason)

---

## Setup (no coding required)

### 1. Fork this repository

Click **Fork** at the top right of the GitHub page. You'll get your own copy where Actions will run.

### 2. Get a SerpApi free-tier key

1. Go to [serpapi.com](https://serpapi.com) and sign up for a free account
2. Your API key is shown on the dashboard — copy it
3. The free tier gives you **100 searches/month**. This tool uses ~64/month.

### 3. Add your key as a GitHub Secret

1. In your forked repo, go to **Settings → Secrets and variables → Actions**
2. Click **New repository secret**
3. Name: `SERPAPI_KEY`
4. Value: paste your SerpApi key
5. Click **Add secret**

> Without the key, the tool still works — it just skips the Google Jobs and LinkedIn cross-reference scoring. ATS discovery is unaffected.

### 4. Enable GitHub Actions

Go to the **Actions** tab in your repo. If prompted to enable workflows, click the green button.

### 5. Run the first test

1. Go to **Actions** → click **Daily Product Jobs** in the left sidebar
2. Click **Run workflow** → **Run workflow** (green button)
3. Watch it run — takes about 2–3 minutes

---

## Downloading Excel artifacts

1. Go to **Actions** → click a completed run
2. Scroll to the bottom of the run page
3. Under **Artifacts**, click **daily-product-jobs-YYYY-MM-DD** to download a ZIP
4. Unzip — you'll find two Excel files inside

---

## Reading the Excel files

### `remote_jobs_YYYY-MM-DD.xlsx`

| Color | Meaning |
|---|---|
| Green rows | High Confidence (score 8–10) |
| Yellow rows | Medium Confidence (score 5–7) |
| Orange rows | Low Confidence (score 3–4) |
| Grey rows | Unverified (score 0–2) |
| **Gold left border** | Job came directly from the company's own ATS portal |

**The gold border is the most important signal** — it means the company posted this job on Greenhouse, Lever, or Ashby directly. These listings are usually more accurate and up-to-date than job board postings.

Row 2 is a summary: total count, ATS direct count, and confidence breakdown.
Click any Job URL in column M to open the listing directly.

### `excluded_jobs_YYYY-MM-DD.xlsx`

Shows every job that was filtered out, with the reason:

| Reason | Meaning |
|---|---|
| `too old` | Posted more than 30 days ago |
| `missing data` | No URL, company, or title |
| `short description` | Description under 100 characters |
| `crypto/web3` | Title/description contained crypto keywords |
| `timezone mismatch` | Explicitly US-only or Americas-only |
| `duplicate` | Appeared more than once (kept best copy) |

---

## How ATS discovery works

The tool finds companies from job boards, then checks if those companies post jobs directly on Greenhouse, Lever, or Ashby — and if so, pulls those listings too.

It does this without any hardcoded company list:

1. It takes every company name found in job board results (e.g. "Notion Labs Inc")
2. It generates slug variations: `notion-labs-inc`, `notion-labs`, `notion`
3. It probes `boards-api.greenhouse.io/v1/boards/{slug}/jobs`, `api.lever.co/v0/postings/{slug}`, and `api.ashbyhq.com/posting-api/job-board/{slug}`
4. A successful 200 response means the company uses that ATS
5. It then pulls the full job list and filters for PM roles
6. Results are cached for 7 days — companies not found won't be re-probed for a week

Once a week, it also runs a SerpApi search to discover new ATS-only companies that never appear on job boards at all.

---

## How the SerpApi budget works

Free tier = 100 searches/month. The tool allocates:

| Purpose | Calls |
|---|---|
| Google Jobs cross-reference | 1/day = 30/month |
| LinkedIn Jobs cross-reference | 1/day = 30/month |
| Weekly ATS bulk discovery | 1/week = 4/month |
| **Total** | **64/month** |

Both daily cross-references are cached for 24 hours, so running the workflow multiple times in a day doesn't burn extra calls.

If estimated monthly usage exceeds 90 calls, the run log prints `Budget warning: YES`. Check the Actions log for the full SerpApi section in the summary.

---

## How to read the Actions log

At the end of every run, the tool prints a summary like this:

```
=== Job Finder Summary ===
Date: 2026-04-14 08:00 SGT

--- Sources ---
Job boards fetched: Remotive, Jobicy, Remoteok, TheMuse, Arbeitnow
Companies extracted from boards: 87
ATS portals probed: 87 companies
ATS portals found: 23 (11 Greenhouse, 8 Lever, 4 Ashby)
ATS portals not found: 64 (cached, won't retry for 7d)
ATS jobs fetched: 41
SerpApi weekly discovery: skipped (cached)
New companies via SerpApi discovery: 0

--- Pipeline ---
Raw total: 186 (145 boards, 41 ATS)
After dedup: 173
After filters: 118 included, 55 excluded
Excluded breakdown: too old=18 crypto=6 timezone=12 missing=9 short=7 dupes=3

--- Scores ---
High=14 Medium=52 Low=31 Unverified=21
ATS direct jobs in final output: 41

--- SerpApi Budget ---
Live calls this run: 2
Cache hits this run: 0
Estimated monthly calls: 60
Budget warning: NO
```

---

## Schedule

Runs automatically every day at **8:00 AM Singapore time** (00:00 UTC).

You can also trigger it manually from the Actions tab anytime.

---

## Local development

```bash
# Install dependencies
pip install -r requirements.txt

# Dry run: fetch boards only, no ATS or Excel
python main.py --dry-run

# Full run without scoring (saves SerpApi budget)
python main.py --skip-scoring

# Full run without ATS probing (Tier 1 only)
python main.py --skip-ats

# Test scorer in isolation
python scorer.py --test
```

Set `SERPAPI_KEY` as an environment variable for scoring to work:

```bash
export SERPAPI_KEY=your_key_here
python main.py
```

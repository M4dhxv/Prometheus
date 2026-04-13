# FP&A Lead Intelligence System

A production-grade B2B lead intelligence pipeline that identifies and scores high-probability
buyers of AI FP&A automation software across 6 European markets. Scrapes job postings and
public signals from Google, scores each with Gemini AI, clusters by company, and exports a
ranked lead list — ready for outbound sales.

---

## What it does

1. **Scrapes** Google via Apify for 2 types of buying signal:
   - **Job postings** revealing FP&A investment (Head of FP&A, CFO, Finance Director hires)
   - **Public signals** from finance leaders discussing pain, transformation, or new roles
2. **Scores** every signal with Gemini AI (temperature=0 for consistency) using a detailed rubric
3. **Applies recency decay** — recent signals worth more, signals >90 days old discarded
4. **Clusters** multiple signals about the same company into one record with a boosted score
5. **Exports** a final ranked CSV sorted by composite score with per-country distribution weighting

---

## Target markets

UK (32%) · Germany (22%) · France (18%) · Switzerland (12%) · Ireland (9%) · Luxembourg (7%)

## Target buyers

CFO · Finance Director · Head of FP&A · Financial Controller · VP Finance · Founders of scale-ups (50–500 employees) · CEOs of accounting boutiques (10–100 staff)

---

## Project structure (2,153 lines across 16 files)

```
fpa_intelligence/
├── .env.example              # API key template
├── .gitignore                # Blocks .env, data/, __pycache__/
├── requirements.txt          # 3 dependencies: apify-client, google-generativeai, python-dotenv
├── config.py                 # All tunable parameters — countries, roles, queries, decay, boosts
├── run_pipeline.py           # Master orchestrator with CLI flags
├── stages/
│   ├── 01_scrape_jobs.py     # Stage 1: Job posting scraper (7 roles × 6 countries + 7 intent patterns)
│   ├── 02_scrape_signals.py  # Stage 2: Public signal scraper (6 pain + 4 transformation patterns × 6 countries)
│   ├── 03_score_leads.py     # Stage 3: Gemini scoring engine with recency decay
│   ├── 04_cluster.py         # Stage 4: Company name normalisation + multi-signal boost
│   └── 05_export.py          # Stage 5: Country distribution + ranking + console summary
└── utils/
    ├── apify_client.py       # Apify wrapper with exponential backoff (3 retries)
    ├── gemini_client.py      # Gemini wrapper: temp=0, JSON mode, null sanitisation, schema validation
    ├── csv_store.py          # CSV read/write/append/dedup utilities
    └── date_parser.py        # Shared date extraction from snippets (relative + absolute formats)
```

## Data flow

```
Stage 1 ──→ data/raw_job_signals.csv ────┐
                                          ├──→ Stage 3 ──→ data/scored_leads.csv
Stage 2 ──→ data/raw_public_signals.csv ──┘         │
                                                     ↓
                                              Stage 4 ──→ data/clustered_leads.csv
                                                     │
                                                     ↓
                                              Stage 5 ──→ data/fpa_leads_YYYYMMDD_HHMMSS.csv
```

---

## Setup

1. `pip install -r requirements.txt`
2. `cp .env.example .env` and add your API keys:

```
APIFY_API_TOKEN=your_apify_token_here    # https://apify.com (free tier works)
GEMINI_API_KEY=your_gemini_api_key_here  # https://aistudio.google.com (free tier works)
```

## Run

```bash
python run_pipeline.py                    # Full pipeline (all 5 stages)
python run_pipeline.py --country UK       # Test run — one country only
python run_pipeline.py --stage 3          # Run a single stage
python run_pipeline.py --threshold 7.0    # Override minimum intent score (default: 5.0)
python run_pipeline.py --fresh            # Delete all intermediate CSVs first
```

---

## Scoring logic

### Gemini AI scoring (Stage 3)

Each signal is scored 1–10 by Gemini based on:

| Score | Meaning |
|-------|---------|
| 10 | Explicit named pain + active project + urgency language |
| 8–9 | Clear structural pain + hiring or transformation confirmed |
| 6–7 | Strong contextual fit + implied pain from role or company stage |
| 4–5 | Moderate fit, weak signal |
| 1–3 | Noise, wrong buyer, wrong stage |

### Recency decay (applied after Gemini scoring)

| Signal age | Multiplier | Effect |
|------------|------------|--------|
| 0–14 days | ×1.00 | Full weight — pain is current |
| 15–30 days | ×0.75 | High relevance |
| 31–60 days | ×0.45 | Moderate relevance |
| 61–90 days | ×0.20 | Kept only if raw score was 9–10 |
| 90+ days | Discarded | Signal too old |
| Unknown date | ×0.60 | Conservative default |

Signals with `final_intent_score < 5.0` after decay are dropped.

### Cluster boost (Stage 4)

When multiple signals map to the same company:

| Signals | Boost | Reasoning |
|---------|-------|-----------|
| 1 signal | ×1.00 | No boost |
| 2 signals | ×1.25 | Two independent signals = stronger evidence |
| 3+ signals | ×1.50 | Multiple converging signals |
| Both source types (job + public) | +0.20 bonus | Cross-source confirmation |

Composite score capped at 10.0.

---

## Search queries

### Stage 1 — Job postings (102 queries for 6 countries)

**Set A** — Role-based (7 roles × 6 countries = 42 queries):
> `"Head of FP&A" "UK" (site:linkedin.com/jobs OR site:indeed.com OR site:glassdoor.com)`

**Set B** — Intent-specific (7 patterns × 6 countries = 42 queries):
> `"FP&A" ("Anaplan" OR "Adaptive Planning" OR "Planful" OR "Prophix") "UK"`
> `"FP&A" ("replace" OR "automate" OR "streamline") "Excel" "UK"`
> `"Head of FP&A" "first hire" "UK"`

### Stage 2 — Public signals (60 queries for 6 countries)

**Set A** — Decision-maker pain (6 patterns × 6 countries = 36 queries):
> `site:linkedin.com ("CFO" OR "Finance Director") "FP&A" ("challenge" OR "problem" OR "broken") "UK"`
> `site:linkedin.com "just hired" ("CFO" OR "Finance Director") "UK"`

**Set B** — Company transformation (4 patterns × 6 countries = 24 queries):
> `"UK" "finance transformation" ("ERP" OR "NetSuite" OR "Sage" OR "SAP") site:linkedin.com`
> `"UK" ("Series A" OR "Series B") "CFO" "finance" site:linkedin.com`

---

## Output columns (final CSV)

| # | Column | Description |
|---|--------|-------------|
| 1 | Rank | Position by composite score (1 = best) |
| 2 | Company Name | Extracted by Gemini from signal content |
| 3 | Country | Target market |
| 4 | Industry | Sector classification |
| 5 | Company Size | startup / scale-up / mid-market / enterprise |
| 6 | Buyer Role | Most likely decision-maker title |
| 7 | Buyer Seniority | C-suite / Director / Manager |
| 8 | Pain Category | Reporting Inefficiency / Forecasting Failure / Close Process / ERP Migration / Scale Pressure / Investor Reporting / Headcount Replacement / Tool Replacement |
| 9 | Raw Intent Score | Gemini's 1–10 score before decay |
| 10 | Days Since Posted | Age of signal in days |
| 11 | Recency Multiplier | Decay multiplier applied |
| 12 | Final Intent Score | Raw × Multiplier |
| 13 | Signal Count | Number of independent signals for this company |
| 14 | Composite Score | Final score after cluster boost (max 10.0) |
| 15 | Cluster Boost Applied | Boost multiplier description |
| 16 | Buying Trigger | Internal event driving the need right now |
| 17 | Urgency | immediate / 1-3 months / 6+ months / unknown |
| 18 | Pain Evidence | Direct quote from the signal revealing pain |
| 19 | Outreach Angle | Ready-to-use cold email opener sentence |
| 20 | Signal Date | When the signal was posted (YYYY-MM-DD) |
| 21 | Source URLs | All source URLs for this company (pipe-separated) |

---

## Production hardening

- **Idempotent**: every stage deduplicates by URL — re-running never creates duplicates
- **Crash-safe**: Stage 3 batch-saves every 25 Gemini calls — crash loses max 25 records, not all
- **Deterministic**: Gemini runs at `temperature=0` with `response_mime_type="application/json"`
- **Null-safe**: Gemini `null` values sanitised before CSV write (prevents `"None"` string poison)
- **Type-safe**: `disqualify` field coerced from any type (string `"true"`, int `1`, bool) to proper boolean
- **Rate-limit resilient**: Apify has 3s inter-query delay + exponential backoff; Gemini has 1.5s delay + 60s retry
- **Schema validated**: Gemini responses checked for required fields, missing optionals get safe defaults
- **Dependency-aware**: Running `--stage 3` without prior stages gives a clear error, not a crash
- **Credential-safe**: `.gitignore` blocks `.env`, `data/`, and `__pycache__/`

## Adjust

Edit `config.py` to change countries, roles, search queries, score thresholds, decay curves,
cluster boost multipliers, country distribution weights, or API settings. Everything is in one file.

# Rejection Tracking Implementation — V2.1

## Overview
Implemented comprehensive rejection logging across all pipeline stages. Every dropped lead is now captured with its reason and stored in `data/rejected/` for feedback loops and model tuning.

## Changes Summary

### Config (`config.py`)
- Added `REJECTED_DIR = DATA_DIR / "rejected"` path
- Added `REJECTION_FIELDS` schema: stage, original_url, rejection_reason, timestamp, company_name, country, source_type, data_snapshot

### Utils (`utils/csv_store.py`)
- New function `write_rejection()` — logs rejected leads with reason to rejection CSV
- Automatically creates rejected folder and files as needed
- Appends to rejection CSV (idempotent)

### Stage 1 — LinkedIn Job Scraper (`stages/01_scrape_jobs.py`)
**Rejection Points:**
1. `no_company_name` — job missing company field
2. `description_too_short` — job description < 50 chars

**Changes:**
- Track all rejected jobs during mapping
- Log all rejections at end: `stage_1_rejected.csv`
- Report count of rejections in final log

### Stage 3 — Gemini Scoring (`stages/03_score_leads.py`)
**Rejection Points:**
1. `gemini_disqualified` — Gemini marked as disqualify=true (wrong buyer profile, wrong stage, etc.)
2. `invalid_raw_score` — raw_intent_score < 1
3. `too_old_or_low_score_for_age` — recency gate (> 90 days OR 61-90 days + raw score < 9)
4. `below_intent_threshold` — final_intent_score < threshold

**Changes:**
- Track all rejected signals during scoring loop
- Log all rejections at end: `stage_3_rejected.csv`
- Report count of rejections in final log

### Stage 4 — Cluster Aggregation (`stages/04_cluster.py`)
**Rejection Points:**
1. `blank_company_name` — hard gate drops any signal with blank/Unknown company name before clustering

**Changes:**
- Separated hard gate logic into tracked rejection flow
- Log all rejections at start: `stage_4_hard_gate_rejected.csv`
- Report count dropped by hard gate

### Stage 4b — Company Validation (`stages/04b_validate_companies.py`)
**Rejection Points:**
1. `company_fit_score_disqualified` — Gemini validation failed; fit score below threshold

**Changes:**
- Added rejection logging for disqualified companies
- Log all rejections: `stage_4b_rejected.csv`
- Include Gemini disqualify reason in rejection_reason field

### Stage 5 — Final Export (`stages/05_export.py`)
**Rejection Points:**
1. `duplicate_source_url_lower_score` — URL dedup keeps highest scoring lead

**Changes:**
- Track duplicates during dedup process
- Log all removed duplicates: `stage_5_dedup_rejected.csv`
- Report count of duplicates removed in final log

## Rejection Files

All files in `data/rejected/`:
```
stage_1_rejected.csv          ← Jobs with no company name or short descriptions
stage_3_rejected.csv          ← Signals disqualified by Gemini or below threshold
stage_4_hard_gate_rejected.csv ← Signals with blank company names (hard gated)
stage_4b_rejected.csv         ← Companies that failed validation fit
stage_5_dedup_rejected.csv    ← Duplicate URLs (lower-scoring version)
README.md                     ← How to use rejection data
```

## Schema (all rejection files)

```
stage                  | Pipeline stage name
original_url           | Source URL (or empty)
rejection_reason       | Why it was rejected
timestamp              | ISO 8601 when rejected
company_name           | Company name (if available)
country                | Country (if available)
source_type            | "job_posting" or "public_signal"
data_snapshot          | First 500 chars of row dict
```

## Usage Example

### Find top rejection reasons
```bash
cut -d, -f3 data/rejected/stage_3_rejected.csv | sort | uniq -c | sort -rn
```

### Check rejection rate by stage
```bash
wc -l data/rejected/stage_*_rejected.csv
```

### Export rejected leads to check manually
```bash
# All rejected UK leads
grep "UK" data/rejected/stage_3_rejected.csv
```

### Archive old rejections
```bash
tar czf rejected_backup_$(date +%Y%m%d).tar.gz data/rejected/*.csv
rm data/rejected/stage_*.csv
```

## Testing

All changes verified to compile:
- ✓ stages/01_scrape_jobs.py
- ✓ stages/03_score_leads.py
- ✓ stages/04_cluster.py
- ✓ stages/04b_validate_companies.py
- ✓ stages/05_export.py
- ✓ utils/csv_store.py

## Notes

- Rejection logging is **idempotent** — rejections are appended, not overwritten
- Each stage logs independently — allows partial pipeline runs
- Rejection data snapshots preserve original row structure for debugging
- No performance impact — rejection logging is minimal overhead
- Feedback loop ready — use rejection patterns to tune thresholds and prompts

## Next Steps (Optional)

1. **Analyze rejection patterns**: Weekly review of stage_3_rejected.csv to find Gemini scoring issues
2. **Adjust thresholds**: If > 50% are "below_intent_threshold", lower INTENT_SCORE_THRESHOLD
3. **Tune prompts**: If specific ICP segments have high disqualification, refine Gemini system prompt
4. **Data quality**: If stage_1 has many "no_company_name", investigate LinkedIn scraper changes

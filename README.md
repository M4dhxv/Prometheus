# Prometheus

Prometheus is a lead intelligence workspace.

This repository currently contains the `fpa_intelligence` system: a production-oriented pipeline that discovers, scores, validates, and exports high-intent FP&A software buyer leads across European markets.

## Repository structure

- `fpa_intelligence/` — complete Python pipeline
  - scraping stages (jobs + public signals)
  - Gemini scoring + recency decay
  - clustering + company validation
  - CSV export for sales execution

## Quick start

1. Go to the project folder:
   - `cd fpa_intelligence`
2. Create and activate a virtual environment:
   - `python3 -m venv .venv`
   - `source .venv/bin/activate`
3. Install dependencies:
   - `pip install -r requirements.txt`
4. Configure credentials:
   - `cp .env.example .env`
   - add `APIFY_API_TOKEN` and `GEMINI_API_KEY`
5. Run full pipeline:
   - `python run_pipeline.py`

## Documentation

- Main project guide: `fpa_intelligence/README.md`
- Rejection logging and feedback loops: `fpa_intelligence/REJECTION_TRACKING.md`

## Notes

- Runtime output data is generated under `fpa_intelligence/data/`.
- Secrets are stored in `.env` and are excluded from version control.

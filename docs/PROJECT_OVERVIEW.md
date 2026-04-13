# Project Overview

## Objective

Prometheus hosts tools that identify high-intent B2B buyers using externally observable signals and AI-assisted scoring.

Current implemented module:
- `fpa_intelligence`: FP&A lead intelligence pipeline.

## `fpa_intelligence` pipeline stages

1. **Job scraping** (`stages/01_scrape_jobs.py`)
2. **Public-signal scraping** (`stages/02_scrape_signals.py`)
3. **Signal scoring** (`stages/03_score_leads.py`)
4. **Company clustering** (`stages/04_cluster.py`)
5. **Company validation** (`stages/04b_validate_companies.py`)
6. **Decision-maker extraction** (`stages/04c_identify_decision_makers.py`)
7. **Export** (`stages/05_export.py`)

Orchestration entrypoint:
- `run_pipeline.py`

## Key design principles

- Deterministic scoring configuration where possible
- Stage-wise CSV persistence for recovery and auditability
- Rejection logging for feedback loops and threshold tuning
- Environment-based secret management (`.env`)

## Operations

- Install dependencies from `requirements.txt`
- Configure API tokens in `.env`
- Run full pipeline or selected stages using CLI flags in `run_pipeline.py`

For implementation details, refer to:
- `fpa_intelligence/README.md`
- `fpa_intelligence/REJECTION_TRACKING.md`

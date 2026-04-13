"""
run_pipeline.py — Master runner for the FP&A Lead Intelligence Pipeline.

Runs all 6 stages in sequence with clear console logging, elapsed time
tracking per stage, and CLI flags for partial runs and configuration.

V2: Stage 4c (Decision Maker ID) removed — user handles DM externally.

Usage:
  python run_pipeline.py                    # Full pipeline
  python run_pipeline.py --stage 3          # Run stage 3 only
  python run_pipeline.py --stage 4b         # Validate companies only
  python run_pipeline.py --country UK       # Limit scraping to UK
  python run_pipeline.py --threshold 7.0    # Override minimum intent score
  python run_pipeline.py --fresh            # Delete all intermediate CSVs first
"""

import os
import sys
import time
import shutil
import logging
import argparse
import importlib
import importlib.util
from pathlib import Path
from datetime import datetime, timezone

# Ensure project root is on sys.path
sys.path.insert(0, os.path.dirname(__file__))

import config

# ── Logging setup ───────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def _ensure_data_dir() -> None:
    """Create the data/ directory if it doesn't exist."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    logger.info(f"Data directory ready: {config.DATA_DIR}")


def _clean_data() -> None:
    """Delete intermediate CSVs in data/ — never touches data/exports/ or data/runs/."""
    if config.DATA_DIR.exists():
        # Only glob top-level CSVs — subdirectories are intentionally excluded
        csv_files = list(config.DATA_DIR.glob("*.csv"))
        for f in csv_files:
            f.unlink()
            logger.info(f"Deleted: {f.name}")
        logger.info(f"Cleaned {len(csv_files)} CSV files from data/ (exports/ and runs/ preserved)")
    else:
        logger.info("No data/ directory to clean.")


def _make_run_folder(country: str = None) -> Path:
    """
    Create a new timestamped run folder under data/runs/.

    Folder format: YYYYMMDD_{country_or_all}_run{NNN}
    Run number auto-increments based on existing folders for today.

    Returns:
        Path to the newly created run folder.
    """
    date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
    country_slug = country.lower().replace(" ", "_") if country else "all"
    prefix = f"{date_str}_{country_slug}_run"

    config.RUNS_DIR.mkdir(parents=True, exist_ok=True)

    # Find the highest existing run number for today + country
    max_num = 0
    for d in config.RUNS_DIR.iterdir():
        if d.is_dir() and d.name.startswith(prefix):
            try:
                num = int(d.name[len(prefix):])
                max_num = max(max_num, num)
            except ValueError:
                pass

    run_folder = config.RUNS_DIR / f"{prefix}{max_num + 1:03d}"
    run_folder.mkdir(parents=True, exist_ok=True)
    logger.info(f"Run folder created: {run_folder}")
    return run_folder


def _save_run_snapshot(run_folder: Path) -> None:
    """
    Copy all current intermediate data CSVs into the run folder.

    Preserves a complete snapshot of every pipeline stage's output
    so each run is fully reproducible and independently archived.

    Args:
        run_folder: Destination folder for this run's snapshot.
    """
    csv_files = list(config.DATA_DIR.glob("*.csv"))
    if not csv_files:
        logger.info("No data CSVs to snapshot.")
        return
    for f in csv_files:
        shutil.copy2(f, run_folder / f.name)
        logger.info(f"  Saved: {f.name}")
    logger.info(f"Run snapshot complete → {run_folder}")


def _format_elapsed(seconds: float) -> str:
    """Format elapsed seconds into a human-readable string."""
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes = int(seconds // 60)
    secs = seconds % 60
    return f"{minutes}m {secs:.1f}s"


def _validate_stage_deps(stage_key: str) -> bool:
    """
    Check that required input files exist for a given stage.

    Prevents confusing errors when running a single stage that depends
    on outputs from a prior stage (e.g. --fresh --stage 3).

    Args:
        stage_key: Stage identifier string ("1", "2", "3", "4", "4b", "4c", "5").

    Returns:
        True if dependencies are satisfied, False otherwise.
    """
    deps = {
        "1": [],  # No deps — scrapes from LinkedIn Jobs
        "2": [],  # No deps — scrapes from Google SERP
        "3": [config.RAW_JOBS_CSV, config.RAW_SIGNALS_CSV],
        "4": [config.SCORED_CSV],
        "4b": [config.CLUSTERED_CSV],
        "4c": [config.VALIDATED_CSV],
        "5": [config.VALIDATED_CSV],
    }

    required = deps.get(stage_key, [])
    missing = [str(f) for f in required if not f.exists()]

    if missing:
        logger.error(f"Stage {stage_key} requires these files which don't exist:")
        for m in missing:
            logger.error(f"  → {m}")
        logger.error("Run the earlier stages first, or use the full pipeline.")
        return False

    return True


def _import_stage(module_name: str):
    """Import a stage module by filename (handles numeric prefixes)."""
    import importlib
    stages_dir = Path(__file__).parent / "stages"
    spec = importlib.util.spec_from_file_location(module_name, stages_dir / f"{module_name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_stage_1(countries=None) -> None:
    """Run Stage 1: Job Posting Scraper."""
    mod = _import_stage("01_scrape_jobs")
    mod.run(countries=countries)


def run_stage_2(countries=None) -> None:
    """Run Stage 2: Public Signal Scraper."""
    mod = _import_stage("02_scrape_signals")
    mod.run(countries=countries)


def run_stage_3(threshold=None) -> None:
    """Run Stage 3: Gemini Scoring Engine."""
    mod = _import_stage("03_score_leads")
    mod.run(threshold=threshold)


def run_stage_4() -> None:
    """Run Stage 4: Cluster Aggregation."""
    mod = _import_stage("04_cluster")
    mod.run()


def run_stage_4b() -> None:
    """Run Stage 4b: Company Homepage Validation."""
    mod = _import_stage("04b_validate_companies")
    mod.run()


def run_stage_4c() -> None:
    """Run Stage 4c: Decision Maker Identification."""
    import csv as _csv
    v = config.VALIDATED_CSV
    if not v.exists():
        print("Stage 4c requires validated_companies.csv — run --stage 4b first")
        sys.exit(0)
    with open(v, newline="", encoding="utf-8") as _f:
        if not list(_csv.DictReader(_f)):
            print("Stage 4c requires validated_companies.csv — run --stage 4b first")
            sys.exit(0)
    mod = _import_stage("04c_identify_decision_makers")
    mod.run()


def run_stage_5(run_name=None, country=None, run_folder=None) -> None:
    """Run Stage 5: Final Export."""
    mod = _import_stage("05_export")
    mod.run(run_name=run_name, country=country, run_folder=run_folder)


def main():
    """Parse CLI args and orchestrate pipeline execution."""
    parser = argparse.ArgumentParser(
        description="FP&A Lead Intelligence Pipeline — identify and score high-probability buyers",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python run_pipeline.py                    # Full pipeline
  python run_pipeline.py --stage 3          # Score only
  python run_pipeline.py --stage 4b         # Validate companies
  python run_pipeline.py --country UK       # UK test run
  python run_pipeline.py --fresh            # Clean start
  python run_pipeline.py --threshold 7.0    # Higher quality bar
  python run_pipeline.py --dry-run          # Cost estimate only
        """,
    )
    parser.add_argument(
        "--stage", type=str,
        choices=["1", "2", "3", "4", "4b", "4c", "5"],
        help="Run a single stage only (1, 2, 3, 4, 4b, 5)",
    )
    parser.add_argument(
        "--country", type=str,
        help="Limit scraping to one country (e.g. UK, France, Germany)",
    )
    parser.add_argument(
        "--threshold", type=float,
        help=f"Override minimum intent score (default: {config.INTENT_SCORE_THRESHOLD})",
    )
    parser.add_argument(
        "--fresh", action="store_true",
        help="Delete all intermediate CSVs and start clean",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Run stages 1-2 only, then print cost estimate and exit",
    )
    parser.add_argument(
        "--run-name", type=str, dest="run_name",
        help="Label for this run, included in export filename (e.g. sprint1, uk_test)",
    )

    args = parser.parse_args()

    # ── Banner ──────────────────────────────────────────────
    print()
    print("╔" + "═" * 58 + "╗")
    print("║   FP&A LEAD INTELLIGENCE PIPELINE                        ║")
    print("║   AI-powered B2B buyer identification & scoring          ║")
    print("╚" + "═" * 58 + "╝")
    print()

    # ── Setup ───────────────────────────────────────────────
    _ensure_data_dir()

    if args.fresh:
        # Auto-snapshot existing data BEFORE wiping — so nothing is ever lost
        existing_csvs = list(config.DATA_DIR.glob("*.csv")) if config.DATA_DIR.exists() else []
        if existing_csvs:
            logger.info("--fresh: snapshotting existing data before wipe...")
            pre_run_folder = _make_run_folder(country=None)
            _save_run_snapshot(pre_run_folder)
            logger.info(f"--fresh: existing data preserved in {pre_run_folder}")
        logger.info("--fresh flag set: cleaning all intermediate data")
        _clean_data()

    # Resolve country filter
    countries = None
    if args.country:
        country = args.country.strip()
        # Try to match case-insensitively
        matched = [c for c in config.COUNTRIES if c.lower() == country.lower()]
        if matched:
            countries = matched
            logger.info(f"Country filter active: {countries[0]}")
        else:
            logger.error(f"Unknown country: {country}. Available: {', '.join(config.COUNTRIES)}")
            sys.exit(1)

    threshold = args.threshold

    # ── Create run folder for this execution ─────────────────
    run_folder = _make_run_folder(country=args.country)

    # ── Define stages ───────────────────────────────────────
    stages = {
        "1": ("Stage 1 — LinkedIn Jobs Scraper", lambda: run_stage_1(countries)),
        "2": ("Stage 2 — Public Signal Scraper", lambda: run_stage_2(countries)),
        "3": ("Stage 3 — Gemini Scoring Engine", lambda: run_stage_3(threshold)),
        "4": ("Stage 4 — Cluster Aggregation", lambda: run_stage_4()),
        "4b": ("Stage 4b — Company Validation", lambda: run_stage_4b()),
        "4c": ("Stage 4c — Decision Maker ID", lambda: run_stage_4c()),
        "5": ("Stage 5 — Final Export", lambda: run_stage_5(run_name=args.run_name, country=args.country, run_folder=run_folder)),
    }

    # Determine which stages to run
    if args.dry_run:
        stages_to_run = {"1": stages["1"], "2": stages["2"]}
        logger.info("DRY RUN — running stages 1-2 only, then printing estimate")
    elif args.stage:
        stages_to_run = {args.stage: stages[args.stage]}
        logger.info(f"Running single stage: {args.stage}")
    else:
        stages_to_run = stages
        logger.info("Running full pipeline (stages 1–5 + 4b)")

    # ── Execute ─────────────────────────────────────────────
    pipeline_start = time.time()
    stage_times = {}

    for num, (name, fn) in stages_to_run.items():
        print()
        logger.info(f"{'▸' * 3} Starting {name} {'◂' * 3}")
        stage_start = time.time()

        try:
            # Validate stage dependencies before running
            if not _validate_stage_deps(num):
                logger.error(f"Stage {num} skipped — missing dependencies")
                if args.stage:
                    sys.exit(1)
                continue
            fn()
        except Exception as e:
            logger.error(f"Stage {num} failed: {e}", exc_info=True)
            if args.stage:
                sys.exit(1)
            else:
                logger.warning(f"Skipping to next stage...")
                continue

        elapsed = time.time() - stage_start
        stage_times[num] = elapsed
        logger.info(f"✓ {name} completed in {_format_elapsed(elapsed)}")

    # ── Dry Run Estimate ────────────────────────────────────
    if args.dry_run:
        from utils.csv_store import read_csv as _read_csv
        _jobs = _read_csv(config.RAW_JOBS_CSV)
        _signals = _read_csv(config.RAW_SIGNALS_CSV)
        total_raw = len(_jobs) + len(_signals)

        pass_rate = 0.53
        estimated_pass = int(total_raw * pass_rate)
        estimated_companies = int(estimated_pass * 0.50)

        gemini_cost = estimated_pass * 0.00025
        homepage_cost = estimated_companies * 0.005
        total_cost = gemini_cost + homepage_cost

        est_minutes = int((estimated_pass * 4 + estimated_companies * 3) / 60)

        print()
        print("─" * 40)
        print("DRY RUN ESTIMATE")
        print("─" * 40)
        print(f"Raw signals found:     {total_raw}")
        print(f"After gate filter:     ~{estimated_pass} (estimated {int(pass_rate * 100)}% pass rate)")
        print(f"Gemini scoring calls:  ~{estimated_pass:<6} est. cost: ${gemini_cost:.2f}")
        print(f"Companies to validate: ~{estimated_companies:<6} est. cost: ${homepage_cost:.2f}")
        print("─" * 40)
        print(f"TOTAL ESTIMATED COST:  ~${total_cost:.2f}")
        print(f"Run time estimate:     ~{est_minutes} minutes")
        print("─" * 40)
        print("To proceed with full run: python run_pipeline.py --fresh")
        print("─" * 40)
        print()
        sys.exit(0)

    # ── Snapshot all data into the run folder ────────────────
    logger.info(f"Saving run snapshot to: {run_folder}")
    _save_run_snapshot(run_folder)

    # ── Summary ─────────────────────────────────────────────
    total_elapsed = time.time() - pipeline_start

    print()
    print("━" * 60)
    print("PIPELINE EXECUTION SUMMARY")
    print("━" * 60)
    for num in sorted(stage_times):
        name = stages[num][0]
        print(f"  {name}: {_format_elapsed(stage_times[num])}")
    print(f"  {'─' * 40}")
    print(f"  Total runtime: {_format_elapsed(total_elapsed)}")
    print("━" * 60)
    print()


if __name__ == "__main__":
    main()

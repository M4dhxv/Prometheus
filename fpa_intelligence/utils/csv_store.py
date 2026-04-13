"""
csv_store.py — CSV read/write utilities for the FP&A pipeline.

Provides a thin abstraction over Python's csv module so every stage
reads and writes data consistently. Creates files with headers
automatically if they don't exist yet.
"""

from __future__ import annotations

import csv
import os
import logging
from pathlib import Path
from typing import List, Dict, Optional, Set, Union

logger = logging.getLogger(__name__)


def _ensure_parent_dir(filepath: Union[str, Path]) -> None:
    """Create the parent directory for a file if it doesn't exist."""
    Path(filepath).parent.mkdir(parents=True, exist_ok=True)


def read_csv(filepath: Union[str, Path]) -> List[Dict[str, str]]:
    """
    Read a CSV file and return its contents as a list of dicts.

    Args:
        filepath: Path to the CSV file.

    Returns:
        List of row dicts. Returns empty list if file doesn't exist.
    """
    filepath = Path(filepath)
    if not filepath.exists():
        logger.info(f"CSV not found, returning empty list: {filepath}")
        return []

    with open(filepath, "r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    logger.info(f"Read {len(rows)} rows from {filepath.name}")
    return rows


def write_csv(filepath: Union[str, Path], rows: List[Dict], fieldnames: List[str]) -> None:
    """
    Write rows to a CSV file, overwriting any existing content.

    Creates the file and parent directories if they don't exist.

    Args:
        filepath:   Path to write to.
        rows:       List of dicts to write.
        fieldnames: Column headers in desired order.
    """
    filepath = Path(filepath)
    _ensure_parent_dir(filepath)

    with open(filepath, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    logger.info(f"Wrote {len(rows)} rows to {filepath.name}")


def append_csv(filepath: Union[str, Path], rows: List[Dict], fieldnames: List[str]) -> None:
    """
    Append rows to an existing CSV file. Creates the file with headers if
    it doesn't exist yet.

    Args:
        filepath:   Path to the CSV file.
        rows:       List of dicts to append.
        fieldnames: Column headers (used only if file is new).
    """
    filepath = Path(filepath)
    _ensure_parent_dir(filepath)

    file_exists = filepath.exists() and filepath.stat().st_size > 0

    with open(filepath, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        if not file_exists:
            writer.writeheader()
        writer.writerows(rows)

    logger.info(f"Appended {len(rows)} rows to {filepath.name}")


def get_existing_urls(filepath: Union[str, Path]) -> Set[str]:
    """
    Read a CSV file and return the set of all URLs already present.

    Useful for deduplication across pipeline runs.

    Args:
        filepath: Path to the CSV file.

    Returns:
        Set of URL strings. Empty set if file doesn't exist.
    """
    rows = read_csv(filepath)
    urls = {row["url"] for row in rows if row.get("url")}
    logger.info(f"Found {len(urls)} existing URLs in {Path(filepath).name}")
    return urls


def write_rejection(rejection_filepath: Union[str, Path], stage: str, original_row: Dict,
                    rejection_reason: str, fieldnames: List[str]) -> None:
    """
    Log a rejected lead to the rejection tracking CSV.

    Args:
        rejection_filepath: Path to rejection CSV (e.g., data/rejected/stage_1_rejected.csv).
        stage:             Pipeline stage name (e.g., "Stage 1", "Stage 3").
        original_row:      The original row dict that was rejected.
        rejection_reason:  Human-readable reason for rejection.
        fieldnames:        Column headers for the rejection file.
    """
    from datetime import datetime, timezone
    
    rejection_row = {
        "stage": stage,
        "original_url": original_row.get("url", ""),
        "rejection_reason": rejection_reason,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "company_name": original_row.get("company_name", original_row.get("company_name_raw", "")),
        "country": original_row.get("country", ""),
        "source_type": original_row.get("source_type", ""),
        "data_snapshot": str(original_row)[:500],  # Truncate for readability
    }
    
    append_csv(rejection_filepath, [rejection_row], fieldnames)

"""
date_parser.py — Shared date extraction utility for the FP&A pipeline.

Extracts dates from search snippets using multiple patterns:
- Relative time expressions ("3 days ago", "2 weeks ago")
- ISO dates (2025-02-15)
- Named months (Feb 15, 2025)
- European dates (15/02/2025)

Used by both Stage 1 and Stage 2 to avoid code duplication.
"""

import re
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional

logger = logging.getLogger(__name__)


def extract_signal_date(snippet: str) -> Optional[str]:
    """
    Try to extract a date from a search result snippet.

    Checks multiple patterns in priority order. Returns the first match.

    Args:
        snippet: Raw text from a search result description.

    Returns:
        ISO date string (YYYY-MM-DD) or None if no date found.
    """
    if not snippet:
        return None

    now = datetime.now(timezone.utc)

    # ── Relative time expressions (English, French, German) ─

    # "posted X hours ago" / "il y a X heures" / "vor X Stunden" — treat as today
    hours_ago = re.search(
        r"(\d+)\s+(?:hours?\s+ago|heures?\s+(?:plus\s+t[ôo]t|pass[ée]es?)?|Stunden?\s+(?:her|zuvor))"
        r"|il\s+y\s+a\s+(\d+)\s+heures?"
        r"|vor\s+(\d+)\s+Stunden?",
        snippet, re.IGNORECASE,
    )
    if hours_ago:
        return now.strftime("%Y-%m-%d")

    # "X days ago" / "il y a X jours" / "vor X Tagen"
    days_ago = re.search(
        r"(\d+)\s+(?:days?\s+ago|jours?\s+(?:plus\s+t[ôo]t|pass[ée]s?)?|Tagen?\s+(?:her|zuvor))"
        r"|il\s+y\s+a\s+(\d+)\s+jours?"
        r"|vor\s+(\d+)\s+Tagen?",
        snippet, re.IGNORECASE,
    )
    if days_ago:
        delta = int(next(g for g in days_ago.groups() if g is not None))
        return (now - timedelta(days=delta)).strftime("%Y-%m-%d")

    # "X weeks ago" / "il y a X semaines" / "vor X Wochen"
    weeks_ago = re.search(
        r"(\d+)\s+(?:weeks?\s+ago|semaines?\s+(?:plus\s+t[ôo]t|pass[ée]es?)?|Wochen?\s+(?:her|zuvor))"
        r"|il\s+y\s+a\s+(\d+)\s+semaines?"
        r"|vor\s+(\d+)\s+Wochen?",
        snippet, re.IGNORECASE,
    )
    if weeks_ago:
        delta = int(next(g for g in weeks_ago.groups() if g is not None)) * 7
        return (now - timedelta(days=delta)).strftime("%Y-%m-%d")

    # "X months ago" / "il y a X mois" / "vor X Monaten"
    months_ago = re.search(
        r"(\d+)\s+(?:months?\s+ago|mois\s+(?:plus\s+t[ôo]t|pass[ée]s?)?|Monaten?\s+(?:her|zuvor))"
        r"|il\s+y\s+a\s+(\d+)\s+mois"
        r"|vor\s+(\d+)\s+Monaten?",
        snippet, re.IGNORECASE,
    )
    if months_ago:
        delta = int(next(g for g in months_ago.groups() if g is not None)) * 30
        return (now - timedelta(days=delta)).strftime("%Y-%m-%d")

    # ── Absolute date formats ───────────────────────────────

    # ISO format: 2025-02-15
    iso_match = re.search(r"(\d{4}-\d{2}-\d{2})", snippet)
    if iso_match:
        try:
            datetime.strptime(iso_match.group(1), "%Y-%m-%d")
            return iso_match.group(1)
        except ValueError:
            pass

    # Named month: Feb 15, 2025 or February 15, 2025
    month_match = re.search(
        r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{1,2}),?\s+(\d{4})",
        snippet, re.IGNORECASE,
    )
    if month_match:
        try:
            parsed = datetime.strptime(
                f"{month_match.group(1)[:3]} {month_match.group(2)} {month_match.group(3)}",
                "%b %d %Y",
            )
            return parsed.strftime("%Y-%m-%d")
        except ValueError:
            pass

    # French month names: "15 février 2026" or "février 2026"
    _FR_MONTHS = {
        "janvier": 1, "février": 2, "fevrier": 2, "mars": 3,
        "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
        "août": 8, "aout": 8, "septembre": 9, "octobre": 10,
        "novembre": 11, "décembre": 12, "decembre": 12,
    }
    fr_match = re.search(
        r"(\d{1,2})\s+(janvier|f[ée]vrier|fevrier|mars|avril|mai|juin|juillet|ao[ûu]t|septembre|octobre|novembre|d[ée]cembre|decembre)\s+(\d{4})",
        snippet, re.IGNORECASE,
    )
    if fr_match:
        day = int(fr_match.group(1))
        month_name = fr_match.group(2).lower().replace("é", "e").replace("û", "u")
        month_num = _FR_MONTHS.get(month_name)
        year = int(fr_match.group(3))
        if month_num:
            try:
                return datetime(year, month_num, day).strftime("%Y-%m-%d")
            except ValueError:
                pass

    # French month-year only: "février 2026" (no day — default to 1st)
    fr_month_only = re.search(
        r"(janvier|f[ée]vrier|fevrier|mars|avril|mai|juin|juillet|ao[ûu]t|septembre|octobre|novembre|d[ée]cembre|decembre)\s+(\d{4})",
        snippet, re.IGNORECASE,
    )
    if fr_month_only:
        month_name = fr_month_only.group(1).lower().replace("é", "e").replace("û", "u")
        month_num = _FR_MONTHS.get(month_name)
        year = int(fr_month_only.group(2))
        if month_num:
            try:
                return datetime(year, month_num, 1).strftime("%Y-%m-%d")
            except ValueError:
                pass

    # German month names: "15. Februar 2026" or "Februar 2026"
    _DE_MONTHS = {
        "januar": 1, "februar": 2, "märz": 3, "maerz": 3,
        "april": 4, "mai": 5, "juni": 6, "juli": 7,
        "august": 8, "september": 9, "oktober": 10,
        "november": 11, "dezember": 12,
    }
    de_match = re.search(
        r"(\d{1,2})\.?\s+(Januar|Februar|M[äa]rz|Maerz|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)\s+(\d{4})",
        snippet, re.IGNORECASE,
    )
    if de_match:
        day = int(de_match.group(1))
        month_name = de_match.group(2).lower()
        month_num = _DE_MONTHS.get(month_name)
        year = int(de_match.group(3))
        if month_num:
            try:
                return datetime(year, month_num, day).strftime("%Y-%m-%d")
            except ValueError:
                pass

    # German month-year only: "Februar 2026" (no day — default to 1st)
    de_month_only = re.search(
        r"(Januar|Februar|M[äa]rz|Maerz|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)\s+(\d{4})",
        snippet, re.IGNORECASE,
    )
    if de_month_only:
        month_name = de_month_only.group(1).lower()
        month_num = _DE_MONTHS.get(month_name)
        year = int(de_month_only.group(2))
        if month_num:
            try:
                return datetime(year, month_num, 1).strftime("%Y-%m-%d")
            except ValueError:
                pass

    # European format: DD/MM/YYYY
    dmy_match = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", snippet)
    if dmy_match:
        try:
            parsed = datetime.strptime(dmy_match.group(0), "%d/%m/%Y")
            return parsed.strftime("%Y-%m-%d")
        except ValueError:
            pass

    return None

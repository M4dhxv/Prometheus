"""
04_cluster.py — Stage 4: Cluster Aggregation.

Groups scored leads by normalised company name, boosts scores for
companies with multiple independent signals, and produces a single
representative row per company in data/clustered_leads.csv.
"""

import re
import logging
from typing import List, Dict, Optional
from collections import defaultdict

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config
from utils.csv_store import read_csv, write_csv, write_rejection

logger = logging.getLogger(__name__)

# Legal suffixes to strip during normalisation
# Includes English, French, German, and Swiss entity types
_LEGAL_SUFFIXES = [
    "limited", "ltd", "gmbh", "sas", "sa", "ag", "nv", "bv",
    "inc", "corp", "corporation", "plc", "se", "oy", "ab",
    # French
    "sarl", "sàrl", "eurl", "sasu", "sci", "snc",
    # German / Swiss
    "kg", "ohg", "ug", "eg", "ev", "e v", "gbr",
    "gmbh co kg", "gmbh und co kg",
]


def _normalise_company_name(name: str) -> str:
    """
    Normalise a company name for fuzzy matching.

    Steps:
    1. Lowercase
    2. Strip legal suffixes (Ltd, GmbH, etc.)
    3. Strip punctuation
    4. Collapse whitespace

    Args:
        name: Raw company name string.

    Returns:
        Normalised string for comparison.
    """
    if not name:
        return ""

    n = name.lower().strip()

    # Strip legal suffixes (at end of string, possibly with period)
    for suffix in _LEGAL_SUFFIXES:
        pattern = r"\b" + re.escape(suffix) + r"\.?\s*$"
        n = re.sub(pattern, "", n)

    # Strip punctuation
    n = re.sub(r"[^\w\s]", "", n)

    # Collapse whitespace
    n = re.sub(r"\s+", " ", n).strip()

    return n


def _names_match(a: str, b: str) -> bool:
    """
    Check if two normalised company names match.

    Two names match if:
    - They are identical after normalisation, OR
    - One contains the other (and the shorter is at least 4 chars)

    Args:
        a: Normalised name A.
        b: Normalised name B.

    Returns:
        True if the names should be clustered together.
    """
    if not a or not b:
        return False

    if a == b:
        return True

    # Containment check — shorter must be meaningful (4+ chars)
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if len(shorter) >= 4 and shorter in longer:
        return True

    return False


def _find_cluster_key(name: str, clusters: Dict[str, List]) -> Optional[str]:
    """
    Find an existing cluster key that matches the given name.

    Args:
        name:     Normalised company name to look up.
        clusters: Current dict of cluster_key → list of rows.

    Returns:
        Matching cluster key string, or None if no match.
    """
    for key in clusters:
        if _names_match(name, key):
            return key
    return None


def _select_most_urgent(urgencies: List[str]) -> str:
    """
    Return the most urgent value from a list of urgency strings.

    Priority: immediate > 1-3 months > 6+ months > unknown

    Returns normalized urgency string for consistent CSV output.
    """
    priority = {"immediate": 0, "1-3 months": 1, "6+ months": 2, "unknown": 3}
    # Map from lowercase to canonical form
    canonical = {"immediate": "immediate", "1-3 months": "1-3 months", "6+ months": "6+ months", "unknown": "unknown"}
    best = "unknown"
    best_rank = 99

    for u in urgencies:
        normalized = u.strip().lower() if u else "unknown"
        rank = priority.get(normalized, 99)
        if rank < best_rank:
            best_rank = rank
            best = canonical.get(normalized, u)

    return best


def _select_earliest_date(dates: List[str]) -> str:
    """
    Return the earliest signal_date from a list of date strings.

    Skips empty/null values. Returns empty string if none valid.
    """
    valid = []
    for d in dates:
        if d and d not in ("null", "None", ""):
            valid.append(d)

    if not valid:
        return ""

    valid.sort()
    return valid[0]


def run() -> str:
    """
    Execute Stage 4: cluster scored leads by company.

    Returns:
        Path to the output CSV file.
    """
    output_path = config.CLUSTERED_CSV

    logger.info("=" * 60)
    logger.info("STAGE 4 — Cluster Aggregation")
    logger.info("=" * 60)

    # Read scored leads
    scored = read_csv(config.SCORED_CSV)
    logger.info(f"Scored leads loaded: {len(scored)}")

    if not scored:
        logger.warning("No scored leads to cluster. Writing empty output.")
        write_csv(output_path, [], config.CLUSTERED_FIELDS)
        return str(output_path)

    # ── HARD GATE: drop any signal with blank/empty company name ──
    before_gate = len(scored)
    rejected_rows = []
    
    scored_filtered = []
    for r in scored:
        if r.get("company_name", "").strip() and r["company_name"].strip().lower() not in ("unknown", "null", "none", "n/a", ""):
            scored_filtered.append(r)
        else:
            rejected_rows.append(r)
    
    scored = scored_filtered
    dropped = before_gate - len(scored)
    logger.info(f"Hard gate: dropped {dropped} signals with blank/unknown company_name")
    logger.info(f"Signals after gate: {len(scored)}")
    
    # Log rejections
    if rejected_rows:
        rejection_path = config.REJECTED_DIR / "stage_4_hard_gate_rejected.csv"
        for rejected in rejected_rows:
            write_rejection(rejection_path, "Stage 4 Hard Gate", rejected, "blank_company_name",
                          config.REJECTION_FIELDS)

    # ── Group by normalised company name ────────────────────
    clusters: Dict[str, List[Dict]] = {}

    for row in scored:
        company = row.get("company_name", "") or ""
        norm = _normalise_company_name(company)

        if not norm:
            # Should not happen after hard gate, but safety net
            continue

        existing_key = _find_cluster_key(norm, clusters)
        if existing_key:
            clusters[existing_key].append(row)
        else:
            clusters[norm] = [row]

    logger.info(f"Companies after clustering: {len(clusters)}")

    # ── Build clustered output ──────────────────────────────
    clustered_rows = []

    for cluster_key, signals in clusters.items():
        signal_count = len(signals)

        # Parse final_intent_scores
        scores = []
        for s in signals:
            try:
                scores.append(float(s.get("final_intent_score", 0)))
            except (ValueError, TypeError):
                scores.append(0.0)

        # Base score = average of all final_intent_scores
        base_score = round(sum(scores) / len(scores), 1) if scores else 0.0

        # Cluster boost multiplier
        if signal_count >= 3:
            boost = config.CLUSTER_BOOST.get(3, 1.50)
        else:
            boost = config.CLUSTER_BOOST.get(signal_count, 1.00)

        composite = base_score * boost

        # Cross-source bonus: signals from BOTH source types
        source_types = set(s.get("source_type", "") for s in signals)
        cross_source = len(source_types) >= 2
        if cross_source:
            composite += config.CLUSTER_CROSS_SOURCE_BONUS

        # Cap at 10.0
        composite = min(composite, 10.0)
        composite = round(composite, 1)

        # Boost description for logging
        boost_desc = f"{boost}x"
        if cross_source:
            boost_desc += f" + {config.CLUSTER_CROSS_SOURCE_BONUS} cross-source"

        # Select representative record (highest final_intent_score)
        best = max(signals, key=lambda s: float(s.get("final_intent_score", 0)))

        # Aggregate all source URLs (pipe-separated)
        all_urls = "|".join(s.get("url", "") for s in signals if s.get("url"))

        # Most urgent urgency
        urgencies = [s.get("urgency", "unknown") for s in signals]
        best_urgency = _select_most_urgent(urgencies)

        # Earliest signal date
        dates = [s.get("signal_date", "") for s in signals]
        earliest_date = _select_earliest_date(dates)

        row = {
            "company_name": best.get("company_name", ""),
            "country": best.get("country", ""),
            "industry": best.get("industry", ""),
            "company_size": best.get("company_size", ""),
            "buyer_role": best.get("buyer_role", ""),
            "buyer_seniority": best.get("buyer_seniority", ""),
            "pain_category": best.get("pain_category", ""),
            "pain_evidence": best.get("pain_evidence", ""),
            "buying_trigger": best.get("buying_trigger", ""),
            "urgency": best_urgency,
            "raw_intent_score": best.get("raw_intent_score", ""),
            "final_intent_score": best.get("final_intent_score", ""),
            "signal_date": earliest_date,
            "days_since_posted": best.get("days_since_posted", ""),
            "recency_multiplier": best.get("recency_multiplier", ""),
            "intent_reasoning": best.get("intent_reasoning", ""),
            "outreach_angle": best.get("outreach_angle", ""),
            "icp_segment": best.get("icp_segment", "no_match"),
            "icp_segment_confidence": best.get("icp_segment_confidence", "low"),
            "icp_confidence": best.get("icp_confidence", "low"),
            "icp_match_reason": best.get("icp_match_reason", ""),
            "signal_count": signal_count,
            "base_score": base_score,
            "cluster_boost_applied": boost_desc,
            "composite_score": composite,
            "all_source_urls": all_urls,
            # Rich fields carried forward from LinkedIn Jobs
            "company_website": best.get("company_website", ""),
            "company_description": best.get("company_description", ""),
            "company_employee_count": best.get("company_employee_count", ""),
            "company_linkedin_url": best.get("company_linkedin_url", ""),
            "job_poster_name": best.get("job_poster_name", ""),
            "job_poster_title": best.get("job_poster_title", ""),
            "job_poster_profile_url": best.get("job_poster_profile_url", ""),
        }

        clustered_rows.append(row)
        company_display = row["company_name"] or cluster_key
        logger.info(f"  {company_display}: {signal_count} signals | base={base_score} | boost={boost_desc} | composite={composite}")

    # Sort by composite score descending
    clustered_rows.sort(key=lambda r: float(r.get("composite_score", 0)), reverse=True)

    # Save
    write_csv(output_path, clustered_rows, config.CLUSTERED_FIELDS)

    logger.info("-" * 60)
    logger.info(f"Clustering complete:")
    logger.info(f"  Input signals: {len(scored)}")
    logger.info(f"  Output companies: {len(clustered_rows)}")
    multi = sum(1 for r in clustered_rows if int(r.get("signal_count", 1)) > 1)
    logger.info(f"  Multi-signal companies: {multi}")
    logger.info(f"Output: {output_path}")

    return str(output_path)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    run()

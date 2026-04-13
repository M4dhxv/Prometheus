"""
05_export.py — Stage 5: Final Export.

Reads validated leads (Stage 4c removed — no DM), applies soft
country-distribution weighting, deduplicates on source URL (keeps
highest score), ranks by adjusted composite score, and exports the
final CSV with a comprehensive console summary.
"""

import logging
from datetime import datetime, timezone
from typing import List, Dict, Optional
from collections import Counter

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config
from utils.csv_store import read_csv, write_csv, write_rejection

logger = logging.getLogger(__name__)


def _apply_country_distribution(leads: List[Dict], weights: Dict[str, float]) -> List[Dict]:
    """
    Apply soft country distribution weighting.

    Strategy:
    - Sort all leads by composite_score descending.
    - Never discard a high-scoring lead (8.0+) to meet distribution targets.
    - For leads below 8.0, prefer leads from under-represented countries.
    - Distribution is a soft target, not a hard cap.

    Args:
        leads:   List of clustered lead dicts sorted by composite_score desc.
        weights: Target country proportions (e.g. {"UK": 0.32, ...}).

    Returns:
        Reordered list of leads respecting soft distribution targets.
    """
    total = len(leads)
    if total == 0:
        return leads

    # Calculate target counts per country
    targets = {c: max(1, int(total * w)) for c, w in weights.items()}

    # Separate elite leads (8.0+) from the rest
    elite = []
    pool = []
    for lead in leads:
        try:
            score = float(lead.get("adjusted_composite_score", lead.get("composite_score", 0)))
        except (ValueError, TypeError):
            score = 0
        if score >= 8.0:
            elite.append(lead)
        else:
            pool.append(lead)

    # Count how many elite leads each country already has
    country_counts = Counter()
    for lead in elite:
        country = lead.get("country", "Other")
        country_counts[country] += 1

    # Fill remaining slots from pool, preferring under-represented countries
    selected_from_pool = []
    remaining_pool = []

    for lead in pool:
        country = lead.get("country", "Other")
        target = targets.get(country, 1)
        if country_counts[country] < target:
            selected_from_pool.append(lead)
            country_counts[country] += 1
        else:
            remaining_pool.append(lead)

    # Add any remaining leads that weren't selected yet
    # (we never discard leads, just reorder)
    final = elite + selected_from_pool + remaining_pool

    return final


def run(run_name: Optional[str] = None, country: Optional[str] = None, run_folder=None) -> str:
    """
    Execute Stage 5: export final ranked lead list.

    Args:
        run_name:   Optional label for this run. Included in filename when no run_folder.
        country:    Optional country filter. Included in filename when no run_folder.
        run_folder: Path to the run snapshot folder. Export is written there as fpa_leads.csv.

    Returns:
        Path to the final export CSV file.
    """
    logger.info("=" * 60)
    logger.info("STAGE 5 — Final Export")
    logger.info("=" * 60)

    # Prefer enriched_leads.csv (Stage 4c output with DM names) when it exists,
    # fall back to validated_companies.csv (Stage 4b output) otherwise.
    if config.ENRICHED_CSV.exists():
        enriched = read_csv(config.ENRICHED_CSV)
        if enriched:
            logger.info(f"Reading from enriched_leads.csv (Stage 4c): {len(enriched)} leads")
        else:
            enriched = read_csv(config.VALIDATED_CSV)
            logger.info(f"enriched_leads.csv empty — falling back to validated_companies.csv: {len(enriched)} leads")
    else:
        enriched = read_csv(config.VALIDATED_CSV)
        logger.info(f"No enriched_leads.csv — reading from validated_companies.csv: {len(enriched)} leads")

    if not enriched:
        logger.warning("No validated leads to export.")
        return ""

    # ── Dedup on source URL: keep highest adjusted_composite_score ──
    seen_urls = {}
    deduped = []
    duplicates_removed = []
    
    for lead in enriched:
        urls_str = lead.get("all_source_urls", "")
        urls = [u.strip() for u in urls_str.split("|") if u.strip()] if urls_str else []
        try:
            score = float(lead.get("adjusted_composite_score", lead.get("composite_score", 0)))
        except (ValueError, TypeError):
            score = 0.0

        is_dup = False
        for url in urls:
            if url in seen_urls:
                # Keep the one with higher score
                existing_idx, existing_score = seen_urls[url]
                if score > existing_score:
                    # Replace the existing entry
                    removed_lead = deduped[existing_idx]
                    deduped[existing_idx] = None  # mark for removal
                    if removed_lead:
                        duplicates_removed.append(removed_lead)
                        write_rejection(config.REJECTED_DIR / "stage_5_dedup_rejected.csv",
                                      "Stage 5 Dedup", removed_lead, "duplicate_source_url_lower_score",
                                      config.REJECTION_FIELDS)
                    seen_urls[url] = (len(deduped), score)
                else:
                    is_dup = True
                    duplicates_removed.append(lead)
                    write_rejection(config.REJECTED_DIR / "stage_5_dedup_rejected.csv",
                                  "Stage 5 Dedup", lead, "duplicate_source_url_lower_score",
                                  config.REJECTION_FIELDS)
                    break

        if not is_dup:
            idx = len(deduped)
            deduped.append(lead)
            for url in urls:
                seen_urls[url] = (idx, score)

    # Remove None entries from dedup replacements
    enriched = [r for r in deduped if r is not None]
    logger.info(f"After URL dedup: {len(enriched)} leads")
    if duplicates_removed:
        logger.info(f"Duplicates removed: {len(duplicates_removed)}")

    # Sort by adjusted_composite_score descending
    enriched.sort(
        key=lambda r: float(r.get("adjusted_composite_score", r.get("composite_score", 0))),
        reverse=True
    )

    # Apply country distribution weighting
    leads = _apply_country_distribution(enriched, config.COUNTRY_WEIGHTS)

    # Build export rows with final column names and ranking
    export_rows = []
    for rank, lead in enumerate(leads, 1):
        try:
            _adj = float(lead.get("adjusted_composite_score", lead.get("composite_score", 0)) or 0)
            _comp = float(lead.get("composite_score", 0) or 0)
            _icp_conf = lead.get("icp_segment_confidence", "")
            requires_review = "Yes" if (_adj >= 9.0 or _comp >= 9.0) and _icp_conf == "medium" else "No"
        except (ValueError, TypeError):
            requires_review = "No"
        row = {
            "Rank": rank,
            "ICP Segment": lead.get("icp_segment", ""),
            "ICP Segment Confidence": lead.get("icp_segment_confidence", ""),
            "ICP Confidence": lead.get("icp_confidence", ""),
            "ICP Match Reason": lead.get("icp_match_reason", ""),
            "Company Name": lead.get("company_name", ""),
            "Country": lead.get("country", ""),
            "Industry": lead.get("industry", ""),
            "Company Size": lead.get("company_size", ""),
            "What Company Does": lead.get("company_what_they_do", ""),
            "Estimated Employees": lead.get("estimated_employee_count", ""),
            "Company Website": lead.get("company_website", lead.get("homepage_url", "")),
            "Company LinkedIn": lead.get("company_linkedin_url", ""),
            "Client Type": lead.get("client_type", ""),
            "Finance Complexity": lead.get("finance_complexity", ""),
            "Growth Signals": lead.get("growth_signals", ""),
            "Buyer Role": lead.get("buyer_role", ""),
            "Buyer Seniority": lead.get("buyer_seniority", ""),
            "Job Poster Name": lead.get("job_poster_name", ""),
            "Job Poster Title": lead.get("job_poster_title", ""),
            "Job Poster LinkedIn": lead.get("job_poster_profile_url", ""),
            "Pain Category": lead.get("pain_category", ""),
            "Raw Intent Score": lead.get("raw_intent_score", ""),
            "Days Since Posted": lead.get("days_since_posted", ""),
            "Recency Multiplier": lead.get("recency_multiplier", ""),
            "Final Intent Score": lead.get("final_intent_score", ""),
            "Signal Count": lead.get("signal_count", ""),
            "Composite Score": lead.get("composite_score", ""),
            "Company Fit Score": lead.get("company_fit_score", ""),
            "Company Fit Multiplier": lead.get("company_fit_multiplier", ""),
            "Adjusted Composite Score": lead.get("adjusted_composite_score", ""),
            "Requires Manual Review": requires_review,
            "Cluster Boost Applied": lead.get("cluster_boost_applied", ""),
            "Buying Trigger": lead.get("buying_trigger", ""),
            "Urgency": lead.get("urgency", ""),
            "Pain Evidence": lead.get("pain_evidence", ""),
            "Outreach Angle": lead.get("outreach_angle", ""),
            "Signal Date": lead.get("signal_date", ""),
            "Source URLs": lead.get("all_source_urls", ""),
        }
        export_rows.append(row)

    # Determine output path
    if run_folder is not None:
        from pathlib import Path as _Path
        output_path = _Path(run_folder) / "fpa_leads.csv"
    else:
        # Fallback: write to data/exports/ with descriptive filename
        date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
        parts = ["fpa_leads", date_str]
        if country:
            parts.append(country.lower().replace(" ", "_"))
        if run_name:
            parts.append(run_name.lower().replace(" ", "_"))
        filename = "_".join(parts) + ".csv"
        config.EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
        output_path = config.EXPORTS_DIR / filename

    _export_fields = list(config.EXPORT_FIELDS)
    _export_fields.insert(_export_fields.index("Adjusted Composite Score") + 1, "Requires Manual Review")
    write_csv(output_path, export_rows, _export_fields)

    # ── Print comprehensive summary ──────────────────────────
    _print_summary(export_rows, enriched)

    logger.info(f"Output: {output_path}")
    return str(output_path)


def _print_summary(rows: List[Dict], raw_enriched: List[Dict]) -> None:
    """
    Print a comprehensive summary of the export to console.

    Args:
        rows:          List of export row dicts.
        raw_enriched:  Raw enriched lead dicts (for validation stats).
    """
    total = len(rows)

    # Average adjusted composite score
    scores = []
    for r in rows:
        try:
            scores.append(float(r.get("Adjusted Composite Score", r.get("Composite Score", 0))))
        except (ValueError, TypeError):
            pass
    avg_score = round(sum(scores) / len(scores), 1) if scores else 0.0

    # ICP segment breakdown
    icp_counts = Counter(r.get("ICP Segment", "Unknown") for r in rows)

    # Country breakdown
    country_counts = Counter(r.get("Country", "Other") for r in rows)

    # Pain category breakdown
    pain_counts = Counter(r.get("Pain Category", "Unknown") for r in rows)

    # Score distribution
    elite_count = sum(1 for s in scores if s >= 9.0)
    strong_count = sum(1 for s in scores if 7.0 <= s < 9.0)
    warm_count = sum(1 for s in scores if 5.0 <= s < 7.0)

    # Requires Manual Review count
    review_count = sum(1 for r in rows if r.get("Requires Manual Review", "") == "Yes")
    review_pct = round((review_count / total * 100), 1) if total > 0 else 0

    # Company website coverage (V2 metric — replaces DM coverage)
    website_found = sum(
        1 for r in rows
        if r.get("Company Website", "").strip()
    )
    linkedin_found = sum(
        1 for r in rows
        if r.get("Company LinkedIn", "").strip()
    )
    job_poster_found = sum(
        1 for r in rows
        if r.get("Job Poster Name", "").strip()
    )

    # Company validation stats
    validated_count = sum(
        1 for r in raw_enriched
        if r.get("validation_status") == "validated"
    )
    homepage_not_found_count = sum(
        1 for r in raw_enriched
        if r.get("validation_status") == "homepage_not_found"
    )
    # Disqualified companies were removed in Stage 4b
    disqualified_count = 0

    # Top 5
    top5 = rows[:5]

    print("\n")
    print("─" * 50)
    print("FPA LEAD INTELLIGENCE — RUN COMPLETE")
    print("─" * 50)
    print(f"Total leads exported: {total}")
    print(f"Average adjusted composite score: {avg_score}")

    print()
    print("By ICP segment:")
    for segment in ["scale_up_founder", "large_sme_finance", "boutique_ceo", "no_match"]:
        count = icp_counts.get(segment, 0)
        print(f"  {segment + ':':30s} {count} leads")

    print()
    print("By country:")
    for country in ["UK", "Germany", "France", "Switzerland", "Ireland", "Luxembourg"]:
        count = country_counts.get(country, 0)
        target_pct = config.COUNTRY_WEIGHTS.get(country, 0) * 100
        actual_pct = round((count / total * 100), 1) if total > 0 else 0
        print(f"  {country + ':':15s} {count} leads ({actual_pct}% of target {target_pct:.0f}%)")
    # Print any other countries
    for country, count in sorted(country_counts.items()):
        if country not in ["UK", "Germany", "France", "Switzerland", "Ireland", "Luxembourg"]:
            print(f"  {country + ':':15s} {count} leads")

    print()
    print("By pain category:")
    for cat, count in pain_counts.most_common():
        print(f"  {cat}: {count} leads")

    print()
    print("Score distribution:")
    print(f"  9.0–10.0 (Elite):  {elite_count} leads")
    print(f"  7.0–8.9  (Strong): {strong_count} leads")
    print(f"  5.0–6.9  (Warm):   {warm_count} leads")

    print()
    print(f"Requires Manual Review: {review_count} leads ({review_pct}%)")

    print()
    print("Data enrichment coverage:")
    website_pct = round((website_found / total * 100), 1) if total > 0 else 0
    linkedin_pct = round((linkedin_found / total * 100), 1) if total > 0 else 0
    poster_pct = round((job_poster_found / total * 100), 1) if total > 0 else 0
    print(f"  Company website found:    {website_found} leads ({website_pct}%)")
    print(f"  Company LinkedIn found:   {linkedin_found} leads ({linkedin_pct}%)")
    print(f"  Job poster identified:    {job_poster_found} leads ({poster_pct}%)")

    print()
    print("Company validation:")
    print(f"  Validated with homepage:  {validated_count}")
    print(f"  Homepage not found:       {homepage_not_found_count}")
    print(f"  Disqualified:             {disqualified_count}")

    print()
    print("Top 5 leads:")
    for i, lead in enumerate(top5, 1):
        company = lead.get("Company Name", "Unknown")
        icp = lead.get("ICP Segment", "?")
        country = lead.get("Country", "?")
        score = lead.get("Adjusted Composite Score", lead.get("Composite Score", "?"))
        website = lead.get("Company Website", "")
        web_display = website[:40] if website else "No website"
        print(f"  {i}. {company} | {icp} | {country} | {score} | {web_display}")

    print("─" * 50)
    print()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    run()

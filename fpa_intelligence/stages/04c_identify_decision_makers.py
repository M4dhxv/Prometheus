"""
04c_identify_decision_makers.py — Stage 4c: Decision Maker Identification.

For each validated company, searches for the specific named person
the sales team will contact. Uses Apify to find LinkedIn profiles,
then Gemini to extract and validate the decision-maker identity.

INPUT:  data/validated_companies.csv
OUTPUT: data/enriched_leads.csv
"""

import time
import logging
from typing import List, Dict, Optional

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config
from utils.gemini_client import call_gemini
from utils.apify_client import run_search
from utils.csv_store import read_csv, write_csv

logger = logging.getLogger(__name__)


# ── System prompt for decision maker identification ─────────

DM_SYSTEM_PROMPT = """You are a B2B sales researcher identifying named decision-makers from LinkedIn search snippets.

Snippets may be in English, French, or German. Extract names and roles regardless of language.
Return ALL JSON output fields in English. Translate role titles to their English equivalents
(e.g. "Directeur Financier" → "Finance Director", "Finanzleiter" → "Head of Finance").

Priority order for buyer roles by ICP segment:

Scale-Up Founder: Founder > CEO > Co-Founder
Large SME Finance Leader: CFO > Finance Director > Head of FP&A > Head of Finance > VP Finance > Head of Digital Transformation > Financial Controller
Accounting Boutique CEO: CEO > Managing Partner > Founder > Director

Rules:
- Only extract names that appear explicitly in the search snippets
- Never invent, guess, or infer a name that is not present
- If multiple people found, select the most senior matching the segment priority
- Return decision_maker_found: false if no name can be confirmed with confidence

Return ONLY valid JSON. No preamble. No markdown. Raw JSON only."""


def _build_dm_search_query(company_name: str, country: str, icp_segment: str) -> str:
    """
    Build the primary LinkedIn search query for a decision maker.
    Includes local-language role titles for French/German markets.

    Args:
        company_name: The company to search for.
        country:      The company's country.
        icp_segment:  Confirmed ICP segment.

    Returns:
        Search query string.
    """
    languages = config.COUNTRY_LANGUAGES.get(country, ["english"])
    segment_lower = icp_segment.lower() if icp_segment else ""

    # Base English roles
    if "scale-up" in segment_lower or "founder" in segment_lower:
        role_parts = ['"Founder"', '"CEO"', '"Co-Founder"']
    elif "boutique" in segment_lower or "accounting" in segment_lower:
        role_parts = ['"CEO"', '"Managing Partner"', '"Founder"']
    elif "large sme" in segment_lower or "finance leader" in segment_lower:
        role_parts = [
            '"CFO"', '"Finance Director"', '"Head of FP&A"',
            '"Head of Finance"', '"Head of Digital Transformation"',
        ]
    else:
        role_parts = ['"CFO"', '"Finance Director"', '"CEO"', '"Founder"']

    # Add French role titles for French-speaking markets
    if "french" in languages:
        if "scale-up" in segment_lower or "founder" in segment_lower:
            role_parts += ['"Fondateur"', '"Directeur Général"']
        elif "boutique" in segment_lower or "accounting" in segment_lower:
            role_parts += ['"Associé"', '"Directeur Général"', '"Fondateur"']
        elif "large sme" in segment_lower or "finance leader" in segment_lower:
            role_parts += ['"DAF"', '"Directeur Financier"', '"Responsable FP&A"']
        else:
            role_parts += ['"DAF"', '"Directeur Financier"', '"Directeur Général"']

    # Add German role titles for German-speaking markets
    if "german" in languages:
        if "scale-up" in segment_lower or "founder" in segment_lower:
            role_parts += ['"Gründer"', '"Geschäftsführer"']
        elif "boutique" in segment_lower or "accounting" in segment_lower:
            role_parts += ['"Geschäftsführer"', '"Gründer"']
        elif "large sme" in segment_lower or "finance leader" in segment_lower:
            role_parts += ['"Finanzleiter"', '"Finanzvorstand"', '"Kaufmännischer Leiter"']
        else:
            role_parts += ['"Finanzleiter"', '"Geschäftsführer"']

    roles = '(' + ' OR '.join(role_parts) + ')'
    return f'site:linkedin.com "{company_name}" {roles} "{country}"'


def _build_fallback_query(company_name: str, buyer_role: str, country: str) -> str:
    """
    Build a fallback search query using the buyer_role from scoring.

    Args:
        company_name: The company name.
        buyer_role:   The buyer role from Gemini scoring.
        country:      The company's country.

    Returns:
        Fallback search query string.
    """
    return f'"{company_name}" "{buyer_role}" linkedin "{country}"'


def _build_dm_user_message(row: Dict, combined_snippets: str) -> str:
    """
    Build the Gemini user message for decision maker identification.

    Args:
        row:               Validated lead row dict.
        combined_snippets: All search snippets concatenated.

    Returns:
        Formatted user message string.
    """
    company = row.get("company_name", "Unknown")
    country = row.get("country", "Unknown")
    icp_segment = row.get("icp_segment_confirmed", row.get("icp_segment", "Unknown"))
    buyer_role = row.get("buyer_role", "")

    return f"""Company: {company}
Country: {country}
ICP Segment: {icp_segment}
Target buyer role: {buyer_role}

LinkedIn search snippets:
{combined_snippets}

Return this exact JSON:
{{
  "decision_maker_found": true or false,
  "decision_maker_name": "Full Name or null",
  "decision_maker_role": "exact role title as found in snippet or null",
  "decision_maker_seniority": "C-suite / Director / Manager / Founder or null",
  "linkedin_url": "full LinkedIn profile URL if present in snippets, else null",
  "confidence": "high / medium / low",
  "confidence_reasoning": "one sentence — why you are or are not confident in this identification"
}}"""


def _sanitize_dm_str(value) -> str:
    """Safely convert a Gemini response value to a CSV-safe string."""
    if value is None or str(value).strip().lower() in ("null", "none"):
        return ""
    return str(value)


def _set_no_dm(row: Dict) -> None:
    """
    Set all decision maker fields to empty/false defaults.

    Args:
        row: Row dict to modify in place.
    """
    row["decision_maker_found"] = "false"
    row["decision_maker_name"] = ""
    row["decision_maker_role"] = ""
    row["decision_maker_seniority"] = ""
    row["linkedin_url"] = ""
    row["dm_confidence"] = ""
    row["dm_confidence_reasoning"] = ""


def run() -> str:
    """
    Execute Stage 4c: identify decision makers via Apify + Gemini.

    Returns:
        Path to the output CSV file.
    """
    output_path = config.ENRICHED_CSV

    logger.info("Stage 4c: Starting decision maker identification")

    if not os.path.exists(config.VALIDATED_CSV):
        logger.error(f"Stage 4c: Input file not found: {config.VALIDATED_CSV}")
        return

    rows = read_csv(config.VALIDATED_CSV)
    logger.info(f"Stage 4c: Loaded {len(rows)} companies from validated_companies.csv")

    existing_enriched = read_csv(output_path) if output_path.exists() else []
    existing = {
        r.get("company_name", "").strip().lower()
        for r in existing_enriched if r.get("company_name")
    }
    logger.info(f"Stage 4c: {len(existing)} companies already in enriched_leads.csv — skipping")

    to_process = [r for r in rows if r.get("company_name", "").strip().lower() not in existing]
    logger.info(f"Stage 4c: {len(to_process)} companies to process")

    if not to_process:
        logger.info("No new companies to enrich. Stage 4c complete.")
        return str(output_path)

    new_enriched = []
    dm_found_count = 0
    dm_not_found_count = 0

    for i, row in enumerate(to_process, 1):
        company = row.get("company_name", "Unknown")
        country = row.get("country", "Unknown")
        icp_segment = row.get(
            "icp_segment_confirmed", row.get("icp_segment", "Unknown")
        )
        buyer_role = row.get("buyer_role", "")

        logger.info(f"[{i}/{len(to_process)}] Finding DM for: {company} ({country})")

        # Step 1: Primary Apify search
        primary_query = _build_dm_search_query(company, country, icp_segment)
        results = run_search(primary_query, max_results=config.DM_MAX_SEARCH_RESULTS)

        time.sleep(config.DM_SEARCH_DELAY_SECONDS)

        # Step 2: Fallback search if no results
        if not results and config.DM_SEARCH_FALLBACK_ENABLED and buyer_role:
            logger.info(f"  → Primary search returned no results, trying fallback...")
            fallback_query = _build_fallback_query(company, buyer_role, country)
            results = run_search(
                fallback_query, max_results=config.DM_MAX_SEARCH_RESULTS
            )
            time.sleep(config.DM_SEARCH_DELAY_SECONDS)

        # Step 3: Build combined snippets for Gemini
        if results:
            snippet_parts = []
            for j, r in enumerate(results, 1):
                url = r.get("url", "")
                title = r.get("title", "")
                snippet = r.get("snippet", "")
                snippet_parts.append(
                    f"Result {j}:\nURL: {url}\nTitle: {title}\nSnippet: {snippet}"
                )
            combined_snippets = "\n\n".join(snippet_parts)
        else:
            combined_snippets = "No search results found."

        # Step 4: Call Gemini for DM identification
        user_msg = _build_dm_user_message(row, combined_snippets)
        result = call_gemini(DM_SYSTEM_PROMPT, user_msg, model_name=config.GEMINI_MODEL)

        # Step 5: Build enriched row
        enriched_row = dict(row)

        dm_identified = False
        if result:
            dm_found_raw = result.get("decision_maker_found", False)
            if isinstance(dm_found_raw, str):
                dm_found_raw = dm_found_raw.strip().lower() in ("true", "1", "yes")

            if dm_found_raw:
                dm_name = _sanitize_dm_str(result.get("decision_maker_name"))
                dm_role = _sanitize_dm_str(result.get("decision_maker_role"))
                dm_seniority = _sanitize_dm_str(result.get("decision_maker_seniority"))
                linkedin = _sanitize_dm_str(result.get("linkedin_url"))
                confidence = _sanitize_dm_str(result.get("confidence", "low"))
                reasoning = _sanitize_dm_str(result.get("confidence_reasoning"))

                if dm_name:  # Only count as found if we got an actual name
                    enriched_row["decision_maker_found"] = "true"
                    enriched_row["decision_maker_name"] = dm_name
                    enriched_row["decision_maker_role"] = dm_role
                    enriched_row["decision_maker_seniority"] = dm_seniority
                    enriched_row["linkedin_url"] = linkedin
                    enriched_row["dm_confidence"] = confidence
                    enriched_row["dm_confidence_reasoning"] = reasoning

                    dm_found_count += 1
                    dm_identified = True
                    logger.info(
                        f"  DM Found: {company} → {dm_name} ({dm_role}) | "
                        f"Confidence: {confidence}"
                    )

        if not dm_identified:
            _set_no_dm(enriched_row)
            dm_not_found_count += 1
            logger.info(f"  No DM found: {company}")

        new_enriched.append(enriched_row)

        # Batch save every 10 records
        if len(new_enriched) % 10 == 0:
            batch_total = existing_enriched + new_enriched
            write_csv(output_path, batch_total, config.ENRICHED_FIELDS)
            logger.info(f"  ↳ Batch saved ({len(new_enriched)} enriched so far)")

        time.sleep(config.GEMINI_DELAY_SECONDS)

    # Final save
    all_enriched = existing_enriched + new_enriched
    write_csv(output_path, all_enriched, config.ENRICHED_FIELDS)

    logger.info("-" * 60)
    logger.info(f"Decision maker identification complete:")
    logger.info(f"  Companies processed: {len(new_enriched)}")
    logger.info(f"  DM found: {dm_found_count}")
    logger.info(f"  DM not found: {dm_not_found_count}")
    logger.info(f"  Total in enriched_leads.csv: {len(all_enriched)}")
    logger.info(f"Output: {output_path}")

    return str(output_path)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )
    run()

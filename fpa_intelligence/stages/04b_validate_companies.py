"""
04b_validate_companies.py — Stage 4b: Company Homepage Validation.

Fetches each company's homepage using Beautiful Soup and validates
structural fit using Gemini. Applies a company fit multiplier to
the composite score. Discards companies that fail fit criteria.

V2: If company_website exists from LinkedIn Jobs data, fetches that
directly (+ /about page) instead of wasting an Apify search credit.
Uses company_description and company_employee_count as extra context.

INPUT:  data/clustered_leads.csv
OUTPUT: data/validated_companies.csv
"""

import time
import logging
from typing import List, Dict, Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config
from utils.gemini_client import call_gemini
from utils.csv_store import read_csv, write_csv, write_rejection
from utils.homepage_scraper import get_homepage_url, fetch_homepage_text

logger = logging.getLogger(__name__)


# ── System prompt for company validation ────────────────────

VALIDATION_SYSTEM_PROMPT = """You are a B2B sales qualification analyst. Assess whether a company is a realistic buyer of an AI FP&A automation platform based on their homepage.

Homepage content may be in English, French, or German. Analyse in the original language.
Return ALL JSON output fields in English regardless of the homepage language.

The product: AI tool that connects to financial data and generates monthly reports with reasoning. Replaces manual Excel FP&A. Designed for companies with real operational and financial complexity.

THREE BUYER TYPES — a company is a good fit if they match ANY of these:

TYPE 1 — SCALE-UP (50–500 employees)
Fast-growing company where finance function is outgrowing spreadsheets.
Signs: funding announcements, rapid hiring, growth language, Series A/B mentions.

TYPE 2 — LARGE SME (500+ employees)
Established mid-market business with internal finance team.
Signs: multiple departments, established operations, enterprise clients, finance or transformation language.

TYPE 3 — ACCOUNTING BOUTIQUE (10–100 staff)
CFO-advisory, fractional CFO, or accounting firm serving business clients.
Signs: "we serve clients", "outsourced CFO", "management accounts", "fractional CFO", advisory services listed, multiple client references.
IMPORTANT: Validate based on their CLIENT complexity, not their own size. A 15-person boutique serving 40 SME clients is a high-fit buyer.

DISQUALIFY if:
- Solo freelancer or bookkeeper with no team
- Pure consumer / B2C with no operational complexity
- Charity or non-commercial with no revenue complexity
- So early-stage they have no finance function or clients yet
- Completely wrong sector with no financial reporting complexity

Return ONLY valid JSON. No preamble. No markdown. Raw JSON only."""


def _build_validation_message(row: Dict, homepage_url: str, homepage_text: str) -> str:
    """
    Build the Gemini user message for company validation.

    Now includes rich LinkedIn data when available.

    Args:
        row:           Clustered lead row dict.
        homepage_url:  The company's homepage URL.
        homepage_text: Extracted homepage text content.

    Returns:
        Formatted user message string.
    """
    company_name = row.get("company_name", "Unknown")
    icp_segment = row.get("icp_segment", "Unknown")

    # Build extra context from LinkedIn data
    extra_parts = []
    if row.get("company_description"):
        extra_parts.append(f"LinkedIn company description: {row['company_description'][:400]}")
    if row.get("company_employee_count"):
        extra_parts.append(f"LinkedIn employee count: {row['company_employee_count']}")
    extra_context = "\n".join(extra_parts)

    return f"""Company: {company_name}
ICP Segment (from signal scoring): {icp_segment}
Homepage URL: {homepage_url}
{extra_context}
Homepage content:
{homepage_text}

Return this exact JSON:
{{
  "company_what_they_do": "one clear sentence — what does this company do",
  "estimated_employee_count": "integer, range like 50-200, or unknown",
  "client_type": "SME / Mid-market / Enterprise / Mixed / Consumer / Unknown",
  "revenue_model": "SaaS / Services / Product / Mixed / Unknown",
  "finance_complexity": "high / medium / low / unknown",
  "growth_signals": "evidence of growth, funding, expansion on homepage — or null",
  "icp_segment_confirmed": "scale_up_founder / large_sme_finance / boutique_ceo / no_match",
  "company_fit_score": <integer 1-10>,
  "company_fit_reasoning": "2 sentences. Reference homepage content directly. For boutiques, comment on client base complexity.",
  "disqualify": true or false,
  "disqualify_reason": "reason if disqualified, else null"
}}

Company fit score guide:
10 — Perfect fit: right size/type, clear complexity, strong growth signals
8-9 — Strong fit: right sector and profile, operational complexity evident
6-7 — Moderate fit: plausible buyer, limited homepage evidence
4-5 — Weak fit: possible but unlikely — wrong size or low complexity
1-3 — Poor fit: consumer-facing, solo operator, wrong sector entirely"""


def _get_fit_multiplier(score: int) -> float:
    """
    Map company fit score to multiplier using config thresholds.

    Args:
        score: Company fit score (1-10).

    Returns:
        Multiplier float.
    """
    if score >= 8:
        return config.COMPANY_FIT_MULTIPLIERS["high"]
    elif score >= 6:
        return config.COMPANY_FIT_MULTIPLIERS["medium"]
    elif score >= config.COMPANY_FIT_DISQUALIFY_BELOW:
        return config.COMPANY_FIT_MULTIPLIERS["low"]
    else:
        return 0.0  # Will be disqualified


def _sanitize_gemini_str(value) -> str:
    """Safely convert a Gemini response value to a CSV-safe string."""
    if value is None or str(value).strip().lower() in ("null", "none"):
        return ""
    return str(value)


def _fetch_about_page(base_url: str) -> Optional[str]:
    """
    Fetch the /about page of a company website.

    Tries common about page paths. Returns cleaned text or None.

    Args:
        base_url: Company website URL (e.g. https://example.com).

    Returns:
        About page text (up to 2000 chars) or None.
    """
    about_paths = ["/about", "/about-us", "/about/", "/about-us/", "/company", "/who-we-are"]
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
    }

    for path in about_paths:
        try:
            url = urljoin(base_url.rstrip("/") + "/", path.lstrip("/"))
            resp = requests.get(url, timeout=8, headers=headers, allow_redirects=True)
            if resp.status_code != 200:
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            for tag in soup(["script", "style", "noscript", "iframe"]):
                tag.decompose()

            parts = []
            title_tag = soup.find("title")
            if title_tag and title_tag.string:
                parts.append(title_tag.string.strip())

            meta_desc = soup.find("meta", attrs={"name": "description"})
            if meta_desc and meta_desc.get("content"):
                parts.append(meta_desc["content"].strip())

            for p in soup.find_all("p")[:40]:
                text = p.get_text(strip=True)
                if text and len(text) > 20:
                    parts.append(text)

            full_text = " ".join(parts).strip()
            if len(full_text) > 100:
                logger.info(f"  Fetched about page: {url} ({len(full_text)} chars)")
                return full_text[:2000]

        except Exception as e:
            logger.debug(f"  About page fetch failed for {url}: {e}")
            continue

    return None


def _set_homepage_not_found_defaults(row: Dict, homepage_url: Optional[str]) -> Dict:
    """
    Set default validation fields when homepage is not found or Gemini fails.

    Args:
        row:          Original clustered lead row dict.
        homepage_url: Homepage URL if found, else None.

    Returns:
        New row dict with validation defaults.
    """
    validated_row = dict(row)
    validated_row["homepage_url"] = homepage_url or ""
    validated_row["company_what_they_do"] = ""
    validated_row["estimated_employee_count"] = "unknown"
    validated_row["client_type"] = "Unknown"
    validated_row["revenue_model"] = "Unknown"
    validated_row["finance_complexity"] = "unknown"
    validated_row["growth_signals"] = ""
    validated_row["icp_segment_confirmed"] = row.get("icp_segment", "no_match")

    # Segment-aware defaults for homepage not found
    icp_segment = row.get("icp_segment", "no_match")

    if icp_segment == "boutique_ceo":
        fit_score = 7
        fit_multiplier = 1.00
        validation_status = "boutique_no_homepage"
        logger.info(f"  Boutique — no homepage but valid segment: {row.get('company_name', 'Unknown')}")
    elif icp_segment == "scale_up_founder":
        fit_score = 6
        fit_multiplier = 1.00
        validation_status = "scaleup_no_homepage"
    elif icp_segment == "large_sme_finance":
        fit_score = 5
        fit_multiplier = 0.80
        validation_status = "homepage_not_found"
    else:
        fit_score = 5
        fit_multiplier = 1.00
        validation_status = "homepage_not_found"

    validated_row["company_fit_score"] = fit_score
    validated_row["company_fit_reasoning"] = "Homepage not available for validation"
    validated_row["company_fit_multiplier"] = fit_multiplier

    try:
        composite = float(row.get("composite_score", 0))
    except (ValueError, TypeError):
        composite = 0.0
    validated_row["adjusted_composite_score"] = round(min(composite * fit_multiplier, 10.0), 1)
    validated_row["validation_status"] = validation_status

    return validated_row


def run() -> str:
    """
    Execute Stage 4b: validate companies via homepage + Gemini.

    Returns:
        Path to the output CSV file.
    """
    output_path = config.VALIDATED_CSV

    logger.info("=" * 60)
    logger.info("STAGE 4b — Company Homepage Validation")
    logger.info("=" * 60)

    # Read clustered leads
    clustered = read_csv(config.CLUSTERED_CSV)
    logger.info(f"Clustered leads loaded: {len(clustered)}")

    if not clustered:
        logger.warning("No clustered leads to validate. Writing empty output.")
        write_csv(output_path, [], config.VALIDATED_FIELDS)
        return str(output_path)

    # Get already-validated companies for idempotency
    existing_validated = read_csv(output_path)
    validated_names = {
        r.get("company_name", "").strip().lower()
        for r in existing_validated if r.get("company_name")
    }
    logger.info(f"Already validated companies: {len(validated_names)}")

    # Filter to unvalidated companies
    to_validate = [
        r for r in clustered
        if r.get("company_name", "").strip().lower() not in validated_names
    ]
    logger.info(f"Companies to validate this run: {len(to_validate)}")

    if not to_validate:
        logger.info("No new companies to validate. Stage 4b complete.")
        return str(output_path)

    new_validated = []
    disqualified = 0
    homepage_not_found = 0

    for i, row in enumerate(to_validate, 1):
        company = row.get("company_name", "Unknown")
        source_urls = row.get("all_source_urls", "")

        logger.info(f"[{i}/{len(to_validate)}] Validating: {company}")

        # Step 1: Find homepage URL
        # V2: prefer company_website from LinkedIn Jobs (no Apify credit needed)
        linkedin_website = row.get("company_website", "").strip()
        if linkedin_website:
            homepage_url = linkedin_website
            logger.info(f"  Using LinkedIn company_website: {homepage_url}")
        else:
            homepage_url = get_homepage_url(company, source_urls)

        # Step 2: Fetch homepage text
        homepage_text = None
        about_page_text = ""
        if homepage_url:
            homepage_text = fetch_homepage_text(homepage_url)
            # Also try /about page for richer context
            about_text = _fetch_about_page(homepage_url)
            if about_text:
                about_page_text = about_text
                # Merge about page into homepage text
                if homepage_text:
                    homepage_text = homepage_text + "\n\nABOUT PAGE:\n" + about_text
                else:
                    homepage_text = about_text

        # Step 3: If no homepage found/fetched, carry forward with defaults
        if not homepage_url or not homepage_text:
            homepage_not_found += 1
            logger.info(f"  → Homepage not found for {company}, carrying forward with defaults")
            validated_row = _set_homepage_not_found_defaults(row, homepage_url)
            validated_row["about_page_text"] = about_page_text if homepage_url else ""
            new_validated.append(validated_row)

        else:
            # Step 4: Call Gemini for validation
            user_msg = _build_validation_message(row, homepage_url, homepage_text)
            result = call_gemini(
                VALIDATION_SYSTEM_PROMPT, user_msg, model_name=config.GEMINI_MODEL
            )

            if result is None:
                # Gemini failed — treat like homepage not found
                logger.warning(f"  → Gemini validation failed for {company}, using defaults")
                homepage_not_found += 1
                validated_row = _set_homepage_not_found_defaults(row, homepage_url)
                validated_row["about_page_text"] = about_page_text
                validated_row["company_fit_reasoning"] = "Gemini validation failed"
                new_validated.append(validated_row)

            else:
                # Extract fit score
                try:
                    fit_score = int(result.get("company_fit_score", 5))
                except (ValueError, TypeError):
                    fit_score = 5

                # Check for disqualification
                is_disqualified = result.get("disqualify", False)
                if isinstance(is_disqualified, str):
                    is_disqualified = is_disqualified.strip().lower() in ("true", "1", "yes")

                if is_disqualified or fit_score < config.COMPANY_FIT_DISQUALIFY_BELOW:
                    reason = result.get("disqualify_reason", "Company fit score below threshold")
                    logger.info(f"  DISQUALIFIED: {company} — {reason}")
                    write_rejection(config.REJECTED_DIR / "stage_4b_rejected.csv", "Stage 4b", row,
                                  f"company_fit_score_disqualified: {reason}",
                                  config.REJECTION_FIELDS)
                    disqualified += 1
                    time.sleep(config.GEMINI_DELAY_SECONDS)
                    continue

                # Calculate multiplier and adjusted score
                multiplier = _get_fit_multiplier(fit_score)

                try:
                    composite = float(row.get("composite_score", 0))
                except (ValueError, TypeError):
                    composite = 0.0
                adjusted = round(min(composite * multiplier, 10.0), 1)

                validated_row = dict(row)
                validated_row["homepage_url"] = homepage_url
                validated_row["about_page_text"] = about_page_text
                validated_row["company_what_they_do"] = _sanitize_gemini_str(
                    result.get("company_what_they_do")
                )
                validated_row["estimated_employee_count"] = _sanitize_gemini_str(
                    result.get("estimated_employee_count", "unknown")
                )
                validated_row["client_type"] = _sanitize_gemini_str(
                    result.get("client_type", "Unknown")
                )
                validated_row["revenue_model"] = _sanitize_gemini_str(
                    result.get("revenue_model", "Unknown")
                )
                validated_row["finance_complexity"] = _sanitize_gemini_str(
                    result.get("finance_complexity", "unknown")
                )
                validated_row["growth_signals"] = _sanitize_gemini_str(
                    result.get("growth_signals")
                )
                validated_row["icp_segment_confirmed"] = _sanitize_gemini_str(
                    result.get("icp_segment_confirmed", row.get("icp_segment", "no_match"))
                )
                validated_row["company_fit_score"] = fit_score
                validated_row["company_fit_reasoning"] = _sanitize_gemini_str(
                    result.get("company_fit_reasoning")
                )
                validated_row["company_fit_multiplier"] = multiplier
                validated_row["adjusted_composite_score"] = adjusted
                validated_row["validation_status"] = "validated"

                new_validated.append(validated_row)

                logger.info(
                    f"  Validated: {company} | "
                    f"ICP: {validated_row['icp_segment_confirmed']} | "
                    f"Fit: {fit_score} | Multiplier: {multiplier}x | Adjusted: {adjusted}"
                )

        # Batch save periodically
        if len(new_validated) % config.HOMEPAGE_BATCH_SAVE_EVERY == 0 and new_validated:
            batch_total = existing_validated + new_validated
            write_csv(output_path, batch_total, config.VALIDATED_FIELDS)
            logger.info(f"  ↳ Batch saved ({len(new_validated)} validated so far)")

        time.sleep(config.GEMINI_DELAY_SECONDS)

    # Final save
    all_validated = existing_validated + new_validated
    write_csv(output_path, all_validated, config.VALIDATED_FIELDS)

    logger.info("-" * 60)
    logger.info(f"Validation complete:")
    logger.info(f"  Companies validated: {len(new_validated)}")
    logger.info(f"  Homepage not found: {homepage_not_found}")
    logger.info(f"  Disqualified: {disqualified}")
    logger.info(f"  Total in validated_companies.csv: {len(all_validated)}")
    logger.info(f"Output: {output_path}")

    return str(output_path)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )
    run()

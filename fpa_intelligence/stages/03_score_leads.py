"""
03_score_leads.py — Stage 3: Gemini Scoring Engine.

Reads both raw CSVs (job signals + public signals), sends each to Gemini
for AI scoring, applies recency decay, and saves passing records to
data/scored_leads.csv. Fully idempotent — skips URLs already scored.
"""

import time
import logging
from datetime import datetime, timezone
from typing import List, Dict, Optional

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config
from utils.gemini_client import score_signal
from utils.csv_store import read_csv, write_csv, get_existing_urls, write_rejection

logger = logging.getLogger(__name__)

# Batch-save every N records to prevent data loss on crash
_BATCH_SAVE_INTERVAL = 25

# ── System prompt (verbatim from spec) ──────────────────────

SYSTEM_PROMPT = """You are an elite B2B sales intelligence analyst specialising in European mid-market finance transformation.

Signals may be in English, French, or German.
Analyse each signal in its original language.
Return ALL JSON output fields in English regardless of signal language.
When extracting pain_evidence, quote the original text as-is even if it is in French or German — do not translate the quote.

You are qualifying leads for an AI FP&A automation platform that:
- Connects to a company's existing financial data sources
- Automatically generates monthly financial reports with AI reasoning and narrative
- Replaces manual Excel-based FP&A processes
- Reduces monthly close cycle time dramatically
- Target buyers: CFOs, Finance Directors, Heads of FP&A, Founders of scale-ups

A company is HIGH PROBABILITY when they show any of these signals:
- Scaling fast, finance function cannot keep up manually
- Board or investors demanding faster structured reporting
- Hiring a senior finance person to modernise the function
- Migrating off legacy ERP or outgrowing basic accounting software
- Small finance team doing work of a much larger team
- Recently raised funding, needs institutional-grade reporting
- Evaluating or replacing a FP&A tool (Anaplan, Adaptive, Planful, Prophix)
- Close process is clearly manual and painful

DISQUALIFY IMMEDIATELY — set disqualify: true and icp_segment: no_match if ANY of the following apply:
- Publicly listed companies trading on any stock exchange (NYSE, NASDAQ, LSE, Euronext, DAX, CAC40, SMI, Euronext Dublin). Examples: Robinhood, Toshiba, Universal Music Group.
- Companies with 2,000+ employees AND no explicit evidence of manual or Excel-based FP&A pain. "No explicit evidence" means the signal contains none of: hiring an FP&A person, "manual reporting", "Excel", "spreadsheet", "finance transformation", "automate", "month-end close", "financial consolidation", or a direct quote about reporting pain.
- Sports clubs, sports organisations, racing bodies, stadiums, or any entity whose primary purpose is sport or entertainment.
- Government bodies, semi-state organisations, public sector entities, state agencies.

SCORE CAP — do NOT disqualify, but apply these constraints if the company has 2,000+ employees AND explicit pain evidence IS present:
- Cap raw_intent_score at 8 regardless of signal strength.
- Set icp_confidence to "medium".
- Add a note in icp_match_reason that the company is above typical ICP headcount but has confirmed pain.

You must return ONLY a valid JSON object. No preamble. No explanation. No markdown fences. Raw JSON only. If you cannot parse the signal, return the JSON with disqualify: true and a reason."""


def _build_user_message(row: Dict) -> str:
    """
    Build the per-signal user message for Gemini.

    Sends rich fields from LinkedIn Jobs when available, otherwise
    falls back to title + snippet for public signals.

    Args:
        row: A raw signal row dict.

    Returns:
        Formatted user message string.
    """
    # Build rich context block from LinkedIn Jobs fields (blank for public signals)
    rich_parts = []
    if row.get("company_name_raw"):
        rich_parts.append(f"Company (from LinkedIn): {row['company_name_raw']}")
    if row.get("company_description"):
        rich_parts.append(f"Company description: {row['company_description'][:500]}")
    if row.get("company_employee_count"):
        rich_parts.append(f"Employee count: {row['company_employee_count']}")
    if row.get("industries"):
        rich_parts.append(f"Industries: {row['industries']}")
    if row.get("seniority_level"):
        rich_parts.append(f"Seniority level: {row['seniority_level']}")
    if row.get("job_poster_name"):
        rich_parts.append(f"Job poster: {row['job_poster_name']} — {row.get('job_poster_title', '')}")
    if row.get("company_website"):
        rich_parts.append(f"Company website: {row['company_website']}")
    if row.get("location"):
        rich_parts.append(f"Location: {row['location']}")
    rich_context = "\n".join(rich_parts)

    return f"""Signal type: {row.get('source_type', '')}
Country: {row.get('country', '')}
Title: {row.get('title', '')}
Content: {row.get('snippet', '')}
URL: {row.get('url', '')}
Signal date: {row.get('signal_date', '')}
{rich_context}

Return this exact JSON:
{{
  "company_name": "extracted company name or null if unclear",
  "company_size": "startup / scale-up / mid-market / enterprise / unknown",
  "country": "country",
  "industry": "industry sector",
  "buyer_role": "most likely buyer role title at this company",
  "buyer_seniority": "C-suite / Director / Manager",
  "pain_category": "one of: Reporting Inefficiency / Forecasting Failure / Close Process / ERP Migration / Scale Pressure / Investor Reporting / Headcount Replacement / Tool Replacement / Unknown",
  "pain_evidence": "exact phrase from the signal that reveals the pain — quote it directly, do not paraphrase",
  "buying_trigger": "specific internal event driving this need right now",
  "urgency": "immediate / 1-3 months / 6+ months / unknown",
  "signal_date": "date found in content as YYYY-MM-DD or null",
  "raw_intent_score": <integer 1-10>,
  "intent_reasoning": "2-3 sentences explaining the score. Reference the signal content directly. Be specific.",
  "outreach_angle": "one sharp sentence a salesperson uses as a cold email opener referencing the exact pain found. Must feel human, not AI-generated.",
  "disqualify": true or false,
  "disqualify_reason": "reason if disqualified, else null",
  "icp_segment": "scale_up_founder / large_sme_finance / boutique_ceo / no_match",
  "icp_segment_confidence": "high / medium / low",
  "icp_confidence": "high / medium / low",
  "icp_match_reason": "one sentence max explaining why this lead matches or doesn't match the ICP"
}}

Pain category definitions — choose the most specific match:

Reporting Inefficiency — explicit mention of: slow reporting, manual consolidation, Excel-based reports, reporting taking too long, automating reports, standardising reporting
Forecasting Failure — explicit mention of: forecasting problems, inaccurate forecasts, planning issues, budgeting process broken, variance analysis manual
Close Process — explicit mention of: month-end close, close taking too long, 10+ day close, close process painful
ERP Migration — explicit mention of: ERP, NetSuite, SAP, Sage, system migration, replacing accounting software, new finance system
Scale Pressure — company growing fast and finance cannot keep up, first FP&A hire, building finance function from scratch, headcount growth outpacing finance capacity. USE THIS ONLY when no more specific category fits
Investor Reporting — Series A/B/C preparation, board reporting, investor updates, fundraising finance requirements
Headcount Replacement — replacing a person, interim role, backfill, maternity cover
Tool Replacement — replacing Anaplan, Adaptive, Planful, Prophix, or another FP&A tool
Unknown — truly cannot determine from available content

ICP segment classification rules:
- If company is hiring their first FP&A person → scale_up_founder
- If job title includes VP, Director, or Head and company has 500+ employees → large_sme_finance
- If company is a fractional CFO firm, accounting firm, CFO advisory, or outsourced finance → boutique_ceo
- If Series A or B mentioned → scale_up_founder
- If PE-backed mentioned → large_sme_finance
- Only use no_match if genuinely cannot determine from any available signal in the content

Intent score guide:
10 — Explicit named pain + active project + urgency language + clear ICP segment match
8-9 — Clear structural pain + hiring or transformation activity + strong segment fit
6-7 — Strong contextual fit + implied pain + plausible segment classification
4-5 — Moderate fit, weak signal, segment unclear
1-3 — Noise, wrong buyer, wrong stage, no segment fit

For Segment 3 (Accounting Boutique): score based on their CLIENT base complexity,
not just their own firm size. A 20-person boutique serving 50 SME clients = score 8+
if they show automation or growth signals.

Also classify this lead against our 3 ICPs:
- scale_up_founder: Founder or Co-founder at a growth-stage company, ~20-200 employees
- large_sme_finance: CFO, Finance Director, Head of FP&A, or Head of Finance at a company ~200-2000 employees
- boutique_ceo: CEO or Managing Partner of a small accounting or advisory firm, <50 employees

Return these additional fields:
- icp_segment: one of [scale_up_founder, large_sme_finance, boutique_ceo, no_match]
- icp_confidence: one of [high, medium, low]
- icp_match_reason: one sentence max explaining why"""


def _calculate_recency(signal_date_str: Optional[str], raw_score: int) -> Dict:
    """
    Calculate recency decay fields for a scored signal.

    Args:
        signal_date_str: Date string in YYYY-MM-DD or None.
        raw_score:       Raw intent score from Gemini (1-10).

    Returns:
        Dict with days_since_posted, recency_multiplier, final_intent_score,
        or None if the signal should be discarded.
    """
    today = datetime.now(timezone.utc).date()

    if not signal_date_str or signal_date_str in ("null", "None", ""):
        # Unknown date — conservative default
        multiplier = config.RECENCY_UNKNOWN_MULTIPLIER
        final = round(raw_score * multiplier, 1)
        return {
            "days_since_posted": None,
            "recency_multiplier": multiplier,
            "final_intent_score": final,
        }

    try:
        signal_date = datetime.strptime(signal_date_str, "%Y-%m-%d").date()
    except ValueError:
        # Unparseable date — treat as unknown
        multiplier = config.RECENCY_UNKNOWN_MULTIPLIER
        final = round(raw_score * multiplier, 1)
        return {
            "days_since_posted": None,
            "recency_multiplier": multiplier,
            "final_intent_score": final,
        }

    days = (today - signal_date).days
    if days < 0:
        days = 0  # Future dates treated as today

    # Determine multiplier from decay table
    if days > config.RECENCY_DISCARD_AFTER_DAYS:
        # 90+ days — discard entirely
        return None

    multiplier = None
    for threshold in sorted(config.RECENCY_DECAY.keys()):
        if days <= threshold:
            multiplier = config.RECENCY_DECAY[threshold]
            break

    if multiplier is None:
        # Between last threshold and discard — use lowest multiplier
        multiplier = config.RECENCY_DECAY[max(config.RECENCY_DECAY.keys())]

    # 61-90 day range: retain only if raw score was 9-10
    if days > 60 and days <= 90 and raw_score < 9:
        return None

    final = round(raw_score * multiplier, 1)

    return {
        "days_since_posted": days,
        "recency_multiplier": multiplier,
        "final_intent_score": final,
    }


def run(threshold: Optional[float] = None) -> str:
    """
    Execute Stage 3: score all raw signals via Gemini.

    Args:
        threshold: Minimum final_intent_score to keep. Defaults to config value.

    Returns:
        Path to the output CSV file.
    """
    threshold = threshold if threshold is not None else config.INTENT_SCORE_THRESHOLD
    output_path = config.SCORED_CSV

    logger.info("=" * 60)
    logger.info("STAGE 3 — Gemini Scoring Engine")
    logger.info("=" * 60)
    logger.info(f"Minimum intent score threshold: {threshold}")

    # Read both raw CSVs
    job_signals = read_csv(config.RAW_JOBS_CSV)
    public_signals = read_csv(config.RAW_SIGNALS_CSV)
    all_signals = job_signals + public_signals
    logger.info(f"Total raw signals: {len(all_signals)} ({len(job_signals)} jobs + {len(public_signals)} public)")

    # Get already-scored URLs for idempotency
    scored_urls = get_existing_urls(output_path)
    logger.info(f"Already scored URLs: {len(scored_urls)}")

    # Filter to only unscored signals
    to_score = [s for s in all_signals if s.get("url") and s["url"] not in scored_urls]
    logger.info(f"Signals to score this run: {len(to_score)}")

    if not to_score:
        logger.info("No new signals to score. Stage 3 complete.")
        return str(output_path)

    # Load existing scored rows
    existing_scored = read_csv(output_path)
    new_scored = []
    rejected_rows = []
    skipped = 0
    errors = 0

    for i, signal in enumerate(to_score, 1):
        url = signal.get("url", "unknown")
        logger.info(f"[{i}/{len(to_score)}] Scoring: {signal.get('title', 'N/A')[:60]}...")

        # Build and send to Gemini
        user_msg = _build_user_message(signal)
        result = score_signal(SYSTEM_PROMPT, user_msg, model_name=config.GEMINI_MODEL)

        if result is None:
            logger.warning(f"  → Gemini returned no result, skipping")
            rejected_rows.append(signal)
            errors += 1
            time.sleep(config.GEMINI_DELAY_SECONDS)
            continue

        # Check disqualify flag
        if result.get("disqualify", False):
            reason = result.get("disqualify_reason", "unspecified")
            logger.info(f"  → Disqualified: {reason}")
            rejected_rows.append(signal)
            skipped += 1
            time.sleep(config.GEMINI_DELAY_SECONDS)
            continue

        # Extract raw score
        try:
            raw_score = int(result.get("raw_intent_score", 0))
        except (ValueError, TypeError):
            raw_score = 0

        if raw_score < 1:
            logger.info(f"  → Invalid raw score ({raw_score}), skipping")
            rejected_rows.append(signal)
            skipped += 1
            time.sleep(config.GEMINI_DELAY_SECONDS)
            continue

        # Get signal_date: prefer Gemini's extraction, fall back to scraped
        # Sanitize null/None values from Gemini JSON
        gemini_date = result.get("signal_date")
        if gemini_date is None or str(gemini_date).strip().lower() in ("null", "none", ""):
            gemini_date = signal.get("signal_date")
        if gemini_date is None or str(gemini_date).strip().lower() in ("null", "none"):
            gemini_date = ""

        # Calculate recency decay
        recency = _calculate_recency(gemini_date, raw_score)
        if recency is None:
            logger.info(f"  → Discarded (too old or low score for age)")
            rejected_rows.append(signal)
            skipped += 1
            time.sleep(config.GEMINI_DELAY_SECONDS)
            continue

        final_score = recency["final_intent_score"]
        if final_score < threshold:
            logger.info(f"  → Below threshold: {final_score} < {threshold}")
            rejected_rows.append(signal)
            skipped += 1
            time.sleep(config.GEMINI_DELAY_SECONDS)
            continue

        # Build output row — merge original signal with Gemini output and decay
        # Company name: prefer LinkedIn raw name over Gemini extraction
        company_name_raw = signal.get("company_name_raw", "")
        gemini_company = result.get("company_name", "")
        resolved_company = company_name_raw if company_name_raw else gemini_company

        row = {
            # Original signal fields
            "url": signal.get("url", ""),
            "title": signal.get("title", ""),
            "snippet": signal.get("snippet", ""),
            "domain": signal.get("domain", ""),
            "search_query": signal.get("search_query", ""),
            "country": result.get("country", signal.get("country", "")),
            "date_scraped": signal.get("date_scraped", ""),
            "source_type": signal.get("source_type", ""),
            "signal_date": gemini_date if gemini_date else "",
            "query_language": signal.get("query_language", "english"),
            # Rich fields carried forward from Stage 1
            "company_name_raw": company_name_raw,
            "company_linkedin_url": signal.get("company_linkedin_url", ""),
            "company_website": signal.get("company_website", ""),
            "company_description": signal.get("company_description", ""),
            "company_employee_count": signal.get("company_employee_count", ""),
            "job_poster_name": signal.get("job_poster_name", ""),
            "job_poster_title": signal.get("job_poster_title", ""),
            "job_poster_profile_url": signal.get("job_poster_profile_url", ""),
            "seniority_level": signal.get("seniority_level", ""),
            "industries": signal.get("industries", ""),
            # Gemini-scored fields
            "company_name": resolved_company,
            "company_size": result.get("company_size", ""),
            "industry": result.get("industry", ""),
            "buyer_role": result.get("buyer_role", ""),
            "buyer_seniority": result.get("buyer_seniority", ""),
            "pain_category": result.get("pain_category", ""),
            "pain_evidence": result.get("pain_evidence", ""),
            "buying_trigger": result.get("buying_trigger", ""),
            "urgency": result.get("urgency", ""),
            "raw_intent_score": raw_score,
            "intent_reasoning": result.get("intent_reasoning", ""),
            "outreach_angle": result.get("outreach_angle", ""),
            "icp_segment": result.get("icp_segment", "no_match"),
            "icp_segment_confidence": result.get("icp_segment_confidence", "low"),
            "icp_confidence": result.get("icp_confidence", "low"),
            "icp_match_reason": result.get("icp_match_reason", ""),
            "disqualify": False,
            "disqualify_reason": "",
            # Decay fields
            "days_since_posted": recency["days_since_posted"] if recency["days_since_posted"] is not None else "",
            "recency_multiplier": recency["recency_multiplier"],
            "final_intent_score": final_score,
        }

        company = row["company_name"] or "Unknown"
        multiplier = recency["recency_multiplier"]
        pain = row["pain_category"]
        logger.info(f"  Scored: {company} | Raw: {raw_score} | Decay: {multiplier}x | Final: {final_score} | {pain}")

        new_scored.append(row)

        # Batch-save periodically to prevent data loss on crash
        if len(new_scored) % _BATCH_SAVE_INTERVAL == 0:
            batch_total = existing_scored + new_scored
            write_csv(output_path, batch_total, config.SCORED_FIELDS)
            logger.info(f"  ↳ Batch saved ({len(new_scored)} new scored so far)")

        time.sleep(config.GEMINI_DELAY_SECONDS)

    # Save rejections to feedback folder
    if rejected_rows:
        rejection_path = config.REJECTED_DIR / "stage_3_rejected.csv"
        for rejected in rejected_rows:
            write_rejection(rejection_path, "Stage 3", rejected, "gemini_disqualified",
                          config.REJECTION_FIELDS)

    # Merge and save
    all_scored = existing_scored + new_scored
    write_csv(output_path, all_scored, config.SCORED_FIELDS)

    logger.info("-" * 60)
    logger.info(f"Scoring complete:")
    logger.info(f"  New leads scored: {len(new_scored)}")
    logger.info(f"  Rejected: {len(rejected_rows)}")
    logger.info(f"  Skipped/disqualified: {skipped}")
    logger.info(f"  Errors: {errors}")
    logger.info(f"  Total in scored_leads.csv: {len(all_scored)}")
    logger.info(f"Output: {output_path}")
    if rejected_rows:
        logger.info(f"Rejections logged to: {config.REJECTED_DIR / 'stage_3_rejected.csv'}")

    return str(output_path)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    run()

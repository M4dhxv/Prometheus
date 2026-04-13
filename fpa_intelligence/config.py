"""
config.py — Central configuration for the FP&A Lead Intelligence Pipeline.

All tunable parameters live here. Edit this file to adjust countries,
score thresholds, search roles, market weightings, and API settings.
"""

import os
from pathlib import Path

# ═══════════════════════════════════════════════════════════
# PATHS
# ═══════════════════════════════════════════════════════════

PROJECT_ROOT = Path(__file__).parent
DATA_DIR = PROJECT_ROOT / "data"
REJECTED_DIR = DATA_DIR / "rejected"
EXPORTS_DIR = DATA_DIR / "exports"
RUNS_DIR = DATA_DIR / "runs"

# ═══════════════════════════════════════════════════════════
# TARGET MARKETS
# ═══════════════════════════════════════════════════════════

COUNTRIES = ["UK", "France", "Germany", "Ireland", "Switzerland", "Luxembourg"]

COUNTRY_WEIGHTS = {
    "UK": 0.32,
    "Germany": 0.22,
    "France": 0.18,
    "Switzerland": 0.12,
    "Ireland": 0.09,
    "Luxembourg": 0.07,
}

# ═══════════════════════════════════════════════════════════
# LINKEDIN JOBS — Stage 1 configuration
# ═══════════════════════════════════════════════════════════

# LinkedIn location strings for each country (used in search URL)
LINKEDIN_COUNTRY_LOCATIONS = {
    "UK": "United Kingdom",
    "France": "France",
    "Germany": "Germany",
    "Ireland": "Ireland",
    "Switzerland": "Switzerland",
    "Luxembourg": "Luxembourg",
}

# Role types for LinkedIn Jobs search (Stage 1)
ROLE_TYPES = [
    "Head of FP&A",
    "Finance Director",
    "CFO",
    "Head of Finance",
    "FP&A Manager",
    "Financial Controller",
    "VP Finance",
]

# Intent keywords for Stage 1 LinkedIn Jobs search
LINKEDIN_INTENT_KEYWORDS = [
    "FP&A automation",
    "finance transformation",
    "FP&A first hire",
    "replace Excel finance",
    "build finance function",
    "first CFO",
    "fractional CFO",
    "outsourced CFO",
]

# Max job results per LinkedIn search URL (actor minimum is 100)
LINKEDIN_JOBS_PER_SEARCH = 100

# ═══════════════════════════════════════════════════════════
# STAGE 2 — Public signal search patterns (Google SERP)
# {country} placeholder is replaced at runtime
# Tightened to site:linkedin.com/posts and /pulse only
# ═══════════════════════════════════════════════════════════

PUBLIC_SIGNAL_QUERIES_A = [
    'site:linkedin.com/posts ("CFO" OR "Finance Director") "FP&A" ("challenge" OR "problem" OR "broken" OR "struggling") "{country}"',
    'site:linkedin.com/posts "head of finance" ("forecasting" OR "reporting" OR "close process") "{country}"',
    'site:linkedin.com/posts ("scale-up" OR "scaleup") "CFO" "financial reporting" "{country}"',
    'site:linkedin.com/posts ("CFO" OR "Finance Director") ("we outgrew" OR "outgrew") ("Excel" OR "spreadsheet") "{country}"',
    'site:linkedin.com/posts "Head of FP&A" ("manual" OR "painful" OR "broken") "reporting" "{country}"',
    'site:linkedin.com/posts ("just appointed" OR "just joined") ("CFO" OR "Finance Director") "{country}"',
    'site:linkedin.com/posts ("new CFO" OR "new Finance Director") "excited to join" "{country}"',
    'site:linkedin.com/posts "finance transformation" ("just started" OR "kicking off") "{country}"',
]

PUBLIC_SIGNAL_QUERIES_B = [
    'site:linkedin.com/posts "{country}" "finance transformation" ("ERP" OR "NetSuite" OR "Sage" OR "SAP")',
    'site:linkedin.com/posts "{country}" ("Series A" OR "Series B" OR "Series C") "CFO" "finance"',
    'site:linkedin.com/pulse "{country}" "finance transformation" 2025 OR 2026',
    'site:linkedin.com/posts "{country}" "FP&A" "hiring" "scale"',
]

SCALEUP_FOUNDER_SIGNAL_QUERIES = [
    'site:linkedin.com/posts ("founder" OR "CEO") ("Series A" OR "Series B") "finance" "{country}"',
    'site:linkedin.com/posts "just raised" ("CFO" OR "finance" OR "FP&A") "{country}"',
    'site:linkedin.com/posts "scaling" ("finance function" OR "FP&A" OR "reporting") "{country}"',
    'site:linkedin.com/posts "first CFO" OR "first finance hire" "{country}"',
]

BOUTIQUE_SIGNAL_QUERIES = [
    'site:linkedin.com/posts ("outsourced CFO" OR "fractional CFO") "{country}" ("clients" OR "reporting")',
    'site:linkedin.com/posts "accounting firm" ("automate" OR "technology" OR "AI") "{country}"',
    'site:linkedin.com/posts "CFO as a service" ("reporting" OR "FP&A") "{country}"',
    'site:linkedin.com/posts "Managing Partner" ("accounting" OR "advisory") "clients" "{country}"',
]

# ═══════════════════════════════════════════════════════════
# STAGE 2 — URL pre-filters (kill noise before Gemini)
# ═══════════════════════════════════════════════════════════

# URLs matching these patterns are dropped before scoring
BLOCKED_URL_PATTERNS = [
    "linkedin.com/in/",           # Profile pages
    "linkedin.com/jobs/",         # Job listings (already covered by Stage 1)
    "linkedin.com/company/",      # Company pages
    "indeed.com/q-",              # Indeed search index pages
    "indeed.com/jobs",            # Indeed job listings
    "glassdoor.com/Job/jobs",     # Glassdoor search pages
    "glassdoor.com/Reviews",      # Glassdoor reviews
    "linkedin.com/jobs/search",   # LinkedIn job search pages
]

# Only allow URLs containing at least one of these patterns
ALLOWED_URL_PATTERNS = [
    "linkedin.com/posts/",
    "linkedin.com/pulse/",
    "linkedin.com/feed/update",
]

# Minimum snippet length to keep (chars) — shorter = junk
MIN_SNIPPET_LENGTH = 50

# ═══════════════════════════════════════════════════════════
# MULTILINGUAL — kept for Stage 2 public signal queries
# ═══════════════════════════════════════════════════════════

COUNTRY_LANGUAGES = {
    "UK":          ["english"],
    "Ireland":     ["english"],
    "France":      ["french"],
    "Germany":     ["german"],
    "Switzerland": ["german", "french"],
    "Luxembourg":  ["french"],
}

COUNTRY_LOCAL_NAMES = {
    "France":      {"french": "France"},
    "Germany":     {"german": "Deutschland"},
    "Switzerland": {"german": "Schweiz", "french": "Suisse"},
    "Luxembourg":  {"french": "Luxembourg"},
    "UK":          {"english": "UK"},
    "Ireland":     {"english": "Ireland"},
}

FRENCH_INTENT_QUERIES = [
    'site:linkedin.com/posts "Directeur Financier" "reporting" OR "clôture" OR "prévision" "{country}"',
    'site:linkedin.com/posts "transformation financière" "{country}"',
    'site:linkedin.com/posts "DAF" OR "Directeur Financier" "challenge" OR "problème" "{country}"',
    'site:linkedin.com/posts "Series A" OR "levée de fonds" "finance" "{country}"',
]

GERMAN_INTENT_QUERIES = [
    'site:linkedin.com/posts "CFO" OR "Finanzleiter" "FP&A" "Herausforderung" OR "Problem" "{country}"',
    'site:linkedin.com/posts "Finanzplanung" ("automatisieren" OR "optimieren") "{country}"',
    'site:linkedin.com/posts "neuer CFO" OR "CFO gesucht" "{country}"',
    'site:linkedin.com/posts "Series A" OR "Finanzierungsrunde" "CFO" "{country}"',
]

FRENCH_SCALEUP_FOUNDER_QUERIES = [
    'site:linkedin.com/posts ("fondateur" OR "CEO") ("Series A" OR "levée de fonds") "finance" "{country}"',
    'site:linkedin.com/posts "vient de lever" ("DAF" OR "finance") "{country}"',
]

GERMAN_SCALEUP_FOUNDER_QUERIES = [
    'site:linkedin.com/posts ("Gründer" OR "CEO") ("Series A" OR "Finanzierungsrunde") "Finanzen" "{country}"',
    'site:linkedin.com/posts "gerade finanziert" ("CFO" OR "Finanzen") "{country}"',
]

FRENCH_BOUTIQUE_QUERIES = [
    'site:linkedin.com/posts ("DAF externalisé" OR "DAF à temps partagé") "{country}"',
    'site:linkedin.com/posts ("cabinet comptable" OR "expert-comptable") ("automatiser" OR "IA") "{country}"',
]

GERMAN_BOUTIQUE_QUERIES = [
    'site:linkedin.com/posts ("externer CFO" OR "CFO auf Zeit") "{country}"',
    'site:linkedin.com/posts ("Steuerberater" OR "Wirtschaftsprüfer") ("digitalisieren" OR "KI") "{country}"',
]

# ═══════════════════════════════════════════════════════════
# RECENCY DECAY — applied to raw_intent_score in Stage 3
# ═══════════════════════════════════════════════════════════

RECENCY_DECAY = {
    14: 1.00,   # 0–14 days:  full weight
    30: 0.75,   # 15–30 days: high relevance
    60: 0.45,   # 31–60 days: moderate relevance
    90: 0.20,   # 61–90 days: low relevance
}

RECENCY_UNKNOWN_MULTIPLIER = 0.60
RECENCY_DISCARD_AFTER_DAYS = 90

# ═══════════════════════════════════════════════════════════
# CLUSTER BOOST — Stage 4
# ═══════════════════════════════════════════════════════════

CLUSTER_BOOST = {
    1: 1.00,
    2: 1.25,
    3: 1.50,
}

CLUSTER_CROSS_SOURCE_BONUS = 0.20

# ═══════════════════════════════════════════════════════════
# SCORING THRESHOLDS
# ═══════════════════════════════════════════════════════════

INTENT_SCORE_THRESHOLD = 5.0

# ═══════════════════════════════════════════════════════════
# APIFY SETTINGS
# ═══════════════════════════════════════════════════════════

MAX_RESULTS_PER_QUERY = 10
APIFY_QUERY_DELAY_SECONDS = 3.0
APIFY_ACTOR_ID = "apify/google-search-scraper"

# ═══════════════════════════════════════════════════════════
# GEMINI SETTINGS
# ═══════════════════════════════════════════════════════════

GEMINI_MODEL = "gemini-2.5-flash"
GEMINI_DELAY_SECONDS = 1.5

# ═══════════════════════════════════════════════════════════
# CSV FILE PATHS
# ═══════════════════════════════════════════════════════════

RAW_JOBS_CSV = DATA_DIR / "raw_job_signals.csv"
RAW_SIGNALS_CSV = DATA_DIR / "raw_public_signals.csv"
SCORED_CSV = DATA_DIR / "scored_leads.csv"
CLUSTERED_CSV = DATA_DIR / "clustered_leads.csv"
VALIDATED_CSV = DATA_DIR / "validated_companies.csv"
ENRICHED_CSV = DATA_DIR / "enriched_leads.csv"

# ═══════════════════════════════════════════════════════════
# FIELD DEFINITIONS — column orderings for each stage
# ═══════════════════════════════════════════════════════════

RAW_SIGNAL_FIELDS = [
    "url", "title", "snippet", "domain", "search_query",
    "country", "date_scraped", "source_type", "signal_date",
    "query_language",
    # Rich fields from LinkedIn Jobs scraper (blank for public signals)
    "company_name_raw", "company_linkedin_url", "company_website",
    "company_description", "company_employee_count", "company_logo",
    "location", "salary_info", "benefits", "applicants_count",
    "job_poster_name", "job_poster_title", "job_poster_profile_url",
    "seniority_level", "employment_type", "job_function", "industries",
]

SCORED_FIELDS = [
    "url", "title", "snippet", "domain", "search_query",
    "country", "date_scraped", "source_type", "signal_date",
    "query_language",
    # Rich fields carried forward
    "company_name_raw", "company_linkedin_url", "company_website",
    "company_description", "company_employee_count",
    "job_poster_name", "job_poster_title", "job_poster_profile_url",
    "seniority_level", "industries",
    # Gemini-scored fields
    "company_name", "company_size", "industry",
    "buyer_role", "buyer_seniority",
    "pain_category", "pain_evidence", "buying_trigger",
    "urgency", "raw_intent_score", "intent_reasoning",
    "outreach_angle", "icp_segment", "icp_segment_confidence",
    "icp_confidence", "icp_match_reason",
    "disqualify", "disqualify_reason",
    "days_since_posted", "recency_multiplier", "final_intent_score",
]

CLUSTERED_FIELDS = [
    "company_name", "country", "industry", "company_size",
    "buyer_role", "buyer_seniority", "pain_category",
    "pain_evidence", "buying_trigger", "urgency",
    "raw_intent_score", "final_intent_score",
    "signal_date", "days_since_posted", "recency_multiplier",
    "intent_reasoning", "outreach_angle",
    "icp_segment", "icp_segment_confidence",
    "icp_confidence", "icp_match_reason",
    "signal_count", "base_score", "cluster_boost_applied",
    "composite_score", "all_source_urls",
    # Rich fields carried forward
    "company_website", "company_description", "company_employee_count",
    "company_linkedin_url",
    "job_poster_name", "job_poster_title", "job_poster_profile_url",
]

VALIDATED_FIELDS = [
    "company_name", "country", "industry", "company_size",
    "buyer_role", "buyer_seniority", "pain_category",
    "pain_evidence", "buying_trigger", "urgency",
    "raw_intent_score", "final_intent_score",
    "signal_date", "days_since_posted", "recency_multiplier",
    "intent_reasoning", "outreach_angle",
    "icp_segment", "icp_segment_confidence",
    "icp_confidence", "icp_match_reason",
    "signal_count", "base_score", "cluster_boost_applied",
    "composite_score", "all_source_urls",
    # Rich fields
    "company_website", "company_description", "company_employee_count",
    "company_linkedin_url",
    "job_poster_name", "job_poster_title", "job_poster_profile_url",
    # Validation fields
    "homepage_url", "about_page_text", "company_what_they_do",
    "estimated_employee_count",
    "client_type", "revenue_model", "finance_complexity", "growth_signals",
    "icp_segment_confirmed", "company_fit_score", "company_fit_reasoning",
    "company_fit_multiplier", "adjusted_composite_score", "validation_status",
]

# Enriched = Validated (Stage 4c removed — user handles DM externally)
ENRICHED_FIELDS = VALIDATED_FIELDS

# Rejection tracking for feedback loop
REJECTION_FIELDS = [
    "stage", "original_url", "rejection_reason", "timestamp",
    "company_name", "country", "source_type", "data_snapshot",
]

EXPORT_FIELDS = [
    "Rank", "ICP Segment", "ICP Segment Confidence",
    "ICP Confidence", "ICP Match Reason",
    "Company Name", "Country", "Industry", "Company Size",
    "What Company Does", "Estimated Employees",
    "Company Website", "Company LinkedIn",
    "Client Type", "Finance Complexity", "Growth Signals",
    "Buyer Role", "Buyer Seniority",
    "Job Poster Name", "Job Poster Title", "Job Poster LinkedIn",
    "Pain Category", "Raw Intent Score", "Days Since Posted",
    "Recency Multiplier", "Final Intent Score", "Signal Count",
    "Composite Score", "Company Fit Score", "Company Fit Multiplier",
    "Adjusted Composite Score", "Cluster Boost Applied",
    "Buying Trigger", "Urgency", "Pain Evidence", "Outreach Angle",
    "Signal Date", "Source URLs",
]

# ═══════════════════════════════════════════════════════════
# ICP SEGMENTS
# ═══════════════════════════════════════════════════════════

ICP_SEGMENTS = [
    "scale_up_founder",
    "large_sme_finance",
    "boutique_ceo",
    "no_match",
]

# ═══════════════════════════════════════════════════════════
# COMPANY VALIDATION (Stage 4b)
# ═══════════════════════════════════════════════════════════

COMPANY_FIT_MULTIPLIERS = {
    "high":   1.30,   # fit score 8-10
    "medium": 1.00,   # fit score 6-7
    "low":    0.60,   # fit score 4-5
}
COMPANY_FIT_DISQUALIFY_BELOW = 4
HOMEPAGE_FETCH_TIMEOUT = 10
HOMEPAGE_MAX_TEXT_CHARS = 3000
HOMEPAGE_BATCH_SAVE_EVERY = 10

# ═══════════════════════════════════════════════════════════
# JOB BOARD DOMAINS — skip when finding company homepage
# ═══════════════════════════════════════════════════════════

JOB_BOARD_DOMAINS = [
    "linkedin.com", "indeed.com", "glassdoor.com", "stepstone.de",
    "welcometothejungle.com", "apec.fr", "monster.com", "reed.co.uk",
    "totaljobs.com", "jobs.ch", "jobup.ch", "google.com",
]

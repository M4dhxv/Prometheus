"""
01_scrape_jobs.py — Stage 1: LinkedIn Job Scraper.

Scrapes LinkedIn Jobs directly via Apify (curious_coder/linkedin-jobs-scraper)
to get full job descriptions, company details, employee counts, company
websites, and job poster information. Builds LinkedIn search URLs from
config roles × countries, deduplicates by job ID, and saves to
data/raw_job_signals.csv.

This replaces the old Google SERP approach — LinkedIn Jobs provides 100x
richer signal data (full JD vs 150-char snippet).
"""

import logging
from datetime import datetime, timezone
from typing import List, Dict, Optional
from urllib.parse import quote_plus

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config
from utils.apify_client import run_linkedin_jobs_scraper, ApifyLimitError, prompt_and_update_token
from utils.csv_store import read_csv, write_csv, get_existing_urls, write_rejection

logger = logging.getLogger(__name__)


def _build_linkedin_search_urls(countries: List[str]) -> List[Dict[str, str]]:
    """
    Build LinkedIn Jobs search URLs from config roles × countries.

    Each URL targets a specific role + country combination on LinkedIn's
    public job search. Returns list of dicts with 'url' and 'country'.
    """
    urls = []

    for country in countries:
        location = config.LINKEDIN_COUNTRY_LOCATIONS.get(country, country)

        for role in config.ROLE_TYPES:
            encoded_role = quote_plus(role)
            encoded_location = quote_plus(location)
            search_url = (
                f"https://www.linkedin.com/jobs/search/"
                f"?keywords={encoded_role}"
                f"&location={encoded_location}"
                f"&position=1&pageNum=0"
            )
            urls.append({"url": search_url, "country": country, "role": role})

    return urls


def _build_intent_search_urls(countries: List[str]) -> List[Dict[str, str]]:
    """
    Build LinkedIn Jobs search URLs for intent-specific keywords.

    These target pain-signal terms like "finance transformation",
    "FP&A automation" etc. combined with country locations.
    """
    urls = []

    for country in countries:
        location = config.LINKEDIN_COUNTRY_LOCATIONS.get(country, country)

        for keyword in config.LINKEDIN_INTENT_KEYWORDS:
            encoded_kw = quote_plus(keyword)
            encoded_location = quote_plus(location)
            search_url = (
                f"https://www.linkedin.com/jobs/search/"
                f"?keywords={encoded_kw}"
                f"&location={encoded_location}"
                f"&position=1&pageNum=0"
            )
            urls.append({"url": search_url, "country": country, "keyword": keyword})

    return urls


def _map_linkedin_job_to_row(job: Dict, country: str, now_iso: str) -> Optional[Dict]:
    """
    Map a LinkedIn Jobs scraper result to a pipeline row.

    Args:
        job:     Raw job dict from curious_coder/linkedin-jobs-scraper.
        country: Country this job was searched for.
        now_iso: ISO timestamp of scrape time.

    Returns:
        Mapped row dict, or None if job is invalid.
    """
    job_id = str(job.get("id", ""))
    link = job.get("link", "")

    if not link:
        return None

    company_name = job.get("companyName", "") or ""
    description = job.get("descriptionText", "") or ""

    # Rejection: no company name
    if not company_name.strip():
        return None

    # Rejection: description too short
    if len(description) < 50:
        return None

    # Truncate description for CSV storage (keep first 3000 chars)
    snippet = description[:3000]

    return {
        "url": link,
        "title": job.get("title", ""),
        "snippet": snippet,
        "domain": job.get("companyLinkedinUrl", ""),
        "search_query": f"LinkedIn Jobs: {company_name}",
        "country": country,
        "date_scraped": now_iso,
        "source_type": "job_posting",
        "signal_date": job.get("postedAt", ""),
        "query_language": "english",
        # Rich fields from LinkedIn Jobs scraper
        "company_name_raw": company_name,
        "company_linkedin_url": job.get("companyLinkedinUrl", ""),
        "company_website": job.get("companyWebsite", ""),
        "company_description": (job.get("companyDescription", "") or "")[:2000],
        "company_employee_count": str(job.get("companyEmployeesCount", "")),
        "company_logo": job.get("companyLogo", ""),
        "location": job.get("location", ""),
        "salary_info": "|".join(job.get("salaryInfo", []) or []),
        "benefits": "|".join(job.get("benefits", []) or []),
        "applicants_count": str(job.get("applicantsCount", "")),
        "job_poster_name": job.get("jobPosterName", "") or "",
        "job_poster_title": job.get("jobPosterTitle", "") or "",
        "job_poster_profile_url": job.get("jobPosterProfileUrl", "") or "",
        "seniority_level": job.get("seniorityLevel", ""),
        "employment_type": job.get("employmentType", ""),
        "job_function": job.get("jobFunction", ""),
        "industries": job.get("industries", ""),
    }


def run(countries: Optional[List[str]] = None) -> str:
    """
    Execute Stage 1: scrape LinkedIn job postings via Apify.

    Args:
        countries: List of countries to search. Defaults to config.COUNTRIES.

    Returns:
        Path to the output CSV file.
    """
    countries = countries or config.COUNTRIES
    output_path = config.RAW_JOBS_CSV

    logger.info("=" * 60)
    logger.info("STAGE 1 — LinkedIn Job Scraper")
    logger.info("=" * 60)
    logger.info(f"Countries: {', '.join(countries)}")

    # Load existing URLs for deduplication (idempotent runs)
    existing_urls = get_existing_urls(output_path)
    logger.info(f"Existing URLs in output: {len(existing_urls)}")

    # Build search URLs
    role_searches = _build_linkedin_search_urls(countries)
    intent_searches = _build_intent_search_urls(countries)

    # Combine and deduplicate search URLs
    all_search_urls = []
    seen_urls = set()
    for s in role_searches + intent_searches:
        if s["url"] not in seen_urls:
            seen_urls.add(s["url"])
            all_search_urls.append(s)

    logger.info(
        f"Total search URLs: {len(all_search_urls)} "
        f"({len(role_searches)} role + {len(intent_searches)} intent, "
        f"deduplicated to {len(all_search_urls)})"
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    existing_rows = read_csv(output_path)  # loaded once — used for per-country saves
    new_rows = []
    rejected_rows = []
    total_results = 0

    # Process in batches per country to manage memory and provide progress
    for country in countries:
        country_urls = [s["url"] for s in all_search_urls if s["country"] == country]
        if not country_urls:
            continue

        logger.info(f"Scraping {len(country_urls)} search URLs for {country}...")

        # Call LinkedIn Jobs scraper — retry on Apify limit
        while True:
            try:
                raw_jobs = run_linkedin_jobs_scraper(
                    search_urls=country_urls,
                    count=config.LINKEDIN_JOBS_PER_SEARCH,
                )
                break  # success
            except ApifyLimitError:
                # Save current progress before prompting
                if new_rows:
                    write_csv(output_path, existing_rows + new_rows, config.RAW_SIGNAL_FIELDS)
                    logger.info(f"  Progress saved: {len(existing_rows) + len(new_rows)} total signals on disk")
                saved_total = len(existing_rows) + len(new_rows)
                if not prompt_and_update_token(saved_count=saved_total):
                    logger.info("Stage 1 stopping at user request. Resume by re-running the pipeline.")
                    return str(output_path)
                logger.info(f"Retrying {country} scrape with new token...")

        total_results += len(raw_jobs)
        logger.info(f"  → Got {len(raw_jobs)} raw job results for {country}")

        # Map and deduplicate
        country_new = []
        for job in raw_jobs:
            row = _map_linkedin_job_to_row(job, country, now_iso)

            if row is None:
                company_name = (job.get("companyName", "") or "").strip()
                description = job.get("descriptionText", "") or ""
                rejected_rows.append({
                    "url": job.get("link", ""),
                    "company_name": company_name,
                    "country": country,
                    "source_type": "job_posting",
                })
                continue

            url = row["url"]
            if url in existing_urls:
                continue

            existing_urls.add(url)
            country_new.append(row)

        new_rows.extend(country_new)

        # Save after every country — crash between countries loses nothing
        if country_new:
            write_csv(output_path, existing_rows + new_rows, config.RAW_SIGNAL_FIELDS)
            logger.info(f"  ✓ {country}: {len(country_new)} new signals saved to disk ({len(existing_rows) + len(new_rows)} total)")

    # Save rejections to feedback folder
    if rejected_rows:
        rejection_path = config.REJECTED_DIR / "stage_1_rejected.csv"
        for rejected in rejected_rows:
            write_rejection(rejection_path, "Stage 1", rejected,
                          "no_company_name" if not rejected.get("company_name") else "description_too_short",
                          config.REJECTION_FIELDS)

    # Final save — ensures empty CSV exists even if no new rows
    if not new_rows and not existing_rows:
        write_csv(output_path, [], config.RAW_SIGNAL_FIELDS)

    logger.info("-" * 60)
    logger.info(f"Scraped {len(new_rows)} job signals for {', '.join(countries)}")
    logger.info(f"Total raw results received: {total_results}")
    logger.info(f"Rejected: {len(rejected_rows)}")
    logger.info(f"New unique signals added: {len(new_rows)}")
    logger.info(f"Output: {output_path}")
    if rejected_rows:
        logger.info(f"Rejections logged to: {config.REJECTED_DIR / 'stage_1_rejected.csv'}")

    return str(output_path)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    run()

"""
02_scrape_signals.py — Stage 2: Public Signal Scraper.

Searches Google (via Apify) for public LinkedIn posts and articles from
finance leaders discussing pain, transformation, and hiring. Applies
URL pre-filters to kill noise, then fetches actual post content from
each surviving URL so Gemini scores real text instead of 150-char snippets.

Saves to data/raw_public_signals.csv.
"""

import re
import time
import logging
from datetime import datetime, timezone
from typing import List, Dict, Optional

import requests
from bs4 import BeautifulSoup

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config
from utils.apify_client import run_search, ApifyLimitError, prompt_and_update_token
from utils.csv_store import read_csv, write_csv, get_existing_urls
from utils.date_parser import extract_signal_date

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════
# URL PRE-FILTERS — kill noise before Gemini
# ═══════════════════════════════════════════════════════════

def _is_blocked_url(url: str) -> bool:
    """Check if URL matches any blocked pattern."""
    url_lower = url.lower()
    for pattern in config.BLOCKED_URL_PATTERNS:
        if pattern in url_lower:
            return True
    return False


def _is_allowed_url(url: str) -> bool:
    """
    Check if URL matches at least one allowed pattern.
    If ALLOWED_URL_PATTERNS is empty, all non-blocked URLs pass.
    """
    if not config.ALLOWED_URL_PATTERNS:
        return True
    url_lower = url.lower()
    return any(pattern in url_lower for pattern in config.ALLOWED_URL_PATTERNS)


def _passes_pre_filter(url: str, snippet: str) -> bool:
    """Apply all pre-filters to a signal. Returns True if it should be kept."""
    if not url:
        return False
    if _is_blocked_url(url):
        return False
    if not _is_allowed_url(url):
        return False
    if snippet and len(snippet.strip()) < config.MIN_SNIPPET_LENGTH:
        return False
    return True


# ═══════════════════════════════════════════════════════════
# CONTENT FETCHING — get actual post text from URLs
# ═══════════════════════════════════════════════════════════

def _fetch_post_content(url: str) -> Optional[str]:
    """
    Fetch actual content from a LinkedIn post/pulse URL.

    LinkedIn public posts expose content in meta tags and visible text.
    Falls back gracefully — returns None if fetch fails.

    Args:
        url: The LinkedIn post or article URL.

    Returns:
        Extracted text (500-2000 chars) or None on failure.
    """
    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        }
        resp = requests.get(url, timeout=8, headers=headers, allow_redirects=True)
        resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "html.parser")

        parts = []

        # 1. og:title meta tag (usually the post headline)
        og_title = soup.find("meta", property="og:title")
        if og_title and og_title.get("content"):
            parts.append(og_title["content"].strip())

        # 2. og:description meta tag (post content preview)
        og_desc = soup.find("meta", property="og:description")
        if og_desc and og_desc.get("content"):
            parts.append(og_desc["content"].strip())

        # 3. Standard meta description
        meta_desc = soup.find("meta", attrs={"name": "description"})
        if meta_desc and meta_desc.get("content"):
            content = meta_desc["content"].strip()
            if content not in parts:
                parts.append(content)

        # 4. For pulse articles — extract article body text
        if "linkedin.com/pulse" in url:
            for tag in soup(["script", "style", "noscript"]):
                tag.decompose()
            for p in soup.find_all("p")[:30]:
                text = p.get_text(strip=True)
                if text and len(text) > 20:
                    parts.append(text)

        # 5. Any visible post text in known containers
        for container in soup.find_all(["div", "span"], class_=lambda c: c and any(
            kw in str(c).lower() for kw in ["post-text", "feed-shared", "description", "body"]
        )):
            text = container.get_text(strip=True)
            if text and len(text) > 30:
                parts.append(text[:500])

        full_text = "\n".join(parts)
        full_text = re.sub(r"\s+", " ", full_text).strip()

        if len(full_text) < 30:
            return None

        return full_text[:2000]

    except Exception as e:
        logger.debug(f"Content fetch failed for {url}: {e}")
        return None


# ═══════════════════════════════════════════════════════════
# QUERY BUILDERS
# ═══════════════════════════════════════════════════════════

def _build_signal_queries_a(countries: List[str]) -> List[Dict[str, str]]:
    """Build Query Set A: decision-maker pain discussions per country."""
    queries = []
    for country in countries:
        for pattern in config.PUBLIC_SIGNAL_QUERIES_A:
            q = pattern.replace("{country}", country)
            queries.append({"query": q, "country": country})
    return queries


def _build_signal_queries_b(countries: List[str]) -> List[Dict[str, str]]:
    """Build Query Set B: company transformation signals per country."""
    queries = []
    for country in countries:
        for pattern in config.PUBLIC_SIGNAL_QUERIES_B:
            q = pattern.replace("{country}", country)
            queries.append({"query": q, "country": country})
    return queries


def _build_scaleup_founder_queries(countries: List[str]) -> List[Dict[str, str]]:
    """Build Query Set C: scale-up founder signal patterns per country."""
    queries = []
    for country in countries:
        for pattern in config.SCALEUP_FOUNDER_SIGNAL_QUERIES:
            q = pattern.replace("{country}", country)
            queries.append({"query": q, "country": country})
    return queries


def _build_boutique_signal_queries(countries: List[str]) -> List[Dict[str, str]]:
    """Build Query Set D: accounting boutique signal patterns per country."""
    queries = []
    for country in countries:
        for pattern in config.BOUTIQUE_SIGNAL_QUERIES:
            q = pattern.replace("{country}", country)
            queries.append({"query": q, "country": country})
    return queries


def _build_multilingual_signal_queries(countries: List[str]) -> List[Dict[str, str]]:
    """Build local-language public signal queries per country."""
    queries = []
    for country in countries:
        languages = config.COUNTRY_LANGUAGES.get(country, ["english"])
        for lang in languages:
            if lang == "english":
                continue
            local_name = config.COUNTRY_LOCAL_NAMES.get(country, {}).get(lang, country)
            if lang == "french":
                pattern_lists = [
                    config.FRENCH_INTENT_QUERIES,
                    config.FRENCH_SCALEUP_FOUNDER_QUERIES,
                    config.FRENCH_BOUTIQUE_QUERIES,
                ]
            elif lang == "german":
                pattern_lists = [
                    config.GERMAN_INTENT_QUERIES,
                    config.GERMAN_SCALEUP_FOUNDER_QUERIES,
                    config.GERMAN_BOUTIQUE_QUERIES,
                ]
            else:
                continue
            for pattern_list in pattern_lists:
                for pattern in pattern_list:
                    q = pattern.replace("{country}", local_name)
                    queries.append({"query": q, "country": country, "language": lang})
    return queries


def run(countries: Optional[List[str]] = None) -> str:
    """
    Execute Stage 2: scrape public signals via Apify Google Search.

    Now with:
    1. URL pre-filtering (kill noise before Gemini)
    2. Content fetching (get actual post text, not just SERP snippet)

    Args:
        countries: List of countries to search. Defaults to config.COUNTRIES.

    Returns:
        Path to the output CSV file.
    """
    countries = countries or config.COUNTRIES
    output_path = config.RAW_SIGNALS_CSV

    logger.info("=" * 60)
    logger.info("STAGE 2 — Public Signal Scraper")
    logger.info("=" * 60)
    logger.info(f"Countries: {', '.join(countries)}")

    # Load existing URLs for deduplication
    existing_urls = get_existing_urls(output_path)
    logger.info(f"Existing URLs in output: {len(existing_urls)}")

    # Also load Stage 1 URLs to avoid overlap
    stage1_urls = get_existing_urls(config.RAW_JOBS_CSV)
    logger.info(f"Stage 1 URLs to skip: {len(stage1_urls)}")

    # Build all queries
    queries_a = _build_signal_queries_a(countries)
    queries_b = _build_signal_queries_b(countries)
    queries_c = _build_scaleup_founder_queries(countries)
    queries_d = _build_boutique_signal_queries(countries)
    queries_ml = _build_multilingual_signal_queries(countries)

    all_queries = queries_a + queries_b + queries_c + queries_d + queries_ml
    logger.info(
        f"Total queries to run: {len(all_queries)} "
        f"({len(queries_a)} pain + {len(queries_b)} transformation "
        f"+ {len(queries_c)} scale-up + {len(queries_d)} boutique "
        f"+ {len(queries_ml)} multilingual)"
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    existing_rows = read_csv(output_path)  # loaded once — used for batch saves
    new_rows = []
    total_results = 0
    filtered_count = 0
    content_fetched = 0
    _BATCH_SAVE_INTERVAL = 10  # flush to disk every N new signals

    for i, qinfo in enumerate(all_queries, 1):
        query = qinfo["query"]
        country = qinfo["country"]
        logger.info(f"[{i}/{len(all_queries)}] Searching: {query[:80]}...")

        # Run query — retry on Apify limit
        while True:
            try:
                results = run_search(query, max_results=config.MAX_RESULTS_PER_QUERY)
                break  # success
            except ApifyLimitError:
                # Flush progress to disk before prompting
                if new_rows:
                    write_csv(output_path, existing_rows + new_rows, config.RAW_SIGNAL_FIELDS)
                    logger.info(f"  Progress saved: {len(existing_rows) + len(new_rows)} total signals on disk")
                saved_total = len(existing_rows) + len(new_rows)
                if not prompt_and_update_token(saved_count=saved_total):
                    logger.info("Stage 2 stopping at user request. Resume by re-running the pipeline.")
                    return str(output_path)
                logger.info("Retrying query with new token...")
        total_results += len(results)

        for r in results:
            url = r.get("url", "").strip()
            snippet = r.get("snippet", "")

            # Dedup against existing + Stage 1
            if not url or url in existing_urls or url in stage1_urls:
                continue

            # Pre-filter: kill noise
            if not _passes_pre_filter(url, snippet):
                filtered_count += 1
                continue

            existing_urls.add(url)

            # Content fetch: try to get actual post text
            fetched_content = _fetch_post_content(url)
            if fetched_content:
                content_fetched += 1
                # Replace the thin SERP snippet with actual content
                snippet = fetched_content

            new_rows.append({
                "url": url,
                "title": r.get("title", ""),
                "snippet": snippet,
                "domain": r.get("domain", ""),
                "search_query": query,
                "country": country,
                "date_scraped": now_iso,
                "source_type": "public_signal",
                "signal_date": extract_signal_date(snippet),
                "query_language": qinfo.get("language", "english"),
                # Rich fields are blank for public signals
                "company_name_raw": "",
                "company_linkedin_url": "",
                "company_website": "",
                "company_description": "",
                "company_employee_count": "",
                "company_logo": "",
                "location": "",
                "salary_info": "",
                "benefits": "",
                "applicants_count": "",
                "job_poster_name": "",
                "job_poster_title": "",
                "job_poster_profile_url": "",
                "seniority_level": "",
                "employment_type": "",
                "job_function": "",
                "industries": "",
            })

        # Batch save every N new signals to prevent data loss on crash
        if new_rows and len(new_rows) % _BATCH_SAVE_INTERVAL == 0:
            write_csv(output_path, existing_rows + new_rows, config.RAW_SIGNAL_FIELDS)
            logger.info(f"  ↳ Batch saved ({len(new_rows)} new signals so far)")

        # Delay between Apify queries
        if i < len(all_queries):
            time.sleep(config.APIFY_QUERY_DELAY_SECONDS)

    # Final save (existing_rows already loaded at start of run)
    if new_rows:
        write_csv(output_path, existing_rows + new_rows, config.RAW_SIGNAL_FIELDS)
    elif not existing_rows:
        write_csv(output_path, [], config.RAW_SIGNAL_FIELDS)

    logger.info("-" * 60)
    logger.info(f"Scraped {len(new_rows)} public signals across {len(all_queries)} queries")
    logger.info(f"Total raw results received: {total_results}")
    logger.info(f"Pre-filtered out: {filtered_count}")
    logger.info(f"Content fetched from URL: {content_fetched}/{len(new_rows)}")
    logger.info(f"New unique signals added: {len(new_rows)}")
    logger.info(f"Output: {output_path}")

    return str(output_path)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    run()

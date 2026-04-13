"""
apify_client.py — Apify API wrappers for Google Search and LinkedIn Jobs.

Uses curl subprocess for HTTPS calls to bypass Python 3.9 / LibreSSL 2.8.3
TLS incompatibility with Apify's servers.  macOS curl uses Apple's native
SecureTransport which handles modern TLS without issues.

Handles authentication, rate-limit retries with exponential backoff,
and returns clean result dicts ready for CSV storage.
"""

import json
import os
import subprocess
import time
import logging
from typing import List, Dict

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


# ── Apify limit handling ────────────────────────────────────

class ApifyLimitError(Exception):
    """Raised when Apify reports credit exhaustion or monthly usage limit."""
    pass


_LIMIT_SIGNALS = [
    "insufficient-credits",
    "insufficient_credits",
    "monthly usage limit",
    "usage limit exceeded",
    "not enough credits",
    "payment required",
    "your account has run out",
    "prepaid credits",
    "out of credits",
    "402",
]


def _detect_limit_error(text: str) -> bool:
    """Return True if text indicates an Apify credit/usage limit error."""
    if not text:
        return False
    lower = text.lower()
    return any(s in lower for s in _LIMIT_SIGNALS)


def update_token(new_token: str) -> None:
    """
    Hot-swap the Apify API token for the current session.
    No restart needed — all subsequent calls use the new token.

    Args:
        new_token: The new Apify API token string.
    """
    global _APIFY_TOKEN
    _APIFY_TOKEN = new_token.strip()
    os.environ["APIFY_API_TOKEN"] = _APIFY_TOKEN
    logger.info("Apify API token updated for this session.")


def prompt_and_update_token(saved_count: int = 0) -> bool:
    """
    Interactive prompt when Apify limit is hit.

    Prints a clear message showing how many signals are already saved,
    then asks the user for a new API token and hot-swaps it.

    Args:
        saved_count: Total signals already written to CSV (shown to user).

    Returns:
        True if the user provided a new token and execution can continue.
        False if the user chose to stop (saved progress will be resumed
        automatically on the next run via idempotency).
    """
    logger.warning("=" * 60)
    logger.warning("APIFY LIMIT REACHED — stopping Apify calls")
    if saved_count:
        logger.warning(f"Progress saved: {saved_count} signals already written to CSV")
    logger.warning("=" * 60)

    print("\n" + "=" * 60)
    print("⚠️  APIFY CREDIT / USAGE LIMIT REACHED")
    print("=" * 60)
    if saved_count:
        print(f"   ✓ {saved_count} signals already saved — no data lost")
    print("\n   Options:")
    print("   1. Paste a new Apify API token below to continue from here")
    print("   2. Press Enter or Ctrl+C to stop — your saved progress")
    print("      will be picked up automatically on the next run")
    print("=" * 60)

    try:
        new_token = input("\nNew Apify API token (or Enter to stop): ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\n→ Stopping. Saved progress will be resumed on the next run.")
        return False

    if new_token:
        update_token(new_token)
        print("✓ Token updated — continuing from where we left off...\n")
        return True
    else:
        print("→ No token entered. Stopping here.")
        print("→ Run the pipeline again to resume from saved progress.")
        return False

# ── Auth ────────────────────────────────────────────────────
_APIFY_TOKEN = os.getenv("APIFY_API_TOKEN")
if not _APIFY_TOKEN:
    logger.warning("APIFY_API_TOKEN not set in .env — Apify calls will fail")

# Actor IDs
_GOOGLE_ACTOR_ID = "apify~google-search-scraper"
_LINKEDIN_JOBS_ACTOR_ID = "curious_coder~linkedin-jobs-scraper"

# Apify REST API base
_API_BASE = "https://api.apify.com/v2"

# Retry settings
_MAX_RETRIES = 3
_BASE_BACKOFF = 10  # seconds

# Poll settings for actor run completion
_POLL_INTERVAL = 5   # seconds between status checks
_POLL_TIMEOUT = 300  # max seconds to wait for a run (LinkedIn scraper is slower)


def _curl_get(url: str, timeout: int = 30) -> dict:
    """GET JSON from Apify REST API using system curl."""
    cmd = [
        "curl", "-s", "-S", "--fail-with-body",
        "--max-time", str(timeout),
        "-H", "Accept: application/json",
        url,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
    if result.returncode != 0:
        if _detect_limit_error(result.stdout) or _detect_limit_error(result.stderr):
            raise ApifyLimitError(f"Apify credit/limit exhausted: {(result.stdout or result.stderr)[:300]}")
        raise RuntimeError(f"curl GET failed (exit {result.returncode}): {result.stderr.strip()}")
    return json.loads(result.stdout)


def _curl_post(url: str, payload: dict, timeout: int = 30) -> dict:
    """POST JSON to Apify REST API using system curl."""
    cmd = [
        "curl", "-s", "-S", "--fail-with-body",
        "--max-time", str(timeout),
        "-X", "POST",
        "-H", "Content-Type: application/json",
        "-H", "Accept: application/json",
        "-d", json.dumps(payload),
        url,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
    if result.returncode != 0:
        if _detect_limit_error(result.stdout) or _detect_limit_error(result.stderr):
            raise ApifyLimitError(f"Apify credit/limit exhausted: {(result.stdout or result.stderr)[:300]}")
        raise RuntimeError(f"curl POST failed (exit {result.returncode}): {result.stderr.strip()}")
    return json.loads(result.stdout)


def _wait_for_run(run_id: str) -> dict:
    """Poll until the actor run reaches a terminal state."""
    url = f"{_API_BASE}/actor-runs/{run_id}?token={_APIFY_TOKEN}"
    deadline = time.time() + _POLL_TIMEOUT
    while time.time() < deadline:
        data = _curl_get(url)
        run_data = data.get("data", data)
        status = run_data.get("status", "")
        if status in ("SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"):
            return run_data
        time.sleep(_POLL_INTERVAL)
    raise TimeoutError(f"Actor run {run_id} did not finish within {_POLL_TIMEOUT}s")


# ═══════════════════════════════════════════════════════════
# Google Search Scraper (for Stage 2 public signals)
# ═══════════════════════════════════════════════════════════

def run_search(query: str, max_results: int = 10) -> List[Dict]:
    """
    Execute a single Google search query via Apify and return organic results.

    Each result dict contains: url, title, snippet, and domain.

    Args:
        query:       The Google search query string.
        max_results: Maximum number of organic results to return.

    Returns:
        List of result dicts from Apify. Empty list on failure.
    """
    if not _APIFY_TOKEN:
        logger.error("Apify client not initialised — check APIFY_API_TOKEN in .env")
        return []

    run_input = {
        "queries": query,
        "maxPagesPerQuery": 1,
        "resultsPerPage": max_results,
        "languageCode": "",
        "mobileResults": False,
        "includeUnfilteredResults": False,
        "saveHtml": False,
        "saveHtmlToKeyValueStore": False,
    }

    start_url = f"{_API_BASE}/acts/{_GOOGLE_ACTOR_ID}/runs?token={_APIFY_TOKEN}"

    for attempt in range(1, _MAX_RETRIES + 1):
        try:
            logger.info(f"Apify search (attempt {attempt}): {query[:80]}...")

            # 1. Start the actor run
            run_resp = _curl_post(start_url, run_input)
            run_data = run_resp.get("data", run_resp)
            run_id = run_data["id"]
            dataset_id = run_data.get("defaultDatasetId", "")

            # 2. Wait for run to complete
            finished = _wait_for_run(run_id)
            if finished.get("status") != "SUCCEEDED":
                raise RuntimeError(f"Actor run {run_id} ended with status: {finished.get('status')}")

            # Use the dataset ID from the finished run if available
            dataset_id = finished.get("defaultDatasetId", dataset_id)

            # 3. Fetch dataset items
            items_url = f"{_API_BASE}/datasets/{dataset_id}/items?token={_APIFY_TOKEN}"
            items = _curl_get(items_url, timeout=60)
            if not isinstance(items, list):
                items = [items]

            # 4. Extract organic results
            results = []
            for item in items:
                organic = item.get("organicResults", [])
                for r in organic[:max_results]:
                    results.append({
                        "url": r.get("url", ""),
                        "title": r.get("title", ""),
                        "snippet": r.get("description", ""),
                        "domain": r.get("displayedUrl", ""),
                    })

            logger.info(f"  → Got {len(results)} organic results")
            return results

        except Exception as e:
            error_msg = str(e).lower()
            if isinstance(e, ApifyLimitError) or _detect_limit_error(error_msg):
                raise ApifyLimitError(str(e))  # propagate — stages handle this
            if "rate" in error_msg or "429" in error_msg or "limit" in error_msg:
                wait = _BASE_BACKOFF * (2 ** (attempt - 1))
                logger.warning(f"Rate limited. Waiting {wait}s before retry...")
                time.sleep(wait)
            else:
                logger.error(f"Apify error on attempt {attempt}: {e}")
                if attempt < _MAX_RETRIES:
                    wait = _BASE_BACKOFF * attempt
                    logger.info(f"Retrying in {wait}s...")
                    time.sleep(wait)
                else:
                    logger.error(f"All {_MAX_RETRIES} attempts failed for query: {query[:80]}")
                    return []

    return []


# ═══════════════════════════════════════════════════════════
# LinkedIn Jobs Scraper (for Stage 1 job signals)
# ═══════════════════════════════════════════════════════════

def run_linkedin_jobs_scraper(search_urls: List[str], count: int = 25) -> List[Dict]:
    """
    Scrape LinkedIn job listings via curious_coder/linkedin-jobs-scraper.

    Returns rich job data including full descriptions, company info,
    employee counts, company websites, and job poster details.

    Args:
        search_urls: List of LinkedIn Jobs search URLs to scrape.
        count:       Max results per search URL.

    Returns:
        List of job dicts with fields: id, link, title, companyName,
        companyLinkedinUrl, companyWebsite, companyDescription,
        companyEmployeesCount, location, postedAt, descriptionText,
        descriptionHtml, jobPosterName, jobPosterProfileUrl,
        seniorityLevel, employmentType, industries, etc.
        Empty list on failure.
    """
    if not _APIFY_TOKEN:
        logger.error("Apify client not initialised — check APIFY_API_TOKEN in .env")
        return []

    run_input = {
        "urls": search_urls,
        "count": count,
    }

    start_url = f"{_API_BASE}/acts/{_LINKEDIN_JOBS_ACTOR_ID}/runs?token={_APIFY_TOKEN}"

    for attempt in range(1, _MAX_RETRIES + 1):
        try:
            logger.info(f"LinkedIn Jobs scraper (attempt {attempt}): {len(search_urls)} search URLs, count={count}")

            # 1. Start the actor run
            run_resp = _curl_post(start_url, run_input, timeout=60)
            run_data = run_resp.get("data", run_resp)
            run_id = run_data["id"]
            dataset_id = run_data.get("defaultDatasetId", "")

            # 2. Wait for run to complete (LinkedIn scraper can be slow)
            finished = _wait_for_run(run_id)
            if finished.get("status") != "SUCCEEDED":
                raise RuntimeError(f"Actor run {run_id} ended with status: {finished.get('status')}")

            dataset_id = finished.get("defaultDatasetId", dataset_id)

            # 3. Fetch dataset items
            items_url = f"{_API_BASE}/datasets/{dataset_id}/items?token={_APIFY_TOKEN}"
            items = _curl_get(items_url, timeout=120)
            if not isinstance(items, list):
                items = [items]

            logger.info(f"  → Got {len(items)} LinkedIn job results")
            return items

        except Exception as e:
            error_msg = str(e).lower()
            if isinstance(e, ApifyLimitError) or _detect_limit_error(error_msg):
                raise ApifyLimitError(str(e))  # propagate — stages handle this
            if "rate" in error_msg or "429" in error_msg or "limit" in error_msg:
                wait = _BASE_BACKOFF * (2 ** (attempt - 1))
                logger.warning(f"Rate limited. Waiting {wait}s before retry...")
                time.sleep(wait)
            else:
                logger.error(f"LinkedIn Jobs scraper error on attempt {attempt}: {e}")
                if attempt < _MAX_RETRIES:
                    wait = _BASE_BACKOFF * attempt
                    logger.info(f"Retrying in {wait}s...")
                    time.sleep(wait)
                else:
                    logger.error(f"All {_MAX_RETRIES} attempts failed for LinkedIn Jobs scraper")
                    return []

    return []

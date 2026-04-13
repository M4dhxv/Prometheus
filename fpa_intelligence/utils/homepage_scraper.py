"""
homepage_scraper.py — Company homepage discovery and content extraction.

Finds company homepage URLs (avoiding job boards), fetches page content
using requests + BeautifulSoup, and returns cleaned text for Gemini
validation. Never raises — returns None on any failure.
"""

import re
import logging
from typing import Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config
from utils.apify_client import run_search

logger = logging.getLogger(__name__)


def _is_job_board(url: str) -> bool:
    """
    Check if a URL belongs to a known job board domain.

    Args:
        url: The URL to check.

    Returns:
        True if the URL domain matches a known job board.
    """
    try:
        domain = urlparse(url).netloc.lower()
        return any(jb in domain for jb in config.JOB_BOARD_DOMAINS)
    except Exception:
        return False


def get_homepage_url(company_name: str, source_urls: str, apify_client=None) -> Optional[str]:
    """
    Find the company's homepage URL.

    First tries to extract from source_urls (pipe-separated).
    Falls back to Apify search if only job board URLs found.

    Args:
        company_name: Name of the company.
        source_urls:  Pipe-separated string of URLs from clustering.
        apify_client: Unused, kept for interface compatibility.

    Returns:
        Homepage URL string, or None if not found.
    """
    if not company_name:
        return None

    # Step 1: Check source URLs for non-job-board domains
    if source_urls:
        urls = [u.strip() for u in source_urls.split("|") if u.strip()]
        for url in urls:
            if not _is_job_board(url):
                logger.debug(f"Found non-job-board URL for {company_name}: {url}")
                return url

    # Step 2: Fall back to Apify search for official website
    try:
        query = f'"{company_name}" official website'
        results = run_search(query, max_results=5)

        for r in results:
            url = r.get("url", "")
            if url and not _is_job_board(url):
                logger.info(f"Apify found homepage for {company_name}: {url}")
                return url

        logger.info(f"No non-job-board URL found for {company_name}")
        return None

    except Exception as e:
        logger.warning(f"Apify homepage search failed for {company_name}: {e}")
        return None


def fetch_homepage_text(url: str) -> Optional[str]:
    """
    Fetch and parse homepage content using requests + BeautifulSoup.

    Extracts title, meta description, headings, and paragraph text.
    Returns cleaned text truncated to HOMEPAGE_MAX_TEXT_CHARS.
    Returns None on any failure — never raises.

    Args:
        url: The homepage URL to fetch.

    Returns:
        Cleaned text string, or None on failure.
    """
    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        }
        resp = requests.get(
            url,
            timeout=config.HOMEPAGE_FETCH_TIMEOUT,
            headers=headers,
            allow_redirects=True,
        )
        resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "html.parser")

        # Remove script and style elements
        for tag in soup(["script", "style", "noscript", "iframe"]):
            tag.decompose()

        parts = []

        # 1. Title
        title_tag = soup.find("title")
        if title_tag and title_tag.string:
            parts.append(f"TITLE: {title_tag.string.strip()}")

        # 2. Meta description
        meta_desc = soup.find("meta", attrs={"name": "description"})
        if meta_desc and meta_desc.get("content"):
            parts.append(f"DESCRIPTION: {meta_desc['content'].strip()}")

        # 3. All H1 and H2 text
        for tag in soup.find_all(["h1", "h2"]):
            text = tag.get_text(strip=True)
            if text:
                parts.append(f"HEADING: {text}")

        # 4. Paragraph text from main content areas
        main_paragraphs = []
        for container in soup.find_all(
            ["main", "section", "div"],
            class_=lambda c: c and "about" in str(c).lower(),
        ):
            for p in container.find_all("p"):
                text = p.get_text(strip=True)
                if text and len(text) > 20:
                    main_paragraphs.append(text)

        # 5. If no structured content found, take first 50 <p> tags
        if not main_paragraphs:
            for p in soup.find_all("p")[:50]:
                text = p.get_text(strip=True)
                if text and len(text) > 20:
                    main_paragraphs.append(text)

        for p_text in main_paragraphs:
            parts.append(p_text)

        # 6. Footer text (first 200 chars)
        footer = soup.find("footer")
        if footer:
            footer_text = footer.get_text(strip=True)[:200]
            if footer_text:
                parts.append(f"FOOTER: {footer_text}")

        # Combine, collapse whitespace, and truncate
        full_text = "\n".join(parts)
        full_text = re.sub(r"\s+", " ", full_text).strip()

        if not full_text:
            logger.warning(f"No text content extracted from {url}")
            return None

        truncated = full_text[:config.HOMEPAGE_MAX_TEXT_CHARS]
        logger.info(f"Extracted {len(truncated)} chars from {url}")
        return truncated

    except requests.exceptions.Timeout:
        logger.warning(f"Timeout fetching {url}")
        return None
    except requests.exceptions.RequestException as e:
        logger.warning(f"Request failed for {url}: {e}")
        return None
    except Exception as e:
        logger.warning(f"Unexpected error fetching {url}: {e}")
        return None

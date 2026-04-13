"""
gemini_client.py — Google Gemini API wrapper for lead scoring.

Handles authentication, markdown-fence stripping, JSON parsing,
rate-limit retries, and returns a parsed dict or None.

Production hardening:
- temperature=0 for deterministic, consistent scoring
- response_mime_type="application/json" to force structured output
- Safety settings set to BLOCK_NONE for business content
- Model instance cached and reused across calls
- Response schema validation before returning
"""

import os
import re
import json
import time
import logging
from typing import Optional, Dict

from dotenv import load_dotenv
import google.generativeai as genai

load_dotenv()

logger = logging.getLogger(__name__)

# ── Auth ────────────────────────────────────────────────────
_GEMINI_KEY = os.getenv("GEMINI_API_KEY")
if not _GEMINI_KEY:
    logger.warning("GEMINI_API_KEY not set in .env — Gemini calls will fail")
else:
    genai.configure(api_key=_GEMINI_KEY)

# ── Model cache ─────────────────────────────────────────────
# Avoids re-instantiating the model on every call
_model_cache: Dict[str, genai.GenerativeModel] = {}

# ── Safety settings — allow all business content through ────
_SAFETY_SETTINGS = [
    {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
]

# ── Required fields in Gemini's JSON response ───────────────
_REQUIRED_FIELDS = {
    "company_name", "raw_intent_score", "pain_category",
    "disqualify",
}

# All expected fields with safe defaults (missing ones get these)
_ALL_FIELDS = {
    "company_name": "",
    "company_size": "unknown",
    "country": "",
    "industry": "",
    "buyer_role": "",
    "buyer_seniority": "",
    "pain_category": "Unknown",
    "pain_evidence": "",
    "buying_trigger": "",
    "urgency": "unknown",
    "signal_date": "",
    "raw_intent_score": 0,
    "intent_reasoning": "",
    "outreach_angle": "",
    "disqualify": False,
    "disqualify_reason": "",
    "icp_segment": "Unknown",
    "icp_segment_confidence": "low",
}


def _get_model(model_name: str, system_prompt: str) -> genai.GenerativeModel:
    """
    Get or create a cached Gemini model instance.

    Args:
        model_name:    Gemini model identifier.
        system_prompt: System-level instruction for the model.

    Returns:
        Configured GenerativeModel instance.
    """
    cache_key = f"{model_name}::{hash(system_prompt)}"
    if cache_key not in _model_cache:
        _model_cache[cache_key] = genai.GenerativeModel(
            model_name=model_name,
            system_instruction=system_prompt,
            generation_config=genai.GenerationConfig(
                temperature=0,
                response_mime_type="application/json",
            ),
            safety_settings=_SAFETY_SETTINGS,
        )
    return _model_cache[cache_key]


def _strip_markdown_fences(text: str) -> str:
    """
    Remove markdown code fences that Gemini sometimes wraps around
    its JSON output, even when response_mime_type is set.
    """
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*\n?", "", text)
    text = re.sub(r"\n?```\s*$", "", text)
    return text.strip()


def _sanitize_nulls(data: Dict) -> Dict:
    """
    Convert Python None values to appropriate defaults for CSV storage.

    Gemini JSON null becomes Python None, which would write as the
    string "None" in CSV — poisoning downstream data. This replaces None
    with empty strings for string fields and safe defaults for others.

    Args:
        data: Parsed JSON dict from Gemini.

    Returns:
        Sanitized dict with no None values.
    """
    sanitized = {}
    for key, value in data.items():
        if value is None:
            sanitized[key] = _ALL_FIELDS.get(key, "")
        else:
            sanitized[key] = value
    return sanitized


def _coerce_disqualify(value) -> bool:
    """
    Safely coerce a disqualify value to boolean.

    Gemini may return: true, false, "true", "false", 1, 0, etc.

    Args:
        value: Raw disqualify value from Gemini JSON.

    Returns:
        Boolean True or False.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    if isinstance(value, (int, float)):
        return bool(value)
    return False


def _validate_response(parsed: Dict) -> Optional[Dict]:
    """
    Validate and normalize a Gemini response dict.

    Checks required fields exist, applies defaults for missing optional
    fields, sanitizes nulls, and coerces types.

    Args:
        parsed: Raw parsed JSON dict from Gemini.

    Returns:
        Validated and normalized dict, or None if critically malformed.
    """
    # Check required fields
    for field in _REQUIRED_FIELDS:
        if field not in parsed:
            logger.warning(f"Gemini response missing required field: {field}")
            if field == "disqualify":
                parsed["disqualify"] = False
            elif field == "raw_intent_score":
                logger.error("Missing raw_intent_score — cannot score this signal")
                return None

    # Apply defaults for any missing optional fields
    for field, default in _ALL_FIELDS.items():
        if field not in parsed:
            parsed[field] = default

    # Coerce disqualify to proper boolean
    parsed["disqualify"] = _coerce_disqualify(parsed.get("disqualify", False))

    # Coerce raw_intent_score to int
    try:
        parsed["raw_intent_score"] = int(parsed["raw_intent_score"])
    except (ValueError, TypeError):
        logger.warning(f"Invalid raw_intent_score: {parsed.get('raw_intent_score')}")
        return None

    # Sanitize None values for CSV safety
    parsed = _sanitize_nulls(parsed)

    return parsed


def score_signal(system_prompt: str, user_message: str, model_name: str = "gemini-1.5-flash") -> Optional[Dict]:
    """
    Send a signal to Gemini for scoring and return the parsed JSON response.

    Args:
        system_prompt: The system-level instruction (scoring rubric).
        user_message:  The per-signal context to score.
        model_name:    Gemini model to use (default: gemini-1.5-flash).

    Returns:
        Validated and sanitized dict from Gemini's JSON response, or None on failure.
    """
    if not _GEMINI_KEY:
        logger.error("Gemini API key not configured — check .env")
        return None

    model = _get_model(model_name, system_prompt)

    try:
        response = model.generate_content(user_message)

        if not response or not response.text:
            logger.warning("Gemini returned empty response")
            return None

        raw_text = response.text
        cleaned = _strip_markdown_fences(raw_text)

        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as je:
            logger.error(f"JSON parse error: {je}")
            logger.debug(f"Raw Gemini response:\n{raw_text[:500]}")
            return None

        return _validate_response(parsed)

    except Exception as e:
        error_msg = str(e).lower()

        # Rate limit — wait and retry once
        if any(kw in error_msg for kw in ("429", "rate", "quota", "resource", "exhausted")):
            logger.warning("Gemini rate limit hit. Waiting 60s and retrying once...")
            time.sleep(60)
            try:
                response = model.generate_content(user_message)
                if response and response.text:
                    cleaned = _strip_markdown_fences(response.text)
                    parsed = json.loads(cleaned)
                    return _validate_response(parsed)
            except Exception as retry_err:
                logger.error(f"Gemini retry also failed: {retry_err}")
                return None
        else:
            logger.error(f"Gemini API error: {e}")
            return None


def call_gemini(system_prompt: str, user_message: str, model_name: str = "gemini-1.5-flash") -> Optional[Dict]:
    """
    Send a prompt to Gemini and return the parsed JSON response.

    Unlike score_signal, this function does not validate against the
    lead-scoring schema. Use for generic structured Gemini calls
    (company validation, decision maker identification, etc.).

    Args:
        system_prompt: The system-level instruction.
        user_message:  The user message to send.
        model_name:    Gemini model to use.

    Returns:
        Parsed dict from Gemini's JSON response, or None on failure.
    """
    if not _GEMINI_KEY:
        logger.error("Gemini API key not configured — check .env")
        return None

    model = _get_model(model_name, system_prompt)

    try:
        response = model.generate_content(user_message)

        if not response or not response.text:
            logger.warning("Gemini returned empty response")
            return None

        raw_text = response.text
        cleaned = _strip_markdown_fences(raw_text)

        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as je:
            logger.error(f"JSON parse error: {je}")
            logger.debug(f"Raw Gemini response:\n{raw_text[:500]}")
            return None

        # Sanitize None values for CSV safety
        parsed = _sanitize_nulls(parsed)

        # Coerce disqualify if present
        if "disqualify" in parsed:
            parsed["disqualify"] = _coerce_disqualify(parsed["disqualify"])

        return parsed

    except Exception as e:
        error_msg = str(e).lower()

        if any(kw in error_msg for kw in ("429", "rate", "quota", "resource", "exhausted")):
            logger.warning("Gemini rate limit hit. Waiting 60s and retrying once...")
            time.sleep(60)
            try:
                response = model.generate_content(user_message)
                if response and response.text:
                    cleaned = _strip_markdown_fences(response.text)
                    parsed = json.loads(cleaned)
                    parsed = _sanitize_nulls(parsed)
                    if "disqualify" in parsed:
                        parsed["disqualify"] = _coerce_disqualify(parsed["disqualify"])
                    return parsed
            except Exception as retry_err:
                logger.error(f"Gemini retry also failed: {retry_err}")
                return None
        else:
            logger.error(f"Gemini API error: {e}")
            return None

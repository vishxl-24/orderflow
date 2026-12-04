"""Optional Gemini wording enrichment for deterministic incident diagnoses."""
import logging
import os

import requests

logger = logging.getLogger(__name__)

_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
_MODEL = "gemini-3.1-flash-lite"
_REQUEST_TIMEOUT_SECONDS = 12


def _extract_text(response_data: object) -> str | None:
    if not isinstance(response_data, dict):
        return None

    output_text = response_data.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()

    text_parts = []
    steps = response_data.get("steps", [])
    if not isinstance(steps, list):
        return None
    for step in steps:
        if not isinstance(step, dict) or step.get("type") != "model_output":
            continue
        content = step.get("content")
        if isinstance(content, dict):
            parts = content.get("parts", [content])
        elif isinstance(content, list):
            parts = content
        else:
            continue
        for part in parts:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                text_parts.append(part["text"])
    text = "\n".join(part.strip() for part in text_parts if part.strip())
    return text or None


def enrich_explanation(
    *,
    fallback: str,
    service: str,
    failure_type: str,
    http_status: int | None,
    root_cause: str,
    recommended_action: str,
) -> tuple[str, bool]:
    """Return a Gemini explanation when available, otherwise the rule explanation."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or api_key == "your_gemini_api_key_here":
        return fallback, False

    prompt = (
        "Explain this incident to an operations engineer in 2-3 concise sentences. "
        "Only explain the supplied deterministic diagnosis. Do not change the diagnosis, "
        "authorize recovery, or suggest an action beyond the supplied recommendation.\n"
        f"Service: {service}\n"
        f"Failure type: {failure_type}\n"
        f"HTTP status: {http_status if http_status is not None else 'not available'}\n"
        f"Rule-based root cause: {root_cause}\n"
        f"Policy recommendation: {recommended_action}"
    )
    payload = {
        "model": _MODEL,
        "input": prompt,
        "store": False,
        "generation_config": {
            "max_output_tokens": 180,
            "thinking_level": "minimal",
        },
    }
    try:
        response = requests.post(
            _INTERACTIONS_URL,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
            json=payload,
            timeout=_REQUEST_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        explanation = _extract_text(response.json())
        if explanation:
            return explanation, True
        logger.warning("Gemini returned no explanation; using deterministic diagnosis text.")
    except (requests.RequestException, ValueError) as error:
        logger.warning(
            "Gemini enrichment unavailable (%s); using deterministic diagnosis text.",
            type(error).__name__,
        )
    return fallback, False

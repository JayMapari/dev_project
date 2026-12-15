"""Shared LLM helpers for agents."""
from __future__ import annotations

import json
from typing import Any, TypeVar

from config.settings import get_settings

T = TypeVar("T")


def invoke_json(prompt: str, schema: type[T]) -> T:
    """Invoke Gemini for a structured response validated by a Pydantic model."""
    settings = get_settings()
    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY is required for LLM agents")
    try:
        from langchain_google_genai import ChatGoogleGenerativeAI

        llm = ChatGoogleGenerativeAI(
            model=settings.model_name,
            google_api_key=settings.gemini_api_key,
            temperature=0.2,
        )
        response = llm.with_structured_output(schema).invoke(prompt)
    except Exception as exc:
        raise RuntimeError(f"Gemini structured generation failed: {exc}") from exc
    if isinstance(response, schema):
        return response
    return schema.model_validate(response)


def parse_json_text(text: str) -> dict[str, Any]:
    """Parse JSON text, including a response wrapped in a JSON code fence."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1].rsplit("```", 1)[0]
    value = json.loads(cleaned)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value

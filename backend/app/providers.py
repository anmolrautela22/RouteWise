"""Provider calls. Mock mode is the default and is deterministic.

Real Groq/Gemini calls happen only when ROUTEWISE_MOCK=0 and the matching
key is present in the environment. Keys are never read from files or code.
"""
import hashlib

import httpx

from .config import settings
from .routing import estimate_tokens


class ProviderError(Exception):
    pass


def _mock_answer(model_name, prompt):
    digest = hashlib.sha256(prompt.encode()).hexdigest()[:8]
    snippet = " ".join(prompt.split())[:80]
    return (f"[mock:{model_name}] Deterministic mock answer ({digest}) "
            f"for: {snippet}")


def call_model(provider_name, model_name, prompt, max_tokens, attempt=0):
    """Return (answer_text, input_tokens, output_tokens)."""
    # Test hook: [[fail-primary]] makes the first attempt fail so the
    # fallback path can be exercised deterministically in mock mode.
    if attempt == 0 and "[[fail-primary]]" in prompt:
        raise ProviderError(f"{provider_name} forced failure (test hook)")

    if settings.mock_mode:
        answer = _mock_answer(model_name, prompt)
        return answer, estimate_tokens(prompt), estimate_tokens(answer)

    if provider_name == "groq":
        if not settings.groq_api_key:
            raise ProviderError("GROQ_API_KEY is not set")
        response = httpx.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {settings.groq_api_key}"},
            json={"model": model_name, "max_tokens": max_tokens,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=60,
        )
        if response.status_code != 200:
            raise ProviderError(f"groq returned {response.status_code}")
        data = response.json()
        usage = data.get("usage", {})
        return (data["choices"][0]["message"]["content"],
                usage.get("prompt_tokens", estimate_tokens(prompt)),
                usage.get("completion_tokens", 0))

    if provider_name == "gemini":
        if not settings.gemini_api_key:
            raise ProviderError("GEMINI_API_KEY is not set")
        response = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent",
            headers={"x-goog-api-key": settings.gemini_api_key},
            json={"contents": [{"parts": [{"text": prompt}]}],
                  "generationConfig": {"maxOutputTokens": max_tokens}},
            timeout=60,
        )
        if response.status_code != 200:
            raise ProviderError(f"gemini returned {response.status_code}")
        data = response.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        usage = data.get("usageMetadata", {})
        return (text, usage.get("promptTokenCount", estimate_tokens(prompt)),
                usage.get("candidatesTokenCount", estimate_tokens(text)))

    raise ProviderError(f"unknown provider {provider_name}")

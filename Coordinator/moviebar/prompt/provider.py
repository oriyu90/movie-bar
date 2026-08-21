"""OpenAI-compatible client for the prompt rewriter backend (design doc §12.2)."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from moviebar.settings import PromptProviderSettings


@dataclass
class ProviderResponse:
    prompt: str
    negative_prompt: str | None
    notes: str | None


class ProviderUnavailableError(Exception):
    pass


class ResponseValidationError(Exception):
    pass


REQUIRED_KEYS = {"prompt"}
MAX_FIELD_CHARS = 8000


async def call_provider(
    provider: PromptProviderSettings,
    *,
    system_prompt: str,
    user_payload: dict,
) -> ProviderResponse:
    api_key = _resolve_api_key(provider.apiKeyRef)
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    body = {
        "model": provider.model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": _to_user_content(user_payload)},
        ],
        "temperature": provider.temperature,
        "max_tokens": provider.maxTokens,
        "response_format": {"type": "json_object"},
    }

    try:
        async with httpx.AsyncClient(timeout=provider.timeoutSec) as client:
            resp = await client.post(f"{provider.baseUrl.rstrip('/')}/chat/completions", json=body, headers=headers)
            resp.raise_for_status()
            data = resp.json()
    except (httpx.HTTPError, ValueError) as e:
        raise ProviderUnavailableError(str(e)) from e

    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError) as e:
        raise ProviderUnavailableError(f"unexpected provider response shape: {e}") from e

    return _validate_and_parse(content)


def _to_user_content(payload: dict) -> str:
    import json

    return json.dumps(payload, ensure_ascii=False)


def _validate_and_parse(content: str) -> ProviderResponse:
    import json

    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as e:
        raise ResponseValidationError(f"provider did not return valid JSON: {e}") from e

    if not REQUIRED_KEYS.issubset(parsed.keys()):
        raise ResponseValidationError(f"missing required keys: {REQUIRED_KEYS - parsed.keys()}")

    prompt = parsed.get("prompt", "")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ResponseValidationError("prompt must be a non-empty string")
    if len(prompt) > MAX_FIELD_CHARS:
        raise ResponseValidationError("prompt exceeds 8000 characters")

    negative = parsed.get("negative_prompt")
    if negative is not None and len(negative) > MAX_FIELD_CHARS:
        raise ResponseValidationError("negative_prompt exceeds 8000 characters")

    return ProviderResponse(prompt=prompt, negative_prompt=negative, notes=parsed.get("notes"))


def _resolve_api_key(api_key_ref: str | None) -> str | None:
    if api_key_ref is None:
        return None
    if api_key_ref.startswith("keychain:"):
        # TODO: wire to Keychain via a small helper invoked over `security` CLI,
        # or a native bridge once the GUI side exists. Design doc §19.3.
        return None
    return api_key_ref


async def test_provider(provider: PromptProviderSettings) -> bool:
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{provider.baseUrl.rstrip('/')}/models")
            return resp.status_code < 500
    except httpx.HTTPError:
        return False

"""A dependency-free client for OpenAI-compatible chat completion endpoints.

Archetype does not depend on a vendor SDK. The client speaks the small,
widely-implemented subset used by OpenAI, Azure OpenAI, Groq, Together,
OpenRouter, Ollama, LM Studio, vLLM, and similar servers:

    POST {base_url}/chat/completions

Only the standard library is used, so installing Archetype never pulls in an
HTTP stack or a provider SDK.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from archetype.ai.config import AIConfig
from archetype.ai.errors import AIConfigError, AIRequestError, AIResponseError

Message = Mapping[str, str]
Transport = Callable[[str, bytes, Mapping[str, str], float], tuple[int, bytes]]
Sleeper = Callable[[float], None]

_RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504}


def _default_transport(
    url: str,
    data: bytes,
    headers: Mapping[str, str],
    timeout: float,
) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=data, headers=dict(headers), method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()
    except urllib.error.URLError as exc:
        raise AIRequestError(f"Unable to reach the model endpoint: {exc.reason}") from exc
    except OSError as exc:
        raise AIRequestError(f"Unable to reach the model endpoint: {exc}") from exc


def extract_json_object(text: str) -> dict[str, Any]:
    """Extract a JSON object from model output, tolerating fenced code blocks."""
    stripped = text.strip()
    if not stripped:
        raise AIResponseError("The model returned an empty response.")

    candidates: list[str] = [stripped]
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines:
            lines = lines[1:]
            if lines and lines[-1].strip().startswith("```"):
                lines = lines[:-1]
            candidates.append("\n".join(lines).strip())

    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        candidates.append(stripped[start : end + 1])

    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(payload, dict):
            return payload

    excerpt = stripped[:200].replace("\n", " ")
    raise AIResponseError(f"The model did not return a JSON object. Response began: {excerpt!r}")


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, Mapping):
                text = part.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    if content is None:
        return ""
    return str(content)


class LLMClient:
    """Make chat-completion requests against an OpenAI-compatible endpoint."""

    def __init__(
        self,
        config: AIConfig,
        *,
        transport: Transport | None = None,
        sleeper: Sleeper | None = None,
    ) -> None:
        if not config.base_url:
            raise AIConfigError("No base URL is configured. Run `archetype ai setup`.")
        if not config.model:
            raise AIConfigError("No model is configured. Run `archetype ai setup`.")
        if not config.api_key:
            raise AIConfigError(
                "No API key is configured. Run `archetype ai setup` or set "
                f"{config.api_key_env}."
            )
        self.config = config
        self._transport = transport or _default_transport
        self._sleeper = sleeper or time.sleep

    def _endpoint(self) -> str:
        base = self.config.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "archetype-py",
        }

    def _request_payload(
        self,
        messages: Sequence[Message],
        *,
        json_mode: bool,
        max_tokens: int | None,
        temperature: float | None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": [dict(message) for message in messages],
            "temperature": self.config.temperature if temperature is None else temperature,
            "max_tokens": self.config.max_output_tokens if max_tokens is None else max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        return payload

    def _post(self, payload: Mapping[str, Any]) -> tuple[int, bytes]:
        data = json.dumps(payload).encode("utf-8")
        return self._transport(self._endpoint(), data, self._headers(), self.config.timeout_seconds)

    def complete(
        self,
        messages: Sequence[Message],
        *,
        json_mode: bool = False,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> str:
        """Return the assistant text for ``messages``."""
        payload = self._request_payload(
            messages,
            json_mode=json_mode,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        response_format_supported = json_mode
        attempt = 0

        while True:
            status, body = self._post(payload)
            if 200 <= status < 300:
                return self._parse_content(body)

            detail = body.decode("utf-8", errors="replace").strip()
            # Some servers reject the OpenAI-only response_format field. Retry
            # once without it so the integration still works on strict servers.
            if (
                status == 400
                and response_format_supported
                and "response_format" in detail.lower()
            ):
                response_format_supported = False
                payload.pop("response_format", None)
                continue

            if status in _RETRYABLE_STATUS and attempt < self.config.max_retries:
                self._sleeper(min(2.0**attempt, 8.0))
                attempt += 1
                continue

            raise AIRequestError(
                f"Model request failed with HTTP {status}: {detail[:500]}",
                status=status,
            )

    def complete_json(
        self,
        messages: Sequence[Message],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> dict[str, Any]:
        """Return a JSON object parsed from the assistant response."""
        text = self.complete(
            messages,
            json_mode=True,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        return extract_json_object(text)

    @staticmethod
    def _parse_content(body: bytes) -> str:
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AIResponseError("The model endpoint returned a non-JSON response.") from exc

        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not isinstance(choices, list) or not choices:
            raise AIResponseError("The model response did not contain any choices.")

        first = choices[0]
        message = first.get("message") if isinstance(first, Mapping) else None
        content = message.get("content") if isinstance(message, Mapping) else None
        text = _content_to_text(content)
        if not text.strip():
            raise AIResponseError("The model returned an empty message.")
        return text

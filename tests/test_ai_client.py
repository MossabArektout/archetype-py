"""Tests for the dependency-free OpenAI-compatible client."""

from __future__ import annotations

import json
import sys
import types

import pytest

from archetype.ai.client import LLMClient, _default_transport, extract_json_object
from archetype.ai.config import AIConfig
from archetype.ai.errors import AIConfigError, AIRequestError, AIResponseError


def _config(**overrides: object) -> AIConfig:
    values = {
        "enabled": True,
        "api_key": "sk-test",
        "base_url": "https://api.example.test/v1",
        "model": "test-model",
        "max_retries": 2,
    }
    values.update(overrides)
    return AIConfig(**values)


def _completion(text: str) -> bytes:
    return json.dumps({"choices": [{"message": {"content": text}}]}).encode("utf-8")


class Recorder:
    def __init__(self, responses: list[tuple[int, bytes]]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, bytes, dict[str, str], float]] = []

    def __call__(self, url, data, headers, timeout):
        self.calls.append((url, data, dict(headers), timeout))
        return self.responses.pop(0)


def test_complete_posts_expected_payload_and_headers() -> None:
    recorder = Recorder([(200, _completion("hello"))])
    client = LLMClient(_config(), transport=recorder, sleeper=lambda _seconds: None)

    result = client.complete([{"role": "user", "content": "hi"}], temperature=0.2)

    assert result == "hello"
    url, data, headers, _timeout = recorder.calls[0]
    assert url == "https://api.example.test/v1/chat/completions"
    assert headers["Authorization"] == "Bearer sk-test"
    payload = json.loads(data)
    assert payload["model"] == "test-model"
    assert payload["temperature"] == 0.2
    assert payload["messages"] == [{"role": "user", "content": "hi"}]


def test_complete_json_parses_fenced_object() -> None:
    recorder = Recorder([(200, _completion('```json\n{"findings": []}\n```'))])
    client = LLMClient(_config(), transport=recorder, sleeper=lambda _seconds: None)

    result = client.complete_json([{"role": "user", "content": "hi"}])

    assert result == {"findings": []}
    payload = json.loads(recorder.calls[0][1])
    assert payload["response_format"] == {"type": "json_object"}


def test_retries_retryable_status() -> None:
    recorder = Recorder([(429, b"slow down"), (200, _completion("ok"))])
    sleeps: list[float] = []
    client = LLMClient(
        _config(max_retries=2),
        transport=recorder,
        sleeper=sleeps.append,
    )

    assert client.complete([{"role": "user", "content": "hi"}]) == "ok"
    assert len(recorder.calls) == 2
    assert sleeps == [1.0]


def test_retries_without_response_format_on_400() -> None:
    recorder = Recorder(
        [
            (400, b'{"error": "unsupported parameter: response_format"}'),
            (200, _completion('{"ok": true}')),
        ]
    )
    client = LLMClient(_config(), transport=recorder, sleeper=lambda _seconds: None)

    assert client.complete_json([{"role": "user", "content": "hi"}]) == {"ok": True}
    second_payload = json.loads(recorder.calls[1][1])
    assert "response_format" not in second_payload


def test_http_error_after_retries_raises_request_error() -> None:
    recorder = Recorder([(500, b"boom"), (500, b"boom"), (500, b"boom")])
    client = LLMClient(
        _config(max_retries=2),
        transport=recorder,
        sleeper=lambda _seconds: None,
    )

    with pytest.raises(AIRequestError) as excinfo:
        client.complete([{"role": "user", "content": "hi"}])

    assert excinfo.value.status == 500
    assert "boom" in str(excinfo.value)


def test_missing_key_raises_config_error() -> None:
    with pytest.raises(AIConfigError):
        LLMClient(_config(api_key=None))


def test_content_list_parts_are_joined() -> None:
    body = json.dumps(
        {"choices": [{"message": {"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}}]}
    ).encode("utf-8")
    recorder = Recorder([(200, body)])
    client = LLMClient(_config(), transport=recorder, sleeper=lambda _seconds: None)

    assert client.complete([{"role": "user", "content": "hi"}]) == "ab"


def test_empty_choices_raise_response_error() -> None:
    recorder = Recorder([(200, b'{"choices": []}')])
    client = LLMClient(_config(), transport=recorder, sleeper=lambda _seconds: None)

    with pytest.raises(AIResponseError):
        client.complete([{"role": "user", "content": "hi"}])


def test_extract_json_object_rejects_non_json() -> None:
    with pytest.raises(AIResponseError):
        extract_json_object("not json at all")


def test_default_transport_uses_httpx_without_following_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: dict[str, object] = {}

    class FakeResponse:
        status_code = 201
        content = b"ok"

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            calls["client"] = kwargs

        def __enter__(self) -> "FakeClient":
            return self

        def __exit__(self, *exc_info: object) -> bool:
            return False

        def post(
            self,
            url: str,
            content: bytes,
            headers: dict[str, str],
            timeout: float,
        ) -> FakeResponse:
            calls["post"] = (url, content, headers, timeout)
            return FakeResponse()

    fake_httpx = types.SimpleNamespace(Client=FakeClient, HTTPError=Exception)
    monkeypatch.setitem(sys.modules, "httpx", fake_httpx)

    status, body = _default_transport(
        "https://api.example.test/v1/chat/completions",
        b"{}",
        {"Authorization": "Bearer test"},
        5.0,
    )

    assert (status, body) == (201, b"ok")
    assert isinstance(calls["client"], dict)
    assert calls["client"]["follow_redirects"] is False
    assert isinstance(calls["post"], tuple)
    assert calls["post"][0] == "https://api.example.test/v1/chat/completions"

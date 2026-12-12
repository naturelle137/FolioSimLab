"""Ollama and llama.cpp server adapters (localhost only, ``httpx``, no streaming)."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any

import httpx
import jsonschema

from foliosimlab.llm.allowlist import require_allowed
from foliosimlab.llm.port import (
    DEFAULT_SEED,
    DEFAULT_TEMPERATURE,
    LlmError,
    LlmResult,
    require_loopback,
)

log = logging.getLogger("foliosimlab.llm")
PROBE_TIMEOUT = 3.0
GENERATE_TIMEOUT = 120.0


class _Adapter:
    def __init__(self, endpoint: str, model: str, *, timeout: float = GENERATE_TIMEOUT) -> None:
        self.endpoint = require_loopback(endpoint)
        self.model = model
        self.timeout = timeout

    def _request(
        self, method: str, path: str, timeout: float, body: dict[str, Any] | None = None
    ) -> Any:
        try:
            # No redirects, no proxy env: the request must stay on the loopback endpoint.
            with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as c:
                r = c.request(method, self.endpoint + path, json=body)
            r.raise_for_status()
            return r.json()
        except httpx.TimeoutException as exc:
            raise LlmError("llm.timeout", path) from exc
        except httpx.HTTPStatusError as exc:
            raise LlmError("llm.http_error", f"{path} {exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise LlmError("llm.unreachable", path) from exc
        except ValueError as exc:
            raise LlmError("llm.bad_response", path) from exc

    def available(self) -> bool:
        try:
            self._probe()
        except LlmError:
            return False
        return True

    def _probe(self) -> None:
        raise NotImplementedError

    def models(self) -> list[str]:
        raise NotImplementedError

    def _chat(self, prompt: str, schema: dict[str, Any] | None, seed: int, temp: float) -> str:
        raise NotImplementedError

    def generate(
        self,
        prompt: str,
        schema: dict[str, Any] | None = None,
        *,
        seed: int = DEFAULT_SEED,
        temperature: float = DEFAULT_TEMPERATURE,
    ) -> LlmResult:
        started = time.monotonic()
        outcome = "ok"
        try:
            require_allowed(self.model)
            text = self._chat(prompt, schema, seed, temperature)
            return LlmResult(text, _validated(text, schema))
        except LlmError as exc:
            outcome = exc.code
            raise
        finally:  # model, prompt hash, seed, duration; never the prompt text
            log.info(
                "llm call model=%s prompt_sha256=%s seed=%d duration_ms=%d outcome=%s",
                self.model,
                hashlib.sha256(prompt.encode()).hexdigest(),
                seed,
                (time.monotonic() - started) * 1000,
                outcome,
            )


def _validated(text: str, schema: dict[str, Any] | None) -> Any:
    if schema is None:
        return None
    try:
        data = json.loads(text)
        jsonschema.validate(data, schema)
    except (ValueError, jsonschema.ValidationError) as exc:
        raise LlmError("llm.schema_mismatch") from exc
    return data


def _content(body: Any, *path: str | int) -> str:
    try:
        for p in path:
            body = body[p]
    except (KeyError, IndexError, TypeError) as exc:
        raise LlmError("llm.bad_response") from exc
    if not isinstance(body, str) or not body.strip():
        raise LlmError("llm.empty_response")
    return body


class OllamaProvider(_Adapter):
    def _probe(self) -> None:
        self._request("GET", "/api/tags", PROBE_TIMEOUT)

    def models(self) -> list[str]:
        body = self._request("GET", "/api/tags", PROBE_TIMEOUT)
        try:
            return [str(m["name"]) for m in body["models"]]
        except (KeyError, TypeError) as exc:
            raise LlmError("llm.bad_response", "/api/tags") from exc

    def _chat(self, prompt: str, schema: dict[str, Any] | None, seed: int, temp: float) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "think": False,
            "options": {"temperature": temp, "seed": seed},
        }
        if schema is not None:
            body["format"] = schema
        res = self._request("POST", "/api/chat", self.timeout, body)
        return _content(res, "message", "content")


class LlamaCppProvider(_Adapter):
    def _probe(self) -> None:
        self._request("GET", "/health", PROBE_TIMEOUT)

    def models(self) -> list[str]:
        body = self._request("GET", "/v1/models", PROBE_TIMEOUT)
        try:
            return [str(m["id"]) for m in body["data"]]
        except (KeyError, TypeError) as exc:
            raise LlmError("llm.bad_response", "/v1/models") from exc

    def _chat(self, prompt: str, schema: dict[str, Any] | None, seed: int, temp: float) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "temperature": temp,
            "seed": seed,
        }
        if schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "response", "strict": True, "schema": schema},
            }
        res = self._request("POST", "/v1/chat/completions", self.timeout, body)
        return _content(res, "choices", 0, "message", "content")

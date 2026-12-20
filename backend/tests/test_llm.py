"""LLM port tests against in-process fake Ollama / llama.cpp servers (loopback, no weights)."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.server import create_app
from foliosimlab.llm import (
    LlamaCppProvider,
    LlmConfig,
    LlmError,
    OllamaProvider,
    allowed_models,
    check_status,
    require_loopback,
)

SCHEMA = {
    "type": "object",
    "properties": {"label": {"type": "string"}},
    "required": ["label"],
    "additionalProperties": False,
}


class Fake:
    """Fake server state: installed models, canned reply, optional delay, recorded requests."""

    def __init__(self) -> None:
        self.installed = ["qwen3:4b"]
        self.reply = '{"label": "ok"}'
        self.delay = 0.0
        self.requests: list[tuple[str, dict[str, Any]]] = []


def _handler(fake: Fake, flavour: str) -> type[BaseHTTPRequestHandler]:
    class H(BaseHTTPRequestHandler):
        def _send(self, body: dict[str, Any]) -> None:
            raw = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if flavour == "ollama" and self.path == "/api/tags":
                self._send({"models": [{"name": m} for m in fake.installed]})
            elif flavour == "llamacpp" and self.path == "/health":
                self._send({"status": "ok"})
            elif flavour == "llamacpp" and self.path == "/v1/models":
                self._send({"data": [{"id": m} for m in fake.installed]})
            else:
                self.send_error(404)

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            fake.requests.append((self.path, body))
            time.sleep(fake.delay)
            try:
                if flavour == "ollama" and self.path == "/api/chat":
                    self._send({"message": {"role": "assistant", "content": fake.reply}})
                elif flavour == "llamacpp" and self.path == "/v1/chat/completions":
                    self._send({"choices": [{"message": {"content": fake.reply}}]})
                else:
                    self.send_error(404)
            except OSError:  # client timed out and left
                pass

        def log_message(self, *_: object) -> None:
            pass

    return H


def _serve(fake: Fake, flavour: str) -> Iterator[str]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _handler(fake, flavour))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def fake() -> Fake:
    return Fake()


@pytest.fixture
def ollama(fake: Fake) -> Iterator[str]:
    yield from _serve(fake, "ollama")


@pytest.fixture
def llamacpp(fake: Fake) -> Iterator[str]:
    yield from _serve(fake, "llamacpp")


def test_allowlist_is_permissive_licences_only() -> None:
    models = allowed_models()
    assert models and {m.license for m in models} <= {"Apache-2.0", "MIT"}
    assert all(m.source_url.startswith("https://") for m in models)
    ids = [m.id for m in models]
    assert len(ids) == len(set(ids))
    # Current Ollama tags (licences checked on the Hugging Face model cards 2026-12-20).
    assert {"qwen3.5:4b", "qwen3.5:9b", "gpt-oss:20b"} <= set(ids)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com:11434",
        "http://192.168.1.5:11434",
        "http://10.0.0.1",
        "http://[::2]/",
        "ftp://127.0.0.1",
        "http://127.0.0.1@evil.com",
    ],
)
def test_non_loopback_refused(url: str) -> None:
    with pytest.raises(LlmError) as e:
        require_loopback(url)
    assert e.value.code in {"llm.endpoint_not_local", "llm.endpoint_invalid"}
    with pytest.raises(LlmError):
        OllamaProvider(url, "qwen3:4b")


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:1/", "http://localhost:11434", "http://[::1]:8080"]
)
def test_loopback_accepted(url: str) -> None:
    assert require_loopback(url) == url.rstrip("/")


def test_ollama_generate_text_and_json(ollama: str, fake: Fake) -> None:
    p = OllamaProvider(ollama, "qwen3:4b")
    assert p.available() and p.models() == ["qwen3:4b"]
    fake.reply = "hello"
    assert p.generate("hi").text == "hello"
    fake.reply = '{"label": "ok"}'
    res = p.generate("hi", SCHEMA)
    assert res.data == {"label": "ok"}
    path, body = fake.requests[-1]
    assert path == "/api/chat" and body["format"] == SCHEMA and body["stream"] is False
    assert body["options"] == {"temperature": 0.0, "seed": 0}  # deterministic defaults


def test_llamacpp_generate_json_schema(llamacpp: str, fake: Fake) -> None:
    p = LlamaCppProvider(llamacpp, "qwen3:4b")
    assert p.available() and p.models() == ["qwen3:4b"]
    assert p.generate("hi", SCHEMA, seed=7, temperature=0.0).data == {"label": "ok"}
    path, body = fake.requests[-1]
    assert path == "/v1/chat/completions" and body["seed"] == 7 and body["temperature"] == 0.0
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA


@pytest.mark.parametrize("reply", ["not json", '{"label": 3}', '{"other": 1}'])
def test_schema_violation_is_typed_error(ollama: str, fake: Fake, reply: str) -> None:
    fake.reply = reply
    with pytest.raises(LlmError) as e:
        OllamaProvider(ollama, "qwen3:4b").generate("hi", SCHEMA)
    assert e.value.code == "llm.schema_mismatch"


def test_model_not_on_allowlist_refused_before_any_request(ollama: str, fake: Fake) -> None:
    with pytest.raises(LlmError) as e:
        OllamaProvider(ollama, "llama3:8b").generate("hi")
    assert e.value.code == "llm.model_not_allowed" and fake.requests == []


def test_timeout_is_typed_error(ollama: str, fake: Fake) -> None:
    fake.delay = 1.0
    with pytest.raises(LlmError) as e:
        OllamaProvider(ollama, "qwen3:4b", timeout=0.2).generate("hi")
    assert e.value.code == "llm.timeout"


def test_unreachable(fake: Fake) -> None:
    p = OllamaProvider("http://127.0.0.1:1", "qwen3:4b")
    assert not p.available()
    with pytest.raises(LlmError) as e:
        p.generate("hi")
    assert e.value.code == "llm.unreachable"


def test_call_log_has_hash_not_prompt(ollama: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="foliosimlab.llm")
    OllamaProvider(ollama, "qwen3:4b").generate("secret prompt text", seed=3)
    line = caplog.records[-1].getMessage()
    assert "model=qwen3:4b" in line and "seed=3" in line and "duration_ms=" in line
    assert "prompt_sha256=" in line and "secret prompt text" not in line


def test_status_states(ollama: str, llamacpp: str, fake: Fake) -> None:
    assert check_status(LlmConfig()).status == "not_configured"
    assert check_status(LlmConfig("ollama", ollama, "")).status == "not_configured"
    bad = check_status(LlmConfig("ollama", ollama, "llama3:8b"))
    assert (bad.status, bad.reason) == ("not_configured", "llm.model_not_allowed")
    assert (
        check_status(LlmConfig("ollama", "http://127.0.0.1:1", "qwen3:4b")).status == "unreachable"
    )
    assert check_status(LlmConfig("ollama", ollama, "qwen3:8b")).status == "model_missing"
    assert check_status(LlmConfig("ollama", ollama, "qwen3:4b")).status == "ready"
    assert check_status(LlmConfig("llamacpp", llamacpp, "qwen3:4b")).status == "ready"
    assert check_status(LlmConfig("llamacpp", llamacpp, "qwen3:8b")).status == "model_missing"


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(tmp_path / "d"))


def test_api_defaults_status_not_configured(client: TestClient) -> None:
    assert client.get("/api/settings/llm").json() == {
        "provider": "none",
        "endpoint": "",
        "model": "",
    }
    st = client.get("/api/llm/status").json()
    assert st["status"] == "not_configured" and st["provider"] == "none"
    assert [m["id"] for m in st["allowed_models"]] == [m.id for m in allowed_models()]
    assert all(m["installed"] is None for m in st["allowed_models"])


def test_api_put_and_status_ready(client: TestClient, ollama: str) -> None:
    body = {"provider": "ollama", "endpoint": ollama, "model": "qwen3:4b"}
    assert client.put("/api/settings/llm", json=body).json() == body
    assert client.get("/api/settings/llm").json() == body
    st = client.get("/api/llm/status").json()
    assert st["status"] == "ready" and st["reason"] is None
    installed = {m["id"]: m["installed"] for m in st["allowed_models"]}
    assert installed["qwen3:4b"] is True and installed["qwen3:8b"] is False


@pytest.mark.parametrize(
    "body,key",
    [
        ({"provider": "ollama", "endpoint": "http://example.com:11434"}, "llm.endpoint_not_local"),
        ({"provider": "ollama", "model": "llama3:8b"}, "llm.model_not_allowed"),
        ({"provider": "openai"}, None),
    ],
)
def test_api_put_refusals_keep_stored(
    client: TestClient, body: dict[str, str], key: str | None
) -> None:
    r = client.put("/api/settings/llm", json=body)
    assert r.status_code == 422
    if key:
        assert r.json()["detail"] == key
    assert client.get("/api/settings/llm").json()["provider"] == "none"

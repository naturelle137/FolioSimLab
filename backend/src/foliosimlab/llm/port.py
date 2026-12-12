"""Port for an optional local language model.

Nothing in the core (simulation, tax, data) depends on this package. Endpoints must be
loopback addresses and only models on the licence allowlist (``models.yaml``) are used.
A failure raises :class:`LlmError` with a message key; an answer is never fabricated.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

DEFAULT_SEED = 0
DEFAULT_TEMPERATURE = 0.0


class LlmError(Exception):
    """Typed failure; ``code`` is a message key (``llm.*``) shown to the user."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class LlmResult:
    text: str
    data: Any = None  # parsed and schema-validated JSON when a schema was given


class LlmProvider(Protocol):
    def available(self) -> bool: ...
    def models(self) -> list[str]: ...
    def generate(
        self,
        prompt: str,
        schema: dict[str, Any] | None = None,
        *,
        seed: int = DEFAULT_SEED,
        temperature: float = DEFAULT_TEMPERATURE,
    ) -> LlmResult: ...


def require_loopback(endpoint: str) -> str:
    """Return the normalised endpoint or raise ``llm.endpoint_not_local``."""
    try:
        parts = urlsplit(endpoint.strip())
        host, _ = parts.hostname, parts.port
    except ValueError as exc:
        raise LlmError("llm.endpoint_invalid", str(exc)) from exc
    if parts.scheme not in ("http", "https") or not host or parts.username or parts.password:
        raise LlmError("llm.endpoint_invalid")
    try:
        local = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = False
    if not local:
        raise LlmError("llm.endpoint_not_local", host)
    return endpoint.strip().rstrip("/")

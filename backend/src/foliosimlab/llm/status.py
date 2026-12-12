"""Provider factory and the status (not_configured, unreachable, model_missing, ready)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from foliosimlab.llm.adapters import LlamaCppProvider, OllamaProvider
from foliosimlab.llm.allowlist import require_allowed
from foliosimlab.llm.port import LlmError, LlmProvider

ProviderName = Literal["none", "ollama", "llamacpp"]
Status = Literal["not_configured", "unreachable", "model_missing", "ready"]
DEFAULT_ENDPOINTS = {"ollama": "http://127.0.0.1:11434", "llamacpp": "http://127.0.0.1:8080"}


@dataclass(frozen=True)
class LlmConfig:
    provider: ProviderName = "none"
    endpoint: str = ""
    model: str = ""

    @property
    def effective_endpoint(self) -> str:
        return self.endpoint or DEFAULT_ENDPOINTS.get(self.provider, "")


def make_provider(cfg: LlmConfig) -> LlmProvider:
    match cfg.provider:
        case "ollama":
            return OllamaProvider(cfg.effective_endpoint, cfg.model)
        case "llamacpp":
            return LlamaCppProvider(cfg.effective_endpoint, cfg.model)
    raise LlmError("llm.not_configured")


@dataclass(frozen=True)
class StatusResult:
    status: Status
    reason: str | None = None  # message key
    installed: tuple[str, ...] | None = None  # models the server reports (None: unknown)


def check_status(cfg: LlmConfig) -> StatusResult:
    if cfg.provider == "none" or not cfg.model:
        return StatusResult("not_configured")
    try:
        require_allowed(cfg.model)
        provider = make_provider(cfg)
    except LlmError as exc:
        return StatusResult("not_configured", exc.code)
    try:
        installed = tuple(provider.models())
    except LlmError as exc:
        return StatusResult("unreachable", exc.code)
    if cfg.model not in installed:
        return StatusResult("model_missing", "llm.model_missing", installed)
    return StatusResult("ready", None, installed)

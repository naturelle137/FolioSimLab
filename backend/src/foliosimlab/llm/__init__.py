"""Optional local LLM port (Ollama / llama.cpp). Never required by any core function."""

from foliosimlab.llm.adapters import LlamaCppProvider, OllamaProvider
from foliosimlab.llm.allowlist import AllowedModel, allowed_models, require_allowed
from foliosimlab.llm.port import LlmError, LlmProvider, LlmResult, require_loopback
from foliosimlab.llm.status import LlmConfig, StatusResult, check_status, make_provider

__all__ = [
    "AllowedModel",
    "LlamaCppProvider",
    "LlmConfig",
    "LlmError",
    "LlmProvider",
    "LlmResult",
    "OllamaProvider",
    "StatusResult",
    "allowed_models",
    "check_status",
    "make_provider",
    "require_allowed",
    "require_loopback",
]

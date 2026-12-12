"""Model allowlist: weights under Apache-2.0 or MIT only (``models.yaml``)."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path

import yaml

from foliosimlab.llm.port import LlmError

ALLOWED_LICENSES = frozenset({"Apache-2.0", "MIT"})


@dataclass(frozen=True)
class AllowedModel:
    id: str
    license: str
    source_url: str


@cache
def allowed_models() -> tuple[AllowedModel, ...]:
    raw = yaml.safe_load((Path(__file__).with_name("models.yaml")).read_text(encoding="utf-8"))
    out = tuple(AllowedModel(**m) for m in raw["models"])
    for m in out:  # a bad shipped list must fail loudly, not widen the allowlist
        if m.license not in ALLOWED_LICENSES:
            raise ValueError(f"{m.id}: weight licence {m.license} is not allowed")
    return out


def require_allowed(model: str) -> AllowedModel:
    for m in allowed_models():
        if m.id == model:
            return m
    raise LlmError("llm.model_not_allowed", model)

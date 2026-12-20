"""Tiny LLM layer shared by every agent in this family. Agents depend on the `LLM` protocol only,
so tests and demos run offline with a reference model and production uses Claude."""

import os
from dataclasses import dataclass
from typing import Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    pass


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


class LLM(Protocol):
    def structured(self, schema: type[T], system: str, user: str) -> tuple[T, Usage]: ...


class ClaudeLLM:
    """Claude via langchain-anthropic with schema-constrained output (json_schema). No temperature is set:
    some current Claude models reject non-default values."""

    def __init__(self, model: str | None = None, api_key: str | None = None):
        key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        if not key:
            raise LLMError("ANTHROPIC_API_KEY is not set (copy .env.example to .env and fill it in)")
        from langchain_anthropic import ChatAnthropic

        self._chat = ChatAnthropic(model=model or os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5"),  # type: ignore[call-arg]
                                   api_key=key, max_tokens=3000, timeout=60, max_retries=2)  # type: ignore[arg-type]
        self._method = os.environ.get("STRUCTURED_METHOD", "json_schema")

    def structured(self, schema: type[T], system: str, user: str) -> tuple[T, Usage]:
        from langchain_core.messages import HumanMessage, SystemMessage

        try:
            out = self._chat.with_structured_output(schema, method=self._method, include_raw=True).invoke(
                [SystemMessage(content=system), HumanMessage(content=user)])
        except Exception as e:  # network, auth, refusal: callers fail safe
            raise LLMError(type(e).__name__) from e
        parsed, raw = out.get("parsed"), out.get("raw")
        if parsed is None:
            raise LLMError("unparseable model output")
        um = getattr(raw, "usage_metadata", None) or {}
        return parsed, Usage(um.get("input_tokens", 0), um.get("output_tokens", 0))


def load_env(path: str = ".env") -> None:
    """Minimal .env reader so `cp .env.example .env` just works (no extra dependency)."""
    if not os.path.isfile(path):
        return
    for line in open(path).read().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

"""Claude API client (official Anthropic SDK). Knows nothing about Marico business logic.

* API key: read from the environment variable named in settings; never logged or included in errors.
* Model, timeout, retries, effort: configuration.
* Retries: the SDK retries rate limits (429), 5xx and connection errors with backoff. That is safe here
  because a model call has no side effects. Tool execution is NEVER retried by this layer.
* Errors are normalised to :class:`LLMError` so the conversation layer can degrade gracefully.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic

from config.settings import (LLM_API_KEY_ENV_VAR, LLM_EFFORT, LLM_MAX_RETRIES, LLM_MAX_TOKENS, LLM_MODEL,
                             LLM_TIMEOUT_SECONDS)


class LLMError(Exception):
    """Normalised model-call failure. ``kind``: config|auth|rate_limit|timeout|connection|server|bad_request|refusal|other."""

    def __init__(self, kind: str, message: str, retryable: bool = False, *, status_code: int | None = None,
                 error_type: str | None = None, detail: str | None = None, request_id: str | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.retryable = retryable
        # Sanitised diagnostics only (never keys or headers): HTTP status, Anthropic error type/message, request id.
        self.status_code, self.error_type, self.detail, self.request_id = status_code, error_type, detail, request_id

    def diagnostic(self) -> dict[str, Any]:
        """Safe-to-log facts about the failure (empty values omitted)."""
        d = {"kind": self.kind, "status": self.status_code, "error_type": self.error_type,
             "detail": self.detail, "request_id": self.request_id}
        return {k: v for k, v in d.items() if v is not None}


_SECRET = re.compile(r"(sk-ant-[A-Za-z0-9_\-]*|sk-[A-Za-z0-9_\-]{8,}|Bearer\s+\S+|x-api-key\S*)", re.I)


def _sanitise(text: Any, limit: int = 300) -> str:
    """Redact anything that looks like a credential and cap the length."""
    return _SECRET.sub("[redacted]", str(text))[:limit]


def _api_diag(exc: "anthropic.APIStatusError") -> dict[str, Any]:
    """HTTP status + Anthropic error type/message + request id from an SDK status error (no headers, no key)."""
    body = getattr(exc, "body", None)
    err = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
    return {"status_code": getattr(exc, "status_code", None),
            "error_type": _sanitise(err.get("type"), 80) if err.get("type") else None,
            "detail": _sanitise(err.get("message") or getattr(exc, "message", ""), 300) or None,
            "request_id": _sanitise(getattr(exc, "request_id", None), 80) if getattr(exc, "request_id", None) else None}


@dataclass
class ToolCall:
    id: str
    name: str
    input: Any


@dataclass
class LLMResponse:
    """Provider-neutral view of one model response."""

    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str = "end_turn"
    content: list[dict[str, Any]] = field(default_factory=list)   # assistant content, ready to put back in history
    usage: dict[str, int] = field(default_factory=dict)
    model: str | None = None
    request_id: str | None = None


class LLMBackend(Protocol):
    """What the conversation layer needs. The real client and test fakes both implement it."""

    def create_message(self, system: list[dict[str, Any]], messages: list[dict[str, Any]],
                       tools: list[dict[str, Any]]) -> LLMResponse: ...


class AnthropicLLM:
    """Real backend using ``anthropic.Anthropic().messages.create``."""

    def __init__(self, model: str = LLM_MODEL, max_tokens: int = LLM_MAX_TOKENS, timeout: float = LLM_TIMEOUT_SECONDS,
                 max_retries: int = LLM_MAX_RETRIES, effort: str | None = LLM_EFFORT,
                 client: anthropic.Anthropic | None = None) -> None:
        self.model, self.max_tokens, self.effort = model, max_tokens, effort
        self._client = client
        self._timeout, self._max_retries = timeout, max_retries

    def is_configured(self) -> bool:
        return bool(os.environ.get(LLM_API_KEY_ENV_VAR))

    @property
    def client(self) -> anthropic.Anthropic:
        if self._client is None:
            key = os.environ.get(LLM_API_KEY_ENV_VAR)
            if not key:
                raise LLMError("config", f"{LLM_API_KEY_ENV_VAR} is not set")  # message never contains the key
            self._client = anthropic.Anthropic(api_key=key, timeout=self._timeout, max_retries=self._max_retries)
        return self._client

    def create_message(self, system: list[dict[str, Any]], messages: list[dict[str, Any]],
                       tools: list[dict[str, Any]]) -> LLMResponse:
        params: dict[str, Any] = dict(model=self.model, max_tokens=self.max_tokens, system=system,
                                      messages=messages, tools=tools)  # tool_choice left on auto (forced use is rejected on newer models)
        if self.effort:
            params["output_config"] = {"effort": self.effort}
        try:
            response = self.client.messages.create(**params)
        except LLMError:
            raise
        except anthropic.AuthenticationError as exc:
            raise LLMError("auth", "Anthropic authentication failed", **_api_diag(exc)) from exc
        except anthropic.PermissionDeniedError as exc:
            raise LLMError("auth", "Anthropic permission denied", **_api_diag(exc)) from exc
        except anthropic.RateLimitError as exc:
            raise LLMError("rate_limit", "Anthropic rate limit (retries exhausted)", True, **_api_diag(exc)) from exc
        except anthropic.APITimeoutError as exc:
            raise LLMError("timeout", "Anthropic request timed out (retries exhausted)", True) from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError("connection", "Could not reach the Anthropic API", True) from exc
        except anthropic.BadRequestError as exc:
            raise LLMError("bad_request", f"Anthropic rejected the request: {exc.message}", **_api_diag(exc)) from exc
        except anthropic.APIStatusError as exc:
            kind = "server" if exc.status_code >= 500 else "other"
            raise LLMError(kind, f"Anthropic API error {exc.status_code}", exc.status_code >= 500, **_api_diag(exc)) from exc
        return self._normalise(response)

    @staticmethod
    def _normalise(response: Any) -> LLMResponse:
        if response.stop_reason == "refusal":
            raise LLMError("refusal", "The model declined to respond")
        if response.stop_reason not in ("end_turn", "tool_use", "stop_sequence"):
            # max_tokens (a tool call may be cut off mid-JSON), pause_turn, context overflow...: never act on it
            raise LLMError("truncated", f"Unusable stop_reason: {response.stop_reason}")
        text_parts: list[str] = []
        calls: list[ToolCall] = []
        content: list[dict[str, Any]] = []
        for block in response.content:
            content.append(block.model_dump(exclude_none=True))   # keep every block (incl. thinking) unchanged
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                calls.append(ToolCall(block.id, block.name, block.input))
        usage = {k: getattr(response.usage, k, 0) or 0 for k in ("input_tokens", "output_tokens")}
        return LLMResponse("".join(text_parts).strip(), calls, response.stop_reason or "end_turn", content, usage,
                           getattr(response, "model", None), getattr(response, "_request_id", None))


def get_llm() -> LLMBackend:
    """Pick the model backend from MARICO_LLM_PROVIDER (default ``anthropic``).

    Free / local options: groq | gemini | openrouter | ollama | openai_compat. For those, MARICO_LLM_MODEL is required
    (no default is assumed); MARICO_LLM_BASE_URL overrides the preset URL.
    """
    provider = (os.getenv("MARICO_LLM_PROVIDER") or "anthropic").strip().lower()
    if provider == "anthropic":
        return AnthropicLLM()
    from agent.llm_openai_compat import OpenAICompatLLM
    model = os.getenv("MARICO_LLM_MODEL", "")
    return OpenAICompatLLM(provider, model, os.getenv("MARICO_LLM_BASE_URL") or None, max_tokens=min(LLM_MAX_TOKENS, 2048),
                           timeout=LLM_TIMEOUT_SECONDS, max_retries=LLM_MAX_RETRIES)

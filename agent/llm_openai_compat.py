"""Free-tier / local model backend that speaks the OpenAI-compatible chat-completions format.

Works with Groq, Google Gemini (OpenAI-compatible endpoint), OpenRouter and a local Ollama server. It implements the
same ``create_message`` interface as ``AnthropicLLM``: the conversation layer keeps its Anthropic-style history
(text / tool_use / tool_result blocks) and this adapter translates in both directions. It knows nothing about Marico
business rules, and every safety guard stays in the conversation / tool layers.

* Key: read from an environment variable at call time; never logged, never placed in errors.
* Never acts on malformed output: unparsable tool arguments or a truncated reply raise ``LLMError``.
* Retries (429 / 5xx / connection) are safe because a model call has no side effects; tool execution is never retried.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Callable

from agent.llm_client import LLMError, LLMResponse, ToolCall, _sanitise

PRESETS: dict[str, dict[str, str]] = {
    "groq": {"base_url": "https://api.groq.com/openai/v1", "key_env": "GROQ_API_KEY"},
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "key_env": "GEMINI_API_KEY"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "key_env": "OPENROUTER_API_KEY"},
    "ollama": {"base_url": "http://localhost:11434/v1", "key_env": ""},          # local, no key
    "openai_compat": {"base_url": "", "key_env": "MARICO_LLM_API_KEY"},          # any other compatible server
}

Transport = Callable[[str, dict[str, str], bytes, float], tuple[int, bytes]]


def _urllib_transport(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - URL comes from configuration
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def to_openai_messages(system: list[dict[str, Any]], messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Anthropic-style system blocks + history -> OpenAI chat messages."""
    out: list[dict[str, Any]] = [{"role": "system", "content": "\n\n".join(b.get("text", "") for b in system)}]
    for m in messages:
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": m["role"], "content": content})
            continue
        if m["role"] == "assistant":
            text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
            calls = []
            for b in content:
                if b.get("type") != "tool_use":
                    continue
                call = {"id": b["id"], "type": "function",
                        "function": {"name": b["name"], "arguments": json.dumps(b.get("input", {}), ensure_ascii=False)}}
                if b.get("extra_content"):                 # e.g. Gemini 3 thought_signature: must be echoed back unchanged
                    call["extra_content"] = b["extra_content"]
                calls.append(call)
            msg: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)                      # thinking blocks (Anthropic-only) are dropped
        else:
            for b in content:
                if b.get("type") == "tool_result":
                    c = b.get("content")
                    out.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                                "content": c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)})
                elif b.get("type") == "text":
                    out.append({"role": "user", "content": b.get("text", "")})
    return out


def to_openai_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                               "parameters": t.get("input_schema", {"type": "object", "properties": {}})}}
            for t in tools]


class OpenAICompatLLM:
    """Backend for any OpenAI-compatible /chat/completions server."""

    def __init__(self, provider: str, model: str, base_url: str | None = None, key_env: str | None = None,
                 max_tokens: int = 2048, timeout: float = 30.0, max_retries: int = 2,
                 transport: Transport | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
        preset = PRESETS.get(provider)
        if preset is None:
            raise LLMError("config", f"Unknown MARICO_LLM_PROVIDER {provider!r}; use one of {sorted(PRESETS)}")
        self.provider, self.model, self.max_tokens = provider, model, max_tokens
        self.base_url = (base_url or preset["base_url"]).rstrip("/")
        self.key_env = key_env if key_env is not None else preset["key_env"]
        self._timeout, self._retries, self._transport, self._sleep = timeout, max_retries, transport or _urllib_transport, sleep

    # -- configuration check used by the API layer (never exposes the key)
    def is_configured(self) -> bool:
        return bool(self.base_url and self.model and (not self.key_env or os.environ.get(self.key_env)))

    def create_message(self, system: list[dict[str, Any]], messages: list[dict[str, Any]],
                       tools: list[dict[str, Any]]) -> LLMResponse:
        if not self.is_configured():
            raise LLMError("config", f"LLM provider {self.provider!r} is not fully configured (base URL, model, key)")
        payload: dict[str, Any] = {"model": self.model, "max_tokens": self.max_tokens,
                                   "messages": to_openai_messages(system, messages)}
        if tools:
            payload["tools"] = to_openai_tools(tools)
        headers = {"Content-Type": "application/json"}
        if self.key_env:
            headers["Authorization"] = "Bearer " + os.environ[self.key_env]
        body = json.dumps(payload).encode()
        status, raw = 0, b""
        for attempt in range(self._retries + 1):
            try:
                status, raw = self._transport(f"{self.base_url}/chat/completions", headers, body, self._timeout)
            except TimeoutError as exc:
                if attempt >= self._retries:
                    raise LLMError("timeout", "LLM request timed out (retries exhausted)", True) from exc
            except OSError as exc:
                if attempt >= self._retries:
                    raise LLMError("connection", "Could not reach the LLM server", True) from exc
            else:
                if status != 429 and status < 500:
                    break
                if attempt >= self._retries:
                    break
            self._sleep(min(2 ** attempt, 8))
        return self._handle(status, raw)

    def _handle(self, status: int, raw: bytes) -> LLMResponse:
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            data = {}
        if status != 200:
            err = data.get("error") if isinstance(data, dict) else None
            err = err if isinstance(err, dict) else (data[0].get("error", {}) if isinstance(data, list) and data and isinstance(data[0], dict) else {})
            diag = {"status_code": status, "error_type": _sanitise(err.get("type") or err.get("status") or "", 80) or None,
                    "detail": _sanitise(err.get("message", ""), 300) or None}
            if status in (401, 403):
                raise LLMError("auth", "LLM authentication failed", **diag)
            if status == 429:
                raise LLMError("rate_limit", "LLM rate limit (retries exhausted)", True, **diag)
            if status >= 500:
                raise LLMError("server", f"LLM server error {status}", True, **diag)
            raise LLMError("bad_request" if status == 400 else "other", f"LLM error {status}", **diag)
        try:
            choice = data["choices"][0]
            msg, finish = choice["message"], choice.get("finish_reason")
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("other", "Unexpected LLM response shape") from exc
        if finish == "content_filter":
            raise LLMError("refusal", "The model declined to respond")
        if finish == "length":
            raise LLMError("truncated", "Unusable finish_reason: length")      # a tool call may be cut mid-JSON
        text = (msg.get("content") or "").strip()
        calls: list[ToolCall] = []
        content: list[dict[str, Any]] = [{"type": "text", "text": text}] if text else []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError as exc:
                raise LLMError("other", "Model returned unparsable tool arguments") from exc
            if not isinstance(args, dict) or not fn.get("name"):
                raise LLMError("other", "Model returned an invalid tool call")
            cid = tc.get("id") or f"call_{uuid.uuid4().hex[:12]}"
            calls.append(ToolCall(cid, fn["name"], args))
            block: dict[str, Any] = {"type": "tool_use", "id": cid, "name": fn["name"], "input": args}
            if tc.get("extra_content"):                    # provider-specific data needed on the next request
                block["extra_content"] = tc["extra_content"]
            content.append(block)
        u = data.get("usage") or {}
        usage = {"input_tokens": int(u.get("prompt_tokens") or 0), "output_tokens": int(u.get("completion_tokens") or 0)}
        return LLMResponse(text, calls, "tool_use" if calls else "end_turn", content, usage, data.get("model"), data.get("id"))

"""LLM access for agents.

OpenAILLM   used when OPENAI_API_KEY or OPENROUTER_API_KEY is set (OpenRouter speaks the same Chat
            Completions API at its own address, so one client serves both). Chat Completions with JSON mode for
            structured output; every structured answer is validated with Pydantic and
            retried once with the validation error, then refused (never passed on).
SandboxLLM  used otherwise. It never calls a network service and every answer it gives
            is labeled Simulated. Structured calls return None, so callers fall back
            to their deterministic rules and mark the result Simulated.

Models never do arithmetic in AgentsMind: totals, scores and dates are computed in code.

Performance (docs/PERFORMANCE.md):
  * every call records latency and the provider's token usage (perf.record), per model
  * temperature-0 calls (routing, planning, CV rubrics) are cached for LLM_CACHE_SECONDS
  * prompts are trimmed to LLM_MAX_INPUT_TOKENS (the longest message loses its middle)
  * JSON schemas are sent compacted (no titles), which saves about a fifth of the schema tokens
"""
from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from .. import perf
from .untrusted import SYSTEM_RULE

log = logging.getLogger("agentsmind.llm")
SIMULATED_LABEL = "Simulated"
M = TypeVar("M", bound=BaseModel)


class LLMError(Exception):
    """The model call failed or returned something unusable. The message is safe to show."""


@dataclass(frozen=True)
class LLMResult:
    text: str
    simulated: bool
    model: str


class LLM(Protocol):
    model: str
    simulated: bool

    def complete(self, prompt: str, *, temperature: float = 0.3, system: str | None = None) -> LLMResult: ...

    def complete_json(self, *, system: str, user: str, schema: type[M], temperature: float = 0.0) -> M | None: ...


class SandboxLLM:
    """Deterministic stand-in. Output says plainly that no model produced it."""

    model = "sandbox"
    simulated = True

    def complete(self, prompt: str, *, temperature: float = 0.3, system: str | None = None) -> LLMResult:
        first = next((ln.strip() for ln in prompt.splitlines() if ln.strip()), "")[:120]
        text = (f"[{SIMULATED_LABEL}] No language model is configured, so this is a placeholder, "
                f"not a real answer. The request was prepared correctly ({len(prompt)} characters; "
                f"starts with: \"{first}\"). Add OPENROUTER_API_KEY or OPENAI_API_KEY to .env for live answers.")
        return LLMResult(text=text, simulated=True, model=self.model)

    def complete_json(self, *, system: str, user: str, schema: type[M], temperature: float = 0.0) -> M | None:
        return None


_llm_cache = perf.TTLCache("llm", max_items=1024)


def compact_schema(schema: dict) -> dict:
    """The JSON schema without the parts a model does not need (titles), so it costs fewer tokens."""
    if isinstance(schema, dict):
        # "title" strings are labels; a property that is itself named "title" is a dict and stays
        return {k: compact_schema(v) for k, v in schema.items() if not (k == "title" and isinstance(v, str))}
    if isinstance(schema, list):
        return [compact_schema(v) for v in schema]
    return schema


def fit_messages(messages: list[dict], max_tokens: int) -> tuple[list[dict], int]:
    """Trim the longest message(s) until the prompt fits the budget. Returns (messages, characters removed).

    The system message is trimmed last, and never below 2,000 characters (it carries the safety rules).
    """
    msgs = [dict(m) for m in messages]
    budget_chars = max_tokens * 4
    removed = 0
    for _ in range(len(msgs) * 2):
        total = sum(len(m.get("content") or "") for m in msgs)
        if total <= budget_chars:
            break
        order = sorted(range(len(msgs)), key=lambda i: (msgs[i]["role"] == "system", -len(msgs[i]["content"] or "")))
        i = order[0]
        cur = msgs[i]["content"] or ""
        floor = 2000 if msgs[i]["role"] == "system" else 500
        target = max(floor, len(cur) - (total - budget_chars))
        if target >= len(cur):
            break
        msgs[i]["content"] = perf.trim_middle(cur, target)
        removed += len(cur) - len(msgs[i]["content"])
    return msgs, max(removed, 0)


class OpenAILLM:
    simulated = False

    def __init__(self, api_key: str, model: str, timeout: float = 30.0, *, max_input_tokens: int = 12000,
                 max_output_tokens: int | None = None, cache_seconds: float = 3600.0, base_url: str | None = None,
                 provider: str = "OpenAI", key_name: str = "OPENAI_API_KEY"):
        from openai import OpenAI

        self.model = model
        self.provider = provider
        self.key_name = key_name
        self.max_input_tokens = max_input_tokens
        self.max_output_tokens = max_output_tokens
        self.cache_seconds = cache_seconds
        headers = {"X-Title": "AgentsMind"} if base_url and "openrouter" in base_url else None
        self._client = OpenAI(api_key=api_key, timeout=timeout, max_retries=2, base_url=base_url,
                              default_headers=headers)
        self._json_mode_ok = True  # some OpenRouter models refuse response_format; then the prompt alone asks for JSON

    def _chat(self, messages: list[dict], temperature: float, json_mode: bool,
              accept: Callable[[str], bool] | None = None) -> str:
        """One chat call. Deterministic (temperature 0) answers are cached when `accept` (if given) passes."""
        messages, cut = fit_messages(messages, self.max_input_tokens)
        if cut:
            perf.note_trimmed(cut)
            log.info("llm prompt trimmed", extra={"chars_removed": cut, "model": self.model})
        cacheable = temperature <= 0 and self.cache_seconds > 0
        key = perf.cache_key(self.model, messages, json_mode, self.max_output_tokens) if cacheable else ""
        if cacheable:
            hit = _llm_cache.get(key)
            if hit is not None:
                perf.record("llm", self.model, 0.0, cached=True)
                return hit
        start = time.perf_counter()
        ok, usage = False, None
        try:
            text, usage = self._create(messages, temperature, json_mode)
            ok = True
        finally:
            perf.record("llm", self.model, (time.perf_counter() - start) * 1000, ok=ok,
                        prompt_tokens=getattr(usage, "prompt_tokens", 0) or 0,
                        completion_tokens=getattr(usage, "completion_tokens", 0) or 0)
        if cacheable and (accept is None or accept(text)):
            _llm_cache.set(key, text, self.cache_seconds)
        return text

    def _create(self, messages: list[dict], temperature: float, json_mode: bool):
        import openai

        p = self.provider
        kw: dict = {"response_format": {"type": "json_object"}} if json_mode and self._json_mode_ok else {}
        if self.max_output_tokens:
            kw["max_tokens"] = self.max_output_tokens
        try:
            try:
                r = self._client.chat.completions.create(model=self.model, messages=messages,
                                                         temperature=temperature, **kw)
            except openai.BadRequestError:
                if "response_format" not in kw:
                    raise
                self._json_mode_ok = False  # this model has no JSON mode: ask in the prompt, validate as always
                kw.pop("response_format")
                r = self._client.chat.completions.create(model=self.model, messages=messages,
                                                         temperature=temperature, **kw)
        except openai.AuthenticationError as exc:
            raise LLMError(f"{p} rejected the API key. Check {self.key_name} in .env.") from exc
        except openai.PermissionDeniedError as exc:
            raise LLMError(f"{p} refused the request (credits, model access or region). Check your {p} "
                           "account.") from exc
        except openai.NotFoundError as exc:
            raise LLMError(f"{p} does not know the model '{self.model}'. Check the model name in .env.") from exc
        except openai.RateLimitError as exc:
            raise LLMError(f"{p} rate limit or quota reached. Try again later.") from exc
        except openai.APITimeoutError as exc:
            raise LLMError(f"{p} did not answer in time.") from exc
        except openai.APIConnectionError as exc:
            raise LLMError(f"{p} is not reachable from this computer.") from exc
        except openai.APIError as exc:
            raise LLMError(f"{p} returned an error ({type(exc).__name__}).") from exc
        if not getattr(r, "choices", None):  # OpenRouter can answer 200 with an error body and no choices
            raise LLMError(f"{p} returned no answer for the model '{self.model}'.")
        choice = r.choices[0]
        if choice.finish_reason == "content_filter":
            raise LLMError("The model refused this request.")
        text = (choice.message.content or "").strip()
        if not text:
            raise LLMError("The model returned an empty answer.")
        return text, getattr(r, "usage", None)

    def complete(self, prompt: str, *, temperature: float = 0.3, system: str | None = None) -> LLMResult:
        msgs = [{"role": "system", "content": system or SYSTEM_RULE}, {"role": "user", "content": prompt}]
        return LLMResult(text=self._chat(msgs, temperature, json_mode=False), simulated=False, model=self.model)

    def complete_json(self, *, system: str, user: str, schema: type[M], temperature: float = 0.0) -> M | None:
        shape = json.dumps(compact_schema(schema.model_json_schema()), separators=(",", ":"))
        msgs = [{"role": "system", "content": f"{system}\n\n{SYSTEM_RULE}\n\nAnswer with one JSON object that "
                                              f"matches this JSON schema:\n{shape}"},
                {"role": "user", "content": user}]
        last: ValidationError | json.JSONDecodeError | None = None

        def valid(raw: str) -> bool:
            try:
                schema.model_validate_json(raw)
                return True
            except ValidationError:
                return False

        for _ in range(2):
            raw = self._chat(msgs, temperature, json_mode=True, accept=valid)
            try:
                return schema.model_validate_json(raw)
            except ValidationError as exc:
                last = exc
                msgs += [{"role": "assistant", "content": raw},
                         {"role": "user", "content": f"That JSON did not match the schema: {exc.errors()[:3]}. "
                                                     "Send corrected JSON only."}]
        log.warning("llm json invalid twice", extra={"schema": schema.__name__, "error": str(last)[:300]})
        raise LLMError("The model's answer did not have the expected structure, so it was not used.")


_clients: dict[tuple, OpenAILLM] = {}


def get_llm() -> LLM:
    """One client per configuration (OpenAI or OpenRouter), reused across turns: its HTTP connection pool stays
    warm (a new client per message paid TLS setup on every first call)."""
    from ..settings import get_settings

    s = get_settings()
    if not s.llm_configured:
        return SandboxLLM()
    key = (s.llm_provider_name, s.llm_key, s.llm_model, s.llm_base_url, s.llm_max_input_tokens,
           s.llm_max_output_tokens, s.llm_cache_seconds)
    llm = _clients.get(key)
    if llm is None:
        llm = _clients[key] = OpenAILLM(
            s.llm_key, s.llm_model, max_input_tokens=s.llm_max_input_tokens, max_output_tokens=s.llm_max_output_tokens,
            cache_seconds=s.llm_cache_seconds, base_url=s.llm_base_url, provider=s.llm_label,
            key_name="OPENROUTER_API_KEY" if s.llm_provider_name == "openrouter" else "OPENAI_API_KEY")
    return llm

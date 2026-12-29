"""OpenAILLM performance features with a fake OpenAI client (no network, no key):
token usage is recorded, deterministic calls are cached, prompts are trimmed, schemas are compacted."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel


class Out(BaseModel):
    agent: str
    title: str = ""  # a property called "title" must survive schema compaction


class FakeCompletions:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls: list[dict] = []

    def create(self, **kw):
        self.calls.append(kw)
        text = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        n_in = sum(len(m["content"]) for m in kw["messages"]) // 4
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=text))],
                               usage=SimpleNamespace(prompt_tokens=n_in, completion_tokens=7))


def make(answers, **kw):
    pytest.importorskip("openai")
    from agentsmind.agents.llm import OpenAILLM

    llm = OpenAILLM("sk-test", "gpt-test", **kw)
    fake = FakeCompletions(answers)
    llm._client = SimpleNamespace(chat=SimpleNamespace(completions=fake))
    return llm, fake


@pytest.fixture(autouse=True)
def _fresh():
    from agentsmind import perf

    perf.reset()
    yield
    perf.reset()


def test_usage_is_recorded_per_model_and_per_turn():
    from agentsmind import perf

    llm, _ = make(["hello"])
    with perf.turn() as t:
        llm.complete("Say hello", temperature=0.3)
    s = t.summary()
    assert s["llm_calls"] == 1 and s["completion_tokens"] == 7 and s["prompt_tokens"] > 0
    row = next(r for r in perf.snapshot()["rows"] if r["kind"] == "llm")
    assert row["name"] == "gpt-test" and row["completion_tokens"] == 7


def test_temperature_zero_answers_are_cached():
    from agentsmind import perf

    llm, fake = make(['{"agent": "it"}'])
    a = llm.complete_json(system="route", user="my laptop is broken", schema=Out)
    b = llm.complete_json(system="route", user="my laptop is broken", schema=Out)
    assert a == b and a.agent == "it"
    assert len(fake.calls) == 1  # second answer came from the cache
    assert perf.snapshot()["caches"]["llm"]["hits"] >= 1
    llm.complete_json(system="route", user="something else", schema=Out)
    assert len(fake.calls) == 2  # different prompt: a new call


def test_creative_calls_are_not_cached():
    llm, fake = make(["one", "two"])
    llm.complete("write a warm email", temperature=0.3)
    llm.complete("write a warm email", temperature=0.3)
    assert len(fake.calls) == 2


def test_cache_can_be_turned_off():
    llm, fake = make(['{"agent": "hr"}'], cache_seconds=0)
    llm.complete_json(system="s", user="u", schema=Out)
    llm.complete_json(system="s", user="u", schema=Out)
    assert len(fake.calls) == 2


def test_invalid_json_is_never_cached():
    llm, fake = make(['{"nope": 1}', '{"agent": "finance"}', '{"agent": "finance"}'])
    assert llm.complete_json(system="s", user="u", schema=Out).agent == "finance"  # retried once
    assert len(fake.calls) == 2
    assert llm.complete_json(system="s", user="u", schema=Out).agent == "finance"
    # the bad first answer was not cached, so the first message is asked again (and now answers well)
    assert len(fake.calls) == 3


def test_long_prompts_are_trimmed_to_the_budget():
    from agentsmind import perf

    llm, fake = make(["ok"], max_input_tokens=1000)
    doc = "START " + "lorem ipsum " * 5000 + " END"
    with perf.turn() as t:
        llm.complete(f"Summarise:\n{doc}", temperature=0.2)
    sent = fake.calls[0]["messages"]
    total = sum(len(m["content"]) for m in sent)
    assert total <= 1000 * 4
    user = sent[1]["content"]
    assert user.startswith("Summarise:\nSTART") and user.endswith("END") and "trimmed" in user
    assert t.summary()["trimmed_chars"] > 50_000


def test_short_prompts_are_untouched():
    from agentsmind.agents.llm import fit_messages

    msgs = [{"role": "system", "content": "rules"}, {"role": "user", "content": "hi"}]
    out, cut = fit_messages(msgs, 1000)
    assert out == msgs and cut == 0


def test_system_rules_are_trimmed_last():
    from agentsmind.agents.llm import fit_messages

    msgs = [{"role": "system", "content": "S" * 3000}, {"role": "user", "content": "U" * 20000}]
    out, _ = fit_messages(msgs, 1500)  # 6000 characters
    assert out[0]["content"] == "S" * 3000
    assert len(out[1]["content"]) <= 3000


def test_schema_is_compacted_but_keeps_a_title_property():
    from agentsmind.agents.llm import compact_schema

    full = Out.model_json_schema()
    small = compact_schema(full)
    assert "title" in small["properties"]  # the field named title
    assert "title" not in small and "title" not in small["properties"]["agent"]
    assert len(json.dumps(small)) < len(json.dumps(full))


def test_max_output_tokens_is_passed_when_set():
    llm, fake = make(["ok"], max_output_tokens=256)
    llm.complete("x")
    assert fake.calls[0]["max_tokens"] == 256
    llm2, fake2 = make(["ok"])
    llm2.complete("x")
    assert "max_tokens" not in fake2.calls[0]


def test_get_llm_reuses_one_client(monkeypatch):
    pytest.importorskip("openai")
    from agentsmind.agents import llm as L
    from agentsmind.settings import reset_settings_cache

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-reuse")
    reset_settings_cache()
    L._clients.clear()
    try:
        a, b = L.get_llm(), L.get_llm()
        assert a is b and not a.simulated
    finally:
        L._clients.clear()
        monkeypatch.delenv("OPENAI_API_KEY")
        reset_settings_cache()
    assert L.get_llm().simulated  # no key: sandbox


def test_blank_optional_settings_are_treated_as_unset(monkeypatch):
    """Render/.env with `LLM_MAX_OUTPUT_TOKENS=` (empty) must start, not fail validation."""
    from agentsmind.settings import get_settings, reset_settings_cache

    monkeypatch.setenv("LLM_MAX_OUTPUT_TOKENS", "")
    monkeypatch.setenv("OPENAI_API_KEY", "  ")
    reset_settings_cache()
    try:
        s = get_settings()
        assert s.llm_max_output_tokens is None and not s.llm_configured
        monkeypatch.setenv("LLM_MAX_OUTPUT_TOKENS", "800")
        reset_settings_cache()
        assert get_settings().llm_max_output_tokens == 800
    finally:
        reset_settings_cache()


# ── OpenRouter ──────────────────────────────────────────────────────────────────

def _settings(monkeypatch, **env):
    from agentsmind.settings import get_settings, reset_settings_cache

    for k in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "LLM_PROVIDER", "OPENROUTER_MODEL", "OPENAI_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AGENTSMIND_ENV_FILE", "")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    reset_settings_cache()
    return get_settings()


def test_provider_is_chosen_from_the_keys(monkeypatch):
    from agentsmind.settings import reset_settings_cache

    try:
        s = _settings(monkeypatch, OPENROUTER_API_KEY="sk-or-test")
        assert (s.llm_provider_name, s.llm_model, s.llm_base_url, s.llm_label) == (
            "openrouter", "openai/gpt-4o-mini", "https://openrouter.ai/api/v1", "OpenRouter")
        assert s.llm_configured and s.llm_key == "sk-or-test"
        s = _settings(monkeypatch, OPENAI_API_KEY="sk-test")
        assert (s.llm_provider_name, s.llm_model, s.llm_base_url) == ("openai", "gpt-4o-mini", None)
        s = _settings(monkeypatch, OPENAI_API_KEY="sk-test", OPENROUTER_API_KEY="sk-or-test")
        assert s.llm_provider_name == "openai"  # both keys and no LLM_PROVIDER: the original behaviour
        s = _settings(monkeypatch, OPENAI_API_KEY="sk-test", OPENROUTER_API_KEY="sk-or-test", LLM_PROVIDER="OpenRouter",
                      OPENROUTER_MODEL="anthropic/claude-sonnet-4")
        assert (s.llm_provider_name, s.llm_model, s.llm_key) == ("openrouter", "anthropic/claude-sonnet-4", "sk-or-test")
        s = _settings(monkeypatch, LLM_PROVIDER="openrouter")
        assert not s.llm_configured  # chosen but no key: sandbox
        with pytest.raises(Exception, match="LLM_PROVIDER"):
            _settings(monkeypatch, LLM_PROVIDER="gemini")
    finally:
        reset_settings_cache()


def test_get_llm_builds_an_openrouter_client(monkeypatch):
    pytest.importorskip("openai")
    from agentsmind.agents import llm as L
    from agentsmind.settings import reset_settings_cache

    L._clients.clear()
    try:
        _settings(monkeypatch, OPENROUTER_API_KEY="sk-or-test", OPENROUTER_MODEL="google/gemini-2.5-flash")
        llm = L.get_llm()
        assert not llm.simulated and llm.model == "google/gemini-2.5-flash" and llm.provider == "OpenRouter"
        assert str(llm._client.base_url).rstrip("/") == "https://openrouter.ai/api/v1"
        assert llm.key_name == "OPENROUTER_API_KEY"
    finally:
        L._clients.clear()
        reset_settings_cache()


class _NoJsonMode(FakeCompletions):
    """A model that refuses response_format, as some OpenRouter models do."""

    def create(self, **kw):
        import httpx
        import openai

        if "response_format" in kw:
            self.calls.append(kw)
            req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
            raise openai.BadRequestError("response_format not supported", response=httpx.Response(400, request=req),
                                         body=None)
        return super().create(**kw)


def test_a_model_without_json_mode_still_gives_validated_json():
    pytest.importorskip("openai")
    from pydantic import BaseModel

    class Out(BaseModel):
        agent: str

    llm, _ = make(['{"agent": "hr"}'], cache_seconds=0)
    fake = _NoJsonMode(['{"agent": "hr"}'])
    llm._client = SimpleNamespace(chat=SimpleNamespace(completions=fake))
    assert llm.complete_json(system="route", user="hire", schema=Out).agent == "hr"
    assert "response_format" in fake.calls[0] and "response_format" not in fake.calls[1]
    llm.complete_json(system="route", user="again", schema=Out)
    assert "response_format" not in fake.calls[-1]  # remembered: no second failed call


def test_openrouter_errors_name_openrouter_and_its_key():
    pytest.importorskip("openai")
    import httpx
    import openai

    from agentsmind.agents.llm import LLMError, OpenAILLM

    llm = OpenAILLM("sk-or-bad", "openai/gpt-4o-mini", base_url="https://openrouter.ai/api/v1", provider="OpenRouter",
                    key_name="OPENROUTER_API_KEY", cache_seconds=0)
    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")

    def failing(exc):
        def create(**_):
            raise exc
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    llm._client = failing(openai.AuthenticationError("bad key", response=httpx.Response(401, request=req), body=None))
    with pytest.raises(LLMError, match="OpenRouter rejected the API key. Check OPENROUTER_API_KEY"):
        llm.complete("hi")
    llm._client = failing(openai.NotFoundError("no model", response=httpx.Response(404, request=req), body=None))
    with pytest.raises(LLMError, match="does not know the model 'openai/gpt-4o-mini'"):
        llm.complete("hi")
    empty = SimpleNamespace(create=lambda **_: SimpleNamespace(choices=[], usage=None))
    llm._client = SimpleNamespace(chat=SimpleNamespace(completions=empty))
    with pytest.raises(LLMError, match="OpenRouter returned no answer"):
        llm.complete("hi")

"""Unit tests for agentsmind.perf: TTL cache, parallel runner, prompt trimming, turn profiles."""
from __future__ import annotations

import threading
import time

import pytest


@pytest.fixture(autouse=True)
def _fresh():
    from agentsmind import perf
    from agentsmind.settings import reset_settings_cache

    reset_settings_cache()
    perf.reset()
    yield
    perf.reset()


# ── TTL cache ───────────────────────────────────────────────────────────────

def test_cache_hit_miss_and_expiry(monkeypatch):
    from agentsmind import perf

    c = perf.TTLCache("t-expiry", max_items=10)
    now = [1000.0]
    monkeypatch.setattr(perf.time, "monotonic", lambda: now[0])
    assert c.get("a") is None
    c.set("a", {"v": 1}, ttl=5)
    assert c.get("a") == {"v": 1}
    now[0] += 6
    assert c.get("a") is None  # expired and dropped
    s = c.stats()
    assert (s["hits"], s["misses"], s["items"]) == (1, 2, 0)


def test_cache_zero_ttl_stores_nothing():
    from agentsmind import perf

    c = perf.TTLCache("t-zero")
    c.set("a", 1, ttl=0)
    assert c.get("a") is None and c.stats()["items"] == 0


def test_cache_is_lru_bounded():
    from agentsmind import perf

    c = perf.TTLCache("t-lru", max_items=2)
    c.set("a", 1, ttl=60)
    c.set("b", 2, ttl=60)
    assert c.get("a") == 1  # a is now the most recent
    c.set("c", 3, ttl=60)  # evicts b
    assert c.get("b") is None and c.get("a") == 1 and c.get("c") == 3
    assert c.stats()["evictions"] == 1


def test_cache_invalidate_by_group():
    from agentsmind import perf

    c = perf.TTLCache("t-group")
    c.set("x1", 1, 60, group="finance-mcp")
    c.set("x2", 2, 60, group="finance-mcp")
    c.set("y1", 3, 60, group="it-mcp")
    assert c.invalidate("finance-mcp") == 2
    assert c.get("x1") is None and c.get("y1") == 3


def test_cache_key_ignores_dict_order():
    from agentsmind import perf

    assert perf.cache_key("t", {"a": 1, "b": 2}) == perf.cache_key("t", {"b": 2, "a": 1})
    assert perf.cache_key("t", {"a": 1}) != perf.cache_key("t", {"a": 2})


# ── parallel runner ─────────────────────────────────────────────────────────

def test_run_parallel_keeps_order_and_runs_concurrently(monkeypatch):
    from agentsmind import perf

    monkeypatch.setenv("PARALLEL_WORKERS", "6")

    def slow(x):
        time.sleep(0.2)
        return x * 10

    start = time.perf_counter()
    out = perf.run_parallel(slow, [1, 2, 3, 4, 5, 6])
    took = time.perf_counter() - start
    assert out == [10, 20, 30, 40, 50, 60]
    assert took < 0.6, f"6 x 0.2 s calls took {took:.2f} s; they did not overlap"


def test_run_parallel_returns_exceptions_in_place():
    from agentsmind import perf

    def f(x):
        if x == 2:
            raise ValueError("bad item")
        return x

    out = perf.run_parallel(f, [1, 2, 3])
    assert out[0] == 1 and out[2] == 3
    assert isinstance(out[1], ValueError) and str(out[1]) == "bad item"


def test_run_parallel_respects_the_worker_limit():
    from agentsmind import perf

    live, peak, lock = [0], [0], threading.Lock()

    def f(_):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        time.sleep(0.05)
        with lock:
            live[0] -= 1

    perf.run_parallel(f, range(12), max_workers=3)
    assert peak[0] <= 3


def test_nested_run_parallel_does_not_deadlock():
    from agentsmind import perf

    def inner(x):
        return sum(perf.run_parallel(lambda y: y + x, [1, 2, 3]))

    assert perf.run_parallel(inner, list(range(20)), max_workers=2) == [6 + 3 * x for x in range(20)]


def test_run_parallel_inline_for_one_item():
    from agentsmind import perf

    caller = threading.current_thread().name
    assert perf.run_parallel(lambda _: threading.current_thread().name, ["only"]) == [caller]
    assert perf.run_parallel(lambda x: x, []) == []


# ── trimming ────────────────────────────────────────────────────────────────

def test_trim_middle_keeps_head_and_tail_within_budget():
    from agentsmind import perf

    text = "HEAD-" + "x" * 10_000 + "-TAIL"
    out = perf.trim_middle(text, 1000)
    assert len(out) <= 1000
    assert out.startswith("HEAD-") and out.endswith("-TAIL")
    assert "characters trimmed" in out
    assert perf.trim_middle("short", 1000) == "short"


def test_estimate_tokens():
    from agentsmind import perf

    assert perf.estimate_tokens("") == 0
    assert perf.estimate_tokens("abcd" * 100) == 100


# ── profiles ────────────────────────────────────────────────────────────────

def test_turn_collects_llm_and_tool_samples_including_worker_threads():
    from agentsmind import perf

    with perf.turn() as t:
        perf.record("llm", "gpt-x", 120, prompt_tokens=300, completion_tokens=40)
        perf.run_parallel(lambda i: perf.record("tool", "drive_read_file", 50), range(4))
        perf.record("tool", "drive_read_file", 0)
        perf.record("mcp", "drive_read_file", 0, cached=True)
    s = t.summary()
    assert (s["llm_calls"], s["prompt_tokens"], s["completion_tokens"], s["total_tokens"]) == (1, 300, 40, 340)
    assert (s["tool_calls"], s["cache_hits"]) == (5, 1)
    assert s["latency_ms"] >= 0 and len(t.spans) == 7

    snap = perf.snapshot()
    rows = {(r["kind"], r["name"]): r for r in snap["rows"]}
    assert rows[("tool", "drive_read_file")]["count"] == 5
    assert rows[("mcp", "drive_read_file")]["cache_hits"] == 1
    assert rows[("llm", "gpt-x")]["prompt_tokens"] == 300
    assert rows[("turn", "assistant")]["count"] == 1
    assert snap["totals"]["llm"]["completion_tokens"] == 40


def test_samples_outside_a_turn_only_go_to_the_totals():
    from agentsmind import perf

    perf.record("mcp", "it_list_tickets", 10)
    assert perf.current_turn() is None
    assert perf.snapshot()["totals"]["mcp"]["count"] == 1


def test_percentiles_and_errors():
    from agentsmind import perf

    for ms in range(1, 101):
        perf.record("mcp", "x", float(ms), ok=ms != 50)
    r = next(r for r in perf.snapshot()["rows"] if r["name"] == "x")
    assert r["errors"] == 1 and r["max_ms"] == 100.0
    assert 45 <= r["p50_ms"] <= 55 and 90 <= r["p95_ms"] <= 100


def test_timed_marks_errors():
    from agentsmind import perf

    with pytest.raises(RuntimeError), perf.timed("agent", "it"):
        raise RuntimeError("boom")
    r = next(r for r in perf.snapshot()["rows"] if r["name"] == "it")
    assert r["errors"] == 1

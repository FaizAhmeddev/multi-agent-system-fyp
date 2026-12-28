"""Performance: latency and token profiling, small TTL caches, and a bounded thread pool.

Profiling
    record(kind, name, ms, ...) adds one sample (an LLM call, an MCP tool call, an agent
    step or a whole turn) to process-wide stats: count, errors, total/avg/p50/p95/max
    latency, prompt and completion tokens, cache hits. Samples also go to the turn that
    is running in this context (`turn()`), so every assistant message can store its own
    profile in Message.meta["perf"]. GET /api/admin/perf shows the totals.

Caching
    TTLCache is a thread-safe LRU with a time-to-live per entry. It is used for read-only
    MCP tool results (invalidated per server on any write) and for deterministic LLM calls
    (temperature 0: routing, planning, CV rubrics). Both can be turned off in .env.

Parallel work
    run_parallel(fn, items) runs independent, side-effect-free calls (MCP reads, CV rubric
    LLM calls) on a shared, bounded thread pool and keeps the input order. Database work
    stays on the caller's thread: SQLAlchemy sessions are not thread-safe.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, TypeVar

log = logging.getLogger("agentsmind.perf")
T = TypeVar("T")
R = TypeVar("R")

# ---------------------------------------------------------------------------- token estimate


def estimate_tokens(text: str) -> int:
    """Rough token count without a tokenizer: about 4 characters per token for English text."""
    return (len(text) + 3) // 4 if text else 0


def trim_middle(text: str, max_chars: int, marker: str = "\n[... {n} characters trimmed to save tokens ...]\n") -> str:
    """Keep the start and the end of a long text (headers and signatures carry most meaning)."""
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    cut = len(text) - max_chars
    note = marker.format(n=cut)
    keep = max(0, max_chars - len(note))
    head = int(keep * 0.7)
    return text[:head] + note + text[len(text) - (keep - head):]


# ---------------------------------------------------------------------------- stats


@dataclass
class _Stat:
    count: int = 0
    errors: int = 0
    total_ms: float = 0.0
    max_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_hits: int = 0
    samples: deque = field(default_factory=lambda: deque(maxlen=500))

    def add(self, ms: float, ok: bool, prompt_tokens: int, completion_tokens: int, cached: bool) -> None:
        self.count += 1
        self.errors += 0 if ok else 1
        self.cache_hits += 1 if cached else 0
        self.total_ms += ms
        self.max_ms = max(self.max_ms, ms)
        self.prompt_tokens += prompt_tokens
        self.completion_tokens += completion_tokens
        self.samples.append(ms)

    def snapshot(self) -> dict[str, Any]:
        s = sorted(self.samples)

        def pct(p: float) -> float:
            return round(s[min(len(s) - 1, int(p * len(s)))], 1) if s else 0.0

        return {"count": self.count, "errors": self.errors, "cache_hits": self.cache_hits,
                "avg_ms": round(self.total_ms / self.count, 1) if self.count else 0.0,
                "p50_ms": pct(0.50), "p95_ms": pct(0.95), "max_ms": round(self.max_ms, 1),
                "prompt_tokens": self.prompt_tokens, "completion_tokens": self.completion_tokens}


_lock = threading.Lock()
_stats: dict[tuple[str, str], _Stat] = {}


@dataclass
class TurnProfile:
    """Everything one assistant turn spent: wall time, LLM calls and tokens, tool calls, cache hits."""
    started: float = field(default_factory=time.perf_counter)
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    tool_calls: int = 0
    cache_hits: int = 0
    llm_ms: float = 0.0
    tool_ms: float = 0.0
    trimmed_chars: int = 0
    spans: list[dict[str, Any]] = field(default_factory=list)

    def add(self, kind: str, name: str, ms: float, ok: bool, pt: int, ct: int, cached: bool) -> None:
        with _lock:
            if kind == "llm":
                self.llm_calls += 1
                self.prompt_tokens += pt
                self.completion_tokens += ct
                self.llm_ms += ms
            elif kind == "tool":  # every gateway call, whatever runs it (MCP, in-process, connector)
                self.tool_calls += 1
                self.tool_ms += ms
            self.cache_hits += 1 if cached else 0
            if kind == "mcp" and not cached:
                return  # the gateway's "tool" span already covers this call
            if len(self.spans) < 200:
                self.spans.append({"kind": kind, "name": name, "ms": round(ms, 1), "ok": ok,
                                   **({"tokens": pt + ct} if pt or ct else {}), **({"cached": True} if cached else {})})

    def summary(self) -> dict[str, Any]:
        return {"latency_ms": int((time.perf_counter() - self.started) * 1000), "llm_calls": self.llm_calls,
                "llm_ms": int(self.llm_ms), "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens, "total_tokens": self.prompt_tokens + self.completion_tokens,
                "tool_calls": self.tool_calls, "tool_ms": int(self.tool_ms), "cache_hits": self.cache_hits,
                "trimmed_chars": self.trimmed_chars}


_turn: contextvars.ContextVar[TurnProfile | None] = contextvars.ContextVar("agentsmind_turn", default=None)


def record(kind: str, name: str, ms: float, *, ok: bool = True, prompt_tokens: int = 0, completion_tokens: int = 0,
           cached: bool = False) -> None:
    """Add one sample. kind: llm | tool (gateway) | mcp (network, with cache hits) | agent | turn."""
    with _lock:
        _stats.setdefault((kind, name), _Stat()).add(ms, ok, prompt_tokens, completion_tokens, cached)
    t = _turn.get()
    if t is not None and kind in ("llm", "tool", "mcp"):
        t.add(kind, name, ms, ok, prompt_tokens, completion_tokens, cached)


def note_trimmed(chars: int) -> None:
    t = _turn.get()
    if t is not None and chars > 0:
        with _lock:
            t.trimmed_chars += chars


@contextmanager
def timed(kind: str, name: str) -> Iterator[dict[str, Any]]:
    """with timed("agent", "hr") as m: ...   (set m["ok"] = False to count an error)"""
    m: dict[str, Any] = {"ok": True}
    start = time.perf_counter()
    try:
        yield m
    except BaseException:
        m["ok"] = False
        raise
    finally:
        record(kind, name, (time.perf_counter() - start) * 1000, ok=m["ok"])


@contextmanager
def turn() -> Iterator[TurnProfile]:
    """Collect the profile of one assistant turn (nested calls in this context, and in threads started with
    run_parallel, add to it)."""
    prof = TurnProfile()
    token = _turn.set(prof)
    try:
        yield prof
    finally:
        _turn.reset(token)
        s = prof.summary()
        record("turn", "assistant", s["latency_ms"], prompt_tokens=prof.prompt_tokens,
               completion_tokens=prof.completion_tokens)
        log.info("turn profile", extra={"perf": s})


def current_turn() -> TurnProfile | None:
    return _turn.get()


def snapshot() -> dict[str, Any]:
    with _lock:
        rows = [{"kind": k, "name": n, **st.snapshot()} for (k, n), st in _stats.items()]
    rows.sort(key=lambda r: (r["kind"], -r["count"] * r["avg_ms"]))
    totals: dict[str, dict[str, Any]] = {}
    for r in rows:
        t = totals.setdefault(r["kind"], {"count": 0, "errors": 0, "cache_hits": 0, "prompt_tokens": 0,
                                          "completion_tokens": 0, "total_ms": 0.0})
        for k in ("count", "errors", "cache_hits", "prompt_tokens", "completion_tokens"):
            t[k] += r[k]
        t["total_ms"] = round(t["total_ms"] + r["avg_ms"] * r["count"], 1)
    return {"totals": totals, "rows": rows, "caches": {n: c.stats() for n, c in _caches.items()}}


def reset() -> None:
    with _lock:
        _stats.clear()
    for c in _caches.values():
        c.clear()


# ---------------------------------------------------------------------------- caches


class TTLCache:
    """Thread-safe LRU cache with a time-to-live. ttl <= 0 disables it."""

    def __init__(self, name: str, max_items: int = 512):
        self.name, self.max_items = name, max_items
        self._data: OrderedDict[str, tuple[float, Any, str]] = OrderedDict()  # key -> (expires, value, group)
        self._lock = threading.Lock()
        self.hits = self.misses = self.evictions = 0
        _caches[name] = self

    def get(self, key: str) -> Any | None:
        now = time.monotonic()
        with self._lock:
            item = self._data.get(key)
            if item is None or item[0] < now:
                if item is not None:
                    del self._data[key]
                self.misses += 1
                return None
            self._data.move_to_end(key)
            self.hits += 1
            return item[1]

    def set(self, key: str, value: Any, ttl: float, group: str = "") -> None:
        if ttl <= 0:
            return
        with self._lock:
            self._data[key] = (time.monotonic() + ttl, value, group)
            self._data.move_to_end(key)
            while len(self._data) > self.max_items:
                self._data.popitem(last=False)
                self.evictions += 1

    def invalidate(self, group: str) -> int:
        with self._lock:
            keys = [k for k, (_, _, g) in self._data.items() if g == group]
            for k in keys:
                del self._data[k]
            return len(keys)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self.hits = self.misses = self.evictions = 0

    def stats(self) -> dict[str, Any]:
        with self._lock:
            total = self.hits + self.misses
            return {"items": len(self._data), "max_items": self.max_items, "hits": self.hits, "misses": self.misses,
                    "evictions": self.evictions, "hit_rate": round(self.hits / total, 3) if total else 0.0}


_caches: dict[str, TTLCache] = {}


def cache_key(*parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


# ---------------------------------------------------------------------------- parallel

_pool: ThreadPoolExecutor | None = None
_pool_lock = threading.Lock()


def workers() -> int:
    """PARALLEL_WORKERS from the settings (or the environment, where the full settings cannot load)."""
    import os

    try:
        from .settings import get_settings

        return max(1, get_settings().parallel_workers)
    except Exception:  # noqa: BLE001 - e.g. tools and tests that run agents without a configured app
        try:
            return max(1, min(32, int(os.environ.get("PARALLEL_WORKERS", "6"))))
        except ValueError:
            return 6


def _executor() -> ThreadPoolExecutor:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=max(workers(), 8), thread_name_prefix="agentsmind-par")
        return _pool


def run_parallel(fn: Callable[[T], R], items: Iterable[T], *, max_workers: int | None = None) -> list[R | BaseException]:
    """fn(item) for every item, at most max_workers at a time, results in input order.

    An exception raised by one call is returned in its place (the others still run), so the caller decides
    what a failure means. With one item, or max_workers == 1, it runs inline (no thread hop).
    """
    items = list(items)
    if not items:
        return []
    limit = max_workers or workers()

    def safe(x: T) -> R | BaseException:
        try:
            return fn(x)
        except Exception as exc:  # noqa: BLE001 - returned to the caller
            return exc

    nested = threading.current_thread().name.startswith("agentsmind-par")  # never wait on our own pool
    if len(items) == 1 or limit <= 1 or nested:
        return [safe(x) for x in items]
    out: list[R | BaseException] = [None] * len(items)  # type: ignore[list-item]
    sem = threading.Semaphore(limit)
    pool = _executor()

    def job(i: int, x: T, ctx: contextvars.Context) -> None:
        try:
            out[i] = ctx.run(safe, x)  # the caller's context: request id, turn profile
        finally:
            sem.release()

    futures = []
    for i, x in enumerate(items):
        sem.acquire()
        futures.append(pool.submit(job, i, x, contextvars.copy_context()))
    for f in futures:
        f.result()
    return out


def shutdown_pool() -> None:
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.shutdown(wait=False, cancel_futures=True)
            _pool = None

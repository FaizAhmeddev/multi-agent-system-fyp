"""Agents: compiled graphs are reused across turns without mixing contexts, read_many works on any context,
and CV screening scores CVs in parallel with the ranking unchanged."""
from __future__ import annotations

import threading
import time

from fakectx import FakeCtx

from agentsmind.assistant import base
from agentsmind.assistant.orchestrator import AGENTS, run_turn


def test_graph_is_compiled_once_per_agent():
    base._graphs.clear()
    g1 = base.build_graph(AGENTS["calendar"])
    g2 = base.build_graph(AGENTS["calendar"])
    g3 = base.build_graph(AGENTS["it"])
    assert g1 is g2 and g1 is not g3


def test_reused_graph_uses_each_turns_own_context(tmp_path):
    base._graphs.clear()
    a = FakeCtx(tmp_path / "a", roles=("employee",))
    b = FakeCtx(tmp_path / "b", roles=("employee",))
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a.add_event("Standup", "2026-10-29T15:00")
    run_turn(a, "Am I free tomorrow at 3 pm?")
    run_turn(b, "Am I free tomorrow at 3 pm?")
    assert a.reads and b.reads  # each context did its own reads
    assert all(e.get("agent") != "orchestrator" for e in b.events if e["type"] == "step")
    assert len(base._graphs) >= 1
    # contexts are not leaked between turns
    assert base._ctx.get() is None


def test_graph_invoked_outside_run_agent_fails_clearly():
    g = base.build_graph(AGENTS["it"])
    out = g.invoke({"text": "my laptop is broken", "slots": {}, "cards": [], "proposals": []})
    assert out["cards"][-1].kind == "error"  # the node failure became an error card, not a crash


def test_read_many_falls_back_to_sequential_reads(tmp_path):
    ctx = FakeCtx(tmp_path, roles=("hr",), tools={"drive_read_file": lambda a: {"id": a["file_id"], "text": "t"}})
    out = base.read_many(ctx, "hr", [("drive_read_file", {"file_id": "1"}), ("drive_read_file", {"file_id": "2"})])
    assert [r.data["id"] for r in out] == ["1", "2"]
    assert [a["file_id"] for _, a in ctx.reads] == ["1", "2"]
    assert base.read_many(ctx, "hr", []) == []


def test_read_many_uses_the_contexts_batch_method(tmp_path):
    class BatchCtx(FakeCtx):
        batches = []

        def read_many(self, agent, calls):
            self.batches.append((agent, calls))
            return [self.read(agent, t, a) for t, a in calls]

    ctx = BatchCtx(tmp_path, roles=("hr",), tools={"cv_folder_read": lambda a: {"text": a["file_id"]}})
    base.read_many(ctx, "hr", [("cv_folder_read", {"file_id": "x"})])
    assert ctx.batches == [("hr", [("cv_folder_read", {"file_id": "x"})])]


class SlowLLM:
    """A 'live' model whose rubric call takes a while, to show the CVs are scored side by side."""
    model, simulated = "slow-test", False

    def __init__(self):
        self.live = self.peak = 0
        self.lock = threading.Lock()

    def complete(self, prompt, *, temperature=0.3, system=None):
        from agentsmind.agents.llm import LLMResult

        return LLMResult(text="ok", simulated=False, model=self.model)

    def complete_json(self, *, system, user, schema, temperature=0.0):
        with self.lock:
            self.live += 1
            self.peak = max(self.peak, self.live)
        time.sleep(0.2)
        with self.lock:
            self.live -= 1
        return None  # rules fall back to the sandbox rubric: same scores as without a model


def _cv_tools():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "sandbox_data" / "drive" / "HR"
    cvs = sorted((root / "CVs").glob("*.txt"))
    files = [{"id": p.name, "name": p.name, "mime_type": "text/plain", "modified": "", "size": 1, "link": ""}
             for p in cvs]
    jd = root / "Job_Description_Python_Developer.txt"

    def search(a):
        if "job" in a["query"].lower() or "description" in a["query"].lower() or "python" in a["query"].lower():
            return {"items": [{"id": jd.name, "name": jd.name, "mime_type": "text/plain", "modified": "", "size": 1,
                               "link": ""}], "mode": "sandbox", "simulated": True}
        return {"items": files, "mode": "sandbox", "simulated": True}

    def read(a):
        p = jd if a["file_id"] == jd.name else root / "CVs" / a["file_id"]
        return {"id": p.name, "name": p.name, "text": p.read_text(), "mode": "sandbox", "simulated": True}

    return {"drive_search": search, "drive_read_file": read}, len(cvs)


def test_cv_rubrics_run_in_parallel_and_ranking_is_stable(tmp_path):
    tools, n = _cv_tools()
    seq = FakeCtx(tmp_path, roles=("hr",), tools=tools)
    first = run_turn(seq, "Screen CVs from Drive for the Python Developer role")
    llm = SlowLLM()
    par = FakeCtx(tmp_path, roles=("hr",), tools=tools, llm=llm)
    start = time.perf_counter()
    second = run_turn(par, "Screen CVs from Drive for the Python Developer role")
    took = time.perf_counter() - start

    def ranking(res):
        card = next(c for c in res.cards if c.kind not in ("text", "error"))
        return [r.get("candidate") or r.get("Candidate") for r in (card.data or {}).get("rows", [])] or card.body

    assert ranking(first) == ranking(second)
    screened = llm.peak  # how many rubric calls overlapped
    if n > 1:
        assert screened > 1, "CV rubric calls ran one at a time"
        assert took < 0.2 * n, f"{n} rubric calls of 0.2 s took {took:.2f} s"

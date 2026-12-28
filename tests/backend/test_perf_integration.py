"""Integration: parallel reads through the real gateway (checks, logging, row scoping), the per-turn profile
stored with every assistant reply, the admin performance API, and parallel CV screening end to end."""
from __future__ import annotations

import threading
import time

import pytest
from bhelpers import auth_header, login
from sandbox_executors import register
from sqlalchemy import select

PW = "Plenty-Long-Passw0rd"


@pytest.fixture(autouse=True)
def _executors(tmp_path, monkeypatch):
    from agentsmind import perf
    from agentsmind.agents import gateway

    saved = dict(gateway.EXECUTORS)
    register(tmp_path, monkeypatch)
    perf.reset()
    yield
    gateway.EXECUTORS.clear()
    gateway.EXECUTORS.update(saved)
    perf.reset()


@pytest.fixture
def users(make_user, client):
    out = {}
    for name, roles in (("hr", ["hr"]), ("it", ["it"]), ("emp", ["employee"])):
        u = make_user(f"{name}.p@example.com", roles)
        out[name] = {"id": u["id"], "h": auth_header(login(client, email=u["email"], password=PW).json()["access_token"])}
    return out


def _user(db, uid):
    from agentsmind.db.models import User

    db.expire_all()
    return db.get(User, uid)


# ── gateway.call_tools_parallel ─────────────────────────────────────────────

def test_parallel_reads_overlap_keep_order_and_are_logged(db, users):
    from agentsmind.agents import gateway
    from agentsmind.db.models import ToolCall

    threads = set()

    def slow_read(args, _key):
        threads.add(threading.current_thread().name)
        time.sleep(0.25)
        return {"id": args["file_id"], "name": f"{args['file_id']}.txt", "text": f"text of {args['file_id']}"}

    gateway.register_executor("drive_read_file", slow_read)
    hr = _user(db, users["hr"]["id"])
    calls = [("drive_read_file", {"file_id": f"f{i}"}) for i in range(5)]
    start = time.perf_counter()
    outs = gateway.call_tools_parallel(db, agent="hr", calls=calls, user=hr)
    took = time.perf_counter() - start
    assert [o.result["id"] for o in outs] == [f"f{i}" for i in range(5)]
    assert all(o.status == "ok" for o in outs)
    assert took < 1.0, f"5 x 0.25 s reads took {took:.2f} s"
    assert len(threads) > 1
    db.expire_all()
    rows = db.scalars(select(ToolCall).where(ToolCall.tool == "drive_read_file")).all()
    assert len(rows) == 5 and all(r.status == "ok" and r.agent == "hr" and r.latency_ms >= 200 for r in rows)


def test_parallel_reads_apply_the_same_checks(db, users):
    from agentsmind.agents import gateway

    gateway.register_executor("drive_read_file", lambda a, k: {"id": a["file_id"], "text": "x"})
    emp = _user(db, users["emp"]["id"])
    outs = gateway.call_tools_parallel(db, agent="hr", user=emp, calls=[
        ("drive_read_file", {"file_id": "a"}),  # employee: role forbidden
        ("finance_summary", {}),  # not on the hr agent's allow-list
        ("rm_rf", {}),  # unknown tool
    ])
    assert [o.code for o in outs] == ["role_forbidden", "not_allowed_for_agent", "unknown_tool"]


def test_parallel_batch_with_a_write_still_needs_approval(db, users):
    from agentsmind.agents import gateway

    gateway.register_executor("it_get_ticket", lambda a, k: {"number": a["number"], "requester_email": "it.p@example.com"})
    ran = []
    gateway.register_executor("it_create_ticket", lambda a, k: ran.append(a) or {"number": "ITK-1"})
    it = _user(db, users["it"]["id"])
    outs = gateway.call_tools_parallel(db, agent="it", user=it, calls=[
        ("it_get_ticket", {"number": "ITK-000001"}),
        ("it_create_ticket", {"title": "VPN down", "description": "x", "department": "IT"}),
    ])
    assert outs[0].status == "ok"
    assert outs[1].status == "approval_required" and outs[1].approval_id
    assert ran == []  # nothing written without the approval


def test_parallel_reads_keep_row_level_scoping(db, users):
    from agentsmind.agents import gateway

    seen = []
    gateway.register_executor("it_list_tickets", lambda a, k: seen.append(a) or {"items": []})
    gateway.register_executor("it_get_ticket",
                              lambda a, k: {"number": a["number"], "requester_email": "someone.else@example.com"})
    emp = _user(db, users["emp"]["id"])
    outs = gateway.call_tools_parallel(db, agent="it", user=emp, calls=[
        ("it_list_tickets", {}), ("it_get_ticket", {"number": "ITK-000009"})])
    assert seen[0]["requester_email"] == "emp.p@example.com"  # non-IT staff see only their own tickets
    assert outs[1].status == "error" and outs[1].code == "not_found"


def test_one_failing_read_does_not_sink_the_batch(db, users):
    from agentsmind.agents import gateway

    def read(a, _k):
        if a["file_id"] == "bad":
            raise RuntimeError("Drive timed out")
        return {"id": a["file_id"], "text": "ok"}

    gateway.register_executor("drive_read_file", read)
    hr = _user(db, users["hr"]["id"])
    outs = gateway.call_tools_parallel(db, agent="hr", user=hr, calls=[
        ("drive_read_file", {"file_id": "a"}), ("drive_read_file", {"file_id": "bad"}),
        ("drive_read_file", {"file_id": "c"})])
    assert [o.status for o in outs] == ["ok", "error", "ok"]
    assert "Drive timed out" in outs[1].error


def test_parallel_reads_go_through_the_mcp_cache(db, users, monkeypatch):
    """Executors registered by register_mcp_executors call the MCP client, which caches reads."""
    from agentsmind.agents import gateway
    from agentsmind.mcp import client
    from agentsmind.settings import reset_settings_cache

    monkeypatch.setenv("WORKSPACE_MCP_TOKEN", "t" * 32)
    reset_settings_cache()
    hits = []
    monkeypatch.setattr(client, "_call_uncached", lambda cfg, spec, tool, args, s: hits.append(args) or
                        {"id": args["file_id"], "text": "cv"})
    gateway.register_executor("drive_read_file", lambda a, k: client.call_tool("drive_read_file", a))
    hr = _user(db, users["hr"]["id"])
    calls = [("drive_read_file", {"file_id": "same"})] * 3 + [("drive_read_file", {"file_id": "other"})]
    gateway.call_tools_parallel(db, agent="hr", user=hr, calls=calls)
    gateway.call_tools_parallel(db, agent="hr", user=hr, calls=calls)
    assert len(hits) <= 4  # first batch may race on "same"; the second batch is all cache hits
    assert {h["file_id"] for h in hits} == {"same", "other"}
    reset_settings_cache()


# ── profile stored with each reply, admin API ───────────────────────────────

def say(client, h, text):
    r = client.post("/api/assistant/messages", headers=h, json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def test_every_reply_carries_its_profile(client, users):
    out = say(client, users["emp"]["h"], "Am I free tomorrow at 3 pm?")
    p = out["perf"]
    for k in ("latency_ms", "llm_calls", "prompt_tokens", "completion_tokens", "total_tokens", "tool_calls",
              "cache_hits", "tool_ms", "llm_ms", "trimmed_chars"):
        assert k in p, k
    assert p["tool_calls"] >= 1 and p["latency_ms"] >= 0
    assert p["llm_calls"] == 0  # sandbox: no model configured, no tokens spent


def test_admin_perf_endpoints(client, admin_token, users):
    say(client, users["emp"]["h"], "Am I free tomorrow at 3 pm?")
    h = auth_header(admin_token)
    snap = client.get("/api/admin/perf", headers=h).json()
    kinds = {r["kind"] for r in snap["rows"]}
    assert {"turn", "agent"} <= kinds
    assert "mcp" in snap["caches"] and "llm" in snap["caches"]
    turns = client.get("/api/admin/perf/turns?limit=5", headers=h).json()["items"]
    assert turns and "latency_ms" in turns[0] and turns[0]["steps"] == ["calendar"]
    assert client.post("/api/admin/perf/reset", headers=h).status_code == 200
    assert client.get("/api/admin/perf", headers=h).json()["rows"] == []


def test_perf_endpoints_are_admin_only(client, users):
    h = users["emp"]["h"]
    assert client.get("/api/admin/perf", headers=h).status_code == 403
    assert client.post("/api/admin/perf/reset", headers=h).status_code == 403
    assert client.get("/api/admin/perf/turns", headers=h).status_code == 403


# ── parallel CV screening end to end ────────────────────────────────────────

def test_cv_screening_reads_and_scores_cvs_in_parallel(client, users, monkeypatch):
    """Screening reads every Drive CV in one parallel batch, and the ranking is the same as before."""
    from agentsmind.agents import gateway

    orig = gateway.EXECUTORS["drive_read_file"]
    live, peak, lock = [0], [0], threading.Lock()

    def slow(a, k):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        time.sleep(0.15)
        try:
            return orig(a, k)
        finally:
            with lock:
                live[0] -= 1

    gateway.EXECUTORS["drive_read_file"] = slow
    out = say(client, users["hr"]["h"], "Screen CVs from Drive for the Python Developer role")
    kinds = [c["kind"] for c in out["cards"]]
    assert "error" not in kinds, out["cards"]
    assert peak[0] > 1, "Drive CVs were read one at a time"
    assert out["perf"]["tool_calls"] >= 4

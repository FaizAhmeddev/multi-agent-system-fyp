"""MCP client read cache: hits, per-tool lifetimes, invalidation on writes, errors never cached.

The network call (_call_uncached) is replaced by a counter, so no MCP server is started.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def mcp(monkeypatch):
    from agentsmind import perf
    from agentsmind.mcp import client
    from agentsmind.settings import reset_settings_cache

    monkeypatch.setenv("FINANCE_MCP_TOKEN", "t" * 32)
    monkeypatch.setenv("IT_MCP_TOKEN", "t" * 32)
    monkeypatch.setenv("WORKSPACE_MCP_TOKEN", "t" * 32)
    monkeypatch.setenv("MCP_CACHE_SECONDS", "30")
    reset_settings_cache()
    perf.reset()
    calls: list[tuple[str, dict]] = []
    state = {"fail": False, "n": 0}

    def fake(cfg, spec, tool, args, s):
        calls.append((tool, dict(args)))
        if state["fail"]:
            raise client.MCPCallError("down", code="unreachable")
        state["n"] += 1
        return {"tool": tool, "n": state["n"], "items": [{"id": 1}]}

    monkeypatch.setattr(client, "_call_uncached", fake)
    yield client, calls, state
    perf.reset()
    reset_settings_cache()


def test_repeated_read_is_served_from_cache(mcp):
    client, calls, _ = mcp
    a = client.call_tool("finance_summary", {})
    b = client.call_tool("finance_summary", {})
    assert a == b and len(calls) == 1


def test_different_arguments_are_different_entries(mcp):
    client, calls, _ = mcp
    client.call_tool("finance_search_people", {"query": "ali", "limit": 10})
    client.call_tool("finance_search_people", {"limit": 10, "query": "ali"})  # same args, other order
    client.call_tool("finance_search_people", {"query": "sara", "limit": 10})
    assert len(calls) == 2


def test_cached_result_cannot_be_mutated_by_a_caller(mcp):
    client, _, _ = mcp
    a = client.call_tool("finance_summary", {})
    a["items"].append({"id": 999})
    assert client.call_tool("finance_summary", {})["items"] == [{"id": 1}]


def test_a_write_clears_that_servers_reads_only(mcp):
    client, calls, _ = mcp
    client.call_tool("finance_list_people", {})
    client.call_tool("it_list_tickets", {})
    client.call_tool("finance_create_person", {"full_name": "Ayesha"})  # write: never cached
    client.call_tool("finance_list_people", {})  # fresh read after the write
    client.call_tool("it_list_tickets", {})  # another server: still cached
    assert [t for t, _ in calls] == ["finance_list_people", "it_list_tickets", "finance_create_person",
                                     "finance_list_people"]


def test_writes_are_never_cached(mcp):
    client, calls, _ = mcp
    client.call_tool("it_create_ticket", {"title": "VPN"})
    client.call_tool("it_create_ticket", {"title": "VPN"})
    assert len(calls) == 2


def test_live_status_tools_are_not_cached(mcp):
    client, calls, _ = mcp
    client.call_tool("agent_status", {})
    client.call_tool("agent_status", {})
    assert len(calls) == 2


def test_errors_are_not_cached(mcp):
    client, calls, state = mcp
    state["fail"] = True
    with pytest.raises(client.MCPCallError):
        client.call_tool("finance_summary", {})
    state["fail"] = False
    assert client.call_tool("finance_summary", {})["n"] == 1
    assert len(calls) == 2


def test_cache_off(mcp, monkeypatch):
    from agentsmind.settings import reset_settings_cache

    client, calls, _ = mcp
    monkeypatch.setenv("MCP_CACHE_SECONDS", "0")
    reset_settings_cache()
    client.call_tool("finance_summary", {})
    client.call_tool("finance_summary", {})
    assert len(calls) == 2


def test_use_cache_false_forces_a_fresh_read(mcp):
    client, calls, _ = mcp
    client.call_tool("finance_summary", {})
    client.call_tool("finance_summary", {}, use_cache=False)
    assert len(calls) == 2


def test_per_tool_lifetimes():
    from agentsmind.mcp.client import cache_ttl

    assert cache_ttl("agent_status", 30) == 0
    assert cache_ttl("drive_read_file", 30) == 300  # documents change rarely
    assert cache_ttl("gmail_read_inbox", 30) == 15  # new mail arrives
    assert cache_ttl("finance_summary", 30) == 30  # the default
    assert cache_ttl("drive_read_file", 0) == 0  # 0 turns every cache off


def test_profile_counts_hits_and_misses(mcp):
    from agentsmind import perf

    client, _, _ = mcp
    with perf.turn() as t:
        client.call_tool("finance_summary", {})
        client.call_tool("finance_summary", {})
    s = t.summary()
    assert s["cache_hits"] == 1
    stats = perf.snapshot()["caches"]["mcp"]
    assert stats["hits"] == 1 and stats["misses"] == 1 and stats["hit_rate"] == 0.5


def test_invalidate_server_helper(mcp):
    client, calls, _ = mcp
    client.call_tool("drive_list_files", {})
    assert client.invalidate_server("workspace-mcp") == 1
    client.call_tool("drive_list_files", {})
    assert len(calls) == 2

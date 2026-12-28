# Performance

How AgentsMind measures and reduces latency and token usage, and how to check it yourself.

## Measure

| Where | What you get |
|---|---|
| Every assistant reply (`POST /api/assistant/messages`) | `perf`: `latency_ms`, `llm_calls`, `llm_ms`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `tool_calls`, `tool_ms`, `cache_hits`, `trimmed_chars`. Also stored in the message (`meta.perf`) and on each agent run (`meta.turn_perf`). |
| `GET /api/admin/perf` (admin) | Totals since start or reset, one row per LLM model, gateway tool, MCP call, agent and turn: count, errors, avg / p50 / p95 / max ms, tokens, cache hits. Hit rates of the MCP and LLM caches. |
| `GET /api/admin/perf/turns?limit=20` (admin) | The latest turns with their own profile, planner and agents. |
| `POST /api/admin/perf/reset` (admin) | Clears the statistics and empties both caches. |
| `logs\core-api.log` | One `turn profile` line per turn (JSON, field `perf`). |
| `scripts\profile_turns.py` | Runs a fixed set of prompts twice and prints a table (latency, LLM calls, tokens, tool calls, cache hits) plus the slowest operations. `--live` uses your `.env` (real MCP servers and OpenAI; costs tokens), `--json file` saves the raw numbers. |

Token counts are the provider's own `usage` numbers, not estimates. In sandbox mode (no `OPENAI_API_KEY`) they are 0.

## What was changed

| Change | Effect |
|---|---|
| **MCP read cache** (`MCP_CACHE_SECONDS`, default 30) | A repeated read (same tool, same arguments, same server URL and token) is answered from memory. Lifetimes per tool: live status 0 s, Gmail 15 s, IT tickets 10 s, calendar 15 s, Sheets 20 s, Drive lists 60 s, Drive/CV file text 300 s. Any write to a server (even a failed one) clears that server's reads, so an agent never misses its own change. Errors are never cached. |
| **LLM answer cache** (`LLM_CACHE_SECONDS`, default 3600) | Only temperature-0 calls: routing, planning, CV rubrics, sheet picking. Re-screening the same CVs for the same job costs no tokens. JSON that failed validation is never cached. Creative calls (emails, summaries) are never cached. |
| **Parallel tool calls** (`PARALLEL_WORKERS`, default 6) | `ctx.read_many(...)` / `gateway.call_tools_parallel(...)` run independent reads at the same time. Only the network calls run on worker threads; checks, `tool_calls` rows and audit stay on the request thread (a SQLAlchemy session is not thread-safe). Write tools in a batch are not run: they still return an approval card. Used by CV screening for Gmail attachments, CV-folder files and Drive CVs. |
| **Parallel CV rubrics** | Each CV's rubric is an independent LLM call; they run side by side, results in the original order, ranking unchanged. With 4 CVs, 150 ms reads and 400 ms rubric calls a screening went from 2.7 s to 1.4 s; with 30 CVs the difference is about 5x. |
| **Prompt trimming** (`LLM_MAX_INPUT_TOKENS`, default 12000) | A prompt over the budget loses the middle of its longest message (start and end are kept, a marker says how much was cut). The system rules are trimmed last and never below 2,000 characters. |
| **Compact JSON schemas** | Structured-output prompts send the schema without `title` labels (about 17-20% fewer schema tokens on every structured call). |
| **Output cap** (`LLM_MAX_OUTPUT_TOKENS`, empty by default) | Optional `max_tokens` on every call. |
| **Reused OpenAI client** | One client per configuration instead of one per message: its HTTP connections stay open between turns (no TLS handshake on each first call). |
| **Compiled agent graphs reused** | Each LangGraph agent graph is compiled once (about 15 ms per agent per turn before). The turn's context comes from a context variable. |

## Turn it off

Set `MCP_CACHE_SECONDS=0`, `LLM_CACHE_SECONDS=0` or `PARALLEL_WORKERS=1` in `.env` and restart. Everything still works,
just without that optimisation.

## Tests

| File | Covers |
|---|---|
| `tests/backend/test_perf_units.py` | TTL cache (expiry, LRU, groups), parallel runner (order, errors, limit, nesting), trimming, turn profiles across threads, percentiles |
| `tests/backend/test_llm_perf.py` | token usage recorded, temperature-0 cache, no cache for creative calls or invalid JSON, trimming budget, schema compaction, output cap, one reused client |
| `tests/backend/test_mcp_cache.py` | MCP cache hits, argument order, copies, per-server invalidation on writes, errors not cached, per-tool lifetimes, switch off |
| `tests/backend/test_perf_integration.py` | parallel reads through the real gateway (overlap, order, logging, role and allow-list checks, write still needs approval, row-level scoping, one failure), reply profile, admin API and its access control, parallel CV screening end to end |
| `tests/backend/test_mcp_integration.py` | (live finance-mcp / it-mcp) repeated read hits the cache and an approved write refreshes it; parallel reads to real servers are faster than one by one |
| `tests/assistant/test_agent_perf.py` | graphs compiled once and reused without mixing contexts, read_many fallback, parallel CV rubrics with identical ranking |
| `tests/mcp_servers_tests/test_google_token_revoked.py` | revoked Google sign-in: no crash, token moved aside, status says why, network errors keep the token, servers turn it into a clear message |

Run them with `Run-Tests.bat` or `.venv\Scripts\python -m pytest tests\backend\test_perf_units.py ...`.

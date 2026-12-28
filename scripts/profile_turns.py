"""Profile assistant turns: latency, LLM calls, tokens, tool calls and cache hits per prompt.

    .venv\\Scripts\\python scripts\\profile_turns.py            sandbox tools, temporary database (safe, offline)
    .venv\\Scripts\\python scripts\\profile_turns.py --live     your .env: real MCP servers and OpenAI (costs tokens)
    .venv\\Scripts\\python scripts\\profile_turns.py --rounds 3 --json logs\\profile.json

Every prompt runs --rounds times (default 2), so the second round shows what the MCP and LLM caches
save. Nothing is ever approved: write actions stop at their approval card. With --live, start
AgentsMind first (Start-AgentsMind.bat) so the MCP servers are up.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT), str(ROOT / "tests" / "backend")]

PROMPTS = [
    ("calendar", "employee", "Am I free tomorrow at 3 pm?"),
    ("calendar", "employee", "What meetings do I have this week?"),
    ("email", "employee", "Check my inbox"),
    ("documents", "hr", "Find the leave policy and summarise it"),
    ("hr", "hr", "Screen CVs from Drive for the Python Developer role"),
    ("multi", "hr", "Schedule a review tomorrow at 4 pm and then email Sara Khan about it"),
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true", help="use .env (real MCP servers and LLM) instead of the sandbox")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--json", type=Path, help="also write the raw results here")
    a = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="agentsmind-profile-"))
    if not a.live:
        os.environ.update({"AGENTSMIND_ENV_FILE": "", "APP_ENV": "test", "JWT_SECRET": "profile-" + "x" * 40,
                           "AGENTSMIND_ADMIN_EMAIL": "admin@example.com", "DEMO_MODE": "true",
                           "AGENTSMIND_ADMIN_PASSWORD": "Correct-Horse-Battery-42", "LOG_LEVEL": "WARNING"})
    else:
        os.environ.setdefault("LOG_LEVEL", "WARNING")
    os.environ["DATABASE_URL"] = "sqlite:///" + str(tmp / "profile.db").replace("\\", "/")

    from alembic import command
    from alembic.config import Config

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "db" / "migrations"))
    cfg.attributes["database_url"] = os.environ["DATABASE_URL"]
    command.upgrade(cfg, "head")

    from fastapi.testclient import TestClient

    from agentsmind import perf
    from agentsmind.main import create_app
    from agentsmind.settings import get_settings

    class _MP:  # the bit of pytest's monkeypatch that sandbox_executors needs
        def setenv(self, k, v):
            os.environ[k] = v

    with TestClient(create_app()) as c:
        if not a.live:
            from sandbox_executors import register

            register(tmp, _MP())
        s = get_settings()
        admin = {"Authorization": "Bearer " + c.post("/api/auth/login", json={
            "email": s.agentsmind_admin_email, "password": s.agentsmind_admin_password.get_secret_value()
            if s.agentsmind_admin_password else ""}).json().get("access_token", "")}
        heads = {}
        for role in ("employee", "hr"):
            email, pw = f"profile.{role}@example.com", "Plenty-Long-Passw0rd"
            c.post("/api/admin/users", headers=admin, json={"email": email, "full_name": f"Profile {role.title()}",
                                                            "password": pw, "roles": [role]})
            tok = c.post("/api/auth/login", json={"email": email, "password": pw}).json().get("access_token")
            if not tok:
                print(f"Could not sign in as {email}. With --live, set AGENTSMIND_ADMIN_EMAIL/PASSWORD in .env.")
                return 1
            heads[role] = {"Authorization": f"Bearer {tok}"}

        perf.reset()
        rows = []
        for rnd in range(1, a.rounds + 1):
            for label, role, text in PROMPTS:
                r = c.post("/api/assistant/messages", headers=heads[role], json={"text": text})
                body = r.json() if r.status_code == 200 else {}
                p = body.get("perf", {})
                rows.append({"round": rnd, "label": label, "prompt": text, "status": r.status_code,
                             "agents": [st["agent"] for st in body.get("steps", [])], "llm": body.get("llm"), **p})
        snap = c.get("/api/admin/perf", headers=admin).json()

    w = max(len(t) for _, _, t in PROMPTS)
    print(f"\nAgentsMind turn profile ({'live' if a.live else 'sandbox'}; LLM: {rows[0].get('llm')})\n")
    print(f"{'rnd':>3}  {'prompt':<{w}}  {'ms':>6}  {'llm':>3}  {'tokens':>6}  {'tools':>5}  {'hits':>4}  agents")
    for r in rows:
        print(f"{r['round']:>3}  {r['prompt']:<{w}}  {r.get('latency_ms', 0):>6}  {r.get('llm_calls', 0):>3}  "
              f"{r.get('total_tokens', 0):>6}  {r.get('tool_calls', 0):>5}  {r.get('cache_hits', 0):>4}  "
              f"{','.join(r['agents']) or '-'}")
    for rnd in range(1, a.rounds + 1):
        lat = [r.get("latency_ms", 0) for r in rows if r["round"] == rnd]
        tok = sum(r.get("total_tokens", 0) for r in rows if r["round"] == rnd)
        print(f"round {rnd}: median {statistics.median(lat):.0f} ms, total {sum(lat)} ms, {tok} tokens")
    print("\nSlowest operations (avg ms x count):")
    for r in sorted(snap["rows"], key=lambda r: -r["avg_ms"] * r["count"])[:10]:
        print(f"  {r['kind']:<6} {r['name']:<32} n={r['count']:<4} avg={r['avg_ms']:>7} p95={r['p95_ms']:>7} "
              f"tokens={r['prompt_tokens'] + r['completion_tokens']:<6} cached={r['cache_hits']}")
    print("\nCaches:", json.dumps(snap["caches"]))
    if a.json:
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps({"turns": rows, "stats": snap}, indent=2, default=str), encoding="utf-8")
        print(f"\nWrote {a.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

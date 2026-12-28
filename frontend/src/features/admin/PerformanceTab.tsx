/* Admin > Performance: latency and token profile, cache hit rates, recent turns (GET /api/admin/perf*). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { RefreshCw, Trash2 } from "../../components/icons";
import { Badge, Button, ErrorBox, Panel, Spinner, Stat, Table } from "../../components/ui/primitives";
import { api, ApiError } from "../../lib/api";
import { fmtDateTime, humanize } from "../../lib/format";
import { useToast } from "../../lib/toast";

interface PerfRow {
  kind: string; name: string; count: number; errors: number; cache_hits: number;
  avg_ms: number; p50_ms: number; p95_ms: number; max_ms: number; prompt_tokens: number; completion_tokens: number;
}
interface Totals { count: number; errors: number; cache_hits: number; prompt_tokens: number; completion_tokens: number; total_ms: number }
interface CacheStats { items: number; max_items: number; hits: number; misses: number; evictions: number; hit_rate: number }
interface Snapshot { totals: Record<string, Totals>; rows: PerfRow[]; caches: Record<string, CacheStats> }
interface TurnRow {
  message_id: number; conversation_id: number; created_at: string; planner: string | null; steps: string[];
  latency_ms?: number; llm_calls?: number; llm_ms?: number; prompt_tokens?: number; completion_tokens?: number;
  total_tokens?: number; tool_calls?: number; tool_ms?: number; cache_hits?: number; trimmed_chars?: number;
}

const KINDS: { value: string; label: string }[] = [
  { value: "", label: "All" }, { value: "turn", label: "Turns" }, { value: "agent", label: "Agents" },
  { value: "llm", label: "LLM" }, { value: "tool", label: "Tools" }, { value: "mcp", label: "MCP" },
];

const ms = (v?: number) => (v === undefined || v === null ? "-" : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${Math.round(v)} ms`);
const num = (v?: number) => (v ?? 0).toLocaleString();
const pct = (v: number) => `${Math.round(v * 100)}%`;

export function PerformanceTab() {
  const qc = useQueryClient();
  const toast = useToast();
  const [kind, setKind] = useState("");
  const [auto, setAuto] = useState(true);
  const snap = useQuery({ queryKey: ["admin", "perf"], queryFn: () => api<Snapshot>("/api/admin/perf"),
    refetchInterval: auto ? 5000 : false });
  const turns = useQuery({ queryKey: ["admin", "perf", "turns"], queryFn: () => api<{ items: TurnRow[] }>("/api/admin/perf/turns?limit=25"),
    refetchInterval: auto ? 5000 : false });
  const reset = useMutation({
    mutationFn: () => api<{ message: string }>("/api/admin/perf/reset", { method: "POST" }),
    onSuccess: (r) => { toast(r.message, "success"); void qc.invalidateQueries({ queryKey: ["admin", "perf"] }); },
    onError: (e) => toast(e instanceof ApiError ? e.message : String(e), "error"),
  });

  const t = snap.data?.totals ?? {};
  const turnT = t.turn, llmT = t.llm, toolT = t.tool;
  const rows = (snap.data?.rows ?? []).filter((r) => !kind || r.kind === kind);
  const recent = turns.data?.items ?? [];
  const withLatency = recent.filter((r) => r.latency_ms !== undefined);
  const avgTurn = withLatency.length ? withLatency.reduce((a, r) => a + (r.latency_ms ?? 0), 0) / withLatency.length : undefined;
  const tokens = (llmT?.prompt_tokens ?? 0) + (llmT?.completion_tokens ?? 0);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted">Since the server started or the last reset. Every assistant reply is profiled: time, model calls, tokens, tool calls and cache hits.</p>
        <span className="flex items-center gap-2">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" className="size-4 accent-[var(--primary)]" checked={auto} onChange={(e) => setAuto(e.target.checked)} />
            Auto refresh
          </label>
          <Button size="sm" icon={<RefreshCw aria-hidden className="size-4" />} busy={snap.isFetching}
            onClick={() => { void snap.refetch(); void turns.refetch(); }}>Refresh</Button>
          <Button size="sm" icon={<Trash2 aria-hidden className="size-4" />} busy={reset.isPending} onClick={() => reset.mutate()}>Reset</Button>
        </span>
      </div>

      {snap.isError && <ErrorBox error={snap.error} />}
      {snap.isLoading && <Spinner label="Loading the profile" />}

      {snap.data && (
        <>
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <Stat label="Assistant turns" value={num(turnT?.count)} hint={avgTurn !== undefined ? `Average ${ms(avgTurn)} (last ${withLatency.length})` : "Send a message in the Assistant"} />
            <Stat label="LLM calls" value={num(llmT?.count)} hint={`${num(llmT?.cache_hits)} answered from the cache`} />
            <Stat label="Tokens used" value={num(tokens)} hint={`${num(llmT?.prompt_tokens)} prompt, ${num(llmT?.completion_tokens)} completion`} />
            <Stat label="Tool calls" value={num(toolT?.count)} hint={`${num(toolT?.errors)} failed`} />
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            {Object.entries(snap.data.caches).map(([name, c]) => (
              <Panel key={name} title={name === "mcp" ? "MCP read cache" : name === "llm" ? "LLM answer cache" : `${humanize(name)} cache`}>
                <div className="grid grid-cols-3 gap-3 text-sm">
                  <div><p className="text-xs text-muted">Hit rate</p><p className="text-xl font-semibold tabular-nums">{pct(c.hit_rate)}</p></div>
                  <div><p className="text-xs text-muted">Hits / misses</p><p className="text-xl font-semibold tabular-nums">{c.hits} / {c.misses}</p></div>
                  <div><p className="text-xs text-muted">Entries</p><p className="text-xl font-semibold tabular-nums">{c.items}</p></div>
                </div>
                <div className="mt-3 h-2 overflow-hidden rounded bg-surface-2" aria-hidden>
                  <div className="h-full bg-[var(--primary)]" style={{ width: pct(c.hit_rate) }} />
                </div>
              </Panel>
            ))}
          </div>

          <Panel title="Operations" actions={
            <label className="flex items-center gap-2 text-sm">Show
              <select className="h-8 rounded-md border border-border-strong bg-surface px-2 text-sm" value={kind} onChange={(e) => setKind(e.target.value)}>
                {KINDS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
              </select>
            </label>
          }>
            <Table
              caption="Latency and tokens per operation"
              columns={[
                { key: "kind", header: "Kind", render: (r: PerfRow) => <Badge tone={r.kind === "llm" ? "primary" : r.kind === "turn" ? "success" : "neutral"}>{r.kind}</Badge> },
                { key: "name", header: "Name", render: (r) => <span className="font-mono text-xs">{r.name}</span> },
                { key: "count", header: "Calls", className: "text-right", render: (r) => num(r.count) },
                { key: "avg_ms", header: "Avg", className: "text-right", render: (r) => ms(r.avg_ms) },
                { key: "p50_ms", header: "p50", className: "text-right", render: (r) => ms(r.p50_ms) },
                { key: "p95_ms", header: "p95", className: "text-right", render: (r) => ms(r.p95_ms) },
                { key: "max_ms", header: "Max", className: "text-right", render: (r) => ms(r.max_ms) },
                { key: "tokens", header: "Tokens", className: "text-right", render: (r) => (r.prompt_tokens + r.completion_tokens ? num(r.prompt_tokens + r.completion_tokens) : "-") },
                { key: "cache_hits", header: "Cached", className: "text-right", render: (r) => (r.cache_hits ? num(r.cache_hits) : "-") },
                { key: "errors", header: "Errors", className: "text-right", render: (r) => (r.errors ? <Badge tone="danger">{r.errors}</Badge> : "-") },
              ]}
              rows={rows}
              rowKey={(r) => `${r.kind}:${r.name}`}
              empty="Nothing measured yet. Send a message in the Assistant, then come back."
            />
          </Panel>
        </>
      )}

      <Panel title="Recent assistant turns">
        {turns.isError && <ErrorBox error={turns.error} />}
        {turns.data && (
          <Table
            caption="Recent assistant turns"
            columns={[
              { key: "created_at", header: "Time", render: (r: TurnRow) => fmtDateTime(r.created_at) },
              { key: "steps", header: "Agents", render: (r) => <span className="flex flex-wrap gap-1">{r.steps.length ? r.steps.map((s, i) => <Badge key={i}>{s}</Badge>) : <span className="text-muted">{r.planner ?? "-"}</span>}</span> },
              { key: "latency_ms", header: "Total time", className: "text-right", render: (r) => ms(r.latency_ms) },
              { key: "llm", header: "LLM calls / time", className: "text-right", render: (r) => (r.llm_calls !== undefined ? `${r.llm_calls} / ${ms(r.llm_ms)}` : "-") },
              { key: "tokens", header: "Tokens", className: "text-right", render: (r) => (r.total_tokens !== undefined ? num(r.total_tokens) : "-") },
              { key: "tools", header: "Tool calls / time", className: "text-right", render: (r) => (r.tool_calls !== undefined ? `${r.tool_calls} / ${ms(r.tool_ms)}` : "-") },
              { key: "cache_hits", header: "Cached", className: "text-right", render: (r) => num(r.cache_hits) },
              { key: "trimmed", header: "Trimmed", className: "text-right", render: (r) => (r.trimmed_chars ? `${num(r.trimmed_chars)} chars` : "-") },
            ]}
            rows={recent}
            rowKey={(r) => r.message_id}
            empty="No assistant replies yet."
          />
        )}
      </Panel>
    </div>
  );
}

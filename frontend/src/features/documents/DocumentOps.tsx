import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { Badge, Button, ErrorBox, Field, Notice, Panel, Select, Spinner, Table } from "../../components/ui/primitives";
import { api, ApiError, newKey, openFile } from "../../lib/api";
import { fmtDate, fmtDateTime } from "../../lib/format";
import { useToast } from "../../lib/toast";

interface Filed { id: number; name: string; type: string; folder: string; employee: string; filed: string; web_link: string; download: string }
interface MissingRow { employee: string; department: string; email: string; missing: string; joined: string; days_since_joining: number | "" }
interface AckRow { name: string; email: string; status: string; acknowledged: string; reminders: number; sent: string }
interface Campaign { id: number; title: string; sent: string; due_date: string | null; total: number; acknowledged: number; rows: AckRow[] }

export function FiledTab() {
  const toast = useToast();
  const q = useQuery({ queryKey: ["doc-ops", "filed"], queryFn: () => api<{ items: Filed[] }>("/api/documents/records") });
  const open = (d: Filed) => {
    if (d.web_link) window.open(d.web_link, "_blank", "noopener,noreferrer");
    else void openFile(d.download).catch((e: unknown) => toast(e instanceof Error ? e.message : String(e), "error"));
  };
  return (
    <Panel title="Filed documents">
      <div className="mb-4"><Notice>To file documents, attach them in the Assistant and say <b>File these in Drive</b>. Each is recognised (invoice, CV, contract, policy, CNIC copy ...) and filed in its folder after you approve.</Notice></div>
      {q.isLoading && <Spinner />}
      {q.isError && <ErrorBox error={q.error} />}
      {q.data && (
        <Table caption="Filed documents" rows={q.data.items} rowKey={(d) => d.id} empty="Nothing filed yet."
          columns={[
            { key: "name", header: "File", render: (d: Filed) => <span className="font-medium">{d.name}</span> },
            { key: "type", header: "Type" },
            { key: "folder", header: "Drive folder" },
            { key: "employee", header: "Employee", render: (d) => d.employee || "-" },
            { key: "filed", header: "Filed", render: (d) => fmtDateTime(d.filed) },
            { key: "open", header: "", render: (d) => <Button size="sm" onClick={() => open(d)}>Open</Button> },
          ]} />
      )}
    </Panel>
  );
}

export function MissingTab() {
  const [type, setType] = useState("");
  const q = useQuery({
    queryKey: ["doc-ops", "missing", type],
    queryFn: () => api<{ items: MissingRow[]; required: { type: string; title: string }[]; employees: number }>(`/api/documents/missing${type ? `?doc_type=${type}` : ""}`),
  });
  return (
    <Panel title="Missing documents">
      <div className="mb-4 grid max-w-sm gap-3">
        <Field label="Document">
          {(id) => (
            <Select id={id} value={type} onChange={(e) => setType(e.target.value)}>
              <option value="">Any required document</option>
              {(q.data?.required ?? []).map((r) => <option key={r.type} value={r.type}>{r.title}</option>)}
            </Select>
          )}
        </Field>
      </div>
      {q.isLoading && <Spinner />}
      {q.isError && <ErrorBox error={q.error} />}
      {q.data && (
        <>
          <p className="mb-2 text-sm text-muted">{q.data.items.length} of {q.data.employees} current employee(s) are missing {type ? "this document" : "at least one document"}. A document counts when it was filed in AgentsMind or HR ticked it on the employee's checklist.</p>
          <Table caption="Missing documents" rows={q.data.items} rowKey={(r) => r.employee} empty="Everyone has these documents on file."
            columns={[
              { key: "employee", header: "Employee", render: (r: MissingRow) => <span className="font-medium">{r.employee}</span> },
              { key: "department", header: "Department" },
              { key: "missing", header: "Missing", render: (r) => <span className="text-danger">{r.missing}</span> },
              { key: "joined", header: "Joined", render: (r) => fmtDate(r.joined) },
            ]} />
        </>
      )}
    </Panel>
  );
}

function CampaignPanel({ c }: { c: Campaign }) {
  const qc = useQueryClient();
  const toast = useToast();
  const key = useRef(newKey("remind"));
  const waiting = c.total - c.acknowledged;
  const remind = useMutation({
    mutationFn: () => api<{ reminded: string[]; failed: string[] }>(`/api/documents/policy-campaigns/${c.id}/remind`, { method: "POST", idempotencyKey: key.current }),
    onSuccess: (r) => {
      key.current = newKey("remind");
      toast(`Reminder sent to ${r.reminded.length} person(s).${r.failed.length ? ` Not sent: ${r.failed.join("; ")}` : ""}`, r.failed.length ? "error" : "success");
      void qc.invalidateQueries({ queryKey: ["doc-ops"] });
    },
    onError: (e) => toast(e instanceof ApiError ? e.message : String(e), "error"),
  });
  const overdue = !!c.due_date && new Date(c.due_date) < new Date() && waiting > 0;
  return (
    <Panel title={<span>{c.title} <span className="ml-2 text-sm font-normal text-muted">{c.acknowledged} of {c.total} acknowledged{c.due_date ? `, due ${fmtDate(c.due_date)}` : ""}</span></span>}
      actions={waiting > 0 ? <Button size="sm" variant="primary" busy={remind.isPending} onClick={() => remind.mutate()}>Remind {waiting} who have not</Button> : <Badge tone="success">Everyone acknowledged</Badge>}>
      {overdue && <div className="mb-3"><Notice tone="warning">{waiting} acknowledgement(s) are overdue.</Notice></div>}
      <Table caption={`Acknowledgements: ${c.title}`} rows={c.rows} rowKey={(r) => r.email}
        columns={[
          { key: "name", header: "Name", render: (r: AckRow) => <span className="font-medium">{r.name}</span> },
          { key: "email", header: "Email" },
          { key: "status", header: "Status", render: (r) => <Badge tone={r.status === "acknowledged" ? "success" : "warning"}>{r.status === "acknowledged" ? "Acknowledged" : "Waiting"}</Badge> },
          { key: "acknowledged", header: "Acknowledged on", render: (r) => r.acknowledged || "-" },
          { key: "reminders", header: "Reminders", className: "text-right tabular-nums" },
        ]} />
    </Panel>
  );
}

export function PoliciesTab() {
  const q = useQuery({ queryKey: ["doc-ops", "campaigns"], queryFn: () => api<{ items: Campaign[] }>("/api/documents/policy-campaigns") });
  return (
    <div className="grid gap-6">
      <Notice>To send a policy, ask the Assistant, for example <b>Send the new leave policy to everyone and track who has read it</b>. Each employee gets the PDF and a personal link to acknowledge it.</Notice>
      {q.isLoading && <Spinner />}
      {q.isError && <ErrorBox error={q.error} />}
      {q.data && !q.data.items.length && <p className="text-sm text-muted">No policy has been sent for acknowledgement yet.</p>}
      {q.data?.items.map((c) => <CampaignPanel key={c.id} c={c} />)}
    </div>
  );
}

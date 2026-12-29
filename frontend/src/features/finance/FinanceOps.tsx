import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { Dialog } from "../../components/ui/overlays";
import { Badge, Button, ErrorBox, Field, Input, Notice, Panel, Spinner, Table } from "../../components/ui/primitives";
import { api, ApiError, newKey, openFile } from "../../lib/api";
import { fmtDate, fmtMoney, humanize } from "../../lib/format";

const money = (v: number, currency = "PKR") => fmtMoney(String(v), currency);
import { useToast } from "../../lib/toast";

interface PR {
  number: string; department: string; item: string; quantity: number; unit_price: number; total: number; currency: string;
  status: string; requested_by: string; next: string; can_decide: boolean; why_not: string; can_order: boolean;
  vendor: string; order_ref: string; created: string; chain: string[];
  approvals: { step: string; by: string; decision: string; note?: string; at: string }[];
}
interface Budget { department: string; budget: number; committed: number; pending: number; remaining_after: number; budget_set: boolean }
interface Advance { number: string; employee: string; kind: string; amount: number; months: number; instalment: number; first_month: string; last_month: string; recovered: number; outstanding: number; status: string }
interface Invoice { id: number; number: string; client: string; client_ntn: string; description: string; amount: number; tax_rate: number; tax: number; total: number; currency: string; issue_date: string; pdf: string }
interface Certificate { id: number; number: string; tax_year: number; employee: string; salary: number; tax: number; basis: string; emailed: string | null; pdf: string }

const STATUS_TONE: Record<string, "success" | "warning" | "danger" | "neutral"> = {
  submitted: "warning", finance_approved: "warning", approved: "success", ordered: "success", rejected: "danger",
  active: "warning", completed: "success", cancelled: "neutral",
};

function HowTo({ children }: { children: React.ReactNode }) {
  return <div className="mb-4"><Notice>{children}</Notice></div>;
}

function useOpen() {
  const toast = useToast();
  return (url: string) => void openFile(url).catch((e: unknown) => toast(e instanceof Error ? e.message : String(e), "error"));
}

function DecideDialog({ pr, decision, onClose }: { pr: PR; decision: "approve" | "reject"; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const key = useRef(newKey("pr"));
  const [note, setNote] = useState("");
  const m = useMutation({
    mutationFn: () => api<{ purchase_request: PR }>(`/api/finance/purchase-requests/${pr.number}/decide`, { body: { decision, note }, idempotencyKey: key.current }),
    onSuccess: (r) => { toast(`${pr.number} is now ${humanize(r.purchase_request.status)}.`, "success"); void qc.invalidateQueries({ queryKey: ["finance-ops"] }); onClose(); },
    onError: (e) => toast(e instanceof ApiError ? e.message : String(e), "error"),
  });
  return (
    <Dialog open onOpenChange={(v) => !v && onClose()} title={`${decision === "approve" ? "Approve" : "Reject"} ${pr.number}`}
      description={`${pr.quantity} x ${pr.item} for ${pr.department}, ${money(pr.total, pr.currency)}, requested by ${pr.requested_by}.`}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant={decision === "approve" ? "primary" : "danger"} busy={m.isPending} onClick={() => m.mutate()}>{decision === "approve" ? "Approve" : "Reject"}</Button></>}>
      <Field label="Note (optional)">{(id) => <Input id={id} value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} />}</Field>
    </Dialog>
  );
}

function OrderDialog({ pr, onClose }: { pr: PR; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const key = useRef(newKey("po"));
  const [vendor, setVendor] = useState("");
  const [ref, setRef] = useState("");
  const m = useMutation({
    mutationFn: () => api<{ purchase_request: PR }>(`/api/finance/purchase-requests/${pr.number}/order`, { body: { vendor, order_ref: ref }, idempotencyKey: key.current }),
    onSuccess: (r) => { toast(`Order ${r.purchase_request.order_ref} recorded.`, "success"); void qc.invalidateQueries({ queryKey: ["finance-ops"] }); onClose(); },
    onError: (e) => toast(e instanceof ApiError ? e.message : String(e), "error"),
  });
  return (
    <Dialog open onOpenChange={(v) => !v && onClose()} title={`Record the order for ${pr.number}`}
      description={`${pr.quantity} x ${pr.item}, ${money(pr.total, pr.currency)}.`}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={m.isPending} onClick={() => m.mutate()}>Record order</Button></>}>
      <div className="grid gap-3">
        <Field label="Vendor">{(id) => <Input id={id} value={vendor} maxLength={200} onChange={(e) => setVendor(e.target.value)} />}</Field>
        <Field label="Purchase order number" hint={`Leave empty for ${pr.number.replace("PR-", "PO-")}`}>{(id) => <Input id={id} value={ref} maxLength={100} onChange={(e) => setRef(e.target.value)} />}</Field>
      </div>
    </Dialog>
  );
}

export function PurchaseRequestsTab() {
  const prs = useQuery({ queryKey: ["finance-ops", "prs"], queryFn: () => api<{ items: PR[] }>("/api/finance/purchase-requests") });
  const bud = useQuery({ queryKey: ["finance-ops", "budgets"], queryFn: () => api<{ fiscal_year: string; items: Budget[]; admin_approval_above: number }>("/api/finance/budgets") });
  const [act, setAct] = useState<{ pr: PR; kind: "approve" | "reject" | "order" } | null>(null);
  return (
    <div className="grid gap-6">
      <Panel title="Purchase requests">
        <HowTo>Raise a request in the Assistant, for example <b>IT needs 3 monitors, about 45,000 each</b>. Finance approves first (never the person who asked); above {money(bud.data?.admin_approval_above ?? 0, "PKR")} or over budget an administrator approves as well. Then record the order here.</HowTo>
        {prs.isLoading && <Spinner />}
        {prs.isError && <ErrorBox error={prs.error} />}
        {prs.data && (
          <Table caption="Purchase requests" rows={prs.data.items} rowKey={(p) => p.number} empty="No purchase requests yet."
            columns={[
              { key: "number", header: "Number", render: (p: PR) => <span className="font-medium">{p.number}</span> },
              { key: "department", header: "Department" },
              { key: "item", header: "Item", render: (p) => `${p.quantity} x ${p.item}` },
              { key: "total", header: "Total", className: "text-right tabular-nums", render: (p) => money(p.total, p.currency) },
              { key: "requested_by", header: "Requested by" },
              { key: "status", header: "Status", render: (p) => <Badge tone={STATUS_TONE[p.status] ?? "neutral"}>{humanize(p.status)}</Badge> },
              { key: "next", header: "Next", render: (p) => <span className="text-sm text-muted">{p.status === "ordered" ? `PO ${p.order_ref}${p.vendor ? `, ${p.vendor}` : ""}` : p.next}</span> },
              { key: "act", header: "", render: (p) => (
                <span className="flex gap-2">
                  {p.can_decide && <Button size="sm" variant="primary" onClick={() => setAct({ pr: p, kind: "approve" })}>Approve</Button>}
                  {p.can_decide && <Button size="sm" onClick={() => setAct({ pr: p, kind: "reject" })}>Reject</Button>}
                  {p.can_order && <Button size="sm" variant="primary" onClick={() => setAct({ pr: p, kind: "order" })}>Record order</Button>}
                </span>
              ) },
            ]} />
        )}
      </Panel>
      <Panel title={`Budgets, ${bud.data?.fiscal_year ?? ""}`}>
        {bud.isError && <ErrorBox error={bud.error} />}
        {bud.data ? (
          <Table caption="Purchase budgets" rows={bud.data.items} rowKey={(b) => b.department}
            columns={[
              { key: "department", header: "Department" },
              { key: "budget", header: "Budget", className: "text-right tabular-nums", render: (b: Budget) => b.budget_set ? money(b.budget, "PKR") : "Not set" },
              { key: "committed", header: "Approved or ordered", className: "text-right tabular-nums", render: (b) => money(b.committed, "PKR") },
              { key: "pending", header: "Waiting", className: "text-right tabular-nums", render: (b) => money(b.pending, "PKR") },
              { key: "remaining_after", header: "Left", className: "text-right tabular-nums", render: (b) => <span className={b.remaining_after < 0 ? "text-danger" : ""}>{money(b.remaining_after, "PKR")}</span> },
            ]} />
        ) : <Spinner />}
        <p className="mt-2 text-xs text-muted">Budgets are set in HR &gt; Settings &gt; Finance.</p>
      </Panel>
      {act && act.kind !== "order" && <DecideDialog pr={act.pr} decision={act.kind} onClose={() => setAct(null)} />}
      {act?.kind === "order" && <OrderDialog pr={act.pr} onClose={() => setAct(null)} />}
    </div>
  );
}

export function AdvancesTab() {
  const q = useQuery({ queryKey: ["finance-ops", "advances"], queryFn: () => api<{ items: Advance[] }>("/api/finance/advances") });
  return (
    <Panel title="Salary advances and loans">
      <HowTo>Ask the Assistant, for example <b>Bilal wants a 60,000 advance over 6 months</b>. Once approved, payroll deducts each instalment automatically.</HowTo>
      {q.isLoading && <Spinner />}
      {q.isError && <ErrorBox error={q.error} />}
      {q.data && (
        <Table caption="Salary advances" rows={q.data.items} rowKey={(a) => a.number} empty="No advances or loans yet."
          columns={[
            { key: "number", header: "Number" },
            { key: "employee", header: "Employee" },
            { key: "kind", header: "Type", render: (a: Advance) => humanize(a.kind) },
            { key: "amount", header: "Amount", className: "text-right tabular-nums", render: (a) => money(a.amount, "PKR") },
            { key: "instalment", header: "Monthly deduction", className: "text-right tabular-nums", render: (a) => `${money(a.instalment, "PKR")} x ${a.months}` },
            { key: "period", header: "Deducted", render: (a) => `${a.first_month} to ${a.last_month}` },
            { key: "outstanding", header: "Outstanding", className: "text-right tabular-nums", render: (a) => money(a.outstanding, "PKR") },
            { key: "status", header: "Status", render: (a) => <Badge tone={STATUS_TONE[a.status] ?? "neutral"}>{humanize(a.status)}</Badge> },
          ]} />
      )}
    </Panel>
  );
}

export function InvoicesTab() {
  const open = useOpen();
  const q = useQuery({ queryKey: ["finance-ops", "invoices"], queryFn: () => api<{ items: Invoice[] }>("/api/finance/invoices") });
  return (
    <Panel title="Sales tax invoices">
      <HowTo>Ask the Assistant, for example <b>Make an invoice for Client X, 200,000 plus 18% sales tax for software development</b>. The company NTN and STRN printed on it are set in HR &gt; Settings &gt; Finance.</HowTo>
      {q.isLoading && <Spinner />}
      {q.isError && <ErrorBox error={q.error} />}
      {q.data && (
        <Table caption="Tax invoices" rows={q.data.items} rowKey={(i) => i.id} empty="No invoices yet."
          columns={[
            { key: "number", header: "Number", render: (i: Invoice) => <span className="font-medium">{i.number}</span> },
            { key: "issue_date", header: "Date", render: (i) => fmtDate(i.issue_date) },
            { key: "client", header: "Client" },
            { key: "amount", header: "Value excl. tax", className: "text-right tabular-nums", render: (i) => money(i.amount, i.currency) },
            { key: "tax", header: "Sales tax", className: "text-right tabular-nums", render: (i) => `${money(i.tax, i.currency)} (${i.tax_rate}%)` },
            { key: "total", header: "Total", className: "text-right tabular-nums", render: (i) => money(i.total, i.currency) },
            { key: "pdf", header: "", render: (i) => <Button size="sm" onClick={() => open(i.pdf)}>PDF</Button> },
          ]} />
      )}
    </Panel>
  );
}

export function CertificatesTab() {
  const open = useOpen();
  const q = useQuery({ queryKey: ["finance-ops", "certificates"], queryFn: () => api<{ items: Certificate[] }>("/api/finance/certificates") });
  return (
    <Panel title="Salary and tax certificates">
      <HowTo>Ask the Assistant, for example <b>Make salary certificates for all employees for tax year 2027</b>. Each employee gets their PDF by email after you approve.</HowTo>
      {q.isLoading && <Spinner />}
      {q.isError && <ErrorBox error={q.error} />}
      {q.data && (
        <Table caption="Salary certificates" rows={q.data.items} rowKey={(c) => c.id} empty="No certificates yet."
          columns={[
            { key: "number", header: "Number" },
            { key: "tax_year", header: "Tax year" },
            { key: "employee", header: "Employee" },
            { key: "salary", header: "Salary paid", className: "text-right tabular-nums", render: (c: Certificate) => money(c.salary, "PKR") },
            { key: "tax", header: "Tax deducted", className: "text-right tabular-nums", render: (c) => money(c.tax, "PKR") },
            { key: "basis", header: "Figures", render: (c) => <Badge tone={c.basis === "payroll" ? "success" : "warning"}>{c.basis === "payroll" ? "From payroll" : humanize(c.basis)}</Badge> },
            { key: "emailed", header: "Emailed", render: (c) => (c.emailed ? fmtDate(c.emailed) : "No") },
            { key: "pdf", header: "", render: (c) => <Button size="sm" onClick={() => open(c.pdf)}>PDF</Button> },
          ]} />
      )}
    </Panel>
  );
}

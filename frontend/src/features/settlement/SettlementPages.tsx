import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Download, FileText } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useSearchParams } from "react-router";

import {
  arrearsApi,
  loansApi,
  settlementApi,
  type Clearance,
  type LoanDetail,
  type LoanKind,
  type Msg,
  type SettlementDetail,
  type SettlementReport,
} from "@/api/settlement";
import { payrollApi } from "@/api/time";
import { TableSkeleton, TabPanel, Tabs, toast, type TabItem } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate } from "@/utils/format";
import { Perm } from "@/utils/permissions";

type Tone = "gray" | "amber" | "green" | "red" | "blue";

export function money(v: string | number | null | undefined) {
  if (v == null || v === "") return "—";
  return `₹${Number(v).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

const STATUS_TONE: Record<string, Tone> = {
  draft: "gray",
  submitted: "amber",
  under_approval: "amber",
  pending_approval: "amber",
  calculated: "blue",
  validated: "blue",
  hr_reviewed: "amber",
  finance_approved: "amber",
  approved: "green",
  ready_for_disbursement: "green",
  disbursed: "blue",
  included_in_payroll: "blue",
  payment_processing: "blue",
  paid: "green",
  closed: "gray",
  rejected: "red",
  cancelled: "gray",
  reversed: "gray",
  payment_failed: "red",
  pending: "amber",
  cleared: "green",
  waived: "gray",
};

export function StatusBadge({ status }: { status: string }) {
  return <Badge tone={STATUS_TONE[status] ?? "gray"}>{status.replace(/_/g, " ")}</Badge>;
}

function Messages({ messages }: { messages: Msg[] }) {
  if (!messages.length) return null;
  return (
    <ul className="space-y-1 text-sm" aria-label="Review messages">
      {messages.map((m, i) => (
        <li key={`${m.code}-${i}`} className={m.level === "error" ? "text-danger" : m.level === "warning" ? "text-warning" : "text-slate-600"}>
          <AlertTriangle className="mr-1 inline size-4" aria-hidden="true" /> {m.message}
        </li>
      ))}
    </ul>
  );
}

function SimpleTable({ columns, rows }: { columns: string[]; rows: (string | number | null)[][] }) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-200 text-sm">
        <thead className="bg-slate-50">
          <tr>{columns.map((c) => <th key={c} scope="col" className={tableHeader}>{c}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className="px-4 py-2 whitespace-nowrap tabular-nums">{c ?? "—"}</td>)}</tr>)}
        </tbody>
      </table>
    </div>
  );
}

// --- Loans and advances --------------------------------------------------------------------------

const KIND_PERMS = {
  loan: { self: Perm.LOANS_REQUEST_SELF, all: Perm.LOANS_READ_ALL, approve: Perm.LOANS_APPROVE, disburse: Perm.LOANS_DISBURSE, manage: Perm.LOANS_MANAGE },
  advance: { self: Perm.ADVANCES_REQUEST_SELF, all: Perm.ADVANCES_READ_ALL, approve: Perm.ADVANCES_APPROVE, disburse: Perm.ADVANCES_DISBURSE, manage: Perm.ADVANCES_MANAGE },
} as const;

function ApplyForm({ kind, onDone }: { kind: LoanKind; onDone: () => void }) {
  const qc = useQueryClient();
  const types = useQuery({ queryKey: ["loan-types", kind], queryFn: () => loansApi.types(kind) });
  const [form, setForm] = useState({ loan_type_id: "", requested_amount: "", preferred_installments: "", purpose: "" });
  const [checks, setChecks] = useState<{ check: string; passed: boolean; message: string }[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const body = () => ({
    loan_type_id: form.loan_type_id,
    requested_amount: form.requested_amount,
    purpose: form.purpose,
    preferred_installments: form.preferred_installments ? Number(form.preferred_installments) : null,
  });
  const check = useMutation({ mutationFn: () => loansApi.eligibility(kind, body()), onSuccess: (r) => setChecks(r.checks), onError: (e) => setError(errorMessage(e, "Could not check eligibility")) });
  const apply = useMutation({
    mutationFn: async () => {
      const draft = await loansApi.apply(kind, body());
      return loansApi.submit(kind, draft.id);
    },
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["loans", kind] }), toast("Application submitted for approval."), onDone()),
    onError: (e) => setError(errorMessage(e, "Could not submit the application")),
  });
  const submit = (e: FormEvent) => (e.preventDefault(), setError(null), apply.mutate());
  const label = kind === "loan" ? "loan" : "salary advance";
  return (
    <form className="space-y-4" onSubmit={submit}>
      {error && <Alert>{error}</Alert>}
      <Field label="Type" htmlFor="ln-type" required>
        <Select id="ln-type" required value={form.loan_type_id} onChange={(e) => setForm({ ...form, loan_type_id: e.target.value })}>
          <option value="">Choose…</option>
          {types.data?.filter((t) => t.status === "active").map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
        </Select>
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Amount (₹)" htmlFor="ln-amount" required>
          <Input id="ln-amount" required inputMode="decimal" value={form.requested_amount} onChange={(e) => setForm({ ...form, requested_amount: e.target.value })} />
        </Field>
        <Field label="Installments" htmlFor="ln-inst" hint={kind === "advance" ? "Usually recovered from the next salary" : undefined}>
          <Input id="ln-inst" inputMode="numeric" value={form.preferred_installments} onChange={(e) => setForm({ ...form, preferred_installments: e.target.value })} />
        </Field>
      </div>
      <Field label="Purpose" htmlFor="ln-purpose" required>
        <Textarea id="ln-purpose" required minLength={3} value={form.purpose} onChange={(e) => setForm({ ...form, purpose: e.target.value })} />
      </Field>
      {checks && (
        <ul className="space-y-1 text-sm" aria-label="Eligibility">
          {checks.map((c) => <li key={c.check} className={c.passed ? "text-success" : "text-danger"}>{c.passed ? "✓" : "✗"} {c.message}</li>)}
        </ul>
      )}
      <div className="flex justify-end gap-2">
        <Button variant="secondary" type="button" disabled={!form.loan_type_id || !form.requested_amount} loading={check.isPending} onClick={() => check.mutate()}>
          Check eligibility
        </Button>
        <Button type="submit" loading={apply.isPending}>Apply for {label}</Button>
      </div>
    </form>
  );
}

function LoanDialog({ kind, id, onClose }: { kind: LoanKind; id: string; onClose: () => void }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const p = KIND_PERMS[kind];
  const q = useQuery({ queryKey: ["loans", kind, id], queryFn: () => loansApi.get(kind, id) });
  const [comment, setComment] = useState("");
  const [ref, setRef] = useState("");
  const done = (msg: string) => (qc.invalidateQueries({ queryKey: ["loans", kind] }), toast(msg));
  const act = useMutation({
    mutationFn: (fn: () => Promise<LoanDetail>) => fn(),
    onSuccess: () => done("Saved."),
    onError: (e) => toast(errorMessage(e, "Could not save"), "error"),
  });
  const l = q.data;
  return (
    <Dialog title={l ? `${l.number} · ${l.employee.name}` : "Loading…"} description={l?.loan_type.name} onClose={onClose} wide>
      {q.isLoading || !l ? <LoadingState /> : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2"><StatusBadge status={l.status} />{l.current_stage && <span className="text-sm text-slate-600">Waiting for: {l.current_stage}</span>}</div>
          <div className="grid gap-4 sm:grid-cols-4">
            <StatTile label="Requested" value={money(l.requested_amount)} />
            <StatTile label="Approved" value={money(l.approved_amount)} />
            <StatTile label="Outstanding principal" value={money(l.principal_outstanding)} />
            <StatTile label="Interest due" value={money(l.interest_outstanding)} />
          </div>
          {l.rejection_reason && <Alert>{l.rejection_reason}</Alert>}
          {!!l.schedule.length && (
            <Card title="Repayment schedule">
              <SimpleTable
                columns={["#", "Month", "Principal", "Interest", "Recovered", "Status"]}
                rows={l.schedule.map((i) => [i.seq, formatDate(i.due_month), money(i.principal), money(i.interest), money(String(Number(i.recovered_principal) + Number(i.recovered_interest))), i.status])}
              />
            </Card>
          )}
          {!!l.transactions.length && (
            <Card title="Ledger">
              <SimpleTable columns={["Date", "Entry", "Amount", "Reference"]} rows={l.transactions.map((t) => [formatDate(t.effective_date), t.kind.replace(/_/g, " "), money(t.amount), t.reference])} />
            </Card>
          )}
          <Field label="Comment / reference" htmlFor="ln-comment">
            <Input id="ln-comment" value={comment} onChange={(e) => setComment(e.target.value)} />
          </Field>
          <div className="flex flex-wrap justify-end gap-2">
            {l.can_decide && (
              <>
                <Button variant="secondary" onClick={() => act.mutate(() => loansApi.decide(kind, l.id, { action: "reject", comment }))}>Reject</Button>
                <Button onClick={() => act.mutate(() => loansApi.decide(kind, l.id, { action: "approve", comment }))}>Approve</Button>
              </>
            )}
            {can(p.disburse) && ["approved", "ready_for_disbursement"].includes(l.status) && (
              <span className="flex items-end gap-2">
                <Input aria-label="Payment reference" placeholder="Payment reference (UTR)" value={ref} onChange={(e) => setRef(e.target.value)} />
                <Button
                  disabled={ref.trim().length < 3}
                  onClick={() =>
                    act.mutate(() =>
                      loansApi.disburse(kind, l.id, {
                        amount: l.approved_amount,
                        disbursed_on: new Date().toISOString().slice(0, 10),
                        method: "bank_transfer",
                        reference: ref.trim(),
                        idempotency_key: `ui-${l.id}-${l.version}`,
                      }),
                    )
                  }
                >
                  Record disbursement
                </Button>
              </span>
            )}
            {["draft", "submitted", "under_approval", "approved"].includes(l.status) && (
              <Button variant="ghost" disabled={comment.trim().length < 5} onClick={() => act.mutate(() => loansApi.cancel(kind, l.id, comment))}>Cancel application</Button>
            )}
          </div>
        </div>
      )}
    </Dialog>
  );
}

function LoanList({ kind, scope }: { kind: LoanKind; scope: "mine" | "queue" | "all" }) {
  const [page] = useState(1);
  const [open, setOpen] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ["loans", kind, scope, page],
    queryFn: () => loansApi.list(kind, { mine: scope === "mine" || undefined, queue: scope === "queue" || undefined, page }),
  });
  if (q.isLoading) return <TableSkeleton />;
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data.items.length) return <EmptyState title={scope === "queue" ? "Nothing waiting for you" : "No applications yet"} />;
  return (
    <>
      <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
        {q.data.items.map((l) => (
          <li key={l.id}>
            <button type="button" className="flex w-full flex-wrap items-center gap-3 px-4 py-3 text-left hover:bg-slate-50" onClick={() => setOpen(l.id)}>
              <span className="font-medium">{l.number}</span>
              <span className="text-sm text-slate-600">{l.employee.name}</span>
              <span className="text-sm text-slate-600">{l.loan_type.name}</span>
              <span className="ml-auto tabular-nums">{money(l.approved_amount ?? l.requested_amount)}</span>
              <StatusBadge status={l.status} />
            </button>
          </li>
        ))}
      </ul>
      {open && <LoanDialog kind={kind} id={open} onClose={() => setOpen(null)} />}
    </>
  );
}

export function LoansPage({ kind = "loan" }: { kind?: LoanKind }) {
  const { can, canAny } = useAuth();
  const p = KIND_PERMS[kind];
  const [params, setParams] = useSearchParams();
  const [applying, setApplying] = useState(false);
  const tabs: TabItem[] = [
    ...(can(p.self) ? [{ id: "mine", label: kind === "loan" ? "My loans" : "My advances" }] : []),
    ...(can(p.approve) ? [{ id: "queue", label: "Waiting for me" }] : []),
    ...(canAny(p.all, p.manage, p.disburse) ? [{ id: "all", label: "All" }] : []),
  ];
  const active = (tabs.find((t) => t.id === params.get("tab"))?.id ?? tabs[0]?.id ?? "mine") as "mine" | "queue" | "all";
  const title = kind === "loan" ? "Employee loans" : "Salary advances";
  return (
    <>
      <PageHeader
        title={title}
        description={kind === "loan" ? "Long-term loans repaid in installments through payroll." : "Short-term advances against salary, recovered from upcoming pay."}
        actions={can(p.self) ? <Button onClick={() => setApplying(true)}>{kind === "loan" ? "Apply for a loan" : "Request an advance"}</Button> : undefined}
      />
      <Tabs tabs={tabs} active={active} onChange={(id) => setParams({ tab: id }, { replace: true })} label={`${title} sections`} />
      <TabPanel id={active}><div className="mt-4"><LoanList kind={kind} scope={active} /></div></TabPanel>
      {applying && (
        <Dialog title={kind === "loan" ? "Apply for a loan" : "Request a salary advance"} onClose={() => setApplying(false)}>
          <ApplyForm kind={kind} onDone={() => setApplying(false)} />
        </Dialog>
      )}
    </>
  );
}

export function AdvancesPage() {
  return <LoansPage kind="advance" />;
}

// --- Arrears -------------------------------------------------------------------------------------

function ArrearDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const q = useQuery({ queryKey: ["arrears", id], queryFn: () => arrearsApi.get(id) });
  const periods = useQuery({ queryKey: ["payroll", "periods"], queryFn: payrollApi.periods });
  const [comment, setComment] = useState("");
  const [periodId, setPeriodId] = useState("");
  const act = useMutation({
    mutationFn: (fn: () => Promise<unknown>) => fn(),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["arrears"] }), toast("Saved.")),
    onError: (e) => toast(errorMessage(e, "Could not save"), "error"),
  });
  const a = q.data;
  return (
    <Dialog title={a ? `${a.number} · ${a.employee.name}` : "Loading…"} description={a?.reason} onClose={onClose} wide>
      {!a ? <LoadingState /> : (
        <div className="space-y-4">
          <div className="flex items-center gap-2"><StatusBadge status={a.status} /><span className="text-sm text-slate-600">From {formatDate(a.effective_from)}</span></div>
          <div className="grid gap-4 sm:grid-cols-3">
            <StatTile label="Earnings difference" value={money(a.total_earnings)} />
            <StatTile label="Deductions difference" value={money(a.total_deductions)} />
            <StatTile label="Net arrear" value={money(a.net)} />
          </div>
          <Messages messages={a.messages} />
          <SimpleTable
            columns={["Month", "Component", "Paid", "Revised", "Difference", "Why"]}
            rows={a.lines.map((l) => [formatDate(l.period_start), l.name, money(l.original_amount), money(l.revised_amount), money(l.difference), l.explanation])}
          />
          <Field label="Comment" htmlFor="ar-comment"><Input id="ar-comment" value={comment} onChange={(e) => setComment(e.target.value)} /></Field>
          <div className="flex flex-wrap justify-end gap-2">
            {can(Perm.ARREARS_MANAGE) && a.status === "calculated" && <Button onClick={() => act.mutate(() => arrearsApi.action(a.id, "validate", comment))}>Validate</Button>}
            {can(Perm.ARREARS_MANAGE) && a.status === "validated" && <Button onClick={() => act.mutate(() => arrearsApi.action(a.id, "submit", comment))}>Submit for approval</Button>}
            {can(Perm.ARREARS_APPROVE) && a.status === "pending_approval" && (
              <>
                <Button variant="secondary" onClick={() => act.mutate(() => arrearsApi.decide(a.id, "reject", comment))}>Reject</Button>
                <Button onClick={() => act.mutate(() => arrearsApi.decide(a.id, "approve", comment))}>Approve</Button>
              </>
            )}
            {can(Perm.ARREARS_MANAGE) && a.status === "approved" && (
              <span className="flex gap-2">
                <Select aria-label="Pay in period" value={periodId} onChange={(e) => setPeriodId(e.target.value)}>
                  <option value="">Pay in period…</option>
                  {periods.data?.filter((p) => p.status === "open").map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </Select>
                <Button disabled={!periodId} onClick={() => act.mutate(() => arrearsApi.include(a.id, periodId))}>Include in payroll</Button>
              </span>
            )}
            {can(Perm.ARREARS_MANAGE) && !["paid", "cancelled", "reversed", "rejected"].includes(a.status) && (
              <Button variant="ghost" onClick={() => act.mutate(() => arrearsApi.action(a.id, "cancel", comment))}>Cancel</Button>
            )}
          </div>
        </div>
      )}
    </Dialog>
  );
}

export function ArrearsPage() {
  const [status, setStatus] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["arrears", "list", status], queryFn: () => arrearsApi.list({ status: status || undefined }) });
  return (
    <>
      <PageHeader
        title="Salary arrears"
        description="Differences for months already paid, recalculated from the approved payroll inputs and paid through a later payroll."
        actions={
          <Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All statuses</option>
            {["calculated", "validated", "pending_approval", "approved", "included_in_payroll", "paid"].map((s) => <option key={s} value={s}>{s.replace(/_/g, " ")}</option>)}
          </Select>
        }
      />
      {q.isLoading ? <TableSkeleton /> : q.error || !q.data ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : !q.data.items.length ? (
        <EmptyState title="No arrears" description="Create arrears from the payroll API or after a backdated salary revision." />
      ) : (
        <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
          {q.data.items.map((a) => (
            <li key={a.id}>
              <button type="button" className="flex w-full flex-wrap items-center gap-3 px-4 py-3 text-left hover:bg-slate-50" onClick={() => setOpen(a.id)}>
                <span className="font-medium">{a.number}</span>
                <span className="text-sm text-slate-600">{a.employee.name}</span>
                <span className="text-sm text-slate-600">{a.reason_type.replace(/_/g, " ")} from {formatDate(a.effective_from)}</span>
                <span className="ml-auto tabular-nums">{money(a.net)}</span>
                <StatusBadge status={a.status} />
              </button>
            </li>
          ))}
        </ul>
      )}
      {open && <ArrearDialog id={open} onClose={() => setOpen(null)} />}
    </>
  );
}

// --- Settlements ---------------------------------------------------------------------------------

function SettlementView({ s, staff }: { s: SettlementDetail; staff: boolean }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const [comment, setComment] = useState("");
  const act = useMutation({
    mutationFn: (fn: () => Promise<unknown>) => fn(),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["settlements"] }), toast("Saved.")),
    onError: (e) => toast(errorMessage(e, "Could not save"), "error"),
  });
  const items = s.items.filter((i) => staff || i.category !== "info" || i.code === "GRATUITY");
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge status={s.status} />
        <span className="text-sm text-slate-600">Last working day {formatDate(s.last_working_day)}</span>
        {s.payout_period && <span className="text-sm text-slate-600">· paid with {s.payout_period.name}</span>}
        <Button variant="ghost" className="ml-auto" onClick={() => settlementApi.statement(s.id, s.number).catch((e) => toast(errorMessage(e, "Could not download"), "error"))}>
          <Download className="size-4" aria-hidden="true" /> Statement
        </Button>
      </div>
      <div className="grid gap-4 sm:grid-cols-4">
        <StatTile label="Earnings" value={money(s.total_earnings)} />
        <StatTile label="Deductions" value={money(s.total_deductions)} />
        <StatTile label="Before statutory deductions" value={money(s.net_before_statutory)} />
        <StatTile label="Final net pay" value={money(s.payroll_item?.net ?? s.final_net_pay)} hint={s.payroll_item ? "From the payroll run" : "After the payout run"} />
      </div>
      {staff && <Messages messages={s.messages} />}
      <Card title="Statement">
        <SimpleTable
          columns={["Item", "Type", "Amount", "How it was calculated"]}
          rows={items.map((i) => [i.label, i.category, i.category === "info" ? "—" : money(i.amount), `${i.formula}${i.manual && i.reason ? ` (reason: ${i.reason})` : ""}`])}
        />
        <p className="mt-2 text-xs text-slate-500">
          The final salary, PF, ESI, professional tax, LWF and income tax are calculated by the payout payroll run. Tax exemptions on gratuity or leave encashment are shown only when entered by an approver.
        </p>
      </Card>
      {staff && (
        <>
          <Field label="Comment / reason" htmlFor="st-comment"><Input id="st-comment" value={comment} onChange={(e) => setComment(e.target.value)} /></Field>
          <div className="flex flex-wrap justify-end gap-2">
            {can(Perm.SETTLEMENT_MANAGE) && ["draft", "calculated"].includes(s.status) && <Button variant="secondary" onClick={() => act.mutate(() => settlementApi.calculate(s.id))}>Recalculate</Button>}
            {can(Perm.SETTLEMENT_REVIEW) && s.status === "calculated" && <Button onClick={() => act.mutate(() => settlementApi.step(s.id, "hr-review", comment, s.version))}>HR review done</Button>}
            {can(Perm.SETTLEMENT_APPROVE) && s.status === "hr_reviewed" && <Button onClick={() => act.mutate(() => settlementApi.step(s.id, "finance-approval", comment, s.version))}>Finance approve</Button>}
            {can(Perm.SETTLEMENT_APPROVE) && s.status === "finance_approved" && <Button onClick={() => act.mutate(() => settlementApi.step(s.id, "approve", comment, s.version))}>Final approval</Button>}
            {(can(Perm.SETTLEMENT_REVIEW) || can(Perm.SETTLEMENT_APPROVE)) && ["calculated", "hr_reviewed", "finance_approved"].includes(s.status) && (
              <Button variant="secondary" disabled={comment.trim().length < 5} onClick={() => act.mutate(() => settlementApi.withReason(s.id, "reject", comment))}>Send back</Button>
            )}
            {can(Perm.SETTLEMENT_APPROVE) && s.status === "approved" && (
              <Button variant="secondary" disabled={comment.trim().length < 5} onClick={() => act.mutate(() => settlementApi.withReason(s.id, "reopen", comment))}>Reopen</Button>
            )}
            {can(Perm.SETTLEMENT_MANAGE) && s.status === "paid" && <Button onClick={() => act.mutate(() => settlementApi.step(s.id, "close", comment))}>Close</Button>}
          </div>
        </>
      )}
    </div>
  );
}

function SettlementDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ["settlements", id], queryFn: () => settlementApi.get(id) });
  return (
    <Dialog title={q.data ? `${q.data.number} · ${q.data.employee.name}` : "Loading…"} onClose={onClose} wide>
      {q.isLoading || !q.data ? <LoadingState /> : <SettlementView s={q.data} staff />}
    </Dialog>
  );
}

function SettlementList() {
  const [status, setStatus] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["settlements", "list", status], queryFn: () => settlementApi.list({ status: status || undefined }) });
  return (
    <Card
      title="Full & Final settlements"
      actions={
        <Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All statuses</option>
          {["calculated", "hr_reviewed", "finance_approved", "approved", "payment_processing", "paid", "closed"].map((s) => <option key={s} value={s}>{s.replace(/_/g, " ")}</option>)}
        </Select>
      }
    >
      {q.isLoading ? <TableSkeleton /> : !q.data?.items.length ? <EmptyState title="No settlements" description="Start one from an exit (offboarding record)." /> : (
        <ul className="divide-y divide-slate-100">
          {q.data.items.map((s) => (
            <li key={s.id}>
              <button type="button" className="flex w-full flex-wrap items-center gap-3 px-2 py-3 text-left hover:bg-slate-50" onClick={() => setOpen(s.id)}>
                <span className="font-medium">{s.number}</span>
                <span className="text-sm text-slate-600">{s.employee.name}</span>
                <span className="text-sm text-slate-600">LWD {formatDate(s.last_working_day)} · {s.days_since_last_day} days ago</span>
                <span className="ml-auto tabular-nums">{money(s.net_before_statutory)}</span>
                <StatusBadge status={s.status} />
              </button>
            </li>
          ))}
        </ul>
      )}
      {open && <SettlementDialog id={open} onClose={() => setOpen(null)} />}
    </Card>
  );
}

function ClearanceRow({ c }: { c: Clearance }) {
  const qc = useQueryClient();
  const [comments, setComments] = useState("");
  const [ticks, setTicks] = useState<Record<string, boolean>>(Object.fromEntries(c.checklist.map((i) => [i.key, i.done])));
  const decide = useMutation({
    mutationFn: (action: "clear" | "reject" | "waive") => settlementApi.decideClearance(c.id, { action, comments: comments || null, checklist: ticks }),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["clearances"] }), toast("Clearance saved.")),
    onError: (e) => toast(errorMessage(e, "Could not save"), "error"),
  });
  return (
    <li className="space-y-2 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{c.employee_name ?? c.employee_id}</span>
        <span className="text-sm text-slate-600">{c.name}</span>
        <StatusBadge status={c.status} />
      </div>
      <ul className="text-sm text-slate-600">
        {c.auto_checks.map((a) => <li key={a.check} className={a.ok ? "text-success" : "text-warning"}>{a.ok ? "✓" : "!"} {a.message}</li>)}
      </ul>
      {c.can_decide && c.status === "pending" && (
        <div className="space-y-2">
          {c.checklist.map((i) => (
            <label key={i.key} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={!!ticks[i.key]} onChange={(e) => setTicks({ ...ticks, [i.key]: e.target.checked })} /> {i.label}
            </label>
          ))}
          <Input aria-label="Comments" placeholder="Comments (required to reject or waive)" value={comments} onChange={(e) => setComments(e.target.value)} />
          <div className="flex gap-2">
            <Button onClick={() => decide.mutate("clear")}>Clear</Button>
            <Button variant="secondary" disabled={comments.trim().length < 5} onClick={() => decide.mutate("reject")}>Not cleared</Button>
            <Button variant="ghost" disabled={comments.trim().length < 5} onClick={() => decide.mutate("waive")}>Waive</Button>
          </div>
        </div>
      )}
    </li>
  );
}

function Clearances() {
  const q = useQuery({ queryKey: ["clearances", "mine"], queryFn: () => settlementApi.clearances({ mine: true, status: "pending" }) });
  if (q.isLoading) return <TableSkeleton />;
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data.length) return <EmptyState title="No clearances waiting for you" />;
  return <Card title="Exit clearances"><ul className="divide-y divide-slate-100">{q.data.map((c) => <ClearanceRow key={c.id} c={c} />)}</ul></Card>;
}

function Policies() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const q = useQuery({ queryKey: ["settlement-policies"], queryFn: settlementApi.policies });
  const act = useMutation({
    mutationFn: (fn: () => Promise<unknown>) => fn(),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["settlement-policies"] }), toast("Saved.")),
    onError: (e) => toast(errorMessage(e, "Could not save"), "error"),
  });
  if (q.isLoading) return <TableSkeleton />;
  return (
    <Card title="Exit and settlement policies">
      <p className="mb-3 text-xs text-slate-500">Company policy (notice periods, notice pay, clearance departments, allowed recoveries). Each version is approved by someone other than its author.</p>
      {!q.data?.length ? <EmptyState title="No policy yet" description="Settlements cannot be calculated until a policy is approved." /> : (
        <ul className="divide-y divide-slate-100">
          {q.data.map((p) => (
            <li key={p.id} className="flex flex-wrap items-center gap-2 py-2">
              <span className="font-medium">{p.name}</span>
              <span className="text-sm text-slate-600">from {formatDate(p.effective_from)}</span>
              <StatusBadge status={p.status} />
              <span className="ml-auto flex gap-2">
                {can(Perm.SETTLEMENT_POLICY_MANAGE) && p.status === "draft" && <Button variant="secondary" onClick={() => act.mutate(() => settlementApi.submitPolicy(p.id))}>Submit</Button>}
                {can(Perm.SETTLEMENT_POLICY_APPROVE) && p.status === "awaiting_approval" && <Button onClick={() => act.mutate(() => settlementApi.decidePolicy(p.id, true))}>Approve</Button>}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

const REPORTS: { id: SettlementReport; label: string }[] = [
  { id: "pending_settlements", label: "Pending settlements" },
  { id: "paid_settlements", label: "Paid settlements" },
  { id: "gratuity", label: "Gratuity" },
  { id: "encashments", label: "Leave encashment" },
  { id: "outstanding", label: "Outstanding loans and advances" },
  { id: "recoveries", label: "Recoveries" },
  { id: "arrears", label: "Arrears" },
];

function Reports() {
  const [report, setReport] = useState<SettlementReport>("pending_settlements");
  const q = useQuery({ queryKey: ["settlement-report", report], queryFn: () => settlementApi.report(report) });
  return (
    <Card
      title={<Select aria-label="Report" value={report} onChange={(e) => setReport(e.target.value as SettlementReport)}>{REPORTS.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}</Select>}
      actions={
        <div className="flex gap-2">
          {(["csv", "xlsx", "pdf"] as const).map((f) => (
            <Button key={f} variant="secondary" onClick={() => settlementApi.exportReport(report, f).catch((e) => toast(errorMessage(e, "Could not export"), "error"))}>
              <Download className="size-4" aria-hidden="true" /> {f.toUpperCase()}
            </Button>
          ))}
        </div>
      }
    >
      {q.isLoading ? <TableSkeleton /> : q.error || !q.data ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : !q.data.rows.length ? <EmptyState title="Nothing to report" /> : <SimpleTable columns={q.data.columns} rows={q.data.rows} />}
    </Card>
  );
}

export function SettlementsPage() {
  const { canAny, can } = useAuth();
  const [params, setParams] = useSearchParams();
  const staff = canAny(Perm.SETTLEMENT_READ, Perm.SETTLEMENT_MANAGE, Perm.SETTLEMENT_REVIEW, Perm.SETTLEMENT_APPROVE);
  const tabs: TabItem[] = [
    ...(staff ? [{ id: "settlements", label: "Settlements" }] : []),
    ...(can(Perm.EXIT_CLEARANCE) ? [{ id: "clearances", label: "Clearances" }] : []),
    ...(canAny(Perm.SETTLEMENT_READ, Perm.SETTLEMENT_POLICY_MANAGE, Perm.SETTLEMENT_POLICY_APPROVE) ? [{ id: "policies", label: "Policies" }] : []),
    ...(staff ? [{ id: "reports", label: "Reports" }] : []),
  ];
  const active = tabs.find((t) => t.id === params.get("tab"))?.id ?? tabs[0]?.id ?? "clearances";
  return (
    <>
      <PageHeader title="Exits and Full & Final" description="Notice, clearance, gratuity, leave encashment and final settlement, paid through payroll." />
      <Tabs tabs={tabs} active={active} onChange={(id) => setParams({ tab: id }, { replace: true })} label="Settlement sections" />
      <TabPanel id={active}>
        <div className="mt-4">
          {active === "settlements" && <SettlementList />}
          {active === "clearances" && <Clearances />}
          {active === "policies" && <Policies />}
          {active === "reports" && <Reports />}
        </div>
      </TabPanel>
    </>
  );
}

export function MySettlementPage() {
  const q = useQuery({ queryKey: ["settlements", "mine"], queryFn: settlementApi.mine });
  return (
    <>
      <PageHeader title="My final settlement" description="Your Full & Final settlement statement once HR has calculated it." />
      {q.isLoading ? <LoadingState /> : q.error ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : !q.data?.length ? (
        <EmptyState title="No settlement yet" description="It appears here after your exit is processed." />
      ) : (
        q.data.map((s) => (
          <Card key={s.id} title={<span className="flex items-center gap-2"><FileText className="size-4" aria-hidden="true" /> {s.number}</span>} className="mb-4">
            <SettlementView s={s} staff={false} />
          </Card>
        ))
      )}
    </>
  );
}

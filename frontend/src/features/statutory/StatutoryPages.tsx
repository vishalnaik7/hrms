import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Download, Eye, FileText, ShieldCheck } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useSearchParams } from "react-router";

import {
  statutoryApi,
  type ReportName,
  type RuleKind,
  type RuleStatus,
  type StatutoryProfile,
  type StatutoryRule,
  type TaxProof,
} from "@/api/statutory";
import { payrollApi } from "@/api/time";
import { Pagination } from "@/components/Pagination";
import { TableSkeleton, TabPanel, Tabs, toast, type TabItem } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const KIND_LABEL: Record<RuleKind, string> = { pf: "Provident fund", esi: "ESI", pt: "Professional tax", lwf: "Labour welfare fund", income_tax: "Income tax" };
const RULE_STATUS: Record<RuleStatus, { label: string; tone: "gray" | "amber" | "green" | "red" }> = {
  draft: { label: "Draft", tone: "gray" },
  awaiting_approval: { label: "Awaiting compliance approval", tone: "amber" },
  approved: { label: "Approved", tone: "green" },
  rejected: { label: "Rejected", tone: "red" },
  retired: { label: "Retired", tone: "gray" },
};
const REPORTS: { id: ReportName; label: string }[] = [
  { id: "pf", label: "PF (ECR preparation)" },
  { id: "esi", label: "ESI" },
  { id: "professional-tax", label: "Professional tax" },
  { id: "lwf", label: "LWF" },
  { id: "tds", label: "TDS" },
];
const PREP_NOTE = "Preparation data, not an official filing format. Check it against the official schema before filing; nothing is filed with any government portal from here.";

function money(v: string | undefined | null) {
  if (v == null) return "—";
  return Number(v).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function usePeriod() {
  const periods = useQuery({ queryKey: ["payroll", "periods"], queryFn: payrollApi.periods });
  const [periodId, setPeriodId] = useState<string | null>(null);
  const current = periodId ?? periods.data?.[0]?.id ?? null;
  const picker = periods.data?.length ? (
    <Select aria-label="Pay period" value={current ?? ""} onChange={(e) => setPeriodId(e.target.value)}>
      {periods.data.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
    </Select>
  ) : null;
  return { periodId: current, picker, loading: periods.isLoading };
}

// --- Dashboard -----------------------------------------------------------------------------------

export function StatutoryDashboard({ periodId }: { periodId: string }) {
  const q = useQuery({ queryKey: ["statutory", "summary", periodId], queryFn: () => statutoryApi.summary(periodId) });
  if (q.isLoading) return <LoadingState />;
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const s = q.data;
  const t = s.totals;
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-2 text-sm text-slate-600">
        <span>Financial year {s.financial_year}</span>
        {s.run ? (
          <Badge tone={s.run.locked ? "green" : "amber"}>{s.run.locked ? "From approved payroll" : `Draft: run ${s.run.status.replace("_", " ")}`}</Badge>
        ) : (
          <Badge>No calculated run</Badge>
        )}
      </div>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatTile label="PF: employee + employer" value={t.pf ? `₹${money(String(Number(t.pf.employee) + Number(t.pf.employer)))}` : "—"} hint={t.pf ? `${t.pf.employees} members` : undefined} />
        <StatTile label="ESI: employee + employer" value={t.esi ? `₹${money(String(Number(t.esi.employee) + Number(t.esi.employer)))}` : "—"} hint={t.esi ? `${t.esi.employees} covered` : undefined} />
        <StatTile label="Professional tax" value={t.pt ? `₹${money(t.pt.employee)}` : "—"} hint={t.pt ? `${Object.keys(t.pt.by_state).length} state(s)` : undefined} />
        <StatTile label="TDS deducted" value={t.tds ? `₹${money(t.tds.employee)}` : "—"} hint={t.tds ? `${t.tds.employees} employees` : undefined} />
      </div>
      {s.pf_admin && (
        <Card title="PF administrative charges">
          <p className="text-sm text-slate-700">
            Calculated ₹{money(s.pf_admin.computed)} · establishment minimum ₹{money(s.pf_admin.minimum)} · <strong>payable ₹{money(s.pf_admin.payable)}</strong>
          </p>
        </Card>
      )}
      <Card title="Compliance checks">
        {!s.issues.length ? (
          <p className="flex items-center gap-2 text-sm text-success"><ShieldCheck className="size-4" aria-hidden="true" /> No open issues for this period.</p>
        ) : (
          <ul className="space-y-2 text-sm">
            {s.issues.map((i) => (
              <li key={i.code} className={i.level === "error" ? "text-danger" : i.level === "warning" ? "text-warning" : "text-slate-600"}>
                <AlertTriangle className="mr-1 inline size-4" aria-hidden="true" /> {i.message}
              </li>
            ))}
          </ul>
        )}
      </Card>
      <p className="text-xs text-slate-500">{s.note}</p>
    </div>
  );
}

// --- Registers -----------------------------------------------------------------------------------

function Registers({ periodId }: { periodId: string }) {
  const { can } = useAuth();
  const [report, setReport] = useState<ReportName>("pf");
  const [page, setPage] = useState(1);
  const q = useQuery({ queryKey: ["statutory", "register", report, periodId, page], queryFn: () => statutoryApi.register(report, periodId, page) });
  const exportAs = useMutation({
    mutationFn: ({ format, full }: { format: "csv" | "xlsx" | "pdf"; full: boolean }) => statutoryApi.exportRegister(report, periodId, format, full),
    onError: (e) => toast(errorMessage(e, "Could not export"), "error"),
  });
  return (
    <Card
      title={
        <Select aria-label="Register" value={report} onChange={(e) => (setReport(e.target.value as ReportName), setPage(1))}>
          {REPORTS.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
        </Select>
      }
      actions={
        <div className="flex flex-wrap gap-2">
          {(["csv", "xlsx", "pdf"] as const).map((f) => (
            <Button key={f} variant="secondary" onClick={() => exportAs.mutate({ format: f, full: false })}>
              <Download className="size-4" aria-hidden="true" /> {f.toUpperCase()}
            </Button>
          ))}
          {can(Perm.STATUTORY_MANAGE) && (
            <Button variant="ghost" onClick={() => exportAs.mutate({ format: "xlsx", full: true })} title="Includes full PAN/UAN/ESI numbers; the export is audited.">
              Excel with full identifiers
            </Button>
          )}
        </div>
      }
    >
      <p className="mb-3 text-xs text-slate-500">{PREP_NOTE}</p>
      {q.isLoading ? (
        <TableSkeleton />
      ) : q.error || !q.data ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : !q.data.rows.length ? (
        <EmptyState title="Nothing in this register" description="No contributions of this kind in the period's payroll run." />
      ) : (
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50">
              <tr>{q.data.columns.map((c) => <th key={c} scope="col" className={tableHeader}>{c}</th>)}</tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {q.data.rows.map((r, i) => (
                <tr key={i}>{r.map((c, j) => <td key={j} className="px-4 py-2 whitespace-nowrap tabular-nums">{c ?? "—"}</td>)}</tr>
              ))}
            </tbody>
          </table>
          {q.data.total != null && q.data.page_size && (
            <Pagination page={page} pages={Math.max(1, Math.ceil(q.data.total / q.data.page_size))} total={q.data.total} pageSize={q.data.page_size} onPageChange={setPage} />
          )}
        </div>
      )}
    </Card>
  );
}

function AnnualTds() {
  const now = new Date();
  const start = now.getMonth() >= 3 ? now.getFullYear() : now.getFullYear() - 1;
  const [fy, setFy] = useState(`${start}-${String(start + 1).slice(2)}`);
  const [quarter, setQuarter] = useState<string>("");
  const q = useQuery({ queryKey: ["statutory", "annual", fy, quarter], queryFn: () => statutoryApi.annual(fy, quarter ? Number(quarter) : undefined), enabled: /^20\d{2}-\d{2}$/.test(fy) });
  return (
    <Card
      title="TDS: Form 16 Part B / Form 24Q preparation"
      actions={
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Financial year" htmlFor="an-fy"><Input id="an-fy" value={fy} maxLength={7} onChange={(e) => setFy(e.target.value)} /></Field>
          <Field label="Quarter" htmlFor="an-q">
            <Select id="an-q" value={quarter} onChange={(e) => setQuarter(e.target.value)}>
              <option value="">Whole year</option>
              <option value="1">Q1 (Apr–Jun)</option>
              <option value="2">Q2 (Jul–Sep)</option>
              <option value="3">Q3 (Oct–Dec)</option>
              <option value="4">Q4 (Jan–Mar)</option>
            </Select>
          </Field>
          <Button variant="secondary" onClick={() => statutoryApi.exportAnnual(fy, "xlsx", quarter ? Number(quarter) : undefined).catch((e) => toast(errorMessage(e, "Could not export"), "error"))}>
            <Download className="size-4" aria-hidden="true" /> Excel
          </Button>
        </div>
      }
    >
      <p className="mb-3 text-xs text-slate-500">{PREP_NOTE} Only approved payroll counts.</p>
      {q.isLoading ? <TableSkeleton /> : !q.data?.rows.length ? <EmptyState title="No TDS from approved payroll for this year" /> : (
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50"><tr>{q.data.columns.map((c) => <th key={c} scope="col" className={tableHeader}>{c}</th>)}</tr></thead>
            <tbody className="divide-y divide-slate-100">{q.data.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className="px-4 py-2 tabular-nums">{c ?? "—"}</td>)}</tr>)}</tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

// --- Employee statutory profiles ----------------------------------------------------------------

function ProfileDialog({ profile, onClose }: { profile: StatutoryProfile; onClose: () => void }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const manage = can(Perm.STATUTORY_MANAGE);
  const [form, setForm] = useState({
    pan: "", uan: "", esi_number: "",
    pf_status: profile.pf_status, eps: profile.eps, vpf_percent: String(profile.vpf_percent ?? "0"),
    esi_status: profile.esi_status, esi_disability: profile.esi_disability,
    work_state: profile.work_state ?? "", pt_exempt: profile.pt_exempt, pt_exempt_reason: profile.pt_exempt_reason ?? "",
    lwf_exempt: profile.lwf_exempt, tax_regime: profile.tax_regime ?? "", metro_city: profile.metro_city,
  });
  const [revealed, setRevealed] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = {
        pf_status: form.pf_status, eps: form.eps, vpf_percent: form.vpf_percent || "0", esi_status: form.esi_status,
        esi_disability: form.esi_disability, work_state: form.work_state || null, pt_exempt: form.pt_exempt,
        pt_exempt_reason: form.pt_exempt ? form.pt_exempt_reason : null, lwf_exempt: form.lwf_exempt,
        tax_regime: form.tax_regime || null, metro_city: form.metro_city, version: profile.version,
      };
      // Identifiers are sent only when typed: the stored values are never shown or round-tripped.
      for (const k of ["pan", "uan", "esi_number"] as const) if (form[k].trim()) body[k] = form[k].trim();
      return statutoryApi.saveProfile(profile.employee_id, body);
    },
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["statutory", "profiles"] }), toast("Statutory profile saved."), onClose()),
    onError: (e) => setError(errorMessage(e, "Could not save the profile")),
  });
  const reveal = useMutation({
    mutationFn: (kind: "pan" | "uan" | "esi_number") => {
      const reason = window.prompt("Why do you need the full number? (recorded in the audit log)") ?? "";
      return statutoryApi.reveal(profile.employee_id, kind, reason);
    },
    onSuccess: (r) => setRevealed({ ...revealed, [r.identifier]: r.value }),
    onError: (e) => toast(errorMessage(e, "Could not reveal"), "error"),
  });
  const submit = (e: FormEvent) => (e.preventDefault(), save.mutate());
  const idField = (kind: "pan" | "uan" | "esi_number", label: string) => (
    <Field label={label} htmlFor={`sp-${kind}`} hint={profile[kind] ? `On record: ${revealed[kind] ?? profile[kind]}` : "Not recorded"}>
      <div className="flex gap-2">
        <Input id={`sp-${kind}`} value={form[kind]} placeholder="Type to replace" autoComplete="off" onChange={(e) => setForm({ ...form, [kind]: e.target.value })} />
        {manage && profile[kind] && !revealed[kind] && (
          <Button variant="ghost" onClick={() => reveal.mutate(kind)} aria-label={`Reveal ${label}`}><Eye className="size-4" aria-hidden="true" /></Button>
        )}
      </div>
    </Field>
  );
  return (
    <Dialog title={`${profile.employee_name} · ${profile.employee_code}`} description="Statutory details. Identifiers are stored encrypted and shown masked." onClose={onClose} wide>
      <form className="space-y-4" onSubmit={submit}>
        {error && <Alert>{error}</Alert>}
        <fieldset disabled={!manage} className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-3">
            {idField("pan", "PAN")}
            {idField("uan", "UAN")}
            {idField("esi_number", "ESI number")}
          </div>
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="PF status" htmlFor="sp-pf">
              <Select id="sp-pf" value={form.pf_status} onChange={(e) => setForm({ ...form, pf_status: e.target.value as StatutoryProfile["pf_status"] })}>
                <option value="auto">Automatic (by wage ceiling)</option>
                <option value="member">Member</option>
                <option value="excluded">Excluded employee</option>
              </Select>
            </Field>
            <Field label="Pension (EPS)" htmlFor="sp-eps">
              <Select id="sp-eps" value={form.eps} onChange={(e) => setForm({ ...form, eps: e.target.value as StatutoryProfile["eps"] })}>
                <option value="auto">Automatic</option>
                <option value="yes">Eligible</option>
                <option value="no">Not eligible</option>
              </Select>
            </Field>
            <Field label="Voluntary PF (%)" htmlFor="sp-vpf"><Input id="sp-vpf" type="number" min={0} max={88} step="0.01" value={form.vpf_percent} onChange={(e) => setForm({ ...form, vpf_percent: e.target.value })} /></Field>
            <Field label="ESI" htmlFor="sp-esi">
              <Select id="sp-esi" value={form.esi_status} onChange={(e) => setForm({ ...form, esi_status: e.target.value as StatutoryProfile["esi_status"] })}>
                <option value="auto">Automatic (by wage ceiling)</option>
                <option value="covered">Covered</option>
                <option value="exempt">Exempt</option>
              </Select>
            </Field>
            <Field label="Work state" htmlFor="sp-state" hint={`From location: ${profile.location_state ?? "none"}`}>
              <Input id="sp-state" maxLength={2} value={form.work_state} onChange={(e) => setForm({ ...form, work_state: e.target.value.toUpperCase() })} />
            </Field>
            <Field label="Tax regime" htmlFor="sp-regime">
              <Select id="sp-regime" value={form.tax_regime} onChange={(e) => setForm({ ...form, tax_regime: e.target.value as "" | "old" | "new" })}>
                <option value="">Rule default</option>
                <option value="new">New</option>
                <option value="old">Old</option>
              </Select>
            </Field>
          </div>
          <div className="flex flex-wrap gap-4 text-sm text-slate-700">
            <label className="flex items-center gap-2"><input type="checkbox" checked={form.esi_disability} onChange={(e) => setForm({ ...form, esi_disability: e.target.checked })} /> Person with disability (ESI)</label>
            <label className="flex items-center gap-2"><input type="checkbox" checked={form.lwf_exempt} onChange={(e) => setForm({ ...form, lwf_exempt: e.target.checked })} /> LWF exempt</label>
            <label className="flex items-center gap-2"><input type="checkbox" checked={form.metro_city} onChange={(e) => setForm({ ...form, metro_city: e.target.checked })} /> Lives in a metro city (HRA)</label>
            <label className="flex items-center gap-2"><input type="checkbox" checked={form.pt_exempt} onChange={(e) => setForm({ ...form, pt_exempt: e.target.checked })} /> Professional tax exempt</label>
          </div>
          {form.pt_exempt && (
            <Field label="Reason for the PT exemption" htmlFor="sp-ptr" required>
              <Input id="sp-ptr" required maxLength={300} value={form.pt_exempt_reason} onChange={(e) => setForm({ ...form, pt_exempt_reason: e.target.value })} />
            </Field>
          )}
        </fieldset>
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>Close</Button>
          {manage && <Button type="submit" loading={save.isPending}>Save</Button>}
        </div>
      </form>
    </Dialog>
  );
}

export function StatutoryProfiles() {
  const [q, setQ] = useState("");
  const [missing, setMissing] = useState("");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<StatutoryProfile | null>(null);
  const list = useQuery({ queryKey: ["statutory", "profiles", q, missing, page], queryFn: () => statutoryApi.profiles({ q, missing, page }) });
  return (
    <Card
      title="Employee statutory profiles"
      actions={
        <div className="flex gap-2">
          <Input aria-label="Search employees" placeholder="Search" value={q} onChange={(e) => (setQ(e.target.value), setPage(1))} />
          <Select aria-label="Missing" value={missing} onChange={(e) => (setMissing(e.target.value), setPage(1))}>
            <option value="">Everyone</option>
            <option value="pan">PAN missing</option>
            <option value="uan">UAN missing</option>
            <option value="profile">No profile yet</option>
          </Select>
        </div>
      }
    >
      {list.isLoading ? <TableSkeleton /> : list.error || !list.data ? <ErrorState error={list.error} onRetry={() => list.refetch()} /> : !list.data.items.length ? <EmptyState title="No employees match" /> : (
        <>
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50">
              <tr>
                <th scope="col" className={tableHeader}>Employee</th>
                <th scope="col" className={tableHeader}>PAN</th>
                <th scope="col" className={tableHeader}>UAN</th>
                <th scope="col" className={tableHeader}>ESI no.</th>
                <th scope="col" className={tableHeader}>PF / ESI</th>
                <th scope="col" className={tableHeader}>State</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {list.data.items.map((p) => (
                <tr key={p.employee_id} className="cursor-pointer hover:bg-slate-50" onClick={() => setOpen(p)}>
                  <td className="px-4 py-2"><button type="button" className="font-medium text-brand-700 hover:underline">{p.employee_name}</button> <span className="text-xs text-slate-500">{p.employee_code}</span></td>
                  <td className="px-4 py-2 font-mono">{p.pan ?? <Badge tone="amber">Missing</Badge>}</td>
                  <td className="px-4 py-2 font-mono">{p.uan ?? "—"}</td>
                  <td className="px-4 py-2 font-mono">{p.esi_number ?? "—"}</td>
                  <td className="px-4 py-2">{p.pf_status} / {p.esi_status}</td>
                  <td className="px-4 py-2">{p.effective_state ?? <Badge tone="amber">None</Badge>}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <Pagination page={page} pages={Math.max(1, Math.ceil(list.data.total / list.data.page_size))} total={list.data.total} pageSize={list.data.page_size} onPageChange={setPage} />
        </>
      )}
      {open && <ProfileDialog profile={open} onClose={() => setOpen(null)} />}
    </Card>
  );
}

// --- Compliance rules ----------------------------------------------------------------------------

function NewRuleDialog({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const [form, setForm] = useState({ kind: "income_tax" as RuleKind, jurisdiction: "IN", name: "", effective_from: "", effective_until: "", financial_year: "", params: "{\n}", source_title: "", source_url: "", unconfirmed: "" });
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => {
      let params: unknown;
      try {
        params = JSON.parse(form.params);
      } catch {
        throw new Error("Parameters must be valid JSON");
      }
      return statutoryApi.createRule({
        kind: form.kind,
        jurisdiction: form.jurisdiction,
        name: form.name,
        effective_from: form.kind === "income_tax" ? null : form.effective_from || null,
        effective_until: form.kind === "income_tax" ? null : form.effective_until || null,
        financial_year: form.kind === "income_tax" ? form.financial_year : null,
        params,
        sources: form.source_url ? [{ title: form.source_title || form.source_url, url: form.source_url }] : [],
        unconfirmed: form.unconfirmed.split("\n").map((x) => x.trim()).filter(Boolean),
      });
    },
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["statutory", "rules"] }), toast("Draft rule created."), onClose()),
    onError: (e) => setError(e instanceof Error && e.message === "Parameters must be valid JSON" ? e.message : errorMessage(e, "Could not create the rule")),
  });
  return (
    <Dialog title="New statutory rule version" description="Enter only values confirmed from official sources. The draft must be approved by a compliance approver before payroll uses it." onClose={onClose} wide>
      <form className="space-y-4" onSubmit={(e) => (e.preventDefault(), save.mutate())}>
        {error && <Alert>{error}</Alert>}
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Kind" htmlFor="nr-kind">
            <Select id="nr-kind" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value as RuleKind, jurisdiction: ["pt", "lwf"].includes(e.target.value) ? "" : "IN" })}>
              {(Object.keys(KIND_LABEL) as RuleKind[]).map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
            </Select>
          </Field>
          <Field label="Jurisdiction" htmlFor="nr-j" hint="IN for national rules; a state code (e.g. KA) for PT and LWF.">
            <Input id="nr-j" required maxLength={5} value={form.jurisdiction} onChange={(e) => setForm({ ...form, jurisdiction: e.target.value.toUpperCase() })} />
          </Field>
          <Field label="Name" htmlFor="nr-name"><Input id="nr-name" required minLength={3} maxLength={150} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          {form.kind === "income_tax" ? (
            <Field label="Financial year" htmlFor="nr-fy" hint="e.g. 2026-27. Each year needs its own rule."><Input id="nr-fy" required pattern="20\d{2}-\d{2}" value={form.financial_year} onChange={(e) => setForm({ ...form, financial_year: e.target.value })} /></Field>
          ) : (
            <>
              <Field label="Effective from" htmlFor="nr-from"><Input id="nr-from" type="date" required value={form.effective_from} onChange={(e) => setForm({ ...form, effective_from: e.target.value })} /></Field>
              <Field label="Effective until (optional)" htmlFor="nr-until"><Input id="nr-until" type="date" value={form.effective_until} onChange={(e) => setForm({ ...form, effective_until: e.target.value })} /></Field>
            </>
          )}
        </div>
        <Field label="Parameters (JSON)" htmlFor="nr-params" hint="Validated strictly on save; unknown fields are refused.">
          <Textarea id="nr-params" rows={10} className="font-mono text-xs" value={form.params} onChange={(e) => setForm({ ...form, params: e.target.value })} />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Official source title" htmlFor="nr-st"><Input id="nr-st" maxLength={300} value={form.source_title} onChange={(e) => setForm({ ...form, source_title: e.target.value })} /></Field>
          <Field label="Official source URL (https)" htmlFor="nr-su"><Input id="nr-su" type="url" pattern="https://.*" value={form.source_url} onChange={(e) => setForm({ ...form, source_url: e.target.value })} /></Field>
        </div>
        <Field label="Points not yet confirmed (one per line)" htmlFor="nr-unc"><Textarea id="nr-unc" rows={3} value={form.unconfirmed} onChange={(e) => setForm({ ...form, unconfirmed: e.target.value })} /></Field>
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" loading={save.isPending}>Create draft</Button>
        </div>
      </form>
    </Dialog>
  );
}

function RuleRow({ rule }: { rule: StatutoryRule }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const [open, setOpen] = useState(false);
  const done = (msg: string) => () => (qc.invalidateQueries({ queryKey: ["statutory", "rules"] }), toast(msg));
  const fail = (e: unknown) => toast(errorMessage(e, "Could not update the rule"), "error");
  const submit = useMutation({ mutationFn: () => statutoryApi.submitRule(rule.id), onSuccess: done("Sent for compliance approval."), onError: fail });
  const decide = useMutation({
    mutationFn: (approve: boolean) => statutoryApi.decideRule(rule.id, approve, approve ? undefined : window.prompt("Reason for rejecting") ?? ""),
    onSuccess: done("Decision recorded."),
    onError: fail,
  });
  const retire = useMutation({ mutationFn: () => statutoryApi.endRule(rule.id, { retire: true }), onSuccess: done("Rule retired."), onError: fail });
  const st = RULE_STATUS[rule.status];
  return (
    <li className="py-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-slate-900">{rule.name}</span>
        <Badge tone="blue">{KIND_LABEL[rule.kind]} · {rule.jurisdiction_name}</Badge>
        <Badge tone={st.tone}>{st.label}</Badge>
        <span className="text-xs text-slate-500">
          {rule.financial_year ? `FY ${rule.financial_year}` : `${formatDate(rule.effective_from)} – ${rule.effective_until ? formatDate(rule.effective_until) : "open"}`}
        </span>
        <span className="ml-auto flex flex-wrap gap-2">
          <Button variant="ghost" onClick={() => setOpen(!open)}>{open ? "Hide" : "Details"}</Button>
          {can(Perm.COMPLIANCE_MANAGE) && (rule.status === "draft" || rule.status === "rejected") && <Button variant="secondary" loading={submit.isPending} onClick={() => submit.mutate()}>Submit for approval</Button>}
          {can(Perm.COMPLIANCE_APPROVE) && rule.status === "awaiting_approval" && (
            <>
              <Button loading={decide.isPending && decide.variables} onClick={() => decide.mutate(true)}>Approve</Button>
              <Button variant="ghost" onClick={() => decide.mutate(false)}>Reject</Button>
            </>
          )}
          {can(Perm.COMPLIANCE_APPROVE) && rule.status === "approved" && <Button variant="ghost" loading={retire.isPending} onClick={() => window.confirm("Retire this rule version? Refused if approved payroll used it.") && retire.mutate()}>Retire</Button>}
        </span>
      </div>
      {open && (
        <div className="mt-2 space-y-2 text-sm">
          {rule.decision_note && <p className="text-slate-600">Decision note: {rule.decision_note}</p>}
          <div>
            <p className="font-medium text-slate-700">Sources</p>
            {!rule.sources.length ? <p className="text-danger">No source recorded: it cannot be submitted.</p> : (
              <ul className="list-disc pl-5">{rule.sources.map((s) => <li key={s.url}><a className="text-brand-700 hover:underline" href={s.url} target="_blank" rel="noreferrer noopener">{s.title ?? s.description ?? s.url}</a>{s.verified_on ? ` (checked ${formatDate(s.verified_on)})` : ""}</li>)}</ul>
            )}
          </div>
          {rule.unconfirmed.length > 0 && (
            <div>
              <p className="font-medium text-warning">Not confirmed: review before approving</p>
              <ul className="list-disc pl-5 text-slate-600">{rule.unconfirmed.map((u) => <li key={u}>{u}</li>)}</ul>
            </div>
          )}
          <pre className="max-h-64 overflow-auto rounded-lg bg-slate-50 p-3 text-xs">{JSON.stringify(rule.params, null, 2)}</pre>
        </div>
      )}
    </li>
  );
}

export function ComplianceRules() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const [kind, setKind] = useState<RuleKind | "">("");
  const [creating, setCreating] = useState(false);
  const rules = useQuery({ queryKey: ["statutory", "rules", kind], queryFn: () => statutoryApi.rules(kind || undefined) });
  const templates = useQuery({ queryKey: ["statutory", "templates"], queryFn: statutoryApi.templates, enabled: can(Perm.COMPLIANCE_MANAGE) });
  const imp = useMutation({
    mutationFn: statutoryApi.importTemplate,
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["statutory", "rules"] }), toast("Imported as a draft. Review it and submit for approval.")),
    onError: (e) => toast(errorMessage(e, "Could not import"), "error"),
  });
  const taxRules = rules.data?.filter((r) => r.kind === "income_tax" && r.status === "approved") ?? [];
  return (
    <div className="space-y-6">
      <Alert tone="red">
        Statutory rules are data with official sources and four-eyes approval. Payroll uses only approved versions, and a qualified Indian payroll compliance specialist must approve production rules.
        {!taxRules.length && " No income-tax rule is approved: TDS cannot be calculated until one is approved for the financial year."}
      </Alert>
      <Card
        title="Rule versions"
        actions={
          <div className="flex gap-2">
            <Select aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value as RuleKind | "")}>
              <option value="">All kinds</option>
              {(Object.keys(KIND_LABEL) as RuleKind[]).map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
            </Select>
            {can(Perm.COMPLIANCE_MANAGE) && <Button onClick={() => setCreating(true)}>New rule version</Button>}
          </div>
        }
      >
        {rules.isLoading ? <TableSkeleton /> : rules.error ? <ErrorState error={rules.error} onRetry={() => rules.refetch()} /> : !rules.data?.length ? (
          <EmptyState title="No statutory rules yet" description="Import a verified template or enter a rule from official sources." />
        ) : (
          <ul className="divide-y divide-slate-100">{rules.data.map((r) => <RuleRow key={r.id} rule={r} />)}</ul>
        )}
      </Card>
      {can(Perm.COMPLIANCE_MANAGE) && templates.data && (
        <Card title="Verified templates">
          <p className="mb-3 text-sm text-slate-600">Only rules checked against official sources ship as templates. They import as drafts and still need approval.</p>
          <ul className="divide-y divide-slate-100 text-sm">
            {templates.data.map((t) => (
              <li key={t.key} className="flex flex-wrap items-center gap-2 py-2">
                <FileText className="size-4 text-slate-400" aria-hidden="true" />
                <span className="font-medium">{t.name}</span>
                <span className="text-xs text-slate-500">from {formatDate(t.effective_from)}{t.effective_until ? ` to ${formatDate(t.effective_until)}` : ""}</span>
                <Button className="ml-auto" variant="secondary" loading={imp.isPending && imp.variables === t.key} onClick={() => imp.mutate(t.key)}>Import as draft</Button>
              </li>
            ))}
          </ul>
        </Card>
      )}
      {creating && <NewRuleDialog onClose={() => setCreating(false)} />}
    </div>
  );
}

// --- Proof verification --------------------------------------------------------------------------

const PROOF_STATUS: Record<TaxProof["status"], { label: string; tone: "amber" | "green" | "red" }> = {
  pending: { label: "Waiting for verification", tone: "amber" },
  approved: { label: "Verified", tone: "green" },
  rejected: { label: "Rejected", tone: "red" },
};

export function ProofBadge({ status }: { status: TaxProof["status"] }) {
  return <Badge tone={PROOF_STATUS[status].tone}>{PROOF_STATUS[status].label}</Badge>;
}

export function ProofVerification() {
  const qc = useQueryClient();
  const [status, setStatus] = useState<"pending" | "approved" | "rejected">("pending");
  const proofs = useQuery({ queryKey: ["statutory", "proofs", status], queryFn: () => statutoryApi.proofs({ status }) });
  const review = useMutation({
    mutationFn: ({ id, approve }: { id: string; approve: boolean }) => statutoryApi.reviewProof(id, approve, approve ? undefined : window.prompt("Reason for rejecting (shown to the employee)") ?? ""),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["statutory", "proofs"] }), toast("Decision recorded.")),
    onError: (e) => toast(errorMessage(e, "Could not record the decision"), "error"),
  });
  return (
    <Card
      title="Investment proofs"
      actions={
        <Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value as typeof status)}>
          <option value="pending">Waiting</option>
          <option value="approved">Verified</option>
          <option value="rejected">Rejected</option>
        </Select>
      }
    >
      <p className="mb-3 text-xs text-slate-500">Open each document before deciding: a proof is never accepted because a file was uploaded. Opening a proof is recorded in the audit log.</p>
      {proofs.isLoading ? <TableSkeleton /> : !proofs.data?.length ? <EmptyState title="No proofs here" /> : (
        <ul className="divide-y divide-slate-100 text-sm">
          {proofs.data.map((p) => (
            <li key={p.id} className="flex flex-wrap items-center gap-2 py-2">
              <span className="font-medium">{p.item_label}</span>
              <span className="tabular-nums">₹{money(p.amount)}</span>
              <ProofBadge status={p.status} />
              {p.rejection_reason && <span className="text-xs text-danger">{p.rejection_reason}</span>}
              <span className="ml-auto flex gap-2">
                <Button variant="ghost" disabled={!p.file_ready} onClick={() => statutoryApi.proofFile(p.id, p.file_name ?? "proof").catch((e) => toast(errorMessage(e, "Could not open the file"), "error"))}>
                  {p.file_ready ? "Open document" : "Scanning…"}
                </Button>
                {p.status === "pending" && (
                  <>
                    <Button variant="secondary" disabled={!p.file_ready} onClick={() => review.mutate({ id: p.id, approve: true })}>Verify</Button>
                    <Button variant="ghost" onClick={() => review.mutate({ id: p.id, approve: false })}>Reject</Button>
                  </>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// --- Page ----------------------------------------------------------------------------------------

export function StatutoryPage() {
  const { can, canAny } = useAuth();
  const [params, setParams] = useSearchParams();
  const { periodId, picker, loading } = usePeriod();
  const tabs: TabItem[] = [
    ...(can(Perm.STATUTORY_READ) ? [{ id: "dashboard", label: "Dashboard" }, { id: "registers", label: "Registers" }, { id: "profiles", label: "Employee profiles" }, { id: "annual", label: "TDS annual" }] : []),
    ...(can(Perm.TAX_REVIEW) ? [{ id: "proofs", label: "Proof verification" }] : []),
    ...(canAny(Perm.STATUTORY_READ, Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_APPROVE) ? [{ id: "rules", label: "Compliance rules" }] : []),
  ];
  const active = tabs.find((t) => t.id === params.get("tab"))?.id ?? tabs[0]?.id ?? "rules";
  const needsPeriod = active === "dashboard" || active === "registers";
  return (
    <>
      <PageHeader
        title="Statutory compliance"
        description="PF, ESI, professional tax, LWF and TDS from approved payroll, with the rule versions they were calculated from."
        actions={needsPeriod ? picker : undefined}
      />
      <Tabs tabs={tabs} active={active} onChange={(id) => setParams({ tab: id }, { replace: true })} label="Statutory sections" />
      <TabPanel id={active}>
        <div className="mt-4">
          {needsPeriod && loading ? <LoadingState /> : needsPeriod && !periodId ? <EmptyState title="No pay periods yet" description="Create a pay period under Payroll first." /> : null}
          {active === "dashboard" && periodId && <StatutoryDashboard periodId={periodId} />}
          {active === "registers" && periodId && <Registers periodId={periodId} />}
          {active === "profiles" && <StatutoryProfiles />}
          {active === "annual" && <AnnualTds />}
          {active === "proofs" && <ProofVerification />}
          {active === "rules" && <ComplianceRules />}
        </div>
      </TabPanel>
    </>
  );
}

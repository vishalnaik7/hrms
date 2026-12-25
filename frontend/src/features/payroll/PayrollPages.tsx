import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Download, Plus, ShieldAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { rolesApi } from "@/api/endpoints";
import { payrollApi } from "@/api/time";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, TableSkeleton, TabPanel, Tabs, toast, type TabItem } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { ManagerPicker } from "@/features/employees/ManagerPicker";
import { ApprovalHistory, RUN_STATUS, StatusBadge, formatAmount } from "@/features/time/shared";
import type { EmployeeRef } from "@/types/api";
import type { PayComponent, PayrollPeriod, PayrollRun, PayrollSettings, RunItem } from "@/types/time";
import { formatDate, formatDateTime, todayIso } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const STATUTORY_EXPLAINER =
  "ConnectHiveCRM does not calculate statutory deductions (income tax, social security, provident fund and similar). " +
  "Payroll can be approved only after a payroll administrator declares, for the pay period, that these are calculated and filed outside the product.";

export const STATUTORY_BASES = [
  { id: "pf", label: "PF wages" },
  { id: "esi", label: "ESI wages" },
  { id: "pt", label: "Professional tax" },
  { id: "lwf", label: "LWF" },
  { id: "basic_da", label: "Basic + DA (HRA rule)" },
  { id: "hra", label: "HRA received" },
];

const STATUTORY_CALCULATED =
  "Statutory deductions (PF, ESI, professional tax, LWF and TDS) are calculated from the rule versions your compliance approver approved. " +
  "A missing rule is shown as an error or warning, never assumed. Filing with the authorities is done outside ConnectHiveCRM.";

function invalidator() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ["payroll"] });
}

// --- Runs and periods -------------------------------------------------------------------

function StatutoryDialog({ period, onClose }: { period: PayrollPeriod; onClose: () => void }) {
  const refresh = invalidator();
  const [note, setNote] = useState(period.statutory_note ?? "");
  const [confirm, setConfirm] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (external: boolean) => payrollApi.declareStatutory(period.id, external, note.trim()),
    onSuccess: (_d, external) => {
      refresh();
      toast(external ? "Declaration recorded in the audit log." : "Declaration withdrawn.");
      onClose();
    },
    onError: (err) => setError(errorMessage(err, "Could not save the declaration")),
  });
  return (
    <Dialog title={`Statutory deductions for ${period.name}`} description={STATUTORY_EXPLAINER} onClose={onClose} wide>
      <div className="space-y-4">
        {error && <Alert>{error}</Alert>}
        <Field label="How are statutory deductions handled for this period?" htmlFor="stat-note" required hint="Recorded with your name in the audit log.">
          <Textarea id="stat-note" rows={3} value={note} onChange={(e) => setNote(e.target.value)} maxLength={1000} placeholder="e.g. Tax and PF are calculated and filed by our accountants." />
        </Field>
        <label className="flex items-start gap-2 text-sm text-slate-700">
          <input type="checkbox" className="mt-0.5 size-4 rounded border-slate-300" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} />
          I confirm that statutory deductions for this period are calculated and filed outside ConnectHiveCRM, and that payslips will say so.
        </label>
        <div className="flex justify-end gap-3">
          {period.statutory_external && (
            <Button variant="secondary" onClick={() => save.mutate(false)} loading={save.isPending}>
              Withdraw declaration
            </Button>
          )}
          <Button onClick={() => save.mutate(true)} disabled={!confirm || note.trim().length < 10} loading={save.isPending}>
            Record declaration
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

function Runs() {
  const { can } = useAuth();
  const navigate = useNavigate();
  const refresh = invalidator();
  const [page, setPage] = useState(1);
  const [declaring, setDeclaring] = useState<PayrollPeriod | null>(null);
  const runs = useQuery({ queryKey: ["payroll", "runs", page], queryFn: () => payrollApi.runs(page), placeholderData: keepPreviousData });
  const periods = useQuery({ queryKey: ["payroll", "periods"], queryFn: payrollApi.periods });
  const settings = useQuery({ queryKey: ["payroll", "settings"], queryFn: payrollApi.settings });
  const calculated = settings.data?.statutory_mode === "calculated";
  const [year, month] = todayIso().split("-").map(Number) as [number, number];
  const [newMonth, setNewMonth] = useState(`${year}-${String(month).padStart(2, "0")}`);
  const createPeriod = useMutation({
    mutationFn: () => payrollApi.createPeriod(Number(newMonth.slice(0, 4)), Number(newMonth.slice(5, 7))),
    onSuccess: () => (refresh(), toast("Pay period created.")),
    onError: (err) => toast(errorMessage(err, "Could not create the period"), "error"),
  });
  const createRun = useMutation({
    mutationFn: payrollApi.createRun,
    onSuccess: (run) => {
      refresh();
      navigate(`/payroll/runs/${run.id}`);
    },
    onError: (err) => toast(errorMessage(err, "Could not start the run"), "error"),
  });
  return (
    <div className="space-y-6">
      {calculated ? (
        <Alert tone="green">
          <span className="flex items-start gap-2">
            <ShieldAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" /> {STATUTORY_CALCULATED} Bank transfers are not made by ConnectHiveCRM; payment outcomes are recorded manually.
          </span>
        </Alert>
      ) : (
        <Alert tone="red">
          <span className="flex items-start gap-2">
            <ShieldAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" /> {STATUTORY_EXPLAINER} Bank transfers are not made by ConnectHiveCRM; payment outcomes are recorded manually.
          </span>
        </Alert>
      )}
      <Card
        title="Pay periods"
        actions={
          can(Perm.PAYROLL_PROCESS) && (
            <form
              className="flex items-end gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                createPeriod.mutate();
              }}
            >
              <Field label="Month" htmlFor="pp-month">
                <Input id="pp-month" type="month" value={newMonth} onChange={(e) => setNewMonth(e.target.value)} />
              </Field>
              <Button type="submit" variant="secondary" loading={createPeriod.isPending}>
                Add period
              </Button>
            </form>
          )
        }
      >
        {periods.isLoading ? (
          <TableSkeleton />
        ) : !periods.data?.length ? (
          <EmptyState title="No pay periods" />
        ) : (
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50">
              <tr>
                <th scope="col" className={tableHeader}>Period</th>
                <th scope="col" className={tableHeader}>Pay date</th>
                <th scope="col" className={tableHeader}>Statutory deductions</th>
                <th scope="col" className={tableHeader}>Run</th>
                <th scope="col" className={tableHeader}><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {periods.data.map((p) => (
                <tr key={p.id}>
                  <td className="px-4 py-3 font-medium text-slate-900">{p.name}</td>
                  <td className="px-4 py-3">{formatDate(p.pay_date)}</td>
                  <td className="px-4 py-3">
                    {p.statutory_external ? <Badge tone="green">Declared external</Badge> : <Badge tone="amber">Not declared</Badge>}
                  </td>
                  <td className="px-4 py-3">
                    {p.run_id && p.run_status ? (
                      <Link to={`/payroll/runs/${p.run_id}`} className="hover:underline">
                        <StatusBadge map={RUN_STATUS} value={p.run_status} />
                      </Link>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className="px-4 py-3 text-right whitespace-nowrap">
                    {can(Perm.PAYROLL_CONFIGURE) && (
                      <Button variant="ghost" onClick={() => setDeclaring(p)}>
                        Statutory
                      </Button>
                    )}
                    {can(Perm.PAYROLL_PROCESS) && (!p.run_status || p.run_status === "cancelled" || p.run_status === "failed") && (
                      <Button variant="secondary" onClick={() => createRun.mutate(p.id)} loading={createRun.isPending}>
                        Start run
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <Card title="Payroll runs" className="overflow-hidden">
        {runs.isLoading ? (
          <TableSkeleton />
        ) : runs.error ? (
          <ErrorState error={runs.error} onRetry={() => runs.refetch()} />
        ) : !runs.data?.items.length ? (
          <EmptyState title="No payroll runs yet" />
        ) : (
          <>
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50">
                <tr>
                  <th scope="col" className={tableHeader}>Period</th>
                  <th scope="col" className={tableHeader}>Status</th>
                  <th scope="col" className={tableHeader}>Employees</th>
                  <th scope="col" className={tableHeader}>Net pay</th>
                  <th scope="col" className={tableHeader}>Created</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {runs.data.items.map((r) => (
                  <tr key={r.id}>
                    <td className="px-4 py-3">
                      <Link to={`/payroll/runs/${r.id}`} className="font-medium text-slate-900 hover:text-brand-800">
                        {r.period.name}
                      </Link>
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge map={RUN_STATUS} value={r.status} />
                    </td>
                    <td className="px-4 py-3 tabular-nums">{r.employee_count}</td>
                    <td className="px-4 py-3 tabular-nums">{formatAmount(r.total_net, r.currency)}</td>
                    <td className="px-4 py-3 text-xs text-slate-500">{formatDateTime(r.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <Pagination page={page} pages={runs.data.pages} total={runs.data.total} pageSize={25} onPageChange={setPage} />
          </>
        )}
      </Card>
      {declaring && <StatutoryDialog period={declaring} onClose={() => setDeclaring(null)} />}
    </div>
  );
}

// --- Salaries ---------------------------------------------------------------------------

function Salaries() {
  const { can } = useAuth();
  const refresh = invalidator();
  const [employee, setEmployee] = useState<EmployeeRef | null>(null);
  const components = useQuery({ queryKey: ["payroll", "components"], queryFn: payrollApi.components });
  const salaries = useQuery({ queryKey: ["payroll", "salaries", employee?.id], queryFn: () => payrollApi.salaries(employee!.id), enabled: !!employee });
  const [from, setFrom] = useState(todayIso());
  const [values, setValues] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");
  const active = components.data?.filter((c) => c.status === "active") ?? [];
  const save = useMutation({
    mutationFn: () =>
      payrollApi.createSalary({
        employee_id: employee!.id,
        effective_from: from,
        note: note || null,
        lines: active
          .filter((c) => values[c.id] !== undefined && values[c.id] !== "")
          .map((c) => (c.calculation === "fixed" ? { component_id: c.id, amount: values[c.id] } : { component_id: c.id, percent: values[c.id] })),
      }),
    onSuccess: () => {
      refresh();
      setValues({});
      toast("Salary configuration saved.");
    },
    onError: (err) => toast(errorMessage(err, "Could not save the salary"), "error"),
  });
  return (
    <div className="space-y-6">
      <Card title="Employee salary">
        <Field label="Employee" htmlFor="sal-emp">
          <ManagerPicker id="sal-emp" value={employee} onChange={setEmployee} />
        </Field>
      </Card>
      {employee && (
        <>
          <Card title={`Salary history: ${employee.full_name}`}>
            {salaries.isLoading ? (
              <TableSkeleton />
            ) : !salaries.data?.length ? (
              <EmptyState title="No salary configuration" description="Payroll reports an error for employees without one." />
            ) : (
              <ul className="space-y-3 text-sm">
                {salaries.data.map((s) => (
                  <li key={s.id} className="rounded-lg ring-1 ring-slate-200 p-3">
                    <p className="font-medium text-slate-900">
                      From {formatDate(s.effective_from)} · fixed earnings {formatAmount(s.monthly_fixed_earnings, s.currency)} per month
                      {s.used_in_approved_run && <Badge tone="gray">Used in approved payroll</Badge>}
                    </p>
                    <p className="text-slate-600">
                      {s.lines.map((l) => `${l.component.name}: ${l.amount ?? `${l.percent}%`}`).join(" · ")}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          {can(Perm.PAYROLL_CONFIGURE) && (
            <Card title="New salary configuration">
              {!active.length ? (
                <EmptyState title="Create pay components first" />
              ) : (
                <form
                  className="space-y-4"
                  onSubmit={(e) => {
                    e.preventDefault();
                    save.mutate();
                  }}
                >
                  <Field label="Effective from" htmlFor="sal-from" required hint="Cannot start inside an approved pay period.">
                    <Input id="sal-from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
                  </Field>
                  <div className="grid gap-4 sm:grid-cols-2">
                    {active.map((c) => (
                      <Field
                        key={c.id}
                        label={`${c.name} (${c.calculation === "fixed" ? "monthly amount" : "% " + (c.calculation === "percent_of_basic" ? "of basic" : "of gross")})`}
                        htmlFor={`sal-${c.id}`}
                        hint={c.is_statutory ? "Statutory: not calculated by ConnectHiveCRM; payroll will report an error." : c.default_percent ? `Default ${c.default_percent}%` : undefined}
                      >
                        <Input id={`sal-${c.id}`} type="number" step="0.01" min={0} value={values[c.id] ?? ""} onChange={(e) => setValues({ ...values, [c.id]: e.target.value })} />
                      </Field>
                    ))}
                  </div>
                  <Field label="Note" htmlFor="sal-note">
                    <Input id="sal-note" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} />
                  </Field>
                  <Button type="submit" loading={save.isPending}>
                    Save configuration
                  </Button>
                </form>
              )}
            </Card>
          )}
        </>
      )}
    </div>
  );
}

// --- Components and settings ------------------------------------------------------------

function ComponentDialog({ onClose }: { onClose: () => void }) {
  const refresh = invalidator();
  const [form, setForm] = useState<Omit<PayComponent, "id" | "status">>({
    name: "",
    code: "",
    kind: "earning",
    calculation: "fixed",
    default_percent: null,
    prorated: true,
    is_basic: false,
    is_statutory: false,
    taxable: true,
    display_order: 100,
    statutory_bases: [],
  });
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => payrollApi.createComponent(form),
    onSuccess: () => (refresh(), toast("Component created."), onClose()),
    onError: (err) => setError(errorMessage(err, "Could not create the component")),
  });
  return (
    <Dialog title="New pay component" onClose={onClose} wide>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        {error && <Alert>{error}</Alert>}
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" htmlFor="pc-name" required>
            <Input id="pc-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
          </Field>
          <Field label="Code" htmlFor="pc-code" required>
            <Input id="pc-code" value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, "") })} required maxLength={20} />
          </Field>
          <Field label="Kind" htmlFor="pc-kind">
            <Select id="pc-kind" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value as PayComponent["kind"] })}>
              <option value="earning">Earning</option>
              <option value="deduction">Deduction</option>
            </Select>
          </Field>
          <Field label="Calculation" htmlFor="pc-calc">
            <Select id="pc-calc" value={form.calculation} onChange={(e) => setForm({ ...form, calculation: e.target.value as PayComponent["calculation"] })}>
              <option value="fixed">Fixed monthly amount</option>
              <option value="percent_of_basic">Percentage of basic</option>
              <option value="percent_of_gross">Percentage of gross</option>
            </Select>
          </Field>
          {form.calculation !== "fixed" && (
            <Field label="Default percentage" htmlFor="pc-pct" required>
              <Input id="pc-pct" type="number" step="0.01" min={0} max={100} value={form.default_percent ?? ""} onChange={(e) => setForm({ ...form, default_percent: e.target.value || null })} />
            </Field>
          )}
        </div>
        <div className="space-y-2 text-sm text-slate-700">
          <label className="flex items-center gap-2">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={form.prorated} onChange={(e) => setForm({ ...form, prorated: e.target.checked })} />
            Reduced for unpaid days
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={form.is_basic} onChange={(e) => setForm({ ...form, is_basic: e.target.checked })} />
            This is the basic salary (base for percentages and the overtime hourly rate)
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={form.is_statutory} onChange={(e) => setForm({ ...form, is_statutory: e.target.checked })} />
            Statutory (tax, social security…): never calculated by ConnectHiveCRM and blocks approval while used
          </label>
        </div>
        {form.kind === "earning" && (
          <fieldset className="space-y-2 text-sm text-slate-700">
            <legend className="font-medium text-slate-900">Statutory wage bases (calculated statutory mode)</legend>
            <p className="text-xs text-slate-500">Which statutory wages this earning counts towards. Confirm the treatment with your compliance adviser.</p>
            <div className="flex flex-wrap gap-4">
              {STATUTORY_BASES.map((b) => (
                <label key={b.id} className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    className="size-4 rounded border-slate-300"
                    checked={form.statutory_bases?.includes(b.id) ?? false}
                    onChange={(e) =>
                      setForm({ ...form, statutory_bases: e.target.checked ? [...(form.statutory_bases ?? []), b.id] : (form.statutory_bases ?? []).filter((x) => x !== b.id) })
                    }
                  />
                  {b.label}
                </label>
              ))}
            </div>
            <label className="flex items-center gap-2">
              <input type="checkbox" className="size-4 rounded border-slate-300" checked={form.taxable} onChange={(e) => setForm({ ...form, taxable: e.target.checked })} />
              Taxable salary (counts for TDS)
            </label>
          </fieldset>
        )}
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Create
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function Components() {
  const { can } = useAuth();
  const components = useQuery({ queryKey: ["payroll", "components"], queryFn: payrollApi.components });
  const [creating, setCreating] = useState(false);
  return (
    <Card title="Pay components" actions={can(Perm.PAYROLL_CONFIGURE) && <Button onClick={() => setCreating(true)}><Plus className="size-4" aria-hidden="true" /> New component</Button>}>
      {components.isLoading ? (
        <TableSkeleton />
      ) : !components.data?.length ? (
        <EmptyState title="No pay components" description="Start with a basic salary component." />
      ) : (
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className="bg-slate-50">
            <tr>
              <th scope="col" className={tableHeader}>Component</th>
              <th scope="col" className={tableHeader}>Kind</th>
              <th scope="col" className={tableHeader}>Calculation</th>
              <th scope="col" className={tableHeader}>Flags</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {components.data.map((c) => (
              <tr key={c.id}>
                <td className="px-4 py-3 font-medium text-slate-900">
                  {c.name} <span className="text-xs text-slate-500">{c.code}</span>
                </td>
                <td className="px-4 py-3 capitalize">{c.kind}</td>
                <td className="px-4 py-3">{c.calculation === "fixed" ? "Fixed" : `${c.default_percent}% of ${c.calculation === "percent_of_basic" ? "basic" : "gross"}`}</td>
                <td className="px-4 py-3 space-x-1">
                  {c.is_basic && <Badge tone="indigo">Basic</Badge>}
                  {c.is_statutory && <Badge tone="red">Statutory: unsupported</Badge>}
                  {c.statutory_bases?.map((b) => <Badge key={b} tone="blue">{STATUTORY_BASES.find((x) => x.id === b)?.label ?? b}</Badge>)}
                  {!c.prorated && <Badge>Not prorated</Badge>}
                  {c.status === "inactive" && <Badge>Inactive</Badge>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {creating && <ComponentDialog onClose={() => setCreating(false)} />}
    </Card>
  );
}

function SettingsForm() {
  const { can } = useAuth();
  const refresh = invalidator();
  const settings = useQuery({ queryKey: ["payroll", "settings"], queryFn: payrollApi.settings });
  const [form, setForm] = useState<PayrollSettings | null>(null);
  useEffect(() => {
    if (settings.data && !form) setForm(settings.data);
  }, [settings.data, form]);
  const save = useMutation({
    mutationFn: () => {
      const { pay_frequency: _f, updated_at: _u, ...body } = form!;
      return payrollApi.saveSettings(body);
    },
    onSuccess: () => (refresh(), toast("Payroll settings saved.")),
    onError: (err) => toast(errorMessage(err, "Could not save settings"), "error"),
  });
  if (!form) return <LoadingState />;
  const disabled = !can(Perm.PAYROLL_CONFIGURE);
  return (
    <Card title="Payroll settings">
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <fieldset disabled={disabled} className="grid gap-4 sm:grid-cols-3">
          <Field label="Currency" htmlFor="ps-cur">
            <Input id="ps-cur" value={form.currency} maxLength={3} onChange={(e) => setForm({ ...form, currency: e.target.value.toUpperCase() })} />
          </Field>
          <Field label="Pay day" htmlFor="ps-day">
            <Input id="ps-day" type="number" min={1} max={31} value={form.pay_day} onChange={(e) => setForm({ ...form, pay_day: Number(e.target.value) })} />
          </Field>
          <Field label="Proration basis" htmlFor="ps-basis">
            <Select id="ps-basis" value={form.proration_basis} onChange={(e) => setForm({ ...form, proration_basis: e.target.value as PayrollSettings["proration_basis"] })}>
              <option value="calendar_days">Calendar days</option>
              <option value="working_days">Working days</option>
              <option value="fixed_days">Fixed days per month</option>
            </Select>
          </Field>
          {form.proration_basis === "fixed_days" && (
            <Field label="Days per month" htmlFor="ps-fixed">
              <Input id="ps-fixed" type="number" min={1} max={31} value={form.fixed_days ?? 30} onChange={(e) => setForm({ ...form, fixed_days: Number(e.target.value) })} />
            </Field>
          )}
          <Field label="Rounding" htmlFor="ps-round">
            <Select id="ps-round" value={form.rounding} onChange={(e) => setForm({ ...form, rounding: e.target.value as PayrollSettings["rounding"] })}>
              <option value="half_up">Half up</option>
              <option value="half_even">Half even (banker's)</option>
            </Select>
          </Field>
          <Field label="Standard monthly hours" htmlFor="ps-hours" hint="Basis of the overtime hourly rate.">
            <Input id="ps-hours" type="number" min={1} value={form.standard_monthly_hours} onChange={(e) => setForm({ ...form, standard_monthly_hours: Number(e.target.value) })} />
          </Field>
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={form.deduct_unpaid_absence} onChange={(e) => setForm({ ...form, deduct_unpaid_absence: e.target.checked })} />
            Deduct absences and unpaid leave
          </label>
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={form.pay_overtime} onChange={(e) => setForm({ ...form, pay_overtime: e.target.checked })} />
            Pay approved overtime
          </label>
        </fieldset>
        <fieldset disabled={disabled} className="space-y-3 rounded-lg border border-slate-200 p-4">
          <legend className="px-1 text-sm font-medium text-slate-900">Statutory deductions</legend>
          <Field label="How statutory deductions are handled" htmlFor="ps-stat" hint="Calculated mode uses only rule versions approved under Compliance. It cannot be switched while a run is open.">
            <Select id="ps-stat" value={form.statutory_mode ?? "external"} onChange={(e) => setForm({ ...form, statutory_mode: e.target.value as "external" | "calculated" })}>
              <option value="external">Handled outside ConnectHiveCRM (declared per period)</option>
              <option value="calculated">Calculated here (India: PF, ESI, PT, LWF, TDS)</option>
            </Select>
          </Field>
          {form.statutory_mode === "calculated" && (
            <div className="grid gap-4 sm:grid-cols-3">
              <Field label="Employer TAN" htmlFor="ps-tan"><Input id="ps-tan" maxLength={10} value={form.employer_tan ?? ""} onChange={(e) => setForm({ ...form, employer_tan: e.target.value.toUpperCase() || null })} /></Field>
              <Field label="Employer PAN" htmlFor="ps-pan"><Input id="ps-pan" maxLength={10} value={form.employer_pan ?? ""} onChange={(e) => setForm({ ...form, employer_pan: e.target.value.toUpperCase() || null })} /></Field>
              <Field label="PF establishment code" htmlFor="ps-pfc"><Input id="ps-pfc" maxLength={30} value={form.pf_establishment_code ?? ""} onChange={(e) => setForm({ ...form, pf_establishment_code: e.target.value.toUpperCase() || null })} /></Field>
              <Field label="ESI employer code" htmlFor="ps-esic"><Input id="ps-esic" maxLength={30} value={form.esi_employer_code ?? ""} onChange={(e) => setForm({ ...form, esi_employer_code: e.target.value.toUpperCase() || null })} /></Field>
              <Field label="Default work state" htmlFor="ps-state" hint="State code, e.g. MH. Used when neither the profile nor the location gives one.">
                <Input id="ps-state" maxLength={2} value={form.default_work_state ?? ""} onChange={(e) => setForm({ ...form, default_work_state: e.target.value.toUpperCase() || null })} />
              </Field>
            </div>
          )}
        </fieldset>
        <ApprovalStagesEditor disabled={disabled} stages={form.approval_stages ?? []} onChange={(approval_stages) => setForm({ ...form, approval_stages })} />
        {!disabled && (
          <Button type="submit" loading={save.isPending}>
            Save settings
          </Button>
        )}
      </form>
    </Card>
  );
}

export function PayrollPage() {
  const [params, setParams] = useSearchParams();
  const tabs: TabItem[] = [
    { id: "runs", label: "Runs & periods" },
    { id: "salaries", label: "Salaries" },
    { id: "components", label: "Components" },
    { id: "settings", label: "Settings" },
  ];
  const active = tabs.find((t) => t.id === params.get("tab"))?.id ?? "runs";
  return (
    <>
      <PageHeader title="Payroll" description="Deterministic calculations from your salary configurations, attendance, leave and approved overtime." />
      <Tabs tabs={tabs} active={active} onChange={(id) => setParams({ tab: id }, { replace: true })} label="Payroll sections" />
      <TabPanel id={active}>
        {active === "runs" && <Runs />}
        {active === "salaries" && <Salaries />}
        {active === "components" && <Components />}
        {active === "settings" && <SettingsForm />}
      </TabPanel>
    </>
  );
}

// --- Run detail -------------------------------------------------------------------------

function ItemDetail({ item, onClose }: { item: RunItem; onClose: () => void }) {
  const detail = useQuery({ queryKey: ["payroll", "item", item.id], queryFn: () => payrollApi.item(item.id) });
  const employer = detail.data?.employer_contributions ?? [];
  return (
    <Dialog title={`${item.employee.full_name} · ${item.employee.employee_code}`} onClose={onClose} wide>
      <div className="space-y-4 text-sm">
        {item.messages.map((m, i) => (
          <p key={i} className={m.level === "error" ? "text-danger" : "text-warning"}>
            <AlertTriangle className="mr-1 inline size-4" aria-hidden="true" /> {m.message}
          </p>
        ))}
        <p className="text-slate-600">
          {item.payable_days} payable of {item.period_days} days · {item.unpaid_days} unpaid · {item.overtime_minutes} overtime minutes
        </p>
        <table className="min-w-full text-sm">
          <tbody className="divide-y divide-slate-100">
            {item.lines.map((l) => (
              <tr key={l.code}>
                <td className="py-1.5">
                  {l.name} <span className="text-xs text-slate-500">{l.basis}</span>
                </td>
                <td className={`py-1.5 text-right tabular-nums ${l.kind === "deduction" ? "text-danger" : ""}`}>
                  {l.kind === "deduction" ? "−" : ""}
                  {formatAmount(l.amount, item.currency)}
                </td>
              </tr>
            ))}
            <tr className="font-semibold">
              <td className="py-1.5">Net pay</td>
              <td className="py-1.5 text-right tabular-nums">{formatAmount(item.net, item.currency)}</td>
            </tr>
          </tbody>
        </table>
        {employer.length > 0 && (
          <div>
            <h3 className="font-medium text-slate-900">Employer contributions</h3>
            <p className="text-xs text-slate-500">Paid by the company in addition to salary; not deducted from net pay.</p>
            <table className="mt-1 min-w-full text-sm">
              <tbody className="divide-y divide-slate-100">
                {employer.map((c) => (
                  <tr key={c.code}>
                    <td className="py-1.5">{c.name}</td>
                    <td className="py-1.5 text-right tabular-nums">{formatAmount(c.amount, item.currency)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <p className="font-mono text-xs break-all text-slate-400">Inputs hash {item.input_hash}</p>
      </div>
    </Dialog>
  );
}

function PaymentDialog({ run, onClose }: { run: PayrollRun; onClose: () => void }) {
  const refresh = invalidator();
  const [status, setStatus] = useState<"processing" | "paid" | "failed">("paid");
  const [reference, setReference] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => payrollApi.recordPayment(run.id, { status, reference: reference || null, note: note || null }),
    onSuccess: () => (refresh(), toast("Payment outcome recorded."), onClose()),
    onError: (err) => setError(errorMessage(err, "Could not record the payment")),
  });
  return (
    <Dialog title="Record payment outcome" description="Record what your bank or payment provider reports. ConnectHiveCRM does not transfer money." onClose={onClose}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        {error && <Alert>{error}</Alert>}
        <Field label="Outcome for all unpaid employees" htmlFor="pay-status">
          <Select id="pay-status" value={status} onChange={(e) => setStatus(e.target.value as typeof status)}>
            <option value="processing">Payment file sent (processing)</option>
            <option value="paid">Paid</option>
            <option value="failed">Failed</option>
          </Select>
        </Field>
        <Field label="Payment reference" htmlFor="pay-ref" required={status === "paid"}>
          <Input id="pay-ref" value={reference} onChange={(e) => setReference(e.target.value)} maxLength={120} />
        </Field>
        <Field label="Note" htmlFor="pay-note">
          <Input id="pay-note" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} />
        </Field>
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Record
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function PayrollRunPage() {
  const { id = "" } = useParams();
  const { can, user } = useAuth();
  const refresh = invalidator();
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [item, setItem] = useState<RunItem | null>(null);
  const [confirm, setConfirm] = useState<"approve" | "cancel" | null>(null);
  const [paying, setPaying] = useState(false);
  const run = useQuery({
    queryKey: ["payroll", "run", id],
    queryFn: () => payrollApi.run(id),
    refetchInterval: (q) => (q.state.data?.status === "processing" ? 3000 : false),
  });
  const items = useQuery({
    queryKey: ["payroll", "run", id, "items", status, page, run.data?.processed_count],
    queryFn: () => payrollApi.items(id, { status: status || undefined, page }),
    enabled: !!run.data && run.data.status !== "draft",
    placeholderData: keepPreviousData,
  });
  const act = useMutation({
    mutationFn: (action: "calculate" | "submit" | "approve" | "cancel") => payrollApi.action(id, action, { version: run.data?.version }),
    onSuccess: (r, action) => {
      refresh();
      setConfirm(null);
      toast(
        action === "approve" ? "Payroll approved and locked. Payslips issued." : action === "calculate" ? (r.status === "processing" ? "Calculation started in the background." : "Payroll calculated.") : action === "submit" ? "Submitted for approval." : "Run cancelled.",
      );
    },
    onError: (err) => {
      setConfirm(null);
      toast(errorMessage(err, "The action failed"), "error");
    },
  });
  if (run.isLoading) return <LoadingState />;
  if (run.error || !run.data) return <ErrorState error={run.error} onRetry={() => run.refetch()} />;
  const r = run.data;
  const editable = ["draft", "needs_review", "pending_approval"].includes(r.status);
  const iProcessed = r.processed_by?.id === user?.id || r.submitted_by?.id === user?.id;
  return (
    <>
      <PageHeader
        title={`Payroll: ${r.period.name}`}
        description={
          <span className="flex items-center gap-2">
            <StatusBadge map={RUN_STATUS} value={r.status} /> {r.currency} · calculation {r.calc_version}
            {r.locked_at && ` · locked ${formatDateTime(r.locked_at)}`}
          </span>
        }
        actions={
          <div className="flex flex-wrap gap-2">
            <Link to="/payroll" className="text-sm text-slate-600 hover:underline">
              ← All runs
            </Link>
            {r.status !== "draft" && (
              <Button variant="secondary" onClick={() => payrollApi.exportRun(r.id).catch((e) => toast(errorMessage(e, "Export failed"), "error"))}>
                <Download className="size-4" aria-hidden="true" /> CSV
              </Button>
            )}
            {can(Perm.PAYROLL_PROCESS) && editable && (
              <Button variant="secondary" onClick={() => act.mutate("calculate")} loading={act.isPending && act.variables === "calculate"}>
                {r.status === "draft" ? "Calculate" : "Recalculate"}
              </Button>
            )}
            {can(Perm.PAYROLL_PROCESS) && r.status === "needs_review" && r.error_count === 0 && (
              <Button variant="secondary" onClick={() => act.mutate("submit")}>
                Submit for approval
              </Button>
            )}
            {can(Perm.PAYROLL_APPROVE) && r.status === "pending_approval" && (
              <Button onClick={() => setConfirm("approve")} disabled={iProcessed || r.approval_blockers.length > 0} title={iProcessed ? "Someone else must approve a run you calculated or submitted." : undefined}>
                {r.awaiting_stage ? `Approve: ${r.awaiting_stage}` : "Approve"}
              </Button>
            )}
            {can(Perm.PAYROLL_PROCESS) && ["approved", "payment_processing"].includes(r.status) && <Button onClick={() => setPaying(true)}>Record payment</Button>}
            {can(Perm.PAYROLL_PROCESS) && (editable || r.status === "failed") && (
              <Button variant="ghost" onClick={() => setConfirm("cancel")}>
                Cancel run
              </Button>
            )}
          </div>
        }
      />
      <div className="space-y-6">
        {r.status === "processing" && (
          <Alert tone="green">
            Calculating… {r.processed_count} of {r.employee_count} employees.
          </Alert>
        )}
        {r.failure_reason && <Alert>{r.failure_reason}</Alert>}
        {r.status === "pending_approval" && r.approval_blockers.length > 0 && (
          <Alert>
            <p className="font-medium">Approval is blocked:</p>
            <ul className="list-disc pl-5">
              {r.approval_blockers.map((b) => (
                <li key={b}>{b}</li>
              ))}
            </ul>
          </Alert>
        )}
        {r.statutory_mode === "external" && (
          <Alert tone="green">Statutory deductions were declared as calculated and filed outside ConnectHiveCRM for this period. Payslips say so.</Alert>
        )}
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatTile label="Employees" value={r.employee_count} hint={`${r.error_count} errors · ${r.warning_count} warnings`} />
          <StatTile label="Gross" value={formatAmount(r.total_gross, r.currency)} />
          <StatTile label="Deductions" value={formatAmount(r.total_deductions, r.currency)} />
          <StatTile label="Net pay" value={formatAmount(r.total_net, r.currency)} hint={r.paid_at ? `Paid ${formatDate(r.paid_at)}` : "Not recorded as paid"} />
        </div>
        {r.status !== "draft" && (
          <Card title="Employees" className="overflow-hidden">
            <div className="mb-4">
              <Field label="Show" htmlFor="items-status">
                <Select id="items-status" value={status} onChange={(e) => (setStatus(e.target.value), setPage(1))}>
                  <option value="">All</option>
                  <option value="error">Errors</option>
                  <option value="warning">Warnings</option>
                  <option value="ok">OK</option>
                </Select>
              </Field>
            </div>
            {items.isLoading ? (
              <TableSkeleton />
            ) : !items.data?.items.length ? (
              <EmptyState title="No employees in this view" />
            ) : (
              <>
                <div className="overflow-x-auto">
                  <table className="min-w-full divide-y divide-slate-200 text-sm">
                    <thead className="bg-slate-50">
                      <tr>
                        <th scope="col" className={tableHeader}>Employee</th>
                        <th scope="col" className={tableHeader}>Check</th>
                        <th scope="col" className={tableHeader}>Payable days</th>
                        <th scope="col" className={tableHeader}>Gross</th>
                        <th scope="col" className={tableHeader}>Net</th>
                        <th scope="col" className={tableHeader}>Payment</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {items.data.items.map((i) => (
                        <tr key={i.id}>
                          <td className="px-4 py-3">
                            <button type="button" className="font-medium text-slate-900 hover:text-brand-800" onClick={() => setItem(i)}>
                              {i.employee.full_name}
                            </button>
                            <p className="text-xs text-slate-500">{i.employee.employee_code}</p>
                          </td>
                          <td className="px-4 py-3">
                            <Badge tone={i.status === "ok" ? "green" : i.status === "warning" ? "amber" : "red"}>{i.status === "ok" ? "OK" : i.status === "warning" ? "Warning" : "Error"}</Badge>
                            {i.messages[0] && <p className="max-w-xs truncate text-xs text-slate-500" title={i.messages[0].message}>{i.messages[0].message}</p>}
                          </td>
                          <td className="px-4 py-3 tabular-nums">
                            {i.payable_days} / {i.period_days}
                          </td>
                          <td className="px-4 py-3 tabular-nums">{formatAmount(i.gross, i.currency)}</td>
                          <td className="px-4 py-3 font-medium tabular-nums">{formatAmount(i.net, i.currency)}</td>
                          <td className="px-4 py-3 capitalize">{i.payment_status}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <Pagination page={page} pages={items.data.pages} total={items.data.total} pageSize={50} onPageChange={setPage} />
              </>
            )}
          </Card>
        )}
        {!!r.stage_approvals?.length && (
          <Card title="Approval stages">
            <ol className="space-y-1 text-sm">
              {r.stage_approvals.map((s) => (
                <li key={s.stage_index}><Badge tone="green">Approved</Badge> {s.stage_name} — {s.approved_by ?? "—"}, {formatDateTime(s.approved_at)}{s.comment && <span className="text-slate-500"> · {s.comment}</span>}</li>
              ))}
              {r.awaiting_stage && <li><Badge tone="amber">Waiting</Badge> {r.awaiting_stage}</li>}
            </ol>
          </Card>
        )}
        <Card title="Audit trail">
          <ApprovalHistory queryKey={["payroll", "run", id, "history", r.status]} load={() => payrollApi.history(id)} />
        </Card>
      </div>
      {item && <ItemDetail item={item} onClose={() => setItem(null)} />}
      {paying && <PaymentDialog run={r} onClose={() => setPaying(false)} />}
      {confirm === "approve" && (
        <ConfirmDialog title={`Approve payroll for ${r.period.name}?`} confirmLabel={r.awaiting_stage && (r.stage_approvals?.length ?? 0) + 1 < (r.stages_total ?? 0) ? `Approve "${r.awaiting_stage}"` : "Approve and lock"} tone="primary" busy={act.isPending} onConfirm={() => act.mutate("approve")} onCancel={() => setConfirm(null)}>
          {r.awaiting_stage && (r.stage_approvals?.length ?? 0) + 1 < (r.stages_total ?? 0)
            ? `This records the "${r.awaiting_stage}" approval. The run stays open until the last stage is approved by a different person.`
            : "Approved payroll is locked: figures cannot be edited, only corrected by adjustments in a later period. Payslips are issued to employees. Approval does not pay anyone."}
        </ConfirmDialog>
      )}
      {confirm === "cancel" && (
        <ConfirmDialog title="Cancel this run?" confirmLabel="Cancel run" busy={act.isPending} onConfirm={() => act.mutate("cancel")} onCancel={() => setConfirm(null)}>
          A new run can then be started for the period.
        </ConfirmDialog>
      )}
    </>
  );
}

/** Optional sequential approval stages: each stage names the company roles that approve it. */
function ApprovalStagesEditor({ stages, onChange, disabled }: { stages: { name: string; role_ids: number[] }[]; onChange: (s: { name: string; role_ids: number[] }[]) => void; disabled: boolean }) {
  const roles = useQuery({ queryKey: ["roles", "list"], queryFn: rolesApi.list, retry: false });
  return (
    <fieldset disabled={disabled} className="space-y-3 border-t border-slate-100 pt-4">
      <legend className="text-sm font-medium text-slate-900">Approval stages</legend>
      <p className="text-xs text-slate-500">Without stages, one person with payroll approval approves a run. With stages, each stage is approved in order by a different person holding one of its roles; the run is locked only after the last one. Roles must hold the payroll approval permission.</p>
      {roles.error && <Alert>Roles could not be loaded; ask a company administrator to configure stages.</Alert>}
      {stages.map((s, i) => (
        <div key={i} className="grid gap-2 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
          <Field label={`Stage ${i + 1} name`} htmlFor={`stage-${i}-name`}><Input id={`stage-${i}-name`} maxLength={60} value={s.name} onChange={(e) => onChange(stages.map((x, k) => (k === i ? { ...x, name: e.target.value } : x)))} /></Field>
          <Field label="Roles" htmlFor={`stage-${i}-roles`}>
            <Select id={`stage-${i}-roles`} multiple className="min-h-16" value={s.role_ids.map(String)} onChange={(e) => onChange(stages.map((x, k) => (k === i ? { ...x, role_ids: Array.from(e.target.selectedOptions).map((o) => Number(o.value)) } : x)))}>
              {roles.data?.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
            </Select>
          </Field>
          <Button variant="ghost" onClick={() => onChange(stages.filter((_, k) => k !== i))}>Remove</Button>
        </div>
      ))}
      {stages.length < 3 && <Button variant="secondary" onClick={() => onChange([...stages, { name: "", role_ids: [] }])}>Add stage</Button>}
    </fieldset>
  );
}

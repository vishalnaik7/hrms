import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router";

import { orgApi } from "@/api/endpoints";
import { attendanceApi, calendarsApi, leaveApi, shiftsApi, type LeavePolicyBody } from "@/api/time";
import { ConfirmDialog, TableSkeleton, TabPanel, Tabs, toast, type TabItem } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, PageHeader, Select } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { ManagerPicker } from "@/features/employees/ManagerPicker";
import { WEEKDAYS, WeekdayPicker, formatMinutes } from "@/features/time/shared";
import type { EmployeeRef } from "@/types/api";
import type { AttendancePolicy, LeaveType, WorkCalendar } from "@/types/time";
import { formatDate, todayIso } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const days = (list: number[]) => (list.length ? list.map((d) => WEEKDAYS[d - 1]?.label).join(", ") : "Calendar's work week");

function useSave<T>(fn: () => Promise<T>, message: string, keys: string[], onDone?: () => void) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      keys.forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
      toast(message);
      onDone?.();
    },
    onError: (err) => toast(errorMessage(err, "Could not save"), "error"),
  });
}

// --- Leave types ------------------------------------------------------------------------

const EMPTY_POLICY: LeavePolicyBody = {
  effective_from: `${new Date().getFullYear()}-01-01`,
  annual_entitlement: "12",
  accrual_frequency: "annual",
  accrual_basis: "leave_year",
  proration: "joining_month",
  max_balance: null,
  carry_forward_max: "0",
  carry_forward_expiry_months: null,
  max_consecutive_days: null,
  min_notice_days: 0,
  allow_negative_balance: false,
  employment_types: [],
  available_during_probation: true,
  count_non_working_days: false,
};

function PolicyFields({ value, onChange }: { value: LeavePolicyBody; onChange: (v: LeavePolicyBody) => void }) {
  const set = <K extends keyof LeavePolicyBody>(k: K, v: LeavePolicyBody[K]) => onChange({ ...value, [k]: v });
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <Field label="Effective from" htmlFor="pol-from" required>
        <Input id="pol-from" type="date" value={value.effective_from} onChange={(e) => set("effective_from", e.target.value)} />
      </Field>
      <Field label="Days per year" htmlFor="pol-ent">
        <Input id="pol-ent" type="number" step="0.5" min={0} value={value.annual_entitlement} onChange={(e) => set("annual_entitlement", e.target.value)} />
      </Field>
      <Field label="Accrual" htmlFor="pol-acc">
        <Select id="pol-acc" value={value.accrual_frequency} onChange={(e) => set("accrual_frequency", e.target.value as LeavePolicyBody["accrual_frequency"])}>
          <option value="annual">At the start of the year (prorated for joiners)</option>
          <option value="quarterly">Quarterly</option>
          <option value="monthly">Monthly</option>
          <option value="none">No accrual (balance adjusted manually)</option>
        </Select>
      </Field>
      <Field label="Accrual year" htmlFor="pol-basis" hint="Per leave year, or per year of service from the joining date">
        <Select id="pol-basis" value={value.accrual_basis} onChange={(e) => set("accrual_basis", e.target.value as LeavePolicyBody["accrual_basis"])}>
          <option value="leave_year">Leave year</option>
          <option value="joining_date">Joining-date anniversary</option>
        </Select>
      </Field>
      <Field label="Proration for joiners" htmlFor="pol-pro">
        <Select id="pol-pro" value={value.proration} onChange={(e) => set("proration", e.target.value as LeavePolicyBody["proration"])}>
          <option value="joining_month">From the joining month</option>
          <option value="days">By days remaining</option>
          <option value="none">No proration</option>
        </Select>
      </Field>
      <Field label="Maximum balance (days)" htmlFor="pol-cap" hint="Empty: no cap. Credits stop at the cap and are recorded as capped">
        <Input id="pol-cap" type="number" step="0.5" min={0.5} max={999} value={value.max_balance ?? ""} onChange={(e) => set("max_balance", e.target.value || null)} />
      </Field>
      <Field label="Carry forward up to (days)" htmlFor="pol-cf">
        <Input id="pol-cf" type="number" step="0.5" min={0} value={value.carry_forward_max} onChange={(e) => set("carry_forward_max", e.target.value)} />
      </Field>
      <Field label="Carried days expire after (months)" htmlFor="pol-cfx" hint="Empty: never">
        <Input id="pol-cfx" type="number" min={1} max={24} value={value.carry_forward_expiry_months ?? ""} onChange={(e) => set("carry_forward_expiry_months", e.target.value ? Number(e.target.value) : null)} />
      </Field>
      <Field label="Maximum consecutive days" htmlFor="pol-max" hint="Empty: no limit">
        <Input id="pol-max" type="number" step="0.5" min={0.5} value={value.max_consecutive_days ?? ""} onChange={(e) => set("max_consecutive_days", e.target.value || null)} />
      </Field>
      <Field label="Notice (days)" htmlFor="pol-notice">
        <Input id="pol-notice" type="number" min={0} value={value.min_notice_days} onChange={(e) => set("min_notice_days", Number(e.target.value))} />
      </Field>
      <div className="space-y-2 pt-6 text-sm text-slate-700">
        {(
          [
            ["allow_negative_balance", "Allow a negative balance"],
            ["available_during_probation", "Available during probation"],
            ["count_non_working_days", "Count weekly offs and holidays inside a request"],
          ] as const
        ).map(([k, label]) => (
          <label key={k} className="flex items-center gap-2">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={value[k]} onChange={(e) => set(k, e.target.checked)} />
            {label}
          </label>
        ))}
      </div>
    </div>
  );
}

function LeaveTypeDialog({ onClose }: { onClose: () => void }) {
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [paid, setPaid] = useState(true);
  const [halfDay, setHalfDay] = useState(true);
  const [policy, setPolicy] = useState(EMPTY_POLICY);
  const save = useSave(() => leaveApi.createType({ name, code, is_paid: paid, allow_half_day: halfDay }, policy), "Leave type created.", ["leave"], onClose);
  return (
    <Dialog title="New leave type" onClose={onClose} wide>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" htmlFor="lt-name" required>
            <Input id="lt-name" value={name} onChange={(e) => setName(e.target.value)} required maxLength={100} />
          </Field>
          <Field label="Code" htmlFor="lt-code" required>
            <Input id="lt-code" value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} required maxLength={20} pattern="[A-Za-z0-9_\-]+" />
          </Field>
        </div>
        <div className="flex gap-6 text-sm text-slate-700">
          <label className="flex items-center gap-2">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={paid} onChange={(e) => setPaid(e.target.checked)} /> Paid leave
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={halfDay} onChange={(e) => setHalfDay(e.target.checked)} /> Half days allowed
          </label>
        </div>
        <h3 className="text-sm font-semibold text-slate-900">Policy</h3>
        <PolicyFields value={policy} onChange={setPolicy} />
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

function PolicyVersionDialog({ type, onClose }: { type: LeaveType; onClose: () => void }) {
  const history = useQuery({ queryKey: ["leave", "policies", type.id], queryFn: () => leaveApi.policies(type.id) });
  const [policy, setPolicy] = useState<LeavePolicyBody>(() => {
    const { id: _id, leave_type_id: _t, created_at: _c, ...current } = type.current_policy ?? { ...EMPTY_POLICY, id: "", leave_type_id: "", created_at: "" };
    return { ...current, effective_from: todayIso() };
  });
  const save = useSave(() => leaveApi.addPolicy(type.id, policy), "New policy version saved.", ["leave"], onClose);
  return (
    <Dialog title={`${type.name}: policy`} description="Policy versions are kept as history. A new version applies to requests starting on or after its date." onClose={onClose} wide>
      {!!history.data?.length && (
        <ul className="mb-4 space-y-1 text-sm text-slate-600">
          {history.data.map((p) => (
            <li key={p.id}>
              From {formatDate(p.effective_from)}: {p.annual_entitlement} days/year, {p.accrual_frequency}, carry forward {p.carry_forward_max}
            </li>
          ))}
        </ul>
      )}
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <PolicyFields value={policy} onChange={setPolicy} />
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Close
          </Button>
          <Button type="submit" loading={save.isPending}>
            Save new version
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function AdjustDialog({ types, onClose }: { types: LeaveType[]; onClose: () => void }) {
  const [employee, setEmployee] = useState<EmployeeRef | null>(null);
  const [typeId, setTypeId] = useState(types[0]?.id ?? "");
  const [kind, setKind] = useState<"opening" | "adjustment">("adjustment");
  const [daysValue, setDays] = useState("");
  const [date, setDate] = useState(todayIso());
  const [note, setNote] = useState("");
  const ledger = useQuery({ queryKey: ["leave", "ledger", employee?.id, typeId], queryFn: () => leaveApi.ledger(employee!.id, typeId), enabled: !!employee && !!typeId });
  const save = useSave(
    () => leaveApi.adjust({ employee_id: employee!.id, leave_type_id: typeId, kind, days: daysValue, effective_date: date, note }),
    "Balance adjusted.",
    ["leave"],
  );
  return (
    <Dialog title="Adjust a leave balance" description="Adjustments are added to the ledger; nothing is overwritten." onClose={onClose} wide>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (employee) save.mutate();
        }}
      >
        <Field label="Employee" htmlFor="adj-emp" required>
          <ManagerPicker id="adj-emp" value={employee} onChange={setEmployee} />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Leave type" htmlFor="adj-type">
            <Select id="adj-type" value={typeId} onChange={(e) => setTypeId(e.target.value)}>
              {types.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Kind" htmlFor="adj-kind">
            <Select id="adj-kind" value={kind} onChange={(e) => setKind(e.target.value as "opening" | "adjustment")}>
              <option value="adjustment">Adjustment</option>
              <option value="opening">Opening balance</option>
            </Select>
          </Field>
          <Field label="Days (negative to deduct)" htmlFor="adj-days" required>
            <Input id="adj-days" type="number" step="0.5" value={daysValue} onChange={(e) => setDays(e.target.value)} required />
          </Field>
          <Field label="Effective date" htmlFor="adj-date" required>
            <Input id="adj-date" type="date" value={date} onChange={(e) => setDate(e.target.value)} required />
          </Field>
        </div>
        <Field label="Note" htmlFor="adj-note" required>
          <Input id="adj-note" value={note} onChange={(e) => setNote(e.target.value)} minLength={3} required maxLength={500} />
        </Field>
        {!!ledger.data?.length && (
          <div className="max-h-48 overflow-y-auto rounded-lg bg-slate-50 p-3 text-xs">
            <p className="mb-1 font-semibold text-slate-700">Ledger</p>
            {ledger.data.map((l) => (
              <p key={l.id} className="text-slate-600">
                {formatDate(l.effective_date)} · {l.kind.replace("_", " ")} · <span className="tabular-nums">{l.days}</span> {l.note && `· ${l.note}`}
              </p>
            ))}
          </div>
        )}
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Close
          </Button>
          <Button type="submit" loading={save.isPending} disabled={!employee}>
            Add to ledger
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function LeaveTypes() {
  const types = useQuery({ queryKey: ["leave", "types", "all"], queryFn: () => leaveApi.types(true) });
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<LeaveType | null>(null);
  const [adjusting, setAdjusting] = useState(false);
  const qc = useQueryClient();
  const setStatus = useMutation({
    mutationFn: ({ id, status }: { id: string; status: "active" | "inactive" }) => leaveApi.updateType(id, { status }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["leave"] }),
  });
  return (
    <Card
      title="Leave types"
      actions={
        <div className="flex gap-2">
          <Button variant="secondary" onClick={() => setAdjusting(true)} disabled={!types.data?.length}>
            Adjust balance
          </Button>
          <Button onClick={() => setCreating(true)}>
            <Plus className="size-4" aria-hidden="true" /> New leave type
          </Button>
        </div>
      }
    >
      {types.isLoading ? (
        <TableSkeleton />
      ) : types.error ? (
        <ErrorState error={types.error} onRetry={() => types.refetch()} />
      ) : !types.data?.length ? (
        <EmptyState title="No leave types" description="Create leave types such as annual, sick or unpaid leave." />
      ) : (
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className="bg-slate-50">
            <tr>
              <th scope="col" className={tableHeader}>Type</th>
              <th scope="col" className={tableHeader}>Current policy</th>
              <th scope="col" className={tableHeader}>Status</th>
              <th scope="col" className={tableHeader}><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {types.data.map((t) => (
              <tr key={t.id}>
                <td className="px-4 py-3">
                  <span className="font-medium text-slate-900">{t.name}</span> <span className="text-xs text-slate-500">{t.code}</span>
                  {!t.is_paid && <Badge>Unpaid</Badge>}
                </td>
                <td className="px-4 py-3 text-slate-600">
                  {t.current_policy
                    ? `${t.current_policy.annual_entitlement} days/year · ${t.current_policy.accrual_frequency} · since ${formatDate(t.current_policy.effective_from)}`
                    : "No policy in force"}
                </td>
                <td className="px-4 py-3">
                  <Badge tone={t.status === "active" ? "green" : "gray"}>{t.status === "active" ? "Active" : "Inactive"}</Badge>
                </td>
                <td className="px-4 py-3 text-right whitespace-nowrap">
                  <Button variant="ghost" onClick={() => setEditing(t)}>
                    Policy
                  </Button>
                  <Button variant="ghost" onClick={() => setStatus.mutate({ id: t.id, status: t.status === "active" ? "inactive" : "active" })}>
                    {t.status === "active" ? "Deactivate" : "Activate"}
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {creating && <LeaveTypeDialog onClose={() => setCreating(false)} />}
      {editing && <PolicyVersionDialog type={editing} onClose={() => setEditing(null)} />}
      {adjusting && types.data && <AdjustDialog types={types.data} onClose={() => setAdjusting(false)} />}
    </Card>
  );
}

// --- Shifts -----------------------------------------------------------------------------

function ShiftDialog({ onClose }: { onClose: () => void }) {
  const [form, setForm] = useState({ name: "", code: "", start_time: "09:00", end_time: "18:00", break_minutes: 60, days_of_week: [] as number[], grace_minutes: "" });
  const save = useSave(
    () => shiftsApi.create({ ...form, grace_minutes: form.grace_minutes === "" ? null : Number(form.grace_minutes) }),
    "Shift created.",
    ["shifts"],
    onClose,
  );
  const overnight = form.end_time <= form.start_time;
  return (
    <Dialog title="New shift" onClose={onClose} wide>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" htmlFor="sh-name" required>
            <Input id="sh-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
          </Field>
          <Field label="Code" htmlFor="sh-code" required>
            <Input id="sh-code" value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value.toUpperCase() })} required pattern="[A-Za-z0-9_\-]+" maxLength={20} />
          </Field>
          <Field label="Starts" htmlFor="sh-start" required>
            <Input id="sh-start" type="time" value={form.start_time} onChange={(e) => setForm({ ...form, start_time: e.target.value })} required />
          </Field>
          <Field label="Ends" htmlFor="sh-end" required hint={overnight ? "Ends the next day (overnight shift)." : undefined}>
            <Input id="sh-end" type="time" value={form.end_time} onChange={(e) => setForm({ ...form, end_time: e.target.value })} required />
          </Field>
          <Field label="Unpaid break (minutes)" htmlFor="sh-break">
            <Input id="sh-break" type="number" min={0} value={form.break_minutes} onChange={(e) => setForm({ ...form, break_minutes: Number(e.target.value) })} />
          </Field>
          <Field label="Grace minutes" htmlFor="sh-grace" hint="Empty: use the attendance policy">
            <Input id="sh-grace" type="number" min={0} max={240} value={form.grace_minutes} onChange={(e) => setForm({ ...form, grace_minutes: e.target.value })} />
          </Field>
        </div>
        <Field label="Days worked" htmlFor="sh-days-1" hint="None selected: the employee's work calendar decides.">
          <WeekdayPicker idPrefix="sh-days" value={form.days_of_week} onChange={(v) => setForm({ ...form, days_of_week: v })} />
        </Field>
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Create shift
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function AssignShiftDialog({ onClose }: { onClose: () => void }) {
  const shifts = useQuery({ queryKey: ["shifts"], queryFn: () => shiftsApi.list() });
  const teams = useQuery({ queryKey: ["org", "teams"], queryFn: () => orgApi.teams({ status: "active" }) });
  const [target, setTarget] = useState<"employee" | "team">("employee");
  const [employee, setEmployee] = useState<EmployeeRef | null>(null);
  const [teamId, setTeamId] = useState("");
  const [shiftId, setShiftId] = useState("");
  const [from, setFrom] = useState(todayIso());
  const [to, setTo] = useState("");
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!shiftId && shifts.data?.[0]) setShiftId(shifts.data[0].id);
  }, [shifts.data, shiftId]);
  const qc = useQueryClient();
  const save = useMutation({
    mutationFn: () =>
      shiftsApi.assign({
        shift_template_id: shiftId,
        employee_id: target === "employee" ? employee?.id : null,
        team_id: target === "team" ? teamId : null,
        effective_from: from,
        effective_to: to || null,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["shifts"] });
      toast("Shift assigned.");
      onClose();
    },
    onError: (err) => setError(errorMessage(err, "Could not assign the shift")),
  });
  return (
    <Dialog title="Assign a shift" description="Employee assignments take precedence over team assignments. Overlapping dates are refused." onClose={onClose} wide>
      <form
        className="space-y-4"
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          setError(null);
          save.mutate();
        }}
      >
        {error && <Alert>{error}</Alert>}
        <Field label="Shift" htmlFor="as-shift" required>
          <Select id="as-shift" value={shiftId} onChange={(e) => setShiftId(e.target.value)}>
            {shifts.data?.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} ({s.start_time.slice(0, 5)}–{s.end_time.slice(0, 5)})
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Assign to" htmlFor="as-target">
          <Select id="as-target" value={target} onChange={(e) => setTarget(e.target.value as "employee" | "team")}>
            <option value="employee">An employee</option>
            <option value="team">A team</option>
          </Select>
        </Field>
        {target === "employee" ? (
          <Field label="Employee" htmlFor="as-emp" required>
            <ManagerPicker id="as-emp" value={employee} onChange={setEmployee} />
          </Field>
        ) : (
          <Field label="Team" htmlFor="as-team" required>
            <Select id="as-team" value={teamId} onChange={(e) => setTeamId(e.target.value)}>
              <option value="">Choose a team</option>
              {teams.data?.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </Select>
          </Field>
        )}
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="From" htmlFor="as-from" required>
            <Input id="as-from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} required />
          </Field>
          <Field label="To (optional)" htmlFor="as-to">
            <Input id="as-to" type="date" min={from} value={to} onChange={(e) => setTo(e.target.value)} />
          </Field>
        </div>
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending} disabled={target === "employee" ? !employee : !teamId}>
            Assign
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function Shifts() {
  const shifts = useQuery({ queryKey: ["shifts", "all"], queryFn: () => shiftsApi.list(true) });
  const assignments = useQuery({ queryKey: ["shifts", "assignments"], queryFn: () => shiftsApi.assignments({ active_on: todayIso() }) });
  const [creating, setCreating] = useState(false);
  const [assigning, setAssigning] = useState(false);
  const [ending, setEnding] = useState<string | null>(null);
  const qc = useQueryClient();
  const end = useMutation({
    mutationFn: (id: string) => shiftsApi.endAssignment(id, todayIso()),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["shifts"] });
      setEnding(null);
      toast("Assignment ended today.");
    },
  });
  return (
    <div className="space-y-6">
      <Card title="Shift templates" actions={<Button onClick={() => setCreating(true)}><Plus className="size-4" aria-hidden="true" /> New shift</Button>}>
        {shifts.isLoading ? (
          <TableSkeleton />
        ) : !shifts.data?.length ? (
          <EmptyState title="No shifts" description="Without shifts, the attendance policy's default schedule applies." />
        ) : (
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50">
              <tr>
                <th scope="col" className={tableHeader}>Shift</th>
                <th scope="col" className={tableHeader}>Hours</th>
                <th scope="col" className={tableHeader}>Days</th>
                <th scope="col" className={tableHeader}>Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {shifts.data.map((s) => (
                <tr key={s.id}>
                  <td className="px-4 py-3 font-medium text-slate-900">
                    {s.name} <span className="text-xs text-slate-500">{s.code}</span>
                  </td>
                  <td className="px-4 py-3 tabular-nums">
                    {s.start_time.slice(0, 5)}–{s.end_time.slice(0, 5)} {s.overnight && <Badge tone="indigo">Overnight</Badge>}
                    <p className="text-xs text-slate-500">
                      {formatMinutes(s.duration_minutes - s.break_minutes)} work · {s.break_minutes} min break
                    </p>
                  </td>
                  <td className="px-4 py-3 text-slate-600">{days(s.days_of_week)}</td>
                  <td className="px-4 py-3">
                    <Badge tone={s.status === "active" ? "green" : "gray"}>{s.status === "active" ? "Active" : "Inactive"}</Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <Card title="Assignments in force today" actions={<Button variant="secondary" onClick={() => setAssigning(true)} disabled={!shifts.data?.length}>Assign shift</Button>}>
        {!assignments.data?.length ? (
          <EmptyState title="No shift assignments" />
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {assignments.data.map((a) => (
              <li key={a.id} className="flex items-center justify-between py-2">
                <span>
                  <span className="font-medium text-slate-900">{a.employee?.full_name ?? `Team ${a.team?.name}`}</span> · {a.shift.name} · from {formatDate(a.effective_from)}
                  {a.effective_to && ` to ${formatDate(a.effective_to)}`}
                </span>
                <Button variant="ghost" onClick={() => setEnding(a.id)}>
                  End
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Card>
      {creating && <ShiftDialog onClose={() => setCreating(false)} />}
      {assigning && <AssignShiftDialog onClose={() => setAssigning(false)} />}
      {ending && (
        <ConfirmDialog title="End this assignment today?" confirmLabel="End assignment" tone="primary" busy={end.isPending} onConfirm={() => end.mutate(ending)} onCancel={() => setEnding(null)} />
      )}
    </div>
  );
}

// --- Calendars --------------------------------------------------------------------------

function CalendarCard({ calendar }: { calendar: WorkCalendar }) {
  const qc = useQueryClient();
  const year = new Date().getFullYear();
  const holidays = useQuery({ queryKey: ["calendars", calendar.id, "holidays", year], queryFn: () => calendarsApi.holidays(calendar.id, year) });
  const [date, setDate] = useState("");
  const [name, setName] = useState("");
  const add = useMutation({
    mutationFn: () => calendarsApi.addHoliday(calendar.id, { holiday_date: date, name }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["calendars"] });
      setDate("");
      setName("");
    },
    onError: (err) => toast(errorMessage(err, "Could not add the holiday"), "error"),
  });
  const remove = useMutation({ mutationFn: calendarsApi.removeHoliday, onSuccess: () => qc.invalidateQueries({ queryKey: ["calendars"] }) });
  const makeDefault = useMutation({ mutationFn: () => calendarsApi.update(calendar.id, { is_default: true }), onSuccess: () => qc.invalidateQueries({ queryKey: ["calendars"] }) });
  return (
    <Card
      title={
        <span className="flex items-center gap-2">
          {calendar.name} {calendar.is_default && <Badge tone="indigo">Default</Badge>}
        </span>
      }
      actions={!calendar.is_default && <Button variant="ghost" onClick={() => makeDefault.mutate()}>Make default</Button>}
    >
      <p className="mb-3 text-sm text-slate-600">Working days: {days(calendar.work_week)}</p>
      <h3 className="mb-2 text-sm font-semibold text-slate-900">Holidays in {year}</h3>
      <ul className="mb-3 space-y-1 text-sm">
        {holidays.data?.map((h) => (
          <li key={h.id} className="flex items-center justify-between">
            <span>
              {formatDate(h.holiday_date)} · {h.name}
            </span>
            <Button variant="ghost" onClick={() => remove.mutate(h.id)} aria-label={`Remove ${h.name}`}>
              <Trash2 className="size-4" aria-hidden="true" />
            </Button>
          </li>
        ))}
        {!holidays.data?.length && <li className="text-slate-500">No holidays yet.</li>}
      </ul>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (date && name.trim()) add.mutate();
        }}
      >
        <Field label="Date" htmlFor={`hd-date-${calendar.id}`}>
          <Input id={`hd-date-${calendar.id}`} type="date" value={date} onChange={(e) => setDate(e.target.value)} />
        </Field>
        <Field label="Holiday name" htmlFor={`hd-name-${calendar.id}`}>
          <Input id={`hd-name-${calendar.id}`} value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
        </Field>
        <Button type="submit" variant="secondary" loading={add.isPending}>
          Add holiday
        </Button>
      </form>
    </Card>
  );
}

function Calendars() {
  const calendars = useQuery({ queryKey: ["calendars"], queryFn: calendarsApi.list });
  const locations = useQuery({ queryKey: ["org", "locations"], queryFn: () => orgApi.locations({ status: "active" }) });
  const assignments = useQuery({ queryKey: ["calendars", "assignments"], queryFn: calendarsApi.assignments });
  const [name, setName] = useState("");
  const [week, setWeek] = useState([1, 2, 3, 4, 5]);
  const [locId, setLocId] = useState("");
  const [calId, setCalId] = useState("");
  const create = useSave(() => calendarsApi.create({ name, work_week: week, is_default: false }), "Calendar created.", ["calendars"], () => setName(""));
  const assign = useSave(() => calendarsApi.assign({ calendar_id: calId, location_id: locId, effective_from: todayIso() }), "Calendar assigned to the location.", ["calendars"]);
  return (
    <div className="space-y-6">
      {calendars.isLoading ? <TableSkeleton /> : calendars.data?.map((c) => <CalendarCard key={c.id} calendar={c} />)}
      <Card title="New calendar">
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim()) create.mutate();
          }}
        >
          <Field label="Name" htmlFor="cal-name" required>
            <Input id="cal-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={100} />
          </Field>
          <Field label="Working days" htmlFor="cal-week-1">
            <WeekdayPicker idPrefix="cal-week" value={week} onChange={setWeek} />
          </Field>
          <Button type="submit" loading={create.isPending}>
            Create calendar
          </Button>
        </form>
      </Card>
      {!!calendars.data?.length && (
        <Card title="Location calendars" >
          <p className="mb-3 text-sm text-slate-600">Employees use their location's calendar unless they have their own; otherwise the default calendar applies.</p>
          <ul className="mb-4 space-y-1 text-sm">
            {assignments.data?.map((a) => (
              <li key={a.id}>
                {a.location?.name ?? a.employee?.full_name} → {a.calendar.name} (from {formatDate(a.effective_from)})
              </li>
            ))}
          </ul>
          <form
            className="flex flex-wrap items-end gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (locId && calId) assign.mutate();
            }}
          >
            <Field label="Location" htmlFor="ca-loc">
              <Select id="ca-loc" value={locId} onChange={(e) => setLocId(e.target.value)}>
                <option value="">Choose</option>
                {locations.data?.map((l) => (
                  <option key={l.id} value={l.id}>
                    {l.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Calendar" htmlFor="ca-cal">
              <Select id="ca-cal" value={calId} onChange={(e) => setCalId(e.target.value)}>
                <option value="">Choose</option>
                {calendars.data.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Button type="submit" variant="secondary" loading={assign.isPending}>
              Assign from today
            </Button>
          </form>
        </Card>
      )}
    </div>
  );
}

// --- Attendance policy ------------------------------------------------------------------

function PolicyEditor() {
  const current = useQuery({ queryKey: ["attendance", "policy"], queryFn: attendanceApi.currentPolicy });
  const [form, setForm] = useState<AttendancePolicy | null>(null);
  useEffect(() => {
    if (current.data && !form) setForm({ ...current.data, effective_from: todayIso() });
  }, [current.data, form]);
  const save = useSave(
    () => {
      const { id: _i, is_default: _d, created_at: _c, ...body } = form!;
      return attendanceApi.savePolicy({ ...body, default_shift_start: body.default_shift_start.slice(0, 5), default_shift_end: body.default_shift_end.slice(0, 5) });
    },
    "Attendance policy saved. Days already calculated are not changed unless recalculated.",
    ["attendance"],
  );
  if (current.isLoading || !form) return <TableSkeleton />;
  if (current.error) return <ErrorState error={current.error} onRetry={() => current.refetch()} />;
  const num = (k: keyof AttendancePolicy, label: string, hint?: string) => (
    <Field label={label} htmlFor={`ap-${k}`} hint={hint}>
      <Input id={`ap-${k}`} type="number" min={0} value={String(form[k] ?? "")} onChange={(e) => setForm({ ...form, [k]: Number(e.target.value) })} />
    </Field>
  );
  return (
    <Card title="Attendance policy" actions={current.data?.is_default && <Badge>Built-in default</Badge>}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Effective from" htmlFor="ap-from" required hint="A new version; earlier versions stay as history.">
            <Input id="ap-from" type="date" value={form.effective_from} onChange={(e) => setForm({ ...form, effective_from: e.target.value })} />
          </Field>
          <Field label="Default start" htmlFor="ap-start">
            <Input id="ap-start" type="time" value={form.default_shift_start.slice(0, 5)} onChange={(e) => setForm({ ...form, default_shift_start: e.target.value })} />
          </Field>
          <Field label="Default end" htmlFor="ap-end">
            <Input id="ap-end" type="time" value={form.default_shift_end.slice(0, 5)} onChange={(e) => setForm({ ...form, default_shift_end: e.target.value })} />
          </Field>
          {num("default_break_minutes", "Default break (minutes)")}
          {num("grace_minutes", "Late after (grace minutes)")}
          {num("early_departure_grace_minutes", "Early departure grace (minutes)")}
          {num("half_day_minutes", "Half day from (worked minutes)")}
          {num("full_day_minutes", "Full day from (worked minutes)")}
          {num("auto_break_minutes", "Automatic break (minutes)", "Deducted from a single session longer than 6 hours.")}
          {num("overtime_threshold_minutes", "Overtime after (extra minutes)")}
          {num("overtime_daily_cap_minutes", "Overtime cap per day (minutes)")}
          <Field label="Overtime rate multiplier" htmlFor="ap-rate">
            <Input id="ap-rate" type="number" step="0.05" min={1} value={form.overtime_rate_multiplier} onChange={(e) => setForm({ ...form, overtime_rate_multiplier: e.target.value })} />
          </Field>
        </div>
        <div className="flex flex-wrap gap-6 text-sm text-slate-700">
          <label className="flex items-center gap-2">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={form.overtime_enabled} onChange={(e) => setForm({ ...form, overtime_enabled: e.target.checked })} />
            Overtime enabled
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={form.overtime_on_days_off} onChange={(e) => setForm({ ...form, overtime_on_days_off: e.target.checked })} />
            Work on weekly offs and holidays is overtime-eligible
          </label>
        </div>
        <Button type="submit" loading={save.isPending}>
          Save policy version
        </Button>
      </form>
    </Card>
  );
}

export function TimeSettingsPage() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const tabs: TabItem[] = [
    ...(can(Perm.LEAVE_MANAGE) ? [{ id: "leave", label: "Leave types" }] : []),
    ...(can(Perm.SHIFTS_MANAGE) ? [{ id: "shifts", label: "Shifts" }, { id: "calendars", label: "Calendars & holidays" }] : []),
    ...(can(Perm.ATTENDANCE_MANAGE) ? [{ id: "policy", label: "Attendance policy" }] : []),
  ];
  const active = tabs.find((t) => t.id === params.get("tab"))?.id ?? tabs[0]?.id ?? "leave";
  return (
    <>
      <PageHeader title="Time & leave settings" description="Rules used to calculate attendance, leave balances and overtime." />
      <Tabs tabs={tabs} active={active} onChange={(id) => setParams({ tab: id }, { replace: true })} label="Settings sections" />
      <TabPanel id={active}>
        {active === "leave" && <LeaveTypes />}
        {active === "shifts" && <Shifts />}
        {active === "calendars" && <Calendars />}
        {active === "policy" && <PolicyEditor />}
      </TabPanel>
    </>
  );
}

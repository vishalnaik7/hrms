import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { orgApi } from "@/api/endpoints";
import {
  addDays,
  daysBetween,
  minutesLabel,
  mondayOf,
  rosterApi,
  type AvailabilityKind,
  type EntryKind,
  type RosterDetail,
  type RosterEntry,
  type RosterStatus,
  type RotationPattern,
} from "@/api/phase19";
import { shiftsApi } from "@/api/time";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, Tabs, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate, formatDateTime, todayIso } from "@/utils/format";
import { Perm } from "@/utils/permissions";

import { EmployeePicker, errorText, WEEKDAYS, weekdayOf } from "./shared";

export const ROSTER_TONE: Record<RosterStatus, "gray" | "indigo" | "green" | "red" | "amber"> = {
  draft: "gray",
  submitted: "indigo",
  approved: "green",
  rejected: "red",
  cancelled: "amber",
};

const SOURCE_LABEL = { roster: "Roster", assignment: "Shift assignment", calendar: "Work calendar" } as const;

// --- My schedule and availability ------------------------------------------------------------------

export function MySchedulePage() {
  const qc = useQueryClient();
  const [week, setWeek] = useState(mondayOf(new Date()));
  const end = addDays(week, 13);
  const schedule = useQuery({ queryKey: ["my-schedule", week], queryFn: () => rosterApi.me(week, end) });
  const availability = useQuery({ queryKey: ["my-availability"], queryFn: () => rosterApi.availability({ start: todayIso() }) });
  const shifts = useQuery({ queryKey: ["shifts"], queryFn: () => shiftsApi.list() });
  const [form, setForm] = useState({ start_date: "", end_date: "", kind: "unavailable" as AvailabilityKind, shift_template_id: "", note: "" });
  const rangeError =
    form.start_date && form.end_date && form.end_date < form.start_date ? "The end is before the start" : form.start_date && form.start_date < todayIso() ? "Choose today or later" : undefined;
  const add = useMutation({
    mutationFn: () =>
      rosterApi.addAvailability({
        start_date: form.start_date,
        end_date: form.end_date || form.start_date,
        kind: form.kind,
        shift_template_id: form.kind === "preferred_shift" ? form.shift_template_id : null,
        note: form.note.trim() || null,
      }),
    onSuccess: () => {
      toast("Availability saved. Planners see it when they build rosters.");
      setForm({ ...form, start_date: "", end_date: "", note: "" });
      void qc.invalidateQueries({ queryKey: ["my-availability"] });
    },
    onError: (e) => toast(errorText(e, "Could not save"), "error"),
  });
  const withdraw = useMutation({
    mutationFn: (id: string) => rosterApi.withdrawAvailability(id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["my-availability"] }),
    onError: (e) => toast(errorText(e, "Could not withdraw"), "error"),
  });
  const shiftName = (id: string | null) => shifts.data?.find((s) => s.id === id)?.name ?? "a shift";
  return (
    <div className="space-y-6">
      <PageHeader title="My schedule" description="Your published shifts. Only approved rosters appear here; drafts are never shown." />
      <Card
        title={`${formatDate(week)} – ${formatDate(end)}`}
        actions={
          <>
            <Button variant="secondary" aria-label="Previous weeks" onClick={() => setWeek(addDays(week, -14))}>
              ←
            </Button>
            <Button variant="secondary" aria-label="Next weeks" onClick={() => setWeek(addDays(week, 14))}>
              →
            </Button>
          </>
        }
      >
        {schedule.isLoading ? (
          <LoadingState />
        ) : schedule.isError ? (
          <ErrorState error={schedule.error} onRetry={() => void schedule.refetch()} />
        ) : (
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-7">
            {schedule.data?.map((d) => (
              <div key={d.work_date} className={`rounded-lg border p-2 text-sm ${d.work_date === todayIso() ? "border-brand-500 bg-brand-50" : "border-slate-200"}`}>
                <div className="text-xs text-slate-500">
                  {weekdayOf(d.work_date)} {d.work_date.slice(8)}
                </div>
                {d.is_working_day ? (
                  <>
                    <div className="font-medium">{d.shift_name ?? "Working day"}</div>
                    {d.scheduled_minutes > 0 && <div className="text-xs text-slate-500">{minutesLabel(d.scheduled_minutes)}</div>}
                  </>
                ) : (
                  <div className="font-medium text-slate-500">{d.day_type === "holiday" ? d.holiday_name ?? "Holiday" : "Off"}</div>
                )}
                <div className="mt-1 text-[11px] text-slate-400">{SOURCE_LABEL[d.source]}</div>
              </div>
            ))}
          </div>
        )}
      </Card>
      <Card title="My availability">
        <form
          className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4"
          onSubmit={(e) => {
            e.preventDefault();
            add.mutate();
          }}
        >
          <Field label="From" htmlFor="av-start" required error={rangeError}>
            <Input id="av-start" type="date" min={todayIso()} value={form.start_date} onChange={(e) => setForm({ ...form, start_date: e.target.value })} />
          </Field>
          <Field label="To" htmlFor="av-end" hint="Leave empty for one day">
            <Input id="av-end" type="date" min={form.start_date || todayIso()} value={form.end_date} onChange={(e) => setForm({ ...form, end_date: e.target.value })} />
          </Field>
          <Field label="Type" htmlFor="av-kind">
            <Select id="av-kind" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value as AvailabilityKind })}>
              <option value="unavailable">Unavailable</option>
              <option value="preferred_off">Prefer a day off</option>
              <option value="preferred_shift">Prefer a shift</option>
            </Select>
          </Field>
          {form.kind === "preferred_shift" && (
            <Field label="Shift" htmlFor="av-shift" required>
              <Select id="av-shift" value={form.shift_template_id} onChange={(e) => setForm({ ...form, shift_template_id: e.target.value })}>
                <option value="">Choose…</option>
                {shifts.data?.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </Select>
            </Field>
          )}
          <Field label="Note" htmlFor="av-note" className="sm:col-span-2">
            <Input id="av-note" maxLength={300} value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} />
          </Field>
          <div className="flex items-end">
            <Button type="submit" loading={add.isPending} disabled={!form.start_date || !!rangeError || (form.kind === "preferred_shift" && !form.shift_template_id)}>
              Add
            </Button>
          </div>
        </form>
        <p className="mt-2 text-xs text-slate-500">Availability is a request to planners, not leave. Apply for leave separately.</p>
        <div className="mt-4">
          {availability.isLoading ? (
            <LoadingState />
          ) : availability.isError ? (
            <ErrorState error={availability.error} />
          ) : !availability.data?.length ? (
            <EmptyState title="No availability entered" />
          ) : (
            <ul className="divide-y divide-slate-100 text-sm">
              {availability.data.map((a) => (
                <li key={a.id} className="flex flex-wrap items-center gap-2 py-2">
                  <span className="font-medium">
                    {formatDate(a.start_date)}
                    {a.end_date !== a.start_date && ` – ${formatDate(a.end_date)}`}
                  </span>
                  <Badge tone={a.kind === "unavailable" ? "amber" : "blue"}>
                    {a.kind === "unavailable" ? "Unavailable" : a.kind === "preferred_off" ? "Prefers off" : `Prefers ${shiftName(a.shift_template_id)}`}
                  </Badge>
                  {a.status === "withdrawn" && <Badge>withdrawn</Badge>}
                  <span className="text-slate-500">{a.note}</span>
                  {a.status === "active" && (
                    <Button variant="ghost" className="ml-auto" onClick={() => withdraw.mutate(a.id)}>
                      Withdraw
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      </Card>
    </div>
  );
}

// --- Rosters list and planning area ----------------------------------------------------------------

function RosterList() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const list = useQuery({ queryKey: ["rosters", status, page], queryFn: () => rosterApi.list({ status: status || undefined, page }) });
  const departments = useQuery({ queryKey: ["departments"], queryFn: () => orgApi.departments(), enabled: can(Perm.ROSTERS_MANAGE) });
  const [creating, setCreating] = useState(false);
  const start0 = mondayOf(new Date(Date.now() + 7 * 86400000));
  const [form, setForm] = useState({ name: "", department_id: "", period_start: start0, period_end: addDays(start0, 6) });
  const days = form.period_start && form.period_end ? daysBetween(form.period_start, form.period_end).length : 0;
  const periodError = form.period_end < form.period_start ? "The end is before the start" : days > 62 ? "At most 62 days" : undefined;
  const create = useMutation({
    mutationFn: () => rosterApi.create({ ...form, name: form.name.trim(), department_id: form.department_id || null }),
    onSuccess: () => {
      toast("Roster created as a draft.");
      setCreating(false);
      void qc.invalidateQueries({ queryKey: ["rosters"] });
    },
    onError: (e) => toast(errorText(e, "Could not create"), "error"),
  });
  const data = list.data;
  return (
    <Card
      title="Rosters"
      actions={
        <>
          <Select aria-label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
            <option value="">All statuses</option>
            {Object.keys(ROSTER_TONE).map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </Select>
          {can(Perm.ROSTERS_MANAGE) && <Button onClick={() => setCreating(true)}>New roster</Button>}
        </>
      }
    >
      {list.isLoading ? (
        <LoadingState />
      ) : list.isError ? (
        <ErrorState error={list.error} onRetry={() => void list.refetch()} />
      ) : !data?.items.length ? (
        <EmptyState title="No rosters" description={can(Perm.ROSTERS_MANAGE) ? "Create a roster to plan shifts for a period." : "Rosters waiting for your approval appear here."} />
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="min-w-full text-sm">
              <thead className="text-left text-xs text-slate-500">
                <tr>
                  <th className="py-2 pr-3">Roster</th>
                  <th className="pr-3">Period</th>
                  <th className="pr-3">Department</th>
                  <th className="pr-3">People</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((r) => (
                  <tr key={r.id}>
                    <td className="py-2 pr-3">
                      <Link className="font-medium text-brand-700 hover:underline" to={`/rosters/${r.id}`}>
                        {r.name}
                      </Link>
                    </td>
                    <td className="pr-3 whitespace-nowrap">
                      {formatDate(r.period_start)} – {formatDate(r.period_end)}
                    </td>
                    <td className="pr-3">{r.department ?? "All"}</td>
                    <td className="pr-3 tabular-nums">{r.employees}</td>
                    <td>
                      <Badge tone={ROSTER_TONE[r.status]}>{r.status}</Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={page} pages={Math.max(1, Math.ceil(data.total / data.page_size))} total={data.total} pageSize={data.page_size} onPageChange={setPage} />
        </>
      )}
      {creating && (
        <Dialog title="New roster" onClose={() => setCreating(false)}>
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              create.mutate();
            }}
          >
            <Field label="Name" htmlFor="ro-name" required>
              <Input id="ro-name" maxLength={150} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </Field>
            <Field label="Department" htmlFor="ro-dept" hint="Everyone in the department is listed in the grid">
              <Select id="ro-dept" value={form.department_id} onChange={(e) => setForm({ ...form, department_id: e.target.value })}>
                <option value="">Any (add people as you plan)</option>
                {departments.data?.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </Select>
            </Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="From" htmlFor="ro-start" required error={periodError}>
                <Input id="ro-start" type="date" value={form.period_start} onChange={(e) => setForm({ ...form, period_start: e.target.value })} />
              </Field>
              <Field label="To" htmlFor="ro-end" required>
                <Input id="ro-end" type="date" value={form.period_end} onChange={(e) => setForm({ ...form, period_end: e.target.value })} />
              </Field>
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={() => setCreating(false)}>
                Cancel
              </Button>
              <Button type="submit" loading={create.isPending} disabled={form.name.trim().length < 2 || !!periodError}>
                Create
              </Button>
            </div>
          </form>
        </Dialog>
      )}
    </Card>
  );
}

function TeamSchedule() {
  const [week, setWeek] = useState(mondayOf(new Date()));
  const [page, setPage] = useState(1);
  const end = addDays(week, 6);
  const team = useQuery({ queryKey: ["team-schedule", week, page], queryFn: () => rosterApi.team(week, end, page) });
  const days = daysBetween(week, end);
  return (
    <Card
      title={`Team schedule · ${formatDate(week)} – ${formatDate(end)}`}
      actions={
        <>
          <Button variant="secondary" aria-label="Previous week" onClick={() => setWeek(addDays(week, -7))}>
            ←
          </Button>
          <Button variant="secondary" aria-label="Next week" onClick={() => setWeek(addDays(week, 7))}>
            →
          </Button>
        </>
      }
    >
      {team.isLoading ? (
        <LoadingState />
      ) : team.isError ? (
        <ErrorState error={team.error} />
      ) : !team.data?.items.length ? (
        <EmptyState title="Nobody to show" />
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="min-w-full text-xs">
              <thead className="text-left text-slate-500">
                <tr>
                  <th className="py-2 pr-3">Employee</th>
                  {days.map((d) => (
                    <th key={d} className="px-1 text-center">
                      {weekdayOf(d)} {d.slice(8)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {team.data.items.map((row) => (
                  <tr key={row.employee_id}>
                    <td className="py-2 pr-3 font-medium whitespace-nowrap">{row.employee_name}</td>
                    {row.days.map((d) => (
                      <td key={d.work_date} className="px-1 text-center">
                        {d.shift_name ?? <span className="text-slate-400">{d.day_type === "holiday" ? "Hol" : d.day_type === "weekly_off" ? "Off" : "–"}</span>}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={page} pages={Math.max(1, Math.ceil(team.data.total / team.data.page_size))} total={team.data.total} pageSize={team.data.page_size} onPageChange={setPage} />
        </>
      )}
    </Card>
  );
}

function RulesCard() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const rules = useQuery({ queryKey: ["roster-rules"], queryFn: rosterApi.rules });
  const [draft, setDraft] = useState<{ min_rest_hours: string; max_weekly_hours: string; max_consecutive_days: string } | null>(null);
  const save = useMutation({
    mutationFn: () => rosterApi.saveRules({ min_rest_hours: Number(draft!.min_rest_hours), max_weekly_hours: Number(draft!.max_weekly_hours), max_consecutive_days: Number(draft!.max_consecutive_days) }),
    onSuccess: () => {
      toast("Planning rules saved.");
      setDraft(null);
      void qc.invalidateQueries({ queryKey: ["roster-rules"] });
    },
    onError: (e) => toast(errorText(e, "Could not save"), "error"),
  });
  if (rules.isLoading) return <LoadingState />;
  if (rules.isError) return <ErrorState error={rules.error} />;
  const r = rules.data!;
  const values = draft ?? { min_rest_hours: String(r.min_rest_hours), max_weekly_hours: String(r.max_weekly_hours), max_consecutive_days: String(r.max_consecutive_days) };
  const editable = can(Perm.ROSTERS_MANAGE);
  const invalid =
    !(Number(values.min_rest_hours) >= 0 && Number(values.min_rest_hours) <= 24) ||
    !(Number(values.max_weekly_hours) >= 1 && Number(values.max_weekly_hours) <= 168) ||
    !(Number(values.max_consecutive_days) >= 1 && Number(values.max_consecutive_days) <= 31);
  return (
    <Card title="Planning rules">
      <Alert tone="green">{r.note}</Alert>
      <div className="mt-4 grid gap-3 sm:grid-cols-3">
        <Field label="Minimum rest between shifts (hours)" htmlFor="ru-rest">
          <Input id="ru-rest" type="number" min={0} max={24} disabled={!editable} value={values.min_rest_hours} onChange={(e) => setDraft({ ...values, min_rest_hours: e.target.value })} />
        </Field>
        <Field label="Maximum hours per week" htmlFor="ru-week">
          <Input id="ru-week" type="number" min={1} max={168} disabled={!editable} value={values.max_weekly_hours} onChange={(e) => setDraft({ ...values, max_weekly_hours: e.target.value })} />
        </Field>
        <Field label="Maximum consecutive working days" htmlFor="ru-run">
          <Input id="ru-run" type="number" min={1} max={31} disabled={!editable} value={values.max_consecutive_days} onChange={(e) => setDraft({ ...values, max_consecutive_days: e.target.value })} />
        </Field>
      </div>
      {editable && (
        <Button className="mt-4" loading={save.isPending} disabled={!draft || invalid} onClick={() => save.mutate()}>
          Save rules
        </Button>
      )}
    </Card>
  );
}

function PatternEditor({ pattern, onClose }: { pattern: RotationPattern | null; onClose: () => void }) {
  const qc = useQueryClient();
  const shifts = useQuery({ queryKey: ["shifts"], queryFn: () => shiftsApi.list() });
  const [name, setName] = useState(pattern?.name ?? "");
  const [unit, setUnit] = useState<RotationPattern["unit"]>(pattern?.unit ?? "week");
  const [steps, setSteps] = useState<(string | null)[]>(pattern?.steps ?? [null]);
  const [rest, setRest] = useState<number[]>(pattern?.rest_days ?? [6, 7]);
  const [issues, setIssues] = useState<{ code: string; message: string }[] | null>(null);
  const body = { name: name.trim(), unit, steps, rest_days: unit === "day" ? [] : rest };
  const validate = useMutation({
    mutationFn: () => rosterApi.validatePattern(body),
    onSuccess: (r) => setIssues(r.issues),
    onError: (e) => toast(errorText(e, "Could not check"), "error"),
  });
  const save = useMutation({
    mutationFn: () => (pattern ? rosterApi.updatePattern(pattern.id, body) : rosterApi.createPattern(body)),
    onSuccess: () => {
      toast("Rotation pattern saved.");
      void qc.invalidateQueries({ queryKey: ["rotation-patterns"] });
      onClose();
    },
    onError: (e) => toast(errorText(e, "Could not save"), "error"),
  });
  return (
    <Dialog title={pattern ? "Edit rotation pattern" : "New rotation pattern"} onClose={onClose} wide>
      <div className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Name" htmlFor="rp-name" required>
            <Input id="rp-name" maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="Each step lasts" htmlFor="rp-unit">
            <Select id="rp-unit" value={unit} onChange={(e) => setUnit(e.target.value as RotationPattern["unit"])}>
              <option value="day">One day</option>
              <option value="week">One week</option>
              <option value="month">One month</option>
            </Select>
          </Field>
        </div>
        <fieldset>
          <legend className="mb-1.5 text-sm font-medium text-slate-700">Steps (in order)</legend>
          <ol className="space-y-2">
            {steps.map((s, i) => (
              <li key={i} className="flex items-center gap-2">
                <span className="w-14 text-xs text-slate-500">Step {i + 1}</span>
                <Select aria-label={`Step ${i + 1}`} value={s ?? ""} onChange={(e) => setSteps(steps.map((x, j) => (j === i ? e.target.value || null : x)))}>
                  <option value="">Off</option>
                  {shifts.data?.filter((x) => x.status === "active").map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.name} ({x.start_time.slice(0, 5)}–{x.end_time.slice(0, 5)})
                    </option>
                  ))}
                </Select>
                <Button variant="ghost" disabled={steps.length === 1} onClick={() => setSteps(steps.filter((_, j) => j !== i))}>
                  Remove
                </Button>
              </li>
            ))}
          </ol>
          <Button variant="secondary" className="mt-2" disabled={steps.length >= 62} onClick={() => setSteps([...steps, null])}>
            Add step
          </Button>
        </fieldset>
        {unit !== "day" && (
          <fieldset>
            <legend className="mb-1.5 text-sm font-medium text-slate-700">Rest days within a step</legend>
            <div className="flex flex-wrap gap-3">
              {WEEKDAYS.map((d, i) => (
                <label key={d} className="flex items-center gap-1 text-sm">
                  <input type="checkbox" className="size-4 rounded border-slate-300" checked={rest.includes(i + 1)} onChange={(e) => setRest(e.target.checked ? [...rest, i + 1].sort() : rest.filter((x) => x !== i + 1))} />
                  {d}
                </label>
              ))}
            </div>
          </fieldset>
        )}
        {issues && (issues.length === 0 ? <Alert tone="green">No planning-rule issues over two cycles.</Alert> : <Alert>{issues.map((i) => i.message).join(" · ")}</Alert>)}
        <div className="flex justify-end gap-2">
          <Button variant="secondary" loading={validate.isPending} disabled={name.trim().length < 2} onClick={() => validate.mutate()}>
            Check against rules
          </Button>
          <Button loading={save.isPending} disabled={name.trim().length < 2} onClick={() => save.mutate()}>
            Save
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

function GroupMembers({ groupId, members, onClose }: { groupId: string; members: { employee_id: string; employee_name: string; step_offset: number }[]; onClose: () => void }) {
  const qc = useQueryClient();
  const [list, setList] = useState(members.map((m) => ({ ...m })));
  const [pick, setPick] = useState("");
  const save = useMutation({
    mutationFn: () => rosterApi.setMembers(groupId, list.map(({ employee_id, step_offset }) => ({ employee_id, step_offset }))),
    onSuccess: () => {
      toast("Members saved.");
      void qc.invalidateQueries({ queryKey: ["rotation-groups"] });
      onClose();
    },
    onError: (e) => toast(errorText(e, "Could not save members"), "error"),
  });
  return (
    <Dialog title="Group members" onClose={onClose} wide>
      <div className="space-y-3">
        <div className="flex items-end gap-2">
          <div className="flex-1">
            <EmployeePicker id="gm-emp" value={pick} onChange={setPick} />
          </div>
          <Button
            variant="secondary"
            disabled={!pick || list.some((m) => m.employee_id === pick)}
            onClick={() => {
              setList([...list, { employee_id: pick, employee_name: "New member", step_offset: 0 }]);
              setPick("");
            }}
          >
            Add
          </Button>
        </div>
        {list.length === 0 ? (
          <EmptyState title="No members" />
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {list.map((m, i) => (
              <li key={m.employee_id} className="flex items-center gap-2 py-2">
                <span className="flex-1">{m.employee_name}</span>
                <label className="text-xs text-slate-500" htmlFor={`off-${i}`}>
                  Starts at step
                </label>
                <Input id={`off-${i}`} className="w-20" type="number" min={1} max={62} value={m.step_offset + 1} onChange={(e) => setList(list.map((x, j) => (j === i ? { ...x, step_offset: Math.max(0, Number(e.target.value) - 1) } : x)))} />
                <Button variant="ghost" onClick={() => setList(list.filter((_, j) => j !== i))}>
                  Remove
                </Button>
              </li>
            ))}
          </ul>
        )}
        <div className="flex justify-end">
          <Button loading={save.isPending} onClick={() => save.mutate()}>
            Save members
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

function Rotation() {
  const qc = useQueryClient();
  const patterns = useQuery({ queryKey: ["rotation-patterns"], queryFn: rosterApi.patterns });
  const groups = useQuery({ queryKey: ["rotation-groups"], queryFn: rosterApi.groups });
  const shifts = useQuery({ queryKey: ["shifts"], queryFn: () => shiftsApi.list(true) });
  const [editing, setEditing] = useState<RotationPattern | null | undefined>(undefined);
  const [members, setMembers] = useState<string | null>(null);
  const [group, setGroup] = useState({ name: "", pattern_id: "", anchor_date: mondayOf(new Date()) });
  const createGroup = useMutation({
    mutationFn: () => rosterApi.createGroup({ ...group, name: group.name.trim() }),
    onSuccess: () => {
      toast("Rotation group created.");
      setGroup({ ...group, name: "" });
      void qc.invalidateQueries({ queryKey: ["rotation-groups"] });
    },
    onError: (e) => toast(errorText(e, "Could not create"), "error"),
  });
  const shiftName = (id: string | null) => (id ? shifts.data?.find((s) => s.id === id)?.code ?? "?" : "Off");
  const patternName = (id: string) => patterns.data?.find((p) => p.id === id)?.name ?? "—";
  const current = groups.data?.find((g) => g.id === members);
  return (
    <div className="space-y-6">
      <Card title="Rotation patterns" actions={<Button onClick={() => setEditing(null)}>New pattern</Button>}>
        {patterns.isLoading ? (
          <LoadingState />
        ) : patterns.isError ? (
          <ErrorState error={patterns.error} />
        ) : !patterns.data?.length ? (
          <EmptyState title="No rotation patterns" description="A pattern repeats shifts in steps of a day, a week or a month." />
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {patterns.data.map((p) => (
              <li key={p.id} className="flex flex-wrap items-center gap-2 py-2">
                <span className="font-medium">{p.name}</span>
                <Badge tone={p.status === "active" ? "green" : "gray"}>{p.status}</Badge>
                <span className="text-slate-500">
                  per {p.unit}: {p.steps.map(shiftName).join(" → ")}
                </span>
                <Button variant="ghost" className="ml-auto" onClick={() => setEditing(p)}>
                  Edit
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card title="Rotation groups">
        <form
          className="mb-4 grid gap-3 sm:grid-cols-4"
          onSubmit={(e) => {
            e.preventDefault();
            createGroup.mutate();
          }}
        >
          <Field label="Name" htmlFor="rg-name" required>
            <Input id="rg-name" maxLength={100} value={group.name} onChange={(e) => setGroup({ ...group, name: e.target.value })} />
          </Field>
          <Field label="Pattern" htmlFor="rg-pattern" required>
            <Select id="rg-pattern" value={group.pattern_id} onChange={(e) => setGroup({ ...group, pattern_id: e.target.value })}>
              <option value="">Choose…</option>
              {patterns.data?.filter((p) => p.status === "active").map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Step 1 starts on" htmlFor="rg-anchor" required>
            <Input id="rg-anchor" type="date" value={group.anchor_date} onChange={(e) => setGroup({ ...group, anchor_date: e.target.value })} />
          </Field>
          <div className="flex items-end">
            <Button type="submit" loading={createGroup.isPending} disabled={group.name.trim().length < 2 || !group.pattern_id || !group.anchor_date}>
              Create group
            </Button>
          </div>
        </form>
        {groups.isLoading ? (
          <LoadingState />
        ) : groups.isError ? (
          <ErrorState error={groups.error} />
        ) : !groups.data?.length ? (
          <EmptyState title="No rotation groups" />
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {groups.data.map((g) => (
              <li key={g.id} className="flex flex-wrap items-center gap-2 py-2">
                <span className="font-medium">{g.name}</span>
                <span className="text-slate-500">
                  {patternName(g.pattern_id)} · from {formatDate(g.anchor_date)} · {g.members.length} member(s)
                </span>
                <Button variant="ghost" className="ml-auto" onClick={() => setMembers(g.id)}>
                  Members
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Card>
      {editing !== undefined && <PatternEditor pattern={editing} onClose={() => setEditing(undefined)} />}
      {current && <GroupMembers groupId={current.id} members={current.members} onClose={() => setMembers(null)} />}
    </div>
  );
}

export function RostersPage() {
  const { can, canAny } = useAuth();
  const tabs = [
    { id: "rosters", label: "Rosters" },
    { id: "team", label: "Team schedule" },
    ...(can(Perm.ROSTERS_MANAGE) ? [{ id: "rotation", label: "Rotation" }] : []),
    { id: "rules", label: "Planning rules" },
  ];
  const [tab, setTab] = useState("rosters");
  if (!canAny(Perm.ROSTERS_MANAGE, Perm.ROSTERS_APPROVE)) return <ErrorState error={new Error("You cannot plan or approve rosters")} />;
  return (
    <div className="space-y-6">
      <PageHeader title="Roster planning" description="Plan shifts by period, check them against your planning rules, and publish only after approval." />
      <Tabs tabs={tabs} active={tab} onChange={setTab} label="Roster planning" />
      {tab === "rosters" && <RosterList />}
      {tab === "team" && <TeamSchedule />}
      {tab === "rotation" && <Rotation />}
      {tab === "rules" && <RulesCard />}
    </div>
  );
}

// --- Roster detail -------------------------------------------------------------------------------

function cellLabel(r: RosterDetail, kind: EntryKind | null, shiftId: string | null): string {
  if (kind === "off") return "Off";
  if (kind === "shift") return r.shifts.find((s) => s.id === shiftId)?.code ?? "?";
  return "";
}

interface CellTarget {
  employee_id: string;
  employee_name: string;
  work_date: string;
  entry?: RosterEntry;
}

function CellDialog({ roster, target, mode, onClose, onDone }: { roster: RosterDetail; target: CellTarget; mode: "edit" | "override"; onClose: () => void; onDone: () => void }) {
  const cur = mode === "override" ? target.entry?.published_kind : target.entry?.kind;
  const curShift = mode === "override" ? target.entry?.published_shift_id : target.entry?.shift_template_id;
  const [value, setValue] = useState(cur === "off" ? "off" : (curShift ?? ""));
  const [reason, setReason] = useState("");
  const body = { employee_id: target.employee_id, work_date: target.work_date, kind: (value === "off" ? "off" : "shift") as EntryKind, shift_template_id: value === "off" ? null : value };
  const save = useMutation({
    mutationFn: () => (mode === "override" ? rosterApi.override(roster.id, { ...body, reason: reason.trim() }).then((r) => r.rule_warnings) : rosterApi.setEntries(roster.id, [body]).then(() => [])),
    onSuccess: (warnings) => {
      toast(mode === "override" ? "Published schedule changed; the employee is notified." : "Saved.");
      if (warnings.length) toast(`Rule warnings: ${warnings.map((w) => w.message).join("; ")}`, "error");
      onDone();
    },
    onError: (e) => toast(errorText(e, "Could not save"), "error"),
  });
  const clear = useMutation({
    mutationFn: () => rosterApi.setEntries(roster.id, [], [{ employee_id: target.employee_id, work_date: target.work_date }]),
    onSuccess: () => onDone(),
    onError: (e) => toast(errorText(e, "Could not clear"), "error"),
  });
  return (
    <Dialog title={`${target.employee_name} · ${weekdayOf(target.work_date)} ${formatDate(target.work_date)}`} description={mode === "override" ? "Changes the published schedule now. A reason is required and recorded." : undefined} onClose={onClose}>
      <div className="space-y-3">
        <Field label="Plan" htmlFor="cell-value">
          <Select id="cell-value" value={value} onChange={(e) => setValue(e.target.value)}>
            <option value="">Choose…</option>
            <option value="off">Day off</option>
            {roster.shifts.filter((s) => s.status === "active").map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} ({s.start_time.slice(0, 5)}–{s.end_time.slice(0, 5)})
              </option>
            ))}
          </Select>
        </Field>
        {mode === "override" && (
          <Field label="Reason" htmlFor="cell-reason" required error={reason && reason.trim().length < 5 ? "At least 5 characters" : undefined}>
            <Textarea id="cell-reason" rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
          </Field>
        )}
        <div className="flex justify-end gap-2">
          {mode === "edit" && target.entry?.kind && (
            <Button variant="secondary" loading={clear.isPending} onClick={() => clear.mutate()}>
              Clear
            </Button>
          )}
          <Button loading={save.isPending} disabled={!value || (mode === "override" && reason.trim().length < 5)} onClick={() => save.mutate()}>
            {mode === "override" ? "Override" : "Save"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

export function RosterDetailPage() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const [page, setPage] = useState(1);
  const roster = useQuery({ queryKey: ["roster", id, page], queryFn: () => rosterApi.get(id, page) });
  const conflicts = useQuery({ queryKey: ["roster-conflicts", id], queryFn: () => rosterApi.conflicts(id), enabled: !!roster.data && roster.data.status !== "cancelled" });
  const history = useQuery({ queryKey: ["roster-history", id], queryFn: () => rosterApi.history(id) });
  const groups = useQuery({ queryKey: ["rotation-groups"], queryFn: rosterApi.groups, enabled: !!roster.data?.can_edit });
  const [cell, setCell] = useState<{ target: CellTarget; mode: "edit" | "override" } | null>(null);
  const [action, setAction] = useState<null | "submit" | "approve" | "reject" | "revise" | "cancel" | "rotation">(null);
  const [comment, setComment] = useState("");
  const [rotation, setRotation] = useState({ group_id: "", overwrite: false });
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["roster", id] });
    void qc.invalidateQueries({ queryKey: ["roster-conflicts", id] });
    void qc.invalidateQueries({ queryKey: ["roster-history", id] });
    void qc.invalidateQueries({ queryKey: ["rosters"] });
  };
  const run = useMutation({
    mutationFn: async () => {
      const c = comment.trim() || null;
      if (action === "submit") return rosterApi.submit(id, c).then(() => "Submitted for approval.");
      if (action === "approve") return rosterApi.decide(id, true, c).then(() => "Approved and published.");
      if (action === "reject") return rosterApi.decide(id, false, c).then(() => "Rejected.");
      if (action === "revise") return rosterApi.revise(id, comment.trim()).then(() => "Back to draft. The published schedule stays until the revision is approved.");
      if (action === "cancel") return rosterApi.cancel(id, comment.trim()).then(() => "Roster cancelled.");
      const r = await rosterApi.applyRotation(id, rotation.group_id, rotation.overwrite);
      return `Rotation applied: ${r.created} added, ${r.updated} updated, ${r.skipped} kept.`;
    },
    onSuccess: (msg) => {
      toast(msg);
      setAction(null);
      setComment("");
      refresh();
    },
    onError: (e) => toast(errorText(e, "Could not complete the action"), "error"),
  });
  if (roster.isLoading) return <LoadingState />;
  if (roster.isError) return <ErrorState error={roster.error} onRetry={() => void roster.refetch()} />;
  const r = roster.data!;
  const days = daysBetween(r.period_start, r.period_end);
  const errors = conflicts.data?.errors ?? 0;
  const needsReason = action === "revise" || action === "cancel" || action === "reject";
  const reasonOk = !needsReason || comment.trim().length >= 5;
  const labels = { submit: "Submit for approval", approve: "Approve and publish", reject: "Reject", revise: "Revise", cancel: "Cancel roster", rotation: "Apply rotation" } as const;
  return (
    <div className="space-y-6">
      <PageHeader
        title={r.name}
        description={
          <>
            {formatDate(r.period_start)} – {formatDate(r.period_end)} · {r.department ?? "All departments"} · <Badge tone={ROSTER_TONE[r.status]}>{r.status}</Badge>
          </>
        }
        actions={
          <>
            <Link to="/rosters" className="text-sm text-brand-700 hover:underline">
              All rosters
            </Link>
            {r.can_edit && (
              <Button variant="secondary" onClick={() => setAction("rotation")}>
                Apply rotation
              </Button>
            )}
            {r.can_submit && (
              <Button disabled={errors > 0} onClick={() => setAction("submit")}>
                Submit
              </Button>
            )}
            {r.can_decide && (
              <>
                <Button onClick={() => setAction("approve")}>Approve</Button>
                <Button variant="danger" onClick={() => setAction("reject")}>
                  Reject
                </Button>
              </>
            )}
            {r.can_revise && (
              <Button variant="secondary" onClick={() => setAction("revise")}>
                Revise
              </Button>
            )}
            {r.can_cancel && (
              <Button variant="danger" onClick={() => setAction("cancel")}>
                Cancel
              </Button>
            )}
          </>
        }
      />
      {r.decision_comment && <Alert tone={r.status === "rejected" ? "red" : "green"}>Decision note: {r.decision_comment}</Alert>}
      {r.can_submit && errors > 0 && <Alert>Fix the {errors} rule error(s) below before submitting.</Alert>}
      <Card title="Plan">
        {r.rows.length === 0 ? (
          <EmptyState title="Nobody in this roster yet" description={r.can_edit ? "Apply a rotation group, or choose a department roster to list its people." : undefined} />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="min-w-full border-separate border-spacing-0.5 text-xs">
                <thead className="text-slate-500">
                  <tr>
                    <th className="sticky left-0 bg-white py-2 pr-3 text-left">Employee</th>
                    {days.map((d) => (
                      <th key={d} className="min-w-11 px-1 text-center font-medium">
                        {weekdayOf(d)}
                        <br />
                        {d.slice(8)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {r.rows.map((row) => {
                    const byDay = new Map(row.entries.map((e) => [e.work_date, e]));
                    return (
                      <tr key={row.employee_id}>
                        <td className="sticky left-0 bg-white py-1 pr-3 font-medium whitespace-nowrap">
                          {row.employee_name}
                          <span className="block text-[11px] font-normal text-slate-400">{row.employee_code}</span>
                        </td>
                        {days.map((d) => {
                          const e = byDay.get(d);
                          const draft = cellLabel(r, e?.kind ?? null, e?.shift_template_id ?? null);
                          const published = cellLabel(r, e?.published_kind ?? null, e?.published_shift_id ?? null);
                          const issue = conflicts.data?.items.find((c) => c.employee_id === row.employee_id && c.work_date === d);
                          const clickable = r.can_edit || r.can_override;
                          return (
                            <td key={d} className="p-0">
                              <button
                                type="button"
                                disabled={!clickable}
                                aria-label={`${row.employee_name} ${d}: ${draft || "not planned"}`}
                                title={issue?.message}
                                onClick={() => setCell({ target: { employee_id: row.employee_id, employee_name: row.employee_name, work_date: d, entry: e }, mode: r.can_edit ? "edit" : "override" })}
                                className={`h-9 w-full rounded text-center ${draft === "Off" ? "bg-slate-100 text-slate-500" : draft ? "bg-brand-50 font-semibold text-brand-800" : "bg-white text-slate-300"} ${
                                  issue ? (issue.severity === "error" ? "ring-2 ring-red-400" : "ring-2 ring-amber-300") : "ring-1 ring-slate-200"
                                } ${clickable ? "hover:ring-brand-400" : "cursor-default"}`}
                              >
                                {draft || "·"}
                                {published && published !== draft && <span className="block text-[10px] font-normal text-slate-400">was {published}</span>}
                              </button>
                            </td>
                          );
                        })}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pages={Math.max(1, Math.ceil(r.employees_total / r.page_size))} total={r.employees_total} pageSize={r.page_size} onPageChange={setPage} />
          </>
        )}
      </Card>
      <Card title={`Checks${conflicts.data ? ` · ${conflicts.data.errors} error(s), ${conflicts.data.warnings} warning(s)` : ""}`}>
        {conflicts.isLoading ? (
          <LoadingState />
        ) : conflicts.isError ? (
          <ErrorState error={conflicts.error} />
        ) : !conflicts.data?.items.length ? (
          <EmptyState title="No conflicts" description="Leave, availability, other published rosters and your planning rules were checked." />
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {conflicts.data.items.map((c, i) => (
              <li key={i} className="flex flex-wrap gap-2 py-2">
                <Badge tone={c.severity === "error" ? "red" : "amber"}>{c.severity}</Badge>
                <span className="font-medium">{c.employee_name}</span>
                <span className="text-slate-500">{formatDate(c.work_date)}</span>
                <span>{c.message}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card title="History">
        {history.isLoading ? (
          <LoadingState />
        ) : !history.data?.length ? (
          <EmptyState title="No history yet" />
        ) : (
          <ol className="space-y-2 text-sm">
            {history.data.map((h) => (
              <li key={h.id}>
                <span className="text-slate-500">{formatDateTime(h.created_at)}</span> · <span className="font-medium">{h.action.replace(/_/g, " ")}</span>
                {h.actor && ` by ${h.actor}`}
                {h.comment && <span className="text-slate-600"> — {h.comment}</span>}
              </li>
            ))}
          </ol>
        )}
      </Card>
      {cell && (
        <CellDialog
          roster={r}
          target={cell.target}
          mode={cell.mode}
          onClose={() => setCell(null)}
          onDone={() => {
            setCell(null);
            refresh();
          }}
        />
      )}
      {action && (
        <ConfirmDialog title={labels[action]} confirmLabel={labels[action]} tone={action === "cancel" || action === "reject" ? "danger" : "primary"} busy={run.isPending} onConfirm={() => reasonOk && (action !== "rotation" || rotation.group_id) && run.mutate()} onCancel={() => setAction(null)}>
          {action === "rotation" ? (
            <div className="space-y-3">
              <Field label="Rotation group" htmlFor="ar-group" required>
                <Select id="ar-group" value={rotation.group_id} onChange={(e) => setRotation({ ...rotation, group_id: e.target.value })}>
                  <option value="">Choose…</option>
                  {groups.data?.filter((g) => g.status === "active").map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.name} ({g.members.length})
                    </option>
                  ))}
                </Select>
              </Field>
              <label className="flex items-center gap-2">
                <input type="checkbox" className="size-4 rounded border-slate-300" checked={rotation.overwrite} onChange={(e) => setRotation({ ...rotation, overwrite: e.target.checked })} />
                Replace days already planned by hand
              </label>
            </div>
          ) : (
            <div className="space-y-2">
              {action === "approve" && <p>Approving publishes these shifts to employees and attendance. You cannot approve a roster you are planned in.</p>}
              {action === "cancel" && r.published_at && <p>Cancelling withdraws the published shifts; schedules fall back to shift assignments and calendars.</p>}
              <Field label={needsReason ? "Reason" : "Comment"} htmlFor="ra-comment" required={needsReason} error={comment && !reasonOk ? "At least 5 characters" : undefined}>
                <Textarea id="ra-comment" rows={3} maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} />
              </Field>
            </div>
          )}
        </ConfirmDialog>
      )}
    </div>
  );
}

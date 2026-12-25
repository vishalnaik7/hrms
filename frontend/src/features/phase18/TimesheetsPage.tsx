import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { projectsApi } from "@/api/phase10";
import { addDays, hours, mondayOf, timesheetApi, type BillableQuery, type SheetStatus, type WeekSheet } from "@/api/phase18";
import { Tabs, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate, formatDateTime, formatMoney, todayIso } from "@/utils/format";
import { Perm } from "@/utils/permissions";

import { ColleaguePicker, errorText, ExportButtons } from "./shared";

const STATUS_TONE: Record<SheetStatus, "gray" | "indigo" | "green" | "red"> = { draft: "gray", submitted: "indigo", approved: "green", rejected: "red" };
const DAY = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function SheetGrid({ sheet, editable, onChanged }: { sheet: WeekSheet; editable: boolean; onChanged?: () => void }) {
  const del = useMutation({
    mutationFn: (id: string) => timesheetApi.deleteEntry(id),
    onSuccess: () => onChanged?.(),
    onError: (e) => toast(errorText(e, "Could not delete"), "error"),
  });
  const flip = useMutation({
    mutationFn: ({ id, billable }: { id: string; billable: boolean }) => timesheetApi.updateEntry(id, { billable }),
    onSuccess: () => onChanged?.(),
    onError: (e) => toast(errorText(e, "Could not update"), "error"),
  });
  return (
    <>
      <div className="grid grid-cols-7 gap-1 text-center text-xs">
        {Object.entries(sheet.per_day).map(([d, m], i) => (
          <div key={d} className="rounded-lg bg-slate-50 py-2">
            <div className="text-slate-500">
              {DAY[i]} {d.slice(8)}
            </div>
            <div className="font-semibold tabular-nums">{m ? hours(m) : "–"}</div>
          </div>
        ))}
      </div>
      {sheet.entries.length === 0 ? (
        <EmptyState title="No time logged this week" />
      ) : (
        <div className="mt-3 overflow-x-auto">
          <table className="min-w-full text-sm">
            <thead className="text-left text-xs text-slate-500">
              <tr>
                <th className="py-2 pr-3">Date</th>
                <th className="pr-3">Task</th>
                <th className="pr-3">Hours</th>
                <th className="pr-3">Billable</th>
                <th>Note</th>
                {editable && <th />}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {sheet.entries.map((e) => (
                <tr key={e.id}>
                  <td className="py-2 pr-3 whitespace-nowrap">{formatDate(e.work_date)}</td>
                  <td className="pr-3">
                    {e.task}
                    <span className="block text-xs text-slate-500">
                      {e.project}
                      {e.client_name ? ` · ${e.client_name}` : ""}
                    </span>
                  </td>
                  <td className="pr-3 tabular-nums">{hours(e.minutes)}</td>
                  <td className="pr-3">
                    {editable ? (
                      <input
                        type="checkbox"
                        aria-label={`Billable: ${e.task}`}
                        className="size-4 rounded border-slate-300"
                        checked={e.billable}
                        onChange={(ev) => flip.mutate({ id: e.id, billable: ev.target.checked })}
                      />
                    ) : e.billable ? (
                      "Yes"
                    ) : (
                      "No"
                    )}
                  </td>
                  <td className="text-slate-600">{e.note}</td>
                  {editable && (
                    <td>
                      <Button variant="ghost" onClick={() => del.mutate(e.id)}>
                        Remove
                      </Button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function MyWeek() {
  const qc = useQueryClient();
  const [week, setWeek] = useState(mondayOf(new Date()));
  const sheet = useQuery({ queryKey: ["timesheet-week", week], queryFn: () => timesheetApi.week(week) });
  const [taskQ, setTaskQ] = useState("");
  const tasks = useQuery({ queryKey: ["timesheet-tasks", taskQ], queryFn: () => timesheetApi.tasks(taskQ.trim() || undefined) });
  const [task, setTask] = useState("");
  const [date, setDate] = useState(todayIso() >= week && todayIso() <= addDays(week, 6) ? todayIso() : week);
  const [hrs, setHrs] = useState("");
  const [note, setNote] = useState("");
  const [billable, setBillable] = useState<"" | "yes" | "no">("");
  const minutes = Math.round(Number(hrs) * 60);
  const hoursError = hrs && (!(minutes >= 1) || minutes > 1440) ? "Between 0.02 and 24 hours" : undefined;
  const dateError = date && (date < week || date > addDays(week, 6)) ? "Pick a day in this week" : undefined;
  const refresh = () => void qc.invalidateQueries({ queryKey: ["timesheet-week", week] });
  const add = useMutation({
    mutationFn: () => timesheetApi.addEntry({ task_id: task, work_date: date, minutes, note: note.trim() || null, billable: billable === "" ? null : billable === "yes" }),
    onSuccess: () => {
      toast("Time logged.");
      setHrs("");
      setNote("");
      refresh();
    },
    onError: (e) => toast(errorText(e, "Could not log time"), "error"),
  });
  const submit = useMutation({
    mutationFn: () => timesheetApi.submit(week, sheet.data?.version ?? null),
    onSuccess: () => {
      toast("Timesheet submitted for approval.");
      refresh();
    },
    onError: (e) => toast(errorText(e, "Could not submit"), "error"),
  });
  const s = sheet.data;
  const move = (n: number) => {
    const w = addDays(week, n * 7);
    setWeek(w);
    setDate(w);
  };
  return (
    <div className="space-y-6">
      <Card
        title={`Week of ${formatDate(week)}`}
        actions={
          <>
            <Button variant="secondary" onClick={() => move(-1)} aria-label="Previous week">
              ←
            </Button>
            <Button variant="secondary" onClick={() => move(1)} aria-label="Next week">
              →
            </Button>
          </>
        }
      >
        {sheet.isLoading ? (
          <LoadingState />
        ) : sheet.isError ? (
          <ErrorState error={sheet.error} onRetry={() => void sheet.refetch()} />
        ) : (
          s && (
            <>
              <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
                <Badge tone={STATUS_TONE[s.status]}>{s.status}</Badge>
                <span>
                  {hours(s.total_minutes)} h total · {hours(s.billable_minutes)} h billable
                </span>
                {s.decision_comment && <span className="text-slate-500">· {s.decision_comment}</span>}
                {s.editable && (
                  <Button className="ml-auto" loading={submit.isPending} disabled={!s.entries.length} onClick={() => submit.mutate()}>
                    Submit week
                  </Button>
                )}
              </div>
              {!s.editable && <p className="mb-3 text-xs text-slate-500">This week is {s.status}; entries can no longer be changed.</p>}
              <SheetGrid sheet={s} editable={s.editable} onChanged={refresh} />
            </>
          )
        )}
      </Card>
      {s?.editable && (
        <Card title="Log time">
          <form
            className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3"
            onSubmit={(e) => {
              e.preventDefault();
              add.mutate();
            }}
          >
            <Field label="Task" htmlFor="ts-task" required className="sm:col-span-2 lg:col-span-3">
              <div className="grid gap-2 sm:grid-cols-2">
                <Input id="ts-task-q" placeholder="Filter tasks…" value={taskQ} onChange={(e) => setTaskQ(e.target.value)} />
                <Select id="ts-task" value={task} onChange={(e) => setTask(e.target.value)}>
                  <option value="">{tasks.isLoading ? "Loading…" : tasks.data?.length ? "Choose a task" : "No tasks you can log time on"}</option>
                  {tasks.data?.map((t) => (
                    <option key={t.task_id} value={t.task_id}>
                      {t.project} · {t.task}
                    </option>
                  ))}
                </Select>
              </div>
            </Field>
            <Field label="Date" htmlFor="ts-date" required error={dateError}>
              <Input id="ts-date" type="date" min={week} max={addDays(week, 6)} value={date} aria-invalid={!!dateError} onChange={(e) => setDate(e.target.value)} />
            </Field>
            <Field label="Hours" htmlFor="ts-hours" required error={hoursError}>
              <Input id="ts-hours" type="number" step="0.25" min={0.25} max={24} value={hrs} aria-invalid={!!hoursError} onChange={(e) => setHrs(e.target.value)} />
            </Field>
            <Field label="Billable" htmlFor="ts-bill" hint="Default comes from the project">
              <Select id="ts-bill" value={billable} onChange={(e) => setBillable(e.target.value as "" | "yes" | "no")}>
                <option value="">Project default</option>
                <option value="yes">Billable</option>
                <option value="no">Not billable</option>
              </Select>
            </Field>
            <Field label="Note" htmlFor="ts-note" className="sm:col-span-2 lg:col-span-3">
              <Input id="ts-note" maxLength={300} value={note} onChange={(e) => setNote(e.target.value)} />
            </Field>
            <div>
              <Button type="submit" loading={add.isPending} disabled={!task || !hrs || !!hoursError || !!dateError}>
                Log time
              </Button>
            </div>
          </form>
        </Card>
      )}
    </div>
  );
}

function SheetDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const { can } = useAuth();
  const qc = useQueryClient();
  const sheet = useQuery({ queryKey: ["timesheet", id], queryFn: () => timesheetApi.sheet(id) });
  const [comment, setComment] = useState("");
  const done = (msg: string) => {
    toast(msg);
    void qc.invalidateQueries({ queryKey: ["timesheets"] });
    void qc.invalidateQueries({ queryKey: ["timesheet", id] });
    onClose();
  };
  const decide = useMutation({
    mutationFn: (approve: boolean) => timesheetApi.decide(id, approve, comment.trim() || null),
    onSuccess: (s) => done(`Timesheet ${s.status}.`),
    onError: (e) => toast(errorText(e, "Could not record the decision"), "error"),
  });
  const reopen = useMutation({
    mutationFn: () => timesheetApi.reopen(id, comment.trim()),
    onSuccess: () => done("Timesheet reopened."),
    onError: (e) => toast(errorText(e, "Could not reopen"), "error"),
  });
  const s = sheet.data;
  return (
    <Dialog title={s ? `${s.user_name ?? "Timesheet"} · week of ${formatDate(s.week_start)}` : "Timesheet"} onClose={onClose} wide>
      {sheet.isLoading ? (
        <LoadingState />
      ) : sheet.isError ? (
        <ErrorState error={sheet.error} />
      ) : (
        s && (
          <div className="space-y-4">
            <p className="text-sm">
              <Badge tone={STATUS_TONE[s.status]}>{s.status}</Badge> {hours(s.total_minutes)} h · {hours(s.billable_minutes)} h billable
            </p>
            <SheetGrid sheet={s} editable={false} />
            {s.events && s.events.length > 0 && (
              <ul className="text-xs text-slate-500">
                {s.events.map((e, i) => (
                  <li key={i}>
                    {formatDateTime(e.created_at)} · {e.action}
                    {e.comment ? ` — ${e.comment}` : ""}
                  </li>
                ))}
              </ul>
            )}
            {(s.status === "submitted" || (s.status === "approved" && can(Perm.TIMESHEETS_MANAGE))) && (
              <div className="flex flex-wrap items-end gap-2 border-t border-slate-100 pt-3">
                <Field label={s.status === "approved" ? "Reason to reopen" : "Comment"} htmlFor="ts-comment" hint={s.status === "submitted" ? "Required to reject" : "At least 5 characters"}>
                  <Input id="ts-comment" maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} />
                </Field>
                {s.status === "submitted" ? (
                  <>
                    <Button variant="secondary" disabled={!comment.trim()} loading={decide.isPending} onClick={() => decide.mutate(false)}>
                      Reject
                    </Button>
                    <Button loading={decide.isPending} onClick={() => decide.mutate(true)}>
                      Approve
                    </Button>
                  </>
                ) : (
                  <Button variant="secondary" disabled={comment.trim().length < 5} loading={reopen.isPending} onClick={() => reopen.mutate()}>
                    Reopen
                  </Button>
                )}
              </div>
            )}
          </div>
        )
      )}
    </Dialog>
  );
}

function Approvals() {
  const [status, setStatus] = useState<string>("submitted");
  const [open, setOpen] = useState<string | null>(null);
  const list = useQuery({ queryKey: ["timesheets", status], queryFn: () => timesheetApi.list({ status: status || undefined }) });
  return (
    <Card
      title="Team timesheets"
      actions={
        <Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="submitted">Awaiting approval</option>
          <option value="approved">Approved</option>
          <option value="rejected">Rejected</option>
          <option value="">All</option>
        </Select>
      }
    >
      {list.isLoading ? (
        <LoadingState />
      ) : list.isError ? (
        <ErrorState error={list.error} onRetry={() => void list.refetch()} />
      ) : !list.data?.items.length ? (
        <EmptyState title="No timesheets here" />
      ) : (
        <ul className="divide-y divide-slate-100 text-sm">
          {list.data.items.map((s) => (
            <li key={s.id} className="flex flex-wrap items-center gap-2 py-2">
              <span className="font-medium">{s.user_name}</span>
              <span className="text-slate-500">week of {formatDate(s.week_start)}</span>
              <Badge tone={STATUS_TONE[s.status]}>{s.status}</Badge>
              <span className="ml-auto tabular-nums">
                {hours(s.total_minutes)} h ({hours(s.billable_minutes)} billable)
              </span>
              <Button variant="secondary" onClick={() => setOpen(s.id)}>
                {s.can_decide ? "Review" : "View"}
              </Button>
            </li>
          ))}
        </ul>
      )}
      {open && <SheetDialog id={open} onClose={() => setOpen(null)} />}
    </Card>
  );
}

function Billable() {
  const now = new Date();
  const [q, setQ] = useState<BillableQuery>({ from: `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-01`, to: todayIso(), group_by: "project" });
  const rangeError = q.to < q.from ? "End before start" : undefined;
  const report = useQuery({ queryKey: ["billable", q], queryFn: () => timesheetApi.billable(q), enabled: !rangeError });
  const r = report.data;
  return (
    <div className="space-y-6">
      <Card title="Billable hours" actions={<ExportButtons path={(f) => timesheetApi.billablePath(q, f)} name="billable-hours" />}>
        <div className="mb-4 grid gap-3 sm:grid-cols-3">
          <Field label="From" htmlFor="bh-from">
            <Input id="bh-from" type="date" value={q.from} onChange={(e) => setQ({ ...q, from: e.target.value })} />
          </Field>
          <Field label="To" htmlFor="bh-to" error={rangeError}>
            <Input id="bh-to" type="date" value={q.to} aria-invalid={!!rangeError} onChange={(e) => setQ({ ...q, to: e.target.value })} />
          </Field>
          <Field label="Group by" htmlFor="bh-group">
            <Select id="bh-group" value={q.group_by} onChange={(e) => setQ({ ...q, group_by: e.target.value as BillableQuery["group_by"] })}>
              <option value="project">Project</option>
              <option value="employee">Employee</option>
              <option value="client">Client</option>
            </Select>
          </Field>
        </div>
        {report.isLoading ? (
          <LoadingState />
        ) : report.isError ? (
          <ErrorState error={report.error} onRetry={() => void report.refetch()} />
        ) : (
          r && (
            <>
              <Alert tone="green">{r.note}</Alert>
              <div className="my-4 grid gap-4 sm:grid-cols-3">
                <StatTile label="Approved billable hours" value={hours(r.approved_billable_minutes)} />
                <StatTile label="Not yet billable (unapproved)" value={hours(r.not_yet_billable_minutes)} hint="Draft, submitted or rejected weeks" />
                <StatTile label="Billable amount" value={r.totals ? Object.entries(r.totals).map(([c, a]) => formatMoney(a, c)).join(" + ") || "—" : "Needs budget permission"} />
              </div>
              {!r.items.length ? (
                <EmptyState title="No approved billable time in this range" />
              ) : (
                <table className="min-w-full text-sm">
                  <thead className="text-left text-xs text-slate-500">
                    <tr>
                      <th className="py-2 pr-4">{q.group_by}</th>
                      <th className="pr-4">Hours</th>
                      {r.priced && <th className="pr-4">Amount</th>}
                      {r.priced && <th>Hours without a rate</th>}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {r.items.map((i) => (
                      <tr key={i.key}>
                        <td className="py-2 pr-4">{i.label}</td>
                        <td className="pr-4 tabular-nums">{i.hours}</td>
                        {r.priced && (
                          <td className="pr-4 tabular-nums">
                            {Object.entries(i.amounts ?? {})
                              .map(([c, a]) => formatMoney(a, c))
                              .join(" + ") || "—"}
                          </td>
                        )}
                        {r.priced && <td className="tabular-nums">{i.unrated_minutes ? hours(i.unrated_minutes) : "—"}</td>}
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
          )
        )}
      </Card>
    </div>
  );
}

function Rates() {
  const qc = useQueryClient();
  const rates = useQuery({ queryKey: ["billing-rates"], queryFn: () => timesheetApi.rates() });
  const projects = useQuery({ queryKey: ["projects", "rate-picker"], queryFn: () => projectsApi.list({ page: 1 }) });
  const [project, setProject] = useState("");
  const [user, setUser] = useState("");
  const [rate, setRate] = useState("");
  const [currency, setCurrency] = useState("INR");
  const [from, setFrom] = useState(todayIso());
  const currencyError = currency && !/^[A-Z]{3}$/.test(currency) ? "Three capital letters, e.g. INR" : undefined;
  const create = useMutation({
    mutationFn: () => timesheetApi.createRate({ project_id: project || null, user_id: user || null, hourly_rate: rate, currency, effective_from: from }),
    onSuccess: () => {
      toast("Billing rate added.");
      setRate("");
      void qc.invalidateQueries({ queryKey: ["billing-rates"] });
      void qc.invalidateQueries({ queryKey: ["billable"] });
    },
    onError: (e) => toast(errorText(e, "Could not add the rate"), "error"),
  });
  const remove = useMutation({
    mutationFn: (id: string) => timesheetApi.deleteRate(id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["billing-rates"] }),
    onError: (e) => toast(errorText(e, "Could not remove"), "error"),
  });
  return (
    <Card title="Billing rates">
      <p className="mb-3 text-sm text-slate-600">The most specific rate applies: person on project, then project, then person.</p>
      {rates.isLoading ? (
        <LoadingState />
      ) : rates.isError ? (
        <ErrorState error={rates.error} />
      ) : !rates.data?.length ? (
        <EmptyState title="No billing rates yet" />
      ) : (
        <ul className="mb-4 divide-y divide-slate-100 text-sm">
          {rates.data.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <span>
                {r.project ?? "Any project"} · {r.user ?? "Anyone"} — <span className="font-medium">{formatMoney(r.hourly_rate, r.currency)}/h</span>
                <span className="text-xs text-slate-500"> from {formatDate(r.effective_from)}</span>
              </span>
              <Button variant="ghost" onClick={() => remove.mutate(r.id)}>
                Remove
              </Button>
            </li>
          ))}
        </ul>
      )}
      <form
        className="grid gap-3 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
      >
        <Field label="Project" htmlFor="rt-project">
          <Select id="rt-project" value={project} onChange={(e) => setProject(e.target.value)}>
            <option value="">Any project</option>
            {projects.data?.items.map((p) => (
              <option key={p.id} value={p.id}>
                {p.key} · {p.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Person" htmlFor="rt-user" hint="Leave empty for everyone">
          <ColleaguePicker id="rt-user" value={user} onChange={setUser} by="user" />
        </Field>
        <Field label="Hourly rate" htmlFor="rt-rate" required>
          <Input id="rt-rate" type="number" step="0.01" min={0.01} value={rate} onChange={(e) => setRate(e.target.value)} />
        </Field>
        <Field label="Currency" htmlFor="rt-cur" required error={currencyError}>
          <Input id="rt-cur" maxLength={3} value={currency} aria-invalid={!!currencyError} onChange={(e) => setCurrency(e.target.value.toUpperCase())} />
        </Field>
        <Field label="Effective from" htmlFor="rt-from" required>
          <Input id="rt-from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
        </Field>
        <div className="self-end">
          <Button type="submit" loading={create.isPending} disabled={(!project && !user) || !(Number(rate) > 0) || !!currencyError || !from}>
            Add rate
          </Button>
        </div>
      </form>
    </Card>
  );
}

function Settings() {
  const qc = useQueryClient();
  const settings = useQuery({ queryKey: ["timesheet-settings"], queryFn: timesheetApi.settings });
  const [lock, setLock] = useState<string | null>(null);
  const value = lock ?? settings.data?.lock_before ?? "";
  const save = useMutation({
    mutationFn: () => timesheetApi.saveSettings(value || null),
    onSuccess: () => {
      toast("Timesheet lock date saved.");
      setLock(null);
      void qc.invalidateQueries({ queryKey: ["timesheet-settings"] });
    },
    onError: (e) => toast(errorText(e, "Could not save"), "error"),
  });
  if (settings.isLoading) return <LoadingState />;
  if (settings.isError) return <ErrorState error={settings.error} />;
  return (
    <Card title="Timesheet lock">
      <p className="mb-3 text-sm text-slate-600">Time before the lock date can no longer be logged, changed or submitted.</p>
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Lock time before" htmlFor="ts-lock" hint="Empty: no lock">
          <Input id="ts-lock" type="date" value={value} onChange={(e) => setLock(e.target.value)} />
        </Field>
        <Button loading={save.isPending} onClick={() => save.mutate()}>
          Save
        </Button>
      </div>
    </Card>
  );
}

/** Weekly timesheets, approvals and billable hours (Phase 18). */
export function TimesheetsPage() {
  const { can, canAny } = useAuth();
  const tabs = [
    can(Perm.TIMESHEETS_SUBMIT) && { id: "week", label: "My week" },
    canAny(Perm.TIMESHEETS_APPROVE, Perm.TIMESHEETS_MANAGE) && { id: "approvals", label: "Approvals" },
    canAny(Perm.PROJECTS_BUDGET, Perm.TIMESHEETS_MANAGE) && { id: "billable", label: "Billable hours" },
    can(Perm.PROJECTS_BUDGET) && { id: "rates", label: "Billing rates" },
    can(Perm.TIMESHEETS_MANAGE) && { id: "settings", label: "Settings" },
  ].filter((t): t is { id: string; label: string } => !!t);
  const [active, setActive] = useState(tabs[0]?.id ?? "week");
  return (
    <div>
      <PageHeader title="Timesheets" description="Log time by week, submit it for approval, and report billable hours from approved weeks only." />
      {tabs.length === 0 ? (
        <EmptyState title="Timesheets are not available to you" />
      ) : (
        <>
          <Tabs tabs={tabs} active={active} onChange={setActive} label="Timesheets" />
          {active === "week" && <MyWeek />}
          {active === "approvals" && <Approvals />}
          {active === "billable" && <Billable />}
          {active === "rates" && <Rates />}
          {active === "settings" && <Settings />}
        </>
      )}
    </div>
  );
}

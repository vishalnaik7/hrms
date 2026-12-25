import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { AlertTriangle, CheckCircle2, Circle, Plus } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { ApiError } from "@/api/client";
import { usersApi } from "@/api/endpoints";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, TableSkeleton, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { useEntitlement } from "@/features/entitlements/EntitlementGate";
import { CATEGORY_LABELS, ChecklistExtras, TEMPLATE_FEATURE, TemplateChoice } from "@/features/strength/ChecklistExtras";
import type { TaskCategory } from "@/types/strength";
import { ManagerPicker } from "@/features/employees/ManagerPicker";
import { useChecklist, useChecklistActions, useChecklists } from "@/features/hr/hooks";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import { NotFoundPage } from "@/pages/StatusPages";
import type { ChecklistDetail, ChecklistKind, ChecklistStatus, EmployeeRef, ExitReason } from "@/types/api";
import { formatDate } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const META: Record<ChecklistKind, { title: string; noun: string; manage: (typeof Perm)[keyof typeof Perm]; description: string }> = {
  onboarding: {
    title: "Onboarding",
    noun: "onboarding",
    manage: Perm.ONBOARDING_MANAGE,
    description: "Checklists for new joiners. Overdue means past the due date in your company's time zone.",
  },
  offboarding: {
    title: "Offboarding",
    noun: "offboarding",
    manage: Perm.OFFBOARDING_MANAGE,
    description: "Exit checklists. Accounts are never deactivated automatically; finalise explicitly when the exit is complete.",
  },
};

export const CHECKLIST_STATUS: Record<ChecklistStatus, { label: string; tone: "gray" | "indigo" | "green" | "red" }> = {
  not_started: { label: "Not started", tone: "gray" },
  in_progress: { label: "In progress", tone: "indigo" },
  completed: { label: "Completed", tone: "green" },
  cancelled: { label: "Cancelled", tone: "red" },
};

const REASONS: Record<ExitReason, string> = {
  resignation: "Resignation",
  termination: "Termination",
  retirement: "Retirement",
  contract_end: "End of contract",
  mutual: "Mutual agreement",
  other: "Other",
};

function ProgressBar({ total, completed }: { total: number; completed: number }) {
  const pct = total ? Math.round((completed / total) * 100) : 0;
  return (
    <div className="flex items-center gap-2">
      <div className="h-1.5 w-24 overflow-hidden rounded-full bg-slate-100" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label="Progress">
        <div className="h-full rounded-full bg-brand-500" style={{ width: `${pct}%` }} />
      </div>
      <span className="text-xs text-slate-600 tabular-nums">
        {completed}/{total}
      </span>
    </div>
  );
}

export function ChecklistListPage({ kind }: { kind: ChecklistKind }) {
  const meta = META[kind];
  const { can } = useAuth();
  const [status, setStatus] = useState("open");
  const [search, setSearch] = useState("");
  const [overdue, setOverdue] = useState(false);
  const [page, setPage] = useState(1);
  const [creating, setCreating] = useState(false);
  const templatesOn = !!useEntitlement(TEMPLATE_FEATURE)?.allowed;
  const q = useDebouncedValue(search.trim(), 300);
  const list = useChecklists(kind, { status: status || undefined, q: q || undefined, overdue_only: overdue, page, page_size: 25 });
  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setPage(1);
  };

  return (
    <>
      <PageHeader
        title={meta.title}
        description={meta.description}
        actions={
          <div className="flex flex-wrap items-center gap-3">
            {templatesOn && (
              <>
                <Link to={`/${kind}/insights`} className="text-sm font-medium text-brand-700 hover:underline">Progress</Link>
                {can(meta.manage) && <Link to="/checklist-templates" className="text-sm font-medium text-brand-700 hover:underline">Templates</Link>}
              </>
            )}
            {can(meta.manage) && <Button onClick={() => setCreating(true)}><Plus className="size-4" aria-hidden="true" /> Start {meta.noun}</Button>}
          </div>
        }
      />
      <Card className="overflow-hidden [&>div]:p-0">
        <div className="grid gap-3 border-b border-slate-100 p-4 sm:grid-cols-[1fr_12rem_auto] sm:items-center">
          <Input type="search" aria-label="Search by employee" placeholder="Search by employee name or code" value={search} onChange={(e) => reset(setSearch)(e.target.value)} />
          <Select aria-label="Filter by status" value={status} onChange={(e) => reset(setStatus)(e.target.value)}>
            <option value="open">Open</option>
            <option value="">All</option>
            {Object.entries(CHECKLIST_STATUS).map(([v, m]) => (
              <option key={v} value={v}>
                {m.label}
              </option>
            ))}
          </Select>
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={overdue} onChange={(e) => reset(setOverdue)(e.target.checked)} />
            Overdue tasks only
          </label>
        </div>
        {list.isLoading ? (
          <TableSkeleton />
        ) : list.error ? (
          <div className="p-4">
            <ErrorState error={list.error} onRetry={() => list.refetch()} />
          </div>
        ) : !list.data?.items.length ? (
          <EmptyState title={`No ${meta.noun} records`} description={can(meta.manage) ? `Start ${meta.noun} for an employee.` : undefined} />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-sm">
                <thead className="bg-slate-50">
                  <tr>
                    <th scope="col" className={tableHeader}>Employee</th>
                    <th scope="col" className={tableHeader}>{kind === "onboarding" ? "Start" : "Exit date"}</th>
                    <th scope="col" className={tableHeader}>Status</th>
                    <th scope="col" className={tableHeader}>Progress</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {list.data.items.map((r) => (
                    <tr key={r.id}>
                      <td className="px-4 py-3">
                        <Link to={`/${kind}/${r.id}`} className="font-medium text-slate-900 hover:text-brand-800">
                          {r.employee.full_name}
                        </Link>
                        <p className="text-xs text-slate-500">
                          {r.employee.employee_code}
                          {r.department && ` · ${r.department}`}
                        </p>
                      </td>
                      <td className="px-4 py-3 text-slate-600">{formatDate(kind === "onboarding" ? r.start_date : r.exit_date)}</td>
                      <td className="px-4 py-3">
                        <Badge tone={CHECKLIST_STATUS[r.status].tone}>{CHECKLIST_STATUS[r.status].label}</Badge>
                      </td>
                      <td className="px-4 py-3">
                        <ProgressBar total={r.progress.total} completed={r.progress.completed} />
                        {r.progress.overdue > 0 && (
                          <p className="mt-1 flex items-center gap-1 text-xs font-medium text-warning">
                            <AlertTriangle className="size-3.5" aria-hidden="true" /> {r.progress.overdue} overdue
                          </p>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pages={list.data.pages} total={list.data.total} pageSize={25} onPageChange={setPage} />
          </>
        )}
      </Card>
      {creating && <StartDialog kind={kind} onClose={() => setCreating(false)} />}
    </>
  );
}

function StartDialog({ kind, onClose }: { kind: ChecklistKind; onClose: () => void }) {
  const navigate = useNavigate();
  const { create } = useChecklistActions(kind);
  const [employee, setEmployee] = useState<EmployeeRef | null>(null);
  const [date, setDate] = useState("");
  const [reason, setReason] = useState<ExitReason | "">("");
  const [reasonNotes, setReasonNotes] = useState("");
  const [tasks, setTasks] = useState("default");
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!employee) return setError("Choose the employee.");
    if (kind === "offboarding" && !date) return setError("Enter the exit date.");
    try {
      const rec = await create.mutateAsync({
        employee_id: employee.id,
        use_default_tasks: tasks === "default",
        template_id: tasks === "default" || tasks === "none" ? null : tasks,
        ...(kind === "onboarding"
          ? { start_date: date || null }
          : { exit_date: date, reason_category: reason || null, reason_notes: reasonNotes.trim() || null }),
      });
      toast(`${META[kind].title} started for ${employee.full_name}.`);
      navigate(`/${kind}/${rec.id}`);
    } catch (err) {
      setError(errorMessage(err, `Could not start ${kind}`));
    }
  };

  return (
    <Dialog title={`Start ${META[kind].noun}`} onClose={onClose} wide>
      <form onSubmit={submit} className="space-y-4">
        {error && <Alert>{error}</Alert>}
        <Field label="Employee" htmlFor="cl-employee" required>
          <ManagerPicker id="cl-employee" value={employee} onChange={setEmployee} />
        </Field>
        <Field label={kind === "onboarding" ? "Start date" : "Exit date"} htmlFor="cl-date" required={kind === "offboarding"} hint={kind === "onboarding" ? "Defaults to the joining date (or today)" : undefined}>
          <Input id="cl-date" type="date" value={date} onChange={(e) => setDate(e.target.value)} />
        </Field>
        {kind === "offboarding" && (
          <>
            <Field label="Reason" htmlFor="cl-reason" hint="Visible only to people who manage offboarding">
              <Select id="cl-reason" value={reason} onChange={(e) => setReason(e.target.value as ExitReason | "")}>
                <option value="">Not recorded</option>
                {Object.entries(REASONS).map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Private notes on the reason" htmlFor="cl-reason-notes">
              <Textarea id="cl-reason-notes" rows={2} maxLength={5000} value={reasonNotes} onChange={(e) => setReasonNotes(e.target.value)} />
            </Field>
          </>
        )}
        <TemplateChoice kind={kind} employeeId={employee?.id ?? null} value={tasks} onChange={setTasks} />
        <div className="flex justify-end gap-3">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={create.isPending}>
            Start
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function ChecklistDetailPage({ kind }: { kind: ChecklistKind }) {
  const { id = "" } = useParams();
  const record = useChecklist(kind, id);
  if (record.isLoading) return <LoadingState />;
  if (record.error instanceof ApiError && record.error.status === 404) return <NotFoundPage />;
  if (record.error || !record.data) return <ErrorState error={record.error} onRetry={() => record.refetch()} />;
  return <ChecklistDetailView kind={kind} record={record.data} />;
}

function ChecklistDetailView({ kind, record }: { kind: ChecklistKind; record: ChecklistDetail }) {
  const meta = META[kind];
  const actions = useChecklistActions(kind);
  const open = record.status === "not_started" || record.status === "in_progress";
  const [taskTitle, setTaskTitle] = useState("");
  const [taskDue, setTaskDue] = useState("");
  const [taskOwner, setTaskOwner] = useState<{ id: string } | null>(null);
  const [taskVisible, setTaskVisible] = useState(false);
  const [confirm, setConfirm] = useState<"cancel" | "finalize" | null>(null);
  const [deactivate, setDeactivate] = useState(false);
  const { can } = useAuth();

  const run = async (fn: () => Promise<unknown>, success: string) => {
    try {
      await fn();
      toast(success);
    } catch (e) {
      toast(errorMessage(e, "The change could not be saved"), "error");
    }
  };

  const addTask = async (e: FormEvent) => {
    e.preventDefault();
    if (taskTitle.trim().length < 2) return;
    await run(
      () => actions.addTask.mutateAsync({ id: record.id, title: taskTitle.trim(), due_date: taskDue || null, assignee_user_id: taskOwner?.id ?? null, employee_visible: taskVisible }),
      "Task added.",
    );
    setTaskTitle("");
    setTaskDue("");
  };

  return (
    <>
      <PageHeader
        title={`${meta.title}: ${record.employee.full_name}`}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <Badge tone={CHECKLIST_STATUS[record.status].tone}>{CHECKLIST_STATUS[record.status].label}</Badge>
            {kind === "onboarding" ? (
              <span>
                Start {formatDate(record.start_date)} · target {formatDate(record.target_date)}
              </span>
            ) : (
              <span>Exit {formatDate(record.exit_date)}</span>
            )}
            {record.finalized_at && <Badge tone="green">Finalised</Badge>}
          </span>
        }
        actions={
          <Link to={`/${kind}`} className="text-sm font-medium text-brand-700 hover:underline">
            ← All {meta.noun}
          </Link>
        }
      />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card title={`Tasks (${record.progress.completed}/${record.progress.total} done)`}>
            {record.tasks.length === 0 ? (
              <p className="text-sm text-slate-500">No tasks yet.</p>
            ) : (
              <ul className="divide-y divide-slate-100">
                {record.tasks.map((t) => {
                  const done = t.status === "completed";
                  return (
                    <li key={t.id} className="flex items-start gap-3 py-3">
                      <button
                        type="button"
                        disabled={!t.can_complete || !open || t.status === "cancelled" || actions.updateTask.isPending}
                        aria-label={done ? `Mark “${t.title}” not done` : `Mark “${t.title}” done`}
                        aria-pressed={done}
                        onClick={() => run(() => actions.updateTask.mutateAsync({ taskId: t.id, status: done ? "pending" : "completed" }), done ? "Task reopened." : "Task completed.")}
                        className="mt-0.5 text-slate-400 hover:text-brand-700 disabled:cursor-not-allowed disabled:opacity-60"
                      >
                        {done ? <CheckCircle2 className="size-5 text-success" aria-hidden="true" /> : <Circle className="size-5" aria-hidden="true" />}
                      </button>
                      <div className="min-w-0 flex-1">
                        <p className={clsx("text-sm font-medium", done || t.status === "cancelled" ? "text-slate-500 line-through" : "text-slate-900")}>{t.title}</p>
                        {t.description && <p className="text-xs text-slate-500">{t.description}</p>}
                        <p className="mt-0.5 flex flex-wrap gap-x-3 text-xs text-slate-500">
                          {t.category && <span className="font-medium text-slate-600">{CATEGORY_LABELS[t.category as TaskCategory] ?? t.category}</span>}
                          <span>{t.assignee ? `Owner: ${t.assignee.full_name}` : "No owner"}</span>
                          {t.due_date && <span className={clsx(t.overdue && "font-medium text-warning")}>{t.overdue ? "Overdue · " : "Due "}{formatDate(t.due_date)}</span>}
                          {t.completed_at && <span>Done {formatDate(t.completed_at)}{t.completed_by && ` by ${t.completed_by}`}</span>}
                          {t.status === "cancelled" && <span>Cancelled</span>}
                        </p>
                      </div>
                      {record.can_manage && open && t.status === "pending" && (
                        <Button variant="ghost" onClick={() => run(() => actions.updateTask.mutateAsync({ taskId: t.id, status: "cancelled" }), "Task cancelled.")}>
                          Cancel task
                        </Button>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
            {record.can_manage && open && (
              <form onSubmit={addTask} className="mt-4 grid gap-3 border-t border-slate-100 pt-4 sm:grid-cols-[1fr_9.5rem] sm:items-end">
                <Field label="New task" htmlFor="task-title">
                  <Input id="task-title" maxLength={200} value={taskTitle} onChange={(e) => setTaskTitle(e.target.value)} />
                </Field>
                <Field label="Due date" htmlFor="task-due">
                  <Input id="task-due" type="date" value={taskDue} onChange={(e) => setTaskDue(e.target.value)} />
                </Field>
                <Field label="Owner (optional)" htmlFor="task-owner-hint" hint="Owners are users; leave empty to assign later" className="sm:col-span-2">
                  <OwnerSelect value={taskOwner?.id ?? ""} onChange={(id) => setTaskOwner(id ? { id } : null)} />
                </Field>
                <label className="flex items-center gap-2 text-sm text-slate-700 sm:col-span-2">
                  <input type="checkbox" className="size-4 rounded border-slate-300" checked={taskVisible} onChange={(e) => setTaskVisible(e.target.checked)} />
                  Show this task to the employee in self-service
                </label>
                <div className="sm:col-span-2">
                  <Button type="submit" variant="secondary" loading={actions.addTask.isPending} disabled={taskTitle.trim().length < 2}>
                    Add task
                  </Button>
                </div>
              </form>
            )}
          </Card>
        </div>
        <div className="space-y-6">
          <Card title="Employee">
            <Link to={`/employees/${record.employee.id}`} className="text-sm font-medium text-brand-700 hover:underline">
              {record.employee.full_name}
            </Link>
            <p className="text-xs text-slate-500">
              {record.employee.employee_code}
              {record.department && ` · ${record.department}`}
            </p>
            {record.notes && <p className="mt-3 text-sm whitespace-pre-line text-slate-700">{record.notes}</p>}
          </Card>
          {kind === "offboarding" && record.can_manage && (
            <Card title="Exit reason (private)">
              <p className="text-sm text-slate-700">{record.reason_category ? REASONS[record.reason_category] : "Not recorded"}</p>
              {record.reason_notes && <p className="mt-2 text-sm whitespace-pre-line text-slate-600">{record.reason_notes}</p>}
            </Card>
          )}
          <ChecklistExtras kind={kind} record={record} />
          {record.can_manage && open && (
            <Card title="Record">
              <Button variant="secondary" onClick={() => setConfirm("cancel")}>
                Cancel {meta.noun}
              </Button>
            </Card>
          )}
          {record.can_finalize && (
            <Card title="Finalise exit">
              <p className="text-sm text-slate-600">Marks the employment as exited. External system access is not revoked by ConnectHiveCRM.</p>
              {can(Perm.USERS_DEACTIVATE) && (
                <label className="mt-3 flex items-center gap-2 text-sm text-slate-700">
                  <input type="checkbox" className="size-4 rounded border-slate-300" checked={deactivate} onChange={(e) => setDeactivate(e.target.checked)} />
                  Also deactivate their ConnectHiveCRM account
                </label>
              )}
              <Button className="mt-3" onClick={() => setConfirm("finalize")}>
                Finalise…
              </Button>
            </Card>
          )}
        </div>
      </div>
      {confirm === "cancel" && (
        <ConfirmDialog
          title={`Cancel this ${meta.noun}?`}
          confirmLabel={`Cancel ${meta.noun}`}
          busy={actions.update.isPending}
          onCancel={() => setConfirm(null)}
          onConfirm={async () => {
            await run(() => actions.update.mutateAsync({ id: record.id, status: "cancelled" }), `${meta.title} cancelled.`);
            setConfirm(null);
          }}
        >
          Pending tasks are cancelled. The record is kept as history.
        </ConfirmDialog>
      )}
      {confirm === "finalize" && (
        <ConfirmDialog
          title="Finalise this exit?"
          confirmLabel="Finalise"
          busy={actions.finalize.isPending}
          onCancel={() => setConfirm(null)}
          onConfirm={async () => {
            await run(() => actions.finalize.mutateAsync({ id: record.id, deactivate }), "Offboarding finalised.");
            setConfirm(null);
          }}
        >
          {record.employee.full_name}'s employment status becomes <strong>exited</strong>
          {deactivate ? " and their account is deactivated immediately." : ". Their account stays as it is."} This is recorded in the audit log.
        </ConfirmDialog>
      )}
    </>
  );
}

/** Choose a task owner among active users of the company. */
function OwnerSelect({ value, onChange }: { value: string; onChange: (id: string) => void }) {
  const [term, setTerm] = useState("");
  const q = useDebouncedValue(term.trim(), 250);
  const { data } = useOwnerSearch(q);
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      <Input id="task-owner-hint" type="search" placeholder="Search users" aria-label="Search task owners" value={term} onChange={(e) => setTerm(e.target.value)} />
      <Select aria-label="Task owner" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">No owner</option>
        {(data ?? []).map((u) => (
          <option key={u.id} value={u.id}>
            {u.full_name} · {u.email}
          </option>
        ))}
      </Select>
    </div>
  );
}


function useOwnerSearch(q: string) {
  const { can } = useAuth();
  return useQuery({
    queryKey: ["users", "owner-search", q],
    queryFn: async () => (await usersApi.list({ q: q || undefined, status: "active", page_size: 20 })).items,
    enabled: can(Perm.USERS_READ),
    staleTime: 30_000,
  });
}

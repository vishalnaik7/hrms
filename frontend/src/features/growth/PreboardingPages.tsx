import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, CheckCircle2, Download, Mail, Plus, RotateCcw, TriangleAlert, UserCheck, XCircle } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { preboardingApi } from "@/api/growth";
import { documentsApi } from "@/api/hr";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, TableSkeleton, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { EmployeePicker } from "@/features/growth/shared";
import { StatusPill, useOrgOptions } from "@/features/strength/shared";
import type { JoinIn, PreboardingCreate, PreboardingDetail, PreboardingTask } from "@/types/growth";
import { EMPLOYMENT_TYPE_LABELS, formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

export const PREBOARDING_STATUS = {
  draft: { label: "Draft", tone: "gray" as const },
  invited: { label: "Invited", tone: "indigo" as const },
  in_progress: { label: "In progress", tone: "amber" as const },
  ready: { label: "Ready to join", tone: "green" as const },
  joined: { label: "Joined", tone: "green" as const },
  withdrawn: { label: "Withdrawn", tone: "gray" as const },
};
const TASK_STATUS = {
  pending: { label: "Pending", tone: "amber" as const },
  completed: { label: "Done", tone: "green" as const },
  exception: { label: "Exception", tone: "red" as const },
  cancelled: { label: "Cancelled", tone: "gray" as const },
};
const OPEN = ["draft", "invited", "in_progress", "ready"];

export function PreboardingListPage() {
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [creating, setCreating] = useState(false);
  const list = useQuery({ queryKey: ["preboarding", "list", page, status, search], queryFn: () => preboardingApi.list({ page, status: status || undefined, search: search || undefined }) });
  return (
    <>
      <PageHeader
        title="Pre-boarding"
        description="People who accepted an offer and have not joined yet. They are not employees and have no HRMS access; they use a personal pre-joining link."
        actions={can(Perm.PREBOARDING_MANAGE) && <Button onClick={() => setCreating(true)}><Plus className="size-4" aria-hidden="true" /> Add future joiner</Button>}
      />
      <Card
        title="Future joiners"
        className="overflow-hidden [&>div:last-child]:p-0"
        actions={
          <div className="flex flex-wrap gap-2">
            <Input aria-label="Search" placeholder="Search name or e-mail" value={search} onChange={(e) => (setSearch(e.target.value), setPage(1))} />
            <Select aria-label="Filter by status" value={status} onChange={(e) => (setStatus(e.target.value), setPage(1))}>
              <option value="">All statuses</option>
              {Object.entries(PREBOARDING_STATUS).map(([v, s]) => <option key={v} value={v}>{s.label}</option>)}
            </Select>
          </div>
        }
      >
        {list.isLoading ? <TableSkeleton /> : list.error ? <ErrorState error={list.error} /> : !list.data?.items.length ? <EmptyState title="Nobody here yet" /> : (
          <>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-sm">
                <thead className="bg-slate-50">
                  <tr>
                    <th scope="col" className={tableHeader}>Name</th>
                    <th scope="col" className={tableHeader}>Joining</th>
                    <th scope="col" className={tableHeader}>Status</th>
                    <th scope="col" className={tableHeader}>Tasks</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {list.data.items.map((r) => (
                    <tr key={r.id}>
                      <td className="px-4 py-3"><Link className="font-medium text-brand-700 hover:underline" to={`/preboarding/${r.id}`}>{r.first_name} {r.last_name}</Link><p className="text-xs text-slate-500">{[r.department, r.designation].filter(Boolean).join(" · ")}</p></td>
                      <td className="px-4 py-3">{formatDate(r.planned_joining_date)}</td>
                      <td className="px-4 py-3"><StatusPill status={r.status} map={PREBOARDING_STATUS} /></td>
                      <td className="px-4 py-3 text-xs">
                        {r.tasks_done}/{r.tasks_total} done
                        {r.tasks_overdue > 0 && <span className="ml-2 text-danger">{r.tasks_overdue} overdue</span>}
                        {r.exceptions > 0 && <span className="ml-2 text-danger">{r.exceptions} exception(s)</span>}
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
      {creating && <CreateDialog onClose={() => setCreating(false)} />}
    </>
  );
}

function CreateDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const { departments, locations } = useOrgOptions();
  const [form, setForm] = useState<PreboardingCreate>({ first_name: "", last_name: "", personal_email: "", employment_type: "full_time", planned_joining_date: "", use_template: true });
  const create = useMutation({ mutationFn: () => preboardingApi.create(form), onSuccess: (r) => navigate(`/preboarding/${r.id}`), onError: (e) => toast(errorMessage(e, "Could not save"), "error") });
  const f = <K extends keyof PreboardingCreate>(k: K, v: PreboardingCreate[K]) => setForm({ ...form, [k]: v });
  return (
    <Dialog title="Add a future joiner" onClose={onClose} wide>
      <form className="grid gap-4 sm:grid-cols-2" noValidate onSubmit={(e) => (e.preventDefault(), create.mutate())}>
        <Field label="First name" htmlFor="pb-first" required><Input id="pb-first" maxLength={100} value={form.first_name} onChange={(e) => f("first_name", e.target.value)} /></Field>
        <Field label="Last name" htmlFor="pb-last" required><Input id="pb-last" maxLength={100} value={form.last_name} onChange={(e) => f("last_name", e.target.value)} /></Field>
        <Field label="Personal e-mail" htmlFor="pb-email" required hint="The pre-joining link is sent here."><Input id="pb-email" type="email" value={form.personal_email} onChange={(e) => f("personal_email", e.target.value)} /></Field>
        <Field label="Joining date" htmlFor="pb-date" required><Input id="pb-date" type="date" value={form.planned_joining_date} onChange={(e) => f("planned_joining_date", e.target.value)} /></Field>
        <Field label="Department" htmlFor="pb-dept"><Select id="pb-dept" value={form.department_id ?? ""} onChange={(e) => f("department_id", e.target.value || null)}><option value="">—</option>{departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</Select></Field>
        <Field label="Location" htmlFor="pb-loc"><Select id="pb-loc" value={form.location_id ?? ""} onChange={(e) => f("location_id", e.target.value || null)}><option value="">—</option>{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</Select></Field>
        <Field label="Employment type" htmlFor="pb-type"><Select id="pb-type" value={form.employment_type} onChange={(e) => f("employment_type", e.target.value)}>{Object.entries(EMPLOYMENT_TYPE_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></Field>
        <label className="flex items-center gap-2 self-end text-sm"><input type="checkbox" checked={form.use_template} onChange={(e) => f("use_template", e.target.checked)} /> Add tasks from the matching pre-boarding template</label>
        <Field label="Joining instructions (shown to the joiner)" htmlFor="pb-ins" className="sm:col-span-2"><Textarea id="pb-ins" rows={2} maxLength={5000} value={form.joining_instructions ?? ""} onChange={(e) => f("joining_instructions", e.target.value)} /></Field>
        <Field label="Internal notes (HR only, never shown to the joiner)" htmlFor="pb-notes" className="sm:col-span-2"><Textarea id="pb-notes" rows={2} maxLength={5000} value={form.internal_notes ?? ""} onChange={(e) => f("internal_notes", e.target.value)} /></Field>
        <div className="flex justify-end gap-3 sm:col-span-2">
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" disabled={!form.first_name.trim() || !form.last_name.trim() || !form.personal_email || !form.planned_joining_date} loading={create.isPending}>Save</Button>
        </div>
      </form>
    </Dialog>
  );
}

export function PreboardingDetailPage() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const { can } = useAuth();
  const rec = useQuery({ queryKey: ["preboarding", id], queryFn: () => preboardingApi.get(id) });
  const [dialog, setDialog] = useState<null | "invite" | "revoke" | "withdraw" | "join" | "task" | { exception: PreboardingTask }>(null);
  const set = (d: PreboardingDetail) => (qc.setQueryData(["preboarding", id], d), qc.invalidateQueries({ queryKey: ["preboarding", "list"] }));
  const fail = (e: unknown) => toast(errorMessage(e, "That did not work"), "error");
  const act = useMutation({
    mutationFn: (a: "invite" | "revoke" | "withdraw") => (a === "invite" ? preboardingApi.invite(id) : a === "revoke" ? preboardingApi.revoke(id) : preboardingApi.withdraw(id)),
    onSuccess: (d, a) => (set(d), setDialog(null), toast(a === "invite" ? "Pre-joining link sent. Earlier links no longer work." : a === "revoke" ? "Portal access revoked." : "Marked as withdrawn.")),
    onError: (e) => (setDialog(null), fail(e)),
  });
  const task = useMutation({
    mutationFn: ({ t, action, note }: { t: PreboardingTask; action: "complete" | "reopen" | "exception" | "cancel"; note?: string }) => preboardingApi.taskAction(id, t.id, { action, note: note || null }),
    onSuccess: (d) => (set(d), setDialog(null)),
    onError: fail,
  });
  if (rec.isLoading) return <LoadingState />;
  if (rec.error) return <ErrorState error={rec.error} />;
  const r = rec.data!;
  const manage = can(Perm.PREBOARDING_MANAGE);
  const open = OPEN.includes(r.status);
  const activeInvite = r.invitations.find((i) => i.active);
  return (
    <>
      <PageHeader
        title={`${r.first_name} ${r.last_name}`}
        description={<span className="flex flex-wrap items-center gap-2"><StatusPill status={r.status} map={PREBOARDING_STATUS} /> Joining {formatDate(r.planned_joining_date)}</span>}
        actions={manage && open && (
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" onClick={() => setDialog("withdraw")}><Ban className="size-4" aria-hidden="true" /> Withdrawn</Button>
            {activeInvite && <Button variant="secondary" onClick={() => setDialog("revoke")}><XCircle className="size-4" aria-hidden="true" /> Revoke link</Button>}
            <Button variant="secondary" onClick={() => setDialog("invite")}><Mail className="size-4" aria-hidden="true" /> {r.invitations.length ? "Send a new link" : "Send pre-joining link"}</Button>
            <Button onClick={() => setDialog("join")}><UserCheck className="size-4" aria-hidden="true" /> Complete joining</Button>
          </div>
        )}
      />
      {r.status === "joined" && r.employee_id && <div className="mb-4"><Alert tone="green">Joined {formatDateTime(r.joined_at)}. <Link className="underline" to={`/employees/${r.employee_id}`}>Open the employee record</Link>.</Alert></div>}
      {open && new Date(`${r.planned_joining_date}T23:59:59`) < new Date() && <div className="mb-4"><Alert>The joining date has passed. Joining is never automatic: complete it or update the date.</Alert></div>}
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="min-w-0 space-y-6 lg:col-span-2">
          <Card title="Tasks" actions={manage && open && <Button variant="secondary" onClick={() => setDialog("task")}><Plus className="size-4" aria-hidden="true" /> Add task</Button>}>
            {!r.tasks.length ? <EmptyState title="No tasks" /> : (
              <ul className="divide-y divide-slate-100">
                {r.tasks.map((t) => (
                  <li key={t.id} className="flex flex-wrap items-start justify-between gap-3 py-3">
                    <div className="min-w-0">
                      <p className="font-medium">{t.title} <Badge tone={t.owner === "candidate" ? "indigo" : "gray"}>{t.owner === "candidate" ? "Joiner" : "HR"}</Badge></p>
                      <p className="text-xs text-slate-500">
                        {t.kind === "document" ? `Document: ${t.document_category ?? "—"}` : t.kind === "information" ? "Information" : "Task"}
                        {t.assignee && ` · ${t.assignee}`}
                        {t.due_date && ` · due ${formatDate(t.due_date)}`}
                        {t.overdue && <span className="text-danger"> · overdue</span>}
                        {t.completed_by_candidate && " · completed by the joiner"}
                      </p>
                      {t.response_text && <p className="mt-1 text-sm text-slate-700">{t.response_text}</p>}
                      {t.exception_note && <p className="mt-1 flex items-center gap-1 text-xs text-danger"><TriangleAlert className="size-3" aria-hidden="true" /> {t.exception_note}</p>}
                    </div>
                    <div className="flex flex-wrap items-center gap-1">
                      <StatusPill status={t.status} map={TASK_STATUS} />
                      {t.has_file && manage && <Button variant="ghost" onClick={() => preboardingApi.taskFile(r.id, t.id, `${t.title}`).catch(fail)}><Download className="size-4" aria-hidden="true" /> File</Button>}
                      {manage && open && t.status !== "completed" && t.status !== "cancelled" && (
                        <>
                          <Button variant="ghost" onClick={() => task.mutate({ t, action: "complete", note: t.kind === "document" && !t.has_file ? "Completed by HR without upload" : undefined })}><CheckCircle2 className="size-4" aria-hidden="true" /> Done</Button>
                          <Button variant="ghost" onClick={() => setDialog({ exception: t })}>Exception</Button>
                        </>
                      )}
                      {manage && open && (t.status === "completed" || t.status === "exception") && <Button variant="ghost" onClick={() => task.mutate({ t, action: "reopen" })}><RotateCcw className="size-4" aria-hidden="true" /> Reopen</Button>}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
        <div className="space-y-6">
          <Card title="Details">
            <dl className="space-y-2 text-sm">
              <div><dt className="text-slate-500">Personal e-mail</dt><dd className="break-all">{r.personal_email}</dd></div>
              {r.phone && <div><dt className="text-slate-500">Phone</dt><dd>{r.phone}</dd></div>}
              <div><dt className="text-slate-500">Role</dt><dd>{[r.designation, r.department, r.location].filter(Boolean).join(" · ") || "—"}</dd></div>
              <div><dt className="text-slate-500">Employment type</dt><dd>{EMPLOYMENT_TYPE_LABELS[r.employment_type as keyof typeof EMPLOYMENT_TYPE_LABELS] ?? r.employment_type}</dd></div>
              <div><dt className="text-slate-500">HR owner</dt><dd>{r.hr_owner ?? "—"}</dd></div>
              <div><dt className="text-slate-500">Manager</dt><dd>{r.manager ?? "—"}</dd></div>
              {r.joining_instructions && <div><dt className="text-slate-500">Joining instructions</dt><dd className="whitespace-pre-line">{r.joining_instructions}</dd></div>}
              {r.internal_notes && <div><dt className="text-slate-500">Internal notes (HR only)</dt><dd className="whitespace-pre-line">{r.internal_notes}</dd></div>}
            </dl>
          </Card>
          <Card title="Pre-joining link">
            {!r.invitations.length ? <p className="text-sm text-slate-500">Not sent yet.</p> : (
              <ul className="space-y-2 text-sm">
                {r.invitations.map((i) => (
                  <li key={i.id}>
                    <Badge tone={i.active ? "green" : "gray"}>{i.active ? "Active" : i.revoked_at ? "Revoked" : "Expired"}</Badge>{" "}
                    <span className="text-xs text-slate-500">sent {formatDateTime(i.created_at)} · expires {formatDateTime(i.expires_at)}{i.last_used_at && ` · last opened ${formatDateTime(i.last_used_at)}`}</span>
                  </li>
                ))}
              </ul>
            )}
            <p className="mt-2 text-xs text-slate-500">The link is personal and expires. Sending a new one stops the old one.</p>
          </Card>
          {r.possible_duplicates.length > 0 && (
            <Card title="Possible existing employees">
              <ul className="space-y-1 text-sm">{r.possible_duplicates.map((d) => <li key={d.employee_id}><Link className="text-brand-700 hover:underline" to={`/employees/${d.employee_id}`}>{d.name} ({d.employee_code})</Link> <span className="text-xs text-slate-500">— {d.reason}</span></li>)}</ul>
              <p className="mt-2 text-xs text-slate-500">If this is the same person (e.g. a rehire), link that employee when completing the joining.</p>
            </Card>
          )}
        </div>
      </div>
      {dialog === "invite" && (
        <ConfirmDialog title="Send the pre-joining link?" confirmLabel="Send" tone="primary" busy={act.isPending} onConfirm={() => act.mutate("invite")} onCancel={() => setDialog(null)}>
          A personal link is e-mailed to {r.personal_email}. It shows only their own joining details and tasks. Any earlier link stops working.
        </ConfirmDialog>
      )}
      {dialog === "revoke" && <ConfirmDialog title="Revoke portal access?" confirmLabel="Revoke" busy={act.isPending} onConfirm={() => act.mutate("revoke")} onCancel={() => setDialog(null)}>The current link and any open portal session stop working immediately.</ConfirmDialog>}
      {dialog === "withdraw" && <ConfirmDialog title="Mark as withdrawn?" confirmLabel="Withdrawn" busy={act.isPending} onConfirm={() => act.mutate("withdraw")} onCancel={() => setDialog(null)}>The person will not join. Portal access ends and the record is kept for reference.</ConfirmDialog>}
      {dialog === "task" && <TaskDialog id={r.id} onDone={(d) => (set(d), setDialog(null))} onClose={() => setDialog(null)} />}
      {dialog && typeof dialog === "object" && <ExceptionDialog task={dialog.exception} busy={task.isPending} onSave={(note) => task.mutate({ t: dialog.exception, action: "exception", note })} onClose={() => setDialog(null)} />}
      {dialog === "join" && <JoinDialog record={r} onClose={() => setDialog(null)} onDone={set} />}
    </>
  );
}

function TaskDialog({ id, onDone, onClose }: { id: string; onDone: (d: PreboardingDetail) => void; onClose: () => void }) {
  const cats = useQuery({ queryKey: ["documents", "categories"], queryFn: documentsApi.categories });
  const [form, setForm] = useState({ title: "", owner: "candidate" as "candidate" | "hr", kind: "task", due_date: "", description: "", document_category_id: "" });
  const save = useMutation({
    mutationFn: () => preboardingApi.addTask(id, { ...form, due_date: form.due_date || null, description: form.description || null, document_category_id: form.document_category_id || null }),
    onSuccess: onDone,
    onError: (e) => toast(errorMessage(e, "Could not add the task"), "error"),
  });
  return (
    <Dialog title="Add a task" onClose={onClose}>
      <form className="space-y-4" noValidate onSubmit={(e) => (e.preventDefault(), save.mutate())}>
        <Field label="Title" htmlFor="pt-title" required><Input id="pt-title" maxLength={200} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Who does it" htmlFor="pt-owner"><Select id="pt-owner" value={form.owner} onChange={(e) => setForm({ ...form, owner: e.target.value as "candidate" | "hr" })}><option value="candidate">The joiner (in the portal)</option><option value="hr">HR</option></Select></Field>
          <Field label="Type" htmlFor="pt-kind"><Select id="pt-kind" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}><option value="task">Task</option><option value="information">Information to provide</option><option value="document">Document to upload</option></Select></Field>
          {form.kind === "document" && <Field label="Document category" htmlFor="pt-cat" required><Select id="pt-cat" value={form.document_category_id} onChange={(e) => setForm({ ...form, document_category_id: e.target.value })}><option value="">Choose…</option>{cats.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</Select></Field>}
          <Field label="Due date" htmlFor="pt-due"><Input id="pt-due" type="date" value={form.due_date} onChange={(e) => setForm({ ...form, due_date: e.target.value })} /></Field>
        </div>
        <Field label="Description" htmlFor="pt-desc"><Textarea id="pt-desc" rows={2} maxLength={2000} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></Field>
        <div className="flex justify-end gap-3">
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" disabled={form.title.trim().length < 2 || (form.kind === "document" && !form.document_category_id)} loading={save.isPending}>Add</Button>
        </div>
      </form>
    </Dialog>
  );
}

function ExceptionDialog({ task, busy, onSave, onClose }: { task: PreboardingTask; busy: boolean; onSave: (note: string) => void; onClose: () => void }) {
  const [note, setNote] = useState("");
  return (
    <Dialog title={`Exception: ${task.title}`} description="E.g. the document is not available yet. The note stays internal." onClose={onClose}>
      <Field label="Note" htmlFor="ex-note" required><Textarea id="ex-note" rows={3} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      <div className="mt-6 flex justify-end gap-3">
        <Button variant="secondary" onClick={onClose}>Cancel</Button>
        <Button disabled={!note.trim()} loading={busy} onClick={() => onSave(note)}>Save</Button>
      </div>
    </Dialog>
  );
}

function JoinDialog({ record, onClose, onDone }: { record: PreboardingDetail; onClose: () => void; onDone: (d: PreboardingDetail) => void }) {
  const { can } = useAuth();
  const openTasks = record.tasks.filter((t) => t.status === "pending" || t.status === "exception").length;
  const [form, setForm] = useState<JoinIn>({
    mode: record.possible_duplicates.length || !can(Perm.EMPLOYEES_CREATE) ? "link" : "create",
    employee_code: "",
    work_email: "",
    date_of_joining: record.planned_joining_date,
    start_onboarding: true,
    confirm_open_tasks: false,
    employee_id: record.possible_duplicates[0]?.employee_id ?? "",
  });
  const join = useMutation({
    mutationFn: () => preboardingApi.join(record.id, {
      ...form,
      employee_id: form.mode === "link" ? form.employee_id : null,
      employee_code: form.mode === "create" ? form.employee_code : null,
      work_email: form.mode === "create" ? form.work_email : null,
    }),
    onSuccess: (out) => {
      onDone(out.record);
      onClose();
      toast(`Joining completed. ${out.documents_moved} document(s) moved to the employee record.`);
      if (out.onboarding_error) toast(`Onboarding was not started: ${out.onboarding_error}`, "error");
    },
    onError: (e) => toast(errorMessage(e, "Joining could not be completed"), "error"),
  });
  const ready = form.mode === "link" ? !!form.employee_id : !!form.employee_code && !!form.work_email;
  return (
    <Dialog title="Complete joining" description="This is the only way a future joiner becomes an employee. Their pre-joining access ends; no user account is created automatically." onClose={onClose} wide>
      <form className="space-y-4" noValidate onSubmit={(e) => (e.preventDefault(), join.mutate())}>
        <fieldset className="flex flex-wrap gap-4 text-sm">
          <legend className="sr-only">Employee record</legend>
          <label className="flex items-center gap-2"><input type="radio" name="join-mode" disabled={!can(Perm.EMPLOYEES_CREATE)} checked={form.mode === "create"} onChange={() => setForm({ ...form, mode: "create" })} /> Create a new employee record</label>
          <label className="flex items-center gap-2"><input type="radio" name="join-mode" checked={form.mode === "link"} onChange={() => setForm({ ...form, mode: "link" })} /> Link an existing employee (e.g. a rehire)</label>
        </fieldset>
        {form.mode === "create" ? (
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Employee code" htmlFor="join-code" required><Input id="join-code" maxLength={30} value={form.employee_code ?? ""} onChange={(e) => setForm({ ...form, employee_code: e.target.value })} /></Field>
            <Field label="Work e-mail" htmlFor="join-email" required><Input id="join-email" type="email" value={form.work_email ?? ""} onChange={(e) => setForm({ ...form, work_email: e.target.value })} /></Field>
            <Field label="Date of joining" htmlFor="join-date"><Input id="join-date" type="date" value={form.date_of_joining ?? ""} onChange={(e) => setForm({ ...form, date_of_joining: e.target.value })} /></Field>
          </div>
        ) : (
          <Field label="Employee" htmlFor="join-emp">
            {record.possible_duplicates.length > 0 && (
              <Select id="join-emp-dup" aria-label="Likely match" className="mb-2" value={form.employee_id ?? ""} onChange={(e) => setForm({ ...form, employee_id: e.target.value })}>
                {record.possible_duplicates.map((d) => <option key={d.employee_id} value={d.employee_id}>{d.name} ({d.employee_code}) — {d.reason}</option>)}
              </Select>
            )}
            <EmployeePicker id="join-emp" value={form.employee_id ?? ""} onChange={(v) => setForm({ ...form, employee_id: v })} />
          </Field>
        )}
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form.start_onboarding} onChange={(e) => setForm({ ...form, start_onboarding: e.target.checked })} /> Start the onboarding checklist</label>
        {openTasks > 0 && (
          <label className="flex items-start gap-2 rounded-md bg-amber-50 p-3 text-sm">
            <input type="checkbox" className="mt-0.5" checked={form.confirm_open_tasks} onChange={(e) => setForm({ ...form, confirm_open_tasks: e.target.checked })} />
            {openTasks} pre-boarding task(s) are still open. Complete the joining anyway.
          </label>
        )}
        <div className="flex justify-end gap-3">
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" disabled={!ready || (openTasks > 0 && !form.confirm_open_tasks)} loading={join.isPending}>Complete joining</Button>
        </div>
      </form>
    </Dialog>
  );
}

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";

import { projectsApi, type Project, type Task } from "@/api/phase10";
import { Pagination } from "@/components/Pagination";
import { TabPanel, Tabs, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const PRIORITY_TONE = { urgent: "red", high: "amber", normal: "gray", low: "gray" } as const;
const pages = (total: number, size: number) => Math.max(1, Math.ceil(total / size));

export function ProjectsPage() {
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const [q, setQ] = useState("");
  const [creating, setCreating] = useState(false);
  const list = useQuery({ queryKey: ["projects", "list", page, q], queryFn: () => projectsApi.list({ page, q }) });
  return (
    <>
      <PageHeader title="Projects" description="Projects you belong to (or all, with company-wide access)." actions={can(Perm.PROJECTS_CREATE) && <Button onClick={() => setCreating(true)}>New project</Button>} />
      <Input aria-label="Search projects" placeholder="Search by name or key" className="mb-3 max-w-sm" value={q} onChange={(e) => (setQ(e.target.value), setPage(1))} />
      {list.isLoading ? <LoadingState /> : list.error || !list.data ? <ErrorState error={list.error} onRetry={() => list.refetch()} /> : !list.data.items.length ? (
        <EmptyState title="No projects" description="Projects you are a member of appear here." />
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {list.data.items.map((p) => (
            <Link key={p.id} to={`/projects/${p.id}`} className="rounded-xl border border-slate-200 bg-white p-4 hover:border-brand-300">
              <div className="flex items-center justify-between"><span className="font-semibold">{p.name}</span><Badge tone="gray">{p.key}</Badge></div>
              <p className="mt-1 text-xs text-slate-500">{p.status.replace("_", " ")}{p.target_date && ` · target ${formatDate(p.target_date)}`}</p>
              <div className="mt-3 h-2 rounded bg-slate-100" aria-label={`${p.tasks_done} of ${p.tasks_total} tasks done`}><div className="h-2 rounded bg-brand-500" style={{ width: `${p.tasks_total ? (100 * p.tasks_done) / p.tasks_total : 0}%` }} /></div>
              <p className="mt-1 text-xs text-slate-500">{p.tasks_done}/{p.tasks_total} done{p.tasks_overdue ? ` · ${p.tasks_overdue} overdue` : ""}</p>
            </Link>
          ))}
        </div>
      )}
      {list.data && <Pagination page={page} pages={pages(list.data.total, list.data.page_size)} pageSize={list.data.page_size} total={list.data.total} onPageChange={setPage} />}
      {creating && <NewProject onClose={() => setCreating(false)} />}
    </>
  );
}

function NewProject({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const [form, setForm] = useState({ key: "", name: "", description: "", target_date: "", track_time: false });
  const create = useMutation({
    mutationFn: () => projectsApi.create({ ...form, key: form.key.toUpperCase(), target_date: form.target_date || null }),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["projects"] }), toast("Project created; you are its owner."), onClose()),
    onError: (e) => toast(errorMessage(e, "Could not create the project"), "error"),
  });
  return (
    <Dialog title="New project" onClose={onClose}>
      <form className="grid gap-3" onSubmit={(e) => (e.preventDefault(), create.mutate())}>
        <Field label="Key (2–10 capital letters, used in task numbers)" htmlFor="pj-key"><Input id="pj-key" required pattern="[A-Za-z][A-Za-z0-9]{1,9}" value={form.key} onChange={(e) => setForm({ ...form, key: e.target.value })} /></Field>
        <Field label="Name" htmlFor="pj-name"><Input id="pj-name" required minLength={2} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
        <Field label="Description" htmlFor="pj-desc"><Textarea id="pj-desc" rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></Field>
        <Field label="Target date" htmlFor="pj-target"><Input id="pj-target" type="date" value={form.target_date} onChange={(e) => setForm({ ...form, target_date: e.target.value })} /></Field>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form.track_time} onChange={(e) => setForm({ ...form, track_time: e.target.checked })} /> Members log their own time on tasks</label>
        <Button type="submit" loading={create.isPending}>Create</Button>
      </form>
    </Dialog>
  );
}

export function ProjectPage() {
  const { id = "" } = useParams();
  const [tab, setTab] = useState("board");
  const p = useQuery({ queryKey: ["projects", "detail", id], queryFn: () => projectsApi.get(id) });
  if (p.isLoading) return <LoadingState />;
  if (p.error || !p.data) return <ErrorState error={p.error} onRetry={() => p.refetch()} />;
  const project = p.data;
  return (
    <>
      <PageHeader title={`${project.name} (${project.key})`} description={<>{project.status.replace("_", " ")} · your role: {project.my_role ?? "viewer (company access)"}{project.budget_visible && project.budget_amount && ` · budget ${project.budget_currency} ${project.budget_amount}`}</>} />
      <Tabs label="Project" active={tab} onChange={setTab} tabs={[{ id: "board", label: "Board" }, { id: "list", label: "List" }, { id: "milestones", label: "Milestones" }, { id: "people", label: "Members" }, { id: "report", label: "Report" }]} />
      <div className="mt-4">
        <TabPanel id={tab}>
          {tab === "board" && <Board project={project} />}
          {tab === "list" && <TaskList projectId={project.id} />}
          {tab === "milestones" && <Milestones project={project} />}
          {tab === "people" && <Members project={project} />}
          {tab === "report" && <Report projectId={project.id} />}
          {tab === "report" && ["owner", "manager"].includes(project.my_role ?? "") && <Workload projectId={project.id} />}
        </TabPanel>
      </div>
    </>
  );
}

const canEdit = (p: Project) => ["owner", "manager", "member"].includes(p.my_role ?? "");

function Board({ project }: { project: Project }) {
  const qc = useQueryClient();
  const [title, setTitle] = useState("");
  const add = useMutation({ mutationFn: () => projectsApi.createTask(project.id, { title }), onSuccess: () => (setTitle(""), qc.invalidateQueries({ queryKey: ["projects"] })), onError: (e) => toast(errorMessage(e, "Could not add the task"), "error") });
  return (
    <>
      {canEdit(project) && (
        <form className="mb-3 flex max-w-lg gap-2" onSubmit={(e: FormEvent) => (e.preventDefault(), add.mutate())}>
          <Input aria-label="New task title" placeholder="Add a task…" value={title} onChange={(e) => setTitle(e.target.value)} />
          <Button type="submit" disabled={!title.trim()}>Add</Button>
        </form>
      )}
      <div className="flex gap-3 overflow-x-auto pb-2" role="list" aria-label="Task board">
        {project.statuses?.filter((s) => s.active).map((s) => <BoardColumn key={s.id} project={project} statusId={s.id} label={s.label} />)}
      </div>
    </>
  );
}

function BoardColumn({ project, statusId, label }: { project: Project; statusId: string; label: string }) {
  const qc = useQueryClient();
  const [page, setPage] = useState(1);
  const tasks = useQuery({ queryKey: ["projects", "column", project.id, statusId, page], queryFn: () => projectsApi.tasks({ project_id: project.id, status_id: statusId, sort: "position", page, page_size: 20 }) });
  const move = useMutation({
    mutationFn: ({ t, to }: { t: Task; to: string }) => projectsApi.updateTask(t.id, { status_id: to, version: t.version }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["projects"] }),
    onError: (e) => toast(errorMessage(e, "The task cannot move there"), "error"),
  });
  return (
    <section role="listitem" aria-label={label} className="w-64 shrink-0 rounded-lg bg-slate-50 p-2">
      <h3 className="mb-2 flex justify-between text-xs font-semibold uppercase tracking-wide text-slate-500"><span>{label}</span><span>{tasks.data?.total ?? 0}</span></h3>
      <ul className="space-y-2">
        {tasks.data?.items.map((t) => (
          <li key={t.id} className="rounded-md border border-slate-200 bg-white p-2 text-sm">
            <Link className="font-medium hover:underline" to={`/projects/${project.id}/tasks/${t.id}`}>{t.title}</Link>
            <div className="mt-1 flex flex-wrap items-center gap-1 text-xs text-slate-500">
              <span>{t.ref}</span><Badge tone={PRIORITY_TONE[t.priority as keyof typeof PRIORITY_TONE] ?? "gray"}>{t.priority}</Badge>
              {t.due_date && <span>due {formatDate(t.due_date)}</span>}{t.assignee && <span>· {t.assignee.name}</span>}
            </div>
            {canEdit(project) && (
              <Select aria-label={`Move ${t.ref}`} className="mt-2 text-xs" value="" onChange={(e) => e.target.value && move.mutate({ t, to: e.target.value })}>
                <option value="">Move to…</option>
                {project.statuses?.filter((s) => s.active && s.id !== statusId).map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
              </Select>
            )}
          </li>
        ))}
      </ul>
      {(tasks.data?.total ?? 0) > 20 && <div className="mt-2 flex justify-between text-xs"><button type="button" disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</button><button type="button" disabled={page * 20 >= (tasks.data?.total ?? 0)} onClick={() => setPage(page + 1)}>Next</button></div>}
    </section>
  );
}

function TaskTable({ params }: { params: Record<string, string | boolean | undefined> }) {
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState("due");
  const tasks = useQuery({ queryKey: ["projects", "tasks", params, page, sort], queryFn: () => projectsApi.tasks({ ...params, sort, page, page_size: 25 }) });
  if (tasks.isLoading) return <LoadingState />;
  if (tasks.error || !tasks.data) return <ErrorState error={tasks.error} onRetry={() => tasks.refetch()} />;
  return (
    <Card title="Tasks" actions={<Select aria-label="Sort tasks" value={sort} onChange={(e) => setSort(e.target.value)}><option value="due">Due date</option><option value="priority">Priority</option><option value="updated">Recently updated</option></Select>}>
      {!tasks.data.items.length ? <EmptyState title="No tasks" /> : (
        <table className="w-full text-sm">
          <thead><tr className="text-left text-slate-500"><th className="py-2">Task</th><th>Status</th><th>Assignee</th><th>Due</th></tr></thead>
          <tbody>{tasks.data.items.map((t) => <tr key={t.id} className="border-t border-slate-100"><td className="py-2"><Link className="text-brand-700 hover:underline" to={`/projects/${t.project_id}/tasks/${t.id}`}>{t.ref} {t.title}</Link></td><td>{t.status.label}</td><td>{t.assignee?.name ?? "—"}</td><td>{t.due_date ? formatDate(t.due_date) : "—"}</td></tr>)}</tbody>
        </table>
      )}
      <Pagination page={page} pages={pages(tasks.data.total, 25)} pageSize={25} total={tasks.data.total} onPageChange={setPage} />
    </Card>
  );
}

function TaskList({ projectId }: { projectId: string }) {
  const [overdue, setOverdue] = useState(false);
  return (
    <>
      <label className="mb-2 flex items-center gap-2 text-sm"><input type="checkbox" checked={overdue} onChange={(e) => setOverdue(e.target.checked)} /> Overdue only</label>
      <TaskTable params={{ project_id: projectId, overdue: overdue || undefined }} />
    </>
  );
}

export function MyTasksPage() {
  return (
    <>
      <PageHeader title="My tasks" description="Open and finished tasks assigned to you across your projects." />
      <TaskTable params={{ mine: true }} />
    </>
  );
}

function Milestones({ project }: { project: Project }) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [due, setDue] = useState("");
  const add = useMutation({ mutationFn: () => projectsApi.addMilestone(project.id, { name, due_date: due || null }), onSuccess: () => (setName(""), setDue(""), qc.invalidateQueries({ queryKey: ["projects", "detail", project.id] })), onError: (e) => toast(errorMessage(e, "Could not add the milestone"), "error") });
  const manage = ["owner", "manager"].includes(project.my_role ?? "");
  return (
    <Card title="Milestones">
      <ul className="space-y-2 text-sm">
        {project.milestones?.map((m) => (
          <li key={m.id} className="flex flex-wrap items-center gap-2"><span className="font-medium">{m.name}</span>{m.due_date && <span className="text-slate-500">due {formatDate(m.due_date)}</span>}<Badge tone={m.status === "completed" ? "green" : "gray"}>{m.status}</Badge><span className="text-xs text-slate-500">{m.tasks_done}/{m.tasks_total} tasks</span></li>
        ))}
      </ul>
      {manage && (
        <form className="mt-3 flex flex-wrap gap-2" onSubmit={(e: FormEvent) => (e.preventDefault(), add.mutate())}>
          <Input aria-label="Milestone name" placeholder="Milestone name" value={name} onChange={(e) => setName(e.target.value)} />
          <Input aria-label="Milestone due date" type="date" value={due} onChange={(e) => setDue(e.target.value)} />
          <Button type="submit" disabled={name.trim().length < 2}>Add milestone</Button>
        </form>
      )}
    </Card>
  );
}

function Members({ project }: { project: Project }) {
  return (
    <Card title="Members">
      <ul className="divide-y divide-slate-100 text-sm">{project.members?.map((m) => <li key={m.user_id} className="flex justify-between py-2"><span>{m.name}</span><Badge tone="gray">{m.role}</Badge></li>)}</ul>
      <p className="mt-2 text-xs text-slate-500">Adding members from this screen is not available yet; project owners and managers can add members through the API (<code>PUT /projects/:id/members</code>).</p>
    </Card>
  );
}

function Report({ projectId }: { projectId: string }) {
  const r = useQuery({ queryKey: ["projects", "report", projectId], queryFn: () => projectsApi.report(projectId) });
  const a = useQuery({ queryKey: ["projects", "activity", projectId], queryFn: () => projectsApi.activity(projectId) });
  if (r.isLoading) return <LoadingState />;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card title="Tasks by status">
        <table className="w-full text-sm"><tbody>{r.data?.by_status.map((s) => <tr key={s.status} className="border-t border-slate-100"><td className="py-1">{s.status}</td><td className="text-right tabular-nums">{s.count}</td></tr>)}</tbody></table>
        <p className="mt-2 text-sm">Overdue: {r.data?.overdue ?? 0}</p>
        {r.data?.effort && <p className="text-sm">Estimated {r.data.effort.estimate_hours} h · logged {r.data.effort.logged_hours} h</p>}
      </Card>
      <Card title="Recent activity">
        <ul className="space-y-1 text-xs text-slate-600">{a.data?.map((x, i) => <li key={i}>{formatDateTime(x.at)} — {x.actor ?? "System"}: {x.action.replaceAll("_", " ")}</li>)}</ul>
      </Card>
    </div>
  );
}

/** Open work and availability per member (owners and managers). Not a productivity measure. */
function Workload({ projectId }: { projectId: string }) {
  const w = useQuery({ queryKey: ["projects", "workload", projectId], queryFn: () => projectsApi.workload(projectId) });
  if (w.isLoading || !w.data?.length) return null;
  return (
    <Card title="Workload and availability" className="mt-4">
      <div className="overflow-x-auto">
        <table className="min-w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-slate-500">
              <th scope="col" className="py-1 pr-3">Member</th><th scope="col" className="py-1 pr-3 text-right">Open</th><th scope="col" className="py-1 pr-3 text-right">Overdue</th>
              <th scope="col" className="py-1 pr-3 text-right">Estimate (h)</th><th scope="col" className="py-1 text-right">On approved leave, next 14 days</th>
            </tr>
          </thead>
          <tbody>
            {w.data.map((r) => (
              <tr key={r.user_id ?? "none"} className="border-t border-slate-100">
                <td className="py-1.5 pr-3">{r.name}</td>
                <td className="py-1.5 pr-3 text-right tabular-nums">{r.open_tasks}</td>
                <td className="py-1.5 pr-3 text-right tabular-nums">{r.overdue_tasks}</td>
                <td className="py-1.5 pr-3 text-right tabular-nums">{r.open_estimate_hours}</td>
                <td className="py-1.5 text-right tabular-nums">{r.away_days_next_14 === null ? "—" : `${r.away_days_next_14} days`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-xs text-slate-500">Leave shows only as a number of days — never the type or reason.</p>
    </Card>
  );
}

export function TaskPage() {
  const { tid = "" } = useParams();
  const qc = useQueryClient();
  const t = useQuery({ queryKey: ["projects", "task", tid], queryFn: () => projectsApi.task(tid) });
  const comments = useQuery({ queryKey: ["projects", "comments", tid], queryFn: () => projectsApi.comments(tid) });
  const [body, setBody] = useState("");
  const add = useMutation({ mutationFn: () => projectsApi.addComment(tid, body), onSuccess: (d) => (qc.setQueryData(["projects", "comments", tid], d), setBody("")), onError: (e) => toast(errorMessage(e, "Could not comment"), "error") });
  if (t.isLoading) return <LoadingState />;
  if (t.error || !t.data) return <ErrorState error={t.error} onRetry={() => t.refetch()} />;
  const task = t.data;
  return (
    <>
      <PageHeader title={`${task.ref} ${task.title}`} description={<>{task.status.label} · {task.priority}{task.due_date && ` · due ${formatDate(task.due_date)}`}{task.assignee && ` · ${task.assignee.name}`}</>} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Details">
          <p className="whitespace-pre-wrap text-sm">{task.description || "No description."}</p>
          {task.dependencies.length > 0 && <p className="mt-3 text-sm">Depends on: {task.dependencies.map((d) => d.ref).join(", ")}</p>}
          {task.subtasks.length > 0 && <p className="mt-1 text-sm">Subtasks: {task.subtasks.map((s) => s.ref).join(", ")}</p>}
        </Card>
        <Card title="Comments">
          <ul className="mb-3 space-y-2 text-sm">{comments.data?.map((c) => <li key={c.id}><span className="text-xs text-slate-500">{c.author} · {formatDateTime(c.created_at)}</span><p className="whitespace-pre-wrap">{c.body}</p></li>)}</ul>
          <form className="flex gap-2" onSubmit={(e: FormEvent) => (e.preventDefault(), add.mutate())}><Input aria-label="Comment" value={body} onChange={(e) => setBody(e.target.value)} /><Button type="submit" disabled={!body.trim()}>Comment</Button></form>
        </Card>
      </div>
    </>
  );
}

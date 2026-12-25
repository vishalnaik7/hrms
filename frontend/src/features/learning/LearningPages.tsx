import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { ApiError } from "@/api/client";
import { employeesApi } from "@/api/endpoints";
import { delegationApi, draftsApi, engagementApi, learningApi, type Course, type DraftResult, type EnrolmentRow } from "@/api/phase14";
import { Pagination } from "@/components/Pagination";
import { TabPanel, Tabs, toast } from "@/components/feedback";
import { Alert, Badge, Button, buttonClass, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { BarChartCard } from "@/features/dashboard/BarChartCard";
import { formatDate } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const err = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

// --- Learning ------------------------------------------------------------------------------------

function Catalogue() {
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const courses = useQuery({ queryKey: ["courses", q, page], queryFn: () => learningApi.courses(q, page) });
  const enrol = useMutation({
    mutationFn: (id: string) => learningApi.enrol(id),
    onSuccess: () => (toast("Enrolled"), qc.invalidateQueries({ queryKey: ["enrolments"] }), qc.invalidateQueries({ queryKey: ["courses"] })),
    onError: (e) => toast(err(e, "Could not enrol"), "error"),
  });
  return (
    <div className="space-y-4">
      <Field label="Search courses" htmlFor="course-q"><Input id="course-q" value={q} onChange={(e) => (setQ(e.target.value), setPage(1))} /></Field>
      {courses.isLoading ? <LoadingState /> : courses.error ? <ErrorState error={courses.error} /> : !courses.data?.items.length ? <EmptyState title="No courses" /> : (
        <>
          <div className="grid gap-4 md:grid-cols-2">
            {courses.data.items.map((c) => (
              <Card key={c.id} title={c.title} actions={c.status !== "published" ? <Badge>{c.status}</Badge> : undefined}>
                <p className="text-sm text-slate-600">{c.description || "No description."}</p>
                <p className="mt-2 text-xs text-slate-500">{[c.category, c.format, c.duration_hours && `${c.duration_hours} h`, c.provider].filter(Boolean).join(" · ")}</p>
                {c.skills.length > 0 && <p className="mt-1 text-xs text-slate-500">Skills: {c.skills.map((s) => `${s.skill} (level ${s.level})`).join(", ")}</p>}
                {c.url && <a className="mt-1 block text-xs text-brand-700 hover:underline" href={c.url} target="_blank" rel="noreferrer noopener">Course link</a>}
                <div className="mt-3 flex flex-wrap gap-2">
                  {c.status === "published" && <Button variant="secondary" loading={enrol.isPending && enrol.variables === c.id} onClick={() => enrol.mutate(c.id)}>Enrol</Button>}
                  <Link className={buttonClass("secondary")} to={`/learning/courses/${c.id}`}>Content & assessment</Link>
                </div>
              </Card>
            ))}
          </div>
          <Pagination page={page} pages={Math.max(1, Math.ceil(courses.data.total / courses.data.page_size))} total={courses.data.total} pageSize={courses.data.page_size} onPageChange={setPage} />
        </>
      )}
    </div>
  );
}

function EnrolmentTable({ scope, overdue = false }: { scope: "mine" | "team" | "all"; overdue?: boolean }) {
  const qc = useQueryClient();
  const [page, setPage] = useState(1);
  const rows = useQuery({ queryKey: ["enrolments", scope, overdue, page], queryFn: () => learningApi.enrolments(scope, page, overdue) });
  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: { action: "progress" | "complete" | "cancel"; progress?: number } }) => learningApi.updateEnrolment(id, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["enrolments"] }),
    onError: (e) => toast(err(e, "Could not update"), "error"),
  });
  if (rows.isLoading) return <LoadingState />;
  if (rows.error || !rows.data) return <ErrorState error={rows.error} />;
  if (!rows.data.items.length) return <EmptyState title="No training records" />;
  const open = (r: EnrolmentRow) => r.status === "enrolled" || r.status === "in_progress";
  return (
    <Card className="overflow-hidden [&>div]:p-0">
      <div className="overflow-x-auto">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className="bg-slate-50 text-left text-xs font-semibold text-slate-600 uppercase">
            <tr><th scope="col" className="px-4 py-3">Course</th>{scope !== "mine" && <th scope="col" className="px-4 py-3">Employee</th>}<th scope="col" className="px-4 py-3">Status</th><th scope="col" className="px-4 py-3">Due</th><th scope="col" className="px-4 py-3">Certificate</th><th scope="col" className="px-4 py-3"><span className="sr-only">Actions</span></th></tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {rows.data.items.map((r) => (
              <tr key={r.id}>
                <td className="px-4 py-3">{r.course_title}<p className="text-xs text-slate-500">{r.source === "assigned" ? "Assigned" : "Self-enrolled"}</p></td>
                {scope !== "mine" && <td className="px-4 py-3">{r.employee_name}</td>}
                <td className="px-4 py-3"><Badge tone={r.status === "completed" ? "green" : r.overdue ? "red" : "amber"}>{r.overdue ? "overdue" : r.status.replace("_", " ")}</Badge> {open(r) && <span className="text-xs text-slate-500">{r.progress}%</span>}</td>
                <td className="px-4 py-3">{r.due_date ? formatDate(r.due_date) : "—"}</td>
                <td className="px-4 py-3 font-mono text-xs">{r.certificate_number ?? "—"}{r.certificate_expires_on && <p className="text-slate-500">expires {formatDate(r.certificate_expires_on)}</p>}</td>
                <td className="px-4 py-3 text-right">
                  {open(r) && (
                    <span className="flex justify-end gap-2">
                      <Button variant="secondary" onClick={() => update.mutate({ id: r.id, body: { action: "progress", progress: Math.min(100, r.progress + 25) } })}>+25%</Button>
                      <Button onClick={() => update.mutate({ id: r.id, body: { action: "complete" } })}>Complete</Button>
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pagination page={page} pages={Math.max(1, Math.ceil(rows.data.total / rows.data.page_size))} total={rows.data.total} pageSize={rows.data.page_size} onPageChange={setPage} />
    </Card>
  );
}

function TrainingDashboard() {
  const d = useQuery({ queryKey: ["learning-dashboard"], queryFn: learningApi.dashboard });
  if (d.isLoading) return <LoadingState />;
  if (d.error || !d.data) return <ErrorState error={d.error} />;
  return (
    <div className="space-y-4">
      <Card title={d.data.scope === "company" ? "Company training" : "Team training"}>
        <dl className="grid grid-cols-2 gap-4 sm:grid-cols-5 text-sm">
          {[["Assigned", d.data.assigned], ["Completed", d.data.completed], ["Open", d.data.open], ["Overdue", d.data.overdue], ["Completion rate", d.data.completion_rate === null ? "—" : `${d.data.completion_rate}%`]].map(([k, v]) => (
            <div key={k as string}><dt className="text-xs text-slate-500">{k}</dt><dd className="text-xl font-semibold tabular-nums">{v}</dd></div>
          ))}
        </dl>
      </Card>
      {d.data.by_course.length > 0 && <BarChartCard title="Completed by course" data={d.data.by_course.map((c) => ({ label: c.course, count: c.completed }))} valueLabel="Completed" exportName="training-by-course" />}
      <EnrolmentTable scope={d.data.scope === "company" ? "all" : "team"} overdue />
    </div>
  );
}

function AssignCourse({ courses }: { courses: Course[] }) {
  const [courseId, setCourseId] = useState("");
  const [q, setQ] = useState("");
  const [picked, setPicked] = useState<{ id: string; name: string }[]>([]);
  const [due, setDue] = useState("");
  const found = useQuery({ queryKey: ["assign-employees", q], queryFn: () => employeesApi.list({ q, page_size: 10 }), enabled: q.trim().length >= 2 });
  const assign = useMutation({
    mutationFn: () => learningApi.enrol(courseId, { employee_ids: picked.map((p) => p.id), due_date: due || null }),
    onSuccess: (r) => (toast(`${r.length} assigned`), setPicked([])),
    onError: (e) => toast(err(e, "Could not assign"), "error"),
  });
  return (
    <Card title="Assign training">
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Course" htmlFor="as-course"><Select id="as-course" value={courseId} onChange={(e) => setCourseId(e.target.value)}><option value="">Choose…</option>{courses.filter((c) => c.status === "published").map((c) => <option key={c.id} value={c.id}>{c.title}</option>)}</Select></Field>
        <Field label="Find people (2+ letters)" htmlFor="as-q"><Input id="as-q" value={q} onChange={(e) => setQ(e.target.value)} /></Field>
        <Field label="Due date" htmlFor="as-due"><Input id="as-due" type="date" value={due} onChange={(e) => setDue(e.target.value)} /></Field>
      </div>
      <div className="mt-2 flex flex-wrap gap-2">{found.data?.items.filter((e) => !picked.some((p) => p.id === e.id)).map((e) => <Button key={e.id} variant="secondary" onClick={() => setPicked([...picked, { id: e.id, name: e.full_name }])}>+ {e.full_name}</Button>)}</div>
      {picked.length > 0 && <p className="mt-2 text-sm">Selected: {picked.map((p) => p.name).join(", ")}</p>}
      <Button className="mt-3" disabled={!courseId || !picked.length} loading={assign.isPending} onClick={() => assign.mutate()}>Assign</Button>
    </Card>
  );
}

function CourseAdmin() {
  const qc = useQueryClient();
  const courses = useQuery({ queryKey: ["courses", "admin"], queryFn: () => learningApi.courses("", 1) });
  const [title, setTitle] = useState("");
  const [category, setCategory] = useState("");
  const [skills, setSkills] = useState("");
  const create = useMutation({
    mutationFn: () =>
      learningApi.createCourse({
        title,
        category: category || null,
        skills: skills.split(",").map((s) => s.trim()).filter(Boolean).map((s) => ({ skill: s, level: 3 })),
        status: "published",
      }),
    onSuccess: () => (toast("Course published"), setTitle(""), qc.invalidateQueries({ queryKey: ["courses"] })),
    onError: (e) => toast(err(e, "Could not create the course"), "error"),
  });
  const archive = useMutation({
    mutationFn: (id: string) => learningApi.updateCourse(id, { status: "archived" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["courses"] }),
    onError: (e) => toast(err(e, "Could not archive the course"), "error"),
  });
  return (
    <div className="space-y-4">
      <Card title="New course">
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Title" htmlFor="co-title"><Input id="co-title" value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
          <Field label="Category" htmlFor="co-cat"><Input id="co-cat" value={category} onChange={(e) => setCategory(e.target.value)} /></Field>
          <Field label="Skills gained (comma-separated, level 3)" htmlFor="co-skills"><Input id="co-skills" value={skills} onChange={(e) => setSkills(e.target.value)} /></Field>
        </div>
        <Button className="mt-3" disabled={title.trim().length < 3} loading={create.isPending} onClick={() => create.mutate()}>Publish course</Button>
      </Card>
      {courses.isLoading ? <LoadingState /> : courses.error || !courses.data ? <ErrorState error={courses.error} /> : (
        <>
          <AssignCourse courses={courses.data.items} />
          <Card title="Courses">
            {!courses.data.items.length ? <p className="text-sm text-slate-500">No courses yet.</p> : (
              <ul className="divide-y divide-slate-100 text-sm">
                {courses.data.items.map((c) => (
                  <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                    <span>{c.title} <Badge>{c.status}</Badge> <span className="text-xs text-slate-500">{c.enrolled} open · {c.completed} completed</span></span>
                    {c.status !== "archived" && <Button variant="ghost" loading={archive.isPending && archive.variables === c.id} onClick={() => archive.mutate(c.id)}>Archive</Button>}
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </>
      )}
    </div>
  );
}

export function LearningPage() {
  const { can, canAny } = useAuth();
  const [tab, setTab] = useState("catalogue");
  const lead = canAny(Perm.EMPLOYEES_READ_TEAM, Perm.LEARNING_READ_ALL, Perm.LEARNING_MANAGE);
  const tabs = [
    { id: "catalogue", label: "Catalogue" },
    { id: "mine", label: "My training" },
    ...(lead ? [{ id: "dashboard", label: "Team dashboard" }] : []),
    ...(can(Perm.LEARNING_MANAGE) ? [{ id: "manage", label: "Manage courses" }] : []),
  ];
  return (
    <>
      <PageHeader title="Learning" description="Courses, your training history and certificates." />
      <Tabs label="Learning" tabs={tabs} active={tab} onChange={setTab} />
      <TabPanel id={tab}>
        <div className="mt-4">
          {tab === "catalogue" && <Catalogue />}
          {tab === "mine" && <EnrolmentTable scope="mine" />}
          {tab === "dashboard" && <TrainingDashboard />}
          {tab === "manage" && <CourseAdmin />}
        </div>
      </TabPanel>
    </>
  );
}

// --- Engagement ----------------------------------------------------------------------------------

export function EngagementPage() {
  const qc = useQueryClient();
  const trend = useQuery({ queryKey: ["engagement-trend"], queryFn: engagementApi.trend });
  const plans = useQuery({ queryKey: ["engagement-plans"], queryFn: engagementApi.plans });
  const [title, setTitle] = useState("");
  const [finding, setFinding] = useState("");
  const [action, setAction] = useState("");
  const save = useMutation({
    mutationFn: () => engagementApi.savePlan({ survey_id: null, department_id: null, title, finding, actions: action ? [{ title: action, owner_user_id: null, due_date: null, done: false }] : [] }),
    onSuccess: () => (toast("Action plan saved"), setTitle(""), setFinding(""), setAction(""), qc.invalidateQueries({ queryKey: ["engagement-plans"] })),
    onError: (e) => toast(err(e, "Could not save"), "error"),
  });
  const toggle = useMutation({
    mutationFn: ({ id, i }: { id: string; i: number }) => {
      const p = plans.data!.find((x) => x.id === id)!;
      return engagementApi.savePlan({ ...p, actions: p.actions.map((a, j) => (j === i ? { ...a, done: !a.done } : a)) }, id);
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["engagement-plans"] }),
    onError: (e) => toast(err(e, "Could not update the action"), "error"),
  });
  return (
    <>
      <PageHeader title="Engagement" description="Engagement scores from your engagement and pulse surveys, and the actions you take on them." />
      {trend.isLoading ? <LoadingState /> : trend.error || !trend.data ? <ErrorState error={trend.error} /> : (
        <div className="space-y-4">
          <Card title="Engagement trend">
            <p className="text-sm">Latest score: <strong>{trend.data.latest_score ?? "—"}</strong>{trend.data.change !== null && ` (${trend.data.change > 0 ? "+" : ""}${trend.data.change} since the previous survey)`}</p>
            <p className="mt-1 text-xs text-slate-500">{trend.data.definition}</p>
            {!trend.data.points.length && <p className="mt-2 text-sm text-slate-500">No engagement or pulse survey yet.</p>}
            <ul className="mt-3 space-y-1 text-sm">
              {trend.data.points.map((p) => (
                <li key={p.survey_id}>{formatDate(p.date)} — {p.title}: {p.hidden ? <span className="text-slate-500">hidden ({p.responses} responses, fewer than {p.min_group_size})</span> : <strong className={p.low ? "text-danger" : undefined}>{p.score ?? "—"}</strong>}</li>
              ))}
            </ul>
          </Card>
          {trend.data.points.some((p) => p.score !== null) && <BarChartCard title="Score by survey" data={trend.data.points.filter((p) => p.score !== null).map((p) => ({ label: p.title, count: p.score! }))} orientation="vertical" valueLabel="Score" exportName="engagement-trend" />}
          {trend.data.points.length > 0 && <DepartmentScoresCard surveys={trend.data.points.map((p) => ({ id: p.survey_id, title: p.title }))} />}
        </div>
      )}
      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Card title="New action plan">
          <div className="space-y-3">
            <Field label="Title" htmlFor="ap-title"><Input id="ap-title" value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
            <Field label="Finding" htmlFor="ap-finding"><Textarea id="ap-finding" rows={3} value={finding} onChange={(e) => setFinding(e.target.value)} /></Field>
            <Field label="First action" htmlFor="ap-action"><Input id="ap-action" value={action} onChange={(e) => setAction(e.target.value)} /></Field>
            <Button disabled={title.length < 3 || finding.length < 10} loading={save.isPending} onClick={() => save.mutate()}>Save</Button>
          </div>
        </Card>
        <Card title="Action plans">
          {plans.isLoading ? <LoadingState /> : plans.error || !plans.data ? <ErrorState error={plans.error} /> : !plans.data.length ? <p className="text-sm text-slate-500">No action plans yet.</p> : (
            <ul className="space-y-3 text-sm">
              {plans.data.map((p) => (
                <li key={p.id}>
                  <p className="font-medium">{p.title} <Badge>{p.status.replace("_", " ")}</Badge></p>
                  <p className="text-slate-600">{p.finding}</p>
                  <ul className="mt-1 space-y-1">{p.actions.map((a, i) => <li key={i}><label className="flex items-center gap-2"><input type="checkbox" checked={a.done} onChange={() => toggle.mutate({ id: p.id, i })} />{a.title}{a.due_date && ` · due ${formatDate(a.due_date)}`}</label></li>)}</ul>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </>
  );
}

function DepartmentScoresCard({ surveys }: { surveys: { id: string; title: string }[] }) {
  const [surveyId, setSurveyId] = useState(surveys[surveys.length - 1]?.id ?? "");
  const d = useQuery({ queryKey: ["engagement-departments", surveyId], queryFn: () => engagementApi.departments(surveyId), enabled: Boolean(surveyId) });
  return (
    <Card title="By department">
      <Field label="Survey" htmlFor="eng-dept-survey">
        <Select id="eng-dept-survey" value={surveyId} onChange={(e) => setSurveyId(e.target.value)}>
          {surveys.map((s) => <option key={s.id} value={s.id}>{s.title}</option>)}
        </Select>
      </Field>
      {d.isLoading ? <LoadingState /> : d.error || !d.data ? <ErrorState error={d.error} /> : (
        <div className="mt-3 space-y-2 text-sm">
          <p className="text-xs text-slate-500">{d.data.note} Anonymous responses: {d.data.anonymous_responses} (not broken down).</p>
          {!d.data.departments.length ? (
            <p className="text-slate-500">No department has enough named responses to show a score.</p>
          ) : (
            <table className="min-w-full text-sm">
              <thead><tr className="text-left text-xs text-slate-500"><th scope="col" className="py-1 pr-3">Department</th><th scope="col" className="py-1 pr-3">Responses</th><th scope="col" className="py-1">Score</th></tr></thead>
              <tbody>
                {d.data.departments.map((r) => (
                  <tr key={r.department_id ?? "none"} className="border-t border-slate-100">
                    <td className="py-1 pr-3">{r.department}</td>
                    <td className="py-1 pr-3 tabular-nums">{r.responses}</td>
                    <td className={`py-1 tabular-nums ${r.low ? "text-danger" : ""}`}>{r.score ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {d.data.hidden_departments > 0 && <p className="text-xs text-slate-500">{d.data.hidden_departments} department(s) hidden to protect privacy.</p>}
        </div>
      )}
    </Card>
  );
}

// --- Approval delegation and SLA -----------------------------------------------------------------

export function DelegationCard() {
  const qc = useQueryClient();
  const { user } = useAuth();
  const list = useQuery({ queryKey: ["delegations"], queryFn: delegationApi.list });
  // Colleague search open to every user (name only, 2+ letters): picking a delegate no longer
  // needs users:read, and there is no "ask an administrator" dead end.
  const [q, setQ] = useState("");
  const [delegate, setDelegate] = useState<{ user_id: string; name: string } | null>(null);
  const found = useQuery({ queryKey: ["delegate-candidates", q], queryFn: () => delegationApi.candidates(q), enabled: q.trim().length >= 2 && !delegate });
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const create = useMutation({
    mutationFn: () => delegationApi.create({ delegate_user_id: delegate!.user_id, starts_on: from, ends_on: to }),
    onSuccess: () => (toast("Delegation saved"), setDelegate(null), setQ(""), qc.invalidateQueries({ queryKey: ["delegations"] })),
    onError: (e) => toast(err(e, "Could not save the delegation"), "error"),
  });
  const revoke = useMutation({
    mutationFn: delegationApi.revoke,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["delegations"] }),
    onError: (e) => toast(err(e, "Could not revoke the delegation"), "error"),
  });
  return (
    <Card title="Delegation (out of office)">
      <p className="text-sm text-slate-600">Let a colleague decide your personal workflow approvals for a period (up to 92 days). Approvals addressed to a role are not delegated.</p>
      <div className="mt-3 grid gap-3 sm:grid-cols-4 sm:items-end">
        <Field label="Delegate (type 2+ letters of a name)" htmlFor="dl-user">
          <Input id="dl-user" value={delegate ? delegate.name : q} onChange={(e) => (setDelegate(null), setQ(e.target.value))} />
        </Field>
        <Field label="From" htmlFor="dl-from"><Input id="dl-from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></Field>
        <Field label="To" htmlFor="dl-to"><Input id="dl-to" type="date" value={to} onChange={(e) => setTo(e.target.value)} /></Field>
        <Button disabled={!delegate || !from || !to} loading={create.isPending} onClick={() => create.mutate()}>Delegate</Button>
      </div>
      {!delegate && found.data && (
        found.data.length ? (
          <ul className="mt-2 flex flex-wrap gap-2">
            {found.data.map((c) => <li key={c.user_id}><Button variant="secondary" onClick={() => setDelegate(c)}>{c.name}</Button></li>)}
          </ul>
        ) : <p className="mt-2 text-sm text-slate-500">No active colleague matches.</p>
      )}
      {list.isLoading ? <LoadingState /> : list.error ? <ErrorState error={list.error} /> : (
        <ul className="mt-3 space-y-1 text-sm">
          {list.data?.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center gap-2">
              {d.delegator} → {d.delegate}, {formatDate(d.starts_on)} – {formatDate(d.ends_on)} {d.revoked_at ? <Badge>revoked</Badge> : d.delegator_user_id === user?.id && <Button variant="ghost" loading={revoke.isPending && revoke.variables === d.id} onClick={() => revoke.mutate(d.id)}>Revoke</Button>}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

export function SlaTable() {
  const sla = useQuery({ queryKey: ["workflow-sla"], queryFn: () => delegationApi.sla(90) });
  if (sla.isLoading) return <LoadingState />;
  if (sla.error || !sla.data) return <ErrorState error={sla.error} />;
  if (!sla.data.length) return <EmptyState title="No approvals in the last 90 days" />;
  return (
    <Card title="Approval SLA (last 90 days)" className="overflow-hidden [&>div:last-child]:p-0">
      <div className="overflow-x-auto">
        <table className="min-w-full text-sm">
          <thead className="bg-slate-50 text-left text-xs text-slate-600 uppercase"><tr>{["Workflow", "Decided", "Avg hours", "Within due time", "Pending", "Overdue", "Escalated/expired", "By delegate"].map((h) => <th key={h} scope="col" className="px-4 py-2">{h}</th>)}</tr></thead>
          <tbody className="divide-y divide-slate-100">
            {sla.data.map((r) => (
              <tr key={r.workflow_id}>
                <td className="px-4 py-2">{r.workflow}</td><td className="px-4 py-2 tabular-nums">{r.decided}</td><td className="px-4 py-2 tabular-nums">{r.avg_hours_to_decide ?? "—"}</td>
                <td className="px-4 py-2 tabular-nums">{r.within_sla_pct === null ? "—" : `${r.within_sla_pct}%`}</td><td className="px-4 py-2 tabular-nums">{r.pending}</td>
                <td className="px-4 py-2 tabular-nums">{r.overdue}</td><td className="px-4 py-2 tabular-nums">{r.escalated_or_expired}</td><td className="px-4 py-2 tabular-nums">{r.decided_by_delegate}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

// --- AI drafts -----------------------------------------------------------------------------------

export function DraftsPanel() {
  const { can } = useAuth();
  const [kind, setKind] = useState<"jd" | "questions" | "summary">(can(Perm.RECRUITMENT_MANAGE) ? "jd" : "summary");
  const [title, setTitle] = useState("");
  const [skills, setSkills] = useState("");
  const [result, setResult] = useState<DraftResult | null>(null);
  const run = useMutation({
    mutationFn: () => {
      const list = skills.split(",").map((s) => s.trim()).filter(Boolean);
      if (kind === "jd") return draftsApi.jobDescription({ title, skills: list, responsibilities: [] });
      if (kind === "questions") return draftsApi.interviewQuestions({ role: title, competencies: list, count: 5 });
      return draftsApi.reportSummary();
    },
    onSuccess: setResult,
    onError: (e) => toast(err(e, "Could not create the draft"), "error"),
  });
  return (
    <Card title="Drafts">
      <p className="text-sm text-slate-600">Drafts only: nothing is saved, published or decided. Review before using.</p>
      <div className="mt-3 grid gap-3 sm:grid-cols-3">
        <Field label="Draft" htmlFor="dr-kind">
          <Select id="dr-kind" value={kind} onChange={(e) => (setKind(e.target.value as typeof kind), setResult(null))}>
            {can(Perm.RECRUITMENT_MANAGE) && <option value="jd">Job description</option>}
            {can(Perm.RECRUITMENT_MANAGE) && <option value="questions">Interview questions</option>}
            <option value="summary">Dashboard summary</option>
          </Select>
        </Field>
        {kind !== "summary" && <Field label={kind === "jd" ? "Job title" : "Role"} htmlFor="dr-title"><Input id="dr-title" value={title} onChange={(e) => setTitle(e.target.value)} /></Field>}
        {kind !== "summary" && <Field label={kind === "jd" ? "Skills (comma-separated)" : "Competencies (comma-separated)"} htmlFor="dr-skills"><Input id="dr-skills" value={skills} onChange={(e) => setSkills(e.target.value)} /></Field>}
      </div>
      <Button className="mt-3" loading={run.isPending} disabled={kind !== "summary" && title.trim().length < 2} onClick={() => run.mutate()}>Create draft</Button>
      {result && (
        <div className="mt-4 space-y-2">
          <Alert tone={result.status === "answered" ? "green" : "red"}>{result.notice}</Alert>
          {result.draft && <pre className="overflow-x-auto rounded-lg bg-slate-50 p-3 text-xs whitespace-pre-wrap">{JSON.stringify(result.draft, null, 2)}</pre>}
        </div>
      )}
    </Card>
  );
}

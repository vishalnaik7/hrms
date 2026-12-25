import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import {
  assessmentApi,
  contentApi,
  pathsApi,
  type Assessment,
  type AssessmentWrite,
  type Attempt,
  type CourseModule,
  type LearningPath,
  type PathProgress,
  type QuestionKind,
  type QuestionWrite,
  type StepState,
} from "@/api/enablement";
import { learningApi } from "@/api/phase14";
import { Tabs, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate } from "@/utils/format";
import { Perm } from "@/utils/permissions";

import { EmployeePicker, errorText } from "./shared";

const STATE_TONE: Record<StepState, "green" | "blue" | "gray" | "indigo"> = { completed: "green", in_progress: "blue", locked: "gray", available: "indigo" };
const STATE_LABEL: Record<StepState, string> = { completed: "Done", in_progress: "In progress", locked: "Locked", available: "Ready to start" };

// --- Learning paths --------------------------------------------------------------------------------

function ProgressCard({ a, own }: { a: PathProgress; own: boolean }) {
  const qc = useQueryClient();
  const start = useMutation({
    mutationFn: (stepId: string) => pathsApi.startStep(a.id, stepId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["my-paths"] }),
    onError: (e) => toast(errorText(e, "Could not start this step"), "error"),
  });
  const cancel = useMutation({
    mutationFn: () => pathsApi.cancel(a.id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["my-paths"] }),
    onError: (e) => toast(errorText(e, "Could not leave the path"), "error"),
  });
  const pct = a.required_total ? Math.round((100 * a.required_done) / a.required_total) : 0;
  return (
    <Card
      title={a.path_title}
      actions={<Badge tone={a.status === "completed" ? "green" : a.status === "cancelled" ? "gray" : "blue"}>{a.status}</Badge>}
    >
      <p className="text-sm text-slate-600">
        {a.required_done} of {a.required_total} required courses done{a.due_date ? ` · due ${formatDate(a.due_date)}` : ""}
        {a.sequential ? " · in order" : ""}
      </p>
      <div className="mt-2 h-2 rounded-full bg-slate-100" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label={`${a.path_title} progress`}>
        <div className="h-2 rounded-full bg-brand-500" style={{ width: `${pct}%` }} />
      </div>
      <ol className="mt-3 space-y-2">
        {a.steps.map((s, i) => (
          <li key={s.step_id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 px-3 py-2 text-sm">
            <span>
              {i + 1}. <Link className="text-brand-700 hover:underline" to={`/learning/courses/${s.course_id}`}>{s.course_title}</Link>
              {!s.required && <span className="ml-1 text-xs text-slate-500">(optional)</span>}
            </span>
            <span className="flex items-center gap-2">
              <Badge tone={STATE_TONE[s.state]}>{STATE_LABEL[s.state]}</Badge>
              {own && a.status === "active" && s.state === "available" && (
                <Button variant="secondary" loading={start.isPending && start.variables === s.step_id} onClick={() => start.mutate(s.step_id)}>
                  Start
                </Button>
              )}
            </span>
          </li>
        ))}
      </ol>
      {own && a.status === "active" && a.source === "self" && (
        <Button className="mt-3" variant="secondary" loading={cancel.isPending} onClick={() => cancel.mutate()}>
          Leave path
        </Button>
      )}
    </Card>
  );
}

function PathDialog({ path, onClose }: { path: LearningPath | null; onClose: () => void }) {
  const qc = useQueryClient();
  const courses = useQuery({ queryKey: ["courses-all"], queryFn: () => learningApi.courses("", 1) });
  const [form, setForm] = useState({ title: path?.title ?? "", description: path?.description ?? "", sequential: path?.sequential ?? true });
  const [steps, setSteps] = useState<{ course_id: string; required: boolean }[]>(path?.steps.map((s) => ({ course_id: s.course_id, required: s.required })) ?? []);
  const [pick, setPick] = useState("");
  const save = useMutation({
    mutationFn: async () => {
      const body = { title: form.title.trim(), description: form.description.trim() || null, sequential: form.sequential };
      const p = path ? await pathsApi.update(path.id, { ...body, status: path.status }) : await pathsApi.create(body);
      return pathsApi.setSteps(p.id, steps);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["paths"] });
      toast("Path saved");
      onClose();
    },
    onError: (e) => toast(errorText(e, "Could not save the path"), "error"),
  });
  const titles = new Map(courses.data?.items.map((c) => [c.id, c.title]) ?? []);
  path?.steps.forEach((s) => titles.set(s.course_id, s.course_title));
  return (
    <Dialog title={path ? "Edit learning path" : "New learning path"} onClose={onClose} wide>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <Field label="Title" htmlFor="lp-title" required>
          <Input id="lp-title" value={form.title} maxLength={150} onChange={(e) => setForm({ ...form, title: e.target.value })} />
        </Field>
        <Field label="Description" htmlFor="lp-desc">
          <Textarea id="lp-desc" rows={2} value={form.description} maxLength={2000} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        </Field>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={form.sequential} onChange={(e) => setForm({ ...form, sequential: e.target.checked })} />
          Courses must be taken in order
        </label>
        <div>
          <p className="mb-1 text-sm font-medium">Courses</p>
          {steps.length === 0 && <p className="text-sm text-slate-500">No courses yet.</p>}
          <ol className="space-y-1">
            {steps.map((s, i) => (
              <li key={s.course_id} className="flex items-center justify-between gap-2 rounded border border-slate-200 px-2 py-1 text-sm">
                <span>
                  {i + 1}. {titles.get(s.course_id) ?? s.course_id}
                </span>
                <span className="flex items-center gap-2">
                  <label className="flex items-center gap-1 text-xs">
                    <input type="checkbox" checked={s.required} onChange={(e) => setSteps(steps.map((x, j) => (j === i ? { ...x, required: e.target.checked } : x)))} />
                    Required
                  </label>
                  <Button type="button" variant="secondary" disabled={i === 0} aria-label={`Move ${titles.get(s.course_id)} up`} onClick={() => setSteps(steps.map((x, j) => (j === i - 1 ? steps[i]! : j === i ? steps[i - 1]! : x)))}>
                    ↑
                  </Button>
                  <Button type="button" variant="secondary" aria-label={`Remove ${titles.get(s.course_id)}`} onClick={() => setSteps(steps.filter((_, j) => j !== i))}>
                    Remove
                  </Button>
                </span>
              </li>
            ))}
          </ol>
          <div className="mt-2 flex gap-2">
            <Select aria-label="Course to add" value={pick} onChange={(e) => setPick(e.target.value)}>
              <option value="">Add a published course…</option>
              {courses.data?.items
                .filter((c) => c.status === "published" && !steps.some((s) => s.course_id === c.id))
                .map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.title}
                  </option>
                ))}
            </Select>
            <Button
              type="button"
              variant="secondary"
              disabled={!pick}
              onClick={() => {
                setSteps([...steps, { course_id: pick, required: true }]);
                setPick("");
              }}
            >
              Add
            </Button>
          </div>
        </div>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={form.title.trim().length < 2} loading={save.isPending}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function AssignDialog({ path, onClose }: { path: LearningPath; onClose: () => void }) {
  const [employee, setEmployee] = useState("");
  const [due, setDue] = useState("");
  const assign = useMutation({
    mutationFn: () => pathsApi.assign(path.id, { employee_ids: [employee], due_date: due || null }),
    onSuccess: () => {
      toast("Path assigned");
      onClose();
    },
    onError: (e) => toast(errorText(e, "Could not assign the path"), "error"),
  });
  return (
    <Dialog title={`Assign "${path.title}"`} onClose={onClose}>
      <div className="space-y-3">
        <EmployeePicker id="lp-emp" value={employee} onChange={setEmployee} />
        <Field label="Due date" htmlFor="lp-due">
          <Input id="lp-due" type="date" value={due} onChange={(e) => setDue(e.target.value)} />
        </Field>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!employee} loading={assign.isPending} onClick={() => assign.mutate()}>
            Assign
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

function PathReport({ path, onClose }: { path: LearningPath; onClose: () => void }) {
  const report = useQuery({ queryKey: ["path-report", path.id], queryFn: () => pathsApi.report(path.id) });
  return (
    <Dialog title={`Who is on "${path.title}"`} onClose={onClose} wide>
      {report.isLoading ? (
        <LoadingState />
      ) : report.error ? (
        <ErrorState error={report.error} />
      ) : !report.data?.items.length ? (
        <EmptyState title="Nobody is on this path yet" />
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-slate-500">
              <th className="py-2">Employee</th>
              <th>Progress</th>
              <th>Status</th>
              <th>Due</th>
            </tr>
          </thead>
          <tbody>
            {report.data.items.map((r) => (
              <tr key={r.assignment_id} className="border-t border-slate-100">
                <td className="py-2">{r.employee_name}</td>
                <td>
                  {r.required_done}/{r.required_total}
                </td>
                <td>{r.status}</td>
                <td>{r.due_date ? formatDate(r.due_date) : "—"}{r.overdue && <Badge tone="red">Overdue</Badge>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Dialog>
  );
}

export function LearningPathsPage() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const manage = can(Perm.LEARNING_MANAGE);
  const [tab, setTab] = useState("mine");
  const [editing, setEditing] = useState<LearningPath | null | "new">(null);
  const [assigning, setAssigning] = useState<LearningPath | null>(null);
  const [reporting, setReporting] = useState<LearningPath | null>(null);
  const mine = useQuery({ queryKey: ["my-paths"], queryFn: () => pathsApi.mine() });
  const paths = useQuery({ queryKey: ["paths"], queryFn: () => pathsApi.list() });
  const join = useMutation({
    mutationFn: (id: string) => pathsApi.assign(id, {}),
    onSuccess: () => {
      toast("You joined the path");
      void qc.invalidateQueries({ queryKey: ["my-paths"] });
      setTab("mine");
    },
    onError: (e) => toast(errorText(e, "Could not join the path"), "error"),
  });
  const publish = useMutation({
    mutationFn: (p: LearningPath) => pathsApi.update(p.id, { title: p.title, description: p.description, sequential: p.sequential, status: p.status === "published" ? "archived" : "published" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["paths"] }),
    onError: (e) => toast(errorText(e, "Could not change the path"), "error"),
  });
  const activeIds = new Set(mine.data?.filter((a) => a.status === "active").map((a) => a.path_id));
  return (
    <div>
      <PageHeader
        title="Learning paths"
        description="Ordered sets of courses. Completing every required course completes the path."
        actions={manage ? <Button onClick={() => setEditing("new")}>New path</Button> : undefined}
      />
      <Tabs label="Learning paths" active={tab} onChange={setTab} tabs={[{ id: "mine", label: "My paths" }, { id: "all", label: manage ? "Manage paths" : "Browse paths" }]} />
      {tab === "mine" ? (
        mine.isLoading ? (
          <LoadingState />
        ) : mine.error ? (
          <ErrorState error={mine.error} />
        ) : !mine.data?.length ? (
          <EmptyState title="You are not on any learning path" description="Browse the published paths to join one." />
        ) : (
          <div className="grid gap-4 md:grid-cols-2">
            {mine.data.map((a) => (
              <ProgressCard key={a.id} a={a} own />
            ))}
          </div>
        )
      ) : paths.isLoading ? (
        <LoadingState />
      ) : paths.error ? (
        <ErrorState error={paths.error} />
      ) : !paths.data?.length ? (
        <EmptyState title="No learning paths yet" />
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {paths.data.map((p) => (
            <Card key={p.id} title={p.title} actions={<Badge tone={p.status === "published" ? "green" : "gray"}>{p.status}</Badge>}>
              {p.description && <p className="text-sm text-slate-600">{p.description}</p>}
              <p className="mt-1 text-xs text-slate-500">
                {p.steps.length} course{p.steps.length === 1 ? "" : "s"} · {p.sequential ? "in order" : "any order"}
                {manage ? ` · ${p.assigned ?? 0} active, ${p.completed ?? 0} completed` : ""}
              </p>
              <div className="mt-3 flex flex-wrap gap-2">
                {p.status === "published" && !activeIds.has(p.id) && (
                  <Button variant="secondary" loading={join.isPending && join.variables === p.id} onClick={() => join.mutate(p.id)}>
                    Join
                  </Button>
                )}
                {p.status === "published" && (
                  <Button variant="secondary" onClick={() => setAssigning(p)}>
                    Assign
                  </Button>
                )}
                {manage && (
                  <>
                    <Button variant="secondary" onClick={() => setEditing(p)}>
                      Edit
                    </Button>
                    <Button variant="secondary" loading={publish.isPending && publish.variables?.id === p.id} onClick={() => publish.mutate(p)}>
                      {p.status === "published" ? "Archive" : "Publish"}
                    </Button>
                    <Button variant="secondary" onClick={() => setReporting(p)}>
                      Progress
                    </Button>
                  </>
                )}
              </div>
            </Card>
          ))}
        </div>
      )}
      {editing && <PathDialog path={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
      {assigning && <AssignDialog path={assigning} onClose={() => setAssigning(null)} />}
      {reporting && <PathReport path={reporting} onClose={() => setReporting(null)} />}
    </div>
  );
}

// --- Course content and assessment -----------------------------------------------------------------

const KIND_LABEL: Record<CourseModule["kind"], string> = { document: "Document", link: "Link", video_link: "External video", text: "Reading" };

function ModuleItem({ courseId, m, canOpen, manage }: { courseId: string; m: CourseModule; canOpen: boolean; manage: boolean }) {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ["modules", courseId] });
  const done = useMutation({ mutationFn: () => contentApi.done(courseId, m.id), onSuccess: refresh, onError: (e) => toast(errorText(e, "Could not record progress"), "error") });
  const archive = useMutation({
    mutationFn: () => contentApi.update(courseId, m.id, { status: m.status === "active" ? "archived" : "active" }),
    onSuccess: refresh,
    onError: (e) => toast(errorText(e, "Could not change the module"), "error"),
  });
  return (
    <li className="rounded-lg border border-slate-200 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-medium">
          {m.title} <Badge>{KIND_LABEL[m.kind]}</Badge> {!m.required && <span className="text-xs text-slate-500">(optional)</span>}
          {m.status === "archived" && <Badge tone="gray">Archived</Badge>}
        </p>
        <span className="flex gap-2">
          {m.done ? <Badge tone="green">Done</Badge> : canOpen && m.done === false && <Button variant="secondary" loading={done.isPending} onClick={() => done.mutate()}>Mark as done</Button>}
          {manage && (
            <Button variant="secondary" loading={archive.isPending} onClick={() => archive.mutate()}>
              {m.status === "active" ? "Archive" : "Restore"}
            </Button>
          )}
        </span>
      </div>
      {canOpen && m.kind === "text" && m.body && <p className="mt-2 whitespace-pre-wrap text-sm text-slate-700">{m.body}</p>}
      {canOpen && m.url && (
        <a className="mt-2 inline-block text-sm text-brand-700 hover:underline" href={m.url} target="_blank" rel="noreferrer noopener">
          {m.kind === "video_link" ? "Watch on the external site" : "Open link"} ↗
        </a>
      )}
      {canOpen && m.file && (
        <div className="mt-2 text-sm">
          {m.file.available ? (
            <Button variant="secondary" onClick={() => void contentApi.download(courseId, m).catch((e) => toast(errorText(e, "Download failed"), "error"))}>
              Download {m.file.name}
            </Button>
          ) : (
            <span className="text-slate-500">The file is waiting for its security scan.</span>
          )}
        </div>
      )}
    </li>
  );
}

function AddModuleDialog({ courseId, onClose }: { courseId: string; onClose: () => void }) {
  const qc = useQueryClient();
  const [kind, setKind] = useState<"document" | "link" | "video_link" | "text">("document");
  const [title, setTitle] = useState("");
  const [url, setUrl] = useState("");
  const [body, setBody] = useState("");
  const [required, setRequired] = useState(true);
  const [file, setFile] = useState<File | null>(null);
  const save = useMutation({
    mutationFn: () => (kind === "document" ? contentApi.upload(courseId, file!, title.trim(), required) : contentApi.add(courseId, { kind, title: title.trim(), url: url.trim() || undefined, body: body.trim() || undefined, required })),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["modules", courseId] });
      toast("Module added");
      onClose();
    },
    onError: (e) => toast(errorText(e, "Could not add the module"), "error"),
  });
  const ready = title.trim().length >= 2 && (kind === "document" ? !!file : kind === "text" ? body.trim().length > 0 : url.trim().startsWith("https://"));
  return (
    <Dialog title="Add course content" onClose={onClose}>
      <div className="space-y-3">
        <Field label="Type" htmlFor="cm-kind">
          <Select id="cm-kind" value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
            <option value="document">Document (PDF, image, Word, Excel; up to 20 MB)</option>
            <option value="link">Link</option>
            <option value="video_link">External video link</option>
            <option value="text">Reading text</option>
          </Select>
        </Field>
        {kind === "video_link" && <Alert tone="green">Videos are not hosted here: add an https:// link to where the video is published.</Alert>}
        <Field label="Title" htmlFor="cm-title" required>
          <Input id="cm-title" value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
        </Field>
        {kind === "document" && (
          <Field label="File" htmlFor="cm-file" required>
            <Input id="cm-file" type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </Field>
        )}
        {(kind === "link" || kind === "video_link") && (
          <Field label="Address (https://)" htmlFor="cm-url" required>
            <Input id="cm-url" value={url} maxLength={500} onChange={(e) => setUrl(e.target.value)} />
          </Field>
        )}
        {kind === "text" && (
          <Field label="Text" htmlFor="cm-body" required>
            <Textarea id="cm-body" rows={6} value={body} maxLength={20000} onChange={(e) => setBody(e.target.value)} />
          </Field>
        )}
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={required} onChange={(e) => setRequired(e.target.checked)} />
          Required to complete the course
        </label>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!ready} loading={save.isPending} onClick={() => save.mutate()}>
            Add
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

function TakeAssessment({ courseId }: { courseId: string }) {
  const qc = useQueryClient();
  const status = useQuery({ queryKey: ["assessment-me", courseId], queryFn: () => assessmentApi.mine(courseId), retry: false });
  const [attempt, setAttempt] = useState<Attempt | null>(null);
  const [answers, setAnswers] = useState<Record<string, string[]>>({});
  const [result, setResult] = useState<Attempt | null>(null);
  const start = useMutation({
    mutationFn: () => assessmentApi.start(courseId),
    onSuccess: (a) => {
      setAttempt(a);
      setAnswers(a.answers ?? {});
      setResult(null);
    },
    onError: (e) => toast(errorText(e, "Could not start the assessment"), "error"),
  });
  const submit = useMutation({
    mutationFn: () => assessmentApi.submit(courseId, attempt!.id, answers),
    onSuccess: (r) => {
      setResult(r);
      setAttempt(null);
      void qc.invalidateQueries({ queryKey: ["assessment-me", courseId] });
      void qc.invalidateQueries({ queryKey: ["modules", courseId] });
    },
    onError: (e) => {
      toast(errorText(e, "Could not submit"), "error");
      void qc.invalidateQueries({ queryKey: ["assessment-me", courseId] });
    },
  });
  if (status.isLoading) return <LoadingState />;
  if (status.error || !status.data) return <EmptyState title="This course has no assessment" />;
  const a = status.data;
  const passed = a.my_attempts.some((t) => t.passed);
  const used = a.my_attempts.length;
  if (attempt?.questions) {
    return (
      <Card title={a.title} actions={attempt.deadline_at ? <Badge tone="amber">Submit by {new Date(attempt.deadline_at).toLocaleTimeString()}</Badge> : undefined}>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            submit.mutate();
          }}
        >
          {attempt.questions.map((q, i) => (
            <fieldset key={q.id} className="rounded-lg border border-slate-200 p-3">
              <legend className="px-1 text-sm font-medium">
                {i + 1}. {q.prompt} <span className="text-xs text-slate-500">({q.points} pt{q.points === 1 ? "" : "s"}{q.kind === "multiple" ? ", choose all that apply" : ""})</span>
              </legend>
              {q.options.map((o) => {
                const chosen = answers[q.id] ?? [];
                return (
                  <label key={o.id} className="mt-1 flex items-center gap-2 text-sm">
                    <input
                      type={q.kind === "multiple" ? "checkbox" : "radio"}
                      name={q.id}
                      checked={chosen.includes(o.id)}
                      onChange={(e) =>
                        setAnswers({ ...answers, [q.id]: q.kind === "multiple" ? (e.target.checked ? [...chosen, o.id] : chosen.filter((x) => x !== o.id)) : [o.id] })
                      }
                    />
                    {o.text}
                  </label>
                );
              })}
            </fieldset>
          ))}
          <div className="flex justify-end">
            <Button type="submit" loading={submit.isPending}>
              Submit answers
            </Button>
          </div>
        </form>
      </Card>
    );
  }
  return (
    <Card title={a.title}>
      {a.instructions && <p className="mb-2 whitespace-pre-wrap text-sm text-slate-700">{a.instructions}</p>}
      <p className="text-sm text-slate-600">
        {a.questions_count} questions · pass mark {a.pass_mark}% · {a.max_attempts} attempt{a.max_attempts === 1 ? "" : "s"}
        {a.time_limit_minutes ? ` · ${a.time_limit_minutes} minutes` : ""}
        {a.required_for_completion ? " · passing completes the course" : ""}
      </p>
      {result && (
        <div className="mt-3">
          <Alert tone={result.passed ? "green" : "red"}>
            {result.passed ? "Passed" : "Not passed"}: {String(result.score_pct)}% ({result.score_points}/{result.max_points} points).
            {result.enrolment_status === "completed" ? " The course is complete." : ""}
          </Alert>
          <ul className="mt-2 space-y-1 text-sm">
            {result.review?.map((r, i) => (
              <li key={r.question_id}>
                Question {i + 1}: {r.correct ? "correct" : "incorrect"}
                {r.explanation ? ` — ${r.explanation}` : ""}
              </li>
            ))}
          </ul>
        </div>
      )}
      {a.my_attempts.length > 0 && (
        <ul className="mt-3 text-sm text-slate-600">
          {a.my_attempts.map((t) => (
            <li key={t.id}>
              Attempt {t.attempt_no}: {t.status === "expired" ? "time ran out" : t.status === "in_progress" ? "in progress" : `${String(t.score_pct)}% ${t.passed ? "(passed)" : ""}`}
            </li>
          ))}
        </ul>
      )}
      {a.status === "published" && !passed && used < a.max_attempts + (a.my_attempts.some((t) => t.status === "in_progress") ? 1 : 0) && (
        <Button className="mt-3" loading={start.isPending} onClick={() => start.mutate()}>
          {a.my_attempts.some((t) => t.status === "in_progress") ? "Continue attempt" : "Start attempt"}
        </Button>
      )}
    </Card>
  );
}

type QDraft = QuestionWrite;
const blankQuestion = (kind: QuestionKind = "single"): QDraft => ({
  kind,
  prompt: "",
  options: kind === "true_false" ? [] : [{ id: "a", text: "" }, { id: "b", text: "" }],
  correct: [],
  points: 1,
  explanation: "",
});

function AssessmentEditor({ courseId }: { courseId: string }) {
  const qc = useQueryClient();
  const current = useQuery({ queryKey: ["assessment", courseId], queryFn: () => assessmentApi.get(courseId) });
  const results = useQuery({ queryKey: ["assessment-results", courseId], queryFn: () => assessmentApi.results(courseId), enabled: !!current.data });
  if (current.isLoading) return <LoadingState />;
  if (current.error) return <ErrorState error={current.error} />;
  return (
    <div className="space-y-4">
      <AssessmentForm key={current.data?.id ?? "new"} courseId={courseId} a={current.data ?? null} onSaved={() => void qc.invalidateQueries({ queryKey: ["assessment", courseId] })} />
      {results.data && results.data.length > 0 && (
        <Card title="Results">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-slate-500">
                <th className="py-2">Employee</th>
                <th>Attempt</th>
                <th>Score</th>
                <th>Result</th>
              </tr>
            </thead>
            <tbody>
              {results.data.map((r) => (
                <tr key={r.id} className="border-t border-slate-100">
                  <td className="py-2">{r.employee_name}</td>
                  <td>{r.attempt_no}</td>
                  <td>{r.score_pct === null ? "—" : `${String(r.score_pct)}%`}</td>
                  <td>{r.status === "expired" ? "Time ran out" : r.status === "in_progress" ? "In progress" : r.passed ? "Passed" : "Not passed"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}

function AssessmentForm({ courseId, a, onSaved }: { courseId: string; a: Assessment | null; onSaved: () => void }) {
  const [form, setForm] = useState<AssessmentWrite>({
    title: a?.title ?? "Course assessment",
    instructions: a?.instructions ?? "",
    pass_mark: a?.pass_mark ?? 70,
    max_attempts: a?.max_attempts ?? 3,
    time_limit_minutes: a?.time_limit_minutes ?? null,
    required_for_completion: a?.required_for_completion ?? true,
    status: a?.status ?? "draft",
  });
  const [questions, setQuestions] = useState<QDraft[]>(a?.questions.map((q) => ({ kind: q.kind, prompt: q.prompt, options: q.kind === "true_false" ? [] : q.options, correct: q.correct, points: q.points, explanation: q.explanation ?? "" })) ?? []);
  const frozen = (a?.attempts ?? 0) > 0;
  const save = useMutation({
    mutationFn: (status: AssessmentWrite["status"]) => assessmentApi.save(courseId, { ...form, status, instructions: form.instructions?.trim() || null, ...(frozen ? {} : { questions }) }),
    onSuccess: () => {
      toast("Assessment saved");
      onSaved();
    },
    onError: (e) => toast(errorText(e, "Could not save the assessment"), "error"),
  });
  const setQ = (i: number, q: QDraft) => setQuestions(questions.map((x, j) => (j === i ? q : x)));
  return (
    <Card title={a ? "Assessment" : "Add an assessment"} actions={a ? <Badge tone={a.status === "published" ? "green" : "gray"}>{a.status}</Badge> : undefined}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Title" htmlFor="as-title" required className="sm:col-span-2">
          <Input id="as-title" value={form.title} maxLength={150} onChange={(e) => setForm({ ...form, title: e.target.value })} />
        </Field>
        <Field label="Instructions" htmlFor="as-ins" className="sm:col-span-2">
          <Textarea id="as-ins" rows={2} value={form.instructions ?? ""} maxLength={2000} onChange={(e) => setForm({ ...form, instructions: e.target.value })} />
        </Field>
        <Field label="Pass mark (%)" htmlFor="as-pass">
          <Input id="as-pass" type="number" min={1} max={100} value={form.pass_mark} onChange={(e) => setForm({ ...form, pass_mark: Number(e.target.value) })} />
        </Field>
        <Field label="Attempts allowed" htmlFor="as-att">
          <Input id="as-att" type="number" min={1} max={10} value={form.max_attempts} onChange={(e) => setForm({ ...form, max_attempts: Number(e.target.value) })} />
        </Field>
        <Field label="Time limit (minutes, optional)" htmlFor="as-time">
          <Input id="as-time" type="number" min={1} max={240} value={form.time_limit_minutes ?? ""} onChange={(e) => setForm({ ...form, time_limit_minutes: e.target.value ? Number(e.target.value) : null })} />
        </Field>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={form.required_for_completion} onChange={(e) => setForm({ ...form, required_for_completion: e.target.checked })} />
          Passing is required to complete the course
        </label>
      </div>
      <h3 className="mt-4 text-sm font-semibold">Questions</h3>
      {frozen && <Alert tone="red">People have taken this assessment, so its questions can no longer change. Settings can.</Alert>}
      <ol className="mt-2 space-y-3">
        {questions.map((q, i) => (
          <li key={i} className="rounded-lg border border-slate-200 p-3">
            <div className="grid gap-2 sm:grid-cols-3">
              <Field label={`Question ${i + 1}`} htmlFor={`q-${i}`} className="sm:col-span-2">
                <Input id={`q-${i}`} disabled={frozen} value={q.prompt} maxLength={1000} onChange={(e) => setQ(i, { ...q, prompt: e.target.value })} />
              </Field>
              <Field label="Type" htmlFor={`qk-${i}`}>
                <Select id={`qk-${i}`} disabled={frozen} value={q.kind} onChange={(e) => setQ(i, { ...blankQuestion(e.target.value as QuestionKind), prompt: q.prompt })}>
                  <option value="single">One answer</option>
                  <option value="multiple">Several answers</option>
                  <option value="true_false">True / false</option>
                </Select>
              </Field>
            </div>
            {q.kind === "true_false" ? (
              <div className="mt-2 flex gap-4 text-sm">
                {["true", "false"].map((v) => (
                  <label key={v} className="flex items-center gap-1">
                    <input type="radio" name={`tf-${i}`} disabled={frozen} checked={q.correct[0] === v} onChange={() => setQ(i, { ...q, correct: [v] })} />
                    {v === "true" ? "True" : "False"} is correct
                  </label>
                ))}
              </div>
            ) : (
              <div className="mt-2 space-y-1">
                {q.options.map((o, k) => (
                  <div key={o.id} className="flex items-center gap-2">
                    <input
                      type={q.kind === "multiple" ? "checkbox" : "radio"}
                      name={`c-${i}`}
                      aria-label={`Option ${o.id} is correct`}
                      disabled={frozen}
                      checked={q.correct.includes(o.id)}
                      onChange={(e) => setQ(i, { ...q, correct: q.kind === "multiple" ? (e.target.checked ? [...q.correct, o.id] : q.correct.filter((x) => x !== o.id)) : [o.id] })}
                    />
                    <Input aria-label={`Option ${o.id}`} disabled={frozen} value={o.text} maxLength={300} onChange={(e) => setQ(i, { ...q, options: q.options.map((x, j) => (j === k ? { ...x, text: e.target.value } : x)) })} />
                  </div>
                ))}
                {!frozen && q.options.length < 8 && (
                  <Button variant="secondary" onClick={() => setQ(i, { ...q, options: [...q.options, { id: String.fromCharCode(97 + q.options.length), text: "" }] })}>
                    Add option
                  </Button>
                )}
              </div>
            )}
            {!frozen && (
              <Button className="mt-2" variant="secondary" onClick={() => setQuestions(questions.filter((_, j) => j !== i))}>
                Remove question
              </Button>
            )}
          </li>
        ))}
      </ol>
      {!frozen && (
        <Button className="mt-2" variant="secondary" onClick={() => setQuestions([...questions, blankQuestion()])}>
          Add question
        </Button>
      )}
      <div className="mt-4 flex justify-end gap-2">
        <Button variant="secondary" loading={save.isPending && save.variables === "draft"} onClick={() => save.mutate(a?.status === "published" ? "published" : "draft")}>
          Save
        </Button>
        {a?.status !== "published" && (
          <Button loading={save.isPending && save.variables === "published"} onClick={() => save.mutate("published")}>
            Save and publish
          </Button>
        )}
      </div>
    </Card>
  );
}

export function CourseDetailPage() {
  const { courseId = "" } = useParams();
  const { can } = useAuth();
  const manage = can(Perm.LEARNING_MANAGE);
  const [tab, setTab] = useState("content");
  const [adding, setAdding] = useState(false);
  const modules = useQuery({ queryKey: ["modules", courseId], queryFn: () => contentApi.list(courseId) });
  const tabs = [
    { id: "content", label: "Content" },
    { id: "assessment", label: "Assessment" },
    ...(manage ? [{ id: "manage", label: "Assessment setup" }] : []),
  ];
  return (
    <div>
      <PageHeader
        title="Course"
        description={<Link className="text-brand-700 hover:underline" to="/learning">← Back to learning</Link>}
        actions={manage && tab === "content" ? <Button onClick={() => setAdding(true)}>Add content</Button> : undefined}
      />
      <Tabs label="Course" active={tab} onChange={setTab} tabs={tabs} />
      {tab === "content" &&
        (modules.isLoading ? (
          <LoadingState />
        ) : modules.error ? (
          <ErrorState error={modules.error} />
        ) : (
          <div className="space-y-3">
            {!modules.data?.can_open && <Alert tone="red">Enrol in this course to open its content. You can see the outline below.</Alert>}
            {!modules.data?.modules.length ? (
              <EmptyState title="No content has been added to this course" />
            ) : (
              <ol className="space-y-2">
                {modules.data.modules.map((m) => (
                  <ModuleItem key={m.id} courseId={courseId} m={m} canOpen={modules.data.can_open} manage={manage} />
                ))}
              </ol>
            )}
          </div>
        ))}
      {tab === "assessment" && <TakeAssessment courseId={courseId} />}
      {tab === "manage" && manage && <AssessmentEditor courseId={courseId} />}
      {adding && <AddModuleDialog courseId={courseId} onClose={() => setAdding(false)} />}
    </div>
  );
}

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { ApiError } from "@/api/client";
import { employeesApi } from "@/api/endpoints";
import { performanceApi, type Assessment, type Competency, type Goal, type KeyResult, type Plan, type Review } from "@/api/phase14";
import { Pagination } from "@/components/Pagination";
import { TabPanel, Tabs, toast } from "@/components/feedback";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const err = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

const STATUS_TONE: Record<string, "gray" | "amber" | "green" | "red" | "indigo"> = {
  self_review: "amber",
  manager_review: "amber",
  calibration: "indigo",
  completed: "green",
  active: "indigo",
  draft: "gray",
  closed: "gray",
  cancelled: "gray",
  succeeded: "green",
  not_met: "red",
  extended: "amber",
};

function StatusBadge({ status }: { status: string }) {
  return <Badge tone={STATUS_TONE[status] ?? "gray"}>{status.replaceAll("_", " ")}</Badge>;
}

// --- Goals ---------------------------------------------------------------------------------------

function GoalCard({ goal }: { goal: Goal }) {
  const qc = useQueryClient();
  const [values, setValues] = useState<Record<string, string>>({});
  const save = useMutation({
    mutationFn: (body: Parameters<typeof performanceApi.updateGoal>[1]) => performanceApi.updateGoal(goal.id, { ...body, version: goal.version }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["goals"] }),
    onError: (e) => toast(err(e, "The goal could not be saved"), "error"),
  });
  const updateKrs = () =>
    save.mutate({ key_results: goal.key_results.map((k) => ({ ...k, current_value: values[k.id ?? ""] ?? k.current_value })) });
  return (
    <Card
      title={
        <span className="flex flex-wrap items-center gap-2">
          {goal.title} <StatusBadge status={goal.status} />
          {goal.employee_name && <span className="font-normal text-slate-500">· {goal.employee_name}</span>}
        </span>
      }
    >
      <div className="mb-3 h-2 w-full overflow-hidden rounded-full bg-slate-100" role="progressbar" aria-valuenow={goal.progress} aria-valuemin={0} aria-valuemax={100} aria-label={`${goal.title} progress`}>
        <div className="h-full bg-brand-500" style={{ width: `${goal.progress}%` }} />
      </div>
      <p className="text-sm text-slate-600">{goal.progress}% {goal.due_date && `· due ${formatDate(goal.due_date)}`}</p>
      {goal.description && <p className="mt-2 text-sm">{goal.description}</p>}
      {goal.key_results.length > 0 && (
        <ul className="mt-3 space-y-2 text-sm">
          {goal.key_results.map((k) => (
            <li key={k.id} className="flex flex-wrap items-center gap-2">
              <span className="flex-1">{k.title} ({String(k.start_value)} → {String(k.target_value)}{k.unit ? ` ${k.unit}` : ""})</span>
              <Input
                aria-label={`Current value for ${k.title}`}
                className="w-28"
                inputMode="decimal"
                disabled={goal.status !== "active"}
                value={values[k.id ?? ""] ?? String(k.current_value ?? "")}
                onChange={(e) => setValues({ ...values, [k.id ?? ""]: e.target.value })}
              />
            </li>
          ))}
        </ul>
      )}
      {goal.status === "active" && (
        <div className="mt-3 flex flex-wrap gap-2">
          {goal.key_results.length > 0 && <Button variant="secondary" loading={save.isPending} onClick={updateKrs}>Update key results</Button>}
          <Button variant="secondary" onClick={() => save.mutate({ status: "completed" })}>Mark complete</Button>
        </div>
      )}
    </Card>
  );
}

function NewGoal({ onDone, forTeam = false }: { onDone: () => void; forTeam?: boolean }) {
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [krs, setKrs] = useState<KeyResult[]>([]);
  // Manager goal assignment: pick someone in the reporting line (the API refuses anyone else).
  const [q, setQ] = useState("");
  const [employee, setEmployee] = useState<{ id: string; name: string } | null>(null);
  const found = useQuery({ queryKey: ["goal-employees", q], queryFn: () => employeesApi.list({ q, page_size: 10 }), enabled: forTeam && !employee && q.trim().length >= 2 });
  const create = useMutation({
    mutationFn: () => performanceApi.createGoal({ title, description, key_results: krs, ...(forTeam && employee ? { employee_id: employee.id } : {}) }),
    onSuccess: () => (toast(forTeam ? "Goal assigned" : "Goal created"), onDone()),
    onError: (e) => toast(err(e, "The goal could not be created"), "error"),
  });
  return (
    <Card title={forTeam ? "Assign a goal to a team member" : "New goal or OKR"}>
      <div className="grid gap-3">
        {forTeam && (
          <>
            <Field label="Team member (search 2+ letters)" htmlFor="g-emp"><Input id="g-emp" value={employee ? employee.name : q} onChange={(e) => (setEmployee(null), setQ(e.target.value))} /></Field>
            {!employee && found.data && (
              <div className="flex flex-wrap gap-2">
                {found.data.items.length ? found.data.items.map((e) => <Button key={e.id} variant="secondary" onClick={() => setEmployee({ id: e.id, name: e.full_name })}>{e.full_name}</Button>) : <p className="text-sm text-slate-500">No match.</p>}
              </div>
            )}
          </>
        )}
        <Field label="Objective" htmlFor="g-title"><Input id="g-title" value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
        <Field label="Description (optional)" htmlFor="g-desc"><Textarea id="g-desc" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
        {krs.map((k, i) => (
          <div key={i} className="grid gap-2 sm:grid-cols-[1fr_6rem_6rem_auto] sm:items-end">
            <Field label={`Key result ${i + 1}`} htmlFor={`kr-${i}`}><Input id={`kr-${i}`} value={k.title} onChange={(e) => setKrs(krs.map((x, j) => (j === i ? { ...x, title: e.target.value } : x)))} /></Field>
            <Field label="Start" htmlFor={`krs-${i}`}><Input id={`krs-${i}`} inputMode="decimal" value={String(k.start_value)} onChange={(e) => setKrs(krs.map((x, j) => (j === i ? { ...x, start_value: e.target.value } : x)))} /></Field>
            <Field label="Target" htmlFor={`krt-${i}`}><Input id={`krt-${i}`} inputMode="decimal" value={String(k.target_value)} onChange={(e) => setKrs(krs.map((x, j) => (j === i ? { ...x, target_value: e.target.value } : x)))} /></Field>
            <Button variant="ghost" aria-label={`Remove key result ${i + 1}`} onClick={() => setKrs(krs.filter((_, j) => j !== i))}>Remove</Button>
          </div>
        ))}
        <div className="flex flex-wrap gap-2">
          {krs.length < 10 && <Button variant="secondary" onClick={() => setKrs([...krs, { title: "", start_value: 0, target_value: 100 }])}>Add key result</Button>}
          <Button loading={create.isPending} disabled={title.trim().length < 3 || (forTeam && !employee)} onClick={() => create.mutate()}>{forTeam ? "Assign" : "Create"}</Button>
        </div>
      </div>
    </Card>
  );
}

function Goals({ scope }: { scope: "mine" | "team" }) {
  const qc = useQueryClient();
  const goals = useQuery({ queryKey: ["goals", scope], queryFn: () => performanceApi.goals(scope) });
  const [adding, setAdding] = useState(false);
  return (
    <div className="space-y-4">
      {adding ? (
        <NewGoal forTeam={scope === "team"} onDone={() => (setAdding(false), qc.invalidateQueries({ queryKey: ["goals"] }))} />
      ) : (
        <Button onClick={() => setAdding(true)}>{scope === "team" ? "Assign a goal" : "New goal"}</Button>
      )}
      {goals.isLoading ? <LoadingState /> : goals.error ? <ErrorState error={goals.error} /> : !goals.data?.length ? (
        <EmptyState title="No goals yet" description={scope === "team" ? "Your team has no goals yet." : "Add an objective and measurable key results."} />
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">{goals.data.map((g) => <GoalCard key={g.id} goal={g} />)}</div>
      )}
    </div>
  );
}

// --- Reviews -------------------------------------------------------------------------------------

function ReviewsList({ scope }: { scope: "mine" | "team" | "all" }) {
  const [page, setPage] = useState(1);
  const rows = useQuery({ queryKey: ["reviews", scope, page], queryFn: () => performanceApi.reviews(scope, page) });
  if (rows.isLoading) return <LoadingState />;
  if (rows.error || !rows.data) return <ErrorState error={rows.error} />;
  if (!rows.data.items.length) return <EmptyState title="No reviews" description="Reviews appear when HR launches a review cycle." />;
  return (
    <Card className="overflow-hidden [&>div]:p-0">
      <div className="overflow-x-auto">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className="bg-slate-50 text-left text-xs font-semibold text-slate-600 uppercase">
            <tr><th scope="col" className="px-4 py-3">Cycle</th><th scope="col" className="px-4 py-3">Employee</th><th scope="col" className="px-4 py-3">Status</th><th scope="col" className="px-4 py-3">Final rating</th></tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {rows.data.items.map((r) => (
              <tr key={r.id}>
                <td className="px-4 py-3">{r.cycle_name}</td>
                <td className="px-4 py-3"><Link className="font-medium text-brand-700 hover:underline" to={`/performance/reviews/${r.id}`}>{r.employee_name}</Link></td>
                <td className="px-4 py-3"><StatusBadge status={r.status} /></td>
                <td className="px-4 py-3 tabular-nums">{r.final_rating ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pagination page={page} pages={Math.max(1, Math.ceil(rows.data.total / rows.data.page_size))} total={rows.data.total} pageSize={rows.data.page_size} onPageChange={setPage} />
    </Card>
  );
}

function RatingInputs({ competencies, value, onChange, prefix }: { competencies: Competency[]; value: Record<string, number>; onChange: (v: Record<string, number>) => void; prefix: string }) {
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      {competencies.map((c) => (
        <Field key={c.key} label={`${c.label} (1–5)`} htmlFor={`${prefix}-${c.key}`}>
          <Select id={`${prefix}-${c.key}`} value={value[c.key] ?? ""} onChange={(e) => onChange({ ...value, [c.key]: Number(e.target.value) })}>
            <option value="">Choose…</option>
            {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}
          </Select>
        </Field>
      ))}
    </div>
  );
}

function AssessmentForm({ review, kind, onSaved }: { review: Review; kind: "self" | "manager"; onSaved: (r: Review) => void }) {
  const [summary, setSummary] = useState("");
  const [ratings, setRatings] = useState<Record<string, number>>({});
  const [overall, setOverall] = useState<number | "">("");
  const comps = review.cycle.competencies;
  const save = useMutation({
    mutationFn: () => {
      const body: Assessment = { summary, competencies: ratings };
      return kind === "self" ? performanceApi.submitSelf(review.id, body) : performanceApi.submitManager(review.id, { ...body, rating: Number(overall) });
    },
    onSuccess: (r) => (toast("Submitted"), onSaved(r)),
    onError: (e) => toast(err(e, "Could not submit"), "error"),
  });
  const complete = summary.trim().length >= 10 && comps.every((c) => ratings[c.key]) && (kind === "self" || overall !== "");
  return (
    <Card title={kind === "self" ? "Your self assessment" : "Manager assessment"}>
      <div className="space-y-3">
        <Field label="Summary" htmlFor={`${kind}-summary`} hint="At least 10 characters."><Textarea id={`${kind}-summary`} rows={4} value={summary} onChange={(e) => setSummary(e.target.value)} /></Field>
        <RatingInputs competencies={comps} value={ratings} onChange={setRatings} prefix={kind} />
        {kind === "manager" && (
          <Field label="Overall rating (1–5)" htmlFor="mgr-overall">
            <Select id="mgr-overall" value={overall} onChange={(e) => setOverall(e.target.value ? Number(e.target.value) : "")}>
              <option value="">Choose…</option>
              {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}
            </Select>
          </Field>
        )}
        <Button loading={save.isPending} disabled={!complete} onClick={() => save.mutate()}>Submit</Button>
      </div>
    </Card>
  );
}

function AssessmentView({ title, a, competencies }: { title: string; a: Assessment; competencies: Competency[] }) {
  return (
    <Card title={title}>
      <p className="text-sm whitespace-pre-line">{a.summary}</p>
      <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-2">
        {competencies.map((c) => <div key={c.key}><dt className="text-xs text-slate-500">{c.label}</dt><dd className="tabular-nums">{a.competencies[c.key] ?? "—"}</dd></div>)}
      </dl>
    </Card>
  );
}

function FeedbackRequester({ review, onSaved }: { review: Review; onSaved: (r: Review) => void }) {
  const [q, setQ] = useState("");
  const [picked, setPicked] = useState<{ user_id: string; name: string }[]>([]);
  const found = useQuery({ queryKey: ["fb-candidates", review.id, q], queryFn: () => performanceApi.feedbackCandidates(review.id, q), enabled: q.trim().length >= 2 });
  const send = useMutation({
    mutationFn: () => performanceApi.requestFeedback(review.id, picked.map((p) => p.user_id)),
    onSuccess: (r) => (toast("Feedback requested"), setPicked([]), onSaved(r)),
    onError: (e) => toast(err(e, "Could not request feedback"), "error"),
  });
  return (
    <div className="mt-3 space-y-2">
      <Field label="Ask colleagues (type 2+ letters of a name)" htmlFor="fb-q"><Input id="fb-q" value={q} onChange={(e) => setQ(e.target.value)} /></Field>
      <ul className="flex flex-wrap gap-2">
        {found.data?.filter((c) => !picked.some((p) => p.user_id === c.user_id)).map((c) => (
          <li key={c.user_id}><Button variant="secondary" onClick={() => setPicked([...picked, c])}>+ {c.name}{c.department ? ` (${c.department})` : ""}</Button></li>
        ))}
      </ul>
      {picked.length > 0 && <p className="text-sm">Selected: {picked.map((p) => p.name).join(", ")}</p>}
      <Button disabled={!picked.length} loading={send.isPending} onClick={() => send.mutate()}>Request feedback</Button>
    </div>
  );
}

export function ReviewPage() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const { can } = useAuth();
  const review = useQuery({ queryKey: ["review", id], queryFn: () => performanceApi.review(id) });
  const [final, setFinal] = useState<number | "">("");
  const [note, setNote] = useState("");
  const setData = (r: Review) => qc.setQueryData(["review", id], r);
  const calibrate = useMutation({
    mutationFn: () => performanceApi.calibrate(id, Number(final), note || null),
    onSuccess: (r) => (toast("Calibrated"), setData(r)),
    onError: (e) => toast(err(e, "Could not calibrate"), "error"),
  });
  const ack = useMutation({ mutationFn: () => performanceApi.acknowledge(id), onSuccess: setData, onError: (e) => toast(err(e, "Could not acknowledge"), "error") });
  if (review.isLoading) return <LoadingState />;
  if (review.error || !review.data) return <ErrorState error={review.error} />;
  const r = review.data;
  const comps = r.cycle.competencies;
  return (
    <>
      <PageHeader title={`${r.employee_name} — ${r.cycle.name}`} description={<span className="flex flex-wrap items-center gap-2"><StatusBadge status={r.status} />{r.manager_name && <span>Manager: {r.manager_name}</span>}</span>} />
      <div className="grid gap-4 lg:grid-cols-2">
        {r.my_role === "self" && r.status === "self_review" && r.cycle.status === "active" && <AssessmentForm review={r} kind="self" onSaved={setData} />}
        {r.self_assessment && <AssessmentView title="Self assessment" a={r.self_assessment} competencies={comps} />}
        {r.my_role === "manager" && r.status === "manager_review" && <AssessmentForm review={r} kind="manager" onSaved={setData} />}
        {r.manager_assessment && <AssessmentView title={`Manager assessment · rating ${r.manager_rating ?? "—"}`} a={r.manager_assessment} competencies={comps} />}
        {r.final_rating !== null && (
          <Card title="Final rating">
            <p className="text-3xl font-semibold tabular-nums">{r.final_rating} / 5</p>
            {r.calibration_note && <p className="mt-2 text-sm text-slate-600">Calibration note: {r.calibration_note}</p>}
            {r.my_role === "self" && !r.acknowledged_at && <Button className="mt-3" onClick={() => ack.mutate()}>Acknowledge</Button>}
            {r.acknowledged_at && <p className="mt-2 text-xs text-slate-500">Acknowledged {formatDateTime(r.acknowledged_at)}</p>}
          </Card>
        )}
        {can(Perm.PERFORMANCE_MANAGE) && r.my_role === "hr" && (r.status === "calibration" || r.status === "completed") && r.cycle.status !== "closed" && (
          <Card title="Calibration">
            <div className="space-y-3">
              <Field label="Final rating (1–5)" htmlFor="cal-final">
                <Select id="cal-final" value={final} onChange={(e) => setFinal(e.target.value ? Number(e.target.value) : "")}>
                  <option value="">Choose…</option>
                  {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}
                </Select>
              </Field>
              <Field label="Reason (required if different from the manager's rating)" htmlFor="cal-note"><Textarea id="cal-note" rows={2} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
              <Button disabled={final === ""} loading={calibrate.isPending} onClick={() => calibrate.mutate()}>Save final rating</Button>
            </div>
          </Card>
        )}
        <Card title="360 feedback">
          <p className="text-sm text-slate-600">{r.feedback.submitted} of {r.feedback.requested} answered.</p>
          {!r.feedback.visible ? (
            <p className="mt-2 text-sm text-slate-500">Feedback is shown once at least {r.feedback.min_responses} people have answered, without names.</p>
          ) : (
            <>
              <dl className="mt-2 grid gap-2 text-sm sm:grid-cols-2">{Object.entries(r.feedback.averages).map(([k, v]) => <div key={k}><dt className="text-xs text-slate-500">{comps.find((c) => c.key === k)?.label ?? k}</dt><dd className="tabular-nums">{v}</dd></div>)}</dl>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-sm">{r.feedback.comments.map((c, i) => <li key={i}>{c}</li>)}</ul>
            </>
          )}
          {r.feedback.reviewers && <p className="mt-2 text-xs text-slate-500">Asked: {r.feedback.reviewers.map((x) => `${x.name} (${x.status})`).join(", ")}</p>}
          {r.cycle.status === "active" && r.status !== "completed" && <FeedbackRequester review={r} onSaved={setData} />}
        </Card>
        <Card title="History">
          {!r.history.length ? <p className="text-sm text-slate-500">Nothing yet.</p> : (
            <ol className="space-y-1 text-sm">{r.history.map((h, i) => <li key={i}>{formatDateTime(h.at)} — {h.action.replaceAll("_", " ")}</li>)}</ol>
          )}
        </Card>
      </div>
    </>
  );
}

// --- Feedback requests and plans ----------------------------------------------------------------

function FeedbackInbox() {
  const qc = useQueryClient();
  const reqs = useQuery({ queryKey: ["feedback-requests"], queryFn: performanceApi.feedbackRequests });
  const [open, setOpen] = useState<string | null>(null);
  const [ratings, setRatings] = useState<Record<string, number>>({});
  const [comments, setComments] = useState("");
  const done = () => (setOpen(null), setRatings({}), setComments(""), qc.invalidateQueries({ queryKey: ["feedback-requests"] }));
  const give = useMutation({ mutationFn: (id: string) => performanceApi.giveFeedback(id, ratings, comments), onSuccess: () => (toast("Thank you — feedback sent"), done()), onError: (e) => toast(err(e, "Could not send"), "error") });
  const decline = useMutation({ mutationFn: (id: string) => performanceApi.declineFeedback(id), onSuccess: done, onError: (e) => toast(err(e, "Could not decline"), "error") });
  if (reqs.isLoading) return <LoadingState />;
  if (reqs.error || !reqs.data) return <ErrorState error={reqs.error} />;
  if (!reqs.data.length) return <EmptyState title="No feedback requests" />;
  return (
    <div className="space-y-3">
      {reqs.data.map((f) => (
        <Card key={f.id} title={`${f.employee_name} — ${f.cycle_name}`} actions={<StatusBadge status={f.status} />}>
          {f.status === "requested" && f.cycle_status === "active" ? (
            open === f.id ? (
              <div className="space-y-3">
                <RatingInputs competencies={f.competencies} value={ratings} onChange={setRatings} prefix={`fb-${f.id}`} />
                <Field label="Comments (shown to them without your name, once enough people answered)" htmlFor={`fbc-${f.id}`}><Textarea id={`fbc-${f.id}`} rows={3} value={comments} onChange={(e) => setComments(e.target.value)} /></Field>
                <Button loading={give.isPending} disabled={!f.competencies.every((c) => ratings[c.key])} onClick={() => give.mutate(f.id)}>Send feedback</Button>
              </div>
            ) : (
              <div className="flex gap-2"><Button onClick={() => setOpen(f.id)}>Give feedback</Button><Button variant="secondary" onClick={() => decline.mutate(f.id)}>Decline</Button></div>
            )
          ) : <p className="text-sm text-slate-500">Closed.</p>}
        </Card>
      ))}
    </div>
  );
}

function NewPlan({ onDone }: { onDone: () => void }) {
  const [q, setQ] = useState("");
  const [employee, setEmployee] = useState<{ id: string; name: string } | null>(null);
  const [reason, setReason] = useState("");
  const [objective, setObjective] = useState("");
  const [measure, setMeasure] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const found = useQuery({ queryKey: ["plan-employees", q], queryFn: () => employeesApi.list({ q, page_size: 10 }), enabled: q.trim().length >= 2 });
  const create = useMutation({
    mutationFn: () => performanceApi.createPlan({ employee_id: employee!.id, reason, objectives: [{ title: objective, measure }], start_date: start, end_date: end }),
    onSuccess: () => (toast("Plan saved as a draft; share it when ready"), onDone()),
    onError: (e) => toast(err(e, "Could not create the plan"), "error"),
  });
  return (
    <Card title="New improvement plan">
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Employee (search 2+ letters)" htmlFor="pip-emp"><Input id="pip-emp" value={employee ? employee.name : q} onChange={(e) => (setEmployee(null), setQ(e.target.value))} /></Field>
        <div className="flex flex-wrap items-end gap-2">
          {!employee && found.data?.items.map((e) => <Button key={e.id} variant="secondary" onClick={() => setEmployee({ id: e.id, name: e.full_name })}>{e.full_name}</Button>)}
        </div>
        <Field label="Reason" htmlFor="pip-reason" className="sm:col-span-2"><Textarea id="pip-reason" rows={2} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <Field label="Objective" htmlFor="pip-obj"><Input id="pip-obj" value={objective} onChange={(e) => setObjective(e.target.value)} /></Field>
        <Field label="How it is measured" htmlFor="pip-measure"><Input id="pip-measure" value={measure} onChange={(e) => setMeasure(e.target.value)} /></Field>
        <Field label="From" htmlFor="pip-start"><Input id="pip-start" type="date" value={start} onChange={(e) => setStart(e.target.value)} /></Field>
        <Field label="To" htmlFor="pip-end"><Input id="pip-end" type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></Field>
      </div>
      <Button className="mt-3" loading={create.isPending} disabled={!employee || reason.length < 10 || objective.length < 3 || measure.length < 3 || !start || !end} onClick={() => create.mutate()}>Save draft</Button>
    </Card>
  );
}

function PlansList() {
  const qc = useQueryClient();
  const { can, canAny } = useAuth();
  const [adding, setAdding] = useState(false);
  const plans = useQuery({ queryKey: ["plans"], queryFn: performanceApi.plans });
  const lead = can(Perm.PERFORMANCE_MANAGE) || canAny(Perm.EMPLOYEES_READ_TEAM);
  return (
    <div className="space-y-3">
      {lead && (adding ? <NewPlan onDone={() => (setAdding(false), qc.invalidateQueries({ queryKey: ["plans"] }))} /> : <Button variant="secondary" onClick={() => setAdding(true)}>New improvement plan</Button>)}
      {plans.isLoading ? <LoadingState /> : plans.error || !plans.data ? <ErrorState error={plans.error} /> : !plans.data.length ? <EmptyState title="No improvement plans" /> : <PlanItems plans={plans.data} />}
    </div>
  );
}

function PlanItems({ plans }: { plans: Plan[] }) {
  return (
    <ul className="space-y-2">
      {plans.map((p) => (
        <li key={p.id}><Card><Link className="font-medium text-brand-700 hover:underline" to={`/performance/plans/${p.id}`}>{p.employee_name}</Link> <StatusBadge status={p.status} /> <span className="text-sm text-slate-500">{formatDate(p.start_date)} – {formatDate(p.end_date)}</span></Card></li>
      ))}
    </ul>
  );
}

export function PlanPage() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const plan = useQuery({ queryKey: ["plan", id], queryFn: () => performanceApi.plan(id) });
  const [note, setNote] = useState("");
  const act = useMutation({
    mutationFn: ({ action, body }: { action: string; body?: { note?: string } }) => performanceApi.planAction(id, action, body),
    onSuccess: (p: Plan) => (qc.setQueryData(["plan", id], p), setNote("")),
    onError: (e) => toast(err(e, "Could not update the plan"), "error"),
  });
  if (plan.isLoading) return <LoadingState />;
  if (plan.error || !plan.data) return <ErrorState error={plan.error} />;
  const p = plan.data;
  const lead = p.my_role !== "self";
  const live = p.status === "active" || p.status === "extended";
  return (
    <>
      <PageHeader title={`Improvement plan — ${p.employee_name}`} description={<span className="flex items-center gap-2"><StatusBadge status={p.status} /> {formatDate(p.start_date)} – {formatDate(p.end_date)}</span>} />
      <Alert tone="green">An improvement plan supports the employee. Its outcome is recorded by people and never changes pay or employment automatically.</Alert>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card title="Reason and objectives">
          <p className="text-sm whitespace-pre-line">{p.reason}</p>
          <ul className="mt-3 list-disc space-y-1 pl-5 text-sm">{p.objectives.map((o, i) => <li key={i}><strong>{o.title}</strong> — {o.measure}{o.met !== null && ` (${o.met ? "met" : "not met"})`}</li>)}</ul>
        </Card>
        <Card title="Check-ins">
          <ul className="space-y-2 text-sm">{p.checkins.map((c, i) => <li key={i}><span className="text-xs text-slate-500">{formatDateTime(c.at)} · {c.author}</span><p>{c.note}</p></li>)}</ul>
          {live && (
            <div className="mt-3 space-y-2">
              <Field label="Note" htmlFor="pip-note"><Textarea id="pip-note" rows={2} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
              <div className="flex flex-wrap gap-2">
                <Button variant="secondary" disabled={!note.trim()} onClick={() => act.mutate({ action: "checkin", body: { note } })}>Add check-in</Button>
                {lead && <Button variant="secondary" disabled={!note.trim()} onClick={() => act.mutate({ action: "succeed", body: { note } })}>Close: objectives met</Button>}
                {lead && <Button variant="danger" disabled={!note.trim()} onClick={() => act.mutate({ action: "not_met", body: { note } })}>Close: not met</Button>}
              </div>
            </div>
          )}
          {p.status === "draft" && lead && <Button className="mt-3" onClick={() => act.mutate({ action: "activate" })}>Share with the employee</Button>}
          {p.my_role === "self" && !p.employee_acknowledged_at && live && <Button className="mt-3" onClick={() => act.mutate({ action: "acknowledge" })}>Acknowledge</Button>}
          {p.outcome_note && <p className="mt-3 text-sm">Outcome: {p.outcome_note}</p>}
        </Card>
      </div>
    </>
  );
}

// --- Main page and admin -------------------------------------------------------------------------

export function PerformancePage() {
  const { user } = useAuth();
  const [tab, setTab] = useState("goals");
  const isManager = Boolean(user?.permissions.includes(Perm.EMPLOYEES_READ_TEAM));
  const tabs = [
    { id: "goals", label: "My goals" },
    { id: "reviews", label: "My reviews" },
    { id: "feedback", label: "Feedback requests" },
    { id: "plans", label: "Improvement plans" },
    ...(isManager ? [{ id: "team-goals", label: "Team goals" }, { id: "team-reviews", label: "Team reviews" }] : []),
  ];
  return (
    <>
      <PageHeader title="Performance" description="Goals, reviews and feedback. Ratings inform conversations; nothing here changes pay or employment automatically." />
      <Tabs label="Performance" tabs={tabs} active={tab} onChange={setTab} />
      <TabPanel id={tab}>
        <div className="mt-4">
          {tab === "goals" && <Goals scope="mine" />}
          {tab === "reviews" && <ReviewsList scope="mine" />}
          {tab === "feedback" && <FeedbackInbox />}
          {tab === "plans" && <PlansList />}
          {tab === "team-goals" && <Goals scope="team" />}
          {tab === "team-reviews" && <ReviewsList scope="team" />}
        </div>
      </TabPanel>
    </>
  );
}

const DEFAULT_COMPETENCIES: Competency[] = [
  { key: "delivery", label: "Delivery" },
  { key: "collaboration", label: "Collaboration" },
  { key: "growth", label: "Growth" },
];

function CycleAdmin() {
  const qc = useQueryClient();
  const cycles = useQuery({ queryKey: ["cycles"], queryFn: performanceApi.cycles });
  const [name, setName] = useState("");
  const [kind, setKind] = useState<"quarterly" | "annual" | "custom">("quarterly");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["cycles"] });
  const create = useMutation({
    mutationFn: () => performanceApi.createCycle({ name, kind, period_start: start, period_end: end, competencies: DEFAULT_COMPETENCIES }),
    onSuccess: () => (toast("Cycle created as a draft"), setName(""), refresh()),
    onError: (e) => toast(err(e, "Could not create the cycle"), "error"),
  });
  const action = useMutation({
    mutationFn: ({ id, a }: { id: string; a: "launch" | "calibrate" | "close" }) => performanceApi.cycleAction(id, a),
    onSuccess: () => (toast("Cycle updated"), refresh()),
    onError: (e) => toast(err(e, "Could not update the cycle"), "error"),
  });
  const calib = useQuery({ queryKey: ["calibration", selected], queryFn: () => performanceApi.calibration(selected!), enabled: Boolean(selected) });
  return (
    <div className="space-y-4">
      <Card title="New review cycle">
        <div className="grid gap-3 sm:grid-cols-4">
          <Field label="Name" htmlFor="c-name"><Input id="c-name" value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Kind" htmlFor="c-kind"><Select id="c-kind" value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}><option value="quarterly">Quarterly</option><option value="annual">Annual</option><option value="custom">Custom</option></Select></Field>
          <Field label="From" htmlFor="c-start"><Input id="c-start" type="date" value={start} onChange={(e) => setStart(e.target.value)} /></Field>
          <Field label="To" htmlFor="c-end"><Input id="c-end" type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></Field>
        </div>
        <p className="mt-2 text-xs text-slate-500">Competencies: {DEFAULT_COMPETENCIES.map((c) => c.label).join(", ")}.</p>
        <Button className="mt-3" disabled={name.length < 3 || !start || !end} loading={create.isPending} onClick={() => create.mutate()}>Create draft</Button>
      </Card>
      {cycles.isLoading && <LoadingState />}
      {cycles.error && <ErrorState error={cycles.error} />}
      {cycles.data && !cycles.data.length && <EmptyState title="No review cycles yet" description="Create a draft cycle above, then launch it." />}
      {cycles.data?.map((c) => (
        <Card key={c.id} title={<span className="flex items-center gap-2">{c.name} <StatusBadge status={c.status} /></span>}
          actions={
            <>
              {c.status === "draft" && <Button onClick={() => action.mutate({ id: c.id, a: "launch" })}>Launch</Button>}
              {c.status === "active" && <Button variant="secondary" onClick={() => action.mutate({ id: c.id, a: "calibrate" })}>Start calibration</Button>}
              {c.status === "calibration" && <Button variant="secondary" onClick={() => action.mutate({ id: c.id, a: "close" })}>Close cycle</Button>}
              {c.status !== "draft" && <Button variant="ghost" onClick={() => setSelected(c.id)}>Calibration view</Button>}
            </>
          }
        >
          <p className="text-sm text-slate-600">{formatDate(c.period_start)} – {formatDate(c.period_end)} · {Object.entries(c.reviews).map(([k, v]) => `${k.replaceAll("_", " ")}: ${v}`).join(" · ") || "no reviews yet"}</p>
          {selected === c.id && calib.isLoading && <LoadingState />}
          {selected === c.id && calib.error && <ErrorState error={calib.error} />}
          {selected === c.id && calib.data && (
            <div className="mt-3 overflow-x-auto">
              <p className="text-sm">Manager ratings: {JSON.stringify(calib.data.manager_distribution)} · Final: {JSON.stringify(calib.data.final_distribution)} · changed in calibration: {calib.data.changed_in_calibration}</p>
              <table className="mt-2 min-w-full text-sm">
                <thead><tr className="text-left text-xs text-slate-500"><th scope="col" className="py-1 pr-3">Department</th><th scope="col" className="py-1 pr-3">Reviews</th><th scope="col" className="py-1 pr-3">Avg manager</th><th scope="col" className="py-1">Avg final</th></tr></thead>
                <tbody>{calib.data.by_department.map((d) => <tr key={d.department} className="border-t border-slate-100"><td className="py-1 pr-3">{d.department}</td><td className="py-1 pr-3 tabular-nums">{d.reviews}</td><td className="py-1 pr-3 tabular-nums">{d.avg_manager_rating ?? "—"}</td><td className="py-1 tabular-nums">{d.avg_final_rating ?? "—"}</td></tr>)}</tbody>
              </table>
            </div>
          )}
        </Card>
      ))}
    </div>
  );
}

export function PerformanceAdminPage() {
  const [tab, setTab] = useState("cycles");
  return (
    <>
      <PageHeader title="Performance administration" description="Review cycles, calibration and all reviews." />
      <Tabs label="Performance administration" tabs={[{ id: "cycles", label: "Cycles" }, { id: "reviews", label: "All reviews" }, { id: "plans", label: "Improvement plans" }]} active={tab} onChange={setTab} />
      <TabPanel id={tab}>
        <div className="mt-4">
          {tab === "cycles" && <CycleAdmin />}
          {tab === "reviews" && <ReviewsList scope="all" />}
          {tab === "plans" && <PlansList />}
        </div>
      </TabPanel>
    </>
  );
}

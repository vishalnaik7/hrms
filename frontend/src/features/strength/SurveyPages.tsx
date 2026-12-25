import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Download, EyeOff, Plus, ShieldCheck, Trash2, UserRound } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { ApiError } from "@/api/client";
import { surveysApi } from "@/api/strength";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, TableSkeleton, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { useEntitlements } from "@/features/entitlements/EntitlementGate";
import { StatusPill, useOrgOptions } from "@/features/strength/shared";
import { NotFoundPage } from "@/pages/StatusPages";
import type { AnswerIn, QuestionType, QuestionWrite, SurveyDetail, SurveyKind, SurveyWrite } from "@/types/strength";
import { formatDate } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const KIND_LABEL: Record<SurveyKind, string> = { exit: "Exit survey", pulse: "Pulse survey", engagement: "Engagement survey" };
const KIND_FEATURE: Record<SurveyKind, string> = { exit: "strength.exit_surveys", pulse: "strength.employee_pulse", engagement: "strength.employee_surveys" };
const TYPE_LABEL: Record<QuestionType, string> = {
  rating: "Rating 1–5",
  scale_10: "Scale 0–10",
  single_choice: "One choice",
  multi_choice: "Several choices",
  yes_no: "Yes / no",
  text: "Free text",
};
const SURVEY_STATUS = {
  draft: { label: "Draft", tone: "gray" as const },
  open: { label: "Open", tone: "green" as const },
  closed: { label: "Closed", tone: "indigo" as const },
  archived: { label: "Archived", tone: "gray" as const },
};

function PrivacyBadge({ anonymous }: { anonymous: boolean }) {
  return anonymous ? (
    <Badge tone="green"><span className="inline-flex items-center gap-1"><EyeOff className="size-3" aria-hidden="true" /> Anonymous</span></Badge>
  ) : (
    <Badge tone="amber"><span className="inline-flex items-center gap-1"><UserRound className="size-3" aria-hidden="true" /> Named</span></Badge>
  );
}

// --- Administration ---------------------------------------------------------------------

export function SurveysManagePage() {
  const [kind, setKind] = useState("");
  const [page, setPage] = useState(1);
  const [creating, setCreating] = useState(false);
  const list = useQuery({ queryKey: ["surveys", "list", kind, page], queryFn: () => surveysApi.list({ kind: kind || undefined, page }) });
  return (
    <>
      <PageHeader
        title="Surveys"
        description="Pulse, engagement and exit surveys. Answers are never used to score people. Anonymous surveys store no link between a person and their answers."
        actions={<Button onClick={() => setCreating(true)}><Plus className="size-4" aria-hidden="true" /> New survey</Button>}
      />
      <Card className="overflow-hidden [&>div]:p-0">
        <div className="border-b border-slate-100 p-4">
          <Select aria-label="Survey kind" className="w-56" value={kind} onChange={(e) => (setKind(e.target.value), setPage(1))}>
            <option value="">All kinds</option>
            {Object.entries(KIND_LABEL).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </Select>
        </div>
        {list.isLoading ? <TableSkeleton /> : list.error ? <div className="p-4"><ErrorState error={list.error} /></div> : !list.data?.items.length ? (
          <EmptyState title="No surveys" description="Create a survey to ask your people." />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-sm">
                <thead className="bg-slate-50">
                  <tr>
                    <th scope="col" className={tableHeader}>Survey</th>
                    <th scope="col" className={tableHeader}>Privacy</th>
                    <th scope="col" className={tableHeader}>Status</th>
                    <th scope="col" className={tableHeader}>Answered</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {list.data.items.map((s) => (
                    <tr key={s.id}>
                      <td className="px-4 py-3">
                        <Link to={`/surveys/manage/${s.id}`} className="font-medium text-slate-900 hover:text-brand-800">{s.title}</Link>
                        <p className="text-xs text-slate-500">{KIND_LABEL[s.kind]}{s.closes_at && ` · closes ${formatDate(s.closes_at)}`}</p>
                      </td>
                      <td className="px-4 py-3"><PrivacyBadge anonymous={s.anonymous} /></td>
                      <td className="px-4 py-3"><StatusPill status={s.status} map={SURVEY_STATUS} /></td>
                      <td className="px-4 py-3 tabular-nums">{s.completed} / {s.invited}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pages={list.data.pages} total={list.data.total} pageSize={25} onPageChange={setPage} />
          </>
        )}
      </Card>
      {creating && <SurveyDialog onClose={() => setCreating(false)} />}
    </>
  );
}

const blankQuestion = (): QuestionWrite => ({ text: "", type: "rating", options: null, required: true });

function SurveyDialog({ survey, onClose }: { survey?: SurveyDetail; onClose: () => void }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const ents = useEntitlements();
  const allowedKinds = (Object.keys(KIND_LABEL) as SurveyKind[]).filter((k) => ents.data?.find((e) => e.feature_key === KIND_FEATURE[k])?.allowed);
  const { departments } = useOrgOptions();
  const [kind, setKind] = useState<SurveyKind>(survey?.kind ?? allowedKinds[0] ?? "pulse");
  const [title, setTitle] = useState(survey?.title ?? "");
  const [description, setDescription] = useState(survey?.description ?? "");
  const [anonymous, setAnonymous] = useState(survey?.anonymous ?? true);
  const [questions, setQuestions] = useState<QuestionWrite[]>(survey?.questions.map((q) => ({ text: q.text, type: q.type, options: q.options, required: q.required })) ?? [blankQuestion()]);
  const [departmentId, setDepartmentId] = useState(survey?.audience?.department_ids?.[0] ?? "");
  const [closesAt, setClosesAt] = useState(survey?.closes_at?.slice(0, 10) ?? "");
  const [responseDays, setResponseDays] = useState(survey?.response_days ?? 14);
  const [minGroup, setMinGroup] = useState(survey?.min_group_size ?? 5);
  const [retention, setRetention] = useState<string>(survey?.retention_days ? String(survey.retention_days) : "");
  const [error, setError] = useState<string | null>(null);
  const setQ = (i: number, patch: Partial<QuestionWrite>) => setQuestions((qs) => qs.map((q, j) => (j === i ? { ...q, ...patch } : q)));
  const save = useMutation({
    mutationFn: () => {
      const body: SurveyWrite = {
        kind,
        title: title.trim(),
        description: description.trim() || null,
        anonymous,
        questions: questions.map((q) => ({ ...q, text: q.text.trim(), options: q.type === "single_choice" || q.type === "multi_choice" ? (q.options ?? []).map((o) => o.trim()).filter(Boolean) : null })),
        audience: departmentId ? { all: false, department_ids: [departmentId] } : { all: true },
        closes_at: closesAt ? new Date(`${closesAt}T23:59:00`).toISOString() : null,
        response_days: kind === "exit" ? responseDays : null,
        min_group_size: minGroup,
        retention_days: retention ? Number(retention) : null,
      };
      return survey ? surveysApi.update(survey.id, body) : surveysApi.create(body);
    },
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ["surveys"] });
      toast(survey ? "Survey saved." : "Survey created as a draft.");
      onClose();
      navigate(`/surveys/manage/${s.id}`);
    },
    onError: (e) => setError(errorMessage(e, "The survey could not be saved")),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (title.trim().length < 3) return setError("Give the survey a title.");
    if (questions.some((q) => q.text.trim().length < 3)) return setError("Every question needs text.");
    save.mutate();
  };
  return (
    <Dialog title={survey ? "Edit survey" : "New survey"} onClose={onClose} wide>
      <form onSubmit={submit} className="space-y-4">
        {error && <Alert>{error}</Alert>}
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Kind" htmlFor="sv-kind">
            <Select id="sv-kind" value={kind} disabled={!!survey} onChange={(e) => setKind(e.target.value as SurveyKind)}>
              {allowedKinds.map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
            </Select>
          </Field>
          <Field label="Privacy" htmlFor="sv-anon" hint="Cannot be changed later">
            <Select id="sv-anon" value={anonymous ? "yes" : "no"} disabled={!!survey} onChange={(e) => setAnonymous(e.target.value === "yes")}>
              <option value="yes">Anonymous (no link to people)</option>
              <option value="no">Named (answers stored with names)</option>
            </Select>
          </Field>
          <Field label="Title" htmlFor="sv-title" required className="sm:col-span-2"><Input id="sv-title" maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
          <Field label="Introduction" htmlFor="sv-desc" className="sm:col-span-2"><Textarea id="sv-desc" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
          {kind !== "exit" ? (
            <Field label="Audience" htmlFor="sv-aud">
              <Select id="sv-aud" value={departmentId} onChange={(e) => setDepartmentId(e.target.value)}>
                <option value="">Everyone</option>
                {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
              </Select>
            </Field>
          ) : (
            <Field label="Days to answer" htmlFor="sv-days" hint="After a leaver is invited"><Input id="sv-days" type="number" min={1} max={90} value={responseDays} onChange={(e) => setResponseDays(Number(e.target.value))} /></Field>
          )}
          <Field label="Closes on (optional)" htmlFor="sv-close"><Input id="sv-close" type="date" value={closesAt} onChange={(e) => setClosesAt(e.target.value)} /></Field>
          <Field label="Minimum group size" htmlFor="sv-min" hint="Anonymous results are hidden below this"><Input id="sv-min" type="number" min={3} max={100} value={minGroup} onChange={(e) => setMinGroup(Number(e.target.value))} /></Field>
          <Field label="Delete answers after (days)" htmlFor="sv-ret" hint="After closing (exit: after submission). Empty keeps them."><Input id="sv-ret" type="number" min={30} max={3650} value={retention} onChange={(e) => setRetention(e.target.value)} /></Field>
        </div>
        <fieldset className="space-y-3">
          <legend className="text-sm font-semibold text-slate-900">Questions</legend>
          {questions.map((q, i) => (
            <div key={i} className="rounded-lg border border-slate-200 p-3">
              <div className="grid gap-3 sm:grid-cols-[1fr_11rem_auto] sm:items-end">
                <Field label={`Question ${i + 1}`} htmlFor={`q-${i}`}><Input id={`q-${i}`} maxLength={500} value={q.text} onChange={(e) => setQ(i, { text: e.target.value })} /></Field>
                <Field label="Answer type" htmlFor={`q-${i}-type`}>
                  <Select id={`q-${i}-type`} value={q.type} onChange={(e) => setQ(i, { type: e.target.value as QuestionType, options: e.target.value.endsWith("choice") ? ["", ""] : null })}>
                    {Object.entries(TYPE_LABEL).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                  </Select>
                </Field>
                <Button variant="ghost" aria-label={`Remove question ${i + 1}`} disabled={questions.length === 1} onClick={() => setQuestions((qs) => qs.filter((_, j) => j !== i))}><Trash2 className="size-4" aria-hidden="true" /></Button>
              </div>
              {(q.type === "single_choice" || q.type === "multi_choice") && (
                <div className="mt-2 space-y-2">
                  {(q.options ?? []).map((o, k) => (
                    <Input key={k} aria-label={`Question ${i + 1} answer ${k + 1}`} value={o} maxLength={200} onChange={(e) => setQ(i, { options: (q.options ?? []).map((x, m) => (m === k ? e.target.value : x)) })} />
                  ))}
                  {(q.options?.length ?? 0) < 10 && <Button variant="ghost" onClick={() => setQ(i, { options: [...(q.options ?? []), ""] })}>Add answer</Button>}
                </div>
              )}
              <label className="mt-2 flex items-center gap-2 text-sm text-slate-700">
                <input type="checkbox" className="size-4 rounded border-slate-300" checked={q.required} onChange={(e) => setQ(i, { required: e.target.checked })} /> Required
              </label>
            </div>
          ))}
          <Button variant="secondary" onClick={() => setQuestions((qs) => [...qs, blankQuestion()])}><Plus className="size-4" aria-hidden="true" /> Add question</Button>
        </fieldset>
        <div className="flex justify-end gap-3">
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" loading={save.isPending}>Save draft</Button>
        </div>
      </form>
    </Dialog>
  );
}

export function SurveyManageDetailPage() {
  const { id = "" } = useParams();
  const survey = useQuery({ queryKey: ["surveys", "one", id], queryFn: () => surveysApi.get(id) });
  if (survey.isLoading) return <LoadingState />;
  if (survey.error instanceof ApiError && survey.error.status === 404) return <NotFoundPage />;
  if (survey.error || !survey.data) return <ErrorState error={survey.error} onRetry={() => survey.refetch()} />;
  return <SurveyAdminView survey={survey.data} />;
}

function SurveyAdminView({ survey }: { survey: SurveyDetail }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const [editing, setEditing] = useState(false);
  const [confirm, setConfirm] = useState<"open" | "close" | "archive" | null>(null);
  const [page, setPage] = useState(1);
  const results = useQuery({ queryKey: ["surveys", "results", survey.id], queryFn: () => surveysApi.results(survey.id), enabled: survey.status !== "draft" });
  const showResponses = !survey.anonymous && can(Perm.SURVEYS_RESPONSES_READ);
  const responses = useQuery({ queryKey: ["surveys", "responses", survey.id, page], queryFn: () => surveysApi.responses(survey.id, page), enabled: showResponses && survey.status !== "draft" });
  const act = useMutation({
    mutationFn: (a: "open" | "close" | "archive") => surveysApi.transition(survey.id, a),
    onSuccess: (s) => (qc.setQueryData(["surveys", "one", s.id], s), qc.invalidateQueries({ queryKey: ["surveys"] }), setConfirm(null), toast("Survey updated.")),
    onError: (e) => toast(errorMessage(e, "The action failed"), "error"),
  });
  const invite = useMutation({
    mutationFn: () => surveysApi.invite(survey.id),
    onSuccess: (r) => toast(r.invited ? `${r.invited} people invited.` : "Everyone in the audience is already invited."),
  });
  return (
    <>
      <PageHeader
        title={survey.title}
        description={<span className="flex flex-wrap items-center gap-2"><StatusPill status={survey.status} map={SURVEY_STATUS} /> <PrivacyBadge anonymous={survey.anonymous} /> {KIND_LABEL[survey.kind]}</span>}
        actions={<Link to="/surveys/manage" className="text-sm font-medium text-brand-700 hover:underline">← Surveys</Link>}
      />
      <Alert tone="green"><span className="flex items-start gap-2"><ShieldCheck className="mt-0.5 size-4 shrink-0" aria-hidden="true" /> {survey.privacy_note}</span></Alert>
      <div className="mt-6 flex flex-wrap gap-2">
        {survey.status === "draft" && <Button variant="secondary" onClick={() => setEditing(true)}>Edit</Button>}
        {survey.status === "draft" && <Button onClick={() => setConfirm("open")}>{survey.kind === "exit" ? "Open for assignment" : "Open and invite"}</Button>}
        {survey.status === "open" && survey.kind !== "exit" && <Button variant="secondary" loading={invite.isPending} onClick={() => invite.mutate()}>Invite new members</Button>}
        {survey.status === "open" && <Button variant="secondary" onClick={() => setConfirm("close")}>Close</Button>}
        {survey.status === "closed" && <Button variant="secondary" onClick={() => setConfirm("archive")}>Archive</Button>}
        {survey.status !== "draft" && <Button variant="ghost" onClick={() => surveysApi.resultsCsv(survey.id)}><Download className="size-4" aria-hidden="true" /> Results CSV</Button>}
        {showResponses && survey.status !== "draft" && <Button variant="ghost" onClick={() => surveysApi.responsesCsv(survey.id)}><Download className="size-4" aria-hidden="true" /> Answers CSV</Button>}
      </div>
      {survey.kind === "exit" && survey.status === "open" && <p className="mt-3 text-sm text-slate-600">Send this survey to leavers from their offboarding page.</p>}
      {survey.status === "draft" ? (
        <Card title="Questions" className="mt-6">
          <ol className="list-decimal space-y-2 pl-5 text-sm">
            {survey.questions.map((q) => <li key={q.id}>{q.text} <span className="text-xs text-slate-500">({TYPE_LABEL[q.type]}{q.required ? "" : ", optional"})</span></li>)}
          </ol>
        </Card>
      ) : results.isLoading ? (
        <LoadingState />
      ) : results.data ? (
        <div className="mt-6 space-y-6">
          <div className="grid gap-4 sm:grid-cols-3">
            <StatTile label="Invited" value={results.data.invited} />
            <StatTile label="Answered" value={results.data.completed} />
            <StatTile label="Completion" value={results.data.completion_rate == null ? "—" : `${results.data.completion_rate}%`} />
          </div>
          {results.data.hidden ? (
            <Card><p className="text-sm text-slate-600">Fewer than {results.data.min_group_size} people have answered. Results stay hidden until then so no one can be identified.</p></Card>
          ) : (
            results.data.questions.map((q) => (
              <Card key={q.question_id} title={q.text}>
                <p className="mb-3 text-xs text-slate-500">{TYPE_LABEL[q.type]} · {q.answered} answers{q.average != null && ` · average ${q.average}`}</p>
                {q.distribution && (
                  <ul className="space-y-1.5">
                    {q.distribution.map((d) => {
                      const max = Math.max(1, ...q.distribution!.map((x) => x.count));
                      return (
                        <li key={d.value} className="grid grid-cols-[minmax(4rem,12rem)_1fr_auto] items-center gap-3 text-sm">
                          <span className="truncate text-slate-700">{d.label}</span>
                          <span className="h-3 rounded-sm bg-slate-100"><span className="block h-3 rounded-r-[4px] rounded-l-sm" style={{ width: `${(100 * d.count) / max}%`, background: "var(--color-series-1)" }} /></span>
                          <span className="tabular-nums">{d.count}</span>
                        </li>
                      );
                    })}
                  </ul>
                )}
                {q.texts && (q.texts.length ? <ul className="space-y-2 text-sm">{q.texts.map((t, i) => <li key={i} className="rounded bg-slate-50 p-2 text-slate-700">{t}</li>)}</ul> : <p className="text-sm text-slate-500">No answers.</p>)}
              </Card>
            ))
          )}
          {showResponses && responses.data && (
            <Card title="Individual answers (named survey)" className="overflow-hidden [&>div]:p-0">
              <p className="px-4 pt-4 text-xs text-slate-500">Viewing individual answers is recorded in the audit log.</p>
              <ul className="divide-y divide-slate-100">
                {responses.data.items.map((r) => (
                  <li key={r.response_id} className="p-4 text-sm">
                    <p className="font-medium text-slate-900">{r.full_name} <span className="text-xs text-slate-500">{r.employee_code} · {formatDate(r.submitted_on)}</span></p>
                    <dl className="mt-2 space-y-1">{Object.entries(r.answers).map(([q, a]) => <div key={q}><dt className="text-xs text-slate-500">{q}</dt><dd>{a}</dd></div>)}</dl>
                  </li>
                ))}
              </ul>
              <Pagination page={page} pages={responses.data.pages} total={responses.data.total} pageSize={25} onPageChange={setPage} />
            </Card>
          )}
        </div>
      ) : null}
      {editing && <SurveyDialog survey={survey} onClose={() => setEditing(false)} />}
      {confirm && (
        <ConfirmDialog
          title={{ open: "Open this survey?", close: "Close this survey?", archive: "Archive this survey?" }[confirm]}
          confirmLabel={{ open: "Open", close: "Close", archive: "Archive" }[confirm]}
          tone="primary"
          busy={act.isPending}
          onCancel={() => setConfirm(null)}
          onConfirm={() => act.mutate(confirm)}
        >
          {confirm === "open" && "Questions and privacy cannot be changed after opening."}
          {confirm === "close" && "No more answers are accepted; unanswered invitations are cancelled."}
          {confirm === "archive" && "The survey is kept with its results."}
        </ConfirmDialog>
      )}
    </>
  );
}

// --- Answering --------------------------------------------------------------------------

export function MySurveysPage() {
  const list = useQuery({ queryKey: ["surveys", "mine"], queryFn: surveysApi.mine });
  return (
    <>
      <PageHeader title="My surveys" description="Surveys you are invited to answer." />
      {list.isLoading ? <LoadingState /> : list.error ? <ErrorState error={list.error} /> : !list.data?.length ? (
        <EmptyState title="No surveys" description="You have no open surveys." />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2">
          {list.data.map((s) => (
            <Card key={s.survey_id}>
              <div className="flex items-start justify-between gap-2">
                <h2 className="text-base font-semibold text-slate-900">{s.title}</h2>
                <PrivacyBadge anonymous={s.anonymous} />
              </div>
              <p className="mt-1 text-xs text-slate-500">{KIND_LABEL[s.kind]} · {s.question_count} questions{s.due_on && ` · please answer by ${formatDate(s.due_on)}`}</p>
              {s.status === "completed" ? (
                <p className="mt-3 flex items-center gap-2 text-sm text-success"><CheckCircle2 className="size-4" aria-hidden="true" /> Thank you, you answered this survey.</p>
              ) : (
                <Link to={`/surveys/${s.survey_id}/answer`} className="mt-3 inline-block text-sm font-medium text-brand-700 hover:underline">Answer now →</Link>
              )}
            </Card>
          ))}
        </div>
      )}
    </>
  );
}

export function SurveyAnswerPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const form = useQuery({ queryKey: ["surveys", "form", id], queryFn: () => surveysApi.form(id) });
  const [answers, setAnswers] = useState<Record<string, AnswerIn>>({});
  const [error, setError] = useState<string | null>(null);
  const submit = useMutation({
    mutationFn: () => surveysApi.respond(id, Object.values(answers).filter((a) => a.number != null || a.text || a.choices?.length)),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["surveys", "mine"] }), toast("Thank you, your answers were recorded."), navigate("/surveys")),
    onError: (e) => setError(errorMessage(e, "Your answers could not be sent")),
  });
  if (form.isLoading) return <LoadingState />;
  if (form.error instanceof ApiError && form.error.status === 404) return <NotFoundPage />;
  if (form.error || !form.data) return <ErrorState error={form.error} />;
  const set = (qid: string, patch: Partial<AnswerIn>) => setAnswers((a) => ({ ...a, [qid]: { ...a[qid], ...patch, question_id: qid } }));
  return (
    <>
      <PageHeader title={form.data.title} description={form.data.description ?? undefined} />
      <Alert tone="green"><span className="flex items-start gap-2"><ShieldCheck className="mt-0.5 size-4 shrink-0" aria-hidden="true" /> {form.data.privacy_note}</span></Alert>
      <form
        className="mt-6 space-y-6"
        onSubmit={(e) => {
          e.preventDefault();
          setError(null);
          const missing = form.data.questions.filter((q) => q.required && !(answers[q.id]?.number != null || answers[q.id]?.text?.trim() || answers[q.id]?.choices?.length));
          if (missing.length) return setError(`Answer all required questions (${missing.length} left).`);
          submit.mutate();
        }}
      >
        {error && <Alert>{error}</Alert>}
        {form.data.questions.map((q, i) => (
          <Card key={q.id}>
            <fieldset>
              <legend className="text-sm font-semibold text-slate-900">{i + 1}. {q.text}{!q.required && <span className="ml-1 text-xs font-normal text-slate-500">(optional)</span>}</legend>
              <div className="mt-3">
                {(q.type === "rating" || q.type === "scale_10") && (
                  <div className="flex flex-wrap gap-2" role="radiogroup" aria-label={q.text}>
                    {(q.type === "rating" ? [1, 2, 3, 4, 5] : [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]).map((v) => (
                      <label key={v} className="flex min-h-11 min-w-11 cursor-pointer items-center justify-center rounded-lg border border-slate-300 px-3 text-sm has-[:checked]:border-brand-500 has-[:checked]:bg-brand-50 has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-brand-500">
                        <input type="radio" className="sr-only" name={q.id} checked={answers[q.id]?.number === v} onChange={() => set(q.id, { number: v })} />
                        {v}
                      </label>
                    ))}
                  </div>
                )}
                {q.type === "yes_no" && (
                  <div className="flex gap-4">
                    {[["Yes", 1], ["No", 0]].map(([l, v]) => (
                      <label key={l} className="flex items-center gap-2 text-sm"><input type="radio" name={q.id} checked={answers[q.id]?.number === v} onChange={() => set(q.id, { number: v as number })} /> {l}</label>
                    ))}
                  </div>
                )}
                {q.type === "single_choice" && (
                  <div className="space-y-2">
                    {(q.options ?? []).map((o, k) => (
                      <label key={k} className="flex items-center gap-2 text-sm"><input type="radio" name={q.id} checked={answers[q.id]?.choices?.[0] === k} onChange={() => set(q.id, { choices: [k] })} /> {o}</label>
                    ))}
                  </div>
                )}
                {q.type === "multi_choice" && (
                  <div className="space-y-2">
                    {(q.options ?? []).map((o, k) => {
                      const chosen = answers[q.id]?.choices ?? [];
                      return (
                        <label key={k} className="flex items-center gap-2 text-sm">
                          <input type="checkbox" className="size-4 rounded border-slate-300" checked={chosen.includes(k)} onChange={(e) => set(q.id, { choices: e.target.checked ? [...chosen, k] : chosen.filter((c) => c !== k) })} /> {o}
                        </label>
                      );
                    })}
                  </div>
                )}
                {q.type === "text" && <Textarea aria-label={q.text} rows={4} maxLength={2000} value={answers[q.id]?.text ?? ""} onChange={(e) => set(q.id, { text: e.target.value })} />}
              </div>
            </fieldset>
          </Card>
        ))}
        <div className="flex justify-end"><Button type="submit" loading={submit.isPending}>Send answers</Button></div>
      </form>
    </>
  );
}



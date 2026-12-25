import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { CheckCircle2, Circle, Flag, Heart, Plus, Vote } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useSearchParams } from "react-router";

import { meApi, pollsApi, recognitionApi, type PollBody } from "@/api/ess";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, TableSkeleton, TabPanel, Tabs, toast, type TabItem } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { ManagerPicker } from "@/features/employees/ManagerPicker";
import type { EmployeeRef } from "@/types/api";
import type { MyChecklist, Poll, RecognitionPost } from "@/types/ess";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

// --- My onboarding / offboarding --------------------------------------------------------

export function MyOnboardingPage() {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["me", "onboarding"], queryFn: meApi.checklists });
  const update = useMutation({
    mutationFn: ({ kind, id, done }: { kind: MyChecklist["kind"]; id: string; done: boolean }) => meApi.updateTask(kind, id, done ? "completed" : "pending"),
    onSuccess: (data) => {
      qc.setQueryData(["me", "onboarding"], data);
      qc.invalidateQueries({ queryKey: ["me", "dashboard"] });
    },
    onError: (err) => toast(errorMessage(err, "Could not update the task"), "error"),
  });
  return (
    <>
      <PageHeader title="My onboarding" description="Your joining or exit checklist. Tasks owned by HR or your manager are shown for information when HR shares them." />
      {list.isLoading ? (
        <LoadingState />
      ) : list.error ? (
        <ErrorState error={list.error} onRetry={() => list.refetch()} />
      ) : !list.data?.length ? (
        <EmptyState title="No checklist" description="You have no onboarding or offboarding checklist." />
      ) : (
        <div className="space-y-6">
          {list.data.map((c) => {
            const pct = c.total_tasks ? Math.round((100 * c.completed_tasks) / c.total_tasks) : 0;
            return (
              <Card
                key={c.id}
                title={`${c.kind === "onboarding" ? "Onboarding" : "Offboarding"}${c.start_date ? ` from ${formatDate(c.start_date)}` : ""}${c.exit_date ? ` · last day ${formatDate(c.exit_date)}` : ""}`}
              >
                <div className="mb-4">
                  <div className="flex justify-between text-sm text-slate-600">
                    <span>Overall progress</span>
                    <span className="tabular-nums">
                      {c.completed_tasks} of {c.total_tasks}
                    </span>
                  </div>
                  <div className="mt-1 h-2 overflow-hidden rounded-full bg-slate-100" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label="Checklist progress">
                    <div className="h-full rounded-full bg-brand-500" style={{ width: `${pct}%` }} />
                  </div>
                </div>
                {!c.tasks.length ? (
                  <p className="text-sm text-slate-500">No tasks for you right now.</p>
                ) : (
                  <ul className="divide-y divide-slate-100">
                    {c.tasks.map((t) => (
                      <li key={t.id} className="flex items-start gap-3 py-3">
                        {t.assigned_to_me ? (
                          <button
                            type="button"
                            className="mt-0.5 rounded-full p-1 text-brand-700 hover:bg-brand-50"
                            aria-label={t.status === "completed" ? `Mark “${t.title}” not done` : `Mark “${t.title}” done`}
                            onClick={() => update.mutate({ kind: c.kind, id: t.id, done: t.status !== "completed" })}
                          >
                            {t.status === "completed" ? <CheckCircle2 className="size-6" aria-hidden="true" /> : <Circle className="size-6" aria-hidden="true" />}
                          </button>
                        ) : (
                          <span className="mt-0.5 p-1 text-slate-300" aria-hidden="true">
                            {t.status === "completed" ? <CheckCircle2 className="size-6" /> : <Circle className="size-6" />}
                          </span>
                        )}
                        <div className="min-w-0 flex-1 text-sm">
                          <p className={clsx("font-medium", t.status === "completed" ? "text-slate-500 line-through" : "text-slate-900")}>{t.title}</p>
                          {t.description && <p className="text-slate-600">{t.description}</p>}
                          <p className="text-xs text-slate-500">
                            {t.assigned_to_me ? "Your task" : `Handled by ${t.owner_label}`}
                            {t.due_date && ` · due ${formatDate(t.due_date)}`}
                            {t.overdue && <span className="font-medium text-warning"> · overdue</span>}
                          </p>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </Card>
            );
          })}
        </div>
      )}
    </>
  );
}

// --- Polls ------------------------------------------------------------------------------

const RESULTS_LABELS: Record<Poll["results_visibility"], string> = {
  always: "Results always visible",
  after_vote: "Results after voting",
  after_close: "Results after the poll closes",
  managers_only: "Results visible to HR only",
};

function PollCard({ poll }: { poll: Poll }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const [choice, setChoice] = useState(poll.my_option_id ?? "");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const refresh = (p?: Poll) => {
    if (p) qc.setQueryData(["polls", "one", p.id], p);
    qc.invalidateQueries({ queryKey: ["polls"] });
  };
  const vote = useMutation({
    mutationFn: () => pollsApi.vote(poll.id, choice),
    onSuccess: (p) => (refresh(p), toast("Thanks, your answer was recorded.")),
    onError: (err) => toast(errorMessage(err, "Could not record your answer"), "error"),
  });
  const act = useMutation({
    mutationFn: (action: "publish" | "close" | "archive") => pollsApi.transition(poll.id, action),
    onSuccess: (p) => refresh(p),
    onError: (err) => toast(errorMessage(err, "The action failed"), "error"),
  });
  const remove = useMutation({ mutationFn: () => pollsApi.remove(poll.id), onSuccess: () => refresh() });
  const total = poll.total_votes ?? 0;
  return (
    <article aria-label={poll.question}>
    <Card>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold text-slate-900">{poll.question}</h2>
          <p className="mt-1 flex flex-wrap gap-2 text-xs text-slate-500">
            <Badge tone={poll.status === "published" ? (poll.open_for_voting ? "green" : "amber") : "gray"}>
              {poll.status === "published" ? (poll.open_for_voting ? "Open" : "Not open now") : poll.status[0]!.toUpperCase() + poll.status.slice(1)}
            </Badge>
            {poll.anonymous && <Badge tone="indigo">Anonymous: individual answers are not stored</Badge>}
            <span>{RESULTS_LABELS[poll.results_visibility]}</span>
            {poll.ends_at && <span>Ends {formatDateTime(poll.ends_at)}</span>}
          </p>
        </div>
        {poll.can_manage && (
          <div className="flex flex-wrap gap-1">
            {poll.status === "draft" && <Button variant="secondary" onClick={() => act.mutate("publish")}>Publish</Button>}
            {poll.status === "published" && <Button variant="ghost" onClick={() => act.mutate("close")}>Close</Button>}
            {poll.status !== "archived" && <Button variant="ghost" onClick={() => act.mutate("archive")}>Archive</Button>}
            {(poll.status === "draft" || poll.status === "archived") && <Button variant="ghost" onClick={() => setConfirmDelete(true)}>Delete</Button>}
          </div>
        )}
      </div>
      {poll.description && <p className="mt-2 text-sm whitespace-pre-line text-slate-700">{poll.description}</p>}
      <fieldset className="mt-4 space-y-2" disabled={!poll.open_for_voting || poll.has_voted || !can(Perm.POLLS_VOTE)}>
        <legend className="sr-only">Answers</legend>
        {poll.options.map((o) => {
          const pct = poll.results_visible && total ? Math.round((100 * (o.votes ?? 0)) / total) : null;
          return (
            <label key={o.id} className={clsx("relative flex min-h-11 cursor-pointer items-center gap-3 overflow-hidden rounded-lg px-3 py-2 ring-1", choice === o.id ? "ring-brand-500" : "ring-slate-200")}>
              {pct !== null && <span className="absolute inset-y-0 left-0 bg-brand-50" style={{ width: `${pct}%` }} aria-hidden="true" />}
              <input type="radio" name={`poll-${poll.id}`} value={o.id} checked={choice === o.id} onChange={() => setChoice(o.id)} className="relative size-4" />
              <span className="relative flex-1 text-sm text-slate-800">{o.label}</span>
              {pct !== null && (
                <span className="relative text-xs font-medium text-slate-600 tabular-nums">
                  {o.votes} · {pct}%
                </span>
              )}
            </label>
          );
        })}
      </fieldset>
      <div className="mt-3 flex flex-wrap items-center gap-3 text-sm">
        {poll.open_for_voting && !poll.has_voted && can(Perm.POLLS_VOTE) && (
          <Button onClick={() => vote.mutate()} disabled={!choice} loading={vote.isPending}>
            <Vote className="size-4" aria-hidden="true" /> Submit answer
          </Button>
        )}
        {poll.has_voted && <span className="text-success">You answered this poll.</span>}
        {poll.results_visible ? <span className="text-slate-500">{total} answer(s)</span> : <span className="text-slate-500">Results are not visible yet.</span>}
      </div>
      {confirmDelete && (
        <ConfirmDialog title="Delete this poll?" confirmLabel="Delete" onConfirm={() => remove.mutate()} onCancel={() => setConfirmDelete(false)} busy={remove.isPending}>
          Its answers and counts are deleted permanently.
        </ConfirmDialog>
      )}
    </Card>
    </article>
  );
}

function NewPollDialog({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const [form, setForm] = useState<PollBody>({ question: "", description: "", options: ["", ""], anonymous: false, results_visibility: "after_vote", audience: { all: true } });
  const [ends, setEnds] = useState("");
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () =>
      pollsApi.create({ ...form, description: form.description || null, options: form.options.map((o) => o.trim()).filter(Boolean), ends_at: ends ? new Date(ends).toISOString() : null }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["polls"] });
      toast("Poll saved as a draft. Publish it when ready.");
      onClose();
    },
    onError: (err) => setError(errorMessage(err, "Could not save the poll")),
  });
  return (
    <Dialog title="New poll" onClose={onClose} wide>
      <form
        className="space-y-4"
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          setError(null);
          save.mutate();
        }}
      >
        {error && <Alert>{error}</Alert>}
        <Field label="Question" htmlFor="poll-q" required>
          <Input id="poll-q" value={form.question} onChange={(e) => setForm({ ...form, question: e.target.value })} maxLength={300} required />
        </Field>
        <Field label="Details (optional)" htmlFor="poll-d">
          <Textarea id="poll-d" rows={2} value={form.description ?? ""} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        </Field>
        <fieldset className="space-y-2">
          <legend className="text-sm font-medium text-slate-700">Answers</legend>
          {form.options.map((o, i) => (
            <Input
              key={i}
              aria-label={`Answer ${i + 1}`}
              value={o}
              maxLength={200}
              onChange={(e) => setForm({ ...form, options: form.options.map((x, j) => (j === i ? e.target.value : x)) })}
            />
          ))}
          {form.options.length < 10 && (
            <Button type="button" variant="ghost" onClick={() => setForm({ ...form, options: [...form.options, ""] })}>
              <Plus className="size-4" aria-hidden="true" /> Add answer
            </Button>
          )}
        </fieldset>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Results" htmlFor="poll-r">
            <Select id="poll-r" value={form.results_visibility} onChange={(e) => setForm({ ...form, results_visibility: e.target.value as Poll["results_visibility"] })}>
              {Object.entries(RESULTS_LABELS).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Closes (optional)" htmlFor="poll-end">
            <Input id="poll-end" type="datetime-local" value={ends} onChange={(e) => setEnds(e.target.value)} />
          </Field>
        </div>
        <label className="flex items-start gap-2 text-sm text-slate-700">
          <input type="checkbox" className="mt-0.5 size-4 rounded border-slate-300" checked={form.anonymous} onChange={(e) => setForm({ ...form, anonymous: e.target.checked })} />
          <span>
            Anonymous — only counts are stored; nobody, including HR, can see who chose what. This cannot be changed after publishing.
          </span>
        </label>
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Save draft
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function PollsPage() {
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const [creating, setCreating] = useState(false);
  const polls = useQuery({ queryKey: ["polls", page], queryFn: () => pollsApi.list({ page }) });
  return (
    <>
      <PageHeader
        title="Polls"
        description="Quick company polls. One answer per person."
        actions={can(Perm.POLLS_MANAGE) && <Button onClick={() => setCreating(true)}><Plus className="size-4" aria-hidden="true" /> New poll</Button>}
      />
      {polls.isLoading ? (
        <TableSkeleton />
      ) : polls.error ? (
        <ErrorState error={polls.error} onRetry={() => polls.refetch()} />
      ) : !polls.data?.items.length ? (
        <EmptyState title="No polls right now" />
      ) : (
        <div className="space-y-4">
          {polls.data.items.map((p) => (
            <PollCard key={p.id} poll={p} />
          ))}
          <Pagination page={page} pages={polls.data.pages} total={polls.data.total} pageSize={20} onPageChange={setPage} />
        </div>
      )}
      {creating && <NewPollDialog onClose={() => setCreating(false)} />}
    </>
  );
}

// --- Recognition ------------------------------------------------------------------------

function PraiseDialog({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const categories = useQuery({ queryKey: ["recognition", "categories"], queryFn: () => recognitionApi.categories() });
  const [recipient, setRecipient] = useState<EmployeeRef | null>(null);
  const [category, setCategory] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => recognitionApi.create({ recipient_employee_id: recipient!.id, category_id: category || null, message: message.trim() }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["recognition"] });
      toast("Recognition posted.");
      onClose();
    },
    onError: (err) => setError(errorMessage(err, "Could not post")),
  });
  return (
    <Dialog title="Recognise a colleague" description="Everyone in the company can see this post." onClose={onClose}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (!recipient) return setError("Choose a colleague.");
          if (message.trim().length < 5) return setError("Write a short message (at least 5 characters).");
          setError(null);
          save.mutate();
        }}
      >
        {error && <Alert>{error}</Alert>}
        <Field label="Colleague" htmlFor="praise-who" required>
          <ManagerPicker id="praise-who" value={recipient} onChange={setRecipient} />
        </Field>
        {!!categories.data?.length && (
          <Field label="Value (optional)" htmlFor="praise-cat">
            <Select id="praise-cat" value={category} onChange={(e) => setCategory(e.target.value)}>
              <option value="">None</option>
              {categories.data.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </Select>
          </Field>
        )}
        <Field label="Message" htmlFor="praise-msg" required>
          <Textarea id="praise-msg" rows={4} value={message} onChange={(e) => setMessage(e.target.value)} maxLength={1000} />
        </Field>
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Post
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function PostCard({ post, moderator }: { post: RecognitionPost; moderator: boolean }) {
  const qc = useQueryClient();
  const [reporting, setReporting] = useState(false);
  const [moderating, setModerating] = useState<"hide" | "restore" | "remove" | "dismiss_reports" | null>(null);
  const [reason, setReason] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: ["recognition"] });
  const report = useMutation({
    mutationFn: () => recognitionApi.report(post.id, reason),
    onSuccess: () => (refresh(), setReporting(false), setReason(""), toast("Thanks, HR will review the post.")),
    onError: (err) => toast(errorMessage(err, "Could not report"), "error"),
  });
  const moderate = useMutation({
    mutationFn: () => recognitionApi.moderate(post.id, moderating!, reason),
    onSuccess: () => (refresh(), setModerating(null), setReason(""), toast("Moderation recorded.")),
    onError: (err) => toast(errorMessage(err, "Could not moderate"), "error"),
  });
  return (
    <Card>
      <div className="flex items-start gap-3">
        <Heart className="mt-0.5 size-5 shrink-0 text-brand-500" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="text-sm text-slate-900">
            <span className="font-semibold">{post.author?.full_name ?? "A colleague"}</span> recognised{" "}
            <span className="font-semibold">{post.recipient.full_name}</span>
            {post.category && <Badge tone="indigo">{post.category}</Badge>}
            {post.status === "hidden" && <Badge tone="amber">Hidden</Badge>}
          </p>
          <p className="mt-1 text-sm whitespace-pre-line text-slate-700">{post.message || <em className="text-slate-400">Removed by a moderator</em>}</p>
          <p className="mt-1 text-xs text-slate-500">
            {formatDateTime(post.created_at)}
            {moderator && post.open_reports ? ` · ${post.open_reports} open report(s)` : ""}
          </p>
          <div className="mt-2 flex flex-wrap gap-1">
            {post.can_report && (
              <Button variant="ghost" onClick={() => setReporting(true)}>
                <Flag className="size-4" aria-hidden="true" /> Report
              </Button>
            )}
            {post.reported_by_me && <span className="text-xs text-slate-500">You reported this post.</span>}
            {moderator && post.status !== "removed" && (
              <>
                {post.status === "published" ? (
                  <Button variant="ghost" onClick={() => setModerating("hide")}>Hide</Button>
                ) : (
                  <Button variant="ghost" onClick={() => setModerating("restore")}>Restore</Button>
                )}
                <Button variant="ghost" onClick={() => setModerating("remove")}>Remove</Button>
                {!!post.open_reports && <Button variant="ghost" onClick={() => setModerating("dismiss_reports")}>Dismiss reports</Button>}
              </>
            )}
          </div>
        </div>
      </div>
      {(reporting || moderating) && (
        <Dialog title={reporting ? "Report this post" : `Moderation: ${moderating?.replace("_", " ")}`} onClose={() => (setReporting(false), setModerating(null))}>
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (reporting) report.mutate();
              else moderate.mutate();
            }}
          >
            <Field label="Reason" htmlFor="mod-reason" required hint={moderating === "remove" ? "Removing erases the message permanently; the decision is kept in the audit trail." : undefined}>
              <Textarea id="mod-reason" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} minLength={reporting ? 5 : 3} maxLength={500} required />
            </Field>
            <div className="flex justify-end gap-3">
              <Button type="button" variant="secondary" onClick={() => (setReporting(false), setModerating(null))}>
                Cancel
              </Button>
              <Button type="submit" variant={moderating === "remove" ? "danger" : "primary"} loading={report.isPending || moderate.isPending}>
                Confirm
              </Button>
            </div>
          </form>
        </Dialog>
      )}
    </Card>
  );
}

function Feed({ queue }: { queue: boolean }) {
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const feed = useQuery({ queryKey: ["recognition", queue, page], queryFn: () => recognitionApi.feed({ queue, page }) });
  if (feed.isLoading) return <TableSkeleton />;
  if (feed.error) return <ErrorState error={feed.error} onRetry={() => feed.refetch()} />;
  if (!feed.data?.items.length) return <EmptyState title={queue ? "Nothing to review" : "No recognition yet"} description={queue ? undefined : "Be the first to thank a colleague."} />;
  return (
    <div className="space-y-4">
      {feed.data.items.map((p) => (
        <PostCard key={p.id} post={p} moderator={can(Perm.RECOGNITION_MODERATE)} />
      ))}
      <Pagination page={page} pages={feed.data.pages} total={feed.data.total} pageSize={20} onPageChange={setPage} />
    </div>
  );
}

function Categories() {
  const qc = useQueryClient();
  const cats = useQuery({ queryKey: ["recognition", "categories", "all"], queryFn: () => recognitionApi.categories(true) });
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: () => recognitionApi.createCategory({ name: name.trim() }),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["recognition"] }), setName("")),
    onError: (err) => toast(errorMessage(err, "Could not add the value"), "error"),
  });
  const toggle = useMutation({
    mutationFn: ({ id, status }: { id: string; status: "active" | "inactive" }) => recognitionApi.setCategoryStatus(id, status),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["recognition"] }),
  });
  return (
    <Card title="Company values">
      <ul className="mb-4 divide-y divide-slate-100 text-sm">
        {cats.data?.map((c) => (
          <li key={c.id} className="flex items-center justify-between py-2">
            <span>
              {c.name} {c.status === "inactive" && <Badge>Inactive</Badge>}
            </span>
            <Button variant="ghost" onClick={() => toggle.mutate({ id: c.id, status: c.status === "active" ? "inactive" : "active" })}>
              {c.status === "active" ? "Deactivate" : "Activate"}
            </Button>
          </li>
        ))}
        {!cats.data?.length && <li className="py-2 text-slate-500">No values yet.</li>}
      </ul>
      <form
        className="flex items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (name.trim().length >= 2) create.mutate();
        }}
      >
        <Field label="New value" htmlFor="val-name">
          <Input id="val-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} />
        </Field>
        <Button type="submit" variant="secondary" loading={create.isPending}>
          Add
        </Button>
      </form>
    </Card>
  );
}

export function RecognitionPage() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const [posting, setPosting] = useState(false);
  const moderator = can(Perm.RECOGNITION_MODERATE);
  const tabs: TabItem[] = [
    { id: "feed", label: "Feed" },
    ...(moderator ? [{ id: "review", label: "To review" }, { id: "values", label: "Values" }] : []),
  ];
  const active = tabs.find((t) => t.id === params.get("tab"))?.id ?? "feed";
  return (
    <>
      <PageHeader
        title="Recognition"
        description="Thank colleagues publicly. Posts are visible to everyone in the company and are never used as ratings."
        actions={can(Perm.RECOGNITION_CREATE) && <Button onClick={() => setPosting(true)}><Heart className="size-4" aria-hidden="true" /> Recognise someone</Button>}
      />
      {tabs.length > 1 && <Tabs tabs={tabs} active={active} onChange={(id) => setParams({ tab: id }, { replace: true })} label="Recognition sections" />}
      <TabPanel id={active}>
        {active === "feed" && <Feed queue={false} />}
        {active === "review" && <Feed queue />}
        {active === "values" && <Categories />}
      </TabPanel>
      {posting && <PraiseDialog onClose={() => setPosting(false)} />}
    </>
  );
}

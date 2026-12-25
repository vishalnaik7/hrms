import { CheckCircle2, CircleDashed, Upload } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { ApiError } from "@/api/client";
import { portalApi } from "@/api/growth";
import { FileUpload, toast } from "@/components/feedback";
import { Alert, Badge, Button, Card, Field, LoadingState, Textarea } from "@/components/ui";
import type { PortalTask, PortalView } from "@/types/growth";
import { formatDate } from "@/utils/format";

// The short portal session (not the e-mailed link) is kept for this tab only, so a reload works;
// it expires within the hour and never grants HRMS access.
const STORE = "preboarding-portal-session";
const MAX_BYTES = 10 * 1024 * 1024;

function readStored(): string | null {
  try {
    return sessionStorage.getItem(STORE);
  } catch {
    return null;
  }
}

function store(value: string | null) {
  try {
    if (value) sessionStorage.setItem(STORE, value);
    else sessionStorage.removeItem(STORE);
  } catch {
    /* private mode: the session simply does not survive a reload */
  }
}

/** The candidate's pre-joining portal (public route on the company's host). */
export function PreboardingPortalPage() {
  const [token, setToken] = useState<string | null>(null);
  const [view, setView] = useState<PortalView | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (t: string) => {
    try {
      setView(await portalApi.me(t));
    } catch (e) {
      store(null);
      setToken(null);
      setError(e instanceof ApiError ? e.message : "The portal could not be opened.");
    }
  }, []);

  useEffect(() => {
    const raw = new URLSearchParams(window.location.hash.slice(1)).get("token");
    if (raw) {
      // Remove the link token from the address bar and history straight away.
      window.history.replaceState(null, "", window.location.pathname);
      portalApi
        .session(raw)
        .then((s) => (store(s.access_token), setToken(s.access_token), load(s.access_token)))
        .catch((e) => setError(e instanceof ApiError ? e.message : "This link is invalid or has expired."));
      return;
    }
    const saved = readStored();
    if (saved) {
      setToken(saved);
      void load(saved);
    } else setError("Open the pre-joining link from your e-mail to continue.");
  }, [load]);

  const done = view ? view.tasks.filter((t) => t.status === "completed").length : 0;
  return (
    <main className="mx-auto min-h-full max-w-3xl px-4 py-10">
      {error ? (
        <Card title="Pre-joining portal"><Alert>{error}</Alert></Card>
      ) : !view || !token ? (
        <LoadingState label="Opening your pre-joining portal…" />
      ) : (
        <div className="space-y-6">
          <header>
            <p className="text-sm text-slate-500">{view.company}</p>
            <h1 className="text-2xl font-semibold text-slate-900">Welcome, {view.first_name}</h1>
            <p className="mt-1 text-sm text-slate-600">
              Your joining date is <span className="font-medium">{formatDate(view.planned_joining_date)}</span>
              {[view.designation, view.department, view.location].filter(Boolean).length > 0 && ` · ${[view.designation, view.department, view.location].filter(Boolean).join(" · ")}`}.
            </p>
          </header>
          {view.joining_instructions && <Card title="Before your first day"><p className="whitespace-pre-line text-sm text-slate-700">{view.joining_instructions}</p>{view.hr_contact && <p className="mt-3 text-xs text-slate-500">Your HR contact: {view.hr_contact}</p>}</Card>}
          <Card title={`Your steps (${done} of ${view.tasks.length} done)`}>
            {!view.tasks.length ? <p className="text-sm text-slate-500">Nothing to do right now.</p> : (
              <ul className="divide-y divide-slate-100">
                {view.tasks.map((t) => <PortalTaskItem key={t.id} task={t} token={token} onChange={setView} />)}
              </ul>
            )}
          </Card>
          <p className="text-center text-xs text-slate-500">This page is personal. Do not share the link. For questions, contact {view.hr_contact ?? "HR"}.</p>
        </div>
      )}
    </main>
  );
}

function PortalTaskItem({ task, token, onChange }: { task: PortalTask; token: string; onChange: (v: PortalView) => void }) {
  const [answer, setAnswer] = useState(task.response_text ?? "");
  const [busy, setBusy] = useState(false);
  const run = async (f: () => Promise<PortalView>, msg: string) => {
    setBusy(true);
    try {
      onChange(await f());
      toast(msg);
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "That did not work", "error");
    } finally {
      setBusy(false);
    }
  };
  const doneTask = task.status === "completed";
  return (
    <li className="space-y-2 py-4">
      <div className="flex items-start gap-2">
        {doneTask ? <CheckCircle2 className="mt-0.5 size-5 shrink-0 text-success" aria-hidden="true" /> : <CircleDashed className="mt-0.5 size-5 shrink-0 text-slate-400" aria-hidden="true" />}
        <div className="min-w-0 flex-1">
          <p className="font-medium">{task.title} {doneTask ? <Badge tone="green">Done</Badge> : <Badge tone="amber">To do</Badge>}</p>
          {task.description && <p className="text-sm text-slate-600">{task.description}</p>}
          {task.due_date && <p className="text-xs text-slate-500">Please complete by {formatDate(task.due_date)}</p>}
        </div>
      </div>
      {!doneTask && task.kind === "information" && (
        <div className="space-y-2 pl-7">
          <Field label="Your answer" htmlFor={`pt-${task.id}`}><Textarea id={`pt-${task.id}`} rows={2} maxLength={2000} value={answer} onChange={(e) => setAnswer(e.target.value)} /></Field>
          <Button disabled={!answer.trim()} loading={busy} onClick={() => run(() => portalApi.complete(token, task.id, answer), "Saved.")}>Submit</Button>
        </div>
      )}
      {!doneTask && task.kind === "task" && <div className="pl-7"><Button variant="secondary" loading={busy} onClick={() => run(() => portalApi.complete(token, task.id), "Marked as done.")}>Mark as done</Button></div>}
      {!doneTask && task.kind === "document" && (
        <div className="pl-7">
          <FileUpload
            label={`Upload ${task.document_category ?? "document"}`}
            accept=".pdf,.png,.jpg,.jpeg,.webp,.docx,.xlsx"
            maxBytes={MAX_BYTES}
            hint="PDF, image, Word or Excel, up to 10 MB."
            disabled={busy}
            onFile={(f) => run(() => portalApi.upload(token, task.id, f), "Uploaded. Thank you!")}
          />
        </div>
      )}
      {doneTask && task.kind === "document" && <p className="flex items-center gap-1 pl-7 text-xs text-slate-500"><Upload className="size-3" aria-hidden="true" /> Received</p>}
      {doneTask && task.response_text && <p className="pl-7 text-sm text-slate-600">{task.response_text}</p>}
    </li>
  );
}

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { assistantApi, type PolicyAnswer, type ToolResult } from "@/api/phase10";
import { TabPanel, Tabs, toast } from "@/components/feedback";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { AiGovernanceCard } from "@/features/enterprise/Phase11Pages";
import { DraftsPanel } from "@/features/learning/LearningPages";
import { Perm } from "@/utils/permissions";

const STATUS_LABEL: Record<PolicyAnswer["status"], string> = {
  answered: "Answer from your company's documents",
  setup_required: "Matching passages (generated answers not enabled)",
  insufficient_evidence: "Not covered by approved documents",
  ungrounded: "Answer withheld (no source cited)",
  refused: "Declined",
  unavailable: "Assistant unavailable",
};

/** Policy questions with cited sources, and assistant actions that need your confirmation. */
export function AssistantPage() {
  const status = useQuery({ queryKey: ["assistant", "status"], queryFn: assistantApi.status });
  const [tab, setTab] = useState("ask");
  return (
    <>
      <PageHeader
        title="HR assistant"
        description="Answers come only from your company's approved documents, with sources. The assistant can only see and do what you can, and asks before it changes anything."
      />
      {status.data && !status.data.generation_available && (
        <p className="mb-3 text-sm text-slate-600">
          {status.data.provider_configured ? "Your company has not enabled generated answers." : "No AI provider is configured for this installation."} You still get the matching passages from approved documents.
        </p>
      )}
      <Tabs label="Assistant" active={tab} onChange={setTab} tabs={[{ id: "ask", label: "Ask about policies" }, { id: "actions", label: "Actions" }, { id: "drafts", label: "Drafts" }]} />
      <div className="mt-4">
        <TabPanel id={tab}>
          {tab === "ask" && <Ask />}
          {tab === "drafts" && <DraftsPanel />}
          {tab === "actions" && <Actions generation={!!status.data?.generation_available} />}
        </TabPanel>
      </div>
    </>
  );
}

function Ask() {
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<PolicyAnswer | null>(null);
  const ask = useMutation({ mutationFn: () => assistantApi.ask(question), onSuccess: setAnswer, onError: (e) => toast(errorMessage(e, "The question could not be answered"), "error") });
  const vote = useMutation({ mutationFn: (v: 1 | -1) => assistantApi.feedback(answer!.request_id, v), onSuccess: () => toast("Thanks for the feedback.") });
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card title="Your question">
        <form className="space-y-3" onSubmit={(e: FormEvent) => (e.preventDefault(), ask.mutate())}>
          <Textarea aria-label="Question" rows={3} maxLength={1000} placeholder="e.g. How many days of annual leave can I carry forward?" value={question} onChange={(e) => setQuestion(e.target.value)} />
          <Button type="submit" disabled={question.trim().length < 3} loading={ask.isPending}>Ask</Button>
        </form>
      </Card>
      {answer && (
        <Card title={STATUS_LABEL[answer.status]}>
          {answer.answer && <p className="whitespace-pre-wrap text-sm">{answer.answer}</p>}
          <p className="mt-2 text-xs text-slate-500">{answer.notice}</p>
          {answer.sources.length > 0 && (
            <ol className="mt-3 space-y-2 text-sm">
              {answer.sources.map((s) => (
                <li key={s.index} className="rounded border border-slate-200 p-2"><span className="font-medium">[{s.index}] {s.title}</span> <span className="text-xs text-slate-500">v{s.version}{s.heading && ` · ${s.heading}`}</span><p className="mt-1 whitespace-pre-wrap text-slate-700">{s.excerpt}</p></li>
              ))}
            </ol>
          )}
          <div className="mt-3 flex gap-2 text-sm"><Button variant="ghost" onClick={() => vote.mutate(1)}>Helpful</Button><Button variant="ghost" onClick={() => vote.mutate(-1)}>Not helpful</Button></div>
        </Card>
      )}
    </div>
  );
}

const RISK = { read: { label: "Reads your data", tone: "gray" }, draft: { label: "Creates after you confirm", tone: "amber" }, approval: { label: "Submits for approval after you confirm", tone: "amber" } } as const;

function Actions({ generation }: { generation: boolean }) {
  const tools = useQuery({ queryKey: ["assistant", "tools"], queryFn: assistantApi.tools });
  const [result, setResult] = useState<ToolResult | null>(null);
  const [month, setMonth] = useState(new Date().toISOString().slice(0, 7));
  const [message, setMessage] = useState("");
  const run = useMutation({ mutationFn: ({ name, args }: { name: string; args: Record<string, unknown> }) => assistantApi.runTool(name, args), onSuccess: setResult, onError: (e) => toast(errorMessage(e, "The action was refused"), "error") });
  const chat = useMutation({ mutationFn: () => assistantApi.chat(message), onSuccess: (r) => (r.tool ? setResult(r.tool) : toast(r.reply ?? r.notice ?? "No action proposed.")), onError: (e) => toast(errorMessage(e, "The assistant could not help"), "error") });
  if (tools.isLoading) return <LoadingState />;
  if (tools.error) return <ErrorState error={tools.error} onRetry={() => tools.refetch()} />;
  const names = new Set(tools.data?.map((t) => t.name));
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card title="Available actions">
        {!tools.data?.length ? <EmptyState title="No actions available" description="Actions depend on your plan and permissions." /> : (
          <ul className="space-y-2 text-sm">{tools.data.map((t) => <li key={t.name}><span className="font-medium">{t.name.replaceAll("_", " ")}</span> <Badge tone={RISK[t.risk].tone}>{RISK[t.risk].label}</Badge><p className="text-slate-600">{t.description}</p></li>)}</ul>
        )}
        <div className="mt-3 flex flex-wrap gap-2">
          {names.has("my_leave_balance") && <Button variant="secondary" onClick={() => run.mutate({ name: "my_leave_balance", args: {} })}>Show my leave balance</Button>}
          {names.has("my_attendance_summary") && (
            <span className="flex gap-2"><Input aria-label="Month" type="month" value={month} onChange={(e) => setMonth(e.target.value)} /><Button variant="secondary" onClick={() => run.mutate({ name: "my_attendance_summary", args: { month } })}>My attendance</Button></span>
          )}
        </div>
        {generation && (
          <form className="mt-4 space-y-2" onSubmit={(e: FormEvent) => (e.preventDefault(), chat.mutate())}>
            <Field label="Or ask in your own words" htmlFor="as-msg"><Input id="as-msg" maxLength={1000} placeholder="e.g. Request leave on 3 and 4 December" value={message} onChange={(e) => setMessage(e.target.value)} /></Field>
            <Button type="submit" disabled={message.trim().length < 2} loading={chat.isPending}>Send</Button>
          </form>
        )}
      </Card>
      {result && <ResultCard result={result} onChange={setResult} />}
    </div>
  );
}

function ResultCard({ result, onChange }: { result: ToolResult; onChange: (r: ToolResult) => void }) {
  const confirm = useMutation({ mutationFn: () => assistantApi.confirm(result.id), onSuccess: onChange, onError: (e) => toast(errorMessage(e, "Could not complete the action"), "error") });
  const reject = useMutation({ mutationFn: () => assistantApi.reject(result.id), onSuccess: onChange });
  return (
    <Card title={result.tool.replaceAll("_", " ")}>
      {result.status === "proposed" ? (
        <div className="space-y-3 text-sm">
          <Alert tone="green">{result.summary || "The assistant prepared this action."} Nothing happens until you confirm.</Alert>
          <div className="flex gap-2"><Button loading={confirm.isPending} onClick={() => confirm.mutate()}>Confirm</Button><Button variant="ghost" onClick={() => reject.mutate()}>Cancel</Button></div>
        </div>
      ) : (
        <>
          <Badge tone={result.status === "executed" ? "green" : "gray"}>{result.status}</Badge>
          {result.error && <p className="mt-2 text-sm text-red-700">{result.error}</p>}
          {result.result && <pre className="mt-2 max-h-80 overflow-auto rounded bg-slate-50 p-2 text-xs">{JSON.stringify(result.result, null, 2)}</pre>}
        </>
      )}
    </Card>
  );
}

/** Knowledge managers: approved documents, company opt-in and usage. */
export function AssistantAdminPage() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const status = useQuery({ queryKey: ["assistant", "status"], queryFn: assistantApi.status });
  const docs = useQuery({ queryKey: ["assistant", "knowledge"], queryFn: assistantApi.knowledge });
  const usage = useQuery({ queryKey: ["assistant", "usage"], queryFn: assistantApi.usage, enabled: can(Perm.AI_USAGE_READ) });
  const [form, setForm] = useState({ title: "", text: "", audience: "everyone" });
  const refresh = () => qc.invalidateQueries({ queryKey: ["assistant"] });
  const add = useMutation({ mutationFn: () => assistantApi.addKnowledge(form), onSuccess: () => (setForm({ title: "", text: "", audience: "everyone" }), refresh(), toast("Document added and indexed.")), onError: (e) => toast(errorMessage(e, "Could not add the document"), "error") });
  const imp = useMutation({ mutationFn: assistantApi.importPolicies, onSuccess: (r) => (refresh(), toast(`${r.added} published policies indexed.`)), onError: (e) => toast(errorMessage(e, "Import failed"), "error") });
  const del = useMutation({ mutationFn: assistantApi.deleteKnowledge, onSuccess: refresh });
  const toggle = useMutation({ mutationFn: (v: boolean) => assistantApi.setEnabled(v), onSuccess: (s) => (qc.setQueryData(["assistant", "status"], s), toast(s.company_enabled ? "Generated answers enabled." : "Generated answers disabled.")), onError: (e) => toast(errorMessage(e, "Could not change the setting"), "error") });
  return (
    <>
      <PageHeader title="Assistant knowledge" description="Only documents listed here can be cited. Replace a document to publish a new version." />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Generated answers">
          <p className="text-sm text-slate-600">
            Provider: {status.data?.provider_configured ? `${status.data.provider} (${status.data.model})` : "not configured by the platform"}. When enabled, the question and the matching policy excerpts (never other employee data) are sent to the provider.
          </p>
          <Button className="mt-3" variant={status.data?.company_enabled ? "secondary" : "primary"} disabled={!status.data?.provider_configured} loading={toggle.isPending} onClick={() => toggle.mutate(!status.data?.company_enabled)}>
            {status.data?.company_enabled ? "Disable generated answers" : "Enable generated answers"}
          </Button>
        </Card>
        <Card title="Add a policy document" actions={<Button variant="secondary" loading={imp.isPending} onClick={() => imp.mutate()}>Import published policies</Button>}>
          <form className="space-y-3" onSubmit={(e: FormEvent) => (e.preventDefault(), add.mutate())}>
            <Field label="Title" htmlFor="kn-title"><Input id="kn-title" required minLength={2} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></Field>
            <Field label="Text" htmlFor="kn-text"><Textarea id="kn-text" rows={6} required minLength={20} value={form.text} onChange={(e) => setForm({ ...form, text: e.target.value })} /></Field>
            <Field label="Who may see it" htmlFor="kn-aud"><Select id="kn-aud" value={form.audience} onChange={(e) => setForm({ ...form, audience: e.target.value })}><option value="everyone">Everyone in the company</option></Select></Field>
            <Button type="submit" loading={add.isPending}>Add</Button>
          </form>
        </Card>
        <Card title="Documents" className="lg:col-span-2">
          {!docs.data?.length ? <EmptyState title="No documents" description="The assistant cannot answer anything until approved documents are added." /> : (
            <table className="w-full text-sm"><thead><tr className="text-left text-slate-500"><th className="py-1">Title</th><th>Version</th><th>Status</th><th>Passages</th><th /></tr></thead>
              <tbody>{docs.data.map((d) => <tr key={d.id} className="border-t border-slate-100"><td className="py-1">{d.title}</td><td>v{d.version}</td><td><Badge tone={d.status === "active" ? "green" : d.status === "failed" ? "red" : "gray"}>{d.status}</Badge>{d.error && <span className="ml-1 text-xs text-red-700">{d.error}</span>}</td><td>{d.chunks}</td><td className="text-right"><Button variant="ghost" onClick={() => del.mutate(d.id)}>Delete</Button></td></tr>)}</tbody>
            </table>
          )}
        </Card>
        {usage.data && (
          <Card title="Usage (30 days)" className="lg:col-span-2">
            <table className="w-full text-sm"><thead><tr className="text-left text-slate-500"><th className="py-1">Day</th><th>Outcome</th><th>Requests</th><th>Tokens in/out</th></tr></thead>
              <tbody>{usage.data.by_day.map((u, i) => <tr key={i} className="border-t border-slate-100"><td className="py-1">{u.day}</td><td>{u.status.replaceAll("_", " ")}</td><td>{u.requests}</td><td>{u.input_tokens}/{u.output_tokens}</td></tr>)}</tbody>
            </table>
          </Card>
        )}
        {can(Perm.AI_USAGE_READ) && (
          <div className="lg:col-span-2">
            <AiGovernanceCard />
          </div>
        )}
      </div>
    </>
  );
}

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { downloadFile } from "@/api/client";
import {
  aiGovernanceApi,
  enterpriseApi,
  integrationsApi,
  type AiGovernanceUpdate,
  type DashboardMetric,
  type DashboardSection,
  type IntegrationConnection,
  type IntegrationCategory,
  type IntegrationsOverview,
} from "@/api/phase11";
import { aiOpsApi, deliveriesApi } from "@/api/phase15";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, Tabs, TabPanel, toast } from "@/components/feedback";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { BarChartCard } from "@/features/dashboard/BarChartCard";
import { useOrgOptions } from "@/features/strength/shared";
import { formatDate, formatDateTime, formatNumber } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const REASONS: Record<string, string> = {
  not_in_plan: "Not included in your company's plan.",
  no_permission: "Your role cannot see this data.",
  not_implemented: "This module is not available yet.",
};

function metricValue(m: DashboardMetric): string {
  if (m.value === null) return "—";
  const n = formatNumber(m.value);
  if (m.unit === "%") return `${n}%`;
  return m.unit ? `${n} ${m.unit}` : n;
}

function SectionCard({ section }: { section: DashboardSection }) {
  if (!section.available) {
    return (
      <Card title={section.title}>
        <p className="text-sm text-slate-500">{REASONS[section.reason ?? ""] ?? "Not available."}</p>
      </Card>
    );
  }
  return (
    <div className="space-y-4">
      <Card title={section.title}>
        <dl className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          {section.metrics.map((m) => (
            <div key={m.key} className="min-w-0">
              <dt className="text-xs text-slate-500">{m.label}</dt>
              <dd className="mt-1 text-2xl font-semibold tabular-nums text-slate-900">
                {m.link ? (
                  <Link to={m.link} className="hover:text-brand-700 hover:underline" aria-label={`${m.label}: ${metricValue(m)} — open records`}>
                    {metricValue(m)}
                  </Link>
                ) : (
                  metricValue(m)
                )}
              </dd>
              {m.secondary !== null && m.secondary > 0 && <dd className="text-xs text-warning">{formatNumber(m.secondary)} waiting too long</dd>}
            </div>
          ))}
        </dl>
        {section.note && <p className="mt-3 text-xs text-slate-500">{section.note}</p>}
      </Card>
      {section.series
        .filter((s) => s.points.length > 0)
        .map((s) => (
          <BarChartCard
            key={s.key}
            title={s.label}
            data={s.points.map(([label, count]) => ({ label: label.replaceAll("_", " "), count }))}
            valueLabel={s.label.split(" ")[0] ?? "Value"}
            exportName={`${section.key}-${s.key}`}
          />
        ))}
    </div>
  );
}

export function EnterpriseDashboardPage() {
  const { can } = useAuth();
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [locationId, setLocationId] = useState("");
  const { departments, locations } = useOrgOptions();
  const filters = { start: start || undefined, end: end || undefined, department_id: departmentId || undefined, location_id: locationId || undefined };
  const data = useQuery({ queryKey: ["enterprise-dashboard", filters], queryFn: () => enterpriseApi.dashboard(filters) });
  const exporting = useMutation({
    mutationFn: () => downloadFile(enterpriseApi.exportPath(filters), "enterprise-dashboard.csv"),
    onError: () => toast("The export failed", "error"),
  });
  return (
    <>
      <PageHeader
        title="Enterprise dashboard"
        description="Live figures from your company's records across modules. Every number links to the records behind it; sections you cannot see say why."
        actions={
          can(Perm.REPORTS_EXPORT) ? (
            <Button variant="secondary" loading={exporting.isPending} onClick={() => exporting.mutate()}>
              <Download className="mr-1.5 size-4" aria-hidden /> Export CSV
            </Button>
          ) : undefined
        }
      />
      <Card className="mb-6">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Field label="From" htmlFor="ed-start"><Input id="ed-start" type="date" value={start} onChange={(e) => setStart(e.target.value)} /></Field>
          <Field label="To" htmlFor="ed-end"><Input id="ed-end" type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></Field>
          <Field label="Department" htmlFor="ed-dept">
            <Select id="ed-dept" value={departmentId} onChange={(e) => setDepartmentId(e.target.value)}>
              <option value="">All departments</option>
              {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </Select>
          </Field>
          <Field label="Location" htmlFor="ed-loc">
            <Select id="ed-loc" value={locationId} onChange={(e) => setLocationId(e.target.value)}>
              <option value="">All locations</option>
              {locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
            </Select>
          </Field>
        </div>
        {data.data && (
          <p className="mt-3 text-xs text-slate-500">
            {formatDate(data.data.start)} – {formatDate(data.data.end)} · {data.data.scope === "team" ? "Your reporting line" : "Whole company"} · updated{" "}
            {formatDateTime(data.data.generated_at)}
          </p>
        )}
      </Card>
      {data.isLoading ? (
        <LoadingState />
      ) : data.error || !data.data ? (
        <ErrorState error={data.error} onRetry={() => data.refetch()} />
      ) : (
        <div className="grid gap-6 xl:grid-cols-2">
          {data.data.sections.map((s) => <SectionCard key={s.key} section={s} />)}
        </div>
      )}
    </>
  );
}

// --- AI governance (shown on the assistant admin page) -------------------------------------------

export function AiGovernanceCard() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const gov = useQuery({ queryKey: ["ai-governance"], queryFn: () => aiGovernanceApi.get(30) });
  const history = useQuery({ queryKey: ["ai-governance", "history"], queryFn: aiGovernanceApi.history });
  const [draft, setDraft] = useState<AiGovernanceUpdate>({});
  const save = useMutation({
    mutationFn: () => aiGovernanceApi.update(draft),
    onSuccess: (g) => {
      qc.setQueryData(["ai-governance"], g);
      qc.invalidateQueries({ queryKey: ["ai-governance", "history"] });
      setDraft({});
      toast("AI settings saved");
    },
    onError: (e: Error) => toast(e.message, "error"),
  });
  if (gov.isLoading) return <LoadingState />;
  if (gov.error || !gov.data) return <ErrorState error={gov.error} onRetry={() => gov.refetch()} />;
  const g = gov.data;
  const s = { ...g.settings, ...draft };
  const editable = can(Perm.AI_KNOWLEDGE_MANAGE);
  const num = (v: string) => (v === "" ? null : Number(v));
  return (
    <div className="space-y-6">
      <Card title="Governance (last 30 days)">
        <dl className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          <div><dt className="text-xs text-slate-500">Requests</dt><dd className="text-xl font-semibold tabular-nums">{formatNumber(g.requests)}</dd></div>
          <div><dt className="text-xs text-slate-500">Failed</dt><dd className="text-xl font-semibold tabular-nums">{g.failure_rate === null ? "—" : `${g.failure_rate}%`}</dd></div>
          <div><dt className="text-xs text-slate-500">Latency p50 / p95</dt><dd className="text-xl font-semibold tabular-nums">{g.latency_ms.p50 ?? "—"} / {g.latency_ms.p95 ?? "—"} ms</dd></div>
          <div>
            <dt className="text-xs text-slate-500">Estimated cost</dt>
            <dd className="text-xl font-semibold tabular-nums">{g.estimated_cost ? `${g.estimated_cost.amount} ${g.estimated_cost.currency}` : "—"}</dd>
            {!g.estimated_cost && <dd className="text-xs text-slate-500">Enter your provider's prices to estimate cost.</dd>}
          </div>
          <div><dt className="text-xs text-slate-500">Tokens in / out</dt><dd className="text-sm tabular-nums">{formatNumber(g.tokens.input)} / {formatNumber(g.tokens.output)}</dd></div>
          <div>
            <dt className="text-xs text-slate-500">Monthly quota</dt>
            <dd className="text-sm tabular-nums">{g.quota.monthly_token_quota ? `${formatNumber(g.quota.used_this_month)} of ${formatNumber(g.quota.monthly_token_quota)}` : "No quota"}</dd>
          </div>
          <div><dt className="text-xs text-slate-500">Provider</dt><dd className="text-sm">{g.provider.configured ? `${g.provider.provider} · ${g.provider.model}` : "Not configured"}</dd></div>
          <div>
            <dt className="text-xs text-slate-500">Prompt versions</dt>
            <dd className="text-xs text-slate-600">{Object.entries(g.prompt_versions).map(([k, v]) => `${k} (${v})`).join(", ")}</dd>
          </div>
        </dl>
        <p className="mt-3 text-xs text-slate-500">{g.provider.note} Questions and answers are never stored — only outcome, tokens and timing.</p>
      </Card>
      <Card title={`Settings (version ${g.settings.config_version})`}>
        <fieldset disabled={!editable || save.isPending} className="grid gap-4 sm:grid-cols-2">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={s.policy_answers_enabled} onChange={(e) => setDraft({ ...draft, policy_answers_enabled: e.target.checked })} />
            Generated policy answers
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={s.assistant_actions_enabled} onChange={(e) => setDraft({ ...draft, assistant_actions_enabled: e.target.checked })} />
            Assistant actions (always confirmed by the user)
          </label>
          <Field label="Daily request limit" htmlFor="ai-daily">
            <Input id="ai-daily" type="number" min={1} value={s.daily_request_limit ?? ""} onChange={(e) => setDraft({ ...draft, daily_request_limit: num(e.target.value) })} />
          </Field>
          <Field label="Monthly token quota" htmlFor="ai-quota">
            <Input id="ai-quota" type="number" min={1000} value={s.monthly_token_quota ?? ""} onChange={(e) => setDraft({ ...draft, monthly_token_quota: num(e.target.value) })} />
          </Field>
          <Field label="Input price per million tokens" htmlFor="ai-in">
            <Input id="ai-in" inputMode="decimal" value={s.input_price_per_mtok ?? ""} onChange={(e) => setDraft({ ...draft, input_price_per_mtok: e.target.value || null })} />
          </Field>
          <Field label="Output price per million tokens" htmlFor="ai-out">
            <Input id="ai-out" inputMode="decimal" value={s.output_price_per_mtok ?? ""} onChange={(e) => setDraft({ ...draft, output_price_per_mtok: e.target.value || null })} />
          </Field>
          <Field label="Price currency" htmlFor="ai-cur">
            <Input id="ai-cur" maxLength={3} value={s.price_currency ?? ""} onChange={(e) => setDraft({ ...draft, price_currency: e.target.value.toUpperCase() || null })} />
          </Field>
        </fieldset>
        {editable && (
          <div className="mt-4">
            <Button onClick={() => save.mutate()} loading={save.isPending} disabled={Object.keys(draft).length === 0}>Save settings</Button>
          </div>
        )}
      </Card>
      <Card title="Change history">
        {!history.data?.length ? (
          <p className="text-sm text-slate-500">No changes recorded yet.</p>
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {history.data.map((h) => (
              <li key={h.version} className="py-2">
                Version {h.version} · {h.changed_by ?? "Unknown"} · {formatDateTime(h.changed_at)}
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}

// --- Integrations --------------------------------------------------------------------------------

const STATUS_TONE: Record<string, "green" | "red" | "gray" | "amber"> = {
  ok: "green",
  configured: "green",
  active: "green",
  failing: "red",
  suspended: "red",
  unverified: "amber",
  development_only: "amber",
  not_configured: "gray",
};

function StatusBadge({ status }: { status: string }) {
  return <Badge tone={STATUS_TONE[status] ?? "gray"}>{status.replaceAll("_", " ")}</Badge>;
}

function NewConnection({ overview, onCreated }: { overview: IntegrationsOverview; onCreated: (c: IntegrationConnection) => void }) {
  const [provider, setProvider] = useState(overview.providers[0]?.key ?? "webhook");
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [secret, setSecret] = useState("");
  const [events, setEvents] = useState<string[]>([]);
  const [timeout, setTimeoutSeconds] = useState("");
  const [include, setInclude] = useState<string[]>(["holidays"]);
  const [department, setDepartment] = useState("");
  const { departments } = useOrgOptions();
  const p = overview.providers.find((x) => x.key === provider);
  const has = (f: string) => p?.config_fields.includes(f) ?? false;
  const create = useMutation({
    mutationFn: () =>
      integrationsApi.create({
        provider,
        name,
        config: {
          ...(has("url") ? { url } : {}),
          ...(has("events") ? { events } : {}),
          ...(has("timeout_seconds") && timeout ? { timeout_seconds: Number(timeout) } : {}),
          ...(has("include") ? { include } : {}),
          ...(has("department_id") && department ? { department_id: department } : {}),
        },
        ...(p?.secret === "entered" ? { secret } : {}),
      }),
    onSuccess: (c) => {
      onCreated(c);
      setName("");
      setUrl("");
      setSecret("");
      setEvents([]);
    },
    onError: (e: Error) => toast(e.message, "error"),
  });
  return (
    <Card title="Add a connection">
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Provider" htmlFor="int-provider">
          <Select id="int-provider" value={provider} onChange={(e) => setProvider(e.target.value)}>
            {overview.providers.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
          </Select>
        </Field>
        <Field label="Name" htmlFor="int-name"><Input id="int-name" value={name} onChange={(e) => setName(e.target.value)} /></Field>
        {p?.config_fields.includes("url") && (
          <Field label="Endpoint URL (https)" htmlFor="int-url"><Input id="int-url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://" /></Field>
        )}
        {has("timeout_seconds") && (
          <Field label="Timeout (seconds)" htmlFor="int-timeout" hint="2–30; default 10. A slow answer counts as a failure and is retried.">
            <Input id="int-timeout" type="number" min={2} max={30} value={timeout} onChange={(e) => setTimeoutSeconds(e.target.value)} />
          </Field>
        )}
        {has("department_id") && (
          <Field label="Department" htmlFor="int-dept" hint="Limit approved leave to one department">
            <Select id="int-dept" value={department} onChange={(e) => setDepartment(e.target.value)}>
              <option value="">All departments</option>
              {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </Select>
          </Field>
        )}
        {p?.secret === "entered" && (
          <Field label="Incoming-webhook URL" htmlFor="int-secret"><Input id="int-secret" type="password" autoComplete="off" value={secret} onChange={(e) => setSecret(e.target.value)} /></Field>
        )}
      </div>
      {p && <p className="mt-2 text-xs text-slate-500">{p.description}</p>}
      {has("include") && (
        <fieldset className="mt-3">
          <legend className="text-sm font-medium text-slate-700">Include</legend>
          <div className="mt-2 flex gap-4">
            {[["holidays", "Company holidays"], ["leave", "Approved leave (name and dates only)"]].map(([key, label]) => (
              <label key={key} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={include.includes(key)}
                  onChange={(ev) => setInclude(ev.target.checked ? [...include, key] : include.filter((x) => x !== key))}
                />
                {label}
              </label>
            ))}
          </div>
        </fieldset>
      )}
      {p?.config_fields.includes("events") && (
        <fieldset className="mt-3">
          <legend className="text-sm font-medium text-slate-700">Events</legend>
          <div className="mt-2 grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
            {overview.events.map((e) => (
              <label key={e.key} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={events.includes(e.key)}
                  onChange={(ev) => setEvents(ev.target.checked ? [...events, e.key] : events.filter((x) => x !== e.key))}
                />
                {e.label}
              </label>
            ))}
          </div>
        </fieldset>
      )}
      <div className="mt-4">
        <Button onClick={() => create.mutate()} loading={create.isPending} disabled={name.length < 2 || (has("include") && include.length === 0)}>
          Add connection
        </Button>
      </div>
    </Card>
  );
}

function Deliveries({ connection }: { connection: IntegrationConnection }) {
  const [page, setPage] = useState(1);
  const qc = useQueryClient();
  const rows = useQuery({ queryKey: ["integration-deliveries", connection.id, page], queryFn: () => integrationsApi.deliveries(connection.id, page) });
  const retry = useMutation({
    mutationFn: (id: number) => integrationsApi.retry(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["integration-deliveries", connection.id] }),
    onError: (e: Error) => toast(e.message, "error"),
  });
  if (rows.isLoading) return <LoadingState />;
  if (!rows.data?.items.length) return <p className="text-sm text-slate-500">No deliveries yet.</p>;
  return (
    <>
      <div className="overflow-x-auto">
        <table className="min-w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-slate-500">
              <th scope="col" className="py-1 pr-3">Event</th><th scope="col" className="py-1 pr-3">Status</th><th scope="col" className="py-1 pr-3">Attempts</th>
              <th scope="col" className="py-1 pr-3">Answer</th><th scope="col" className="py-1 pr-3">When</th><th scope="col" className="py-1"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            {rows.data.items.map((d) => (
              <tr key={d.id} className="border-t border-slate-100">
                <td className="py-1.5 pr-3">{d.event_type}</td>
                <td className="py-1.5 pr-3"><StatusBadge status={d.status === "succeeded" ? "ok" : d.status === "failed" ? "failing" : "unverified"} /></td>
                <td className="py-1.5 pr-3 tabular-nums">{d.attempts}</td>
                <td className="py-1.5 pr-3 text-xs text-slate-600">{d.error ?? (d.response_status ? `HTTP ${d.response_status}` : "—")}</td>
                <td className="py-1.5 pr-3 text-xs">{formatDateTime(d.created_at)}</td>
                <td className="py-1.5">
                  {d.status === "failed" && d.direction === "outbound" && d.event_type !== "integration.test" && (
                    <Button variant="secondary" onClick={() => retry.mutate(d.id)} loading={retry.isPending}>Retry</Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pagination
        page={page}
        pages={Math.max(1, Math.ceil(rows.data.total / rows.data.page_size))}
        total={rows.data.total}
        pageSize={rows.data.page_size}
        onPageChange={setPage}
      />
    </>
  );
}

function ConnectionCard({ c }: { c: IntegrationConnection }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [shown, setShown] = useState<string | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["integrations"] });
  const test = useMutation({
    mutationFn: () => integrationsApi.test(c.id),
    onSuccess: (r) => {
      toast(r.ok ? "The endpoint accepted the test event" : `Test failed: ${r.message}`, r.ok ? "success" : "error");
      refresh();
    },
    onError: (e: Error) => toast(e.message, "error"),
  });
  const toggle = useMutation({ mutationFn: () => integrationsApi.update(c.id, { enabled: !c.enabled }), onSuccess: refresh });
  const rotate = useMutation({
    mutationFn: () => integrationsApi.rotate(c.id),
    onSuccess: (r) => setShown(r.feed_path ? `${window.location.origin}${r.feed_path}` : (r.secret ?? null)),
  });
  const remove = useMutation({ mutationFn: () => integrationsApi.remove(c.id), onSuccess: refresh });
  return (
    <Card
      title={
        <span className="flex flex-wrap items-center gap-2">
          {c.name} <span className="font-normal text-slate-500">· {c.provider_label}</span> <StatusBadge status={c.status} />
          {!c.enabled && <Badge>disabled</Badge>}
        </span>
      }
      actions={
        <>
          {c.direction === "outbound" && <Button variant="secondary" onClick={() => test.mutate()} loading={test.isPending}>Send test</Button>}
          <Button variant="secondary" onClick={() => toggle.mutate()}>{c.enabled ? "Disable" : "Enable"}</Button>
        </>
      }
    >
      <dl className="grid gap-2 text-sm sm:grid-cols-2">
        {c.config.url && <div><dt className="text-xs text-slate-500">Endpoint</dt><dd className="break-all">{c.config.url}</dd></div>}
        {c.endpoint && c.direction === "inbound" && <div><dt className="text-xs text-slate-500">Your endpoint (POST)</dt><dd className="break-all font-mono text-xs">{window.location.origin}{c.endpoint}</dd></div>}
        {c.direction === "feed" && <div><dt className="text-xs text-slate-500">Feed</dt><dd>{(c.config.include ?? []).join(" and ")} · the subscription link was shown once; rotate the token for a new link</dd></div>}
        {c.config.events && <div><dt className="text-xs text-slate-500">Events</dt><dd>{c.config.events.join(", ")}</dd></div>}
        {c.config.timeout_seconds && <div><dt className="text-xs text-slate-500">Timeout</dt><dd>{c.config.timeout_seconds} s</dd></div>}
        <div><dt className="text-xs text-slate-500">Last check</dt><dd>{c.last_check_at ? `${formatDateTime(c.last_check_at)} — ${c.last_check_message ?? ""}` : "Never"}</dd></div>
      </dl>
      {c.status === "suspended" && (
        <div className="mt-3"><Alert>Suspended after repeated failed deliveries. Fix the endpoint, then enable the connection again; queued events were marked failed and can be retried.</Alert></div>
      )}
      {shown && (
        <div className="mt-3"><Alert tone="green">{c.direction === "feed" ? "New feed link (shown once)" : "New signing secret (shown once)"}: <code className="break-all">{shown}</code></Alert></div>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        <Button variant="secondary" onClick={() => setOpen(!open)} aria-expanded={open}>{open ? "Hide deliveries" : "Deliveries"}</Button>
        {c.provider !== "slack" && <Button variant="secondary" onClick={() => rotate.mutate()} loading={rotate.isPending}>{c.direction === "feed" ? "New link" : "Rotate secret"}</Button>}
        <Button variant="danger" onClick={() => setConfirmDelete(true)}>Delete</Button>
      </div>
      {open && <div className="mt-4"><Deliveries connection={c} /></div>}
      {confirmDelete && (
        <ConfirmDialog
          title="Delete this connection?"
          confirmLabel="Delete"
          busy={remove.isPending}
          onConfirm={() => remove.mutate()}
          onCancel={() => setConfirmDelete(false)}
        >
          Its delivery history is deleted too. Senders using an inbound endpoint will be rejected.
        </ConfirmDialog>
      )}
    </Card>
  );
}

const AVAILABILITY: Record<IntegrationCategory["availability"], { label: string; tone: "green" | "amber" | "gray" }> = {
  installation: { label: "Set up by the installation", tone: "green" },
  available: { label: "Built-in adapter", tone: "green" },
  via_webhook: { label: "Through signed webhooks", tone: "amber" },
  not_available: { label: "Not available", tone: "gray" },
};

function Catalogue({ overview }: { overview: IntegrationsOverview }) {
  const label = (key: string) => overview.providers.find((p) => p.key === key)?.label ?? overview.system.find((s) => s.key === key)?.label ?? key;
  return (
    <Card title="What can connect">
      <ul className="divide-y divide-slate-100 text-sm">
        {(overview.categories ?? []).map((c) => (
          <li key={c.key} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <span className="font-medium text-slate-900">{c.label}</span>
            <span className="flex flex-wrap items-center gap-2">
              <Badge tone={AVAILABILITY[c.availability].tone}>{AVAILABILITY[c.availability].label}</Badge>
              <span className="text-xs text-slate-500">{[...c.installation, ...c.adapters].map(label).join(", ") || "—"}</span>
            </span>
          </li>
        ))}
      </ul>
      <p className="mt-3 text-xs text-slate-500">
        No vendor-specific connector (accounting, ATS, payroll bureau) is claimed. Those systems connect through signed outbound webhooks and inbound
        events; a vendor connector needs that vendor's credentials and a successful live test first.
      </p>
    </Card>
  );
}

function ExplainButton({ id }: { id: number }) {
  const run = useMutation({ mutationFn: () => aiOpsApi.explainDelivery(id), onError: (e: Error) => toast(e.message, "error") });
  if (run.data) {
    return (
      <div className="max-w-sm text-xs">
        <p className="font-medium text-slate-800">{run.data.explanation.cause}</p>
        <ul className="mt-1 list-disc pl-4 text-slate-600">{run.data.explanation.steps.map((s) => <li key={s}>{s}</li>)}</ul>
        <p className="mt-1 text-slate-400">{run.data.status === "answered" ? "AI-generated; check before acting." : "Built without AI."}</p>
      </div>
    );
  }
  return <Button variant="secondary" onClick={() => run.mutate()} loading={run.isPending}>Explain</Button>;
}

function CompanyDeliveryLog() {
  const [status, setStatus] = useState("");
  const [direction, setDirection] = useState("");
  const [page, setPage] = useState(1);
  const qc = useQueryClient();
  const rows = useQuery({
    queryKey: ["company-deliveries", status, direction, page],
    queryFn: () => deliveriesApi.list({ status: status || undefined, direction: direction || undefined, page }),
  });
  const retry = useMutation({
    mutationFn: (id: number) => integrationsApi.retry(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["company-deliveries"] }),
    onError: (e: Error) => toast(e.message, "error"),
  });
  return (
    <Card title="All deliveries">
      <div className="mb-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Status" htmlFor="dl-status">
          <Select id="dl-status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
            <option value="">All</option><option value="pending">Pending</option><option value="succeeded">Succeeded</option><option value="failed">Failed</option>
          </Select>
        </Field>
        <Field label="Direction" htmlFor="dl-direction">
          <Select id="dl-direction" value={direction} onChange={(e) => { setDirection(e.target.value); setPage(1); }}>
            <option value="">Both</option><option value="outbound">Outbound</option><option value="inbound">Inbound</option>
          </Select>
        </Field>
      </div>
      {rows.isLoading ? (
        <LoadingState />
      ) : rows.error || !rows.data ? (
        <ErrorState error={rows.error} onRetry={() => rows.refetch()} />
      ) : !rows.data.items.length ? (
        <EmptyState title="No deliveries" description="Nothing matches these filters." />
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="min-w-full text-sm">
              <thead>
                <tr className="text-left text-xs text-slate-500">
                  <th scope="col" className="py-1 pr-3">Connection</th><th scope="col" className="py-1 pr-3">Event</th><th scope="col" className="py-1 pr-3">Status</th>
                  <th scope="col" className="py-1 pr-3">Attempts</th><th scope="col" className="py-1 pr-3">Answer</th><th scope="col" className="py-1 pr-3">When</th>
                  <th scope="col" className="py-1"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {rows.data.items.map((d) => (
                  <tr key={d.id} className="border-t border-slate-100 align-top">
                    <td className="py-1.5 pr-3">{d.connection_name} <span className="text-xs text-slate-400">{d.direction}</span></td>
                    <td className="py-1.5 pr-3">{d.event_type}</td>
                    <td className="py-1.5 pr-3"><StatusBadge status={d.status === "succeeded" ? "ok" : d.status === "failed" ? "failing" : "unverified"} /></td>
                    <td className="py-1.5 pr-3 tabular-nums">{d.attempts}</td>
                    <td className="py-1.5 pr-3 text-xs text-slate-600">{d.error ?? (d.response_status ? `HTTP ${d.response_status}` : "—")}</td>
                    <td className="py-1.5 pr-3 text-xs">{formatDateTime(d.created_at)}</td>
                    <td className="flex gap-2 py-1.5">
                      {d.status === "failed" && d.direction === "outbound" && d.event_type !== "integration.test" && (
                        <Button variant="secondary" onClick={() => retry.mutate(d.id)} loading={retry.isPending && retry.variables === d.id}>Retry</Button>
                      )}
                      {(d.status === "failed" || d.error) && <ExplainButton id={d.id} />}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={page} pages={rows.data.pages} total={rows.data.total} pageSize={rows.data.page_size} onPageChange={setPage} />
        </>
      )}
    </Card>
  );
}

function DeliveryHealthPanel() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const health = useQuery({ queryKey: ["delivery-health"], queryFn: () => integrationsApi.deliveryHealth(7), enabled: can(Perm.AUDIT_READ) });
  const retry = useMutation({
    mutationFn: integrationsApi.retryFailedEmails,
    onSuccess: (r) => {
      toast(`${r.queued} e-mail(s) queued again`);
      qc.invalidateQueries({ queryKey: ["delivery-health"] });
    },
  });
  if (!can(Perm.AUDIT_READ)) return <p className="text-sm text-slate-500">Your role cannot see delivery health.</p>;
  if (health.isLoading) return <LoadingState />;
  if (!health.data) return <ErrorState error={health.error} />;
  const h = health.data;
  return (
    <Card title={`Notification delivery (last ${h.period_days} days)`}>
      <dl className="grid gap-4 sm:grid-cols-3 text-sm">
        <div><dt className="text-xs text-slate-500">In-app</dt><dd>{formatNumber(h.in_app.created)} sent · {formatNumber(h.in_app.read)} read</dd></div>
        {(["email", "push"] as const).map((ch) => (
          <div key={ch}>
            <dt className="text-xs text-slate-500">{ch === "email" ? "E-mail" : "Push"}</dt>
            <dd>{Object.entries(h.channels[ch].by_status).map(([k, v]) => `${k}: ${v}`).join(" · ") || "None"}</dd>
            {h.channels[ch].stuck_pending > 0 && <dd className="text-xs text-warning">{h.channels[ch].stuck_pending} pending for over an hour — check the worker</dd>}
          </div>
        ))}
      </dl>
      {h.failed_by_type.length > 0 && <p className="mt-3 text-xs text-slate-600">Failures by type: {h.failed_by_type.map((f) => `${f.type} (${f.count})`).join(", ")}</p>}
      {can(Perm.ORG_SETTINGS_MANAGE) && (
        <div className="mt-4"><Button variant="secondary" onClick={() => retry.mutate()} loading={retry.isPending}>Retry failed e-mails</Button></div>
      )}
    </Card>
  );
}

export function IntegrationsPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState("connections");
  const [created, setCreated] = useState<IntegrationConnection | null>(null);
  const data = useQuery({ queryKey: ["integrations"], queryFn: integrationsApi.overview });
  return (
    <>
      <PageHeader
        title="Integrations"
        description="Status of every integration, and connections that send your events to other systems. A connection shows “ok” only after a real successful test or delivery."
      />
      <Tabs
        label="Integrations"
        active={tab}
        onChange={setTab}
        tabs={[
          { id: "connections", label: "Connections" },
          { id: "log", label: "Delivery log" },
          { id: "catalogue", label: "Catalogue" },
          { id: "system", label: "Installation" },
          { id: "delivery", label: "Notification delivery" },
        ]}
      />
      {tab === "connections" && (
        <TabPanel id="connections">
          {data.isLoading ? <LoadingState /> : !data.data ? <ErrorState error={data.error} onRetry={() => data.refetch()} /> : (
            <div className="mt-4 space-y-4">
              {created?.feed_path ? (
                <Alert tone="green">
                  Subscription link for “{created.name}” (shown once; add it to a calendar app as a URL subscription): <code className="break-all">{window.location.origin}{created.feed_path}</code>
                </Alert>
              ) : created?.secret ? (
                <Alert tone="green">
                  Signing secret for “{created.name}” (shown once, store it on the other side now): <code className="break-all">{created.secret}</code>
                </Alert>
              ) : null}
              {!data.data.connections_available ? (
                <Card><p className="text-sm text-slate-600">Connections are part of workflow automation, which is not in your company's plan.</p></Card>
              ) : (
                <NewConnection overview={data.data} onCreated={(c) => { setCreated(c); qc.invalidateQueries({ queryKey: ["integrations"] }); }} />
              )}
              {data.data.connections.length === 0 ? (
                <EmptyState title="No connections yet" description="Add one to send events to another system or to receive signed events." />
              ) : (
                data.data.connections.map((c) => <ConnectionCard key={c.id} c={c} />)
              )}
            </div>
          )}
        </TabPanel>
      )}
      {tab === "log" && (
        <TabPanel id="log">
          <div className="mt-4"><CompanyDeliveryLog /></div>
        </TabPanel>
      )}
      {tab === "catalogue" && data.data && (
        <TabPanel id="catalogue">
          <div className="mt-4"><Catalogue overview={data.data} /></div>
        </TabPanel>
      )}
      {tab === "system" && data.data && (
        <TabPanel id="system">
          <Card className="mt-4">
            <table className="min-w-full text-sm">
              <thead><tr className="text-left text-xs text-slate-500"><th scope="col" className="py-1 pr-3">Integration</th><th scope="col" className="py-1 pr-3">Status</th><th scope="col" className="py-1 pr-3">Detail</th><th scope="col" className="py-1">Managed by</th></tr></thead>
              <tbody>
                {data.data.system.map((s) => (
                  <tr key={s.key} className="border-t border-slate-100">
                    <td className="py-1.5 pr-3">{s.label}</td>
                    <td className="py-1.5 pr-3"><StatusBadge status={s.status} /></td>
                    <td className="py-1.5 pr-3 text-xs text-slate-600">{s.detail ?? "—"}</td>
                    <td className="py-1.5 text-xs text-slate-600">{s.managed_by}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-3 text-xs text-slate-500">“Configured” means the installation has settings for it; it is not a claim that the provider accepted anything.</p>
          </Card>
        </TabPanel>
      )}
      {tab === "delivery" && (
        <TabPanel id="delivery">
          <div className="mt-4"><DeliveryHealthPanel /></div>
        </TabPanel>
      )}
    </>
  );
}

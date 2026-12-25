import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  INCIDENT_COMPONENTS,
  platformOpsApi,
  type FeatureFlag,
  type Incident,
  type IncidentStatus,
  type PlatformTenantHealth,
  type Severity,
} from "@/api/phase15";
import { ConfirmDialog, toast } from "@/components/feedback";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { VerifyResult } from "@/features/operations/VerifyResult";
import { formatDateTime, formatNumber } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const HEALTH: Record<PlatformTenantHealth["health"], { label: string; tone: "red" | "amber" | "green" | "gray" }> = {
  attention: { label: "Needs attention", tone: "red" },
  warnings: { label: "Warnings", tone: "amber" },
  ok: { label: "Healthy", tone: "green" },
  inactive: { label: "Inactive", tone: "gray" },
};

const th = "py-1.5 pr-3 text-left text-xs font-medium text-slate-500";
const td = "py-1.5 pr-3";

export function PlatformOperationsPage() {
  const { can } = useAuth();
  const [days, setDays] = useState(7);
  const data = useQuery({ queryKey: ["platform-operations", days], queryFn: () => platformOpsApi.operations(days) });
  const verify = useMutation({ mutationFn: platformOpsApi.verifyAudit, onError: (e: Error) => toast(e.message, "error") });
  const d = data.data;
  return (
    <>
      <PageHeader
        title="Operations"
        description="Worker jobs, failed deliveries and API errors per company. Counts only: no employee records are shown here."
        actions={
          <Field label="Period" htmlFor="pops-days">
            <Select id="pops-days" value={days} onChange={(e) => setDays(Number(e.target.value))}>
              <option value={1}>Last day</option>
              <option value={7}>Last 7 days</option>
              <option value={30}>Last 30 days</option>
            </Select>
          </Field>
        }
      />
      {data.isLoading ? (
        <LoadingState />
      ) : data.error || !d ? (
        <ErrorState error={data.error} onRetry={() => data.refetch()} />
      ) : (
        <div className="space-y-6">
          {d.worker.stale && (
            <Alert>
              The worker has not completed a periodic pass in the last 30 minutes
              {d.worker.last_periodic_pass ? ` (last: ${formatDateTime(d.worker.last_periodic_pass)})` : " (none recorded)"}. Queued e-mails,
              deliveries and workflow steps wait until it runs.
            </Alert>
          )}
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatTile label="Failed webhook deliveries" value={d.totals.failed_deliveries} hint={`${formatNumber(d.integrations.pending_deliveries)} pending`} />
            <StatTile label="Failed e-mails" value={d.totals.failed_emails} />
            <StatTile label="Failed push notifications" value={d.totals.failed_pushes} />
            <StatTile label="Failed workflow runs" value={d.totals.failed_workflow_runs} />
          </div>
          <Card title="Background jobs">
            {d.worker.jobs.length === 0 ? (
              <p className="text-sm text-slate-500">No job runs recorded in this period.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full text-sm">
                  <thead>
                    <tr>
                      <th scope="col" className={th}>Job</th><th scope="col" className={th}>Runs</th><th scope="col" className={th}>Failures</th>
                      <th scope="col" className={th}>Processed</th><th scope="col" className={th}>Average</th><th scope="col" className={th}>Last run</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.worker.jobs.map((j) => (
                      <tr key={j.job} className="border-t border-slate-100">
                        <td className={`${td} font-mono text-xs`}>{j.job}</td>
                        <td className={`${td} tabular-nums`}>{formatNumber(j.runs)}</td>
                        <td className={`${td} tabular-nums ${j.failures ? "font-semibold text-danger" : ""}`}>{formatNumber(j.failures)}</td>
                        <td className={`${td} tabular-nums`}>{formatNumber(j.processed)}</td>
                        <td className={`${td} tabular-nums`}>{j.avg_ms === null ? "—" : `${j.avg_ms} ms`}</td>
                        <td className={`${td} text-xs`}>{formatDateTime(j.last_run_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {d.worker.recent_failures.length > 0 && (
              <ul className="mt-3 space-y-1 text-xs text-slate-600">
                {d.worker.recent_failures.map((f) => (
                  <li key={`${f.job}-${f.at}`}>{formatDateTime(f.at)} · <span className="font-mono">{f.job}</span> · {f.error ?? "error"}</li>
                ))}
              </ul>
            )}
          </Card>
          <Card title="Companies">
            {d.tenants.length === 0 ? (
              <p className="text-sm text-slate-500">No companies yet.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full text-sm">
                  <thead>
                    <tr>
                      <th scope="col" className={th}>Company</th><th scope="col" className={th}>Health</th><th scope="col" className={th}>Users</th>
                      <th scope="col" className={th}>Employees</th><th scope="col" className={th}>API requests</th><th scope="col" className={th}>Server errors</th>
                      <th scope="col" className={th}>Failed deliveries</th><th scope="col" className={th}>Failed e-mails</th><th scope="col" className={th}>Failed runs</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.tenants.map((t) => (
                      <tr key={t.tenant_id} className="border-t border-slate-100">
                        <td className={td}>{t.name} <span className="text-xs text-slate-400">{t.slug}</span></td>
                        <td className={td}><Badge tone={HEALTH[t.health].tone}>{HEALTH[t.health].label}</Badge></td>
                        <td className={`${td} tabular-nums`}>{formatNumber(t.active_users)}</td>
                        <td className={`${td} tabular-nums`}>{formatNumber(t.employees)}</td>
                        <td className={`${td} tabular-nums`}>{formatNumber(t.requests)}</td>
                        <td className={`${td} tabular-nums`}>{formatNumber(t.server_errors)}{t.server_error_rate !== null && ` (${t.server_error_rate}%)`}</td>
                        <td className={`${td} tabular-nums`}>{formatNumber(t.failed_deliveries)}</td>
                        <td className={`${td} tabular-nums`}>{formatNumber(t.failed_emails)}</td>
                        <td className={`${td} tabular-nums`}>{formatNumber(t.failed_workflow_runs)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          {can(Perm.PLATFORM_AUDIT_READ) && (
            <Card
              title="Platform audit trail integrity"
              actions={<Button variant="secondary" onClick={() => verify.mutate()} loading={verify.isPending}>Verify now</Button>}
            >
              {verify.data ? (
                <VerifyResult r={verify.data} />
              ) : (
                <p className="text-sm text-slate-600">Recomputes the hash chain over sealed platform audit entries.</p>
              )}
            </Card>
          )}
        </div>
      )}
    </>
  );
}

// --- Feature flags -------------------------------------------------------------------------------

function FlagRow({ flag, canManage }: { flag: FeatureFlag; canManage: boolean }) {
  const qc = useQueryClient();
  const [confirm, setConfirm] = useState(false);
  const [reason, setReason] = useState("");
  const save = useMutation({
    mutationFn: () => platformOpsApi.setFlag(flag.key, !flag.enabled, reason),
    onSuccess: (rows) => {
      qc.setQueryData(["platform-flags"], rows);
      setConfirm(false);
      setReason("");
      toast(`${flag.key} ${flag.enabled ? "switched off" : "switched on"}`);
    },
    onError: (e: Error) => toast(e.message, "error"),
  });
  return (
    <li className="flex flex-wrap items-start justify-between gap-3 py-3">
      <div className="max-w-2xl">
        <p className="font-mono text-sm text-slate-900">
          {flag.key} <Badge tone={flag.enabled ? "green" : "red"}>{flag.enabled ? "On" : "Off"}</Badge>
        </p>
        <p className="mt-1 text-sm text-slate-600">{flag.description}</p>
        {flag.updated_at && (
          <p className="mt-1 text-xs text-slate-500">
            Changed {formatDateTime(flag.updated_at)}{flag.updated_by ? ` by ${flag.updated_by}` : ""}{flag.reason ? ` — ${flag.reason}` : ""}
          </p>
        )}
      </div>
      {canManage && (
        <Button variant={flag.enabled ? "danger" : "secondary"} onClick={() => setConfirm(true)}>
          {flag.enabled ? "Switch off" : "Switch on"}
        </Button>
      )}
      {confirm && (
        <ConfirmDialog
          title={`${flag.enabled ? "Switch off" : "Switch on"} ${flag.key} for every company?`}
          confirmLabel={flag.enabled ? "Switch off" : "Switch on"}
          busy={save.isPending}
          onConfirm={() => save.mutate()}
          onCancel={() => setConfirm(false)}
        >
          <Field label="Reason (recorded in the audit log)" htmlFor={`flag-${flag.key}-reason`}>
            <Input id={`flag-${flag.key}-reason`} value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} />
          </Field>
        </ConfirmDialog>
      )}
    </li>
  );
}

export function PlatformFlagsPage() {
  const { can } = useAuth();
  const data = useQuery({ queryKey: ["platform-flags"], queryFn: platformOpsApi.flags });
  return (
    <>
      <PageHeader
        title="Feature switches"
        description="Platform-wide switches for use during incidents. Switching one off pauses work; queued items are kept and sent when it is switched on again."
      />
      {data.isLoading ? (
        <LoadingState />
      ) : data.error || !data.data ? (
        <ErrorState error={data.error} onRetry={() => data.refetch()} />
      ) : (
        <Card>
          <ul className="divide-y divide-slate-100">
            {data.data.map((f) => <FlagRow key={f.key} flag={f} canManage={can(Perm.PLATFORM_FLAGS_MANAGE)} />)}
          </ul>
        </Card>
      )}
    </>
  );
}

// --- Incidents -----------------------------------------------------------------------------------

const STATUSES: IncidentStatus[] = ["investigating", "identified", "monitoring", "resolved"];

function NewIncident() {
  const qc = useQueryClient();
  const [title, setTitle] = useState("");
  const [severity, setSeverity] = useState<Severity>("minor");
  const [components, setComponents] = useState<string[]>([]);
  const [message, setMessage] = useState("");
  const open = useMutation({
    mutationFn: () => platformOpsApi.openIncident({ title, severity, components, public_message: message }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["platform-incidents"] });
      setTitle("");
      setComponents([]);
      setMessage("");
      toast("Incident opened; companies see the notice now");
    },
    onError: (e: Error) => toast(e.message, "error"),
  });
  return (
    <Card title="Open an incident">
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Title" htmlFor="inc-title"><Input id="inc-title" value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} /></Field>
        <Field label="Severity" htmlFor="inc-sev">
          <Select id="inc-sev" value={severity} onChange={(e) => setSeverity(e.target.value as Severity)}>
            <option value="minor">Minor</option><option value="major">Major</option><option value="critical">Critical</option>
          </Select>
        </Field>
      </div>
      <fieldset className="mt-3">
        <legend className="text-sm font-medium text-slate-700">Affected parts</legend>
        <div className="mt-2 flex flex-wrap gap-3">
          {INCIDENT_COMPONENTS.map((c) => (
            <label key={c} className="flex items-center gap-1.5 text-sm">
              <input type="checkbox" checked={components.includes(c)} onChange={(e) => setComponents(e.target.checked ? [...components, c] : components.filter((x) => x !== c))} />
              {c.replaceAll("_", " ")}
            </label>
          ))}
        </div>
      </fieldset>
      <Field label="Message for companies" htmlFor="inc-msg" hint="Shown to every signed-in company user. No internal details.">
        <Textarea id="inc-msg" rows={2} value={message} maxLength={1000} onChange={(e) => setMessage(e.target.value)} />
      </Field>
      <div className="mt-3">
        <Button onClick={() => open.mutate()} loading={open.isPending} disabled={title.trim().length < 3 || message.trim().length < 5 || !components.length}>
          Open incident
        </Button>
      </div>
    </Card>
  );
}

function IncidentCard({ i, canManage }: { i: Incident; canManage: boolean }) {
  const qc = useQueryClient();
  const [status, setStatus] = useState<IncidentStatus>(i.status === "investigating" ? "identified" : "resolved");
  const [message, setMessage] = useState("");
  const post = useMutation({
    mutationFn: () => platformOpsApi.updateIncident(i.id, { status, message }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["platform-incidents"] });
      setMessage("");
      toast("Update posted");
    },
    onError: (e: Error) => toast(e.message, "error"),
  });
  return (
    <Card
      title={
        <span className="flex flex-wrap items-center gap-2">
          {i.title} <Badge tone={i.status === "resolved" ? "green" : i.severity === "minor" ? "amber" : "red"}>{i.status}</Badge>
          <Badge>{i.severity}</Badge>
        </span>
      }
    >
      <p className="text-sm text-slate-600">Started {formatDateTime(i.started_at)}{i.resolved_at ? ` · resolved ${formatDateTime(i.resolved_at)}` : ""} · {i.components.join(", ")}</p>
      <ol className="mt-3 space-y-2 border-l-2 border-brand-100 pl-3 text-sm">
        {i.updates.map((u) => (
          <li key={`${u.at}-${u.status}`}>
            <span className="text-xs text-slate-500">{formatDateTime(u.at)} · {u.status}{u.by ? ` · ${u.by}` : ""}</span>
            <p>{u.message}</p>
          </li>
        ))}
      </ol>
      {canManage && i.status !== "resolved" && (
        <div className="mt-4 grid gap-3 sm:grid-cols-[12rem_1fr_auto] sm:items-end">
          <Field label="New status" htmlFor={`inc-${i.id}-status`}>
            <Select id={`inc-${i.id}-status`} value={status} onChange={(e) => setStatus(e.target.value as IncidentStatus)}>
              {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
            </Select>
          </Field>
          <Field label="Update for companies" htmlFor={`inc-${i.id}-msg`}>
            <Input id={`inc-${i.id}-msg`} value={message} maxLength={1000} onChange={(e) => setMessage(e.target.value)} />
          </Field>
          <Button onClick={() => post.mutate()} loading={post.isPending} disabled={message.trim().length < 5}>Post update</Button>
        </div>
      )}
    </Card>
  );
}

export function PlatformIncidentsPage() {
  const { can } = useAuth();
  const data = useQuery({ queryKey: ["platform-incidents"], queryFn: platformOpsApi.incidents });
  const canManage = can(Perm.PLATFORM_INCIDENTS_MANAGE);
  return (
    <>
      <PageHeader title="Incidents" description="Open incidents are shown to every signed-in company user, with your public message and updates." />
      <div className="space-y-4">
        {canManage && <NewIncident />}
        {data.isLoading ? (
          <LoadingState />
        ) : data.error || !data.data ? (
          <ErrorState error={data.error} onRetry={() => data.refetch()} />
        ) : data.data.length === 0 ? (
          <EmptyState title="No incidents" description="Nothing has been reported." />
        ) : (
          data.data.map((i) => <IncidentCard key={i.id} i={i} canManage={canManage} />)
        )}
      </div>
    </>
  );
}

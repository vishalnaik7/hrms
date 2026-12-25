import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { recruitmentApi } from "@/api/phase10";
import { atsApi, jobBoardsApi, type AtsConnection, type AtsEventStatus, type Channel, type ChannelWithToken } from "@/api/talent";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, Tabs, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

import { errorText } from "./shared";

const JOB_ID = /^[A-Za-z0-9._:-]{1,120}$/;

function Copyable({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="mb-1 text-xs font-medium text-slate-600">{label}</p>
      <Input readOnly aria-label={label} value={value} onFocus={(e) => e.target.select()} className="font-mono text-xs" />
    </div>
  );
}

// --- Job boards ------------------------------------------------------------------------------------

function FeedDialog({ channel, onClose }: { channel: ChannelWithToken; onClose: () => void }) {
  return (
    <Dialog title="Feed address" description="Shown only now. Give this address to the job aggregator; the token in it is stored hashed and cannot be shown again." onClose={onClose}>
      <div className="space-y-3 text-sm">
        {channel.feed_urls.xml ? (
          <>
            <Copyable label="XML feed URL" value={channel.feed_urls.xml} />
            {channel.feed_urls.json && <Copyable label="JSON feed URL" value={channel.feed_urls.json} />}
          </>
        ) : (
          <Copyable label="Feed token" value={channel.feed_token} />
        )}
        <p className="text-xs text-slate-500">Only published, open jobs posted to this channel appear (all of them with auto-post). Apply links carry the channel so applications are counted here.</p>
        <div className="flex justify-end">
          <Button onClick={onClose}>I have saved it</Button>
        </div>
      </div>
    </Dialog>
  );
}

function ChannelsTab({ manage }: { manage: boolean }) {
  const qc = useQueryClient();
  const channels = useQuery({ queryKey: ["jb-channels"], queryFn: jobBoardsApi.channels });
  const providers = useQuery({ queryKey: ["jb-providers"], queryFn: jobBoardsApi.providers });
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ provider: "xml_feed", name: "", auto_post: false });
  const [shown, setShown] = useState<ChannelWithToken | null>(null);
  const [rotate, setRotate] = useState<Channel | null>(null);
  const refresh = () => void qc.invalidateQueries({ queryKey: ["jb-channels"] });
  const create = useMutation({
    mutationFn: () => jobBoardsApi.create({ provider: form.provider, name: form.name.trim(), auto_post: form.auto_post }),
    onSuccess: (c) => {
      setAdding(false);
      setForm({ provider: "xml_feed", name: "", auto_post: false });
      setShown(c);
      refresh();
    },
    onError: (e) => toast(errorText(e, "Could not add the channel"), "error"),
  });
  const toggle = useMutation({
    mutationFn: (c: Channel) => jobBoardsApi.update(c.id, { status: c.status === "active" ? "disabled" : "active" }),
    onSuccess: refresh,
    onError: (e) => toast(errorText(e, "Could not change the channel"), "error"),
  });
  const rotateM = useMutation({
    mutationFn: (id: string) => jobBoardsApi.rotate(id),
    onSuccess: (c) => {
      setRotate(null);
      setShown(c);
      refresh();
    },
    onError: (e) => toast(errorText(e, "Could not issue a new token"), "error"),
  });
  if (channels.isLoading) return <LoadingState />;
  if (channels.isError) return <ErrorState error={channels.error} onRetry={() => void channels.refetch()} />;
  const offline = providers.data?.filter((p) => !p.live) ?? [];
  return (
    <div className="space-y-4">
      {offline.length > 0 && (
        <p className="text-xs text-slate-500">
          Not connected: {offline.map((p) => p.name).join(", ")}. These boards need a commercial agreement and API credentials; until then, use the aggregator feed.
        </p>
      )}
      <Card title="Channels" actions={manage && <Button onClick={() => setAdding(true)}>Add channel</Button>}>
        {!channels.data?.length ? (
          <EmptyState title="No channels yet" description="Add an aggregator feed to publish open jobs outside your career page." />
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full text-sm">
              <thead className="text-left text-xs text-slate-500">
                <tr>
                  <th className="py-2 pr-3">Channel</th>
                  <th className="pr-3">Status</th>
                  <th className="pr-3">Live jobs</th>
                  <th className="pr-3">Applications</th>
                  <th className="pr-3">Hired</th>
                  <th className="pr-3">Last fetched</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {channels.data.map((c) => (
                  <tr key={c.id} className="border-t border-slate-100">
                    <td className="py-2 pr-3">
                      <p className="font-medium">{c.name}</p>
                      <p className="text-xs text-slate-500">
                        {c.provider_name}
                        {c.auto_post ? " · auto-post" : ""} · token {c.token_hint}
                      </p>
                    </td>
                    <td className="pr-3">
                      <Badge tone={c.status === "active" ? "green" : "gray"}>{c.status}</Badge>
                    </td>
                    <td className="pr-3">{c.live_postings}</td>
                    <td className="pr-3">{c.applications}</td>
                    <td className="pr-3">{c.hired}</td>
                    <td className="pr-3 text-xs">{c.last_fetched_at ? `${formatDateTime(c.last_fetched_at)} (${c.fetch_count})` : "Never"}</td>
                    <td className="whitespace-nowrap text-right">
                      {manage && (
                        <>
                          <Button variant="secondary" onClick={() => toggle.mutate(c)} loading={toggle.isPending && toggle.variables?.id === c.id}>
                            {c.status === "active" ? "Disable" : "Enable"}
                          </Button>{" "}
                          <Button variant="secondary" onClick={() => setRotate(c)}>
                            New token
                          </Button>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {adding && (
        <Dialog title="Add a job board channel" onClose={() => setAdding(false)}>
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              create.mutate();
            }}
          >
            <Field label="Provider" htmlFor="jb-provider">
              <Select id="jb-provider" value={form.provider} onChange={(e) => setForm({ ...form, provider: e.target.value })}>
                {providers.data?.map((p) => (
                  <option key={p.key} value={p.key} disabled={!p.live}>
                    {p.name}
                    {p.live ? "" : " (not connected)"}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Name" htmlFor="jb-name" required hint="For example the aggregator's name">
              <Input id="jb-name" value={form.name} maxLength={80} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </Field>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={form.auto_post} onChange={(e) => setForm({ ...form, auto_post: e.target.checked })} />
              Include every published job automatically
            </label>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="secondary" onClick={() => setAdding(false)}>
                Cancel
              </Button>
              <Button type="submit" disabled={form.name.trim().length < 2} loading={create.isPending}>
                Add channel
              </Button>
            </div>
          </form>
        </Dialog>
      )}
      {shown && <FeedDialog channel={shown} onClose={() => setShown(null)} />}
      {rotate && (
        <ConfirmDialog title={`New token for ${rotate.name}?`} confirmLabel="Issue new token" busy={rotateM.isPending} onConfirm={() => rotateM.mutate(rotate.id)} onCancel={() => setRotate(null)}>
          The current feed address stops working at once. Give the new address to the aggregator.
        </ConfirmDialog>
      )}
    </div>
  );
}

function PostingsTab({ manage }: { manage: boolean }) {
  const qc = useQueryClient();
  const [requisition, setRequisition] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const reqs = useQuery({ queryKey: ["jb-reqs"], queryFn: () => recruitmentApi.requisitions({ status: "published" }) });
  const channels = useQuery({ queryKey: ["jb-channels"], queryFn: jobBoardsApi.channels });
  const postings = useQuery({ queryKey: ["jb-postings", requisition], queryFn: () => jobBoardsApi.postings(requisition), enabled: !!requisition });
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["jb-postings", requisition] });
    void qc.invalidateQueries({ queryKey: ["jb-channels"] });
  };
  const post = useMutation({
    mutationFn: () => jobBoardsApi.post(requisition, chosen),
    onSuccess: () => {
      setChosen([]);
      refresh();
      toast("Posted");
    },
    onError: (e) => toast(errorText(e, "Could not post the job"), "error"),
  });
  const unpost = useMutation({
    mutationFn: (channelId: string) => jobBoardsApi.unpost(requisition, channelId),
    onSuccess: refresh,
    onError: (e) => toast(errorText(e, "Could not remove the posting"), "error"),
  });
  const live = new Set(postings.data?.filter((p) => p.status === "live").map((p) => p.channel_id));
  const available = channels.data?.filter((c) => c.status === "active" && !live.has(c.id)) ?? [];
  return (
    <Card title="Post a job">
      <Field label="Published job" htmlFor="jb-req">
        <Select id="jb-req" value={requisition} onChange={(e) => setRequisition(e.target.value)}>
          <option value="">{reqs.isLoading ? "Loading…" : reqs.data?.items.length ? "Choose a job…" : "No published jobs"}</option>
          {reqs.data?.items.map((r) => (
            <option key={r.id} value={r.id}>
              {r.code} · {r.title}
            </option>
          ))}
        </Select>
      </Field>
      {requisition && postings.isLoading && <LoadingState />}
      {requisition && postings.data && (
        <div className="mt-4 space-y-4">
          {postings.data.length === 0 ? (
            <p className="text-sm text-slate-500">Not posted to any channel yet.</p>
          ) : (
            <ul className="divide-y divide-slate-100 text-sm">
              {postings.data.map((p) => (
                <li key={p.id} className="flex items-center justify-between py-2">
                  <span>
                    <span className="font-medium">{p.channel}</span>{" "}
                    <Badge tone={p.status === "live" ? (p.visible ? "green" : "amber") : "gray"}>{p.status === "live" && !p.visible ? "live, not visible" : p.status}</Badge>
                    <span className="ml-2 text-xs text-slate-500">{p.applications} applications</span>
                  </span>
                  {manage && p.status === "live" && (
                    <Button variant="secondary" onClick={() => unpost.mutate(p.channel_id)} loading={unpost.isPending && unpost.variables === p.channel_id}>
                      Remove
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
          {manage && available.length > 0 && (
            <fieldset className="space-y-2">
              <legend className="text-sm font-medium">Post to</legend>
              {available.map((c) => (
                <label key={c.id} className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={chosen.includes(c.id)} onChange={(e) => setChosen(e.target.checked ? [...chosen, c.id] : chosen.filter((x) => x !== c.id))} />
                  {c.name}
                </label>
              ))}
              <Button onClick={() => post.mutate()} disabled={!chosen.length} loading={post.isPending}>
                Post job
              </Button>
            </fieldset>
          )}
        </div>
      )}
    </Card>
  );
}

export function JobBoardsPage() {
  const { can } = useAuth();
  const manage = can(Perm.RECRUITMENT_MANAGE);
  const [tab, setTab] = useState("channels");
  return (
    <div>
      <PageHeader title="Job boards" description="Publish open jobs to job aggregators through a private feed address and see which channel brings applicants." />
      <Tabs
        label="Job boards"
        active={tab}
        onChange={setTab}
        tabs={[
          { id: "channels", label: "Channels" },
          { id: "postings", label: "Postings" },
        ]}
      />
      {tab === "channels" ? <ChannelsTab manage={manage} /> : <PostingsTab manage={manage} />}
    </div>
  );
}

// --- ATS -------------------------------------------------------------------------------------------

const ATS_TONE: Record<AtsEventStatus, "green" | "blue" | "red" | "gray"> = { processed: "green", received: "blue", failed: "red", ignored: "gray" };

function AtsSecretDialog({ connection, onClose }: { connection: AtsConnection & { secret: string }; onClose: () => void }) {
  const endpoint = `${window.location.origin}/api/v1${connection.endpoint_path.replace(/^\/api\/v1/, "")}`;
  return (
    <Dialog title="Webhook secret" description="Shown only now. It is stored encrypted and cannot be shown again." onClose={onClose}>
      <div className="space-y-3 text-sm">
        <Copyable label="Endpoint" value={endpoint} />
        <Copyable label="Secret value" value={connection.secret} />
        <p className="text-xs text-slate-500">
          Send JSON {"{event_id, event, data}"} with a Unix timestamp in X-CHCRM-Timestamp and an HMAC-SHA256 of "timestamp.body" in X-CHCRM-Signature (v1=…). Events:
          candidate.upserted and application.created (with data.job_id).
        </p>
        <div className="flex justify-end">
          <Button onClick={onClose}>I have saved it</Button>
        </div>
      </div>
    </Dialog>
  );
}

function ConnectionDetail({ connection }: { connection: AtsConnection }) {
  const qc = useQueryClient();
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [mapping, setMapping] = useState({ external_job_id: "", requisition_id: "" });
  const mappings = useQuery({ queryKey: ["ats-mappings", connection.id], queryFn: () => atsApi.mappings(connection.id) });
  const events = useQuery({ queryKey: ["ats-events", connection.id, status, page], queryFn: () => atsApi.events(connection.id, { status: status || undefined, page }) });
  const reqs = useQuery({ queryKey: ["ats-reqs"], queryFn: () => recruitmentApi.requisitions({}) });
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["ats-mappings", connection.id] });
    void qc.invalidateQueries({ queryKey: ["ats-events", connection.id] });
    void qc.invalidateQueries({ queryKey: ["ats-connections"] });
  };
  const jobError = mapping.external_job_id && !JOB_ID.test(mapping.external_job_id) ? "1–120 letters, digits or . _ : -" : undefined;
  const add = useMutation({
    mutationFn: () => atsApi.addMapping(connection.id, { external_job_id: mapping.external_job_id.trim(), requisition_id: mapping.requisition_id }),
    onSuccess: (r) => {
      setMapping({ external_job_id: "", requisition_id: "" });
      refresh();
      toast(r.requeued_events ? `Mapped; ${r.requeued_events} waiting event(s) retried` : "Mapped");
    },
    onError: (e) => toast(errorText(e, "Could not add the mapping"), "error"),
  });
  const remove = useMutation({ mutationFn: (id: string) => atsApi.removeMapping(connection.id, id), onSuccess: refresh });
  const retry = useMutation({
    mutationFn: () => atsApi.retry(connection.id),
    onSuccess: (r) => {
      refresh();
      toast(`${r.requeued ?? 0} event(s) retried`);
    },
    onError: (e) => toast(errorText(e, "Could not retry"), "error"),
  });
  return (
    <div className="space-y-4">
      <Card title="Job mappings">
        <p className="mb-3 text-xs text-slate-500">Applications name the ATS job id; map each id to a requisition here. Applications to unmapped jobs wait and are imported once mapped.</p>
        {mappings.data?.length ? (
          <ul className="mb-3 divide-y divide-slate-100 text-sm">
            {mappings.data.map((m) => (
              <li key={m.id} className="flex items-center justify-between py-2">
                <span>
                  <span className="font-mono">{m.external_job_id}</span> → {m.requisition} <Badge>{m.requisition_status}</Badge>
                </span>
                <Button variant="secondary" onClick={() => remove.mutate(m.id)} aria-label={`Remove mapping ${m.external_job_id}`}>
                  Remove
                </Button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mb-3 text-sm text-slate-500">No mappings yet.</p>
        )}
        <form
          className="grid gap-3 sm:grid-cols-3"
          onSubmit={(e) => {
            e.preventDefault();
            add.mutate();
          }}
        >
          <Field label="ATS job id" htmlFor="ats-job" error={jobError}>
            <Input id="ats-job" value={mapping.external_job_id} onChange={(e) => setMapping({ ...mapping, external_job_id: e.target.value })} />
          </Field>
          <Field label="Requisition" htmlFor="ats-req">
            <Select id="ats-req" value={mapping.requisition_id} onChange={(e) => setMapping({ ...mapping, requisition_id: e.target.value })}>
              <option value="">Choose…</option>
              {reqs.data?.items.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.code} · {r.title}
                </option>
              ))}
            </Select>
          </Field>
          <div className="flex items-end">
            <Button type="submit" disabled={!mapping.external_job_id.trim() || !!jobError || !mapping.requisition_id} loading={add.isPending}>
              Add mapping
            </Button>
          </div>
        </form>
      </Card>
      <Card
        title="Inbound events"
        actions={
          <div className="flex items-center gap-2">
            <Select
              aria-label="Event status"
              value={status}
              onChange={(e) => {
                setStatus(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All</option>
              <option value="processed">Processed</option>
              <option value="failed">Failed</option>
              <option value="received">Received</option>
              <option value="ignored">Ignored</option>
            </Select>
            <Button variant="secondary" onClick={() => retry.mutate()} loading={retry.isPending} disabled={!connection.events.failed}>
              Retry failed
            </Button>
          </div>
        }
      >
        {events.isLoading ? (
          <LoadingState />
        ) : !events.data?.items.length ? (
          <EmptyState title="No events" description="Deliveries from the ATS appear here once they are verified." />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="min-w-full text-sm">
                <thead className="text-left text-xs text-slate-500">
                  <tr>
                    <th className="py-2 pr-3">Received</th>
                    <th className="pr-3">Event</th>
                    <th className="pr-3">Candidate</th>
                    <th className="pr-3">Job</th>
                    <th className="pr-3">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {events.data.items.map((e) => (
                    <tr key={e.id} className="border-t border-slate-100">
                      <td className="py-2 pr-3 text-xs">{formatDateTime(e.received_at)}</td>
                      <td className="pr-3">
                        {e.event_type}
                        <p className="font-mono text-xs text-slate-500">{e.external_event_id}</p>
                      </td>
                      <td className="pr-3">{e.email ?? "—"}</td>
                      <td className="pr-3 font-mono text-xs">{e.job_id ?? "—"}</td>
                      <td className="pr-3">
                        <Badge tone={ATS_TONE[e.status]}>{e.status}</Badge>
                        {e.last_error && <p className="text-xs text-danger">{e.last_error}</p>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pages={Math.max(1, Math.ceil(events.data.total / events.data.page_size))} pageSize={events.data.page_size} total={events.data.total} onPageChange={setPage} />
          </>
        )}
      </Card>
    </div>
  );
}

export function AtsPage() {
  const qc = useQueryClient();
  const connections = useQuery({ queryKey: ["ats-connections"], queryFn: atsApi.connections });
  const providers = useQuery({ queryKey: ["ats-providers"], queryFn: atsApi.providers });
  const [selected, setSelected] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ provider: "generic_webhook", name: "", source_label: "" });
  const [secret, setSecret] = useState<(AtsConnection & { secret: string }) | null>(null);
  const [rotate, setRotate] = useState<AtsConnection | null>(null);
  const refresh = () => void qc.invalidateQueries({ queryKey: ["ats-connections"] });
  const create = useMutation({
    mutationFn: () => atsApi.create({ provider: form.provider, name: form.name.trim(), source_label: form.source_label.trim() || null }),
    onSuccess: (c) => {
      setAdding(false);
      setForm({ provider: "generic_webhook", name: "", source_label: "" });
      setSecret(c);
      setSelected(c.id);
      refresh();
    },
    onError: (e) => toast(errorText(e, "Could not add the connection"), "error"),
  });
  const toggle = useMutation({
    mutationFn: (c: AtsConnection) => atsApi.update(c.id, { status: c.status === "active" ? "disabled" : "active" }),
    onSuccess: refresh,
    onError: (e) => toast(errorText(e, "Could not change the connection"), "error"),
  });
  const rotateM = useMutation({
    mutationFn: (id: string) => atsApi.rotate(id),
    onSuccess: (c) => {
      setRotate(null);
      setSecret(c);
      refresh();
    },
  });
  const current = connections.data?.find((c) => c.id === selected) ?? connections.data?.[0];
  const notConnected = providers.data?.filter((p) => !p.live) ?? [];
  return (
    <div>
      <PageHeader
        title="ATS integrations"
        description="Receive candidates and applications from another applicant tracking system through a signed webhook."
        actions={<Button onClick={() => setAdding(true)}>Add connection</Button>}
      />
      {notConnected.length > 0 && (
        <Alert tone="red">
          Direct API connectors for {notConnected.map((p) => p.name).join(", ")} are not connected: they need vendor credentials that this installation does not have. Use the signed
          webhook from those systems or from middleware instead.
        </Alert>
      )}
      {connections.isLoading ? (
        <LoadingState />
      ) : connections.isError ? (
        <ErrorState error={connections.error} onRetry={() => void connections.refetch()} />
      ) : !connections.data?.length ? (
        <div className="mt-4">
          <EmptyState title="No connections" description="Add a connection to get an endpoint and a secret for your ATS." />
        </div>
      ) : (
        <div className="mt-4 grid gap-4 lg:grid-cols-[18rem_1fr]">
          <div className="space-y-2">
            {connections.data.map((c) => (
              <button
                key={c.id}
                type="button"
                onClick={() => setSelected(c.id)}
                className={`w-full rounded-lg border p-3 text-left text-sm ${current?.id === c.id ? "border-brand-500 bg-brand-50" : "border-slate-200 bg-white"}`}
              >
                <span className="flex items-center justify-between">
                  <span className="font-medium">{c.name}</span>
                  <Badge tone={c.status === "active" ? "green" : "gray"}>{c.status}</Badge>
                </span>
                <span className="mt-1 block text-xs text-slate-500">
                  {c.events.processed ?? 0} imported · {c.events.failed ?? 0} failed · {c.mappings} mappings
                </span>
              </button>
            ))}
          </div>
          {current && (
            <div className="space-y-4">
              <Card
                title={current.name}
                actions={
                  <div className="flex gap-2">
                    <Button variant="secondary" onClick={() => toggle.mutate(current)} loading={toggle.isPending}>
                      {current.status === "active" ? "Disable" : "Enable"}
                    </Button>
                    <Button variant="secondary" onClick={() => setRotate(current)}>
                      New secret
                    </Button>
                  </div>
                }
              >
                <dl className="grid gap-2 text-sm sm:grid-cols-2">
                  <div>
                    <dt className="text-xs text-slate-500">Endpoint</dt>
                    <dd className="font-mono text-xs">{current.endpoint_path}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-slate-500">Secret</dt>
                    <dd className="font-mono text-xs">{current.secret_hint}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-slate-500">Candidate source</dt>
                    <dd>{current.source_label ?? `ats:${current.name}`}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-slate-500">Last delivery</dt>
                    <dd>{current.last_received_at ? formatDateTime(current.last_received_at) : "Never"}</dd>
                  </div>
                </dl>
                {current.last_error && <p className="mt-2 text-xs text-danger">Last error: {current.last_error}</p>}
              </Card>
              <ConnectionDetail key={current.id} connection={current} />
            </div>
          )}
        </div>
      )}
      {adding && (
        <Dialog title="Add an ATS connection" onClose={() => setAdding(false)}>
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              create.mutate();
            }}
          >
            <Field label="Provider" htmlFor="ats-provider">
              <Select id="ats-provider" value={form.provider} onChange={(e) => setForm({ ...form, provider: e.target.value })}>
                {providers.data?.map((p) => (
                  <option key={p.key} value={p.key} disabled={!p.live}>
                    {p.name}
                    {p.live ? "" : " (not connected)"}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Name" htmlFor="ats-name" required>
              <Input id="ats-name" value={form.name} maxLength={80} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </Field>
            <Field label="Candidate source label" htmlFor="ats-source" hint="Shown as the candidate's source (optional)">
              <Input id="ats-source" value={form.source_label} maxLength={40} onChange={(e) => setForm({ ...form, source_label: e.target.value })} />
            </Field>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="secondary" onClick={() => setAdding(false)}>
                Cancel
              </Button>
              <Button type="submit" disabled={form.name.trim().length < 2} loading={create.isPending}>
                Add connection
              </Button>
            </div>
          </form>
        </Dialog>
      )}
      {secret && <AtsSecretDialog connection={secret} onClose={() => setSecret(null)} />}
      {rotate && (
        <ConfirmDialog title={`New secret for ${rotate.name}?`} confirmLabel="Issue new secret" busy={rotateM.isPending} onConfirm={() => rotateM.mutate(rotate.id)} onCancel={() => setRotate(null)}>
          Deliveries signed with the current secret are refused from now on.
        </ConfirmDialog>
      )}
    </div>
  );
}

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { orgApi } from "@/api/endpoints";
import { addDays, biometricApi, type BiometricDevice, type DeviceHealth, type EventStatus } from "@/api/phase19";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, Tabs, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile } from "@/components/ui";
import { formatDateTime, todayIso } from "@/utils/format";

import { EmployeePicker, errorText } from "./shared";

const HEALTH_TONE: Record<DeviceHealth, "green" | "amber" | "red" | "gray"> = { online: "green", stale: "amber", offline: "red", never_connected: "gray", disabled: "gray" };
const EVENT_TONE: Record<EventStatus, "green" | "amber" | "red" | "gray" | "blue"> = { processed: "green", received: "blue", duplicate: "gray", unmapped: "amber", failed: "red", ignored: "gray" };

/** The device secret, shown once after creation or rotation. */
function SecretDialog({ device, onClose }: { device: BiometricDevice & { secret: string }; onClose: () => void }) {
  return (
    <Dialog title="Device secret" description="Shown only now. Enter it in the device or middleware configuration; it is stored encrypted and cannot be shown again." onClose={onClose}>
      <div className="space-y-3 text-sm">
        <p>
          Device: <span className="font-medium">{device.name}</span> ({device.serial_number})
        </p>
        <Input readOnly aria-label="Secret value" value={device.secret} onFocus={(e) => e.target.select()} className="font-mono" />
        <p className="text-xs text-slate-500">Requests carry the serial in X-Device-Serial, a Unix timestamp in X-CHCRM-Timestamp and an HMAC-SHA256 signature of the timestamp and body in X-CHCRM-Signature (v1=…).</p>
        <div className="flex justify-end">
          <Button onClick={onClose}>I have saved it</Button>
        </div>
      </div>
    </Dialog>
  );
}

function Devices() {
  const qc = useQueryClient();
  const devices = useQuery({ queryKey: ["bio-health"], queryFn: biometricApi.health });
  const providers = useQuery({ queryKey: ["bio-providers"], queryFn: biometricApi.providers });
  const locations = useQuery({ queryKey: ["locations"], queryFn: () => orgApi.locations() });
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ name: "", serial_number: "", provider: "generic_push", location_id: "", duplicate_window_seconds: "60" });
  const [secret, setSecret] = useState<(BiometricDevice & { secret: string }) | null>(null);
  const [rotate, setRotate] = useState<BiometricDevice | null>(null);
  const refresh = () => void qc.invalidateQueries({ queryKey: ["bio-health"] });
  const serialError = form.serial_number && !/^[A-Za-z0-9._:-]{3,64}$/.test(form.serial_number) ? "3–64 letters, digits or . _ : -" : undefined;
  const create = useMutation({
    mutationFn: () =>
      biometricApi.createDevice({ name: form.name.trim(), serial_number: form.serial_number.trim(), provider: form.provider, location_id: form.location_id || null, duplicate_window_seconds: Number(form.duplicate_window_seconds) }),
    onSuccess: (d) => {
      setAdding(false);
      setSecret(d);
      refresh();
    },
    onError: (e) => toast(errorText(e, "Could not add the device"), "error"),
  });
  const rotateM = useMutation({
    mutationFn: (id: string) => biometricApi.rotateSecret(id),
    onSuccess: (d) => {
      setRotate(null);
      setSecret(d);
      refresh();
    },
    onError: (e) => toast(errorText(e, "Could not rotate"), "error"),
  });
  const toggle = useMutation({
    mutationFn: (d: BiometricDevice) => biometricApi.updateDevice(d.id, { status: d.status === "active" ? "disabled" : "active" }),
    onSuccess: refresh,
    onError: (e) => toast(errorText(e, "Could not update"), "error"),
  });
  const chosen = providers.data?.find((p) => p.key === form.provider);
  return (
    <Card title="Devices" actions={<Button onClick={() => setAdding(true)}>Add device</Button>}>
      {providers.data?.some((p) => !p.live) && (
        <p className="mb-3 text-xs text-slate-500">
          Vendor adapters marked “not connected” have not been verified against real hardware and cannot be used yet. Devices can push through the signed generic adapter (directly or via middleware).
        </p>
      )}
      {devices.isLoading ? (
        <LoadingState />
      ) : devices.isError ? (
        <ErrorState error={devices.error} onRetry={() => void devices.refetch()} />
      ) : !devices.data?.length ? (
        <EmptyState title="No devices" description="Add a device to receive punches from it." />
      ) : (
        <div className="overflow-x-auto">
          <table className="min-w-full text-sm">
            <thead className="text-left text-xs text-slate-500">
              <tr>
                <th className="py-2 pr-3">Device</th>
                <th className="pr-3">Location</th>
                <th className="pr-3">Health</th>
                <th className="pr-3">Last seen</th>
                <th className="pr-3">Last 24 h</th>
                <th />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {devices.data.map((d) => (
                <tr key={d.id}>
                  <td className="py-2 pr-3">
                    <span className="font-medium">{d.name}</span>
                    <span className="block text-xs text-slate-500">
                      {d.serial_number} · {d.provider} · secret {d.secret_hint}
                    </span>
                  </td>
                  <td className="pr-3">{d.location ?? "—"}</td>
                  <td className="pr-3">
                    <Badge tone={HEALTH_TONE[d.health]}>{d.health.replace("_", " ")}</Badge>
                    {d.last_error && <span className="block text-xs text-red-600">{d.last_error}</span>}
                  </td>
                  <td className="pr-3 whitespace-nowrap">{d.last_seen_at ? formatDateTime(d.last_seen_at) : "Never"}</td>
                  <td className="pr-3 text-xs text-slate-600">
                    {Object.entries(d.last_24h ?? {})
                      .map(([k, v]) => `${v} ${k}`)
                      .join(", ") || "—"}
                  </td>
                  <td className="whitespace-nowrap">
                    <Button variant="ghost" onClick={() => setRotate(d)}>
                      Rotate secret
                    </Button>
                    <Button variant="ghost" onClick={() => toggle.mutate(d)}>
                      {d.status === "active" ? "Disable" : "Enable"}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {adding && (
        <Dialog title="Add device" onClose={() => setAdding(false)}>
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              create.mutate();
            }}
          >
            <Field label="Name" htmlFor="dv-name" required>
              <Input id="dv-name" maxLength={100} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </Field>
            <Field label="Serial number" htmlFor="dv-serial" required error={serialError}>
              <Input id="dv-serial" maxLength={64} value={form.serial_number} onChange={(e) => setForm({ ...form, serial_number: e.target.value })} />
            </Field>
            <Field label="Adapter" htmlFor="dv-provider" hint={chosen?.description}>
              <Select id="dv-provider" value={form.provider} onChange={(e) => setForm({ ...form, provider: e.target.value })}>
                {providers.data?.map((p) => (
                  <option key={p.key} value={p.key} disabled={!p.live}>
                    {p.name}
                    {p.live ? "" : " (not connected)"}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Location" htmlFor="dv-loc">
              <Select id="dv-loc" value={form.location_id} onChange={(e) => setForm({ ...form, location_id: e.target.value })}>
                <option value="">None</option>
                {locations.data?.map((l) => (
                  <option key={l.id} value={l.id}>
                    {l.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Ignore repeat scans within (seconds)" htmlFor="dv-dup">
              <Input id="dv-dup" type="number" min={0} max={600} value={form.duplicate_window_seconds} onChange={(e) => setForm({ ...form, duplicate_window_seconds: e.target.value })} />
            </Field>
            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={() => setAdding(false)}>
                Cancel
              </Button>
              <Button type="submit" loading={create.isPending} disabled={form.name.trim().length < 2 || !form.serial_number || !!serialError || !chosen?.live}>
                Add
              </Button>
            </div>
          </form>
        </Dialog>
      )}
      {rotate && (
        <ConfirmDialog title="Rotate secret" confirmLabel="Rotate" busy={rotateM.isPending} onConfirm={() => rotateM.mutate(rotate.id)} onCancel={() => setRotate(null)}>
          The current secret stops working immediately. {rotate.name} cannot send punches until it is configured with the new secret.
        </ConfirmDialog>
      )}
      {secret && <SecretDialog device={secret} onClose={() => setSecret(null)} />}
    </Card>
  );
}

function Enrollments() {
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const list = useQuery({ queryKey: ["bio-enrollments", q, page], queryFn: () => biometricApi.enrollments({ q: q.trim() || undefined, page }) });
  const [code, setCode] = useState("");
  const [emp, setEmp] = useState("");
  const [removing, setRemoving] = useState<string | null>(null);
  const add = useMutation({
    mutationFn: () => biometricApi.addEnrollment(code.trim(), emp),
    onSuccess: (r) => {
      toast(r.requeued_events ? `Mapped. ${r.requeued_events} waiting scan(s) will be processed.` : "Mapped.");
      setCode("");
      setEmp("");
      void qc.invalidateQueries({ queryKey: ["bio-enrollments"] });
    },
    onError: (e) => toast(errorText(e, "Could not map"), "error"),
  });
  const remove = useMutation({
    mutationFn: (id: string) => biometricApi.removeEnrollment(id),
    onSuccess: () => {
      setRemoving(null);
      void qc.invalidateQueries({ queryKey: ["bio-enrollments"] });
    },
    onError: (e) => toast(errorText(e, "Could not remove"), "error"),
  });
  return (
    <Card title="Device user codes">
      <form
        className="mb-4 grid gap-3 sm:grid-cols-4"
        onSubmit={(e) => {
          e.preventDefault();
          add.mutate();
        }}
      >
        <Field label="Code on the device" htmlFor="en-code" required>
          <Input id="en-code" maxLength={40} value={code} onChange={(e) => setCode(e.target.value)} />
        </Field>
        <Field label="Employee" htmlFor="en-emp" required className="sm:col-span-2">
          <EmployeePicker id="en-emp" value={emp} onChange={setEmp} />
        </Field>
        <div className="flex items-end">
          <Button type="submit" loading={add.isPending} disabled={!code.trim() || !emp}>
            Map
          </Button>
        </div>
      </form>
      <Input aria-label="Search mappings" placeholder="Search code or name…" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} className="mb-3 max-w-xs" />
      {list.isLoading ? (
        <LoadingState />
      ) : list.isError ? (
        <ErrorState error={list.error} />
      ) : !list.data?.items.length ? (
        <EmptyState title="No mappings" description="Scans from unmapped codes wait as 'unmapped' until you map them." />
      ) : (
        <>
          <ul className="divide-y divide-slate-100 text-sm">
            {list.data.items.map((m) => (
              <li key={m.id} className="flex items-center gap-3 py-2">
                <span className="w-28 font-mono">{m.device_user_code}</span>
                <span className="flex-1">
                  {m.employee_name} <span className="text-slate-500">· {m.employee_code}</span>
                </span>
                <Button variant="ghost" onClick={() => setRemoving(m.id)}>
                  Remove
                </Button>
              </li>
            ))}
          </ul>
          <Pagination page={page} pages={Math.max(1, Math.ceil(list.data.total / list.data.page_size))} total={list.data.total} pageSize={list.data.page_size} onPageChange={setPage} />
        </>
      )}
      {removing && (
        <ConfirmDialog title="Remove mapping" confirmLabel="Remove" busy={remove.isPending} onConfirm={() => remove.mutate(removing)} onCancel={() => setRemoving(null)}>
          New scans with this code will wait as unmapped. Punches already recorded are kept.
        </ConfirmDialog>
      )}
    </Card>
  );
}

function Events() {
  const qc = useQueryClient();
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const list = useQuery({ queryKey: ["bio-events", status, page], queryFn: () => biometricApi.events({ status: status || undefined, page }) });
  const retry = useMutation({
    mutationFn: (s: "failed" | "unmapped") => biometricApi.retry({ status: s }),
    onSuccess: (r) => {
      toast(`${r.requeued ?? 0} event(s) queued again.`);
      void qc.invalidateQueries({ queryKey: ["bio-events"] });
    },
    onError: (e) => toast(errorText(e, "Could not retry"), "error"),
  });
  return (
    <Card
      title="Scan events"
      actions={
        <>
          <Select aria-label="Event status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
            <option value="">All</option>
            {Object.keys(EVENT_TONE).map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </Select>
          <Button variant="secondary" loading={retry.isPending && retry.variables === "failed"} onClick={() => retry.mutate("failed")}>
            Retry failed
          </Button>
          <Button variant="secondary" loading={retry.isPending && retry.variables === "unmapped"} onClick={() => retry.mutate("unmapped")}>
            Retry unmapped
          </Button>
        </>
      }
    >
      {list.isLoading ? (
        <LoadingState />
      ) : list.isError ? (
        <ErrorState error={list.error} />
      ) : !list.data?.items.length ? (
        <EmptyState title="No scan events" />
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="min-w-full text-sm">
              <thead className="text-left text-xs text-slate-500">
                <tr>
                  <th className="py-2 pr-3">Time (device)</th>
                  <th className="pr-3">Device</th>
                  <th className="pr-3">Code</th>
                  <th className="pr-3">Employee</th>
                  <th className="pr-3">Direction</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {list.data.items.map((ev) => (
                  <tr key={ev.id}>
                    <td className="py-2 pr-3 whitespace-nowrap">{formatDateTime(ev.occurred_at)}</td>
                    <td className="pr-3">{ev.device}</td>
                    <td className="pr-3 font-mono">{ev.device_user_code}</td>
                    <td className="pr-3">{ev.employee_name ?? "—"}</td>
                    <td className="pr-3">{ev.direction ?? "auto"}</td>
                    <td>
                      <Badge tone={EVENT_TONE[ev.status]}>{ev.status}</Badge>
                      {ev.last_error && <span className="block text-xs text-red-600">{ev.last_error}</span>}
                      {ev.status === "failed" && ev.next_attempt_at && <span className="block text-xs text-slate-500">retry {formatDateTime(ev.next_attempt_at)} (attempt {ev.attempts})</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={page} pages={Math.max(1, Math.ceil(list.data.total / list.data.page_size))} total={list.data.total} pageSize={list.data.page_size} onPageChange={setPage} />
        </>
      )}
    </Card>
  );
}

function Reconciliation() {
  const [start, setStart] = useState(addDays(todayIso(), -6));
  const [end, setEnd] = useState(todayIso());
  const invalid = end < start;
  const data = useQuery({ queryKey: ["bio-recon", start, end], queryFn: () => biometricApi.reconciliation(start, end), enabled: !invalid });
  const t = data.data?.totals;
  return (
    <Card
      title="Reconciliation"
      actions={
        <>
          <Input aria-label="From" type="date" value={start} onChange={(e) => setStart(e.target.value)} />
          <Input aria-label="To" type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
        </>
      }
    >
      {invalid ? (
        <Alert>The end is before the start.</Alert>
      ) : data.isLoading ? (
        <LoadingState />
      ) : data.isError ? (
        <ErrorState error={data.error} />
      ) : (
        <>
          {t && (
            <div className="mb-4 grid grid-cols-2 gap-3 sm:grid-cols-5">
              <StatTile label="Scans received" value={t.received ?? 0} />
              <StatTile label="Punches created" value={t.punches ?? 0} />
              <StatTile label="Unmapped" value={t.unmapped ?? 0} />
              <StatTile label="Failed" value={t.failed ?? 0} />
              <StatTile label="Unreconciled" value={t.unreconciled ?? 0} hint="Processed scans whose punch was voided or removed" />
            </div>
          )}
          {!data.data?.items.length ? (
            <EmptyState title="No scans in this range" />
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full text-sm tabular-nums">
                <thead className="text-left text-xs text-slate-500">
                  <tr>
                    {["Day", "Device", "Received", "Processed", "Duplicate", "Unmapped", "Failed", "Pending", "Punches", "Unreconciled"].map((h) => (
                      <th key={h} className="py-2 pr-3">
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {data.data.items.map((r) => (
                    <tr key={`${r.device_id}-${r.day}`}>
                      <td className="py-2 pr-3">{r.day}</td>
                      <td className="pr-3">{r.device}</td>
                      <td className="pr-3">{r.received}</td>
                      <td className="pr-3">{r.processed}</td>
                      <td className="pr-3">{r.duplicate}</td>
                      <td className="pr-3">{r.unmapped}</td>
                      <td className="pr-3">{r.failed}</td>
                      <td className="pr-3">{r.pending}</td>
                      <td className="pr-3">{r.punches}</td>
                      <td className={r.unreconciled ? "font-semibold text-red-600" : ""}>{r.unreconciled}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </Card>
  );
}

export function BiometricPage() {
  const [tab, setTab] = useState("devices");
  return (
    <div className="space-y-6">
      <PageHeader title="Biometric devices" description="Signed punches from attendance devices become clock-ins and clock-outs at the device's time." />
      <Tabs
        tabs={[
          { id: "devices", label: "Devices" },
          { id: "codes", label: "User codes" },
          { id: "events", label: "Scan events" },
          { id: "recon", label: "Reconciliation" },
        ]}
        active={tab}
        onChange={setTab}
        label="Biometric devices"
      />
      {tab === "devices" && <Devices />}
      {tab === "codes" && <Enrollments />}
      {tab === "events" && <Events />}
      {tab === "recon" && <Reconciliation />}
    </div>
  );
}

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Camera, Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";

import { verificationApi } from "@/api/strength";
import { Pagination } from "@/components/Pagination";
import { TableSkeleton, TabPanel, Tabs, toast, type TabItem } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { ManagerPicker } from "@/features/employees/ManagerPicker";
import { StatusPill, useOrgOptions } from "@/features/strength/shared";
import type { EmployeeRef } from "@/types/api";
import type { Geofence, Verification, VerificationMode, VerificationPolicy } from "@/types/strength";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const MODES: Record<VerificationMode, string> = { off: "Off", optional: "Optional", required: "Required" };
const LOCATION_RESULT = {
  inside: { label: "Inside", tone: "green" as const },
  outside: { label: "Outside", tone: "amber" as const },
  low_accuracy: { label: "Low accuracy", tone: "amber" as const },
  unavailable: { label: "No location", tone: "amber" as const },
  exempt: { label: "Exempt", tone: "gray" as const },
  not_requested: { label: "—", tone: "gray" as const },
};
const REVIEW = {
  not_needed: { label: "No review needed", tone: "gray" as const },
  pending: { label: "To review", tone: "amber" as const },
  accepted: { label: "Accepted", tone: "green" as const },
  rejected: { label: "Rejected", tone: "red" as const },
};

function PolicyCard({ policy }: { policy: VerificationPolicy }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const manage = can(Perm.ATTENDANCE_VERIFICATION_MANAGE);
  const [form, setForm] = useState(policy);
  useEffect(() => setForm(policy), [policy]);
  const save = useMutation({
    mutationFn: () =>
      verificationApi.savePolicy({
        selfie_mode: form.selfie_mode,
        location_mode: form.location_mode,
        outside_action: form.outside_action,
        max_accuracy_m: Number(form.max_accuracy_m),
        selfie_retention_days: Number(form.selfie_retention_days),
        location_retention_days: Number(form.location_retention_days),
        purpose_text: form.purpose_text,
      }),
    onSuccess: (p) => (qc.setQueryData(["verification", "policy"], p), toast("Policy saved.")),
    onError: (e) => toast(errorMessage(e, "The policy could not be saved"), "error"),
  });
  const set = <K extends keyof VerificationPolicy>(k: K, v: VerificationPolicy[K]) => setForm((f) => ({ ...f, [k]: v }));
  return (
    <Card title="Clock-in checks">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Photo (selfie)" htmlFor="vp-selfie" hint={policy.selfie_available ? "Photos are reviewed by people; no face recognition." : "Not in your plan"}>
          <Select id="vp-selfie" value={form.selfie_mode} disabled={!manage || !policy.selfie_available} onChange={(e) => set("selfie_mode", e.target.value as VerificationMode)}>
            {Object.entries(MODES).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </Select>
        </Field>
        <Field label="Location" htmlFor="vp-loc" hint={policy.location_available ? `${policy.active_geofences} active work locations` : "Not in your plan"}>
          <Select id="vp-loc" value={form.location_mode} disabled={!manage || !policy.location_available} onChange={(e) => set("location_mode", e.target.value as VerificationMode)}>
            {Object.entries(MODES).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </Select>
        </Field>
        <Field label="Outside every work location" htmlFor="vp-out">
          <Select id="vp-out" value={form.outside_action} disabled={!manage} onChange={(e) => set("outside_action", e.target.value as "flag" | "block")}>
            <option value="flag">Record the punch and flag it for review</option>
            <option value="block">Refuse the punch (employee may request a correction)</option>
          </Select>
        </Field>
        <Field label="Required accuracy (metres)" htmlFor="vp-acc"><Input id="vp-acc" type="number" min={10} max={5000} value={form.max_accuracy_m} disabled={!manage} onChange={(e) => set("max_accuracy_m", Number(e.target.value))} /></Field>
        <Field label="Keep photos (days)" htmlFor="vp-sr"><Input id="vp-sr" type="number" min={1} max={365} value={form.selfie_retention_days} disabled={!manage} onChange={(e) => set("selfie_retention_days", Number(e.target.value))} /></Field>
        <Field label="Keep precise locations (days)" htmlFor="vp-lr"><Input id="vp-lr" type="number" min={1} max={365} value={form.location_retention_days} disabled={!manage} onChange={(e) => set("location_retention_days", Number(e.target.value))} /></Field>
        <Field label="Purpose shown to employees" htmlFor="vp-purpose" className="sm:col-span-2" hint="Changing it asks everyone to agree again.">
          <Textarea id="vp-purpose" rows={4} maxLength={1000} value={form.purpose_text} disabled={!manage} onChange={(e) => set("purpose_text", e.target.value)} />
        </Field>
      </div>
      <p className="mt-3 text-xs text-slate-500">Location is read only when someone clocks in or out — never in the background — and is a signal for review, not proof of identity. Nothing is decided automatically about a person.</p>
      {manage && <Button className="mt-4" loading={save.isPending} onClick={() => save.mutate()}>Save policy</Button>}
    </Card>
  );
}

function GeofenceDialog({ fence, onClose }: { fence?: Geofence; onClose: () => void }) {
  const qc = useQueryClient();
  const { locations } = useOrgOptions();
  const [name, setName] = useState(fence?.name ?? "");
  const [locationId, setLocationId] = useState(fence?.location_id ?? "");
  const [lat, setLat] = useState(fence?.latitude ?? "");
  const [lng, setLng] = useState(fence?.longitude ?? "");
  const [radius, setRadius] = useState(fence?.radius_m ?? 200);
  const [active, setActive] = useState(fence?.status !== "inactive");
  const save = useMutation({
    mutationFn: () => verificationApi.saveGeofence({ name, location_id: locationId || null, latitude: String(lat), longitude: String(lng), radius_m: radius, status: active ? "active" : "inactive" }, fence?.id),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["verification"] }), toast("Work location saved."), onClose()),
    onError: (e) => toast(errorMessage(e, "The work location could not be saved"), "error"),
  });
  return (
    <Dialog title={fence ? "Edit work location" : "Add work location"} onClose={onClose}>
      <form className="space-y-4" onSubmit={(e) => (e.preventDefault(), save.mutate())}>
        <Field label="Name" htmlFor="gf-name" required><Input id="gf-name" maxLength={120} value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="Company location" htmlFor="gf-loc">
          <Select id="gf-loc" value={locationId} onChange={(e) => setLocationId(e.target.value)}>
            <option value="">None</option>
            {locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
          </Select>
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Latitude" htmlFor="gf-lat" required><Input id="gf-lat" inputMode="decimal" value={lat} onChange={(e) => setLat(e.target.value)} /></Field>
          <Field label="Longitude" htmlFor="gf-lng" required><Input id="gf-lng" inputMode="decimal" value={lng} onChange={(e) => setLng(e.target.value)} /></Field>
        </div>
        <Field label="Radius (metres)" htmlFor="gf-r" hint="20–5000"><Input id="gf-r" type="number" min={20} max={5000} value={radius} onChange={(e) => setRadius(Number(e.target.value))} /></Field>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" className="size-4 rounded border-slate-300" checked={active} onChange={(e) => setActive(e.target.checked)} /> Active</label>
        <div className="flex justify-end gap-3"><Button variant="secondary" onClick={onClose}>Cancel</Button><Button type="submit" loading={save.isPending}>Save</Button></div>
      </form>
    </Dialog>
  );
}

function GeofencesCard() {
  const { can } = useAuth();
  const fences = useQuery({ queryKey: ["verification", "geofences"], queryFn: verificationApi.geofences });
  const [editing, setEditing] = useState<Geofence | "new" | null>(null);
  return (
    <Card title="Work locations (geofences)" actions={can(Perm.ATTENDANCE_VERIFICATION_MANAGE) && <Button variant="secondary" onClick={() => setEditing("new")}><Plus className="size-4" aria-hidden="true" /> Add</Button>}>
      {!fences.data?.length ? <p className="text-sm text-slate-500">No work locations yet. Add one before turning on location checks.</p> : (
        <ul className="divide-y divide-slate-100 text-sm">
          {fences.data.map((g) => (
            <li key={g.id} className="flex items-center justify-between gap-3 py-2">
              <span>
                <span className="font-medium">{g.name}</span> {g.status === "inactive" && <Badge>Inactive</Badge>}
                <span className="block text-xs text-slate-500">{g.latitude}, {g.longitude} · radius {g.radius_m} m{g.location && ` · ${g.location}`}</span>
              </span>
              {can(Perm.ATTENDANCE_VERIFICATION_MANAGE) && <Button variant="ghost" onClick={() => setEditing(g)}>Edit</Button>}
            </li>
          ))}
        </ul>
      )}
      {editing && <GeofenceDialog fence={editing === "new" ? undefined : editing} onClose={() => setEditing(null)} />}
    </Card>
  );
}

function ExemptionsCard() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const list = useQuery({ queryKey: ["verification", "exemptions"], queryFn: verificationApi.exemptions });
  const [employee, setEmployee] = useState<EmployeeRef | null>(null);
  const [reason, setReason] = useState("");
  const [until, setUntil] = useState("");
  const grant = useMutation({
    mutationFn: () => verificationApi.grantExemption({ employee_id: employee!.id, reason, valid_until: until || null }),
    onSuccess: (d) => (qc.setQueryData(["verification", "exemptions"], d), setEmployee(null), setReason(""), setUntil(""), toast("Exemption granted.")),
    onError: (e) => toast(errorMessage(e, "Could not grant the exemption"), "error"),
  });
  const revoke = useMutation({ mutationFn: verificationApi.revokeExemption, onSuccess: () => qc.invalidateQueries({ queryKey: ["verification", "exemptions"] }) });
  return (
    <Card title="Exemptions">
      <p className="text-sm text-slate-600">Employees who cannot or should not use photo or location checks (no camera, accessibility, field work) clock in normally.</p>
      <ul className="mt-3 divide-y divide-slate-100 text-sm">
        {(list.data ?? []).map((x) => (
          <li key={x.id} className="flex items-center justify-between gap-2 py-2">
            <span><span className="font-medium">{x.employee.full_name}</span><span className="block text-xs text-slate-500">{x.reason}{x.valid_until && ` · until ${formatDate(x.valid_until)}`}</span></span>
            {can(Perm.ATTENDANCE_VERIFICATION_MANAGE) && <Button variant="ghost" onClick={() => revoke.mutate(x.id)}>Revoke</Button>}
          </li>
        ))}
      </ul>
      {can(Perm.ATTENDANCE_VERIFICATION_MANAGE) && (
        <form className="mt-4 space-y-3 border-t border-slate-100 pt-4" onSubmit={(e) => (e.preventDefault(), employee && reason.trim().length >= 3 && grant.mutate())}>
          <Field label="Employee" htmlFor="ex-emp"><ManagerPicker id="ex-emp" value={employee} onChange={setEmployee} /></Field>
          <Field label="Reason" htmlFor="ex-reason"><Input id="ex-reason" maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          <Field label="Valid until (optional)" htmlFor="ex-until"><Input id="ex-until" type="date" value={until} onChange={(e) => setUntil(e.target.value)} /></Field>
          <Button type="submit" variant="secondary" loading={grant.isPending} disabled={!employee || reason.trim().length < 3}>Grant exemption</Button>
        </form>
      )}
    </Card>
  );
}

function SelfieDialog({ v, onClose }: { v: Verification; onClose: () => void }) {
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let current: string | null = null;
    verificationApi.selfieUrl(v.id).then((u) => ((current = u), setUrl(u))).catch((e) => setError(errorMessage(e, "The photo could not be loaded")));
    return () => { if (current) URL.revokeObjectURL(current); };
  }, [v.id]);
  return (
    <Dialog title={`Photo: ${v.employee.full_name}`} description="Viewing a photo is recorded in the audit log." onClose={onClose}>
      {error ? <Alert>{error}</Alert> : url ? <img src={url} alt={`Clock-${v.punch_kind} photo of ${v.employee.full_name}`} className="w-full rounded-lg" /> : <LoadingState />}
    </Dialog>
  );
}

function ReviewQueue() {
  const qc = useQueryClient();
  const [status, setStatus] = useState("pending");
  const [page, setPage] = useState(1);
  const [photo, setPhoto] = useState<Verification | null>(null);
  const list = useQuery({ queryKey: ["verification", "list", status, page], queryFn: () => verificationApi.verifications({ review_status: status || undefined, page }) });
  const review = useMutation({
    mutationFn: ({ id, s }: { id: string; s: "accepted" | "rejected" }) => verificationApi.review(id, s),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["verification", "list"] }), toast("Review recorded. Attendance itself is unchanged; use corrections if it should change.")),
    onError: (e) => toast(errorMessage(e, "The review could not be saved"), "error"),
  });
  return (
    <Card className="overflow-hidden [&>div]:p-0">
      <div className="border-b border-slate-100 p-4">
        <Select aria-label="Review status" className="w-56" value={status} onChange={(e) => (setStatus(e.target.value), setPage(1))}>
          <option value="">All checks</option>
          {Object.entries(REVIEW).map(([v, m]) => <option key={v} value={v}>{m.label}</option>)}
        </Select>
      </div>
      {list.isLoading ? <TableSkeleton /> : list.error ? <div className="p-4"><ErrorState error={list.error} /></div> : !list.data?.items.length ? <EmptyState title="Nothing to review" /> : (
        <>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50"><tr><th scope="col" className={tableHeader}>Employee</th><th scope="col" className={tableHeader}>Location</th><th scope="col" className={tableHeader}>Photo</th><th scope="col" className={tableHeader}>Review</th></tr></thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {list.data.items.map((v) => (
                  <tr key={v.id}>
                    <td className="px-4 py-3">{v.employee.full_name}<p className="text-xs text-slate-500">Clock {v.punch_kind} · {formatDateTime(v.occurred_at)}</p></td>
                    <td className="px-4 py-3">
                      <StatusPill status={v.location_result} map={LOCATION_RESULT} />
                      <p className="text-xs text-slate-500">
                        {v.geofence && `${v.geofence}`}{v.distance_m != null && v.distance_m > 0 && ` · ${v.distance_m} m outside`}{v.accuracy_m != null && ` · ±${v.accuracy_m} m`}
                        {v.location_error && ` · ${v.location_error.replace("_", " ")}`}{v.location_erased && " · coordinates erased"}
                      </p>
                      {v.latitude && <p className="text-xs text-slate-400">{v.latitude}, {v.longitude}</p>}
                    </td>
                    <td className="px-4 py-3">
                      {v.has_selfie ? <Button variant="ghost" onClick={() => setPhoto(v)}><Camera className="size-4" aria-hidden="true" /> View</Button> : <span className="text-xs text-slate-500">{v.selfie_result.replaceAll("_", " ")}</span>}
                    </td>
                    <td className="px-4 py-3">
                      <StatusPill status={v.review_status} map={REVIEW} />
                      {v.review_status === "pending" && (
                        <div className="mt-1 flex gap-1">
                          <Button variant="ghost" onClick={() => review.mutate({ id: v.id, s: "accepted" })}>Accept</Button>
                          <Button variant="ghost" onClick={() => review.mutate({ id: v.id, s: "rejected" })}>Reject</Button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={page} pages={list.data.pages} total={list.data.total} pageSize={25} onPageChange={setPage} />
        </>
      )}
      {photo && <SelfieDialog v={photo} onClose={() => setPhoto(null)} />}
    </Card>
  );
}

export function VerificationPage() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const policy = useQuery({ queryKey: ["verification", "policy"], queryFn: verificationApi.policy });
  const tabs: TabItem[] = [
    ...(can(Perm.ATTENDANCE_VERIFICATION_REVIEW) ? [{ id: "review", label: "Review" }] : []),
    { id: "settings", label: "Settings" },
  ];
  const active = tabs.some((t) => t.id === params.get("tab")) ? params.get("tab")! : tabs[0]!.id;
  return (
    <>
      <PageHeader title="Clock-in checks" description="Optional photo and location checks at clock-in and clock-out, with consent, exemptions and retention." />
      <Tabs tabs={tabs} active={active} onChange={(id) => setParams({ tab: id })} label="Clock-in check views" />
      <TabPanel id={active}>
        {active === "review" && <ReviewQueue />}
        {active === "settings" && (policy.isLoading ? <LoadingState /> : policy.error || !policy.data ? <ErrorState error={policy.error} /> : (
          <div className="grid gap-6 lg:grid-cols-2">
            <PolicyCard policy={policy.data} />
            <div className="space-y-6"><GeofencesCard /><ExemptionsCard /></div>
          </div>
        ))}
      </TabPanel>
    </>
  );
}

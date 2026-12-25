import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { PRIVACY_TYPES, privacyApi, type LegalHold, type PrivacyRequest, type PrivacyStatus, type PrivacyType } from "@/api/phase17";
import { toast } from "@/components/feedback";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { EmployeePicker } from "@/features/growth/shared";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const TYPE_LABEL: Record<PrivacyType, string> = {
  access: "Access to data",
  correction: "Correction",
  erasure: "Erasure",
  export: "Data export",
  restriction: "Restrict processing",
  objection: "Objection",
};
const STATUS_TONE: Record<PrivacyStatus, "indigo" | "amber" | "green" | "gray"> = { received: "indigo", in_progress: "amber", completed: "green", rejected: "gray" };
const CLASS_TONE = { public: "green", internal: "blue", confidential: "amber", restricted: "red" } as const;
const today = () => new Date().toISOString().slice(0, 10);
const errorText = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

function NewRequest() {
  const qc = useQueryClient();
  const [type, setType] = useState<PrivacyType>("access");
  const [employee, setEmployee] = useState("");
  const [requester, setRequester] = useState("");
  const [received, setReceived] = useState(today());
  const [description, setDescription] = useState("");
  const create = useMutation({
    mutationFn: () =>
      privacyApi.create({ request_type: type, employee_id: employee || null, requester_name: requester.trim() || null, received_on: received, description: description.trim() || null }),
    onSuccess: (r) => {
      toast(`Request ${r.reference} recorded; due ${formatDate(r.due_on)}.`);
      setEmployee(""); setRequester(""); setDescription("");
      void qc.invalidateQueries({ queryKey: ["privacy-requests"] });
    },
    onError: (e) => toast(errorText(e, "Could not record the request"), "error"),
  });
  return (
    <Card title="Record a privacy request">
      <form className="grid gap-3 md:grid-cols-2" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
        <Field label="Type" htmlFor="pr-type" required>
          <Select id="pr-type" value={type} onChange={(e) => setType(e.target.value as PrivacyType)}>
            {PRIVACY_TYPES.map((t) => <option key={t} value={t}>{TYPE_LABEL[t]}</option>)}
          </Select>
        </Field>
        <Field label="Received on" htmlFor="pr-received" required hint="Due 30 days later unless you change it on the request">
          <Input id="pr-received" type="date" max={today()} value={received} onChange={(e) => setReceived(e.target.value)} />
        </Field>
        <Field label="Employee" htmlFor="pr-emp" className="md:col-span-2" hint="Or give the requester's name below">
          <EmployeePicker id="pr-emp" value={employee} onChange={setEmployee} />
        </Field>
        <Field label="Requester name (if not an employee)" htmlFor="pr-name">
          <Input id="pr-name" maxLength={200} value={requester} onChange={(e) => setRequester(e.target.value)} />
        </Field>
        <Field label="Details" htmlFor="pr-desc" className="md:col-span-2">
          <Textarea id="pr-desc" rows={2} maxLength={5000} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <div className="md:col-span-2">
          <Button type="submit" loading={create.isPending} disabled={!employee && !requester.trim()}>Record request</Button>
        </div>
      </form>
    </Card>
  );
}

function RequestRow({ r }: { r: PrivacyRequest }) {
  const qc = useQueryClient();
  const [resolution, setResolution] = useState(r.resolution ?? "");
  const update = useMutation({
    mutationFn: (status: PrivacyStatus) => privacyApi.update(r.id, { status, resolution: resolution.trim() || null }),
    onSuccess: () => { toast(`${r.reference} updated.`); void qc.invalidateQueries({ queryKey: ["privacy-requests"] }); },
    onError: (e) => toast(errorText(e, "Could not update"), "error"),
  });
  const open = r.status === "received" || r.status === "in_progress";
  return (
    <li className="space-y-2 py-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-medium">{r.reference}</span>
        <span>{TYPE_LABEL[r.request_type]}</span>
        <span className="text-slate-600">· {r.employee_name ?? r.requester_name}</span>
        <Badge tone={STATUS_TONE[r.status]}>{r.status.replace("_", " ")}</Badge>
        {r.overdue && <Badge tone="red">Overdue</Badge>}
        {r.legal_hold && <Badge tone="amber">Legal hold</Badge>}
        <span className="ml-auto text-xs text-slate-500">Due {formatDate(r.due_on)}</span>
      </div>
      {r.description && <p className="text-sm text-slate-600">{r.description}</p>}
      {open ? (
        <div className="grid gap-2 sm:grid-cols-[1fr_auto] sm:items-end">
          <Field label="Outcome (required to close)" htmlFor={`res-${r.id}`}>
            <Input id={`res-${r.id}`} value={resolution} onChange={(e) => setResolution(e.target.value)} />
          </Field>
          <div className="flex gap-2">
            {r.status === "received" && <Button variant="secondary" onClick={() => update.mutate("in_progress")}>Start</Button>}
            <Button variant="secondary" disabled={!resolution.trim()} onClick={() => update.mutate("rejected")}>Reject</Button>
            <Button disabled={!resolution.trim()} loading={update.isPending} onClick={() => update.mutate("completed")}>Complete</Button>
          </div>
        </div>
      ) : (
        r.resolution && <p className="text-sm text-slate-700">Outcome: {r.resolution}</p>
      )}
    </li>
  );
}

function Requests() {
  const [openOnly, setOpenOnly] = useState(true);
  const list = useQuery({ queryKey: ["privacy-requests", openOnly], queryFn: () => privacyApi.requests({ open_only: openOnly }) });
  return (
    <Card
      title="Privacy requests"
      actions={
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)} /> Open only
        </label>
      }
    >
      <p className="text-sm text-slate-600">Requests are tracked here; nothing is deleted automatically. Carry out the request in the relevant modules, then record the outcome. Erasure cannot be completed while a legal hold applies.</p>
      {list.isLoading ? <LoadingState /> : list.isError ? <ErrorState error={list.error} /> : !list.data?.items.length ? (
        <EmptyState title="No privacy requests" />
      ) : (
        <ul className="mt-3 divide-y divide-slate-100">{list.data.items.map((r) => <RequestRow key={r.id} r={r} />)}</ul>
      )}
    </Card>
  );
}

function HoldRow({ hold, busy, onRelease }: { hold: LegalHold; busy: boolean; onRelease: (reason: string) => void }) {
  const [why, setWhy] = useState("");
  return (
    <li className="space-y-2 py-2">
      <p><span className="font-medium">{hold.employee_name}</span> · {hold.matter}<span className="block text-xs text-slate-500">Since {formatDateTime(hold.placed_at)} · {hold.reason}</span></p>
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Release reason" htmlFor={`rel-${hold.id}`}><Input id={`rel-${hold.id}`} maxLength={500} value={why} onChange={(e) => setWhy(e.target.value)} /></Field>
        <Button variant="ghost" loading={busy} disabled={why.trim().length < 3} onClick={() => onRelease(why.trim())}>Release</Button>
      </div>
    </li>
  );
}

function Holds() {
  const qc = useQueryClient();
  const holds = useQuery({ queryKey: ["legal-holds"], queryFn: () => privacyApi.holds(false) });
  const [employee, setEmployee] = useState("");
  const [matter, setMatter] = useState("");
  const [reason, setReason] = useState("");
  const refresh = () => void qc.invalidateQueries({ queryKey: ["legal-holds"] });
  const place = useMutation({
    mutationFn: () => privacyApi.placeHold({ employee_id: employee, matter: matter.trim(), reason: reason.trim() }),
    onSuccess: () => { toast("Legal hold placed."); setEmployee(""); setMatter(""); setReason(""); refresh(); void qc.invalidateQueries({ queryKey: ["privacy-requests"] }); },
    onError: (e) => toast(errorText(e, "Could not place the hold"), "error"),
  });
  const release = useMutation({
    mutationFn: ({ id, why }: { id: string; why: string }) => privacyApi.releaseHold(id, why),
    onSuccess: () => { toast("Legal hold released."); refresh(); void qc.invalidateQueries({ queryKey: ["privacy-requests"] }); },
    onError: (e) => toast(errorText(e, "Could not release the hold"), "error"),
  });
  return (
    <Card title="Legal holds">
      <p className="mb-3 text-sm text-slate-600">While a hold is active, automatic retention skips the employee and erasure requests cannot be completed.</p>
      {holds.isLoading ? <LoadingState /> : holds.isError ? <ErrorState error={holds.error} /> : (
        <ul className="mb-4 divide-y divide-slate-100 text-sm">
          {holds.data?.length ? holds.data.map((h) => (
            <HoldRow key={h.id} hold={h} busy={release.isPending} onRelease={(why) => release.mutate({ id: h.id, why })} />
          )) : <li className="py-2 text-slate-500">No active holds.</li>}
        </ul>
      )}
      <form className="grid gap-3" onSubmit={(e) => { e.preventDefault(); place.mutate(); }}>
        <Field label="Employee" htmlFor="lh-emp" required><EmployeePicker id="lh-emp" value={employee} onChange={setEmployee} /></Field>
        <Field label="Matter" htmlFor="lh-matter" required><Input id="lh-matter" maxLength={200} value={matter} onChange={(e) => setMatter(e.target.value)} /></Field>
        <Field label="Reason" htmlFor="lh-reason" required><Input id="lh-reason" maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <div><Button type="submit" variant="secondary" loading={place.isPending} disabled={!employee || matter.trim().length < 2 || reason.trim().length < 3}>Place hold</Button></div>
      </form>
    </Card>
  );
}

function AccessHistory() {
  const [employee, setEmployee] = useState("");
  const history = useQuery({ queryKey: ["access-history", employee], queryFn: () => privacyApi.accessHistory(employee), enabled: !!employee });
  return (
    <Card title="Employee data access history">
      <Field label="Employee" htmlFor="ah-emp" hint="Who viewed, revealed, exported or changed the record — never the values">
        <EmployeePicker id="ah-emp" value={employee} onChange={setEmployee} />
      </Field>
      {employee && (history.isLoading ? <LoadingState /> : history.isError ? <ErrorState error={history.error} /> : (
        <ul className="mt-3 divide-y divide-slate-100 text-sm">
          {history.data?.items.length ? history.data.items.map((a, i) => (
            <li key={`${a.at}-${i}`} className="flex flex-wrap justify-between gap-2 py-1.5">
              <span>{a.action.replaceAll("_", " ").replaceAll(".", " · ")}</span>
              <span className="text-xs text-slate-500">{a.actor_email ?? "system"} · {formatDateTime(a.at)}</span>
            </li>
          )) : <li className="py-2 text-slate-500">No recorded access.</li>}
        </ul>
      ))}
    </Card>
  );
}

function Classification() {
  const data = useQuery({ queryKey: ["data-classification"], queryFn: privacyApi.classification });
  return (
    <Card title="Data classification">
      {data.isLoading ? <LoadingState /> : data.isError ? <ErrorState error={data.error} /> : (
        <div className="overflow-x-auto">
          <table className="min-w-full text-sm">
            <caption className="sr-only">Data classification</caption>
            <thead><tr className="text-left text-xs text-slate-500"><th scope="col" className="py-1 pr-3">Area</th><th scope="col" className="py-1 pr-3">Data</th><th scope="col" className="py-1 pr-3">Class</th><th scope="col" className="py-1">Who can access</th></tr></thead>
            <tbody>
              {data.data?.map((c) => (
                <tr key={`${c.area}-${c.field}`} className="border-t border-slate-100 align-top">
                  <td className="py-1.5 pr-3">{c.area}</td>
                  <td className="py-1.5 pr-3">{c.field}</td>
                  <td className="py-1.5 pr-3"><Badge tone={CLASS_TONE[c.classification]}>{c.classification}</Badge></td>
                  <td className="py-1.5 text-slate-600">{c.access}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

export function PrivacyPage() {
  const { can } = useAuth();
  const manage = can(Perm.PRIVACY_MANAGE);
  const audit = can(Perm.AUDIT_READ);
  return (
    <>
      <PageHeader title="Privacy & data governance" description="Privacy requests, legal holds, access history and the data classification." />
      <div className="grid gap-6 xl:grid-cols-2">
        {manage && <div className="space-y-6"><NewRequest /><Requests /></div>}
        <div className="space-y-6">
          {manage && <Holds />}
          {audit && <AccessHistory />}
        </div>
        <div className="xl:col-span-2"><Classification /></div>
      </div>
    </>
  );
}

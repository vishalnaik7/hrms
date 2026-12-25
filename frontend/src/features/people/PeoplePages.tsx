import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";

import { peopleApi, type BankAccount, type Declaration, type DeclarationAction, type EmergencyContact, type Policy, type RentPeriod } from "@/api/people";
import { statutoryApi } from "@/api/statutory";
import { TabPanel, Tabs, toast } from "@/components/feedback";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { ProofBadge, ProofVerification } from "@/features/statutory/StatutoryPages";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

// --- Profile cards --------------------------------------------------------------------------

const EMPTY_CONTACT: EmergencyContact = { name: "", relationship: "", phone: "", alternate_phone: "", email: "", is_primary: false };

/** Emergency contacts: the employee and HR may edit; managers never see them. */
export function EmergencyContactsCard({ employeeId, editable }: { employeeId: string; editable: boolean }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["people", "contacts", employeeId], queryFn: () => peopleApi.contacts(employeeId) });
  const [draft, setDraft] = useState<EmergencyContact[] | null>(null);
  const save = useMutation({
    mutationFn: (items: EmergencyContact[]) =>
      peopleApi.saveContacts(employeeId, items.map(({ id: _id, ...c }) => ({ ...c, alternate_phone: c.alternate_phone || null, email: c.email || null }))),
    onSuccess: (d) => (qc.setQueryData(["people", "contacts", employeeId], d), setDraft(null), toast("Emergency contacts saved.")),
    onError: (e) => toast(errorMessage(e, "Could not save the contacts"), "error"),
  });
  if (q.isLoading) return <LoadingState />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const items = draft ?? q.data ?? [];
  const set = (i: number, c: Partial<EmergencyContact>) => setDraft(items.map((x, n) => (n === i ? { ...x, ...c } : c.is_primary ? { ...x, is_primary: false } : x)));
  return (
    <Card
      title="Emergency contacts"
      actions={editable && !draft && <Button variant="secondary" onClick={() => setDraft(items.length ? items : [{ ...EMPTY_CONTACT, is_primary: true }])}>Edit</Button>}
    >
      {!draft ? (
        !items.length ? (
          <p className="text-sm text-slate-500">No emergency contacts yet.</p>
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {items.map((c) => (
              <li key={c.id} className="py-2">
                <span className="font-medium text-slate-900">{c.name}</span> <span className="text-slate-500">({c.relationship})</span> {c.is_primary && <Badge tone="green">Primary</Badge>}
                <div className="text-slate-600">{[c.phone, c.alternate_phone, c.email].filter(Boolean).join(" · ")}</div>
              </li>
            ))}
          </ul>
        )
      ) : (
        <form className="space-y-4" onSubmit={(e) => (e.preventDefault(), save.mutate(items))}>
          {items.map((c, i) => (
            <fieldset key={i} className="grid gap-2 rounded-lg border border-slate-200 p-3 sm:grid-cols-2">
              <Field label="Name" htmlFor={`ec-name-${i}`}><Input id={`ec-name-${i}`} required maxLength={120} value={c.name} onChange={(e) => set(i, { name: e.target.value })} /></Field>
              <Field label="Relationship" htmlFor={`ec-rel-${i}`}><Input id={`ec-rel-${i}`} required maxLength={60} value={c.relationship} onChange={(e) => set(i, { relationship: e.target.value })} /></Field>
              <Field label="Phone" htmlFor={`ec-phone-${i}`}><Input id={`ec-phone-${i}`} required maxLength={24} value={c.phone} onChange={(e) => set(i, { phone: e.target.value })} /></Field>
              <Field label="Other phone (optional)" htmlFor={`ec-alt-${i}`}><Input id={`ec-alt-${i}`} maxLength={24} value={c.alternate_phone ?? ""} onChange={(e) => set(i, { alternate_phone: e.target.value })} /></Field>
              <Field label="E-mail (optional)" htmlFor={`ec-email-${i}`}><Input id={`ec-email-${i}`} type="email" value={c.email ?? ""} onChange={(e) => set(i, { email: e.target.value })} /></Field>
              <div className="flex items-end justify-between gap-2">
                <label className="flex items-center gap-2 text-sm"><input type="radio" name="ec-primary" checked={c.is_primary} onChange={() => set(i, { is_primary: true })} /> Primary contact</label>
                <Button variant="ghost" onClick={() => setDraft(items.filter((_, n) => n !== i))}>Remove</Button>
              </div>
            </fieldset>
          ))}
          <div className="flex flex-wrap gap-2">
            {items.length < 5 && <Button variant="secondary" onClick={() => setDraft([...items, { ...EMPTY_CONTACT, is_primary: !items.length }])}>Add contact</Button>}
            <Button type="submit" loading={save.isPending}>Save</Button>
            <Button variant="ghost" onClick={() => setDraft(null)}>Cancel</Button>
          </div>
        </form>
      )}
    </Card>
  );
}

const BANK_STATUS: Record<BankAccount["status"], { label: string; tone: "amber" | "green" | "red" }> = {
  pending_verification: { label: "Waiting for payroll to verify", tone: "amber" },
  verified: { label: "Verified", tone: "green" },
  rejected: { label: "Rejected", tone: "red" },
};

/** Salary bank account. The full number is never shown here (payroll may reveal it, audited). */
export function BankAccountCard({ employeeId, editable }: { employeeId: string; editable: boolean }) {
  const qc = useQueryClient();
  const { can, user } = useAuth();
  const q = useQuery({ queryKey: ["people", "bank", employeeId], queryFn: () => peopleApi.bank(employeeId) });
  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState({ account_holder: "", bank_name: "", routing_code: "", account_number: "" });
  const [revealed, setRevealed] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => peopleApi.saveBank(employeeId, form),
    onSuccess: (d) => (qc.setQueryData(["people", "bank", employeeId], d), setEditing(false), toast("Bank details saved. Payroll will verify them.")),
    onError: (e) => toast(errorMessage(e, "Could not save the bank details"), "error"),
  });
  const reveal = useMutation({ mutationFn: () => peopleApi.revealBank(employeeId), onSuccess: (d) => setRevealed(d.account_number), onError: (e) => toast(errorMessage(e, "Could not show the number"), "error") });
  const verify = useMutation({
    mutationFn: (approve: boolean) => peopleApi.verifyBank(employeeId, approve, approve ? undefined : window.prompt("Reason for rejecting") ?? ""),
    onSuccess: (d) => (qc.setQueryData(["people", "bank", employeeId], d), toast(d.status === "verified" ? "Verified." : "Rejected.")),
    onError: (e) => toast(errorMessage(e, "Could not record the decision"), "error"),
  });
  if (q.isLoading) return <LoadingState />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const a = q.data;
  const isPayroll = can(Perm.PAYROLL_PROCESS) && user?.employee?.id !== employeeId;
  const submit = (e: FormEvent) => (e.preventDefault(), save.mutate());
  return (
    <Card title="Salary bank account" actions={a && <Badge tone={BANK_STATUS[a.status].tone}>{BANK_STATUS[a.status].label}</Badge>}>
      {editing ? (
        <form className="grid gap-3 sm:grid-cols-2" onSubmit={submit}>
          <Field label="Account holder" htmlFor="bank-holder"><Input id="bank-holder" required maxLength={120} value={form.account_holder} onChange={(e) => setForm({ ...form, account_holder: e.target.value })} /></Field>
          <Field label="Bank" htmlFor="bank-name"><Input id="bank-name" required maxLength={120} value={form.bank_name} onChange={(e) => setForm({ ...form, bank_name: e.target.value })} /></Field>
          <Field label="Branch / routing code" htmlFor="bank-routing" hint="e.g. IFSC, sort code or routing number"><Input id="bank-routing" required maxLength={24} value={form.routing_code} onChange={(e) => setForm({ ...form, routing_code: e.target.value })} /></Field>
          <Field label="Account number" htmlFor="bank-number" hint="Stored encrypted; shown later only as the last four digits."><Input id="bank-number" required autoComplete="off" maxLength={40} value={form.account_number} onChange={(e) => setForm({ ...form, account_number: e.target.value })} /></Field>
          <p className="text-xs text-slate-500 sm:col-span-2">Changing the account sends you a confirmation and needs payroll to verify it again.</p>
          <div className="flex gap-2 sm:col-span-2">
            <Button type="submit" loading={save.isPending}>Save</Button>
            <Button variant="ghost" onClick={() => setEditing(false)}>Cancel</Button>
          </div>
        </form>
      ) : !a ? (
        <div className="space-y-3 text-sm">
          <p className="text-slate-500">No bank account on record.</p>
          {editable && <Button variant="secondary" onClick={() => setEditing(true)}>Add bank account</Button>}
        </div>
      ) : (
        <div className="space-y-3 text-sm">
          <dl className="grid grid-cols-2 gap-2">
            <dt className="text-slate-500">Account holder</dt><dd>{a.account_holder}</dd>
            <dt className="text-slate-500">Bank</dt><dd>{a.bank_name}</dd>
            <dt className="text-slate-500">Routing code</dt><dd className="font-mono">{a.routing_code}</dd>
            <dt className="text-slate-500">Account</dt><dd className="font-mono">{revealed ?? a.account_number_masked}</dd>
          </dl>
          {a.status === "rejected" && a.rejection_reason && <Alert>Rejected: {a.rejection_reason}</Alert>}
          <div className="flex flex-wrap gap-2">
            {editable && <Button variant="secondary" onClick={() => (setForm({ account_holder: a.account_holder, bank_name: a.bank_name, routing_code: a.routing_code, account_number: "" }), setEditing(true))}>Change</Button>}
            {isPayroll && !revealed && <Button variant="ghost" loading={reveal.isPending} onClick={() => reveal.mutate()}>Show full number (audited)</Button>}
            {isPayroll && a.status === "pending_verification" && (
              <>
                <Button variant="secondary" loading={verify.isPending} onClick={() => verify.mutate(true)}>Verify</Button>
                <Button variant="ghost" onClick={() => verify.mutate(false)}>Reject</Button>
              </>
            )}
          </div>
        </div>
      )}
    </Card>
  );
}

// --- Policies ---------------------------------------------------------------------------------

function PolicyReader({ policy }: { policy: Policy }) {
  const qc = useQueryClient();
  const ack = useMutation({
    mutationFn: () => peopleApi.acknowledge(policy.id, policy.current_version!),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["people", "policies"] }), toast("Thank you. Your acknowledgement is recorded.")),
    onError: (e) => toast(errorMessage(e, "Could not record the acknowledgement"), "error"),
  });
  return (
    <Card title={`${policy.title} (version ${policy.current_version})`} actions={policy.my_acknowledged_at ? <Badge tone="green">Acknowledged {formatDate(policy.my_acknowledged_at)}</Badge> : <Badge tone="amber">Needs your acknowledgement</Badge>}>
      <div className="max-h-72 overflow-y-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-3 text-sm text-slate-800">{policy.body}</div>
      {!policy.my_acknowledged_at && (
        <Button className="mt-3" loading={ack.isPending} onClick={() => ack.mutate()}>I have read and acknowledge this policy</Button>
      )}
    </Card>
  );
}

function PolicyEditor({ policy, onDone }: { policy?: Policy; onDone: () => void }) {
  const qc = useQueryClient();
  const [title, setTitle] = useState(policy?.title ?? "");
  const [body, setBody] = useState(policy?.draft_body ?? "");
  const refresh = () => qc.invalidateQueries({ queryKey: ["people", "policies"] });
  const save = useMutation({
    mutationFn: () => (policy ? peopleApi.updatePolicy(policy.id, title, body) : peopleApi.createPolicy(title, body)),
    onSuccess: () => (refresh(), toast("Draft saved."), onDone()),
    onError: (e) => toast(errorMessage(e, "Could not save"), "error"),
  });
  return (
    <form className="space-y-3" onSubmit={(e) => (e.preventDefault(), save.mutate())}>
      <Field label="Title" htmlFor="pol-title"><Input id="pol-title" required minLength={3} maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
      <Field label="Policy text" htmlFor="pol-body" hint="Publishing creates a new version that everyone must acknowledge again."><Textarea id="pol-body" rows={10} maxLength={20000} value={body} onChange={(e) => setBody(e.target.value)} /></Field>
      <div className="flex gap-2"><Button type="submit" loading={save.isPending}>Save draft</Button><Button variant="ghost" onClick={onDone}>Cancel</Button></div>
    </form>
  );
}

function PolicyAdminRow({ policy }: { policy: Policy }) {
  const qc = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [showAcks, setShowAcks] = useState(false);
  const acks = useQuery({ queryKey: ["people", "acks", policy.id], queryFn: () => peopleApi.acknowledgements(policy.id), enabled: showAcks });
  const publish = useMutation({
    mutationFn: () => peopleApi.publishPolicy(policy.id),
    onSuccess: (p) => (qc.invalidateQueries({ queryKey: ["people", "policies"] }), toast(`Version ${p.current_version} published; people were asked to acknowledge it.`)),
    onError: (e) => toast(errorMessage(e, "Could not publish"), "error"),
  });
  return (
    <li className="space-y-2 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{policy.title}</span>
        <Badge tone={policy.status === "published" ? "green" : "gray"}>{policy.status === "published" ? `Version ${policy.current_version}` : "Draft"}</Badge>
        {policy.status === "published" && <span className="text-xs text-slate-500">{policy.acknowledged} of {policy.expected} acknowledged</span>}
        <span className="ml-auto flex gap-2">
          <Button variant="ghost" onClick={() => setEditing(!editing)}>Edit draft</Button>
          <Button variant="secondary" loading={publish.isPending} onClick={() => publish.mutate()}>Publish new version</Button>
          {policy.status === "published" && <Button variant="ghost" onClick={() => setShowAcks(!showAcks)}>Who acknowledged</Button>}
        </span>
      </div>
      {editing && <PolicyEditor policy={policy} onDone={() => setEditing(false)} />}
      {showAcks && (
        <table className="w-full text-sm">
          <thead><tr className="text-left text-slate-500"><th className="py-1">Employee</th><th>Acknowledged</th></tr></thead>
          <tbody>{acks.data?.map((r) => <tr key={r.email} className="border-t border-slate-100"><td className="py-1">{r.name} <span className="text-slate-400">{r.employee_code}</span></td><td>{r.acknowledged_at ? formatDateTime(r.acknowledged_at) : <Badge tone="amber">Not yet</Badge>}</td></tr>)}</tbody>
        </table>
      )}
    </li>
  );
}

export function PoliciesPage() {
  const { can } = useAuth();
  const manage = can(Perm.DOCUMENTS_MANAGE);
  const q = useQuery({ queryKey: ["people", "policies"], queryFn: peopleApi.policies });
  const [tab, setTab] = useState("read");
  const [creating, setCreating] = useState(false);
  if (q.isLoading) return <LoadingState />;
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const published = q.data.filter((p) => p.status === "published");
  return (
    <>
      <PageHeader title="Company policies" description="Read each policy and acknowledge it. A new version needs a new acknowledgement." />
      {manage && <Tabs label="Policies" active={tab} onChange={setTab} tabs={[{ id: "read", label: "Read" }, { id: "manage", label: "Manage" }]} />}
      <TabPanel id={tab}>
        {tab === "read" || !manage ? (
          !published.length ? <EmptyState title="No policies published yet" /> : <div className="mt-4 space-y-4">{published.map((p) => <PolicyReader key={p.id} policy={p} />)}</div>
        ) : (
          <Card title="All policies" actions={<Button variant="secondary" onClick={() => setCreating(true)}>New policy</Button>} className="mt-4">
            {creating && <PolicyEditor onDone={() => setCreating(false)} />}
            <ul className="divide-y divide-slate-100">{q.data.map((p) => <PolicyAdminRow key={p.id} policy={p} />)}</ul>
          </Card>
        )}
      </TabPanel>
    </>
  );
}

// --- Tax declarations ------------------------------------------------------------------------

const DECL_STATUS: Record<Declaration["status"], { label: string; tone: "gray" | "amber" | "green" | "red" }> = {
  draft: { label: "Draft", tone: "gray" },
  submitted: { label: "Submitted", tone: "amber" },
  under_review: { label: "Under review", tone: "amber" },
  approved: { label: "Approved", tone: "green" },
  rejected: { label: "Rejected", tone: "red" },
  resubmission_required: { label: "Changes requested", tone: "red" },
};

const inr = (v: string | number | null | undefined) => (v == null ? "—" : `₹${Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`);

/** The employee's tax estimate for the year (needs the year's approved income-tax rule). */
export function TaxEstimate({ fy }: { fy: string }) {
  const q = useQuery({ queryKey: ["tax", "projection", fy], queryFn: () => statutoryApi.myProjection(fy) });
  if (q.isLoading) return <LoadingState />;
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const p = q.data;
  if (!p.available) return <Card title="Tax estimate"><p className="text-sm text-slate-600">{p.reason}</p></Card>;
  const regimes = Object.keys(p.scenarios.as_declared);
  return (
    <Card title={`Tax estimate ${fy}`}>
      <p className="mb-3 text-xs text-slate-500">{p.note} Rules: {p.legal_framework}.</p>
      <table className="min-w-full text-sm">
        <thead><tr className="text-left text-slate-500"><th className="py-1">Regime</th><th>As declared: annual tax</th><th>As approved: annual tax</th><th>Monthly TDS (approved)</th></tr></thead>
        <tbody>
          {regimes.map((r) => (
            <tr key={r} className="border-t border-slate-100">
              <td className="py-1.5 capitalize">{r} {p.selected_regime === r && <Badge tone="indigo">Selected</Badge>}</td>
              <td className="tabular-nums">{inr(p.scenarios.as_declared[r]?.total)}</td>
              <td className="tabular-nums">{inr(p.scenarios.as_approved[r]?.total)}</td>
              <td className="tabular-nums">{inr(p.scenarios.as_approved[r]?.monthly_tds)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-2 text-xs text-slate-500">TDS so far {inr(p.tds_deducted)} over {p.paid_months} month(s); {p.remaining_months} month(s) remaining.</p>
    </Card>
  );
}

function ProofUploader({ fy, itemId, disabled }: { fy: string; itemId: string; disabled: boolean }) {
  const qc = useQueryClient();
  const [amount, setAmount] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const upload = useMutation({
    mutationFn: () => statutoryApi.uploadProof({ financial_year: fy, item_id: itemId, amount }, file!),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["tax", "proofs"] }), setFile(null), setAmount(""), toast("Proof uploaded. Payroll will verify it.")),
    onError: (e) => toast(errorMessage(e, "Could not upload the proof"), "error"),
  });
  if (disabled) return null;
  return (
    <form className="mt-1 flex flex-wrap items-end gap-2" onSubmit={(e) => (e.preventDefault(), upload.mutate())}>
      <Input aria-label="Proof amount" type="number" min={0} step="0.01" required placeholder="Amount on proof" value={amount} onChange={(e) => setAmount(e.target.value)} className="w-40" />
      <input aria-label="Proof file" type="file" accept="application/pdf,image/png,image/jpeg,image/webp" required onChange={(e) => setFile(e.target.files?.[0] ?? null)} className="text-sm" />
      <Button type="submit" variant="secondary" loading={upload.isPending} disabled={!file}>Upload proof</Button>
    </form>
  );
}

function MyDeclaration({ fy }: { fy: string }) {
  const qc = useQueryClient();
  const items = useQuery({ queryKey: ["people", "items"], queryFn: () => peopleApi.items() });
  const mine = useQuery({ queryKey: ["people", "mine", fy], queryFn: () => peopleApi.mine(fy) });
  const proofs = useQuery({ queryKey: ["tax", "proofs", fy], queryFn: () => statutoryApi.proofs({ mine: true }), retry: false });
  const [amounts, setAmounts] = useState<Record<string, string>>({});
  const [regime, setRegime] = useState<"" | "old" | "new">("");
  const [rent, setRent] = useState<RentPeriod[]>([]);
  useEffect(() => {
    if (!mine.data) return;
    setAmounts(Object.fromEntries(mine.data.lines.map((l) => [l.item_id, String(l.amount)])));
    setRegime(mine.data.regime ?? "");
    setRent((mine.data.rent ?? []).map((r) => ({ ...r, landlord_pan: "" })));
  }, [mine.data]);
  const save = useMutation({
    mutationFn: (submit: boolean) =>
      peopleApi.saveMine({
        financial_year: fy,
        submit,
        lines: Object.entries(amounts).filter(([, v]) => v !== "" && Number(v) > 0).map(([item_id, amount]) => ({ item_id, amount })),
        regime: regime || null,
        // Landlord PAN is sent only when typed; the stored one is kept otherwise.
        rent: rent.map(({ landlord_pan, ...r }) => ({ ...r, ...(landlord_pan ? { landlord_pan } : {}) })),
      }),
    onSuccess: (d) => (qc.setQueryData(["people", "mine", fy], d), toast(d.status === "submitted" ? "Declaration submitted to payroll." : "Draft saved.")),
    onError: (e) => toast(errorMessage(e, "Could not save the declaration"), "error"),
  });
  if (items.isLoading || mine.isLoading) return <LoadingState />;
  if (!items.data?.length) return <EmptyState title="Nothing to declare" description="Your company has not set up declaration items." />;
  const status = mine.data?.status;
  const locked = status === "submitted" || status === "under_review" || status === "approved";
  const lineOf = (id: string) => mine.data?.lines.find((l) => l.item_id === id);
  const setRentRow = (i: number, patch: Partial<RentPeriod>) => setRent(rent.map((r, n) => (n === i ? { ...r, ...patch } : r)));
  return (
    <div className="space-y-6">
      <Card title={`Declaration ${fy}`} actions={status && <Badge tone={DECL_STATUS[status].tone}>{DECL_STATUS[status].label}</Badge>}>
        {mine.data?.review_comment && <Alert tone={status === "approved" ? "green" : "red"}>Payroll: {mine.data.review_comment}</Alert>}
        <Field label="Tax regime" htmlFor="decl-regime" hint="Your choice for TDS this year. Payroll uses the company default if you leave it empty.">
          <Select id="decl-regime" disabled={locked} value={regime} onChange={(e) => setRegime(e.target.value as "" | "old" | "new")}>
            <option value="">Company default</option>
            <option value="new">New regime</option>
            <option value="old">Old regime</option>
          </Select>
        </Field>
        <div className="mt-4 space-y-4">
          {items.data.map((it) => {
            const line = lineOf(it.id);
            const itemProofs = proofs.data?.filter((p) => p.item_id === it.id) ?? [];
            return (
              <div key={it.id} className="rounded-lg border border-slate-100 p-3">
                <Field
                  label={`${it.label}${it.section ? ` (${it.section})` : ""}`}
                  htmlFor={`decl-${it.id}`}
                  hint={[it.description, it.max_amount ? `Your company's limit: ${it.max_amount}` : null, it.proof_required ? "Proof needed" : null].filter(Boolean).join(" · ") || undefined}
                >
                  <Input id={`decl-${it.id}`} type="number" min={0} step="0.01" disabled={locked} value={amounts[it.id] ?? ""} onChange={(e) => setAmounts({ ...amounts, [it.id]: e.target.value })} />
                </Field>
                {line?.approved_amount != null && <p className="mt-1 text-xs text-success">Approved: {inr(line.approved_amount)}</p>}
                {itemProofs.length > 0 && (
                  <ul className="mt-2 space-y-1 text-xs">
                    {itemProofs.map((p) => (
                      <li key={p.id} className="flex flex-wrap items-center gap-2">
                        <span>{p.file_name}</span> <span className="tabular-nums">{inr(p.amount)}</span> <ProofBadge status={p.status} />
                        {p.rejection_reason && <span className="text-danger">{p.rejection_reason}</span>}
                      </li>
                    ))}
                  </ul>
                )}
                {line && it.proof_required && <ProofUploader fy={fy} itemId={it.id} disabled={status === "approved"} />}
              </div>
            );
          })}
        </div>
        <fieldset disabled={locked} className="mt-4 space-y-2">
          <legend className="text-sm font-medium text-slate-900">Rent paid (for HRA)</legend>
          {rent.map((r, i) => (
            <div key={i} className="grid gap-2 rounded-lg border border-slate-100 p-3 sm:grid-cols-5">
              <Field label="From (month)" htmlFor={`rent-from-${i}`}><Input id={`rent-from-${i}`} type="month" required value={r.from} onChange={(e) => setRentRow(i, { from: e.target.value })} /></Field>
              <Field label="To (month)" htmlFor={`rent-to-${i}`}><Input id={`rent-to-${i}`} type="month" required value={r.to} onChange={(e) => setRentRow(i, { to: e.target.value })} /></Field>
              <Field label="Monthly rent" htmlFor={`rent-amt-${i}`}><Input id={`rent-amt-${i}`} type="number" min={0} step="0.01" required value={r.monthly_rent} onChange={(e) => setRentRow(i, { monthly_rent: e.target.value })} /></Field>
              <Field label="Landlord PAN" htmlFor={`rent-pan-${i}`} hint={mine.data?.rent?.[i]?.landlord_pan ? `On record: ${mine.data.rent[i].landlord_pan}` : undefined}>
                <Input id={`rent-pan-${i}`} maxLength={10} autoComplete="off" value={r.landlord_pan ?? ""} onChange={(e) => setRentRow(i, { landlord_pan: e.target.value.toUpperCase() })} />
              </Field>
              <div className="flex items-end justify-between gap-2">
                <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={r.metro} onChange={(e) => setRentRow(i, { metro: e.target.checked })} /> Metro city</label>
                <Button variant="ghost" onClick={() => setRent(rent.filter((_, n) => n !== i))}>Remove</Button>
              </div>
            </div>
          ))}
          {!locked && rent.length < 24 && <Button variant="secondary" onClick={() => setRent([...rent, { from: `${fy.slice(0, 4)}-04`, to: `${Number(fy.slice(0, 4)) + 1}-03`, monthly_rent: "", metro: false, landlord_pan: "" }])}>Add rent period</Button>}
        </fieldset>
        <p className="mt-3 text-xs text-slate-500">Payroll verifies each proof before it counts. Only approved amounts reduce the tax deducted from your salary.</p>
        {!locked && (
          <div className="mt-3 flex gap-2">
            <Button variant="secondary" loading={save.isPending && save.variables === false} onClick={() => save.mutate(false)}>Save draft</Button>
            <Button loading={save.isPending && save.variables === true} onClick={() => save.mutate(true)}>Submit</Button>
          </div>
        )}
      </Card>
      <TaxEstimate fy={fy} />
    </div>
  );
}

function DeclarationReview({ d }: { d: Declaration }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const [approved, setApproved] = useState<Record<string, string>>({});
  const decide = useMutation({
    mutationFn: (action: DeclarationAction) => {
      const comment = action === "reject" || action === "request_resubmission" ? window.prompt("Comment for the employee") ?? "" : undefined;
      const amounts = Object.fromEntries(Object.entries(approved).filter(([, v]) => v !== ""));
      return peopleApi.decide(d.id, action, comment, action === "approve" && Object.keys(amounts).length ? amounts : undefined);
    },
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["people", "declarations"] }), toast("Decision recorded.")),
    onError: (e) => toast(errorMessage(e, "Could not record the decision"), "error"),
  });
  const reviewer = can(Perm.TAX_REVIEW) || can(Perm.PAYROLL_PROCESS);
  return (
    <li className="space-y-2 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{d.employee_name ?? d.employee_id}</span>
        <Badge tone={DECL_STATUS[d.status].tone}>{DECL_STATUS[d.status].label}</Badge>
        {d.regime && <Badge tone="blue">{d.regime} regime</Badge>}
        <span className="ml-auto tabular-nums">Declared {inr(d.total)}</span>
      </div>
      <table className="min-w-full text-sm">
        <tbody>
          {d.lines.map((l) => (
            <tr key={l.item_id} className="border-t border-slate-100">
              <td className="py-1">{l.label} {l.section && <span className="text-xs text-slate-500">{l.section}</span>} {l.proof_required && <Badge>Proof needed</Badge>}</td>
              <td className="tabular-nums">{inr(l.amount)}</td>
              <td>
                {reviewer && d.status !== "approved" && (
                  <Input aria-label={`Approved amount for ${l.label}`} type="number" min={0} step="0.01" placeholder="Approve as declared" className="w-44" value={approved[l.item_id] ?? ""} onChange={(e) => setApproved({ ...approved, [l.item_id]: e.target.value })} />
                )}
                {l.approved_amount != null && <span className="text-xs text-success">Approved {inr(l.approved_amount)}</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {!!d.rent?.length && <p className="text-xs text-slate-600">Rent: {d.rent.map((r) => `${r.from}–${r.to} ${inr(r.monthly_rent)}/month${r.landlord_pan ? ` (landlord ${r.landlord_pan})` : ""}`).join("; ")}</p>}
      {reviewer && (d.status === "submitted" || d.status === "under_review") && (
        <div className="flex flex-wrap gap-2">
          {d.status === "submitted" && <Button variant="ghost" onClick={() => decide.mutate("start_review")}>Start review</Button>}
          <Button variant="secondary" loading={decide.isPending && decide.variables === "approve"} onClick={() => decide.mutate("approve")}>Approve</Button>
          <Button variant="ghost" onClick={() => decide.mutate("request_resubmission")}>Ask for changes</Button>
          <Button variant="ghost" onClick={() => decide.mutate("reject")}>Reject</Button>
        </div>
      )}
      <p className="text-xs text-slate-500">Items that need proof are approved only up to the verified proof amounts unless you enter an amount.</p>
    </li>
  );
}

function PayrollDeclarations({ fy }: { fy: string }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const [status, setStatus] = useState<string>("submitted");
  const list = useQuery({ queryKey: ["people", "declarations", fy, status], queryFn: () => peopleApi.declarations(fy, status || undefined) });
  const [item, setItem] = useState({ code: "", label: "", max_amount: "", section: "", proof_required: false });
  const [win, setWin] = useState({ financial_year: fy, opens_on: "", closes_on: "" });
  const addItem = useMutation({
    mutationFn: () => peopleApi.createItem({ code: item.code, label: item.label, max_amount: item.max_amount || null, section: item.section || null, proof_required: item.proof_required }),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["people", "items"] }), setItem({ code: "", label: "", max_amount: "", section: "", proof_required: false }), toast("Item added.")),
    onError: (e) => toast(errorMessage(e, "Could not add the item"), "error"),
  });
  const saveWin = useMutation({
    mutationFn: () => peopleApi.saveWindow(win),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["people", "windows"] }), toast("Window saved.")),
    onError: (e) => toast(errorMessage(e, "Could not save the window"), "error"),
  });
  return (
    <div className="space-y-6">
      <Card
        title="Declarations"
        actions={
          <Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="submitted">Submitted</option>
            <option value="under_review">Under review</option>
            <option value="resubmission_required">Changes requested</option>
            <option value="approved">Approved</option>
            <option value="rejected">Rejected</option>
            <option value="">All</option>
          </Select>
        }
      >
        {!list.data?.length ? <p className="text-sm text-slate-500">Nothing here.</p> : <ul className="divide-y divide-slate-100 text-sm">{list.data.map((d) => <DeclarationReview key={d.id} d={d} />)}</ul>}
      </Card>
      {can(Perm.TAX_REVIEW) && <ProofVerification />}
      {can(Perm.PAYROLL_CONFIGURE) && (
        <div className="grid gap-6 lg:grid-cols-2">
          <Card title="Declaration items">
            <p className="mb-3 text-sm text-slate-600">No items ship with the product: add the ones your company collects. The section must match a section of the year's approved income-tax rule.</p>
            <form className="grid gap-2 sm:grid-cols-2" onSubmit={(e) => (e.preventDefault(), addItem.mutate())}>
              <Field label="Code" htmlFor="it-code"><Input id="it-code" required maxLength={30} value={item.code} onChange={(e) => setItem({ ...item, code: e.target.value })} /></Field>
              <Field label="Label" htmlFor="it-label"><Input id="it-label" required maxLength={150} value={item.label} onChange={(e) => setItem({ ...item, label: e.target.value })} /></Field>
              <Field label="Tax section (optional)" htmlFor="it-section" hint="e.g. 80C"><Input id="it-section" maxLength={20} value={item.section} onChange={(e) => setItem({ ...item, section: e.target.value.toUpperCase() })} /></Field>
              <Field label="Limit (optional)" htmlFor="it-max"><Input id="it-max" type="number" min={0} step="0.01" value={item.max_amount} onChange={(e) => setItem({ ...item, max_amount: e.target.value })} /></Field>
              <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={item.proof_required} onChange={(e) => setItem({ ...item, proof_required: e.target.checked })} /> Proof required</label>
              <Button type="submit" loading={addItem.isPending}>Add item</Button>
            </form>
          </Card>
          <Card title="Declaration window">
            <form className="grid gap-2 sm:grid-cols-3" onSubmit={(e) => (e.preventDefault(), saveWin.mutate())}>
              <Field label="Year label" htmlFor="w-fy"><Input id="w-fy" required maxLength={9} value={win.financial_year} onChange={(e) => setWin({ ...win, financial_year: e.target.value })} /></Field>
              <Field label="Opens" htmlFor="w-open"><Input id="w-open" type="date" required value={win.opens_on} onChange={(e) => setWin({ ...win, opens_on: e.target.value })} /></Field>
              <Field label="Closes" htmlFor="w-close"><Input id="w-close" type="date" required value={win.closes_on} onChange={(e) => setWin({ ...win, closes_on: e.target.value })} /></Field>
              <Button type="submit" loading={saveWin.isPending}>Save window</Button>
            </form>
          </Card>
        </div>
      )}
    </div>
  );
}

export function DeclarationsPage() {
  const { canAny, user } = useAuth();
  const windows = useQuery({ queryKey: ["people", "windows"], queryFn: peopleApi.windows });
  const [fy, setFy] = useState<string | null>(null);
  const payroll = canAny(Perm.PAYROLL_READ, Perm.TAX_REVIEW);
  const [tab, setTab] = useState(user?.employee ? "mine" : "payroll");
  if (windows.isLoading) return <LoadingState />;
  if (windows.error) return <ErrorState error={windows.error} onRetry={() => windows.refetch()} />;
  const years = windows.data ?? [];
  const current = fy ?? years[0]?.financial_year ?? "";
  const w = years.find((x) => x.financial_year === current);
  return (
    <>
      <PageHeader
        title="Tax declarations"
        description={w ? `Open ${formatDate(w.opens_on)} – ${formatDate(w.closes_on)}` : "Your company has not opened a declaration window."}
        actions={years.length > 1 && (
          <Select aria-label="Year" value={current} onChange={(e) => setFy(e.target.value)}>{years.map((y) => <option key={y.financial_year}>{y.financial_year}</option>)}</Select>
        )}
      />
      {payroll && <Tabs label="Declarations" active={tab} onChange={setTab} tabs={[...(user?.employee ? [{ id: "mine", label: "My declaration" }] : []), { id: "payroll", label: "Payroll" }]} />}
      <div className="mt-4">
        {tab === "payroll" && payroll ? <PayrollDeclarations fy={current} /> : current ? <MyDeclaration fy={current} /> : <EmptyState title="Declarations are not open" />}
      </div>
    </>
  );
}

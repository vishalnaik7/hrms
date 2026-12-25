/** Phase 19 batch 4: bank salary files (maker-checker) and GL journal export. Nothing here sends
 * money or posts to an accounting system: files are downloaded and uploaded by the company. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  bankFileApi,
  glApi,
  type BankFile,
  type BankFormatWrite,
  type GlLineType,
  type GlMappingWrite,
} from "@/api/financeSecurity";
import { payrollApi } from "@/api/time";
import { ConfirmDialog, Tabs, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { Perm } from "@/utils/permissions";

const EXPORTABLE = ["approved", "payment_processing", "paid"];

function useApprovedRuns() {
  const runs = useQuery({ queryKey: ["payroll", "runs", 1], queryFn: () => payrollApi.runs(1) });
  return (runs.data?.items ?? []).filter((r) => EXPORTABLE.includes(r.status));
}

function money(value: string, currency?: string) {
  return `${currency ? `${currency} ` : ""}${Number(value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

const STATUS_TONE: Record<BankFile["status"], "amber" | "green" | "red" | "gray"> = {
  pending_approval: "amber",
  approved: "green",
  rejected: "red",
  cancelled: "gray",
};

const REASONS: Record<string, string> = {
  already_in_a_bank_file: "Already in another bank file",
  already_paid: "Already paid",
  payroll_error: "Payroll error",
  no_net_pay: "No net pay",
  no_bank_account: "No bank account",
  bank_account_not_verified: "Bank account not verified",
  currency_mismatch: "Different currency",
};

// --- Bank files -----------------------------------------------------------------------------------

function FormatDialog({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const fields = useQuery({ queryKey: ["bank-file-fields"], queryFn: bankFileApi.fields });
  const [form, setForm] = useState<BankFormatWrite>({
    name: "",
    columns: ["employee_code", "account_holder", "account_number", "routing_code", "amount", "value_date", "reference"],
    delimiter: ",",
    header: true,
    date_format: "%Y-%m-%d",
    decimals: 2,
    debit_account_hint: null,
    status: "active",
  });
  const save = useMutation({
    mutationFn: () => bankFileApi.createFormat(form),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["bank-formats"] }), toast("Format saved."), onClose()),
    onError: (e) => toast(errorMessage(e, "The format could not be saved"), "error"),
  });
  if (!fields.data) return null;
  const toggle = (c: string) =>
    setForm((f) => ({ ...f, columns: f.columns.includes(c) ? f.columns.filter((x) => x !== c) : [...f.columns, c] }));
  return (
    <Dialog title="New bank file format" description="Copy the layout from your bank's bulk-payment specification." onClose={onClose} wide>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Name" htmlFor="fmt-name">
          <Input id="fmt-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        </Field>
        <Field label="Separator" htmlFor="fmt-delim">
          <Select id="fmt-delim" value={form.delimiter} onChange={(e) => setForm({ ...form, delimiter: e.target.value })}>
            {Object.entries(fields.data.delimiters).map(([k, v]) => (
              <option key={v} value={k}>
                {v}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Date format" htmlFor="fmt-date">
          <Select id="fmt-date" value={form.date_format} onChange={(e) => setForm({ ...form, date_format: e.target.value })}>
            {fields.data.date_formats.map((d) => (
              <option key={d}>{d}</option>
            ))}
          </Select>
        </Field>
        <Field label="Paying account (last 4 digits, optional)" htmlFor="fmt-debit">
          <Input
            id="fmt-debit"
            maxLength={4}
            inputMode="numeric"
            value={form.debit_account_hint ?? ""}
            onChange={(e) => setForm({ ...form, debit_account_hint: e.target.value || null })}
          />
        </Field>
      </div>
      <fieldset className="mt-4">
        <legend className="text-sm font-medium text-slate-700">Columns, in order</legend>
        <div className="mt-2 grid gap-1 sm:grid-cols-2">
          {Object.entries(fields.data.fields).map(([k, label]) => (
            <label key={k} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={form.columns.includes(k)} onChange={() => toggle(k)} />
              {label}
              {form.columns.includes(k) && <span className="text-xs text-slate-400">#{form.columns.indexOf(k) + 1}</span>}
            </label>
          ))}
        </div>
      </fieldset>
      <label className="mt-3 flex items-center gap-2 text-sm">
        <input type="checkbox" checked={form.header} onChange={(e) => setForm({ ...form, header: e.target.checked })} /> First row is a header
      </label>
      <div className="mt-6 flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          Cancel
        </Button>
        <Button onClick={() => save.mutate()} loading={save.isPending} disabled={form.name.trim().length < 2}>
          Save format
        </Button>
      </div>
    </Dialog>
  );
}

function BankFileDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const qc = useQueryClient();
  const { can, user } = useAuth();
  const file = useQuery({ queryKey: ["bank-file", id], queryFn: () => bankFileApi.get(id) });
  const [comment, setComment] = useState("");
  const [rejecting, setRejecting] = useState(false);
  const refresh = (f: BankFile) => (qc.setQueryData(["bank-file", id], f), qc.invalidateQueries({ queryKey: ["bank-files"] }));
  const decide = useMutation({
    mutationFn: (approve: boolean) => bankFileApi.decide(id, approve, comment),
    onSuccess: (f) => (refresh(f), setRejecting(false), toast(f.status === "approved" ? "Approved; the file was generated and validated." : "Rejected.")),
    onError: (e) => toast(errorMessage(e, "The decision could not be saved"), "error"),
  });
  const cancel = useMutation({
    mutationFn: () => bankFileApi.cancel(id, comment),
    onSuccess: (f) => (refresh(f), toast("Cancelled.")),
    onError: (e) => toast(errorMessage(e, "The file could not be cancelled"), "error"),
  });
  if (!file.data) return null;
  const f = file.data;
  const isMaker = f.prepared_by_id === user?.id;
  return (
    <Dialog title={`Bank file ${f.number}`} description={`${f.period ?? ""} · value date ${f.value_date}`} onClose={onClose} wide>
      <div className="space-y-4 text-sm">
        <div className="flex flex-wrap items-center gap-3">
          <Badge tone={STATUS_TONE[f.status]}>{f.status.replace("_", " ")}</Badge>
          <span>
            {f.line_count} payments · {money(f.total_amount, f.currency)}
          </span>
          <span className="text-slate-500">Prepared by {f.prepared_by ?? "—"}</span>
          {f.decided_by && <span className="text-slate-500">Decided by {f.decided_by}</span>}
        </div>
        {f.validation && (
          <Alert tone={f.validation.ok ? "green" : "red"}>
            {f.validation.ok ? `File validated: ${f.validation.rows} rows, total ${money(f.validation.total)}.` : `Validation failed: ${f.validation.problems.join(", ")}`}
          </Alert>
        )}
        <p className="text-xs text-slate-500">
          This system does not send money. Download the approved file and upload it to your bank; then record payments in the payroll run.
        </p>
        <table className="w-full text-left">
          <thead className="text-xs text-slate-500">
            <tr>
              <th className="py-1">Employee</th>
              <th>Account</th>
              <th>Branch code</th>
              <th className="text-right">Amount</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {f.lines?.map((ln) => (
              <tr key={ln.employee_code} className={ln.active ? "" : "text-slate-400 line-through"}>
                <td className="py-1.5">
                  {ln.employee_name} <span className="text-xs text-slate-400">{ln.employee_code}</span>
                </td>
                <td className="font-mono">{ln.account}</td>
                <td>{ln.routing_code}</td>
                <td className="text-right">{money(ln.amount)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {f.excluded.length > 0 && (
          <details>
            <summary className="cursor-pointer font-medium">{f.excluded.length} not included</summary>
            <ul className="mt-2 space-y-1">
              {f.excluded.map((x) => (
                <li key={x.employee_code}>
                  {x.employee_code}: {REASONS[x.reason] ?? x.reason}
                </li>
              ))}
            </ul>
          </details>
        )}
        {(rejecting || f.status === "approved" || f.status === "pending_approval") && (
          <Field label={rejecting ? "Reason for rejecting" : "Comment or reason"} htmlFor="bank-comment">
            <Input id="bank-comment" value={comment} onChange={(e) => setComment(e.target.value)} />
          </Field>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          {f.status === "approved" && can(Perm.PAYROLL_PROCESS) && (
            <Button
              variant="secondary"
              onClick={() => bankFileApi.download(f).then(() => qc.invalidateQueries({ queryKey: ["bank-file", id] }), (e) => toast(errorMessage(e, "Download failed"), "error"))}
            >
              Download file
            </Button>
          )}
          {(f.status === "approved" || f.status === "pending_approval") && can(Perm.PAYROLL_PROCESS) && (
            <Button variant="secondary" onClick={() => cancel.mutate()} loading={cancel.isPending} disabled={comment.trim().length < 5}>
              Cancel file
            </Button>
          )}
          {f.status === "pending_approval" && can(Perm.PAYROLL_APPROVE) && !isMaker && (
            <>
              <Button variant="danger" onClick={() => (rejecting ? decide.mutate(false) : setRejecting(true))} loading={decide.isPending && rejecting} disabled={rejecting && !comment.trim()}>
                Reject
              </Button>
              <Button onClick={() => decide.mutate(true)} loading={decide.isPending && !rejecting}>
                Approve and generate
              </Button>
            </>
          )}
          {f.status === "pending_approval" && isMaker && <span className="text-xs text-slate-500">Someone else must approve a file you prepared.</span>}
        </div>
      </div>
    </Dialog>
  );
}

export function BankFilesPage() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const files = useQuery({ queryKey: ["bank-files"], queryFn: bankFileApi.list });
  const formats = useQuery({ queryKey: ["bank-formats"], queryFn: bankFileApi.formats });
  const runs = useApprovedRuns();
  const [creatingFormat, setCreatingFormat] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [prep, setPrep] = useState({ run_id: "", format_id: "", value_date: "" });
  const prepare = useMutation({
    mutationFn: () => bankFileApi.prepare(prep),
    onSuccess: (f) => (qc.invalidateQueries({ queryKey: ["bank-files"] }), setOpen(f.id), toast(`Prepared ${f.number}; it now needs approval.`)),
    onError: (e) => toast(errorMessage(e, "The file could not be prepared"), "error"),
  });
  const activeFormats = (formats.data ?? []).filter((f) => f.status === "active");
  return (
    <>
      <PageHeader
        title="Bank salary files"
        description="Prepare a payment file from an approved payroll run. A second person approves it before it is generated."
        actions={can(Perm.PAYROLL_CONFIGURE) && <Button variant="secondary" onClick={() => setCreatingFormat(true)}>New format</Button>}
      />
      <div className="grid gap-6 lg:grid-cols-3">
        {can(Perm.PAYROLL_PROCESS) && (
          <Card title="Prepare a file">
            <div className="space-y-3">
              <Field label="Approved payroll run" htmlFor="prep-run">
                <Select id="prep-run" value={prep.run_id} onChange={(e) => setPrep({ ...prep, run_id: e.target.value })}>
                  <option value="">Choose…</option>
                  {runs.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.period.name} · {money(r.total_net, r.currency)}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Format" htmlFor="prep-format">
                <Select id="prep-format" value={prep.format_id} onChange={(e) => setPrep({ ...prep, format_id: e.target.value })}>
                  <option value="">Choose…</option>
                  {activeFormats.map((f) => (
                    <option key={f.id} value={f.id}>
                      {f.name}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Value date" htmlFor="prep-date">
                <Input id="prep-date" type="date" value={prep.value_date} onChange={(e) => setPrep({ ...prep, value_date: e.target.value })} />
              </Field>
              <Button onClick={() => prepare.mutate()} loading={prepare.isPending} disabled={!prep.run_id || !prep.format_id || !prep.value_date}>
                Prepare for approval
              </Button>
              {runs.length === 0 && <p className="text-xs text-slate-500">No approved payroll run yet.</p>}
            </div>
          </Card>
        )}
        <div className="lg:col-span-2">
          <Card title="Files">
            {files.isLoading ? (
              <LoadingState />
            ) : files.error ? (
              <ErrorState error={files.error} onRetry={() => files.refetch()} />
            ) : !files.data?.length ? (
              <EmptyState title="No bank files yet" />
            ) : (
              <ul className="divide-y divide-slate-100 text-sm">
                {files.data.map((f) => (
                  <li key={f.id}>
                    <button type="button" className="flex w-full items-center justify-between gap-3 py-2.5 text-left hover:bg-slate-50" onClick={() => setOpen(f.id)}>
                      <span>
                        <span className="font-medium text-slate-900">{f.number}</span> <span className="text-slate-500">{f.period}</span>
                      </span>
                      <span className="flex items-center gap-3">
                        <span>{money(f.total_amount, f.currency)}</span>
                        <Badge tone={STATUS_TONE[f.status]}>{f.status.replace("_", " ")}</Badge>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      </div>
      {creatingFormat && <FormatDialog onClose={() => setCreatingFormat(false)} />}
      {open && <BankFileDetail id={open} onClose={() => setOpen(null)} />}
    </>
  );
}

// --- GL -------------------------------------------------------------------------------------------

const LINE_TYPES: GlLineType[] = ["earning", "deduction", "net_pay", "employer_expense", "employer_liability"];

function MappingsCard() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const data = useQuery({ queryKey: ["gl-mappings"], queryFn: glApi.mappings });
  const empty: GlMappingWrite = { line_type: "earning", component_code: null, account_code: "", account_name: "", split_by: "none" };
  const [form, setForm] = useState<GlMappingWrite>(empty);
  const invalidate = () => qc.invalidateQueries({ queryKey: ["gl-mappings"] });
  const add = useMutation({
    mutationFn: () => glApi.createMapping(form),
    onSuccess: () => (invalidate(), setForm(empty), toast("Mapping saved.")),
    onError: (e) => toast(errorMessage(e, "The mapping could not be saved"), "error"),
  });
  const remove = useMutation({ mutationFn: glApi.deleteMapping, onSuccess: invalidate });
  if (!data.data) return null;
  return (
    <Card title="Account mappings">
      <p className="mb-3 text-sm text-slate-600">
        A mapping for a component code (for example HRA) wins over its line type's default. Every payroll line must map to an account before export.
      </p>
      <table className="w-full text-left text-sm">
        <thead className="text-xs text-slate-500">
          <tr>
            <th className="py-1">Line</th>
            <th>Component</th>
            <th>Account</th>
            <th>Split</th>
            <th />
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {data.data.mappings.map((m) => (
            <tr key={m.id}>
              <td className="py-1.5">{data.data.line_types[m.line_type]}</td>
              <td>{m.component_code ?? <span className="text-slate-400">default</span>}</td>
              <td>
                {m.account_code} <span className="text-slate-500">{m.account_name}</span>
              </td>
              <td>{m.split_by === "none" ? "—" : m.split_by.replace("_", " ")}</td>
              <td className="text-right">
                {can(Perm.PAYROLL_CONFIGURE) && (
                  <button type="button" className="text-xs text-red-700 hover:underline" onClick={() => remove.mutate(m.id)}>
                    Remove
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {can(Perm.PAYROLL_CONFIGURE) && (
        <div className="mt-4 grid gap-3 sm:grid-cols-5">
          <Field label="Line" htmlFor="gl-type">
            <Select id="gl-type" value={form.line_type} onChange={(e) => setForm({ ...form, line_type: e.target.value as GlLineType })}>
              {LINE_TYPES.map((t) => (
                <option key={t} value={t}>
                  {t.replace("_", " ")}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Component code" htmlFor="gl-code">
            <Input id="gl-code" value={form.component_code ?? ""} placeholder="default" onChange={(e) => setForm({ ...form, component_code: e.target.value || null })} />
          </Field>
          <Field label="Account code" htmlFor="gl-account">
            <Input id="gl-account" value={form.account_code} onChange={(e) => setForm({ ...form, account_code: e.target.value })} />
          </Field>
          <Field label="Account name" htmlFor="gl-name">
            <Input id="gl-name" value={form.account_name} onChange={(e) => setForm({ ...form, account_name: e.target.value })} />
          </Field>
          <Field label="Split by" htmlFor="gl-split">
            <Select id="gl-split" value={form.split_by} onChange={(e) => setForm({ ...form, split_by: e.target.value as GlMappingWrite["split_by"] })}>
              <option value="none">None</option>
              <option value="department">Department</option>
              <option value="cost_center">Cost centre</option>
            </Select>
          </Field>
          <div className="sm:col-span-5">
            <Button onClick={() => add.mutate()} loading={add.isPending} disabled={!form.account_code || form.account_name.length < 2}>
              Add mapping
            </Button>
          </div>
        </div>
      )}
    </Card>
  );
}

function ExportCard() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const runs = useApprovedRuns();
  const [runId, setRunId] = useState("");
  const preview = useQuery({ queryKey: ["gl-preview", runId], queryFn: () => glApi.preview(runId), enabled: !!runId });
  const exp = useMutation({
    mutationFn: () => glApi.export(runId),
    onSuccess: (j) => (qc.invalidateQueries({ queryKey: ["gl-journals"] }), toast(`Journal ${j.number} exported.`)),
    onError: (e) => toast(errorMessage(e, "The journal could not be exported"), "error"),
  });
  const p = preview.data;
  return (
    <Card title="Journal for a payroll run">
      <Field label="Approved payroll run" htmlFor="gl-run">
        <Select id="gl-run" value={runId} onChange={(e) => setRunId(e.target.value)}>
          <option value="">Choose…</option>
          {runs.map((r) => (
            <option key={r.id} value={r.id}>
              {r.period.name}
            </option>
          ))}
        </Select>
      </Field>
      {preview.error && <ErrorState error={preview.error} />}
      {p && (
        <div className="mt-4 space-y-3 text-sm">
          {p.unmapped.length > 0 && (
            <Alert>
              Not mapped: {p.unmapped.map((u) => `${u.line_type.replace("_", " ")}${u.component_code ? ` ${u.component_code}` : ""} (${money(u.amount)})`).join(", ")}
            </Alert>
          )}
          {p.unbalanced_employees.length > 0 && <Alert>Payroll lines do not add up for {p.unbalanced_employees.join(", ")}.</Alert>}
          <table className="w-full text-left">
            <thead className="text-xs text-slate-500">
              <tr>
                <th className="py-1">Account</th>
                <th>Department / cost centre</th>
                <th className="text-right">Debit</th>
                <th className="text-right">Credit</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {p.lines.map((ln, i) => (
                <tr key={i}>
                  <td className="py-1.5">
                    {ln.account_code} <span className="text-slate-500">{ln.account_name}</span>
                  </td>
                  <td>{ln.department ?? ln.cost_center ?? "—"}</td>
                  <td className="text-right">{Number(ln.debit) ? money(ln.debit) : ""}</td>
                  <td className="text-right">{Number(ln.credit) ? money(ln.credit) : ""}</td>
                </tr>
              ))}
            </tbody>
            <tfoot className="font-medium">
              <tr>
                <td className="py-1.5" colSpan={2}>
                  Total ({p.currency}) {p.balanced ? <Badge tone="green">Balanced</Badge> : <Badge tone="red">Not ready</Badge>}
                </td>
                <td className="text-right">{money(p.total_debit)}</td>
                <td className="text-right">{money(p.total_credit)}</td>
              </tr>
            </tfoot>
          </table>
          {can(Perm.PAYROLL_PROCESS) && (
            <Button onClick={() => exp.mutate()} loading={exp.isPending} disabled={!p.balanced}>
              Export journal
            </Button>
          )}
        </div>
      )}
    </Card>
  );
}

function JournalsCard() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const journals = useQuery({ queryKey: ["gl-journals"], queryFn: glApi.journals });
  const [voiding, setVoiding] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const voidJ = useMutation({
    mutationFn: () => glApi.void(voiding!, reason),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["gl-journals"] }), setVoiding(null), setReason(""), toast("Journal voided.")),
    onError: (e) => toast(errorMessage(e, "The journal could not be voided"), "error"),
  });
  return (
    <Card title="Exported journals">
      {!journals.data?.length ? (
        <EmptyState title="No journals yet" />
      ) : (
        <ul className="divide-y divide-slate-100 text-sm">
          {journals.data.map((j) => (
            <li key={j.id} className="flex items-center justify-between gap-3 py-2.5">
              <span>
                <span className="font-medium text-slate-900">{j.number}</span> <span className="text-slate-500">{j.accounting_period}</span>{" "}
                {j.status === "voided" ? <Badge tone="gray">voided</Badge> : <Badge tone="green">exported</Badge>}
              </span>
              <span className="flex items-center gap-2">
                <span>{money(j.total_debit, j.currency)}</span>
                <Button variant="secondary" onClick={() => glApi.download(j).catch((e) => toast(errorMessage(e, "Download failed"), "error"))}>
                  CSV
                </Button>
                {j.status === "exported" && can(Perm.PAYROLL_PROCESS) && (
                  <Button variant="secondary" onClick={() => setVoiding(j.id)}>
                    Void
                  </Button>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
      {voiding && (
        <ConfirmDialog title="Void this journal?" confirmLabel="Void" busy={voidJ.isPending} onCancel={() => setVoiding(null)} onConfirm={() => reason.trim().length >= 5 && voidJ.mutate()}>
          <p className="mb-3">Reverse it in your accounting system too. You can then export the run again.</p>
          <Field label="Reason" htmlFor="gl-void-reason" hint="At least 5 characters">
            <Input id="gl-void-reason" value={reason} onChange={(e) => setReason(e.target.value)} />
          </Field>
        </ConfirmDialog>
      )}
    </Card>
  );
}

export function GlJournalPage() {
  const [tab, setTab] = useState("journal");
  return (
    <>
      <PageHeader title="GL journal export" description="A balanced double-entry journal from an approved payroll run, as CSV for your accounting system." />
      <Tabs
        label="GL journal sections"
        tabs={[
          { id: "journal", label: "Journal" },
          { id: "mappings", label: "Account mappings" },
        ]}
        active={tab}
        onChange={setTab}
      />
      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        {tab === "journal" ? (
          <>
            <ExportCard />
            <JournalsCard />
          </>
        ) : (
          <div className="lg:col-span-2">
            <MappingsCard />
          </div>
        )}
      </div>
    </>
  );
}

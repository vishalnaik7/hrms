import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Paperclip, Plus, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { expensesApi, payrollApi } from "@/api/time";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, FileUpload, TableSkeleton, TabPanel, Tabs, toast, type TabItem } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { ApprovalHistory, CLAIM_STATUS, DateRange, StatusBadge, formatAmount, monthRange } from "@/features/time/shared";
import type { ExpenseClaim } from "@/types/time";
import { formatDate, formatDateTime, todayIso } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const RECEIPT_MAX = 5 * 1024 * 1024;

function ClaimsTable({ claims, showEmployee }: { claims: ExpenseClaim[]; showEmployee?: boolean }) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-200 text-sm">
        <thead className="bg-slate-50">
          <tr>
            <th scope="col" className={tableHeader}>Claim</th>
            {showEmployee && <th scope="col" className={tableHeader}>Employee</th>}
            <th scope="col" className={tableHeader}>Total</th>
            <th scope="col" className={tableHeader}>Status</th>
            <th scope="col" className={tableHeader}>Submitted</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 bg-white">
          {claims.map((c) => (
            <tr key={c.id}>
              <td className="px-4 py-3">
                <Link to={`/expenses/${c.id}`} className="font-medium text-slate-900 hover:text-brand-800">
                  {c.title}
                </Link>
                <p className="text-xs text-slate-500">{c.number}</p>
              </td>
              {showEmployee && <td className="px-4 py-3">{c.employee?.full_name}</td>}
              <td className="px-4 py-3 tabular-nums">{formatAmount(c.total_amount, c.currency)}</td>
              <td className="px-4 py-3">
                <StatusBadge map={CLAIM_STATUS} value={c.status} />
              </td>
              <td className="px-4 py-3 text-xs text-slate-500">{c.submitted_at ? formatDateTime(c.submitted_at) : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function NewClaimDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const [title, setTitle] = useState("");
  const create = useMutation({
    mutationFn: () => expensesApi.create(title.trim()),
    onSuccess: (c) => navigate(`/expenses/${c.id}`),
    onError: (err) => toast(errorMessage(err, "Could not create the claim"), "error"),
  });
  return (
    <Dialog title="New expense claim" onClose={onClose}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (title.trim()) create.mutate();
        }}
      >
        <Field label="Title" htmlFor="claim-title" required hint="e.g. Client visit, Pune">
          <Input id="claim-title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} autoFocus />
        </Field>
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={create.isPending}>
            Create draft
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function ClaimList({ mine }: { mine: boolean }) {
  const [status, setStatus] = useState("");
  const [range, setRange] = useState({ start: "", end: "" });
  const [page, setPage] = useState(1);
  const claims = useQuery({
    queryKey: ["expenses", "claims", mine, status, range, page],
    queryFn: () => expensesApi.claims({ mine, status: status || undefined, start: range.start || undefined, end: range.end || undefined, page }),
  });
  return (
    <Card className="overflow-hidden">
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <Field label="Created from" htmlFor={`cl-from-${mine}`}>
          <Input id={`cl-from-${mine}`} type="date" value={range.start} onChange={(e) => (setRange({ ...range, start: e.target.value }), setPage(1))} />
        </Field>
        <Field label="to" htmlFor={`cl-to-${mine}`}>
          <Input id={`cl-to-${mine}`} type="date" value={range.end} onChange={(e) => (setRange({ ...range, end: e.target.value }), setPage(1))} />
        </Field>
        <Field label="Status" htmlFor={`cl-status-${mine}`}>
          <Select id={`cl-status-${mine}`} value={status} onChange={(e) => (setStatus(e.target.value), setPage(1))}>
            <option value="">All</option>
            {Object.entries(CLAIM_STATUS).map(([v, m]) => (
              <option key={v} value={v}>
                {m.label}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      {claims.isLoading ? (
        <TableSkeleton />
      ) : claims.error ? (
        <ErrorState error={claims.error} onRetry={() => claims.refetch()} />
      ) : !claims.data?.items.length ? (
        <EmptyState title="No expense claims" />
      ) : (
        <>
          <ClaimsTable claims={claims.data.items} showEmployee={!mine} />
          <Pagination page={page} pages={claims.data.pages} total={claims.data.total} pageSize={25} onPageChange={setPage} />
        </>
      )}
    </Card>
  );
}

function Categories() {
  const qc = useQueryClient();
  const categories = useQuery({ queryKey: ["expenses", "categories", "all"], queryFn: () => expensesApi.categories(true) });
  const [form, setForm] = useState({ name: "", code: "", max_amount: "", receipt_required_above: "0" });
  const create = useMutation({
    mutationFn: () =>
      expensesApi.createCategory({
        name: form.name,
        code: form.code,
        max_amount: form.max_amount || null,
        receipt_required_above: form.receipt_required_above === "" ? null : form.receipt_required_above,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["expenses"] });
      setForm({ name: "", code: "", max_amount: "", receipt_required_above: "0" });
      toast("Category created.");
    },
    onError: (err) => toast(errorMessage(err, "Could not create the category"), "error"),
  });
  const toggle = useMutation({
    mutationFn: ({ id, status }: { id: string; status: "active" | "inactive" }) => expensesApi.updateCategory(id, { status }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["expenses"] }),
  });
  return (
    <div className="space-y-6">
      <Card title="Expense categories">
        {!categories.data?.length ? (
          <EmptyState title="No categories" />
        ) : (
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50">
              <tr>
                <th scope="col" className={tableHeader}>Category</th>
                <th scope="col" className={tableHeader}>Limit per item</th>
                <th scope="col" className={tableHeader}>Receipt required above</th>
                <th scope="col" className={tableHeader}><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {categories.data.map((c) => (
                <tr key={c.id}>
                  <td className="px-4 py-3 font-medium text-slate-900">
                    {c.name} <span className="text-xs text-slate-500">{c.code}</span>
                  </td>
                  <td className="px-4 py-3 tabular-nums">{c.max_amount ?? "No limit"}</td>
                  <td className="px-4 py-3 tabular-nums">{c.receipt_required_above ?? "Never"}</td>
                  <td className="px-4 py-3 text-right">
                    <Button variant="ghost" onClick={() => toggle.mutate({ id: c.id, status: c.status === "active" ? "inactive" : "active" })}>
                      {c.status === "active" ? "Deactivate" : "Activate"}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <Card title="New category">
        <form
          className="grid gap-4 sm:grid-cols-4 sm:items-end"
          onSubmit={(e) => {
            e.preventDefault();
            create.mutate();
          }}
        >
          <Field label="Name" htmlFor="cat-name" required>
            <Input id="cat-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
          </Field>
          <Field label="Code" htmlFor="cat-code" required>
            <Input id="cat-code" value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value.toUpperCase() })} required pattern="[A-Za-z0-9_\-]+" />
          </Field>
          <Field label="Limit per item" htmlFor="cat-max" hint="Empty: no limit">
            <Input id="cat-max" type="number" step="0.01" min={0.01} value={form.max_amount} onChange={(e) => setForm({ ...form, max_amount: e.target.value })} />
          </Field>
          <Field label="Receipt above" htmlFor="cat-rec" hint="0: always · empty: never">
            <Input id="cat-rec" type="number" step="0.01" min={0} value={form.receipt_required_above} onChange={(e) => setForm({ ...form, receipt_required_above: e.target.value })} />
          </Field>
          <Button type="submit" loading={create.isPending}>
            Create
          </Button>
        </form>
      </Card>
    </div>
  );
}

export function ExpensesPage() {
  const { can, canAny } = useAuth();
  const [params, setParams] = useSearchParams();
  const [creating, setCreating] = useState(false);
  const [range, setRange] = useState(() => monthRange(todayIso()));
  const tabs: TabItem[] = [
    ...(can(Perm.EXPENSES_SUBMIT) ? [{ id: "mine", label: "My claims" }] : []),
    ...(canAny(Perm.EXPENSES_READ_ALL, Perm.EXPENSES_REIMBURSE, Perm.EXPENSES_APPROVE) ? [{ id: "all", label: "Claims" }] : []),
    ...(can(Perm.EXPENSES_MANAGE) ? [{ id: "categories", label: "Categories" }] : []),
  ];
  const active = tabs.find((t) => t.id === params.get("tab"))?.id ?? tabs[0]?.id ?? "mine";
  return (
    <>
      <PageHeader
        title="Expenses"
        description="A claim is marked reimbursed only when the payment is recorded, never just because it was approved."
        actions={can(Perm.EXPENSES_SUBMIT) && <Button onClick={() => setCreating(true)}><Plus className="size-4" aria-hidden="true" /> New claim</Button>}
      />
      <Tabs tabs={tabs} active={active} onChange={(id) => setParams({ tab: id }, { replace: true })} label="Expense sections" />
      <TabPanel id={active}>
        {active === "mine" && <ClaimList mine />}
        {active === "all" && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-end justify-between gap-3">
              <DateRange start={range.start} end={range.end} onChange={setRange} />
              <Button variant="secondary" onClick={() => expensesApi.exportCsv(range.start, range.end).catch((e) => toast(errorMessage(e, "Export failed"), "error"))}>
                <Download className="size-4" aria-hidden="true" /> Export submitted claims
              </Button>
            </div>
            <ClaimList mine={false} />
          </div>
        )}
        {active === "categories" && <Categories />}
      </TabPanel>
      {creating && <NewClaimDialog onClose={() => setCreating(false)} />}
    </>
  );
}

// --- Claim detail -----------------------------------------------------------------------

function AddItemForm({ claim }: { claim: ExpenseClaim }) {
  const qc = useQueryClient();
  const categories = useQuery({ queryKey: ["expenses", "categories"], queryFn: () => expensesApi.categories() });
  const [form, setForm] = useState({ category_id: "", expense_date: todayIso(), description: "", merchant: "", amount: "" });
  const [error, setError] = useState<string | null>(null);
  const add = useMutation({
    mutationFn: () => expensesApi.addItem(claim.id, { ...form, category_id: form.category_id || categories.data?.[0]?.id || "", merchant: form.merchant || null }),
    onSuccess: (c) => {
      qc.setQueryData(["expenses", "claim", claim.id], c);
      setForm({ ...form, description: "", merchant: "", amount: "" });
      setError(null);
    },
    onError: (err) => setError(errorMessage(err, "Could not add the expense")),
  });
  return (
    <form
      className="grid gap-3 sm:grid-cols-6 sm:items-end"
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        add.mutate();
      }}
    >
      {error && (
        <div className="sm:col-span-6">
          <Alert>{error}</Alert>
        </div>
      )}
      <Field label="Category" htmlFor="it-cat">
        <Select id="it-cat" value={form.category_id || categories.data?.[0]?.id || ""} onChange={(e) => setForm({ ...form, category_id: e.target.value })}>
          {categories.data?.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Date" htmlFor="it-date">
        <Input id="it-date" type="date" max={todayIso()} value={form.expense_date} onChange={(e) => setForm({ ...form, expense_date: e.target.value })} />
      </Field>
      <Field label="Description" htmlFor="it-desc" className="sm:col-span-2">
        <Input id="it-desc" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} required maxLength={300} />
      </Field>
      <Field label={`Amount (${claim.currency})`} htmlFor="it-amount">
        <Input id="it-amount" type="number" step="0.01" min={0.01} value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} required />
      </Field>
      <Button type="submit" variant="secondary" loading={add.isPending} disabled={!categories.data?.length}>
        Add
      </Button>
    </form>
  );
}

function ReimburseDialog({ claim, onClose }: { claim: ExpenseClaim; onClose: () => void }) {
  const qc = useQueryClient();
  const periods = useQuery({ queryKey: ["payroll", "periods"], queryFn: payrollApi.periods, retry: false });
  const [method, setMethod] = useState<"manual" | "payroll">("manual");
  const [status, setStatus] = useState<"processing" | "reimbursed">("reimbursed");
  const [reference, setReference] = useState("");
  const [periodId, setPeriodId] = useState("");
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => expensesApi.reimburse(claim.id, method === "payroll" ? { method, period_id: periodId } : { method, status, reference: reference || null }),
    onSuccess: (c) => {
      qc.setQueryData(["expenses", "claim", claim.id], c);
      qc.invalidateQueries({ queryKey: ["expenses"] });
      toast("Reimbursement recorded.");
      onClose();
    },
    onError: (err) => setError(errorMessage(err, "Could not record the reimbursement")),
  });
  const openPeriods = periods.data?.filter((p) => !["approved", "payment_processing", "paid"].includes(p.run_status ?? "")) ?? [];
  return (
    <Dialog title={`Reimburse ${claim.number}`} description="ConnectHiveCRM does not transfer money. Record a payment made outside the product, or pay it with a payroll run." onClose={onClose}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        {error && <Alert>{error}</Alert>}
        <Field label="Method" htmlFor="rb-method">
          <Select id="rb-method" value={method} onChange={(e) => setMethod(e.target.value as "manual" | "payroll")}>
            <option value="manual">Paid outside ConnectHiveCRM</option>
            {!!periods.data && <option value="payroll">Add to a payroll run</option>}
          </Select>
        </Field>
        {method === "manual" ? (
          <>
            <Field label="Status" htmlFor="rb-status">
              <Select id="rb-status" value={status} onChange={(e) => setStatus(e.target.value as "processing" | "reimbursed")}>
                <option value="processing">Payment in progress</option>
                <option value="reimbursed">Paid</option>
              </Select>
            </Field>
            <Field label="Payment reference" htmlFor="rb-ref" required={status === "reimbursed"}>
              <Input id="rb-ref" value={reference} onChange={(e) => setReference(e.target.value)} maxLength={120} />
            </Field>
          </>
        ) : (
          <Field label="Pay period" htmlFor="rb-period" required hint="Marked reimbursed when that payroll is recorded as paid.">
            <Select id="rb-period" value={periodId} onChange={(e) => setPeriodId(e.target.value)}>
              <option value="">Choose</option>
              {openPeriods.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </Select>
          </Field>
        )}
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending} disabled={method === "payroll" && !periodId}>
            Record
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function ExpenseClaimPage() {
  const { id = "" } = useParams();
  const { can, user } = useAuth();
  const qc = useQueryClient();
  const [confirm, setConfirm] = useState<"submit" | "cancel" | null>(null);
  const [reimbursing, setReimbursing] = useState(false);
  const claim = useQuery({ queryKey: ["expenses", "claim", id], queryFn: () => expensesApi.claim(id) });
  const update = (c: ExpenseClaim) => {
    qc.setQueryData(["expenses", "claim", id], c);
    qc.invalidateQueries({ queryKey: ["expenses", "claims"] });
  };
  const act = useMutation({
    mutationFn: (a: "submit" | "cancel") => (a === "submit" ? expensesApi.submit(id) : expensesApi.cancel(id)),
    onSuccess: (c, a) => {
      update(c);
      setConfirm(null);
      toast(a === "submit" ? "Claim submitted for approval." : "Claim cancelled.");
    },
    onError: (err) => {
      setConfirm(null);
      toast(errorMessage(err, "The action failed"), "error");
    },
  });
  const remove = useMutation({ mutationFn: (itemId: string) => expensesApi.removeItem(id, itemId), onSuccess: update });
  const upload = useMutation({
    mutationFn: ({ itemId, file }: { itemId: string; file: File }) => expensesApi.uploadReceipt(id, itemId, file),
    onSuccess: (c) => (update(c), toast("Receipt attached.")),
    onError: (err) => toast(errorMessage(err, "Could not attach the receipt"), "error"),
  });
  if (claim.isLoading) return <LoadingState />;
  if (claim.error || !claim.data) return <ErrorState error={claim.error} onRetry={() => claim.refetch()} />;
  const c = claim.data;
  const own = !!user?.employee && c.employee?.id === user.employee.id;
  const draft = own && c.status === "draft";
  return (
    <>
      <PageHeader
        title={c.title}
        description={
          <span className="flex items-center gap-2">
            {c.number} · <StatusBadge map={CLAIM_STATUS} value={c.status} /> · {formatAmount(c.total_amount, c.currency)}
            {!own && c.employee && ` · ${c.employee.full_name}`}
          </span>
        }
        actions={
          <div className="flex flex-wrap gap-2">
            <Link to="/expenses" className="text-sm text-slate-600 hover:underline">
              ← Expenses
            </Link>
            {draft && (
              <Button onClick={() => setConfirm("submit")} disabled={!!c.problems.length}>
                Submit
              </Button>
            )}
            {own && (c.status === "draft" || c.status === "submitted") && (
              <Button variant="ghost" onClick={() => setConfirm("cancel")}>
                Cancel claim
              </Button>
            )}
            {!own && can(Perm.EXPENSES_REIMBURSE) && (c.status === "approved" || c.status === "reimbursement_processing") && !c.reimburse_via_payroll && (
              <Button onClick={() => setReimbursing(true)}>Record reimbursement</Button>
            )}
          </div>
        }
      />
      <div className="space-y-6">
        {c.problems.length > 0 && (
          <Alert>
            <ul className="list-disc pl-5">
              {c.problems.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
          </Alert>
        )}
        {c.review_comment && <Alert tone={c.status === "rejected" ? "red" : "green"}>Reviewer: “{c.review_comment}”</Alert>}
        {c.reimburse_via_payroll && c.status !== "reimbursed" && <Alert tone="green">Scheduled for reimbursement through payroll.</Alert>}
        {c.reimbursed_at && (
          <Alert tone="green">
            Reimbursed {formatDate(c.reimbursed_at)} · reference {c.reimbursement_reference}
          </Alert>
        )}
        <Card title="Expenses">
          {!c.items.length ? (
            <EmptyState title="No expenses yet" description={draft ? "Add each expense with its receipt." : undefined} />
          ) : (
            <ul className="divide-y divide-slate-100">
              {c.items.map((it) => (
                <li key={it.id} className="grid gap-3 py-3 sm:grid-cols-[1fr_auto] sm:items-center">
                  <div className="text-sm">
                    <p className="font-medium text-slate-900">
                      {it.description} <span className="font-normal text-slate-500">· {it.category_name}</span>
                    </p>
                    <p className="text-slate-600">
                      {formatDate(it.expense_date)} · {formatAmount(it.amount, c.currency)}
                      {it.has_receipt && (
                        <button
                          type="button"
                          className="ml-2 inline-flex items-center gap-1 text-brand-800 hover:underline"
                          onClick={() => expensesApi.downloadReceipt(c.id, it.id, it.receipt_name ?? "receipt").catch((e) => toast(errorMessage(e, "Download failed"), "error"))}
                        >
                          <Paperclip className="size-3.5" aria-hidden="true" /> Receipt
                        </button>
                      )}
                    </p>
                  </div>
                  {draft && (
                    <div className="flex items-center gap-2">
                      <div className="w-56">
                        <FileUpload
                          label={it.has_receipt ? "Replace receipt" : "Attach receipt"}
                          accept="application/pdf,image/png,image/jpeg,image/webp"
                          maxBytes={RECEIPT_MAX}
                          hint="PDF or image, up to 5 MB"
                          disabled={upload.isPending}
                          onFile={(file) => upload.mutate({ itemId: it.id, file })}
                        />
                      </div>
                      <Button variant="ghost" onClick={() => remove.mutate(it.id)} aria-label={`Remove ${it.description}`}>
                        <Trash2 className="size-4" aria-hidden="true" />
                      </Button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
          {draft && (
            <div className="mt-4 border-t border-slate-100 pt-4">
              <AddItemForm claim={c} />
            </div>
          )}
        </Card>
        <Card title="History">
          <ApprovalHistory queryKey={["expenses", "history", c.id, c.status]} load={() => expensesApi.history(c.id)} />
          {c.status === "draft" && <p className="text-sm text-slate-500">Not submitted yet.</p>}
        </Card>
      </div>
      {confirm === "submit" && (
        <ConfirmDialog title="Submit this claim?" confirmLabel="Submit" tone="primary" busy={act.isPending} onConfirm={() => act.mutate("submit")} onCancel={() => setConfirm(null)}>
          It can no longer be edited once submitted.
        </ConfirmDialog>
      )}
      {confirm === "cancel" && (
        <ConfirmDialog title="Cancel this claim?" confirmLabel="Cancel claim" busy={act.isPending} onConfirm={() => act.mutate("cancel")} onCancel={() => setConfirm(null)} />
      )}
      {reimbursing && <ReimburseDialog claim={c} onClose={() => setReimbursing(false)} />}
    </>
  );
}

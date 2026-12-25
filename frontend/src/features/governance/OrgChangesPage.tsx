import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";

import { ApiError } from "@/api/client";
import { orgAdminApi, type OrgChange, type OrgChangeItem, type OrgChangeStatus } from "@/api/phase17";
import { toast } from "@/components/feedback";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { EmployeePicker } from "@/features/growth/shared";
import { useOrgOptions } from "@/features/strength/shared";
import { formatDate } from "@/utils/format";

const STATUS: Record<OrgChangeStatus, { label: string; tone: "gray" | "green" | "amber" | "red" | "indigo" }> = {
  scheduled: { label: "Scheduled", tone: "indigo" },
  applied: { label: "Applied", tone: "green" },
  cancelled: { label: "Cancelled", tone: "gray" },
  failed: { label: "Failed", tone: "red" },
};

const today = () => new Date().toISOString().slice(0, 10);

interface Row { key: number; employee_id: string; effective_date: string; department_id: string; location_id: string; manager_id: string }

let nextKey = 1;
const emptyRow = (): Row => ({ key: nextKey++, employee_id: "", effective_date: today(), department_id: "", location_id: "", manager_id: "" });

function describe(c: Record<string, string | null> | null, names: Map<string, string>): string {
  if (!c) return "—";
  return Object.entries(c)
    .map(([k, v]) => {
      const label = k === "department_id" ? "Department" : k === "location_id" ? "Location" : "Manager";
      if (v === null) return `${label}: none`;
      return `${label}: ${names.get(v) ?? (k === "manager_id" ? "another employee" : "—")}`;
    })
    .join(" · ");
}

function ScheduleForm() {
  const qc = useQueryClient();
  const { departments, locations } = useOrgOptions();
  const [rows, setRows] = useState<Row[]>([emptyRow()]);
  const [reason, setReason] = useState("");
  const [errors, setErrors] = useState<string[]>([]);
  const submit = useMutation({
    mutationFn: (items: OrgChangeItem[]) => orgAdminApi.submit({ reason: reason.trim(), items }),
    onSuccess: (r) => {
      toast(`${r.applied} applied now, ${r.scheduled} scheduled.`);
      setRows([emptyRow()]);
      setReason("");
      setErrors([]);
      void qc.invalidateQueries({ queryKey: ["org-changes"] });
    },
    onError: (e) => setErrors(e instanceof ApiError && e.details.length ? e.details.map((d) => `${d.field ?? ""}: ${d.message}`) : [e instanceof Error ? e.message : "Could not save the changes"]),
  });
  const update = (key: number, patch: Partial<Row>) => setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...patch } : r)));
  const items = rows
    .filter((r) => r.employee_id && (r.department_id || r.location_id || r.manager_id))
    .map((r) => ({
      employee_id: r.employee_id,
      effective_date: r.effective_date,
      ...(r.department_id && { department_id: r.department_id }),
      ...(r.location_id && { location_id: r.location_id }),
      ...(r.manager_id && { manager_id: r.manager_id }),
    }));
  const ready = items.length > 0 && items.length === rows.length && reason.trim().length >= 3;

  return (
    <Card title="Schedule transfers">
      <p className="mb-4 text-sm text-slate-600">
        Changes dated today apply at once; later dates apply automatically on that day and are checked again then. All rows are validated together — if one is invalid, nothing is saved. Backdated changes are not supported; correct the record on the employee page.
      </p>
      <div className="space-y-4">
        {rows.map((r, i) => (
          <fieldset key={r.key} className="rounded-lg border border-slate-200 p-3">
            <legend className="px-1 text-xs font-medium text-slate-500">Change {i + 1}</legend>
            <div className="grid gap-3 lg:grid-cols-2">
              <Field label="Employee" htmlFor={`oc-emp-${r.key}`} required>
                <EmployeePicker id={`oc-emp-${r.key}`} value={r.employee_id} onChange={(v) => update(r.key, { employee_id: v })} />
              </Field>
              <Field label="Effective date" htmlFor={`oc-date-${r.key}`} required>
                <Input id={`oc-date-${r.key}`} type="date" min={today()} value={r.effective_date} onChange={(e) => update(r.key, { effective_date: e.target.value })} />
              </Field>
              <Field label="New department" htmlFor={`oc-dept-${r.key}`} hint="Leave as is to keep the current one">
                <Select id={`oc-dept-${r.key}`} value={r.department_id} onChange={(e) => update(r.key, { department_id: e.target.value })}>
                  <option value="">No change</option>
                  {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                </Select>
              </Field>
              <Field label="New location" htmlFor={`oc-loc-${r.key}`}>
                <Select id={`oc-loc-${r.key}`} value={r.location_id} onChange={(e) => update(r.key, { location_id: e.target.value })}>
                  <option value="">No change</option>
                  {locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
                </Select>
              </Field>
              <Field label="New manager" htmlFor={`oc-mgr-${r.key}`} className="lg:col-span-2">
                <EmployeePicker id={`oc-mgr-${r.key}`} value={r.manager_id} onChange={(v) => update(r.key, { manager_id: v })} />
              </Field>
            </div>
            {rows.length > 1 && (
              <Button variant="ghost" className="mt-2" onClick={() => setRows((rs) => rs.filter((x) => x.key !== r.key))}>
                <Trash2 className="size-4" aria-hidden="true" /> Remove change {i + 1}
              </Button>
            )}
          </fieldset>
        ))}
        <Button variant="secondary" onClick={() => setRows((rs) => [...rs, emptyRow()])} disabled={rows.length >= 50}>
          <Plus className="size-4" aria-hidden="true" /> Add another employee
        </Button>
        <Field label="Reason (recorded with every change)" htmlFor="oc-reason" required>
          <Textarea id="oc-reason" rows={2} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
        </Field>
        {errors.length > 0 && (
          <Alert tone="red">
            <ul className="list-disc pl-4">{errors.map((e) => <li key={e}>{e}</li>)}</ul>
          </Alert>
        )}
        <Button loading={submit.isPending} disabled={!ready} onClick={() => submit.mutate(items)}>
          Save {rows.length > 1 ? `${rows.length} changes` : "change"}
        </Button>
      </div>
    </Card>
  );
}

function History() {
  const qc = useQueryClient();
  const { departments, locations } = useOrgOptions();
  const names = new Map<string, string>([...departments.map((d) => [d.id, d.name] as const), ...locations.map((l) => [l.id, l.name] as const)]);
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const list = useQuery({ queryKey: ["org-changes", status, page], queryFn: () => orgAdminApi.changes({ status: status || undefined, page, page_size: 25 }) });
  const cancel = useMutation({
    mutationFn: (id: string) => orgAdminApi.cancel(id),
    onSuccess: () => {
      toast("Change cancelled.");
      void qc.invalidateQueries({ queryKey: ["org-changes"] });
    },
    onError: (e) => toast(e instanceof Error ? e.message : "Could not cancel", "error"),
  });
  return (
    <Card
      title="Organisation change history"
      actions={
        <Select aria-label="Filter by status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
          <option value="">All statuses</option>
          {Object.entries(STATUS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
        </Select>
      }
    >
      {list.isLoading ? (
        <LoadingState />
      ) : list.isError ? (
        <ErrorState error={list.error} onRetry={() => void list.refetch()} />
      ) : !list.data?.items.length ? (
        <EmptyState title="No organisation changes yet" description="Scheduled and applied transfers appear here." />
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="min-w-full text-sm">
              <caption className="sr-only">Organisation changes</caption>
              <thead>
                <tr className="text-left text-xs text-slate-500">
                  <th scope="col" className="py-2 pr-4">Effective</th>
                  <th scope="col" className="py-2 pr-4">Employee</th>
                  <th scope="col" className="py-2 pr-4">Change</th>
                  <th scope="col" className="py-2 pr-4">Reason</th>
                  <th scope="col" className="py-2 pr-4">Status</th>
                  <th scope="col" className="py-2"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {list.data.items.map((c: OrgChange) => (
                  <tr key={c.id} className="border-t border-slate-100 align-top">
                    <td className="py-2 pr-4 whitespace-nowrap">{formatDate(c.effective_date)}</td>
                    <td className="py-2 pr-4">{c.employee_name} <span className="text-xs text-slate-500">({c.employee_code})</span></td>
                    <td className="py-2 pr-4">
                      {describe(c.changes, names)}
                      {c.previous && <div className="text-xs text-slate-500">Before: {describe(c.previous, names)}</div>}
                      {c.failure_reason && <div className="text-xs text-red-700">{c.failure_reason}</div>}
                    </td>
                    <td className="py-2 pr-4 text-slate-600">{c.reason}</td>
                    <td className="py-2 pr-4"><Badge tone={STATUS[c.status].tone}>{STATUS[c.status].label}</Badge></td>
                    <td className="py-2 text-right">
                      {c.status === "scheduled" && (
                        <Button variant="ghost" loading={cancel.isPending && cancel.variables === c.id} onClick={() => { if (window.confirm(`Cancel the change for ${c.employee_name}?`)) cancel.mutate(c.id); }}>
                          Cancel
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {list.data.pages > 1 && (
            <div className="mt-3 flex items-center justify-end gap-2 text-sm">
              <Button variant="secondary" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Previous</Button>
              <span>Page {page} of {list.data.pages}</span>
              <Button variant="secondary" disabled={page >= list.data.pages} onClick={() => setPage((p) => p + 1)}>Next</Button>
            </div>
          )}
        </>
      )}
    </Card>
  );
}

function CostCenters() {
  const qc = useQueryClient();
  const { departments } = useOrgOptions();
  const list = useQuery({ queryKey: ["cost-centers"], queryFn: () => orgAdminApi.costCenters(true) });
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [dept, setDept] = useState("");
  const [target, setTarget] = useState("");
  const refresh = () => void qc.invalidateQueries({ queryKey: ["cost-centers"] });
  const create = useMutation({
    mutationFn: () => orgAdminApi.createCostCenter({ code: code.trim(), name: name.trim() }),
    onSuccess: () => { toast("Cost centre created."); setCode(""); setName(""); refresh(); },
    onError: (e) => toast(e instanceof Error ? e.message : "Could not create", "error"),
  });
  const assign = useMutation({
    mutationFn: () => orgAdminApi.setDepartmentCostCenter(dept, target || null),
    onSuccess: () => { toast("Department updated."); refresh(); },
    onError: (e) => toast(e instanceof Error ? e.message : "Could not update", "error"),
  });
  const toggle = useMutation({
    mutationFn: (c: { id: string; status: "active" | "inactive" }) => orgAdminApi.updateCostCenter(c.id, { status: c.status }),
    onSuccess: refresh,
  });
  return (
    <Card title="Cost centres">
      {list.isLoading ? (
        <LoadingState />
      ) : list.isError ? (
        <ErrorState error={list.error} />
      ) : (
        <div className="space-y-5">
          {list.data?.length ? (
            <ul className="divide-y divide-slate-100 text-sm">
              {list.data.map((c) => (
                <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                  <span>
                    <span className="font-medium">{c.code}</span> · {c.name}{" "}
                    {c.status === "inactive" && <Badge>Inactive</Badge>}
                    <span className="block text-xs text-slate-500">{c.departments.map((d) => d.name).join(", ") || "No departments"}</span>
                  </span>
                  <Button variant="ghost" onClick={() => toggle.mutate({ id: c.id, status: c.status === "active" ? "inactive" : "active" })}>
                    {c.status === "active" ? "Deactivate" : "Reactivate"}
                  </Button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-slate-500">No cost centres yet.</p>
          )}
          <form className="grid gap-3 sm:grid-cols-[8rem_1fr_auto] sm:items-end" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
            <Field label="Code" htmlFor="cc-code" required><Input id="cc-code" maxLength={20} value={code} onChange={(e) => setCode(e.target.value)} /></Field>
            <Field label="Name" htmlFor="cc-name" required><Input id="cc-name" maxLength={120} value={name} onChange={(e) => setName(e.target.value)} /></Field>
            <Button type="submit" loading={create.isPending} disabled={!code.trim() || !name.trim()}>Add</Button>
          </form>
          <form className="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end" onSubmit={(e) => { e.preventDefault(); assign.mutate(); }}>
            <Field label="Department" htmlFor="cc-dept">
              <Select id="cc-dept" value={dept} onChange={(e) => setDept(e.target.value)}>
                <option value="">Choose…</option>
                {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
              </Select>
            </Field>
            <Field label="Book costs to" htmlFor="cc-target">
              <Select id="cc-target" value={target} onChange={(e) => setTarget(e.target.value)}>
                <option value="">No cost centre</option>
                {list.data?.filter((c) => c.status === "active").map((c) => <option key={c.id} value={c.id}>{c.code} · {c.name}</option>)}
              </Select>
            </Field>
            <Button type="submit" variant="secondary" loading={assign.isPending} disabled={!dept}>Assign</Button>
          </form>
        </div>
      )}
    </Card>
  );
}

export function OrgChangesPage() {
  return (
    <>
      <PageHeader title="Transfers & cost centres" description="Dated department, location and manager changes for one or many employees, with a full history." />
      <div className="grid gap-6 xl:grid-cols-[2fr_1fr]">
        <div className="space-y-6">
          <ScheduleForm />
          <History />
        </div>
        <CostCenters />
      </div>
    </>
  );
}

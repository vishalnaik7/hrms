import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Laptop, Plus } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";

import { ApiError } from "@/api/client";
import { assetsApi } from "@/api/strength";
import { Pagination } from "@/components/Pagination";
import { TableSkeleton, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { ManagerPicker } from "@/features/employees/ManagerPicker";
import { StatusPill, useOrgOptions } from "@/features/strength/shared";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import { NotFoundPage } from "@/pages/StatusPages";
import type { EmployeeRef } from "@/types/api";
import type { AssetCondition, AssetDetail, AssetStatus, AssetWrite } from "@/types/strength";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

export const ASSET_STATUS: Record<AssetStatus, { label: string; tone: "gray" | "indigo" | "green" | "red" | "amber" }> = {
  available: { label: "Available", tone: "green" },
  assigned: { label: "Assigned", tone: "indigo" },
  in_maintenance: { label: "In maintenance", tone: "amber" },
  lost: { label: "Lost", tone: "red" },
  retired: { label: "Retired", tone: "gray" },
};
const CONDITIONS: AssetCondition[] = ["new", "good", "fair", "poor", "damaged"];
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1).replaceAll("_", " ");

export function AssetsPage() {
  const { can } = useAuth();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [overdue, setOverdue] = useState(false);
  const [page, setPage] = useState(1);
  const [creating, setCreating] = useState(false);
  const q = useDebouncedValue(search.trim(), 300);
  const query = { q: q || undefined, status: status || undefined, category_id: categoryId || undefined, overdue: overdue || undefined, page };
  const list = useQuery({ queryKey: ["assets", "list", query], queryFn: () => assetsApi.list(query) });
  const summary = useQuery({ queryKey: ["assets", "summary"], queryFn: assetsApi.summary });
  const categories = useQuery({ queryKey: ["assets", "categories"], queryFn: assetsApi.categories, staleTime: 60_000 });
  return (
    <>
      <PageHeader
        title="Assets"
        description="Company equipment and who has it. History is kept for every assignment, transfer and return. ConnectHiveCRM does not lock, wipe or track devices."
        actions={
          <div className="flex gap-2">
            <Button variant="secondary" onClick={() => assetsApi.exportCsv().catch((e) => toast(errorMessage(e, "Export failed"), "error"))}>
              <Download className="size-4" aria-hidden="true" /> CSV
            </Button>
            {can(Perm.ASSETS_MANAGE) && <Button onClick={() => setCreating(true)}><Plus className="size-4" aria-hidden="true" /> New asset</Button>}
          </div>
        }
      />
      {summary.data && (
        <div className="mb-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatTile label="Assigned" value={summary.data.by_status.assigned} hint={`to ${summary.data.assigned_employees} employees`} />
          <StatTile label="Available" value={summary.data.by_status.available} />
          <StatTile label="In maintenance" value={summary.data.by_status.in_maintenance} />
          <StatTile label="Overdue returns" value={summary.data.overdue_returns} />
        </div>
      )}
      <Card className="overflow-hidden [&>div]:p-0">
        <div className="grid gap-3 border-b border-slate-100 p-4 sm:grid-cols-[1fr_11rem_11rem_auto] sm:items-center">
          <Input type="search" aria-label="Search assets" placeholder="Tag, serial number, make or model" value={search} onChange={(e) => (setSearch(e.target.value), setPage(1))} />
          <Select aria-label="Status" value={status} onChange={(e) => (setStatus(e.target.value), setPage(1))}>
            <option value="">All statuses</option>
            {Object.entries(ASSET_STATUS).map(([v, m]) => <option key={v} value={v}>{m.label}</option>)}
          </Select>
          <Select aria-label="Category" value={categoryId} onChange={(e) => (setCategoryId(e.target.value), setPage(1))}>
            <option value="">All categories</option>
            {(categories.data ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </Select>
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={overdue} onChange={(e) => (setOverdue(e.target.checked), setPage(1))} />
            Overdue returns
          </label>
        </div>
        {list.isLoading ? (
          <TableSkeleton />
        ) : list.error ? (
          <div className="p-4"><ErrorState error={list.error} onRetry={() => list.refetch()} /></div>
        ) : !list.data?.items.length ? (
          <EmptyState title="No assets" description={can(Perm.ASSETS_MANAGE) ? "Add the first asset with “New asset”." : undefined} />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-sm">
                <thead className="bg-slate-50">
                  <tr>
                    <th scope="col" className={tableHeader}>Asset</th>
                    <th scope="col" className={tableHeader}>Category</th>
                    <th scope="col" className={tableHeader}>Status</th>
                    <th scope="col" className={tableHeader}>Holder</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {list.data.items.map((a) => (
                    <tr key={a.id}>
                      <td className="px-4 py-3">
                        <Link to={`/assets/${a.id}`} className="font-medium text-slate-900 hover:text-brand-800">{a.asset_tag}</Link>
                        <p className="text-xs text-slate-500">{[a.make, a.model].filter(Boolean).join(" ")}{a.serial_number && ` · S/N ${a.serial_number}`}</p>
                      </td>
                      <td className="px-4 py-3 text-slate-600">{a.category}</td>
                      <td className="px-4 py-3"><StatusPill status={a.status} map={ASSET_STATUS} /></td>
                      <td className="px-4 py-3">
                        {a.holder ? a.holder.full_name : "—"}
                        {a.expected_return_date && <p className="text-xs text-slate-500">Due back {formatDate(a.expected_return_date)}</p>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pages={list.data.pages} total={list.data.total} pageSize={25} onPageChange={setPage} />
          </>
        )}
      </Card>
      {creating && <AssetDialog onClose={() => setCreating(false)} />}
    </>
  );
}

function AssetDialog({ asset, onClose }: { asset?: AssetDetail; onClose: () => void }) {
  const qc = useQueryClient();
  const categories = useQuery({ queryKey: ["assets", "categories"], queryFn: assetsApi.categories });
  const { locations } = useOrgOptions();
  const [form, setForm] = useState<AssetWrite>({
    asset_tag: asset?.asset_tag ?? "",
    category_id: asset?.category_id ?? "",
    make: asset?.make ?? "",
    model: asset?.model ?? "",
    serial_number: asset?.serial_number ?? "",
    condition: asset?.condition ?? "good",
    location_id: asset?.location_id ?? "",
    purchase_date: asset?.purchase_date ?? "",
    notes: asset?.notes ?? "",
  });
  const [error, setError] = useState<string | null>(null);
  const set = (k: keyof AssetWrite) => (v: string) => setForm((f) => ({ ...f, [k]: v }));
  const save = useMutation({
    mutationFn: () => {
      const body = { ...form, location_id: form.location_id || null, purchase_date: form.purchase_date || null, notes: form.notes || null };
      return asset ? assetsApi.update(asset.id, { ...body, version: asset.version }) : assetsApi.create(body);
    },
    onSuccess: (a) => {
      qc.invalidateQueries({ queryKey: ["assets"] });
      qc.setQueryData(["assets", "one", a.id], a);
      toast(asset ? "Asset saved." : "Asset created.");
      onClose();
    },
    onError: (e) => setError(errorMessage(e, "The asset could not be saved")),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!form.asset_tag.trim() || !form.category_id) return setError("Enter the asset tag and choose a category.");
    save.mutate();
  };
  return (
    <Dialog title={asset ? `Edit ${asset.asset_tag}` : "New asset"} onClose={onClose} wide>
      <form onSubmit={submit} className="grid gap-4 sm:grid-cols-2">
        {error && <div className="sm:col-span-2"><Alert>{error}</Alert></div>}
        <Field label="Asset tag" htmlFor="as-tag" required hint="Unique in your company, e.g. LAP-0042">
          <Input id="as-tag" maxLength={40} value={form.asset_tag} onChange={(e) => set("asset_tag")(e.target.value)} />
        </Field>
        <Field label="Category" htmlFor="as-cat" required>
          <Select id="as-cat" value={form.category_id} onChange={(e) => set("category_id")(e.target.value)}>
            <option value="">Choose…</option>
            {(categories.data ?? []).filter((c) => c.status === "active").map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </Select>
        </Field>
        <Field label="Make" htmlFor="as-make"><Input id="as-make" maxLength={80} value={form.make ?? ""} onChange={(e) => set("make")(e.target.value)} /></Field>
        <Field label="Model" htmlFor="as-model"><Input id="as-model" maxLength={120} value={form.model ?? ""} onChange={(e) => set("model")(e.target.value)} /></Field>
        <Field label="Serial number" htmlFor="as-sn"><Input id="as-sn" maxLength={120} value={form.serial_number ?? ""} onChange={(e) => set("serial_number")(e.target.value)} /></Field>
        <Field label="Condition" htmlFor="as-cond">
          <Select id="as-cond" value={form.condition} onChange={(e) => set("condition")(e.target.value)}>
            {CONDITIONS.map((c) => <option key={c} value={c}>{cap(c)}</option>)}
          </Select>
        </Field>
        <Field label="Location" htmlFor="as-loc">
          <Select id="as-loc" value={form.location_id ?? ""} onChange={(e) => set("location_id")(e.target.value)}>
            <option value="">Not set</option>
            {locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
          </Select>
        </Field>
        <Field label="Purchase date" htmlFor="as-date"><Input id="as-date" type="date" value={form.purchase_date ?? ""} onChange={(e) => set("purchase_date")(e.target.value)} /></Field>
        <Field label="Notes" htmlFor="as-notes" className="sm:col-span-2"><Textarea id="as-notes" rows={2} maxLength={2000} value={form.notes ?? ""} onChange={(e) => set("notes")(e.target.value)} /></Field>
        <div className="flex justify-end gap-3 sm:col-span-2">
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" loading={save.isPending}>Save</Button>
        </div>
      </form>
    </Dialog>
  );
}

export function AssetDetailPage() {
  const { id = "" } = useParams();
  const asset = useQuery({ queryKey: ["assets", "one", id], queryFn: () => assetsApi.get(id) });
  if (asset.isLoading) return <LoadingState />;
  if (asset.error instanceof ApiError && asset.error.status === 404) return <NotFoundPage />;
  if (asset.error || !asset.data) return <ErrorState error={asset.error} onRetry={() => asset.refetch()} />;
  return <AssetView asset={asset.data} />;
}

type Action = "assign" | "transfer" | "return" | "status" | "edit" | null;

function AssetView({ asset }: { asset: AssetDetail }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const manage = can(Perm.ASSETS_MANAGE);
  const [action, setAction] = useState<Action>(null);
  const [employee, setEmployee] = useState<EmployeeRef | null>(null);
  const [due, setDue] = useState("");
  const [condition, setCondition] = useState<AssetCondition>(asset.condition);
  const [notes, setNotes] = useState("");
  const [nextStatus, setNextStatus] = useState<"available" | "in_maintenance">("available");
  const [newStatus, setNewStatus] = useState<"available" | "in_maintenance" | "lost" | "retired">("in_maintenance");
  const history = useQuery({ queryKey: ["assets", "history", asset.id], queryFn: () => assetsApi.history(asset.id) });
  const run = useMutation({
    mutationFn: () => {
      if (action === "assign") return assetsApi.assign(asset.id, { employee_id: employee!.id, expected_return_date: due || null, condition, notes: notes || null });
      if (action === "transfer") return assetsApi.transfer(asset.id, { employee_id: employee!.id, expected_return_date: due || null, return_condition: condition, notes: notes || null });
      if (action === "return") return assetsApi.returnAsset(asset.id, { condition, notes: notes || null, next_status: nextStatus });
      return assetsApi.setStatus(asset.id, { status: newStatus, note: notes || null, version: asset.version });
    },
    onSuccess: (a) => {
      qc.setQueryData(["assets", "one", a.id], a);
      qc.invalidateQueries({ queryKey: ["assets"] });
      toast("Saved.");
      setAction(null);
      setEmployee(null);
      setNotes("");
      setDue("");
    },
    onError: (e) => toast(errorMessage(e, "The change could not be saved"), "error"),
  });
  const needsEmployee = action === "assign" || action === "transfer";
  return (
    <>
      <PageHeader
        title={asset.asset_tag}
        description={<span className="flex flex-wrap items-center gap-2"><StatusPill status={asset.status} map={ASSET_STATUS} /> {asset.category}{asset.make && ` · ${asset.make}`}{asset.model && ` ${asset.model}`}</span>}
        actions={<Link to="/assets" className="text-sm font-medium text-brand-700 hover:underline">← Assets</Link>}
      />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card title="Assignments">
            {asset.assignments.length === 0 ? (
              <p className="text-sm text-slate-500">Never assigned.</p>
            ) : (
              <ol className="space-y-3 text-sm">
                {asset.assignments.map((s) => (
                  <li key={s.id} className="rounded-lg border border-slate-200 p-3">
                    <p className="font-medium text-slate-900">
                      {s.employee.full_name} <span className="text-xs font-normal text-slate-500">{s.employee.employee_code}</span>
                      {!s.returned_at && <span className="ml-2"><Badge tone="indigo">Current</Badge></span>}
                      {s.overdue && <span className="ml-2"><Badge tone="amber">Overdue</Badge></span>}
                    </p>
                    <p className="text-xs text-slate-600">
                      From {formatDateTime(s.assigned_at)}{s.assigned_by && ` by ${s.assigned_by}`} · condition {s.condition_at_assignment}
                      {s.expected_return_date && ` · due back ${formatDate(s.expected_return_date)}`}
                    </p>
                    {s.returned_at && (
                      <p className="text-xs text-slate-600">
                        {cap(s.end_reason ?? "returned")} {formatDateTime(s.returned_at)}{s.received_by && ` (${s.received_by})`}
                        {s.condition_at_return && ` · condition ${s.condition_at_return}`}{s.return_notes && ` · ${s.return_notes}`}
                      </p>
                    )}
                  </li>
                ))}
              </ol>
            )}
          </Card>
          <Card title="History">
            {history.isLoading ? <LoadingState /> : (
              <ol className="space-y-2 text-sm">
                {(history.data ?? []).map((e) => (
                  <li key={e.id}>
                    <span className="font-medium capitalize text-slate-800">{e.event.replaceAll("_", " ")}</span>
                    {e.employee && <span className="text-slate-600"> · {e.employee}</span>}
                    <span className="block text-xs text-slate-500">{formatDateTime(e.occurred_at)}{e.actor && ` · ${e.actor}`}</span>
                  </li>
                ))}
              </ol>
            )}
          </Card>
        </div>
        <div className="space-y-6">
          <Card title="Details">
            <dl className="space-y-2 text-sm">
              <div><dt className="text-slate-500">Serial number</dt><dd>{asset.serial_number ?? "—"}</dd></div>
              <div><dt className="text-slate-500">Condition</dt><dd>{cap(asset.condition)}</dd></div>
              <div><dt className="text-slate-500">Location</dt><dd>{asset.location ?? "—"}</dd></div>
              <div><dt className="text-slate-500">Purchased</dt><dd>{asset.purchase_date ? formatDate(asset.purchase_date) : "—"}</dd></div>
              {asset.notes && <div><dt className="text-slate-500">Notes</dt><dd className="whitespace-pre-line">{asset.notes}</dd></div>}
            </dl>
          </Card>
          {manage && asset.status !== "retired" && (
            <Card title="Actions">
              <div className="flex flex-wrap gap-2">
                {asset.status === "available" && <Button onClick={() => setAction("assign")}>Assign</Button>}
                {asset.status === "assigned" && <Button onClick={() => setAction("return")}>Record return</Button>}
                {asset.status === "assigned" && <Button variant="secondary" onClick={() => setAction("transfer")}>Transfer</Button>}
                <Button variant="secondary" onClick={() => setAction("status")}>Change status</Button>
                <Button variant="ghost" onClick={() => setAction("edit")}>Edit details</Button>
              </div>
            </Card>
          )}
        </div>
      </div>
      {action === "edit" && <AssetDialog asset={asset} onClose={() => setAction(null)} />}
      {action && action !== "edit" && (
        <Dialog title={{ assign: "Assign asset", transfer: "Transfer to another employee", return: "Record return", status: "Change status" }[action]} onClose={() => setAction(null)}>
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (needsEmployee && !employee) return toast("Choose the employee.", "error");
              run.mutate();
            }}
          >
            {needsEmployee && (
              <>
                <Field label="Employee" htmlFor="as-emp" required><ManagerPicker id="as-emp" value={employee} onChange={setEmployee} /></Field>
                <Field label="Expected return (optional)" htmlFor="as-due"><Input id="as-due" type="date" value={due} onChange={(e) => setDue(e.target.value)} /></Field>
              </>
            )}
            {action !== "status" && (
              <Field label={action === "assign" ? "Condition when handed over" : "Condition when returned"} htmlFor="as-c">
                <Select id="as-c" value={condition} onChange={(e) => setCondition(e.target.value as AssetCondition)}>
                  {CONDITIONS.map((c) => <option key={c} value={c}>{cap(c)}</option>)}
                </Select>
              </Field>
            )}
            {action === "return" && (
              <Field label="After the return" htmlFor="as-next">
                <Select id="as-next" value={nextStatus} onChange={(e) => setNextStatus(e.target.value as "available" | "in_maintenance")}>
                  <option value="available">Available</option>
                  <option value="in_maintenance">In maintenance</option>
                </Select>
              </Field>
            )}
            {action === "status" && (
              <Field label="New status" htmlFor="as-status" hint={asset.status === "assigned" ? "Assigned assets can only be marked lost; return them first otherwise." : undefined}>
                <Select id="as-status" value={newStatus} onChange={(e) => setNewStatus(e.target.value as typeof newStatus)}>
                  {(["available", "in_maintenance", "lost", "retired"] as const).filter((s) => s !== asset.status).map((s) => <option key={s} value={s}>{ASSET_STATUS[s].label}</option>)}
                </Select>
              </Field>
            )}
            <Field label="Notes" htmlFor="as-n"><Textarea id="as-n" rows={2} maxLength={1000} value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
            <div className="flex justify-end gap-3">
              <Button variant="secondary" onClick={() => setAction(null)}>Cancel</Button>
              <Button type="submit" loading={run.isPending}>Save</Button>
            </div>
          </form>
        </Dialog>
      )}
    </>
  );
}

export function MyAssetsPage() {
  const [all, setAll] = useState(false);
  const list = useQuery({ queryKey: ["assets", "mine", all], queryFn: () => assetsApi.mine(all) });
  return (
    <>
      <PageHeader title="My assets" description="Company equipment assigned to you. Contact HR or IT about returns." />
      <label className="mb-4 flex items-center gap-2 text-sm text-slate-700">
        <input type="checkbox" className="size-4 rounded border-slate-300" checked={all} onChange={(e) => setAll(e.target.checked)} /> Include returned
      </label>
      {list.isLoading ? <LoadingState /> : list.error ? <ErrorState error={list.error} /> : !list.data?.length ? (
        <EmptyState title="No assets" description="No company assets are assigned to you." />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2">
          {list.data.map((a) => (
            <Card key={`${a.asset_tag}-${a.assigned_at}`}>
              <p className="flex items-center gap-2 font-medium text-slate-900"><Laptop className="size-4 text-brand-700" aria-hidden="true" /> {a.category} {a.asset_tag}</p>
              <p className="text-sm text-slate-600">{[a.make, a.model].filter(Boolean).join(" ")}{a.serial_number && ` · S/N ${a.serial_number}`}</p>
              <p className="mt-2 text-xs text-slate-500">
                Since {formatDate(a.assigned_at)}{a.expected_return_date && ` · due back ${formatDate(a.expected_return_date)}`}{a.returned_at && ` · returned ${formatDate(a.returned_at)}`}
              </p>
            </Card>
          ))}
        </div>
      )}
    </>
  );
}

/** Assets held by one employee (own, or another employee with asset permissions). */
export function EmployeeAssetsPanel({ employeeId }: { employeeId?: string }) {
  const list = useQuery({
    queryKey: ["assets", "employee", employeeId ?? "me"],
    queryFn: () => (employeeId ? assetsApi.ofEmployee(employeeId) : assetsApi.mine(true)),
  });
  if (list.isLoading) return <LoadingState />;
  if (list.error) return <ErrorState error={list.error} />;
  if (!list.data?.length) return <EmptyState title="No assets" description="No company assets have been assigned." />;
  return (
    <Card className="overflow-hidden [&>div]:p-0">
      <div className="overflow-x-auto">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className="bg-slate-50">
            <tr>
              <th scope="col" className={tableHeader}>Asset</th>
              <th scope="col" className={tableHeader}>Assigned</th>
              <th scope="col" className={tableHeader}>Returned</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 bg-white">
            {list.data.map((a) => (
              <tr key={`${a.asset_tag}-${a.assigned_at}`}>
                <td className="px-4 py-3"><span className="font-medium">{a.category} {a.asset_tag}</span><p className="text-xs text-slate-500">{[a.make, a.model].filter(Boolean).join(" ")}</p></td>
                <td className="px-4 py-3 text-slate-600">{formatDate(a.assigned_at)}{a.expected_return_date && <p className="text-xs">due {formatDate(a.expected_return_date)}</p>}</td>
                <td className="px-4 py-3 text-slate-600">{a.returned_at ? formatDate(a.returned_at) : "Still assigned"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

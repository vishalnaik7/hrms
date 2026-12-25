import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowDown, ArrowUp, Download, Plus, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { templatesApi } from "@/api/strength";
import { Pagination } from "@/components/Pagination";
import { TableSkeleton, toast } from "@/components/feedback";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { BarChartCard } from "@/features/dashboard/BarChartCard";
import { CATEGORY_LABELS } from "@/features/strength/ChecklistExtras";
import { useOrgOptions } from "@/features/strength/shared";
import type { ChecklistKind, OwnerType, TaskCategory, TemplateDetail, TemplateKind, TemplateTaskWrite } from "@/types/strength";
import { EMPLOYMENT_TYPE_LABELS, formatDate } from "@/utils/format";
import { Perm } from "@/utils/permissions";


const OWNER_LABELS: Record<OwnerType, string> = {
  record_creator: "Person who starts the checklist",
  employee: "The employee",
  manager: "The employee's manager",
  user: "A named user",
};

const KIND_LABEL: Record<TemplateKind, string> = { onboarding: "Onboarding", offboarding: "Offboarding", preboarding: "Pre-boarding" };
const manageOf = (kind: TemplateKind) =>
  kind === "onboarding" ? Perm.ONBOARDING_MANAGE : kind === "offboarding" ? Perm.OFFBOARDING_MANAGE : Perm.PREBOARDING_MANAGE;


// --- Template list ----------------------------------------------------------------------

export function TemplatesPage() {
  const [kind, setKind] = useState<TemplateKind>("onboarding");
  const [archived, setArchived] = useState(false);
  const { can } = useAuth();
  const navigate = useNavigate();
  const list = useQuery({ queryKey: ["templates", kind, archived], queryFn: () => templatesApi.list(kind, archived) });
  return (
    <>
      <PageHeader
        title="Checklist templates"
        description="Reusable onboarding and offboarding tasks. Saving tasks creates a new version; checklists already started keep the version they were made from."
        actions={
          can(manageOf(kind)) && (
            <Button onClick={() => navigate(`/checklist-templates/new?kind=${kind}`)}>
              <Plus className="size-4" aria-hidden="true" /> New template
            </Button>
          )
        }
      />
      <Card className="overflow-hidden [&>div]:p-0">
        <div className="flex flex-wrap items-center gap-3 border-b border-slate-100 p-4">
          <Select aria-label="Checklist kind" value={kind} onChange={(e) => setKind(e.target.value as TemplateKind)} className="w-48">
            <option value="onboarding">Onboarding</option>
            <option value="offboarding">Offboarding</option>
            {can(Perm.PREBOARDING_MANAGE) && <option value="preboarding">Pre-boarding</option>}
          </Select>
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={archived} onChange={(e) => setArchived(e.target.checked)} />
            Include archived
          </label>
        </div>
        {list.isLoading ? (
          <TableSkeleton />
        ) : list.error ? (
          <div className="p-4"><ErrorState error={list.error} onRetry={() => list.refetch()} /></div>
        ) : !list.data?.length ? (
          <EmptyState title="No templates yet" description="Create a template to generate tasks for new checklists." />
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50">
                <tr>
                  <th scope="col" className={tableHeader}>Template</th>
                  <th scope="col" className={tableHeader}>Applies to</th>
                  <th scope="col" className={tableHeader}>Version</th>
                  <th scope="col" className={tableHeader}>Tasks</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {list.data.map((t) => (
                  <tr key={t.id}>
                    <td className="px-4 py-3">
                      <Link to={`/checklist-templates/${t.id}`} className="font-medium text-slate-900 hover:text-brand-800">{t.name}</Link>
                      {t.status === "archived" && <span className="ml-2"><Badge>Archived</Badge></span>}
                      {t.description && <p className="text-xs text-slate-500">{t.description}</p>}
                    </td>
                    <td className="px-4 py-3 text-slate-600">
                      {[t.department, t.location, t.designation, t.employment_type && EMPLOYMENT_TYPE_LABELS[t.employment_type as keyof typeof EMPLOYMENT_TYPE_LABELS]]
                        .filter(Boolean)
                        .join(" · ") || "Everyone"}
                    </td>
                    <td className="px-4 py-3 tabular-nums">v{t.current_version}</td>
                    <td className="px-4 py-3 tabular-nums">{t.task_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}

// --- Template editor --------------------------------------------------------------------

const blankTask = (): TemplateTaskWrite => ({
  title: "",
  description: "",
  category: "hr",
  owner_type: "record_creator",
  due_offset_days: 0,
  employee_visible: false,
  conditions: null,
});

export function TemplateEditorPage() {
  const { id } = useParams();
  const isNew = !id || id === "new";
  const existing = useQuery({ queryKey: ["templates", "one", id], queryFn: () => templatesApi.get(id!), enabled: !isNew });
  if (!isNew && existing.isLoading) return <LoadingState />;
  if (!isNew && (existing.error || !existing.data)) return <ErrorState error={existing.error} onRetry={() => existing.refetch()} />;
  return <TemplateEditor template={isNew ? null : existing.data!} />;
}

function TemplateEditor({ template }: { template: TemplateDetail | null }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { can } = useAuth();
  const params = new URLSearchParams(window.location.search);
  const requested = params.get("kind");
  const kind: TemplateKind = template?.kind ?? (requested === "offboarding" || requested === "preboarding" ? requested : "onboarding");
  const editable = can(manageOf(kind));
  const { departments, locations } = useOrgOptions();
  const [name, setName] = useState(template?.name ?? "");
  const [description, setDescription] = useState(template?.description ?? "");
  const [departmentId, setDepartmentId] = useState(template?.department_id ?? "");
  const [locationId, setLocationId] = useState(template?.location_id ?? "");
  const [employmentType, setEmploymentType] = useState(template?.employment_type ?? "");
  const [tasks, setTasks] = useState<TemplateTaskWrite[]>(
    template?.tasks.map((t) => ({ ...t, description: t.description ?? "" })) ?? [blankTask()],
  );
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const tasksChanged = JSON.stringify(tasks) !== JSON.stringify(template?.tasks.map((t) => ({ ...t, description: t.description ?? "" })) ?? null);

  const cleanTasks = () =>
    tasks.map((t) => ({
      title: t.title.trim(),
      description: t.description?.trim() || null,
      category: t.category,
      owner_type: t.owner_type,
      owner_user_id: t.owner_type === "user" ? t.owner_user_id : null,
      due_offset_days: Number(t.due_offset_days) || 0,
      employee_visible: t.employee_visible,
      document_category_id: t.document_category_id ?? null,
      conditions: t.conditions?.employment_types?.length ? { employment_types: t.conditions.employment_types } : null,
    }));

  const save = useMutation({
    mutationFn: async () => {
      const criteria = { department_id: departmentId || null, location_id: locationId || null, employment_type: employmentType || null };
      if (!template) return templatesApi.create({ kind, name: name.trim(), description: description.trim() || null, tasks: cleanTasks(), ...criteria });
      let out = await templatesApi.update(template.id, { name: name.trim(), description: description.trim() || null, status: template.status, ...criteria });
      if (tasksChanged) out = await templatesApi.newVersion(template.id, cleanTasks(), note);
      return out;
    },
    onSuccess: (t) => {
      qc.invalidateQueries({ queryKey: ["templates"] });
      toast(template ? "Template saved." : "Template created.");
      navigate(`/checklist-templates/${t.id}`, { replace: true });
    },
    onError: (e) => setError(errorMessage(e, "The template could not be saved")),
  });
  const archive = useMutation({
    mutationFn: () => templatesApi.update(template!.id, { name: template!.name, description: template!.description, status: template!.status === "active" ? "archived" : "active", department_id: template!.department_id, location_id: template!.location_id, employment_type: template!.employment_type }),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["templates"] }), toast("Template updated.")),
  });

  const update = (i: number, patch: Partial<TemplateTaskWrite>) => setTasks((ts) => ts.map((t, j) => (j === i ? { ...t, ...patch } : t)));
  const move = (i: number, d: number) =>
    setTasks((ts) => {
      const next = [...ts];
      const [x] = next.splice(i, 1);
      next.splice(i + d, 0, x!);
      return next;
    });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (name.trim().length < 2) return setError("Give the template a name.");
    if (tasks.some((t) => t.title.trim().length < 2)) return setError("Every task needs a title of at least 2 characters.");
    save.mutate();
  };

  return (
    <>
      <PageHeader
        title={template ? template.name : `New ${kind} template`}
        description={template ? `${KIND_LABEL[kind]} template · version ${template.current_version}` : "Tasks are generated when a checklist starts from this template."}
        actions={<Link to="/checklist-templates" className="text-sm font-medium text-brand-700 hover:underline">← All templates</Link>}
      />
      <form onSubmit={submit} className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          {error && <Alert>{error}</Alert>}
          <Card title="Tasks">
            <ol className="space-y-4">
              {tasks.map((t, i) => (
                <li key={i} className="rounded-lg border border-slate-200 p-3">
                  <div className="flex items-start gap-2">
                    <span className="mt-2 w-6 text-xs font-semibold text-slate-500 tabular-nums">{i + 1}.</span>
                    <div className="grid flex-1 gap-3 sm:grid-cols-2">
                      <Field label="Title" htmlFor={`t-${i}-title`} className="sm:col-span-2">
                        <Input id={`t-${i}-title`} value={t.title} maxLength={200} disabled={!editable} onChange={(e) => update(i, { title: e.target.value })} />
                      </Field>
                      <Field label="Description" htmlFor={`t-${i}-desc`} className="sm:col-span-2">
                        <Textarea id={`t-${i}-desc`} rows={2} value={t.description ?? ""} disabled={!editable} onChange={(e) => update(i, { description: e.target.value })} />
                      </Field>
                      <Field label="Category" htmlFor={`t-${i}-cat`}>
                        <Select id={`t-${i}-cat`} value={t.category} disabled={!editable} onChange={(e) => update(i, { category: e.target.value as TaskCategory })}>
                          {Object.entries(CATEGORY_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                        </Select>
                      </Field>
                      <Field label="Owner" htmlFor={`t-${i}-owner`}>
                        <Select id={`t-${i}-owner`} value={t.owner_type === "user" ? "record_creator" : t.owner_type} disabled={!editable} onChange={(e) => update(i, { owner_type: e.target.value as OwnerType })}>
                          {(["record_creator", "employee", "manager"] as OwnerType[]).map((v) => <option key={v} value={v}>{OWNER_LABELS[v]}</option>)}
                        </Select>
                      </Field>
                      <Field label={kind === "onboarding" ? "Due (days after start)" : kind === "preboarding" ? "Due (days before joining)" : "Due (days before exit)"} htmlFor={`t-${i}-due`}>
                        <Input id={`t-${i}-due`} type="number" min={-365} max={365} value={t.due_offset_days} disabled={!editable} onChange={(e) => update(i, { due_offset_days: Number(e.target.value) })} />
                      </Field>
                      <Field label="Only for employment type" htmlFor={`t-${i}-cond`} hint="Leave empty for everyone">
                        <Select
                          id={`t-${i}-cond`}
                          value={t.conditions?.employment_types?.[0] ?? ""}
                          disabled={!editable}
                          onChange={(e) => update(i, { conditions: e.target.value ? { employment_types: [e.target.value] } : null })}
                        >
                          <option value="">Everyone</option>
                          {Object.entries(EMPLOYMENT_TYPE_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                        </Select>
                      </Field>
                      <label className="flex items-center gap-2 text-sm text-slate-700 sm:col-span-2">
                        <input type="checkbox" className="size-4 rounded border-slate-300" disabled={!editable || t.owner_type === "employee"} checked={t.employee_visible || t.owner_type === "employee"} onChange={(e) => update(i, { employee_visible: e.target.checked })} />
                        Show to the employee in self-service
                      </label>
                    </div>
                    {editable && (
                      <div className="flex flex-col gap-1">
                        <Button variant="ghost" aria-label={`Move task ${i + 1} up`} disabled={i === 0} onClick={() => move(i, -1)}><ArrowUp className="size-4" aria-hidden="true" /></Button>
                        <Button variant="ghost" aria-label={`Move task ${i + 1} down`} disabled={i === tasks.length - 1} onClick={() => move(i, 1)}><ArrowDown className="size-4" aria-hidden="true" /></Button>
                        <Button variant="ghost" aria-label={`Remove task ${i + 1}`} disabled={tasks.length === 1} onClick={() => setTasks((ts) => ts.filter((_, j) => j !== i))}><Trash2 className="size-4" aria-hidden="true" /></Button>
                      </div>
                    )}
                  </div>
                </li>
              ))}
            </ol>
            {editable && (
              <Button variant="secondary" className="mt-4" onClick={() => setTasks((ts) => [...ts, blankTask()])}>
                <Plus className="size-4" aria-hidden="true" /> Add task
              </Button>
            )}
          </Card>
        </div>
        <div className="space-y-6">
          <Card title="Template">
            <div className="space-y-4">
              <Field label="Name" htmlFor="tpl-name" required>
                <Input id="tpl-name" value={name} maxLength={120} disabled={!editable} onChange={(e) => setName(e.target.value)} />
              </Field>
              <Field label="Description" htmlFor="tpl-desc">
                <Textarea id="tpl-desc" rows={2} value={description} maxLength={500} disabled={!editable} onChange={(e) => setDescription(e.target.value)} />
              </Field>
              <p className="text-xs text-slate-500">Used automatically for matching employees (most specific template wins).</p>
              <Field label="Department" htmlFor="tpl-dept">
                <Select id="tpl-dept" value={departmentId} disabled={!editable} onChange={(e) => setDepartmentId(e.target.value)}>
                  <option value="">Any department</option>
                  {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                </Select>
              </Field>
              <Field label="Location" htmlFor="tpl-loc">
                <Select id="tpl-loc" value={locationId} disabled={!editable} onChange={(e) => setLocationId(e.target.value)}>
                  <option value="">Any location</option>
                  {locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
                </Select>
              </Field>
              <Field label="Employment type" htmlFor="tpl-type">
                <Select id="tpl-type" value={employmentType} disabled={!editable} onChange={(e) => setEmploymentType(e.target.value)}>
                  <option value="">Any type</option>
                  {Object.entries(EMPLOYMENT_TYPE_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </Select>
              </Field>
              {template && tasksChanged && (
                <Field label="What changed (version note)" htmlFor="tpl-note">
                  <Input id="tpl-note" value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} />
                </Field>
              )}
              {editable && (
                <div className="flex flex-wrap gap-2">
                  <Button type="submit" loading={save.isPending}>{template && tasksChanged ? "Save as new version" : "Save"}</Button>
                  {template && (
                    <Button variant="secondary" loading={archive.isPending} onClick={() => archive.mutate()}>
                      {template.status === "active" ? "Archive" : "Restore"}
                    </Button>
                  )}
                </div>
              )}
            </div>
          </Card>
          {template && (
            <Card title="Versions">
              <ul className="space-y-2 text-sm">
                {template.versions.map((v) => (
                  <li key={v.id} className="flex justify-between gap-2">
                    <span>
                      <span className="font-medium">v{v.version}</span> · {formatDate(v.created_at)}
                      {v.note && <span className="block text-xs text-slate-500">{v.note}</span>}
                    </span>
                    <span className="text-xs text-slate-500">{v.task_count} tasks · used by {v.records_using}</span>
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </div>
      </form>
    </>
  );
}

// --- Progress dashboard -----------------------------------------------------------------

export function ChecklistInsightsPage({ kind }: { kind: ChecklistKind }) {
  const [page, setPage] = useState(1);
  const dash = useQuery({ queryKey: ["checklist-insights", kind], queryFn: () => templatesApi.dashboard(kind) });
  const overdue = useQuery({ queryKey: ["checklist-overdue", kind, page], queryFn: () => templatesApi.overdue(kind, page) });
  return (
    <>
      <PageHeader
        title={`${KIND_LABEL[kind]} progress`}
        description="Open checklists, completion and overdue tasks (in your company's time zone)."
        actions={<Link to={`/${kind}`} className="text-sm font-medium text-brand-700 hover:underline">← {KIND_LABEL[kind]} records</Link>}
      />
      {dash.isLoading ? (
        <LoadingState />
      ) : dash.error || !dash.data ? (
        <ErrorState error={dash.error} onRetry={() => dash.refetch()} />
      ) : (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatTile label="Open checklists" value={dash.data.open_records} hint={`${dash.data.not_started} not started · ${dash.data.in_progress} in progress`} />
            <StatTile label="Average completion" value={dash.data.average_completion_percent == null ? "—" : `${dash.data.average_completion_percent}%`} hint="Of open checklists" />
            <StatTile label="Overdue tasks" value={dash.data.overdue_tasks} hint={`In ${dash.data.records_with_overdue} checklists`} />
            <StatTile label="Completed (30 days)" value={dash.data.completed_last_30_days} />
          </div>
          <div className="grid gap-6 lg:grid-cols-2">
            <BarChartCard title="Open checklists by department" data={dash.data.by_department.map((d) => ({ label: d.department, count: d.open }))} valueLabel="Open checklists" exportName={`${kind}-by-department`} />
            <BarChartCard
              title="Overdue tasks by category"
              data={dash.data.overdue_by_category.map((d) => ({ label: CATEGORY_LABELS[d.category as TaskCategory] ?? "Uncategorised", count: d.overdue }))}
              valueLabel="Overdue tasks"
              exportName={`${kind}-overdue-by-category`}
            />
          </div>
        </div>
      )}
      <Card
        title="Overdue tasks"
        className="mt-6 overflow-hidden [&>div]:p-0"
        actions={
          <Button variant="secondary" onClick={() => templatesApi.overdueCsv(kind).catch((e) => toast(errorMessage(e, "Export failed"), "error"))}>
            <Download className="size-4" aria-hidden="true" /> CSV
          </Button>
        }
      >
        {overdue.isLoading ? (
          <TableSkeleton />
        ) : !overdue.data?.items.length ? (
          <EmptyState title="Nothing overdue" />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-sm">
                <thead className="bg-slate-50">
                  <tr>
                    <th scope="col" className={tableHeader}>Task</th>
                    <th scope="col" className={tableHeader}>Employee</th>
                    <th scope="col" className={tableHeader}>Owner</th>
                    <th scope="col" className={tableHeader}>Due</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {overdue.data.items.map((t) => (
                    <tr key={t.task_id}>
                      <td className="px-4 py-3">
                        <Link to={`/${kind}/${t.record_id}`} className="font-medium text-slate-900 hover:text-brand-800">{t.title}</Link>
                        {t.category && <p className="text-xs text-slate-500">{CATEGORY_LABELS[t.category as TaskCategory]}</p>}
                      </td>
                      <td className="px-4 py-3">{t.employee.full_name}<p className="text-xs text-slate-500">{t.department}</p></td>
                      <td className="px-4 py-3 text-slate-600">{t.assignee ?? "No owner"}</td>
                      <td className="px-4 py-3">
                        <span className="flex items-center gap-1 text-xs font-medium text-warning"><AlertTriangle className="size-3.5" aria-hidden="true" />{t.days_overdue} days</span>
                        <span className="text-xs text-slate-500">{formatDate(t.due_date)}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pages={overdue.data.pages} total={overdue.data.total} pageSize={25} onPageChange={setPage} />
          </>
        )}
      </Card>
    </>
  );
}


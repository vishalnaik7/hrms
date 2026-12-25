import clsx from "clsx";
import { useState, type FormEvent } from "react";

import { ConfirmDialog } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { errorMessage, OrgStatusBadge, OrgTabs } from "@/features/admin/components";
import { useDepartmentActions, useDepartmentLevel } from "@/features/admin/hooks";
import { useOrgReference } from "@/features/employees/hooks";
import { ManagerPicker } from "@/features/employees/ManagerPicker";
import type { Department, EmployeeRef } from "@/types/api";

type Editing = { mode: "create"; parentId: string | null } | { mode: "edit"; department: Department };

export function DepartmentsPage() {
  const roots = useDepartmentLevel(null);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [message, setMessage] = useState<{ tone: "red" | "green"; text: string } | null>(null);

  return (
    <>
      <PageHeader
        title="Organisation"
        description="Departments can be nested. Deactivate a department once its employees, sub-departments and teams have moved."
        actions={<Button onClick={() => setEditing({ mode: "create", parentId: null })}>Add department</Button>}
      />
      <OrgTabs />
      {message && (
        <div className="mb-4">
          <Alert tone={message.tone}>{message.text}</Alert>
        </div>
      )}
      <Card className="overflow-hidden [&>div]:p-0">
        {roots.isLoading ? (
          <LoadingState />
        ) : roots.error ? (
          <div className="p-4">
            <ErrorState error={roots.error} onRetry={() => roots.refetch()} />
          </div>
        ) : !roots.data?.length ? (
          <EmptyState title="No departments yet" description="Add your first department to start structuring the organisation." />
        ) : (
          <ul role="tree" aria-label="Departments" className="divide-y divide-slate-100">
            {roots.data.map((d) => (
              <DepartmentNode key={d.id} department={d} depth={0} onEdit={setEditing} onMessage={setMessage} />
            ))}
          </ul>
        )}
      </Card>
      {editing && (
        <DepartmentDialog
          editing={editing}
          onClose={() => setEditing(null)}
          onSaved={(text) => {
            setEditing(null);
            setMessage({ tone: "green", text });
          }}
        />
      )}
    </>
  );
}

function DepartmentNode({
  department: d,
  depth,
  onEdit,
  onMessage,
}: {
  department: Department;
  depth: number;
  onEdit: (e: Editing) => void;
  onMessage: (m: { tone: "red" | "green"; text: string }) => void;
}) {
  const [open, setOpen] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const children = useDepartmentLevel(d.id, open && d.child_count > 0);
  const { update } = useDepartmentActions();

  const toggleStatus = async () => {
    const next = d.status === "active" ? "inactive" : "active";
    setConfirming(false);
    try {
      await update.mutateAsync({ id: d.id, status: next });
      onMessage({ tone: "green", text: `${d.name} ${next === "inactive" ? "deactivated" : "reactivated"}.` });
    } catch (e) {
      onMessage({ tone: "red", text: errorMessage(e, "The department could not be updated") });
    }
  };

  return (
    <li role="treeitem" aria-expanded={d.child_count ? open : undefined} aria-selected={false}>
      <div className="flex flex-wrap items-center gap-3 px-4 py-3" style={{ paddingLeft: `${1 + depth * 1.5}rem` }}>
        <button
          type="button"
          className={clsx("grid size-6 place-items-center rounded text-slate-500 hover:bg-slate-100", !d.child_count && "invisible")}
          aria-label={`${open ? "Collapse" : "Expand"} ${d.name}`}
          onClick={() => setOpen((o) => !o)}
        >
          <span aria-hidden="true">{open ? "▾" : "▸"}</span>
        </button>
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-2 text-sm font-medium text-slate-900">
            {d.name} <span className="font-mono text-xs text-slate-400">{d.code}</span>
            {d.status !== "active" && <OrgStatusBadge status={d.status} />}
          </p>
          <p className="text-xs text-slate-500">
            {d.employee_count} employee(s){d.child_count ? ` · ${d.child_count} sub-department(s)` : ""}
            {d.head ? ` · Head: ${d.head.full_name}` : ""}
          </p>
        </div>
        <div className="flex gap-1">
          {d.status === "active" && (
            <Button variant="ghost" onClick={() => onEdit({ mode: "create", parentId: d.id })}>
              Add sub-department
            </Button>
          )}
          <Button variant="ghost" onClick={() => onEdit({ mode: "edit", department: d })}>
            Edit
          </Button>
          <Button variant="ghost" disabled={update.isPending} onClick={() => (d.status === "active" ? setConfirming(true) : void toggleStatus())}>
            {d.status === "active" ? "Deactivate" : "Reactivate"}
          </Button>
        </div>
      </div>
      {confirming && (
        <ConfirmDialog title={`Deactivate ${d.name}?`} confirmLabel="Deactivate" busy={update.isPending} onCancel={() => setConfirming(false)} onConfirm={() => void toggleStatus()}>
          It can no longer receive new employees or teams. Nothing is deleted.
        </ConfirmDialog>
      )}
      {open && d.child_count > 0 && (
        <ul role="group" className="divide-y divide-slate-100 border-t border-slate-100 bg-slate-50/40">
          {children.isLoading ? (
            <li className="px-4 py-3 text-sm text-slate-500" style={{ paddingLeft: `${3 + depth * 1.5}rem` }}>
              Loading…
            </li>
          ) : (
            (children.data ?? []).map((c) => <DepartmentNode key={c.id} department={c} depth={depth + 1} onEdit={onEdit} onMessage={onMessage} />)
          )}
        </ul>
      )}
    </li>
  );
}

function DepartmentDialog({ editing, onClose, onSaved }: { editing: Editing; onClose: () => void; onSaved: (message: string) => void }) {
  const ref = useOrgReference();
  const { create, update } = useDepartmentActions();
  const current = editing.mode === "edit" ? editing.department : null;
  const [name, setName] = useState(current?.name ?? "");
  const [code, setCode] = useState(current?.code ?? "");
  const [description, setDescription] = useState(current?.description ?? "");
  const [parentId, setParentId] = useState(current ? (current.parent_department_id ?? "") : (editing.mode === "create" ? editing.parentId ?? "" : ""));
  const [head, setHead] = useState<EmployeeRef | null>(current?.head ?? null);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const body = {
      name: name.trim(),
      code: code.trim(),
      description: description.trim() || null,
      parent_department_id: parentId || null,
      head_employee_id: head?.id ?? null,
    };
    try {
      if (current) {
        await update.mutateAsync({ id: current.id, ...body });
        onSaved(`${body.name} saved.`);
      } else {
        await create.mutateAsync(body);
        onSaved(`${body.name} created.`);
      }
    } catch (err) {
      setError(errorMessage(err, "The department could not be saved"));
    }
  };

  // The server refuses cycles; the list just hides the department itself.
  const parents = ref.activeDepartments.filter((d) => d.id !== current?.id);

  return (
    <Dialog title={current ? `Edit ${current.name}` : "Add department"} onClose={onClose} wide>
      <form onSubmit={submit} className="space-y-4">
        {error && <Alert>{error}</Alert>}
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" htmlFor="dept-name" required>
            <Input id="dept-name" required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="Code" htmlFor="dept-code" hint="Letters, digits, - and _" required>
            <Input id="dept-code" required maxLength={20} pattern="[A-Za-z0-9_\-]+" value={code} onChange={(e) => setCode(e.target.value)} />
          </Field>
          <Field label="Parent department" htmlFor="dept-parent">
            <Select id="dept-parent" value={parentId} onChange={(e) => setParentId(e.target.value)}>
              <option value="">None (top level)</option>
              {parents.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Department head" htmlFor="dept-head">
            <ManagerPicker id="dept-head" value={head} onChange={setHead} />
          </Field>
        </div>
        <Field label="Description" htmlFor="dept-description">
          <Textarea id="dept-description" rows={3} maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <div className="flex justify-end gap-3">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={create.isPending || update.isPending}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

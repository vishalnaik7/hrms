import { useQuery } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { ApiError } from "@/api/client";
import { roleMembersApi } from "@/api/strength";
import { Alert, Badge, Button, Card, ErrorState, Field, Input, LoadingState, PageHeader, Textarea } from "@/components/ui";
import { errorMessage, OrgStatusBadge } from "@/features/admin/components";
import { usePermissionCatalogue, useRole, useRoleActions } from "@/features/admin/hooks";
import { useAuth } from "@/features/auth/AuthProvider";
import { NotFoundPage } from "@/pages/StatusPages";
import type { PermissionModule, RoleDetail } from "@/types/api";
import { Perm } from "@/utils/permissions";

/** Create (``/admin/roles/new``), view or edit (``/admin/roles/:id``) a role. */
export function RoleEditorPage() {
  const { id } = useParams();
  const roleId = id && id !== "new" ? Number(id) : null;
  const role = useRole(roleId);
  const catalogue = usePermissionCatalogue();

  if (role.isLoading || catalogue.isLoading) return <LoadingState />;
  if (role.error instanceof ApiError && role.error.status === 404) return <NotFoundPage />;
  if (role.error || catalogue.error || !catalogue.data)
    return <ErrorState error={role.error ?? catalogue.error} onRetry={() => void Promise.all([role.refetch(), catalogue.refetch()])} />;
  return <RoleEditor key={role.data?.updated_at ?? "new"} role={role.data ?? null} modules={catalogue.data} />;
}

export function PermissionMatrix({
  modules,
  selected,
  held,
  readOnly,
  onToggle,
}: {
  modules: PermissionModule[];
  selected: Set<string>;
  held: Set<string>;
  readOnly: boolean;
  onToggle: (codes: string[], on: boolean) => void;
}) {
  return (
    <div className="space-y-5">
      {modules.map((m) => {
        const grantable = m.permissions.filter((p) => held.has(p.code)).map((p) => p.code);
        const allOn = grantable.length > 0 && grantable.every((c) => selected.has(c));
        return (
          <fieldset key={m.module} className="rounded-lg ring-1 ring-slate-200">
            <legend className="sr-only">{m.label}</legend>
            <div className="flex items-center justify-between border-b border-slate-100 bg-slate-50 px-4 py-2">
              <span className="text-sm font-semibold text-slate-800" aria-hidden="true">
                {m.label}
              </span>
              {!readOnly && grantable.length > 0 && (
                <button type="button" className="text-xs font-medium text-brand-700 hover:underline" onClick={() => onToggle(grantable, !allOn)}>
                  {allOn ? "Clear all" : "Select all"}
                </button>
              )}
            </div>
            <ul className="divide-y divide-slate-100">
              {m.permissions.map((p) => {
                const canGrant = held.has(p.code);
                return (
                  <li key={p.code} className="flex items-start gap-3 px-4 py-2.5">
                    <input
                      id={`perm-${p.code}`}
                      type="checkbox"
                      className="mt-0.5 size-4 rounded border-slate-300 text-brand-700"
                      checked={selected.has(p.code)}
                      disabled={readOnly || !canGrant}
                      onChange={(e) => onToggle([p.code], e.target.checked)}
                    />
                    <label htmlFor={`perm-${p.code}`} className="text-sm">
                      <span className="block text-slate-900">{p.description}</span>
                      <span className="font-mono text-xs text-slate-400">{p.code}</span>
                      {!readOnly && !canGrant && <span className="ml-2 text-xs text-amber-700">You do not hold this permission</span>}
                    </label>
                  </li>
                );
              })}
            </ul>
          </fieldset>
        );
      })}
    </div>
  );
}

function RoleEditor({ role, modules }: { role: RoleDetail | null; modules: PermissionModule[] }) {
  const { user, can } = useAuth();
  const navigate = useNavigate();
  const actions = useRoleActions();
  const held = useMemo(() => new Set(user?.permissions ?? []), [user]);
  const isNew = role === null;
  const editable = can(Perm.ROLES_MANAGE) && (isNew || role.can_edit);
  const [name, setName] = useState(role?.name ?? "");
  const [description, setDescription] = useState(role?.description ?? "");
  const [selected, setSelected] = useState(() => new Set(role?.permissions ?? []));
  const [cloneName, setCloneName] = useState(role ? `${role.name} (copy)` : "");
  const [message, setMessage] = useState<{ tone: "red" | "green"; text: string } | null>(null);

  const toggle = (codes: string[], on: boolean) =>
    setSelected((prev) => {
      const next = new Set(prev);
      for (const c of codes) {
        if (on) next.add(c);
        else next.delete(c);
      }
      return next;
    });

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setMessage(null);
    const body = { name: name.trim(), description: description.trim(), permissions: [...selected].sort() };
    if (body.name.length < 2) {
      setMessage({ tone: "red", text: "Give the role a name of at least 2 characters." });
      return;
    }
    try {
      if (isNew) {
        const created = await actions.create.mutateAsync(body);
        navigate(`/admin/roles/${created.id}`, { replace: true });
      } else {
        await actions.update.mutateAsync({ id: role.id, ...body });
        setMessage({ tone: "green", text: "Role saved. Users with this role get the new permissions on their next request." });
      }
    } catch (err) {
      setMessage({ tone: "red", text: errorMessage(err, "The role could not be saved") });
    }
  };

  const clone = async () => {
    if (!role) return;
    setMessage(null);
    try {
      const created = await actions.clone.mutateAsync({ id: role.id, name: cloneName.trim() });
      navigate(`/admin/roles/${created.id}`);
    } catch (err) {
      setMessage({ tone: "red", text: errorMessage(err, "The role could not be cloned") });
    }
  };

  const setStatus = async (status: "active" | "inactive") => {
    if (!role) return;
    if (status === "inactive" && !window.confirm(`Deactivate ${role.name}? It can no longer be assigned.`)) return;
    setMessage(null);
    try {
      await actions.setStatus.mutateAsync({ id: role.id, status });
      setMessage({ tone: "green", text: status === "inactive" ? "Role deactivated." : "Role reactivated." });
    } catch (err) {
      setMessage({ tone: "red", text: errorMessage(err, "The status could not be changed") });
    }
  };

  return (
    <>
      <PageHeader
        title={isNew ? "Create role" : role.name}
        description={
          isNew ? (
            "A custom role can include only permissions you hold yourself."
          ) : (
            <span className="flex flex-wrap items-center gap-2">
              {role.is_system ? <Badge>System role</Badge> : <Badge tone="indigo">Custom role</Badge>}
              <OrgStatusBadge status={role.status} />
              <span>
                {role.member_count} user(s) · {role.permission_count} permission(s)
              </span>
            </span>
          )
        }
        actions={
          <Link to="/admin/roles" className="text-sm font-medium text-brand-700 hover:underline">
            ← All roles
          </Link>
        }
      />
      {message && (
        <div className="mb-4">
          <Alert tone={message.tone}>{message.text}</Alert>
        </div>
      )}
      {!isNew && !editable && (
        <div className="mb-4">
          <Alert tone="green">
            {role.is_system
              ? "System roles cannot be changed. Clone this role to create an editable copy."
              : "You can view this role but not change it: it has permissions you do not hold, or you hold it yourself."}
          </Alert>
        </div>
      )}

      <form onSubmit={save} className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card title="Permissions">
            <PermissionMatrix modules={modules} selected={selected} held={held} readOnly={!editable} onToggle={toggle} />
          </Card>
        </div>
        <div className="space-y-6">
          <Card title="Details">
            <div className="space-y-4">
              <Field label="Name" htmlFor="role-name" required>
                <Input id="role-name" maxLength={80} value={name} disabled={!editable} onChange={(e) => setName(e.target.value)} />
              </Field>
              <Field label="Description" htmlFor="role-description">
                <Textarea
                  id="role-description"
                  rows={3}
                  maxLength={300}
                  value={description}
                  disabled={!editable}
                  onChange={(e) => setDescription(e.target.value)}
                />
              </Field>
              {editable && (
                <Button type="submit" loading={actions.create.isPending || actions.update.isPending}>
                  {isNew ? "Create role" : "Save changes"}
                </Button>
              )}
            </div>
          </Card>
          {!isNew && can(Perm.ROLES_MANAGE) && (
            <Card title="Clone">
              <div className="space-y-3">
                <Field label="Name of the copy" htmlFor="clone-name">
                  <Input id="clone-name" maxLength={80} value={cloneName} onChange={(e) => setCloneName(e.target.value)} />
                </Field>
                <Button variant="secondary" loading={actions.clone.isPending} disabled={cloneName.trim().length < 2} onClick={clone}>
                  Clone role
                </Button>
              </div>
            </Card>
          )}
          {!isNew && editable && (
            <Card title="Status">
              {role.status === "active" ? (
                <Button variant="danger" loading={actions.setStatus.isPending} onClick={() => setStatus("inactive")}>
                  Deactivate role
                </Button>
              ) : (
                <Button loading={actions.setStatus.isPending} onClick={() => setStatus("active")}>
                  Reactivate role
                </Button>
              )}
              <p className="mt-2 text-xs text-slate-500">A role can be deactivated only when no user or pending invitation uses it.</p>
            </Card>
          )}
          {!isNew && can(Perm.USERS_READ) && <RoleMembers roleId={role.id} />}
        </div>
      </form>
    </>
  );
}

/** Who holds this role (active and invited). */
function RoleMembers({ roleId }: { roleId: number }) {
  const [page, setPage] = useState(1);
  const members = useQuery({ queryKey: ["roles", roleId, "members", page], queryFn: () => roleMembersApi.list(roleId, page) });
  return (
    <Card title={`Members${members.data ? ` (${members.data.total})` : ""}`}>
      {members.isLoading ? (
        <LoadingState />
      ) : !members.data?.items.length ? (
        <p className="text-sm text-slate-500">Nobody holds this role.</p>
      ) : (
        <ul className="divide-y divide-slate-100 text-sm">
          {members.data.items.map((m) => (
            <li key={m.user_id} className="py-2">
              <Link to={`/admin/users/${m.user_id}`} className="font-medium text-brand-700 hover:underline">{m.full_name}</Link>
              {m.status === "invited" && <span className="ml-2"><Badge tone="amber">Invited</Badge></span>}
              <span className="block text-xs text-slate-500">{m.email}{m.employee_code && ` · ${m.employee_code}`}</span>
            </li>
          ))}
        </ul>
      )}
      {members.data && members.data.pages > 1 && (
        <div className="mt-3 flex justify-between">
          <Button variant="ghost" disabled={page === 1} onClick={() => setPage((p) => p - 1)}>Previous</Button>
          <Button variant="ghost" disabled={page >= members.data.pages} onClick={() => setPage((p) => p + 1)}>Next</Button>
        </div>
      )}
    </Card>
  );
}

import clsx from "clsx";
import { useState, type FormEvent } from "react";
import { Link } from "react-router";

import { Dialog } from "@/components/subscription";
import { Alert, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { errorMessage, OrgStatusBadge, OrgTabs } from "@/features/admin/components";
import { useTeamActions, useTeamMembers, useTeams } from "@/features/admin/hooks";
import { useOrgReference } from "@/features/employees/hooks";
import { ManagerPicker } from "@/features/employees/ManagerPicker";
import type { EmployeeRef, Team } from "@/types/api";
import { formatDate } from "@/utils/format";

export function TeamsPage() {
  const teams = useTeams();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [editing, setEditing] = useState<Team | "new" | null>(null);
  const [message, setMessage] = useState<{ tone: "red" | "green"; text: string } | null>(null);
  const selected = teams.data?.find((t) => t.id === selectedId) ?? null;

  return (
    <>
      <PageHeader
        title="Organisation"
        description="Cross-functional or departmental teams. Leaving a team keeps the membership in history."
        actions={<Button onClick={() => setEditing("new")}>Add team</Button>}
      />
      <OrgTabs />
      {message && (
        <div className="mb-4">
          <Alert tone={message.tone}>{message.text}</Alert>
        </div>
      )}
      <div className="grid gap-6 lg:grid-cols-5">
        <Card className="overflow-hidden lg:col-span-2 [&>div]:p-0">
          {teams.isLoading ? (
            <LoadingState />
          ) : teams.error ? (
            <div className="p-4">
              <ErrorState error={teams.error} onRetry={() => teams.refetch()} />
            </div>
          ) : !teams.data?.length ? (
            <EmptyState title="No teams yet" />
          ) : (
            <ul className="divide-y divide-slate-100">
              {teams.data.map((t) => (
                <li key={t.id}>
                  <button
                    type="button"
                    aria-current={t.id === selectedId}
                    className={clsx("block w-full px-4 py-3 text-left hover:bg-slate-50", t.id === selectedId && "bg-brand-50")}
                    onClick={() => setSelectedId(t.id)}
                  >
                    <span className="flex items-center gap-2 text-sm font-medium text-slate-900">
                      {t.name} {t.status !== "active" && <OrgStatusBadge status={t.status} />}
                    </span>
                    <span className="text-xs text-slate-500">
                      {t.member_count} member(s){t.department ? ` · ${t.department.name}` : ""}
                      {t.lead ? ` · Lead: ${t.lead.full_name}` : ""}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <div className="lg:col-span-3">
          {selected ? (
            <TeamPanel team={selected} onEdit={() => setEditing(selected)} onMessage={setMessage} />
          ) : (
            <Card>
              <p className="text-sm text-slate-500">Select a team to see and manage its members.</p>
            </Card>
          )}
        </div>
      </div>
      {editing && (
        <TeamDialog
          team={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={(team, text) => {
            setEditing(null);
            setSelectedId(team.id);
            setMessage({ tone: "green", text });
          }}
        />
      )}
    </>
  );
}

function TeamPanel({ team, onEdit, onMessage }: { team: Team; onEdit: () => void; onMessage: (m: { tone: "red" | "green"; text: string }) => void }) {
  const members = useTeamMembers(team.id);
  const { addMembers, removeMember, update } = useTeamActions();
  const [adding, setAdding] = useState<EmployeeRef | null>(null);

  const run = async (fn: () => Promise<unknown>, success: string) => {
    try {
      await fn();
      onMessage({ tone: "green", text: success });
    } catch (e) {
      onMessage({ tone: "red", text: errorMessage(e, "The team could not be updated") });
    }
  };

  return (
    <Card
      title={team.name}
      actions={
        <>
          <Button variant="ghost" onClick={onEdit}>
            Edit
          </Button>
          <Button
            variant="ghost"
            disabled={update.isPending}
            onClick={() =>
              run(
                () => update.mutateAsync({ id: team.id, status: team.status === "active" ? "inactive" : "active" }),
                team.status === "active" ? `${team.name} deactivated.` : `${team.name} reactivated.`,
              )
            }
          >
            {team.status === "active" ? "Deactivate" : "Reactivate"}
          </Button>
        </>
      }
    >
      {team.description && <p className="mb-4 text-sm text-slate-600">{team.description}</p>}
      {team.status === "active" && (
        <div className="mb-4 flex flex-wrap items-end gap-2">
          <Field label="Add member" htmlFor="team-add-member" className="min-w-0 flex-1">
            <ManagerPicker id="team-add-member" value={adding} onChange={setAdding} />
          </Field>
          <Button
            disabled={!adding}
            loading={addMembers.isPending}
            onClick={() =>
              adding &&
              run(async () => {
                await addMembers.mutateAsync({ id: team.id, ids: [adding.id] });
                setAdding(null);
              }, `${adding.full_name} added to ${team.name}.`)
            }
          >
            Add
          </Button>
        </div>
      )}
      {members.isLoading ? (
        <LoadingState />
      ) : !members.data?.length ? (
        <p className="text-sm text-slate-500">No members yet.</p>
      ) : (
        <ul className="divide-y divide-slate-100 text-sm">
          {members.data.map((m) => (
            <li key={m.employee.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
              <div>
                <Link to={`/employees/${m.employee.id}`} className="font-medium text-slate-900 hover:text-brand-800">
                  {m.employee.full_name}
                </Link>
                <p className="text-xs text-slate-500">
                  {m.designation ?? m.employee.employee_code} · since {formatDate(m.joined_at)}
                  {team.lead?.id === m.employee.id && " · Team lead"}
                </p>
              </div>
              <Button
                variant="ghost"
                disabled={removeMember.isPending}
                onClick={() =>
                  window.confirm(`Remove ${m.employee.full_name} from ${team.name}?`) &&
                  run(() => removeMember.mutateAsync({ id: team.id, employeeId: m.employee.id }), `${m.employee.full_name} removed.`)
                }
              >
                Remove
              </Button>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function TeamDialog({ team, onClose, onSaved }: { team: Team | null; onClose: () => void; onSaved: (team: Team, message: string) => void }) {
  const ref = useOrgReference();
  const { create, update } = useTeamActions();
  const [name, setName] = useState(team?.name ?? "");
  const [description, setDescription] = useState(team?.description ?? "");
  const [departmentId, setDepartmentId] = useState(team?.department?.id ?? "");
  const [lead, setLead] = useState<EmployeeRef | null>(team?.lead ?? null);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const body = {
      name: name.trim(),
      description: description.trim() || null,
      department_id: departmentId || null,
      lead_employee_id: lead?.id ?? null,
    };
    try {
      const saved = team ? await update.mutateAsync({ id: team.id, ...body }) : await create.mutateAsync(body);
      onSaved(saved, `${saved.name} saved.`);
    } catch (err) {
      setError(errorMessage(err, "The team could not be saved"));
    }
  };

  return (
    <Dialog title={team ? `Edit ${team.name}` : "Add team"} onClose={onClose} wide>
      <form onSubmit={submit} className="space-y-4">
        {error && <Alert>{error}</Alert>}
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" htmlFor="team-name" required>
            <Input id="team-name" required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="Department" htmlFor="team-dept">
            <Select id="team-dept" value={departmentId} onChange={(e) => setDepartmentId(e.target.value)}>
              <option value="">None</option>
              {ref.activeDepartments.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Team lead" htmlFor="team-lead" hint="The lead is added as a member" className="sm:col-span-2">
            <ManagerPicker id="team-lead" value={lead} onChange={setLead} />
          </Field>
        </div>
        <Field label="Description" htmlFor="team-description">
          <Textarea id="team-description" rows={3} maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)} />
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

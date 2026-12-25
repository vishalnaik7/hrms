import { useState } from "react";
import { Link, useParams } from "react-router";

import { ApiError } from "@/api/client";
import { Alert, Button, Card, ErrorState, Field, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { AccountStatusBadge, errorMessage } from "@/features/admin/components";
import { useAssignableRoles, useInvitationActions, useUser, useUserActions } from "@/features/admin/hooks";
import { useAuth } from "@/features/auth/AuthProvider";
import { NotFoundPage } from "@/pages/StatusPages";
import type { UserDetail } from "@/types/api";
import { formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const ACTION_LABELS: Record<string, string> = {
  "user.invited": "Invited",
  "user.invitation_resent": "Invitation resent",
  "user.invitation_revoked": "Invitation revoked",
  "user.invitation_accepted": "Accepted the invitation",
  "user.role_changed": "Role changed",
  "user.deactivated": "Deactivated",
  "user.reactivated": "Reactivated",
  "user.unlocked": "Unlocked",
  "user.locked": "Locked after failed sign-ins",
  "auth.login": "Signed in",
  "auth.login_failed": "Failed sign-in",
};

export function UserDetailPage() {
  const { id = "" } = useParams();
  const user = useUser(id);
  if (user.isLoading) return <LoadingState />;
  if (user.error instanceof ApiError && user.error.status === 404) return <NotFoundPage />;
  if (user.error || !user.data) return <ErrorState error={user.error} onRetry={() => user.refetch()} />;
  return <UserDetailView user={user.data} />;
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-3 gap-4 py-2.5 text-sm">
      <dt className="text-slate-500">{label}</dt>
      <dd className="col-span-2 text-slate-900 [overflow-wrap:anywhere]">{children ?? "—"}</dd>
    </div>
  );
}

function UserDetailView({ user }: { user: UserDetail }) {
  const { user: me, can } = useAuth();
  const tz = me?.tenant?.timezone;
  const actions = useUserActions();
  const invitations = useInvitationActions();
  const roles = useAssignableRoles(user.can_manage && can(Perm.USERS_UPDATE));
  const [roleId, setRoleId] = useState(String(user.role.id));
  const [reason, setReason] = useState("");
  const [message, setMessage] = useState<{ tone: "red" | "green"; text: string } | null>(null);

  const run = async (fn: () => Promise<unknown>, success: string) => {
    setMessage(null);
    try {
      await fn();
      setMessage({ tone: "green", text: success });
    } catch (e) {
      setMessage({ tone: "red", text: errorMessage(e, "The change could not be saved") });
    }
  };

  const busy =
    actions.changeRole.isPending || actions.deactivate.isPending || actions.reactivate.isPending || actions.unlock.isPending;
  const manage = user.can_manage;
  const pendingInvitation = user.invitation && (user.invitation.status === "pending" || user.invitation.status === "expired");

  return (
    <>
      <PageHeader
        title={user.employee?.full_name ?? user.full_name}
        description={
          <span className="flex flex-wrap items-center gap-2">
            {user.email} <AccountStatusBadge status={user.status} />
          </span>
        }
        actions={
          <Link to="/admin/users" className="text-sm font-medium text-brand-700 hover:underline">
            ← All users
          </Link>
        }
      />
      {message && (
        <div className="mb-4">
          <Alert tone={message.tone}>{message.text}</Alert>
        </div>
      )}
      {!manage && (
        <div className="mb-4">
          <Alert tone="green">
            {user.id === me?.id
              ? "This is your own account. Another administrator must change your role or status."
              : "You can view this user, but their role has permissions you do not hold, so you cannot change it."}
          </Alert>
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card title="Account">
            <dl className="divide-y divide-slate-100">
              <Row label="Role">
                {user.role.name}
                {!user.role.is_system && " (custom role)"}
              </Row>
              <Row label="Employee">
                {user.employee ? (
                  <Link to={`/employees/${user.employee.id}`} className="text-brand-700 hover:underline">
                    {user.employee.full_name} · {user.employee.employee_code}
                  </Link>
                ) : (
                  "Not linked to an employee record"
                )}
              </Row>
              <Row label="Department">{user.department?.name}</Row>
              <Row label="Location">{user.location?.name}</Row>
              <Row label="Designation">{user.designation}</Row>
              <Row label="Teams">{user.teams.length ? user.teams.map((t) => t.name).join(", ") : null}</Row>
              <Row label="E-mail verified">{user.email_verified ? "Yes" : "No"}</Row>
              <Row label="Last sign-in">{user.last_login_at ? formatDateTime(user.last_login_at, tz) : "Never"}</Row>
              {user.locked_until && <Row label="Locked until">{formatDateTime(user.locked_until, tz)}</Row>}
              {user.deactivated_at && <Row label="Deactivated">{formatDateTime(user.deactivated_at, tz)}</Row>}
              {user.invitation && (
                <Row label="Invitation">
                  {user.invitation.status}, sent {user.invitation.send_count} time(s), expires {formatDateTime(user.invitation.expires_at, tz)}
                </Row>
              )}
            </dl>
          </Card>

          <Card title="Recent activity">
            {user.activity.length ? (
              <ol className="divide-y divide-slate-100 text-sm">
                {user.activity.map((a, i) => (
                  <li key={i} className="flex flex-wrap justify-between gap-2 py-2.5">
                    <span>
                      {ACTION_LABELS[a.action] ?? a.action}
                      {a.actor && <span className="text-slate-500"> · by {a.actor}</span>}
                    </span>
                    <time className="text-slate-500">{formatDateTime(a.created_at, tz)}</time>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="text-sm text-slate-500">No recorded activity yet.</p>
            )}
          </Card>
        </div>

        {manage && (
          <div className="space-y-6">
            {can(Perm.USERS_UPDATE) && user.status !== "deactivated" && (
              <Card title="Role">
                <div className="space-y-3">
                  <Field label="Assign role" htmlFor="role-select" hint="Only roles whose permissions you hold are listed.">
                    <Select id="role-select" value={roleId} onChange={(e) => setRoleId(e.target.value)} disabled={roles.isLoading}>
                      {!roles.data?.some((r) => r.id === user.role.id) && <option value={user.role.id}>{user.role.name}</option>}
                      {(roles.data ?? []).map((r) => (
                        <option key={r.id} value={r.id}>
                          {r.name}
                        </option>
                      ))}
                    </Select>
                  </Field>
                  <Button
                    disabled={busy || Number(roleId) === user.role.id}
                    loading={actions.changeRole.isPending}
                    onClick={() =>
                      window.confirm("Change this user's role? Their sessions in this company will be signed out.") &&
                      run(() => actions.changeRole.mutateAsync({ id: user.id, roleId: Number(roleId) }), "Role changed.")
                    }
                  >
                    Save role
                  </Button>
                </div>
              </Card>
            )}

            {pendingInvitation && can(Perm.USERS_INVITE) && user.invitation && (
              <Card title="Invitation">
                <div className="flex flex-wrap gap-2">
                  <Button
                    variant="secondary"
                    loading={invitations.resend.isPending}
                    onClick={() => run(() => invitations.resend.mutateAsync(user.invitation!.id), "A new invitation link was sent.")}
                  >
                    Resend invitation
                  </Button>
                  {user.invitation.status === "pending" && (
                    <Button
                      variant="danger"
                      loading={invitations.revoke.isPending}
                      onClick={() =>
                        window.confirm("Revoke this invitation? The link stops working.") &&
                        run(() => invitations.revoke.mutateAsync(user.invitation!.id), "Invitation revoked.")
                      }
                    >
                      Revoke
                    </Button>
                  )}
                </div>
              </Card>
            )}

            {can(Perm.USERS_DEACTIVATE) && (
              <Card title="Access">
                <div className="space-y-3">
                  {user.status === "locked" && (
                    <Button
                      variant="secondary"
                      loading={actions.unlock.isPending}
                      onClick={() => run(() => actions.unlock.mutateAsync(user.id), "Account unlocked.")}
                    >
                      Unlock account
                    </Button>
                  )}
                  {user.status === "deactivated" ? (
                    <Button
                      loading={actions.reactivate.isPending}
                      onClick={() => run(() => actions.reactivate.mutateAsync(user.id), "User reactivated.")}
                    >
                      Reactivate
                    </Button>
                  ) : (
                    <>
                      <Field label="Reason (optional)" htmlFor="deactivate-reason" hint="Recorded in the audit log.">
                        <Input id="deactivate-reason" maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />
                      </Field>
                      <Button
                        variant="danger"
                        loading={actions.deactivate.isPending}
                        onClick={() =>
                          window.confirm(`Deactivate ${user.email}? They lose access to this company immediately.`) &&
                          run(() => actions.deactivate.mutateAsync({ id: user.id, reason }), "User deactivated and signed out.")
                        }
                      >
                        Deactivate
                      </Button>
                    </>
                  )}
                </div>
              </Card>
            )}
          </div>
        )}
      </div>
    </>
  );
}

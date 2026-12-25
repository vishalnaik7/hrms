import clsx from "clsx";
import { useState } from "react";

import { Pagination } from "@/components/Pagination";
import { Alert, Button, Card, EmptyState, ErrorState, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { AccessTabs, errorMessage, InvitationStatusBadge, tableHeader } from "@/features/admin/components";
import { useInvitationActions, useInvitations } from "@/features/admin/hooks";
import { InviteUserDialog } from "@/features/admin/InviteUserDialog";
import { useAuth } from "@/features/auth/AuthProvider";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import type { Invitation, InvitationStatus } from "@/types/api";
import { formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const PAGE_SIZE = 25;

export function InvitationsPage() {
  const { user: me, can } = useAuth();
  const [status, setStatus] = useState<InvitationStatus | "">("pending");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [inviting, setInviting] = useState(false);
  const [message, setMessage] = useState<{ tone: "red" | "green"; text: string } | null>(null);
  const q = useDebouncedValue(search.trim(), 300);
  const invitations = useInvitations({ status: status || undefined, q: q || undefined, page, page_size: PAGE_SIZE });
  const { resend, revoke } = useInvitationActions();
  const canInvite = can(Perm.USERS_INVITE);
  const tz = me?.tenant?.timezone;

  const act = async (inv: Invitation, action: "resend" | "revoke") => {
    if (action === "revoke" && !window.confirm(`Revoke the invitation for ${inv.email}? The link stops working.`)) return;
    setMessage(null);
    try {
      await (action === "resend" ? resend : revoke).mutateAsync(inv.id);
      setMessage({ tone: "green", text: action === "resend" ? `A new link was sent to ${inv.email}.` : `Invitation for ${inv.email} revoked.` });
    } catch (e) {
      setMessage({ tone: "red", text: errorMessage(e, "Could not update the invitation") });
    }
  };

  return (
    <>
      <PageHeader
        title="Users & access"
        description="Invitations expire after 72 hours. Resending sends a new link and disables the previous one."
        actions={canInvite && <Button onClick={() => setInviting(true)}>Invite user</Button>}
      />
      <AccessTabs />
      {message && (
        <div className="mb-4">
          <Alert tone={message.tone}>{message.text}</Alert>
        </div>
      )}
      <Card className="overflow-hidden [&>div]:p-0">
        <div className="grid gap-3 border-b border-slate-100 p-4 sm:grid-cols-[1fr_12rem]">
          <Input
            type="search"
            aria-label="Search invitations"
            placeholder="Search by e-mail"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
          />
          <Select
            aria-label="Filter by status"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value as InvitationStatus | "");
              setPage(1);
            }}
          >
            <option value="">Any status</option>
            <option value="pending">Pending</option>
            <option value="accepted">Accepted</option>
            <option value="expired">Expired</option>
            <option value="revoked">Revoked</option>
          </Select>
        </div>
        {invitations.isLoading ? (
          <LoadingState />
        ) : invitations.error ? (
          <div className="p-4">
            <ErrorState error={invitations.error} onRetry={() => invitations.refetch()} />
          </div>
        ) : !invitations.data?.items.length ? (
          <EmptyState title="No invitations" description="Invite colleagues individually or with a bulk import." />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className={clsx("min-w-full divide-y divide-slate-200 text-sm", invitations.isFetching && "opacity-60")}>
                <thead className="bg-slate-50">
                  <tr>
                    <th scope="col" className={tableHeader}>E-mail</th>
                    <th scope="col" className={tableHeader}>Role</th>
                    <th scope="col" className={tableHeader}>Status</th>
                    <th scope="col" className={clsx(tableHeader, "hidden md:table-cell")}>Sent</th>
                    <th scope="col" className={clsx(tableHeader, "hidden md:table-cell")}>Expires</th>
                    <th scope="col" className={tableHeader}>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {invitations.data.items.map((inv) => (
                    <tr key={inv.id}>
                      <td className="px-4 py-3">
                        <span className="font-medium text-slate-900 [overflow-wrap:anywhere]">{inv.email}</span>
                        {inv.employee && <p className="text-xs text-slate-500">{inv.employee.full_name}</p>}
                        {inv.invited_by && <p className="text-xs text-slate-400">by {inv.invited_by}</p>}
                      </td>
                      <td className="px-4 py-3">{inv.role.name}</td>
                      <td className="px-4 py-3">
                        <InvitationStatusBadge status={inv.status} />
                      </td>
                      <td className="hidden px-4 py-3 text-slate-600 md:table-cell">
                        {formatDateTime(inv.last_sent_at, tz)}
                        {inv.send_count > 1 && <span className="text-xs text-slate-400"> ({inv.send_count}×)</span>}
                      </td>
                      <td className="hidden px-4 py-3 text-slate-600 md:table-cell">{formatDateTime(inv.expires_at, tz)}</td>
                      <td className="px-4 py-3 text-right">
                        {canInvite && inv.can_manage && (inv.status === "pending" || inv.status === "expired") && (
                          <div className="flex justify-end gap-2">
                            <Button variant="secondary" disabled={resend.isPending} onClick={() => act(inv, "resend")}>
                              Resend
                            </Button>
                            {inv.status === "pending" && (
                              <Button variant="ghost" disabled={revoke.isPending} onClick={() => act(inv, "revoke")}>
                                Revoke
                              </Button>
                            )}
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination
              page={page}
              pages={invitations.data.pages}
              total={invitations.data.total}
              pageSize={PAGE_SIZE}
              onPageChange={setPage}
            />
          </>
        )}
      </Card>
      {inviting && <InviteUserDialog onClose={() => setInviting(false)} />}
    </>
  );
}

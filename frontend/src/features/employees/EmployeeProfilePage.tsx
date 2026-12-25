import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { ApiError } from "@/api/client";
import { Alert, Button, ErrorState, LoadingState, buttonClass } from "@/components/ui";
import { ConfirmDialog } from "@/components/feedback";
import { useAuth } from "@/features/auth/AuthProvider";
import { InviteUserDialog } from "@/features/admin/InviteUserDialog";
import { EmployeeDetails, EmployeeHeader } from "@/features/employees/EmployeeDetails";
import { useArchiveEmployee, useEmployee } from "@/features/employees/hooks";
import { ProfileTabs } from "@/features/hr/ProfileTabs";
import { NotFoundPage } from "@/pages/StatusPages";
import { Perm } from "@/utils/permissions";

export function EmployeeProfilePage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const { can, user } = useAuth();
  const { data: employee, isLoading, error, refetch } = useEmployee(id);
  const archive = useArchiveEmployee();
  const [showLoginDialog, setShowLoginDialog] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [confirmArchive, setConfirmArchive] = useState(false);

  if (isLoading) return <LoadingState />;
  if (error instanceof ApiError && error.status === 404) return <NotFoundPage />;
  if (error || !employee) return <ErrorState error={error} onRetry={() => refetch()} />;

  const isSelf = user?.employee?.id === employee.id;
  const canArchive = can(Perm.EMPLOYEES_DELETE) && !isSelf && !employee.archived_at;
  const canInvite = can(Perm.USERS_INVITE) && !employee.login_role && !employee.archived_at;

  const onArchive = async () => {
    setConfirmArchive(false);
    setActionError(null);
    try {
      await archive.mutateAsync(employee.id);
      navigate("/employees", { replace: true });
    } catch (e) {
      setActionError(e instanceof ApiError ? e.message : "Could not archive this employee");
    }
  };

  return (
    <>
      <div className="mb-6 flex flex-wrap items-center justify-between gap-4">
        <EmployeeHeader employee={employee} photoEditable={can(Perm.EMPLOYEES_UPDATE) || isSelf} />
        <div className="flex flex-wrap gap-2">
          {canInvite && (
            <Button variant="secondary" onClick={() => setShowLoginDialog(true)}>
              Invite to sign in
            </Button>
          )}
          {canArchive && (
            <Button variant="danger" onClick={() => setConfirmArchive(true)} loading={archive.isPending}>
              Archive
            </Button>
          )}
          {employee.can_edit && (
            <Link
              to={`/employees/${employee.id}/edit`}
              className={buttonClass()}
            >
              Edit
            </Link>
          )}
        </div>
      </div>
      {actionError && (
        <div className="mb-4">
          <Alert>{actionError}</Alert>
        </div>
      )}
      <ProfileTabs employee={employee} isSelf={isSelf} overview={<EmployeeDetails employee={employee} />} />
      {confirmArchive && (
        <ConfirmDialog
          title={`Archive ${employee.full_name}?`}
          confirmLabel="Archive"
          busy={archive.isPending}
          onCancel={() => setConfirmArchive(false)}
          onConfirm={() => void onArchive()}
        >
          The record leaves the directory and their user account is deactivated immediately. History is kept.
        </ConfirmDialog>
      )}
      {showLoginDialog && (
        <InviteUserDialog
          employee={{ id: employee.id, employee_code: employee.employee_code, full_name: employee.full_name, work_email: employee.work_email }}
          onClose={() => setShowLoginDialog(false)}
          onInvited={() => void refetch()}
        />
      )}
    </>
  );
}

import { Link, useNavigate, useParams } from "react-router";

import { ApiError } from "@/api/client";
import { ErrorState, LoadingState, PageHeader } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { EmployeeForm } from "@/features/employees/EmployeeForm";
import { useCreateEmployee, useEmployee, useUpdateEmployee } from "@/features/employees/hooks";
import { emptyEmployeeForm, employeeToForm, formToPayload } from "@/schemas/employee";
import type { EmployeeWrite } from "@/types/api";
import { Perm } from "@/utils/permissions";

export function CreateEmployeePage() {
  const navigate = useNavigate();
  const { can } = useAuth();
  const create = useCreateEmployee();
  const showCompensation = can(Perm.EMPLOYEES_UPDATE_COMPENSATION);

  return (
    <>
      <PageHeader title="Add employee" description="Create a new employee record." />
      <EmployeeForm
        defaultValues={emptyEmployeeForm()}
        defaultManager={null}
        showCompensation={showCompensation}
        submitLabel="Create employee"
        onCancel={() => navigate("/employees")}
        onSubmit={async (values) => {
          const created = await create.mutateAsync(formToPayload(values, { includeCompensation: showCompensation }) as EmployeeWrite);
          navigate(`/employees/${created.id}`, { replace: true });
        }}
      />
    </>
  );
}

export function EditEmployeePage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const { can } = useAuth();
  const { data: employee, isLoading, error } = useEmployee(id);
  const update = useUpdateEmployee(id);

  if (isLoading) return <LoadingState />;
  if (error || !employee) return <ErrorState error={error ?? new Error("Employee not found")} />;

  const showCompensation = can(Perm.EMPLOYEES_UPDATE_COMPENSATION) && employee.compensation_visible;

  return (
    <>
      <PageHeader
        title={`Edit ${employee.full_name}`}
        description={
          <Link to={`/employees/${id}`} className="text-brand-700 hover:text-brand-800">
            ← Back to profile
          </Link>
        }
      />
      <EmployeeForm
        key={employee.version}
        defaultValues={employeeToForm(employee)}
        defaultManager={employee.manager}
        employeeId={employee.id}
        showCompensation={showCompensation}
        submitLabel="Save changes"
        onCancel={() => navigate(`/employees/${id}`)}
        onSubmit={async (values, dirty) => {
          // Send only changed fields; the version guards against overwriting someone else's edit.
          const payload = formToPayload(values, { only: dirty, includeCompensation: showCompensation });
          try {
            await update.mutateAsync({ ...payload, version: employee.version });
          } catch (e) {
            if (e instanceof ApiError && e.code === "stale_version") {
              throw new ApiError(409, e.code, "Someone else updated this employee while you were editing. Reload the page to see their changes.");
            }
            throw e;
          }
          navigate(`/employees/${id}`, { replace: true });
        }}
      />
    </>
  );
}

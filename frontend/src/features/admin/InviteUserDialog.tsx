import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { Dialog } from "@/components/subscription";
import { Alert, Button, Field, Input, Select } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useAssignableRoles, useInvitationActions } from "@/features/admin/hooks";
import { useAuth } from "@/features/auth/AuthProvider";
import { useOrgReference } from "@/features/employees/hooks";
import { ManagerPicker } from "@/features/employees/ManagerPicker";
import type { EmployeeRef, InvitationCreate } from "@/types/api";
import { Perm } from "@/utils/permissions";

type Mode = "new" | "existing" | "none";

const schema = z
  .object({
    email: z.string().trim().email("Enter a valid e-mail address"),
    // Empty = the default Employee role.
    role_id: z.string(),
    mode: z.enum(["new", "existing", "none"]),
    first_name: z.string().trim().max(100),
    last_name: z.string().trim().max(100),
    department_id: z.string(),
    location_id: z.string(),
    designation_id: z.string(),
    date_of_joining: z.string(),
  })
  .superRefine((v, ctx) => {
    if (v.mode === "new") {
      if (!v.first_name) ctx.addIssue({ code: "custom", path: ["first_name"], message: "Required" });
      if (!v.last_name) ctx.addIssue({ code: "custom", path: ["last_name"], message: "Required" });
    }
  });
type Values = z.infer<typeof schema>;

/** Invite someone by e-mail. ``employee`` pre-links an existing employee (from their profile). */
export function InviteUserDialog({ employee, onClose, onInvited }: { employee?: EmployeeRef & { work_email: string }; onClose: () => void; onInvited?: () => void }) {
  const { can } = useAuth();
  const roles = useAssignableRoles();
  const ref = useOrgReference();
  const { invite } = useInvitationActions();
  const [linked, setLinked] = useState<EmployeeRef | null>(employee ?? null);
  const [error, setError] = useState<string | null>(null);
  const [sentTo, setSentTo] = useState<string | null>(null);
  const canCreate = can(Perm.EMPLOYEES_CREATE);
  const {
    register,
    handleSubmit,
    watch,
    formState: { errors, isSubmitting },
  } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: {
      email: employee?.work_email ?? "",
      role_id: "",
      mode: employee ? "existing" : canCreate ? "new" : "none",
      first_name: "",
      last_name: "",
      department_id: "",
      location_id: "",
      designation_id: "",
      date_of_joining: "",
    },
  });
  const mode = watch("mode") as Mode;
  const defaultRole = roles.data?.find((r) => r.code === "employee")?.id ?? roles.data?.[0]?.id;

  const submit = handleSubmit(async (v) => {
    setError(null);
    if (v.mode === "existing" && !linked) {
      setError("Choose the employee to link, or pick another option.");
      return;
    }
    const body: InvitationCreate = { email: v.email, role_id: Number(v.role_id || defaultRole) };
    if (v.mode === "existing" && linked) body.employee_id = linked.id;
    if (v.mode === "new") {
      body.new_employee = {
        first_name: v.first_name,
        last_name: v.last_name,
        department_id: v.department_id || null,
        location_id: v.location_id || null,
        designation_id: v.designation_id || null,
        date_of_joining: v.date_of_joining || null,
      };
    }
    try {
      await invite.mutateAsync(body);
      setSentTo(v.email);
      onInvited?.();
    } catch (e) {
      setError(errorMessage(e, "The invitation could not be sent"));
    }
  });

  if (sentTo) {
    return (
      <Dialog title="Invitation sent" onClose={onClose}>
        <p className="text-sm text-slate-600">
          We e-mailed <span className="font-medium">{sentTo}</span> a link to join. It expires in 72 hours; you can resend it from
          Invitations.
        </p>
        <div className="mt-5 flex justify-end">
          <Button onClick={onClose}>Done</Button>
        </div>
      </Dialog>
    );
  }

  return (
    <Dialog title="Invite user" description="They choose their own password when they accept." onClose={onClose} wide>
      <form onSubmit={submit} noValidate className="space-y-5">
        {error && <Alert>{error}</Alert>}
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="E-mail" htmlFor="invite-email" error={errors.email?.message} required>
            <Input id="invite-email" type="email" autoComplete="off" aria-invalid={!!errors.email} {...register("email")} />
          </Field>
          <Field label="Role" htmlFor="invite-role" error={errors.role_id?.message} hint="Only roles you are allowed to grant." required>
            <Select id="invite-role" disabled={roles.isLoading} {...register("role_id")}>
              <option value="">{roles.isLoading ? "Loading…" : "Employee (default)"}</option>
              {(roles.data ?? []).map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                </option>
              ))}
            </Select>
          </Field>
        </div>

        {!employee && (
          <fieldset>
            <legend className="mb-2 text-sm font-medium text-slate-700">Employee record</legend>
            <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm text-slate-700">
              {canCreate && (
                <label className="flex items-center gap-2">
                  <input type="radio" value="new" {...register("mode")} /> Create a new employee record
                </label>
              )}
              <label className="flex items-center gap-2">
                <input type="radio" value="existing" {...register("mode")} /> Link an existing employee
              </label>
              <label className="flex items-center gap-2">
                <input type="radio" value="none" {...register("mode")} /> No employee record
              </label>
            </div>
          </fieldset>
        )}

        {mode === "existing" && (
          <Field label="Employee" htmlFor="invite-employee" hint="Search by name, e-mail or employee code">
            {employee ? (
              <Input id="invite-employee" value={`${employee.full_name} · ${employee.employee_code}`} disabled readOnly />
            ) : (
              <ManagerPicker id="invite-employee" value={linked} onChange={setLinked} />
            )}
          </Field>
        )}

        {mode === "new" && (
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="First name" htmlFor="invite-first" error={errors.first_name?.message} required>
              <Input id="invite-first" aria-invalid={!!errors.first_name} {...register("first_name")} />
            </Field>
            <Field label="Last name" htmlFor="invite-last" error={errors.last_name?.message} required>
              <Input id="invite-last" aria-invalid={!!errors.last_name} {...register("last_name")} />
            </Field>
            <Field label="Department" htmlFor="invite-dept">
              <Select id="invite-dept" {...register("department_id")}>
                <option value="">Unassigned</option>
                {ref.activeDepartments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Location" htmlFor="invite-location">
              <Select id="invite-location" {...register("location_id")}>
                <option value="">Unassigned</option>
                {ref.activeLocations.map((l) => (
                  <option key={l.id} value={l.id}>
                    {l.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Designation" htmlFor="invite-designation">
              <Select id="invite-designation" {...register("designation_id")}>
                <option value="">Unassigned</option>
                {ref.designations.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.title}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Joining date" htmlFor="invite-doj" hint="Defaults to today">
              <Input id="invite-doj" type="date" {...register("date_of_joining")} />
            </Field>
            <p className="text-xs text-slate-500 sm:col-span-2">
              An employee code is generated automatically. Creating the record counts towards your plan's employee limit.
            </p>
          </div>
        )}

        <div className="flex justify-end gap-3">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={isSubmitting}>
            Send invitation
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

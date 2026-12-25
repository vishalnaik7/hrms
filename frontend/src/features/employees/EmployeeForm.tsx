import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { Controller, useForm, type Path } from "react-hook-form";

import { ApiError } from "@/api/client";
import { Alert, Button, Card, Field, Input, Select, Textarea } from "@/components/ui";
import { useOrgReference } from "@/features/employees/hooks";
import { ManagerPicker } from "@/features/employees/ManagerPicker";
import { employeeFormSchema, type EmployeeFormValues } from "@/schemas/employee";
import type { EmployeeRef } from "@/types/api";
import { EMPLOYMENT_TYPE_LABELS, GENDER_LABELS, STATUS_LABELS } from "@/utils/format";

interface Props {
  defaultValues: EmployeeFormValues;
  defaultManager: EmployeeRef | null;
  employeeId?: string;
  showCompensation: boolean;
  submitLabel: string;
  onSubmit: (values: EmployeeFormValues, dirty: Set<string>) => Promise<void>;
  onCancel: () => void;
}

export function EmployeeForm({ defaultValues, defaultManager, employeeId, showCompensation, submitLabel, onSubmit, onCancel }: Props) {
  const ref = useOrgReference();
  const [manager, setManager] = useState<EmployeeRef | null>(defaultManager);
  const [formError, setFormError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    control,
    setError,
    formState: { errors, isSubmitting, dirtyFields },
  } = useForm<EmployeeFormValues>({ resolver: zodResolver(employeeFormSchema), defaultValues });

  const submit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      await onSubmit(values, new Set(Object.keys(dirtyFields)));
    } catch (e) {
      if (e instanceof ApiError) {
        // Map server-side field errors back onto the inputs.
        for (const [field, message] of Object.entries(e.fieldErrors())) {
          if (field in values) setError(field as Path<EmployeeFormValues>, { message });
        }
        setFormError(e.message);
      } else {
        setFormError("Could not save. Check your connection and try again.");
      }
    }
  });

  const text = (name: keyof EmployeeFormValues, label: string, opts: { type?: string; required?: boolean; hint?: string } = {}) => (
    <Field label={label} htmlFor={name} error={errors[name]?.message} required={opts.required} hint={opts.hint}>
      <Input
        id={name}
        type={opts.type ?? "text"}
        aria-required={opts.required}
        aria-invalid={!!errors[name]}
        aria-describedby={errors[name] ? `${name}-error` : undefined}
        {...register(name)}
      />
    </Field>
  );

  return (
    <form onSubmit={submit} noValidate className="space-y-6">
      {formError && <Alert>{formError}</Alert>}

      <Card title="Personal details">
        <div className="grid gap-5 sm:grid-cols-2">
          {text("first_name", "First name", { required: true })}
          {text("middle_name", "Middle name")}
          {text("last_name", "Last name", { required: true })}
          {text("display_name", "Display name")}
          {text("date_of_birth", "Date of birth", { type: "date" })}
          <Field label="Gender" htmlFor="gender">
            <Select id="gender" {...register("gender")}>
              <option value="">Not specified</option>
              {Object.entries(GENDER_LABELS).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </Select>
          </Field>
          {text("personal_email", "Personal email", { type: "email" })}
          {text("phone", "Phone", { type: "tel", hint: "e.g. +91 98765 43210" })}
          <Field label="Address" htmlFor="address" error={errors.address?.message} className="sm:col-span-2">
            <Textarea id="address" rows={2} {...register("address")} />
          </Field>
        </div>
      </Card>

      <Card title="Employment">
        <div className="grid gap-5 sm:grid-cols-2">
          {text("employee_code", "Employee code", { required: true })}
          {text("work_email", "Work email", { type: "email", required: true })}
          {text("work_phone", "Work phone", { type: "tel" })}
          {text("preferred_language", "Preferred language")}
          {text("date_of_joining", "Date of joining", { type: "date", required: true })}
          <Field label="Employment type" htmlFor="employment_type" required>
            <Select id="employment_type" aria-required {...register("employment_type")}>
              {Object.entries(EMPLOYMENT_TYPE_LABELS).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Status" htmlFor="status" required>
            <Select id="status" aria-required {...register("status")}>
              {Object.entries(STATUS_LABELS).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Department" htmlFor="department_id" error={errors.department_id?.message}>
            <Select id="department_id" disabled={ref.isLoading} {...register("department_id")}>
              <option value="">Unassigned</option>
              {ref.departments.map((d) => (
                // Inactive departments stay visible for existing records but cannot be chosen.
                <option key={d.id} value={d.id} disabled={d.status !== "active"}>
                  {d.name}
                  {d.status !== "active" ? " (inactive)" : ""}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Designation" htmlFor="designation_id" error={errors.designation_id?.message}>
            <Select id="designation_id" disabled={ref.isLoading} {...register("designation_id")}>
              <option value="">Unassigned</option>
              {ref.designations.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.title}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Location" htmlFor="location_id" error={errors.location_id?.message}>
            <Select id="location_id" disabled={ref.isLoading} {...register("location_id")}>
              <option value="">Unassigned</option>
              {ref.locations.map((l) => (
                <option key={l.id} value={l.id} disabled={l.status !== "active"}>
                  {l.name}
                  {l.status !== "active" ? " (inactive)" : ""}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Reports to" htmlFor="manager_id" error={errors.manager_id?.message} className="sm:col-span-2">
            <Controller
              control={control}
              name="manager_id"
              render={({ field }) => (
                <ManagerPicker
                  id="manager_id"
                  value={manager}
                  excludeId={employeeId}
                  invalid={!!errors.manager_id}
                  onChange={(m) => {
                    setManager(m);
                    field.onChange(m?.id ?? "");
                  }}
                />
              )}
            />
          </Field>
        </div>
      </Card>

      {showCompensation && (
        <Card title="Compensation (confidential)">
          <div className="grid gap-5 sm:grid-cols-2">
            {text("annual_ctc", "Annual CTC", { hint: "Visible only to HR Admin, Payroll and the employee" })}
            {text("currency", "Currency")}
          </div>
        </Card>
      )}

      <div className="flex justify-end gap-3">
        <Button variant="secondary" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" loading={isSubmitting}>
          {submitLabel}
        </Button>
      </div>
    </form>
  );
}

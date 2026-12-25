import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { ApiError } from "@/api/client";
import { meApi } from "@/api/ess";
import { toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, Select, Textarea } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { EmployeeDetails, EmployeeHeader } from "@/features/employees/EmployeeDetails";
import { ManagerPicker } from "@/features/employees/ManagerPicker";
import { useOrgReference } from "@/features/employees/hooks";
import { ProfileTabs } from "@/features/hr/ProfileTabs";
import { REQUEST_STATUS, StatusBadge } from "@/features/time/shared";
import type { Employee, EmployeeRef } from "@/types/api";
import type { ProfileCorrection, ProfilePolicy } from "@/types/ess";
import { EMPLOYMENT_TYPE_LABELS, GENDER_LABELS, formatDate } from "@/utils/format";

const contactSchema = z.object({
  display_name: z.string().trim().max(200),
  preferred_language: z.union([z.literal(""), z.string().regex(/^[a-z]{2}(-[A-Z]{2})?$/, "Use a code such as en or hi-IN")]),
  phone: z.union([z.literal(""), z.string().trim().regex(/^\+?[0-9 ()-]{6,20}$/, "Enter a valid phone number")]),
  personal_email: z.union([z.literal(""), z.string().trim().email("Enter a valid email address")]),
  address: z.string().trim().max(1000),
});
type ContactValues = z.infer<typeof contactSchema>;

const PROFILE_KEY = ["me", "profile"];

function ContactForm({ employee, policy }: { employee: Employee; policy: ProfilePolicy | undefined }) {
  const qc = useQueryClient();
  const [message, setMessage] = useState<{ tone: "red" | "green"; text: string } | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting, isDirty },
  } = useForm<ContactValues>({
    resolver: zodResolver(contactSchema),
    // `values` re-syncs the form after a save without remounting it.
    values: {
      display_name: employee.display_name ?? "",
      preferred_language: employee.preferred_language ?? "",
      phone: employee.phone ?? "",
      personal_email: employee.personal_email ?? "",
      address: employee.address ?? "",
    },
  });
  const canName = policy?.can_edit_display_name ?? false;

  const submit = handleSubmit(async (v) => {
    setMessage(null);
    try {
      const updated = await meApi.updateProfile({
        version: employee.version,
        ...(canName ? { display_name: v.display_name || null } : {}),
        preferred_language: v.preferred_language || null,
        phone: v.phone || null,
        personal_email: v.personal_email || null,
        address: v.address || null,
      });
      qc.setQueryData(PROFILE_KEY, updated);
      qc.invalidateQueries({ queryKey: ["me", "dashboard"] });
      setMessage({ tone: "green", text: "Your details were saved." });
    } catch (e) {
      setMessage({ tone: "red", text: e instanceof ApiError ? errorMessage(e, e.message) : "Could not save your details" });
    }
  });

  return (
    <Card title="Details you can change">
      <form onSubmit={submit} noValidate className="space-y-4">
        {message && <Alert tone={message.tone}>{message.text}</Alert>}
        {canName && (
          <Field label="Display name" htmlFor="my-display" hint="How your name is shown in ConnectHiveCRM." error={errors.display_name?.message}>
            <Input id="my-display" autoComplete="nickname" {...register("display_name")} />
          </Field>
        )}
        <Field label="Phone" htmlFor="my-phone" error={errors.phone?.message}>
          <Input id="my-phone" type="tel" inputMode="tel" autoComplete="tel" aria-invalid={!!errors.phone} {...register("phone")} />
        </Field>
        <Field label="Personal email" htmlFor="my-personal-email" error={errors.personal_email?.message}>
          <Input id="my-personal-email" type="email" inputMode="email" autoComplete="email" aria-invalid={!!errors.personal_email} {...register("personal_email")} />
        </Field>
        <Field label="Preferred language" htmlFor="my-lang" hint="Language code, e.g. en or hi-IN" error={errors.preferred_language?.message}>
          <Input id="my-lang" {...register("preferred_language")} />
        </Field>
        <Field label="Address" htmlFor="my-address" error={errors.address?.message}>
          <Textarea id="my-address" rows={3} autoComplete="street-address" {...register("address")} />
        </Field>
        <Button type="submit" loading={isSubmitting} disabled={!isDirty}>
          Save details
        </Button>
      </form>
    </Card>
  );
}

const FIELD_INFO: Record<string, { label: string; kind: "text" | "date" | "gender" | "employment" | "department" | "designation" | "location" | "manager" }> = {
  first_name: { label: "First name", kind: "text" },
  middle_name: { label: "Middle name", kind: "text" },
  last_name: { label: "Last name", kind: "text" },
  date_of_birth: { label: "Date of birth", kind: "date" },
  gender: { label: "Gender", kind: "gender" },
  work_phone: { label: "Work phone", kind: "text" },
  date_of_joining: { label: "Date of joining", kind: "date" },
  employment_type: { label: "Employment type", kind: "employment" },
  department_id: { label: "Department", kind: "department" },
  designation_id: { label: "Designation", kind: "designation" },
  location_id: { label: "Location", kind: "location" },
  manager_id: { label: "Reporting manager", kind: "manager" },
};

function CorrectionDialog({ fields, onClose }: { fields: string[]; onClose: () => void }) {
  const qc = useQueryClient();
  const ref = useOrgReference();
  const [field, setField] = useState(fields[0] ?? "last_name");
  const [value, setValue] = useState("");
  const [manager, setManager] = useState<EmployeeRef | null>(null);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const kind = FIELD_INFO[field]?.kind ?? "text";
  const save = useMutation({
    mutationFn: () => meApi.requestCorrection({ field, requested_value: kind === "manager" ? manager?.id ?? null : value || null, reason: reason.trim() }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["me"] });
      toast("Correction requested. HR will review it.");
      onClose();
    },
    onError: (err) => setError(errorMessage(err, "Could not send the request")),
  });
  const options = (items: { id: string; label: string }[]) => (
    <Select id="corr-value" value={value} onChange={(e) => setValue(e.target.value)}>
      <option value="">Choose</option>
      {items.map((i) => (
        <option key={i.id} value={i.id}>
          {i.label}
        </option>
      ))}
    </Select>
  );
  return (
    <Dialog title="Request a correction" description="Official records are changed by HR after review. Your current record stays as it is until then." onClose={onClose}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (reason.trim().length < 5) return setError("Explain why the change is needed (at least 5 characters).");
          setError(null);
          save.mutate();
        }}
      >
        {error && <Alert>{error}</Alert>}
        <Field label="Field" htmlFor="corr-field">
          <Select id="corr-field" value={field} onChange={(e) => (setField(e.target.value), setValue(""), setManager(null))}>
            {fields.map((f) => (
              <option key={f} value={f}>
                {FIELD_INFO[f]?.label ?? f}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Correct value" htmlFor="corr-value">
          {kind === "date" ? (
            <Input id="corr-value" type="date" value={value} onChange={(e) => setValue(e.target.value)} />
          ) : kind === "gender" ? (
            options(Object.entries(GENDER_LABELS).map(([id, label]) => ({ id, label })))
          ) : kind === "employment" ? (
            options(Object.entries(EMPLOYMENT_TYPE_LABELS).map(([id, label]) => ({ id, label })))
          ) : kind === "department" ? (
            options(ref.activeDepartments.map((d) => ({ id: d.id, label: d.name })))
          ) : kind === "designation" ? (
            options(ref.designations.map((d) => ({ id: d.id, label: d.title })))
          ) : kind === "location" ? (
            options(ref.activeLocations.map((l) => ({ id: l.id, label: l.name })))
          ) : kind === "manager" ? (
            <ManagerPicker id="corr-value" value={manager} onChange={setManager} />
          ) : (
            <Input id="corr-value" value={value} onChange={(e) => setValue(e.target.value)} maxLength={100} />
          )}
        </Field>
        <Field label="Reason" htmlFor="corr-reason" required>
          <Textarea id="corr-reason" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={1000} />
        </Field>
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Send request
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function Corrections({ policy }: { policy: ProfilePolicy | undefined }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const enabled = !!policy?.correctable_fields.length;
  const list = useQuery({ queryKey: ["me", "corrections"], queryFn: meApi.corrections, enabled });
  const cancel = useMutation({
    mutationFn: meApi.cancelCorrection,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["me"] }),
  });
  if (!enabled) return null;
  return (
    <Card title="Official details" actions={<Button variant="secondary" onClick={() => setOpen(true)}>Request a correction</Button>}>
      <p className="mb-3 text-sm text-slate-600">
        Name, dates, employment type, department, designation, location and manager are managed by HR. Ask for a correction if something is wrong.
      </p>
      {!list.data?.length ? (
        <p className="text-sm text-slate-500">No correction requests.</p>
      ) : (
        <ul className="divide-y divide-slate-100 text-sm">
          {list.data.map((c: ProfileCorrection) => (
            <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <span>
                <span className="font-medium text-slate-900">{c.field_label}</span>: {c.current_label ?? "—"} → {c.requested_label ?? "—"}
                <span className="ml-2 text-xs text-slate-500">{formatDate(c.created_at)}</span>
                {c.review_comment && <span className="block text-xs text-slate-500">HR: “{c.review_comment}”</span>}
              </span>
              <span className="flex items-center gap-2">
                <StatusBadge map={REQUEST_STATUS} value={c.status} />
                {c.status === "pending" && (
                  <Button variant="ghost" onClick={() => cancel.mutate(c.id)}>
                    Withdraw
                  </Button>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
      {open && <CorrectionDialog fields={policy!.correctable_fields} onClose={() => setOpen(false)} />}
    </Card>
  );
}

export function MyProfilePage() {
  const { user } = useAuth();
  const profile = useQuery({ queryKey: PROFILE_KEY, queryFn: meApi.profile, enabled: !!user?.employee });
  const policy = useQuery({ queryKey: ["me", "policy"], queryFn: meApi.policy, enabled: !!user?.employee });

  if (!user?.employee) {
    return (
      <EmptyState
        title="No employee record"
        description="Your account is not linked to an employee record. Your sign-in details are on the Account page."
      />
    );
  }
  if (profile.isLoading) return <LoadingState />;
  if (profile.error || !profile.data) return <ErrorState error={profile.error} onRetry={() => profile.refetch()} />;
  const employee = profile.data;

  return (
    <>
      <div className="mb-6">
        <EmployeeHeader employee={employee} photoEditable />
      </div>
      <ProfileTabs
        employee={employee}
        isSelf
        overview={
          <>
            <EmployeeDetails employee={employee} />
            <div className="mt-6 grid gap-6 lg:grid-cols-2">
              <ContactForm employee={employee} policy={policy.data} />
              <Corrections policy={policy.data} />
            </div>
          </>
        }
      />
    </>
  );
}

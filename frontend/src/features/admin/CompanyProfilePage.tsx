import { zodResolver } from "@hookform/resolvers/zod";
import { useMemo, useRef, useState } from "react";
import { useForm, type Path } from "react-hook-form";

import { ApiError } from "@/api/client";
import { Alert, Button, Card, ErrorState, Field, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useCompanyProfile, useLogoActions, useUpdateCompanyProfile } from "@/features/admin/hooks";
import { useAuth } from "@/features/auth/AuthProvider";
import { formToSettings, settingsFormSchema, settingsToForm, type SettingsFormValues } from "@/schemas/settings";
import type { CompanyProfile } from "@/types/api";

const MONTHS = Array.from({ length: 12 }, (_, i) => new Intl.DateTimeFormat("en", { month: "long" }).format(new Date(2000, i, 1)));
const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

function timezones(current: string): string[] {
  const list = typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : [];
  return list.includes(current) ? list : [current, ...list];
}

export function CompanyProfilePage() {
  const settings = useCompanyProfile();
  if (settings.isLoading) return <LoadingState />;
  if (settings.error || !settings.data) return <ErrorState error={settings.error} onRetry={() => settings.refetch()} />;
  // After a save the form resets itself to the saved values, so it is not keyed on updated_at
  // (a remount would also drop the "saved" message).
  return <SettingsForm settings={settings.data} />;
}

function SettingsForm({ settings }: { settings: CompanyProfile }) {
  const { refresh } = useAuth();
  const update = useUpdateCompanyProfile();
  const [result, setResult] = useState<{ tone: "red" | "green"; text: string } | null>(null);
  const zones = useMemo(() => timezones(settings.timezone), [settings.timezone]);
  const {
    register,
    handleSubmit,
    setError,
    reset,
    formState: { errors, isSubmitting, isDirty },
  } = useForm<SettingsFormValues>({ resolver: zodResolver(settingsFormSchema), defaultValues: settingsToForm(settings) });

  const submit = handleSubmit(async (values) => {
    setResult(null);
    try {
      const saved = await update.mutateAsync(formToSettings(values));
      reset(settingsToForm(saved));
      await refresh();
      setResult({ tone: "green", text: "Company profile saved." });
    } catch (e) {
      if (e instanceof ApiError) {
        for (const [field, message] of Object.entries(e.fieldErrors())) {
          if (field in values) setError(field as Path<SettingsFormValues>, { message });
        }
        setResult({ tone: "red", text: e.message });
      } else {
        setResult({ tone: "red", text: "Could not save. Check your connection and try again." });
      }
    }
  });

  const invalid = (name: keyof SettingsFormValues) => ({
    "aria-invalid": !!errors[name],
    "aria-describedby": errors[name] ? `${name}-error` : undefined,
  });

  return (
    <>
      <PageHeader
        title="Company profile"
        description="Used across the HRMS for dates, money and working days. Changes are recorded in the audit log."
      />
      <div className="mb-6">
        <LogoCard logoUrl={settings.logo_url} companyName={settings.display_name} />
      </div>
      <form onSubmit={submit} noValidate className="space-y-6">
        {result && <Alert tone={result.tone}>{result.text}</Alert>}

        <Card title="Company">
          <div className="grid gap-5 sm:grid-cols-2">
            <Field label="Display name" htmlFor="display_name" error={errors.display_name?.message} required>
              <Input id="display_name" aria-required {...invalid("display_name")} {...register("display_name")} />
            </Field>
            <Field label="Legal name" htmlFor="legal_name" error={errors.legal_name?.message} hint="Used on letters and statutory documents">
              <Input id="legal_name" {...invalid("legal_name")} {...register("legal_name")} />
            </Field>
            <Field label="Business e-mail" htmlFor="business_email" error={errors.business_email?.message}>
              <Input id="business_email" type="email" {...invalid("business_email")} {...register("business_email")} />
            </Field>
            <Field label="Company address" htmlFor="hostname" hint="Your subdomain cannot be changed">
              <Input id="hostname" value={settings.hostname ?? settings.slug} disabled readOnly />
            </Field>
          </div>
        </Card>

        <Card title="Contact and address">
          <div className="grid gap-5 sm:grid-cols-2">
            <Field label="Website" htmlFor="website" error={errors.website?.message}>
              <Input id="website" type="url" placeholder="https://" {...invalid("website")} {...register("website")} />
            </Field>
            <Field label="Phone" htmlFor="phone" error={errors.phone?.message}>
              <Input id="phone" type="tel" {...invalid("phone")} {...register("phone")} />
            </Field>
            <Field label="Address line 1" htmlFor="address_line1" error={errors.address_line1?.message}>
              <Input id="address_line1" {...invalid("address_line1")} {...register("address_line1")} />
            </Field>
            <Field label="Address line 2" htmlFor="address_line2" error={errors.address_line2?.message}>
              <Input id="address_line2" {...invalid("address_line2")} {...register("address_line2")} />
            </Field>
            <Field label="City" htmlFor="city" error={errors.city?.message}>
              <Input id="city" {...invalid("city")} {...register("city")} />
            </Field>
            <Field label="State / region" htmlFor="region" error={errors.region?.message}>
              <Input id="region" {...invalid("region")} {...register("region")} />
            </Field>
            <Field label="Postal code" htmlFor="postal_code" error={errors.postal_code?.message}>
              <Input id="postal_code" {...invalid("postal_code")} {...register("postal_code")} />
            </Field>
          </div>
        </Card>

        <Card title="Region and payroll">
          <div className="grid gap-5 sm:grid-cols-2">
            <Field
              label="Country"
              htmlFor="country"
              error={errors.country?.message}
              hint="ISO code. Selects the statutory rules used by payroll."
              required
            >
              <Input id="country" maxLength={2} className="uppercase" aria-required {...invalid("country")} {...register("country", { setValueAs: (v: string) => v.toUpperCase() })} />
            </Field>
            <Field label="Timezone" htmlFor="timezone" error={errors.timezone?.message} hint="Attendance days and timestamps use this zone" required>
              <Select id="timezone" aria-required {...invalid("timezone")} {...register("timezone")}>
                {zones.map((z) => (
                  <option key={z} value={z}>
                    {z}
                  </option>
                ))}
              </Select>
            </Field>
            <Field
              label="Default currency"
              htmlFor="default_currency"
              error={errors.default_currency?.message}
              hint="For new records. Existing salaries keep their currency."
              required
            >
              <Input id="default_currency" maxLength={3} className="uppercase" aria-required {...invalid("default_currency")} {...register("default_currency", { setValueAs: (v: string) => v.toUpperCase() })} />
            </Field>
            <Field label="Financial year starts in" htmlFor="fiscal_year_start_month" error={errors.fiscal_year_start_month?.message} required>
              <Select id="fiscal_year_start_month" aria-required {...invalid("fiscal_year_start_month")} {...register("fiscal_year_start_month")}>
                {MONTHS.map((m, i) => (
                  <option key={m} value={String(i + 1)}>
                    {m}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
        </Card>

        <Card title="Working days">
          <fieldset aria-describedby={errors.work_week ? "work_week-error" : undefined}>
            <legend className="mb-3 text-sm text-slate-600">Normal working days. Leave and attendance treat the others as weekly offs.</legend>
            <div className="flex flex-wrap gap-x-6 gap-y-3">
              {WEEKDAYS.map((day, i) => (
                <label key={day} className="flex items-center gap-2 text-sm text-slate-700">
                  <input type="checkbox" value={String(i + 1)} className="size-4 rounded border-slate-300 text-brand-700" {...register("work_week")} />
                  {day}
                </label>
              ))}
            </div>
            {errors.work_week && (
              <p id="work_week-error" role="alert" className="mt-2 text-xs text-red-600">
                {errors.work_week.message}
              </p>
            )}
          </fieldset>
        </Card>

        <div className="flex justify-end gap-3">
          <Button variant="secondary" disabled={!isDirty || isSubmitting} onClick={() => reset()}>
            Discard changes
          </Button>
          <Button type="submit" loading={isSubmitting} disabled={!isDirty}>
            Save settings
          </Button>
        </div>
      </form>
    </>
  );
}

const LOGO_TYPES = ["image/png", "image/jpeg", "image/webp"];

/** Upload, replace or remove the company logo (PNG, JPEG or WebP up to 512 KB). */
function LogoCard({ logoUrl, companyName }: { logoUrl: string | null; companyName: string }) {
  const { upload, remove } = useLogoActions();
  const input = useRef<HTMLInputElement>(null);
  const [message, setMessage] = useState<{ tone: "red" | "green"; text: string } | null>(null);

  const onFile = async (file: File | undefined) => {
    if (!file) return;
    setMessage(null);
    // Checked again by the server, which inspects the file contents rather than its name.
    if (!LOGO_TYPES.includes(file.type)) {
      setMessage({ tone: "red", text: "Choose a PNG, JPEG or WebP image. SVG is not accepted." });
      return;
    }
    if (file.size > 512 * 1024) {
      setMessage({ tone: "red", text: "The logo must be at most 512 KB." });
      return;
    }
    try {
      await upload.mutateAsync(file);
      setMessage({ tone: "green", text: "Logo updated." });
    } catch (e) {
      setMessage({ tone: "red", text: errorMessage(e, "The logo could not be uploaded") });
    } finally {
      if (input.current) input.current.value = "";
    }
  };

  return (
    <Card title="Logo">
      <div className="flex flex-wrap items-center gap-5">
        <div className="grid size-20 place-items-center overflow-hidden rounded-lg bg-slate-50 ring-1 ring-slate-200">
          {logoUrl ? (
            <img src={logoUrl} alt={`${companyName} logo`} className="max-h-full max-w-full object-contain" />
          ) : (
            <span className="text-xs text-slate-400">No logo</span>
          )}
        </div>
        <div className="space-y-2">
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" loading={upload.isPending} onClick={() => input.current?.click()}>
              {logoUrl ? "Replace logo" : "Upload logo"}
            </Button>
            {logoUrl && (
              <Button
                variant="ghost"
                loading={remove.isPending}
                onClick={async () => {
                  setMessage(null);
                  try {
                    await remove.mutateAsync();
                    setMessage({ tone: "green", text: "Logo removed." });
                  } catch (e) {
                    setMessage({ tone: "red", text: errorMessage(e, "The logo could not be removed") });
                  }
                }}
              >
                Remove
              </Button>
            )}
          </div>
          <p className="text-xs text-slate-500">PNG, JPEG or WebP, up to 512 KB. Shown on your sign-in page.</p>
          <input
            ref={input}
            type="file"
            accept={LOGO_TYPES.join(",")}
            aria-label="Logo file"
            className="sr-only"
            onChange={(e) => void onFile(e.target.files?.[0])}
          />
        </div>
      </div>
      {message && (
        <div className="mt-4">
          <Alert tone={message.tone}>{message.text}</Alert>
        </div>
      )}
    </Card>
  );
}

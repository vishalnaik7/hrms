import { zodResolver } from "@hookform/resolvers/zod";
import clsx from "clsx";
import { useMemo, useRef, useState } from "react";
import { useForm, type FieldValues, type Path, type UseFormSetError } from "react-hook-form";
import { Link } from "react-router";

import { ApiError } from "@/api/client";
import { authApi } from "@/api/endpoints";
import { Alert, Button, Field, Input, Select, buttonClass } from "@/components/ui";
import { AuthLayout } from "@/components/layout/AuthLayout";
import {
  adminStepSchema,
  browserTimezone,
  companyStepSchema,
  countryOptions,
  suggestSubdomain,
  timezoneOptions,
  type AdminStepValues,
  type CompanyStepValues,
} from "@/schemas/registration";
import type { RegisterCompanyResponse } from "@/types/api";

const STEPS = ["Company", "Administrator", "Review"] as const;

function Steps({ current }: { current: number }) {
  return (
    <ol className="mb-6 flex items-center gap-2 text-xs font-medium" aria-label="Registration progress">
      {STEPS.map((label, i) => (
        <li key={label} className="flex flex-1 items-center gap-2" aria-current={i === current ? "step" : undefined}>
          <span
            className={clsx(
              "grid size-6 shrink-0 place-items-center rounded-full",
              i < current ? "bg-brand-500 text-ink" : i === current ? "bg-brand-100 text-brand-700 ring-2 ring-brand-600" : "bg-slate-100 text-slate-500",
            )}
          >
            {i < current ? "✓" : i + 1}
          </span>
          <span className={i === current ? "text-slate-900" : "text-slate-500"}>{label}</span>
          {i < STEPS.length - 1 && <span className="h-px flex-1 bg-slate-200" aria-hidden="true" />}
        </li>
      ))}
    </ol>
  );
}

/** Put server-side field errors ("company.subdomain") back on the right step's inputs. */
function applyFieldErrors<T extends FieldValues>(e: ApiError, prefix: string, setError: UseFormSetError<T>, fields: string[]): boolean {
  let applied = false;
  for (const [field, message] of Object.entries(e.fieldErrors())) {
    const name = field.startsWith(`${prefix}.`) ? field.slice(prefix.length + 1) : null;
    if (name && fields.includes(name)) {
      setError(name as Path<T>, { message });
      applied = true;
    }
  }
  return applied;
}

export function RegisterCompanyPage() {
  const [step, setStep] = useState(0);
  const [company, setCompany] = useState<CompanyStepValues | null>(null);
  const [admin, setAdmin] = useState<AdminStepValues | null>(null);
  const [result, setResult] = useState<RegisterCompanyResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const subdomainEdited = useRef(false);
  const countries = useMemo(countryOptions, []);
  const zones = useMemo(() => timezoneOptions(browserTimezone()), []);
  const apex = window.location.hostname;

  const companyForm = useForm<CompanyStepValues>({
    resolver: zodResolver(companyStepSchema),
    defaultValues: { name: "", subdomain: "", business_email: "", country: "IN", timezone: browserTimezone() },
  });
  const adminForm = useForm<AdminStepValues>({
    resolver: zodResolver(adminStepSchema),
    defaultValues: { full_name: "", email: "", password: "", confirm_password: "" },
  });
  const subdomainPreview = companyForm.watch("subdomain").trim().toLowerCase();

  const submit = async () => {
    if (!company || !admin) return;
    setError(null);
    setSubmitting(true);
    try {
      setResult(await authApi.registerCompany({ company, admin }));
    } catch (e) {
      if (e instanceof ApiError) {
        // Send the user back to the step that needs fixing.
        if (applyFieldErrors(e, "company", companyForm.setError, Object.keys(companyStepSchema.shape))) setStep(0);
        else if (applyFieldErrors(e, "admin", adminForm.setError, ["full_name", "email", "password", "confirm_password"])) setStep(1);
        setError(e.message);
      } else {
        setError("Could not reach the server. Check your connection and try again.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  if (result) {
    return (
      <AuthLayout title="Your company is registered" subtitle={result.hostname} wide>
        <div className="space-y-4 text-sm text-slate-700">
          <Alert tone="green">{result.message}</Alert>
          {result.email_verification_required && (
            <p>
              Open the verification link we sent to <strong>{admin?.email}</strong>. The link works once and expires in 24
              hours. You can sign in after verifying.
            </p>
          )}
          <p>
            Your company's address is{" "}
            <a href={result.login_url} className="font-medium text-brand-700 hover:text-brand-800">
              {result.hostname}
            </a>
            . Bookmark it: every colleague signs in there.
          </p>
          <a
            href={result.login_url}
            className={buttonClass("primary", "w-full")}
          >
            Go to sign in
          </a>
        </div>
      </AuthLayout>
    );
  }

  const cf = companyForm.formState.errors;
  const af = adminForm.formState.errors;

  return (
    <AuthLayout
      title="Register your company"
      subtitle="Create your company's ConnectHiveCRM account. You will be its administrator."
      wide
      footer={
        <>
          Already registered? Sign in at your company's address.{" "}
          <Link to="/" className="font-medium text-brand-700 hover:text-brand-800">
            Find it
          </Link>
        </>
      }
    >
      <Steps current={step} />
      {error && (
        <div className="mb-4">
          <Alert>{error}</Alert>
        </div>
      )}

      {step === 0 && (
        <form
          noValidate
          className="space-y-5"
          onSubmit={companyForm.handleSubmit((values) => {
            setError(null);
            setCompany(values);
            setStep(1);
          })}
        >
          <Field label="Company name" htmlFor="name" error={cf.name?.message} required>
            <Input
              id="name"
              autoFocus
              aria-invalid={!!cf.name}
              {...companyForm.register("name", {
                // Suggest a subdomain while the name is typed, until the user edits the subdomain
                // themselves. (Setting it on blur raced with typing into the subdomain field.)
                onChange: (e) => {
                  if (!subdomainEdited.current) {
                    companyForm.setValue("subdomain", suggestSubdomain(e.target.value), { shouldValidate: false });
                  }
                },
              })}
            />
          </Field>
          <Field
            label="Subdomain"
            htmlFor="subdomain"
            error={cf.subdomain?.message}
            hint={`Your address will be ${subdomainPreview || "yourcompany"}.${apex}`}
            required
          >
            <div className="flex items-center gap-2">
              <Input
                id="subdomain"
                autoComplete="off"
                spellCheck={false}
                aria-invalid={!!cf.subdomain}
                {...companyForm.register("subdomain", { onChange: () => (subdomainEdited.current = true) })}
              />
              <span className="shrink-0 text-sm text-slate-500">.{apex}</span>
            </div>
          </Field>
          <Field label="Business e-mail" htmlFor="business_email" error={cf.business_email?.message} required>
            <Input id="business_email" type="email" autoComplete="email" aria-invalid={!!cf.business_email} {...companyForm.register("business_email")} />
          </Field>
          <div className="grid gap-5 sm:grid-cols-2">
            <Field label="Country" htmlFor="country" error={cf.country?.message} required>
              <Select id="country" aria-invalid={!!cf.country} {...companyForm.register("country")}>
                {countries.map((c) => (
                  <option key={c.code} value={c.code}>
                    {c.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Time zone" htmlFor="timezone" error={cf.timezone?.message} required>
              <Select id="timezone" aria-invalid={!!cf.timezone} {...companyForm.register("timezone")}>
                {zones.map((z) => (
                  <option key={z} value={z}>
                    {z}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
          <div className="flex justify-end">
            <Button type="submit">Continue</Button>
          </div>
        </form>
      )}

      {step === 1 && (
        <form
          noValidate
          className="space-y-5"
          onSubmit={adminForm.handleSubmit((values) => {
            setError(null);
            setAdmin(values);
            setStep(2);
          })}
        >
          <Field label="Full name" htmlFor="full_name" error={af.full_name?.message} required>
            <Input id="full_name" autoFocus autoComplete="name" aria-invalid={!!af.full_name} {...adminForm.register("full_name")} />
          </Field>
          <Field label="Work e-mail" htmlFor="admin_email" error={af.email?.message} hint="You will sign in with this address" required>
            <Input id="admin_email" type="email" autoComplete="email" aria-invalid={!!af.email} {...adminForm.register("email")} />
          </Field>
          <Field label="Password" htmlFor="password" error={af.password?.message} hint="At least 10 characters, with upper-case, lower-case and a digit" required>
            <Input id="password" type="password" autoComplete="new-password" aria-invalid={!!af.password} {...adminForm.register("password")} />
          </Field>
          <Field label="Confirm password" htmlFor="confirm_password" error={af.confirm_password?.message} required>
            <Input id="confirm_password" type="password" autoComplete="new-password" aria-invalid={!!af.confirm_password} {...adminForm.register("confirm_password")} />
          </Field>
          <div className="flex justify-between">
            <Button variant="secondary" onClick={() => setStep(0)}>
              Back
            </Button>
            <Button type="submit">Continue</Button>
          </div>
        </form>
      )}

      {step === 2 && company && admin && (
        <div className="space-y-5">
          <dl className="divide-y divide-slate-100 rounded-lg ring-1 ring-slate-200 text-sm">
            {[
              ["Company", company.name],
              ["Address", `${company.subdomain}.${apex}`],
              ["Business e-mail", company.business_email],
              ["Country", countries.find((c) => c.code === company.country)?.name ?? company.country],
              ["Time zone", company.timezone],
              ["Administrator", `${admin.full_name} (${admin.email})`],
            ].map(([label, value]) => (
              <div key={label} className="flex justify-between gap-4 px-4 py-2.5">
                <dt className="text-slate-500">{label}</dt>
                <dd className="text-right font-medium break-all text-slate-900">{value}</dd>
              </div>
            ))}
          </dl>
          <p className="text-xs text-slate-500">
            The subdomain cannot be changed later. Your company's data is kept separate from every other company.
          </p>
          <div className="flex justify-between">
            <Button variant="secondary" onClick={() => setStep(1)} disabled={submitting}>
              Back
            </Button>
            <Button onClick={submit} loading={submitting}>
              Create company
            </Button>
          </div>
        </div>
      )}
    </AuthLayout>
  );
}

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { useMemo, useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useNavigate, useParams } from "react-router";
import { z } from "zod";

import { ApiError } from "@/api/client";
import { platformBillingApi } from "@/api/billing";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea, buttonClass } from "@/components/ui";
import type { FeatureMatrixRow, PlanDetail, PlanSummary, PlanVersion } from "@/types/api";
import { formatDateTime, formatMinor, INTERVAL_LABELS } from "@/utils/format";

const header = "px-4 py-3 text-left text-xs font-semibold tracking-wide text-slate-600 uppercase";
const STATUS_TONE = { draft: "amber", active: "green", archived: "gray" } as const;

function terms(v: PlanVersion | null) {
  if (!v) return "No published version";
  return `${formatMinor(v.price_minor, v.currency)} ${INTERVAL_LABELS[v.billing_interval]}`;
}

function limit(v: number | null) {
  return v == null ? "Unlimited" : v.toLocaleString("en-IN");
}

export function PlansPage() {
  const [status, setStatus] = useState("");
  const plans = useQuery({ queryKey: ["platform", "plans", status], queryFn: () => platformBillingApi.plans(status || undefined) });
  return (
    <>
      <PageHeader
        title="Plans"
        description="The product catalogue. Prices and features live here, not in code."
        actions={
          <Link to="/plans/new" className={buttonClass()}>
            New plan
          </Link>
        }
      />
      <Card className="overflow-hidden [&>div]:p-0">
        <div className="border-b border-slate-100 p-4 sm:max-w-xs">
          <Select aria-label="Filter by status" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All statuses</option>
            <option value="draft">Draft</option>
            <option value="active">Active</option>
            <option value="archived">Archived</option>
          </Select>
        </div>
        {plans.isLoading ? (
          <LoadingState />
        ) : plans.error ? (
          <div className="p-4">
            <ErrorState error={plans.error} onRetry={() => plans.refetch()} />
          </div>
        ) : !plans.data?.length ? (
          <EmptyState title="No plans" />
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50">
                <tr>
                  <th scope="col" className={header}>Plan</th>
                  <th scope="col" className={header}>Price</th>
                  <th scope="col" className={clsx(header, "hidden md:table-cell")}>Employees</th>
                  <th scope="col" className={header}>Status</th>
                  <th scope="col" className={clsx(header, "hidden md:table-cell")}>Subscribers</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {plans.data.map((p: PlanSummary) => (
                  <tr key={p.id} className="hover:bg-slate-50">
                    <td className="px-4 py-3">
                      <Link to={`/plans/${p.id}`} className="font-medium text-slate-900 hover:text-brand-800">
                        {p.name}
                      </Link>
                      <p className="text-xs text-slate-500">
                        {p.code} · {p.category}
                        {!p.is_public && " · private"}
                      </p>
                    </td>
                    <td className="px-4 py-3 text-slate-700">{terms(p.current_version)}</td>
                    <td className="hidden px-4 py-3 text-slate-600 md:table-cell">{p.current_version ? limit(p.current_version.employee_limit) : "—"}</td>
                    <td className="px-4 py-3">
                      <span className="flex flex-wrap gap-1">
                        <Badge tone={STATUS_TONE[p.status]}>{p.status}</Badge>
                        {p.has_draft && p.status !== "draft" && <Badge tone="amber">Unpublished changes</Badge>}
                      </span>
                    </td>
                    <td className="hidden px-4 py-3 text-slate-600 tabular-nums md:table-cell">{p.subscriber_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}

const optionalCount = z.union([z.literal(""), z.coerce.number().int().min(0)]);
const planSchema = z
  .object({
    code: z.string().regex(/^[a-z0-9][a-z0-9_-]{1,39}$/, "2–40 lower-case letters, digits, - or _"),
    name: z.string().trim().min(2, "Required").max(120),
    description: z.string().max(2000),
    category: z.string().regex(/^[a-z][a-z0-9_]{1,39}$/, "Lower-case, e.g. hrms"),
    billing_interval: z.enum(["monthly", "yearly", "one_time"]),
    currency: z.string().trim().regex(/^[A-Z]{3}$/, "Three-letter ISO code, e.g. INR"),
    // Entered in major units (e.g. 4999.00) and converted to integer minor units on submit.
    price: z.string().regex(/^\d{1,10}(\.\d{1,2})?$/, "Enter an amount, e.g. 4999.00"),
    trial_days: z.coerce.number().int().min(0).max(365),
    employee_limit: optionalCount,
    admin_limit: optionalCount,
    user_limit: optionalCount,
    storage_limit_mb: optionalCount,
    is_public: z.boolean(),
    display_order: z.coerce.number().int().min(0).max(10000),
    features: z.array(z.string()),
  })
  .refine((v) => v.admin_limit === "" || v.user_limit === "" || Number(v.admin_limit) <= Number(v.user_limit), {
    path: ["admin_limit"],
    message: "Cannot exceed the user limit",
  })
  .refine((v) => v.billing_interval !== "one_time" || Number(v.trial_days) === 0, {
    path: ["trial_days"],
    message: "One-time plans cannot have a trial",
  });
type PlanForm = z.input<typeof planSchema>;
type PlanValues = z.output<typeof planSchema>;

/** "4999.5" -> 499950, exactly, without floating-point arithmetic. */
export function toMinor(price: string): number {
  const [major, minor = ""] = price.split(".");
  return Number(major) * 100 + Number(minor.padEnd(2, "0").slice(0, 2));
}

function fromMinor(minor: number): string {
  return `${Math.floor(minor / 100)}.${String(minor % 100).padStart(2, "0")}`;
}

const blank = (v: number | null) => (v == null ? "" : String(v));
const nullable = (v: number | "") => (v === "" ? null : v);

function FeatureChecklist({ features, value, onChange }: { features: FeatureMatrixRow[]; value: string[]; onChange: (v: string[]) => void }) {
  const groups = useMemo(() => {
    const out: Record<string, FeatureMatrixRow[]> = {};
    for (const f of features.filter((f) => f.status === "active")) (out[f.category] ??= []).push(f);
    return out;
  }, [features]);
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      {Object.entries(groups).map(([category, items]) => (
        <fieldset key={category}>
          <legend className="text-xs font-semibold tracking-wide text-slate-500 uppercase">{category}</legend>
          {items.map((f) => (
            <label key={f.key} className="mt-1.5 flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={value.includes(f.key)}
                onChange={(e) => onChange(e.target.checked ? [...value, f.key] : value.filter((k) => k !== f.key))}
              />
              <span>
                {f.name}
                {!f.implemented && <span className="ml-1 text-xs text-slate-400">(not built yet)</span>}
              </span>
            </label>
          ))}
        </fieldset>
      ))}
    </div>
  );
}

export function PlanEditorPage() {
  const { id } = useParams();
  const editing = !!id;
  const navigate = useNavigate();
  const qc = useQueryClient();
  const features = useQuery({ queryKey: ["platform", "features"], queryFn: platformBillingApi.features });
  const plan = useQuery({ queryKey: ["platform", "plan", id], queryFn: () => platformBillingApi.plan(id!), enabled: editing });

  if (features.isLoading || (editing && plan.isLoading)) return <LoadingState />;
  if (features.error || plan.error) return <ErrorState error={features.error ?? plan.error} />;
  const p = plan.data;
  const source = p ? (p.versions.find((v) => v.status === "draft") ?? p.current_version) : null;
  const defaults: PlanForm = {
    code: p?.code ?? "",
    name: p?.name ?? "",
    description: p?.description ?? "",
    category: p?.category ?? "hrms",
    billing_interval: source?.billing_interval ?? "monthly",
    currency: source?.currency ?? "INR",
    price: source ? fromMinor(source.price_minor) : "",
    trial_days: source?.trial_days ?? 14,
    employee_limit: blank(source?.employee_limit ?? null),
    admin_limit: blank(source?.admin_limit ?? null),
    user_limit: blank(source?.user_limit ?? null),
    storage_limit_mb: blank(source?.storage_limit_mb ?? null),
    is_public: p?.is_public ?? false,
    display_order: p?.display_order ?? 100,
    features: source?.features.map((f) => f.key) ?? [],
  };
  return (
    <PlanForm
      key={id ?? "new"}
      defaults={defaults}
      editing={editing}
      features={features.data ?? []}
      onSaved={async (saved) => {
        await qc.invalidateQueries({ queryKey: ["platform"] });
        navigate(`/plans/${saved.id}`);
      }}
      planId={id}
    />
  );
}

function PlanForm({
  defaults,
  editing,
  features,
  onSaved,
  planId,
}: {
  defaults: PlanForm;
  editing: boolean;
  features: FeatureMatrixRow[];
  onSaved: (p: PlanDetail) => void;
  planId?: string;
}) {
  const [error, setError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    watch,
    setValue,
    setError: setFieldError,
    formState: { errors, isSubmitting },
  } = useForm<PlanForm, unknown, PlanValues>({ resolver: zodResolver(planSchema), defaultValues: defaults });
  const selected = watch("features");

  const submit = handleSubmit(async (v) => {
    setError(null);
    const body = {
      name: v.name,
      description: v.description,
      billing_interval: v.billing_interval,
      currency: v.currency,
      price_minor: toMinor(v.price),
      trial_days: v.trial_days,
      employee_limit: nullable(v.employee_limit),
      admin_limit: nullable(v.admin_limit),
      user_limit: nullable(v.user_limit),
      storage_limit_mb: nullable(v.storage_limit_mb),
      api_requests_monthly: null,
      is_public: v.is_public,
      display_order: v.display_order,
      features: v.features.map((feature_key) => ({ feature_key })),
    };
    try {
      const saved = editing
        ? await platformBillingApi.updatePlan(planId!, body)
        : await platformBillingApi.createPlan({ ...body, code: v.code, category: v.category });
      onSaved(saved);
    } catch (e) {
      if (e instanceof ApiError) {
        for (const [field, message] of Object.entries(e.fieldErrors())) {
          if (field in defaults) setFieldError(field as keyof PlanForm, { message });
          if (field === "price_minor") setFieldError("price", { message });
        }
        setError(e.message);
      } else setError("Could not save the plan");
    }
  });

  const num = (name: keyof PlanForm, label: string, hint?: string) => (
    <Field label={label} htmlFor={name} error={errors[name]?.message as string | undefined} hint={hint}>
      <Input id={name} inputMode="numeric" aria-invalid={!!errors[name]} {...register(name)} />
    </Field>
  );

  return (
    <>
      <PageHeader
        title={editing ? "Edit plan" : "New plan"}
        description={
          editing
            ? "Name, description, visibility and order change at once. Price, limits and features go into a draft version that customers see only after you publish it."
            : "The plan starts as a draft. Publish it to make it purchasable."
        }
      />
      <form onSubmit={submit} noValidate className="space-y-6">
        {error && <Alert>{error}</Alert>}
        <Card title="Catalogue">
          <div className="grid gap-5 sm:grid-cols-2">
            <Field label="Code" htmlFor="code" error={errors.code?.message} hint="Stable identifier; cannot be changed">
              <Input id="code" disabled={editing} aria-invalid={!!errors.code} {...register("code")} />
            </Field>
            <Field label="Name" htmlFor="name" error={errors.name?.message}>
              <Input id="name" aria-invalid={!!errors.name} {...register("name")} />
            </Field>
            <Field label="Category" htmlFor="category" error={errors.category?.message} hint="hrms for base plans; e.g. recruitment for add-ons">
              <Input id="category" disabled={editing} aria-invalid={!!errors.category} {...register("category")} />
            </Field>
            {num("display_order", "Display order")}
            <Field label="Description" htmlFor="description" className="sm:col-span-2">
              <Textarea id="description" rows={2} {...register("description")} />
            </Field>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" {...register("is_public")} /> Show in the public catalogue
            </label>
          </div>
        </Card>
        <Card title="Commercial terms">
          <div className="grid gap-5 sm:grid-cols-3">
            <Field label="Billing interval" htmlFor="billing_interval">
              <Select id="billing_interval" {...register("billing_interval")}>
                <option value="monthly">Monthly</option>
                <option value="yearly">Yearly</option>
                <option value="one_time">One-time</option>
              </Select>
            </Field>
            <Field label="Currency" htmlFor="currency" error={errors.currency?.message}>
              <Input id="currency" maxLength={3} aria-invalid={!!errors.currency} {...register("currency", { setValueAs: (v: string) => v.toUpperCase() })} />
            </Field>
            <Field label="Price" htmlFor="price" error={errors.price?.message} hint="In major units, e.g. 4999.00">
              <Input id="price" inputMode="decimal" aria-invalid={!!errors.price} {...register("price")} />
            </Field>
            {num("trial_days", "Trial days")}
          </div>
        </Card>
        <Card title="Limits">
          <p className="mb-4 text-sm text-slate-500">Leave empty for unlimited.</p>
          <div className="grid gap-5 sm:grid-cols-4">
            {num("employee_limit", "Employee records")}
            {num("admin_limit", "Company Admins")}
            {num("user_limit", "Active logins")}
            {num("storage_limit_mb", "Storage (MB)")}
          </div>
        </Card>
        <Card title={`Features (${selected.length})`}>
          <FeatureChecklist features={features} value={selected} onChange={(v) => setValue("features", v, { shouldDirty: true })} />
        </Card>
        <div className="flex justify-end gap-3">
          <Link to={planId ? `/plans/${planId}` : "/plans"} className="rounded-lg px-3.5 py-2 text-sm font-medium text-slate-600 hover:bg-slate-100">
            Cancel
          </Link>
          <Button type="submit" loading={isSubmitting}>
            {editing ? "Save draft" : "Create draft plan"}
          </Button>
        </div>
      </form>
    </>
  );
}

function VersionCard({ v }: { v: PlanVersion }) {
  const tone = { draft: "amber", published: "green", superseded: "gray" } as const;
  return (
    <div className="rounded-lg p-4 ring-1 ring-slate-200">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium text-slate-900">Version {v.version}</span>
        <span className="flex gap-1">
          <Badge tone={tone[v.status]}>{v.status}</Badge>
          {v.subscriber_count > 0 && <Badge tone="indigo">{v.subscriber_count} subscribed</Badge>}
        </span>
      </div>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 text-sm">
        <dt className="text-slate-500">Price</dt>
        <dd>{formatMinor(v.price_minor, v.currency)} {INTERVAL_LABELS[v.billing_interval]}</dd>
        <dt className="text-slate-500">Trial</dt>
        <dd>{v.trial_days} days</dd>
        <dt className="text-slate-500">Employees</dt>
        <dd>{limit(v.employee_limit)}</dd>
        <dt className="text-slate-500">Admins / logins</dt>
        <dd>
          {limit(v.admin_limit)} / {limit(v.user_limit)}
        </dd>
        <dt className="text-slate-500">Published</dt>
        <dd>{v.published_at ? formatDateTime(v.published_at) : "—"}</dd>
      </dl>
      <p className="mt-3 text-xs text-slate-500">{v.features.map((f) => f.name).join(", ") || "No features"}</p>
    </div>
  );
}

export function PlanDetailPage() {
  const { id } = useParams();
  const qc = useQueryClient();
  const plan = useQuery({ queryKey: ["platform", "plan", id], queryFn: () => platformBillingApi.plan(id!) });
  const [message, setMessage] = useState<{ tone: "red" | "green"; text: string } | null>(null);
  const act = useMutation({
    mutationFn: (action: "publish" | "archive") => (action === "publish" ? platformBillingApi.publishPlan(id!) : platformBillingApi.archivePlan(id!)),
    onSuccess: async (_p, action) => {
      setMessage({ tone: "green", text: action === "publish" ? "Published. New subscriptions get this version; existing ones keep theirs." : "Archived. Existing subscribers keep the plan." });
      await qc.invalidateQueries({ queryKey: ["platform"] });
    },
    onError: (e) => setMessage({ tone: "red", text: e instanceof ApiError ? e.message : "Action failed" }),
  });

  if (plan.isLoading) return <LoadingState />;
  if (plan.error || !plan.data) return <ErrorState error={plan.error} onRetry={() => plan.refetch()} />;
  const p = plan.data;
  const draft = p.versions.find((v) => v.status === "draft");

  const confirmThen = (action: "publish" | "archive") => {
    const text =
      action === "publish"
        ? `Publish version ${draft?.version} of ${p.name}? New customers will get these terms. Existing subscriptions are not changed.`
        : `Archive ${p.name}? It disappears from the catalogue and cannot be bought. ${p.subscriber_count} existing subscriber(s) keep it.`;
    if (window.confirm(text)) act.mutate(action);
  };

  return (
    <>
      <PageHeader
        title={p.name}
        description={`${p.code} · ${p.category}${p.is_public ? "" : " · private"}`}
        actions={
          <>
            <Badge tone={STATUS_TONE[p.status]}>{p.status}</Badge>
            {p.status !== "archived" && (
              <Link to={`/plans/${p.id}/edit`} className="rounded-lg px-3.5 py-2 text-sm font-medium text-slate-700 ring-1 ring-slate-300 hover:bg-slate-50">
                Edit
              </Link>
            )}
            {draft && p.status !== "archived" && (
              <Button loading={act.isPending && act.variables === "publish"} onClick={() => confirmThen("publish")}>
                Publish v{draft.version}
              </Button>
            )}
            {p.status !== "archived" && (
              <Button variant="danger" loading={act.isPending && act.variables === "archive"} onClick={() => confirmThen("archive")}>
                Archive
              </Button>
            )}
          </>
        }
      />
      {message && (
        <div className="mb-4">
          <Alert tone={message.tone}>{message.text}</Alert>
        </div>
      )}
      <p className="mb-4 text-sm text-slate-600">{p.description}</p>
      <div className="grid gap-4 lg:grid-cols-2">
        {p.versions.map((v) => (
          <VersionCard key={v.id} v={v} />
        ))}
      </div>
    </>
  );
}

export function FeaturesPage() {
  const features = useQuery({ queryKey: ["platform", "features"], queryFn: platformBillingApi.features });
  return (
    <>
      <PageHeader
        title="Features"
        description="The feature registry. Which plans include a feature is set on each plan; whether it is built is set by the code."
      />
      <Card className="overflow-hidden [&>div]:p-0">
        {features.isLoading ? (
          <LoadingState />
        ) : features.error ? (
          <div className="p-4">
            <ErrorState error={features.error} onRetry={() => features.refetch()} />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50">
                <tr>
                  <th scope="col" className={header}>Feature</th>
                  <th scope="col" className={clsx(header, "hidden md:table-cell")}>Module</th>
                  <th scope="col" className={header}>Built</th>
                  <th scope="col" className={header}>Included in</th>
                  <th scope="col" className={clsx(header, "hidden lg:table-cell")}>Overrides</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {(features.data ?? []).map((f) => (
                  <tr key={f.key}>
                    <td className="px-4 py-3">
                      <span className="font-medium text-slate-900">{f.name}</span>
                      <p className="font-mono text-xs text-slate-400">{f.key}</p>
                    </td>
                    <td className="hidden px-4 py-3 text-slate-600 md:table-cell">{f.category}</td>
                    <td className="px-4 py-3">{f.implemented ? <Badge tone="green">Available</Badge> : <Badge>Coming soon</Badge>}</td>
                    <td className="px-4 py-3 text-xs text-slate-600">{f.included_in.join(", ") || "—"}</td>
                    <td className="hidden px-4 py-3 text-slate-600 tabular-nums lg:table-cell">{f.active_overrides}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}

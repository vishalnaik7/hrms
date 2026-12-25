import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { plansApi } from "@/api/billing";
import { BrandMark } from "@/components/layout/AuthLayout";
import { ErrorState, LoadingState, buttonClass } from "@/components/ui";
import type { PublicPlan } from "@/types/api";
import { formatMinor, INTERVAL_LABELS } from "@/utils/format";

const LINES: Record<string, string> = { hrms: "HR plans", recruitment: "Recruitment add-ons", projects: "Project management add-ons" };

function PlanCard({ plan }: { plan: PublicPlan }) {
  return (
    <div className="flex flex-col rounded-xl bg-white p-6 shadow-xs ring-1 ring-slate-200">
      <h3 className="text-lg font-semibold text-slate-900">{plan.name}</h3>
      <p className="mt-2 text-3xl font-semibold text-slate-900">
        {formatMinor(plan.price_minor, plan.currency)}
        <span className="text-sm font-normal text-slate-500"> {INTERVAL_LABELS[plan.billing_interval]}</span>
      </p>
      {plan.trial_days > 0 && <p className="mt-1 text-xs text-brand-700">{plan.trial_days}-day free trial</p>}
      <p className="mt-3 text-sm text-slate-600">{plan.description}</p>
      {plan.employee_limit != null && <p className="mt-3 text-xs text-slate-500">Up to {plan.employee_limit.toLocaleString("en-IN")} employees</p>}
      <ul className="mt-4 flex-1 space-y-1 text-sm">
        {plan.features.map((f) => (
          <li key={f.key} className="flex items-baseline justify-between gap-2">
            <span className="text-slate-700">{f.name}</span>
            {!f.implemented && <span className="shrink-0 text-xs text-slate-400">coming soon</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Public plan catalogue on the apex. Prices come from the API (the platform owner's catalogue). */
export function PricingPage() {
  const plans = useQuery({ queryKey: ["plans", "catalog"], queryFn: plansApi.catalog });
  const byLine: Record<string, PublicPlan[]> = {};
  for (const p of plans.data ?? []) (byLine[p.category] ??= []).push(p);
  return (
    <div className="min-h-full bg-slate-100">
      <header className="mx-auto flex max-w-6xl items-center justify-between gap-3 px-4 py-6">
        <Link to="/" className="flex items-center gap-3">
          <BrandMark className="size-9 text-sm" />
          <span className="font-semibold text-slate-900">ConnectHiveCRM</span>
        </Link>
        <Link to="/register" className={buttonClass()}>
          Start a free trial
        </Link>
      </header>
      <main className="mx-auto max-w-6xl space-y-12 px-4 pb-16">
        <h1 className="text-3xl font-semibold tracking-tight text-slate-900">Plans and pricing</h1>
        {plans.isLoading && <LoadingState />}
        {plans.error && <ErrorState error={plans.error} onRetry={() => plans.refetch()} />}
        {Object.entries(byLine).map(([line, items]) => (
          <section key={line} aria-labelledby={`line-${line}`}>
            <h2 id={`line-${line}`} className="mb-4 text-lg font-semibold text-slate-900">
              {LINES[line] ?? line}
            </h2>
            <div className="grid gap-4 md:grid-cols-3">
              {items.map((p) => (
                <PlanCard key={p.code} plan={p} />
              ))}
            </div>
          </section>
        ))}
        <p className="text-xs text-slate-500">Features marked “coming soon” are on the roadmap and not yet available.</p>
      </main>
    </div>
  );
}

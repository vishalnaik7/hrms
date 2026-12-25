import clsx from "clsx";
import { useEffect, useId, type ReactNode } from "react";

import { Badge } from "@/components/ui";
import type { SubscriptionStatus, UsageLine } from "@/types/api";
import { formatNumber } from "@/utils/format";

/** Modal dialog: focus stays inside the page flow, Escape closes, the backdrop click closes. */
export function Dialog({
  title,
  description,
  onClose,
  children,
  wide = false,
}: {
  title: string;
  description?: ReactNode;
  onClose: () => void;
  children: ReactNode;
  wide?: boolean;
}) {
  const titleId = useId();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-labelledby={titleId}>
      <button type="button" aria-label="Close dialog" className="absolute inset-0 bg-slate-900/50" onClick={onClose} />
      <div className={clsx("relative max-h-[90vh] w-full overflow-y-auto rounded-xl bg-white p-6 shadow-xl", wide ? "max-w-2xl" : "max-w-md")}>
        <h2 id={titleId} className="text-lg font-semibold text-slate-900">
          {title}
        </h2>
        {description && <div className="mt-1 text-sm text-slate-500">{description}</div>}
        <div className="mt-5">{children}</div>
      </div>
    </div>
  );
}

export const STATUS_META: Record<SubscriptionStatus, { label: string; tone: "green" | "amber" | "red" | "gray" | "indigo" }> = {
  trialing: { label: "Trial", tone: "indigo" },
  active: { label: "Active", tone: "green" },
  past_due: { label: "Payment overdue", tone: "amber" },
  grace_period: { label: "Grace period (read-only)", tone: "red" },
  cancel_at_period_end: { label: "Cancels at period end", tone: "amber" },
  cancelled: { label: "Cancelled", tone: "gray" },
  expired: { label: "Expired", tone: "gray" },
  suspended: { label: "Suspended", tone: "red" },
};

export function SubscriptionStatusBadge({ status }: { status: SubscriptionStatus }) {
  const meta = STATUS_META[status];
  return <Badge tone={meta.tone}>{meta.label}</Badge>;
}

const USAGE_LABELS: Record<string, string> = {
  employees: "Employee records",
  admins: "Company Admins",
  users: "Users (active and invited)",
  storage_mb: "Storage (MB)",
  api_requests_monthly: "API requests this month",
};

export function UsageMeter({ line }: { line: UsageLine }) {
  const label = USAGE_LABELS[line.key] ?? line.key;
  const pct = line.limit ? Math.min(100, Math.round((line.used / line.limit) * 100)) : 0;
  const tone = line.over_limit || line.warning === "over" ? "bg-red-500" : pct >= 80 ? "bg-amber-500" : "bg-brand-500";
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2 text-sm">
        <span className="font-medium text-slate-700">{label}</span>
        <span className="text-slate-600 tabular-nums">
          {formatNumber(line.used)} / {line.limit == null ? "Unlimited" : formatNumber(line.limit)}
        </span>
      </div>
      {line.limit != null && (
        <div
          className="mt-1.5 h-2 overflow-hidden rounded-full bg-slate-100"
          role="meter"
          aria-label={label}
          aria-valuemin={0}
          aria-valuemax={line.limit}
          aria-valuenow={line.used}
        >
          <div className={clsx("h-full rounded-full", tone)} style={{ width: `${pct}%` }} />
        </div>
      )}
      <p className="mt-1 text-xs text-slate-500">
        {line.over_limit
          ? "Over your plan's limit: existing records are kept, but you cannot add more."
          : !line.enforced
            ? line.warning === "over" || line.warning === "at_limit"
              ? "At or above the plan's limit. This limit is measured but not enforced yet; contact us before it is."
              : line.warning === "near"
                ? "Near the plan's limit (80% or more). Measured, not enforced yet."
                : "Measured for information; this limit is not enforced yet."
            : line.warning === "near" || line.warning === "at_limit"
              ? "Near your plan's limit: consider an upgrade before you run out."
            : line.overridden
              ? "Custom limit agreed for your company."
              : line.description}
      </p>
    </div>
  );
}

/** Shown wherever money appears while the development payment simulator is active. */
export function SimulatedBillingNotice() {
  return (
    <div role="note" className="rounded-lg bg-amber-50 px-4 py-3 text-sm text-amber-900 ring-1 ring-amber-200">
      <strong>Simulated billing.</strong> Payments on this environment use a development simulator. No real money moves
      and simulated payments are never counted as revenue.
    </div>
  );
}

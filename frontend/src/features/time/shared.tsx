import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Field, Input, Textarea } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import type { ApprovalEntry, AttendanceStatus, ClaimStatus, RequestStatus, RunStatus } from "@/types/time";
import { formatDateTime } from "@/utils/format";

type Tone = "gray" | "green" | "amber" | "red" | "blue" | "indigo";

export const ATTENDANCE_STATUS: Record<AttendanceStatus, { label: string; tone: Tone }> = {
  present: { label: "Present", tone: "green" },
  late: { label: "Late", tone: "amber" },
  half_day: { label: "Half day", tone: "amber" },
  absent: { label: "Absent", tone: "red" },
  on_leave: { label: "On leave", tone: "blue" },
  holiday: { label: "Holiday", tone: "indigo" },
  weekly_off: { label: "Weekly off", tone: "gray" },
  missing_punch: { label: "Missing punch", tone: "red" },
  pending_correction: { label: "Correction pending", tone: "amber" },
};

export const REQUEST_STATUS: Record<RequestStatus, { label: string; tone: Tone }> = {
  pending: { label: "Pending", tone: "amber" },
  approved: { label: "Approved", tone: "green" },
  rejected: { label: "Rejected", tone: "red" },
  cancelled: { label: "Cancelled", tone: "gray" },
  superseded: { label: "Superseded", tone: "gray" },
};

export const RUN_STATUS: Record<RunStatus, { label: string; tone: Tone }> = {
  draft: { label: "Draft", tone: "gray" },
  processing: { label: "Processing", tone: "blue" },
  needs_review: { label: "Needs review", tone: "amber" },
  pending_approval: { label: "Pending approval", tone: "indigo" },
  approved: { label: "Approved", tone: "green" },
  payment_processing: { label: "Payment processing", tone: "blue" },
  paid: { label: "Paid", tone: "green" },
  failed: { label: "Failed", tone: "red" },
  cancelled: { label: "Cancelled", tone: "gray" },
};

export const CLAIM_STATUS: Record<ClaimStatus, { label: string; tone: Tone }> = {
  draft: { label: "Draft", tone: "gray" },
  submitted: { label: "Submitted", tone: "amber" },
  under_review: { label: "Under review", tone: "indigo" },
  approved: { label: "Approved", tone: "green" },
  rejected: { label: "Rejected", tone: "red" },
  reimbursement_processing: { label: "Reimbursement processing", tone: "blue" },
  reimbursed: { label: "Reimbursed", tone: "green" },
  cancelled: { label: "Cancelled", tone: "gray" },
};

export function StatusBadge<K extends string>({ map, value }: { map: Record<K, { label: string; tone: Tone }>; value: K }) {
  const meta = map[value] ?? { label: value, tone: "gray" as Tone };
  return <Badge tone={meta.tone}>{meta.label}</Badge>;
}

export function formatMinutes(minutes: number | null | undefined): string {
  if (minutes == null) return "—";
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return h ? `${h} h ${String(m).padStart(2, "0")} min` : `${m} min`;
}

/** Clock time in the company time zone, e.g. "09:05". */
export function formatTime(value: string | null | undefined, timeZone?: string): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone }).format(date);
}

/** Exact decimal string with currency, without float arithmetic (display only). */
export function formatAmount(amount: string | null | undefined, currency: string): string {
  if (amount == null) return "—";
  const n = Number(amount);
  if (Number.isNaN(n)) return amount;
  const digits = (amount.split(".")[1] ?? "").length;
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency,
    minimumFractionDigits: Math.min(digits, 3),
    maximumFractionDigits: Math.min(Math.max(digits, 0), 3),
  }).format(n);
}

export const SESSION_LABELS = { full: "Full day", first_half: "First half", second_half: "Second half" } as const;

export const WEEKDAYS = [
  { value: 1, label: "Mon" },
  { value: 2, label: "Tue" },
  { value: 3, label: "Wed" },
  { value: 4, label: "Thu" },
  { value: 5, label: "Fri" },
  { value: 6, label: "Sat" },
  { value: 7, label: "Sun" },
];

export function WeekdayPicker({ value, onChange, idPrefix }: { value: number[]; onChange: (v: number[]) => void; idPrefix: string }) {
  return (
    <div className="flex flex-wrap gap-2" role="group" aria-label="Working days">
      {WEEKDAYS.map((d) => (
        <label key={d.value} htmlFor={`${idPrefix}-${d.value}`} className="flex items-center gap-1.5 text-sm text-slate-700">
          <input
            id={`${idPrefix}-${d.value}`}
            type="checkbox"
            className="size-4 rounded border-slate-300"
            checked={value.includes(d.value)}
            onChange={(e) => onChange(e.target.checked ? [...value, d.value].sort() : value.filter((x) => x !== d.value))}
          />
          {d.label}
        </label>
      ))}
    </div>
  );
}

/** Approve or reject with an optional (or required) comment. */
export function DecisionDialog({
  title,
  approve,
  requireComment = false,
  extra,
  onSubmit,
  onClose,
}: {
  title: string;
  approve: boolean;
  requireComment?: boolean;
  extra?: React.ReactNode;
  onSubmit: (comment: string) => Promise<unknown>;
  onClose: () => void;
}) {
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (requireComment && !comment.trim()) return setError("Give a reason.");
    setBusy(true);
    setError(null);
    try {
      await onSubmit(comment.trim());
      onClose();
    } catch (err) {
      setError(errorMessage(err, "The decision could not be saved"));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog title={title} onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        {error && <Alert>{error}</Alert>}
        {extra}
        <Field label={approve ? "Comment (optional)" : "Reason"} htmlFor="decision-comment" required={requireComment}>
          <Textarea id="decision-comment" rows={3} value={comment} onChange={(e) => setComment(e.target.value)} maxLength={1000} />
        </Field>
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button type="submit" variant={approve ? "primary" : "danger"} loading={busy}>
            {approve ? "Approve" : "Reject"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

const ACTION_LABELS: Record<string, string> = {
  submitted: "Submitted",
  approved: "Approved",
  rejected: "Rejected",
  cancelled: "Cancelled",
  superseded: "Superseded by a correction",
  under_review: "Review started",
  created: "Run created",
  calculation_started: "Calculation started",
  calculated: "Calculated",
  payment_processing: "Payment processing recorded",
  payment_paid: "Payment recorded as paid",
  payment_failed: "Payment recorded as failed",
  reimbursed: "Reimbursed",
  reimbursement_processing: "Reimbursement processing",
  scheduled_in_payroll: "Scheduled for reimbursement in payroll",
};

/** The immutable approval history of a request. */
export function ApprovalHistory({ queryKey, load }: { queryKey: unknown[]; load: () => Promise<ApprovalEntry[]> }) {
  const history = useQuery({ queryKey, queryFn: load });
  if (!history.data?.length) return null;
  return (
    <div>
      <h3 className="mb-2 text-sm font-semibold text-slate-900">History</h3>
      <ol className="space-y-2 border-l-2 border-slate-200 pl-4">
        {history.data.map((h, i) => (
          <li key={i} className="text-sm">
            <span className="font-medium text-slate-800">{ACTION_LABELS[h.action] ?? h.action}</span>
            <span className="ml-2 text-xs text-slate-500">{formatDateTime(h.created_at)}</span>
            {h.comment && <p className="text-slate-600">“{h.comment}”</p>}
          </li>
        ))}
      </ol>
    </div>
  );
}

export function DateRange({
  start,
  end,
  onChange,
}: {
  start: string;
  end: string;
  onChange: (range: { start: string; end: string }) => void;
}) {
  return (
    <div className="flex flex-wrap items-end gap-3">
      <Field label="From" htmlFor="range-start">
        <Input id="range-start" type="date" value={start} max={end} onChange={(e) => onChange({ start: e.target.value, end })} />
      </Field>
      <Field label="To" htmlFor="range-end">
        <Input id="range-end" type="date" value={end} min={start} onChange={(e) => onChange({ start, end: e.target.value })} />
      </Field>
    </div>
  );
}

/** First and last day of the month containing ``iso`` (YYYY-MM-DD). */
export function monthRange(iso: string): { start: string; end: string } {
  const [y, m] = iso.split("-").map(Number) as [number, number];
  const last = new Date(y, m, 0).getDate();
  const mm = String(m).padStart(2, "0");
  return { start: `${y}-${mm}-01`, end: `${y}-${mm}-${String(last).padStart(2, "0")}` };
}

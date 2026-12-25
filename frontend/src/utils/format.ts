import type { EmployeeStatus, EmploymentType, Gender, RoleCode } from "@/types/api";

export const STATUS_LABELS: Record<EmployeeStatus, string> = {
  probation: "Probation",
  active: "Active",
  on_notice: "On notice",
  exited: "Exited",
};

export const EMPLOYMENT_TYPE_LABELS: Record<EmploymentType, string> = {
  full_time: "Full-time",
  part_time: "Part-time",
  contract: "Contract",
  intern: "Intern",
};

export const GENDER_LABELS: Record<Gender, string> = {
  female: "Female",
  male: "Male",
  non_binary: "Non-binary",
  undisclosed: "Prefer not to say",
};

/** Labels for system roles; custom roles show their own name. */
export const ROLE_LABELS: Record<RoleCode | string, string> = {
  company_admin: "Company Admin",
  hr_admin: "HR Admin",
  hr_executive: "HR Executive",
  manager: "Manager",
  payroll_admin: "Payroll Admin",
  finance: "Finance / Accounts",
  employee: "Employee",
  platform_owner: "Platform Owner",
};

/** Today's calendar date in the user's timezone, as YYYY-MM-DD. */
export function todayIso(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

const dateFormat = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric" });

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  // Date-only strings are calendar dates; parse them as local dates to avoid a timezone shift.
  const date = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(`${value}T00:00:00`) : new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : dateFormat.format(date);
}

export function formatMoney(amount: string | null | undefined, currency: string | null | undefined): string {
  if (amount == null) return "—";
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: currency || "INR", maximumFractionDigits: 0 }).format(
    Number(amount),
  );
}

export function formatNumber(value: number): string {
  return new Intl.NumberFormat("en-IN").format(value);
}

export function formatTenure(days: number | null): string {
  if (days == null) return "—";
  const years = Math.floor(days / 365);
  const months = Math.floor((days % 365) / 30);
  if (years === 0 && months === 0) return `${days} day${days === 1 ? "" : "s"}`;
  return [years && `${years} yr${years > 1 ? "s" : ""}`, months && `${months} mo`].filter(Boolean).join(" ");
}

export function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]!.toUpperCase())
    .join("");
}

export function downloadCsv(filename: string, rows: (string | number)[][]): void {
  const escape = (v: string | number) => {
    const s = String(v);
    // Prefix formula-like cells so spreadsheets do not execute them.
    const safe = /^[=+\-@]/.test(s) ? `'${s}` : s;
    return /[",\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
  };
  const blob = new Blob([rows.map((r) => r.map(escape).join(",")).join("\n")], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = Object.assign(document.createElement("a"), { href: url, download: filename });
  a.click();
  URL.revokeObjectURL(url);
}

/** A timestamp in the company's timezone (falls back to the browser's). */
export function formatDateTime(value: string | null | undefined, timeZone?: string): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short", timeZone }).format(date);
}

/** Start of a local calendar day (YYYY-MM-DD) as an ISO timestamp; `addDays` shifts it. */
export function dayStartIso(day: string, addDays = 0): string {
  const d = new Date(`${day}T00:00:00`);
  d.setDate(d.getDate() + addDays);
  return d.toISOString();
}

/** Integer minor units (paise, cents) shown as a localised amount. Calculations stay in integers. */
export function formatMinor(amountMinor: number | null | undefined, currency: string): string {
  if (amountMinor == null) return "—";
  return new Intl.NumberFormat("en-IN", { style: "currency", currency }).format(amountMinor / 100);
}

export const INTERVAL_LABELS: Record<string, string> = { monthly: "per month", yearly: "per year", one_time: "one-time" };

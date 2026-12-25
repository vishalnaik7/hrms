import { Link } from "react-router";

import { Badge } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { useEntitlements } from "@/features/entitlements/EntitlementGate";
import type { Entitlement } from "@/types/api";
import { ADMIN_PERMISSIONS, Perm, type Permission } from "@/utils/permissions";

interface Module {
  title: string;
  description: string;
  to?: string;
  /** Feature key for planned modules; its entitlement decides the label. */
  feature?: string;
}

// Shortcuts to what exists today, and planned modules labelled from the company's real
// entitlements: "Coming soon" when the plan includes them, "Not in your plan" otherwise.
// Planned modules never show figures.
const ADMIN_LIVE: (Module & { anyOf: Permission[] })[] = [
  { title: "Administration", description: "Users, structure gaps and recent changes at a glance.", to: "/admin", anyOf: ADMIN_PERMISSIONS },
  { title: "Users & access", description: "Invite colleagues and choose what they can do.", to: "/admin/users", anyOf: [Perm.USERS_READ] },
  { title: "Organisation", description: "Departments, locations and teams.", to: "/admin/departments", anyOf: [Perm.ORG_DEPARTMENTS_MANAGE] },
  { title: "Company profile", description: "Name, logo, address, time zone and working days.", to: "/admin/company", anyOf: [Perm.ORG_SETTINGS_MANAGE] },
];
const ADMIN_PLANNED: Module[] = [
  { title: "Attendance & shifts", description: "Time tracking, shifts and overtime.", feature: "attendance.shift_management" },
  { title: "Leave", description: "Leave policies, balances and approvals.", feature: "attendance.leave_management" },
  { title: "Payroll", description: "Payroll runs, payslips and statutory reports.", feature: "payroll.payroll_processing" },
  { title: "Recruitment", description: "Hiring pipeline and applicant tracking.", feature: "recruitment.candidate_management" },
];
const EMPLOYEE_PLANNED: Module[] = [
  { title: "Leave", description: "Apply for leave and track your balance.", feature: "attendance.leave_management" },
  { title: "Attendance", description: "Your attendance history and shifts.", feature: "attendance.shift_management" },
  { title: "Payslips", description: "Download your payslips and tax documents.", feature: "payroll.payroll_processing" },
];

function badgeFor(entitlement: Entitlement | undefined) {
  if (!entitlement) return <Badge>Planned</Badge>;
  return entitlement.included ? <Badge>Coming soon</Badge> : <Badge tone="amber">Not in your plan</Badge>;
}

function ModuleCard({ module, entitlement }: { module: Module; entitlement?: Entitlement }) {
  const body = (
    <>
      <div className="flex items-start justify-between gap-2">
        <h3 className="text-sm font-semibold text-slate-900">{module.title}</h3>
        {module.feature && badgeFor(entitlement)}
      </div>
      <p className="mt-1 text-sm text-slate-500">{module.description}</p>
    </>
  );
  const cls = "block rounded-xl bg-white p-5 shadow-xs ring-1 ring-slate-200";
  return module.to ? (
    <Link to={module.to} className={`${cls} hover:ring-brand-300`}>
      {body}
    </Link>
  ) : (
    <div className={`${cls} opacity-80`} aria-disabled="true">
      {body}
    </div>
  );
}

export function ModuleCards() {
  const { can, canAny } = useAuth();
  const entitlements = useEntitlements();
  const byKey = new Map((entitlements.data ?? []).map((e) => [e.feature_key, e]));
  const isAdmin = canAny(...ADMIN_PERMISSIONS);
  const live = [
    ...ADMIN_LIVE.filter((m) => canAny(...m.anyOf)),
    ...(can(Perm.BILLING_READ)
      ? [{ title: "Subscription", description: "Your plan, usage and invoices.", to: "/admin/subscription" }]
      : []),
  ];
  const planned = isAdmin ? ADMIN_PLANNED : EMPLOYEE_PLANNED;

  return (
    <section aria-labelledby="modules-heading" className="space-y-4">
      <h2 id="modules-heading" className="text-base font-semibold text-slate-900">
        {isAdmin ? "Administration" : "Coming soon"}
      </h2>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {live.map((m) => (
          <ModuleCard key={m.title} module={m} />
        ))}
        {planned.map((m) => (
          <ModuleCard key={m.title} module={m} entitlement={m.feature ? byKey.get(m.feature) : undefined} />
        ))}
      </div>
    </section>
  );
}

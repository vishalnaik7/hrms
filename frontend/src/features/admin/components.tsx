import clsx from "clsx";
import { NavLink } from "react-router";

import { ApiError } from "@/api/client";
import { Badge } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import type { AccountStatus, InvitationStatus, OrgStatus } from "@/types/api";
import { Perm, type Permission } from "@/utils/permissions";

interface Tab {
  to: string;
  label: string;
  anyOf: Permission[];
  end?: boolean;
}

/** Sub-navigation inside an administration section; tabs follow the user's permissions. */
export function SectionTabs({ label, tabs }: { label: string; tabs: Tab[] }) {
  const { canAny } = useAuth();
  const visible = tabs.filter((t) => canAny(...t.anyOf));
  if (visible.length < 2) return null;
  return (
    <nav aria-label={label} className="mb-6 flex gap-1 overflow-x-auto border-b border-slate-200">
      {visible.map((t) => (
        <NavLink
          key={t.to}
          to={t.to}
          end={t.end}
          className={({ isActive }) =>
            clsx(
              "-mb-px shrink-0 border-b-2 px-3 py-2 text-sm font-medium whitespace-nowrap",
              isActive ? "border-brand-600 text-brand-700" : "border-transparent text-slate-500 hover:text-slate-800",
            )
          }
        >
          {t.label}
        </NavLink>
      ))}
    </nav>
  );
}

export function AccessTabs() {
  return (
    <SectionTabs
      label="Users and access"
      tabs={[
        { to: "/admin/users", label: "Users", anyOf: [Perm.USERS_READ] },
        { to: "/admin/invitations", label: "Invitations", anyOf: [Perm.USERS_READ] },
        { to: "/admin/roles", label: "Roles & permissions", anyOf: [Perm.ROLES_READ] },
        { to: "/admin/imports", label: "Bulk import", anyOf: [Perm.USERS_INVITE] },
      ]}
    />
  );
}

export function OrgTabs() {
  return (
    <SectionTabs
      label="Organisation"
      tabs={[
        { to: "/admin/organisation", label: "Structure", end: true, anyOf: [Perm.ORG_READ] },
        { to: "/admin/departments", label: "Departments", anyOf: [Perm.ORG_DEPARTMENTS_MANAGE] },
        { to: "/admin/locations", label: "Locations", anyOf: [Perm.ORG_LOCATIONS_MANAGE] },
        { to: "/admin/teams", label: "Teams", anyOf: [Perm.ORG_TEAMS_MANAGE] },
      ]}
    />
  );
}

export const ACCOUNT_STATUS: Record<AccountStatus, { label: string; tone: "green" | "amber" | "red" | "gray" | "indigo" }> = {
  active: { label: "Active", tone: "green" },
  invited: { label: "Invited", tone: "indigo" },
  pending_verification: { label: "Pending verification", tone: "amber" },
  locked: { label: "Locked", tone: "red" },
  deactivated: { label: "Deactivated", tone: "gray" },
};

export function AccountStatusBadge({ status }: { status: AccountStatus }) {
  const meta = ACCOUNT_STATUS[status];
  return <Badge tone={meta.tone}>{meta.label}</Badge>;
}

const INVITATION_TONES: Record<InvitationStatus, "green" | "indigo" | "gray" | "amber"> = {
  pending: "indigo",
  accepted: "green",
  revoked: "gray",
  expired: "amber",
};

export function InvitationStatusBadge({ status }: { status: InvitationStatus }) {
  return <Badge tone={INVITATION_TONES[status]}>{status[0]!.toUpperCase() + status.slice(1)}</Badge>;
}

export function OrgStatusBadge({ status }: { status: OrgStatus }) {
  return status === "active" ? <Badge tone="green">Active</Badge> : <Badge>Inactive</Badge>;
}

/** The API's message (with field details) or a generic fallback. */
export function errorMessage(e: unknown, fallback: string): string {
  if (!(e instanceof ApiError)) return fallback;
  const fields = e.details.filter((d) => d.message && d.field && d.field !== "row").map((d) => `${d.field}: ${d.message}`);
  return fields.length ? `${e.message} (${fields.join("; ")})` : e.message;
}

export const tableHeader = "px-4 py-3 text-left text-xs font-semibold tracking-wide text-slate-600 uppercase";

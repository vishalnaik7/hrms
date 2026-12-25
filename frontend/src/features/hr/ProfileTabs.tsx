import { lazy, Suspense, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";

import { TabPanel, Tabs, type TabItem } from "@/components/feedback";
import { Badge, Card, EmptyState } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { useEntitlements } from "@/features/entitlements/EntitlementGate";
import { CHECKLIST_STATUS } from "@/features/hr/ChecklistPages";
import { useChecklists } from "@/features/hr/hooks";
import { ActivityPanel, DocumentsPanel } from "@/features/hr/ProfilePanels";
import type { ChecklistKind, Employee } from "@/types/api";
import { formatDate } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const TimelinePanel = lazy(() => import("@/features/strength/TimelinePanel").then((m) => ({ default: m.TimelinePanel })));
const EmergencyContactsCard = lazy(() => import("@/features/people/PeoplePages").then((m) => ({ default: m.EmergencyContactsCard })));
const BankAccountCard = lazy(() => import("@/features/people/PeoplePages").then((m) => ({ default: m.BankAccountCard })));
const EmployeeAssetsPanel = lazy(() => import("@/features/strength/AssetPages").then((m) => ({ default: m.EmployeeAssetsPanel })));

function useFeature(key: string) {
  const ents = useEntitlements();
  return !!ents.data?.find((e) => e.feature_key === key)?.allowed;
}

function LifecyclePanel({ employee }: { employee: Employee }) {
  const { can } = useAuth();
  const kinds: ChecklistKind[] = [];
  if (can(Perm.ONBOARDING_READ) || can(Perm.ONBOARDING_MANAGE)) kinds.push("onboarding");
  if (can(Perm.OFFBOARDING_READ) || can(Perm.OFFBOARDING_MANAGE)) kinds.push("offboarding");
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      {kinds.map((kind) => (
        <KindRecords key={kind} kind={kind} employee={employee} />
      ))}
    </div>
  );
}

function KindRecords({ kind, employee }: { kind: ChecklistKind; employee: Employee }) {
  // Records are found by employee code (the list search covers name, e-mail and code).
  const list = useChecklists(kind, { q: employee.employee_code, page_size: 10 });
  const rows = (list.data?.items ?? []).filter((r) => r.employee.id === employee.id);
  return (
    <Card title={kind === "onboarding" ? "Onboarding" : "Offboarding"}>
      {list.isLoading ? (
        <p className="text-sm text-slate-500">Loading…</p>
      ) : !rows.length ? (
        <p className="text-sm text-slate-500">No {kind} records.</p>
      ) : (
        <ul className="divide-y divide-slate-100 text-sm">
          {rows.map((r) => (
            <li key={r.id} className="flex items-center justify-between gap-2 py-2">
              <Link to={`/${kind}/${r.id}`} className="text-brand-700 hover:underline">
                {kind === "onboarding" ? `Started ${formatDate(r.start_date)}` : `Exit ${formatDate(r.exit_date)}`}
              </Link>
              <span className="flex items-center gap-2">
                <span className="text-xs text-slate-500 tabular-nums">
                  {r.progress.completed}/{r.progress.total}
                </span>
                <Badge tone={CHECKLIST_STATUS[r.status].tone}>{CHECKLIST_STATUS[r.status].label}</Badge>
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

/** Profile sections as tabs; each tab appears only when the viewer may use it. */
export function ProfileTabs({ employee, overview, isSelf }: { employee: Employee; overview: ReactNode; isSelf: boolean }) {
  const { canAny, user } = useAuth();
  const [params, setParams] = useSearchParams();
  const documents = useFeature("core.employee_documents");
  const tabs: TabItem[] = [{ id: "overview", label: "Overview" }];
  if (documents && (isSelf || canAny(Perm.DOCUMENTS_READ, Perm.DOCUMENTS_UPLOAD))) tabs.push({ id: "documents", label: "Documents" });
  const directory = useFeature("core.employee_directory");
  if (directory && (isSelf || canAny(Perm.EMPLOYEES_READ_ALL, Perm.PAYROLL_READ))) tabs.push({ id: "personal", label: "Personal" });
  if (!isSelf && canAny(Perm.ONBOARDING_READ, Perm.ONBOARDING_MANAGE, Perm.OFFBOARDING_READ, Perm.OFFBOARDING_MANAGE))
    tabs.push({ id: "lifecycle", label: "Onboarding & exit" });
  if (isSelf || canAny(Perm.EMPLOYEES_READ_ALL, Perm.EMPLOYEES_UPDATE)) tabs.push({ id: "activity", label: "Activity" });
  const timeline = useFeature("strength.employee_timeline");
  if (timeline && (isSelf ? canAny(Perm.TIMELINE_READ_SELF) : canAny(Perm.TIMELINE_READ))) tabs.push({ id: "timeline", label: "Timeline" });
  const assets = useFeature("strength.asset_tracking");
  if (assets && (isSelf ? canAny(Perm.ASSETS_READ_SELF) : canAny(Perm.ASSETS_READ, Perm.ASSETS_MANAGE))) tabs.push({ id: "assets", label: "Assets" });
  const requested = params.get("tab") ?? "overview";
  const active = tabs.some((t) => t.id === requested) ? requested : "overview";

  return (
    <>
      {tabs.length > 1 && (
        <Tabs
          label="Profile sections"
          tabs={tabs}
          active={active}
          onChange={(id) => setParams(id === "overview" ? {} : { tab: id }, { replace: true })}
        />
      )}
      <TabPanel id={active}>
        {active === "overview" && overview}
        {active === "documents" && <DocumentsPanel employeeId={employee.id} isSelf={isSelf} />}
        {active === "personal" && (
          <Suspense fallback={null}>
          <div className="grid gap-6 lg:grid-cols-2">
            {(isSelf || canAny(Perm.EMPLOYEES_READ_ALL)) && <EmergencyContactsCard employeeId={employee.id} editable={isSelf || canAny(Perm.EMPLOYEES_UPDATE)} />}
            {(isSelf || canAny(Perm.PAYROLL_READ)) && <BankAccountCard employeeId={employee.id} editable={isSelf || canAny(Perm.PAYROLL_PROCESS)} />}
          </div>
          </Suspense>
        )}
        {active === "lifecycle" && <LifecyclePanel employee={employee} />}
        {active === "activity" && <ActivityPanel employeeId={employee.id} timezone={user?.tenant?.timezone} />}
        <Suspense fallback={null}>
          {active === "timeline" && <TimelinePanel employeeId={isSelf ? undefined : employee.id} />}
          {active === "assets" && <EmployeeAssetsPanel employeeId={isSelf ? undefined : employee.id} />}
        </Suspense>
        {!["overview", "documents", "personal", "lifecycle", "activity", "timeline", "assets"].includes(active) && <EmptyState title="Nothing here" />}
      </TabPanel>
    </>
  );
}

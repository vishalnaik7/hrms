import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { dashboardApi } from "@/api/endpoints";
import { Card, ErrorState, LoadingState, PageHeader, StatTile } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { BarChartCard } from "@/features/dashboard/BarChartCard";
import { ModuleCards } from "@/features/dashboard/ModuleCards";
import { EmployeeHome } from "@/features/ess/EmployeeHome";
import { HrKpis, LatestAnnouncements, MyTasksCard } from "@/features/hr/DashboardWidgets";
import { EmployeeTable } from "@/features/employees/EmployeeTable";
import { EMPLOYMENT_TYPE_LABELS, formatDate, STATUS_LABELS } from "@/utils/format";
import { Perm } from "@/utils/permissions";
import type { EmployeeStatus, EmploymentType } from "@/types/api";

function CompanySection() {
  const { data, isLoading, error, refetch } = useQuery({ queryKey: ["dashboard", "company"], queryFn: dashboardApi.company });
  if (isLoading) return <LoadingState label="Loading workforce analytics…" />;
  if (error || !data) return <ErrorState error={error} onRetry={() => refetch()} />;
  return (
    <section aria-labelledby="org-heading" className="space-y-6">
      <h2 id="org-heading" className="text-base font-semibold text-slate-900">
        Company overview
      </h2>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
        <StatTile label="Headcount" value={data.headcount} hint="Excludes exited and archived" />
        <StatTile label="Active" value={data.active} />
        <StatTile label="On probation" value={data.probation} />
        <StatTile label="Serving notice" value={data.on_notice} />
        <StatTile label="Joined in last 30 days" value={data.new_joiners_30d} />
      </div>
      <BarChartCard title="New joiners per month" data={data.joiners_by_month} orientation="vertical" valueLabel="Joiners" exportName="joiners-by-month" />
      <div className="grid gap-6 lg:grid-cols-2">
        <BarChartCard title="Headcount by department" data={data.by_department} exportName="headcount-by-department" />
        <BarChartCard title="Headcount by location" data={data.by_location} exportName="headcount-by-location" />
      </div>
      <BarChartCard
        title="Headcount by employment type"
        data={data.by_employment_type.map((b) => ({ ...b, label: EMPLOYMENT_TYPE_LABELS[b.label as EmploymentType] ?? b.label }))}
        exportName="headcount-by-employment-type"
      />
      <p className="text-xs text-slate-400">Figures refreshed {formatDate(data.generated_at)}; cached for up to a minute.</p>
    </section>
  );
}

function TeamSection() {
  const { data, isLoading, error, refetch } = useQuery({ queryKey: ["dashboard", "team"], queryFn: dashboardApi.team });
  if (isLoading) return <LoadingState label="Loading your team…" />;
  if (error || !data) return <ErrorState error={error} onRetry={() => refetch()} />;
  return (
    <section aria-labelledby="team-heading" className="space-y-6">
      <h2 id="team-heading" className="text-base font-semibold text-slate-900">
        My team
      </h2>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatTile label="People in my reporting line" value={data.team_size} />
        <StatTile label="Direct reports" value={data.direct_reports} />
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <BarChartCard
          title="Team by status"
          data={data.by_status.map((b) => ({ ...b, label: STATUS_LABELS[b.label as EmployeeStatus] ?? b.label }))}
          exportName="team-by-status"
        />
        <BarChartCard title="Team by designation" data={data.by_designation} exportName="team-by-designation" />
      </div>
      <Card title="Direct reports" actions={<Link to="/employees" className="text-sm font-medium text-brand-700 hover:text-brand-800">View all</Link>}>
        {data.direct_report_list.length ? (
          <div className="-m-5">
            <EmployeeTable rows={data.direct_report_list} sort="name" order="asc" />
          </div>
        ) : (
          <p className="text-sm text-slate-500">You have no direct reports.</p>
        )}
      </Card>
    </section>
  );
}

export function DashboardPage() {
  const { user, can } = useAuth();
  const firstName = user?.employee?.full_name.split(" ")[0];
  return (
    <>
      <PageHeader title={firstName ? `Welcome back, ${firstName}` : "Dashboard"} description={user?.tenant?.name} />
      <div className="space-y-10">
        {user?.employee && <EmployeeHome />}
        <HrKpis />
        <div className="grid gap-6 lg:grid-cols-2 empty:hidden">
          <MyTasksCard />
          <LatestAnnouncements />
        </div>
        <ModuleCards />
        {can(Perm.DASHBOARD_ORG) && <CompanySection />}
        {can(Perm.DASHBOARD_TEAM) && <TeamSection />}
      </div>
    </>
  );
}

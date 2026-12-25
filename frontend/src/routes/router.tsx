import { lazy, Suspense, type ComponentType } from "react";
import { createBrowserRouter, Navigate, type RouteObject } from "react-router";

import { AccountPage } from "@/features/account/AccountPage";
import { AuditLogPage } from "@/features/admin/AuditLogPage";
import { AcceptInvitationPage } from "@/features/auth/AcceptInvitationPage";
import { LoginPage } from "@/features/auth/LoginPage";
import { ForgotPasswordPage, ResetPasswordPage, VerifyEmailPage } from "@/features/auth/RecoveryPages";
import { RegisterCompanyPage } from "@/features/company-registration/RegisterCompanyPage";
import { EntitlementGate } from "@/features/entitlements/EntitlementGate";
import { EmployeeDirectoryPage } from "@/features/employees/EmployeeDirectoryPage";
import { CreateEmployeePage, EditEmployeePage } from "@/features/employees/EmployeeFormPages";
import { EmployeeProfilePage } from "@/features/employees/EmployeeProfilePage";
import { LandingPage } from "@/features/landing/LandingPage";
import { PricingPage } from "@/features/landing/PricingPage";
import {
  PlatformAuditPage,
  PlatformLayout,
  PlatformOverviewPage,
  TenantDetailPage,
  TenantsPage,
} from "@/features/platform-owner/PlatformPages";
import { MyProfilePage } from "@/features/profile/MyProfilePage";
import { TenantInactivePage } from "@/features/tenancy/HostPages";
import { isTenantHost } from "@/features/tenancy/HostProvider";
import { LoadingState } from "@/components/ui";
import { AppLayout } from "@/layouts/AppLayout";
import { ForbiddenPage, NotFoundPage } from "@/pages/StatusPages";
import { RequireAuth, RequirePermission, RequireScope } from "@/routes/guards";
import type { HostInfo } from "@/types/api";
import {
  ADMIN_PERMISSIONS,
  APPROVER_PERMISSIONS,
  ASSET_PERMISSIONS,
  TEMPLATE_PERMISSIONS,
  TRAVEL_PERMISSIONS,
  VERIFICATION_ADMIN_PERMISSIONS,
  EXPENSE_PERMISSIONS,
  Perm,
  TIME_SETTINGS_PERMISSIONS,
  type Permission,
} from "@/utils/permissions";

const guarded = (anyOf: Permission[], element: React.ReactNode) => (
  <RequirePermission anyOf={anyOf}>
    <Suspense fallback={<LoadingState />}>{element}</Suspense>
  </RequirePermission>
);

/** Code-split pages used by few people (billing, platform catalogue) out of the main bundle. */
function page<M extends Record<string, unknown>>(loader: () => Promise<M>, name: keyof M) {
  return lazy(() => loader().then((m) => ({ default: m[name] as ComponentType })));
}
const SubscriptionPage = page(() => import("@/features/company-admin/subscription/SubscriptionPage"), "SubscriptionPage");
const SimulatedCheckoutPage = page(() => import("@/features/company-admin/subscription/SimulatedCheckoutPage"), "SimulatedCheckoutPage");
const PlansPage = page(() => import("@/features/platform-owner/billing/PlansPages"), "PlansPage");
const PlanEditorPage = page(() => import("@/features/platform-owner/billing/PlansPages"), "PlanEditorPage");
const PlanDetailPage = page(() => import("@/features/platform-owner/billing/PlansPages"), "PlanDetailPage");
const FeaturesPage = page(() => import("@/features/platform-owner/billing/PlansPages"), "FeaturesPage");
const BillingOverviewPage = page(() => import("@/features/platform-owner/billing/SubscriptionsPages"), "BillingOverviewPage");
const TaxRatesPage = page(() => import("@/features/platform-owner/billing/TaxRefundPages"), "TaxRatesPage");
const SubscriptionsPage = page(() => import("@/features/platform-owner/billing/SubscriptionsPages"), "SubscriptionsPage");
const SubscriptionDetailPage = page(() => import("@/features/platform-owner/billing/SubscriptionsPages"), "SubscriptionDetailPage");
// Company administration (Phase 3): used by administrators only.
const AdminOverviewPage = page(() => import("@/features/admin/AdminOverviewPage"), "AdminOverviewPage");
const CompanyProfilePage = page(() => import("@/features/admin/CompanyProfilePage"), "CompanyProfilePage");
const CompanySettingsPage = page(() => import("@/features/admin/CompanySettingsPage"), "CompanySettingsPage");
const UsersPage = page(() => import("@/features/admin/UsersPage"), "UsersPage");
const UserDetailPage = page(() => import("@/features/admin/UserDetailPage"), "UserDetailPage");
const InvitationsPage = page(() => import("@/features/admin/InvitationsPage"), "InvitationsPage");
const RolesPage = page(() => import("@/features/admin/RolesPage"), "RolesPage");
const RoleEditorPage = page(() => import("@/features/admin/RoleEditorPage"), "RoleEditorPage");
const ImportsPage = page(() => import("@/features/admin/ImportsPage"), "ImportsPage");
const OrgStructurePage = page(() => import("@/features/org/OrgStructurePage"), "OrgStructurePage");
const DepartmentsPage = page(() => import("@/features/org/DepartmentsPage"), "DepartmentsPage");
const LocationsPage = page(() => import("@/features/org/LocationsPage"), "LocationsPage");
const TeamsPage = page(() => import("@/features/org/TeamsPage"), "TeamsPage");
// Foundation HR modules (Phase 4).
const ChecklistListPage = lazy(() => import("@/features/hr/ChecklistPages").then((m) => ({ default: m.ChecklistListPage })));
const ChecklistDetailPage = lazy(() => import("@/features/hr/ChecklistPages").then((m) => ({ default: m.ChecklistDetailPage })));
const NotificationsPage = page(() => import("@/features/hr/CommunicationPages"), "NotificationsPage");
const AnnouncementsPage = page(() => import("@/features/hr/CommunicationPages"), "AnnouncementsPage");
const ReportsPage = page(() => import("@/features/hr/ReportsPage"), "ReportsPage");
// Time, leave, payroll and expenses (Phase 5).
const AttendancePage = page(() => import("@/features/time/AttendancePage"), "AttendancePage");
const LeavePage = page(() => import("@/features/time/LeavePage"), "LeavePage");
const ApprovalsPage = page(() => import("@/features/time/ApprovalsPage"), "ApprovalsPage");
const TimeSettingsPage = page(() => import("@/features/time/TimeSettingsPage"), "TimeSettingsPage");
const PayrollPage = page(() => import("@/features/payroll/PayrollPages"), "PayrollPage");
const PayrollRunPage = page(() => import("@/features/payroll/PayrollPages"), "PayrollRunPage");
const PayslipsPage = page(() => import("@/features/payroll/PayslipPages"), "PayslipsPage");
const PayslipPage = page(() => import("@/features/payroll/PayslipPages"), "PayslipPage");
const StatutoryPage = page(() => import("@/features/statutory/StatutoryPages"), "StatutoryPage");
// Loans, advances, arrears and Full & Final settlement (Phase 3).
const LoansPage = page(() => import("@/features/settlement/SettlementPages"), "LoansPage");
const AdvancesPage = page(() => import("@/features/settlement/SettlementPages"), "AdvancesPage");
const ArrearsPage = page(() => import("@/features/settlement/SettlementPages"), "ArrearsPage");
const SettlementsPage = page(() => import("@/features/settlement/SettlementPages"), "SettlementsPage");
const MySettlementPage = page(() => import("@/features/settlement/SettlementPages"), "MySettlementPage");
// Operations, notification settings, assistant tools and platform operations (Phase 15).
const OperationsDashboardPage = page(() => import("@/features/operations/OperationsPages"), "OperationsDashboardPage");
const NotificationSettingsPage = page(() => import("@/features/operations/OperationsPages"), "NotificationSettingsPage");
const AiOperationsPage = page(() => import("@/features/operations/OperationsPages"), "AiOperationsPage");
const PlatformOperationsPage = page(() => import("@/features/platform-owner/OperationsPages"), "PlatformOperationsPage");
const PlatformFlagsPage = page(() => import("@/features/platform-owner/OperationsPages"), "PlatformFlagsPage");
const PlatformIncidentsPage = page(() => import("@/features/platform-owner/OperationsPages"), "PlatformIncidentsPage");
// Phase 20: platform security.
const PlatformSecurityPage = page(() => import("@/features/platform-owner/SecurityPages"), "PlatformSecurityPage");
const ExpensesPage = page(() => import("@/features/expenses/ExpensePages"), "ExpensesPage");
const ExpenseClaimPage = page(() => import("@/features/expenses/ExpensePages"), "ExpenseClaimPage");
// Employee self-service and experience (Phase 6).
const MyOnboardingPage = page(() => import("@/features/ess/ExperiencePages"), "MyOnboardingPage");
const PollsPage = page(() => import("@/features/ess/ExperiencePages"), "PollsPage");
const RecognitionPage = page(() => import("@/features/ess/ExperiencePages"), "RecognitionPage");
// Strength plan (Phase 7).
const TemplatesPage = page(() => import("@/features/strength/TemplatePages"), "TemplatesPage");
const TemplateEditorPage = page(() => import("@/features/strength/TemplatePages"), "TemplateEditorPage");
const ChecklistInsightsPage = lazy(() => import("@/features/strength/TemplatePages").then((m) => ({ default: m.ChecklistInsightsPage })));
const TravelPage = page(() => import("@/features/strength/TravelPages"), "TravelPage");
const TravelDetailPage = page(() => import("@/features/strength/TravelPages"), "TravelDetailPage");
const AssetsPage = page(() => import("@/features/strength/AssetPages"), "AssetsPage");
const AssetDetailPage = page(() => import("@/features/strength/AssetPages"), "AssetDetailPage");
const MyAssetsPage = page(() => import("@/features/strength/AssetPages"), "MyAssetsPage");
const OrgChangesPage = page(() => import("@/features/governance/OrgChangesPage"), "OrgChangesPage");
const PrivacyPage = page(() => import("@/features/governance/PrivacyPage"), "PrivacyPage");
// Phase 18
const LeaveYearPage = page(() => import("@/features/phase18/LeaveYearPage"), "LeaveYearPage");
const StatutoryValidationPage = page(() => import("@/features/phase18/StatutoryValidationPage"), "StatutoryValidationPage");
const CompensationPage = page(() => import("@/features/phase18/CompensationPages"), "CompensationPage");
const CompensationCyclePage = page(() => import("@/features/phase18/CompensationPages"), "CompensationCyclePage");
const MyRevisionLettersPage = page(() => import("@/features/phase18/CompensationPages"), "MyRevisionLettersPage");
const TimesheetsPage = page(() => import("@/features/phase18/TimesheetsPage"), "TimesheetsPage");
const FeedbackPage = page(() => import("@/features/phase18/FeedbackPages"), "FeedbackPage");
const OneOnOnesPage = page(() => import("@/features/phase18/FeedbackPages"), "OneOnOnesPage");
const OneOnOnePage = page(() => import("@/features/phase18/FeedbackPages"), "OneOnOnePage");
const RecruitmentAnalyticsPage = page(() => import("@/features/phase18/RecruitmentAnalyticsPage"), "RecruitmentAnalyticsPage");
const GrievancesPage = page(() => import("@/features/phase18/GrievancePages"), "GrievancesPage");
const GrievanceCasePage = page(() => import("@/features/phase18/GrievancePages"), "GrievanceCasePage");
const RostersPage = page(() => import("@/features/phase19/RosterPages"), "RostersPage");
const RosterDetailPage = page(() => import("@/features/phase19/RosterPages"), "RosterDetailPage");
const MySchedulePage = page(() => import("@/features/phase19/RosterPages"), "MySchedulePage");
const BiometricPage = page(() => import("@/features/phase19/BiometricPage"), "BiometricPage");
const CompOffPage = page(() => import("@/features/phase19/CompOffPage"), "CompOffPage");
const CareersSettingsPage = page(() => import("@/features/phase19/CareersPages"), "CareersSettingsPage");
const JobBoardsPage = page(() => import("@/features/phase19/ChannelsPages"), "JobBoardsPage");
const AtsPage = page(() => import("@/features/phase19/ChannelsPages"), "AtsPage");
const SuccessionPage = page(() => import("@/features/phase19/TalentPages"), "SuccessionPage");
const TalentGridPage = page(() => import("@/features/phase19/TalentPages"), "TalentGridPage");
const CareerPathsPage = page(() => import("@/features/phase19/TalentPages"), "CareerPathsPage");
const LearningPathsPage = page(() => import("@/features/phase19/LearningExtrasPages"), "LearningPathsPage");
const CourseDetailPage = page(() => import("@/features/phase19/LearningExtrasPages"), "CourseDetailPage");
const HelpdeskPage = page(() => import("@/features/phase19/ServicePages"), "HelpdeskPage");
const TicketPage = page(() => import("@/features/phase19/ServicePages"), "TicketPage");
const LettersPage = page(() => import("@/features/phase19/ServicePages"), "LettersPage");
// Phase 19, batch 4.
const BankFilesPage = page(() => import("@/features/phase19/PayrollExportPages"), "BankFilesPage");
const GlJournalPage = page(() => import("@/features/phase19/PayrollExportPages"), "GlJournalPage");
const ReceiptsPage = page(() => import("@/features/phase19/ExpenseExtrasPages"), "ReceiptsPage");
const MileagePage = page(() => import("@/features/phase19/ExpenseExtrasPages"), "MileagePage");
const PublicCareersPage = page(() => import("@/features/phase19/CareersPages"), "PublicCareersPage");
const PublicJobPage = page(() => import("@/features/phase19/CareersPages"), "PublicJobPage");
const PublicStatusPage = page(() => import("@/features/phase19/CareersPages"), "PublicStatusPage");
const AnalyticsPage = page(() => import("@/features/strength/AnalyticsPage"), "AnalyticsPage");
const MyTimelinePage = page(() => import("@/features/strength/TimelinePanel"), "MyTimelinePage");
const SurveysManagePage = page(() => import("@/features/strength/SurveyPages"), "SurveysManagePage");
const SurveyManageDetailPage = page(() => import("@/features/strength/SurveyPages"), "SurveyManageDetailPage");
const MySurveysPage = page(() => import("@/features/strength/SurveyPages"), "MySurveysPage");
const PoliciesPage = page(() => import("@/features/people/PeoplePages"), "PoliciesPage");
const RecruitmentPage = page(() => import("@/features/recruitment/RecruitmentPages"), "RecruitmentPage");
const RequisitionPage = page(() => import("@/features/recruitment/RecruitmentPages"), "RequisitionPage");
const CandidatePage = page(() => import("@/features/recruitment/RecruitmentPages"), "CandidatePage");
const InterviewPage = page(() => import("@/features/recruitment/RecruitmentPages"), "InterviewPage");
const ProjectsPage = page(() => import("@/features/projects/ProjectPages"), "ProjectsPage");
const ProjectPage = page(() => import("@/features/projects/ProjectPages"), "ProjectPage");
const TaskPage = page(() => import("@/features/projects/ProjectPages"), "TaskPage");
const MyTasksPage = page(() => import("@/features/projects/ProjectPages"), "MyTasksPage");
const AssistantPage = page(() => import("@/features/assistant/AssistantPages"), "AssistantPage");
const AssistantAdminPage = page(() => import("@/features/assistant/AssistantPages"), "AssistantAdminPage");
const EnterpriseDashboardPage = page(() => import("@/features/enterprise/Phase11Pages"), "EnterpriseDashboardPage");
const IntegrationsPage = page(() => import("@/features/enterprise/Phase11Pages"), "IntegrationsPage");
const PerformancePage = page(() => import("@/features/performance/PerformancePages"), "PerformancePage");
const ReviewPage = page(() => import("@/features/performance/PerformancePages"), "ReviewPage");
const PlanPage = page(() => import("@/features/performance/PerformancePages"), "PlanPage");
const PerformanceAdminPage = page(() => import("@/features/performance/PerformancePages"), "PerformanceAdminPage");
const LearningPage = page(() => import("@/features/learning/LearningPages"), "LearningPage");
const EngagementPage = page(() => import("@/features/learning/LearningPages"), "EngagementPage");
const DeclarationsPage = page(() => import("@/features/people/PeoplePages"), "DeclarationsPage");
const SurveyAnswerPage = page(() => import("@/features/strength/SurveyPages"), "SurveyAnswerPage");
const ReportLibraryPage = page(() => import("@/features/strength/ReportLibraryPage"), "ReportLibraryPage");
const RemindersPage = page(() => import("@/features/strength/ReportLibraryPage"), "RemindersPage");
const VerificationPage = page(() => import("@/features/strength/VerificationPages"), "VerificationPage");
const SecuritySettingsPage = page(() => import("@/features/strength/SecurityPages"), "SecuritySettingsPage");
const SsoCompletePage = page(() => import("@/features/strength/SecurityPages"), "SsoCompletePage");
const SignaturesPage = page(() => import("@/features/strength/SignaturePages"), "SignaturesPage");
// Growth plan (Phase 8)
const WorkflowsPage = page(() => import("@/features/growth/WorkflowPages"), "WorkflowsPage");
const WorkflowEditorPage = page(() => import("@/features/growth/WorkflowPages"), "WorkflowEditorPage");
const WorkflowApprovalsPage = page(() => import("@/features/growth/WorkflowPages"), "WorkflowApprovalsPage");
const ReportBuilderPage = page(() => import("@/features/growth/ReportBuilderPage"), "ReportBuilderPage");
const HeadcountPage = page(() => import("@/features/growth/HeadcountPages"), "HeadcountPage");
const ScenarioPage = page(() => import("@/features/growth/HeadcountPages"), "ScenarioPage");
const PreboardingListPage = page(() => import("@/features/growth/PreboardingPages"), "PreboardingListPage");
const PreboardingDetailPage = page(() => import("@/features/growth/PreboardingPages"), "PreboardingDetailPage");
const PreboardingPortalPage = page(() => import("@/features/growth/PortalPage"), "PreboardingPortalPage");

/** Explains "not in your plan" / "subscription inactive" instead of showing API errors. */
const directory = (element: React.ReactNode) => <EntitlementGate feature="core.employee_directory">{element}</EntitlementGate>;
const orgFeature = (element: React.ReactNode) => <EntitlementGate feature="core.org_structure">{element}</EntitlementGate>;
const feature = (key: string, element: React.ReactNode) => (
  <EntitlementGate feature={key}>
    <Suspense fallback={<LoadingState />}>{element}</Suspense>
  </EntitlementGate>
);

/** Account recovery works the same on company hosts and the platform console. */
const recoveryRoutes: RouteObject[] = [
  { path: "/forgot-password", element: <ForgotPasswordPage /> },
  { path: "/reset-password", element: <ResetPasswordPage /> },
  { path: "/verify-email", element: <VerifyEmailPage /> },
];

/** The public apex (e.g. connecthivecrm.com): marketing entry and company registration. */
export const apexRoutes: RouteObject[] = [
  { path: "/", element: <LandingPage /> },
  { path: "/register", element: <RegisterCompanyPage /> },
  { path: "/pricing", element: <PricingPage /> },
  { path: "*", element: <NotFoundPage /> },
];

/** A company's own address (e.g. acme.connecthivecrm.com). */
export function tenantRoutes(companyName: string | null): RouteObject[] {
  return [
    { path: "/login", element: <LoginPage companyName={companyName} /> },
    { path: "/accept-invitation", element: <AcceptInvitationPage /> },
    // Phase 19: the public career page (no sign-in; the API shows only published jobs' safe fields).
    { path: "/careers", element: <Suspense fallback={<LoadingState />}><PublicCareersPage /></Suspense> },
    { path: "/careers/jobs/:id", element: <Suspense fallback={<LoadingState />}><PublicJobPage /></Suspense> },
    { path: "/careers/status", element: <Suspense fallback={<LoadingState />}><PublicStatusPage /></Suspense> },
    { path: "/sso/complete", element: <Suspense fallback={<LoadingState />}><SsoCompletePage /></Suspense> },
    // Future joiners (no HRMS account): their own token from the e-mailed link.
    { path: "/preboarding/portal", element: <Suspense fallback={<LoadingState />}><PreboardingPortalPage /></Suspense> },
    ...recoveryRoutes,
    {
      element: <RequireAuth />,
      children: [
        {
          path: "billing/simulated-checkout",
          element: (
            <RequireScope scope="tenant">
              {guarded([Perm.BILLING_MANAGE], <SimulatedCheckoutPage />)}
            </RequireScope>
          ),
        },
        {
          element: (
            <RequireScope scope="tenant">
              <AppLayout />
            </RequireScope>
          ),
          children: [
            {
              index: true,
              // Charts (Recharts) load only when the dashboard is opened.
              lazy: () => import("@/features/dashboard/DashboardPage").then((m) => ({ Component: m.DashboardPage })),
              HydrateFallback: LoadingState,
            },
            { path: "employees", element: guarded([Perm.EMPLOYEES_READ_ALL, Perm.EMPLOYEES_READ_TEAM], directory(<EmployeeDirectoryPage />)) },
            { path: "employees/new", element: guarded([Perm.EMPLOYEES_CREATE], directory(<CreateEmployeePage />)) },
            // Visibility of a single record is decided by the API (self, team or all).
            { path: "employees/:id", element: directory(<EmployeeProfilePage />) },
            { path: "employees/:id/edit", element: guarded([Perm.EMPLOYEES_UPDATE], directory(<EditEmployeePage />)) },
            { path: "onboarding", element: guarded([Perm.ONBOARDING_READ, Perm.ONBOARDING_MANAGE], feature("core.onboarding", <ChecklistListPage kind="onboarding" />)) },
            // Task owners may open a checklist without the read permission; the API decides.
            { path: "onboarding/:id", element: feature("core.onboarding", <ChecklistDetailPage kind="onboarding" />) },
            { path: "offboarding", element: guarded([Perm.OFFBOARDING_READ, Perm.OFFBOARDING_MANAGE], feature("core.offboarding", <ChecklistListPage kind="offboarding" />)) },
            { path: "offboarding/:id", element: feature("core.offboarding", <ChecklistDetailPage kind="offboarding" />) },
            { path: "notifications", element: feature("core.notifications", <NotificationsPage />) },
            { path: "announcements", element: feature("core.announcements", <AnnouncementsPage />) },
            { path: "reports", element: guarded([Perm.REPORTS_READ], feature("core.basic_hr_reports", <ReportsPage />)) },
            {
              path: "attendance",
              element: guarded([Perm.ATTENDANCE_PUNCH, Perm.ATTENDANCE_READ_ALL, Perm.ATTENDANCE_READ_TEAM], feature("attendance.time_tracking", <AttendancePage />)),
            },
            {
              path: "leave",
              element: guarded([Perm.LEAVE_REQUEST, Perm.LEAVE_APPROVE, Perm.LEAVE_READ_ALL], feature("attendance.leave_management", <LeavePage />)),
            },
            // Each tab's API checks its own module entitlement.
            { path: "approvals", element: guarded(APPROVER_PERMISSIONS, <ApprovalsPage />) },
            { path: "time-settings", element: guarded(TIME_SETTINGS_PERMISSIONS, <TimeSettingsPage />) },
            { path: "payroll", element: guarded([Perm.PAYROLL_READ], feature("payroll.payroll_processing", <PayrollPage />)) },
            { path: "payroll/runs/:id", element: guarded([Perm.PAYROLL_READ], feature("payroll.payroll_processing", <PayrollRunPage />)) },
            { path: "payroll/statutory", element: guarded([Perm.STATUTORY_READ, Perm.TAX_REVIEW, Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_APPROVE], feature("payroll.payroll_processing", <StatutoryPage />)) },
            { path: "payslips", element: guarded([Perm.PAYSLIPS_READ_SELF], feature("payroll.payroll_processing", <PayslipsPage />)) },
            { path: "loans", element: guarded([Perm.LOANS_REQUEST_SELF, Perm.LOANS_APPROVE, Perm.LOANS_READ_ALL, Perm.LOANS_MANAGE, Perm.LOANS_DISBURSE], feature("payroll.payroll_processing", <LoansPage />)) },
            { path: "advances", element: guarded([Perm.ADVANCES_REQUEST_SELF, Perm.ADVANCES_APPROVE, Perm.ADVANCES_READ_ALL, Perm.ADVANCES_MANAGE, Perm.ADVANCES_DISBURSE], feature("payroll.payroll_processing", <AdvancesPage />)) },
            { path: "payroll/arrears", element: guarded([Perm.ARREARS_MANAGE, Perm.ARREARS_APPROVE], feature("payroll.payroll_processing", <ArrearsPage />)) },
            { path: "settlements", element: guarded([Perm.SETTLEMENT_READ, Perm.SETTLEMENT_MANAGE, Perm.SETTLEMENT_REVIEW, Perm.SETTLEMENT_APPROVE, Perm.EXIT_CLEARANCE, Perm.SETTLEMENT_POLICY_MANAGE, Perm.SETTLEMENT_POLICY_APPROVE], feature("payroll.payroll_processing", <SettlementsPage />)) },
            { path: "my-settlement", element: guarded([Perm.PAYSLIPS_READ_SELF], feature("payroll.payroll_processing", <MySettlementPage />)) },
            {
              path: "payslips/:id",
              element: guarded([Perm.PAYSLIPS_READ_SELF, Perm.PAYSLIPS_READ_ALL], feature("payroll.payroll_processing", <PayslipPage />)),
            },
            {
              path: "expenses",
              element: guarded(EXPENSE_PERMISSIONS, feature("expenses.expense_management", <ExpensesPage />)),
            },
            { path: "my-onboarding", element: <Suspense fallback={<LoadingState />}><MyOnboardingPage /></Suspense> },
            { path: "polls", element: guarded([Perm.POLLS_VOTE, Perm.POLLS_MANAGE], feature("ess.company_polls", <PollsPage />)) },
            {
              path: "recognition",
              element: guarded([Perm.RECOGNITION_CREATE, Perm.RECOGNITION_MODERATE], feature("ess.employee_recognition", <RecognitionPage />)),
            },
            { path: "expenses/:id", element: guarded(EXPENSE_PERMISSIONS, feature("expenses.expense_management", <ExpenseClaimPage />)) },
            { path: "admin", element: guarded(ADMIN_PERMISSIONS, <AdminOverviewPage />) },
            { path: "admin/company", element: guarded([Perm.ORG_SETTINGS_MANAGE], <CompanyProfilePage />) },
            { path: "admin/settings", element: guarded([Perm.ORG_SETTINGS_MANAGE], <CompanySettingsPage />) },
            { path: "admin/organisation", element: guarded([Perm.ORG_READ], orgFeature(<OrgStructurePage />)) },
            { path: "admin/departments", element: guarded([Perm.ORG_DEPARTMENTS_MANAGE], orgFeature(<DepartmentsPage />)) },
            { path: "admin/locations", element: guarded([Perm.ORG_LOCATIONS_MANAGE], orgFeature(<LocationsPage />)) },
            { path: "admin/teams", element: guarded([Perm.ORG_TEAMS_MANAGE], orgFeature(<TeamsPage />)) },
            { path: "admin/org-changes", element: guarded([Perm.ORG_CHANGES_MANAGE], orgFeature(<OrgChangesPage />)) },
            { path: "admin/privacy", element: guarded([Perm.PRIVACY_MANAGE, Perm.AUDIT_READ], <PrivacyPage />) },
            // Phase 18
            { path: "leave/year", element: guarded([Perm.LEAVE_REQUEST, Perm.LEAVE_APPROVE, Perm.LEAVE_READ_ALL, Perm.LEAVE_MANAGE], feature("attendance.leave_management", <LeaveYearPage />)) },
            { path: "payroll/statutory/validation", element: guarded([Perm.STATUTORY_READ, Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_APPROVE, Perm.COMPLIANCE_VALIDATE], feature("payroll.payroll_processing", <StatutoryValidationPage />)) },
            { path: "compensation", element: guarded([Perm.COMPENSATION_MANAGE, Perm.COMPENSATION_APPROVE], feature("payroll.payroll_processing", <CompensationPage />)) },
            { path: "compensation/cycles/:id", element: guarded([Perm.COMPENSATION_MANAGE, Perm.COMPENSATION_APPROVE], feature("payroll.payroll_processing", <CompensationCyclePage />)) },
            { path: "revision-letters", element: guarded([Perm.PAYSLIPS_READ_SELF], feature("payroll.payroll_processing", <MyRevisionLettersPage />)) },
            { path: "timesheets", element: guarded([Perm.TIMESHEETS_SUBMIT, Perm.TIMESHEETS_APPROVE, Perm.TIMESHEETS_MANAGE, Perm.PROJECTS_BUDGET], feature("projects.project_management", <TimesheetsPage />)) },
            { path: "feedback", element: guarded([Perm.FEEDBACK_GIVE], feature("performance.performance_reviews", <FeedbackPage />)) },
            { path: "one-on-ones", element: guarded([Perm.ONE_ON_ONES_USE, Perm.PERFORMANCE_READ_ALL], feature("performance.performance_reviews", <OneOnOnesPage />)) },
            { path: "one-on-ones/:id", element: guarded([Perm.ONE_ON_ONES_USE, Perm.PERFORMANCE_READ_ALL], feature("performance.performance_reviews", <OneOnOnePage />)) },
            { path: "rosters", element: guarded([Perm.ROSTERS_MANAGE, Perm.ROSTERS_APPROVE], feature("attendance.shift_management", <RostersPage />)) },
            { path: "rosters/:id", element: guarded([Perm.ROSTERS_MANAGE, Perm.ROSTERS_APPROVE], feature("attendance.shift_management", <RosterDetailPage />)) },
            { path: "my-schedule", element: guarded([Perm.ATTENDANCE_PUNCH], feature("attendance.shift_management", <MySchedulePage />)) },
            { path: "attendance/biometric", element: guarded([Perm.BIOMETRIC_MANAGE], feature("attendance.time_tracking", <BiometricPage />)) },
            { path: "comp-off", element: guarded([Perm.LEAVE_REQUEST, Perm.LEAVE_APPROVE, Perm.LEAVE_MANAGE, Perm.LEAVE_READ_ALL], feature("attendance.leave_management", <CompOffPage />)) },
            { path: "recruitment/careers", element: guarded([Perm.RECRUITMENT_READ, Perm.RECRUITMENT_MANAGE], feature("recruitment.candidate_management", <CareersSettingsPage />)) },
            { path: "recruitment/job-boards", element: guarded([Perm.RECRUITMENT_READ, Perm.RECRUITMENT_MANAGE], feature("recruitment.candidate_management", <JobBoardsPage />)) },
            { path: "recruitment/ats", element: guarded([Perm.ATS_MANAGE], feature("recruitment.candidate_management", <AtsPage />)) },
            { path: "succession", element: guarded([Perm.SUCCESSION_MANAGE, Perm.SUCCESSION_APPROVE], feature("performance.performance_reviews", <SuccessionPage />)) },
            { path: "talent", element: guarded([Perm.TALENT_ASSESS, Perm.TALENT_CALIBRATE], feature("performance.performance_reviews", <TalentGridPage />)) },
            { path: "career-paths", element: feature("performance.performance_reviews", <CareerPathsPage />) },
            { path: "recruitment/analytics", element: feature("recruitment.candidate_management", <RecruitmentAnalyticsPage />) },
            { path: "grievances", element: guarded([Perm.GRIEVANCES_SUBMIT, Perm.GRIEVANCES_MANAGE, Perm.GRIEVANCES_CONFIDENTIAL], <GrievancesPage />) },
            { path: "grievances/:id", element: guarded([Perm.GRIEVANCES_SUBMIT, Perm.GRIEVANCES_MANAGE, Perm.GRIEVANCES_CONFIDENTIAL], <GrievanceCasePage />) },
            { path: "admin/users", element: guarded([Perm.USERS_READ], <UsersPage />) },
            { path: "admin/users/:id", element: guarded([Perm.USERS_READ], <UserDetailPage />) },
            { path: "admin/invitations", element: guarded([Perm.USERS_READ], <InvitationsPage />) },
            { path: "admin/roles", element: guarded([Perm.ROLES_READ], <RolesPage />) },
            { path: "admin/roles/:id", element: guarded([Perm.ROLES_READ], <RoleEditorPage />) },
            { path: "admin/imports", element: guarded([Perm.USERS_INVITE], <ImportsPage />) },
            { path: "admin/subscription", element: guarded([Perm.BILLING_READ], <SubscriptionPage />) },
            { path: "admin/audit", element: guarded([Perm.AUDIT_READ], <AuditLogPage />) },
            { path: "admin/operations", element: guarded([Perm.OPERATIONS_READ], <OperationsDashboardPage />) },
            { path: "admin/notifications", element: guarded([Perm.NOTIFICATIONS_MANAGE], <NotificationSettingsPage />) },
            { path: "assistant/tools", element: guarded([Perm.AI_ASSISTANT_USE], feature("ai.policy_assistant", <AiOperationsPage />)) },
            // Earlier address of the organisation page.
            { path: "organisation", element: <Navigate to="/admin/organisation" replace /> },
            // Strength plan (Phase 7).
            { path: "checklist-templates", element: guarded(TEMPLATE_PERMISSIONS, feature("strength.advanced_onboarding", <TemplatesPage />)) },
            { path: "checklist-templates/:id", element: guarded(TEMPLATE_PERMISSIONS, feature("strength.advanced_onboarding", <TemplateEditorPage />)) },
            { path: "onboarding/insights", element: guarded([Perm.ONBOARDING_READ, Perm.ONBOARDING_MANAGE], feature("strength.advanced_onboarding", <ChecklistInsightsPage kind="onboarding" />)) },
            { path: "offboarding/insights", element: guarded([Perm.OFFBOARDING_READ, Perm.OFFBOARDING_MANAGE], feature("strength.advanced_onboarding", <ChecklistInsightsPage kind="offboarding" />)) },
            { path: "travel", element: guarded(TRAVEL_PERMISSIONS, feature("strength.travel_desk", <TravelPage />)) },
            { path: "travel/:id", element: guarded(TRAVEL_PERMISSIONS, feature("strength.travel_desk", <TravelDetailPage />)) },
            { path: "assets", element: guarded(ASSET_PERMISSIONS, feature("strength.asset_tracking", <AssetsPage />)) },
            { path: "assets/:id", element: guarded(ASSET_PERMISSIONS, feature("strength.asset_tracking", <AssetDetailPage />)) },
            { path: "my-assets", element: guarded([Perm.ASSETS_READ_SELF], feature("strength.asset_tracking", <MyAssetsPage />)) },
            { path: "analytics", element: guarded([Perm.ANALYTICS_READ], feature("analytics.people_analytics", <AnalyticsPage />)) },
            { path: "my-timeline", element: guarded([Perm.TIMELINE_READ_SELF], feature("strength.employee_timeline", <MyTimelinePage />)) },
            // Each survey is checked against its own kind's feature by the API.
            { path: "surveys", element: guarded([Perm.SURVEYS_RESPOND], <MySurveysPage />) },
            { path: "recruitment", element: feature("recruitment.candidate_management", <RecruitmentPage />) },
            { path: "recruitment/requisitions/:id", element: feature("recruitment.candidate_management", <RequisitionPage />) },
            { path: "recruitment/candidates/:id", element: feature("recruitment.candidate_management", <CandidatePage />) },
            { path: "recruitment/interviews/:id", element: feature("recruitment.candidate_management", <InterviewPage />) },
            { path: "projects", element: feature("projects.project_management", <ProjectsPage />) },
            { path: "projects/:id", element: feature("projects.project_management", <ProjectPage />) },
            { path: "projects/:id/tasks/:tid", element: feature("projects.project_management", <TaskPage />) },
            { path: "my-tasks", element: feature("projects.project_management", <MyTasksPage />) },
            { path: "assistant", element: guarded([Perm.AI_ASSISTANT_USE], feature("ai.policy_assistant", <AssistantPage />)) },
            { path: "assistant/knowledge", element: guarded([Perm.AI_KNOWLEDGE_MANAGE], feature("ai.policy_assistant", <AssistantAdminPage />)) },
            { path: "enterprise-dashboard", element: guarded([Perm.DASHBOARD_ORG, Perm.DASHBOARD_TEAM], <EnterpriseDashboardPage />) },
            { path: "admin/integrations", element: guarded([Perm.INTEGRATIONS_MANAGE], <IntegrationsPage />) },
            { path: "performance", element: feature("performance.goal_management", <PerformancePage />) },
            { path: "performance/reviews/:id", element: feature("performance.performance_reviews", <ReviewPage />) },
            { path: "performance/plans/:id", element: feature("performance.performance_reviews", <PlanPage />) },
            { path: "performance/admin", element: guarded([Perm.PERFORMANCE_MANAGE, Perm.PERFORMANCE_READ_ALL], feature("performance.performance_reviews", <PerformanceAdminPage />)) },
            { path: "learning", element: feature("learning.training_management", <LearningPage />) },
            { path: "learning/paths", element: feature("learning.training_management", <LearningPathsPage />) },
            { path: "learning/courses/:courseId", element: feature("learning.training_management", <CourseDetailPage />) },
            { path: "helpdesk", element: <HelpdeskPage /> },
            { path: "helpdesk/:ticketId", element: <TicketPage /> },
            { path: "letters", element: feature("core.employee_documents", <LettersPage />) },
            { path: "payroll/bank-files", element: guarded([Perm.PAYROLL_PROCESS, Perm.PAYROLL_APPROVE, Perm.PAYROLL_CONFIGURE], feature("payroll.payroll_processing", <BankFilesPage />)) },
            { path: "payroll/gl", element: guarded([Perm.PAYROLL_PROCESS, Perm.PAYROLL_APPROVE, Perm.PAYROLL_CONFIGURE], feature("payroll.payroll_processing", <GlJournalPage />)) },
            { path: "expenses/receipts", element: guarded([Perm.EXPENSES_SUBMIT], feature("expenses.expense_management", <ReceiptsPage />)) },
            { path: "expenses/mileage", element: guarded([Perm.EXPENSES_SUBMIT, Perm.EXPENSES_READ_ALL, Perm.EXPENSES_MANAGE], feature("expenses.expense_management", <MileagePage />)) },
            { path: "engagement", element: guarded([Perm.ENGAGEMENT_MANAGE], feature("strength.employee_surveys", <EngagementPage />)) },
            { path: "policies", element: guarded([Perm.EMPLOYEES_READ_SELF, Perm.DOCUMENTS_MANAGE], feature("core.employee_documents", <PoliciesPage />)) },
            { path: "declarations", element: guarded([Perm.PAYSLIPS_READ_SELF, Perm.PAYROLL_READ, Perm.TAX_REVIEW], feature("payroll.payroll_processing", <DeclarationsPage />)) },
            { path: "surveys/:id/answer", element: guarded([Perm.SURVEYS_RESPOND], <SurveyAnswerPage />) },
            { path: "surveys/manage", element: guarded([Perm.SURVEYS_MANAGE], <SurveysManagePage />) },
            { path: "surveys/manage/:id", element: guarded([Perm.SURVEYS_MANAGE], <SurveyManageDetailPage />) },
            { path: "reports/library", element: guarded([Perm.REPORTS_READ], feature("strength.advanced_reports", <ReportLibraryPage />)) },
            { path: "admin/reminders", element: guarded([Perm.REMINDERS_MANAGE], feature("strength.advanced_notifications", <RemindersPage />)) },
            { path: "attendance/checks", element: guarded(VERIFICATION_ADMIN_PERMISSIONS, feature("attendance.time_tracking", <VerificationPage />)) },
            { path: "settings/security", element: guarded([Perm.SECURITY_MANAGE], <SecuritySettingsPage />) },
            { path: "signatures", element: feature("strength.esignature", <SignaturesPage />) },
            { path: "workflows", element: guarded([Perm.WORKFLOWS_MANAGE], feature("workflows.workflow_automation", <WorkflowsPage />)) },
            { path: "workflows/:id", element: guarded([Perm.WORKFLOWS_MANAGE], feature("workflows.workflow_automation", <WorkflowEditorPage />)) },
            // Approvers are whoever a workflow names; the API decides who may decide.
            { path: "workflow-approvals", element: feature("workflows.workflow_automation", <WorkflowApprovalsPage />) },
            { path: "reports/builder", element: guarded([Perm.REPORTS_READ], feature("growth.custom_report_builder", <ReportBuilderPage />)) },
            { path: "headcount", element: guarded([Perm.HEADCOUNT_READ], feature("growth.headcount_planning", <HeadcountPage />)) },
            { path: "headcount/scenarios/:id", element: guarded([Perm.HEADCOUNT_READ], feature("growth.headcount_planning", <ScenarioPage />)) },
            { path: "preboarding", element: guarded([Perm.PREBOARDING_READ, Perm.PREBOARDING_MANAGE], feature("growth.advanced_preboarding", <PreboardingListPage />)) },
            { path: "preboarding/:id", element: guarded([Perm.PREBOARDING_READ, Perm.PREBOARDING_MANAGE], feature("growth.advanced_preboarding", <PreboardingDetailPage />)) },
            { path: "profile", element: <MyProfilePage /> },
            { path: "account", element: <AccountPage /> },
            { path: "unauthorized", element: <ForbiddenPage /> },
            { path: "*", element: <NotFoundPage /> },
          ],
        },
      ],
    },
  ];
}

/** The platform-owner console (PLATFORM_HOSTS, e.g. admin.connecthivecrm.com). */
export const platformRoutes: RouteObject[] = [
  { path: "/login", element: <LoginPage companyName={null} platform /> },
  ...recoveryRoutes,
  {
    element: <RequireAuth />,
    children: [
      {
        element: (
          <RequireScope scope="platform">
            <PlatformLayout />
          </RequireScope>
        ),
        children: [
          { index: true, element: guarded([Perm.PLATFORM_TENANTS_READ], <PlatformOverviewPage />) },
          { path: "companies", element: guarded([Perm.PLATFORM_TENANTS_READ], <TenantsPage />) },
          { path: "companies/:id", element: guarded([Perm.PLATFORM_TENANTS_READ], <TenantDetailPage />) },
          { path: "audit", element: guarded([Perm.PLATFORM_AUDIT_READ], <PlatformAuditPage />) },
          { path: "operations", element: guarded([Perm.PLATFORM_OPERATIONS_READ], <PlatformOperationsPage />) },
          { path: "flags", element: guarded([Perm.PLATFORM_OPERATIONS_READ], <PlatformFlagsPage />) },
          { path: "incidents", element: guarded([Perm.PLATFORM_OPERATIONS_READ], <PlatformIncidentsPage />) },
          { path: "security", element: guarded([Perm.PLATFORM_SECURITY_MANAGE], <PlatformSecurityPage />) },
          { path: "billing", element: guarded([Perm.PLATFORM_BILLING_READ], <BillingOverviewPage />) },
          { path: "tax-rates", element: guarded([Perm.PLATFORM_BILLING_READ], <TaxRatesPage />) },
          { path: "subscriptions", element: guarded([Perm.PLATFORM_BILLING_READ], <SubscriptionsPage />) },
          { path: "subscriptions/:id", element: guarded([Perm.PLATFORM_BILLING_READ], <SubscriptionDetailPage />) },
          { path: "plans", element: guarded([Perm.PLATFORM_PLANS_MANAGE], <PlansPage />) },
          { path: "plans/new", element: guarded([Perm.PLATFORM_PLANS_MANAGE], <PlanEditorPage />) },
          { path: "plans/:id", element: guarded([Perm.PLATFORM_PLANS_MANAGE], <PlanDetailPage />) },
          { path: "plans/:id/edit", element: guarded([Perm.PLATFORM_PLANS_MANAGE], <PlanEditorPage />) },
          { path: "features", element: guarded([Perm.PLATFORM_PLANS_MANAGE], <FeaturesPage />) },
          { path: "account", element: <AccountPage /> },
          { path: "unauthorized", element: <ForbiddenPage /> },
          { path: "*", element: <NotFoundPage /> },
        ],
      },
    ],
  },
];

export function routesForHost(host: HostInfo): RouteObject[] {
  if (host.kind === "apex") return apexRoutes;
  if (host.kind === "platform") return platformRoutes;
  if (isTenantHost(host) && host.tenant_status !== "active") {
    return [{ path: "*", element: <TenantInactivePage companyName={host.tenant_name} /> }];
  }
  return tenantRoutes(host.tenant_name);
}

export function createRouterForHost(host: HostInfo) {
  return createBrowserRouter(routesForHost(host));
}

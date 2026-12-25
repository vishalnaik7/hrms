// Phase 6: employee self-service and experience.
import type { EmployeeRef } from "@/types/api";

export type SectionReason = "not_in_plan" | "no_permission" | "no_employee_record" | "not_configured" | null;

interface Section {
  available: boolean;
  reason: SectionReason;
}

export interface MyDashboard {
  has_employee_record: boolean;
  welcome: {
    full_name: string | null;
    employee_code: string | null;
    designation: string | null;
    department: string | null;
    manager: EmployeeRef | null;
    date_of_joining: string | null;
    has_photo: boolean;
    profile_completion: number;
    missing: string[];
  } | null;
  attendance: Section & {
    work_date: string | null;
    status: string | null;
    day_type: string | null;
    first_in: string | null;
    last_out: string | null;
    worked_minutes: number;
    clocked_in: boolean;
    can_clock_in: boolean;
    can_clock_out: boolean;
    time_zone: string | null;
  };
  leave: Section & {
    balances: { leave_type: string; available: string; pending: string }[];
    pending_requests: number;
    upcoming: { id: string; leave_type: string; start_date: string; end_date: string; days: string }[];
  };
  payroll: Section & {
    payslip_id: string | null;
    period_name: string | null;
    pay_date: string | null;
    net: string | null;
    currency: string | null;
    payment_status: string | null;
    payslip_count: number;
  };
  documents: Section & {
    total: number;
    recent: { id: string; title: string; category: string; uploaded_at: string; review_status: string }[];
    required_total: number;
    required_done: number;
    missing_required: string[];
  };
  requests: {
    attendance_corrections: number;
    leave: number;
    overtime: number;
    expenses: number;
    profile_corrections: number;
    open_tasks: number;
  };
  notifications: Section & { unread: number; recent: { id: number; title: string; link: string | null; read_at: string | null; created_at: string }[] };
  announcements: Section & { unread: number; recent: { id: string; title: string; published_at: string | null; read: boolean }[] };
  generated_at: string;
}

export interface ProfilePolicy {
  can_edit_display_name: boolean;
  editable_fields: string[];
  correctable_fields: string[];
}

export interface ProfileCorrection {
  id: string;
  employee: EmployeeRef | null;
  field: string;
  field_label: string;
  current_value: string | null;
  current_label: string | null;
  requested_value: string | null;
  requested_label: string | null;
  reason: string;
  status: "pending" | "approved" | "rejected" | "cancelled";
  review_comment: string | null;
  reviewed_at: string | null;
  created_at: string;
}

export interface MyChecklist {
  kind: "onboarding" | "offboarding";
  id: string;
  status: string;
  start_date: string | null;
  exit_date: string | null;
  total_tasks: number;
  completed_tasks: number;
  tasks: {
    id: string;
    title: string;
    description: string | null;
    due_date: string | null;
    status: string;
    overdue: boolean;
    assigned_to_me: boolean;
    owner_label: string;
  }[];
}

export interface NotificationPreference {
  category: string;
  in_app: boolean;
  email: boolean;
}

export interface Poll {
  id: string;
  question: string;
  description: string | null;
  status: "draft" | "published" | "closed" | "archived";
  anonymous: boolean;
  results_visibility: "always" | "after_vote" | "after_close" | "managers_only";
  audience: Record<string, unknown>;
  starts_at: string | null;
  ends_at: string | null;
  published_at: string | null;
  closed_at: string | null;
  open_for_voting: boolean;
  has_voted: boolean;
  my_option_id: string | null;
  results_visible: boolean;
  total_votes: number | null;
  options: { id: string; label: string; votes: number | null }[];
  can_manage: boolean;
  created_at: string;
}

export interface RecognitionPost {
  id: string;
  author: EmployeeRef | null;
  recipient: EmployeeRef;
  category: string | null;
  message: string;
  status: "published" | "hidden" | "removed";
  open_reports: number | null;
  created_at: string;
  can_report: boolean;
  reported_by_me: boolean;
}

export interface RecognitionCategory {
  id: string;
  name: string;
  description: string | null;
  status: "active" | "inactive";
}

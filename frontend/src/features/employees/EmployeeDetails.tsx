import type { ReactNode } from "react";
import { Link } from "react-router";

import { Badge, Card } from "@/components/ui";
import { StatusBadge } from "@/features/employees/StatusBadge";
import type { Employee } from "@/types/api";
import { EmployeePhoto } from "@/features/hr/EmployeePhoto";
import { EMPLOYMENT_TYPE_LABELS, formatDate, formatMoney, GENDER_LABELS } from "@/utils/format";

function Item({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs font-medium text-slate-500">{label}</dt>
      <dd className="mt-1 text-sm text-slate-900">{children || "—"}</dd>
    </div>
  );
}

export function EmployeeHeader({ employee, photoEditable = false }: { employee: Employee; photoEditable?: boolean }) {
  return (
    <div className="flex items-center gap-4">
      <EmployeePhoto employee={employee} editable={photoEditable && !employee.archived_at} />
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">{employee.full_name}</h1>
          <StatusBadge status={employee.status} />
          {employee.archived_at && <Badge tone="red">Archived</Badge>}
        </div>
        <p className="mt-0.5 text-sm text-slate-500">
          {employee.designation?.name ?? "No designation"} · {employee.department?.name ?? "No department"} ·{" "}
          <span className="font-mono">{employee.employee_code}</span>
        </p>
      </div>
    </div>
  );
}

export function EmployeeDetails({ employee }: { employee: Employee }) {
  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <Card title="Employment" className="lg:col-span-2">
        <dl className="grid gap-5 sm:grid-cols-2">
          <Item label="Work email">{employee.work_email}</Item>
          <Item label="Work phone">{employee.work_phone}</Item>
          <Item label="Legal name">{[employee.first_name, employee.middle_name, employee.last_name].filter(Boolean).join(" ")}</Item>
          <Item label="Preferred language">{employee.preferred_language}</Item>
          <Item label="Employment type">{EMPLOYMENT_TYPE_LABELS[employee.employment_type]}</Item>
          <Item label="Date of joining">{formatDate(employee.date_of_joining)}</Item>
          <Item label="Location">{employee.location?.name}</Item>
          <Item label="Reports to">
            {employee.manager && (
              <Link to={`/employees/${employee.manager.id}`} className="text-brand-700 hover:text-brand-800">
                {employee.manager.full_name}
              </Link>
            )}
          </Item>
          <Item label="System access">
            {employee.login_role ? `${employee.login_role}${employee.login_status === "invited" ? " (invited)" : employee.login_status === "deactivated" ? " (deactivated)" : ""}` : "No user account"}
          </Item>
        </dl>
      </Card>

      <Card title="Personal">
        <dl className="grid gap-5">
          <Item label="Personal email">{employee.personal_email}</Item>
          <Item label="Phone">{employee.phone}</Item>
          <Item label="Date of birth">{employee.date_of_birth && formatDate(employee.date_of_birth)}</Item>
          <Item label="Gender">{employee.gender && GENDER_LABELS[employee.gender]}</Item>
          <Item label="Address">{employee.address && <span className="whitespace-pre-line">{employee.address}</span>}</Item>
        </dl>
      </Card>

      {employee.compensation_visible && (
        <Card title="Compensation (confidential)" className="lg:col-span-3">
          <dl className="grid gap-5 sm:grid-cols-3">
            <Item label="Annual CTC">{formatMoney(employee.annual_ctc, employee.currency)}</Item>
          </dl>
        </Card>
      )}
    </div>
  );
}

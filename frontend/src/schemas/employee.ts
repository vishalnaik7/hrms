import { z } from "zod";

import type { Employee, EmployeeWrite } from "@/types/api";
import { todayIso } from "@/utils/format";

const optionalText = (max: number) => z.string().trim().max(max, `Use at most ${max} characters`);
const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/, "Enter a valid date");

// Form values are all strings (as HTML inputs produce); empty string means "not set".
export const employeeFormSchema = z
  .object({
    employee_code: z
      .string()
      .trim()
      .regex(/^[A-Za-z0-9_-]{2,30}$/, "2–30 letters, digits, '-' or '_'"),
    first_name: z.string().trim().min(1, "Required").max(100),
    middle_name: optionalText(100),
    last_name: z.string().trim().min(1, "Required").max(100),
    display_name: optionalText(200),
    work_email: z.string().trim().min(1, "Required").email("Enter a valid email address"),
    work_phone: z.union([z.literal(""), z.string().trim().regex(/^\+?[0-9 ()-]{6,20}$/, "Enter a valid phone number")]),
    preferred_language: z.union([z.literal(""), z.string().regex(/^[a-z]{2}(-[A-Z]{2})?$/, "Use a code such as en or en-IN")]),
    personal_email: z.union([z.literal(""), z.string().trim().email("Enter a valid email address")]),
    phone: z.union([z.literal(""), z.string().trim().regex(/^\+?[0-9 ()-]{6,20}$/, "Enter a valid phone number")]),
    address: optionalText(1000),
    date_of_birth: z.union([z.literal(""), isoDate]),
    gender: z.enum(["", "female", "male", "non_binary", "undisclosed"]),
    date_of_joining: isoDate,
    employment_type: z.enum(["full_time", "part_time", "contract", "intern"]),
    status: z.enum(["probation", "active", "on_notice", "exited"]),
    department_id: z.string(),
    designation_id: z.string(),
    location_id: z.string(),
    manager_id: z.string(),
    annual_ctc: z.union([z.literal(""), z.string().regex(/^\d{1,12}(\.\d{1,2})?$/, "Enter an amount, e.g. 1200000")]),
    currency: z.string().regex(/^[A-Z]{3}$/, "Three-letter code, e.g. INR"),
  })
  .refine((v) => !v.date_of_birth || v.date_of_birth < todayIso(), {
    path: ["date_of_birth"],
    message: "Must be in the past",
  })
  .refine(
    (v) => !v.date_of_birth || Number(v.date_of_joining.slice(0, 4)) - Number(v.date_of_birth.slice(0, 4)) >= 14,
    { path: ["date_of_birth"], message: "Employee must be at least 14 on the joining date" },
  );

export type EmployeeFormValues = z.infer<typeof employeeFormSchema>;

export const emptyEmployeeForm = (): EmployeeFormValues => ({
  employee_code: "",
  first_name: "",
  middle_name: "",
  last_name: "",
  display_name: "",
  work_email: "",
  work_phone: "",
  preferred_language: "",
  personal_email: "",
  phone: "",
  address: "",
  date_of_birth: "",
  gender: "",
  date_of_joining: todayIso(),
  employment_type: "full_time",
  status: "probation",
  department_id: "",
  designation_id: "",
  location_id: "",
  manager_id: "",
  annual_ctc: "",
  currency: "INR",
});

export function employeeToForm(e: Employee): EmployeeFormValues {
  return {
    employee_code: e.employee_code,
    first_name: e.first_name,
    middle_name: e.middle_name ?? "",
    last_name: e.last_name,
    display_name: e.display_name ?? "",
    work_email: e.work_email,
    work_phone: e.work_phone ?? "",
    preferred_language: e.preferred_language ?? "",
    personal_email: e.personal_email ?? "",
    phone: e.phone ?? "",
    address: e.address ?? "",
    date_of_birth: e.date_of_birth ?? "",
    gender: e.gender ?? "",
    date_of_joining: e.date_of_joining,
    employment_type: e.employment_type,
    status: e.status,
    department_id: e.department?.id ?? "",
    designation_id: e.designation?.id ?? "",
    location_id: e.location?.id ?? "",
    manager_id: e.manager?.id ?? "",
    annual_ctc: e.annual_ctc ?? "",
    currency: e.currency ?? "INR",
  };
}

const COMPENSATION_FIELDS = new Set(["annual_ctc", "currency"]);

/** Convert form strings to the API payload: "" becomes null. */
export function formToPayload(
  values: EmployeeFormValues,
  options: { only?: Set<string>; includeCompensation: boolean },
): Partial<EmployeeWrite> {
  const out: Record<string, unknown> = {};
  for (const [key, raw] of Object.entries(values)) {
    if (options.only && !options.only.has(key)) continue;
    if (!options.includeCompensation && COMPENSATION_FIELDS.has(key)) continue;
    out[key] = raw === "" ? null : raw;
  }
  return out as Partial<EmployeeWrite>;
}

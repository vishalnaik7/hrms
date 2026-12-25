import { describe, expect, it } from "vitest";

import { emptyEmployeeForm, employeeFormSchema, formToPayload } from "@/schemas/employee";

const valid = () => ({
  ...emptyEmployeeForm(),
  employee_code: "ACM-1",
  first_name: "Asha",
  last_name: "Rao",
  work_email: "asha@example.com",
  date_of_joining: "2026-01-05",
});

describe("employee form schema", () => {
  it("accepts a minimal valid employee", () => {
    expect(employeeFormSchema.safeParse(valid()).success).toBe(true);
  });

  it.each([
    ["employee_code", "bad code!"],
    ["work_email", "nope"],
    ["phone", "abc"],
    ["annual_ctc", "-5"],
    ["currency", "inr"],
  ])("rejects an invalid %s", (field, value) => {
    const result = employeeFormSchema.safeParse({ ...valid(), [field]: value });
    expect(result.success).toBe(false);
    expect(result.error!.issues[0]!.path).toEqual([field]);
  });

  it("rejects under-age and future birth dates", () => {
    expect(employeeFormSchema.safeParse({ ...valid(), date_of_birth: "2020-01-01" }).success).toBe(false);
    expect(employeeFormSchema.safeParse({ ...valid(), date_of_birth: "2999-01-01" }).success).toBe(false);
    expect(employeeFormSchema.safeParse({ ...valid(), date_of_birth: "1990-01-01" }).success).toBe(true);
  });
});

describe("formToPayload", () => {
  it("turns empty strings into null and drops compensation when not permitted", () => {
    const payload = formToPayload({ ...valid(), annual_ctc: "100", phone: "" }, { includeCompensation: false });
    expect(payload.phone).toBeNull();
    expect(payload).not.toHaveProperty("annual_ctc");
    expect(payload).not.toHaveProperty("currency");
  });

  it("can send only changed fields", () => {
    const payload = formToPayload(valid(), { only: new Set(["first_name"]), includeCompensation: true });
    expect(payload).toEqual({ first_name: "Asha" });
  });
});

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { EmployeeTable } from "@/features/employees/EmployeeTable";
import { renderWithProviders } from "@/test/utils";
import type { EmployeeListItem } from "@/types/api";

const row = (overrides: Partial<EmployeeListItem>): EmployeeListItem => ({
  id: "e1",
  employee_code: "ACM001",
  first_name: "Asha",
  last_name: "Rao",
  full_name: "Asha Rao",
  work_email: "asha@example.com",
  status: "active",
  employment_type: "full_time",
  date_of_joining: "2024-03-01",
  department: { id: "d1", name: "Engineering" },
  designation: { id: "g1", name: "Engineer" },
  location: null,
  manager: null,
  ...overrides,
});

describe("EmployeeTable", () => {
  it("renders rows with links, labels and status", () => {
    renderWithProviders(
      <EmployeeTable
        rows={[row({}), row({ id: "e2", full_name: "Ben Shah", status: "on_notice", department: null })]}
        sort="name"
        order="asc"
        onSort={() => {}}
      />,
    );
    const rows = screen.getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(within(rows[0]!).getByRole("link", { name: "Asha Rao" })).toHaveAttribute("href", "/employees/e1");
    expect(within(rows[0]!).getByText("1 Mar 2024")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("On notice")).toBeInTheDocument();
    expect(within(rows[1]!).getAllByText("—").length).toBeGreaterThan(0);
  });

  it("reports sort changes and marks the active column", async () => {
    const onSort = vi.fn();
    renderWithProviders(<EmployeeTable rows={[row({})]} sort="date_of_joining" order="desc" onSort={onSort} />);
    expect(screen.getByRole("columnheader", { name: /joined/i })).toHaveAttribute("aria-sort", "descending");
    await userEvent.click(screen.getByRole("button", { name: /code/i }));
    expect(onSort).toHaveBeenCalledWith("employee_code");
  });

  it("renders static headers when sorting is not available", () => {
    renderWithProviders(<EmployeeTable rows={[row({})]} sort="name" order="asc" />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});

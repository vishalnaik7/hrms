import clsx from "clsx";
import { Link } from "react-router";

import { StatusBadge } from "@/features/employees/StatusBadge";
import type { EmployeeListItem, EmployeeSort } from "@/types/api";
import { EMPLOYMENT_TYPE_LABELS, formatDate } from "@/utils/format";

const plainHeader = "px-4 py-3 text-left text-xs font-semibold tracking-wide text-slate-600 uppercase";

interface Props {
  rows: EmployeeListItem[];
  sort: EmployeeSort;
  order: "asc" | "desc";
  /** Omit for a static table (no sortable headers). */
  onSort?: (sort: EmployeeSort) => void;
  busy?: boolean;
}

function SortHeader({ label, column, sort, order, onSort }: { label: string; column: EmployeeSort } & Omit<Props, "rows" | "busy">) {
  if (!onSort) {
    return <th scope="col" className={plainHeader}>{label}</th>;
  }
  const active = sort === column;
  return (
    <th scope="col" aria-sort={active ? (order === "asc" ? "ascending" : "descending") : "none"} className="px-4 py-3 text-left">
      <button
        type="button"
        onClick={() => onSort(column)}
        className="inline-flex items-center gap-1 text-xs font-semibold tracking-wide text-slate-600 uppercase hover:text-slate-900"
      >
        {label}
        <span aria-hidden="true" className={clsx("text-[10px]", active ? "text-slate-900" : "text-slate-300")}>
          {active && order === "desc" ? "▼" : "▲"}
        </span>
      </button>
    </th>
  );
}

export function EmployeeTable({ rows, sort, order, onSort, busy }: Props) {
  const sortProps = { sort, order, onSort };
  return (
    <div className="overflow-x-auto">
      <table className={clsx("min-w-full divide-y divide-slate-200 text-sm", busy && "opacity-60")} aria-busy={busy}>
        <thead className="bg-slate-50">
          <tr>
            <SortHeader label="Name" column="name" {...sortProps} />
            <SortHeader label="Code" column="employee_code" {...sortProps} />
            <th scope="col" className={plainHeader}>Department</th>
            <th scope="col" className={clsx(plainHeader, "hidden md:table-cell")}>Designation</th>
            <th scope="col" className={clsx(plainHeader, "hidden xl:table-cell")}>Branch</th>
            <th scope="col" className={clsx(plainHeader, "hidden xl:table-cell")}>Type</th>
            <SortHeader label="Joined" column="date_of_joining" {...sortProps} />
            <SortHeader label="Status" column="status" {...sortProps} />
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 bg-white">
          {rows.map((e) => (
            <tr key={e.id} className="hover:bg-slate-50">
              <td className="px-4 py-3">
                <Link to={`/employees/${e.id}`} className="font-medium text-slate-900 hover:text-brand-800">
                  {e.full_name}
                </Link>
                <p className="text-xs text-slate-500">{e.work_email}</p>
              </td>
              <td className="px-4 py-3 font-mono text-xs text-slate-600">{e.employee_code}</td>
              <td className="px-4 py-3 text-slate-700">{e.department?.name ?? "—"}</td>
              <td className="hidden px-4 py-3 text-slate-700 md:table-cell">{e.designation?.name ?? "—"}</td>
              <td className="hidden px-4 py-3 text-slate-700 xl:table-cell">{e.location?.name ?? "—"}</td>
              <td className="hidden px-4 py-3 text-slate-700 xl:table-cell">{EMPLOYMENT_TYPE_LABELS[e.employment_type]}</td>
              <td className="px-4 py-3 whitespace-nowrap text-slate-700">{formatDate(e.date_of_joining)}</td>
              <td className="px-4 py-3">
                <StatusBadge status={e.status} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

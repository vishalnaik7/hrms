import { useQueryClient, useMutation } from "@tanstack/react-query";
import clsx from "clsx";
import { useState, type FormEvent } from "react";
import { Link } from "react-router";

import { orgApi } from "@/api/endpoints";
import { Alert, Button, Card, Input, LoadingState, PageHeader, StatTile } from "@/components/ui";
import { errorMessage, OrgTabs } from "@/features/admin/components";
import { useLocations, useOrgChartLevel, useTeams } from "@/features/admin/hooks";
import { useAuth } from "@/features/auth/AuthProvider";
import { useOrgReference } from "@/features/employees/hooks";
import type { OrgChartNode } from "@/types/api";
import { Perm } from "@/utils/permissions";

/** Overview of the structure: counts, the reporting tree (loaded level by level) and designations. */
export function OrgStructurePage() {
  const { can } = useAuth();
  const ref = useOrgReference();
  const locations = useLocations();
  const teams = useTeams();

  return (
    <>
      <PageHeader title="Organisation" description="How your company is structured and who reports to whom." />
      <OrgTabs />
      <div className="mb-6 grid gap-4 sm:grid-cols-4">
        <StatTile label="Departments" value={ref.activeDepartments.length} hint={`${ref.departments.length - ref.activeDepartments.length} inactive`} />
        <StatTile label="Locations" value={(locations.data ?? []).filter((l) => l.status === "active").length} />
        <StatTile label="Teams" value={(teams.data ?? []).filter((t) => t.status === "active").length} />
        <StatTile label="Designations" value={ref.designations.length} />
      </div>
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="lg:col-span-2">
          {can(Perm.EMPLOYEES_READ_ALL) ? (
            <Card title="Reporting lines">
              <ChartLevel managerId={null} depth={0} />
            </Card>
          ) : (
            <Card title="Reporting lines">
              <p className="text-sm text-slate-500">The reporting tree is visible to roles that can view all employees.</p>
            </Card>
          )}
        </div>
        <Designations editable={can(Perm.ORG_DEPARTMENTS_MANAGE)} />
      </div>
    </>
  );
}

function ChartLevel({ managerId, depth }: { managerId: string | null; depth: number }) {
  const level = useOrgChartLevel(managerId);
  if (level.isLoading) return <p className="py-2 text-sm text-slate-500">Loading…</p>;
  if (!level.data?.length) return depth === 0 ? <p className="text-sm text-slate-500">No employees yet.</p> : null;
  return (
    <ul role={depth === 0 ? "tree" : "group"} aria-label={depth === 0 ? "Reporting lines" : undefined} className={clsx(depth > 0 && "ml-5 border-l border-slate-200 pl-3")}>
      {level.data.map((n) => (
        <ChartNode key={n.employee.id} node={n} depth={depth} />
      ))}
    </ul>
  );
}

function ChartNode({ node, depth }: { node: OrgChartNode; depth: number }) {
  const [open, setOpen] = useState(false);
  return (
    <li role="treeitem" aria-expanded={node.direct_report_count ? open : undefined} aria-selected={false} className="py-1">
      <div className="flex items-center gap-2 text-sm">
        <button
          type="button"
          className={clsx("grid size-6 place-items-center rounded text-slate-500 hover:bg-slate-100", !node.direct_report_count && "invisible")}
          aria-label={`${open ? "Hide" : "Show"} reports of ${node.employee.full_name}`}
          onClick={() => setOpen((o) => !o)}
        >
          <span aria-hidden="true">{open ? "▾" : "▸"}</span>
        </button>
        <Link to={`/employees/${node.employee.id}`} className="font-medium text-slate-900 hover:text-brand-800">
          {node.employee.full_name}
        </Link>
        <span className="text-xs text-slate-500">
          {[node.designation, node.department].filter(Boolean).join(" · ")}
          {node.direct_report_count ? ` · ${node.direct_report_count} direct report(s)` : ""}
        </span>
      </div>
      {open && <ChartLevel managerId={node.employee.id} depth={depth + 1} />}
    </li>
  );
}

function Designations({ editable }: { editable: boolean }) {
  const ref = useOrgReference();
  const qc = useQueryClient();
  const create = useMutation({
    mutationFn: orgApi.createDesignation,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["org", "designations"] }),
  });
  const [title, setTitle] = useState("");
  const [level, setLevel] = useState("1");
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await create.mutateAsync({ title: title.trim(), level: Number(level) });
      setTitle("");
    } catch (err) {
      setError(errorMessage(err, "Could not add the designation"));
    }
  };

  return (
    <Card title={`Designations (${ref.designations.length})`}>
      {ref.isLoading ? (
        <LoadingState />
      ) : (
        <ul className="divide-y divide-slate-100 text-sm">
          {ref.designations.map((d) => (
            <li key={d.id} className="flex justify-between py-2">
              <span>{d.title}</span>
              <span className="text-xs text-slate-500">Level {d.level}</span>
            </li>
          ))}
        </ul>
      )}
      {editable && (
        <form onSubmit={submit} className="mt-4 space-y-2 border-t border-slate-100 pt-4">
          {error && <Alert>{error}</Alert>}
          <div className="flex gap-2">
            <Input aria-label="Designation title" placeholder="Title" required maxLength={120} value={title} onChange={(e) => setTitle(e.target.value)} />
            <Input aria-label="Level" type="number" min={1} max={20} className="w-20" value={level} onChange={(e) => setLevel(e.target.value)} />
            <Button type="submit" variant="secondary" loading={create.isPending}>
              Add
            </Button>
          </div>
        </form>
      )}
    </Card>
  );
}

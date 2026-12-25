import clsx from "clsx";
import { useRef, useState } from "react";
import { useSearchParams } from "react-router";

import { downloadFile } from "@/api/client";
import { importsApi } from "@/api/endpoints";
import { Pagination } from "@/components/Pagination";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, LoadingState, PageHeader, StatTile } from "@/components/ui";
import { AccessTabs, errorMessage, tableHeader } from "@/features/admin/components";
import { useImport, useImportActions, useImportRows, useImports } from "@/features/admin/hooks";
import { useAuth } from "@/features/auth/AuthProvider";
import type { ImportStatus, UserImport } from "@/types/api";
import { formatDateTime } from "@/utils/format";

const STATUS: Record<ImportStatus, { label: string; tone: "gray" | "indigo" | "amber" | "green" | "red" }> = {
  validated: { label: "Waiting for confirmation", tone: "amber" },
  queued: { label: "Queued", tone: "indigo" },
  processing: { label: "Processing", tone: "indigo" },
  completed: { label: "Completed", tone: "green" },
  failed: { label: "Failed", tone: "red" },
  cancelled: { label: "Cancelled", tone: "gray" },
};

const COLUMNS = [
  ["email", "Required. The address the invitation is sent to."],
  ["first_name, last_name", "Required."],
  ["role", "Role name or code; Employee when empty. Only roles you may grant."],
  ["employee_code", "Optional; generated when empty."],
  ["department_code, location_code", "Codes of active departments and locations."],
  ["designation", "Designation title."],
  ["manager_email", "An existing employee's work e-mail or another row of the file."],
  ["date_of_joining", "YYYY-MM-DD; today when empty."],
  ["employment_type", "full_time, part_time, contract or intern."],
] as const;

export function ImportsPage() {
  const [params, setParams] = useSearchParams();
  const currentId = params.get("id");
  const open = (id: string | null) => setParams(id ? { id } : {}, { replace: false });

  return (
    <>
      <PageHeader
        title="Users & access"
        description="Invite many people at once from a CSV file. Nothing is created until you review and confirm the import."
      />
      <AccessTabs />
      <div className="space-y-6">
        {currentId ? <ImportDetail id={currentId} onClose={() => open(null)} /> : <UploadStep onUploaded={(imp) => open(imp.id)} />}
        <ImportHistory onOpen={open} currentId={currentId} />
      </div>
    </>
  );
}

function UploadStep({ onUploaded }: { onUploaded: (imp: UserImport) => void }) {
  const { upload } = useImportActions();
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    if (!file) return;
    setError(null);
    if (file.size > 5 * 1024 * 1024) {
      setError("The file must be at most 5 MB.");
      return;
    }
    try {
      onUploaded(await upload.mutateAsync(file));
    } catch (e) {
      setError(errorMessage(e, "The file could not be uploaded"));
    }
  };

  return (
    <Card
      title="1. Upload a CSV file"
      actions={
        <Button variant="secondary" onClick={() => void downloadFile(importsApi.templatePath, "user-import-template.csv")}>
          Download template
        </Button>
      }
    >
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="space-y-4">
          {error && <Alert>{error}</Alert>}
          <label htmlFor="import-file" className="block text-sm font-medium text-slate-700">
            CSV file (UTF-8, up to 5 MB and 10,000 rows)
          </label>
          <input
            ref={fileRef}
            id="import-file"
            type="file"
            accept=".csv,text/csv"
            className="block w-full text-sm text-slate-700 file:mr-3 file:rounded-lg file:border-0 file:bg-brand-50 file:px-3 file:py-2 file:text-sm file:font-medium file:text-brand-700"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
          <Button onClick={submit} disabled={!file} loading={upload.isPending}>
            Upload and validate
          </Button>
        </div>
        <div>
          <p className="mb-2 text-sm font-medium text-slate-700">Columns</p>
          <dl className="space-y-1.5 text-sm">
            {COLUMNS.map(([name, help]) => (
              <div key={name}>
                <dt className="inline font-mono text-xs text-slate-800">{name}</dt> <dd className="inline text-slate-500">— {help}</dd>
              </div>
            ))}
          </dl>
          <p className="mt-3 text-xs text-slate-500">
            Other columns are ignored. The company is always the one you are signed in to; a company or tenant column in the
            file has no effect.
          </p>
        </div>
      </div>
    </Card>
  );
}

function ImportDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const imp = useImport(id);
  if (imp.isLoading) return <LoadingState />;
  if (imp.error || !imp.data) return <ErrorState error={imp.error} onRetry={() => imp.refetch()} />;
  const data = imp.data;
  return data.status === "validated" ? <PreviewStep imp={data} onClose={onClose} /> : <ProgressStep imp={data} onClose={onClose} />;
}

function Summary({ imp }: { imp: UserImport }) {
  return (
    <div className="grid gap-4 sm:grid-cols-4">
      <StatTile label="Rows" value={imp.total_rows} />
      <StatTile label="Valid" value={imp.valid_rows} />
      <StatTile label="With errors" value={imp.invalid_rows} />
      <StatTile label="New employee records" value={imp.new_employees} />
    </div>
  );
}

function PreviewStep({ imp, onClose }: { imp: UserImport; onClose: () => void }) {
  const { confirm, cancel } = useImportActions();
  const [send, setSend] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const overEmployees = imp.employee_slots_left != null && imp.new_employees > imp.employee_slots_left;
  const overSeats = imp.user_seats_left != null && imp.valid_rows > imp.user_seats_left;

  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(errorMessage(e, "The import could not be updated"));
    }
  };

  return (
    <Card title={`2. Review ${imp.original_name ?? "the file"}`}>
      <div className="space-y-5">
        {error && <Alert>{error}</Alert>}
        <Summary imp={imp} />
        {imp.ignored_columns.length > 0 && (
          <Alert tone="green">Ignored columns (not part of the format): {imp.ignored_columns.join(", ")}.</Alert>
        )}
        {(overEmployees || overSeats) && (
          <Alert>
            Your plan has room for {overEmployees ? `${imp.employee_slots_left} more employee record(s)` : ""}
            {overEmployees && overSeats ? " and " : ""}
            {overSeats ? `${imp.user_seats_left} more user(s)` : ""}. Rows beyond that will fail; you can retry them after upgrading.
          </Alert>
        )}
        <RowsTable importId={imp.id} defaultFilter={imp.invalid_rows ? "errors" : ""} />
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={send} onChange={(e) => setSend(e.target.checked)} />
            E-mail the invitations when the import runs
          </label>
          <div className="flex flex-wrap gap-2">
            {imp.invalid_rows > 0 && (
              <Button variant="secondary" onClick={() => void downloadFile(importsApi.errorsPath(imp.id), `import-errors.csv`)}>
                Download error report
              </Button>
            )}
            <Button variant="ghost" loading={cancel.isPending} onClick={() => run(async () => { await cancel.mutateAsync(imp.id); onClose(); })}>
              Cancel import
            </Button>
            <Button
              disabled={imp.valid_rows === 0}
              loading={confirm.isPending}
              onClick={() => run(() => confirm.mutateAsync({ id: imp.id, send }))}
            >
              Import {imp.valid_rows} valid row(s)
            </Button>
          </div>
        </div>
      </div>
    </Card>
  );
}

function ProgressStep({ imp, onClose }: { imp: UserImport; onClose: () => void }) {
  const { retry } = useImportActions();
  const [error, setError] = useState<string | null>(null);
  const running = imp.status === "queued" || imp.status === "processing";
  const total = Math.max(imp.valid_rows, 1);
  const percent = Math.min(100, Math.round((imp.processed_rows / total) * 100));

  return (
    <Card
      title={running ? "3. Importing…" : "Import result"}
      actions={
        <Button variant="ghost" onClick={onClose}>
          New import
        </Button>
      }
    >
      <div className="space-y-5">
        {error && <Alert>{error}</Alert>}
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <Badge tone={STATUS[imp.status].tone}>{STATUS[imp.status].label}</Badge>
          <span className="text-slate-600">
            {imp.processed_rows} of {imp.valid_rows} processed · {imp.succeeded_rows} invited · {imp.failed_rows} failed
          </span>
        </div>
        <div
          className="h-2.5 w-full overflow-hidden rounded-full bg-slate-100"
          role="progressbar"
          aria-label="Import progress"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
        >
          <div className={clsx("h-full rounded-full bg-brand-600 transition-all", running && "animate-pulse")} style={{ width: `${percent}%` }} />
        </div>
        {imp.last_error && <Alert>{imp.last_error}</Alert>}
        {!running && <RowsTable importId={imp.id} defaultFilter={imp.failed_rows || imp.invalid_rows ? "errors" : ""} />}
        {!running && (imp.failed_rows > 0 || imp.invalid_rows > 0 || imp.status === "failed") && (
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" onClick={() => void downloadFile(importsApi.errorsPath(imp.id), "import-errors.csv")}>
              Download error report
            </Button>
            {(imp.failed_rows > 0 || imp.status === "failed") && (
              <Button
                loading={retry.isPending}
                onClick={async () => {
                  setError(null);
                  try {
                    await retry.mutateAsync(imp.id);
                  } catch (e) {
                    setError(errorMessage(e, "The import could not be retried"));
                  }
                }}
              >
                Retry failed rows
              </Button>
            )}
          </div>
        )}
      </div>
    </Card>
  );
}

const ROW_STATUS: Record<string, { label: string; tone: "gray" | "green" | "red" | "amber" | "indigo" }> = {
  invalid: { label: "Invalid", tone: "red" },
  pending: { label: "Ready", tone: "indigo" },
  created: { label: "Invited", tone: "green" },
  failed: { label: "Failed", tone: "red" },
};

function RowsTable({ importId, defaultFilter }: { importId: string; defaultFilter: string }) {
  const [filter, setFilter] = useState(defaultFilter);
  const [page, setPage] = useState(1);
  const rows = useImportRows(importId, { status: filter || undefined, page });

  return (
    <div className="rounded-lg ring-1 ring-slate-200">
      <div className="flex gap-2 border-b border-slate-100 px-4 py-2 text-sm">
        {[
          ["", "All rows"],
          ["errors", "Rows with errors"],
        ].map(([value, label]) => (
          <button
            key={value}
            type="button"
            aria-pressed={filter === value}
            className={clsx("rounded-md px-2.5 py-1", filter === value ? "bg-brand-50 font-medium text-brand-700" : "text-slate-600 hover:bg-slate-50")}
            onClick={() => {
              setFilter(value!);
              setPage(1);
            }}
          >
            {label}
          </button>
        ))}
      </div>
      {rows.isLoading ? (
        <LoadingState />
      ) : !rows.data?.items.length ? (
        <p className="px-4 py-6 text-sm text-slate-500">No rows to show.</p>
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50">
                <tr>
                  <th scope="col" className={tableHeader}>Row</th>
                  <th scope="col" className={tableHeader}>Person</th>
                  <th scope="col" className={clsx(tableHeader, "hidden md:table-cell")}>Role</th>
                  <th scope="col" className={tableHeader}>Status</th>
                  <th scope="col" className={tableHeader}>Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {rows.data.items.map((r) => (
                  <tr key={r.row_number}>
                    <td className="px-4 py-2.5 text-slate-500 tabular-nums">{r.row_number}</td>
                    <td className="px-4 py-2.5">
                      <span className="text-slate-900">{r.full_name ?? "—"}</span>
                      <p className="text-xs text-slate-500 [overflow-wrap:anywhere]">{r.email}</p>
                    </td>
                    <td className="hidden px-4 py-2.5 md:table-cell">{r.role ?? "Employee"}</td>
                    <td className="px-4 py-2.5">
                      <Badge tone={ROW_STATUS[r.status]!.tone}>{ROW_STATUS[r.status]!.label}</Badge>
                    </td>
                    <td className="px-4 py-2.5">
                      {r.errors.length ? (
                        <ul className="space-y-0.5 text-xs text-red-700">
                          {r.errors.map((e, i) => (
                            <li key={i}>
                              {e.field !== "row" && <span className="font-mono">{e.field}: </span>}
                              {e.message}
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <span className="text-xs text-slate-500">{r.action}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={page} pages={rows.data.pages} total={rows.data.total} pageSize={50} onPageChange={setPage} />
        </>
      )}
    </div>
  );
}

function ImportHistory({ onOpen, currentId }: { onOpen: (id: string) => void; currentId: string | null }) {
  const { user } = useAuth();
  const [page, setPage] = useState(1);
  const imports = useImports(page);
  if (imports.isLoading) return null;
  if (!imports.data?.items.length) return <EmptyState title="No imports yet" />;
  return (
    <Card title="Recent imports" className="overflow-hidden [&>div]:p-0">
      <ul className="divide-y divide-slate-100 text-sm">
        {imports.data.items.map((i) => (
          <li key={i.id} className={clsx("flex flex-wrap items-center justify-between gap-3 px-5 py-3", i.id === currentId && "bg-brand-50/50")}>
            <div>
              <button type="button" className="font-medium text-slate-900 hover:text-brand-800" onClick={() => onOpen(i.id)}>
                {i.original_name ?? "Import"}
              </button>
              <p className="text-xs text-slate-500">
                {formatDateTime(i.created_at, user?.tenant?.timezone)}
                {i.created_by && ` · ${i.created_by}`} · {i.total_rows} rows
              </p>
            </div>
            <Badge tone={STATUS[i.status].tone}>{STATUS[i.status].label}</Badge>
          </li>
        ))}
      </ul>
      <Pagination page={page} pages={imports.data.pages} total={imports.data.total} pageSize={10} onPageChange={setPage} />
    </Card>
  );
}

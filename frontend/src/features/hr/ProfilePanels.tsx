import { Download, FileText, ShieldAlert } from "lucide-react";
import { useState } from "react";

import { documentsApi } from "@/api/hr";
import { ConfirmDialog, FileUpload, TableSkeleton, toast } from "@/components/feedback";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Input, Select } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { useDocumentActions, useDocumentCategories, useDocuments, useEmployeeActivity } from "@/features/hr/hooks";
import type { EmployeeDocument, ScanStatus } from "@/types/api";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const ACCEPT = ".pdf,.png,.jpg,.jpeg,.webp,.docx,.xlsx";
const REVIEW: Record<string, { label: string; tone: "gray" | "green" | "red" }> = {
  submitted: { label: "Submitted", tone: "gray" },
  verified: { label: "Verified", tone: "green" },
  rejected: { label: "Rejected", tone: "red" },
};

function size(bytes: number) {
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** Documents of one employee: list, upload, download, review and archive (as permitted). */
export function DocumentsPanel({ employeeId, isSelf }: { employeeId: string; isSelf: boolean }) {
  const { can } = useAuth();
  const [showArchived, setShowArchived] = useState(false);
  const docs = useDocuments(employeeId, showArchived);
  const categories = useDocumentCategories();
  const actions = useDocumentActions();
  const [categoryId, setCategoryId] = useState("");
  const [title, setTitle] = useState("");
  const [archiving, setArchiving] = useState<EmployeeDocument | null>(null);
  const canUpload = can(Perm.DOCUMENTS_UPLOAD) || (isSelf && can(Perm.DOCUMENTS_UPLOAD_SELF));
  const canManage = can(Perm.DOCUMENTS_MANAGE);
  const active = (categories.data ?? []).filter((c) => c.status === "active");

  const upload = async (file: File) => {
    if (!categoryId) return toast("Choose a category first.", "error");
    try {
      await actions.upload.mutateAsync({ employeeId, file, categoryId, title: title.trim() || undefined });
      setTitle("");
      toast("Document uploaded.");
    } catch (e) {
      toast(errorMessage(e, "The document could not be uploaded"), "error");
    }
  };

  return (
    <div className="space-y-6">
      {canUpload && (
        <Card title="Upload a document">
          <div className="grid gap-4 md:grid-cols-[1fr_1fr_1.4fr] md:items-end">
            <Field label="Category" htmlFor="doc-category" required>
              <Select id="doc-category" value={categoryId} onChange={(e) => setCategoryId(e.target.value)}>
                <option value="">Choose…</option>
                {active.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                    {c.is_sensitive ? " (restricted)" : ""}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Title (optional)" htmlFor="doc-title" hint="Defaults to the file name">
              <Input id="doc-title" maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} />
            </Field>
            <FileUpload
              label={actions.upload.isPending ? "Uploading…" : "Choose or drop a file"}
              hint="PDF, image, Word or Excel · up to 10 MB"
              accept={ACCEPT}
              maxBytes={10 * 1024 * 1024}
              disabled={actions.upload.isPending}
              onFile={(f) => void upload(f)}
            />
          </div>
          <p className="mt-3 flex items-center gap-1.5 text-xs text-slate-500">
            <ShieldAlert className="size-3.5" aria-hidden="true" /> Files are stored privately and checked by type. No virus scanner is
            configured, so documents show as “not scanned”.
          </p>
        </Card>
      )}

      <Card
        title="Documents"
        actions={
          canManage && (
            <label className="flex items-center gap-2 text-sm text-slate-600">
              <input type="checkbox" className="size-4 rounded border-slate-300" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />
              Show archived
            </label>
          )
        }
        className="overflow-hidden [&>div]:p-0"
      >
        {docs.isLoading ? (
          <TableSkeleton rows={3} />
        ) : docs.error ? (
          <div className="p-4">
            <ErrorState error={docs.error} onRetry={() => docs.refetch()} />
          </div>
        ) : !docs.data?.length ? (
          <EmptyState title="No documents" description={canUpload ? "Upload the first document above." : undefined} />
        ) : (
          <ul className="divide-y divide-slate-100">
            {docs.data.map((d) => (
              <li key={d.id} className="flex flex-wrap items-center gap-3 px-5 py-3">
                <FileText className="size-5 shrink-0 text-slate-400" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <p className="flex flex-wrap items-center gap-2 text-sm font-medium text-slate-900">
                    {d.title}
                    <Badge tone={REVIEW[d.review_status]!.tone}>{REVIEW[d.review_status]!.label}</Badge>
                    {d.category.is_sensitive && <Badge tone="amber">Restricted</Badge>}
                    {d.status === "archived" && <Badge>Archived</Badge>}
                    <ScanBadge status={d.scan_status} />
                  </p>
                  <p className="text-xs text-slate-500">
                    {d.category.name} · {size(d.size_bytes)} · uploaded{" "}
                    {formatDate(d.uploaded_at)}
                    {d.uploaded_by && ` by ${d.uploaded_by}`}
                    {d.expires_on && ` · expires ${formatDate(d.expires_on)}`}
                  </p>
                </div>
                <div className="flex flex-wrap gap-1">
                  <Button
                    variant="ghost"
                    aria-label={`Download ${d.title}`}
                    disabled={!["clean", "not_scanned", "not_required"].includes(d.scan_status)}
                    onClick={async () => {
                      try {
                        await documentsApi.download(d.id);
                      } catch (e) {
                        toast(errorMessage(e, "The document could not be downloaded"), "error");
                      }
                    }}
                  >
                    <Download className="size-4" aria-hidden="true" /> Download
                  </Button>
                  {d.can_manage && d.status === "active" && (
                    <>
                      {d.review_status !== "verified" && (
                        <Button
                          variant="ghost"
                          onClick={() =>
                            actions.update
                              .mutateAsync({ id: d.id, review_status: "verified" })
                              .then(() => toast("Marked as verified."))
                              .catch((e) => toast(errorMessage(e, "Could not update"), "error"))
                          }
                        >
                          Verify
                        </Button>
                      )}
                      {d.review_status !== "rejected" && (
                        <Button
                          variant="ghost"
                          onClick={() =>
                            actions.update
                              .mutateAsync({ id: d.id, review_status: "rejected" })
                              .then(() => toast("Marked as rejected."))
                              .catch((e) => toast(errorMessage(e, "Could not update"), "error"))
                          }
                        >
                          Reject
                        </Button>
                      )}
                      <Button variant="ghost" onClick={() => setArchiving(d)}>
                        Archive
                      </Button>
                    </>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>

      {archiving && (
        <ConfirmDialog
          title={`Archive “${archiving.title}”?`}
          confirmLabel="Archive"
          busy={actions.archive.isPending}
          onCancel={() => setArchiving(null)}
          onConfirm={async () => {
            try {
              await actions.archive.mutateAsync(archiving.id);
              toast("Document archived.");
            } catch (e) {
              toast(errorMessage(e, "The document could not be archived"), "error");
            }
            setArchiving(null);
          }}
        >
          It disappears from the list but is kept on record. It is not deleted.
        </ConfirmDialog>
      )}
    </div>
  );
}

const ACTION_LABELS: Record<string, string> = {
  "employee.created": "Employee record created",
  "employee.updated": "Record updated",
  "employee.archived": "Record archived",
  "employee.photo_updated": "Photo changed",
  "employee.photo_removed": "Photo removed",
  "document.uploaded": "Document uploaded",
  "document.updated": "Document updated",
  "document.archived": "Document archived",
  "document.downloaded": "Document downloaded",
  "onboarding.started": "Onboarding started",
  "onboarding.updated": "Onboarding updated",
  "onboarding.task_added": "Onboarding task added",
  "onboarding.task_updated": "Onboarding task updated",
  "offboarding.started": "Offboarding started",
  "offboarding.updated": "Offboarding updated",
  "offboarding.task_added": "Offboarding task added",
  "offboarding.task_updated": "Offboarding task updated",
  "offboarding.finalized": "Offboarding finalised",
};

export function ActivityPanel({ employeeId, timezone }: { employeeId: string; timezone?: string }) {
  const activity = useEmployeeActivity(employeeId);
  return (
    <Card title="Activity history">
      {activity.isLoading ? (
        <TableSkeleton rows={4} />
      ) : activity.error ? (
        <ErrorState error={activity.error} onRetry={() => activity.refetch()} />
      ) : !activity.data?.length ? (
        <p className="text-sm text-slate-500">No recorded activity yet.</p>
      ) : (
        <ol className="divide-y divide-slate-100 text-sm">
          {activity.data.map((a, i) => (
            <li key={i} className="flex flex-wrap justify-between gap-2 py-2.5">
              <span>
                {ACTION_LABELS[a.action] ?? a.action}
                {a.fields.length > 0 && <span className="text-slate-500"> ({a.fields.join(", ").replaceAll("_", " ")})</span>}
                {a.actor && <span className="text-slate-500"> · {a.actor}</span>}
              </span>
              <time className="text-slate-500">{formatDateTime(a.created_at, timezone)}</time>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}

const SCAN: Record<ScanStatus, { label: string; tone: "gray" | "green" | "amber" | "red" }> = {
  clean: { label: "Scanned: clean", tone: "green" },
  not_required: { label: "Generated file", tone: "gray" },
  not_scanned: { label: "Not scanned", tone: "amber" },
  pending_scan: { label: "Waiting for scan", tone: "amber" },
  scanning: { label: "Scanning", tone: "amber" },
  scan_failed: { label: "Scan failed: blocked", tone: "red" },
  infected: { label: "Quarantined", tone: "red" },
  quarantined: { label: "Quarantined", tone: "red" },
};

/** Malware-scan state with a text label (never colour alone); only "clean" says the file is safe. */
function ScanBadge({ status }: { status: ScanStatus }) {
  const s = SCAN[status] ?? { label: status, tone: "gray" as const };
  return <Badge tone={s.tone}>{s.label}</Badge>;
}

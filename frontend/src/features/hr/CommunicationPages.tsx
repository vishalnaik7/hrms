import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Bell, CheckCheck, Megaphone, Plus } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { essExtrasApi, meApi } from "@/api/ess";
import { notificationExtrasApi } from "@/api/phase11";
import { useEntitlement } from "@/features/entitlements/EntitlementGate";
import { PushCard } from "@/features/hr/PushCard";

import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, TableSkeleton, Tabs, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, PageHeader, Select, Textarea } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { useEntitlements } from "@/features/entitlements/EntitlementGate";
import { useOrgReference } from "@/features/employees/hooks";
import { useAnnouncementActions, useAnnouncements, useNotificationActions, useNotifications, useUnreadCount } from "@/features/hr/hooks";
import type { Announcement, AppNotification } from "@/types/api";
import type { NotificationPreference } from "@/types/ess";
import { formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

/** Header bell with the unread count; shown when the plan includes notifications. */
export function NotificationBell() {
  const ents = useEntitlements();
  const enabled = !!ents.data?.find((e) => e.feature_key === "core.notifications")?.allowed;
  const unread = useUnreadCount(enabled);
  if (!enabled) return null;
  const count = unread.data?.unread ?? 0;
  return (
    <Link to="/notifications" className="relative rounded-lg p-2 text-slate-600 hover:bg-slate-100" aria-label={count ? `Notifications, ${count} unread` : "Notifications"}>
      <Bell className="size-5" aria-hidden="true" />
      {count > 0 && (
        <span className="absolute top-1 right-1 grid min-w-4 place-items-center rounded-full bg-brand-500 px-1 text-[10px] font-semibold text-ink tabular-nums" aria-hidden="true">
          {count > 99 ? "99+" : count}
        </span>
      )}
    </Link>
  );
}

export function NotificationsPage() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [tab, setTab] = useState("all");
  const [page, setPage] = useState(1);
  const [module, setModule] = useState("");
  const list = useNotifications({ unread_only: tab === "unread", module: module || undefined, page });
  const modules = useQuery({ queryKey: ["notifications", "modules"], queryFn: notificationExtrasApi.modules });
  const prefsAllowed = useEntitlement("ess.notification_preferences")?.allowed ?? false;
  const { markRead, markAllRead } = useNotificationActions();

  const open = async (n: AppNotification) => {
    if (!n.read_at) await markRead.mutateAsync(n.id).catch(() => undefined);
    if (n.link) navigate(n.link);
  };

  return (
    <>
      <PageHeader
        title="Notifications"
        description="Updates about tasks, documents and your account. Details open on the related page if you may see it."
        actions={
          <Button variant="secondary" loading={markAllRead.isPending} onClick={() => markAllRead.mutateAsync().then(() => toast("All marked as read."))}>
            <CheckCheck className="size-4" aria-hidden="true" /> Mark all as read
          </Button>
        }
      />
      <Tabs
        label="Notification filter"
        tabs={[
          { id: "all", label: "All" },
          { id: "unread", label: "Unread" },
          ...(prefsAllowed ? [{ id: "preferences", label: "Preferences" }] : []),
        ]}
        active={tab}
        onChange={(t) => {
          setTab(t);
          setPage(1);
        }}
      />
      {tab === "preferences" ? (
        <NotificationPreferences />
      ) : (
      <>
      {(modules.data?.length ?? 0) > 1 && (
        <div className="mb-3 flex justify-end">
          <Select aria-label="Filter by module" value={module} onChange={(e) => (setModule(e.target.value), setPage(1))} className="w-auto">
            <option value="">All modules</option>
            {modules.data?.map((m) => (
              <option key={m.module} value={m.module}>
                {m.module.replaceAll("_", " ")} ({m.unread} unread)
              </option>
            ))}
          </Select>
        </div>
      )}
      <Card className="overflow-hidden [&>div]:p-0">
        {list.isLoading ? (
          <TableSkeleton />
        ) : list.error ? (
          <div className="p-4">
            <ErrorState error={list.error} onRetry={() => list.refetch()} />
          </div>
        ) : !list.data?.items.length ? (
          <EmptyState title={tab === "unread" ? "No unread notifications" : "No notifications yet"} />
        ) : (
          <>
            <ul className="divide-y divide-slate-100">
              {list.data.items.map((n) => (
                <li key={n.id}>
                  <button type="button" onClick={() => void open(n)} className={clsx("flex w-full items-start gap-3 px-5 py-3 text-left hover:bg-slate-50", !n.read_at && "bg-brand-50/60")}>
                    <span className={clsx("mt-1.5 size-2 shrink-0 rounded-full", n.read_at ? "bg-transparent" : "bg-brand-500")} aria-hidden="true" />
                    <span className="min-w-0 flex-1">
                      <span className={clsx("block text-sm", n.read_at ? "text-slate-700" : "font-semibold text-slate-900")}>
                        {n.title}
                        {!n.read_at && <span className="sr-only"> (unread)</span>}
                      </span>
                      {n.body && <span className="block text-xs text-slate-500">{n.body}</span>}
                      <time className="block text-xs text-slate-400">{formatDateTime(n.created_at, user?.tenant?.timezone)}</time>
                      {(n.email_status || n.push_status) && (
                        <span className="block text-xs text-slate-400">
                          {n.email_status && `E-mail: ${n.email_status}`}
                          {n.email_status && n.push_status && " · "}
                          {n.push_status && `Push: ${n.push_status === "accepted" ? "handed to push service" : n.push_status}`}
                        </span>
                      )}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            <Pagination page={page} pages={list.data.pages} total={list.data.total} pageSize={25} onPageChange={setPage} />
          </>
        )}
      </Card>
      </>
      )}
    </>
  );
}

const CATEGORY_LABELS: Record<string, string> = {
  attendance: "Attendance and overtime",
  leave: "Leave",
  payroll: "Payroll and payslips",
  expenses: "Expenses",
  documents: "Documents",
  onboarding: "Onboarding and offboarding tasks",
  announcements: "Company announcements",
};

function NotificationPreferences() {
  const qc = useQueryClient();
  const prefs = useQuery({ queryKey: ["me", "notification-preferences"], queryFn: meApi.preferences });
  const save = useMutation({
    mutationFn: meApi.updatePreferences,
    onSuccess: (data) => {
      qc.setQueryData(["me", "notification-preferences"], data);
      qc.invalidateQueries({ queryKey: ["notifications"] });
      toast("Preferences saved.");
    },
    onError: (err) => toast(errorMessage(err, "Could not save preferences"), "error"),
  });
  if (prefs.isLoading) return <TableSkeleton rows={4} />;
  if (prefs.error || !prefs.data) return <ErrorState error={prefs.error} onRetry={() => prefs.refetch()} />;
  return (
    <div className="space-y-6">
      <PreferencesTable prefs={prefs.data} save={(items) => save.mutate(items)} busy={save.isPending} />
      <DigestCard />
      <PushCard />
    </div>
  );
}

/** Daily or weekly e-mail summary of unread notifications (counts only, no details). */
function DigestCard() {
  const qc = useQueryClient();
  const digest = useQuery({ queryKey: ["me", "notification-digest"], queryFn: meApi.digest });
  const save = useMutation({
    mutationFn: meApi.setDigest,
    onSuccess: (d) => (qc.setQueryData(["me", "notification-digest"], d), toast("Summary preference saved.")),
    onError: (err) => toast(errorMessage(err, "Could not save the summary preference"), "error"),
  });
  return (
    <Card title="E-mail summary">
      <p className="mb-3 text-sm text-slate-600">A short e-mail with the number of unread notifications by kind (approvals waiting, overdue tasks, onboarding, travel and assets, workflow failures, reports) and a link to the app. It never contains names or details.</p>
      <Select aria-label="E-mail summary frequency" className="w-56" value={digest.data?.frequency ?? "off"} disabled={digest.isLoading || save.isPending} onChange={(e) => save.mutate(e.target.value as "off" | "daily" | "weekly")}>
        <option value="off">Off</option>
        <option value="daily">Daily</option>
        <option value="weekly">Weekly (Mondays)</option>
      </Select>
    </Card>
  );
}

function PreferencesTable({ prefs, save, busy }: { prefs: NotificationPreference[]; save: (items: NotificationPreference[]) => void; busy: boolean }) {
  const prefsData = prefs;
  const toggle = (category: string, key: "in_app" | "email", value: boolean) =>
    save(prefsData.map((p) => (p.category === category ? { ...p, [key]: value } : p)));
  return (
    <Card title="What you are notified about">
      <p className="mb-4 text-sm text-slate-600">
        E-mail copies are sent by the background worker; they are marked sent only when the mail server accepts them. Security e-mails (password reset,
        password changed, e-mail verification) are always sent and cannot be switched off. Other updates always appear in the app.
      </p>
      <div className="overflow-x-auto">
        <table className="min-w-full text-sm">
          <thead>
            <tr className="text-left text-xs font-semibold text-slate-600 uppercase">
              <th scope="col" className="py-2 pr-4">Category</th>
              <th scope="col" className="px-4 py-2">In the app</th>
              <th scope="col" className="px-4 py-2">E-mail</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {prefsData.map((p) => (
              <tr key={p.category}>
                <th scope="row" className="py-3 pr-4 text-left font-medium text-slate-800">{CATEGORY_LABELS[p.category] ?? p.category}</th>
                <td className="px-4 py-3">
                  <input type="checkbox" className="size-5 rounded border-slate-300" aria-label={`${CATEGORY_LABELS[p.category]} in the app`} checked={p.in_app} disabled={busy} onChange={(e) => toggle(p.category, "in_app", e.target.checked)} />
                </td>
                <td className="px-4 py-3">
                  <input type="checkbox" className="size-5 rounded border-slate-300" aria-label={`${CATEGORY_LABELS[p.category]} by e-mail`} checked={p.email} disabled={busy} onChange={(e) => toggle(p.category, "email", e.target.checked)} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

const ANN_STATUS = { draft: { label: "Draft", tone: "gray" }, published: { label: "Published", tone: "green" }, archived: { label: "Archived", tone: "amber" } } as const;

export function AnnouncementsPage() {
  const { can, user } = useAuth();
  const manage = can(Perm.ANNOUNCEMENTS_MANAGE);
  const [status, setStatus] = useState(manage ? "" : "published");
  const [page, setPage] = useState(1);
  const list = useAnnouncements({ status: manage ? status || undefined : undefined, page, page_size: 10 });
  const actions = useAnnouncementActions();
  const qc = useQueryClient();
  const [editing, setEditing] = useState<Announcement | "new" | null>(null);
  const [archiving, setArchiving] = useState<Announcement | null>(null);

  return (
    <>
      <PageHeader
        title="Announcements"
        description={manage ? "Drafts can be edited; published announcements are kept as written." : "News from your company."}
        actions={manage && <Button onClick={() => setEditing("new")}><Plus className="size-4" aria-hidden="true" /> New announcement</Button>}
      />
      {manage && (
        <Tabs
          label="Announcement status"
          tabs={[
            { id: "", label: "All" },
            { id: "draft", label: "Drafts" },
            { id: "published", label: "Published" },
            { id: "archived", label: "Archived" },
          ]}
          active={status}
          onChange={(s) => {
            setStatus(s);
            setPage(1);
          }}
        />
      )}
      {list.isLoading ? (
        <TableSkeleton />
      ) : list.error ? (
        <ErrorState error={list.error} onRetry={() => list.refetch()} />
      ) : !list.data?.items.length ? (
        <EmptyState title="No announcements" />
      ) : (
        <div className="space-y-4">
          {list.data.items.map((a) => (
            <Card key={a.id}>
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <h2 className="flex flex-wrap items-center gap-2 text-base font-semibold text-slate-900">
                    <Megaphone className="size-4 text-brand-700" aria-hidden="true" /> {a.title}
                    {manage && <Badge tone={ANN_STATUS[a.status].tone}>{ANN_STATUS[a.status].label}</Badge>}
                    {a.status === "published" && !a.read && <Badge tone="indigo">New</Badge>}
                  </h2>
                  <p className="text-xs text-slate-500">
                    {a.published_at ? `Published ${formatDateTime(a.published_at, user?.tenant?.timezone)}` : "Not published"}
                    {a.created_by && ` · ${a.created_by}`}
                    {manage && ` · ${a.audience.all ? "Everyone" : "Selected departments / locations"}`}
                  </p>
                </div>
                {a.can_manage && a.status !== "archived" && (
                  <div className="flex gap-1">
                    {a.status === "draft" && (
                      <>
                        <Button variant="ghost" onClick={() => setEditing(a)}>
                          Edit
                        </Button>
                        <Button variant="secondary" onClick={() => actions.publish.mutateAsync(a.id).then(() => toast("Published.")).catch((e) => toast(errorMessage(e, "Could not publish"), "error"))}>
                          Publish
                        </Button>
                      </>
                    )}
                    <Button variant="ghost" onClick={() => setArchiving(a)}>
                      Archive
                    </Button>
                  </div>
                )}
              </div>
              <p className="mt-3 text-sm whitespace-pre-line text-slate-700">{a.body}</p>
              {a.status === "published" && !a.read && !manage && (
                <Button
                  variant="ghost"
                  className="mt-2"
                  onClick={() =>
                    essExtrasApi
                      .readAnnouncement(a.id)
                      .then(() => qc.invalidateQueries({ queryKey: ["announcements"] }))
                      .then(() => qc.invalidateQueries({ queryKey: ["me", "dashboard"] }))
                  }
                >
                  Mark as read
                </Button>
              )}
            </Card>
          ))}
          <Pagination page={page} pages={list.data.pages} total={list.data.total} pageSize={10} onPageChange={setPage} />
        </div>
      )}
      {editing && <AnnouncementDialog announcement={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
      {archiving && (
        <ConfirmDialog
          title={`Archive “${archiving.title}”?`}
          confirmLabel="Archive"
          busy={actions.archive.isPending}
          onCancel={() => setArchiving(null)}
          onConfirm={async () => {
            await actions.archive.mutateAsync(archiving.id).then(() => toast("Archived.")).catch((e) => toast(errorMessage(e, "Could not archive"), "error"));
            setArchiving(null);
          }}
        >
          Readers no longer see it. It stays on record.
        </ConfirmDialog>
      )}
    </>
  );
}

function AnnouncementDialog({ announcement, onClose }: { announcement: Announcement | null; onClose: () => void }) {
  const ref = useOrgReference();
  const { create, update } = useAnnouncementActions();
  const [title, setTitle] = useState(announcement?.title ?? "");
  const [body, setBody] = useState(announcement?.body ?? "");
  const [everyone, setEveryone] = useState(announcement?.audience.all ?? true);
  const [departments, setDepartments] = useState<string[]>(announcement?.audience.department_ids ?? []);
  const [locations, setLocations] = useState<string[]>(announcement?.audience.location_ids ?? []);
  const [error, setError] = useState<string | null>(null);

  const toggle = (list: string[], set: (v: string[]) => void, id: string) => set(list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!everyone && !departments.length && !locations.length) return setError("Choose everyone, or at least one department or location.");
    const audience = { all: everyone, department_ids: everyone ? [] : departments, location_ids: everyone ? [] : locations };
    try {
      if (announcement) await update.mutateAsync({ id: announcement.id, title: title.trim(), body: body.trim(), audience });
      else await create.mutateAsync({ title: title.trim(), body: body.trim(), audience });
      toast(announcement ? "Draft saved." : "Draft created. Publish it when ready.");
      onClose();
    } catch (err) {
      setError(errorMessage(err, "The announcement could not be saved"));
    }
  };

  return (
    <Dialog title={announcement ? "Edit draft" : "New announcement"} onClose={onClose} wide>
      <form onSubmit={submit} className="space-y-4">
        {error && <Alert>{error}</Alert>}
        <Field label="Title" htmlFor="ann-title" required>
          <Input id="ann-title" required minLength={3} maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} />
        </Field>
        <Field label="Message" htmlFor="ann-body" required>
          <Textarea id="ann-body" required rows={6} maxLength={10000} value={body} onChange={(e) => setBody(e.target.value)} />
        </Field>
        <fieldset>
          <legend className="mb-2 text-sm font-medium text-slate-700">Audience</legend>
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={everyone} onChange={(e) => setEveryone(e.target.checked)} />
            Everyone in the company
          </label>
          {!everyone && (
            <div className="mt-3 grid gap-4 sm:grid-cols-2">
              <div>
                <p className="mb-1 text-xs font-medium text-slate-500">Departments</p>
                <div className="max-h-40 space-y-1 overflow-y-auto">
                  {ref.activeDepartments.map((d) => (
                    <label key={d.id} className="flex items-center gap-2 text-sm">
                      <input type="checkbox" className="size-4 rounded border-slate-300" checked={departments.includes(d.id)} onChange={() => toggle(departments, setDepartments, d.id)} />
                      {d.name}
                    </label>
                  ))}
                </div>
              </div>
              <div>
                <p className="mb-1 text-xs font-medium text-slate-500">Locations</p>
                <div className="max-h-40 space-y-1 overflow-y-auto">
                  {ref.activeLocations.map((l) => (
                    <label key={l.id} className="flex items-center gap-2 text-sm">
                      <input type="checkbox" className="size-4 rounded border-slate-300" checked={locations.includes(l.id)} onChange={() => toggle(locations, setLocations, l.id)} />
                      {l.name}
                    </label>
                  ))}
                </div>
              </div>
            </div>
          )}
        </fieldset>
        <div className="flex justify-end gap-3">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={create.isPending || update.isPending}>
            Save draft
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { compOffApi, minutesLabel, type CompOffRequest, type CompOffSettings, type CompOffStatus, type EligibleDay } from "@/api/phase19";
import { leaveApi } from "@/api/time";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, Tabs, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { ApiError } from "@/api/client";
import { formatDate } from "@/utils/format";
import { Perm } from "@/utils/permissions";

import { errorText } from "./shared";

const TONE: Record<CompOffStatus, "gray" | "indigo" | "green" | "red" | "amber"> = { pending: "indigo", approved: "green", rejected: "red", cancelled: "gray", revoked: "amber" };
const DAY_TYPE: Record<string, string> = { weekly_off: "Weekly off", holiday: "Holiday", working: "Working day (extra hours)" };

function ClaimDialog({ day, onClose }: { day: EligibleDay; onClose: () => void }) {
  const qc = useQueryClient();
  const [days, setDays] = useState(day.max_days ?? "0.5");
  const [reason, setReason] = useState("");
  const create = useMutation({
    mutationFn: () => compOffApi.create({ work_date: day.work_date, days, reason: reason.trim() }),
    onSuccess: () => {
      toast("Comp-off requested. Your manager will review it.");
      void qc.invalidateQueries({ queryKey: ["comp-off"] });
      onClose();
    },
    onError: (e) => toast(errorText(e, "Could not request"), "error"),
  });
  return (
    <Dialog title={`Claim comp-off for ${formatDate(day.work_date)}`} description={`${DAY_TYPE[day.day_type] ?? day.day_type} · ${minutesLabel(day.worked_minutes)} worked`} onClose={onClose}>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
      >
        <Field label="Days" htmlFor="co-days" hint="Limited by the attendance recorded for the day">
          <Select id="co-days" value={days} onChange={(e) => setDays(e.target.value)}>
            <option value="0.5">Half day</option>
            {day.max_days === "1.0" && <option value="1.0">Full day</option>}
          </Select>
        </Field>
        <Field label="What was the extra work for?" htmlFor="co-reason" required error={reason && reason.trim().length < 5 ? "At least 5 characters" : undefined}>
          <Textarea id="co-reason" rows={3} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
        </Field>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={create.isPending} disabled={reason.trim().length < 5}>
            Request
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function RequestTable({ items, team, onAct }: { items: CompOffRequest[]; team?: boolean; onAct: (r: CompOffRequest, a: "approve" | "reject" | "cancel" | "revoke") => void }) {
  const { can } = useAuth();
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-sm">
        <thead className="text-left text-xs text-slate-500">
          <tr>
            {team && <th className="py-2 pr-3">Employee</th>}
            <th className="py-2 pr-3">Worked on</th>
            <th className="pr-3">Worked</th>
            <th className="pr-3">Days</th>
            <th className="pr-3">Status</th>
            <th className="pr-3">Expires</th>
            <th />
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {items.map((r) => (
            <tr key={r.id}>
              {team && <td className="py-2 pr-3 font-medium">{r.employee_name}</td>}
              <td className="py-2 pr-3 whitespace-nowrap">
                {formatDate(r.work_date)}
                <span className="block text-xs text-slate-500">{DAY_TYPE[r.day_type] ?? r.day_type}</span>
              </td>
              <td className="pr-3">{minutesLabel(r.worked_minutes)}</td>
              <td className="pr-3 tabular-nums">{r.days}</td>
              <td className="pr-3">
                <Badge tone={TONE[r.status]}>{r.status}</Badge>
                {r.review_comment && <span className="block text-xs text-slate-500">{r.review_comment}</span>}
              </td>
              <td className="pr-3 whitespace-nowrap">
                {r.expires_on ? formatDate(r.expires_on) : "—"}
                {r.expired_days && Number(r.expired_days) > 0 && <span className="block text-xs text-amber-700">{r.expired_days} expired</span>}
              </td>
              <td className="whitespace-nowrap">
                {team && r.status === "pending" && (
                  <>
                    <Button variant="ghost" onClick={() => onAct(r, "approve")}>
                      Approve
                    </Button>
                    <Button variant="ghost" onClick={() => onAct(r, "reject")}>
                      Reject
                    </Button>
                  </>
                )}
                {team && r.status === "approved" && can(Perm.LEAVE_MANAGE) && (
                  <Button variant="ghost" onClick={() => onAct(r, "revoke")}>
                    Revoke
                  </Button>
                )}
                {!team && r.status === "pending" && (
                  <Button variant="ghost" onClick={() => onAct(r, "cancel")}>
                    Cancel
                  </Button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function useActions() {
  const qc = useQueryClient();
  const [target, setTarget] = useState<{ r: CompOffRequest; a: "approve" | "reject" | "cancel" | "revoke" } | null>(null);
  const [comment, setComment] = useState("");
  const run = useMutation({
    mutationFn: () => {
      const { r, a } = target!;
      if (a === "cancel") return compOffApi.cancel(r.id);
      if (a === "revoke") return compOffApi.revoke(r.id, comment.trim());
      return compOffApi.decide(r.id, a === "approve", comment.trim() || null);
    },
    onSuccess: (r) => {
      toast(`Comp-off ${r.status}.`);
      setTarget(null);
      setComment("");
      void qc.invalidateQueries({ queryKey: ["comp-off"] });
    },
    onError: (e) => toast(errorText(e, "Could not complete the action"), "error"),
  });
  const needs = target?.a === "reject" || target?.a === "revoke";
  const ok = !needs || comment.trim().length >= (target?.a === "revoke" ? 5 : 1);
  const titles = { approve: "Approve comp-off", reject: "Reject comp-off", cancel: "Cancel request", revoke: "Revoke credit" } as const;
  const dialog = target && (
    <ConfirmDialog title={titles[target.a]} confirmLabel={titles[target.a]} tone={target.a === "approve" ? "primary" : "danger"} busy={run.isPending} onConfirm={() => ok && run.mutate()} onCancel={() => setTarget(null)}>
      <p>
        {target.r.employee_name ?? "Your request"} · {formatDate(target.r.work_date)} · {target.r.days} day(s)
      </p>
      {target.a === "approve" && <p className="mt-1">The attendance is checked again and the days are credited to the comp-off leave balance.</p>}
      {target.a === "revoke" && <p className="mt-1">Only unused credit can be revoked; the balance is reduced by the same days.</p>}
      {target.a !== "cancel" && (
        <Field label={needs ? "Reason" : "Comment"} htmlFor="co-comment" required={needs} className="mt-3">
          <Textarea id="co-comment" rows={2} maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} />
        </Field>
      )}
    </ConfirmDialog>
  );
  return { act: (r: CompOffRequest, a: "approve" | "reject" | "cancel" | "revoke") => setTarget({ r, a }), dialog };
}

function Mine() {
  const balance = useQuery({ queryKey: ["comp-off", "balance"], queryFn: () => compOffApi.balance() });
  const eligible = useQuery({ queryKey: ["comp-off", "eligible"], queryFn: compOffApi.eligible, retry: false });
  const [page, setPage] = useState(1);
  const mine = useQuery({ queryKey: ["comp-off", "mine", page], queryFn: () => compOffApi.requests({ scope: "mine", page }) });
  const [claim, setClaim] = useState<EligibleDay | null>(null);
  const { act, dialog } = useActions();
  const disabled = eligible.error instanceof ApiError && eligible.error.code === "comp_off_disabled";
  if (disabled) return <EmptyState title="Comp-off is not enabled" description="Your company has not turned on compensatory off." />;
  return (
    <div className="space-y-6">
      <div className="grid gap-3 sm:grid-cols-3">
        <StatTile label="Available comp-off" value={balance.data ? `${balance.data.balance} day(s)` : "…"} hint="Use it by applying for leave of the comp-off type" />
        <StatTile label="Credits" value={balance.data?.credits.filter((c) => c.status === "approved").length ?? "…"} />
        <StatTile label="Days you can claim" value={eligible.data?.items.length ?? "…"} />
      </div>
      <Card title="Days you can claim">
        {eligible.isLoading ? (
          <LoadingState />
        ) : eligible.isError ? (
          <ErrorState error={eligible.error} onRetry={() => void eligible.refetch()} />
        ) : !eligible.data?.items.length ? (
          <EmptyState title="Nothing to claim" description="Days you worked on a weekly off or holiday (from your recorded attendance) appear here." />
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {eligible.data.items.map((d) => (
              <li key={d.work_date} className="flex flex-wrap items-center gap-3 py-2">
                <span className="font-medium">{formatDate(d.work_date)}</span>
                <span className="text-slate-500">
                  {DAY_TYPE[d.day_type] ?? d.day_type} · {minutesLabel(d.worked_minutes)} worked · up to {d.max_days === "1.0" ? "a full day" : "half a day"}
                </span>
                <Button className="ml-auto" onClick={() => setClaim(d)}>
                  Claim
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card title="My requests">
        {mine.isLoading ? (
          <LoadingState />
        ) : mine.isError ? (
          <ErrorState error={mine.error} />
        ) : !mine.data?.items.length ? (
          <EmptyState title="No requests yet" />
        ) : (
          <>
            <RequestTable items={mine.data.items} onAct={act} />
            <Pagination page={page} pages={Math.max(1, Math.ceil(mine.data.total / mine.data.page_size))} total={mine.data.total} pageSize={mine.data.page_size} onPageChange={setPage} />
          </>
        )}
      </Card>
      {claim && <ClaimDialog day={claim} onClose={() => setClaim(null)} />}
      {dialog}
    </div>
  );
}

function Team() {
  const [status, setStatus] = useState("pending");
  const [page, setPage] = useState(1);
  const list = useQuery({ queryKey: ["comp-off", "team", status, page], queryFn: () => compOffApi.requests({ scope: "team", status: status || undefined, page }) });
  const { act, dialog } = useActions();
  return (
    <Card
      title="Team requests"
      actions={
        <Select aria-label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
          <option value="">All</option>
          {Object.keys(TONE).map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </Select>
      }
    >
      {list.isLoading ? (
        <LoadingState />
      ) : list.isError ? (
        <ErrorState error={list.error} />
      ) : !list.data?.items.length ? (
        <EmptyState title="No requests" />
      ) : (
        <>
          <RequestTable items={list.data.items} team onAct={act} />
          <Pagination page={page} pages={Math.max(1, Math.ceil(list.data.total / list.data.page_size))} total={list.data.total} pageSize={list.data.page_size} onPageChange={setPage} />
        </>
      )}
      {dialog}
    </Card>
  );
}

function Settings() {
  const qc = useQueryClient();
  const settings = useQuery({ queryKey: ["comp-off", "settings"], queryFn: compOffApi.settings });
  const types = useQuery({ queryKey: ["leave-types"], queryFn: () => leaveApi.types() });
  const [draft, setDraft] = useState<CompOffSettings | null>(null);
  const [create, setCreate] = useState(false);
  const s = draft ?? settings.data;
  const save = useMutation({
    mutationFn: () => compOffApi.saveSettings({ ...s!, create_leave_type: create }),
    onSuccess: () => {
      toast("Comp-off settings saved.");
      setDraft(null);
      setCreate(false);
      void qc.invalidateQueries({ queryKey: ["comp-off"] });
    },
    onError: (e) => toast(errorText(e, "Could not save"), "error"),
  });
  if (settings.isLoading) return <LoadingState />;
  if (settings.isError || !s) return <ErrorState error={settings.error} />;
  const set = (patch: Partial<CompOffSettings>) => setDraft({ ...s, ...patch });
  const num = (k: keyof CompOffSettings, label: string, min: number, max: number, hint?: string) => (
    <Field label={label} htmlFor={`cs-${k}`} hint={hint} error={!(Number(s[k]) >= min && Number(s[k]) <= max) ? `Between ${min} and ${max}` : undefined}>
      <Input id={`cs-${k}`} type="number" min={min} max={max} value={String(s[k])} onChange={(e) => set({ [k]: Number(e.target.value) } as Partial<CompOffSettings>)} />
    </Field>
  );
  const invalid = s.half_day_minutes > s.full_day_minutes || (s.enabled && !s.leave_type_id && !create);
  return (
    <Card title="Comp-off settings">
      <div className="space-y-4">
        <label className="flex items-center gap-2 text-sm font-medium">
          <input type="checkbox" className="size-4 rounded border-slate-300" checked={s.enabled} onChange={(e) => set({ enabled: e.target.checked })} />
          Employees can claim compensatory off
        </label>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Leave type for credits" htmlFor="cs-type" hint="A paid type with no accrual of its own; credits come only from approved claims">
            <Select id="cs-type" value={s.leave_type_id ?? ""} disabled={create} onChange={(e) => set({ leave_type_id: e.target.value || null })}>
              <option value="">Choose…</option>
              {types.data?.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </Select>
          </Field>
          {!s.leave_type_id && (
            <label className="flex items-end gap-2 text-sm">
              <input type="checkbox" className="size-4 rounded border-slate-300" checked={create} onChange={(e) => setCreate(e.target.checked)} />
              Create a “Compensatory off” leave type
            </label>
          )}
        </div>
        <div className="grid gap-3 sm:grid-cols-3">
          {num("half_day_minutes", "Minutes for half a day", 30, 1440)}
          {num("full_day_minutes", "Minutes for a full day", 60, 1440)}
          {num("validity_days", "Credit valid for (days)", 1, 365, "Unused credit expires after this")}
          {num("request_window_days", "Claim within (days)", 1, 365)}
          {num("working_day_extra_minutes", "Extra minutes on a working day", 30, 1440)}
        </div>
        <fieldset className="flex flex-wrap gap-4 text-sm">
          <legend className="mb-1 font-medium text-slate-700">Days that earn comp-off</legend>
          <label className="flex items-center gap-2">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={s.allow_weekly_off} onChange={(e) => set({ allow_weekly_off: e.target.checked })} /> Weekly offs
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={s.allow_holiday} onChange={(e) => set({ allow_holiday: e.target.checked })} /> Holidays
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={s.allow_working_day_extra} onChange={(e) => set({ allow_working_day_extra: e.target.checked })} /> Extra hours on working days
          </label>
        </fieldset>
        {s.half_day_minutes > s.full_day_minutes && <Alert>The half-day threshold is above the full-day threshold.</Alert>}
        <p className="text-xs text-slate-500">These are your company policy. A day already claimed as overtime cannot also earn comp-off.</p>
        <Button loading={save.isPending} disabled={(!draft && !create) || invalid} onClick={() => save.mutate()}>
          Save settings
        </Button>
      </div>
    </Card>
  );
}

export function CompOffPage() {
  const { canAny, can } = useAuth();
  const tabs = [
    ...(can(Perm.LEAVE_REQUEST) ? [{ id: "mine", label: "My comp-off" }] : []),
    ...(canAny(Perm.LEAVE_APPROVE, Perm.LEAVE_MANAGE, Perm.LEAVE_READ_ALL) ? [{ id: "team", label: "Team" }] : []),
    ...(can(Perm.LEAVE_MANAGE) ? [{ id: "settings", label: "Settings" }] : []),
  ];
  const [tab, setTab] = useState(tabs[0]?.id ?? "mine");
  return (
    <div className="space-y-6">
      <PageHeader title="Compensatory off" description="Earn leave for work on weekly offs and holidays, checked against recorded attendance and approved by your manager." />
      {tabs.length > 1 && <Tabs tabs={tabs} active={tab} onChange={setTab} label="Compensatory off" />}
      {tab === "mine" && <Mine />}
      {tab === "team" && <Team />}
      {tab === "settings" && <Settings />}
    </div>
  );
}

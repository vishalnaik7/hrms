import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router";

import { assetsApi, surveysApi, templatesApi } from "@/api/strength";
import { toast } from "@/components/feedback";
import { Button, Card, Field, LoadingState, Select } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { useEntitlement } from "@/features/entitlements/EntitlementGate";
import type { ChecklistDetail } from "@/types/api";
import type { ChecklistKind, TaskCategory } from "@/types/strength";
import { formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

export const TEMPLATE_FEATURE = "strength.advanced_onboarding";

export const CATEGORY_LABELS: Record<TaskCategory, string> = {
  hr: "HR",
  it: "IT",
  finance: "Finance",
  facilities: "Facilities",
  manager: "Manager",
  employee: "Employee",
  compliance: "Compliance",
  other: "Other",
};

// --- Pieces used on the checklist pages -------------------------------------------------

/** Template choice when starting a checklist: suggests the best match for the employee. */
export function TemplateChoice({ kind, employeeId, value, onChange }: { kind: ChecklistKind; employeeId: string | null; value: string; onChange: (v: string) => void }) {
  const entitlement = useEntitlement(TEMPLATE_FEATURE);
  const enabled = !!entitlement?.allowed;
  const list = useQuery({ queryKey: ["templates", kind, false], queryFn: () => templatesApi.list(kind), enabled });
  const match = useQuery({
    queryKey: ["templates", "match", kind, employeeId],
    queryFn: () => templatesApi.match(kind, employeeId!),
    enabled: enabled && !!employeeId,
  });
  useEffect(() => {
    if (match.data?.template && value === "default") onChange(match.data.template.id);
    // Only when the suggestion arrives for a newly chosen employee.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [match.data?.template?.id]);
  return (
    <Field label="Tasks" htmlFor="cl-template" hint={match.data?.template ? `Suggested for this employee: ${match.data.template.name}` : undefined}>
      <Select id="cl-template" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="default">Standard checklist tasks</option>
        <option value="none">No tasks (add them later)</option>
        {enabled &&
          (list.data ?? []).map((t) => (
            <option key={t.id} value={t.id}>
              Template: {t.name} (v{t.current_version}, {t.task_count} tasks)
            </option>
          ))}
      </Select>
    </Field>
  );
}

/** Side cards on a checklist: template, asset return tasks, exit survey, activity. */
export function ChecklistExtras({ kind, record }: { kind: ChecklistKind; record: ChecklistDetail }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const templatesOn = !!useEntitlement(TEMPLATE_FEATURE)?.allowed;
  const assetsOn = !!useEntitlement("strength.asset_tracking")?.allowed;
  const exitSurveysOn = !!useEntitlement("strength.exit_surveys")?.allowed;
  const open = record.status === "not_started" || record.status === "in_progress";
  const [templateId, setTemplateId] = useState("");
  const [surveyId, setSurveyId] = useState("");
  const [showActivity, setShowActivity] = useState(false);
  const templates = useQuery({ queryKey: ["templates", kind, false], queryFn: () => templatesApi.list(kind), enabled: templatesOn && record.can_manage && !record.template });
  const surveys = useQuery({
    queryKey: ["surveys", "exit-open"],
    queryFn: () => surveysApi.list({ kind: "exit", status: "open" }),
    enabled: kind === "offboarding" && exitSurveysOn && can(Perm.SURVEYS_MANAGE),
  });
  const activity = useQuery({ queryKey: ["checklist-activity", kind, record.id], queryFn: () => templatesApi.activity(kind, record.id), enabled: showActivity });
  const refresh = () => qc.invalidateQueries({ queryKey: ["checklists"] });
  const generate = useMutation({
    mutationFn: () => templatesApi.generate(kind, record.id, templateId || undefined),
    onSuccess: (r) => (refresh(), toast(r.created ? `${r.created} tasks added from “${r.template_name}”.` : "No new tasks: they were already generated.")),
    onError: (e) => toast(errorMessage(e, "Tasks could not be generated"), "error"),
  });
  const assetTasks = useMutation({
    mutationFn: () => assetsApi.offboardingTasks(record.id),
    onSuccess: (r) => (refresh(), toast(r.open_assignments ? `${r.created} return tasks added (${r.open_assignments} assets held).` : "This employee holds no company assets.")),
    onError: (e) => toast(errorMessage(e, "Could not add asset tasks"), "error"),
  });
  const assignSurvey = useMutation({
    mutationFn: () => surveysApi.assign(surveyId, record.id),
    onSuccess: () => toast("Exit survey sent to the employee."),
    onError: (e) => toast(errorMessage(e, "The survey could not be assigned"), "error"),
  });
  return (
    <>
      {(record.template || (templatesOn && record.can_manage && open)) && (
        <Card title="Template">
          {record.template ? (
            <p className="text-sm text-slate-700">
              Generated from <Link className="font-medium text-brand-700 hover:underline" to={`/checklist-templates/${record.template.id}`}>{record.template.name}</Link> (version {record.template.version}). Later template changes do not alter these tasks.
            </p>
          ) : (
            <div className="space-y-3">
              <Select aria-label="Template to generate tasks from" value={templateId} onChange={(e) => setTemplateId(e.target.value)}>
                <option value="">Best match for this employee</option>
                {(templates.data ?? []).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
              </Select>
              <Button variant="secondary" loading={generate.isPending} onClick={() => generate.mutate()}>Generate tasks</Button>
            </div>
          )}
        </Card>
      )}
      {kind === "offboarding" && record.can_manage && open && assetsOn && (
        <Card title="Company assets">
          <p className="text-sm text-slate-600">Add a “return asset” task for each asset the employee holds. Returning an asset completes its task. No device is locked or wiped by ConnectHiveCRM.</p>
          <Button className="mt-3" variant="secondary" loading={assetTasks.isPending} onClick={() => assetTasks.mutate()}>Add asset return tasks</Button>
        </Card>
      )}
      {kind === "offboarding" && open && exitSurveysOn && can(Perm.SURVEYS_MANAGE) && (
        <Card title="Exit survey">
          {!surveys.data?.items.length ? (
            <p className="text-sm text-slate-600">No open exit survey. <Link to="/surveys/manage" className="font-medium text-brand-700 hover:underline">Create one</Link>.</p>
          ) : (
            <div className="space-y-3">
              <Select aria-label="Exit survey" value={surveyId} onChange={(e) => setSurveyId(e.target.value)}>
                <option value="">Choose a survey</option>
                {surveys.data.items.map((s) => <option key={s.id} value={s.id}>{s.title} ({s.anonymous ? "anonymous" : "named"})</option>)}
              </Select>
              <Button variant="secondary" disabled={!surveyId} loading={assignSurvey.isPending} onClick={() => assignSurvey.mutate()}>Send to employee</Button>
            </div>
          )}
        </Card>
      )}
      {templatesOn && (record.can_manage || can(kind === "onboarding" ? Perm.ONBOARDING_READ : Perm.OFFBOARDING_READ)) && (
        <Card title="Activity">
          {!showActivity ? (
            <Button variant="ghost" onClick={() => setShowActivity(true)}>Show history</Button>
          ) : activity.isLoading ? (
            <LoadingState />
          ) : (
            <ul className="space-y-2 text-sm">
              {(activity.data ?? []).map((a, i) => (
                <li key={i}>
                  <span className="font-medium text-slate-800">{a.action.split(".")[1]?.replaceAll("_", " ")}</span>
                  <span className="block text-xs text-slate-500">{formatDateTime(a.at)}{a.actor && ` · ${a.actor}`}{a.fields.length > 0 && ` · ${a.fields.join(", ")}`}</span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
    </>
  );
}

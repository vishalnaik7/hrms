import { useState, type FormEvent } from "react";

import { Alert, Button, Card, ErrorState, Field, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { DomainsCard } from "@/features/admin/DomainsCard";
import { useAuth } from "@/features/auth/AuthProvider";
import { useCompanySettings, useUpdateCompanySettings } from "@/features/admin/hooks";
import type { CompanySettings } from "@/types/api";
import { Perm } from "@/utils/permissions";

const LANGUAGES: Record<CompanySettings["default_language"], string> = {
  "en-IN": "English (India)",
  "en-US": "English (United States)",
  "en-GB": "English (United Kingdom)",
};
const DATE_FORMATS: CompanySettings["date_format"][] = ["DD/MM/YYYY", "MM/DD/YYYY", "YYYY-MM-DD", "DD MMM YYYY"];

/** Company-wide preferences (typed settings with defaults, validated by the server). */
export function CompanySettingsPage() {
  const settings = useCompanySettings();
  if (settings.isLoading) return <LoadingState />;
  if (settings.error || !settings.data) return <ErrorState error={settings.error} onRetry={() => settings.refetch()} />;
  return <SettingsForm initial={settings.data} />;
}

function SettingsForm({ initial }: { initial: CompanySettings }) {
  const { can } = useAuth();
  const update = useUpdateCompanySettings();
  const [baseline, setBaseline] = useState(initial);
  const [values, setValues] = useState(initial);
  const [message, setMessage] = useState<{ tone: "red" | "green"; text: string } | null>(null);
  const changed = (Object.keys(values) as (keyof CompanySettings)[]).filter((k) => values[k] !== baseline[k]);
  const prefixValid = /^[A-Z]{1,6}$/.test(values.employee_code_prefix);

  const set = <K extends keyof CompanySettings>(key: K, value: CompanySettings[K]) => setValues((v) => ({ ...v, [key]: value }));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!prefixValid) return;
    setMessage(null);
    try {
      const saved = await update.mutateAsync(Object.fromEntries(changed.map((k) => [k, values[k]])));
      setBaseline(saved);
      setValues(saved);
      setMessage({ tone: "green", text: "Settings saved." });
    } catch (err) {
      setMessage({ tone: "red", text: errorMessage(err, "The settings could not be saved") });
    }
  };

  return (
    <>
      <PageHeader title="Company settings" description="Defaults for everyone in your company. Changes are recorded in the audit log." />
      <form onSubmit={submit} className="space-y-6">
        {message && <Alert tone={message.tone}>{message.text}</Alert>}
        <Card title="Language and formats">
          <div className="grid gap-5 sm:grid-cols-2">
            <Field label="Default language" htmlFor="default_language">
              <Select
                id="default_language"
                value={values.default_language}
                onChange={(e) => set("default_language", e.target.value as CompanySettings["default_language"])}
              >
                {Object.entries(LANGUAGES).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Date format" htmlFor="date_format">
              <Select id="date_format" value={values.date_format} onChange={(e) => set("date_format", e.target.value as CompanySettings["date_format"])}>
                {DATE_FORMATS.map((f) => (
                  <option key={f} value={f}>
                    {f}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Time format" htmlFor="time_format">
              <Select id="time_format" value={values.time_format} onChange={(e) => set("time_format", e.target.value as CompanySettings["time_format"])}>
                <option value="24h">24-hour (14:30)</option>
                <option value="12h">12-hour (2:30 PM)</option>
              </Select>
            </Field>
            <Field label="Week starts on" htmlFor="week_starts_on">
              <Select
                id="week_starts_on"
                value={values.week_starts_on}
                onChange={(e) => set("week_starts_on", e.target.value as CompanySettings["week_starts_on"])}
              >
                <option value="monday">Monday</option>
                <option value="sunday">Sunday</option>
              </Select>
            </Field>
          </div>
        </Card>
        <Card title="Employee records">
          <Field
            label="Employee code prefix"
            htmlFor="employee_code_prefix"
            error={prefixValid ? undefined : "1 to 6 capital letters"}
            hint="Used when invitations and imports generate employee codes, e.g. EMP00042."
          >
            <Input
              id="employee_code_prefix"
              className="max-w-40 uppercase"
              maxLength={6}
              aria-invalid={!prefixValid}
              value={values.employee_code_prefix}
              onChange={(e) => set("employee_code_prefix", e.target.value.toUpperCase())}
            />
          </Field>
        </Card>
        <div className="flex justify-end gap-3">
          <Button variant="secondary" disabled={!changed.length} onClick={() => setValues(baseline)}>
            Discard changes
          </Button>
          <Button type="submit" disabled={!changed.length || !prefixValid} loading={update.isPending}>
            Save settings
          </Button>
        </div>
      </form>
      {can(Perm.ORG_SETTINGS_MANAGE) && (
        <div className="mt-6">
          <DomainsCard />
        </div>
      )}
    </>
  );
}

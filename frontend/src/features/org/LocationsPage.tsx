import { useMemo, useState, type FormEvent } from "react";

import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { errorMessage, OrgStatusBadge, OrgTabs, tableHeader } from "@/features/admin/components";
import { useLocationActions, useLocations } from "@/features/admin/hooks";
import type { Location, LocationWrite } from "@/types/api";

export function LocationsPage() {
  const locations = useLocations();
  const { update } = useLocationActions();
  const [editing, setEditing] = useState<Location | "new" | null>(null);
  const [message, setMessage] = useState<{ tone: "red" | "green"; text: string } | null>(null);

  const run = async (loc: Location, body: LocationWrite, success: string) => {
    setMessage(null);
    try {
      await update.mutateAsync({ id: loc.id, ...body });
      setMessage({ tone: "green", text: success });
    } catch (e) {
      setMessage({ tone: "red", text: errorMessage(e, "The location could not be updated") });
    }
  };

  return (
    <>
      <PageHeader
        title="Organisation"
        description="Offices and sites. One location can be the primary (head office) location."
        actions={<Button onClick={() => setEditing("new")}>Add location</Button>}
      />
      <OrgTabs />
      {message && (
        <div className="mb-4">
          <Alert tone={message.tone}>{message.text}</Alert>
        </div>
      )}
      <Card className="overflow-hidden [&>div]:p-0">
        {locations.isLoading ? (
          <LoadingState />
        ) : locations.error ? (
          <div className="p-4">
            <ErrorState error={locations.error} onRetry={() => locations.refetch()} />
          </div>
        ) : !locations.data?.length ? (
          <EmptyState title="No locations yet" />
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50">
                <tr>
                  <th scope="col" className={tableHeader}>Location</th>
                  <th scope="col" className={tableHeader}>Address</th>
                  <th scope="col" className={tableHeader}>Employees</th>
                  <th scope="col" className={tableHeader}>Status</th>
                  <th scope="col" className={tableHeader}>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {locations.data.map((l) => (
                  <tr key={l.id}>
                    <td className="px-4 py-3">
                      <span className="font-medium text-slate-900">{l.name}</span>{" "}
                      <span className="font-mono text-xs text-slate-400">{l.code}</span>
                      {l.is_primary && (
                        <span className="ml-2">
                          <Badge tone="indigo">Primary</Badge>
                        </span>
                      )}
                      {l.timezone && <p className="text-xs text-slate-500">{l.timezone}</p>}
                    </td>
                    <td className="px-4 py-3 text-slate-600">
                      {[l.address, l.city, l.region, l.postal_code, l.country].filter(Boolean).join(", ") || "—"}
                    </td>
                    <td className="px-4 py-3 tabular-nums">{l.employee_count}</td>
                    <td className="px-4 py-3">
                      <OrgStatusBadge status={l.status} />
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex justify-end gap-1">
                        {!l.is_primary && l.status === "active" && (
                          <Button variant="ghost" onClick={() => run(l, { is_primary: true }, `${l.name} is now the primary location.`)}>
                            Make primary
                          </Button>
                        )}
                        <Button variant="ghost" onClick={() => setEditing(l)}>
                          Edit
                        </Button>
                        <Button
                          variant="ghost"
                          disabled={update.isPending}
                          onClick={() =>
                            l.status === "active"
                              ? window.confirm(`Deactivate ${l.name}?`) && run(l, { status: "inactive" }, `${l.name} deactivated.`)
                              : run(l, { status: "active" }, `${l.name} reactivated.`)
                          }
                        >
                          {l.status === "active" ? "Deactivate" : "Reactivate"}
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {editing && (
        <LocationDialog
          location={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={(text) => {
            setEditing(null);
            setMessage({ tone: "green", text });
          }}
        />
      )}
    </>
  );
}

const FIELDS = [
  ["name", "Name", 120],
  ["code", "Code", 20],
  ["address", "Address", 300],
  ["city", "City", 120],
  ["region", "State / region", 120],
  ["postal_code", "Postal code", 20],
  ["country", "Country", 80],
] as const;

function LocationDialog({ location, onClose, onSaved }: { location: Location | null; onClose: () => void; onSaved: (m: string) => void }) {
  const { create, update } = useLocationActions();
  const zones = useMemo(() => (typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : []), []);
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries([...FIELDS.map(([k]) => [k, (location?.[k] as string | null) ?? ""]), ["timezone", location?.timezone ?? ""]]),
  );
  const [primary, setPrimary] = useState(location?.is_primary ?? false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const body: LocationWrite = Object.fromEntries(Object.entries(values).map(([k, v]) => [k, v.trim() || null]));
    body.name = values.name!.trim();
    body.code = values.code!.trim();
    body.is_primary = primary;
    try {
      if (location) await update.mutateAsync({ id: location.id, ...body });
      else await create.mutateAsync(body);
      onSaved(`${body.name} saved.`);
    } catch (err) {
      setError(errorMessage(err, "The location could not be saved"));
    }
  };

  return (
    <Dialog title={location ? `Edit ${location.name}` : "Add location"} onClose={onClose} wide>
      <form onSubmit={submit} className="space-y-4">
        {error && <Alert>{error}</Alert>}
        <div className="grid gap-4 sm:grid-cols-2">
          {FIELDS.map(([key, label, max]) => (
            <Field key={key} label={label} htmlFor={`loc-${key}`} required={key === "name" || key === "code"}>
              <Input
                id={`loc-${key}`}
                required={key === "name" || key === "code"}
                maxLength={max}
                pattern={key === "code" ? "[A-Za-z0-9_-]+" : undefined}
                value={values[key]}
                onChange={(e) => setValues((v) => ({ ...v, [key]: e.target.value }))}
              />
            </Field>
          ))}
          <Field label="Time zone" htmlFor="loc-timezone" hint="Empty = the company's time zone">
            <Select id="loc-timezone" value={values.timezone} onChange={(e) => setValues((v) => ({ ...v, timezone: e.target.value }))}>
              <option value="">Company default</option>
              {zones.map((z) => (
                <option key={z} value={z}>
                  {z}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input type="checkbox" className="size-4 rounded border-slate-300" checked={primary} onChange={(e) => setPrimary(e.target.checked)} />
          Primary location (head office)
        </label>
        <div className="flex justify-end gap-3">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={create.isPending || update.isPending}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/** Phase 19 batch 4: receipt scans (values read from a receipt stay unverified until the employee
 * confirms them) and mileage claims (trips typed by the employee; no location tracking). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import {
  mileageApi,
  receiptApi,
  type MileageSettings,
  type ReceiptConfirm,
  type ReceiptScan,
  type TripWrite,
  type VehicleType,
} from "@/api/financeSecurity";
import { expensesApi } from "@/api/time";
import { Tabs, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, Field, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { Perm } from "@/utils/permissions";

function money(value: string | null, currency?: string | null) {
  if (value == null) return "—";
  return `${currency ? `${currency} ` : ""}${Number(value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function useDraftClaims() {
  const claims = useQuery({ queryKey: ["expenses", "claims", "mine", "draft"], queryFn: () => expensesApi.claims({ mine: true, status: "draft" }) });
  return claims.data?.items ?? [];
}

// --- Receipts -------------------------------------------------------------------------------------

const READ_STATUS: Record<ReceiptScan["status"], string> = {
  extracted: "Read automatically — check it",
  no_text: "No text found — enter the values",
  ocr_unavailable: "Photo receipts are not read automatically — enter the values",
  confirmed: "Confirmed",
  discarded: "Discarded",
};

function confidence(c: number) {
  return c >= 0.8 ? "high" : c >= 0.6 ? "medium" : "low";
}

function ConfirmReceipt({ scan, onClose }: { scan: ReceiptScan; onClose: () => void }) {
  const qc = useQueryClient();
  const claims = useDraftClaims();
  const categories = useQuery({ queryKey: ["expenses", "categories"], queryFn: () => expensesApi.categories() });
  const x = scan.extracted;
  const [form, setForm] = useState<ReceiptConfirm>({
    merchant: scan.merchant ?? x.merchant?.value ?? "",
    receipt_date: scan.receipt_date ?? x.date?.value ?? "",
    amount: scan.amount ?? x.amount?.value ?? "",
    currency: scan.currency ?? x.currency?.value ?? "INR",
    tax_amount: scan.tax_amount ?? x.tax?.value ?? null,
  });
  const [target, setTarget] = useState({ claim_id: "", category_id: "", description: "" });
  const confirm = useMutation({
    mutationFn: () => receiptApi.confirm(scan.id, form),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["receipts"] }), toast("Receipt confirmed.")),
    onError: (e) => toast(errorMessage(e, "The receipt could not be confirmed"), "error"),
  });
  const add = useMutation({
    mutationFn: async () => {
      await receiptApi.confirm(scan.id, form);
      return receiptApi.toExpense(scan.id, target);
    },
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["receipts"] }), qc.invalidateQueries({ queryKey: ["expenses"] }), toast("Added to the claim."), onClose()),
    onError: (e) => toast(errorMessage(e, "The expense could not be added"), "error"),
  });
  const hint = (key: keyof ReceiptScan["extracted"]) => {
    const f = x[key];
    return f ? `Read: ${f.value} (${confidence(f.confidence)} confidence)` : undefined;
  };
  const valid = form.merchant.trim() && form.receipt_date && Number(form.amount) > 0 && form.currency.length === 3;
  return (
    <Dialog title="Check the receipt" description={READ_STATUS[scan.status]} onClose={onClose} wide>
      <div className="space-y-4">
        {scan.duplicate_reason && (
          <Alert>
            {scan.duplicate_reason === "same_file"
              ? "This file was uploaded before. Your approver will see this."
              : "You already have a receipt or expense with the same merchant, date and amount. Your approver will see this."}
          </Alert>
        )}
        <Alert tone="green">Values read from a receipt are not used until you confirm them. Correct anything that is wrong.</Alert>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Merchant" htmlFor="rc-merchant" hint={hint("merchant")}>
            <Input id="rc-merchant" value={form.merchant} onChange={(e) => setForm({ ...form, merchant: e.target.value })} />
          </Field>
          <Field label="Date" htmlFor="rc-date" hint={hint("date")}>
            <Input id="rc-date" type="date" value={form.receipt_date} onChange={(e) => setForm({ ...form, receipt_date: e.target.value })} />
          </Field>
          <Field label="Amount" htmlFor="rc-amount" hint={hint("amount")}>
            <Input id="rc-amount" inputMode="decimal" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} />
          </Field>
          <Field label="Currency" htmlFor="rc-currency" hint={hint("currency")}>
            <Input id="rc-currency" maxLength={3} value={form.currency} onChange={(e) => setForm({ ...form, currency: e.target.value.toUpperCase() })} />
          </Field>
          <Field label="Tax (optional)" htmlFor="rc-tax" hint={hint("tax")}>
            <Input id="rc-tax" inputMode="decimal" value={form.tax_amount ?? ""} onChange={(e) => setForm({ ...form, tax_amount: e.target.value || null })} />
          </Field>
        </div>
        <div className="flex justify-end">
          <Button variant="secondary" onClick={() => confirm.mutate()} loading={confirm.isPending} disabled={!valid}>
            Confirm values
          </Button>
        </div>
        <hr className="border-slate-200" />
        <p className="text-sm font-medium text-slate-700">Add to a draft claim</p>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Claim" htmlFor="rc-claim">
            <Select id="rc-claim" value={target.claim_id} onChange={(e) => setTarget({ ...target, claim_id: e.target.value })}>
              <option value="">Choose…</option>
              {claims.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.number} · {c.title}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Category" htmlFor="rc-category">
            <Select id="rc-category" value={target.category_id} onChange={(e) => setTarget({ ...target, category_id: e.target.value })}>
              <option value="">Choose…</option>
              {(categories.data ?? []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Description" htmlFor="rc-desc">
            <Input id="rc-desc" value={target.description} onChange={(e) => setTarget({ ...target, description: e.target.value })} />
          </Field>
        </div>
        {claims.length === 0 && (
          <p className="text-xs text-slate-500">
            You have no draft claim. <Link to="/expenses" className="text-brand-700">Create one under Expenses</Link>.
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
          <Button onClick={() => add.mutate()} loading={add.isPending} disabled={!valid || !target.claim_id || !target.category_id || target.description.trim().length < 2}>
            Confirm and add
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

export function ReceiptsPage() {
  const qc = useQueryClient();
  const scans = useQuery({ queryKey: ["receipts"], queryFn: receiptApi.list });
  const [open, setOpen] = useState<ReceiptScan | null>(null);
  const upload = useMutation({
    mutationFn: receiptApi.upload,
    onSuccess: (s) => (qc.invalidateQueries({ queryKey: ["receipts"] }), setOpen(s)),
    onError: (e) => toast(errorMessage(e, "The receipt could not be uploaded"), "error"),
  });
  const discard = useMutation({ mutationFn: receiptApi.discard, onSuccess: () => qc.invalidateQueries({ queryKey: ["receipts"] }) });
  return (
    <>
      <PageHeader
        title="Receipts"
        description="Upload a receipt and check what was read from it. PDF receipts with text are read automatically; photos are typed in (no OCR provider is connected)."
      />
      <Card title="Upload a receipt">
        <label className="block text-sm">
          <span className="sr-only">Receipt file</span>
          <input
            type="file"
            accept="application/pdf,image/png,image/jpeg,image/webp"
            aria-label="Receipt file"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) upload.mutate(f);
              e.target.value = "";
            }}
          />
        </label>
        {upload.isPending && <LoadingState label="Reading the receipt…" />}
      </Card>
      <div className="mt-6">
        <Card title="Your receipts">
          {!scans.data?.length ? (
            <EmptyState title="No receipts yet" />
          ) : (
            <ul className="divide-y divide-slate-100 text-sm">
              {scans.data.map((s) => (
                <li key={s.id} className="flex items-center justify-between gap-3 py-2.5">
                  <span>
                    <span className="font-medium text-slate-900">{s.merchant ?? s.extracted.merchant?.value ?? s.file_name ?? "Receipt"}</span>{" "}
                    <span className="text-slate-500">{money(s.amount ?? s.extracted.amount?.value ?? null, s.currency)}</span>
                  </span>
                  <span className="flex items-center gap-2">
                    {s.expense_item_id ? (
                      <Badge tone="green">On a claim</Badge>
                    ) : s.verified ? (
                      <Badge tone="green">Confirmed</Badge>
                    ) : (
                      <Badge tone="amber">Unverified</Badge>
                    )}
                    {s.duplicate_reason && <Badge tone="red">Possible duplicate</Badge>}
                    {!s.expense_item_id && (
                      <>
                        <Button variant="secondary" onClick={() => setOpen(s)}>
                          Check
                        </Button>
                        <Button variant="secondary" onClick={() => discard.mutate(s.id)}>
                          Discard
                        </Button>
                      </>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      {open && <ConfirmReceipt scan={open} onClose={() => setOpen(null)} />}
    </>
  );
}

// --- Mileage --------------------------------------------------------------------------------------

const VEHICLES: Record<VehicleType, string> = { car: "Car", motorcycle: "Motorcycle", bicycle: "Bicycle", other: "Other" };

function TripsCard({ settings }: { settings: MileageSettings }) {
  const qc = useQueryClient();
  const claims = useDraftClaims();
  const [claimId, setClaimId] = useState("");
  const trips = useQuery({ queryKey: ["trips", claimId], queryFn: () => mileageApi.trips(claimId), enabled: !!claimId });
  const empty: TripWrite = { trip_date: "", purpose: "", start_location: "", end_location: "", distance_km: "", round_trip: false, vehicle_type: "car" };
  const [form, setForm] = useState<TripWrite>(empty);
  const invalidate = () => (qc.invalidateQueries({ queryKey: ["trips", claimId] }), qc.invalidateQueries({ queryKey: ["expenses"] }));
  const add = useMutation({
    mutationFn: () => mileageApi.addTrip(claimId, form),
    onSuccess: (t) => (invalidate(), setForm(empty), toast(`Trip added: ${money(t.amount, t.currency)}.`)),
    onError: (e) => toast(errorMessage(e, "The trip could not be added"), "error"),
  });
  const remove = useMutation({ mutationFn: (id: string) => mileageApi.removeTrip(claimId, id), onSuccess: invalidate });
  const evidence = useMutation({
    mutationFn: ({ id, file }: { id: string; file: File }) => mileageApi.evidence(claimId, id, file),
    onSuccess: () => (invalidate(), toast("Evidence attached.")),
    onError: (e) => toast(errorMessage(e, "The file could not be attached"), "error"),
  });
  if (!settings.configured) return <Alert>Mileage claims are not set up for your company yet.</Alert>;
  return (
    <Card title="Trips on a draft claim">
      <Field label="Claim" htmlFor="trip-claim">
        <Select id="trip-claim" value={claimId} onChange={(e) => setClaimId(e.target.value)}>
          <option value="">Choose…</option>
          {claims.map((c) => (
            <option key={c.id} value={c.id}>
              {c.number} · {c.title}
            </option>
          ))}
        </Select>
      </Field>
      {claims.length === 0 && (
        <p className="mt-2 text-xs text-slate-500">
          You have no draft claim. <Link to="/expenses" className="text-brand-700">Create one under Expenses</Link>, then add trips here.
        </p>
      )}
      {claimId && (
        <>
          <ul className="mt-4 divide-y divide-slate-100 text-sm" aria-label="Trips">
            {(trips.data ?? []).map((t) => (
              <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span>
                  <span className="font-medium">
                    {t.start_location} → {t.end_location}
                  </span>{" "}
                  <span className="text-slate-500">
                    {t.trip_date} · {t.billable_km} km × {t.rate_per_km} = {money(t.amount, t.currency)}
                  </span>
                </span>
                <span className="flex items-center gap-2">
                  {t.has_evidence ? <Badge tone="green">Evidence</Badge> : null}
                  <label className="cursor-pointer text-xs font-medium text-brand-700">
                    Attach evidence
                    <input
                      type="file"
                      className="sr-only"
                      accept="application/pdf,image/png,image/jpeg,image/webp"
                      onChange={(e) => {
                        const file = e.target.files?.[0];
                        if (file) evidence.mutate({ id: t.id, file });
                      }}
                    />
                  </label>
                  <button type="button" className="text-xs text-red-700 hover:underline" onClick={() => remove.mutate(t.id)}>
                    Remove
                  </button>
                </span>
              </li>
            ))}
          </ul>
          <form
            className="mt-4 grid gap-3 sm:grid-cols-2"
            onSubmit={(e) => {
              e.preventDefault();
              add.mutate();
            }}
          >
            <Field label="Date" htmlFor="trip-date">
              <Input id="trip-date" type="date" value={form.trip_date} onChange={(e) => setForm({ ...form, trip_date: e.target.value })} />
            </Field>
            <Field label="Vehicle" htmlFor="trip-vehicle">
              <Select id="trip-vehicle" value={form.vehicle_type} onChange={(e) => setForm({ ...form, vehicle_type: e.target.value as VehicleType })}>
                {settings.vehicle_types.map((v) => (
                  <option key={v} value={v}>
                    {VEHICLES[v]}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="From" htmlFor="trip-from">
              <Input id="trip-from" value={form.start_location} onChange={(e) => setForm({ ...form, start_location: e.target.value })} />
            </Field>
            <Field label="To" htmlFor="trip-to">
              <Input id="trip-to" value={form.end_location} onChange={(e) => setForm({ ...form, end_location: e.target.value })} />
            </Field>
            <Field label="Distance one way (km)" htmlFor="trip-km" hint={`Up to ${settings.max_km_per_trip} km`}>
              <Input id="trip-km" inputMode="decimal" value={form.distance_km} onChange={(e) => setForm({ ...form, distance_km: e.target.value })} />
            </Field>
            <Field label="Purpose" htmlFor="trip-purpose">
              <Input id="trip-purpose" value={form.purpose} onChange={(e) => setForm({ ...form, purpose: e.target.value })} />
            </Field>
            <label className="flex items-center gap-2 text-sm sm:col-span-2">
              <input type="checkbox" checked={form.round_trip} onChange={(e) => setForm({ ...form, round_trip: e.target.checked })} /> Return journey (counts the distance twice)
            </label>
            {settings.evidence_required_above_km && (
              <p className="text-xs text-slate-500 sm:col-span-2">
                Trips over {settings.evidence_required_above_km} km need evidence (map, toll or parking receipt) before the claim can be submitted.
              </p>
            )}
            <div className="sm:col-span-2">
              <Button type="submit" loading={add.isPending} disabled={!form.trip_date || !form.start_location || !form.end_location || !(Number(form.distance_km) > 0) || form.purpose.length < 3}>
                Add trip
              </Button>
            </div>
          </form>
        </>
      )}
    </Card>
  );
}

function MileageAdmin({ settings }: { settings: MileageSettings }) {
  const qc = useQueryClient();
  const categories = useQuery({ queryKey: ["expenses", "categories"], queryFn: () => expensesApi.categories() });
  const rates = useQuery({ queryKey: ["mileage", "rates"], queryFn: mileageApi.rates });
  const [s, setS] = useState({
    category_id: settings.category_id ?? "",
    evidence_required_above_km: settings.evidence_required_above_km,
    max_km_per_trip: settings.max_km_per_trip,
  });
  const [rate, setRate] = useState({ vehicle_type: "car" as VehicleType, rate_per_km: "", currency: "INR", effective_from: "", effective_to: null as string | null, note: null as string | null });
  const save = useMutation({
    mutationFn: () => mileageApi.saveSettings(s),
    onSuccess: (d) => (qc.setQueryData(["mileage", "settings"], d), toast("Settings saved.")),
    onError: (e) => toast(errorMessage(e, "The settings could not be saved"), "error"),
  });
  const addRate = useMutation({
    mutationFn: () => mileageApi.createRate(rate),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["mileage", "rates"] }), toast("Rate added.")),
    onError: (e) => toast(errorMessage(e, "The rate could not be added"), "error"),
  });
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card title="Mileage settings">
        <div className="space-y-3">
          <Field label="Expense category for mileage" htmlFor="mil-cat">
            <Select id="mil-cat" value={s.category_id} onChange={(e) => setS({ ...s, category_id: e.target.value })}>
              <option value="">Choose…</option>
              {(categories.data ?? []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Evidence required above (km, optional)" htmlFor="mil-evidence">
            <Input id="mil-evidence" inputMode="decimal" value={s.evidence_required_above_km ?? ""} onChange={(e) => setS({ ...s, evidence_required_above_km: e.target.value || null })} />
          </Field>
          <Field label="Longest trip allowed (km)" htmlFor="mil-max">
            <Input id="mil-max" inputMode="decimal" value={s.max_km_per_trip} onChange={(e) => setS({ ...s, max_km_per_trip: e.target.value })} />
          </Field>
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!s.category_id}>
            Save settings
          </Button>
        </div>
      </Card>
      <Card title="Rates per km">
        <ul className="mb-4 divide-y divide-slate-100 text-sm">
          {(rates.data ?? []).map((r) => (
            <li key={r.id} className="flex justify-between py-2">
              <span>
                {VEHICLES[r.vehicle_type]} · {r.currency} {r.rate_per_km}/km
              </span>
              <span className="text-slate-500">
                from {r.effective_from}
                {r.effective_to ? ` to ${r.effective_to}` : ""}
              </span>
            </li>
          ))}
        </ul>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Vehicle" htmlFor="rate-vehicle">
            <Select id="rate-vehicle" value={rate.vehicle_type} onChange={(e) => setRate({ ...rate, vehicle_type: e.target.value as VehicleType })}>
              {Object.entries(VEHICLES).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Rate per km" htmlFor="rate-value">
            <Input id="rate-value" inputMode="decimal" value={rate.rate_per_km} onChange={(e) => setRate({ ...rate, rate_per_km: e.target.value })} />
          </Field>
          <Field label="Currency" htmlFor="rate-currency">
            <Input id="rate-currency" maxLength={3} value={rate.currency} onChange={(e) => setRate({ ...rate, currency: e.target.value.toUpperCase() })} />
          </Field>
          <Field label="Effective from" htmlFor="rate-from">
            <Input id="rate-from" type="date" value={rate.effective_from} onChange={(e) => setRate({ ...rate, effective_from: e.target.value })} />
          </Field>
          <div className="sm:col-span-2">
            <Button onClick={() => addRate.mutate()} loading={addRate.isPending} disabled={!(Number(rate.rate_per_km) > 0) || !rate.effective_from}>
              Add rate
            </Button>
          </div>
        </div>
      </Card>
    </div>
  );
}

function MileageReport() {
  const today = new Date().toISOString().slice(0, 10);
  const [range, setRange] = useState({ start: `${today.slice(0, 7)}-01`, end: today });
  const report = useQuery({ queryKey: ["mileage", "report", range], queryFn: () => mileageApi.report(range.start, range.end) });
  return (
    <Card title="Mileage report">
      <div className="mb-4 flex flex-wrap gap-3">
        <Field label="From" htmlFor="rep-from">
          <Input id="rep-from" type="date" value={range.start} onChange={(e) => setRange({ ...range, start: e.target.value })} />
        </Field>
        <Field label="To" htmlFor="rep-to">
          <Input id="rep-to" type="date" value={range.end} onChange={(e) => setRange({ ...range, end: e.target.value })} />
        </Field>
      </div>
      {!report.data?.length ? (
        <EmptyState title="No submitted trips in this range" />
      ) : (
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-slate-500">
            <tr>
              <th className="py-1">Employee</th>
              <th>Month</th>
              <th className="text-right">Trips</th>
              <th className="text-right">km</th>
              <th className="text-right">Amount</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {report.data.map((r) => (
              <tr key={`${r.employee_code}-${r.month}-${r.currency}`}>
                <td className="py-1.5">
                  {r.employee_name} <span className="text-xs text-slate-400">{r.employee_code}</span>
                </td>
                <td>{r.month}</td>
                <td className="text-right">{r.trips}</td>
                <td className="text-right">{r.km}</td>
                <td className="text-right">{money(r.amount, r.currency)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

export function MileagePage() {
  const { can } = useAuth();
  const settings = useQuery({ queryKey: ["mileage", "settings"], queryFn: mileageApi.settings });
  const tabs = [
    ...(can(Perm.EXPENSES_SUBMIT) ? [{ id: "trips", label: "My trips" }] : []),
    ...(can(Perm.EXPENSES_READ_ALL) ? [{ id: "report", label: "Report" }] : []),
    ...(can(Perm.EXPENSES_MANAGE) ? [{ id: "settings", label: "Settings and rates" }] : []),
  ];
  const [tab, setTab] = useState(tabs[0]?.id ?? "trips");
  if (!settings.data) return <LoadingState />;
  return (
    <>
      <PageHeader title="Mileage" description="Business trips entered by you and paid at your company's rate per km. Your location is never tracked." />
      {tabs.length > 1 && <Tabs label="Mileage sections" tabs={tabs} active={tab} onChange={setTab} />}
      <div className="mt-6">
        {tab === "trips" && <TripsCard settings={settings.data} />}
        {tab === "report" && <MileageReport />}
        {tab === "settings" && <MileageAdmin settings={settings.data} />}
      </div>
    </>
  );
}

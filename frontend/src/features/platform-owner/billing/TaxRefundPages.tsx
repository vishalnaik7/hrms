import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { ApiError } from "@/api/client";
import { idempotencyKey, platformBillingApi } from "@/api/billing";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import type { Invoice, Refund, TaxRate } from "@/types/api";
import { formatDate, formatMinor } from "@/utils/format";

const APPLIES: Record<TaxRate["applies_to"], string> = {
  any: "Every domestic supply",
  same_region: "Same state/region as the seller",
  other_region: "Other state/region",
  cross_border: "Customer in another country",
};
const REFUND_TONE: Record<Refund["status"], "amber" | "green" | "red" | "gray"> = { requested: "gray", pending: "amber", succeeded: "green", failed: "red" };
const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

/** Platform: tax components entered from validated rules. Nothing ships pre-filled. */
export function TaxRatesPage() {
  const qc = useQueryClient();
  const rates = useQuery({ queryKey: ["platform", "tax-rates"], queryFn: platformBillingApi.taxRates });
  const [form, setForm] = useState({ country: "IN", component: "", rate: "", applies_to: "any" as TaxRate["applies_to"], effective_from: "", approval_note: "" });
  const [error, setError] = useState<string | null>(null);
  const add = useMutation({
    mutationFn: () =>
      platformBillingApi.addTaxRate({
        country: form.country.toUpperCase(),
        component: form.component.trim(),
        rate_bp: Math.round(Number(form.rate) * 100),
        applies_to: form.applies_to,
        effective_from: form.effective_from,
        effective_to: null,
        approval_note: form.approval_note.trim(),
      }),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["platform", "tax-rates"] }), setForm({ ...form, component: "", rate: "", approval_note: "" }), setError(null)),
    onError: (e) => setError(message(e, "The rate could not be added")),
  });
  const [ending, setEnding] = useState<TaxRate | null>(null);
  const valid = form.component.trim() && form.rate !== "" && Number(form.rate) >= 0 && Number(form.rate) <= 100 && form.effective_from && form.approval_note.trim().length >= 10;
  return (
    <>
      <PageHeader title="Tax rates" description="Tax components applied to subscription invoices. Enter only rules validated by a qualified tax professional; issued invoices keep the tax they were issued with." />
      <Alert>No tax rates ship with ConnectHiveCRM. Without rules, invoices carry no tax (or the legacy flat rate, if configured) and say so.</Alert>
      <div className="mt-6 grid gap-6 lg:grid-cols-3">
        <Card title="Configured components" className="overflow-hidden lg:col-span-2 [&>div]:p-0">
          {rates.isLoading ? <LoadingState /> : rates.error ? <ErrorState error={rates.error} /> : !rates.data?.length ? <EmptyState title="No tax rates configured" /> : (
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-sm">
                <thead className="bg-slate-50 text-left text-xs font-semibold tracking-wide text-slate-600 uppercase">
                  <tr><th scope="col" className="px-4 py-3">Component</th><th scope="col" className="px-4 py-3">Rate</th><th scope="col" className="px-4 py-3">Applies to</th><th scope="col" className="px-4 py-3">Effective</th><th scope="col" className="px-4 py-3"><span className="sr-only">Actions</span></th></tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {rates.data.map((r) => (
                    <tr key={r.id}>
                      <td className="px-4 py-3"><span className="font-medium">{r.component}</span> <span className="text-xs text-slate-500">{r.country}</span><p className="text-xs text-slate-500">{r.approval_note}</p></td>
                      <td className="px-4 py-3 tabular-nums">{r.rate_bp / 100}%</td>
                      <td className="px-4 py-3">{APPLIES[r.applies_to]}</td>
                      <td className="px-4 py-3 text-xs">{formatDate(r.effective_from)} – {r.effective_to ? formatDate(r.effective_to) : "open"}</td>
                      <td className="px-4 py-3 text-right">{!r.effective_to && <Button variant="ghost" onClick={() => setEnding(r)}>End</Button>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
        <Card title="Add a component">
          <form className="space-y-3" noValidate onSubmit={(e: FormEvent) => (e.preventDefault(), add.mutate())}>
            {error && <Alert>{error}</Alert>}
            <Field label="Country (seller)" htmlFor="tr-country"><Input id="tr-country" maxLength={2} value={form.country} onChange={(e) => setForm({ ...form, country: e.target.value.toUpperCase() })} /></Field>
            <Field label="Component name" htmlFor="tr-comp" hint="e.g. CGST, SGST, IGST, VAT"><Input id="tr-comp" maxLength={20} value={form.component} onChange={(e) => setForm({ ...form, component: e.target.value })} /></Field>
            <Field label="Rate (%)" htmlFor="tr-rate"><Input id="tr-rate" inputMode="decimal" value={form.rate} onChange={(e) => setForm({ ...form, rate: e.target.value })} /></Field>
            <Field label="Applies to" htmlFor="tr-applies"><Select id="tr-applies" value={form.applies_to} onChange={(e) => setForm({ ...form, applies_to: e.target.value as TaxRate["applies_to"] })}>{Object.entries(APPLIES).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></Field>
            <Field label="Effective from" htmlFor="tr-from"><Input id="tr-from" type="date" value={form.effective_from} onChange={(e) => setForm({ ...form, effective_from: e.target.value })} /></Field>
            <Field label="Validated by / basis" htmlFor="tr-note" hint="Required: who approved this rule and on what basis."><Textarea id="tr-note" rows={2} maxLength={300} value={form.approval_note} onChange={(e) => setForm({ ...form, approval_note: e.target.value })} /></Field>
            <Button type="submit" disabled={!valid} loading={add.isPending}>Add component</Button>
          </form>
        </Card>
      </div>
      {ending && <EndRateDialog rate={ending} onClose={() => setEnding(null)} />}
    </>
  );
}

function EndRateDialog({ rate, onClose }: { rate: TaxRate; onClose: () => void }) {
  const qc = useQueryClient();
  const [date, setDate] = useState("");
  const end = useMutation({
    mutationFn: () => platformBillingApi.endTaxRate(rate.id, date),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["platform", "tax-rates"] }), onClose()),
  });
  return (
    <Dialog title={`End ${rate.component}`} description="The rate stops applying to invoices issued on or after this date. It is never edited or deleted." onClose={onClose}>
      {end.error && <Alert>{message(end.error, "The rate could not be ended")}</Alert>}
      <Field label="Last day + 1 (end date)" htmlFor="tr-end"><Input id="tr-end" type="date" value={date} onChange={(e) => setDate(e.target.value)} /></Field>
      <div className="mt-6 flex justify-end gap-3">
        <Button variant="secondary" onClick={onClose}>Cancel</Button>
        <Button disabled={!date} loading={end.isPending} onClick={() => end.mutate()}>End rate</Button>
      </div>
    </Dialog>
  );
}

/** Refund (part of) a paid invoice's payment. Pending until the provider confirms. */
export function RefundDialog({ invoice, onClose }: { invoice: Invoice; onClose: () => void }) {
  const qc = useQueryClient();
  const paymentId = invoice.payment_id!;
  const refunds = useQuery({ queryKey: ["platform", "refunds", paymentId], queryFn: () => platformBillingApi.refunds(paymentId) });
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [key] = useState(idempotencyKey);
  const refund = useMutation({
    mutationFn: () => platformBillingApi.refund(paymentId, { amount_minor: Math.round(Number(amount) * 100), reason: reason.trim(), confirm: true }, key),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["platform", "refunds", paymentId] }),
  });
  const refundable = invoice.amount_paid_minor - (invoice.refunded_minor ?? 0);
  const minor = Math.round(Number(amount) * 100);
  return (
    <Dialog title={`Refund ${invoice.number}`} description="Money moves only when the payment provider processes the refund; it stays pending until the provider's verified confirmation arrives." onClose={onClose} wide>
      {invoice.is_simulated && <Alert>Simulated payment: the refund is simulated too.</Alert>}
      {refunds.data && refunds.data.length > 0 && (
        <ul className="mb-4 space-y-1 text-sm">
          {refunds.data.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center gap-2">
              <Badge tone={REFUND_TONE[r.status]}>{r.status}</Badge> {formatMinor(r.amount_minor, r.currency)} · {r.reason} · {formatDate(r.created_at)}
              {r.failure_reason && <span className="text-xs text-danger">{r.failure_reason}</span>}
            </li>
          ))}
        </ul>
      )}
      {refund.data ? (
        <Alert tone={refund.data.status === "failed" ? "red" : "green"}>
          {refund.data.status === "succeeded" ? "Refund confirmed." : refund.data.status === "failed" ? `Refund failed: ${refund.data.failure_reason}` : "Refund requested; waiting for the provider's confirmation."}
        </Alert>
      ) : (
        <form className="space-y-4" noValidate onSubmit={(e) => (e.preventDefault(), refund.mutate())}>
          {refund.error && <Alert>{message(refund.error, "The refund could not be requested")}</Alert>}
          <Field label={`Amount (${invoice.currency})`} htmlFor="rf-amount" hint={`At most ${formatMinor(refundable, invoice.currency)} (less any refunds in progress).`}><Input id="rf-amount" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} /></Field>
          <Field label="Reason" htmlFor="rf-reason" required><Textarea id="rf-reason" rows={2} maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          <label className="flex items-start gap-2 text-sm"><input type="checkbox" className="mt-0.5" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} /> I confirm this refund of {amount ? formatMinor(minor || 0, invoice.currency) : "the amount above"} to the customer.</label>
          <div className="flex justify-end gap-3">
            <Button variant="secondary" onClick={onClose}>Cancel</Button>
            <Button type="submit" variant="danger" disabled={!confirmed || !(minor > 0) || minor > refundable || reason.trim().length < 5} loading={refund.isPending}>Request refund</Button>
          </div>
        </form>
      )}
    </Dialog>
  );
}

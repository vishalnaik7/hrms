import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";

import { subscriptionApi } from "@/api/billing";
import { toast } from "@/components/feedback";
import { Button, Card, ErrorState, Field, Input, LoadingState, Textarea } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import type { TaxProfile } from "@/types/api";

/** The company's billing identity for tax (legal name, tax id such as a GSTIN, country, state).
 *  Copied into each invoice when it is issued; issued invoices never change. */
export function TaxProfileCard({ canEdit }: { canEdit: boolean }) {
  const qc = useQueryClient();
  const profile = useQuery({ queryKey: ["subscription", "tax-profile"], queryFn: subscriptionApi.taxProfile });
  const [form, setForm] = useState<Omit<TaxProfile, "updated_at">>({ legal_name: "", tax_id: "", country: "IN", region: "", address: "" });
  useEffect(() => {
    if (profile.data) setForm({ legal_name: profile.data.legal_name, tax_id: profile.data.tax_id ?? "", country: profile.data.country, region: profile.data.region ?? "", address: profile.data.address ?? "" });
  }, [profile.data]);
  const save = useMutation({
    mutationFn: () =>
      subscriptionApi.saveTaxProfile({
        legal_name: form.legal_name.trim(),
        tax_id: form.tax_id?.trim() || null,
        country: form.country.trim().toUpperCase(),
        region: form.region?.trim().toUpperCase() || null,
        address: form.address?.trim() || null,
      }),
    onSuccess: (p) => (qc.setQueryData(["subscription", "tax-profile"], p), toast("Billing details saved. They apply to invoices issued from now on.")),
    onError: (e) => toast(errorMessage(e, "The billing details could not be saved"), "error"),
  });
  const submit = (e: FormEvent) => (e.preventDefault(), save.mutate());
  if (profile.isLoading) return <Card title="Billing details for invoices"><LoadingState /></Card>;
  if (profile.error) return <Card title="Billing details for invoices"><ErrorState error={profile.error} /></Card>;
  return (
    <Card title="Billing details for invoices">
      <p className="mb-4 text-sm text-slate-600">Printed on your invoices and used to determine which taxes apply. Changes affect invoices issued afterwards only.</p>
      <form className="grid gap-4 sm:grid-cols-2" onSubmit={submit} noValidate>
        <Field label="Legal name" htmlFor="tp-name" required><Input id="tp-name" disabled={!canEdit} maxLength={200} value={form.legal_name} onChange={(e) => setForm({ ...form, legal_name: e.target.value })} /></Field>
        <Field label="Tax registration ID (e.g. GSTIN)" htmlFor="tp-taxid"><Input id="tp-taxid" disabled={!canEdit} maxLength={30} value={form.tax_id ?? ""} onChange={(e) => setForm({ ...form, tax_id: e.target.value })} /></Field>
        <Field label="Country (2-letter code)" htmlFor="tp-country" required><Input id="tp-country" disabled={!canEdit} maxLength={2} value={form.country} onChange={(e) => setForm({ ...form, country: e.target.value.toUpperCase() })} /></Field>
        <Field label="State / region code" htmlFor="tp-region" hint="Decides which tax components apply (same or other state)."><Input id="tp-region" disabled={!canEdit} maxLength={10} value={form.region ?? ""} onChange={(e) => setForm({ ...form, region: e.target.value.toUpperCase() })} /></Field>
        <Field label="Billing address" htmlFor="tp-address" className="sm:col-span-2"><Textarea id="tp-address" disabled={!canEdit} rows={2} maxLength={500} value={form.address ?? ""} onChange={(e) => setForm({ ...form, address: e.target.value })} /></Field>
        {canEdit && <div className="sm:col-span-2"><Button type="submit" disabled={form.legal_name.trim().length < 2 || form.country.length !== 2} loading={save.isPending}>Save billing details</Button></div>}
      </form>
    </Card>
  );
}

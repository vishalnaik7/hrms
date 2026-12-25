import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { domainsApi, type CompanyDomain, type DomainList } from "@/api/endpoints";
import { ConfirmDialog, toast } from "@/components/feedback";
import { Badge, Button, Card, ErrorState, Field, Input, LoadingState } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { formatDateTime } from "@/utils/format";

const STATUS: Record<CompanyDomain["status"], { label: string; tone: "gray" | "amber" | "green" | "red" }> = {
  pending: { label: "Waiting for DNS", tone: "amber" },
  verified: { label: "Verified", tone: "green" },
  failed: { label: "Verification lost", tone: "red" },
};
const RESULT: Record<string, string> = {
  ok: "record found",
  txt_not_found: "no TXT record found yet (DNS changes can take a while)",
  txt_mismatch: "a TXT record exists but the value does not match",
  dns_error: "DNS did not answer; try again later",
};

/** Company's own domains: claim, prove control with a DNS TXT record, then it routes. */
export function DomainsCard() {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["company", "domains"], queryFn: domainsApi.list });
  const [hostname, setHostname] = useState("");
  const [removing, setRemoving] = useState<CompanyDomain | null>(null);
  const setList = (d: DomainList) => qc.setQueryData(["company", "domains"], d);
  const refresh = () => qc.invalidateQueries({ queryKey: ["company", "domains"] });
  const add = useMutation({
    mutationFn: domainsApi.add,
    onSuccess: () => (setHostname(""), refresh(), toast("Domain added. Publish the DNS record, then verify.")),
    onError: (e) => toast(errorMessage(e, "Could not add the domain"), "error"),
  });
  const verify = useMutation({
    mutationFn: domainsApi.verify,
    onSuccess: (d) => (refresh(), toast(d.status === "verified" ? `${d.hostname} is verified.` : `Not verified: ${RESULT[d.last_check_result ?? ""] ?? d.last_check_result}.`, d.status === "verified" ? "success" : "error")),
    onError: (e) => toast(errorMessage(e, "Could not check DNS"), "error"),
  });
  const primary = useMutation({
    mutationFn: domainsApi.makePrimary,
    onSuccess: (d) => (setList(d), toast("Primary address changed. New e-mails link to it.")),
    onError: (e) => toast(errorMessage(e, "Could not change the primary address"), "error"),
  });
  const remove = useMutation({
    mutationFn: domainsApi.remove,
    onSuccess: (d) => (setList(d), setRemoving(null), toast("Domain removed.")),
    onError: (e) => toast(errorMessage(e, "Could not remove the domain"), "error"),
  });

  if (list.isLoading) return <LoadingState />;
  if (list.error || !list.data) return <ErrorState error={list.error} onRetry={() => list.refetch()} />;
  const submit = (e: FormEvent) => (e.preventDefault(), add.mutate(hostname.trim()));
  return (
    <Card title="Domains">
      <div className="space-y-4 text-sm">
        <p className="text-slate-600">People reach your company at these addresses. A domain of your own works only after a DNS record proves you control it; it is checked again every day.</p>
        <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
          {list.data.items.map((d) => (
            <li key={d.id} className="space-y-2 p-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium text-slate-900">{d.hostname}</span>
                {d.kind === "subdomain" ? <Badge tone="gray">Platform address</Badge> : <Badge tone={STATUS[d.status].tone}>{STATUS[d.status].label}</Badge>}
                {d.is_primary && <Badge tone="green">Primary</Badge>}
                <span className="ml-auto flex flex-wrap gap-2">
                  {d.kind === "custom" && d.status !== "verified" && <Button variant="secondary" loading={verify.isPending && verify.variables === d.id} onClick={() => verify.mutate(d.id)}>Verify</Button>}
                  {d.routing && !d.is_primary && <Button variant="secondary" loading={primary.isPending} onClick={() => primary.mutate(d.id)}>Make primary</Button>}
                  {d.kind === "custom" && <Button variant="ghost" onClick={() => setRemoving(d)}>Remove</Button>}
                </span>
              </div>
              {d.kind === "custom" && d.status !== "verified" && d.txt_name && (
                <div className="grid gap-2 sm:grid-cols-2">
                  <Field label="TXT record name" htmlFor={`txt-name-${d.id}`}><Input id={`txt-name-${d.id}`} readOnly value={d.txt_name} /></Field>
                  <Field label="TXT record value" htmlFor={`txt-value-${d.id}`}><Input id={`txt-value-${d.id}`} readOnly value={d.txt_value ?? ""} /></Field>
                </div>
              )}
              {d.kind === "custom" && (
                <p className="text-xs text-slate-500">
                  {d.cname_target ? <>Point {d.hostname} at <span className="font-mono">{d.cname_target}</span> with a CNAME record. </> : <>Ask your platform administrator which address to point {d.hostname} at. </>}
                  {d.last_checked_at && <>Last check {formatDateTime(d.last_checked_at)}: {RESULT[d.last_check_result ?? ""] ?? d.last_check_result}. </>}
                  {d.expires_at && <>Unverified claims are released on {formatDateTime(d.expires_at)}.</>}
                </p>
              )}
            </li>
          ))}
        </ul>
        {list.data.available ? (
          <form className="flex flex-wrap items-end gap-2" onSubmit={submit}>
            <Field label="Add your own domain" htmlFor="new-domain" className="min-w-64 flex-1">
              <Input id="new-domain" placeholder="hr.example.com" value={hostname} onChange={(e) => setHostname(e.target.value)} />
            </Field>
            <Button type="submit" disabled={!hostname.trim()} loading={add.isPending}>Add domain</Button>
          </form>
        ) : (
          <p className="text-slate-500">Custom domains are not enabled on this installation.</p>
        )}
      </div>
      {removing && (
        <ConfirmDialog title="Remove domain" confirmLabel="Remove" busy={remove.isPending} onConfirm={() => remove.mutate(removing.id)} onCancel={() => setRemoving(null)}>
          {removing.hostname} will stop opening your company. People can still use the platform address.
        </ConfirmDialog>
      )}
    </Card>
  );
}

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileSignature, Plus } from "lucide-react";
import { useEffect, useState } from "react";

import { documentsApi } from "@/api/hr";
import { esignApi } from "@/api/strength";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, TableSkeleton, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { ManagerPicker } from "@/features/employees/ManagerPicker";
import { SIMULATED_NOTE, StatusPill } from "@/features/strength/shared";
import type { EmployeeRef } from "@/types/api";
import type { SignatureRequest } from "@/types/strength";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const SIG_STATUS = {
  sent: { label: "Waiting for signatures", tone: "amber" as const },
  partially_signed: { label: "Partly signed", tone: "amber" as const },
  completed: { label: "Completed", tone: "green" as const },
  declined: { label: "Declined", tone: "red" as const },
  expired: { label: "Expired", tone: "gray" as const },
  cancelled: { label: "Cancelled", tone: "gray" as const },
  failed: { label: "Failed", tone: "red" as const },
};

function ConfigCard() {
  const qc = useQueryClient();
  const cfg = useQuery({ queryKey: ["esign", "config"], queryFn: esignApi.config });
  const [provider, setProvider] = useState("");
  const [account, setAccount] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [secret, setSecret] = useState("");
  useEffect(() => {
    if (cfg.data) {
      setProvider(cfg.data.provider ?? cfg.data.available_providers[0]?.code ?? "");
      setAccount(cfg.data.account_id ?? "");
    }
  }, [cfg.data]);
  const save = useMutation({
    mutationFn: () => esignApi.saveConfig({ provider, account_id: account || null, api_key: apiKey || null, webhook_secret: secret || null }),
    onSuccess: (c) => (qc.setQueryData(["esign", "config"], c), setApiKey(""), setSecret(""), toast("Saved. Test the connection to start using it.")),
    onError: (e) => toast(errorMessage(e, "Could not save"), "error"),
  });
  const test = useMutation({
    mutationFn: esignApi.test,
    onSuccess: (c) => (qc.setQueryData(["esign", "config"], c), toast(c.last_test_ok ? "Connection works." : "The test failed.", c.last_test_ok ? "success" : "error")),
  });
  if (cfg.isLoading) return <LoadingState />;
  if (cfg.error || !cfg.data) return <ErrorState error={cfg.error} />;
  const c = cfg.data;
  return (
    <Card title="Provider" actions={<Badge tone={c.status === "active" ? "green" : "gray"}>{c.status === "active" ? "Connected" : c.configured ? "Not tested" : "Not configured"}</Badge>}>
      {!c.available_providers.length ? (
        <Alert>No e-signature provider is available in this installation. A provider adapter (for example DocuSign or Zoho Sign) must be implemented and tested before documents can be signed electronically.</Alert>
      ) : (
        <form className="space-y-4" onSubmit={(e) => (e.preventDefault(), save.mutate())}>
          {c.simulated && <Alert>{SIMULATED_NOTE}</Alert>}
          <Field label="Provider" htmlFor="es-prov">
            <Select id="es-prov" value={provider} onChange={(e) => setProvider(e.target.value)}>
              {c.available_providers.map((p) => <option key={p.code} value={p.code}>{p.name}</option>)}
            </Select>
          </Field>
          <Field label="Account ID" htmlFor="es-acct"><Input id="es-acct" value={account} onChange={(e) => setAccount(e.target.value)} /></Field>
          <Field label="API key" htmlFor="es-key" hint={c.api_key_hint ? `Stored (${c.api_key_hint}); leave empty to keep` : "Stored encrypted, never shown again"}>
            <Input id="es-key" type="password" autoComplete="new-password" value={apiKey} onChange={(e) => setApiKey(e.target.value)} />
          </Field>
          <Field label="Webhook signing secret" htmlFor="es-secret" hint={c.webhook_secret_set ? "Stored; leave empty to keep" : "At least 16 characters, from your provider"}>
            <Input id="es-secret" type="password" autoComplete="new-password" value={secret} onChange={(e) => setSecret(e.target.value)} />
          </Field>
          <Field label="Webhook URL (register with your provider)" htmlFor="es-hook"><Input id="es-hook" readOnly value={c.webhook_url} /></Field>
          <div className="flex gap-2">
            <Button type="submit" loading={save.isPending}>Save</Button>
            {c.configured && <Button variant="secondary" loading={test.isPending} onClick={() => test.mutate()}>Test connection</Button>}
          </div>
          {c.last_test_at && <p className="text-xs text-slate-500">Last test {formatDateTime(c.last_test_at)}: {c.last_test_message}</p>}
        </form>
      )}
    </Card>
  );
}

function SendDialog({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const [employee, setEmployee] = useState<EmployeeRef | null>(null);
  const [documentId, setDocumentId] = useState("");
  const [subject, setSubject] = useState("");
  const [message, setMessage] = useState("");
  const [signatory, setSignatory] = useState({ name: "", email: "" });
  const [days, setDays] = useState(14);
  const docs = useQuery({ queryKey: ["documents", employee?.id, false], queryFn: () => documentsApi.list(employee!.id), enabled: !!employee });
  const send = useMutation({
    mutationFn: () =>
      esignApi.create({
        document_id: documentId,
        subject,
        message: message || null,
        extra_recipients: signatory.name && signatory.email ? [signatory] : [],
        expires_in_days: days,
      }),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["esign", "requests"] }), toast("Sent for signature."), onClose()),
    onError: (e) => toast(errorMessage(e, "Could not send"), "error"),
  });
  return (
    <Dialog title="Send a document for signature" onClose={onClose} wide>
      <form className="grid gap-4 sm:grid-cols-2" onSubmit={(e) => (e.preventDefault(), documentId && subject.trim().length >= 3 && send.mutate())}>
        <Field label="Employee" htmlFor="es-emp" className="sm:col-span-2"><ManagerPicker id="es-emp" value={employee} onChange={(e) => (setEmployee(e), setDocumentId(""))} /></Field>
        <Field label="Document" htmlFor="es-doc" className="sm:col-span-2">
          <Select id="es-doc" value={documentId} disabled={!employee} onChange={(e) => setDocumentId(e.target.value)}>
            <option value="">{employee ? "Choose a document" : "Choose the employee first"}</option>
            {(docs.data ?? []).filter((d) => d.status === "active").map((d) => <option key={d.id} value={d.id}>{d.title} ({d.category.name})</option>)}
          </Select>
        </Field>
        <Field label="Subject" htmlFor="es-subj" className="sm:col-span-2"><Input id="es-subj" maxLength={200} value={subject} onChange={(e) => setSubject(e.target.value)} /></Field>
        <Field label="Message (optional)" htmlFor="es-msg" className="sm:col-span-2"><Textarea id="es-msg" rows={2} maxLength={1000} value={message} onChange={(e) => setMessage(e.target.value)} /></Field>
        <Field label="Company signatory name (optional)" htmlFor="es-sn"><Input id="es-sn" value={signatory.name} onChange={(e) => setSignatory({ ...signatory, name: e.target.value })} /></Field>
        <Field label="Signatory e-mail" htmlFor="es-se"><Input id="es-se" type="email" value={signatory.email} onChange={(e) => setSignatory({ ...signatory, email: e.target.value })} /></Field>
        <Field label="Expires after (days)" htmlFor="es-days"><Input id="es-days" type="number" min={1} max={90} value={days} onChange={(e) => setDays(Number(e.target.value))} /></Field>
        <p className="text-xs text-slate-500 sm:col-span-2">The employee signs first. The signed copy is stored on their record under the same document category and access rules.</p>
        <div className="flex justify-end gap-3 sm:col-span-2"><Button variant="secondary" onClick={onClose}>Cancel</Button><Button type="submit" loading={send.isPending}>Send</Button></div>
      </form>
    </Dialog>
  );
}

function RequestRow({ r, canCancel }: { r: SignatureRequest; canCancel: boolean }) {
  const qc = useQueryClient();
  const [confirm, setConfirm] = useState(false);
  const cancel = useMutation({ mutationFn: () => esignApi.cancel(r.id), onSuccess: () => (qc.invalidateQueries({ queryKey: ["esign", "requests"] }), setConfirm(false)) });
  return (
    <tr>
      <td className="px-4 py-3"><span className="font-medium text-slate-900">{r.subject}</span><p className="text-xs text-slate-500">{r.document_title}{r.simulated && " · simulated"}</p></td>
      <td className="px-4 py-3">{r.employee.full_name}</td>
      <td className="px-4 py-3"><StatusPill status={r.status} map={SIG_STATUS} /><p className="text-xs text-slate-500">{r.recipients.filter((x) => x.status === "signed").length}/{r.recipients.length} signed</p></td>
      <td className="px-4 py-3 text-xs text-slate-500">{formatDate(r.created_at)}{r.expires_at && <><br />expires {formatDate(r.expires_at)}</>}</td>
      <td className="px-4 py-3 text-right">
        {canCancel && (r.status === "sent" || r.status === "partially_signed") && <Button variant="ghost" onClick={() => setConfirm(true)}>Cancel</Button>}
        {confirm && (
          <ConfirmDialog title="Cancel this signature request?" confirmLabel="Cancel request" busy={cancel.isPending} onCancel={() => setConfirm(false)} onConfirm={() => cancel.mutate()}>
            The provider is asked to void it. This cannot be undone.
          </ConfirmDialog>
        )}
      </td>
    </tr>
  );
}

export function SignaturesPage() {
  const { can } = useAuth();
  const sender = can(Perm.ESIGNATURE_SEND);
  const [page, setPage] = useState(1);
  const [sending, setSending] = useState(false);
  const list = useQuery({ queryKey: ["esign", "requests", sender, page], queryFn: () => esignApi.list({ mine: !sender || undefined, page }) });
  return (
    <>
      <PageHeader
        title="E-signatures"
        description="Employment documents sent for electronic signature through your company's provider. Legal validity depends on the provider and process, not on ConnectHiveCRM."
        actions={sender && <Button onClick={() => setSending(true)}><Plus className="size-4" aria-hidden="true" /> Send for signature</Button>}
      />
      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="overflow-hidden lg:col-span-2 [&>div]:p-0" title={sender ? "Requests" : "Documents sent to me"}>
          {list.isLoading ? <TableSkeleton /> : list.error ? <div className="p-4"><ErrorState error={list.error} /></div> : !list.data?.items.length ? (
            <EmptyState title="No signature requests" />
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-sm">
                  <thead className="bg-slate-50"><tr><th scope="col" className={tableHeader}>Document</th><th scope="col" className={tableHeader}>Employee</th><th scope="col" className={tableHeader}>Status</th><th scope="col" className={tableHeader}>Sent</th><th scope="col" className={tableHeader}><span className="sr-only">Actions</span></th></tr></thead>
                  <tbody className="divide-y divide-slate-100 bg-white">{list.data.items.map((r) => <RequestRow key={r.id} r={r} canCancel={sender} />)}</tbody>
                </table>
              </div>
              <Pagination page={page} pages={list.data.pages} total={list.data.total} pageSize={25} onPageChange={setPage} />
            </>
          )}
        </Card>
        {can(Perm.ESIGNATURE_CONFIGURE) ? <ConfigCard /> : (
          <Card title="About"><p className="flex gap-2 text-sm text-slate-600"><FileSignature className="size-4 shrink-0 text-brand-700" aria-hidden="true" /> You sign in the provider's own signing page, from the e-mail it sends you.</p></Card>
        )}
      </div>
      {sending && <SendDialog onClose={() => setSending(false)} />}
    </>
  );
}

import { useQuery } from "@tanstack/react-query";
import { Download, Printer } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { essExtrasApi } from "@/api/ess";
import { payslipsApi } from "@/api/time";
import { TableSkeleton, toast } from "@/components/feedback";
import { Button, Card, EmptyState, ErrorState, Field, LoadingState, PageHeader, Select } from "@/components/ui";
import { tableHeader } from "@/features/admin/components";
import { formatAmount } from "@/features/time/shared";
import { formatDate, formatDateTime } from "@/utils/format";

export function PayslipsPage() {
  const [year, setYear] = useState("");
  const slips = useQuery({ queryKey: ["payslips", "mine", year], queryFn: () => payslipsApi.mine(year ? Number(year) : undefined) });
  const thisYear = new Date().getFullYear();
  return (
    <>
      <PageHeader
        title="Payslips"
        description="Payslips are issued once payroll for a period is approved."
        actions={
          <Field label="Year" htmlFor="ps-year">
            <Select id="ps-year" value={year} onChange={(e) => setYear(e.target.value)}>
              <option value="">All years</option>
              {[0, 1, 2, 3, 4].map((i) => (
                <option key={i} value={thisYear - i}>
                  {thisYear - i}
                </option>
              ))}
            </Select>
          </Field>
        }
      />
      <Card className="overflow-hidden [&>div]:p-0">
        {slips.isLoading ? (
          <TableSkeleton />
        ) : slips.error ? (
          <div className="p-4">
            <ErrorState error={slips.error} onRetry={() => slips.refetch()} />
          </div>
        ) : !slips.data?.length ? (
          <EmptyState title="No payslips yet" />
        ) : (
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50">
              <tr>
                <th scope="col" className={tableHeader}>Period</th>
                <th scope="col" className={tableHeader}>Pay date</th>
                <th scope="col" className={tableHeader}>Net pay</th>
                <th scope="col" className={tableHeader}>Payment</th>
                <th scope="col" className={tableHeader}><span className="sr-only">Download</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {slips.data.map((p) => (
                <tr key={p.id}>
                  <td className="px-4 py-3">
                    <Link to={`/payslips/${p.id}`} className="font-medium text-slate-900 hover:text-brand-800">
                      {p.period_name}
                    </Link>
                    <p className="text-xs text-slate-500">{p.number}</p>
                  </td>
                  <td className="px-4 py-3">{formatDate(p.pay_date)}</td>
                  <td className="px-4 py-3 font-medium tabular-nums">{formatAmount(p.net, p.currency)}</td>
                  <td className="px-4 py-3">{p.payment_status === "paid" ? "Paid" : "Not yet recorded as paid"}</td>
                  <td className="px-4 py-3 text-right">
                    <Button variant="ghost" onClick={() => essExtrasApi.downloadPayslipPdf(p.id, p.number).catch(() => toast("Download failed", "error"))} aria-label={`Download payslip ${p.number}`}>
                      <Download className="size-4" aria-hidden="true" />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

export function PayslipPage() {
  const { id = "" } = useParams();
  const slip = useQuery({ queryKey: ["payslips", id], queryFn: () => payslipsApi.get(id) });
  if (slip.isLoading) return <LoadingState />;
  if (slip.error || !slip.data) return <ErrorState error={slip.error} onRetry={() => slip.refetch()} />;
  const p = slip.data;
  const c = p.content;
  const money = (v: string) => formatAmount(v, c.currency);
  return (
    <>
      <div className="mb-4 flex items-center justify-between print:hidden">
        <Link to="/payslips" className="text-sm text-slate-600 hover:underline">
          ← Payslips
        </Link>
        <div className="flex gap-2">
          <Button variant="secondary" onClick={() => essExtrasApi.downloadPayslipPdf(p.id, p.number).catch(() => toast("Download failed", "error"))}>
            <Download className="size-4" aria-hidden="true" /> Download
          </Button>
          <Button variant="secondary" onClick={() => window.print()}>
            <Printer className="size-4" aria-hidden="true" /> Print or save as PDF
          </Button>
        </div>
      </div>
      <article className="mx-auto max-w-3xl rounded-xl bg-white p-8 shadow-xs ring-1 ring-slate-200 print:shadow-none print:ring-0" aria-label="Payslip">
        <header className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-200 pb-4">
          <div>
            <h1 className="text-xl font-semibold text-slate-900">{c.company.legal_name || c.company.name}</h1>
            <p className="text-sm text-slate-500">Payslip {p.number}</p>
          </div>
          <div className="text-right text-sm text-slate-600">
            <p className="font-medium text-slate-900">{c.period.name}</p>
            <p>Pay date {formatDate(c.period.pay_date)}</p>
            <p>Issued {formatDateTime(p.issued_at)}</p>
          </div>
        </header>
        <section className="grid gap-2 py-4 text-sm sm:grid-cols-2">
          <p>
            <span className="text-slate-500">Employee:</span> {c.employee.name} ({c.employee.code})
          </p>
          {c.employee.designation && (
            <p>
              <span className="text-slate-500">Designation:</span> {c.employee.designation}
            </p>
          )}
          {c.employee.department && (
            <p>
              <span className="text-slate-500">Department:</span> {c.employee.department}
            </p>
          )}
          <p>
            <span className="text-slate-500">Days:</span> {c.days.payable} payable of {c.days.period} ({c.days.unpaid} unpaid)
          </p>
        </section>
        <section className="grid gap-6 sm:grid-cols-2">
          {(
            [
              ["Earnings", c.earnings, c.gross],
              ["Deductions", c.deductions, c.total_deductions],
            ] as const
          ).map(([title, lines, total]) => (
            <table key={title} className="text-sm">
              <caption className="mb-2 text-left font-semibold text-slate-900">{title}</caption>
              <tbody className="divide-y divide-slate-100">
                {lines.map((l) => (
                  <tr key={l.code}>
                    <td className="py-1.5 pr-4">{l.name}</td>
                    <td className="py-1.5 text-right tabular-nums">{money(l.amount)}</td>
                  </tr>
                ))}
                {!lines.length && (
                  <tr>
                    <td className="py-1.5 text-slate-500">None</td>
                  </tr>
                )}
                <tr className="font-semibold">
                  <td className="py-1.5">Total</td>
                  <td className="py-1.5 text-right tabular-nums">{money(total)}</td>
                </tr>
              </tbody>
            </table>
          ))}
        </section>
        <p className="mt-6 rounded-lg bg-brand-50 p-4 text-lg font-semibold text-brand-800">Net pay {money(c.net)}</p>
        {p.statutory_note && <p className="mt-4 rounded-lg bg-amber-50 p-3 text-sm text-warning">{p.statutory_note}</p>}
        <p className="mt-4 text-xs text-slate-500">
          Payment: {p.payment_status === "paid" ? "recorded as paid" : "not yet recorded as paid"}. Calculated by ConnectHiveCRM payroll {c.calc_version}; inputs
          hash <span className="font-mono break-all">{c.input_hash}</span>.
        </p>
      </article>
    </>
  );
}

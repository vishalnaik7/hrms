import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { ApiError } from "@/api/client";
import { careersAdminApi, careersApi, type ApplicationReceipt, type CareerSiteSettings, type PublicJob } from "@/api/phase19";
import { Pagination } from "@/components/Pagination";
import { toast } from "@/components/feedback";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate } from "@/utils/format";
import { Perm } from "@/utils/permissions";

import { errorText } from "./shared";

const TYPE_LABEL: Record<string, string> = { full_time: "Full time", part_time: "Part time", contract: "Contract", intern: "Internship" };
const PLACE_LABEL: Record<string, string> = { onsite: "On site", hybrid: "Hybrid", remote: "Remote" };

// --- Administration -------------------------------------------------------------------------------

export function CareersSettingsPage() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const settings = useQuery({ queryKey: ["careers-settings"], queryFn: careersAdminApi.settings });
  const [draft, setDraft] = useState<CareerSiteSettings | null>(null);
  const s = draft ?? settings.data;
  const save = useMutation({
    mutationFn: () => careersAdminApi.save({ enabled: s!.enabled, headline: s!.headline?.trim() || null, intro: s!.intro?.trim() || null, privacy_notice: s!.privacy_notice?.trim() || null, min_fill_seconds: s!.min_fill_seconds }),
    onSuccess: () => {
      toast("Career page saved.");
      setDraft(null);
      void qc.invalidateQueries({ queryKey: ["careers-settings"] });
    },
    onError: (e) => toast(errorText(e, "Could not save"), "error"),
  });
  if (settings.isLoading) return <LoadingState />;
  if (settings.isError || !s) return <ErrorState error={settings.error} onRetry={() => void settings.refetch()} />;
  const editable = can(Perm.RECRUITMENT_MANAGE);
  const set = (patch: Partial<CareerSiteSettings>) => setDraft({ ...s, ...patch });
  const noticeMissing = s.enabled && !s.privacy_notice?.trim();
  return (
    <div className="space-y-6">
      <PageHeader
        title="Career page"
        description="A public page on your company address listing published jobs. Only the job title, department, location, type, deadline, description and (if you choose) salary are shown."
        actions={
          s.enabled && (
            <a className="text-sm text-brand-700 hover:underline" href="/careers" target="_blank" rel="noreferrer">
              Open the public page
            </a>
          )
        }
      />
      <div className="grid gap-3 sm:grid-cols-3">
        <StatTile label="Status" value={settings.data?.enabled ? "Live" : "Off"} />
        <StatTile label="Published jobs" value={settings.data?.published_jobs ?? 0} />
        <StatTile label="Applications this month" value={settings.data?.applications_this_month ?? 0} />
      </div>
      <Card title="Settings">
        <div className="space-y-4">
          <label className="flex items-center gap-2 text-sm font-medium">
            <input type="checkbox" className="size-4 rounded border-slate-300" disabled={!editable} checked={s.enabled} onChange={(e) => set({ enabled: e.target.checked })} />
            Publish the career page
          </label>
          <Field label="Headline" htmlFor="cp-headline">
            <Input id="cp-headline" maxLength={150} disabled={!editable} value={s.headline ?? ""} onChange={(e) => set({ headline: e.target.value })} />
          </Field>
          <Field label="Introduction" htmlFor="cp-intro">
            <Textarea id="cp-intro" rows={4} maxLength={4000} disabled={!editable} value={s.intro ?? ""} onChange={(e) => set({ intro: e.target.value })} />
          </Field>
          <Field label="Privacy notice for applicants" htmlFor="cp-privacy" required={s.enabled} error={noticeMissing ? "Required before the page can go live" : undefined} hint="Applicants must accept it; say what you keep, why and for how long">
            <Textarea id="cp-privacy" rows={5} maxLength={8000} disabled={!editable} value={s.privacy_notice ?? ""} onChange={(e) => set({ privacy_notice: e.target.value })} />
          </Field>
          <Field label="Minimum seconds to fill the form" htmlFor="cp-fill" hint="Faster submissions are treated as automated">
            <Input id="cp-fill" type="number" min={0} max={120} disabled={!editable} value={s.min_fill_seconds} onChange={(e) => set({ min_fill_seconds: Number(e.target.value) })} />
          </Field>
          {editable && (
            <Button loading={save.isPending} disabled={!draft || noticeMissing} onClick={() => save.mutate()}>
              Save
            </Button>
          )}
        </div>
      </Card>
    </div>
  );
}

// --- Public pages ---------------------------------------------------------------------------------

function PublicShell({ children }: { children: React.ReactNode }) {
  const site = useQuery({ queryKey: ["careers-site"], queryFn: careersApi.site, retry: false });
  if (site.isLoading) return <LoadingState />;
  if (site.isError) {
    const missing = site.error instanceof ApiError && site.error.status === 404;
    return (
      <div className="mx-auto max-w-xl p-8">
        {missing ? <EmptyState title="No career page" description="This company does not have a public career page." /> : <ErrorState error={site.error} onRetry={() => void site.refetch()} />}
      </div>
    );
  }
  const s = site.data!;
  return (
    <div className="min-h-screen bg-[#FFF8F2]">
      <header className="bg-white shadow-sm">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-4 py-4">
          <Link to="/careers" className="text-lg font-semibold text-[#171717]">
            {s.company} <span className="text-[#F36B00]">Careers</span>
          </Link>
          <Link to="/careers/status" className="text-sm text-[#F36B00] hover:underline">
            Check an application
          </Link>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-4 py-8">{children}</main>
    </div>
  );
}

function JobMeta({ job }: { job: PublicJob }) {
  return (
    <div className="flex flex-wrap gap-2 text-sm text-slate-600">
      {job.department && <Badge>{job.department}</Badge>}
      {job.location && <span>{job.location}</span>}
      <span>· {TYPE_LABEL[job.employment_type] ?? job.employment_type}</span>
      <span>· {PLACE_LABEL[job.workplace] ?? job.workplace}</span>
      {job.salary && (
        <span>
          · {job.salary.currency} {Number(job.salary.min).toLocaleString()}
          {job.salary.max ? `–${Number(job.salary.max).toLocaleString()}` : "+"}
        </span>
      )}
      {job.deadline && <span>· Apply by {formatDate(job.deadline)}</span>}
    </div>
  );
}

export function PublicCareersPage() {
  const site = useQuery({ queryKey: ["careers-site"], queryFn: careersApi.site, retry: false });
  const [q, setQ] = useState("");
  const [department, setDepartment] = useState("");
  const [page, setPage] = useState(1);
  const jobs = useQuery({ queryKey: ["careers-jobs", q, department, page], queryFn: () => careersApi.jobs({ q: q.trim() || undefined, department: department || undefined, page }), enabled: site.isSuccess });
  return (
    <PublicShell>
      <section className="mb-8 rounded-2xl bg-white p-6 shadow-sm">
        <h1 className="text-2xl font-bold text-[#171717]">{site.data?.headline ?? `Work at ${site.data?.company ?? ""}`}</h1>
        {site.data?.intro && <p className="mt-2 whitespace-pre-line text-slate-600">{site.data.intro}</p>}
      </section>
      <div className="mb-4 flex flex-wrap gap-2">
        <Input aria-label="Search jobs" placeholder="Search jobs…" className="max-w-xs" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
        <Select aria-label="Department" value={department} onChange={(e) => { setDepartment(e.target.value); setPage(1); }}>
          <option value="">All departments</option>
          {jobs.data?.departments.map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </Select>
      </div>
      {jobs.isLoading ? (
        <LoadingState />
      ) : jobs.isError ? (
        <ErrorState error={jobs.error} onRetry={() => void jobs.refetch()} />
      ) : !jobs.data?.items.length ? (
        <EmptyState title="No open jobs right now" description="Check back soon." />
      ) : (
        <>
          <ul className="space-y-3">
            {jobs.data.items.map((j) => (
              <li key={j.id} className="rounded-xl bg-white p-4 shadow-sm ring-1 ring-[#FFF1E5] hover:ring-[#FF7900]">
                <Link to={`/careers/jobs/${j.id}`} className="text-lg font-semibold text-[#171717] hover:text-[#F36B00]">
                  {j.title}
                </Link>
                <div className="mt-1">
                  <JobMeta job={j} />
                </div>
              </li>
            ))}
          </ul>
          <Pagination page={page} pages={Math.max(1, Math.ceil(jobs.data.total / jobs.data.page_size))} total={jobs.data.total} pageSize={jobs.data.page_size} onPageChange={setPage} />
        </>
      )}
    </PublicShell>
  );
}

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function ApplyForm({ job, privacy }: { job: PublicJob; privacy: string | null }) {
  const token = useQuery({ queryKey: ["careers-form", job.id], queryFn: () => careersApi.form(job.id), staleTime: 60 * 60 * 1000 });
  // The job board an applicant came from (?ch= on links in job feeds); the server ignores unknown ids.
  const [params] = useSearchParams();
  const channel = /^[0-9a-f-]{36}$/i.test(params.get("ch") ?? "") ? params.get("ch")! : undefined;
  const [form, setForm] = useState({ first_name: "", last_name: "", email: "", phone: "", location: "", cover_note: "", consent: false, website: "" });
  const [resume, setResume] = useState<File | null>(null);
  const [receipt, setReceipt] = useState<ApplicationReceipt | null>(null);
  const [error, setError] = useState<string | null>(null);
  const emailError = form.email && !EMAIL.test(form.email) ? "Enter a valid e-mail address" : undefined;
  const phoneError = form.phone && !/^[0-9+()\- ]*$/.test(form.phone) ? "Digits, spaces and + ( ) - only" : undefined;
  const fileError = resume && resume.size > 5 * 1024 * 1024 ? "At most 5 MB" : undefined;
  const apply = useMutation({
    mutationFn: () => careersApi.apply(job.id, { ...form, form_token: token.data!.token, channel }, resume!),
    onSuccess: (r) => {
      setReceipt(r);
      setError(null);
    },
    onError: (e) => {
      if (e instanceof ApiError && e.code === "form_expired") void token.refetch();
      setError(errorText(e, "Could not send your application"));
    },
  });
  if (receipt)
    return (
      <Alert tone="green">
        <p className="font-medium">{receipt.message}</p>
        <p className="mt-1">
          Reference <span className="font-mono">{receipt.reference}</span>. Your private status code was e-mailed to you and is shown once here:
        </p>
        <p className="mt-1 font-mono break-all">{receipt.status_token}</p>
      </Alert>
    );
  const ready = form.first_name.trim() && form.last_name.trim() && form.email && !emailError && !phoneError && resume && !fileError && form.consent && token.data;
  return (
    <form
      className="grid gap-3 sm:grid-cols-2"
      onSubmit={(e) => {
        e.preventDefault();
        apply.mutate();
      }}
    >
      <Field label="First name" htmlFor="ap-first" required>
        <Input id="ap-first" maxLength={100} autoComplete="given-name" value={form.first_name} onChange={(e) => setForm({ ...form, first_name: e.target.value })} />
      </Field>
      <Field label="Last name" htmlFor="ap-last" required>
        <Input id="ap-last" maxLength={100} autoComplete="family-name" value={form.last_name} onChange={(e) => setForm({ ...form, last_name: e.target.value })} />
      </Field>
      <Field label="E-mail" htmlFor="ap-email" required error={emailError}>
        <Input id="ap-email" type="email" autoComplete="email" value={form.email} aria-invalid={!!emailError} onChange={(e) => setForm({ ...form, email: e.target.value })} />
      </Field>
      <Field label="Phone" htmlFor="ap-phone" error={phoneError}>
        <Input id="ap-phone" maxLength={32} autoComplete="tel" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} />
      </Field>
      <Field label="Where are you based?" htmlFor="ap-location">
        <Input id="ap-location" maxLength={120} value={form.location} onChange={(e) => setForm({ ...form, location: e.target.value })} />
      </Field>
      <Field label="Resume (PDF or Word, max 5 MB)" htmlFor="ap-resume" required error={fileError}>
        <Input id="ap-resume" type="file" accept=".pdf,.doc,.docx,application/pdf,application/msword,application/vnd.openxmlformats-officedocument.wordprocessingml.document" onChange={(e) => setResume(e.target.files?.[0] ?? null)} />
      </Field>
      <Field label="Cover note" htmlFor="ap-note" className="sm:col-span-2">
        <Textarea id="ap-note" rows={4} maxLength={2000} value={form.cover_note} onChange={(e) => setForm({ ...form, cover_note: e.target.value })} />
      </Field>
      {/* Honeypot: hidden from people and assistive technology; bots fill it in. */}
      <div aria-hidden="true" className="absolute -left-[9999px] h-0 w-0 overflow-hidden">
        <label htmlFor="ap-website">Website</label>
        <input id="ap-website" tabIndex={-1} autoComplete="off" value={form.website} onChange={(e) => setForm({ ...form, website: e.target.value })} />
      </div>
      {privacy && <p className="sm:col-span-2 max-h-32 overflow-y-auto rounded-lg bg-[#FFF1E5] p-3 text-xs whitespace-pre-line text-slate-700">{privacy}</p>}
      <label className="flex items-center gap-2 text-sm sm:col-span-2">
        <input type="checkbox" className="size-4 rounded border-slate-300" checked={form.consent} onChange={(e) => setForm({ ...form, consent: e.target.checked })} />I have read the privacy notice and agree to my data being used for this application.
      </label>
      {error && (
        <div className="sm:col-span-2">
          <Alert>{error}</Alert>
        </div>
      )}
      <div className="sm:col-span-2">
        <Button type="submit" loading={apply.isPending} disabled={!ready}>
          Send application
        </Button>
      </div>
    </form>
  );
}

export function PublicJobPage() {
  const { id = "" } = useParams();
  const site = useQuery({ queryKey: ["careers-site"], queryFn: careersApi.site, retry: false });
  const job = useQuery({ queryKey: ["careers-job", id], queryFn: () => careersApi.job(id), enabled: site.isSuccess, retry: false });
  useEffect(() => {
    if (job.data) document.title = `${job.data.title} · ${site.data?.company ?? "Careers"}`;
  }, [job.data, site.data]);
  return (
    <PublicShell>
      {job.isLoading ? (
        <LoadingState />
      ) : job.isError ? (
        job.error instanceof ApiError && job.error.status === 404 ? <EmptyState title="This job is no longer open" action={<Link to="/careers" className="text-[#F36B00]">See open jobs</Link>} /> : <ErrorState error={job.error} />
      ) : (
        job.data && (
          <div className="space-y-6">
            <section className="rounded-2xl bg-white p-6 shadow-sm">
              <h1 className="text-2xl font-bold text-[#171717]">{job.data.title}</h1>
              <div className="mt-2">
                <JobMeta job={job.data} />
              </div>
              {job.data.description && <p className="mt-4 whitespace-pre-line text-slate-700">{job.data.description}</p>}
              {!!job.data.skills?.length && (
                <div className="mt-4 flex flex-wrap gap-2">
                  {job.data.skills.map((s) => (
                    <span key={s} className="rounded-full bg-[#FFF1E5] px-3 py-1 text-xs text-[#F36B00]">
                      {s}
                    </span>
                  ))}
                </div>
              )}
            </section>
            <section className="rounded-2xl bg-white p-6 shadow-sm">
              <h2 className="mb-4 text-lg font-semibold">Apply</h2>
              <ApplyForm job={job.data} privacy={site.data?.privacy_notice ?? null} />
            </section>
          </div>
        )
      )}
    </PublicShell>
  );
}

const STATUS_TEXT = { received: "Received — not reviewed yet", in_review: "In review", offer_accepted: "Offer accepted", closed: "Closed" } as const;

export function PublicStatusPage() {
  const [reference, setReference] = useState("");
  const [token, setToken] = useState("");
  const check = useMutation({ mutationFn: () => careersApi.status(reference.trim(), token.trim()) });
  return (
    <PublicShell>
      <section className="mx-auto max-w-md rounded-2xl bg-white p-6 shadow-sm">
        <h1 className="mb-4 text-xl font-semibold">Check your application</h1>
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            check.mutate();
          }}
        >
          <Field label="Reference" htmlFor="st-ref" required>
            <Input id="st-ref" maxLength={16} placeholder="CH-…" value={reference} onChange={(e) => setReference(e.target.value)} />
          </Field>
          <Field label="Status code" htmlFor="st-code" required hint="From the e-mail you received after applying">
            <Input id="st-code" maxLength={100} value={token} onChange={(e) => setToken(e.target.value)} />
          </Field>
          <Button type="submit" loading={check.isPending} disabled={reference.trim().length < 4 || token.trim().length < 10}>
            Check
          </Button>
        </form>
        {check.isError && (
          <div className="mt-4">
            <Alert>{check.error instanceof ApiError && check.error.status === 404 ? "No application matches this reference and code." : errorText(check.error, "Could not check")}</Alert>
          </div>
        )}
        {check.data && (
          <div className="mt-4">
            <Alert tone="green">
              {check.data.job_title}: <span className="font-medium">{STATUS_TEXT[check.data.status]}</span> (applied {formatDate(check.data.submitted_at)})
            </Alert>
          </div>
        )}
      </section>
    </PublicShell>
  );
}

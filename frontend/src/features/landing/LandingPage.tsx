import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";
import { Link } from "react-router";
import { z } from "zod";

import { Button, buttonClass, Field, Input } from "@/components/ui";
import { BrandMark } from "@/components/layout/AuthLayout";
import { tenantUrl } from "@/utils/hosts";

const findSchema = z.object({
  subdomain: z
    .string()
    .trim()
    .toLowerCase()
    .regex(/^[a-z0-9-]{3,40}$/, "Enter your company's subdomain, e.g. acme"),
});

/** The public apex: register a company or go to an existing company's sign-in page. */
export function LandingPage() {
  const apex = window.location.hostname;
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<z.infer<typeof findSchema>>({ resolver: zodResolver(findSchema), defaultValues: { subdomain: "" } });

  return (
    <div className="min-h-full bg-slate-100">
      <header className="mx-auto flex max-w-5xl items-center gap-3 px-4 py-6">
        <BrandMark className="size-9 text-sm" />
        <span className="font-semibold text-slate-900">ConnectHiveCRM</span>
      </header>
      <main className="mx-auto grid max-w-5xl gap-10 px-4 py-10 lg:grid-cols-2 lg:py-20">
        <section>
          <h1 className="text-3xl font-semibold tracking-tight text-slate-900 sm:text-4xl">HR for growing companies</h1>
          <p className="mt-4 max-w-md text-base text-slate-600">
            One secure workspace per company for people records and HR processes, with each company's data kept
            separate.
          </p>
          <Link to="/pricing" className="mt-8 mr-4 inline-flex text-sm font-medium text-brand-700 hover:text-brand-800">
            See plans and pricing
          </Link>
          <Link
            to="/register"
            className={buttonClass("primary", "mt-8")}
          >
            Register your company
          </Link>
        </section>
        <section className="rounded-xl bg-white p-6 shadow-sm ring-1 ring-slate-200">
          <h2 className="text-base font-semibold text-slate-900">Sign in to your company</h2>
          <p className="mt-1 text-sm text-slate-500">Each company has its own address.</p>
          <form
            noValidate
            className="mt-5 space-y-4"
            onSubmit={handleSubmit(({ subdomain }) => window.location.assign(tenantUrl(subdomain)))}
          >
            <Field label="Company subdomain" htmlFor="find-subdomain" error={errors.subdomain?.message}>
              <div className="flex items-center gap-2">
                <Input id="find-subdomain" placeholder="acme" autoComplete="off" spellCheck={false} aria-invalid={!!errors.subdomain} {...register("subdomain")} />
                <span className="shrink-0 text-sm text-slate-500">.{apex}</span>
              </div>
            </Field>
            <Button type="submit" variant="secondary" className="w-full">
              Continue to sign in
            </Button>
          </form>
        </section>
      </main>
    </div>
  );
}

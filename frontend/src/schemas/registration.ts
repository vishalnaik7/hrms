import { z } from "zod";

import { strongPassword } from "@/schemas/auth";

// Mirrors backend app/tenancy/hostnames.py. The server re-validates everything and has
// the authoritative reserved list; this copy only gives early feedback.
export const RESERVED_SUBDOMAINS = new Set([
  "about", "account", "accounts", "admin", "administrator", "api", "app", "apps", "assets", "auth", "billing",
  "blog", "cdn", "connecthive", "console", "dashboard", "demo", "dev", "docs", "email", "ftp", "help", "home",
  "imap", "internal", "localhost", "login", "logout", "mail", "media", "mx", "ns1", "ns2", "owner", "platform",
  "pop", "pop3", "portal", "register", "root", "security", "signin", "signup", "smtp", "staging", "static",
  "status", "support", "sysadmin", "system", "test", "www",
]);

export const subdomainSchema = z
  .string()
  .trim()
  .toLowerCase()
  .min(3, "Use at least 3 characters")
  .max(40, "Use at most 40 characters")
  .refine((v) => !/[./:@\s]/.test(v), "Enter only the subdomain, without dots, slashes or a full web address")
  .refine((v) => /^[a-z0-9](?:[a-z0-9]|-(?!-))*[a-z0-9]$/.test(v), "Use lower-case letters, digits and single hyphens; start and end with a letter or digit")
  .refine((v) => !v.startsWith("xn--"), "Internationalised (punycode) subdomains are not supported")
  .refine((v) => !RESERVED_SUBDOMAINS.has(v), "This subdomain is reserved");

/** Suggest a subdomain from a company name: "Acme Corp, Inc." -> "acme-corp-inc". */
export function suggestSubdomain(name: string): string {
  return name
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40)
    .replace(/-+$/g, "");
}

export const companyStepSchema = z.object({
  name: z.string().trim().min(2, "Enter the company name").max(200),
  subdomain: subdomainSchema,
  business_email: z.string().trim().min(1, "Enter a business e-mail").email("Enter a valid email address"),
  country: z.string().regex(/^[A-Z]{2}$/, "Choose a country"),
  timezone: z.string().min(1, "Choose a time zone"),
});

export const adminStepSchema = z
  .object({
    full_name: z.string().trim().min(2, "Enter your full name").max(200),
    email: z.string().trim().min(1, "Enter your work e-mail").email("Enter a valid email address"),
    password: strongPassword,
    confirm_password: z.string().min(1, "Confirm your password"),
  })
  .refine((v) => v.password === v.confirm_password, { path: ["confirm_password"], message: "Passwords do not match" });

export type CompanyStepValues = z.infer<typeof companyStepSchema>;
export type AdminStepValues = z.infer<typeof adminStepSchema>;

// ISO 3166-1 alpha-2 codes; display names come from Intl.DisplayNames.
const COUNTRY_CODES =
  "AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ " +
  "CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO " +
  "FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE " +
  "JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO " +
  "MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW " +
  "PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM " +
  "TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW";

export function countryOptions(): { code: string; name: string }[] {
  const names = new Intl.DisplayNames(["en"], { type: "region" });
  return COUNTRY_CODES.split(" ")
    .map((code) => ({ code, name: names.of(code) ?? code }))
    .sort((a, b) => a.name.localeCompare(b.name));
}

export function timezoneOptions(current?: string): string[] {
  const list = typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : [];
  return current && !list.includes(current) ? [current, ...list] : list;
}

export function browserTimezone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
}

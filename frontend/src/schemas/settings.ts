import { z } from "zod";

import type { CompanyProfile, CompanyProfileUpdate } from "@/types/api";

const optional = (max: number) => z.string().trim().max(max, `Use at most ${max} characters`);

export const settingsFormSchema = z.object({
  display_name: z.string().trim().min(1, "Required").max(200),
  legal_name: optional(200),
  business_email: z.union([z.literal(""), z.string().trim().email("Enter a valid email address")]),
  website: z.union([z.literal(""), z.string().trim().regex(/^https?:\/\/[^\s]+\.[^\s]{2,}$/, "Start with http:// or https://")]),
  phone: z.union([z.literal(""), z.string().trim().regex(/^[0-9+()\-. ]{4,30}$/, "Digits, spaces and + ( ) - . only")]),
  address_line1: optional(200),
  address_line2: optional(200),
  city: optional(120),
  region: optional(120),
  postal_code: optional(20),
  country: z.string().trim().regex(/^[A-Z]{2}$/, "Two-letter ISO code, e.g. IN"),
  timezone: z.string().min(1, "Required"),
  default_currency: z.string().trim().regex(/^[A-Z]{3}$/, "Three-letter ISO code, e.g. INR"),
  fiscal_year_start_month: z.string().regex(/^(?:[1-9]|1[0-2])$/, "Choose a month"),
  work_week: z.array(z.string()).min(1, "Choose at least one working day"),
});

export type SettingsFormValues = z.infer<typeof settingsFormSchema>;

export function settingsToForm(s: CompanyProfile): SettingsFormValues {
  return {
    display_name: s.display_name,
    legal_name: s.legal_name ?? "",
    business_email: s.business_email ?? "",
    website: s.website ?? "",
    phone: s.phone ?? "",
    address_line1: s.address_line1 ?? "",
    address_line2: s.address_line2 ?? "",
    city: s.city ?? "",
    region: s.region ?? "",
    postal_code: s.postal_code ?? "",
    country: s.country,
    timezone: s.timezone,
    default_currency: s.default_currency,
    fiscal_year_start_month: String(s.fiscal_year_start_month),
    work_week: s.work_week.map(String),
  };
}

export function formToSettings(v: SettingsFormValues): CompanyProfileUpdate {
  return {
    display_name: v.display_name,
    legal_name: v.legal_name || null,
    business_email: v.business_email || null,
    website: v.website || null,
    phone: v.phone || null,
    address_line1: v.address_line1 || null,
    address_line2: v.address_line2 || null,
    city: v.city || null,
    region: v.region || null,
    postal_code: v.postal_code || null,
    country: v.country,
    timezone: v.timezone,
    default_currency: v.default_currency,
    fiscal_year_start_month: Number(v.fiscal_year_start_month),
    work_week: v.work_week.map(Number).sort((a, b) => a - b),
  };
}

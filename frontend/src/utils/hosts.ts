/**
 * URLs on sibling hosts (the public apex and company subdomains) built from the current
 * location. Used only for navigation links; the API decides what each host is.
 */

function portSuffix(): string {
  return window.location.port ? `:${window.location.port}` : "";
}

/** The apex host, e.g. "connecthivecrm.com" from "acme.connecthivecrm.com" or itself on the apex. */
export function apexHostname(currentKind: "apex" | "other"): string {
  const host = window.location.hostname;
  return currentKind === "apex" ? host : host.split(".").slice(1).join(".");
}

export function apexUrl(path = "/", currentKind: "apex" | "other" = "other"): string {
  return `${window.location.protocol}//${apexHostname(currentKind)}${portSuffix()}${path}`;
}

/** A company's address under the apex domain, e.g. https://acme.connecthivecrm.com/login. */
export function tenantUrl(slug: string, path = "/login"): string {
  return `${window.location.protocol}//${slug}.${window.location.hostname}${portSuffix()}${path}`;
}

import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { ChevronsLeft, ChevronsRight, CircleHelp, LogOut, Menu, Search, UserRound, X, type LucideIcon } from "lucide-react";
import { Fragment, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router";

import { employeesApi } from "@/api/endpoints";
import { Logo } from "@/components/brand/Logo";
import { Dialog } from "@/components/subscription";
import { Toaster } from "@/components/feedback";
import { useAuth } from "@/features/auth/AuthProvider";
import { useEntitlements } from "@/features/entitlements/EntitlementGate";
import { useOptionalHost } from "@/features/tenancy/HostProvider";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import { initials, ROLE_LABELS } from "@/utils/format";
import { Perm, type Permission } from "@/utils/permissions";

export interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  /** Shown only to users holding at least one of these permissions (the API enforces them too). */
  anyOf?: Permission[];
  /** Heading of the group this item starts or belongs to. */
  section?: string;
  /** Match only the exact path (for section landing pages such as /admin). */
  end?: boolean;
  /** Small count shown next to the label (e.g. unread notifications). */
  badge?: number;
  /** Hidden unless the company's plan grants this feature (no links to unavailable modules). */
  feature?: string;
  /** Also shown in the bottom tab bar on phones (the first four visible ones). */
  mobile?: boolean;
}

const COLLAPSE_KEY = "chcrm.sidebar.collapsed";

function readCollapsed(): boolean {
  try {
    return localStorage.getItem(COLLAPSE_KEY) === "1";
  } catch {
    return false;
  }
}

function SidebarNav({ items, collapsed, onNavigate }: { items: NavItem[]; collapsed: boolean; onNavigate?: () => void }) {
  return (
    <nav aria-label="Main" className="flex flex-1 flex-col gap-0.5 overflow-y-auto px-3 py-4">
      {items.map((item, i) => {
        const Icon = item.icon;
        return (
          <Fragment key={item.to}>
            {item.section && item.section !== items[i - 1]?.section && (
              <p className={clsx("mt-5 mb-1 px-3 text-xs font-semibold tracking-wide text-slate-500 uppercase first:mt-0", collapsed && "sr-only")}>
                {item.section}
              </p>
            )}
            <NavLink
              to={item.to}
              end={item.end ?? item.to === "/"}
              onClick={onNavigate}
              title={collapsed ? item.label : undefined}
              className={({ isActive }) =>
                clsx(
                  "relative flex min-h-10 items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                  collapsed && "justify-center px-0",
                  isActive ? "bg-brand-100 text-brand-800" : "text-slate-700 hover:bg-slate-100 hover:text-slate-900",
                )
              }
            >
              {({ isActive }) => (
                <>
                  {isActive && <span className="absolute inset-y-1.5 left-0 w-1 rounded-r bg-brand-500" aria-hidden="true" />}
                  <Icon className={clsx("size-5 shrink-0", isActive ? "text-brand-700" : "text-slate-500")} aria-hidden="true" />
                  <span className={clsx(collapsed && "sr-only")}>{item.label}</span>
                  {!!item.badge && (
                    <span
                      className={clsx(
                        "ml-auto rounded-full bg-brand-500 px-1.5 text-xs font-semibold text-ink tabular-nums",
                        collapsed && "absolute top-1 right-1 ml-0",
                      )}
                    >
                      {item.badge > 99 ? "99+" : item.badge}
                      <span className="sr-only"> unread</span>
                    </span>
                  )}
                </>
              )}
            </NavLink>
          </Fragment>
        );
      })}
    </nav>
  );
}

/** Quick employee lookup in the top bar (Phase 4 search scope: employees only). */
function EmployeeSearch() {
  const navigate = useNavigate();
  const [term, setTerm] = useState("");
  const [open, setOpen] = useState(false);
  const q = useDebouncedValue(term.trim(), 250);
  const listId = useId();
  const results = useQuery({
    queryKey: ["employees", "quick-search", q],
    queryFn: ({ signal }) => employeesApi.list({ q, page_size: 6, sort: "name" }, signal),
    enabled: q.length >= 2,
  });
  const items = results.data?.items ?? [];

  return (
    <div className="relative w-full max-w-sm">
      <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-slate-400" aria-hidden="true" />
      <input
        type="search"
        role="combobox"
        aria-expanded={open && q.length >= 2}
        aria-controls={listId}
        aria-label="Quick employee search"
        placeholder="Search employees"
        className="block w-full rounded-lg border-0 bg-slate-50 py-2 pr-3 pl-9 text-sm text-slate-900 ring-1 ring-slate-200 ring-inset placeholder:text-slate-500 focus:bg-white focus:ring-2 focus:ring-brand-600"
        value={term}
        onChange={(e) => {
          setTerm(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && term.trim()) {
            navigate(`/employees?q=${encodeURIComponent(term.trim())}`);
            setOpen(false);
          }
        }}
      />
      {open && q.length >= 2 && (
        <ul id={listId} role="listbox" className="absolute z-40 mt-1 w-full overflow-hidden rounded-lg bg-white shadow-lg ring-1 ring-slate-200">
          {results.isLoading ? (
            <li className="px-3 py-2 text-sm text-slate-500">Searching…</li>
          ) : items.length ? (
            items.map((e) => (
              <li key={e.id} role="option" aria-selected={false}>
                <button
                  type="button"
                  className="block w-full px-3 py-2 text-left text-sm hover:bg-brand-50"
                  onMouseDown={(ev) => ev.preventDefault()}
                  onClick={() => {
                    navigate(`/employees/${e.id}`);
                    setTerm("");
                    setOpen(false);
                  }}
                >
                  <span className="font-medium text-slate-900">{e.full_name}</span>
                  <span className="block text-xs text-slate-500">
                    {e.employee_code} · {e.designation?.name ?? e.work_email}
                  </span>
                </button>
              </li>
            ))
          ) : (
            <li className="px-3 py-2 text-sm text-slate-500">No employees found</li>
          )}
        </ul>
      )}
    </div>
  );
}

function ProfileMenu({ displayName, roleLabel, onSignOut }: { displayName: string; roleLabel: string; onSignOut: () => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const location = useLocation();
  useEffect(() => setOpen(false), [location.pathname]);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !ref.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="Your account"
        className="flex items-center gap-3 rounded-lg px-2 py-1 hover:bg-slate-100"
        onClick={() => setOpen((o) => !o)}
      >
        <span className="hidden text-right sm:block">
          <span className="block text-sm font-medium text-slate-900">{displayName}</span>
          <span className="block text-xs text-slate-500">{roleLabel}</span>
        </span>
        <span className="grid size-9 place-items-center rounded-full bg-brand-100 text-sm font-semibold text-brand-800" aria-hidden="true">
          {initials(displayName || "?")}
        </span>
      </button>
      {open && (
        <div role="menu" className="absolute right-0 z-40 mt-2 w-56 overflow-hidden rounded-lg bg-white py-1 shadow-lg ring-1 ring-slate-200">
          <Link role="menuitem" to="/account" className="flex items-center gap-2 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50">
            <UserRound className="size-4" aria-hidden="true" /> Account and password
          </Link>
          <button
            role="menuitem"
            type="button"
            onClick={onSignOut}
            className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm text-slate-700 hover:bg-slate-50"
          >
            <LogOut className="size-4" aria-hidden="true" /> Sign out
          </button>
        </div>
      )}
    </div>
  );
}

/** Sidebar + header frame shared by the company app and the platform console. */
export function Shell({
  nav,
  contextLabel,
  actions,
  search = true,
  banner,
}: {
  nav: NavItem[];
  /** Shown above every page (e.g. platform incident notices). */
  banner?: ReactNode;
  /** Company or console name shown in the sidebar and header. */
  contextLabel: ReactNode;
  /** Extra header controls, e.g. the notification bell. */
  actions?: ReactNode;
  search?: boolean;
}) {
  const { user, logout, canAny } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const [helpOpen, setHelpOpen] = useState(false);
  const entitlements = useEntitlements();
  const allowed = new Set((entitlements.data ?? []).filter((e) => e.allowed).map((e) => e.feature_key));
  const items = nav.filter((item) => (!item.anyOf || canAny(...item.anyOf)) && (!item.feature || allowed.has(item.feature)));
  const tabs = items.filter((i) => i.mobile).slice(0, 4);
  const current = [...items].sort((a, b) => b.to.length - a.to.length).find((i) => (i.to === "/" ? location.pathname === "/" : location.pathname.startsWith(i.to)));

  useEffect(() => setMobileOpen(false), [location.pathname]);
  const toggleCollapsed = () =>
    setCollapsed((c) => {
      try {
        localStorage.setItem(COLLAPSE_KEY, c ? "0" : "1");
      } catch {
        /* storage unavailable: the choice lasts for this page only */
      }
      return !c;
    });

  const displayName = user?.employee?.full_name ?? user?.full_name ?? user?.email ?? "";
  const roleLabel = user ? ROLE_LABELS[user.role.code] ?? user.role.name : "";
  const signOut = async () => {
    await logout();
    navigate("/login", { replace: true });
  };
  const canSearch = search && canAny(Perm.EMPLOYEES_READ_ALL, Perm.EMPLOYEES_READ_TEAM);

  const host = useOptionalHost();
  const brand = (compact: boolean) => (
    <div className={clsx("flex h-16 shrink-0 items-center border-b border-slate-200", compact ? "justify-center px-2" : "px-5")}>
      <Logo compact={compact} />
    </div>
  );

  return (
    <div className="flex min-h-full">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded focus:bg-white focus:px-3 focus:py-2">
        Skip to content
      </a>
      <aside className={clsx("sticky top-0 hidden h-screen shrink-0 flex-col border-r border-slate-200 bg-white lg:flex", collapsed ? "w-[4.5rem]" : "w-64")}>
        {brand(collapsed)}
        {!collapsed && <CompanyContext label={contextLabel} logo={host?.tenant_logo_url} />}
        <SidebarNav items={items} collapsed={collapsed} />
        <button
          type="button"
          onClick={toggleCollapsed}
          className="flex h-11 items-center justify-center gap-2 border-t border-slate-200 text-sm text-slate-500 hover:bg-slate-50 hover:text-slate-800"
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        >
          {collapsed ? <ChevronsRight className="size-4" aria-hidden="true" /> : <ChevronsLeft className="size-4" aria-hidden="true" />}
          {!collapsed && "Collapse"}
        </button>
      </aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
          <button type="button" className="absolute inset-0 bg-slate-900/40" aria-label="Close menu" onClick={() => setMobileOpen(false)} />
          <aside className="relative flex h-full w-72 max-w-[85vw] flex-col bg-white shadow-xl">
            <div className="flex h-16 items-center justify-between border-b border-slate-200 px-4">
              <Logo />
              <button type="button" className="rounded-lg p-2 text-slate-600 hover:bg-slate-100" aria-label="Close menu" onClick={() => setMobileOpen(false)}>
                <X className="size-5" aria-hidden="true" />
              </button>
            </div>
            <CompanyContext label={contextLabel} logo={host?.tenant_logo_url} />
            <SidebarNav items={items} collapsed={false} onNavigate={() => setMobileOpen(false)} />
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-16 items-center gap-3 border-b border-slate-200 bg-white/95 px-4 backdrop-blur sm:px-6">
          <button type="button" className="-ml-1 rounded-lg p-2 text-slate-600 hover:bg-slate-100 lg:hidden" aria-label="Open menu" onClick={() => setMobileOpen(true)}>
            <Menu className="size-5" aria-hidden="true" />
          </button>
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold text-slate-900">{current?.label ?? ""}</p>
            <p className="hidden truncate text-xs text-slate-500 sm:block">{contextLabel}</p>
          </div>
          <div className="mx-auto hidden w-full max-w-sm md:block">{canSearch && <EmployeeSearch />}</div>
          <div className="ml-auto flex items-center gap-1 sm:gap-2">
            {actions}
            <button type="button" className="rounded-lg p-2 text-slate-600 hover:bg-slate-100" aria-label="Help" onClick={() => setHelpOpen(true)}>
              <CircleHelp className="size-5" aria-hidden="true" />
            </button>
            <ProfileMenu displayName={displayName} roleLabel={roleLabel} onSignOut={signOut} />
          </div>
        </header>
        <main id="main" className={clsx("mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6 lg:px-8", tabs.length > 0 && "pb-24 lg:pb-6")}>
          {banner && <div className="mb-6">{banner}</div>}
          <Outlet />
        </main>
      </div>

      {tabs.length > 0 && (
        <nav
          aria-label="Quick"
          className="fixed inset-x-0 bottom-0 z-30 grid border-t border-slate-200 bg-white pb-[env(safe-area-inset-bottom)] lg:hidden"
          style={{ gridTemplateColumns: `repeat(${tabs.length + 1}, minmax(0, 1fr))` }}
        >
          {tabs.map((t) => {
            const active = t.to === "/" ? location.pathname === "/" : location.pathname.startsWith(t.to);
            return (
              <Link
                key={t.to}
                to={t.to}
                aria-current={active ? "page" : undefined}
                className={clsx("flex min-h-14 flex-col items-center justify-center gap-0.5 text-[11px] font-medium", active ? "text-brand-700" : "text-slate-600")}
              >
                <t.icon className="size-5" aria-hidden="true" />
                <span className="truncate">{t.label}</span>
              </Link>
            );
          })}
          <button type="button" onClick={() => setMobileOpen(true)} className="flex min-h-14 flex-col items-center justify-center gap-0.5 text-[11px] font-medium text-slate-600">
            <Menu className="size-5" aria-hidden="true" />
            More
          </button>
        </nav>
      )}

      <Toaster />
      {helpOpen && (
        <Dialog title="Help" onClose={() => setHelpOpen(false)}>
          <div className="space-y-3 text-sm text-slate-600">
            <p>Use the sidebar to move between areas; you only see the areas your role allows.</p>
            {canSearch && <p>Search employees from the top bar by name, e-mail or employee code. Press Enter to see all matches.</p>}
            <p>For access to more areas, or if something looks wrong, contact your company administrator.</p>
          </div>
        </Dialog>
      )}
    </div>
  );
}

/** The company the user is working in: its own logo (when uploaded and scanned) and name. */
function CompanyContext({ label, logo }: { label: ReactNode; logo?: string | null }) {
  return (
    <div className="flex items-center gap-2 px-5 pt-4">
      {logo && <img src={logo} alt="" aria-hidden="true" className="h-6 max-w-[5rem] object-contain" />}
      <div className="truncate text-xs font-medium text-slate-500">{label}</div>
    </div>
  );
}

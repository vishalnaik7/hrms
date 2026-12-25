import clsx from "clsx";

/**
 * ConnectHiveCRM logo. The official logo asset has not been supplied yet, so this renders the
 * existing app icon (`public/icons/icon.svg`, also the favicon and PWA icon) with a text wordmark
 * in the brand colours. When the official asset arrives, put it in
 * `public/brand/connecthivecrm-logo.svg` and render it here as an <img> with its original
 * proportions — this is the only place the logo is drawn in the app shell.
 */
export function Logo({ compact = false, className }: { compact?: boolean; className?: string }) {
  return (
    <span className={clsx("inline-flex items-center gap-2 font-semibold tracking-tight", className)} aria-label="ConnectHiveCRM">
      <img src="/icons/icon.svg" alt="" aria-hidden="true" className="size-8 shrink-0" />
      {!compact && (
        <span className="text-slate-900" aria-hidden="true">
          ConnectHive<span className="text-brand-700">CRM</span>
        </span>
      )}
    </span>
  );
}

/** EdgeBoard mark: three rising black bars cut by a diagonal "edge" on a white tile, plus wordmark.
 * Solid fill (no SVG gradient), so two copies on one page never share a gradient id. */
export function Logo({ withWordmark = true }: { withWordmark?: boolean }) {
  return (
    <span className="inline-flex items-center gap-2">
      <svg width="28" height="28" viewBox="0 0 32 32" aria-hidden="true">
        <rect width="32" height="32" rx="9" fill="rgb(var(--ink))" />
        <rect x="7" y="17" width="4" height="8" rx="1.5" fill="rgb(var(--accent-ink))" opacity=".7" />
        <rect x="14" y="12" width="4" height="13" rx="1.5" fill="rgb(var(--accent-ink))" opacity=".85" />
        <rect x="21" y="7" width="4" height="18" rx="1.5" fill="rgb(var(--accent-ink))" />
        <path d="M5 22 L27 6" stroke="rgb(var(--accent-ink))" strokeWidth="1.6" strokeLinecap="round" opacity=".9" />
      </svg>
      {withWordmark && (
        <span className="text-[17px] tracking-tight">
          <span className="font-extrabold">Edge</span>
          <span className="font-medium text-muted">Board</span>
        </span>
      )}
    </span>
  );
}

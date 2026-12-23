import type { Sport } from "@/lib/types";

const SPORTS: { id: Sport; label: string; icon: React.ReactNode }[] = [
  {
    id: "football",
    label: "Football",
    icon: (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
        <circle cx="12" cy="12" r="9" />
        <path d="m12 7 4 3-1.5 4.5h-5L8 10z" />
      </svg>
    ),
  },
  {
    id: "basketball",
    label: "Basketball",
    icon: (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
        <circle cx="12" cy="12" r="9" />
        <path d="M3 12h18M12 3v18M5.6 5.6c3.5 3.5 3.5 9.3 0 12.8M18.4 5.6c-3.5 3.5-3.5 9.3 0 12.8" />
      </svg>
    ),
  },
  {
    id: "cricket",
    label: "Cricket",
    icon: (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
        <path d="m4 20 10-10M14 10l3-3 3 3-3 3z" />
        <circle cx="7" cy="7" r="2.2" />
      </svg>
    ),
  },
];

/** Segmented control: Football | Basketball | Cricket. */
export function SportSwitcher({ value, onChange }: { value: Sport; onChange: (s: Sport) => void }) {
  return (
    <div role="tablist" aria-label="Sport" className="inline-flex rounded-full border border-line bg-surface p-1">
      {SPORTS.map((s) => {
        const active = s.id === value;
        return (
          <button
            key={s.id}
            role="tab"
            aria-selected={active}
            type="button"
            onClick={() => onChange(s.id)}
            className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[13px] font-semibold transition ${
              active ? "bg-accent text-accent-ink shadow-sm" : "text-muted hover:text-ink"
            }`}
          >
            {s.icon}
            <span>{s.label}</span>
          </button>
        );
      })}
    </div>
  );
}

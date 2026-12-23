import type { MatchEvent } from "@/lib/types";

/** Small glyph per event kind: ball (goals), card shapes, swap arrows, VAR screen. */
export function EventIcon({ kind, size = 14 }: { kind: MatchEvent["kind"]; size?: number }) {
  const s = { width: size, height: size };
  switch (kind) {
    case "goal":
    case "penalty":
    case "own_goal":
      return (
        <svg {...s} viewBox="0 0 24 24" aria-hidden="true" className={kind === "own_goal" ? "text-muted" : "text-ink"}>
          <circle cx="12" cy="12" r="10" fill="none" stroke="currentColor" strokeWidth="2" />
          <path d="m12 7 4.2 3-1.6 5h-5.2l-1.6-5z" fill="currentColor" />
        </svg>
      );
    case "missed_penalty":
      return (
        <svg {...s} viewBox="0 0 24 24" aria-hidden="true" className="text-muted">
          <circle cx="12" cy="12" r="10" fill="none" stroke="currentColor" strokeWidth="2" strokeDasharray="3 3" />
          <path d="M7 7l10 10" stroke="currentColor" strokeWidth="2" />
        </svg>
      );
    case "yellow":
      return <span aria-hidden="true" className="inline-block rounded-[2px] border border-ink/70 bg-transparent" style={{ width: size * 0.7, height: size }} />;
    case "red":
      return <span aria-hidden="true" className="inline-block rounded-[2px] bg-ink" style={{ width: size * 0.7, height: size }} />;
    case "second_yellow":
      return (
        <span aria-hidden="true" className="relative inline-block" style={{ width: size, height: size }}>
          <span className="absolute left-0 top-0 rounded-[2px] border border-ink/70 bg-bg" style={{ width: size * 0.6, height: size * 0.9 }} />
          <span className="absolute bottom-0 right-0 rounded-[2px] bg-ink" style={{ width: size * 0.6, height: size * 0.9 }} />
        </span>
      );
    case "sub":
      return (
        <svg {...s} viewBox="0 0 24 24" aria-hidden="true" fill="none" strokeWidth="2.5" strokeLinecap="round">
          <path d="M7 4v13m0 0-3-3m3 3 3-3" stroke="rgb(var(--ink))" />
          <path d="M17 20V7m0 0-3 3m3-3 3 3" stroke="rgb(var(--muted))" />
        </svg>
      );
    case "var":
      return (
        <svg {...s} viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2" className="text-muted">
          <rect x="3" y="5" width="18" height="12" rx="2" />
          <path d="M9 21h6" />
        </svg>
      );
    default:
      return <span aria-hidden="true" className="inline-block h-1.5 w-1.5 rounded-full bg-muted" />;
  }
}

export const EVENT_LABEL: Record<MatchEvent["kind"], string> = {
  goal: "Goal",
  penalty: "Penalty",
  own_goal: "Own goal",
  missed_penalty: "Missed penalty",
  yellow: "Yellow card",
  second_yellow: "Second yellow",
  red: "Red card",
  sub: "Substitution",
  var: "VAR",
  other: "Event",
};

export function minuteLabel(e: Pick<MatchEvent, "minute" | "extra">): string {
  return e.extra ? `${e.minute}+${e.extra}'` : `${e.minute}'`;
}

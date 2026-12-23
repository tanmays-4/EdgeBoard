/** Date helpers. All "day" strings are YYYY-MM-DD in the viewer's time zone. */

export function viewerTz(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

/** Calendar date of an instant in a zone, as YYYY-MM-DD (en-CA formats ISO-style). */
export function localDay(d: Date, tz: string): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
}

/** Add whole days to a YYYY-MM-DD string (calendar arithmetic at UTC noon to dodge DST edges). */
export function addDays(day: string, n: number): string {
  const d = new Date(`${day}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

/** Strip entries: yesterday, today, then the next 7 days. */
export function dateStrip(today: string): { day: string; label: string; sub: string }[] {
  const out = [];
  for (let i = -1; i <= 7; i++) {
    const day = addDays(today, i);
    const d = new Date(`${day}T12:00:00Z`);
    const label =
      i === -1 ? "Yesterday" : i === 0 ? "Today" : i === 1 ? "Tomorrow" : d.toLocaleDateString("en-GB", { weekday: "short", timeZone: "UTC" });
    const sub = d.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
    out.push({ day, label, sub });
  }
  return out;
}

/** Kick-off time in the viewer's zone, e.g. "19:30". */
export function kickoffTime(iso: string, tz: string): string {
  return new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: tz });
}

/** "5m ago", "3h ago", "2d ago" relative to now. */
export function timeAgo(iso: string): string {
  const mins = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const h = Math.round(mins / 60);
  if (h < 48) return `${h}h ago`;
  return `${Math.round(h / 24)}d ago`;
}

/** Long kick-off label in the viewer's zone, e.g. "Sat 6 Dec, 19:30". */
export function kickoffLong(iso: string, tz: string): string {
  return new Date(iso).toLocaleString("en-GB", {
    weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: tz,
  });
}

/** Short date for past meetings, e.g. "12 Apr 2025". */
export function shortDate(iso: string, tz: string): string {
  return new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: tz });
}

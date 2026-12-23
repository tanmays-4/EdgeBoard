import { kickoffTime } from "@/lib/dates";
import type { Match } from "@/lib/types";

/** Left column of a match row: live clock (pulsing), kick-off time, or final/off status. */
export function StatusCell({ m, tz }: { m: Match; tz: string }) {
  if (m.state === "live") {
    return (
      <span className="flex flex-col items-center gap-0.5 font-mono text-[12px] font-semibold text-live">
        <span className="inline-flex items-center gap-1">
          <span className="h-1.5 w-1.5 animate-pulseDot rounded-full bg-live" />
          {m.sport === "cricket" ? "LIVE" : m.clock ?? "LIVE"}
        </span>
        {m.sport === "cricket" && m.clock && <span className="text-[10px] font-medium">{m.clock}</span>}
      </span>
    );
  }
  if (m.state === "post") {
    return <span className="text-[12px] font-semibold text-muted">{m.sport === "cricket" ? "Result" : m.status_short === "AET" || m.status_short === "PEN" ? m.status_short : "FT"}</span>;
  }
  if (m.state === "off") {
    return <span className="text-[11px] font-semibold uppercase text-warn">{m.status_short === "PST" ? "Postp." : m.status_short}</span>;
  }
  return <span className="font-mono text-[12px] text-muted">{kickoffTime(m.kickoff, tz)}</span>;
}

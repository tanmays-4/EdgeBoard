import Link from "next/link";
import type { Match } from "@/lib/types";
import { StatusCell } from "./StatusCell";
import { TeamBadge } from "./TeamBadge";

function winner(m: Match): "home" | "away" | null {
  if (m.state !== "post" || m.home_score == null || m.away_score == null) return null;
  return m.home_score > m.away_score ? "home" : m.away_score > m.home_score ? "away" : null;
}

/** One fixture: status column, both teams stacked with their scores. Tapping opens the match page. */
export function MatchRow({ m, tz, flash, showCompetition }: { m: Match; tz: string; flash?: boolean; showCompetition?: boolean }) {
  const w = winner(m);
  const started = m.state === "live" || m.state === "post";
  const side = (s: "home" | "away") => {
    const team = m[s];
    const score = m.sport === "cricket" ? m[`${s}_score_text`] : m[`${s}_score`];
    const dim = w !== null && w !== s;
    return (
      <div className="flex items-center gap-2.5">
        <TeamBadge name={team.name} logo={team.logo_url} />
        <span className={`min-w-0 flex-1 truncate text-[14px] ${dim ? "text-muted" : "font-semibold"}`}>{team.name}</span>
        {started && (
          <span
            className={`font-mono tabular-nums ${m.sport === "cricket" ? "text-[12px]" : "text-[15px]"} ${
              dim ? "text-muted" : "font-bold"
            } ${m.state === "live" ? "text-live" : ""}`}
          >
            {score ?? (m.sport === "cricket" ? "Yet to bat" : "–")}
          </span>
        )}
      </div>
    );
  };
  return (
    <Link
      href={`/match/${m.id}`}
      className={`grid grid-cols-[3.5rem_1fr] items-center gap-2 px-3 py-2.5 transition hover:bg-raised ${flash ? "animate-flash" : ""}`}
    >
      <div className="flex justify-center">
        <StatusCell m={m} tz={tz} />
      </div>
      <div className="min-w-0 space-y-1.5">
        {showCompetition && <div className="truncate text-[11px] font-medium text-muted">{m.competition.name}</div>}
        {side("home")}
        {side("away")}
        {m.sport === "cricket" && m.status_long && m.state !== "pre" && (
          <div className="truncate text-[11px] text-muted">{m.status_long}</div>
        )}
      </div>
    </Link>
  );
}

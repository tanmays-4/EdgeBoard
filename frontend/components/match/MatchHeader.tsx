import Link from "next/link";
import { kickoffTime } from "@/lib/dates";
import type { MatchDetail, MatchEvent } from "@/lib/types";
import { StatusCell } from "../StatusCell";
import { TeamBadge } from "../TeamBadge";
import { minuteLabel } from "./EventIcon";

const GOALS = new Set<MatchEvent["kind"]>(["goal", "penalty", "own_goal"]);

/** Score header: crests, score or kick-off time, live clock, and goal scorers under each team. */
export function MatchHeader({ m, events, tz }: { m: MatchDetail; events: MatchEvent[]; tz: string }) {
  const score = (s: "home" | "away") =>
    m.sport === "cricket" ? m[`${s}_score_text`] ?? "–" : m[`${s}_score`] ?? "–";
  const scorers = (side: "home" | "away") => {
    // Group goals by player: "Tamsin 38', 71' (P)".
    const by = new Map<string, string[]>();
    for (const e of events) {
      if (e.side !== side || !GOALS.has(e.kind) || !e.player) continue;
      const tag = e.kind === "penalty" ? " (P)" : e.kind === "own_goal" ? " (OG)" : "";
      by.set(e.player, [...(by.get(e.player) ?? []), minuteLabel(e) + tag]);
    }
    return [...by.entries()];
  };
  const ht = m.details.score?.halftime;

  return (
    <section className="rounded-2xl border border-line bg-surface p-4">
      <div className="flex items-center justify-between text-[12px]">
        <Link href={`/?sport=${m.sport}`} className="font-semibold text-accent">
          ← Matches
        </Link>
        <Link href={`/leagues/${m.competition.id}`} className="truncate pl-3 font-semibold text-muted hover:text-accent">
          {m.competition.name}
          {m.round ? ` · ${m.round}` : ""}
        </Link>
      </div>
      <div className="mt-4 grid grid-cols-[1fr_auto_1fr] items-start gap-3">
        {(["home", "away"] as const).map((s) => (
          <div key={s} className={`flex flex-col items-center gap-2 text-center ${s === "away" ? "order-3" : ""}`}>
            <TeamBadge name={m[s].name} logo={m[s].logo_url} size={52} />
            <Link href={`/teams/${m[s].id}`} className="text-[14px] font-bold leading-tight hover:text-accent sm:text-[15px]">{m[s].name}</Link>
            <ul className="space-y-0.5 text-[11.5px] text-muted">
              {scorers(s).map(([p, mins]) => (
                <li key={p}>
                  {p.split(" ").slice(-1)[0]} {mins.join(", ")}
                </li>
              ))}
            </ul>
          </div>
        ))}
        <div className="order-2 flex min-w-[96px] flex-col items-center gap-1.5 pt-2">
          {m.state === "pre" ? (
            <span className="font-mono text-2xl font-bold">{kickoffTime(m.kickoff, tz)}</span>
          ) : (
            <span
              className={`font-mono font-extrabold tabular-nums ${m.sport === "cricket" ? "text-center text-[15px] leading-snug" : "text-[34px] leading-none"} ${
                m.state === "live" ? "text-live" : ""
              }`}
            >
              {m.sport === "cricket" ? (
                <>
                  {score("home")}
                  <br />
                  <span className="text-[11px] text-muted">v</span>
                  <br />
                  {score("away")}
                </>
              ) : (
                `${score("home")} – ${score("away")}`
              )}
            </span>
          )}
          <StatusCell m={m} tz={tz} />
          {m.sport === "football" && ht && ht.home != null && m.state !== "pre" && (
            <span className="text-[11px] text-muted">
              HT {ht.home}–{ht.away}
            </span>
          )}
        </div>
      </div>
      {m.status_long && m.sport !== "football" && m.status_long !== m.clock && <p className="mt-3 text-center text-[12px] text-muted">{m.status_long}</p>}
    </section>
  );
}

"use client";

import { api } from "@/lib/api";
import { shortDate } from "@/lib/dates";
import type { MatchDetail } from "@/lib/types";
import { useFetch } from "@/lib/useFetch";
import { Card, Empty, TabSkeleton } from "./Card";

/** Previous meetings plus a W/D/L split from today's home and away teams' point of view. */
export function H2HTab({ m, tz }: { m: MatchDetail; tz: string }) {
  const { data, loading, error } = useFetch((sig) => api.h2h(m.id, sig), [m.id]);
  if (loading) return <TabSkeleton />;
  if (error || !data?.available || !data.summary) return <Card title="Head-to-head"><Empty>Head-to-head data isn’t available right now.</Empty></Card>;
  const s = data.summary;
  if (!s.played) return <Card title="Head-to-head"><Empty>These teams haven’t met recently.</Empty></Card>;
  const seg = [
    { n: s.home_wins, label: `${m.home.short_name ?? m.home.name} wins`, cls: "bg-accent" },
    { n: s.draws, label: "Draws", cls: "bg-muted/50" },
    { n: s.away_wins, label: `${m.away.short_name ?? m.away.name} wins`, cls: "bg-raised border border-line" },
  ];
  return (
    <div className="space-y-3">
      <Card title={`Last ${s.played} meetings`}>
        <div className="px-4 py-4">
          <div className="grid grid-cols-3 text-center">
            {seg.map((x) => (
              <div key={x.label}>
                <div className="font-mono text-2xl font-extrabold">{x.n}</div>
                <div className="text-[11px] text-muted">{x.label}</div>
              </div>
            ))}
          </div>
          <div className="mt-3 flex h-2 gap-0.5 overflow-hidden rounded-full">
            {seg.map((x) => x.n > 0 && <div key={x.label} className={x.cls} style={{ flex: x.n }} />)}
          </div>
          {m.sport === "football" && (
            <p className="mt-2 text-center text-[11px] text-muted">
              Goals {s.home_goals}–{s.away_goals}
            </p>
          )}
        </div>
      </Card>
      <Card title="Meetings">
        <ul className="divide-y divide-line">
          {data.matches.map((x, i) => {
            const hw = (x.home_score ?? 0) > (x.away_score ?? 0);
            const aw = (x.away_score ?? 0) > (x.home_score ?? 0);
            return (
              <li key={i} className="grid grid-cols-[5.5rem_1fr] items-center gap-2 px-4 py-2.5 text-[13px]">
                <div className="text-[11px] leading-tight text-muted">
                  {shortDate(x.date, tz)}
                  {x.competition && <div className="truncate">{x.competition}</div>}
                </div>
                <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-2">
                  <span className={`truncate text-right ${hw ? "font-bold" : ""}`}>{x.home}</span>
                  <span className="rounded bg-raised px-2 py-0.5 font-mono text-[12px] font-bold tabular-nums">
                    {x.home_score}–{x.away_score}
                  </span>
                  <span className={`truncate ${aw ? "font-bold" : ""}`}>{x.away}</span>
                </div>
              </li>
            );
          })}
        </ul>
      </Card>
    </div>
  );
}

import type { MatchCentre, MatchDetail, StatRow } from "@/lib/types";
import { Card, Empty } from "./Card";

const fmt = (v: number | null, f: StatRow["fmt"]) =>
  v == null ? "–" : f === "pct" ? `${Math.round(v)}%` : f === "dec" ? v.toFixed(2) : String(Math.round(v));

/** Head-to-head stat bars: each side's share of the combined value. Possession and xG lead. */
export function StatsTab({ m, centre }: { m: MatchDetail; centre: MatchCentre | null }) {
  const stats = centre?.stats ?? [];
  if (!stats.length) {
    return <Card title="Stats"><Empty>{m.state === "pre" ? "Stats appear after kick-off." : "No statistics available for this match."}</Empty></Card>;
  }
  const poss = stats.find((s) => s.key === "possession");
  const rest = stats.filter((s) => s.key !== "possession");
  return (
    <div className="space-y-3">
      {poss && poss.home != null && poss.away != null && (
        <Card title="Possession">
          <div className="px-4 py-3">
            <div className="mb-1.5 flex justify-between font-mono text-[13px] font-bold">
              <span>{Math.round(poss.home)}%</span>
              <span>{Math.round(poss.away)}%</span>
            </div>
            <div className="flex h-3 overflow-hidden rounded-full">
              <div className="bg-accent" style={{ width: `${poss.home}%` }} />
              <div className="bg-muted/40" style={{ width: `${poss.away}%` }} />
            </div>
          </div>
        </Card>
      )}
      <Card title="Team stats">
        <ul className="space-y-3.5 px-4 py-4">
          {rest.map((s) => {
            const h = s.home ?? 0;
            const a = s.away ?? 0;
            const total = s.fmt === "pct" ? 200 : h + a || 1;
            const hBetter = h > a;
            const aBetter = a > h;
            return (
              <li key={s.key}>
                <div className="mb-1 grid grid-cols-[3.5rem_1fr_3.5rem] items-center text-[13px]">
                  <span className={`font-mono tabular-nums ${hBetter ? "font-bold" : "text-muted"}`}>{fmt(s.home, s.fmt)}</span>
                  <span className={`text-center ${s.key === "xg" ? "font-bold text-accent" : "font-semibold"}`}>{s.label}</span>
                  <span className={`text-right font-mono tabular-nums ${aBetter ? "font-bold" : "text-muted"}`}>{fmt(s.away, s.fmt)}</span>
                </div>
                <div className="grid grid-cols-2 gap-1.5">
                  <div className="flex h-1.5 justify-end overflow-hidden rounded-full bg-raised">
                    <div className={`rounded-full ${hBetter ? "bg-accent" : "bg-muted/50"}`} style={{ width: `${(h / total) * 100}%` }} />
                  </div>
                  <div className="flex h-1.5 overflow-hidden rounded-full bg-raised">
                    <div className={`rounded-full ${aBetter ? "bg-ink/55" : "bg-muted/40"}`} style={{ width: `${(a / total) * 100}%` }} />
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      </Card>
    </div>
  );
}

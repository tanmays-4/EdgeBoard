"use client";

import { api } from "@/lib/api";
import type { OddsHistory } from "@/lib/types";
import { useFetch } from "@/lib/useFetch";

// Monochrome: home solid white, draw grey, away dashed white.
const COLORS: Record<string, string> = { home: "rgb(var(--ink))", draw: "rgb(var(--muted))", away: "rgb(var(--ink))" };
const DASH: Record<string, string | undefined> = { away: "5 4" };

/** Best available price per outcome over time (step lines), from the append-only snapshots. */
export function OddsChart({ matchId, names, reloadKey, market = "1x2" }: { matchId: number; names: Record<string, string>; reloadKey?: unknown; market?: string }) {
  const { data } = useFetch<OddsHistory>((sig) => api.oddsHistory(matchId, market, null, sig), [matchId, market], { reloadKey });
  const series = data?.series ?? {};
  const pts = Object.values(series).flat();
  if (pts.length < 2) {
    return <p className="px-4 py-3 text-[12px] text-muted">Line movement appears once prices have changed at least once.</p>;
  }
  const W = 560, H = 150, P = 28;
  const ts = pts.map((p) => new Date(p.t).getTime());
  const t0 = Math.min(...ts), t1 = Math.max(...ts, t0 + 1);
  const lo = Math.min(...pts.map((p) => p.best)) * 0.97, hi = Math.max(...pts.map((p) => p.best)) * 1.03;
  const x = (t: string) => P + ((new Date(t).getTime() - t0) / (t1 - t0)) * (W - 2 * P);
  const y = (v: number) => H - P / 2 - ((v - lo) / (hi - lo)) * (H - P);
  const path = (s: { t: string; best: number }[]) =>
    s.map((p, i) => (i === 0 ? `M${x(p.t)},${y(p.best)}` : `H${x(p.t)}V${y(p.best)}`)).join("") + `H${W - P}`;
  return (
    <div className="px-4 py-3">
      <svg viewBox={`0 0 ${W} ${H}`} className="h-36 w-full" role="img" aria-label="Best 1X2 price over time">
        {[lo, (lo + hi) / 2, hi].map((v) => (
          <g key={v}>
            <line x1={P} x2={W - P} y1={y(v)} y2={y(v)} stroke="rgb(var(--line))" />
            <text x={2} y={y(v) + 3} fontSize="9" fill="rgb(var(--muted))">{v.toFixed(2)}</text>
          </g>
        ))}
        {Object.entries(series).map(([sel, s]) => (
          <path key={sel} d={path(s)} fill="none" stroke={COLORS[sel] ?? "currentColor"} strokeWidth="2" strokeDasharray={DASH[sel]} />
        ))}
      </svg>
      <div className="flex flex-wrap gap-3 text-[11px] text-muted">
        {Object.keys(series).map((sel) => (
          <span key={sel} className="inline-flex items-center gap-1">
            <span className={`h-0 w-4 border-t-2 ${sel === "away" ? "border-dashed" : ""}`} style={{ borderColor: COLORS[sel] }} />
            {names[sel] ?? sel} best price
          </span>
        ))}
      </div>
    </div>
  );
}

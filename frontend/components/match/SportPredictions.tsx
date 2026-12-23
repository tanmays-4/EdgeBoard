import { kickoffTime } from "@/lib/dates";
import type { MatchDetail } from "@/lib/types";
import { pct } from "../picks/format";
import { Card } from "./Card";

/* eslint-disable @typescript-eslint/no-explicit-any */
type Names = { home: string; away: string };

function TwoWayBar({ home, names }: { home: number; names: Names }) {
  return (
    <div>
      <div className="flex h-9 overflow-hidden rounded-xl text-[12px] font-bold">
        <div className="flex items-center justify-center bg-accent text-accent-ink" style={{ width: `${home * 100}%` }}>
          {home > 0.1 && <span className="font-mono">{Math.round(home * 100)}%</span>}
        </div>
        <div className="flex items-center justify-center bg-raised text-ink" style={{ width: `${(1 - home) * 100}%` }}>
          {1 - home > 0.1 && <span className="font-mono">{Math.round((1 - home) * 100)}%</span>}
        </div>
      </div>
      <div className="mt-1 flex justify-between text-[11px] text-muted"><span>{names.home}</span><span>{names.away}</span></div>
    </div>
  );
}

/** Basketball: win probability, expected margin / total, spreads and totals from the normal model. */
export function BasketballPrediction({ p, live, names }: { p: any; live: any; names: Names }) {
  const ml = p.markets.ml.home as number;
  const sigma = p.sigma["ml.home"] as number;
  return (
    <div className="space-y-3">
      {live && (
        <Card title={<span className="flex items-center gap-2"><span className="h-2 w-2 animate-pulseDot rounded-full bg-live" />Live win probability · {Math.round(live.minutes_played)} min played</span>}>
          <div className="px-4 py-3">
            <TwoWayBar home={live.ml.home} names={names} />
            <p className="mt-2 text-[12px] text-muted">
              Expected final margin {live.expected_final.margin >= 0 ? "+" : ""}{live.expected_final.margin.toFixed(1)}, total {live.expected_final.total.toFixed(0)}.
              Remaining margin ~ Normal(pre-match edge × time left, σ² × time left).
            </p>
          </div>
        </Card>
      )}
      <Card title="Win probability">
        <div className="space-y-2 px-4 py-3">
          <TwoWayBar home={ml} names={names} />
          <p className="text-[12px] text-muted">
            90% band {pct(Math.max(0, ml - 1.645 * sigma))}–{pct(Math.min(1, ml + 1.645 * sigma))} for {names.home} · fair odds {(1 / ml).toFixed(2)} / {(1 / (1 - ml)).toFixed(2)}
          </p>
          <dl className="grid grid-cols-4 gap-2 pt-1 text-center text-[11px]">
            {[["Margin", `${p.expected.margin >= 0 ? "+" : ""}${p.expected.margin.toFixed(1)}`], ["Total", p.expected.total.toFixed(1)],
              [names.home, p.expected.home_pts.toFixed(1)], [names.away, p.expected.away_pts.toFixed(1)]].map(([k, v]) => (
              <div key={k} className="rounded-lg bg-raised px-1 py-1.5"><dt className="truncate text-muted">{k}</dt><dd className="font-mono text-[14px] font-bold">{v}</dd></div>
            ))}
          </dl>
        </div>
      </Card>
      <div className="grid gap-3 md:grid-cols-2">
        <Card title={`Spread (${names.home})`}>
          <table className="w-full text-[12.5px]">
            <thead className="text-[11px] text-muted"><tr className="text-right"><th className="px-4 py-2 text-left font-semibold">Line</th><th className="py-2 font-semibold">Cover</th><th className="py-2 font-semibold">Push</th><th className="px-4 py-2 font-semibold">Fail</th></tr></thead>
            <tbody className="font-mono tabular-nums">
              {Object.entries(p.markets.spread as Record<string, any>).map(([line, s]) => (
                <tr key={line} className="border-t border-line text-right">
                  <td className="px-4 py-1.5 text-left font-sans font-semibold">{line}</td>
                  <td className="py-1.5">{pct(s.home.win)}</td><td className="py-1.5 text-muted">{s.home.push > 0.0005 ? pct(s.home.push) : "–"}</td><td className="px-4 py-1.5">{pct(s.home.lose)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
        <Card title="Total points">
          <table className="w-full text-[12.5px]">
            <thead className="text-[11px] text-muted"><tr className="text-right"><th className="px-4 py-2 text-left font-semibold">Line</th><th className="py-2 font-semibold">Over</th><th className="py-2 font-semibold">Push</th><th className="px-4 py-2 font-semibold">Under</th></tr></thead>
            <tbody className="font-mono tabular-nums">
              {Object.entries(p.markets.totals as Record<string, any>).map(([line, t]) => (
                <tr key={line} className="border-t border-line text-right">
                  <td className="px-4 py-1.5 text-left font-sans font-semibold">{line}</td>
                  <td className="py-1.5">{pct(t.over)}</td><td className="py-1.5 text-muted">{t.push > 0.0005 ? pct(t.push) : "–"}</td><td className="px-4 py-1.5">{pct(t.under)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>
      <Card title="About this prediction">
        <ul className="space-y-1.5 px-4 py-3 text-[12px] text-muted">
          <li>Net ratings: {names.home} {p.teams.home.net_rating >= 0 ? "+" : ""}{p.teams.home.net_rating}, {names.away} {p.teams.away.net_rating >= 0 ? "+" : ""}{p.teams.away.net_rating} points per game vs average; home advantage {p.home_advantage} points.</li>
          <li>Margin ~ Normal(expected, σ = {p.model.sigma_m.toFixed(1)}), total σ = {p.model.sigma_t.toFixed(1)}; ratings fitted on {p.trained_matches} games with recent games weighted more; uncertainty from {p.bootstrap_samples} bootstrap refits.</li>
          {p.warnings.map((w: string) => <li key={w} className="text-warn">{w}</li>)}
          <li>Probabilities, not guarantees. Paper trading only.</li>
        </ul>
      </Card>
    </div>
  );
}

/** Cricket: Monte Carlo win probability, conditional by batting order, innings-total distributions. */
export function CricketPrediction({ p, live, names, m }: { p: any; live: any; names: Names; m: MatchDetail }) {
  const ml = p.markets.ml.home as number;
  const sim = p.simulation;
  const dist = (key: string, label: string) => {
    const d = sim[key];
    if (!d) return null;
    const max = Math.max(...d.hist.counts);
    return (
      <div>
        <div className="mb-1 flex justify-between text-[12px]"><span className="font-semibold">{label} bats first</span><span className="font-mono text-muted">mean {d.mean} · 10-90%: {Math.round(d.p10)}–{Math.round(d.p90)}</span></div>
        <div className="flex h-16 items-end gap-0.5">
          {d.hist.counts.map((c: number, i: number) => (
            <div key={i} className="flex-1 rounded-t bg-accent/70" style={{ height: `${(c / max) * 100}%` }} title={`${d.hist.edges[i]}–${d.hist.edges[i + 1]}: ${c}`} />
          ))}
        </div>
        <div className="flex justify-between font-mono text-[10px] text-muted"><span>{Math.round(d.hist.edges[0])}</span><span>{Math.round(d.hist.edges[d.hist.edges.length - 1])}</span></div>
        <p className="mt-1 text-[11px] text-muted">{names.home} win {pct(d.p_home)} when {label === names.home ? "batting first" : "chasing"}</p>
      </div>
    );
  };
  return (
    <div className="space-y-3">
      {live?.ml && (
        <Card title={<span className="flex items-center gap-2"><span className="h-2 w-2 animate-pulseDot rounded-full bg-live" />Live win probability</span>}>
          <div className="px-4 py-3">
            <TwoWayBar home={live.ml.home} names={names} />
            <p className="mt-2 text-[12px] text-muted">
              Re-simulated {live.sims.toLocaleString()} times from innings {live.state.innings}: {live.state.runs}/{live.state.wkts} after {Math.floor(live.state.balls / 6)}.{live.state.balls % 6} overs
              {live.state.first_innings_runs ? `, chasing ${live.state.first_innings_runs + 1}` : ""}.
            </p>
          </div>
        </Card>
      )}
      <Card title="Win probability">
        <div className="space-y-2 px-4 py-3">
          <TwoWayBar home={ml} names={names} />
          <p className="text-[12px] text-muted">
            {sim.sims.toLocaleString()} ball-by-ball simulations · ±{pct(p.sigma["ml.home"])} uncertainty · ties {pct(sim.tie_rate)} (counted half each) · fair odds {(1 / ml).toFixed(2)} / {(1 / (1 - ml)).toFixed(2)}
          </p>
        </div>
      </Card>
      <Card title="First-innings total distribution">
        <div className="grid gap-4 px-4 py-3 md:grid-cols-2">
          {dist("home_batting_first", names.home)}
          {dist("away_batting_first", names.away)}
        </div>
      </Card>
      <Card title="About this prediction">
        <ul className="space-y-1.5 px-4 py-3 text-[12px] text-muted">
          <li>Each ball ends in 0, 1, 2, 3, 4, 6 or a wicket with probabilities by innings, phase (powerplay / middle / death) and wickets down, tilted for batting and bowling strength, venue and chase pressure. Source: {p.model.source}.</li>
          <li>Batting strength {names.home} ×{p.teams.home.batting}, {names.away} ×{p.teams.away.batting}; venue {p.conditioning.venue ?? m.venue ?? "unknown"} ×{p.conditioning.venue_factor}; batting order {p.conditioning.batting_first ? `${p.conditioning.batting_first === "home" ? names.home : names.away} bat first (toss)` : "unknown, so both orders are simulated"}.</li>
          {p.conditioning.toss_stats?.n ? <li>In the training data the toss winner chose to field {pct(p.conditioning.toss_stats.field_rate, 0)} of the time and won {pct(p.conditioning.toss_stats.toss_winner_won, 0)} of matches.</li> : null}
          {p.warnings.map((w: string) => <li key={w} className="text-warn">{w}</li>)}
          <li>Kick-off {kickoffTime(m.kickoff, Intl.DateTimeFormat().resolvedOptions().timeZone)}. Probabilities, not guarantees. Paper trading only.</li>
        </ul>
      </Card>
    </div>
  );
}

"use client";

import { api } from "@/lib/api";
import { timeAgo } from "@/lib/dates";
import type { MatchDetail, Prediction, Three } from "@/lib/types";
import { useFetch } from "@/lib/useFetch";
import { Card, Empty, TabSkeleton } from "./Card";
import { BasketballPrediction, CricketPrediction } from "./SportPredictions";
import { ValueSection } from "./ValueSection";

const pct = (p: number) => `${(p * 100).toFixed(1)}%`;
const fair = (p: number) => (p > 0.001 ? (1 / p).toFixed(2) : "–");
const Z90 = 1.645; // 90% band = p ± 1.645 sigma

/**
 * Model output for a match: 1X2 with bootstrap uncertainty, live win probability,
 * expected goals and scorelines, totals / BTTS / Asian handicap, and how the model
 * has performed in walk-forward backtests. Odds, EV and the bet score arrive in step 4.
 */
export function PredictionTab({ m, reloadKey }: { m: MatchDetail; reloadKey?: number }) {
  const { data, loading, error } = useFetch((sig) => api.prediction(m.id, sig), [m.id], {
    reloadKey,
    refreshMs: m.state === "live" ? 60_000 : undefined,
  });
  if (loading && !data) return <TabSkeleton />;
  if (error) return <Card title="Prediction"><Empty>Couldn’t load the prediction ({error}).</Empty></Card>;
  if (!data?.available || !data.prediction) {
    return <Card title="Prediction"><Empty>{data?.reason ?? "No prediction available."}</Empty></Card>;
  }
  const p = data.prediction;
  const names = { home: m.home.short_name ?? m.home.name, away: m.away.short_name ?? m.away.name };
  const raw = p as unknown as { sport?: string };
  if (raw.sport === "basketball" || raw.sport === "cricket") {
    return (
      <div className="space-y-3">
        {raw.sport === "basketball" ? (
          <BasketballPrediction p={p} live={data.live} names={names} />
        ) : (
          <CricketPrediction p={p} live={data.live} names={names} m={m} />
        )}
        {m.state === "pre" || data.odds?.candidates.length ? <ValueSection m={m} initial={data.odds} /> : null}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {data.live && (
        <Card title={<span className="flex items-center gap-2"><span className="h-2 w-2 animate-pulseDot rounded-full bg-live" />Live win probability · {Math.round(data.live.minute)}&apos;</span>}>
          <div className="px-4 py-3">
            <ThreeBar p={data.live["1x2"]} names={names} />
            <p className="mt-2 text-[12px] text-muted">
              Next goal: {names.home} {pct(data.live.next_goal.home)} · none {pct(data.live.next_goal.none)} · {names.away}{" "}
              {pct(data.live.next_goal.away)}. Uses the pre-match goal rates scaled to the time left
              {data.live.red_cards.home + data.live.red_cards.away > 0 ? ", adjusted for red cards" : ""}.
            </p>
          </div>
        </Card>
      )}

      <Card title={data.live ? "Pre-match prediction" : "Match outcome"}>
        <div className="space-y-3 px-4 py-3">
          <ThreeBar p={p["1x2"].blend} names={names} />
          <table className="w-full text-[12.5px]">
            <thead className="text-[11px] text-muted">
              <tr className="text-right">
                <th className="py-1 text-left font-semibold" />
                <th className="py-1 font-semibold">Probability</th>
                <th className="py-1 font-semibold">90% band</th>
                <th className="py-1 font-semibold">Fair odds</th>
              </tr>
            </thead>
            <tbody className="font-mono tabular-nums">
              {(["home", "draw", "away"] as const).map((k) => {
                const v = p["1x2"].blend[k];
                const sg = p.sigma[`1x2.${k}`] ?? 0;
                return (
                  <tr key={k} className="border-t border-line text-right">
                    <td className="py-1.5 text-left font-sans font-semibold">{k === "draw" ? "Draw" : `${names[k]} win`}</td>
                    <td className="py-1.5">{pct(v)}</td>
                    <td className="py-1.5 text-muted">{pct(Math.max(0, v - Z90 * sg))}–{pct(Math.min(1, v + Z90 * sg))}</td>
                    <td className="py-1.5">{fair(v)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <details className="text-[12px]">
            <summary className="cursor-pointer font-semibold text-accent">How the models agree</summary>
            <div className="mt-2 space-y-1.5">
              <ModelRow label={`Dixon-Coles (weight ${Math.round((p["1x2"].weights?.dc ?? p["1x2"].dc_weight) * 100)}%)`} p={p["1x2"].dixon_coles} />
              <ModelRow label={`Elo (weight ${Math.round((p["1x2"].weights?.elo ?? 1 - p["1x2"].dc_weight) * 100)}%)`} p={p["1x2"].elo} />
              {p["1x2"].lightgbm && (
                <ModelRow label={`LightGBM (weight ${Math.round((p["1x2"].weights?.lgbm ?? 0) * 100)}%)`} p={p["1x2"].lightgbm} />
              )}
              <ModelRow label={p["1x2"].calibrated ? "Ensemble (calibrated)" : "Ensemble"} p={p["1x2"].blend} bold />
              <p className="pt-1 text-muted">
                Elo {names.home} {p.teams.home.elo} vs {names.away} {p.teams.away.elo}. Dixon-Coles uses attack/defence strengths
                fitted on {p.trained_matches.toLocaleString()} matches with recent games weighted more.
              </p>
            </div>
          </details>
        </div>
      </Card>

      {m.state === "pre" || data.odds?.candidates.length ? <ValueSection m={m} initial={data.odds} /> : null}

      <div className="grid gap-3 md:grid-cols-2">
        <Card title="Expected goals & likely scores">
          <div className="px-4 py-3">
            <div className="mb-3 flex items-baseline justify-between font-mono">
              <span className="text-2xl font-extrabold">{p.expected_goals.home.toFixed(2)}</span>
              <span className="text-[11px] text-muted">expected goals</span>
              <span className="text-2xl font-extrabold">{p.expected_goals.away.toFixed(2)}</span>
            </div>
            <ScoreGrid grid={p.markets.grid} names={names} />
          </div>
        </Card>
        <Card title="Goals markets (Dixon-Coles)">
          <table className="w-full text-[12.5px]">
            <thead className="text-[11px] text-muted">
              <tr className="text-right">
                <th className="px-4 py-2 text-left font-semibold">Line</th>
                <th className="py-2 font-semibold">Over</th>
                <th className="py-2 font-semibold">Under</th>
                <th className="px-4 py-2 font-semibold">±σ</th>
              </tr>
            </thead>
            <tbody className="font-mono tabular-nums">
              {Object.entries(p.markets.totals).map(([line, t]) => (
                <tr key={line} className={`border-t border-line text-right ${line === "2.5" ? "bg-accent/5 font-semibold" : ""}`}>
                  <td className="px-4 py-1.5 text-left font-sans">{line} goals</td>
                  <td className="py-1.5">{pct(t.over)}</td>
                  <td className="py-1.5">{pct(t.under)}</td>
                  <td className="px-4 py-1.5 text-muted">{pct(p.sigma[`totals.${line}.over`] ?? 0)}</td>
                </tr>
              ))}
              <tr className="border-t border-line text-right">
                <td className="px-4 py-1.5 text-left font-sans">Both teams score</td>
                <td className="py-1.5" colSpan={2}>Yes {pct(p.markets.btts.yes)} · No {pct(p.markets.btts.no)}</td>
                <td className="px-4 py-1.5 text-muted">{pct(p.sigma["btts.yes"] ?? 0)}</td>
              </tr>
            </tbody>
          </table>
        </Card>
      </div>

      <Card title={`Asian handicap (${names.home})`}>
        <div className="overflow-x-auto">
          <table className="w-full text-[12.5px]">
            <thead className="text-[11px] text-muted">
              <tr className="text-right">
                <th className="px-4 py-2 text-left font-semibold">Line</th>
                <th className="py-2 font-semibold">Win</th>
                <th className="py-2 font-semibold">Half win</th>
                <th className="py-2 font-semibold">Push</th>
                <th className="py-2 font-semibold">Half loss</th>
                <th className="px-4 py-2 font-semibold">Loss</th>
              </tr>
            </thead>
            <tbody className="font-mono tabular-nums">
              {["-1.5", "-1", "-0.75", "-0.5", "-0.25", "+0", "+0.25", "+0.5", "+1"].filter((l) => p.markets.asian_handicap[l]).map((l) => {
                const h = p.markets.asian_handicap[l].home;
                const cell = (v: number) => (v > 0.0005 ? pct(v) : "–");
                return (
                  <tr key={l} className="border-t border-line text-right">
                    <td className="px-4 py-1.5 text-left font-sans font-semibold">{l}</td>
                    <td className="py-1.5">{cell(h.win)}</td>
                    <td className="py-1.5">{cell(h.half_win)}</td>
                    <td className="py-1.5">{cell(h.push)}</td>
                    <td className="py-1.5">{cell(h.half_lose)}</td>
                    <td className="px-4 py-1.5">{cell(h.lose)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p className="border-t border-line px-4 py-2 text-[11px] text-muted">
          From the Dixon-Coles score matrix (the headline 1X2 also blends in Elo, so the two can differ slightly). Quarter
          lines split the stake across the two neighbouring lines, which produces half wins and half losses.
        </p>
      </Card>

      <ModelFacts p={p} frozen={!!data.frozen_at_kickoff} />
    </div>
  );
}

function ThreeBar({ p, names }: { p: Three; names: { home: string; away: string } }) {
  const parts = [
    { k: "home", label: names.home, v: p.home, cls: "bg-accent text-accent-ink" },
    { k: "draw", label: "Draw", v: p.draw, cls: "bg-muted/45 text-ink" },
    { k: "away", label: names.away, v: p.away, cls: "bg-raised text-ink" },
  ];
  return (
    <div>
      <div className="flex h-9 overflow-hidden rounded-xl text-[12px] font-bold">
        {parts.map((x) => (
          <div key={x.k} className={`flex items-center justify-center ${x.cls}`} style={{ width: `${x.v * 100}%` }} title={`${x.label} ${pct(x.v)}`}>
            {x.v > 0.09 && <span className="font-mono">{Math.round(x.v * 100)}%</span>}
          </div>
        ))}
      </div>
      <div className="mt-1 flex justify-between text-[11px] text-muted">
        <span>{names.home}</span>
        <span>Draw</span>
        <span>{names.away}</span>
      </div>
    </div>
  );
}

function ModelRow({ label, p, bold }: { label: string; p: Three; bold?: boolean }) {
  return (
    <div className={`grid grid-cols-[1fr_repeat(3,3.5rem)] gap-2 font-mono tabular-nums ${bold ? "font-bold" : ""}`}>
      <span className="font-sans">{label}</span>
      <span className="text-right">{pct(p.home)}</span>
      <span className="text-right">{pct(p.draw)}</span>
      <span className="text-right">{pct(p.away)}</span>
    </div>
  );
}

/** 6x6 heatmap of exact scores (home goals down, away goals across). */
function ScoreGrid({ grid, names }: { grid: number[][]; names: { home: string; away: string } }) {
  const max = Math.max(...grid.flat());
  return (
    <div>
      <div className="mb-1 text-center text-[11px] text-muted">{names.away} goals →</div>
      <div className="grid grid-cols-[1.25rem_repeat(6,1fr)] gap-0.5 text-[10.5px]">
        <span />
        {grid[0].map((_, j) => <span key={j} className="text-center text-muted">{j}</span>)}
        {grid.map((row, i) => (
          <div key={i} className="contents">
            <span className="text-center text-muted">{i}</span>
            {row.map((v, j) => (
              <span
                key={j}
                className="grid h-7 place-items-center rounded font-mono tabular-nums"
                style={{ background: `rgb(var(--accent) / ${(0.06 + 0.8 * (v / max)).toFixed(2)})` }}
                title={`${i}-${j}: ${pct(v)}`}
              >
                {v >= 0.01 ? Math.round(v * 100) : ""}
              </span>
            ))}
          </div>
        ))}
      </div>
      <div className="mt-1 text-[11px] text-muted">↓ {names.home} goals · cells show % chance</div>
    </div>
  );
}

function ModelFacts({ p, frozen }: { p: Prediction; frozen: boolean }) {
  const bt = p.backtest;
  const xg =
    p.xg_source.understat_share > 0.5
      ? "Understat xG"
      : p.xg_source.shot_proxy
        ? `a shot-based xG proxy (${p.xg_source.shot_proxy[0].toFixed(2)} goals per shot on target)`
        : "goals";
  return (
    <Card title="About this prediction">
      <ul className="space-y-1.5 px-4 py-3 text-[12px] text-muted">
        <li>
          Model <span className="font-mono text-ink">{p.model_version}</span>, fitted {timeAgo(p.fitted_at)} on{" "}
          {p.trained_matches.toLocaleString()} matches. Strengths blend {Math.round(p.xg_source.xg_weight * 100)}% {xg} with actual goals.
          Uncertainty comes from {p.bootstrap_samples} bootstrap refits.
        </li>
        {bt && (
          <li>
            Walk-forward backtest over {bt.test_seasons.length} seasons ({bt.n.toLocaleString()} matches): RPS{" "}
            <span className="font-mono text-ink">{bt.blend.rps.toFixed(4)}</span>
            {bt.market && (
              <>
                {" "}vs the closing market&apos;s <span className="font-mono text-ink">{bt.market.rps.toFixed(4)}</span> (lower is better; the
                closing line is a very strong benchmark)
              </>
            )}
            .
          </li>
        )}
        {frozen && <li>This forecast was frozen at kick-off; it did not see the result.</li>}
        {p.absences &&
          Object.entries(p.absences).map(([side, a]) => (
            <li key={side}>
              Absences ({side}): {a.players.map((x) => x.player).join(", ")}. Expected goals {Math.round(a.attack_change * 100)}%, goals conceded +
              {Math.round(a.conceding_change * 100)}% (by their share of goal involvement and minutes).
            </li>
          ))}
        {p.warnings.map((w) => <li key={w} className="text-warn">{w}</li>)}
        <li>Probabilities, not guarantees. Paper trading only.</li>
      </ul>
    </Card>
  );
}

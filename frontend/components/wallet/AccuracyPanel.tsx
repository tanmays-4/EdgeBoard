import type { MoneyStats, TrackRecord } from "@/lib/types";
import { Card, Empty } from "../match/Card";
import { pct, signedPct } from "../picks/format";
import { CalibrationChart, TrendChart } from "./Charts";

const TIER_LABEL: Record<string, string> = { single: "Singles", safe: "Safe parlays", medium: "Medium parlays", risky: "Risky parlays", best: "Best Bet of the day", safest: "Safest Bet of the day", eligible: "Other eligible picks" };

/** Prediction accuracy panel (Wallet + Track Record): buckets, calibration, trends, CLV, breakdowns. */
export function AccuracyPanel({ tr }: { tr: TrackRecord }) {
  const a = tr.accuracy;
  return (
    <div className="space-y-3">
      <p className={`rounded-xl px-3 py-2 text-[12.5px] ${tr.small_sample ? "border border-warn/30 bg-warn/10" : "border border-line bg-surface"}`}>
        <span className="font-bold">{tr.settled.toLocaleString()} settled bets.</span> {tr.honesty_note ?? "Large enough sample for the numbers to start meaning something."}
      </p>
      <div className="grid gap-3 md:grid-cols-2">
        <Card title="Hit rate by predicted probability (singles)">
          {a.buckets.length === 0 ? (
            <Empty>No settled singles yet.</Empty>
          ) : (
            <ul className="space-y-2 px-4 py-3 text-[12.5px]">
              {a.buckets.map((b) => (
                <li key={b.bucket}>
                  <div className="mb-1 flex justify-between">
                    <span className="font-semibold">{b.bucket} <span className="font-normal text-muted">({b.n})</span></span>
                    <span className="font-mono">{pct(b.hit_rate)} <span className="text-muted">vs {pct(b.predicted)} predicted</span></span>
                  </div>
                  <div className="relative h-2 rounded-full bg-raised">
                    <div className="h-2 rounded-full bg-accent" style={{ width: `${b.hit_rate * 100}%` }} />
                    <div className="absolute top-[-3px] h-[14px] w-[2px] bg-ink" style={{ left: `${b.predicted * 100}%` }} title="predicted" />
                  </div>
                </li>
              ))}
              <li className="pt-1 text-[11px] text-muted">
                Brier {a.brier?.toFixed(4) ?? "–"} · log loss {a.log_loss?.toFixed(4) ?? "–"} on {a.n} won/lost legs.
              </li>
            </ul>
          )}
        </Card>
        <Card title="Calibration (predicted vs actual win rate)">
          {a.calibration.length === 0 ? <Empty>No settled singles yet.</Empty> : <div className="py-3"><CalibrationChart bins={a.calibration} /></div>}
        </Card>
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        <Card title="Brier score & log loss by week">
          <div className="px-3 py-3">
            <TrendChart labels={tr.weekly.map((w) => w.week)} fmt={(v) => v.toFixed(2)} series={[
              { name: "Brier", values: tr.weekly.map((w) => w.brier), color: "rgb(var(--accent))" },
              { name: "Log loss", values: tr.weekly.map((w) => w.log_loss), color: "rgb(var(--muted))", dashed: true },
            ]} />
          </div>
        </Card>
        <Card title="Closing line value by week">
          <div className="px-3 py-3">
            <TrendChart labels={tr.weekly.map((w) => w.week)} fmt={(v) => signedPct(v)} series={[
              { name: "Average CLV", values: tr.weekly.map((w) => w.avg_clv), color: "rgb(var(--good))" },
            ]} />
            <p className="mt-1 text-[11px] text-muted">
              Average CLV {tr.money.avg_clv != null ? signedPct(tr.money.avg_clv) : "–"} · beat the closing line on{" "}
              {tr.money.beat_close != null ? pct(tr.money.beat_close, 0) : "–"} of bets. Positive CLV is the best early sign of a real edge.
            </p>
          </div>
        </Card>
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        <Breakdown title="By tier" data={tr.by_tier} label={(k) => TIER_LABEL[k] ?? k} />
        <Breakdown title="By sport" data={tr.by_sport} label={(k) => k[0].toUpperCase() + k.slice(1)} />
        <Breakdown title="By market" data={tr.by_market} label={(k) => ({ "1x2": "Match result", totals: "Goals / totals", ah: "Asian handicap", btts: "Both teams score", parlay: "Parlays", ml: "Moneyline", spread: "Spread" } as Record<string, string>)[k] ?? k} />
        <Breakdown title="By league" data={tr.by_league} label={(k) => k} />
      </div>
    </div>
  );
}

function Breakdown({ title, data, label }: { title: string; data: Record<string, MoneyStats>; label: (k: string) => string }) {
  const rows = Object.entries(data);
  return (
    <Card title={title}>
      {rows.length === 0 ? (
        <Empty>Nothing settled yet.</Empty>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-[12.5px]">
            <thead className="text-[11px] text-muted">
              <tr className="text-right">
                <th className="px-4 py-2 text-left font-semibold" />
                <th className="px-2 py-2 font-semibold">Bets</th>
                <th className="px-2 py-2 font-semibold">Hit</th>
                <th className="px-2 py-2 font-semibold">P/L</th>
                <th className="px-2 py-2 font-semibold">ROI</th>
                <th className="px-4 py-2 font-semibold">CLV</th>
              </tr>
            </thead>
            <tbody className="font-mono tabular-nums">
              {rows.map(([k, m]) => (
                <tr key={k} className="border-t border-line text-right">
                  <td className="max-w-[180px] truncate px-4 py-1.5 text-left font-sans font-semibold">{label(k)}</td>
                  <td className="px-2 py-1.5">{m.n}</td>
                  <td className="px-2 py-1.5">{m.hit_rate != null ? pct(m.hit_rate, 0) : "–"}</td>
                  <td className={`px-2 py-1.5 ${(m.pl ?? 0) >= 0 ? "text-ink" : "text-muted"}`}>{m.pl != null ? `${m.pl >= 0 ? "+" : ""}${m.pl.toFixed(2)}` : "–"}</td>
                  <td className="px-2 py-1.5">{m.roi != null ? signedPct(m.roi) : "–"}</td>
                  <td className="px-4 py-1.5">{m.avg_clv != null ? signedPct(m.avg_clv) : "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

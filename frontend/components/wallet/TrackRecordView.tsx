"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/useFetch";
import { usePicksSocket } from "@/lib/usePicksSocket";
import { Card, Empty, TabSkeleton } from "../match/Card";
import { pct, signedPct } from "../picks/format";
import { AccuracyPanel } from "./AccuracyPanel";

/** Track record of the paper ledger: ROI, hit rate, Brier, calibration, CLV over time, per tier and sport. */
export function TrackRecordView() {
  const tick = usePicksSocket();
  const [scope, setScope] = useState("all");
  const [sport, setSport] = useState("");
  const [tier, setTier] = useState("");
  const { data, error, loading } = useFetch((sig) => api.trackRecord({ scope, sport: sport || undefined, tier: tier || undefined }, sig),
    [scope, sport, tier], { reloadKey: tick });
  const m = data?.money;
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-extrabold tracking-tight">Track record</h1>
        <p className="text-[12px] text-muted">
          {scope === "picks"
            ? "Every eligible pick, logged at kick-off with the odds and time it had and settled at a flat 1 unit, whether or not the agent staked it."
            : "Every paper bet the agent placed, settled at the odds taken. The honest scoreboard for the models."}
        </p>
      </div>
      <div className="flex flex-wrap gap-2 text-[12px]">
        {([["all", "All wallets"], ["current", "Current wallet"], ["picks", "Every pick (1 unit)"]] as const).map(([v, t]) => (
          <button key={v} type="button" onClick={() => { setScope(v); setTier(""); }} aria-pressed={scope === v}
            className={`rounded-full border px-3 py-1 font-semibold ${scope === v ? "border-accent bg-accent text-accent-ink" : "border-line text-muted"}`}>{t}</button>
        ))}
        <select value={sport} onChange={(e) => setSport(e.target.value)} className="rounded-full border border-line bg-surface px-2 py-1">
          <option value="">All sports</option><option value="football">Football</option><option value="basketball">Basketball</option><option value="cricket">Cricket</option>
        </select>
        <select value={tier} onChange={(e) => setTier(e.target.value)} className="rounded-full border border-line bg-surface px-2 py-1">
          {scope === "picks" ? (
            <><option value="">All picks</option><option value="best">Best Bet of the day</option><option value="safest">Safest Bet of the day</option><option value="eligible">Other eligible picks</option></>
          ) : (
            <><option value="">Singles and parlays</option><option value="single">Singles</option><option value="safe">Safe parlays</option><option value="medium">Medium parlays</option><option value="risky">Risky parlays</option></>
          )}
        </select>
      </div>
      {loading && !data ? <TabSkeleton /> : error || !data ? <Card title="Track record"><Empty>Couldn’t load ({error}).</Empty></Card> : (
        <>
          <div className="grid grid-cols-2 gap-2 md:grid-cols-3 lg:grid-cols-6">
            {[[scope === "picks" ? "Settled picks" : "Settled bets", String(data.settled)], ["P/L", m?.pl != null ? `${m.pl >= 0 ? "+" : ""}P${m.pl.toFixed(2)}` : "–"],
              ["ROI", m?.roi != null ? signedPct(m.roi) : "–"], ["Hit rate", m?.hit_rate != null ? pct(m.hit_rate, 0) : "–"],
              ["Brier", data.accuracy.brier?.toFixed(4) ?? "–"], ["Avg CLV", m?.avg_clv != null ? signedPct(m.avg_clv) : "–"]].map(([k, v]) => (
              <div key={k} className="rounded-2xl border border-line bg-surface px-3 py-2.5">
                <div className="text-[11px] font-semibold text-muted">{k}</div>
                <div className="font-mono text-[18px] font-extrabold tabular-nums">{v}</div>
              </div>
            ))}
          </div>
          <AccuracyPanel tr={data} />
        </>
      )}
    </div>
  );
}

"use client";

import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api";
import { kickoffLong, timeAgo, viewerTz } from "@/lib/dates";
import type { Parlay } from "@/lib/types";
import { useFetch } from "@/lib/useFetch";
import { usePicksSocket } from "@/lib/usePicksSocket";
import { Card, Empty, TabSkeleton } from "../match/Card";
import { pct, signedPct } from "../picks/format";

const TIERS: { tier: Parlay["tier"]; title: string; rule: string; tone: string }[] = [
  { tier: "safe", title: "Safe", rule: "2-3 legs · each score ≥ 75 and p ≥ 70% · combined p ≥ 40%", tone: "border-good/40" },
  { tier: "medium", title: "Medium", rule: "3-4 legs · each score ≥ 60 and p ≥ 50% · combined p ≥ 15%", tone: "border-accent/40" },
  { tier: "risky", title: "Risky", rule: "4-6 legs · each score ≥ 50 with a positive conservative edge", tone: "border-live/40" },
];

/** Weekend parlays (built Friday 18:00 IST): legs, combined probability / odds / EV, variance warning. */
export function ParlaysView() {
  const tick = usePicksSocket();
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const tz = viewerTz();
  const { data, loading, error } = useFetch((sig) => api.parlays("football", sig), [], { reloadKey: tick + reload });
  const build = async () => {
    setBusy(true);
    try {
      await api.buildParlays("football");
    } finally {
      setBusy(false);
      setReload((n) => n + 1);
    }
  };
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-xl font-extrabold tracking-tight">Weekend parlays</h1>
          <p className="text-[12px] text-muted">Built automatically every Friday at 18:00 IST from the scored bets, one leg per match.</p>
        </div>
        <button type="button" onClick={build} disabled={busy} className="rounded-full border border-line px-3 py-1.5 text-[12.5px] font-semibold text-muted hover:text-ink disabled:opacity-50">
          {busy ? "Building…" : "Rebuild now"}
        </button>
      </div>
      {data?.warning && <p className="rounded-xl border border-warn/40 bg-warn/10 px-3 py-2 text-[12.5px]"><span className="font-bold">High variance.</span> {data.warning}</p>}
      {data?.is_demo && <p className="rounded-xl border border-accent/30 bg-accent/10 px-3 py-2 text-[12.5px]"><span className="font-bold">Demo data.</span> Fictional teams and bookmakers.</p>}
      {loading && !data ? <TabSkeleton /> : error ? <Card title="Parlays"><Empty>Couldn’t load ({error}).</Empty></Card> : (
        <div className="grid gap-3 lg:grid-cols-3">
          {TIERS.map((t) => {
            const p = data?.parlays.find((x) => x.tier === t.tier);
            return (
              <section key={t.tier} className={`rounded-2xl border bg-surface ${t.tone}`}>
                <div className="border-b border-line px-4 py-3">
                  <h2 className="text-[15px] font-extrabold">{t.title}</h2>
                  <p className="text-[11px] text-muted">{t.rule}</p>
                </div>
                {!p ? (
                  <Empty>No combination meets the {t.title.toLowerCase()} rules for this weekend.</Empty>
                ) : (
                  <>
                    <ol className="divide-y divide-line">
                      {p.legs.map((lg) => (
                        <li key={`${lg.match_id}-${lg.label}`} className="px-4 py-2.5 text-[12.5px]">
                          <Link href={`/match/${lg.match_id}?tab=prediction`} className="font-semibold hover:text-accent">{lg.label}</Link>
                          <div className="text-[11px] text-muted">{lg.home} v {lg.away} · {kickoffLong(lg.kickoff, tz)}</div>
                          <div className="mt-0.5 font-mono text-[11.5px]">@ {lg.odds.toFixed(2)} · p {pct(lg.p)} · score {lg.score.toFixed(0)}</div>
                        </li>
                      ))}
                    </ol>
                    <dl className="grid grid-cols-3 gap-2 border-t border-line px-4 py-3 text-center text-[11px]">
                      {[["Combined p", pct(p.combined_p)], ["Odds", p.combined_odds.toFixed(2)], ["EV", signedPct(p.combined_ev)]].map(([k, v]) => (
                        <div key={k} className="rounded-lg bg-raised px-1 py-1.5"><dt className="text-muted">{k}</dt><dd className="font-mono text-[14px] font-bold">{v}</dd></div>
                      ))}
                    </dl>
                    <p className="px-4 pb-3 text-[11px] text-muted">
                      Conservative EV {signedPct(p.combined_ev_low)} · built {timeAgo(p.built_at)}{p.placed_bet_id ? " · placed by the agent" : ""}
                    </p>
                  </>
                )}
              </section>
            );
          })}
        </div>
      )}
    </div>
  );
}

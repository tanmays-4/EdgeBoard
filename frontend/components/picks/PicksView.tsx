"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useMemo, useState } from "react";
import { api } from "@/lib/api";
import { kickoffTime, localDay, viewerTz } from "@/lib/dates";
import type { Candidate, Sport } from "@/lib/types";
import { useFetch } from "@/lib/useFetch";
import { DateStrip } from "../DateStrip";
import { Card, Empty, TabSkeleton } from "../match/Card";
import { SportSwitcher } from "../SportSwitcher";
import { MARKET_LABEL, pct, scoreTone, signedPct } from "./format";
import { PickCard } from "./PickCard";

type SortKey = "score" | "ev_low" | "p" | "odds" | "kickoff";
const SPORTS: Sport[] = ["football", "basketball", "cricket"];

/** Picks: Safest Bet (highest probability), Best Bet (highest score) and every eligible bet, sortable. */
export function PicksView() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const tz = useMemo(viewerTz, []);
  const today = useMemo(() => localDay(new Date(), tz), [tz]);
  const sp = params.get("sport") as Sport | null;
  const sport: Sport = sp && SPORTS.includes(sp) ? sp : "football";
  const date = params.get("date") ?? today;
  const [sort, setSort] = useState<SortKey>("score");
  const [market, setMarket] = useState<Candidate["market"] | null>(null);
  const [lastSport, setLastSport] = useState(sport);
  if (lastSport !== sport) {
    setLastSport(sport);
    setMarket(null);
  }
  const [minScore, setMinScore] = useState(0);

  const { data, loading, error } = useFetch((sig) => api.picks(sport, date, tz, sig), [sport, date, tz], { refreshMs: 60_000 });

  const setQuery = (next: { sport?: Sport; date?: string }) => {
    const q = new URLSearchParams(params.toString());
    if (next.sport) q.set("sport", next.sport);
    if (next.date) q.set("date", next.date);
    const s = q.toString();
    router.replace(s ? `${pathname}?${s}` : pathname, { scroll: false });
  };

  const rows = useMemo(() => {
    const list = (data?.bets ?? []).filter((b) => (!market || b.market === market) && b.score >= minScore);
    const val = (b: Candidate) => (sort === "kickoff" ? -new Date(b.match?.kickoff ?? 0).getTime() : b[sort]);
    return [...list].sort((a, b) => (val(b) as number) - (val(a) as number));
  }, [data, market, minScore, sort]);

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-extrabold tracking-tight">Picks</h1>
        <p className="text-[12px] text-muted">
          Bets whose conservative edge is positive (EV at p − σ &gt; 0), scored 0–100. Paper trading only: nothing here is placed with a bookmaker.
        </p>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <SportSwitcher value={sport} onChange={(s) => setQuery({ sport: s })} />
      </div>
      <DateStrip today={today} value={date} onChange={(d) => setQuery({ date: d })} />
      {data?.is_demo && (
        <div className="rounded-xl border border-accent/30 bg-accent/10 px-3 py-2 text-[12.5px]">
          <span className="font-bold">Demo data.</span> Fictional teams and bookmakers; prices are simulated so the scoring can be explored without API keys.
        </div>
      )}
      {loading && !data ? (
        <TabSkeleton />
      ) : error ? (
        <Card title="Picks"><Empty>Couldn’t load picks ({error}).</Empty></Card>
      ) : (
        <>
          <div className="grid gap-3 md:grid-cols-2">
            <PickCard title="Safest Bet of the day" hint="highest probability" c={data?.safest ?? null} tz={tz} />
            <PickCard title="Best Bet of the day" hint="highest score" c={data?.best ?? null} tz={tz} />
          </div>
          <Card
            title={
              <span className="flex flex-wrap items-center justify-between gap-2">
                <span>All qualifying bets <span className="font-normal text-muted">({rows.length})</span></span>
                <span className="flex flex-wrap items-center gap-1.5 text-[11px] font-semibold">
                  {(sport === "football" ? (["1x2", "totals", "ah", "btts"] as const) : sport === "basketball" ? (["ml", "spread", "totals"] as const) : (["ml"] as const)).map((m) => (
                    <button
                      key={m}
                      type="button"
                      onClick={() => setMarket(market === m ? null : m)}
                      aria-pressed={market === m}
                      className={`rounded-full border px-2 py-0.5 ${market === m ? "border-accent bg-accent text-accent-ink" : "border-line text-muted"}`}
                    >
                      {MARKET_LABEL[m]}
                    </button>
                  ))}
                  <label className="ml-1 flex items-center gap-1 text-muted">
                    min score
                    <input type="range" min={0} max={90} step={5} value={minScore} onChange={(e) => setMinScore(Number(e.target.value))} className="w-20 accent-[rgb(var(--accent))]" />
                    <span className="w-5 font-mono">{minScore}</span>
                  </label>
                </span>
              </span>
            }
          >
            {rows.length === 0 ? (
              <Empty>No bets pass the gate{market || minScore ? " with these filters" : " for this day"}.</Empty>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-[12.5px]">
                  <thead className="text-[11px] text-muted">
                    <tr className="text-right">
                      <th className="px-3 py-2 text-left font-semibold">Bet</th>
                      <Th k="kickoff" sort={sort} setSort={setSort} left>Kick-off</Th>
                      <Th k="odds" sort={sort} setSort={setSort}>Odds</Th>
                      <Th k="p" sort={sort} setSort={setSort}>p</Th>
                      <th className="hidden px-2 py-2 font-semibold sm:table-cell">Fair</th>
                      <Th k="ev_low" sort={sort} setSort={setSort}>EV low</Th>
                      <th className="hidden px-2 py-2 font-semibold md:table-cell">Stake</th>
                      <Th k="score" sort={sort} setSort={setSort}>Score</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((b) => (
                      <tr key={b.id} className="border-t border-line text-right align-top">
                        <td className="max-w-[260px] px-3 py-2 text-left">
                          <Link href={`/match/${b.match_id}?tab=prediction`} className="font-semibold hover:text-accent">{b.label}</Link>
                          <div className="truncate text-[11px] text-muted">{b.match?.home} v {b.match?.away} · {b.bookmaker}</div>
                        </td>
                        <td className="whitespace-nowrap px-2 py-2 text-left font-mono">{b.match && kickoffTime(b.match.kickoff, tz)}</td>
                        <td className="px-2 py-2 font-mono font-semibold">{b.odds.toFixed(2)}</td>
                        <td className="px-2 py-2 font-mono">{pct(b.p)}<div className="text-[10px] text-muted">±{pct(b.sigma)}</div></td>
                        <td className="hidden px-2 py-2 font-mono text-muted sm:table-cell">{b.fair_odds?.toFixed(2)}</td>
                        <td className="px-2 py-2 font-mono text-good">{signedPct(b.ev_low)}</td>
                        <td className="hidden px-2 py-2 font-mono md:table-cell">{pct(b.kelly_low)}</td>
                        <td className="px-3 py-2"><span className={`rounded px-1.5 py-0.5 font-mono font-bold ${scoreTone(b.score)}`}>{b.score.toFixed(0)}</span></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          <p className="text-[11px] leading-relaxed text-muted">
            Score = 45 × edge (EV at p − σ, capped at 10%) + 25 × backtested calibration near p + 15 × data quality (lineups, news, history, xG) + 15 × market
            quality (books, agreement, sharp book). Stake is a quarter-Kelly share of bankroll on the conservative probability. Probabilities, not guarantees.
          </p>
        </>
      )}
    </div>
  );
}

function Th({ k, sort, setSort, children, left }: { k: SortKey; sort: SortKey; setSort: (k: SortKey) => void; children: React.ReactNode; left?: boolean }) {
  const active = sort === k;
  return (
    <th className={`px-2 py-2 font-semibold ${left ? "text-left" : ""}`}>
      <button type="button" onClick={() => setSort(k)} className={active ? "text-ink" : "hover:text-ink"} aria-pressed={active}>
        {children}
        {active ? " ↓" : ""}
      </button>
    </th>
  );
}

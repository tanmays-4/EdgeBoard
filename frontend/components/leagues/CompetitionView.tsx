"use client";

/* eslint-disable @next/next/no-img-element */
import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api";
import { viewerTz } from "@/lib/dates";
import type { Match, StandingRow } from "@/lib/types";
import { useFetch } from "@/lib/useFetch";
import { Card, Empty, TabSkeleton } from "../match/Card";
import { MatchRow } from "../MatchRow";

/** A competition: table, upcoming fixtures and recent results. */
export function CompetitionView({ id }: { id: string }) {
  const { data, loading, error } = useFetch((sig) => api.competition(id, sig), [id]);
  const [tab, setTab] = useState<"table" | "fixtures" | "results">("table");
  const tz = viewerTz();
  if (loading && !data) return <TabSkeleton />;
  if (error || !data) return <Card title="League"><Empty>Couldn’t load ({error}).</Empty></Card>;
  const c = data.competition;
  return (
    <div className="space-y-4">
      <Link href="/leagues" className="text-[13px] font-semibold text-accent">← Leagues</Link>
      <div className="flex items-center gap-3">
        {c.logo_url ? <img src={c.logo_url} alt="" className="h-10 w-10 object-contain" /> : <span className="h-10 w-10 rounded-xl bg-accent/20" />}
        <div>
          <h1 className="text-xl font-extrabold tracking-tight">{c.name}</h1>
          <p className="text-[12px] text-muted">{c.country ?? "International"}{data.season ? ` · ${data.season}` : ""}</p>
        </div>
      </div>
      <div className="flex gap-1 border-b border-line">
        {(["table", "fixtures", "results"] as const).map((t) => (
          <button key={t} type="button" onClick={() => setTab(t)} aria-selected={tab === t} role="tab"
            className={`relative px-3 py-2.5 text-[13px] font-semibold capitalize ${tab === t ? "text-ink" : "text-muted"}`}>
            {t}
            {tab === t && <span className="absolute inset-x-2 bottom-0 h-[3px] rounded-t-full bg-accent" />}
          </button>
        ))}
      </div>
      {tab === "table" ? (
        data.table.length ? data.table.map((g) => <Standings key={g.name} name={g.name} rows={g.rows} sport={data.sport} />)
          : <Card title="Table"><Empty>{data.table_note ?? "No table for this competition."}</Empty></Card>
      ) : (
        <MatchList matches={tab === "fixtures" ? data.fixtures : data.results} tz={tz} empty={tab === "fixtures" ? "No upcoming fixtures stored." : "No results stored yet."} />
      )}
    </div>
  );
}

function MatchList({ matches, tz, empty }: { matches: Match[]; tz: string; empty: string }) {
  if (!matches.length) return <Card title="Matches"><Empty>{empty}</Empty></Card>;
  const byDay = new Map<string, Match[]>();
  for (const m of matches) {
    const d = new Date(m.kickoff).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: tz });
    byDay.set(d, [...(byDay.get(d) ?? []), m]);
  }
  return (
    <div className="space-y-3">
      {[...byDay.entries()].map(([day, ms]) => (
        <section key={day} className="overflow-hidden rounded-2xl border border-line bg-surface">
          <h3 className="border-b border-line px-3 py-2 text-[12px] font-bold text-muted">{day}</h3>
          <div className="divide-y divide-line">{ms.map((m) => <MatchRow key={m.id} m={m} tz={tz} />)}</div>
        </section>
      ))}
    </div>
  );
}

function Standings({ name, rows, sport }: { name: string; rows: StandingRow[]; sport: string }) {
  const bball = sport === "basketball";
  return (
    <Card title={name}>
      <div className="overflow-x-auto">
        <table className="w-full text-[13px]">
          <thead className="text-[11px] text-muted">
            <tr className="text-right">
              <th className="w-8 py-2 pl-3 text-left font-semibold">#</th>
              <th className="py-2 text-left font-semibold">Team</th>
              <th className="px-1.5 py-2 font-semibold">P</th>
              <th className="px-1.5 py-2 font-semibold">W</th>
              {!bball && <th className="px-1.5 py-2 font-semibold">D</th>}
              <th className="px-1.5 py-2 font-semibold">L</th>
              <th className="px-1.5 py-2 font-semibold">{bball ? "Diff" : "GD"}</th>
              <th className="px-3 py-2 font-semibold">{bball ? "Win%" : "Pts"}</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {rows.map((r) => {
              const diff = (r.goals_for ?? 0) - (r.goals_against ?? 0);
              return (
                <tr key={r.team_provider_id} className="border-t border-line text-right">
                  <td className="py-2 pl-3 text-left">{r.rank}</td>
                  <td className="max-w-[200px] truncate py-2 text-left font-semibold">{r.team}</td>
                  <td className="px-1.5 py-2">{r.played ?? "–"}</td>
                  <td className="px-1.5 py-2">{r.win ?? "–"}</td>
                  {!bball && <td className="px-1.5 py-2">{r.draw ?? "–"}</td>}
                  <td className="px-1.5 py-2">{r.lose ?? "–"}</td>
                  <td className="px-1.5 py-2">{diff > 0 ? `+${diff}` : diff}</td>
                  <td className="px-3 py-2 font-bold">{bball ? (r.played ? (((r.win ?? 0) / r.played) * 100).toFixed(0) : "–") : r.points ?? "–"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

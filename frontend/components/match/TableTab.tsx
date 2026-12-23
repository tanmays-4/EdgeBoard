"use client";

/* eslint-disable @next/next/no-img-element */
import { api } from "@/lib/api";
import type { MatchDetail, StandingRow } from "@/lib/types";
import { useFetch } from "@/lib/useFetch";
import { Card, Empty, TabSkeleton } from "./Card";

function Form({ form }: { form: string | null }) {
  if (!form) return null;
  const color: Record<string, string> = { W: "bg-ink text-bg", D: "bg-raised text-ink", L: "border border-line text-muted" };
  return (
    <span className="inline-flex gap-0.5">
      {form.slice(-5).split("").map((c, i) => (
        <span key={i} className={`grid h-4 w-4 place-items-center rounded-[4px] text-[9px] font-bold ${color[c] ?? "bg-raised"}`}>
          {c}
        </span>
      ))}
    </span>
  );
}

/** League table with both teams highlighted. Football: P W D L GD Pts; basketball: P W L Win% Diff. */
export function TableTab({ m }: { m: MatchDetail }) {
  const { data, loading, error } = useFetch((sig) => api.table(m.id, sig), [m.id]);
  if (loading) return <TabSkeleton />;
  if (error || !data?.available || !data.groups.length) return <Card title="Table"><Empty>No table for this competition.</Empty></Card>;
  const hi = new Set([data.home_provider_id, data.away_provider_id]);
  const bball = data.format === "basketball";
  const zone = (r: StandingRow) =>
    !r.description ? "" : /relegat/i.test(r.description) ? "bg-muted/60" : /qualif|promot|champions|playoff/i.test(r.description) ? "bg-ink" : "bg-muted";
  return (
    <div className="space-y-3">
      {data.groups.map((g) => (
        <Card key={g.name} title={g.name}>
          <div className="overflow-x-auto">
            <table className="w-full text-[13px]">
              <thead className="text-[11px] text-muted">
                <tr className="text-right">
                  <th className="w-8 py-2 pl-3 text-left font-semibold">#</th>
                  <th className="py-2 text-left font-semibold">Team</th>
                  <th className="px-1.5 py-2 font-semibold">P</th>
                  <th className="px-1.5 py-2 font-semibold">W</th>
                  {!bball && <th className="hidden px-1.5 py-2 font-semibold sm:table-cell">D</th>}
                  <th className={`px-1.5 py-2 font-semibold ${bball ? "" : "hidden sm:table-cell"}`}>L</th>
                  <th className="px-1.5 py-2 font-semibold">{bball ? "Diff" : "GD"}</th>
                  <th className="px-1.5 py-2 font-semibold">{bball ? "Win%" : "Pts"}</th>
                  <th className="hidden py-2 pl-2 pr-3 text-left font-semibold md:table-cell">Form</th>
                </tr>
              </thead>
              <tbody className="tabular-nums">
                {g.rows.map((r) => {
                  const diff = (r.goals_for ?? 0) - (r.goals_against ?? 0);
                  const pct = r.played ? ((r.win ?? 0) / r.played) * 100 : 0;
                  return (
                    <tr key={r.team_provider_id} className={`border-t border-line text-right ${hi.has(r.team_provider_id) ? "bg-accent/10 font-semibold" : ""}`}>
                      <td className="relative py-2 pl-3 text-left">
                        <span className={`absolute left-0 top-1 bottom-1 w-[3px] rounded-r ${zone(r)}`} title={r.description ?? ""} />
                        {r.rank}
                      </td>
                      <td className="max-w-[160px] py-2 text-left">
                        <span className="flex items-center gap-2">
                          {r.logo_url && <img src={r.logo_url} alt="" className="h-4 w-4 object-contain" />}
                          <span className="truncate">{r.team}</span>
                        </span>
                      </td>
                      <td className="px-1.5 py-2">{r.played ?? "–"}</td>
                      <td className="px-1.5 py-2">{r.win ?? "–"}</td>
                      {!bball && <td className="hidden px-1.5 py-2 sm:table-cell">{r.draw ?? "–"}</td>}
                      <td className={`px-1.5 py-2 ${bball ? "" : "hidden sm:table-cell"}`}>{r.lose ?? "–"}</td>
                      <td className="px-1.5 py-2">{diff > 0 ? `+${diff}` : diff}</td>
                      <td className="px-1.5 py-2 font-bold">{bball ? pct.toFixed(0) : r.points ?? "–"}</td>
                      <td className="hidden py-2 pl-2 pr-3 text-left md:table-cell"><Form form={r.form} /></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
      ))}
    </div>
  );
}

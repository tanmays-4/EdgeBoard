"use client";

import Link from "next/link";
import { api } from "@/lib/api";
import { viewerTz } from "@/lib/dates";
import { useFetch } from "@/lib/useFetch";
import { Card, Empty, TabSkeleton } from "../match/Card";
import { MatchRow } from "../MatchRow";
import { TeamBadge } from "../TeamBadge";

const FORM: Record<string, string> = { W: "bg-ink text-bg", D: "bg-raised text-ink", L: "border border-line text-muted" };

/** A team: form strip, record, model ratings, recent results and upcoming fixtures. */
export function TeamView({ id }: { id: string }) {
  const { data, loading, error } = useFetch((sig) => api.team(id, sig), [id]);
  const tz = viewerTz();
  if (loading && !data) return <TabSkeleton />;
  if (error || !data) return <Card title="Team"><Empty>Couldn’t load ({error}).</Empty></Card>;
  const r = data.ratings;
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <TeamBadge name={data.team.name} logo={data.team.logo_url} size={48} />
        <div className="min-w-0">
          <h1 className="truncate text-xl font-extrabold tracking-tight">{data.team.name}</h1>
          <p className="text-[12px] text-muted">
            {data.competitions.map((c, i) => (
              <span key={c.id}>{i > 0 && " · "}<Link href={`/leagues/${c.id}`} className="hover:text-accent">{c.name}</Link></span>
            ))}
          </p>
        </div>
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        <Card title="Form (latest first)">
          <div className="px-4 py-3">
            {data.form ? (
              <div className="flex gap-1">
                {data.form.split("").map((c, i) => <span key={i} className={`grid h-7 w-7 place-items-center rounded-md text-[12px] font-bold ${FORM[c]}`}>{c}</span>)}
              </div>
            ) : <p className="text-[13px] text-muted">No finished matches stored yet.</p>}
            <p className="mt-2 text-[12px] text-muted">Last {data.form.length}: {data.record.W} W · {data.record.D} D · {data.record.L} L</p>
          </div>
        </Card>
        <Card title="Model ratings">
          {r ? (
            <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5 px-4 py-3 text-[13px]">
              {Object.entries(r).filter(([k, v]) => !["note", "model"].includes(k) && v != null).map(([k, v]) => (
                <div key={k} className="contents">
                  <dt className="capitalize text-muted">{k.replace("_", " ")}</dt>
                  <dd className="font-mono font-semibold">{typeof v === "number" ? (Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(3)) : String(v)}</dd>
                </div>
              ))}
              <p className="col-span-2 pt-1 text-[11px] text-muted">{r.note} ({r.model})</p>
            </dl>
          ) : <Empty>This team’s league has no fitted model.</Empty>}
        </Card>
      </div>
      <Card title="Upcoming">
        {data.fixtures.length ? <div className="divide-y divide-line">{data.fixtures.map((m) => <MatchRow key={m.id} m={m} tz={tz} showCompetition />)}</div> : <Empty>No upcoming fixtures stored.</Empty>}
      </Card>
      <Card title="Recent results">
        {data.results.length ? <div className="divide-y divide-line">{data.results.map((m) => <MatchRow key={m.id} m={m} tz={tz} showCompetition />)}</div> : <Empty>No results stored yet.</Empty>}
      </Card>
    </div>
  );
}

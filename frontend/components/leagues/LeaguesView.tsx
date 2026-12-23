"use client";

/* eslint-disable @next/next/no-img-element */
import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api";
import type { Sport } from "@/lib/types";
import { useFetch } from "@/lib/useFetch";
import { Card, Empty, TabSkeleton } from "../match/Card";
import { SportSwitcher } from "../SportSwitcher";

/** All competitions with stored matches, by sport. */
export function LeaguesView() {
  const [sport, setSport] = useState<Sport>("football");
  const { data, loading } = useFetch((sig) => api.competitions(sport, sig), [sport]);
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-extrabold tracking-tight">Leagues</h1>
      <SportSwitcher value={sport} onChange={setSport} />
      {loading && !data ? <TabSkeleton /> : !data?.competitions.length ? (
        <Card title="Leagues"><Empty>No competitions stored yet for {sport}.</Empty></Card>
      ) : (
        <div className="grid gap-2 sm:grid-cols-2">
          {data.competitions.map((c) => (
            <Link key={c.id} href={`/leagues/${c.id}`} className="flex items-center gap-3 rounded-2xl border border-line bg-surface px-4 py-3 hover:border-accent/50">
              {c.logo_url ? <img src={c.logo_url} alt="" className="h-7 w-7 object-contain" /> : <span className="h-7 w-7 rounded-lg bg-accent/20" />}
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[14px] font-bold">{c.name}</span>
                <span className="block truncate text-[11.5px] text-muted">{c.country ?? "International"} · {c.matches} matches</span>
              </span>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}

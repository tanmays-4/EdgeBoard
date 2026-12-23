"use client";

/* eslint-disable @next/next/no-img-element */
import { useState } from "react";
import type { Competition, Match } from "@/lib/types";
import { MatchRow } from "./MatchRow";

/** Collapsible block of matches for one competition. */
export function CompetitionCard({
  competition,
  matches,
  tz,
  flashed,
}: {
  competition: Competition;
  matches: Match[];
  tz: string;
  flashed: Record<number, number>;
}) {
  const [open, setOpen] = useState(true);
  return (
    <section className="overflow-hidden rounded-2xl border border-line bg-surface">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center gap-2.5 px-3 py-2.5 text-left"
      >
        {competition.logo_url ? (
          <img src={competition.logo_url} alt="" width={18} height={18} className="h-[18px] w-[18px] object-contain" />
        ) : (
          <span className="h-[18px] w-[18px] rounded-md bg-accent/20" />
        )}
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-bold">{competition.name}</span>
          {competition.country && <span className="block truncate text-[11px] text-muted">{competition.country}</span>}
        </span>
        <span className="text-[11px] font-semibold text-muted">{matches.length}</span>
        <svg width="14" height="14" viewBox="0 0 24 24" className={`text-muted transition ${open ? "rotate-180" : ""}`} fill="none" stroke="currentColor" strokeWidth="2.5">
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>
      {open && (
        <div className="divide-y divide-line border-t border-line">
          {matches.map((m) => (
            <MatchRow key={`${m.id}-${flashed[m.id] ?? 0}`} m={m} tz={tz} flash={!!flashed[m.id]} />
          ))}
        </div>
      )}
    </section>
  );
}

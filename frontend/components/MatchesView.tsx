"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { localDay, viewerTz } from "@/lib/dates";
import type { Competition, Match, Sport } from "@/lib/types";
import { useLiveSocket } from "@/lib/useLiveSocket";
import { CompetitionCard } from "./CompetitionCard";
import { DateStrip } from "./DateStrip";
import { MatchRow } from "./MatchRow";
import { SportSwitcher } from "./SportSwitcher";

const SPORTS: Sport[] = ["football", "basketball", "cricket"];
const FALLBACK_POLL_MS = 30_000;
const REFRESH_MS = 5 * 60_000;

type Meta = { provider: string; isDemo: boolean };

/** Home page: date strip + sport switcher, live matches pinned, the rest grouped by competition. */
export function MatchesView() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const tz = useMemo(viewerTz, []);
  const today = useMemo(() => localDay(new Date(), tz), [tz]);

  const sportParam = params.get("sport") as Sport | null;
  const sport: Sport = sportParam && SPORTS.includes(sportParam) ? sportParam : "football";
  const date = params.get("date") ?? today;

  const [matches, setMatches] = useState<Record<number, Match>>({});
  const [meta, setMeta] = useState<Meta | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [flashed, setFlashed] = useState<Record<number, number>>({});
  const [reloadKey, setReloadKey] = useState(0);

  const setQuery = (next: { sport?: Sport; date?: string }) => {
    const q = new URLSearchParams(params.toString());
    if (next.sport) q.set("sport", next.sport);
    if (next.date) q.set("date", next.date);
    if (q.get("date") === today) q.delete("date");
    if (q.get("sport") === "football") q.delete("sport");
    const s = q.toString();
    router.replace(s ? `${pathname}?${s}` : pathname, { scroll: false });
  };

  // Full list load: on sport/date change, every 5 min, and on manual retry.
  const load = useCallback(
    async (signal?: AbortSignal, quiet = false) => {
      if (!quiet) setLoading(true);
      try {
        const data = await api.matches(sport, date, tz, signal);
        const all = [...data.live, ...data.groups.flatMap((g) => g.matches)];
        setMatches(Object.fromEntries(all.map((m) => [m.id, m])));
        setMeta({ provider: data.provider, isDemo: data.is_demo });
        setError(null);
      } catch (e) {
        if ((e as Error).name !== "AbortError") setError((e as Error).message);
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [sport, date, tz],
  );

  useEffect(() => {
    const ctrl = new AbortController();
    setMatches({});
    load(ctrl.signal);
    const t = setInterval(() => load(undefined, true), REFRESH_MS);
    return () => {
      ctrl.abort();
      clearInterval(t);
    };
  }, [load, reloadKey]);

  // Merge pushed updates that belong to the selected sport and day; flash rows whose score changed.
  const onLive = useCallback(
    (incoming: Match[]) => {
      const relevant = incoming.filter((m) => m.sport === sport && localDay(new Date(m.kickoff), tz) === date);
      if (!relevant.length) return;
      setMatches((prev) => {
        const next = { ...prev };
        const bumped: number[] = [];
        for (const m of relevant) {
          const old = prev[m.id];
          if (
            old &&
            (old.home_score !== m.home_score ||
              old.away_score !== m.away_score ||
              old.home_score_text !== m.home_score_text ||
              old.away_score_text !== m.away_score_text)
          )
            bumped.push(m.id);
          next[m.id] = m;
        }
        if (bumped.length) setFlashed((f) => ({ ...f, ...Object.fromEntries(bumped.map((id) => [id, (f[id] ?? 0) + 1])) }));
        return next;
      });
    },
    [sport, date, tz],
  );
  const socket = useLiveSocket(onLive);

  // If the socket is down, fall back to polling the list every 30 s.
  useEffect(() => {
    if (socket === "open") return;
    const t = setInterval(() => load(undefined, true), FALLBACK_POLL_MS);
    return () => clearInterval(t);
  }, [socket, load]);

  const { live, groups } = useMemo(() => {
    const list = Object.values(matches);
    const byKick = (a: Match, b: Match) => a.kickoff.localeCompare(b.kickoff);
    const live = list.filter((m) => m.state === "live").sort((a, b) => a.competition.priority - b.competition.priority || byKick(a, b));
    const map = new Map<number, { competition: Competition; matches: Match[] }>();
    for (const m of list) {
      if (m.state === "live") continue;
      const g = map.get(m.competition.id) ?? { competition: m.competition, matches: [] };
      g.matches.push(m);
      map.set(m.competition.id, g);
    }
    const groups = [...map.values()]
      .map((g) => ({ ...g, matches: g.matches.sort(byKick) }))
      .sort(
        (a, b) =>
          a.competition.priority - b.competition.priority ||
          (a.competition.country ?? "").localeCompare(b.competition.country ?? "") ||
          a.competition.name.localeCompare(b.competition.name),
      );
    return { live, groups };
  }, [matches]);

  const total = live.length + groups.reduce((n, g) => n + g.matches.length, 0);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <SportSwitcher value={sport} onChange={(s) => setQuery({ sport: s })} />
        <span className="inline-flex items-center gap-1.5 text-[12px] text-muted" title={`WebSocket: ${socket}`}>
          <span className={`h-2 w-2 rounded-full ${socket === "open" ? "bg-good" : "animate-pulseDot bg-warn"}`} />
          {socket === "open" ? "Live updates on" : "Reconnecting… (polling every 30s)"}
        </span>
      </div>

      <DateStrip today={today} value={date} onChange={(d) => setQuery({ date: d })} />

      {meta?.isDemo && (
        <div className="rounded-xl border border-accent/30 bg-accent/10 px-3 py-2 text-[12.5px] leading-snug">
          <span className="font-bold">Demo data.</span> Teams and competitions are fictional and scores are simulated, so you can
          try the app without API keys. Add keys to <code className="font-mono">.env</code> for real fixtures.
        </div>
      )}

      {error && (
        <div className="flex items-center justify-between gap-3 rounded-xl border border-live/30 bg-live/10 px-3 py-2 text-[13px]">
          <span>Couldn’t reach the EdgeBoard API ({error}).</span>
          <button type="button" onClick={() => setReloadKey((k) => k + 1)} className="font-semibold text-accent">
            Retry
          </button>
        </div>
      )}

      {loading && total === 0 ? (
        <Skeleton />
      ) : (
        <>
          {live.length > 0 && (
            <section className="overflow-hidden rounded-2xl border border-live/40 bg-surface">
              <h2 className="flex items-center gap-2 border-b border-line px-3 py-2.5 text-[13px] font-bold">
                <span className="h-2 w-2 animate-pulseDot rounded-full bg-live" />
                Live now
                <span className="rounded-full bg-live/15 px-2 py-0.5 text-[11px] text-live">{live.length}</span>
              </h2>
              <div className="divide-y divide-line">
                {live.map((m) => (
                  <MatchRow key={`${m.id}-${flashed[m.id] ?? 0}`} m={m} tz={tz} flash={!!flashed[m.id]} showCompetition />
                ))}
              </div>
            </section>
          )}

          {groups.map((g) => (
            <CompetitionCard key={g.competition.id} competition={g.competition} matches={g.matches} tz={tz} flashed={flashed} />
          ))}

          {!error && total === 0 && (
            <div className="rounded-2xl border border-dashed border-line px-4 py-10 text-center text-[13px] text-muted">
              No {sport} matches on this day{meta && !meta.isDemo ? "" : "."}
              {meta && !meta.isDemo && " from your data provider."}
            </div>
          )}
        </>
      )}
      <p className="text-center text-[11px] text-muted">
        Times shown in {tz}. {meta ? `Source: ${meta.provider}.` : ""}
      </p>
    </div>
  );
}

function Skeleton() {
  return (
    <div className="space-y-3" aria-busy="true" aria-label="Loading matches">
      {[0, 1, 2].map((i) => (
        <div key={i} className="animate-pulse rounded-2xl border border-line bg-surface p-3">
          <div className="mb-3 h-3 w-40 rounded bg-raised" />
          {[0, 1, 2].map((j) => (
            <div key={j} className="mb-2 h-9 rounded bg-raised/70" />
          ))}
        </div>
      ))}
    </div>
  );
}

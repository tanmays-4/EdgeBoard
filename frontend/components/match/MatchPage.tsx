"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import { viewerTz } from "@/lib/dates";
import type { Match, MatchDetail, MatchEvent, TabId } from "@/lib/types";
import { useFetch } from "@/lib/useFetch";
import { useLiveSocket } from "@/lib/useLiveSocket";
import { TabSkeleton } from "./Card";
import { TableTab } from "./TableTab";
import { H2HTab } from "./H2HTab";
import { LineupsTab } from "./LineupsTab";
import { MatchHeader } from "./MatchHeader";
import { NewsTab } from "./NewsTab";
import { OverviewTab } from "./OverviewTab";
import { PredictionTab } from "./PredictionTab";
import { StatsTab } from "./StatsTab";
import { TabBar } from "./TabBar";

const CENTRE_TABS: TabId[] = ["overview", "lineups", "stats"];

/**
 * Match centre. The header follows the live WebSocket feed. Centre data (events,
 * lineups, stats) is refetched when this match changes on the feed (at most every
 * 15 s) and every 60 s while live; other tabs load when opened.
 */
export function MatchPage({ id }: { id: string }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const tz = useMemo(viewerTz, []);

  const [m, setM] = useState<MatchDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [centreKey, setCentreKey] = useState(0);
  const lastBump = useRef(0);

  useEffect(() => {
    const ctrl = new AbortController();
    api.match(id, ctrl.signal).then(setM, (e) => e.name !== "AbortError" && setError(e.message));
    return () => ctrl.abort();
  }, [id]);

  const onLive = useCallback(
    (ms: Match[]) => {
      const hit = ms.find((x) => String(x.id) === id);
      if (!hit) return;
      setM((prev) => (prev ? { ...prev, ...hit } : prev));
      if (Date.now() - lastBump.current > 15_000) {
        lastBump.current = Date.now();
        setCentreKey((k) => k + 1);
      }
    },
    [id],
  );
  const [pushedEvents, setPushedEvents] = useState<MatchEvent[] | null>(null);
  const onEvents = useCallback(
    (matchId: number, events: MatchEvent[]) => {
      if (String(matchId) === id) setPushedEvents(events);
    },
    [id],
  );
  useLiveSocket(onLive, onEvents);

  const hasCentre = !!m?.tabs.includes("lineups");
  const centre = useFetch(
    async (sig) => {
      const r = hasCentre ? await api.centre(id, sig) : { centre: null };
      setPushedEvents(null);
      return r;
    },
    [id, hasCentre],
    {
      reloadKey: centreKey,
      refreshMs: m?.state === "live" ? 60_000 : undefined,
    },
  );

  if (error) return <p className="py-10 text-center text-muted">Match not found ({error}).</p>;
  if (!m) return <TabSkeleton />;

  const requested = params.get("tab") as TabId | null;
  const tab: TabId = requested && m.tabs.includes(requested) ? requested : "overview";
  const setTab = (t: TabId) => {
    const q = new URLSearchParams(params.toString());
    if (t === "overview") q.delete("tab");
    else q.set("tab", t);
    const s = q.toString();
    router.replace(s ? `${pathname}?${s}` : pathname, { scroll: false });
  };
  // A pushed timeline is newer than the last fetch until the next fetch replaces it.
  const fetched = centre.data?.centre ?? null;
  const c = fetched && pushedEvents ? { ...fetched, events: pushedEvents } : fetched;
  const waitingCentre = CENTRE_TABS.includes(tab) && hasCentre && centre.loading;

  return (
    <div className="space-y-3">
      <MatchHeader m={m} events={c?.events ?? []} tz={tz} />
      {m.is_demo && (
        <p className="rounded-xl border border-accent/30 bg-accent/10 px-3 py-2 text-[12px]">
          <span className="font-bold">Demo match.</span> Teams, players and stats are fictional and simulated.
        </p>
      )}
      <TabBar tabs={m.tabs} value={tab} onChange={setTab} />
      <div className="pt-1">
        {waitingCentre ? (
          <TabSkeleton />
        ) : tab === "overview" ? (
          <OverviewTab m={m} centre={c} tz={tz} />
        ) : tab === "lineups" ? (
          <LineupsTab m={m} centre={c} />
        ) : tab === "stats" ? (
          <StatsTab m={m} centre={c} />
        ) : tab === "h2h" ? (
          <H2HTab m={m} tz={tz} />
        ) : tab === "table" ? (
          <TableTab m={m} />
        ) : tab === "news" ? (
          <NewsTab m={m} />
        ) : (
          <PredictionTab m={m} reloadKey={centreKey} />
        )}
      </div>
    </div>
  );
}

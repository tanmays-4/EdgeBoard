import { identityHeaders } from "./identity";
import type { AdminStatus, Bet, Competition, Match, StandingRow, Team, OddsHistory, Parlay, Picks, PredictionResponse, TrackRecord, WalletState, H2H, MatchCentre, MatchDetail, MatchList, News, Sport, Table } from "./types";

/** Same-origin API calls; next.config.mjs proxies /api/* to FastAPI. */
async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(path, { signal, cache: "no-store", headers: identityHeaders() });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return (await res.json()) as T;
}

async function postJson<T>(path: string, body: unknown = {}): Promise<T> {
  const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", ...identityHeaders() }, body: JSON.stringify(body) });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return (await res.json()) as T;
}

const qs = (o: Record<string, string | number | null | undefined>) =>
  Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join("&");

export const api = {
  wallet: (signal?: AbortSignal) => getJson<WalletState>("/api/wallet", signal),
  walletHistory: (signal?: AbortSignal) =>
    getJson<{ starting_balance: number; points: { t: string; bankroll: number; kind: string; result: string | null; pl: number | null }[] }>("/api/wallet/history", signal),
  walletBets: (f: Record<string, string | undefined>, signal?: AbortSignal) =>
    getJson<{ bets: Bet[]; leagues: string[] }>(`/api/wallet/bets?${qs(f)}`, signal),
  walletBet: (id: number, signal?: AbortSignal) => getJson<Bet>(`/api/wallet/bets/${id}`, signal),
  walletReset: () => postJson<WalletState>("/api/wallet/reset", { confirm: true }),
  walletResume: () => postJson<WalletState>("/api/wallet/resume"),
  agentRun: () => postJson<{ placed: { label: string; stake: number }[]; skipped: Record<string, number>; paused?: string }>("/api/wallet/agent/run"),
  parlays: (sport: string, signal?: AbortSignal) =>
    getJson<{ parlays: Parlay[]; warning: string; schedule: string; is_demo: boolean }>(`/api/parlays?sport=${sport}`, signal),
  buildParlays: (sport: string) => postJson<{ built: Parlay[] }>(`/api/parlays/build?sport=${sport}`),
  trackRecord: (f: Record<string, string | undefined>, signal?: AbortSignal) => getJson<TrackRecord>(`/api/track-record?${qs(f)}`, signal),
  matches: (sport: Sport, date: string, tz: string, signal?: AbortSignal) =>
    getJson<MatchList>(`/api/matches?sport=${sport}&date=${date}&tz=${encodeURIComponent(tz)}`, signal),
  match: (id: number | string, signal?: AbortSignal) => getJson<MatchDetail>(`/api/matches/${id}`, signal),
  centre: (id: number | string, signal?: AbortSignal) =>
    getJson<{ centre: MatchCentre | null }>(`/api/matches/${id}/centre`, signal),
  h2h: (id: number | string, signal?: AbortSignal) => getJson<H2H>(`/api/matches/${id}/h2h`, signal),
  table: (id: number | string, signal?: AbortSignal) => getJson<Table>(`/api/matches/${id}/table`, signal),
  news: (id: number | string, signal?: AbortSignal) => getJson<News>(`/api/matches/${id}/news`, signal),
  prediction: (id: number | string, signal?: AbortSignal) =>
    getJson<PredictionResponse>(`/api/matches/${id}/prediction`, signal),
  picks: (sport: Sport, date: string, tz: string, signal?: AbortSignal) =>
    getJson<Picks>(`/api/picks?sport=${sport}&date=${date}&tz=${encodeURIComponent(tz)}`, signal),
  oddsHistory: (id: number | string, market: string, line: number | null, signal?: AbortSignal) =>
    getJson<OddsHistory>(`/api/matches/${id}/odds/history?market=${market}${line != null ? `&line=${line}` : ""}`, signal),
  /* eslint-disable @typescript-eslint/no-explicit-any */
  competitions: (sport: string, signal?: AbortSignal) => getJson<{ competitions: (Competition & { matches: number })[]; is_demo: boolean }>(`/api/competitions?sport=${sport}`, signal),
  competition: (id: string | number, signal?: AbortSignal) =>
    getJson<{ competition: Competition; sport: Sport; season: string | null; table: { name: string; rows: StandingRow[] }[]; table_note: string | null; fixtures: Match[]; results: Match[] }>(`/api/competitions/${id}`, signal),
  team: (id: string | number, signal?: AbortSignal) =>
    getJson<{ team: Team; sport: Sport; form: string; record: Record<"W" | "D" | "L", number>; competitions: Competition[]; results: (Match & { result: string | null })[]; fixtures: Match[]; ratings: Record<string, any> | null }>(`/api/teams/${id}`, signal),
  adminStatus: (signal?: AbortSignal) => getJson<AdminStatus>("/api/admin/status", signal),
};

/** /ws/picks event stream (agent runs, settlements, parlays). */
export function picksSocketUrl(): string {
  return liveSocketUrl().replace(/\/ws\/live$/, "/ws/picks");
}

/** /ws/odds/{id} on the same host as the live socket. */
export function oddsSocketUrl(matchId: number | string): string {
  return liveSocketUrl().replace(/\/ws\/live$/, `/ws/odds/${matchId}`);
}

/** WebSocket URL: explicit env var, else same host on the API port (8000). */
export function liveSocketUrl(): string {
  const env = process.env.NEXT_PUBLIC_WS_URL;
  if (env) return env;
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${window.location.hostname}:8000/ws/live`;
}

"use client";

import { useEffect, useState } from "react";
import { oddsSocketUrl } from "./api";
import type { OddsSummary } from "./types";

/** Latest odds board for one match from /ws/odds/{id} (reconnects with backoff). */
export function useOddsSocket(matchId: number | string, initial?: OddsSummary | null): OddsSummary | null {
  const [board, setBoard] = useState<OddsSummary | null>(initial ?? null);
  useEffect(() => setBoard(initial ?? null), [initial]);
  useEffect(() => {
    let ws: WebSocket | null = null;
    let retry = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const connect = () => {
      try {
        ws = new WebSocket(oddsSocketUrl(matchId));
      } catch {
        schedule();
        return;
      }
      ws.onopen = () => (retry = 0);
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === "odds") setBoard(msg as OddsSummary);
        } catch {
          /* ignore */
        }
      };
      ws.onclose = schedule;
      ws.onerror = () => ws?.close();
    };
    const schedule = () => {
      if (stopped) return;
      timer = setTimeout(connect, Math.min(30_000, 1000 * 2 ** retry++));
    };
    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      ws?.close();
    };
  }, [matchId]);
  return board;
}

"use client";

import { useEffect, useRef, useState } from "react";
import { liveSocketUrl } from "./api";
import type { LiveMessage, Match, MatchEvent } from "./types";

export type SocketStatus = "connecting" | "open" | "closed";

/**
 * Subscribe to /ws/live and hand every snapshot/update batch to `onMatches`
 * (and live timeline pushes to `onEvents`, when given).
 * Reconnects with exponential backoff (1s, 2s, 4s ... capped at 30s).
 */
export function useLiveSocket(
  onMatches: (ms: Match[]) => void,
  onEvents?: (matchId: number, events: MatchEvent[]) => void,
): SocketStatus {
  const [status, setStatus] = useState<SocketStatus>("connecting");
  const handler = useRef(onMatches);
  handler.current = onMatches;
  const eventsHandler = useRef(onEvents);
  eventsHandler.current = onEvents;

  useEffect(() => {
    let ws: WebSocket | null = null;
    let retry = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;

    const connect = () => {
      setStatus("connecting");
      try {
        ws = new WebSocket(liveSocketUrl());
      } catch {
        schedule();
        return;
      }
      ws.onopen = () => {
        retry = 0;
        setStatus("open");
      };
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data) as LiveMessage;
          if (msg.type === "events") eventsHandler.current?.(msg.match_id, msg.events);
          else if (msg.type !== "ping" && msg.matches.length) handler.current(msg.matches);
        } catch {
          /* ignore malformed frames */
        }
      };
      ws.onclose = () => {
        setStatus("closed");
        schedule();
      };
      ws.onerror = () => ws?.close();
    };

    const schedule = () => {
      if (stopped) return;
      const delay = Math.min(30_000, 1000 * 2 ** retry++);
      timer = setTimeout(connect, delay);
    };

    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      ws?.close();
    };
  }, []);

  return status;
}

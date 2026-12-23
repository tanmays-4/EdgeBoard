"use client";

import { useEffect, useState } from "react";
import { picksSocketUrl } from "./api";

/** A counter that increases on every /ws/picks event (use as a reloadKey). Reconnects with backoff. */
export function usePicksSocket(): number {
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let ws: WebSocket | null = null;
    let retry = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const schedule = () => {
      if (stopped) return;
      timer = setTimeout(connect, Math.min(30_000, 1000 * 2 ** retry++));
    };
    const connect = () => {
      try {
        ws = new WebSocket(picksSocketUrl());
      } catch {
        schedule();
        return;
      }
      ws.onopen = () => {
        retry = 0;
      };
      ws.onmessage = (ev) => {
        try {
          const t = JSON.parse(ev.data).type;
          if (t !== "ping" && t !== "hello") setTick((n) => n + 1);
        } catch {
          /* ignore */
        }
      };
      ws.onclose = schedule;
      ws.onerror = () => ws?.close();
    };
    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      ws?.close();
    };
  }, []);
  return tick;
}

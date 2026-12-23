"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Load data with an abortable fetcher. `reloadKey` changes trigger a quiet refetch
 * (existing data stays on screen); `refreshMs` adds periodic refetching.
 */
export function useFetch<T>(
  fetcher: (signal: AbortSignal) => Promise<T>,
  deps: unknown[],
  opts: { refreshMs?: number; reloadKey?: unknown } = {},
) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const fetchRef = useRef(fetcher);
  fetchRef.current = fetcher;

  const run = useCallback(async (signal: AbortSignal) => {
    try {
      const d = await fetchRef.current(signal);
      setData(d);
      setError(null);
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError((e as Error).message);
    } finally {
      if (!signal.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    setLoading(true);
    setData(null);
    const ctrl = new AbortController();
    run(ctrl.signal);
    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  // Quiet refetch when reloadKey changes (not on mount: the effect above already loads once).
  const firstReload = useRef(true);
  useEffect(() => {
    if (firstReload.current) {
      firstReload.current = false;
      return;
    }
    if (opts.reloadKey === undefined) return;
    const ctrl = new AbortController();
    run(ctrl.signal);
    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opts.reloadKey]);

  useEffect(() => {
    if (!opts.refreshMs) return;
    const t = setInterval(() => run(new AbortController().signal), opts.refreshMs);
    return () => clearInterval(t);
  }, [opts.refreshMs, run]);

  return { data, error, loading };
}

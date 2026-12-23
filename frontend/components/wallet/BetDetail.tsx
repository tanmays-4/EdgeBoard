"use client";

import { useEffect } from "react";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/useFetch";
import { pct, signedPct } from "../picks/format";

/** Modal with a bet's full explanation and every leg's result, closing odds and CLV. */
export function BetDetail({ id, onClose }: { id: number; onClose: () => void }) {
  const { data } = useFetch((sig) => api.walletBet(id, sig), [id]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/50 p-2 sm:items-center" onClick={onClose} role="dialog" aria-modal="true">
      <div className="max-h-[85vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-line bg-surface" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start justify-between gap-3 border-b border-line px-4 py-3">
          <div>
            <div className="text-[15px] font-extrabold">{data?.label ?? "…"}</div>
            {data && <div className="text-[12px] text-muted">{data.kind === "parlay" ? `${data.tier} parlay` : data.match} · placed {new Date(data.placed_at).toLocaleString("en-GB")}</div>}
          </div>
          <button type="button" onClick={onClose} className="rounded-full px-2 text-muted hover:text-ink" aria-label="Close">✕</button>
        </div>
        {data && (
          <div className="space-y-3 px-4 py-3 text-[13px]">
            <dl className="grid grid-cols-3 gap-2 text-center text-[11px] sm:grid-cols-6">
              {[["Stake", `P${data.stake.toFixed(2)}`], ["Odds", data.odds.toFixed(2)], ["p", pct(data.p)], ["EV low", signedPct(data.ev_low)],
                ["Result", data.status.replace("_", " ")], ["P/L", data.pl != null ? `${data.pl >= 0 ? "+" : ""}${data.pl.toFixed(2)}` : "pending"]].map(([k, v]) => (
                <div key={k} className="rounded-lg bg-raised px-1 py-1.5"><dt className="text-muted">{k}</dt><dd className="font-mono text-[13px] font-bold">{v}</dd></div>
              ))}
            </dl>
            <p className="leading-relaxed">{data.explanation}</p>
            <div className="overflow-x-auto">
              <table className="w-full text-[12px]">
                <thead className="text-[11px] text-muted">
                  <tr className="text-right">
                    <th className="py-1 text-left font-semibold">Leg</th>
                    <th className="px-2 py-1 font-semibold">Odds</th>
                    <th className="px-2 py-1 font-semibold">p</th>
                    <th className="px-2 py-1 font-semibold">Result</th>
                    <th className="px-2 py-1 font-semibold">Close</th>
                    <th className="py-1 font-semibold">CLV</th>
                  </tr>
                </thead>
                <tbody className="font-mono">
                  {data.legs?.map((lg) => (
                    <tr key={lg.id} className="border-t border-line text-right">
                      <td className="py-1.5 text-left font-sans">{lg.label}<div className="text-[10.5px] text-muted">{lg.bookmaker} · {new Date(lg.kickoff).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</div></td>
                      <td className="px-2 py-1.5">{lg.odds.toFixed(2)}</td>
                      <td className="px-2 py-1.5">{pct(lg.p)}</td>
                      <td className="px-2 py-1.5 font-sans">{lg.result.replace("_", " ")}</td>
                      <td className="px-2 py-1.5">{lg.closing_odds?.toFixed(2) ?? "–"}</td>
                      <td className="py-1.5">{lg.clv != null ? signedPct(lg.clv) : "–"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="text-[11px] text-muted">Settled at the odds taken. CLV = odds taken × de-vigged closing probability − 1. Paper trading only.</p>
          </div>
        )}
      </div>
    </div>
  );
}

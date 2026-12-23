"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { timeAgo } from "@/lib/dates";
import type { Bet } from "@/lib/types";
import { useFetch } from "@/lib/useFetch";
import { usePicksSocket } from "@/lib/usePicksSocket";
import { Card, Empty, TabSkeleton } from "../match/Card";
import { pct, signedPct } from "../picks/format";
import { AccuracyPanel } from "./AccuracyPanel";
import { BetDetail } from "./BetDetail";
import { BankrollChart } from "./Charts";

const P = (v: number) => `P${v.toFixed(2)}`;
const STATUS_STYLE: Record<string, string> = {
  pending: "bg-raised text-muted", won: "bg-ink text-bg", half_won: "bg-ink/70 text-bg", partial: "bg-ink/70 text-bg",
  lost: "border border-line text-muted", half_lost: "border border-line text-muted", void: "bg-raised text-muted",
};

/** Paper wallet: balance cards, bankroll chart, bet history with filters, accuracy panel. Virtual P only. */
export function WalletView() {
  const tick = usePicksSocket();
  const [reload, setReload] = useState(0);
  const key = tick + reload;
  const wallet = useFetch((sig) => api.wallet(sig), [], { reloadKey: key, refreshMs: 60_000 });
  const history = useFetch((sig) => api.walletHistory(sig), [], { reloadKey: key });
  const [f, setF] = useState<Record<string, string | undefined>>({});
  const bets = useFetch((sig) => api.walletBets(f, sig), [JSON.stringify(f)], { reloadKey: key });
  const tr = useFetch((sig) => api.trackRecord({ scope: "current" }, sig), [], { reloadKey: key });
  const [open, setOpen] = useState<number | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  const act = async (name: string, fn: () => Promise<unknown>, msg: (r: never) => string) => {
    setBusy(name);
    try {
      const r = await fn();
      setNote(msg(r as never));
    } catch (e) {
      setNote(`Failed: ${(e as Error).message}`);
    } finally {
      setBusy(null);
      setReload((n) => n + 1);
    }
  };

  if (wallet.loading && !wallet.data) return <TabSkeleton />;
  if (wallet.error || !wallet.data) return <Card title="Wallet"><Empty>Couldn’t load the wallet ({wallet.error}).</Empty></Card>;
  const w = wallet.data;
  const cards: [string, string, string?][] = [
    ["Balance", P(w.balance), `${P(w.available)} available · ${P(w.pending_exposure)} in play`],
    ["Profit / loss", `${w.profit_loss >= 0 ? "+" : ""}${P(w.profit_loss)}`, signedPct(w.profit_loss_pct)],
    ["ROI", w.roi != null ? signedPct(w.roi) : "–", "on settled stakes"],
    ["Win rate", w.win_rate != null ? pct(w.win_rate, 0) : "–", `${w.settled_bets} settled`],
    ["Bets placed", String(w.bets_placed), `wallet #${w.epoch}`],
    ["Pending bets", String(w.pending_bets), `peak ${P(w.peak_bankroll)} · drawdown ${pct(w.drawdown, 0)}`],
  ];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-xl font-extrabold tracking-tight">Paper wallet</h1>
          <p className="text-[12px] text-muted">Virtual paper units (P) only: never real money, a bank or a betting account.</p>
        </div>
        <div className="flex flex-wrap gap-2 text-[12.5px] font-semibold">
          <button type="button" disabled={!!busy || w.paused} onClick={() => act("run", api.agentRun, (r: { placed: unknown[]; paused?: string }) => r.paused ? r.paused : `Agent placed ${r.placed.length} bet(s).`)}
            className="rounded-full bg-accent px-3 py-1.5 text-accent-ink disabled:opacity-50">{busy === "run" ? "Running…" : "Run agent now"}</button>
          {!confirmReset ? (
            <button type="button" onClick={() => setConfirmReset(true)} className="rounded-full border border-line px-3 py-1.5 text-muted hover:text-ink">Reset wallet</button>
          ) : (
            <span className="flex items-center gap-1.5 rounded-full border border-live/40 bg-live/10 px-2 py-1">
              <span className="px-1 text-[11.5px]">Archive this wallet and start again at P{w.starting_balance}?</span>
              <button type="button" onClick={() => { setConfirmReset(false); act("reset", api.walletReset, () => "Wallet reset. The old history is archived."); }}
                className="rounded-full bg-live px-2 py-0.5 text-white">Yes, reset</button>
              <button type="button" onClick={() => setConfirmReset(false)} className="rounded-full px-2 py-0.5 text-muted">Cancel</button>
            </span>
          )}
        </div>
      </div>

      {w.paused && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-live/40 bg-live/10 px-3 py-2 text-[13px]">
          <span><span className="font-bold">Agent paused.</span> {w.pause_reason}</span>
          <button type="button" onClick={() => act("resume", api.walletResume, () => "Agent resumed.")} className="rounded-full bg-ink px-3 py-1 text-[12px] font-semibold text-bg">Resume agent</button>
        </div>
      )}
      {note && <p className="rounded-xl border border-line bg-surface px-3 py-2 text-[12.5px]">{note}</p>}

      <div className="grid grid-cols-2 gap-2 md:grid-cols-3 lg:grid-cols-6">
        {cards.map(([k, v, sub]) => (
          <div key={k} className="rounded-2xl border border-line bg-surface px-3 py-2.5">
            <div className="text-[11px] font-semibold text-muted">{k}</div>
            <div className="font-mono text-[18px] font-extrabold tabular-nums">{v}</div>
            {sub && <div className="truncate text-[10.5px] text-muted">{sub}</div>}
          </div>
        ))}
      </div>

      <Card title={<span className="flex justify-between"><span>Bankroll</span><span className="text-[11px] font-normal text-muted">dashed: peak · shaded: drawdown · dots: wins / losses</span></span>}>
        <div className="px-2 py-2">{history.data ? <BankrollChart points={history.data.points} start={history.data.starting_balance} /> : <div className="h-52" />}</div>
        {w.last_run && (
          <p className="border-t border-line px-4 py-2 text-[11px] text-muted">
            Last agent run {timeAgo(w.last_run.at)} ({w.last_run.trigger.replace(/_/g, " ")}): {w.last_run.placed} placed
            {w.last_run.summary.skipped && Object.keys(w.last_run.summary.skipped).length > 0 &&
              ` · skipped: ${Object.entries(w.last_run.summary.skipped).map(([k, n]) => `${k} (${n})`).join(", ")}`}
            . Runs every 2 h and 60 / 15 min before kick-off of matches with an eligible bet.
          </p>
        )}
      </Card>

      <Card title="Bet history">
        <Filters f={f} setF={setF} leagues={bets.data?.leagues ?? []} />
        {bets.data && bets.data.bets.length === 0 ? (
          <Empty>No bets yet. The agent places them automatically; try “Run agent now”.</Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-[12.5px]">
              <thead className="text-[11px] text-muted">
                <tr className="text-right">
                  <th className="px-3 py-2 text-left font-semibold">Date</th>
                  <th className="px-2 py-2 text-left font-semibold">Bet</th>
                  <th className="px-2 py-2 font-semibold">Odds</th>
                  <th className="px-2 py-2 font-semibold">Stake</th>
                  <th className="hidden px-2 py-2 font-semibold sm:table-cell">Model p</th>
                  <th className="hidden px-2 py-2 font-semibold md:table-cell">Score</th>
                  <th className="px-2 py-2 font-semibold">Result</th>
                  <th className="hidden px-2 py-2 font-semibold sm:table-cell">Payout</th>
                  <th className="px-2 py-2 font-semibold">P/L</th>
                  <th className="hidden px-3 py-2 font-semibold md:table-cell">CLV</th>
                </tr>
              </thead>
              <tbody>
                {(bets.data?.bets ?? []).map((b: Bet) => (
                  <tr key={b.id} onClick={() => setOpen(b.id)} className="cursor-pointer border-t border-line text-right hover:bg-raised">
                    <td className="whitespace-nowrap px-3 py-2 text-left text-[11.5px] text-muted">{new Date(b.placed_at).toLocaleDateString("en-GB", { day: "numeric", month: "short" })}</td>
                    <td className="max-w-[260px] px-2 py-2 text-left">
                      <div className="truncate font-semibold">{b.label}</div>
                      <div className="truncate text-[11px] text-muted">{b.kind === "parlay" ? b.league : b.match} · {b.tier}</div>
                    </td>
                    <td className="px-2 py-2 font-mono">{b.odds.toFixed(2)}</td>
                    <td className="px-2 py-2 font-mono">{b.stake.toFixed(2)}</td>
                    <td className="hidden px-2 py-2 font-mono sm:table-cell">{pct(b.p)}</td>
                    <td className="hidden px-2 py-2 font-mono md:table-cell">{b.score?.toFixed(0) ?? "–"}</td>
                    <td className="px-2 py-2"><span className={`rounded px-1.5 py-0.5 text-[10.5px] font-bold uppercase ${STATUS_STYLE[b.status] ?? ""}`}>{b.status.replace("_", " ")}</span></td>
                    <td className="hidden px-2 py-2 font-mono sm:table-cell">{b.payout?.toFixed(2) ?? "–"}</td>
                    <td className={`px-2 py-2 font-mono ${(b.pl ?? 0) > 0 ? "text-ink font-semibold" : (b.pl ?? 0) < 0 ? "text-muted" : ""}`}>{b.pl != null ? `${b.pl > 0 ? "+" : ""}${b.pl.toFixed(2)}` : "–"}</td>
                    <td className="hidden px-3 py-2 font-mono md:table-cell">{b.clv != null ? signedPct(b.clv) : "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <h2 className="pt-2 text-[15px] font-extrabold">Prediction accuracy</h2>
      {tr.data ? <AccuracyPanel tr={tr.data} /> : <TabSkeleton />}
      {open != null && <BetDetail id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

function Filters({ f, setF, leagues }: { f: Record<string, string | undefined>; setF: (f: Record<string, string | undefined>) => void; leagues: string[] }) {
  const sel = (name: string, opts: [string, string][], label: string) => (
    <label className="flex items-center gap-1">
      <span className="text-muted">{label}</span>
      <select value={f[name] ?? ""} onChange={(e) => setF({ ...f, [name]: e.target.value || undefined })}
        className="rounded-md border border-line bg-surface px-1.5 py-1 text-ink">
        <option value="">All</option>
        {opts.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
      </select>
    </label>
  );
  return (
    <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2 text-[12px]">
      {sel("sport", [["football", "Football"], ["basketball", "Basketball"], ["cricket", "Cricket"]], "Sport")}
      {sel("league", leagues.map((l) => [l, l]), "League")}
      {sel("market", [["1x2", "Match result"], ["totals", "Totals"], ["ah", "Asian handicap"], ["btts", "BTTS"], ["ml", "Moneyline"], ["spread", "Spread"], ["parlay", "Parlay"]], "Market")}
      {sel("kind", [["single", "Single"], ["parlay", "Parlay"]], "Type")}
      {sel("tier", [["single", "Single"], ["safe", "Safe"], ["medium", "Medium"], ["risky", "Risky"]], "Tier")}
      {sel("status", [["pending", "Pending"], ["won", "Won"], ["lost", "Lost"], ["void", "Void"], ["half_won", "Half won"], ["half_lost", "Half lost"], ["partial", "Partial"]], "Status")}
      <label className="flex items-center gap-1"><span className="text-muted">From</span>
        <input type="date" value={f.date_from ?? ""} onChange={(e) => setF({ ...f, date_from: e.target.value || undefined })} className="rounded-md border border-line bg-surface px-1.5 py-0.5 text-ink" />
      </label>
      <label className="flex items-center gap-1"><span className="text-muted">To</span>
        <input type="date" value={f.date_to ?? ""} onChange={(e) => setF({ ...f, date_to: e.target.value || undefined })} className="rounded-md border border-line bg-surface px-1.5 py-0.5 text-ink" />
      </label>
    </div>
  );
}

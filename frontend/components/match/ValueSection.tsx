"use client";

import { timeAgo } from "@/lib/dates";
import type { Candidate, MatchDetail, OddsSummary } from "@/lib/types";
import { useOddsSocket } from "@/lib/useOddsSocket";
import { pct, scoreTone, signedPct } from "../picks/format";
import { Card, Empty } from "./Card";
import { OddsChart } from "./OddsChart";

const MAIN = new Set(["1x2:home", "1x2:draw", "1x2:away", "totals:over:2.5", "totals:under:2.5", "btts:yes", "btts:no"]);
const key = (c: Candidate) => (c.market === "totals" ? `${c.market}:${c.selection}:${c.line}` : `${c.market}:${c.selection}`);

/** Model vs market for every priced outcome: fair odds, best price, EV, EV_low, score. Live via /ws/odds. */
export function ValueSection({ m, initial }: { m: MatchDetail; initial: OddsSummary | undefined }) {
  const board = useOddsSocket(m.id, initial);
  const names = { home: m.home.short_name ?? m.home.name, draw: "Draw", away: m.away.short_name ?? m.away.name };
  if (!board || board.books.length === 0) {
    return (
      <Card title="Value vs the market">
        <Empty>No bookmaker prices for this match yet. With an Odds API key, prices for the major leagues are polled automatically.</Empty>
      </Card>
    );
  }
  const football = m.sport === "football";
  const main = football ? board.candidates.filter((c) => MAIN.has(key(c))) : [...board.candidates].sort((a, b) => b.score - a.score);
  const rest = football ? board.candidates.filter((c) => !MAIN.has(key(c))).sort((a, b) => b.score - a.score) : [];
  const eligible = board.candidates.filter((c) => c.eligible).length;
  return (
    <div className="space-y-3">
      <Card
        title={
          <span className="flex items-baseline justify-between gap-2">
            <span>Value vs the market</span>
            <span className="text-[11px] font-normal text-muted">
              {board.books.length} books · updated {board.updated_at ? timeAgo(board.updated_at) : "–"} · {eligible} eligible
            </span>
          </span>
        }
      >
        <ValueTable rows={main} />
        {board.polymarket && (
          <p className="border-t border-line px-4 py-2 text-[11px] text-muted">
            Polymarket (read-only): {Object.entries(board.polymarket.probs).map(([k, v]) => `${names[k as keyof typeof names] ?? k} ${pct(v)}`).join(" · ")}
            {board.polymarket.liquidity != null && ` · liquidity $${Math.round(board.polymarket.liquidity).toLocaleString()}`}
          </p>
        )}
        <p className="border-t border-line px-4 py-2 text-[11px] text-muted">
          Final p blends the model with the de-vigged market ({board.outcomes.find((o) => o.market === "1x2" || o.market === "ml")?.source ?? "sharp book or consensus"}).
          A bet is eligible only if EV stays positive at p − σ.
        </p>
      </Card>
      <Card title={`Line movement (${football ? "1X2" : "moneyline"})`}>
        <OddsChart matchId={m.id} names={names} reloadKey={board.updated_at} market={football ? "1x2" : "ml"} />
      </Card>
      {rest.length > 0 && (
        <Card title={`Other priced markets (${rest.length})`}>
          <ValueTable rows={rest} />
        </Card>
      )}
    </div>
  );
}

function ValueTable({ rows }: { rows: Candidate[] }) {
  if (!rows.length) return <Empty>No prices for these markets.</Empty>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[12.5px]">
        <thead className="text-[11px] text-muted">
          <tr className="text-right">
            <th className="px-4 py-2 text-left font-semibold">Outcome</th>
            <th className="hidden px-2 py-2 font-semibold sm:table-cell">Model</th>
            <th className="hidden px-2 py-2 font-semibold sm:table-cell">Market</th>
            <th className="px-2 py-2 font-semibold">p</th>
            <th className="px-2 py-2 font-semibold">Fair</th>
            <th className="px-2 py-2 font-semibold">Best</th>
            <th className="hidden px-2 py-2 font-semibold md:table-cell">EV</th>
            <th className="px-2 py-2 font-semibold">EV low</th>
            <th className="px-4 py-2 font-semibold">Score</th>
          </tr>
        </thead>
        <tbody className="font-mono tabular-nums">
          {rows.map((c) => (
            <tr key={c.id} className={`border-t border-line text-right ${c.eligible ? "bg-good/5" : ""}`}>
              <td className="px-4 py-1.5 text-left font-sans font-semibold">
                {c.label}
                <div className="text-[10.5px] font-normal text-muted">{c.bookmaker}</div>
              </td>
              <td className="hidden px-2 py-1.5 sm:table-cell">{pct(c.p_model)}</td>
              <td className="hidden px-2 py-1.5 text-muted sm:table-cell">{c.p_market != null ? pct(c.p_market) : "–"}</td>
              <td className="px-2 py-1.5">{pct(c.p)}<div className="text-[10px] text-muted">±{pct(c.sigma)}</div></td>
              <td className="px-2 py-1.5 text-muted">{c.fair_odds?.toFixed(2) ?? "–"}</td>
              <td className="px-2 py-1.5 font-semibold">{c.odds.toFixed(2)}</td>
              <td className={`hidden px-2 py-1.5 md:table-cell ${c.ev > 0 ? "text-good" : "text-muted"}`}>{signedPct(c.ev)}</td>
              <td className={`px-2 py-1.5 ${c.ev_low > 0 ? "font-semibold text-good" : "text-muted"}`}>{signedPct(c.ev_low)}</td>
              <td className="px-4 py-1.5">
                {c.eligible ? (
                  <span className={`rounded px-1.5 py-0.5 font-bold ${scoreTone(c.score)}`}>{c.score.toFixed(0)}</span>
                ) : (
                  <span className="text-[11px] font-sans text-muted" title={`score ${c.score.toFixed(0)}`}>gated</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

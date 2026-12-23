import type { Candidate } from "@/lib/types";

export const pct = (p: number, d = 1) => `${(p * 100).toFixed(d)}%`;
export const signedPct = (p: number) => `${p >= 0 ? "+" : ""}${(p * 100).toFixed(1)}%`;

export const MARKET_LABEL: Record<Candidate["market"], string> = {
  "1x2": "Match result",
  totals: "Totals",
  ah: "Asian handicap",
  btts: "Both teams score",
  ml: "Moneyline",
  spread: "Spread",
};

/** Score colour: 75+ strong, 60+ solid, else modest. */
export function scoreTone(score: number): string {
  return score >= 75 ? "bg-ink text-bg" : score >= 60 ? "bg-ink/15 text-ink" : "bg-raised text-muted";
}

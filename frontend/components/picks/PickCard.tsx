import Link from "next/link";
import { kickoffTime } from "@/lib/dates";
import type { Candidate } from "@/lib/types";
import { pct, scoreTone, signedPct } from "./format";

/** Highlight card for the Safest Bet / Best Bet of the day. */
export function PickCard({ title, hint, c, tz }: { title: string; hint: string; c: Candidate | null; tz: string }) {
  return (
    <section className="rounded-2xl border border-line bg-surface p-4">
      <div className="flex items-baseline justify-between">
        <h2 className="text-[13px] font-bold">{title}</h2>
        <span className="text-[11px] text-muted">{hint}</span>
      </div>
      {!c ? (
        <p className="py-6 text-center text-[13px] text-muted">No eligible bet for this day.</p>
      ) : (
        <Link href={`/match/${c.match_id}?tab=prediction`} className="mt-3 block">
          <div className="text-[12px] text-muted">
            {c.match?.home} v {c.match?.away} · {c.match && kickoffTime(c.match.kickoff, tz)} · {c.match?.competition}
          </div>
          <div className="mt-1 flex items-center justify-between gap-3">
            <span className="text-[16px] font-extrabold leading-tight">{c.label}</span>
            <span className={`shrink-0 rounded-lg px-2 py-1 font-mono text-[13px] font-bold ${scoreTone(c.score)}`}>{c.score.toFixed(0)}</span>
          </div>
          <dl className="mt-3 grid grid-cols-4 gap-2 text-center text-[11px]">
            {[
              ["Odds", c.odds.toFixed(2)],
              ["Probability", pct(c.p)],
              ["EV (low)", signedPct(c.ev_low)],
              ["Stake", pct(c.kelly_low)],
            ].map(([k, v]) => (
              <div key={k} className="rounded-lg bg-raised px-1 py-1.5">
                <dt className="text-muted">{k}</dt>
                <dd className="font-mono text-[13px] font-bold">{v}</dd>
              </div>
            ))}
          </dl>
          <p className="mt-2 text-[11px] text-muted">Best price at {c.bookmaker} · {c.n_books} books · stake = quarter Kelly on p − σ</p>
        </Link>
      )}
    </section>
  );
}

import { kickoffLong } from "@/lib/dates";
import type { Injury, MatchCentre, MatchDetail, MatchEvent } from "@/lib/types";
import { Card, Empty } from "./Card";
import { EVENT_LABEL, EventIcon, minuteLabel } from "./EventIcon";

/** Overview: timeline (football), period breakdown (basketball/cricket), match facts. */
export function OverviewTab({ m, centre, tz }: { m: MatchDetail; centre: MatchCentre | null; tz: string }) {
  return (
    <div className="space-y-3">
      {m.sport === "football" && <Timeline m={m} events={centre?.events ?? []} />}
      {m.sport === "basketball" && <Quarters m={m} />}
      {m.sport === "cricket" && <Innings m={m} />}
      {m.state === "pre" && centre && centre.injuries.length > 0 && <Unavailable m={m} injuries={centre.injuries} />}
      <Card title="Match info">
        <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 px-4 py-3 text-[13px]">
          <dt className="text-muted">Kick-off</dt>
          <dd>{kickoffLong(m.kickoff, tz)}</dd>
          <dt className="text-muted">Competition</dt>
          <dd>{m.competition.name}{m.round ? ` · ${m.round}` : ""}</dd>
          {m.venue && (
            <>
              <dt className="text-muted">Venue</dt>
              <dd>{m.venue}</dd>
            </>
          )}
          {centre?.referee && (
            <>
              <dt className="text-muted">Referee</dt>
              <dd>{centre.referee}</dd>
            </>
          )}
        </dl>
      </Card>
      {centre?.stale && <p className="text-center text-[11px] text-warn">Provider unreachable: showing the last saved data.</p>}
    </div>
  );
}

function Timeline({ m, events }: { m: MatchDetail; events: MatchEvent[] }) {
  if (m.state === "pre") return <Card title="Timeline"><Empty>The timeline starts at kick-off.</Empty></Card>;
  if (!events.length) return <Card title="Timeline"><Empty>No events yet.</Empty></Card>;
  // Chronological, with a half-time divider once the second half has started.
  const items: (MatchEvent | "HT")[] = [];
  let htAdded = false;
  for (const e of events) {
    if (!htAdded && e.minute > 45 && (m.minute ?? 90) > 45) {
      items.push("HT");
      htAdded = true;
    }
    items.push(e);
  }
  const ht = m.details.score?.halftime;
  return (
    <Card title="Timeline">
      <ol className="relative px-3 py-3">
        <span aria-hidden="true" className="absolute bottom-3 left-1/2 top-3 w-px -translate-x-1/2 bg-line" />
        {items.map((e, i) =>
          e === "HT" ? (
            <li key={`ht-${i}`} className="relative my-2 flex justify-center">
              <span className="rounded-full border border-line bg-raised px-3 py-0.5 text-[11px] font-semibold text-muted">
                Half-time{ht && ht.home != null ? ` ${ht.home}–${ht.away}` : ""}
              </span>
            </li>
          ) : (
            <li key={i} className="relative grid grid-cols-[1fr_3rem_1fr] items-center gap-2 py-1.5">
              <div className="flex justify-end">{e.side === "home" && <EventText e={e} align="right" />}</div>
              <span className="z-10 mx-auto rounded-full border border-line bg-surface px-1.5 py-0.5 font-mono text-[11px] font-semibold">
                {minuteLabel(e)}
              </span>
              <div>{e.side === "away" && <EventText e={e} align="left" />}</div>
            </li>
          ),
        )}
        {m.state === "post" && (
          <li className="relative mt-2 flex justify-center">
            <span className="rounded-full bg-ink px-3 py-0.5 text-[11px] font-bold text-bg">Full-time</span>
          </li>
        )}
      </ol>
    </Card>
  );
}

function EventText({ e, align }: { e: MatchEvent; align: "left" | "right" }) {
  const main = e.player ?? EVENT_LABEL[e.kind];
  let sub: string | null = null;
  if (e.kind === "sub") sub = e.related ? `Off: ${e.related}` : null;
  else if (e.kind === "goal" && e.related) sub = `Assist: ${e.related}`;
  else if (e.kind !== "goal") sub = EVENT_LABEL[e.kind];
  return (
    <div className={`flex items-center gap-2 ${align === "right" ? "flex-row-reverse text-right" : ""}`}>
      <EventIcon kind={e.kind} />
      <div className="min-w-0 leading-tight">
        <div className={`truncate text-[13px] ${e.kind === "sub" ? "text-good" : "font-semibold"}`}>{main}</div>
        {sub && <div className={`truncate text-[11px] ${e.kind === "sub" ? "text-live/80" : "text-muted"}`}>{sub}</div>}
      </div>
    </div>
  );
}

function Quarters({ m }: { m: MatchDetail }) {
  const q = m.details.quarters;
  if (!q || m.state === "pre") return <Card title="Quarters"><Empty>Quarter scores appear once the game starts.</Empty></Card>;
  const cols = Math.max(q.home.length, q.away.length, 4);
  const labels = Array.from({ length: cols }, (_, i) => (i < 4 ? `Q${i + 1}` : "OT"));
  return (
    <Card title="Quarters">
      <table className="w-full text-[13px]">
        <thead className="text-[11px] text-muted">
          <tr>
            <th className="px-4 py-2 text-left font-semibold">Team</th>
            {labels.map((l) => <th key={l} className="px-2 py-2 font-semibold">{l}</th>)}
            <th className="px-4 py-2 font-semibold">T</th>
          </tr>
        </thead>
        <tbody className="font-mono tabular-nums">
          {(["home", "away"] as const).map((s) => (
            <tr key={s} className="border-t border-line">
              <td className="px-4 py-2 font-sans font-semibold">{m[s].short_name ?? m[s].name}</td>
              {labels.map((l, i) => <td key={l} className="px-2 py-2 text-center">{q[s][i] ?? "–"}</td>)}
              <td className="px-4 py-2 text-center font-bold">{m[`${s}_score`] ?? "–"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

function Innings({ m }: { m: MatchDetail }) {
  const inn = m.details.innings;
  const rows = inn?.length
    ? inn.map((x) => ({ label: x.inning, score: `${x.r}/${x.w}`, overs: `${x.o} ov` }))
    : [
        m.home_score_text && { label: `${m.home.name} innings`, score: m.home_score_text, overs: "" },
        m.away_score_text && { label: `${m.away.name} innings`, score: m.away_score_text, overs: "" },
      ].filter(Boolean) as { label: string; score: string; overs: string }[];
  return (
    <Card title="Innings">
      {rows.length === 0 ? (
        <Empty>Innings appear once play starts.</Empty>
      ) : (
        <ul className="divide-y divide-line">
          {rows.map((r) => (
            <li key={r.label} className="flex items-center justify-between px-4 py-2.5 text-[13px]">
              <span className="font-semibold">{r.label}</span>
              <span className="font-mono tabular-nums">
                {r.score} <span className="text-muted">{r.overs}</span>
              </span>
            </li>
          ))}
        </ul>
      )}
      {m.status_long && <p className="border-t border-line px-4 py-2 text-[12px] text-muted">{m.status_long}</p>}
    </Card>
  );
}

export function Unavailable({ m, injuries }: { m: MatchDetail; injuries: Injury[] }) {
  return (
    <Card title="Unavailable players">
      <div className="grid grid-cols-2 divide-x divide-line">
        {(["home", "away"] as const).map((s) => (
          <ul key={s} className="space-y-2 px-4 py-3 text-[13px]">
            <li className="text-[11px] font-semibold text-muted">{m[s].name}</li>
            {injuries.filter((i) => i.side === s).map((i) => (
              <li key={i.player} className="leading-tight">
                <span className="font-semibold">{i.player}</span>
                <span className={`ml-1.5 rounded px-1 text-[10px] font-bold uppercase ${i.status === "out" ? "bg-live/15 text-live" : "bg-warn/15 text-warn"}`}>
                  {i.status}
                </span>
                {i.reason && <div className="text-[11px] text-muted">{i.reason}</div>}
              </li>
            ))}
            {!injuries.some((i) => i.side === s) && <li className="text-[12px] text-muted">None reported</li>}
          </ul>
        ))}
      </div>
    </Card>
  );
}

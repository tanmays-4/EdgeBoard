import type { Lineup, LineupPlayer, MatchCentre, MatchDetail, MatchEvent, Side } from "@/lib/types";
import { Card, Empty } from "./Card";
import { EventIcon } from "./EventIcon";
import { Unavailable } from "./OverviewTab";

/**
 * Formation pitch view. Grid "row:col" from the provider: row 1 is the goalkeeper.
 * Home attacks upwards from the bottom half; away attacks downwards from the top
 * and is mirrored left-right so both teams read from their own perspective.
 */
export function LineupsTab({ m, centre }: { m: MatchDetail; centre: MatchCentre | null }) {
  const home = centre?.lineups.find((l) => l.side === "home");
  const away = centre?.lineups.find((l) => l.side === "away");
  if (!home || !away) {
    return (
      <div className="space-y-3">
        <Card title="Lineups">
          <Empty>Lineups are usually confirmed about an hour before kick-off.</Empty>
        </Card>
        {centre && centre.injuries.length > 0 && <Unavailable m={m} injuries={centre.injuries} />}
      </div>
    );
  }
  const events = centre?.events ?? [];
  return (
    <div className="space-y-3">
      <Card>
        <TeamLine m={m} lu={away} side="away" />
        <Pitch home={home} away={away} events={events} />
        <TeamLine m={m} lu={home} side="home" />
      </Card>
      <Card title="Substitutes">
        <div className="grid grid-cols-2 divide-x divide-line">
          {[home, away].map((lu) => (
            <ul key={lu.side} className="space-y-1.5 px-4 py-3 text-[13px]">
              {lu.subs.map((p) => (
                <li key={p.name} className="flex items-center gap-2">
                  <span className="w-5 text-right font-mono text-[11px] text-muted">{p.number}</span>
                  <span className="truncate">{p.name}</span>
                  <PlayerBadges name={p.name} events={events} />
                </li>
              ))}
            </ul>
          ))}
        </div>
      </Card>
      {centre && centre.injuries.length > 0 && <Unavailable m={m} injuries={centre.injuries} />}
    </div>
  );
}

function TeamLine({ m, lu, side }: { m: MatchDetail; lu: Lineup; side: Side }) {
  return (
    <div className="flex items-center justify-between px-4 py-2.5 text-[13px]">
      <span className="font-bold">{m[side].name}</span>
      <span className="text-muted">
        {lu.formation ?? ""} {lu.coach ? `· ${lu.coach}` : ""}
      </span>
    </div>
  );
}

function place(players: LineupPlayer[], side: Side) {
  const parsed = players.map((p) => {
    const [r, c] = (p.grid ?? "").split(":").map(Number);
    return { p, row: r || 1, col: c || 1 };
  });
  const rows = Math.max(...parsed.map((x) => x.row), 1);
  const perRow = new Map<number, number>();
  for (const x of parsed) perRow.set(x.row, Math.max(perRow.get(x.row) ?? 0, x.col));
  return parsed.map(({ p, row, col }) => {
    const n = perRow.get(row) ?? 1;
    const fx = (col - 0.5) / n;
    // Rows spread over 6%..44% of the pitch height in each half.
    const depth = rows === 1 ? 0 : (row - 1) / (rows - 1);
    const y = 6 + depth * 38;
    return side === "home" ? { p, x: fx * 100, y: 100 - y } : { p, x: (1 - fx) * 100, y };
  });
}

function Pitch({ home, away, events }: { home: Lineup; away: Lineup; events: MatchEvent[] }) {
  return (
    <div className="relative mx-3 aspect-[68/105] max-h-[680px] overflow-hidden rounded-xl border border-line bg-gradient-to-b from-[#141414] to-[#070707] sm:mx-auto sm:w-[440px]">
      <svg viewBox="0 0 68 105" className="absolute inset-0 h-full w-full" aria-hidden="true">
        {Array.from({ length: 7 }, (_, i) => (
          <rect key={i} x="0" y={i * 15} width="68" height="7.5" fill="white" opacity="0.025" />
        ))}
        <g fill="none" stroke="white" strokeOpacity="0.28" strokeWidth="0.35">
          <rect x="1" y="1" width="66" height="103" />
          <line x1="1" y1="52.5" x2="67" y2="52.5" />
          <circle cx="34" cy="52.5" r="9.15" />
          <rect x="13.85" y="1" width="40.3" height="16.5" />
          <rect x="24.85" y="1" width="18.3" height="5.5" />
          <rect x="13.85" y="87.5" width="40.3" height="16.5" />
          <rect x="24.85" y="98.5" width="18.3" height="5.5" />
        </g>
      </svg>
      {[...place(home.start, "home"), ...place(away.start, "away")].map(({ p, x, y }, i) => (
        <div
          key={`${p.name}-${i}`}
          className="absolute flex w-[72px] -translate-x-1/2 -translate-y-1/2 flex-col items-center"
          style={{ left: `${x}%`, top: `${y}%` }}
        >
          <span
            className={`grid h-7 w-7 place-items-center rounded-full border-2 text-[11px] font-bold shadow ${
              i < home.start.length ? "border-white bg-white text-black" : "border-white/80 bg-black text-white"
            }`}
          >
            {p.number ?? ""}
          </span>
          <span className="mt-0.5 flex max-w-full items-center gap-0.5 truncate rounded bg-black/35 px-1 text-[10px] font-semibold text-white">
            {pitchName(p.name)}
            <PlayerBadges name={p.name} events={events} small />
          </span>
        </div>
      ))}
    </div>
  );
}

/** "Luca Garrow" -> "L. Garrow"; providers often already send "L. Garrow", which is kept. */
function pitchName(name: string): string {
  const parts = name.trim().split(/\s+/);
  if (parts.length < 2 || parts[0].endsWith(".")) return name;
  return `${parts[0][0]}. ${parts.slice(1).join(" ")}`;
}

/** Goal / card / sub glyphs next to a player who featured in an event. */
function PlayerBadges({ name, events, small }: { name: string; events: MatchEvent[]; small?: boolean }) {
  const mine = events.filter(
    (e) => e.player === name || (e.kind === "sub" && e.related === name),
  );
  if (!mine.length) return null;
  return (
    <span className="inline-flex items-center gap-0.5">
      {mine.map((e, i) => (
        <EventIcon key={i} kind={e.kind} size={small ? 9 : 12} />
      ))}
    </span>
  );
}

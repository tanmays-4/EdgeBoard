"""API-Football (api-sports.io v3) client: fixtures and live scores.

Docs: https://www.api-football.com/documentation-v3
Auth: `x-apisports-key` header. The API answers HTTP 200 even for auth/quota
problems and reports them in an `errors` field, so we validate every payload.
Later steps add events, lineups, statistics, standings, injuries and H2H using
the same fetcher.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from app.core.time import to_naive_utc, utcnow
from app.data.centre_types import (
    FOOTBALL_STATS,
    H2HMatch,
    Injury,
    Lineup,
    LineupPlayer,
    MatchCentre,
    MatchEvent,
    StandingGroup,
    StandingRow,
    StatRow,
)
from app.data.freshness import centre_ttl
from app.data.http import CachedFetcher
from app.data.providers.base import NCompetition, NMatch, NTeam, SportsDataProvider, State
from app.data.schema import Match

BASE_URL = "https://v3.football.api-sports.io"

# API-Football league id -> display priority (lower first). Everything else sorts after.
LEAGUE_PRIORITY: dict[int, int] = {
    2: 1,    # UEFA Champions League
    39: 2,   # Premier League
    140: 3,  # La Liga
    135: 4,  # Serie A
    78: 5,   # Bundesliga
    61: 6,   # Ligue 1
    3: 7,    # UEFA Europa League
    848: 8,  # UEFA Conference League
    1: 9,    # FIFA World Cup
    4: 10,   # UEFA Euro
    9: 11,   # Copa America
    323: 12, # Indian Super League
    253: 13, # MLS
    88: 14,  # Eredivisie
    94: 15,  # Primeira Liga
    40: 16,  # Championship
    45: 17,  # FA Cup
    143: 18, # Copa del Rey
}

# Status short codes -> normalised lifecycle state.
STATUS_STATE: dict[str, State] = {
    "TBD": "pre", "NS": "pre",
    "1H": "live", "HT": "live", "2H": "live", "ET": "live", "BT": "live",
    "P": "live", "SUSP": "live", "INT": "live", "LIVE": "live",
    "FT": "post", "AET": "post", "PEN": "post",
    "PST": "off", "CANC": "off", "ABD": "off", "AWD": "post", "WO": "post",
}


def api_sports_errors(payload: Any) -> str | None:
    """Return a message if an api-sports payload carries errors (bad key, quota, params)."""
    if not isinstance(payload, dict):
        return "unexpected payload"
    errs = payload.get("errors")
    if errs:
        return "; ".join(f"{k}: {v}" for k, v in errs.items()) if isinstance(errs, dict) else str(errs)
    return None


def football_clock(short: str, elapsed: int | None, extra: int | None) -> str | None:
    """Display clock: 67' during play, 45+2' in stoppage time, HT/FT labels otherwise."""
    if short in ("1H", "2H", "ET", "LIVE") and elapsed is not None:
        return f"{elapsed}+{extra}'" if extra else f"{elapsed}'"
    if short in ("HT", "BT", "P", "FT", "AET", "PEN", "SUSP", "INT"):
        return {"BT": "Break", "P": "Pens"}.get(short, short)
    return None


def parse_fixture(item: dict[str, Any]) -> NMatch:
    """Map one API-Football `response[]` fixture object to an NMatch."""
    fx, lg, teams, goals = item["fixture"], item["league"], item["teams"], item.get("goals") or {}
    status = fx.get("status") or {}
    short = status.get("short") or "NS"
    score = item.get("score") or {}
    return NMatch(
        sport="football",
        provider="api-football",
        provider_id=str(fx["id"]),
        competition=NCompetition(
            provider_id=f"{lg['id']}",
            name=lg.get("name") or "Unknown",
            country=lg.get("country"),
            logo_url=lg.get("logo"),
            flag_url=lg.get("flag"),
            season=str(lg.get("season")) if lg.get("season") else None,
            priority=LEAGUE_PRIORITY.get(int(lg["id"]), 500),
        ),
        home=NTeam(str(teams["home"]["id"]), teams["home"]["name"], logo_url=teams["home"].get("logo")),
        away=NTeam(str(teams["away"]["id"]), teams["away"]["name"], logo_url=teams["away"].get("logo")),
        kickoff_utc=to_naive_utc(datetime.fromisoformat(fx["date"])),
        state=STATUS_STATE.get(short, "pre"),
        status_short=short,
        status_long=status.get("long"),
        minute=status.get("elapsed"),
        clock=football_clock(short, status.get("elapsed"), status.get("extra")),
        home_score=goals.get("home"),
        away_score=goals.get("away"),
        details={"score": score},
        venue=(fx.get("venue") or {}).get("name"),
        round=lg.get("round"),
    )


# --------------------------------------------------------------------------- match centre
EVENT_KIND: dict[tuple[str, str], str] = {
    ("goal", "normal goal"): "goal",
    ("goal", "own goal"): "own_goal",
    ("goal", "penalty"): "penalty",
    ("goal", "missed penalty"): "missed_penalty",
    ("card", "yellow card"): "yellow",
    ("card", "second yellow card"): "second_yellow",
    ("card", "red card"): "red",
}


def _side(team_id: Any, home_pid: str) -> str:
    return "home" if str(team_id) == home_pid else "away"


def parse_events(raw: list[dict[str, Any]], home_pid: str) -> list[MatchEvent]:
    """Normalise /fixtures `events`. Substitutions: API-Football puts the incoming player
    in `player` and the outgoing one in `assist` for current seasons (provider-dependent;
    verified against live payloads before relying on it for modelling)."""
    out = []
    for e in raw:
        typ = str(e.get("type", "")).lower()
        detail = str(e.get("detail") or "")
        if typ == "subst":
            kind = "sub"
        elif typ == "var":
            kind = "var"
        else:
            kind = EVENT_KIND.get((typ, detail.lower()), "other")
        t = e.get("time") or {}
        out.append(MatchEvent(
            minute=t.get("elapsed") or 0, extra=t.get("extra"),
            side=_side((e.get("team") or {}).get("id"), home_pid), kind=kind,
            player=(e.get("player") or {}).get("name"), related=(e.get("assist") or {}).get("name"),
            detail=detail or None,
        ))
    return out


def parse_lineups(raw: list[dict[str, Any]], home_pid: str) -> list[Lineup]:
    """Normalise /fixtures `lineups` (formation, coach, XI with grid positions, bench)."""
    def players(lst):
        return [LineupPlayer(name=p["player"].get("name") or "?", number=p["player"].get("number"),
                             pos=p["player"].get("pos"), grid=p["player"].get("grid")) for p in lst or []]
    return [
        Lineup(side=_side((lu.get("team") or {}).get("id"), home_pid), formation=lu.get("formation"),
               coach=(lu.get("coach") or {}).get("name"), start=players(lu.get("startXI")),
               subs=players(lu.get("substitutes")))
        for lu in raw
    ]


def _num(v: Any) -> float | None:
    """'55%' -> 55, '1.23' -> 1.23, None -> None."""
    if v is None:
        return None
    try:
        return float(str(v).rstrip("%"))
    except ValueError:
        return None


def parse_statistics(raw: list[dict[str, Any]], home_pid: str) -> list[StatRow]:
    """Pick the statistics we display, in a fixed order, as home/away pairs."""
    by_side: dict[str, dict[str, Any]] = {}
    for block in raw:
        side = _side((block.get("team") or {}).get("id"), home_pid)
        by_side[side] = {s.get("type"): s.get("value") for s in block.get("statistics") or []}
    if not by_side:
        return []
    rows = []
    for typ, key, label, fmt in FOOTBALL_STATS:
        h, a = _num(by_side.get("home", {}).get(typ)), _num(by_side.get("away", {}).get(typ))
        if h is None and a is None:
            continue
        rows.append(StatRow(key=key, label=label, home=h, away=a, fmt=fmt))
    return rows


def parse_injuries(raw: list[dict[str, Any]], home_pid: str) -> list[Injury]:
    """/injuries?fixture=N -> players out ("Missing Fixture") or doubtful ("Questionable")."""
    out = []
    for r in raw:
        p = r.get("player") or {}
        out.append(Injury(
            side=_side((r.get("team") or {}).get("id"), home_pid), player=p.get("name") or "?",
            status="doubtful" if str(p.get("type", "")).lower().startswith("question") else "out",
            reason=p.get("reason"),
        ))
    return out


def shares_from_players(rows: list[dict[str, Any]], team_id: str) -> dict[str, dict[str, float]]:
    """Season shares per player for one team from /players rows (league statistics only)."""
    stats = {}
    for r in rows:
        name = (r.get("player") or {}).get("name")
        st = next((x for x in r.get("statistics") or [] if str((x.get("team") or {}).get("id")) == str(team_id)), None)
        if not name or not st:
            continue
        g = (st.get("goals") or {})
        stats[name] = ((g.get("total") or 0) + 0.5 * (g.get("assists") or 0), (st.get("games") or {}).get("minutes") or 0)
    tg = sum(v[0] for v in stats.values()) or 1.0
    tm = sum(v[1] for v in stats.values()) or 1.0
    return {n: {"goal_share": round(v[0] / tg, 4), "minutes_share": round(v[1] / tm, 4)} for n, v in stats.items()}


def parse_standings(payload: dict[str, Any]) -> list[StandingGroup]:
    """/standings response -> groups of rows (one group for leagues, several for cups)."""
    groups: list[StandingGroup] = []
    for entry in payload.get("response", []):
        for table in (entry.get("league") or {}).get("standings") or []:
            rows = []
            for r in table:
                allg = r.get("all") or {}
                goals = allg.get("goals") or {}
                rows.append(StandingRow(
                    rank=r.get("rank") or 0, team_provider_id=str(r["team"]["id"]), team=r["team"]["name"],
                    logo_url=r["team"].get("logo"), played=allg.get("played"), win=allg.get("win"),
                    draw=allg.get("draw"), lose=allg.get("lose"), goals_for=goals.get("for"),
                    goals_against=goals.get("against"), points=r.get("points"), form=r.get("form"),
                    description=r.get("description"),
                ))
            name = (table[0].get("group") if table else None) or "Table"
            groups.append(StandingGroup(name=name, rows=rows))
    return groups


def parse_h2h(payload: dict[str, Any], home_pid: str) -> list[H2HMatch]:
    """/fixtures/headtohead response -> finished meetings, newest first."""
    out = []
    for item in payload.get("response", []):
        n = parse_fixture(item)
        if n.state != "post":
            continue
        out.append(H2HMatch(date=n.kickoff_utc, competition=n.competition.name, home=n.home.name,
                            away=n.away.name, home_score=n.home_score, away_score=n.away_score,
                            current_home_was_home=n.home.provider_id == home_pid))
    return sorted(out, key=lambda h: h.date, reverse=True)


class ApiFootballProvider(SportsDataProvider):
    """Fixtures + live scores for every league the API-Football plan covers."""

    sport = "football"
    name = "api-football"
    capabilities = frozenset({"centre", "h2h", "table"})

    def __init__(self, fetcher: CachedFetcher) -> None:
        self.fetcher = fetcher

    async def fixtures_for_date(self, day: date) -> list[NMatch]:
        """GET /fixtures?date=YYYY-MM-DD (UTC). Past days cache long; today/future refresh hourly."""
        ttl = timedelta(days=7) if day < utcnow().date() - timedelta(days=1) else timedelta(hours=1)
        res = await self.fetcher.get_json("/fixtures", {"date": day.isoformat(), "timezone": "UTC"}, ttl=ttl)
        return [parse_fixture(x) for x in res.data.get("response", [])]

    async def live_matches(self) -> list[NMatch]:
        """GET /fixtures?live=all — one call covers every live fixture worldwide."""
        res = await self.fetcher.get_json("/fixtures", {"live": "all"}, ttl=timedelta(seconds=25))
        return [parse_fixture(x) for x in res.data.get("response", [])]

    async def matches_by_ids(self, provider_ids: list[str]) -> list[NMatch]:
        """GET /fixtures?ids=a-b-c (max 20 per call) to pick up final whistles."""
        out: list[NMatch] = []
        for i in range(0, len(provider_ids), 20):
            chunk = "-".join(provider_ids[i : i + 20])
            res = await self.fetcher.get_json("/fixtures", {"ids": chunk}, ttl=timedelta(seconds=25))
            out.extend(parse_fixture(x) for x in res.data.get("response", []))
        return out

    async def match_centre(self, m: Match) -> MatchCentre:
        """GET /fixtures?id=N returns events, lineups and statistics in a single call."""
        res = await self.fetcher.get_json("/fixtures", {"id": m.provider_id}, ttl=centre_ttl(m))
        items = res.data.get("response") or []
        if not items:
            return MatchCentre(stale=res.stale)
        it, home_pid = items[0], m.home_team.provider_id
        injuries: list[Injury] = []
        if m.state == "pre":  # only useful before kick-off; a second call, so skip it otherwise
            inj = await self.fetcher.get_json("/injuries", {"fixture": m.provider_id}, ttl=timedelta(hours=1))
            injuries = parse_injuries(inj.data.get("response") or [], home_pid)
        return MatchCentre(
            events=parse_events(it.get("events") or [], home_pid),
            lineups=parse_lineups(it.get("lineups") or [], home_pid),
            stats=parse_statistics(it.get("statistics") or [], home_pid),
            injuries=injuries,
            referee=(it.get("fixture") or {}).get("referee"),
            stale=res.stale,
        )

    async def head_to_head(self, m: Match, last: int = 10) -> list[H2HMatch]:
        """GET /fixtures/headtohead?h2h=home-away&last=N (cached for a day)."""
        h, a = m.home_team.provider_id, m.away_team.provider_id
        res = await self.fetcher.get_json("/fixtures/headtohead", {"h2h": f"{h}-{a}", "last": last},
                                          ttl=timedelta(days=1))
        return parse_h2h(res.data, h)

    async def standings(self, m: Match) -> list[StandingGroup]:
        """GET /standings?league=&season= (6 h TTL; the table moves only on match days)."""
        if not m.competition.season:
            return []
        res = await self.fetcher.get_json(
            "/standings", {"league": m.competition.provider_id, "season": m.competition.season},
            ttl=timedelta(hours=1) if m.state == "live" else timedelta(hours=6))
        return parse_standings(res.data)

    async def player_shares(self, m: Match, side: str) -> dict[str, dict[str, float]]:
        """GET /players?team=&season= (paged, cached a week): goal-involvement and minutes shares."""
        team = m.home_team if side == "home" else m.away_team
        season = m.competition.season
        if not season:
            return {}
        rows = []
        for page in (1, 2, 3):
            res = await self.fetcher.get_json("/players", {"team": team.provider_id, "season": season, "page": page},
                                              ttl=timedelta(days=7))
            rows.extend(res.data.get("response") or [])
            paging = res.data.get("paging") or {}
            if page >= (paging.get("total") or 1):
                break
        return shares_from_players(rows, team.provider_id)

"""Leagues & teams: standings, fixtures, results and team form."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import competition_out, match_out, team_out
from app.core.db import get_session
from app.data.http import ProviderUnavailable
from app.data.providers.base import Sport
from app.data.registry import get_registry
from app.data.schema import Competition, Match, ModelFit, Team

router = APIRouter(prefix="/api", tags=["leagues"])


def _result(m: Match, team_id: int) -> str | None:
    """W / D / L from one team's point of view (cricket: from the result line)."""
    if m.state != "post":
        return None
    if m.sport == "cricket":
        from app.wallet.settlement import cricket_winner

        w = cricket_winner(m)
        if w in (None, "tie"):
            return "D" if w == "tie" else None
        mine = "home" if m.home_team_id == team_id else "away"
        return "W" if w == mine else "L"
    if m.home_score is None or m.away_score is None:
        return None
    gf, ga = (m.home_score, m.away_score) if m.home_team_id == team_id else (m.away_score, m.home_score)
    return "W" if gf > ga else "L" if gf < ga else "D"


@router.get("/competitions")
async def competitions(sport: Sport = "football", s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Competitions with matches stored, ordered like the match list (top leagues first)."""
    demo = get_registry().demo_active(sport)
    rows = (await s.execute(
        select(Competition, func.count(Match.id))
        .join(Match, Match.competition_id == Competition.id)
        .where(Competition.sport == sport, Match.is_demo.is_(demo))
        .group_by(Competition.id).order_by(Competition.priority, Competition.country, Competition.name))).all()
    return {"sport": sport, "is_demo": demo,
            "competitions": [{**competition_out(c).model_dump(), "matches": n} for c, n in rows]}


@router.get("/competitions/{comp_id}")
async def competition(comp_id: int, s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Table (from the competition's provider), upcoming fixtures and recent results."""
    c = await s.get(Competition, comp_id)
    if c is None:
        raise HTTPException(404, "competition not found")
    fixtures = (await s.scalars(select(Match).where(Match.competition_id == comp_id, Match.state.in_(("pre", "live")))
                                .order_by(Match.kickoff_utc).limit(30))).unique().all()
    results = (await s.scalars(select(Match).where(Match.competition_id == comp_id, Match.state.in_(("post", "off")))
                               .order_by(Match.kickoff_utc.desc()).limit(30))).unique().all()
    table, table_note = [], None
    ref = (results or fixtures or [None])[0]
    if ref is not None:
        reg = get_registry()
        provider = reg.origin(ref)
        if provider is not None and "table" in reg.capabilities(ref):
            try:
                table = [g.model_dump() for g in await provider.standings(ref)]
            except ProviderUnavailable as exc:
                table_note = f"Table unavailable right now ({exc})."
        else:
            table_note = "This competition's data source has no standings."
    return {"competition": competition_out(c).model_dump(), "sport": c.sport, "season": c.season,
            "table": table, "table_note": table_note,
            "fixtures": [match_out(m).model_dump(mode="json") for m in fixtures],
            "results": [match_out(m).model_dump(mode="json") for m in results]}


@router.get("/teams/{team_id}")
async def team(team_id: int, s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Recent results with form, upcoming fixtures, competitions and model ratings."""
    t = await s.get(Team, team_id)
    if t is None:
        raise HTTPException(404, "team not found")
    involved = or_(Match.home_team_id == team_id, Match.away_team_id == team_id)
    results = (await s.scalars(select(Match).where(involved, Match.state == "post")
                               .order_by(Match.kickoff_utc.desc()).limit(15))).unique().all()
    fixtures = (await s.scalars(select(Match).where(involved, Match.state.in_(("pre", "live")))
                                .order_by(Match.kickoff_utc).limit(10))).unique().all()
    form = [r for r in (_result(m, team_id) for m in results) if r][:10]
    comps = {m.competition.id: m.competition for m in [*results, *fixtures]}
    ratings = await _ratings(s, t, [*results, *fixtures])
    return {"team": team_out(t).model_dump(), "sport": t.sport,
            "form": "".join(form), "record": {k: form.count(k) for k in "WDL"},
            "competitions": [competition_out(c).model_dump() for c in comps.values()],
            "results": [{**match_out(m).model_dump(mode="json"), "result": _result(m, team_id)} for m in results],
            "fixtures": [match_out(m).model_dump(mode="json") for m in fixtures], "ratings": ratings}


async def _ratings(s: AsyncSession, t: Team, matches: list[Match]) -> dict[str, Any] | None:
    """Model strengths for the team from the latest fit of its league, if one exists."""
    from app.models.team_names import resolve

    if not matches:
        return None
    m = matches[0]
    if t.sport == "football":
        from app.models.service import latest_fit, league_for_match

        lg = league_for_match(m)
        fit = await latest_fit(s, lg) if lg else None
        if fit is None:
            return None
        known = set(fit.params["dc"]["teams"]) | set(fit.params["elo"]["ratings"])
        name = resolve(t.name, known)
        if name is None:
            return None
        teams = fit.params["dc"]["teams"]
        i = teams.index(name) if name in teams else None
        return {"model": fit.version, "elo": fit.params["elo"]["ratings"].get(name),
                "attack": fit.params["dc"]["attack"][i] if i is not None else None,
                "defence": fit.params["dc"]["defence"][i] if i is not None else None,
                "note": "Dixon-Coles attack (higher scores more) and defence (higher concedes more), log scale."}
    if t.sport == "basketball":
        from app.models import basketball_service as bbs

        lg = bbs.league_for(m)
        fit = await bbs.latest_fit(s, lg) if lg else None
        if fit is None:
            return None
        p = fit.params["bb"]
        name = resolve(t.name, set(p["teams"]))
        if name is None:
            return None
        i = p["teams"].index(name)
        return {"model": fit.version, "net_rating": round(p["o"][i] + p["d"][i], 2), "offence": p["o"][i],
                "defence": p["d"][i], "note": "Points per game above / below league average."}
    fit = await s.scalar(select(ModelFit).where(ModelFit.league.like("CRICKET:%")).order_by(ModelFit.id.desc()).limit(1))
    if fit is None:
        return None
    teams = fit.params.get("teams", {})
    name = resolve(t.name, set(teams))
    if name is None:
        return None
    tr = teams[name]
    return {"model": fit.version, "batting": tr["bat_r"], "bowling": round(1 / tr["bowl_r"], 4),
            "note": "Run-rate multipliers vs an average team (above 1 is stronger)."}

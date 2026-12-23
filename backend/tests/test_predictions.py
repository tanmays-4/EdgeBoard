"""Fitting from stored history, prediction payload, freezing at kick-off, API availability."""

from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.time import utcnow
from app.data import repository as repo
from app.data.providers.base import NCompetition, NMatch, NTeam
from app.data.schema import PredictionRow
from app.models import service as models
from app.models.demo_history import ensure_demo_history


async def test_fit_predict_freeze_and_invalidate(sessions, monkeypatch):
    async with sessions() as s:
        assert await ensure_demo_history(s, utcnow().date()) > 1000
        fit = await models.fit_league(s, "DEMO", n_boot=8)
        assert fit is not None and len(fit.bootstrap["home"]) == 8
        pay = models.predict_from_fit(fit, "Port Calder", "Kestrel City")
        x = pay["1x2"]["blend"]
        assert abs(sum(x.values()) - 1) < 1e-9 and pay["sigma"]["1x2.home"] > 0
        assert pay["teams"]["home"]["known"] and not pay["warnings"]
        assert models.predict_from_fit(fit, "Nobody United", "Kestrel City")["warnings"]

        kick = utcnow() + timedelta(hours=2)
        n = NMatch(sport="football", provider="demo", provider_id="demo-x", is_demo=True,
                   competition=NCompetition("demo-showcase", "Global Showcase (Demo)", priority=1),
                   home=NTeam("demo-Port Calder", "Port Calder"), away=NTeam("demo-Kestrel City", "Kestrel City"),
                   kickoff_utc=kick, state="pre", status_short="NS")
        (m,) = await repo.upsert_matches(s, [n])
        await s.commit()
        payload, reason, frozen = await models.prediction_for(s, m)
        assert payload and reason is None and frozen
        first = (await s.get(PredictionRow, m.id)).computed_at

        await models.invalidate(s, m.id)            # lineups changed before kick-off -> recompute
        await s.commit()
        assert await s.get(PredictionRow, m.id) is None
        await models.prediction_for(s, m)

        # After kick-off a newer fit must not replace the frozen pre-match forecast.
        monkeypatch.setattr("app.models.service.utcnow", lambda: kick + timedelta(minutes=30))
        await models.fit_league(s, "DEMO", n_boot=2)
        again, _, frozen = await models.prediction_for(s, m)
        row = await s.get(PredictionRow, m.id)
        assert frozen and row.computed_at <= kick and row.fit_id == fit.id
        assert again["1x2"] == payload["1x2"] and again["fit_id"] == fit.id
        await models.invalidate(s, m.id)            # too late: stays frozen
        assert (await s.scalars(select(PredictionRow))).all()
        assert first <= kick


def test_prediction_endpoint_availability():
    from app.main import create_app

    with TestClient(create_app()) as c:
        from app.jobs.scheduler import ensure_models

        c.portal.call(ensure_models)
        foot = c.get("/api/matches", params={"sport": "football"}).json()
        mid = (foot["live"] or foot["groups"][0]["matches"])[0]["id"]
        r = c.get(f"/api/matches/{mid}/prediction").json()
        assert r["available"] and "1x2" in r["prediction"]
        bb = c.get("/api/matches", params={"sport": "basketball"}).json()
        bid = (bb["live"] or bb["groups"][0]["matches"])[0]["id"]
        r = c.get(f"/api/matches/{bid}/prediction").json()
        assert r["available"] and set(r["prediction"]["markets"]["ml"]) == {"home", "away"}
        assert any(f["league"] == "DEMO" for f in c.get("/api/models").json()["fits"])

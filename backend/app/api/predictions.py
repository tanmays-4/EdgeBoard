"""Prediction endpoints: per-match model output (pre-match + in-play) and model status."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.time import as_aware_utc
from app.data import repository as repo
from app.data.schema import ModelFit
from app.models import service as models
from app.models.model_registry import load

router = APIRouter(prefix="/api", tags=["predictions"])


@router.get("/matches/{match_id}/prediction")
async def match_prediction(match_id: int, s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Pre-match probabilities for every market with bootstrap sigma, plus live win probability when in play.

    Probabilities, not guarantees. Odds, EV and the bet score arrive in step 4.
    """
    m = await repo.get_match(s, match_id)
    if m is None:
        raise HTTPException(404, "match not found")
    payload, reason, frozen = await models.prediction_for(s, m)
    if payload is None:
        return {"available": False, "reason": reason}
    from app.scoring.service import odds_summary

    board = await odds_summary(s, m.id)
    return {
        "available": True,
        "frozen_at_kickoff": frozen and m.state != "pre",
        "prediction": {k: v for k, v in payload.items() if k != "calibration_tables"},
        "live": await models.live_view(s, m, payload),
        "odds": board,
    }


@router.get("/models")
async def model_status(s: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Active model configuration, promotion history and the latest fit per league."""
    reg = load()
    fits = (await s.scalars(select(ModelFit).order_by(ModelFit.fitted_at.desc()))).all()
    latest: dict[str, ModelFit] = {}
    for f in fits:
        latest.setdefault(f.league, f)
    return {
        "active": reg.get("active"),
        "promotions": reg.get("history", [])[-10:],
        "backtests": reg.get("backtests", {}),
        "fits": [{"league": f.league, "version": f.version, "fitted_at": as_aware_utc(f.fitted_at).isoformat(),
                  "trained_matches": f.trained_matches, "history_to": f.params.get("history_to"),
                  "xg_coverage": f.params.get("xg_coverage"), "bootstrap": len(f.bootstrap.get("home", []))}
                 for f in latest.values()],
    }

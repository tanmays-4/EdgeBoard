"""Cricsheet (https://cricsheet.org) ball-by-ball ingestion -> fitted cricket model tables.

Downloads a Cricsheet JSON zip (e.g. ipl_json.zip, t20s_male_json.zip) once to
data/cricsheet/ (re-downloaded only when older than a week), then counts every legal
delivery by (innings, phase, wicket bucket, outcome) and fits:

  tables     smoothed outcome probabilities: (counts + 200 * prior) / (n + 200)
  p_extra    wides + no-balls per legal ball
  teams      bat_r  = runs scored per ball / expected runs per ball (expected from the tables
                      for the same innings, phase and bucket), shrunk toward 1 with 8,000 balls
             bat_w  = wickets lost per ball / expected, shrunk likewise
             bowl_r, bowl_w the same from the bowling side (last two years weighted 1, older 0.2).
             The heavy shrinkage is deliberate: out of sample (IPL 2024+, 213 matches) lighter
             shrinkage made the model worse than a coin flip; this setting matches it (log loss
             0.693) with 54% accuracy. Team strength carries little signal in T20 leagues.
  venues     runs per ball at the venue / overall, shrunk with 1,200 balls
  toss       how often the toss winner chose to field, and won

CLI:  python -m app.models.cricsheet --file ipl_json.zip --format t20
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import logging
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np

from app.models.cricket import FORMATS, OUTCOMES, RUNS, CricketModel, default_tables

log = logging.getLogger(__name__)
DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "cricsheet"
BASE = "https://cricsheet.org/downloads/"
PRIOR_STRENGTH = 200.0


def download(name: str, max_age_days: int = 7) -> Path:
    """Fetch a Cricsheet zip into data/cricsheet/ unless a fresh copy exists (one request)."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = DATA_DIR / name
    if path.exists() and datetime.now().timestamp() - path.stat().st_mtime < max_age_days * 86400:
        return path
    with httpx.Client(timeout=60, follow_redirects=True,
                      headers={"User-Agent": "EdgeBoard/0.1 (educational sports data app)"}) as c:
        r = c.get(BASE + name)
        r.raise_for_status()
    path.write_bytes(r.content)
    return path


def _phase(ball_index: int, fmt: str) -> int:
    pp, mid = FORMATS[fmt]["phases"]
    return 0 if ball_index < pp else 1 if ball_index < mid else 2


def matches_from_zip(path: Path, fmt: str) -> list[dict]:
    """Parse every limited-overs match of the given format from a Cricsheet JSON zip."""
    want = {"t20": ("T20", "IT20"), "odi": ("ODI", "ODM")}[fmt]
    out = []
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if not name.endswith(".json"):
                continue
            try:
                d = json.loads(z.read(name))
            except (ValueError, KeyError):
                continue
            info = d.get("info", {})
            if info.get("match_type") not in want or len(d.get("innings", [])) < 1:
                continue
            out.append(d)
    return out


def fit(matches: list[dict], fmt: str = "t20", today: date | None = None, *, shrink: float = 8000.0,
        recent_years: float = 2.0, old_weight: float = 0.2) -> CricketModel:
    """Fit outcome tables, extras rate, team multipliers, venue factors and toss stats."""
    today = today or date.today()
    prior = default_tables(fmt)
    counts = np.zeros((2, 3, 3, 7))
    extras = legal = 0
    raw: list[tuple] = []   # (inn, phase, bucket, outcome, bat, bowl, venue, weight)
    toss_field = toss_win = toss_n = 0
    for d in matches:
        info = d["info"]
        try:
            day = date.fromisoformat(info["dates"][0])
        except (KeyError, ValueError):
            continue
        weight = 1.0 if day >= today - timedelta(days=int(recent_years * 365)) else old_weight
        teams = info.get("teams", [])
        venue = info.get("venue", "")
        toss = info.get("toss", {})
        winner = (info.get("outcome") or {}).get("winner")
        if toss.get("winner") and winner:
            toss_n += 1
            toss_field += toss.get("decision") == "field"
            toss_win += toss["winner"] == winner
        for inn_i, inn in enumerate(d["innings"][:2]):
            if inn.get("super_over"):
                continue
            bat = inn.get("team")
            bowl = next((t for t in teams if t != bat), None)
            wk = 0
            b = 0
            for over in inn.get("overs", []):
                for dl in over.get("deliveries", []):
                    ex = dl.get("extras", {})
                    if "wides" in ex or "noballs" in ex:
                        extras += 1
                        if "wides" in ex:
                            continue
                    runs = dl.get("runs", {}).get("batter", 0)
                    out_cls = 6 if dl.get("wickets") else {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 4, 6: 5}.get(runs, 5)
                    ph = _phase(b, fmt)
                    bk = min(wk // 3, 2)
                    counts[inn_i, ph, bk, out_cls] += 1
                    raw.append((inn_i, ph, bk, out_cls, bat, bowl, venue, weight))
                    legal += 1
                    b += 1
                    wk += len(dl.get("wickets", []))
    n = counts.sum(axis=-1, keepdims=True)
    tables = (counts + PRIOR_STRENGTH * prior) / (n + PRIOR_STRENGTH)
    exp_runs = (tables * RUNS).sum(axis=-1)
    exp_w = tables[..., 6]
    acc = defaultdict(lambda: np.zeros(6))   # bat: runs, exp_runs, w, exp_w, balls_w ; same for bowl
    ven = defaultdict(lambda: np.zeros(3))
    for inn_i, ph, bk, oc, bat, bowl, venue, w in raw:
        er, ew = exp_runs[inn_i, ph, bk], exp_w[inn_i, ph, bk]
        r_, w_ = RUNS[oc], float(oc == 6)
        acc[("bat", bat)] += w * np.array([r_, er, w_, ew, 1.0, 0.0])
        acc[("bowl", bowl)] += w * np.array([r_, er, w_, ew, 1.0, 0.0])
        ven[venue] += np.array([r_, er, 1.0])
    teams: dict[str, dict[str, float]] = defaultdict(lambda: {"bat_r": 1.0, "bat_w": 1.0, "bowl_r": 1.0,
                                                              "bowl_w": 1.0, "n": 0})
    K = shrink
    for (side, name), (rs, er, ws, ew, balls, _) in acc.items():
        if not name:
            continue
        rr = (rs + K * er / max(balls, 1)) / (er + K * er / max(balls, 1))
        wr = (ws + K * ew / max(balls, 1)) / (ew + K * ew / max(balls, 1))
        t = teams[name]
        t[f"{side}_r"], t[f"{side}_w"] = round(float(rr), 4), round(float(wr), 4)
        t["n"] = int(max(t["n"], balls))
    venues = {v: round(float((rs + 1200 * er / max(b, 1)) / (er + 1200 * er / max(b, 1))), 4)
              for v, (rs, er, b) in ven.items() if v and b >= 120}
    model = CricketModel(fmt=fmt, tables=tables, p_extra=round(extras / max(legal, 1), 4), teams=dict(teams),
                         venues=venues, source="cricsheet", matches=len(matches))
    model.toss = {"field_rate": round(toss_field / toss_n, 3) if toss_n else None,  # type: ignore[attr-defined]
                  "toss_winner_won": round(toss_win / toss_n, 3) if toss_n else None, "n": toss_n}
    return model


async def ingest(files: list[str], fmt: str) -> None:
    """Download, fit and store the model as ModelFit(league='CRICKET:<FMT>')."""
    from app.core import db
    from app.data.schema import ModelFit

    db.init_engine()
    await db.create_all()
    matches = []
    for f in files:
        path = await asyncio.to_thread(download, f)
        ms = await asyncio.to_thread(matches_from_zip, path, fmt)
        print(f"{f}: {len(ms)} {fmt.upper()} matches")
        matches.extend(ms)
    model = await asyncio.to_thread(fit, matches, fmt)
    params = model.to_json()
    params["toss"] = getattr(model, "toss", None)
    async with db.session_factory()() as s:
        s.add(ModelFit(league=f"CRICKET:{fmt.upper()}", version="mc-v1", trained_matches=len(matches),
                       params=params, bootstrap={}))
        await s.commit()
    rpo = float((model.tables[0, :, 0] * RUNS).sum(axis=-1).mean() * 6)
    print(f"fitted on {len(matches)} matches · {len(model.teams)} teams · {len(model.venues)} venues · "
          f"p_extra {model.p_extra} · toss {params['toss']} · bucket-0 run rate ~{rpo:.1f} rpo")


def evaluate(matches: list[dict], fmt: str, split: date, sims: int = 2000, **fit_kw) -> dict:
    """Out-of-sample check: fit on matches before `split`, predict later ones with the actual
    batting order and venue; log loss and Brier vs a 50/50 coin flip."""
    from app.models.cricket import simulate_match

    def day(d):
        return date.fromisoformat(d["info"]["dates"][0])

    train = [d for d in matches if day(d) < split]
    test = [d for d in matches if day(d) >= split]
    model = fit(train, fmt, today=split, **fit_kw)
    ps, ys = [], []
    for d in test:
        info = d["info"]
        winner = (info.get("outcome") or {}).get("winner")
        if not winner or len(d["innings"]) < 2:
            continue
        first, second = d["innings"][0]["team"], d["innings"][1]["team"]
        out = simulate_match(model, first, second, venue=info.get("venue"), first="home", n=sims, seed=len(ps))
        ps.append(out["p_home"])
        ys.append(1.0 if winner == first else 0.0)
    p, y = np.clip(np.array(ps), 1e-4, 1 - 1e-4), np.array(ys)
    ll = float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())
    return {"train": len(train), "test": len(p), "log_loss": round(ll, 4), "coin_flip_log_loss": round(float(np.log(2)), 4),
            "brier": round(float(((p - y) ** 2).mean()), 4), "accuracy": round(float(((p > 0.5) == (y == 1)).mean()), 3)}


def main() -> None:
    ap = argparse.ArgumentParser(description="Fit the cricket simulator from Cricsheet ball-by-ball data.")
    ap.add_argument("--file", nargs="+", default=["ipl_json.zip"], help="Cricsheet zip name(s) under /downloads/")
    ap.add_argument("--format", default="t20", choices=["t20", "odi"])
    ap.add_argument("--evaluate", metavar="YYYY-MM-DD", help="instead of storing a fit, score matches from this date")
    a = ap.parse_args()
    if a.evaluate:
        ms = []
        for f in a.file:
            ms.extend(matches_from_zip(download(f), a.format))
        print(evaluate(ms, a.format, date.fromisoformat(a.evaluate)))
        return
    asyncio.run(ingest(a.file, a.format))


if __name__ == "__main__":
    main()

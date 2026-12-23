"""Model registry with a promotion gate.

config/model_registry.json (committed with the code) keeps the *active* model configuration (Elo K and home
advantage, Dixon-Coles xi / xG weight / ridge, blend weight) with the backtest that
justified it, plus a history of every promotion attempt. A candidate replaces the
active configuration only if, on the same walk-forward test window, it has a lower
RPS and no worse log loss for the blended 1X2 forecast.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.models.config import models_config

REGISTRY_PATH = Path(__file__).resolve().parents[2] / "config" / "model_registry.json"


@dataclass(frozen=True)
class ModelParams:
    elo_k: float
    elo_home: float
    elo_regression: float
    xi: float
    xg_weight: float
    l2: float
    dc_weight: float

    @property
    def version(self) -> str:
        return (f"elo{self.elo_k:g}h{self.elo_home:g}-dc{self.xi:g}x{self.xg_weight:g}"
                f"r{self.l2:g}-w{self.dc_weight:g}")


def default_params() -> ModelParams:
    c = models_config()
    return ModelParams(c.elo.k, c.elo.home_advantage, c.elo.season_regression,
                       c.dc.xi, c.dc.xg_weight, c.dc.l2, c.dc_weight)


def load(path: Path = REGISTRY_PATH) -> dict:
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {"active": None, "history": [], "backtests": {}}


def active_params(path: Path = REGISTRY_PATH) -> ModelParams:
    """The promoted configuration, or the config-file defaults when nothing was promoted yet."""
    a = load(path).get("active")
    return ModelParams(**a["params"]) if a else default_params()


def better(candidate: dict, baseline: dict, tol: float = 1e-4) -> bool:
    """Gate: strictly lower RPS (by more than `tol`) and log loss not worse (within `tol`)."""
    return candidate["rps"] < baseline["rps"] - tol and candidate["log_loss"] <= baseline["log_loss"] + tol


def record(candidate: ModelParams, cand_metrics: dict, base_metrics: dict, window: dict,
           promote: bool, path: Path = REGISTRY_PATH) -> bool:
    """Log the comparison; make the candidate active when it passes the gate and promotion was asked."""
    reg = load(path)
    passed = better(cand_metrics, base_metrics)
    now = datetime.now(UTC).isoformat()
    reg["history"].append({"at": now, "version": candidate.version, "params": asdict(candidate),
                           "candidate": cand_metrics, "baseline": base_metrics, "window": window,
                           "passed": passed, "promoted": passed and promote})
    if passed and promote:
        reg["active"] = {"version": candidate.version, "promoted_at": now, "params": asdict(candidate),
                         "metrics": cand_metrics, "window": window}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(reg, indent=2))
    return passed and promote


def save_backtest_summary(league: str, summary: dict, path: Path = REGISTRY_PATH) -> None:
    """Keep the latest backtest headline per league (shown next to predictions)."""
    reg = load(path)
    reg.setdefault("backtests", {})[league] = summary
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(reg, indent=2))

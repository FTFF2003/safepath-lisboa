"""Parameters for safepath_core built from the application settings (config/base.yaml + profile)."""

from __future__ import annotations

from safepath_core.params import RoutingParams, ScoringParams

from app.core.config import Settings


def _cfg(s: Settings) -> dict:
    return s.model_dump(by_alias=True)


def scoring_params(s: Settings, mode: str | None = None) -> ScoringParams:
    return ScoringParams.from_dict(_cfg(s), mode)


def routing_params(s: Settings, mode: str | None = None) -> RoutingParams:
    return RoutingParams.from_dict(_cfg(s), mode)

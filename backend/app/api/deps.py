"""Shared request helpers for the API."""

from fastapi import HTTPException, Request


def require_network(request: Request):
    """The loaded network service, or 503 with the reason (e.g. the profile's data are not built yet)."""
    svc = getattr(request.app.state, "network", None)
    if svc is None:
        reason = getattr(request.app.state, "network_error", "network not loaded")
        raise HTTPException(status_code=503, detail=f"Network data not available for this profile: {reason}")
    return svc

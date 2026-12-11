"""Require the explicitly configured Vercel access boundary for hosted requests.

Vercel Authentication must protect *all* deployments, including production, in
the project settings before this mode is enabled. Environment flags are an
operator assertion of that checked setting, not a replacement for it. Request
headers never establish identity. The local application keeps its loopback
access rules and does not use this mode.
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse

from . import database


def allowed_origins() -> set[str]:
    """Accept exact HTTPS origins only; no wildcard or path-based trust."""
    origins = set()
    values = os.environ.get("JF_ALLOWED_ORIGINS", "").split(",")
    if os.environ.get("VERCEL") == "1":
        # These are deployment environment values, never request headers. Each
        # generated URL remains an exact origin, with no *.vercel.app wildcard.
        for key in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
            host = os.environ.get(key, "").strip()
            if host:
                values.append("https://" + host)
    for value in values:
        origin = value.strip().lower()
        if not origin:
            continue
        try:
            parsed = urlsplit(origin)
            port = parsed.port
        except ValueError:
            return set()
        if (parsed.scheme != "https" or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.path or parsed.query or parsed.fragment
                or "*" in parsed.netloc or port == 0):
            return set()
        origins.add(origin)
    return origins


def authorize(request: Request, expected_origin: str | None) -> JSONResponse | None:
    """Set the owner flag only behind the configured hosted access boundary.

    Call this after the existing Host and same-origin checks, before invoking
    any route or callback. Return a denial response directly from middleware.
    The protected Vercel deployment rejects signed-out traffic before it reaches
    this application. A bare environment flag or forwarded identity header is
    insufficient outside that explicitly selected production configuration.
    """
    request.state.owner_authenticated = False
    if not database.hosted():
        return None

    if (os.environ.get("JF_AUTH_MODE") != "vercel"
            or os.environ.get("VERCEL") != "1"
            or os.environ.get("JF_VERCEL_PROTECTION") != "all"):
        return JSONResponse(
            {"detail": "Hosted access is not configured. Protect all Vercel deployments before enabling this workspace."},
            status_code=503,
        )

    allowed = allowed_origins()
    if not allowed:
        return JSONResponse(
            {"detail": "Configure the exact HTTPS address for this hosted workspace."},
            status_code=503,
        )
    if request.url.scheme != "https" or expected_origin not in allowed:
        return JSONResponse({"detail": "Unrecognized hosted workspace address."}, status_code=403)

    request.state.owner_authenticated = True
    return None

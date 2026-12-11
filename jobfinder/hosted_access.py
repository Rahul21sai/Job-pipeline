"""Owner checks shared by local-only workflows and the hosted private workspace."""

from __future__ import annotations

from ipaddress import ip_address
import os

from fastapi import HTTPException, Request


def is_hosted() -> bool:
    return os.environ.get("JF_HOSTED", "").strip().lower() in {"1", "true", "yes"}


def require_owner(request: Request) -> str:
    """Return the request origin only after its trusted owner boundary is verified.

    The hosted authentication middleware sets the state flag. A client-supplied
    header, cookie name, forwarded address or loopback Host cannot substitute for
    that verification. Local workflows retain their existing two-sided loopback
    requirement.
    """
    host = request.url.hostname or ""
    try:
        port = request.url.port
    except ValueError:
        raise HTTPException(403, "Open this action from the workspace.") from None
    authority = f"[{host}]" if ":" in host else host
    if port is not None and port != {"http": 80, "https": 443}.get(request.url.scheme):
        authority += f":{port}"
    origin = f"{request.url.scheme}://{authority}"
    if is_hosted():
        if (getattr(request.state, "owner_authenticated", None) is not True
                or request.url.scheme != "https"):
            raise HTTPException(403, "Sign in to your private RoleTrail workspace.")
        supplied = request.headers.getlist("origin")
        if len(supplied) > 1 or (supplied and supplied[0] != origin):
            raise HTTPException(403, "Open this action in your private RoleTrail workspace.")
        return origin
    try:
        if (request.client and ip_address(request.client.host).is_loopback
                and (host == "localhost" or ip_address(host).is_loopback)):
            return origin
    except ValueError:
        pass
    raise HTTPException(403, "Open this workspace on this computer.")

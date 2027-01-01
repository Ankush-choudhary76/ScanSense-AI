"""Fail-closed, single-owner access for a synthetic-data demonstration."""
import base64
import binascii
import hmac
import os

from fastapi import Request
from starlette.responses import JSONResponse


async def demo_access(request: Request, call_next):
    if request.url.path == "/healthz" and request.method == "GET":
        return await call_next(request)

    password = os.getenv("SCANSENSE_DEMO_PASSWORD", "")
    if len(password) < 32 or password.lower().startswith(("replace_", "your_")):
        return JSONResponse(
            {"detail": "Private demo access is not configured"}, status_code=503,
            headers={"Cache-Control": "no-store"},
        )

    authorization = request.headers.get("authorization", "")
    scheme, _, payload = authorization.partition(" ")
    authorized = False
    if scheme.lower() == "basic" and len(payload) <= 4096:
        try:
            decoded = base64.b64decode(payload, validate=True)
            username, separator, supplied = decoded.partition(b":")
            authorized = bool(separator) and hmac.compare_digest(
                username, b"demo"
            ) and hmac.compare_digest(supplied, password.encode("utf-8"))
        except (ValueError, binascii.Error):
            pass
    if not authorized:
        return JSONResponse(
            {"detail": "Private demo login required"}, status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="ScanSense private demo", charset="UTF-8"',
                     "Cache-Control": "no-store"},
        )

    # Same-origin frontend only. Refuse cross-origin browser writes to prevent CSRF.
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        allowed_origin = os.getenv("SCANSENSE_DEMO_ORIGIN", "http://127.0.0.1:8000").rstrip("/")
        if (origin and origin != allowed_origin) or request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "Cross-origin request rejected"}, status_code=403,
                                headers={"Cache-Control": "no-store"})

    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response

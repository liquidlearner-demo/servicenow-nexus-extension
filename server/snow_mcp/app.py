"""ASGI entry point with bearer-token auth.

Run with:  uvicorn snow_mcp.app:app --host 0.0.0.0 --port 8385

Nexus connectors authenticate with a bearer token; this middleware rejects
anything that doesn't present AUTH_TOKEN. Keep the token in env, never in code.
"""

from __future__ import annotations

import os
from pathlib import Path


def _load_dotenv() -> None:
    """Load KEY=VALUE pairs from .env (cwd or repo server/ dir) into os.environ.

    Values already exported in the shell win. No shell sourcing required —
    quoting/special characters in values are safe here.
    """
    candidates = (Path.cwd() / ".env", Path(__file__).resolve().parent.parent / ".env")
    for env_file in candidates:
        if not env_file.is_file():
            continue
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))
        break


_load_dotenv()

from snow_mcp.server import mcp  # noqa: E402  (needs env loaded first)


class BearerAuthMiddleware:
    def __init__(self, app, token: str):
        self.app = app
        self.token = token

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            if headers.get("authorization") != f"Bearer {self.token}":
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [(b"content-type", b"application/json")],
                    }
                )
                await send(
                    {
                        "type": "http.response.body",
                        "body": b'{"error": "unauthorized"}',
                    }
                )
                return
        await self.app(scope, receive, send)


_token = os.environ.get("AUTH_TOKEN")
if not _token:
    raise RuntimeError("AUTH_TOKEN must be set — refusing to start unauthenticated.")

# host="0.0.0.0" keeps DNS-rebinding protection off — this server sits behind a
# tunnel/reverse proxy, so Host headers won't match the bind address.
app = BearerAuthMiddleware(mcp.streamable_http_app(host="0.0.0.0"), _token)

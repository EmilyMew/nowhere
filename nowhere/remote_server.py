"""Authenticated Streamable HTTP gateway to the original Nowhere stdio server."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from fastmcp.server.auth import RemoteAuthProvider
from fastmcp.server.auth.providers.jwt import JWTVerifier
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware import Middleware
from fastmcp.server.proxy import FastMCPProxy
from pydantic import AnyHttpUrl
from starlette.datastructures import Headers
from starlette.middleware import Middleware as ASGIMiddleware
from starlette.responses import JSONResponse


class CheckOrigin:
    """Server-to-server MCP requests may omit Origin; browser requests must match."""

    def __init__(self, app, origin: str):
        self.app = app
        self.origin = origin

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            origins = Headers(scope=scope).getlist("origin")
            if origins and origins != [self.origin]:
                await JSONResponse({"error": "Invalid Origin"}, status_code=403)(
                    scope, receive, send
                )
                return
        await self.app(scope, receive, send)


def _url(name: str, *, origin: bool = False) -> str:
    value = os.environ[name]
    url = AnyHttpUrl(value)
    if url.username or url.password or url.query or url.fragment:
        raise ValueError(f"{name} must be a URL without credentials, query or fragment")
    if url.scheme != "https" and url.host not in {"localhost", "127.0.0.1", "[::1]"}:
        raise ValueError(f"{name} requires HTTPS outside loopback")
    if origin and url.path not in (None, "/"):
        raise ValueError(f"{name} must contain only the public origin")
    return value.rstrip("/") if origin else value


def _travelers() -> dict[str, str]:
    travelers = json.loads(os.environ["NOWHERE_TRAVELERS"])
    if not isinstance(travelers, dict) or not travelers:
        raise ValueError(
            "NOWHERE_TRAVELERS must map OAuth subjects to local save names"
        )
    for subject, alias in travelers.items():
        if (
            not subject
            or not isinstance(alias, str)
            or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", alias)
        ):
            raise ValueError("Invalid subject or local save name in NOWHERE_TRAVELERS")
    if len(set(travelers.values())) != len(travelers):
        raise ValueError("Each subject needs its own local save name")
    return travelers


class TravelerVerifier(JWTVerifier):
    def __init__(self, travelers: dict[str, str], **kwargs):
        super().__init__(**kwargs)
        self.travelers = travelers

    async def verify_token(self, token):
        verified = await super().verify_token(token)
        if verified is None:
            return None
        subject = verified.claims.get("sub")
        if not isinstance(subject, str) or subject not in self.travelers:
            return None
        expiry = verified.claims.get("exp")
        now = time.time()
        if not isinstance(expiry, (int, float)) or not now < expiry < float("inf"):
            return None
        valid_from = verified.claims.get("nbf", 0)
        if not isinstance(valid_from, (int, float)) or not valid_from <= now:
            return None
        return verified


def _subject() -> str:
    token = get_access_token()
    if token is None:
        raise RuntimeError("No authenticated traveler")
    return token.claims["sub"]


def _worker(home: Path) -> Client:
    # Explicitly forward game settings only. Set the save paths before game imports.
    names = (
        "NOWHERE_DATA",
        "NOWHERE_SEED",
        "NOWHERE_COTRAVEL",
        "NOWHERE_QWEATHER_KEY",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
    )
    env = {key: os.environ[key] for key in names if key in os.environ}
    env.update(NOWHERE_HOME=str(home), NOWHERE_POSTER_DIR=str(home / "postcard-images"))
    return Client(
        StdioTransport(
            command=sys.executable,
            args=["-I", "-m", "nowhere.server"],
            cwd=str(home),
            env=env,
            keep_alive=False,
        ),
        init_timeout=90,
    )


def create_app():
    """Load deployment configuration and build an ASGI app (one POSIX worker)."""
    import fcntl

    public = _url("NOWHERE_PUBLIC_URL", origin=True)
    issuer = _url("NOWHERE_OAUTH_ISSUER")
    travelers = _travelers()
    root = (
        Path(os.environ.get("NOWHERE_REMOTE_HOME", "~/.nowhere-remote"))
        .expanduser()
        .resolve()
    )
    verifier = TravelerVerifier(
        travelers,
        issuer=issuer,
        audience=public + "/mcp",
        algorithm="RS256",
        jwks_uri=_url("NOWHERE_JWKS_URI"),
        required_scopes=os.environ.get("NOWHERE_OAUTH_SCOPES", "").split(),
    )
    auth = RemoteAuthProvider(
        token_verifier=verifier,
        authorization_servers=[AnyHttpUrl(issuer)],
        base_url=public,
        resource_name="Nowhere",
    )
    clients: dict[str, Client] = {}
    locks = {subject: asyncio.Lock() for subject in travelers}

    @asynccontextmanager
    async def lifespan(server):
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (root / ".gateway.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("Another gateway owns NOWHERE_REMOTE_HOME") from exc
            async with AsyncExitStack() as stack:
                try:
                    for subject, alias in travelers.items():
                        home = root / "travelers" / alias
                        home.mkdir(mode=0o700, parents=True, exist_ok=True)
                        clients[subject] = await stack.enter_async_context(
                            _worker(home)
                        )
                    yield
                finally:
                    clients.clear()

    class SerializeTraveler(Middleware):
        async def on_call_tool(self, context, call_next):
            async with locks[_subject()]:
                return await call_next(context)

    server = FastMCPProxy(
        name="nowhere",
        auth=auth,
        lifespan=lifespan,
        client_factory=lambda: clients[_subject()],
        middleware=[SerializeTraveler()],
    )

    @server.custom_route("/healthz", methods=["GET"])
    async def health(request):
        try:
            async with asyncio.timeout(4):
                checks = await asyncio.gather(
                    *(client.ping() for client in clients.values()),
                    return_exceptions=True,
                )
                ready = len(checks) == len(travelers) and all(
                    ok is True for ok in checks
                )
        except TimeoutError:
            ready = False
        return JSONResponse(
            {"status": "ok" if ready else "unavailable"},
            status_code=200 if ready else 503,
        )

    return server.http_app(
        path="/mcp",
        transport="streamable-http",
        json_response=True,
        stateless_http=True,
        middleware=[ASGIMiddleware(CheckOrigin, origin=public)],
    )


def main():
    import uvicorn

    parser = argparse.ArgumentParser(description="Nowhere remote MCP server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    args = parser.parse_args()
    uvicorn.run(create_app(), host=args.host, port=args.port)


if __name__ == "__main__":
    main()

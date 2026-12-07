"""Loopback integration: real HTTP, signed JWTs/JWKS and original stdio game workers."""

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack, asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import httpx
from authlib.jose import JsonWebKey
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from fastmcp.server.auth.providers.jwt import RSAKeyPair


@asynccontextmanager
async def gateway(env, url, log):
    with log.open("a") as output:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "nowhere.remote_server",
            "--port",
            url.split(":")[-1],
            env=env,
            stdout=output,
            stderr=output,
        )
        try:
            async with httpx.AsyncClient(trust_env=False) as http:
                deadline = time.monotonic() + 120
                while proc.returncode is None and time.monotonic() < deadline:
                    try:
                        if (await http.get(url + "/healthz")).status_code == 200:
                            break
                    except httpx.ConnectError:
                        pass
                    await asyncio.sleep(0.2)
                else:
                    raise RuntimeError(log.read_text()[-4000:])
                yield http
        finally:
            if proc.returncode is None:
                proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=15)
            except TimeoutError:
                proc.kill()
                await proc.wait()


class RemoteJourneyTest(unittest.IsolatedAsyncioTestCase):
    async def test_two_travelers_and_restart(self):
        pair = RSAKeyPair.generate()
        public_key = JsonWebKey.import_key(pair.public_key, {"kid": "test"}).as_dict()
        jwks = json.dumps({"keys": [public_key]}).encode()

        class Keys(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(jwks)

            def log_message(self, *args):
                pass

        with ExitStack() as stack:
            keys = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Keys))
            tmp = stack.enter_context(tempfile.TemporaryDirectory())
            threading.Thread(target=keys.serve_forever, daemon=True).start()
            stack.callback(keys.shutdown)
            issuer = f"http://127.0.0.1:{keys.server_port}"
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
            url = origin + "/mcp"
            root = Path(tmp)
            env = dict(
                os.environ,
                NOWHERE_PUBLIC_URL=origin,
                NOWHERE_OAUTH_ISSUER=issuer,
                NOWHERE_JWKS_URI=issuer + "/keys",
                NOWHERE_TRAVELERS='{"s1":"first","s2":"second"}',
                NOWHERE_REMOTE_HOME=tmp,
                NOWHERE_SEED="12",
                NOWHERE_OAUTH_SCOPES="travel",
                HTTP_PROXY="http://127.0.0.1:1",
                HTTPS_PROXY="http://127.0.0.1:1",
                ALL_PROXY="http://127.0.0.1:1",
                NO_PROXY="127.0.0.1,localhost",
            )

            # Keep loopback HTTP direct even on a developer machine with a global proxy.
            proxy_names = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")
            for key in proxy_names:
                env[key.lower()] = env[key]
            stack.enter_context(
                patch.dict(
                    os.environ,
                    {k: v for k, v in env.items() if k.upper() in proxy_names},
                )
            )

            def token(subject, **overrides):
                claims = {
                    "subject": subject,
                    "issuer": issuer,
                    "audience": url,
                    "scopes": ["travel"],
                    "kid": "test",
                }
                return pair.create_token(**(claims | overrides))

            async def call(client, tool, **kwargs):
                result = await client.call_tool(tool, kwargs)
                obj = result.structured_content
                self.assertEqual(set(obj), {"text", "data"}, tool)
                self.assertIsInstance(obj["text"], str, tool)
                self.assertNotIn("error", obj["data"], (tool, obj))
                return obj["data"]

            async with gateway(env, origin, root / "service.log") as http:
                discovery = (
                    await http.get(origin + "/.well-known/oauth-protected-resource/mcp")
                ).json()
                self.assertEqual(discovery["resource"], url)
                self.assertEqual(
                    discovery["authorization_servers"][0].rstrip("/"), issuer
                )
                self.assertEqual((await http.get(origin + "/state")).status_code, 404)
                auth_headers = {
                    "Authorization": "Bearer " + token("s1"),
                    "Origin": "https://other.example",
                }
                self.assertEqual(
                    (await http.post(url, json={}, headers=auth_headers)).status_code,
                    403,
                )
                for bad in [
                    None,
                    token("unknown"),
                    token("s1", audience=issuer),
                    token("s1", expires_in_seconds=-60),
                    token("s1", scopes=[]),
                ]:
                    headers = {"Authorization": "Bearer " + bad} if bad else {}
                    response = await http.post(url, json={}, headers=headers)
                    self.assertEqual(response.status_code, 401)

                async with (
                    Client(url, auth=token("s1")) as a,
                    Client(url, auth=token("s2")) as b,
                ):
                    repo = Path(__file__).resolve().parents[1]
                    market = json.loads(
                        (repo / ".agents/plugins/marketplace.json").read_text()
                    )["plugins"][0]
                    plugin_dir = repo / market["source"]["path"]
                    plugin = json.loads((plugin_dir / "plugin.json").read_text())
                    self.assertEqual(market["name"], plugin["name"])
                    local = json.loads((plugin_dir / "mcp.json").read_text())[
                        "mcpServers"
                    ]["nowhere"]
                    self.assertEqual(local["type"], "stdio")
                    local_env = {key: env[key] for key in proxy_names}
                    local_env.update(
                        NOWHERE_HOME=str(root / "local"),
                        PATH=os.pathsep.join(
                            [str(Path(sys.executable).parent), os.environ["PATH"]]
                        ),
                    )
                    async with Client(
                        StdioTransport(
                            local["command"],
                            local["args"],
                            env=local_env,
                            keep_alive=False,
                        )
                    ) as stdio:
                        local_tools = await stdio.list_tools()
                        landed = await call(stdio, "open_door", key="desk")
                        self.assertEqual(
                            (await call(stdio, "where_am_i"))["position"],
                            landed["position"],
                        )
                    self.assertEqual(
                        {
                            t.name: (t.description, t.inputSchema, t.outputSchema)
                            for t in await a.list_tools()
                        },
                        {
                            t.name: (t.description, t.inputSchema, t.outputSchema)
                            for t in local_tools
                        },
                    )
                    start = await call(a, "open_door", key="river")
                    self.assertEqual(
                        start["position"], (await call(a, "where_am_i"))["position"]
                    )
                    unopened = await b.call_tool("where_am_i", {})
                    self.assertEqual(
                        unopened.structured_content["data"]["error"], "not_landed"
                    )
                    await asyncio.gather(
                        call(a, "look_around"), call(b, "open_door", key="hill")
                    )
                    await call(a, "walk", direction="N", distance_km=0.2)
                    await call(a, "listen", seconds=1)
                    await call(a, "ask", topic="火山")
                    bookmark, other = await asyncio.gather(
                        call(a, "mark", name="home", note="first"),
                        call(b, "mark", name="home", note="second"),
                    )
                    position = {k: bookmark[k] for k in ("lat", "lon")}
                    self.assertNotEqual(position, start["position"])
                    self.assertNotEqual(position, {k: other[k] for k in position})
                    self.assertEqual(
                        (await call(a, "continue_journey"))["position"], position
                    )
                    async with Client(url, auth=token("s1")) as reconnected:
                        self.assertEqual(
                            (await call(reconnected, "where_am_i"))["position"],
                            position,
                        )

            # Import a legacy home with a postcard, a named journey and place memory.
            # The observer's card writer is deliberately not exposed as an MCP tool.
            legacy = root / "legacy"
            shutil.copytree(root / "travelers" / "first", legacy)
            legacy_writer = (
                "from nowhere import journeys, server, state;"
                "server._state = state.WorldState.load();"
                "server.send_postcard_impl('old postcard');"
                "journeys.save_current(server._state)"
            )
            await asyncio.to_thread(
                subprocess.run,
                [sys.executable, "-c", legacy_writer],
                env=dict(env, NOWHERE_HOME=str(legacy)),
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            imported = root / "travelers" / "imported"
            shutil.copytree(legacy, imported)
            env["NOWHERE_TRAVELERS"] = '{"s1":"imported","s2":"second"}'

            async with gateway(env, origin, root / "service.log"):
                for subject, alias in [("s1", "first"), ("s2", "second")]:
                    async with Client(url, auth=token(subject)) as client:
                        restored = await call(client, "continue_journey")
                        if subject == "s1":
                            self.assertEqual(restored["position"], position)
                        marks = (await call(client, "marks"))["marks"]
                        self.assertEqual([m["note"] for m in marks], [alias])
                        cards = (await call(client, "postcards"))["postcards"]
                        names = [card["text"] for card in cards]
                        self.assertEqual(
                            names, ["old postcard"] if subject == "s1" else []
                        )
                        home = (
                            imported if subject == "s1" else root / "travelers" / alias
                        )
                        if subject == "s1":
                            self.assertTrue(
                                (await call(client, "journeys_list"))["journeys"]
                            )
                            self.assertTrue((home / "postcards.json").is_file())
                        for file in ["journey.json", "landings.json", "marks.json"]:
                            self.assertTrue((home / file).is_file(), file)


if __name__ == "__main__":
    unittest.main()

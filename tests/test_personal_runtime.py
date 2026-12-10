"""Actual world engine in independent processes, no MCP server."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile


class PersonalRuntimeTest(unittest.TestCase):
    def test_cold_start_restore_and_walk(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = dict(os.environ, NOWHERE_SEED="12",
                       NOWHERE_COTRAVEL="0",
                       HTTP_PROXY="http://127.0.0.1:1",
                       HTTPS_PROXY="http://127.0.0.1:1",
                       ALL_PROXY="http://127.0.0.1:1",
                       NO_PROXY="127.0.0.1,localhost")
            env.pop("NOWHERE_QWEATHER_KEY", None)
            env["NOWHERE_HOME"] = str(root / "import-probe-home")
            p = subprocess.run(
                [sys.executable, "-c",
                 "import sys; from nowhere import server; "
                 "assert 'fastmcp' not in sys.modules; "
                 "assert len(server._operations) == 28"],
                env=env, capture_output=True, text=True, timeout=180)
            self.assertEqual(p.returncode, 0, p.stderr)

            def command(n, name, args, previous=None):
                request = root / f"request-{n}.json"
                out = root / f"checkpoint-{n}.zip"
                request.write_text(json.dumps({
                    "schema": "nowhere-personal-command-v1",
                    "command": name, "args": args}), encoding="utf-8")
                cmd = [sys.executable, "-m", "nowhere.personal.runner",
                       "--request", str(request), "--checkpoint-out", str(out)]
                if previous is not None:
                    prev_path, prev_info = previous
                    cmd += ["--checkpoint-in", str(prev_path),
                            "--checkpoint-sha256", prev_info["sha256"]]
                child = subprocess.run(cmd, env=env, capture_output=True,
                                       text=True, timeout=180)
                self.assertEqual(child.returncode, 0, child.stderr[-5000:])
                response = json.loads(child.stdout)
                self.assertNotIn("error", response["result"].get("data", {}),
                                 response["result"])
                with zipfile.ZipFile(out) as z:
                    state = json.loads(z.read("home/journey.json"))
                return response, state, (out, response["checkpoint"])

            landed, a, cp1 = command(1, "open_door", {"key": "river"})
            self.assertIsNotNone(a["pos"])
            _, b, cp2 = command(2, "where_am_i", {}, cp1)
            for k in ("pos", "landed_at", "elapsed_hours", "hunger", "cold",
                      "wet", "fatigue", "walk_step_counter", "total_distance_km"):
                self.assertEqual(a[k], b[k], k)
            _, c, cp3 = command(3, "walk", {"direction": "N", "distance_km": 0.2}, cp2)
            self.assertNotEqual(c["pos"], b["pos"])
            self.assertGreater(c["elapsed_hours"], b["elapsed_hours"])
            _, d, cp4 = command(4, "where_am_i", {}, cp3)
            for k in ("pos", "landed_at", "elapsed_hours", "hunger", "cold",
                      "wet", "fatigue", "walk_step_counter", "total_distance_km"):
                self.assertEqual(c[k], d[k], k)
            self.assertEqual(cp4[1]["parent_sha256"], cp3[1]["sha256"])


if __name__ == "__main__":
    unittest.main()

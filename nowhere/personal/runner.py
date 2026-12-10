"""One JSON command, one fresh process, one candidate checkpoint.

Set save/output directories before importing the engine. Restore native state
without invoking continue_journey (which has explicit in-world semantics).
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import inspect
import json
import os
from pathlib import Path
import sys
import tempfile

from nowhere.personal import checkpoint

SCHEMA = "nowhere-personal-command-v1"
CONTINUITY = "nowhere-personal-continuity-v1"
# Include the in-memory portions that native save_version=1 intentionally caps.
FULL_LISTS = ("path", "quotes", "postcards", "recent_scenes",
              "recent_touch_sentences", "journey_log")
GLOBALS = ("_postcard_counter", "_hint_counter", "_mishap_last_step",
           "_mishap_echoed_id", "_cotraveler_encounter_counts",
           "_cotraveler_meeting_log")


def _tuples(value):
    return tuple(_tuples(v) for v in value) if isinstance(value, list) else value


def capture(server, home: Path) -> dict:
    native = home / "journey.json"
    return {
        "schema": CONTINUITY,
        "native_sha256": checkpoint.file_sha256(native) if native.exists() else None,
        "rng": server._rng.getstate(),
        "recent_salience_kinds": sorted(server._recent_salience_kinds),
        "globals": {n: getattr(server, n) for n in GLOBALS},
        "full_lists": {n: getattr(server._state, n) for n in FULL_LISTS},
        "force_new_slug": server._state.force_new_slug,
        "cotraveler_alone": getattr(server._state, "cotraveler_alone", False),
    }


def restore_engine(server, home: Path, continuity: dict):
    native = home / "journey.json"
    digest = checkpoint.file_sha256(native) if native.exists() else None
    if continuity.get("schema") != CONTINUITY or continuity.get("native_sha256") != digest:
        raise ValueError("continuity/native save mismatch")
    if native.exists():
        # Do not call load(): its broken-save recovery renames files and returns None.
        server._state = server.state_mod.WorldState.from_dict(
            json.loads(native.read_text(encoding="utf-8")))
    server._rng.setstate(_tuples(continuity["rng"]))
    server._recent_salience_kinds = set(continuity["recent_salience_kinds"])
    for name in GLOBALS:
        setattr(server, name, continuity["globals"][name])
    for name in FULL_LISTS:
        setattr(server._state, name, continuity["full_lists"][name])
    server._state.force_new_slug = continuity["force_new_slug"]
    server._state.cotraveler_alone = continuity.get("cotraveler_alone", False)


async def invoke(server, request: dict) -> dict:
    if request.get("schema") != SCHEMA:
        raise ValueError("unsupported command schema")
    command = request.get("command")
    args = request.get("args", {})
    if not isinstance(command, str) or command not in server._operations:
        raise ValueError("unknown command")
    if not isinstance(args, dict):
        raise ValueError("args must be a JSON object")
    fn = server._operations[command]
    inspect.signature(fn).bind(**args)
    result = fn(**args)
    if inspect.isawaitable(result):
        result = await result
    if not isinstance(result, dict):
        raise TypeError("engine returned non-object result")
    return result


def run(request: dict, output: Path, source: Path | None = None,
        expected_sha256: str | None = None) -> dict:
    if "nowhere.server" in sys.modules or "nowhere.state" in sys.modules:
        raise RuntimeError("runner must start in a fresh process before engine import")
    if (source is None) != (expected_sha256 is None):
        raise ValueError("checkpoint-in and checkpoint-sha256 must be supplied together")
    if output.exists():
        raise FileExistsError(output)
    with tempfile.TemporaryDirectory(prefix="nowhere-personal-") as workspace:
        home = Path(workspace) / "home"
        home.mkdir()
        continuity = checkpoint.restore(source, home, expected_sha256) if source else None
        os.environ["NOWHERE_HOME"] = str(home)
        os.environ["NOWHERE_POSTER_DIR"] = str(home / "postcard-images")
        from nowhere import server
        if continuity is not None:
            restore_engine(server, home, continuity)
        result = asyncio.run(invoke(server, request))
        # Some wrappers change memory without calling save(). Commit the active
        # native save at the transaction boundary while preserving its format.
        if server._state.pos is not None:
            server._state.save()
        response = {"schema": "nowhere-personal-result-v1",
                    "command": request["command"], "result": result}
        # Check serialization before publishing a candidate.
        checkpoint.json_bytes(response)
        response["checkpoint"] = checkpoint.snapshot(
            home, capture(server, home), output, expected_sha256)
        return response


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True, type=Path)
    parser.add_argument("--checkpoint-in", type=Path)
    parser.add_argument("--checkpoint-sha256")
    parser.add_argument("--checkpoint-out", required=True, type=Path)
    args = parser.parse_args()
    try:
        request = json.loads(args.request.read_text(encoding="utf-8"))
        with contextlib.redirect_stdout(sys.stderr):
            result = run(request, args.checkpoint_out,
                         args.checkpoint_in, args.checkpoint_sha256)
        print(checkpoint.json_bytes(result).decode("utf-8"), end="")
        return 0
    except Exception as exc:
        print(json.dumps({"schema": "nowhere-personal-result-v1",
                          "error": type(exc).__name__, "message": str(exc)},
                         ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

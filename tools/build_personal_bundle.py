"""Build a source-pinned engine ZIP and a binary-only offline wheelhouse.

Run in a network-enabled CPython 3.13 Linux x86_64 build environment from a
clean Git checkout. The command does not modify the existing project install.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    if (sys.version_info[:2] != (3, 13) or platform.system() != "Linux"
            or platform.machine() != "x86_64"):
        raise SystemExit("build target requires CPython 3.13 Linux x86_64")
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise SystemExit("output directory must be empty")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"],
                                     cwd=ROOT, text=True).strip()
    pyproject = tomllib.loads(subprocess.check_output(
        ["git", "show", commit + ":pyproject.toml"], cwd=ROOT, text=True))
    deps = [d for d in pyproject["project"]["dependencies"]
            if not d.startswith("fastmcp") and d != "uvicorn"]
    requirements = out / "requirements-core.txt"
    requirements.write_text("\n".join(deps) + "\n", encoding="utf-8")
    engine = out / "nowhere-engine.zip"
    subprocess.run(["git", "archive", "--format=zip", "--output", str(engine),
                    commit, "nowhere", "tools", "LICENSE", "README.md",
                    "pyproject.toml", "docs/personal-runtime.md"],
                   cwd=ROOT, check=True)
    wheels_zip = out / "nowhere-wheelhouse.zip"
    with tempfile.TemporaryDirectory() as d:
        wheels = Path(d)
        subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check",
                        "download", "--only-binary=:all:", "--dest", str(wheels),
                        "-r", str(requirements)], check=True)
        members = sorted(wheels.glob("*.whl"))
        if not members or len(members) != len(list(wheels.iterdir())):
            raise RuntimeError("wheelhouse must contain wheels only")
        wheel_inventory = {f.name: {"bytes": f.stat().st_size, "sha256": digest(f)}
                           for f in members}
        with zipfile.ZipFile(wheels_zip, "w", compression=zipfile.ZIP_STORED) as z:
            for f in members:
                z.write(f, f.name)
    manifest = {
        "schema": "nowhere-personal-distribution-v1",
        "git_commit": commit,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "files": {f.name: {"bytes": f.stat().st_size, "sha256": digest(f)}
                  for f in (engine, wheels_zip, requirements)},
        "wheels": wheel_inventory,
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()

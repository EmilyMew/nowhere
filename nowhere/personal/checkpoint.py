"""Versioned, verified archive of native NOWHERE_HOME plus runtime continuity.

The archive is not a Library commit. The host must upload and verify it, then
advance its durable head. No network, pickle, or host-specific API is used here.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import tempfile
import zipfile

FORMAT = "nowhere-personal-checkpoint-v1"
MAX_BYTES = 512 * 1024 * 1024
MAX_FILES = 10000


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def json_bytes(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, allow_nan=False,
                       sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _valid_member(name: str) -> bool:
    if not name or "\\" in name or ":" in name:
        return False
    p = PurePosixPath(name)
    return (not p.is_absolute() and p.as_posix() == name
            and all(x not in ("", ".", "..") for x in name.split("/"))
            and (name == "continuity.json" or name.startswith("home/")))


def restore(path: Path, home: Path, expected_sha256: str) -> dict:
    if home.exists() and any(home.iterdir()):
        raise ValueError("restore destination must be empty")
    if path.stat().st_size > MAX_BYTES or file_sha256(path) != expected_sha256:
        raise ValueError("checkpoint archive size or SHA-256 mismatch")
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        names = [i.filename for i in infos]
        if (len(names) > MAX_FILES + 1 or len(set(names)) != len(names)
                or sum(i.file_size for i in infos) > MAX_BYTES):
            raise ValueError("checkpoint limits or duplicate names")
        for i in infos:
            mode = stat.S_IFMT(i.external_attr >> 16)
            if i.is_dir() or mode not in (0, stat.S_IFREG):
                raise ValueError("non-regular archive member")
            if i.filename != "manifest.json" and not _valid_member(i.filename):
                raise ValueError("unsafe archive member")
        manifest = json.loads(z.read("manifest.json"))
        if manifest.get("format") != FORMAT:
            raise ValueError("unsupported checkpoint format")
        entries = manifest["files"]
        if set(names) != set(entries) | {"manifest.json"} or "continuity.json" not in entries:
            raise ValueError("checkpoint inventory mismatch")
        for name, info in entries.items():
            b = z.read(name)
            if len(b) != info["bytes"] or sha256(b) != info["sha256"]:
                raise ValueError(f"checkpoint member mismatch: {name}")
        continuity = json.loads(z.read("continuity.json"))
        home.mkdir(parents=True, exist_ok=True)
        for name in entries:
            if name.startswith("home/"):
                target = home.joinpath(*PurePosixPath(name).parts[1:])
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(name))
        return continuity


def snapshot(home: Path, continuity: dict, output: Path, parent: str | None) -> dict:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    entries: dict[str, bytes] = {"continuity.json": json_bytes(continuity)}
    total = len(entries["continuity.json"])
    for p in sorted(home.rglob("*")):
        if p.is_symlink():
            raise ValueError(f"symlink in save directory: {p}")
        if p.is_dir():
            continue
        if not p.is_file():
            raise ValueError(f"non-regular save file: {p}")
        name = "home/" + p.relative_to(home).as_posix()
        if not _valid_member(name):
            raise ValueError(f"unsafe save path: {name}")
        total += p.stat().st_size
        if total > MAX_BYTES or len(entries) >= MAX_FILES:
            raise ValueError("checkpoint size or file-count limit")
        entries[name] = p.read_bytes()
    manifest = {"format": FORMAT, "parent_sha256": parent,
                "files": {n: {"bytes": len(b), "sha256": sha256(b)} for n,b in entries.items()}}
    manifest_bytes = json_bytes(manifest)
    if total + len(manifest_bytes) > MAX_BYTES:
        raise ValueError("checkpoint uncompressed size limit")
    fd, tmp = tempfile.mkstemp(dir=output.parent, prefix=".checkpoint-", suffix=".tmp")
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", manifest_bytes)
            for name, b in entries.items():
                z.writestr(name, b)
        temp = Path(tmp)
        if temp.stat().st_size > MAX_BYTES:
            raise ValueError("checkpoint archive size limit")
        digest = file_sha256(temp)
        size = temp.stat().st_size
        # Publish a complete file without overwriting an existing checkpoint.
        os.link(temp, output)
        return {"sha256": digest, "bytes": size, "parent_sha256": parent,
                "file_count": len(entries), "format": FORMAT}
    finally:
        Path(tmp).unlink(missing_ok=True)

"""Pure stdlib tests for candidate checkpoint isolation and validation."""
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from nowhere.personal import checkpoint


class CheckpointTest(unittest.TestCase):
    def test_roundtrip_and_wrong_hash(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            home = root / "old"
            (home / "journeys").mkdir(parents=True)
            (home / "journey.json").write_bytes(b'{"save_version":1}')
            (home / "journeys" / "x.bin").write_bytes(bytes(range(256)))
            out = root / "cp.zip"
            continuity = {"schema": "test", "rng": [1, 2, 3]}
            info = checkpoint.snapshot(home, continuity, out, None)
            new = root / "new"
            self.assertEqual(checkpoint.restore(out, new, info["sha256"]), continuity)
            for p in home.rglob("*"):
                if p.is_file():
                    self.assertEqual(p.read_bytes(), (new / p.relative_to(home)).read_bytes())
            with self.assertRaises(ValueError):
                checkpoint.restore(out, root / "wrong", "0" * 64)
            self.assertFalse((root / "wrong").exists())
            with self.assertRaises(FileExistsError):
                checkpoint.snapshot(home, continuity, out, None)

    def test_path_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            out = root / "evil.zip"
            with zipfile.ZipFile(out, "w") as z:
                z.writestr("../outside", "bad")
                z.writestr("manifest.json", "{}")
            with self.assertRaises(ValueError):
                checkpoint.restore(out, root / "home", checkpoint.file_sha256(out))
            self.assertFalse((root / "outside").exists())

    def test_member_hash_rejected_even_with_valid_archive_hash(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            home = root / "old"
            home.mkdir()
            (home / "marks.json").write_text("{}")
            original = root / "ok.zip"
            checkpoint.snapshot(home, {}, original, None)
            changed = root / "changed.zip"
            with zipfile.ZipFile(original) as a, zipfile.ZipFile(changed, "w") as b:
                for n in a.namelist():
                    b.writestr(n, b"corrupt" if n == "home/marks.json" else a.read(n))
            with self.assertRaises(ValueError):
                checkpoint.restore(changed, root / "new", checkpoint.file_sha256(changed))
            self.assertFalse((root / "new").exists())


if __name__ == "__main__":
    unittest.main()

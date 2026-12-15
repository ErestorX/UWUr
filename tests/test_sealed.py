"""Encrypted database bundle (uwur/sealed.py): everything happens in temporary folders, with a
throwaway key; the real UWUr_db and uwur.key are only read."""
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from uwur import sealed
from uwur.sealed import SealError, compare, open_bundle, seal, unseal

from .helpers import DB_ROOT, needs_db

KEY = "test-key-not-the-real-one"


@needs_db
class Sealed(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        # a small real database: the core rules and one faction
        self.src = self.tmp / "db"
        for part in ("core_rules", "orks"):
            shutil.copytree(DB_ROOT / part, self.src / part)
        self.bundle = self.tmp / "db.enc"
        self.n = seal(self.src, self.bundle, KEY)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_round_trip_and_unreadable(self):
        self.assertEqual(self.n, sum(1 for p in self.src.rglob("*") if p.is_file()))
        data = self.bundle.read_bytes()
        self.assertTrue(data.startswith(sealed.MAGIC))
        self.assertNotIn(b"Boyz", data)
        out = self.tmp / "back"
        self.assertEqual(unseal(self.bundle, KEY, out), self.n)
        self.assertEqual(compare(self.src, out), [])

    def test_wrong_key_tampering_and_no_overwrite(self):
        with self.assertRaises(SealError):
            unseal(self.bundle, KEY + "x", self.tmp / "a")
        data = bytearray(self.bundle.read_bytes())
        data[-10] ^= 1
        bad = self.tmp / "bad.enc"
        bad.write_bytes(bytes(data))
        with self.assertRaises(SealError):
            unseal(bad, KEY, self.tmp / "b")
        existing = self.tmp / "existing"
        existing.mkdir()
        (existing / "keep.txt").write_text("mine")
        with self.assertRaises(SealError):
            unseal(self.bundle, KEY, existing)
        self.assertEqual((existing / "keep.txt").read_text(), "mine")  # untouched
        self.assertFalse((self.tmp / "a").exists())

    def test_unsafe_paths_rejected(self):
        evil = self.tmp / "evil"
        evil.mkdir()
        (evil / "x.json").write_text("{}")
        payload = self.tmp / "evil.zip"
        with zipfile.ZipFile(payload, "w") as z:
            z.writestr("../escape.txt", "no")
        salt = b"\0" * sealed.SALT_BYTES
        token = sealed._fernet(KEY, salt).encrypt(payload.read_bytes())
        bundle = self.tmp / "evil.enc"
        bundle.write_bytes(sealed.MAGIC + salt + token)
        with self.assertRaises(SealError):
            unseal(bundle, KEY, self.tmp / "out")
        self.assertFalse((self.tmp / "escape.txt").exists())

    def test_engine_on_bundle(self):
        from uwur.api import Engine, Side
        with mock.patch.dict(os.environ, {"UWUR_CACHE": str(self.tmp / "cache"), "UWUR_KEY": KEY}):
            root = open_bundle(self.bundle)
            self.assertEqual(open_bundle(self.bundle), root)  # extracted once, then reused
        plain, enc = Engine(self.src), Engine(root)
        boyz = Side.of("orks", "Boyz")
        self.assertEqual(enc.duel(boyz, boyz).expected, plain.duel(boyz, boyz).expected)

    def test_key_sources(self):
        key_file = self.tmp / "my.key"
        key_file.write_text("  from-file  \n")
        with mock.patch.dict(os.environ, {"UWUR_KEY_FILE": str(key_file)}, clear=False):
            os.environ.pop("UWUR_KEY", None)
            self.assertEqual(sealed.read_key(), "from-file")
        with mock.patch.dict(os.environ, {"UWUR_KEY": "from-env"}):
            self.assertEqual(sealed.read_key(), "from-env")


if __name__ == "__main__":
    unittest.main()

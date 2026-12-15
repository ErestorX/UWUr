"""Shared by the tests: the database they run on, and the decorator skipping those that need it
(the repository's plain UWUr_db/ when present, else the database uwur.db.default_root finds: in a
clone, UWUr_db.enc opened with the key)."""
import unittest
from pathlib import Path

from uwur.db import default_root


def _db_root() -> Path:
    plain = Path(__file__).resolve().parent.parent / "UWUr_db"
    if plain.exists():
        return plain
    try:
        return default_root()
    except (OSError, ValueError):  # no database, or no key for the encrypted one
        return plain


DB_ROOT = _db_root()
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SM = "space_marines/_space_marines"

needs_db = unittest.skipUnless(DB_ROOT.exists(), "database not available (UWUr_db, or UWUr_db.enc and its key)")

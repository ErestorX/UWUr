"""The generated test lists (uwur.testing.corpus): every list loads, validates and fires. Two views
by default; every view with UWUR_SLOW=1 (a few minutes)."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from uwur.api import ArmyList, Conditions, Engine, Side
from uwur.testing import corpus

from .helpers import DB_ROOT, needs_db

VIEWS = None if os.environ.get("UWUR_SLOW") else ["chaos_space_marines", "aeldari"]


@needs_db
class Corpus(unittest.TestCase):
    engine = Engine(DB_ROOT)

    def test_lists(self):
        boyz = Side.of("orks", "Boyz")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            total = corpus.make(out, VIEWS, self.engine, verbose=False)
            self.assertGreater(total["lists"], 0)
            given = {}
            for f in sorted(out.glob("*/*.json")):
                data = json.loads(f.read_text(encoding="utf-8"))
                self.assertEqual((data["format"], data["source"]), (corpus.FORMAT, ""))
                army = ArmyList.from_dict(data["army"])
                with self.subTest(list=f"{f.parent.name}/{f.name}"):
                    self.assertFalse([w for w in army.warnings if "not eligible" in w or "Unknown" in w])
                    for i, unit in enumerate(army.units):
                        for spec in (unit, *unit.attached):
                            if spec.enhancement:
                                given.setdefault(army.view, set()).add(spec.enhancement)
                        for phase in ("shooting", "fight"):
                            self.engine.duel(army.side(i), boyz, Conditions(phase=phase, distance=12))
            # every enhancement of a detachment list's detachment is given (Narthecis Gauntlet aside)
            for view, names in given.items():
                missing = {e.name for d in self.engine.detachments(view) for e in d.enhancements} - names
                self.assertLessEqual(missing, {"Narthecis Gauntlet"}, view)
            self.assertEqual(len(list((out / "_panel").glob("*.json"))), len(corpus.PANEL))


if __name__ == "__main__":
    unittest.main()

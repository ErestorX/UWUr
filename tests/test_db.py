"""Integration tests over UWUr_db: every datasheet builds, every weapon resolves, every
encoding compiles. Skipped when the database folder is absent."""
import unittest

from uwur import build_unit, dsl
from uwur.db import Database, iter_rules
from uwur.engine import Matchup, Situation
from uwur.model import CompositionLine, Datasheet, ModelProfile, ModelType
from uwur.schema import load

from .helpers import DB_ROOT, needs_db


def dummy_target(n=10, keywords=("INFANTRY",)):
    ds = Datasheet("Dummy", ["TEST"], list(keywords), [ModelType("Dummy", ModelProfile(6, 4, 3, 2, 7, 1))], [],
                   [CompositionLine("Dummy", 1, 20, [])])
    return build_unit(ds, {"Dummy": n})


@needs_db
class WholeDatabase(unittest.TestCase):
    db = Database(DB_ROOT)

    def test_read_once(self):
        # Engine.options asks for the core stratagems twice per call: read from disk only the first time
        db = Database(DB_ROOT)
        first, folders = db.core_stratagems(), db.folders()
        db.root = DB_ROOT / "missing"
        self.assertEqual(db.core_stratagems(), first)
        self.assertEqual(db.folders(), folders)
        first.clear()  # a caller's list is its own
        folders.clear()
        self.assertTrue(db.core_stratagems() and db.folders())

    def test_encodings_compile(self):
        for f in DB_ROOT.rglob("*.json"):
            obj = load(f)
            for _, rule in iter_rules(obj):
                if rule.encoding:
                    with self.subTest(file=f.name, rule=rule.name):
                        self.assertEqual(dsl.parse(rule.encoding), rule.effects)
                self.assertIn(rule.fidelity, ("full", "partial", "none", "todo", "review"))

    def test_every_weapon_resolves(self):
        for folder in self.db.folders():
            faction = self.db.faction(folder)
            strats = [s for d in faction.detachments for s in d.stratagems]
            det_rules = [r for d in faction.detachments for r in d.rules]
            for ds in faction.datasheets:
                with self.subTest(folder=folder, datasheet=ds.name):
                    unit = build_unit(ds, army_rules=faction.army_rules)
                    names = sorted({f"{w.name}:{p.name}" for m in unit.models for w in m.weapons
                                    for p in w.profiles})
                    for phase in ("shooting", "fight"):
                        sit = Situation(phase, {"attacker.charged", "target.within_half_range"},
                                        attacker_rules=det_rules + strats[:6])
                        weapons = [n for n in names if (phase == "fight") == self._is_melee(unit, n)]
                        if not weapons:
                            continue
                        m = Matchup(unit, dummy_target(), [self._sel(n) for n in weapons], sit)
                        e = m.expected()
                        self.assertGreaterEqual(e.attacks, 0)

    @staticmethod
    def _sel(name: str) -> str:
        weapon, profile = name.split(":", 1)
        suffix = profile[len(weapon):].strip(" -–")
        return f"{weapon}:{suffix}" if suffix else weapon

    @staticmethod
    def _is_melee(unit, name: str) -> bool:
        weapon, profile = name.split(":", 1)
        for m in unit.models:
            for w in m.weapons:
                for p in w.profiles:
                    if w.name == weapon and p.name == profile:
                        return p.is_melee
        return False

    def test_chapter_availability(self):
        ba = {d.name for d in self.db.faction("space_marines/blood_angels").datasheets}
        bt = {d.name for d in self.db.faction("space_marines/black_templars").datasheets}
        self.assertIn("Death Company Marines", ba)
        self.assertNotIn("Death Company Marines", bt)
        self.assertIn("Intercessor Squad", ba)
        self.assertNotIn("Librarian", bt)  # Heirs of Sigismund: no PSYKER
        gladiators = [d for d in self.db.faction("space_marines/black_templars").datasheets
                      if d.name == "Gladiator Lancer"]
        self.assertEqual([d.book for d in gladiators], ["Black Templars"])

    def test_static_keywords(self):
        da = self.db.faction("space_marines/dark_angels")
        ds = next(d for d in da.datasheets if d.name == "Terminator Squad")
        unit = build_unit(ds, army_rules=da.army_rules)
        self.assertIn("DEATHWING", unit.keywords)

    def test_unit_type_keywords(self):
        # BEAST, never the plural some pages print (Kroot Hounds, Canoptek Wraiths, Hunting Wolf)
        for folder in self.db.folders():
            for ds in self.db.faction(folder).datasheets:
                kws = {*ds.keywords, *(k for m in ds.models for k in (m.keywords or []))}
                self.assertNotIn("BEASTS", kws, ds.name)
        # a unit type printed only per model: the unit has its models' keywords
        sw = self.db.faction("space_marines/space_wolves")
        headtakers = next(d for d in sw.datasheets if d.name == "Wolf Guard Headtakers")
        self.assertEqual(headtakers.keywords, ["IMPERIUM", "INFANTRY", "TACTICUS", "BEAST"])
        self.assertEqual({m.name: m.keywords for m in headtakers.models},
                         {"Wolf Guard Headtaker": ["IMPERIUM", "INFANTRY", "TACTICUS"],
                          "Hunting Wolf": ["IMPERIUM", "BEAST"]})


if __name__ == "__main__":
    unittest.main()

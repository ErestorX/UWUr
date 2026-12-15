"""Adeptus Custodes, Adepta Sororitas and Chaos Knights: imports, import fixes and
faction-specific encodings (Martial Ka'tah, target T comparison, Righteous, Harbingers of Dread)."""
import unittest

from uwur.db import Database
from uwur.webapi import compute

from .helpers import DB_ROOT, needs_db

AC, AS, CK = "adeptus_custodes", "adepta_sororitas", "chaos_knights"


def pools(attacker, defender, **kw):
    payload = {"attacker": attacker, "defender": defender, "trials": 200, **kw}
    return {p["weapon"]: p for p in compute(CustodesSororitasKnights.db, payload)["pools"]}


@needs_db
class CustodesSororitasKnights(unittest.TestCase):
    db = Database(DB_ROOT)
    boyz = {"view": "orks", "datasheet": "Boyz"}

    def sheet(self, view, name):
        return next(d for d in self.db.faction(view).datasheets if d.name == name)

    def test_import(self):
        self.assertEqual((len(self.db.faction(AC).detachments), len(self.db.faction(AS).detachments),
                          len(self.db.faction(CK).detachments)), (13, 8, 8))
        # "SISTER NOVITIATE" profile for the "Sisters Novitiate" composition line
        nov = self.sheet(AS, "Sisters Novitiate Squad")
        self.assertEqual({ln.model for ln in nov.composition} - {m.name for m in nov.models}, set())
        # keyword label "SAINT CELESTINE" for the model "Celestine"
        celestine = next(m for m in self.sheet(AS, "Saint Celestine").models if m.name == "Celestine")
        self.assertIn("EPIC HERO", celestine.keywords)
        # a granted ability boxed in the enhancement (div.blueAbility)
        hel = next(d for d in self.db.faction(CK).detachments if d.name == "Helhunt Lance")
        aspect = next(e for e in hel.enhancements if e.name == "Aspect of the Beast")
        self.assertIn("re-roll wound rolls of 1", aspect.text)

    def test_martial_katah(self):
        guard = {"view": AC, "datasheet": "Custodian Guard Sodality"}
        plain = pools(guard, self.boyz, phase="fight", weapons=["Guardian Spear"])
        dacatarai = pools(guard, self.boyz, phase="fight", weapons=["Guardian Spear"],
                          selections={"Martial Ka'tah": "dacatarai"})
        self.assertEqual((plain["Guardian Spear"]["hit_reroll"], dacatarai["Guardian Spear"]["hit_reroll"]),
                         (None, "ones"))

    def test_slayer_of_tyrants(self):
        allarus = {"view": AC, "datasheet": "Allarus Custodians"}
        vs_boyz = pools(allarus, self.boyz, phase="fight", weapons=["Guardian Spear"])
        vs_knight = pools(allarus, {"view": CK, "datasheet": "War Dog Brigand"}, phase="fight",
                          weapons=["Guardian Spear"])
        self.assertEqual((vs_boyz["Guardian Spear"]["wound_mod"], vs_knight["Guardian Spear"]["wound_mod"]), (0, 1))
        # the Guardian Spear's ranged and melee profiles share a name: the phase picks the profile
        shot = pools(allarus, self.boyz, phase="shooting", weapons=["Guardian Spear"], distance=20)
        self.assertEqual((shot["Guardian Spear"]["S"], vs_boyz["Guardian Spear"]["S"]), (5, 8))

    def test_harbingers_of_dread(self):
        dog = {"view": CK, "datasheet": "War Dog Brigand"}
        def wound_mod(**kw):
            return pools(dog, self.boyz, phase="shooting", weapons=["Avenger chaincannon"], distance=20,
                         flags=["target.battle_shocked"], **kw)["Avenger chaincannon"]["wound_mod"]
        self.assertEqual((wound_mod(), wound_mod(selections={"Harbingers of Dread": ["doom"]})), (0, 1))


if __name__ == "__main__":
    unittest.main()

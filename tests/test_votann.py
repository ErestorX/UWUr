"""Leagues of Votann: import fixes and faction-specific encodings (YP options, Hostile Acquisition /
Fortify Takeover, Conversion, snap-shooting thresholds, boosted granted abilities)."""
import unittest

from uwur.db import Database
from uwur.webapi import compute

from .helpers import DB_ROOT, needs_db

V = "leagues_of_votann"


def pools(attacker, defender, **kw):
    payload = {"attacker": attacker, "defender": defender, "trials": 200, **kw}
    return {p["weapon"]: p for p in compute(Votann.db, payload)["pools"]}


@needs_db
class Votann(unittest.TestCase):
    db = Database(DB_ROOT)
    boyz = {"view": "orks", "datasheet": "Boyz"}

    def sheet(self, name):
        return next(d for d in self.db.faction(V).datasheets if d.name == name)

    def test_import(self):
        f = self.db.faction(V)
        self.assertEqual((len(f.datasheets), len(f.detachments)), (22, 10))
        hg = self.sheet("Einhyr Hearthguard")
        self.assertEqual([m.name for m in hg.models], ["Hesyr", "Hearthguard"])
        self.assertIn("Weavefield Crest", hg.composition[0].wargear)  # "is additionally equipped with"
        quake = self.sheet("Cthonian Earthshakers").composition[0].wargear
        self.assertEqual(quake.count("Autoch-pattern bolt pistol"), 2)
        self.assertEqual(quake.count("Breacher ordnance"), 1)
        damaged = [c for c in self.sheet("Hekaton Land Fortress").core_abilities if c.key == "Damaged"]
        self.assertEqual([c.x for c in damaged], [5])  # "Damaged: 1-5 Wounds Remaining" ability block

    def test_conversion(self):
        att = {"view": V, "datasheet": "Brôkhyr Thunderkyn", "wargear": {"Brôkhyr Thunderkyn": ["SP conversion beamer"]}}
        far = pools(att, self.boyz, phase="shooting", weapons=["SP conversion beamer"], distance=18)
        near = pools(att, self.boyz, phase="shooting", weapons=["SP conversion beamer"], distance=10)
        self.assertEqual((far["SP conversion beamer"]["crit_hit"], near["SP conversion beamer"]["crit_hit"]), (4, 6))

    def test_fortify_takeover(self):
        def wound_mod(state):
            p = pools({"view": "orks", "datasheet": "Meganobz"}, {"view": V, "datasheet": "Hearthkyn Warriors"},
                      phase="fight", weapons=["Power Klaw"], selections={"Prioritised Efficiency": state})
            return p["Power Klaw"]["wound_mod"]
        self.assertEqual((wound_mod("fortify_takeover"), wound_mod("hostile_acquisition")), (-1, 0))

    def test_yp_options(self):
        att = {"view": V, "datasheet": "Hearthkyn Warriors", "detachments": ["Needgaârd Oathband"],
               "stratagems": ["Ancestral Sentence"]}
        base = pools(att, self.boyz, phase="shooting", weapons=["Autoch-pattern bolter"], distance=20)
        spent = pools(att, self.boyz, phase="shooting", weapons=["Autoch-pattern bolter"], distance=20,
                      selections={"Ancestral Sentence": "spend_3yp"})
        self.assertEqual((base["Autoch-pattern bolter"]["sustained"], spent["Autoch-pattern bolter"]["sustained"]),
                         ("1", "2"))

    def test_overwatch_threshold_and_ignore_ap(self):
        # Purge Response: hits on 4+ with Fortify Takeover; crits are ignored when snap shooting.
        p = pools({"view": V, "datasheet": "Ironkin Steeljacks with Heavy Volkanite Disintegrators"}, self.boyz,
                  phase="shooting", weapons=["Heavy volkanite disintegrator"], distance=8, flags=["shooting.snap"],
                  selections={"Prioritised Efficiency": "fortify_takeover"})
        self.assertIn("Purge Response", p["Heavy volkanite disintegrator"]["applied"])
        # Unwavering Accuracy no longer ignores AP modifiers (2.9.0: BS and hit rolls, wound rolls
        # for 1YP), so Armour of Contempt's AP worsening applies.
        sm = {"view": "space_marines/_space_marines", "datasheet": "Intercessor Squad",
              "detachments": ["Gladius Task Force"], "stratagems": ["Armour of Contempt"]}
        tk = {"view": V, "datasheet": "Brôkhyr Thunderkyn", "detachments": ["Hearthfyre Arsenal"]}
        plain = pools(tk, sm, phase="shooting", weapons=["Bolt cannon"], distance=20)
        accurate = pools({**tk, "stratagems": ["Unwavering Accuracy"]}, sm, phase="shooting",
                         weapons=["Bolt cannon"], distance=20)
        self.assertEqual((plain["Bolt cannon"]["AP"], accurate["Bolt cannon"]["AP"]), (0, 0))


if __name__ == "__main__":
    unittest.main()

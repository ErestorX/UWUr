"""Aeldari, Drukhari, Tyranids, Astra Militarum, Genestealer Cults, Grey Knights, Imperial Agents:
import fixes and faction-specific encodings (Orders, Pain, Synapse...)."""
import unittest

from uwur.db import Database
from uwur.webapi import compute

from .helpers import DB_ROOT, needs_db


def pool(attacker, defender, weapon, **kw):
    payload = {"attacker": attacker, "defender": defender, "weapons": [weapon], "trials": 100, **kw}
    return compute(XenosImperium.db, payload)["pools"][0]


@needs_db
class XenosImperium(unittest.TestCase):
    db = Database(DB_ROOT)
    boyz = {"view": "orks", "datasheet": "Boyz"}

    def sheet(self, view, name):
        return next(d for d in self.db.faction(view).datasheets if d.name == name)

    def test_import(self):
        counts = {v: (len(self.db.faction(v).datasheets), len(self.db.faction(v).detachments)) for v in
                  ("aeldari", "tyranids", "astra_militarum", "grey_knights", "imperial_agents")}
        self.assertEqual(counts, {"aeldari": (76, 15), "tyranids": (52, 10), "astra_militarum": (72, 11),
                                  "grey_knights": (26, 9), "imperial_agents": (29, 5)})
        # ASURYANI datasheets are the army's own; YNNARI-only ones need Devoted of Ynnead
        ael = [d for d in self.db.faction("aeldari").datasheets]
        self.assertEqual({tuple(d.requires_detachment) for d in ael if d.requires_detachment}, {("Devoted of Ynnead",)})
        # "Corsair Enhancements" section
        corsair = next(d for d in self.db.faction("aeldari").detachments if d.name == "Corsair Coterie")
        self.assertEqual(len(corsair.enhancements), 4)
        # "VETERAN GUARDSMAN" profile for the "Veteran Guardsmen" composition line
        cmd = self.sheet("astra_militarum", "Catachan Command Squad")
        self.assertEqual({ln.model for ln in cmd.composition} - {m.name for m in cmd.models}, set())

    def test_orders(self):
        cadians = {"view": "astra_militarum", "datasheet": "Cadian Shock Troops"}
        plain = pool(cadians, self.boyz, "Lasgun", phase="shooting", distance=20)
        ordered = pool(cadians, self.boyz, "Lasgun", phase="shooting", distance=20,
                       selections={"Voice of Command": ["first_rank", "take_aim"]})
        self.assertEqual((plain["attacks"], ordered["attacks"]), ("1", "2"))
        self.assertEqual(ordered["skill"], plain["skill"] - 1)

    def test_pain_and_synapse(self):
        kabal = {"view": "drukhari", "datasheet": "Kabalite Warriors"}
        self.assertEqual(pool(kabal, self.boyz, "Splinter rifle", phase="shooting", distance=20,
                              flags=["attacker.empowered", "target.on_objective"])["wound_reroll"], "all")
        self.assertIsNone(pool(kabal, self.boyz, "Splinter rifle", phase="shooting", distance=20)["wound_reroll"])
        gaunts = {"view": "tyranids", "datasheet": "Hormagaunts"}
        weapon = "Hormagaunt talons"
        # extra Pain spends are options, independent of Empowerment (cf. Votann Yield Points)
        spite = dict(phase="shooting", distance=20, flags=["target.below_half_strength", "attacker.empowered"])
        kabal_rr = {"view": "drukhari", "datasheet": "Kabalite Warriors", "detachments": ["Realspace Raiders"],
                    "stratagems": ["Instinctive Spite"]}
        base = pool(kabal_rr, self.boyz, "Splinter rifle", **spite)
        self.assertEqual((base["hit_mod"], base["wound_mod"]), (1, 0))
        self.assertEqual(pool(kabal_rr, self.boyz, "Splinter rifle", selections={"Instinctive Spite": "spend_1pain"},
                              **spite)["wound_mod"], 1)
        self.assertEqual(pool(gaunts, self.boyz, weapon, phase="fight", flags=["attacker.in_synapse"])["S"],
                         pool(gaunts, self.boyz, weapon, phase="fight")["S"] + 1)

    def test_guardian_battlehost(self):
        guardians = {"view": "aeldari", "datasheet": "Guardian Defenders", "detachments": ["Guardian Battlehost"]}
        p = pool(guardians, self.boyz, "Shuriken catapult", phase="shooting", distance=10, flags=["attacker.on_objective"])
        self.assertEqual(p["hit_mod"], 1)


if __name__ == "__main__":
    unittest.main()

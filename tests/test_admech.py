"""Adeptus Mechanicus: import fixes (combined profile names, model keyword labels) and faction
encodings (Doctrina Imperatives, Battle Protocols)."""
import unittest

from uwur.db import Database
from uwur.webapi import compute

from .helpers import DB_ROOT, needs_db

A = "adeptus_mechanicus"


@needs_db
class AdeptusMechanicus(unittest.TestCase):
    db = Database(DB_ROOT)
    boyz = {"view": "orks", "datasheet": "Boyz"}

    def pools(self, attacker, **kw):
        payload = {"attacker": attacker, "defender": self.boyz, "trials": 200, **kw}
        return {p["weapon"]: p for p in compute(self.db, payload)["pools"]}

    def test_import(self):
        f = self.db.faction(A)
        self.assertEqual((len(f.datasheets), len(f.detachments)), (34, 10))
        clade = next(d for d in f.datasheets if d.name == "Servitor Battleclade")
        # "Combat Servitors and Gun Servitors" profile; "UNDERSEER: TECH-PRIEST" keywords
        self.assertEqual([m.name for m in clade.models], ["Servitor Underseer", "Gun Servitors", "Combat Servitors"])
        self.assertIn("TECH-PRIEST", clade.all_keywords(clade.model_type("Servitor Underseer")))
        self.assertNotIn("TECH-PRIEST", clade.all_keywords(clade.model_type("Gun Servitors")))

    def test_doctrina_imperatives(self):
        rangers = {"view": A, "datasheet": "Skitarii Rangers"}  # BATTLELINE
        def rifle(sel):
            return self.pools(rangers, phase="shooting", weapons=["Galvanic rifle"], distance=24,
                              selections={"Doctrina Imperatives": sel})["Galvanic rifle"]
        prot, conq, both = rifle("protector"), rifle("conqueror"), rifle(["protector", "conqueror"])
        self.assertEqual((prot["skill"], prot["AP"]), (3, 0))
        self.assertEqual((conq["skill"], conq["AP"]), (4, -1))
        self.assertEqual((both["skill"], both["AP"]), (3, -1))

    def test_battle_protocols(self):
        robots = {"view": A, "datasheet": "Kastelan Robots", "attached": [{"datasheet": "Cybernetica Datasmith"}]}
        base = self.pools(robots, phase="fight", weapons=["Twin Kastelan fist"])
        conq = self.pools(robots, phase="fight", weapons=["Twin Kastelan fist"], selections={"Battle Protocols": "conqueror"})
        self.assertEqual(int(conq["Twin Kastelan fist"]["attacks"]), int(base["Twin Kastelan fist"]["attacks"]) + 2)


if __name__ == "__main__":
    unittest.main()

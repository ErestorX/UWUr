"""Imperial Knights: data (Code Chivalric army rule, [RAPID FIRE D6+3]) and faction
encodings (Bondsman abilities chosen by the Armiger, Code Chivalric qualities)."""
import unittest

from uwur.db import Database
from uwur.webapi import compute

from .helpers import DB_ROOT, needs_db

K = "imperial_knights"


@needs_db
class ImperialKnights(unittest.TestCase):
    db = Database(DB_ROOT)
    boyz = {"view": "orks", "datasheet": "Boyz"}

    def pools(self, attacker, defender=None, **kw):
        payload = {"attacker": attacker, "defender": defender or self.boyz, "trials": 200, **kw}
        return {p["weapon"]: p for p in compute(self.db, payload)["pools"]}

    def test_import(self):
        f = self.db.faction(K)
        self.assertEqual((len(f.datasheets), len(f.detachments)), (28, 8))
        self.assertIn("Code Chivalric", [r.name for r in f.army_rules])
        hekhtur = next(d for d in f.datasheets if d.name == "Sir Hekhtur")
        self.assertEqual([p.points for p in hekhtur.points], [0])
        self.assertEqual(next(d for d in f.datasheets if d.name == "Canis Rex").linked, ["Sir Hekhtur"])

    def test_shared_admech_allies(self):
        # Questor Forgepact allies are the Adeptus Mechanicus datasheets; only the Knights' army
        # rules apply in a Knights army (D34), so no Doctrina Imperatives.
        f = self.db.faction(K)
        rangers = next(d for d in f.datasheets if d.name == "Skitarii Rangers")
        self.assertEqual((rangers.book, rangers.army_rules), ("Adeptus Mechanicus", []))
        self.assertFalse((DB_ROOT / K / "datasheets" / "skitarii_rangers.json").exists())
        self.assertNotIn("Doctrina Imperatives", [r.name for r in f.army_rules])
        p = self.pools({"view": K, "datasheet": "Skitarii Rangers"}, phase="shooting", weapons=["Galvanic rifle"],
                       distance=24, selections={"Doctrina Imperatives": "protector"})
        self.assertEqual(p["Galvanic rifle"]["skill"], 4)  # BS 4+, no Protector Imperative

    def test_rapid_fire_dice(self):
        paladin = {"view": K, "datasheet": "Knight Paladin"}
        far = self.pools(paladin, phase="shooting", weapons=["Rapid-fire battle cannon"], distance=48)
        near = self.pools(paladin, phase="shooting", weapons=["Rapid-fire battle cannon"], distance=12)
        self.assertEqual((far["Rapid-fire battle cannon"]["attacks"], near["Rapid-fire battle cannon"]["attacks"]),
                         ("D6+5", "2D6+8"))  # A D6+3, [RAPID FIRE D6+3] within 36", [BLAST] +2 vs 10 Boyz

    def test_bondsman(self):
        helverin = {"view": K, "datasheet": "Armiger Helverin"}
        base = self.pools(helverin, phase="shooting", weapons=["Armiger autocannon"], distance=24)
        duty = self.pools(helverin, phase="shooting", weapons=["Armiger autocannon"], distance=24,
                          selections={"Bondsman": "crusader"})
        self.assertEqual((base["Armiger autocannon"]["hit_mod"], duty["Armiger autocannon"]["hit_mod"]), (0, 1))
        # The Knight itself is never affected by a Bondsman ability.
        crusader = self.pools({"view": K, "datasheet": "Knight Crusader"}, phase="shooting",
                              weapons=["Avenger gatling cannon"], distance=24, selections={"Bondsman": "crusader"})
        self.assertEqual(crusader["Avenger gatling cannon"]["hit_mod"], 0)

    def test_code_chivalric_and_thunderstomp(self):
        att = {"view": K, "datasheet": "Knight Castellan", "detachments": ["Valourstrike Lance"],
               "stratagems": ["Thunderstomp"]}
        p = self.pools(att, phase="fight", weapons=["Titanic feet"],
                       selections={"Code Chivalric": ["martial_valour"]})["Titanic feet"]
        self.assertEqual((p["attacks"], p["hit_reroll"], p["wound_reroll"]), ("12", "one", "one"))


if __name__ == "__main__":
    unittest.main()

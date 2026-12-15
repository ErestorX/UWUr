"""uwur/webapi.py, the JSON adapter behind the mathhammer page (tools/serve_ui.py): payloads in,
results out, points by model breakdown, errors."""
import unittest

from uwur.db import Database
from uwur.webapi import ApiError, compute

from .helpers import DB_ROOT, needs_db


def side(view, sheet, **kw):
    return {"view": view, "datasheet": sheet, **kw}


@needs_db
class WebApi(unittest.TestCase):
    db = Database(DB_ROOT)

    def test_shooting(self):
        r = compute(self.db, {
            "attacker": side("space_marines/_space_marines", "Intercessor Squad", counts={"Intercessor": 9}),
            "defender": side("orks", "Boyz"),
            "phase": "shooting", "weapons": ["Bolt Rifle:Focused Fire"], "distance": 10,
            "flags": ["attacker.on_objective"], "trials": 500})
        self.assertEqual(r["attacker"]["points"], 150)  # 10 Intercessors (2.9.0)
        self.assertEqual(len(r["pools"]), 1)
        self.assertEqual(r["pools"][0]["attacks"], "2")  # Rapid Fire within half range
        self.assertGreater(r["sim"]["mean_kills"], 0)
        self.assertAlmostEqual(sum(r["sim"]["kills_dist"]), 1.0, places=2)

    def test_leader_enhancement_stratagem(self):
        r = compute(self.db, {
            "attacker": side("space_marines/_space_marines", "Intercessor Squad", leader={"datasheet": "Captain"},
                             detachments=["Gladius Task Force"], enhancement="Artificer Armour",
                             stratagems=["Might of Angels"]),
            "defender": side("orks", "Boyz", detachments=["War Horde"]),
            "phase": "fight", "weapons": ["Master-crafted Power Weapon"], "flags": ["attacker.charged"],
            "activated": ["Finest Hour"], "trials": 200})
        pool = r["pools"][0]
        self.assertEqual(pool["attacks"], "9")
        self.assertIn("Might of Angels", pool["applied"])
        self.assertNotIn("Artificer Armour", pool["applied"])  # defensive rule: not part of the attack
        self.assertEqual(r["attacker"]["points"], 80 + 90 + 15)

    def test_points_by_composition(self):
        # 6 models cost 115 (3 Headtakers + 3 Hunting Wolves) or 170 (6 Headtakers)
        def points(counts):
            return compute(self.db, {
                "attacker": side("space_marines/space_wolves", "Wolf Guard Headtakers", counts=counts),
                "defender": side("orks", "Boyz"), "phase": "fight",
                "weapons": ["Paired Master-crafted Power Weapons"], "trials": 20})["attacker"]["points"]
        self.assertEqual(points({"Wolf Guard Headtaker": 3, "Hunting Wolf": 3}), 115)
        self.assertEqual(points({"Wolf Guard Headtaker": 6, "Hunting Wolf": 0}), 170)

    def test_merged_profile_names_with_commas(self):
        # "Deathwatch Veteran with Stalker Bolt Rifle, Bolt Pistol and Knives and Fists, Kill Team Sergeant, ..."
        ds = next(d for d in self.db.faction("space_marines/deathwatch").datasheets if d.name == "Decimus Kill Team")
        self.assertEqual({ln.model for ln in ds.composition} - {m.name for m in ds.models}, set())

    def test_errors(self):
        with self.assertRaises(ApiError):
            compute(self.db, {"attacker": side("orks", "Nope"), "defender": side("orks", "Boyz")})


if __name__ == "__main__":
    unittest.main()

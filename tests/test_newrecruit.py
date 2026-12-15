"""NewRecruit import, offline (fixtures are trimmed copies of two shared lists)."""
import json
import unittest

from uwur.db import Database
from uwur.importers.newrecruit import best_match, parse, share_key
from uwur.webapi import compute

from .helpers import DB_ROOT, FIXTURES, needs_db

FIX = FIXTURES / "newrecruit"


def roster(key):
    return parse(Database(DB_ROOT), json.loads((FIX / f"{key}.json").read_text(encoding="utf-8")), key)


class Matching(unittest.TestCase):
    def test_share_key(self):
        self.assertEqual(share_key("https://www.newrecruit.eu/app/list/AwCnh"), "AwCnh")
        self.assertEqual(share_key("Epg7F"), "Epg7F")
        with self.assertRaises(ValueError):
            share_key("not a key!")

    def test_best_match(self):
        self.assertEqual(best_match("Power fist", ["Power Fist", "Chainsword"]), "Power Fist")
        self.assertEqual(best_match("Bladeguard Veterans", ["Bladeguard Veteran Sergeant", "Bladeguard Veteran"]),
                         "Bladeguard Veteran")
        self.assertEqual(best_match("Nob w/ Kombi-rokkit and Kustom Krumpa", ["Nob"]), "Nob")
        self.assertEqual(best_match("Squigosaur’s jaws", ["Squigosaur's Jaws", "Slugga"]), "Squigosaur's Jaws")


@needs_db
class Rosters(unittest.TestCase):
    def test_blood_angels(self):
        r = roster("AwCnh")
        self.assertEqual(r.view, "space_marines/blood_angels")
        self.assertEqual(r.detachments, ["Encarmine Speartip", "Assault Brethren", "Tacticus Attack Force"])
        self.assertEqual(r.warnings, [])
        jp = next(u for u in r.units if u.datasheet == "Captain With Jump Pack")
        self.assertEqual((jp.role, jp.enhancement), ("leader", "Angelic Executioner"))
        self.assertIn("Thunder Hammer", jp.models[0].wargear)
        bg = next(u for u in r.units if u.datasheet == "Bladeguard Veteran Squad")
        self.assertEqual(bg.counts(), {"Bladeguard Veteran Sergeant": 1, "Bladeguard Veteran": 5})
        priest = next(u for u in r.units if u.attached_to == bg.uid)
        self.assertEqual(priest.role, "support")

    def test_orks(self):
        r = roster("Epg7F")
        self.assertEqual((r.view, r.warnings), ("orks", []))
        gun = next(u for u in r.units if u.datasheet == "Gunwagon")
        self.assertEqual(gun.models[0].wargear.count("Big Shoota"), 4)
        mega = next(u for u in r.units if u.datasheet == "Meganobz")
        self.assertEqual(mega.counts(), {"Meganob": 5})
        self.assertEqual(sorted(m.wargear[0] for m in mega.models), ["Killsaw", "Kombi-weapon"])

    def test_matchup_from_lists(self):
        r = roster("Epg7F")
        gun = next(u for u in r.units if u.datasheet == "Gunwagon")
        res = compute(Database(DB_ROOT), {
            "attacker": {"view": r.view, "datasheet": gun.datasheet, "counts": gun.counts(), "wargear": gun.wargear(),
                         "detachments": r.detachments},
            "defender": {"view": "orks", "datasheet": "Boyz"},
            "phase": "shooting", "weapons": ["Big Shoota"], "distance": 12, "trials": 200})
        self.assertEqual(res["pools"][0]["count"], 4)


if __name__ == "__main__":
    unittest.main()

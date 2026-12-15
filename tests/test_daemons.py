"""Chaos Daemons: import fixes (Horrors' Split models, detachment keywords, shared Chaos Space
Marines datasheets) and faction encodings (Shadow Legion, Daemonic Allegiance)."""
import unittest

from uwur.db import Database
from uwur.webapi import build_side, compute

from .helpers import DB_ROOT, needs_db

D = "chaos_daemons"


@needs_db
class ChaosDaemons(unittest.TestCase):
    db = Database(DB_ROOT)

    def sheet(self, name):
        return next(d for d in self.db.faction(D).datasheets if d.name == name)

    def test_import(self):
        f = self.db.faction(D)
        self.assertEqual((len(f.datasheets), len(f.detachments)), (53 + 21, 9))
        pink = self.sheet("Pink Horrors")  # Blue / Brimstone Horrors join the unit via Split
        lines = {c.model: (c.min, c.max, c.wargear) for c in pink.composition}
        self.assertEqual(lines["Pink Horror"][2], ["Coruscating Pink Flames", "Pink claws"])
        self.assertEqual(lines["Blue Horror"][:2], (0, 20))
        self.assertEqual(lines["Brimstone Horror"][2], ["Coruscating Yellow Flames", "Yellow claws"])
        self.assertEqual(self.sheet("Skull Altar").composition[0].wargear, [])  # "equipped with: nothing"
        letters = self.sheet("Bloodletters")
        self.assertNotIn("SHADOW LEGION", letters.keywords)
        self.assertEqual(letters.detachment_keywords, {"Shadow Legion": ["SHADOW LEGION"]})
        # Possessed is a Chaos Space Marines datasheet, given SHADOW LEGION / UNDIVIDED here only.
        self.assertEqual(self.sheet("Possessed").book, "Chaos Space Marines")
        self.assertEqual(self.sheet("Possessed").detachment_keywords["Shadow Legion"], ["SHADOW LEGION", "UNDIVIDED"])
        csm = next(d for d in self.db.faction("chaos_space_marines").datasheets if d.name == "Possessed")
        self.assertEqual(csm.detachment_keywords, {})

    def test_detachment_keywords_applied(self):
        side = {"view": D, "datasheet": "Possessed"}
        plain = build_side(self.db, side).unit.keywords
        shadow = build_side(self.db, {**side, "detachments": ["Shadow Legion"]}).unit.keywords
        self.assertNotIn("SHADOW LEGION", plain)
        self.assertTrue({"SHADOW LEGION", "UNDIVIDED"} <= shadow)

    def test_gloam_rot(self):
        def wound_mod(dets):
            r = compute(self.db, {"attacker": {"view": "orks", "datasheet": "Meganobz"},
                                  "defender": {"view": D, "datasheet": "Plaguebearers", "detachments": dets},
                                  "phase": "fight", "weapons": ["Power Klaw"], "trials": 100})
            return r["pools"][0]["wound_mod"]
        self.assertEqual((wound_mod([]), wound_mod(["Shadow Legion"])), (0, -1))

    def test_owner_keywords_on_defence(self):
        # `owner:<KW>` tests the defending unit's keywords for its own effects (First Prince of Chaos:
        # SHADOW LEGION TZEENTCH units have Stealth against shooting units more than 12" away, 2.9.0).
        def skill(dets, distance=18):
            r = compute(self.db, {"attacker": {"view": "space_marines/_space_marines", "datasheet": "Intercessor Squad"},
                                  "defender": {"view": D, "datasheet": "Pink Horrors", "detachments": dets},
                                  "phase": "shooting", "weapons": ["Bolt Rifle:Focused Fire"], "distance": distance,
                                  "trials": 100})
            return r["pools"][0]["skill"]
        self.assertEqual((skill([]), skill(["Shadow Legion"])), (3, 4))
        self.assertEqual(skill(["Shadow Legion"], distance=12), 3)  # within 12": no Stealth

    def test_soul_grinder_allegiance(self):
        # Q26: KHORNE (torrent of burning blood) by default, another keyword on request, or the
        # one whose weapon a list already equips.
        def built(**spec):
            u = build_side(self.db, {"view": D, "datasheet": "Soul Grinder", **spec}).unit
            return {w.name for w in u.models[0].weapons}, u.keywords
        weapons, kws = built()
        self.assertIn("Torrent of burning blood", weapons)
        self.assertIn("KHORNE", kws)
        weapons, kws = built(keyword_choice="TZEENTCH")
        self.assertTrue("Warp gaze" in weapons and "Torrent of burning blood" not in weapons)
        self.assertTrue("TZEENTCH" in kws and "KHORNE" not in kws)
        _, kws = built(wargear={"Soul Grinder": ["Harvester cannon", "Iron claw", "Warpclaw", "Phlegm bombardment"]})
        self.assertIn("NURGLE", kws)

    def test_split_counts(self):
        # Q26: Split arithmetic. 2 Blue Horrors per Pink Horror destroyed, 1 Brimstone Horror per
        # Blue Horror destroyed; the unit can exceed its starting strength.
        pink = self.sheet("Pink Horrors")
        self.assertEqual(pink.count_bounds({"Pink Horror": 10}),
                         {"Pink Horror": (0, 10), "Blue Horror": (0, 0), "Brimstone Horror": (0, 0)})
        self.assertEqual(pink.clamp_counts({"Pink Horror": 4, "Blue Horror": 20, "Brimstone Horror": 9}),
                         {"Pink Horror": 4, "Blue Horror": 12, "Brimstone Horror": 0})
        counts = {"Pink Horror": 4, "Blue Horror": 10, "Brimstone Horror": 2}
        side = build_side(self.db, {"view": D, "datasheet": "Pink Horrors", "counts": counts})
        self.assertEqual((len(side.unit.models), side.points), (16, 150))
        self.assertEqual(self.sheet("Blue Horrors").count_bounds({"Blue Horrors": 3})["Brimstone Horror"], (0, 7))

    def test_fates_in_flux(self):
        # Flux tokens spent freely (Q26): one die re-rolled per selected roll.
        def run(choice, defend=False):
            daemons = {"view": D, "datasheet": "Pink Horrors", "detachments": ["Scintillating Legion"]}
            marines = {"view": "space_marines/_space_marines", "datasheet": "Intercessor Squad"}
            r = compute(self.db, {"attacker": marines if defend else daemons, "defender": daemons if defend else marines,
                                  "phase": "shooting", "distance": 12, "trials": 100,
                                  "weapons": ["Bolt Rifle:Focused Fire" if defend else "Coruscating Pink Flames"],
                                  "selections": {"Fates in Flux": choice} if choice else {}})
            return r["expected"]["unsaved"]
        self.assertGreater(run(["hit", "wound"]), run(None))
        self.assertLess(run(["save"], defend=True), run(None, defend=True))

    def test_daemon_prince_allegiance(self):
        # Q27: the Daemon Princes choose their keyword like the Soul Grinder
        prince = {"view": D, "datasheet": "Daemon Prince of Chaos"}
        self.assertEqual(self.sheet("Daemon Prince of Chaos").keyword_choices,
                         {"KHORNE": [], "TZEENTCH": [], "NURGLE": [], "SLAANESH": []})
        def strength(kw):
            r = compute(self.db, {"attacker": {**prince, "keyword_choice": kw}, "defender": {"view": "orks", "datasheet": "Boyz"},
                                  "phase": "fight", "trials": 50})
            return {p["weapon"]: p["S"] for p in r["pools"]}
        khorne, slaanesh = strength(None), strength("SLAANESH")
        self.assertTrue(all(khorne[w] == slaanesh[w] + 2 for w in khorne))
        self.assertIn("KHORNE", build_side(self.db, prince).unit.keywords)

    def test_shadow_legion_csm_units(self):
        # Q27: Chaos Space Marines units only through Shadow Legion, without their own army rules;
        # Disciples of Be'lakor gives Dark Pacts to SHADOW LEGION UNDIVIDED units (Be'lakor included)
        man = self.db.manifest(D)
        self.assertEqual(man.shared_detachments["Possessed"], ["Shadow Legion"])
        self.assertEqual(self.sheet("Possessed").army_rules, [])
        rules = lambda side: {ur.rule.name for ur in build_side(self.db, side).unit.rules}
        for name in ("Possessed", "Be'lakor"):
            side = {"view": D, "datasheet": name}
            self.assertNotIn("Dark Pacts", rules(side))
            self.assertIn("Dark Pacts", rules({**side, "detachments": ["Shadow Legion"]}))
        self.assertNotIn("The Shadow of Chaos", rules({"view": D, "datasheet": "Possessed", "detachments": ["Shadow Legion"]}))


if __name__ == "__main__":
    unittest.main()

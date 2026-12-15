"""World Eaters, Emperor's Children, Death Guard, Thousand Sons: import (army rule names, units
shared with Chaos Space Marines through Cult of the Dark Gods) and faction encodings."""
import unittest

from uwur.db import Database
from uwur.webapi import build_side, compute

from .helpers import DB_ROOT, needs_db

MARINES = {"view": "space_marines/_space_marines", "datasheet": "Intercessor Squad"}


@needs_db
class Legions(unittest.TestCase):
    db = Database(DB_ROOT)

    def sheet(self, folder, name):
        return next(d for d in self.db.faction(folder).datasheets if d.name == name)

    def pool(self, attacker, defender, weapon, phase="fight", **kw):
        payload = {"attacker": attacker, "defender": defender, "phase": phase, "weapons": [weapon],
                   "distance": 12, "trials": 50, **kw}
        return compute(self.db, payload)["pools"][0]

    def test_import(self):
        sizes = {f: (len(self.db.faction(f).datasheets), len(self.db.faction(f).detachments))
                 for f in ("world_eaters", "emperors_children", "death_guard", "thousand_sons")}
        self.assertEqual(sizes, {"world_eaters": (30, 8), "emperors_children": (23, 10),
                                 "death_guard": (36, 9), "thousand_sons": (34, 9)})
        # "Nurgle's Gift (Aura)" on the datasheet names the army rule "Nurgle's Gift"
        self.assertEqual(self.sheet("death_guard", "Plague Marines").army_rules, ["Nurgle's Gift"])
        gift = next(r for r in self.db.faction("death_guard").army_rules if r.name == "Nurgle's Gift")
        self.assertNotIn("Pact of Decay", gift.text)  # the next rule's box is not part of it
        self.assertEqual(self.sheet("world_eaters", "Bloodcrushers").composition[0].wargear,
                         ["Hellblade", "Bladed horn"])
        # the Legion's daemon units are only included through one detachment
        self.assertEqual(self.sheet("world_eaters", "Bloodletters").requires_detachment, ["Khorne Daemonkin"])
        self.assertEqual(self.sheet("thousand_sons", "Flamers").requires_detachment, ["Changehost of Deceit"])
        self.assertEqual(self.sheet("world_eaters", "Khorne Berzerkers").requires_detachment, [])

    def test_cult_of_the_dark_gods(self):
        # The four Cult units are stored with their Legion and shared with Chaos Space Marines,
        # where their Faction keywords are HERETIC ASTARTES and they have no army rule.
        csm = self.sheet("chaos_space_marines", "Khorne Berzerkers")
        self.assertEqual((csm.book, csm.faction_keywords, csm.army_rules),
                         ("World Eaters", ["HERETIC ASTARTES"], []))
        we = self.sheet("world_eaters", "Khorne Berzerkers")
        self.assertEqual((we.faction_keywords, we.army_rules), (["WORLD EATERS"], ["Blessings of Khorne"]))
        rules = lambda view: {ur.rule.name for ur in build_side(self.db, {"view": view, "datasheet": "Khorne Berzerkers"}).unit.rules}
        self.assertIn("Blessings of Khorne", rules("world_eaters"))
        self.assertNotIn("Blessings of Khorne", rules("chaos_space_marines"))

    def test_blessings_of_khorne(self):
        zerkers = {"view": "world_eaters", "datasheet": "Khorne Berzerkers"}
        sel = {"Blessings of Khorne": ["warp_blades", "martial_excellence"]}
        p = self.pool(zerkers, MARINES, "Chainblade", selections=sel)
        self.assertEqual((p["lethal"], p["sustained"]), (True, "1"))
        # BLOOD LEGIONS units do not have the ability
        letters = {"view": "world_eaters", "datasheet": "Bloodletters"}
        weapon = next(w.name for w in self.sheet("world_eaters", "Bloodletters").weapons)
        self.assertFalse(self.pool(letters, MARINES, weapon, selections=sel)["lethal"])

    def test_nurgles_gift(self):
        marines = {"view": "death_guard", "datasheet": "Plague Marines"}
        t = lambda flags, sel: self.pool(marines, MARINES, "Plague knives", flags=flags,
                                         selections={"Nurgle's Gift": sel})
        plain, afflicted = t([], "rattlejoint_ague"), t(["target.afflicted"], "rattlejoint_ague")
        self.assertEqual((plain["T"], afflicted["T"]), (5, 4))
        self.assertEqual((plain["save"]["Sv"], afflicted["save"]["Sv"]), (3, 4))

    def test_cabal_rituals(self):
        # Every THOUSAND SONS unit benefits from the Rituals, even without the Cabal ability
        rhino = {"view": "thousand_sons", "datasheet": "Chaos Rhino"}
        ap = lambda sel: self.pool(rhino, MARINES, "Inferno combi-bolter", phase="shooting",
                                   selections={"Cabal of Sorcerers": sel})["AP"]
        self.assertEqual(ap(["twist_of_fate_12"]) - ap([]), -2)

    def test_all_is_dust(self):
        # +1 to armour saves against attacks with an unmodified Damage of 1
        rubrics = {"view": "thousand_sons", "datasheet": "Rubric Marines"}
        r = compute(self.db, {"attacker": MARINES, "defender": {**rubrics, "detachments": ["Rubricae Phalanx"]},
                              "phase": "shooting", "weapons": ["Bolt Pistol"], "distance": 12, "trials": 50})
        base = compute(self.db, {"attacker": MARINES, "defender": rubrics,
                                 "phase": "shooting", "weapons": ["Bolt Pistol"], "distance": 12, "trials": 50})
        self.assertLess(r["expected"]["unsaved"], base["expected"]["unsaved"])

    def test_granted_army_rules(self):
        # Q28: Might of Khorne (Blood Tithe option) / Icon of War give BLOOD LEGIONS units the
        # Blessings of Khorne; Reverberant Rancidity gives PLAGUE LEGIONS units Nurgle's Gift
        letters = {"view": "world_eaters", "datasheet": "Bloodletters", "detachments": ["Khorne Daemonkin"]}
        rules = lambda side, sel=None: {ur.rule.name for ur in build_side(self.db, side, sel).unit.rules}
        self.assertNotIn("Blessings of Khorne", rules(letters))
        self.assertIn("Blessings of Khorne", rules(letters, {"Blood Tithe": ["might_of_khorne"]}))
        self.assertIn("Blessings of Khorne", rules({**letters, "enhancement": "Icon of War"}))
        weapon = next(w.name for w in self.sheet("world_eaters", "Bloodletters").weapons)
        p = self.pool(letters, MARINES, weapon,
                      selections={"Blood Tithe": ["might_of_khorne"], "Blessings of Khorne": ["warp_blades"]})
        self.assertTrue(p["lethal"])
        bearers = {"view": "death_guard", "datasheet": "Plaguebearers"}
        self.assertNotIn("Nurgle's Gift", rules(bearers))
        self.assertIn("Nurgle's Gift", rules({**bearers, "detachments": ["Tallyband Summoners"]}))

    def test_questor_forgepact_allies(self):
        man = self.db.manifest("imperial_knights")
        self.assertEqual(man.shared_detachments["Skitarii Rangers"], ["Questor Forgepact"])
        knights = self.db.faction("imperial_knights")
        self.assertNotIn("Doctrina Imperatives", [r.name for r in knights.army_rules])  # D34
        # only the army's own army rules: no Cult unit rules in Chaos Space Marines
        csm = {r.name for r in self.db.faction("chaos_space_marines").army_rules}
        self.assertEqual(csm, {"Dark Pacts", "Cult of the Dark Gods", "Strategic Commander"})
        # another faction's army rule is loaded when this army's detachment grants it
        self.assertIn("Dark Pacts", {r.name for r in self.db.faction("chaos_daemons").army_rules})


if __name__ == "__main__":
    unittest.main()

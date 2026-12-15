"""Wargear that changes its bearer's characteristics (Storm Shield +1 W, Relic Shield,
'this model has +1 T' enhancements): per-model W in allocation, unit wounds, strength state,
the unit's T (19.02) and wargear points."""
import unittest

from uwur.db import Database
from uwur.engine import Matchup, Situation
from uwur.webapi import build_side, compute

from .helpers import DB_ROOT, SM, needs_db

IH = "space_marines/iron_hands"


@needs_db
class Wargear(unittest.TestCase):
    db = Database(DB_ROOT)
    boyz = {"view": "orks", "datasheet": "Boyz", "counts": {"Boy": 19}}

    def fight(self, defender):
        return compute(self.db, {"attacker": self.boyz, "defender": defender, "phase": "fight",
                                 "weapons": ["Choppa"], "trials": 3000})

    def test_storm_shields(self):
        plain = {"view": SM, "datasheet": "Terminator Assault Squad"}
        gear = ["Storm Shield", "Thunder Hammer"]
        shields = {**plain, "wargear": {"Terminator Sergeant": gear, "Terminator#0": gear, "Terminator#1": gear}}
        a, b = self.fight(plain), self.fight(shields)
        self.assertEqual((a["defender"]["wounds"], b["defender"]["wounds"]), (15, 18))
        self.assertEqual(b["defender"]["points"] - a["defender"]["points"], 30)  # +10 per Storm Shield (2.9.0)
        self.assertLess(b["sim"]["mean_kills"], a["sim"]["mean_kills"])
        # Shielded (4 W) and plain (3 W) Terminators are different allocation groups.
        self.assertEqual(sorted(st.W for st in self._stats(shields).values()), [3, 3, 4, 4, 4])

    def test_unit_wide_rules_carried_by_one_model(self):
        # "Models in the bearer's unit have a 5+ invulnerable save": the Theyn's Weavefield Crest
        # covers the whole unit, not just the Theyn
        stats = self._stats({"view": "leagues_of_votann", "datasheet": "Hearthkyn Warriors"})
        self.assertEqual({st.InSv for st in stats.values()}, {5})
        # an enhancement on the leader ("while the bearer is leading a unit...") reaches the squad's
        # own weapons: Peerless Eradicator on a Skitarii Marshal, [SUSTAINED HITS 1] for the Rangers
        def sustained(enhancement):
            rangers = {"view": "adeptus_mechanicus", "datasheet": "Skitarii Rangers", "detachments": ["Rad-Zone Corps"],
                       "leader": {"datasheet": "Skitarii Marshal", "enhancement": enhancement}}
            return compute(self.db, {"attacker": rangers, "defender": self.boyz, "phase": "shooting",
                                     "weapons": ["Galvanic rifle"], "distance": 20, "trials": 0})["pools"][0]["sustained"]
        self.assertEqual((sustained(None), sustained("Peerless Eradicator")), (None, "1"))

    def _stats(self, side):
        dfn = build_side(self.db, side).unit
        att = build_side(self.db, self.boyz).unit
        m = Matchup(att, dfn, ["Choppa"], Situation("fight"))
        return m.pools()[0].stats

    def test_relic_shield_strength_state(self):
        side = {"view": SM, "datasheet": "Captain",
                "wargear": {"Captain": ["Heavy Bolt Pistol", "Relic Shield", "Master-crafted Power Weapon"]}}
        cap = build_side(self.db, side).unit
        Matchup(build_side(self.db, self.boyz).unit, cap, ["Choppa"], Situation("fight"))
        self.assertEqual((cap.models[0].stat("W"), cap.models[0].wounds_left), (6, 6))
        cap.models[0].wounds_lost = 3  # 3 of 6 left: half strength, not below it (01.02.01)
        self.assertIn("at_or_below_half_strength", cap.strength_state())
        self.assertNotIn("below_half_strength", cap.strength_state())

    def test_bearer_toughness(self):
        # The Flesh is Weak: "This model has +1 T" -- the unit's T while alone, not while leading.
        def T(side):
            return self.fight({"view": IH, "detachments": ["Medusa's Wrath"], **side})["pools"][0]["T"]
        self.assertEqual(T({"datasheet": "Captain", "enhancement": "The Flesh is Weak"}), 6)
        self.assertEqual(T({"datasheet": "Captain"}), 5)
        self.assertEqual(T({"datasheet": "Intercessor Squad", "attached": [{"datasheet": "Captain"}],
                            "component_enhancement": None, "enhancement": "The Flesh is Weak"}), 5)


if __name__ == "__main__":
    unittest.main()

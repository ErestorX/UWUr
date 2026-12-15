"""Units lending their rules to a duel (auras, buffs, marks), ad-hoc effects, and wound allocation /
Precision by individual model."""
import unittest

from uwur.api import ApiError, ArmyList, Conditions, Engine, Side, Support, UnitSpec

from .helpers import DB_ROOT, SM, needs_db

DA = "space_marines/dark_angels"
SOR = "adepta_sororitas"


@needs_db
class Supporting(unittest.TestCase):
    engine = Engine(DB_ROOT)
    boyz = Side.of("orks", "Boyz")

    def test_mark_left_by_another_unit(self):
        # Immolator's Purge and Cleanse: the unit it marked loses the Benefit of Cover against
        # every friendly unit's ranged attacks
        cond = Conditions(distance=20, flags=["target.in_cover", "target.marked"])
        plain = self.engine.duel(Side.of(SOR, "Battle Sisters Squad"), self.boyz, cond)
        helped = self.engine.duel(Side.of(SOR, "Battle Sisters Squad", support=[Support(UnitSpec("Immolator"))]),
                                  self.boyz, cond)
        self.assertIn("Benefit of Cover", plain.pools[0]["applied"])
        self.assertEqual(helped.pools[0]["applied"], ["Purge and Cleanse (Immolator)"])
        self.assertGreater(helped.damage, plain.damage)
        options = self.engine.options(Side.of(SOR, "Battle Sisters Squad", support=[Support(UnitSpec("Immolator"))]),
                                      self.boyz)
        self.assertEqual(options.flags["target.marked"], ["Purge and Cleanse (Immolator)"])

    def test_aura_activation_and_range(self):
        army = ArmyList(DA, [], [UnitSpec("Intercessor Squad"), UnitSpec("Lion El'jonson")])
        fight = Conditions(phase="fight")

        def rerolls(*support, **side):
            p = self.engine.duel(army.side(0, support=list(support), **side), self.boyz, fight).pools[0]
            return p["hit_reroll"], p["wound_reroll"], p["applied"]

        exemplar = ["Martial Exemplar"]
        self.assertEqual(rerolls(1), (None, None, []))  # a Primarch pick: used only when activated
        lent = ("ones", "ones", ["Martial Exemplar (Lion El'jonson)"])
        self.assertEqual(rerolls(Support(army.units[1], activated=exemplar)), lent)
        self.assertEqual(rerolls(Support(army.units[1], activated=exemplar, distance=6)), lent)
        self.assertEqual(rerolls(Support(army.units[1], activated=exemplar, distance=7))[:2], (None, None))
        self.assertEqual(rerolls(Support(army.units[1], activated=exemplar, rules=["No Hiding from the Watchers"]))[:2],
                         (None, None))
        self.assertEqual(rerolls(1, activated=["Martial Exemplar (Lion El'jonson)"]), lent)  # by its lent name

    def test_support_options(self):
        army = ArmyList(DA, [], [UnitSpec("Intercessor Squad"), UnitSpec("Lion El'jonson"), UnitSpec("Hellblaster Squad")])
        fight = self.engine.support_options(army, 0, "attacker", "fight")
        self.assertEqual([o.name for o in fight], ["Lion El'jonson"])
        rule = next(r for r in fight[0].rules if r.name == "Martial Exemplar")
        self.assertEqual((rule.scope, rule.range, rule.optional), ("friendly", 6, True))
        # melee re-rolls do not help shooting; Feel No Pain helps a defender
        self.assertNotIn("Martial Exemplar", [r.name for o in self.engine.support_options(army, 0) for r in o.rules])
        defending = self.engine.support_options(army, 0, "defender", "shooting")
        self.assertEqual([r.name for r in defending[0].rules], ["No Hiding from the Watchers"])

    def test_army_list_support_in_matrix(self):
        army = ArmyList(DA, [], [UnitSpec("Intercessor Squad"), UnitSpec("Lion El'jonson"), UnitSpec("Intercessor Squad")],
                        support=[Support(UnitSpec("Lion El'jonson"), activated=["Martial Exemplar"], supports=[0])])
        self.assertEqual(len(army.side(0).support), 1)
        self.assertEqual(army.side(2).support, [])  # not one of the units it supports
        self.assertEqual(army.side(1).support, [])  # never itself
        m = self.engine.matrix(army, ArmyList("orks", [], [UnitSpec("Boyz")]), phases=("fight",))
        helped, alone = (m.cell("ab", i, 0, "fight").damage for i in (0, 2))
        self.assertGreater(helped, alone)
        self.assertEqual(ArmyList.from_dict(army.to_dict()), army)

    def test_extra_effects(self):
        plain = self.engine.duel(Side.of(SM, "Intercessor Squad"), self.boyz, Conditions(phase="fight"))
        extra = self.engine.duel(Side.of(SM, "Intercessor Squad", extra_effects=["off: hit+1"]), self.boyz,
                                 Conditions(phase="fight"))
        self.assertEqual((plain.pools[0]["hit_mod"], extra.pools[0]["hit_mod"]), (0, 1))
        self.assertEqual(extra.pools[0]["applied"], ["Extra: off: hit+1"])
        with self.assertRaises(ApiError):
            self.engine.duel(Side.of(SM, "Intercessor Squad", extra_effects=["off: nonsense"]), self.boyz)


@needs_db
class ModelInstances(unittest.TestCase):
    engine = Engine(DB_ROOT)
    gear = ["Bolt Pistol", "Bolt Rifle", "Grenade Launcher", "Knives and Fists"]
    squad = Side(SM, UnitSpec("Intercessor Squad", wargear={"Intercessor#3": gear},
                              attached=[UnitSpec("Lieutenant"), UnitSpec("Lieutenant")]))

    def test_attached_models_have_their_own_names(self):
        r = self.engine.duel(Side.of("orks", "Boyz"), self.squad, Conditions(phase="fight"))
        names = [i["name"] for i in r.defender["instances"]]
        self.assertEqual(len(set(names)), len(names))
        self.assertEqual(names[-2:], ["Lieutenant#0", "Lieutenant#1"])  # characters last
        launcher = next(i for i in r.defender["instances"] if i["name"] == "Intercessor#3")
        self.assertIn("Grenade Launcher", launcher["wargear"])

    def test_allocation_by_model(self):
        boyz = Side.of("orks", "Boyz", counts={"Boy": 19})

        def duel(order):
            return self.engine.duel(boyz, self.squad, Conditions(phase="fight", flags=["attacker.charged"],
                                                                 allocation=order), trials=20000)

        first, last = duel(["Intercessor#3"]), duel(["Intercessor#0", "Intercessor#1", "Intercessor#2"])
        self.assertEqual(first.expected, last.expected)
        self.assertEqual(first.defender["instances"][0]["name"], "Intercessor#3")
        self.assertLess(first.sim["alive"]["Intercessor#3"], last.sim["alive"]["Intercessor#3"])
        self.assertAlmostEqual(first.sim["mean_wounds"], last.sim["mean_wounds"], delta=0.15)

    def test_precision_target_by_model(self):
        snipers = Side.of(SM, "Eliminator Squad")
        alive = {t: self.engine.duel(snipers, self.squad, Conditions(distance=20, precision_target=t),
                                     trials=20000).sim["alive"] for t in ("Lieutenant#0", "Lieutenant#1")}
        self.assertEqual(alive["Lieutenant#0"]["Lieutenant#1"], 1.0)
        self.assertEqual(alive["Lieutenant#1"]["Lieutenant#0"], 1.0)
        self.assertLess(alive["Lieutenant#1"]["Lieutenant#1"], 0.9)


if __name__ == "__main__":
    unittest.main()

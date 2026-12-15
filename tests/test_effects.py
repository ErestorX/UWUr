"""Rule effects on toy units: the DSL (parse / unparse / JSON), the order characteristic
modifiers apply in (Q3), and the engine applying effects: criticals, selections, snap shooting,
allocation, save re-rolls, state flags, stat conditions, boosts, enemy scope, options, tweaks."""
import unittest

import uwur
from uwur import Dice, build_unit, dsl
from uwur.abilities import LethalHits, SustainedHits
from uwur.effects import Characteristic
from uwur.engine import Matchup, Situation
from uwur.engine.resolve import apply_characteristic, ops_for
from uwur.model import CompositionLine, Datasheet, ModelProfile, ModelType, Rule, Weapon, WeaponProfile


def gun(a=1, skill=3, s=4, ap=0, d=1, abilities=(), name="Gun"):
    return Weapon(name, [WeaponProfile(name, 24, Dice.parse(a), skill, s, ap, Dice.parse(d), list(abilities))])


def sheet(name, models, weapons, abilities=(), keywords=("INFANTRY",)):
    types = [ModelType(n, p) for n, p, _ in models]
    comp = [CompositionLine(n, 1, 20, [w.name for w in weapons]) for n, _, _ in models]
    return Datasheet(name, ["TEST"], list(keywords), types, weapons, comp, abilities=list(abilities))


MEQ = ModelProfile(6, 4, 3, 2, 6, 2)


class DSL(unittest.TestCase):
    CASES = [
        "off ranged if phase:shooting and (attacker.on_objective or target.on_objective): hit+1",
        "def: AP worsen 1",
        "def bearer: Sv set 2, core Feel No Pain 5+",
        "off melee bearer if not attacker.doctrine.assault: S improve 1, AP improve 1",
        "off melee: grant [Sustained Hits 1: non-MONSTER/VEHICLE]",
        "off if target:MONSTER/VEHICLE: reroll wound all, crit hit 5",
        "off select:weapon: grant [Devastating Wounds]",
        "off: oncrit wound {D add 1, AP improve 1}",
        "def: D worsen 1",
        "off ranged: ignore hit, A add 1",
    ]

    def test_roundtrip(self):
        for line in self.CASES:
            with self.subTest(line=line):
                e = dsl.parse_effect(line)
                self.assertEqual(dsl.parse_effect(dsl.unparse_effect(e)), e)

    def test_json_roundtrip(self):
        effects = dsl.parse("\n".join(self.CASES))
        self.assertEqual(uwur.from_data(uwur.to_data(effects)), effects)

    def test_errors(self):
        with self.assertRaises(dsl.DSLError):
            dsl.parse_effect("off: frobnicate 3")


class ModifierOrder(unittest.TestCase):
    def test_q3_order(self):
        # D3 base; +1, halve, -1:  ((3) + 1) / 2 - 1 = 1
        mods = [Characteristic("D", "add", 1), Characteristic("D", "halve", 2), Characteristic("D", "worsen", 1)]
        self.assertEqual(apply_characteristic("D", 3, mods), 1)
        # multiply before add: (2 * 2) + 1 = 5
        self.assertEqual(apply_characteristic("A", 2, [Characteristic("A", "add", 1),
                                                       Characteristic("A", "multiply", 2)]), 5)
        # halving rounds up: 5 / 2 -> 3
        self.assertEqual(apply_characteristic("D", 5, [Characteristic("D", "halve", 2)]), 3)
        # set to '-' stops
        self.assertIsNone(apply_characteristic("OC", 2, [Characteristic("OC", "set", None),
                                                         Characteristic("OC", "add", 1)]))

    def test_ops_fold(self):
        o = ops_for("D", [Characteristic("D", "add", 2), Characteristic("D", "worsen", 1)])
        self.assertEqual((o.add, o.sub), (2, 1))


class EffectResolution(unittest.TestCase):
    def test_on_critical_wound(self):
        rule = Rule("Rending", effects=dsl.parse("off: oncrit wound {AP improve 3}"))
        a = build_unit(sheet("A", [("A", MEQ, 0)], [gun(a=6)], [rule]), {"A": 10})
        t = build_unit(sheet("T", [("T", ModelProfile(6, 4, 2, 1, 6, 1), 0)], [gun()]), {"T": 20})
        e = Matchup(a, t, ["Gun"], Situation("shooting")).expected()
        hits = 60 * 4 / 6
        normal_w, crit_w = hits * 2 / 6, hits * 1 / 6  # S4 vs T4: 4,5 wound, 6 critical
        # normal: 2+ save fails on 1 only; critical: AP-3 -> 5+ effective -> fails on 1-4
        self.assertAlmostEqual(e.unsaved, normal_w / 6 + crit_w * 4 / 6)

    def test_selection(self):
        rule = Rule("Nova", effects=dsl.parse("off select:weapon: grant [Lethal Hits]"))
        a = build_unit(sheet("A", [("A", MEQ, 0)], [gun(), gun(name="Other")], [rule]), {"A": 1})
        t = build_unit(sheet("T", [("T", MEQ, 0)], [gun()]), {"T": 5})
        sit = Situation("shooting", selections={"Nova": "Gun"})
        pools = {p.ra.weapon.name: p.ra for p in Matchup(a, t, ["Gun", "Other"], sit).pools()}
        self.assertTrue(pools["Gun"].lethal)
        self.assertFalse(pools["Other"].lethal)
        pools = Matchup(a, t, ["Gun"], Situation("shooting")).pools()
        self.assertFalse(pools[0].ra.lethal)  # nothing selected -> not applied

    def test_snap_ignores_crit_effects(self):
        rule = Rule("Crits", effects=dsl.parse("off: crit hit 4, reroll hit all"))
        a = build_unit(sheet("A", [("A", MEQ, 0)], [gun(a=6, abilities=[SustainedHits(Dice(plus=2)), LethalHits()])],
                             [rule]), {"A": 1})
        t = build_unit(sheet("T", [("T", MEQ, 0)], [gun()]), {"T": 5})
        ra = Matchup(a, t, ["Gun"], Situation("shooting", {"shooting.snap"})).pools()[0].ra
        self.assertEqual((ra.hit_reroll, ra.crit_hit, ra.sustained, ra.lethal), (None, 7, None, False))
        e = Matchup(a, t, ["Gun"], Situation("shooting", {"shooting.snap"})).expected()
        self.assertAlmostEqual(e.hits, 1.0)

    def test_allocation_worst_save_first_and_override(self):
        good = ModelProfile(6, 4, 2, 1, 6, 1)
        bad = ModelProfile(6, 4, 6, 1, 6, 1)
        t_sheet = sheet("T", [("Good", good, 0), ("Bad", bad, 0)], [gun()])
        a = build_unit(sheet("A", [("A", MEQ, 0)], [gun(a=1, skill=2, s=8, ap=0)]), {"A": 3})
        t = build_unit(t_sheet, {"Good": 3, "Bad": 3})
        sim = Matchup(a, t, ["Gun"], Situation("shooting")).simulate(3000, seed=1)
        # worst save first: only 'Bad' models (6+) absorb attacks -> high kill rate
        e_bad = 3 * 5 / 6 * 5 / 6 * 5 / 6
        self.assertAlmostEqual(sim.mean_kills, e_bad, delta=0.1)
        sim2 = Matchup(a, t, ["Gun"], Situation("shooting", allocation=["Good"])).simulate(3000, seed=1)
        e_good = 3 * 5 / 6 * 5 / 6 * 1 / 6
        self.assertAlmostEqual(sim2.mean_kills, e_good, delta=0.1)

    def test_save_reroll_in_context(self):
        rule = Rule("Shield", effects=dsl.parse("def: reroll save failed"))
        a = build_unit(sheet("A", [("A", MEQ, 0)], [gun(a=1, skill=2, s=8)]), {"A": 10})
        t = build_unit(sheet("T", [("T", ModelProfile(6, 4, 4, 1, 6, 1), 0)], [gun()], [rule]), {"T": 20})
        m = Matchup(a, t, ["Gun"], Situation("shooting"))
        e, s = m.expected(), m.simulate(20000, seed=2)
        self.assertAlmostEqual(e.unsaved, 10 * 5 / 6 * 5 / 6 * 0.25)
        self.assertAlmostEqual(s.mean_kills, e.unsaved, delta=0.08)

    def test_defensive_damage_reduction_on_bearer(self):
        rule = Rule("Sarcophagus", effects=dsl.parse("def bearer: D worsen 1"))
        a = build_unit(sheet("A", [("A", MEQ, 0)], [gun(a=1, skill=2, s=8, ap=-6, d=2)]), {"A": 1})
        t = build_unit(sheet("T", [("T", ModelProfile(6, 4, 3, 10, 6, 1), 0)], [gun()]), {"T": 1})
        t.models[0].rules.append(rule)
        p = Matchup(a, t, ["Gun"], Situation("shooting")).pools()[0]
        st = p.stats[t.models[0].name]
        self.assertEqual(p.ra.damage(st).value(2), 1)


class EffectConditions(unittest.TestCase):
    def units(self, a_rules=(), t_rules=(), weapon=None, n_t=10, t_profile=MEQ):
        a = build_unit(sheet("A", [("A", MEQ, 0)], [weapon or gun(a=10)], list(a_rules)), {"A": 1})
        t = build_unit(sheet("T", [("T", t_profile, 0)], [gun()], list(t_rules)), {"T": n_t})
        return a, t

    def test_state_flag(self):
        waaagh = Rule("Waaagh", effects=dsl.parse("self: flag riled_up\noff if attacker.riled_up: hit+1"))
        a, t = self.units([waaagh])
        ra = Matchup(a, t, ["Gun"], Situation("shooting")).pools()[0].ra
        self.assertEqual(ra.hit_mod, 1)

    def test_state_flag_respects_options(self):
        doctrines = Rule("Doctrines", effects=dsl.parse(
            "self option:devastator: flag doctrine.devastator\n"
            "self option:assault: flag doctrine.assault\n"
            "off ranged if attacker.doctrine.devastator: hit+1"))
        a, t = self.units([doctrines])
        self.assertEqual(Matchup(a, t, ["Gun"], Situation("shooting")).pools()[0].ra.hit_mod, 0)
        sit = Situation("shooting", selections={"Doctrines": "devastator"})
        self.assertEqual(Matchup(a, t, ["Gun"], sit).pools()[0].ra.hit_mod, 1)
        sit = Situation("shooting", selections={"Doctrines": "assault"})
        self.assertEqual(Matchup(a, t, ["Gun"], sit).pools()[0].ra.hit_mod, 0)

    def test_stat_condition(self):
        r = Rule("Mob", effects=dsl.parse("off if stat:target_models>=10: A add 1"))
        a, t = self.units([r], n_t=10)
        self.assertEqual(str(Matchup(a, t, ["Gun"], Situation("shooting")).pools()[0].ra.attacks), "11")
        a, t = self.units([r], n_t=9)
        self.assertEqual(str(Matchup(a, t, ["Gun"], Situation("shooting")).pools()[0].ra.attacks), "10")

    def test_boost(self):
        r = Rule("Close-Range Dakka", effects=dsl.parse("off ranged: boost [Rapid Fire 1]"))
        a, t = self.units([r], weapon=gun(a=1, abilities=[uwur.abilities.RapidFire(x=1)]))
        sit = Situation("shooting", distance=6)
        self.assertEqual(str(Matchup(a, t, ["Gun"], sit).pools()[0].ra.attacks), "3")  # 1 + RF2
        a, t = self.units([r], weapon=gun(a=1))
        self.assertEqual(str(Matchup(a, t, ["Gun"], sit).pools()[0].ra.attacks), "2")  # 1 + RF1

    def test_enemy_scope(self):
        # The target's rule suppresses its attackers (-1 to hit); the attacker's rule lowers target T.
        suppress = Rule("Suppress", effects=dsl.parse("off enemy: hit-1"))
        runtify = Rule("Runtified", effects=dsl.parse("self enemy: T add -1"))
        a, t = self.units([runtify], [suppress])
        ra = Matchup(a, t, ["Gun"], Situation("shooting")).pools()[0].ra
        self.assertEqual(ra.hit_mod, -1)
        self.assertEqual(ra.toughness(t), 3)
        # enemy-scoped effects never apply to their owner
        self.assertEqual(Matchup(t, a, ["Gun"], Situation("shooting")).pools()[0].ra.hit_mod, 0)

    def test_toughness_modifier_changes_wound_roll(self):
        chalice = Rule("Blood Chalice", effects=dsl.parse("self: T add 1"))
        a, t = self.units(t_rules=[chalice], weapon=gun(a=6, s=5))  # S5 vs T4+1 -> 4+
        e = Matchup(a, t, ["Gun"], Situation("shooting")).expected()
        self.assertAlmostEqual(e.wounds, 6 * 4 / 6 * 3 / 6)

    def test_options(self):
        r = Rule("Mercy", effects=dsl.parse("off option:lethal: grant [Lethal Hits]\n"
                                            "off option:sustained: grant [Sustained Hits 1]"))
        a, t = self.units([r])
        ra = Matchup(a, t, ["Gun"], Situation("shooting", selections={"Mercy": "sustained"})).pools()[0].ra
        self.assertFalse(ra.lethal)
        self.assertIsNotNone(ra.sustained)

    def test_defensive_hit_fail_tweak(self):
        r = Rule("Speediest Freeks", effects=dsl.parse("def ranged: tweak hit_fail_max 3"))
        a, t = self.units(t_rules=[r], weapon=gun(a=6, skill=2))
        e = Matchup(a, t, ["Gun"], Situation("shooting")).expected()
        self.assertAlmostEqual(e.hits, 3.0)


if __name__ == "__main__":
    unittest.main()

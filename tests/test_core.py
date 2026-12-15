"""Engine basics on toy units: dice, the wound table, keywords, characteristic bounds, weapon
ability parsing, serialisation, expected values per weapon ability, and the simulation."""
import unittest

from uwur import Dice, attach, build_unit, from_data, to_data
from uwur.abilities import (Anti, Blast, DevastatingWounds, FeelNoPain, LethalHits, RapidFire,
                            SustainedHits, Torrent, parse_weapon_ability)
from uwur.effects import Characteristic
from uwur.engine import Matchup, RulesConfig, Situation
from uwur.engine.resolve import apply_characteristic, wound_target
from uwur.keywords import matches
from uwur.model import CompositionLine, Datasheet, ModelProfile, ModelType, Weapon, WeaponProfile


def sheet(name, profile, weapons, n=1, keywords=("INFANTRY",), core=()):
    return Datasheet(name, ["TEST"], list(keywords), [ModelType(name, profile)], weapons,
                     [CompositionLine(name, 1, 20, [w.name for w in weapons])], core_abilities=list(core))


def gun(a=1, skill=3, s=4, ap=0, d=1, abilities=(), rng=24):
    return Weapon("Gun", [WeaponProfile("Gun", rng, Dice.parse(a), skill, s, ap, Dice.parse(d), list(abilities))])


MEQ = ModelProfile(6, 4, 3, 2, 6, 2)
GEQ = ModelProfile(6, 3, 5, 1, 7, 2)


def matchup(weapon, target_profile=MEQ, n_att=10, n_def=10, flags=(), phase="shooting", target_core=(),
            target_keywords=("INFANTRY",), config=None):
    a = build_unit(sheet("Shooter", MEQ, [weapon]), {"Shooter": n_att})
    t = build_unit(sheet("Target", target_profile, [gun()], keywords=target_keywords, core=target_core),
                   {"Target": n_def})
    return Matchup(a, t, ["Gun"], Situation(phase, set(flags), config=config or RulesConfig()))


class Basics(unittest.TestCase):
    def test_dice(self):
        self.assertEqual(Dice.parse("D6+2").mean(), 5.5)
        self.assertEqual(Dice.parse("D3").dist(), {1: 1 / 3, 2: 1 / 3, 3: 1 / 3})
        self.assertEqual(Dice.parse("2D6").mean(), 7)
        self.assertEqual(str(Dice.parse("d3+3")), "D3+3")

    def test_wound_table(self):
        self.assertEqual([wound_target(s, 4) for s in (8, 5, 4, 3, 2)], [2, 3, 4, 5, 6])
        self.assertEqual(wound_target(4, 3), 3)  # core rules example

    def test_keywords(self):
        self.assertTrue(matches("MONSTER/VEHICLE", {"VEHICLE"}))
        self.assertFalse(matches("non-MONSTER/VEHICLE", {"VEHICLE"}))
        self.assertTrue(matches("non-Monster/Vehicle", {"INFANTRY"}))
        self.assertFalse(matches("COMMISSAR", {"COMMISSAR GRAVES"}))

    def test_characteristic_bounds(self):
        self.assertEqual(apply_characteristic("BS", 2, [Characteristic("BS", "improve", 1)]), 2)
        self.assertEqual(apply_characteristic("BS", 6, [Characteristic("BS", "worsen", 2)]), 6)
        self.assertEqual(apply_characteristic("AP", -1, [Characteristic("AP", "worsen", 2)]), 0)
        self.assertEqual(apply_characteristic("AP", -1, [Characteristic("AP", "improve", 1)]), -2)
        self.assertEqual(apply_characteristic("Sv", 3, [Characteristic("Sv", "set", 2)]), 2)
        self.assertEqual(apply_characteristic("InSv", 4, [Characteristic("InSv", "best", 5)]), 4)
        self.assertEqual(apply_characteristic("InSv", None, [Characteristic("InSv", "best", 5)]), 5)

    def test_parse_abilities(self):
        self.assertEqual(parse_weapon_ability("Anti-Fly 2+"), Anti(keywords="FLY", threshold=2))
        self.assertEqual(parse_weapon_ability("Sustained Hits D3"), SustainedHits(Dice.parse("D3")))
        self.assertEqual(parse_weapon_ability("Sustained Hits 1: non-Monster/Vehicle").keywords,
                         "non-Monster/Vehicle")
        self.assertEqual(parse_weapon_ability("PISTOL"), parse_weapon_ability("Close-quarters"))

    def test_roundtrip(self):
        w = gun(a="D6", d="D3+1", abilities=[Blast(x=2), Anti(keywords="VEHICLE", threshold=4)])
        self.assertEqual(from_data(to_data(w)), w)


class Analytic(unittest.TestCase):
    def test_plain(self):
        # 10 shots, 3+ to hit, S4 vs T4 (4+), AP0 vs 3+ save -> 10 * 2/3 * 1/2 * 1/3
        e = matchup(gun()).expected()
        self.assertAlmostEqual(e.unsaved, 10 * 2 / 3 * 1 / 2 * 1 / 3)

    def test_sustained_and_lethal(self):
        e = matchup(gun(abilities=[SustainedHits(Dice(plus=2)), LethalHits()])).expected()
        # per attack: crit 1/6 -> 1 auto wound + 2 extra hits; normal hit 3/6
        wounds = 10 * (1 / 6 + (2 / 6 + 3 / 6) * 0.5)
        self.assertAlmostEqual(e.wounds, wounds)

    def test_anti_and_devastating(self):
        w = gun(abilities=[Anti(keywords="INFANTRY", threshold=4), DevastatingWounds()], d=3)
        e = matchup(w).expected()
        hits = 10 * 4 / 6
        self.assertAlmostEqual(e.crit_wounds, hits * 3 / 6)
        # each crit wound: 3 mortal wounds but only one W2 model can be damaged -> 2
        self.assertAlmostEqual(e.mortal_wounds, hits * 3 / 6 * 2)

    def test_rapid_fire_blast_torrent(self):
        self.assertEqual(matchup(gun(abilities=[RapidFire(x=1)]), flags={"target.within_half_range"})
                         .expected().attacks, 20)
        self.assertEqual(matchup(gun(abilities=[Blast(x=1)]), n_def=11).expected().attacks, 30)
        self.assertEqual(matchup(gun(abilities=[Torrent()], skill=None)).expected().hits, 10)

    def test_cover(self):
        # cover worsens BS 3+ -> 4+
        self.assertAlmostEqual(matchup(gun(), flags={"target.in_cover"}).expected().hits, 5)

    def test_fnp(self):
        e = matchup(gun(d=2), target_core=[FeelNoPain(5)]).expected()
        self.assertAlmostEqual(e.damage, e.unsaved * 2 * 4 / 6)


class Simulation(unittest.TestCase):
    def test_sim_matches_analytic(self):
        m = matchup(gun(a=2, s=5, ap=-1), target_profile=GEQ, n_def=20)
        e, s = m.expected(), m.simulate(20000, seed=3)
        self.assertAlmostEqual(s.mean_kills, e.unsaved, delta=0.1)

    def test_devastating_one_model_per_crit(self):
        # Every attack auto-hits; Anti 2+ -> every non-1 wound roll is a devastating crit with D6.
        w = gun(a=1, abilities=[Torrent(), Anti(keywords="INFANTRY", threshold=2), DevastatingWounds()],
                d="D6", skill=None)
        s = matchup(w, target_profile=GEQ, n_att=5, n_def=20).simulate(2000, seed=1)
        self.assertLessEqual(max(s.kills), 5)

    def test_character_allocated_last(self):
        leader = build_unit(sheet("Hero", ModelProfile(6, 4, 3, 5, 6, 1), [gun()],
                                  keywords=("INFANTRY", "CHARACTER")))
        guards = build_unit(sheet("Guard", GEQ, [gun()]), {"Guard": 5})
        unit = attach(leader, guards)
        shooter = build_unit(sheet("Shooter", MEQ, [gun(a=1, s=8, ap=-3)]), {"Shooter": 5})
        m = Matchup(shooter, unit, ["Gun"], Situation("shooting"))
        s = m.simulate(2000, seed=2)
        self.assertLessEqual(max(s.kills), 5)  # 5 attacks can never reach the hero
        self.assertEqual(unit.toughness(), 3)  # bodyguard T (19.02)


if __name__ == "__main__":
    unittest.main()

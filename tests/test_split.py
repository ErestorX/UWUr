"""Splitting units in the Declare Battle Formations step (uwur/api/split.py): the datasheets'
own rules (Combat Squads, Let Loose the Wolves, Taktikal Know-wotz) and the transports' (Venom,
Sagitaur...), the two units made, their points and their place in the list."""
import unittest

from uwur.api import ApiError, ArmyList, Conditions, Engine, Support, UnitSpec
from uwur.api.split import _halves, own_rule, transport_rule

from .helpers import DB_ROOT, needs_db

KABALITES = UnitSpec("Kabalite Warriors", wargear={"Kabalite Warriors#0": ["Blaster", "Close combat weapon"],
                                                   "Kabalite Warriors#1": ["Dark lance", "Close combat weapon"],
                                                   "Sybarite": ["Blast pistol", "Power weapon"]},
                     attached=[UnitSpec("Archon")])


class Halves(unittest.TestCase):
    def test_rarest_loadouts_together(self):
        models = [("Sergeant", None)] + [("Trooper", ("plasma",))] + [("Trooper", None)] * 7
        first, second = _halves(models)
        self.assertEqual(first, [("Sergeant", None), ("Trooper", ("plasma",)), ("Trooper", None), ("Trooper", None),
                                 ("Trooper", None)])
        self.assertEqual(second, [("Trooper", None)] * 4)


@needs_db
class Split(unittest.TestCase):
    engine = Engine(DB_ROOT)

    def test_rules_found(self):
        found = {}
        for folder in self.engine.db.folders():
            for ds in self.engine.faction(folder).datasheets:
                rule = own_rule(ds) or transport_rule(ds)
                if rule:
                    found[ds.name] = rule.name
        self.assertEqual(found, {
            "Damned Legionnaires": "Combat Squads", "Grey Hunters": "Old Greymanes",
            "Wolf Guard Headtakers": "Let Loose the Wolves", "Kommandos": "Taktikal Know-wotz",
            "Venom": "Venom", "Ynnari Venom": "Ynnari Venom", "Kapricus Carrier": "Kapricus Carrier",
            "Sagitaur": "Sagitaur", "Immolator": "Immolator", "Sisters of Battle Immolator": "Sisters of Battle Immolator"})

    def test_transport(self):
        army = ArmyList("drukhari", ["Realspace Raiders"], [KABALITES, UnitSpec("Venom"), UnitSpec("Wyches"), UnitSpec("Raider")])
        self.assertEqual([(o.unit, o.rule) for o in self.engine.split_options(army)], [(0, "Venom"), (2, "Venom")])
        split = self.engine.split(army, {0: "Venom"})
        self.assertEqual([u.name for u in split.units],
                         ["Archon + Kabalite Warriors (1/2)", "Kabalite Warriors (2/2)", "Venom", "Wyches", "Raider"])
        first, second = split.units[:2]
        # the special weapons and the Sybarite in the first unit, with the Archon
        self.assertEqual(first.counts, {"Sybarite": 1, "Kabalite Warriors": 4})
        self.assertEqual(sorted(first.wargear), ["Kabalite Warriors#0", "Kabalite Warriors#1", "Sybarite#0"])
        self.assertEqual((second.counts, second.wargear, second.attached), ({"Sybarite": 0, "Kabalite Warriors": 5}, None, []))
        report = self.engine.validate(split)
        self.assertEqual((report.points, report.warnings), (self.engine.validate(army).points, []))
        self.assertEqual([u.points for u in report.units[1:2]], [50])
        with self.assertRaises(ApiError):  # one Venom splits one unit
            self.engine.split(army, {0: "Venom", 2: "Venom"})
        r = self.engine.duel(split.side(1), ArmyList("orks", [], [UnitSpec("Boyz")]).side(0),
                             Conditions(phase="shooting", distance=12))
        self.assertGreater(r.expected["damage"], 0)
        self.assertEqual(ArmyList.from_dict(split.to_dict()), split)

    def test_by_model_type_and_sizes(self):
        army = ArmyList("space_marines/space_wolves", [], [
            UnitSpec("Wolf Guard Headtakers", counts={"Hunting Wolf": 3, "Wolf Guard Headtaker": 3}),
            UnitSpec("Wolf Guard Headtakers")])  # no wolves: nothing to split
        options = self.engine.split_options(army)
        self.assertEqual([(o.unit, o.rule) for o in options], [(0, "Let Loose the Wolves")])
        self.assertEqual([p.counts for p in options[0].parts],
                         [{"Hunting Wolf": 0, "Wolf Guard Headtaker": 3}, {"Hunting Wolf": 3, "Wolf Guard Headtaker": 0}])
        kommandos = self.engine.split_options(ArmyList("orks", [], [UnitSpec("Kommandos")]))
        self.assertEqual([p.counts for p in kommandos[0].parts], [{"Nob": 1, "Kommando": 4}, {"Nob": 0, "Kommando": 5}])

    def test_copies_and_support(self):
        army = ArmyList("space_marines/space_wolves", [], [UnitSpec("Grey Hunters"), UnitSpec("Grey Hunters"),
                                                           UnitSpec("Wolf Guard Battle Leader")],
                        support=[Support(UnitSpec("Wolf Guard Battle Leader"), supports=[1])])
        split = self.engine.split(army, {0: "Old Greymanes"})
        self.assertEqual([split._numbered(i).copy for i in range(3)], [None, None, 2])  # both halves: 1st copy
        self.assertEqual(split.support[0].supports, [2])


if __name__ == "__main__":
    unittest.main()

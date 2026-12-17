"""Stratagems as structured data (uwur.structure, Engine.stratagem_card): timing, targeting, lasts,
Actions (effects outside the attack sequence)."""
import unittest

from uwur import dsl
from uwur.api import Engine
from uwur.effects import Action
from uwur.model import Stratagem
from uwur.structure import targeting, timing

from .helpers import DB_ROOT, needs_db


def st(when="", target="", text="", phases=(), turn="either"):
    return Stratagem("Test", text=text, when=when, target=target, phases=list(phases), turn=turn)


class Parse(unittest.TestCase):
    def test_timing(self):
        cases = {
            "Your opponent's Shooting phase, just after an enemy unit has shot.": ("during", "enemy_has_shot", "enemy"),
            "Fight phase, just after an enemy unit has selected its targets.": ("during", "enemy_selected_targets", "enemy"),
            "Your Shooting phase, when a friendly ADEPTUS ASTARTES unit is selected to shoot.":
                ("during", "selected_to_shoot", "friendly"),
            "End of your opponent's Fight phase.": ("end", None, None),
            "Start of your Shooting phase.": ("start", None, None),
            "Your Command phase.": (None, None, None),
            "Your opponent's Movement phase, just after an enemy unit ends a Normal, Advance or Fall Back move.":
                ("during", "enemy_falls_back", "enemy"),
            "Your opponent's Charge phase, just after an enemy unit has declared a charge.":
                ("during", "enemy_declared_charge", "enemy"),
            "Any phase, when a friendly ADEPTA SORORITAS unit is destroyed.": ("during", "destroyed", "friendly"),
            "The Reinforcements step of your Movement phase.": ("during", "reinforcements", "friendly"),
        }
        for when, want in cases.items():
            t = timing(st(when))
            self.assertEqual((t.step, t.trigger, t.actor), want, when)

    def test_targeting(self):
        t = targeting(st(target="One unengaged ADEPTUS ASTARTES INFANTRY unit from your army that has not been "
                                "selected to shoot this phase."))
        self.assertEqual((t.side, t.count, t.what, t.that), ("friendly", "1", "unit", False))
        self.assertEqual(t.conditions, ["unengaged", "not_selected_to_shoot"])
        t = targeting(st(target="One enemy unit within 9\" of your unit."))
        self.assertEqual((t.side, t.conditions), ("enemy", ["within:9"]))
        t = targeting(st(target="Up to two DEATH GUARD models from your army that have lost one or more wounds."))
        self.assertEqual((t.count, t.what, t.conditions), ("2", "model", ["wounded"]))
        self.assertTrue(targeting(st(target="That ENDLESS MULTITUDE unit.")).that)

    def test_actions(self):
        effects = dsl.parse("self: act move type=normal dist=D3+3\n"
                            "self enemy if target.engaged: act mortal_wounds dice=D6 roll=4+ max=6, act battle_shock test")
        self.assertEqual(effects[0].modifiers, [Action("move", {"type": "normal", "dist": "D3+3"})])
        self.assertEqual(dsl.parse(dsl.unparse(effects)), effects)
        with self.assertRaises(dsl.DSLError):
            dsl.parse("self: act teleport")


@needs_db
class Cards(unittest.TestCase):
    engine = Engine(DB_ROOT)
    BA = "space_marines/blood_angels"

    def test_every_stratagem_structured(self):
        for view in self.engine.db.folders():
            if view == "core_rules":
                continue
            for d in self.engine.detachments(view):
                for s in d.stratagems:
                    self.assertIsNotNone(s.timing, (view, s.name))
                    self.assertIsNotNone(s.targeting, (view, s.name))
                    self.assertTrue(s.lasts, (view, s.name))
                    self.assertNotEqual(s.timing.trigger, "other", (view, s.name, s.when))
        for s in self.engine.core_stratagems():
            self.assertIsNotNone(s.timing, s.name)

    def test_every_stratagem_says_what_it_does(self):
        # nothing is only text: each stratagem has effects, computed or Actions (`act ...`)
        bare = [(view, s.name) for view in self.engine.db.folders() if view != "core_rules"
                for d in self.engine.detachments(view) for s in d.stratagems if not s.effects]
        bare += [("core", s.name) for s in self.engine.core_stratagems() if not s.effects]
        self.assertEqual(bare, [])
        ingress = self.engine.stratagem_card("space_marines/_space_marines", "Rapid Ingress")
        self.assertEqual((ingress.modelled, ingress.effects[0].actions), ("none", ["move"]))

    def test_card(self):
        c = self.engine.stratagem_card(self.BA, "Instant of Grace", ["Angelic Inheritors"])
        self.assertEqual((c.timing.phases, c.timing.turn, c.lasts, c.cp, c.modelled), (["command"], "your", "command", 1, "full"))
        self.assertIn("Assault Intercessor Squad", c.targets)
        self.assertNotIn("Land Raider", c.targets)  # INFANTRY only
        aoc = self.engine.stratagem_card(self.BA, "Armour of Contempt", ["Tactical Brethren"])
        self.assertEqual((aoc.timing.trigger, aoc.timing.actor, aoc.lasts), ("targeted", "enemy", "attack"))
        self.assertIsNone(self.engine.stratagem_card(self.BA, "Command Re-Roll").lasts)
        self.assertEqual(self.engine.stratagem_targets(self.BA, "Instant of Grace", ["Angelic Inheritors"]), c.targets)


if __name__ == "__main__":
    unittest.main()

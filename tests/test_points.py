"""Stepped unit costs: the list's later copies of a datasheet pay its later tier ("1st-2nd units" /
"3rd+ units"), and the database keeps that tier a flat step at every unit size."""
import json
import unittest

from uwur.api import ArmyList, Engine, Side, UnitSpec

from .helpers import DB_ROOT, needs_db

EC = "emperors_children"
SOR = "adepta_sororitas"


@needs_db
class SteppedCosts(unittest.TestCase):
    engine = Engine(DB_ROOT)

    def costs(self, army: ArmyList) -> list[int]:
        return [self.engine.build(army.side(i)).points for i in range(len(army.units))]

    def test_third_copy_pays_the_later_tier(self):
        # Lord Exultant: 95 for the 1st-2nd units, 105 for the 3rd+; attached ones count
        exultant = ArmyList(EC, [], [UnitSpec("Lord Exultant")] * 3)
        self.assertEqual(self.costs(exultant), [95, 95, 105])
        guarded = ArmyList(EC, [], [UnitSpec("Lord Exultant"), UnitSpec("Lord Exultant"),
                                    UnitSpec("Infractors", attached=[UnitSpec("Lord Exultant")])])
        report = self.engine.validate(guarded)
        self.assertEqual(report.points, 95 + 95 + 90 + 105)
        self.assertIn("Lord Exultant: 3rd copy, 105 pts (3rd+ units)", report.units[2].notes)
        self.assertEqual(self.engine.build(Side(EC, UnitSpec("Lord Exultant"))).points, 95)  # no list: a 1st copy

    def test_later_tier_from_the_fourth_copy(self):
        self.assertEqual(self.costs(ArmyList(SOR, [], [UnitSpec("Immolator")] * 5)), [110, 110, 110, 125, 125])

    def test_order_does_not_change_the_total(self):
        small, large = UnitSpec("Celestian Sacresants"), UnitSpec("Celestian Sacresants", counts={"Celestian Sacresants": 9})
        totals = {sum(self.costs(ArmyList(SOR, [], order)))
                  for order in ([small, small, large], [small, large, small], [large, small, small])}
        self.assertEqual(totals, {75 + 75 + 150 + 10})

    def test_first_copies_keep_their_spec(self):
        army = ArmyList(EC, [], [UnitSpec("Lord Exultant"), UnitSpec("Lord Exultant")])
        self.assertEqual(army.side(0).unit, army.units[0])
        self.assertEqual(army.side(1).unit.copy, 2)
        self.assertIsNone(army.units[1].copy)


@needs_db
class TierSteps(unittest.TestCase):
    def test_tiers_are_a_flat_step(self):
        """Which copies pay the later tier only leaves the total unchanged if its step is the same
        at every size and composition; a points document breaking this needs a new rule."""
        broken = []
        for f in DB_ROOT.glob("*/datasheets/*.json"):
            d = json.loads(f.read_text(encoding="utf-8"))
            rows = [p for p in d.get("points", []) if p.get("item") is None and p.get("tier")]
            tiers = list(dict.fromkeys(p["tier"] for p in rows))
            if not tiers:
                continue

            def key(p):
                return p["models"], tuple(sorted((p.get("composition") or {}).items())), tuple(p.get("chapters") or ())

            by_tier = [{key(p): p["points"] for p in rows if p["tier"] == t} for t in tiers]
            if len(tiers) != 2 or set(by_tier[0]) != set(by_tier[1]) or \
                    len({by_tier[1][k] - by_tier[0][k] for k in by_tier[0]}) > 1:
                broken.append(d["name"])
        self.assertEqual(broken, [])


if __name__ == "__main__":
    unittest.main()

"""Attack pool resolution order, the defender's allocation order and the [PRECISION] target."""
import random
import unittest

from uwur.api import Conditions, Engine, Side, UnitSpec
from uwur.api.duel import own_selections, situation
from uwur.engine import Matchup
from uwur.engine.simulate import allocation_groups, resolve_pool

from .helpers import DB_ROOT, SM, needs_db


@needs_db
class Ordering(unittest.TestCase):
    engine = Engine(DB_ROOT)
    # a Captain issuing an Epic Challenge ([PRECISION] on his melee weapons) and his squad, against
    # Boyz led by two characters
    captain = Side.of(SM, "Intercessor Squad", attached=[UnitSpec("Captain")], stratagems=["Epic Challenge"],
                      selections={"Epic Challenge": "Captain"})
    mob = Side.of("orks", "Boyz", attached=[UnitSpec("Warboss"), UnitSpec("Painboy")])

    def matchup(self, cond: Conditions, weapons=None):
        att = self.engine.build(self.captain, own_selections(cond, self.captain))
        dfn = self.engine.build(self.mob, own_selections(cond, self.mob))
        sit = situation(cond, att, dfn, self.captain, self.mob)
        return Matchup(att.unit, dfn.unit, weapons or ["Master-crafted Power Weapon"], sit), dfn, sit

    def test_pool_order(self):
        cond = Conditions(phase="fight")
        r = self.engine.duel(self.captain, self.mob, cond)
        ids = [p["id"] for p in r.pools]
        self.assertEqual(len(ids), 2)
        flipped = self.engine.duel(self.captain, self.mob, Conditions(phase="fight", pool_order=ids[::-1]))
        self.assertEqual([p["id"] for p in flipped.pools], ids[::-1])
        self.assertEqual(flipped.expected, r.expected)  # expected values don't depend on the order

    def test_character_order_and_display(self):
        cond = Conditions(phase="fight", allocation=["Painboy", "Warboss"])
        m, dfn, sit = self.matchup(cond)
        pool = m.pools()[0]
        groups = allocation_groups(dfn.unit, pool.stats, pool.ra, False, False, sit.allocation)
        self.assertEqual([g[0].name for g in groups if g[0].is_character], ["Painboy", "Warboss"])
        types = self.engine.duel(self.captain, self.mob, cond).defender["model_types"]
        self.assertEqual([t["name"] for t in types if t["character"]], ["Painboy", "Warboss"])
        self.assertFalse(types[0]["character"])  # bodyguard first whatever the order asked

    def test_precision_target(self):
        def wounded(star):
            m, dfn, sit = self.matchup(Conditions(phase="fight", precision_target=star),
                                       ["Master-crafted Power Weapon"])
            pools, rng, hit = m.pools(), random.Random(1), {}
            self.assertTrue(pools[0].ra.precision)
            try:
                for _ in range(200):
                    for mo in dfn.unit.models:
                        mo.wounds_lost = 0
                    for p in pools:
                        resolve_pool(rng, p, dfn.unit, False, list(sit.allocation), sit.precision_target)
                    for mo in dfn.unit.models:
                        if mo.is_character and mo.wounds_lost:
                            hit[mo.name] = hit.get(mo.name, 0) + 1
            finally:
                for mo in dfn.unit.models:
                    mo.wounds_lost = 0
            return set(hit)

        self.assertEqual(wounded(None), {"Warboss"})  # first character by default
        self.assertEqual(wounded("Painboy"), {"Painboy"})
        types = self.engine.duel(self.captain, self.mob, Conditions(phase="fight", precision_target="Painboy"))
        self.assertEqual([t["name"] for t in types.defender["model_types"] if t["precision_target"]], ["Painboy"])


if __name__ == "__main__":
    unittest.main()

"""The vectorised simulation (uwur/engine/vsim.py) against the one-trial-at-a-time reference
(uwur/engine/simulate.py): same rules, so the same distributions. Both are seeded, so the tests are
deterministic; the margin (4.5 standard errors) is far beyond sampling noise."""
import math
import unittest

import numpy as np

from uwur.api import Conditions, Engine, Side, UnitSpec
from uwur.api.duel import best_weapons, own_selections, situation
from uwur.db import Database
from uwur.engine import Matchup
from uwur.engine import vsim
from uwur.engine.simulate import simulate as reference
from uwur.webapi import compute

from .helpers import DB_ROOT, SM, needs_db


def moments(s, attr):
    counts = getattr(s, attr)
    mean = sum(k * n for k, n in counts.items()) / s.trials
    var = sum(n * (k - mean) ** 2 for k, n in counts.items()) / s.trials
    return mean, var


@needs_db
class Vectorised(unittest.TestCase):
    engine = Engine(DB_ROOT)

    def matchup(self, attacker: Side, defender: Side, cond: Conditions):
        att = self.engine.build(attacker, own_selections(cond, attacker))
        dfn = self.engine.build(defender, own_selections(cond, defender))
        sit = situation(cond, att, dfn, attacker, defender)
        return Matchup(att.unit, dfn.unit, best_weapons(att, dfn, sit), sit), dfn

    def assert_same(self, attacker, defender, cond, ref_trials=4000, vec_trials=20000):
        m, dfn = self.matchup(attacker, defender, cond)
        pools, sit = m.pools(), m.situation
        kw = dict(fish=sit.config.fish_for_crits, preference=list(sit.allocation), precision_target=sit.precision_target)
        r = reference(pools, dfn.unit, False, ref_trials, seed=3, **kw)
        v = vsim.simulate(pools, dfn.unit, False, vec_trials, seed=4, **kw)
        for attr in ("wounds", "kills"):
            (rm, rv), (vm, vv) = moments(r, attr), moments(v, attr)
            se = math.sqrt(rv / ref_trials + vv / vec_trials) or 1e-9
            self.assertLess(abs(vm - rm) / se, 4.5, f"{attr}: reference {rm:.3f} vs vectorised {vm:.3f}")
        self.assertAlmostEqual(r.p_wipe, v.p_wipe, delta=0.03)
        return r, v

    def test_shooting_rapid_fire(self):
        self.assert_same(Side.of(SM, "Intercessor Squad"), Side.of("orks", "Boyz"), Conditions(distance=10))

    def test_fight_with_attached_characters(self):
        self.assert_same(Side.of("orks", "Boyz", counts={"Boy": 19, "Boss Nob": 1}, attached=[UnitSpec("Warboss")]),
                         Side.of(SM, "Intercessor Squad", counts={"Intercessor": 9}, attached=[UnitSpec("Captain")]),
                         Conditions(phase="fight", flags=["attacker.charged"]))

    def test_random_damage_multiwound_and_feel_no_pain(self):
        self.assert_same(Side.of(SM, "Redemptor Dreadnought"), Side.of("orks", "Meganobz", counts={"Meganob": 5}),
                         Conditions(distance=10))
        r, v = self.assert_same(Side.of(SM, "Hellblaster Squad", counts={"Hellblaster": 10}),
                                Side.of("death_guard", "Plague Marines", counts={"Plague Marine": 10}), Conditions(distance=12))
        self.assertAlmostEqual(r.hazard_mortals, v.hazard_mortals, delta=0.15)

    def test_rerolls_and_mixed_weapons(self):
        self.assert_same(Side.of("drukhari", "Kabalite Warriors"), Side.of("orks", "Boyz"),
                         Conditions(distance=12, flags=["attacker.empowered", "target.on_objective"]))
        self.assert_same(Side.of(SM, "Ballistus Dreadnought"), Side.of("orks", "Battlewagon"), Conditions(distance=20))

    def test_precision_target_and_carry_over(self):
        captain = Side.of(SM, "Intercessor Squad", attached=[UnitSpec("Captain")], stratagems=["Epic Challenge"],
                          selections={"Epic Challenge": "Captain"})
        mob = Side.of("orks", "Boyz", attached=[UnitSpec("Warboss"), UnitSpec("Painboy")])
        self.assert_same(captain, mob, Conditions(phase="fight", precision_target="Painboy"))
        # the starred character takes the precision attacks
        m, dfn = self.matchup(captain, mob, Conditions(phase="fight", precision_target="Painboy"))
        pools = [p for p in m.pools() if p.ra.precision]
        st = vsim.TargetState(dfn.unit, 2000)
        for p in pools:
            vsim.resolve_pool(np.random.default_rng(5), p, st, False, [], "Painboy")
        hit = {n for n, c in zip(st.names, (st.lost > 0).any(axis=0)) if c}
        self.assertEqual({n for n in hit if n in ("Warboss", "Painboy")}, {"Painboy"})
        # damage carries over between pools: the squad's attacks follow onto the same state
        st2 = vsim.TargetState(dfn.unit, 2000)
        before = st2.lost.sum()
        for p in m.pools():
            vsim.resolve_pool(np.random.default_rng(6), p, st2, False, [], None)
        self.assertGreater(st2.lost.sum(), before)
        self.assertEqual(sum(mo.wounds_lost for mo in dfn.unit.models), 0)  # the unit itself is untouched

    def test_expected_only_request(self):
        payload = {"attacker": {"view": SM, "datasheet": "Intercessor Squad"},
                   "defender": {"view": "orks", "datasheet": "Boyz"}, "phase": "shooting",
                   "weapons": ["Bolt Rifle:Focused Fire"], "distance": 20}
        quick = compute(Database(DB_ROOT), {**payload, "trials": 0})
        full = compute(Database(DB_ROOT), {**payload, "trials": 1000})
        self.assertIsNone(quick["sim"])
        self.assertEqual(quick["expected"], full["expected"])
        self.assertEqual(full["sim"]["trials"], 1000)


if __name__ == "__main__":
    unittest.main()

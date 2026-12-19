"""Engine.explain: why each rule of a duel applied or not, both sides."""
import time
import unittest

from uwur.api import Conditions, Engine, Side, UnitSpec, UnitState
from uwur.api.explain import STATUSES

from .helpers import DB_ROOT, SM, needs_db

BA = "space_marines/blood_angels"


@needs_db
class Explain(unittest.TestCase):
    engine = Engine(DB_ROOT)

    def test_statuses(self):
        att = Side(BA, UnitSpec("Assault Intercessor Squad", attached=[UnitSpec("Captain")]),
                   detachments=["Angelic Inheritors"], stratagems=["Focused Fury"])
        dfn = Side(SM, UnitSpec("Intercessor Squad"), detachments=["Tactical Brethren"], stratagems=["Armour of Contempt"])
        x = self.engine.explain(att, dfn, Conditions(phase="fight"))
        a, d = x.by_name("attacker"), x.by_name("defender")
        self.assertTrue(all(e.status in STATUSES for e in x.entries))
        duel = self.engine.duel(att, dfn, Conditions(phase="fight"))
        ids = {p["id"] for p in duel.pools}
        # applied, with the pools of the duel
        for name in ("Legacy of the Angel", "Focused Fury"):
            self.assertEqual(a[name].status, "applied")
            self.assertTrue(set(a[name].pools) <= ids and a[name].pools)
        self.assertEqual((d["Armour of Contempt"].status, d["Armour of Contempt"].kind), ("applied", "stratagem"))
        # a condition, an optional rule, a choice, a rule not encoded, a stratagem offered but not used
        self.assertEqual((a["Targeted Intercession"].status, a["Targeted Intercession"].condition),
                         ("condition_not_met", {"flag": "attacker.charged"}))
        self.assertEqual((a["Finest Hour"].status, a["Finest Hour"].condition), ("optional_off", {"activate": "Finest Hour"}))
        self.assertEqual(a["Combat Doctrines"].status, "choice_not_made")
        self.assertEqual(a["Transhuman Strategist"].status, "not_modelled")
        self.assertEqual((a["Command Re-Roll"].status, a["Command Re-Roll"].source), ("optional_off", "stratagem"))
        # a rule that only matters when its unit attacks, while it is attacked
        self.assertEqual(d["Bolter Discipline"].status, "not_this_phase_or_weapon")
        # once the flag is set, the condition is met
        charged = self.engine.explain(att, dfn, Conditions(phase="fight", flags=["attacker.charged"]))
        self.assertEqual(charged.by_name("attacker")["Targeted Intercession"].status, "applied")

    def test_weapon_and_core_abilities(self):
        erad = Side.of(SM, "Eradicator Squad with Melta Rifles")
        raider = Side.of(SM, "Land Raider", state=UnitState(wounds={"Land Raider": 12}))
        far = self.engine.explain(erad, raider, Conditions(distance=12)).by_name()["[MELTA 2]"]
        self.assertEqual((far.status, far.condition), ("condition_not_met", {"flag": "target.within_half_range"}))
        near = self.engine.explain(erad, raider, Conditions(distance=8)).by_name()["[MELTA 2]"]
        self.assertEqual(near.status, "applied")
        damaged = self.engine.explain(raider, Side.of("orks", "Boyz"), Conditions(distance=12)).by_name()["Damaged 1-6"]
        self.assertEqual((damaged.status, damaged.kind), ("applied", "core ability"))

    def test_granted_but_inert(self):
        # Close-Range Dakka grants [RAPID FIRE 1]: applied, but it acts only within half range; Keep
        # Huntin'! sets riled_up, which only grants [ASSAULT] in the Shooting phase (no effect on the dice)
        boyz = Side("orks", UnitSpec("Beast Snagga Boyz", attached=[UnitSpec("Beastboss")]), detachments=["War Horde"],
                    stratagems=["Close-Range Dakka"], activated=["Keep Huntin'!"])
        target = Side.of(SM, "Intercessor Squad")
        far = self.engine.explain(boyz, target, Conditions(phase="shooting")).by_name("attacker")
        dakka = far["Close-Range Dakka"]
        self.assertEqual((dakka.status, dakka.granted, dakka.inert_because),
                         ("applied", ["[RAPID FIRE 1]"], "[RAPID FIRE 1]: needs half range"))
        self.assertEqual(far["Keep Huntin'!"].inert_because, "riled_up: nothing it enables applies here")
        near = self.engine.explain(boyz, target, Conditions(phase="shooting", distance=6)).by_name("attacker")
        self.assertEqual(near["Close-Range Dakka"].inert_because, "")

    def test_cost(self):
        att, dfn = Side.of(SM, "Intercessor Squad"), Side.of("orks", "Boyz")
        self.engine.explain(att, dfn)
        t = time.perf_counter()
        for _ in range(5):
            self.engine.explain(att, dfn)
        self.assertLess((time.perf_counter() - t) / 5, 0.1)


if __name__ == "__main__":
    unittest.main()

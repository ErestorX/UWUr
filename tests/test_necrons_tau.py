"""Necrons and T'au Empire: imports, import fixes and faction-specific encodings
(Power Matrix, Necrodermis, For the Greater Good, Kauyon / Mont'ka round flags, Arro'kon Protocol)."""
import unittest

from uwur.db import Database
from uwur.webapi import compute

from .helpers import DB_ROOT, needs_db

N, T = "necrons", "tau_empire"


def pools(attacker, defender, **kw):
    payload = {"attacker": attacker, "defender": defender, "trials": 200, **kw}
    return {p["weapon"]: p for p in compute(NecronsTau.db, payload)["pools"]}


@needs_db
class NecronsTau(unittest.TestCase):
    db = Database(DB_ROOT)
    boyz = {"view": "orks", "datasheet": "Boyz"}

    def sheet(self, view, name):
        return next(d for d in self.db.faction(view).datasheets if d.name == name)

    def test_import(self):
        n, t = self.db.faction(N), self.db.faction(T)
        self.assertEqual((len(n.datasheets), len(n.detachments)), (52, 12))
        self.assertEqual((len(t.datasheets), len(t.detachments)), (43, 7))
        # "FARSTALKERS & KILL-BROKER": one profile line for two composition lines
        fs = self.sheet(T, "Kroot Farstalkers")
        self.assertEqual({m.name for m in fs.models}, {"Kroot Kill-broker", "Kroot Farstalkers", "Kroot Hounds"})
        # "Deadly Demise D6+3 (Szarekh model only)"
        dd = [c for c in self.sheet(N, "The Silent King").core_abilities if c.key == "DeadlyDemise"]
        self.assertEqual(len(dd), 1)
        # [C'TAN POWER] is defined by the Powers of the C'tan ability
        self.assertIn("Aeonstave", self.sheet(N, "Chronomancer").composition[0].wargear)

    def test_necrodermis_and_power_matrix(self):
        ctan = {"view": N, "datasheet": "C'tan Shard of the Nightbringer"}
        p = pools({"view": "space_marines/_space_marines", "datasheet": "Intercessor Squad"}, ctan,
                  phase="shooting", weapons=["Bolt Rifle:Focused Fire"], distance=20)
        self.assertIn("Necrodermis", p["Bolt Rifle - Focused Fire"]["applied"])
        wraiths = {"view": N, "datasheet": "Canoptek Wraiths", "detachments": ["Canoptek Court"]}
        weapon = self.sheet(N, "Canoptek Wraiths").composition[0].wargear[-1]
        out = pools(wraiths, self.boyz, phase="fight", weapons=[weapon])[weapon]
        inside = pools(wraiths, self.boyz, phase="fight", weapons=[weapon],
                       flags=["attacker.in_power_matrix"])[weapon]
        self.assertEqual((out["hit_reroll"], inside["hit_reroll"]), ("ones", "all"))

    def test_greater_good_and_kauyon(self):
        att = {"view": T, "datasheet": "Crisis Sunforge Battlesuits", "detachments": ["Kauyon"]}
        plain = pools(att, self.boyz, phase="shooting", weapons=["Fusion blaster"], distance=8)["Fusion blaster"]
        guided = pools(att, self.boyz, phase="shooting", weapons=["Fusion blaster"], distance=8,
                       flags=["attacker.guided", "target.spotted", "attacker.patient_hunter"])["Fusion blaster"]
        self.assertEqual(guided["skill"], plain["skill"] - 1)  # BS improved by 1
        self.assertEqual((plain["sustained"], guided["sustained"]), (None, "1"))

    def test_arrokon_protocol(self):
        att = {"view": T, "datasheet": "Crisis Starscythe Battlesuits", "detachments": ["Retaliation Cadre"],
               "stratagems": ["The Arro'kon Protocol"]}
        def sustained(defender):
            return pools(att, defender, phase="shooting", weapons=["Burst cannon"], distance=10)["Burst cannon"]["sustained"]
        five = {"view": "space_marines/_space_marines", "datasheet": "Intercessor Squad"}
        self.assertEqual((sustained(five), sustained(self.boyz), sustained({**self.boyz, "counts": {"Boy": 18}})),
                         (None, "1", "2"))


if __name__ == "__main__":
    unittest.main()

"""Chaos Space Marines: import fixes (malformed page, per-model keywords, shared profiles) and
faction-specific encodings (Dark Pacts, Marks of Chaos, Daemonic Allegiance, Soul Forge)."""
import unittest

from uwur.db import Database
from uwur.webapi import compute

from .helpers import DB_ROOT, needs_db

C = "chaos_space_marines"


@needs_db
class ChaosSpaceMarines(unittest.TestCase):
    db = Database(DB_ROOT)
    boyz = {"view": "orks", "datasheet": "Boyz"}
    legionaries = {"view": C, "datasheet": "Legionaries"}

    def sheet(self, name):
        return next(d for d in self.db.faction(C).datasheets if d.name == name)

    def pools(self, attacker, defender, **kw):
        payload = {"attacker": attacker, "defender": defender, "trials": 200, **kw}
        return {p["weapon"]: p for p in compute(self.db, payload)["pools"]}

    def test_import(self):
        f = self.db.faction(C)
        self.assertEqual((len(f.datasheets), len(f.detachments)), (58, 17))
        self.assertEqual(len(next(d for d in f.detachments if d.name == "Deceptors").stratagems), 6)
        mm = self.sheet("Masters of the Maelstrom")  # one profile line for three named models
        self.assertEqual(len(mm.models), 5)
        garlon = mm.model_type("Garlon Souleater")
        self.assertIn("PSYKER", mm.all_keywords(garlon))
        self.assertNotIn("PSYKER", mm.all_keywords(mm.model_type("Katar Garrix")))
        enforcer = next(c for c in mm.composition if c.model == "The Enforcer")
        self.assertEqual(enforcer.wargear, ["Londaxi maimer", "Bionic gauntlet"])
        commune = self.sheet("Dark Commune")  # "OTHER MODELS" profile
        self.assertEqual(commune.model_type("Mindwitch").profile.W, 1)
        self.assertNotIn("PSYKER", commune.keywords)

    def test_dark_pacts(self):
        def pool(pact, attacker=self.legionaries, **kw):
            sel = {"Dark Pacts": pact} if pact else {}
            p = self.pools(attacker, self.boyz, phase="shooting", weapons=["Boltgun"], distance=12,
                           selections=sel, **kw)["Boltgun"]
            return p["lethal"], p["sustained"]
        self.assertEqual(pool(None), (False, None))
        self.assertEqual(pool("lethal_hits"), (True, None))
        # Q27: one ability only; both within 6" of a Helbrute (Dark Ascension) or with Touch of
        # the Arkifane, never without a pact
        self.assertEqual(pool("lethal_hits", flags=["attacker.dark_ascension"]), (True, "1"))
        arkifane = {**self.legionaries, "detachments": ["Cult of the Arkifane"], "stratagems": ["Touch of the Arkifane"]}
        self.assertEqual(pool("sustained_hits", arkifane), (True, "1"))
        self.assertEqual(pool(None, arkifane), (False, None))

    def test_cult_units_have_no_dark_pacts(self):
        # Khorne Berzerkers & co. (Cult of the Dark Gods) have neither Dark Pacts nor their own army rule
        zerkers = {"view": C, "datasheet": "Khorne Berzerkers", "detachments": ["Pactbound Zealots"]}
        p = self.pools(zerkers, self.boyz, phase="shooting", weapons=["Bolt pistol"], distance=12,
                       selections={"Dark Pacts": "lethal_hits"})["Bolt pistol"]
        self.assertEqual((p["lethal"], p["sustained"]), (False, None))

    def test_marks_of_chaos(self):
        # the mark is a keyword the unit takes at muster (Rule.muster, UnitSpec.keywords)
        from uwur.api import Conditions, Engine, Side
        e = Engine(DB_ROOT)
        boyz = Side.of("orks", "Boyz")

        def crit(keywords, pact):
            side = Side.of(C, "Legionaries", detachments=["Pactbound Zealots"], keywords=keywords,
                           selections={"Dark Pacts": pact})
            r = e.duel(side, boyz, Conditions(phase="fight"), weapons=["Close combat weapon"])
            return r.pools[0]["crit_hit"], r.attacker["notes"]
        self.assertEqual(crit(["KHORNE"], "lethal_hits"), (5, []))
        self.assertEqual(crit(["KHORNE"], "sustained_hits")[0], 6)
        self.assertEqual(crit([], "lethal_hits")[0], 6)
        refused = Side.of(C, "Legionaries", keywords=["KHORNE"])  # no Pactbound Zealots: no mark
        self.assertIn("not offered", e.duel(refused, boyz, Conditions(phase="fight")).attacker["notes"][0])

    def test_two_augmentations(self):
        att = {**self.legionaries, "detachments": ["Creations of Bile"]}
        def ccw(picked):
            return self.pools(att, self.boyz, phase="fight", weapons=["Close combat weapon"],
                              selections={"Experimental Augmentations": picked})["Close combat weapon"]
        base = self.pools(self.legionaries, self.boyz, phase="fight", weapons=["Close combat weapon"])
        a, st = int(base["Close combat weapon"]["attacks"]), base["Close combat weapon"]["S"]
        one, two = ccw("cholinergic"), ccw(["cholinergic", "macrotensile"])
        self.assertEqual((one["attacks"], one["S"]), (str(a + 1), st))
        self.assertEqual((two["attacks"], two["S"]), (str(a + 1), st + 1))

    def test_daemonic_allegiance_and_soul_forge(self):
        prince = {"view": C, "datasheet": "Heretic Astartes Daemon Prince"}
        t = lambda kw: self.pools(self.boyz, {**prince, "keyword_choice": kw}, phase="fight",
                                  weapons=["Choppa"])["Choppa"]["T"]
        self.assertEqual((t(None), t("NURGLE")), (10, 11))  # KHORNE by default
        rhino = {"view": C, "datasheet": "Chaos Rhino"}
        save = lambda side: self.pools(self.boyz, side, phase="fight", weapons=["Choppa"])["Choppa"]["save"]["InSv"]
        self.assertEqual((save(rhino), save({**rhino, "detachments": ["Cult of the Arkifane"]})), (None, 5))

    def test_formidably_resilient(self):
        lord = {"view": C, "datasheet": "Chaos Lord In Terminator Armour"}
        p = self.pools({"view": "orks", "datasheet": "Meganobz"}, lord, phase="fight", weapons=["Power Klaw"])
        self.assertEqual(p["Power Klaw"]["D"], "(2)/2")


if __name__ == "__main__":
    unittest.main()

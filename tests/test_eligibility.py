"""Stratagem TARGET / enhancement eligibility keyword heuristic (uwur/eligibility.py, used by the
browser pages): phrasings, and an audit of every stratagem and enhancement in the database."""
import unittest

from uwur.api.catalog import muster_options
from uwur.db import Database
from uwur.eligibility import granted_keywords, matches, parse, sheet_words

from .helpers import DB_ROOT, needs_db


class Parse(unittest.TestCase):
    def words(self, *keywords):
        return {w for k in keywords for w in (k, *k.split())}

    def check(self, text, yes=(), no=()):
        alts = parse(text)
        for kws in yes:
            self.assertTrue(matches(alts, self.words(*kws)), (text, kws))
        for kws in no:
            self.assertFalse(matches(alts, self.words(*kws)), (text, kws))

    def test_exclusions_are_not_requirements(self):
        self.check("One HERETIC ASTARTES INFANTRY unit (excluding DAMNED units) from your army.",
                   yes=[("HERETIC ASTARTES", "INFANTRY")], no=[("HERETIC ASTARTES", "INFANTRY", "DAMNED")])
        self.check("One HERETIC ASTARTES unit (excluding MONSTERS and VEHICLES) from your army.",
                   yes=[("HERETIC ASTARTES", "INFANTRY")], no=[("HERETIC ASTARTES", "VEHICLE")])
        self.check("One friendly ADEPTUS ASTARTES VEHICLE unit (excluding DEDICATED TRANSPORT/FLY/WALKER units).",
                   yes=[("ADEPTUS ASTARTES", "VEHICLE")], no=[("ADEPTUS ASTARTES", "VEHICLE", "WALKER")])

    def test_alternatives(self):
        text = ("One HERETIC ASTARTES INFANTRY or HERETIC ASTARTES MOUNTED unit from your army "
                "(excluding DAMNED units) that is within 8\" of that enemy unit.")
        self.check(text, yes=[("HERETIC ASTARTES", "INFANTRY"), ("HERETIC ASTARTES", "MOUNTED")],
                   no=[("HERETIC ASTARTES", "INFANTRY", "DAMNED"), ("HERETIC ASTARTES", "VEHICLE")])
        self.check("One CTHONIAN BESERKS, HEARTHKYN WARRIORS or HERNKYN YAEGIRS unit from your army.",
                   yes=[("LEAGUES OF VOTANN", "HEARTHKYN WARRIORS")], no=[("LEAGUES OF VOTANN", "INFANTRY")])
        # the exclusion of one alternative does not apply to the other that names it
        self.check("Up to two SCINTILLATING LEGIONS units from your army (excluding MONSTERS), or one "
                   "SCINTILLATING LEGIONS MONSTER unit from your army.",
                   yes=[("SCINTILLATING LEGIONS", "MONSTER"), ("SCINTILLATING LEGIONS", "INFANTRY")])

    def test_only_the_unit_phrase_of_the_first_sentence(self):
        self.check("One SKITARII unit from your army. If that unit is BATTLELINE, you can also target one "
                   "friendly SKITARII unit (excluding BATTLELINE units) within 6\" of it.",
                   yes=[("SKITARII", "BATTLELINE")])
        self.check("One friendly ADEPTUS ASTARTES TRANSPORT unit that has an ADEPTUS ASTARTES BATTLELINE unit "
                   "embarked within it.", yes=[("ADEPTUS ASTARTES", "TRANSPORT")])
        self.check("Your DEATH GUARD WARLORD that is on the battlefield.", yes=[("DEATH GUARD", "INFANTRY")])

    def test_slashes_and_typos(self):
        self.check("INFANTRY/MOUNTED THOUSAND SONS PSYKER", yes=[("INFANTRY", "THOUSAND SONS", "PSYKER")],
                   no=[("INFANTRY", "THOUSAND SONS")])
        self.check("TECH-PRIEST DOMINUS/TECH-PRIEST MANIPULUS/MARSHAL", yes=[("SKITARII", "MARSHAL")])
        self.check("That CHAPLIN/JUDICIAR unit.", yes=[("ADEPTUS ASTARTES", "CHAPLAIN")])


@needs_db
class Audit(unittest.TestCase):
    db = Database(DB_ROOT)

    def views(self):
        for v in self.db.folders():
            man = self.db.manifest(v)
            if not (man.family and man.chapter is None):
                yield v, self.db.faction(v)

    def test_reported_case(self):
        f = self.db.faction("chaos_space_marines")
        bile = next(d for d in f.detachments if d.name == "Creations of Bile")
        for name in ("Delayed Mutations", "Diabolic Regeneration"):
            alts = parse(next(s for s in bile.stratagems if s.name == name).target)
            sheet = lambda n: next(d for d in f.datasheets if d.name == n)
            self.assertTrue(matches(alts, sheet_words(sheet("Legionaries"))))
            self.assertFalse(matches(alts, sheet_words(sheet("Cultist Mob"))))  # DAMNED

    def test_every_target_names_a_datasheet(self):
        # Each stratagem / enhancement naming keywords can be used by at least one datasheet of an
        # army that has its detachment (keywords given by that detachment's rules included).
        unused: dict[tuple, bool] = {}
        for _, f in self.views():
            for det in f.detachments:
                rules = [*det.rules, *det.enhancements]
                words = [sheet_words(d) | {w for k in [*granted_keywords(d, rules), *muster_options(d, [det])]
                                           for w in (k, *k.split())} for d in f.datasheets]
                for it, text in [*((s, s.target) for s in det.stratagems),
                                 *((e, e.eligibility) for e in det.enhancements)]:
                    alts = parse(text)
                    if alts:
                        key = (det.name, it.name)
                        unused[key] = unused.get(key, True) and not any(matches(alts, w) for w in words)
        self.assertEqual([k for k, v in unused.items() if v], [])

    def test_required_words_are_keywords(self):
        known = set()
        texts = [s.target for s in self.db.core_stratagems()]
        for _, f in self.views():
            for d in f.datasheets:
                known |= sheet_words(d)
            for det in f.detachments:
                rules = [*det.rules, *det.enhancements]
                known |= {w for d in f.datasheets for k in [*granted_keywords(d, rules), *muster_options(d, [det])]
                          for w in (k, *k.split())}
                texts += [s.target for s in det.stratagems] + [e.eligibility for e in det.enhancements]
        bad = {w for t in texts for a in parse(t) for cands in a["need"] for c in cands for w in c.split(" ")
               if w not in known and not (w.endswith("S") and w[:-1] in known)}
        self.assertEqual(bad, set())


if __name__ == "__main__":
    unittest.main()

"""Building blocks for apps planning several steps of a battle (docs/api.md): a unit part-way
through the battle (UnitState), several attacks into one unit (Engine.sequence), whose turn it is
(Conditions.turn), what a side can spend (resources), how far a choice reaches (Choice.scope /
window), what a unit is like (Engine.profile) and charge odds (Engine.charge)."""
import unittest
from dataclasses import replace

from uwur.api import ApiError, Attack, Conditions, Engine, Side, UnitSpec, UnitState
from uwur.api.profile import _p_roll

from .helpers import DB_ROOT, SM, needs_db

AM = "astra_militarum"
CSM = "chaos_space_marines"


class ChargeRoll(unittest.TestCase):
    def test_odds(self):
        self.assertAlmostEqual(_p_roll(7, 0, None), 21 / 36)
        self.assertAlmostEqual(_p_roll(7, 1, None), 26 / 36)
        p = 21 / 36
        self.assertAlmostEqual(_p_roll(7, 0, "all"), p + (1 - p) * p)
        self.assertLess(_p_roll(9, 0, "ones"), _p_roll(9, 0, "one"))
        self.assertEqual(_p_roll(2, 0, None), 1.0)


@needs_db
class Blocks(unittest.TestCase):
    engine = Engine(DB_ROOT)
    boyz = Side.of("orks", "Boyz")

    @staticmethod
    def intercessors(**kw) -> Side:
        return Side.of(SM, "Intercessor Squad", counts={"Intercessor": 9, "Intercessor Sergeant": 1}, **kw)

    def test_unit_state(self):
        lost = UnitState(lost=[f"Intercessor#{i}" for i in range(5)])
        hurt, five = self.intercessors(state=lost), Side.of(SM, "Intercessor Squad")
        near = Conditions(distance=12)
        # attacking: only the models left; defending: the same as a unit built with them
        self.assertEqual(self.engine.duel(hurt, self.boyz, near).expected, self.engine.duel(five, self.boyz, near).expected)
        a = self.engine.duel(self.boyz, hurt, Conditions(phase="fight"), trials=500)
        b = self.engine.duel(self.boyz, five, Conditions(phase="fight"), trials=500)
        self.assertEqual((a.defender["models"], a.defender["wounds"], a.sim["wounds_dist"]),
                         (5, 10, b.sim["wounds_dist"]))
        self.assertEqual(Side.from_dict(hurt.to_dict()), hurt)
        # Damaged 1-6: -1 to hit with 6 wounds left
        raider = self.engine.duel(Side.of(SM, "Land Raider", state=UnitState(wounds={"Land Raider": 10})), self.boyz, near)
        self.assertEqual({p["hit_mod"] for p in raider.pools}, {-1})
        for bad in (UnitState(wounds={"Land Raider": 16}), UnitState(lost=["Land Raider#3"])):
            with self.assertRaises(ApiError):
                self.engine.duel(self.boyz, Side.of(SM, "Land Raider", state=bad))

    def test_leader_left_alone(self):
        spec = UnitSpec("Kasrkin", attached=[UnitSpec("Cadian Castellan")])
        led = self.engine.duel(Side(AM, spec), self.boyz, Conditions(distance=12))
        self.assertTrue(all(p["sustained"] for p in led.pools))  # Senior Officer: while leading a unit
        names = [i["name"] for i in self.engine.duel(self.boyz, Side(AM, spec)).defender["instances"] if not i["character"]]
        alone = Side(AM, spec, state=UnitState(lost=names))
        r = self.engine.duel(alone, self.boyz, Conditions(distance=12))
        self.assertEqual(r.attacker["models"], 1)
        self.assertFalse(any(p["sustained"] for p in r.pools))
        self.assertNotIn("Kasrkin", {x.source for x in self.engine.rules(alone)})

    def test_sequence(self):
        rifles, near = Side.of(SM, "Intercessor Squad"), Conditions(distance=12)
        duel = self.engine.duel(rifles, self.boyz, near, trials=4000)
        one = self.engine.sequence(self.boyz, [Attack(rifles, near)], trials=4000)
        self.assertEqual((one.steps[0].wounds_dist, one.steps[0].kills_dist), (duel.sim["wounds_dist"], duel.sim["kills_dist"]))
        # carry-over: two attacks destroy a Captain more often than two separate chances would
        captain, choppas = Side.of(SM, "Captain"), Attack(Side.of("orks", "Boyz"), Conditions(phase="fight"))
        p = self.engine.sequence(captain, [choppas]).p_destroyed
        two = self.engine.sequence(captain, [choppas, choppas])
        self.assertGreater(two.p_destroyed, p)
        self.assertGreaterEqual(two.p_destroyed, 1 - (1 - p) ** 2)
        self.assertEqual(two.steps[0].p_destroyed, p)
        self.assertEqual(two.outcomes[0][0], UnitState(lost=["Captain"]))
        self.assertAlmostEqual(sum(q for _, q in two.outcomes) + two.other, 1.0, places=3)
        hurt = self.engine.sequence(Side.of(SM, "Captain", state=UnitState(wounds={"Captain": 3})), [choppas])
        self.assertEqual(hurt.defender["wounds"], 2)
        self.assertGreater(hurt.p_destroyed, p)
        # expected values: each capped by what is left
        exp = self.engine.sequence(self.boyz, [Attack(rifles, near)] * 3, trials=0)
        self.assertLessEqual(sum(s.mean_wounds for s in exp.steps), exp.defender["wounds"] + 1e-9)
        self.assertIsNone(exp.steps[0].p_destroyed)
        self.assertEqual(Attack.from_dict(Attack(rifles, near).to_dict()), Attack(rifles, near))

    def test_turn(self):
        raiders = Side(CSM, UnitSpec("Legionaries"), detachments=["Renegade Raiders"])
        offered = {t: self.engine.options(raiders, self.boyz, "fight", t).stratagems["attacker"]
                   for t in ("attacker", "defender")}
        self.assertIn("Ruinous Raid", offered["attacker"])      # "your turn" stratagem
        self.assertNotIn("Ruinous Raid", offered["defender"])
        self.assertIn("Counteroffensive", offered["defender"])  # "opponent's turn" stratagem
        self.assertNotIn("Counteroffensive", offered["attacker"])
        with self.assertRaises(ApiError):
            self.engine.options(raiders, self.boyz, "shooting", "defender")
        used = Side(CSM, UnitSpec("Legionaries"), detachments=["Renegade Raiders"], stratagems=["Ruinous Raid"])
        r = self.engine.duel(used, self.boyz, Conditions(phase="fight", turn="defender"))
        self.assertIn("not in this turn: Ruinous Raid", r.attacker["notes"])

    def test_resources(self):
        ba = Side("space_marines/blood_angels", UnitSpec("Assault Intercessor Squad"), detachments=["Angelic Inheritors"])
        res = {r.key: r for r in self.engine.options(ba, self.boyz, "fight").resources["attacker"]}
        fury = res["strat:Focused Fury"]
        self.assertEqual((fury.kind, fury.cp, fury.limit, fury.scope, fury.phases), ("stratagem", 1, "phase", "army", ["fight"]))
        bladeguard = Side(SM, UnitSpec("Bladeguard Veteran Squad"))
        res = {r.key: r for r in self.engine.options(bladeguard, self.boyz, "fight").resources["attacker"]}
        self.assertEqual((res["rule:Bladeguard"].kind, res["rule:Bladeguard"].limit, res["rule:Bladeguard"].scope),
                         ("optional", "turn", "unit"))
        from uwur.api.catalog import usage_limit
        self.assertEqual(usage_limit("once per battle, per unit"), ("battle", "unit", ""))
        self.assertEqual(usage_limit("once per turn, twice per battle, per unit"),
                         ("turn", "unit", "once per turn, twice per battle, per unit"))

    def test_choice_scope(self):
        gladius = Side(SM, UnitSpec("Intercessor Squad"), detachments=["Gladius Task Force"])
        doctrines = self.engine.options(gladius, self.boyz).choices["attacker"]["Combat Doctrines"]
        self.assertEqual((doctrines.scope, doctrines.window), ("army", "battle_round"))
        bladeguard = self.engine.options(Side(SM, UnitSpec("Bladeguard Veteran Squad")), self.boyz, "fight")
        self.assertEqual(bladeguard.choices["attacker"]["Bladeguard"].scope, "unit")

    def test_choices_tested_by_stratagems(self):
        # Gene-Wrought Might ("if attacker.doctrine.assault") is offered: the Assault doctrine is too
        bt = "space_marines/black_templars"
        spec = UnitSpec("Sword Brethren Squad", attached=[UnitSpec("Castellan")])
        side = Side(bt, spec, detachments=["Vow-sworn Crusaders", "Assault Brethren"])
        o = self.engine.options(side, self.boyz, "fight")
        self.assertIn("Gene-Wrought Might", o.stratagems["attacker"])
        self.assertEqual(o.choices["attacker"]["Combat Doctrines"].labels, ["assault", "devastator"])
        self.assertIn("Gene-Wrought Might", o.flags["attacker.doctrine.assault"])

    def test_lasting_stratagems(self):
        # Instant of Grace (Command phase, until your next one): CHARACTER, so Legacy of the Angel's
        # re-rolls of 1; offered in later phases and either turn, applied when used
        ba = "space_marines/blood_angels"
        side = Side(ba, UnitSpec("Assault Intercessor Squad"), detachments=["Angelic Inheritors"])
        for phase, turn in (("shooting", None), ("fight", None), ("fight", "defender")):
            self.assertIn("Instant of Grace", self.engine.options(side, self.boyz, phase, turn).stratagems["attacker"])
        captain = Side(ba, UnitSpec("Captain"), detachments=["Angelic Inheritors"])  # already a CHARACTER
        self.assertNotIn("Instant of Grace", self.engine.options(captain, self.boyz, "fight").stratagems["attacker"])
        used = Side(ba, UnitSpec("Assault Intercessor Squad"), detachments=["Angelic Inheritors"],
                    stratagems=["Instant of Grace"])
        plain, graced = (self.engine.duel(s, self.boyz, Conditions(phase="fight")) for s in (side, used))
        self.assertEqual({(p["hit_reroll"], p["wound_reroll"]) for p in graced.pools}, {("ones", "ones")})
        self.assertGreater(graced.expected["total"], plain.expected["total"])
        # a state set by a stratagem that the side's rules test: Adaptive Strategy's doctrines
        gladius = Side(SM, UnitSpec("Intercessor Squad"), detachments=["Gladius Task Force"])
        self.assertIn("Adaptive Strategy", self.engine.options(gladius, self.boyz).stratagems["attacker"])

    def test_durations(self):
        from uwur.api.catalog import covers, duration
        pool = {s.name: s for v in ("space_marines/blood_angels", "space_marines/black_templars")
                for s in self.engine.stratagems(v, [d.name for d in self.engine.detachments(v)])}
        expect = {"Instant of Grace": "command", "Adaptive Strategy": "command", "Measured Strategist": "command",
                  "Focused Fury": "phase", "Strike Now for Glory": "phase", "Gene-Wrought Might": "phase",
                  "Armour of Contempt": "attack", "Command Re-Roll": None, "Fire Overwatch": None}
        self.assertEqual({n: duration(pool[n]) for n in expect}, expect)
        self.assertEqual(covers(pool["Instant of Grace"], "command"),
                         {(t, p) for t in ("your", "opponent") for p in ("shooting", "fight")})
        self.assertEqual(covers("phase", "fight"), {("your", "fight")})
        self.assertEqual(covers("turn", "shooting", "opponent"), {("opponent", "shooting"), ("opponent", "fight")})
        ba = Side("space_marines/blood_angels", UnitSpec("Assault Intercessor Squad"), detachments=["Angelic Inheritors"])
        res = {r.name: r.lasts for r in self.engine.options(ba, self.boyz, "fight").resources["attacker"]}
        self.assertEqual((res["Instant of Grace"], res["Focused Fury"]), ("command", "phase"))

    def test_one_melee_weapon(self):
        # Lucius carries two melee weapons, neither [EXTRA ATTACKS]: he fights with one, the best
        lucius = Side.of("emperors_children", "Lucius the Eternal")
        alts = {w.name: w.alternatives for w in self.engine.weapons(lucius, "fight")}
        self.assertEqual(alts, {"Blade of the Laer": ["Lash of Torment"], "Lash of Torment": ["Blade of the Laer"]})
        fight = Conditions(phase="fight")
        r = self.engine.duel(lucius, self.boyz, fight)
        self.assertEqual(len(r.pools), 1)
        best = r.pools[0]["weapon"]
        other = next(n for n in alts if n != best)
        self.assertGreaterEqual(r.expected["total"], self.engine.duel(lucius, self.boyz, fight, weapons=[other]).expected["total"])
        self.assertEqual([p["weapon"] for p in self.engine.duel(lucius, self.boyz, fight, weapons=[other]).pools], [other])
        # Fulgrim: his blades and his [EXTRA ATTACKS] tail
        fulgrim = self.engine.duel(Side.of("emperors_children", "Fulgrim"), self.boyz, fight)
        self.assertEqual(len(fulgrim.pools), 2)

    def test_command_reroll_and_epic_challenge(self):
        fight = Conditions(phase="fight")
        fulgrim = Side.of("emperors_children", "Fulgrim")
        guard = Side.of("adeptus_custodes", "Allarus Custodians", counts={"Allarus Custodians": 3},
                        attached=[UnitSpec("Shield-captain In Allarus Terminator Armour")])
        plain = self.engine.duel(fulgrim, guard, fight, trials=4000)
        saved = self.engine.duel(fulgrim, replace(guard, stratagems=["Command Re-Roll"],
                                                  selections={"Command Re-Roll": "save"}), fight, trials=4000)
        self.assertLess(saved.sim["mean_wounds"], plain.sim["mean_wounds"])
        self.assertIn("save", self.engine.options(fulgrim, replace(guard, stratagems=["Command Re-Roll"]),
                                                  "fight").choices["defender"]["Command Re-Roll"].labels)
        # one die for the whole unit: one pool keeps it
        rerolled = self.engine.duel(replace(guard, stratagems=["Command Re-Roll"], selections={"Command Re-Roll": "hit"}),
                                    fulgrim, fight)
        self.assertEqual(sorted(p["hit_reroll"] or "" for p in rerolled.pools), ["", "one"])
        # Epic Challenge with no model chosen: Fulgrim, the only CHARACTER
        challenged = self.engine.duel(replace(fulgrim, stratagems=["Epic Challenge"]), guard, fight, trials=4000)
        captain = "Shield-captain In Allarus Terminator Armour"
        self.assertLess(challenged.sim["alive"][captain], plain.sim["alive"][captain] - 0.3)
        lucius = Side.of("emperors_children", "Flawless Blades", attached=[UnitSpec("Lucius the Eternal")],
                         stratagems=["Epic Challenge"])
        self.assertEqual(self.engine.options(lucius, guard, "fight").choices["attacker"]["Epic Challenge"].labels,
                         ["Lucius the Eternal"])

    def test_every_enhancement_has_a_bearer(self):
        # muster keywords (Steel Hammer, Houndpack Lance, Marks of Chaos), granted keywords (Contagion
        # Engines), "unit only" upgrades (Corsairs) and "unless otherwise stated" (Trygon Prime, Pirate Prince)
        explained = {("space_marines/space_wolves", "Narthecis Gauntlet")}  # no Apothecary Biologis for Space Wolves
        unusable = []
        for view in self.engine.db.folders():
            if view == "core_rules":
                continue
            for d in self.engine.detachments(view):
                names = {x.name for ds in self.engine.datasheets(view, [d.name])
                         for x in self.engine.enhancements(view, [d.name], ds.name)}
                unusable += [(view, en.name) for en in d.enhancements if en.name not in names]
        self.assertEqual(sorted(set(unusable) - explained), [])
        cases = {("aeldari", "Eldritch Raiders", "Pirate Prince"): "Prince Yriel",
                 ("tyranids", "Subterranean Assault", "Trygon Prime"): "Trygon",
                 ("astra_militarum", "Steel Hammer", "Titan Killer"): "Baneblade",
                 ("chaos_space_marines", "Pactbound Zealots", "Eye of Tzeentch"): "Chaos Lord"}
        for (view, det, enh), ds in cases.items():
            self.assertIn(enh, [x.name for x in self.engine.enhancements(view, [det], ds)], (view, enh))

    def test_muster_keywords_in_lists(self):
        from uwur.api import ArmyList
        army = ArmyList("chaos_space_marines", ["Pactbound Zealots"],
                        [UnitSpec("Chaos Lord", enhancement="Eye of Tzeentch", keywords=["TZEENTCH"]),
                         UnitSpec("Chaos Lord", enhancement="Talisman of Burning Blood", keywords=["TZEENTCH"])])
        self.assertEqual([w for w in self.engine.validate(army).warnings if "eligible" in w],
                         ["Chaos Lord is not eligible for Talisman of Burning Blood"])
        baneblade = ArmyList("astra_militarum", ["Steel Hammer"],
                             [UnitSpec("Baneblade", enhancement="Titan Killer", keywords=["CHARACTER"])])
        self.assertFalse([w for w in self.engine.validate(baneblade).warnings if "eligible" in w])
        self.assertIn("CHARACTER", self.engine.build(baneblade.side(0)).unit.keywords)

    def test_profile(self):
        p = self.engine.profile(Side.of(SM, "Terminator Squad"))
        self.assertEqual({(b.Sv, b.InSv, b.T) for b in p.bodies}, {(2, 4, 6)})
        self.assertEqual((p.models, p.bodies[0].type, p.bodies[-1].count), (5, "Terminator Sergeant", 4))
        aoc = Side(SM, UnitSpec("Intercessor Squad"), detachments=["Tactical Brethren"], stratagems=["Armour of Contempt"])
        shot = self.engine.profile(aoc, Conditions(phase="shooting"))
        self.assertEqual((shot.defences, shot.best), ({"ap_reduction": ["Armour of Contempt"]}, {"ap_reduction": 1}))
        cover = self.engine.profile(Side.of(SM, "Intercessor Squad"), Conditions(phase="shooting", flags=["target.in_cover"]))
        self.assertEqual(self.engine.profile(Side.of(SM, "Intercessor Squad")).defences, {})
        self.assertIn("cover", cover.defences)
        lt = self.engine.profile(Side.of(SM, "Lieutenant With Combi-weapon"))
        self.assertEqual(lt.best["feel_no_pain"], 5)
        self.assertEqual(self.engine.profile(Side.of("tyranids", "Zoanthropes")).defences, {})  # 6++ aura: has 4++

    def test_charge(self):
        self.assertAlmostEqual(self.engine.charge(Side.of(SM, "Intercessor Squad"), 7), round(21 / 36, 4))
        rerolled = self.engine.charge(Side.of(SM, "Intercessor Squad", stratagems=["Command Re-Roll"]), 7)
        self.assertGreater(rerolled, 21 / 36)


if __name__ == "__main__":
    unittest.main()

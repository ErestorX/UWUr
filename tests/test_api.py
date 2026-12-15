"""uwur.api: the engine facade for applications (catalogue, options, duel, lists, matrix, allocation)."""
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from uwur.api import ApiError, ArmyList, Conditions, Engine, Side, UnitSpec
from uwur.db import Database
from uwur.webapi import compute

from .helpers import DB_ROOT, FIXTURES, SM, needs_db

FIX = FIXTURES / "newrecruit"


@needs_db
class Api(unittest.TestCase):
    engine = Engine(DB_ROOT)
    boyz = Side.of("orks", "Boyz")

    def marines(self):
        return ArmyList(SM, ["Gladius Task Force"], [
            UnitSpec("Intercessor Squad", counts={"Intercessor": 9}),
            UnitSpec("Ballistus Dreadnought"),
            UnitSpec("Intercessor Squad", attached=[UnitSpec("Captain", enhancement="Artificer Armour")])])

    def orks(self):
        return ArmyList("orks", ["War Horde"], [UnitSpec("Boyz", counts={"Boy": 19, "Boss Nob": 1}),
                                                UnitSpec("Battlewagon"), UnitSpec("Warboss")])

    # ------------------------------------------------------------------ catalogue
    def test_catalogue(self):
        fams = {f["key"]: f for f in self.engine.factions()}
        self.assertEqual(len(fams), 23)
        self.assertIn("space_marines/blood_angels", [v["view"] for v in fams["space_marines"]["views"]])
        names = {d.name for d in self.engine.datasheets("aeldari")}
        self.assertNotIn("Yvraine", names)  # needs Devoted of Ynnead
        self.assertIn("Yvraine", {d.name for d in self.engine.datasheets("aeldari", ["Devoted of Ynnead"])})
        self.assertIn("Artificer Armour", {e.name for e in self.engine.enhancements(SM, ["Gladius Task Force"], "Captain")})
        self.assertNotIn("Artificer Armour", {e.name for e in self.engine.enhancements(
            SM, ["Gladius Task Force"], "Intercessor Squad")})

    def test_rules_and_weapons(self):
        side = self.marines().side(2)
        sources = {r.name: r.source for r in self.engine.rules(side)}
        self.assertEqual(sources["Artificer Armour"], "enhancement")
        self.assertEqual(sources["Combat Doctrines"], "army")
        self.assertEqual(sources["Finest Hour"], "Captain")
        intercessors = {w.name: w for w in self.engine.weapons(self.marines().side(0), "shooting")}
        # every weapon on by default: the engine picks [CLOSE-QUARTERS] or other weapons per model (24.07)
        self.assertEqual((intercessors["Bolt Pistol"].default, intercessors["Bolt Pistol"].close_quarters), ("Bolt Pistol", True))
        self.assertFalse(intercessors["Bolt Rifle"].close_quarters)
        self.assertEqual(len(intercessors["Bolt Rifle"].profiles), 2)

    def test_options(self):
        kab = Side.of("drukhari", "Kabalite Warriors")
        o = self.engine.options(kab, self.boyz, "shooting")
        # Dark Vitality also sets Empowered, which must not hide the toggle from other units
        self.assertIn("attacker.empowered", o.flags)
        self.assertIn("target.in_cover", o.flags)  # standard board state
        self.assertIn("war_cry", o.optional["defender"])
        cadians = Side.of("astra_militarum", "Cadian Shock Troops")
        cad = self.engine.options(cadians, self.boyz, "shooting")
        voc = cad.choices["attacker"]["Voice of Command"]
        self.assertEqual((voc.kind, voc.picks, voc.side), ("option", 2, "attacker"))
        self.assertIn("take_aim", voc.labels)
        # both sides own the rule: one choice each
        mirror = self.engine.options(cadians, cadians, "shooting")
        self.assertEqual(mirror.choices["defender"]["Voice of Command"].side, "defender")
        self.assertIn("Voice of Command", mirror.choices["attacker"])
        tsons = self.engine.options(Side.of("thousand_sons", "Rubric Marines", detachments=["Hexwarp Thrallband"]), self.boyz, "shooting")
        self.assertIn("attacker.in_flow_of_magic", tsons.flags)

    # ------------------------------------------------------------------ duel
    def test_duel_matches_webapi(self):
        payload = {"attacker": {"view": SM, "datasheet": "Intercessor Squad", "counts": {"Intercessor": 9}},
                   "defender": {"view": "orks", "datasheet": "Boyz"}, "phase": "shooting",
                   "weapons": ["Bolt Rifle:Focused Fire"], "distance": 10, "flags": ["attacker.on_objective"],
                   "trials": 500}
        old = compute(Database(DB_ROOT), payload)
        new = self.engine.duel(self.marines().side(0), self.boyz,
                               Conditions(distance=10, flags=["attacker.on_objective"]),
                               weapons=["Bolt Rifle:Focused Fire"], trials=500)
        self.assertEqual(new.expected, old["expected"])
        self.assertEqual(new.sim, old["sim"])
        self.assertEqual(new.attacker["points"], 150)  # 10 Intercessors (2.9.0)
        # each pool's own expected values, adding up to the whole; the wounds lost, as a distribution
        self.assertAlmostEqual(sum(p["expected"]["total"] for p in new.pools), new.expected["total"], places=2)
        self.assertAlmostEqual(sum(new.sim["wounds_dist"]), 1.0, places=2)
        self.assertEqual(len(new.sim["wounds_dist"]), new.defender["wounds"] + 1)
        # default weapons: every weapon of the phase, best profile against the target
        dread = self.marines().side(1)
        self.assertIn("Ballistus Missile Launcher:Frag", self.engine.duel(dread, self.boyz).weapons)
        self.assertIn("Ballistus Missile Launcher:Krak",
                      self.engine.duel(dread, Side.of("orks", "Battlewagon")).weapons)

    def test_hunter_profiles(self):
        # 04.01.03: the Hunter profile only against its keywords, used there without being picked
        erad = Side.of(SM, "Eradicator Squad with Melta Rifles")
        rhino = Side.of(SM, "Rhino")
        rifle = next(w for w in self.engine.weapons(erad) if w.name == "Melta Rifle")
        self.assertEqual((rifle.hunter, rifle.choices()), ({"Melta Rifle - Hunter": "MONSTER/VEHICLE"}, ["Melta Rifle"]))
        self.assertIn("Melta Rifle", self.engine.duel(erad, self.boyz).weapons)
        self.assertIn("Melta Rifle:Hunter", self.engine.duel(erad, rhino).weapons)
        self.assertEqual(self.engine.duel(erad, rhino, weapons=["Melta Rifle"]).weapons, ["Melta Rifle:Hunter"])
        self.assertEqual(self.engine.duel(erad, self.boyz, weapons=["Melta Rifle"]).weapons, ["Melta Rifle"])
        with self.assertRaises(ApiError):
            self.engine.duel(erad, self.boyz, weapons=["Melta Rifle:Hunter"])
        for target, profile in ((rhino, (12, 2)), (self.boyz, (10, 3))):
            pool = self.engine.duel(erad, target, weapons=["Melta Rifle"]).pools[0]
            self.assertEqual((pool["S"], pool["skill"]), profile)

    def test_attacks_beyond_their_range_are_not_made(self):
        rifles = self.marines().side(0)
        near = self.engine.duel(rifles, self.boyz, Conditions(distance=24), weapons=["Bolt Rifle:Focused Fire"])
        far = self.engine.duel(rifles, self.boyz, Conditions(distance=25), weapons=["Bolt Rifle:Focused Fire"])
        self.assertTrue(near.pools)
        self.assertEqual((far.pools, far.expected, far.damage), ([], None, 0.0))
        anywhere = self.engine.duel(rifles, self.boyz, Conditions(), weapons=["Bolt Rifle:Focused Fire"])
        self.assertEqual(anywhere.expected, near.expected)          # no distance: in range

    def test_army_selections(self):
        cadians = ArmyList("astra_militarum", [], [UnitSpec("Cadian Shock Troops")],
                           selections={"Voice of Command": ["first_rank", "take_aim"]})
        cond = Conditions(distance=20)
        plain = self.engine.duel(Side.of("astra_militarum", "Cadian Shock Troops"), self.boyz, cond, weapons=["Lasgun"])
        ordered = self.engine.duel(cadians.side(0), self.boyz, cond, weapons=["Lasgun"])
        self.assertEqual((plain.pools[0]["attacks"], ordered.pools[0]["attacks"]), ("1", "2"))

    def test_independent_choices_per_side(self):
        # the same rule on both sides with different choices: Take Aim! for the attacking Cadians,
        # Take Cover! for the defending ones
        V, rule = "astra_militarum", "Voice of Command"

        def pool(attacker=None, defender=None, shared=None):
            att = Side.of(V, "Cadian Shock Troops", selections=attacker or {})
            dfn = Side.of(V, "Cadian Shock Troops", selections=defender or {})
            return self.engine.duel(att, dfn, Conditions(distance=20, selections=shared or {}),
                                    weapons=["Lasgun"]).pools[0]

        base = pool()
        both = pool({rule: "take_aim"}, {rule: "take_cover"})
        self.assertEqual(both["skill"], base["skill"] - 1)  # attacker's Take Aim!
        self.assertEqual(both["save"]["Sv"], base["save"]["Sv"] - 1)  # defender's Take Cover!
        crossed = pool({rule: "take_cover"}, {rule: "take_aim"})  # neither helps this attack
        self.assertEqual((crossed["skill"], crossed["save"]["Sv"]), (base["skill"], base["save"]["Sv"]))
        # a side's own choice replaces the shared one for its rules only
        mixed = pool(defender={rule: "take_cover"}, shared={rule: "take_aim"})
        self.assertEqual((mixed["skill"], mixed["save"]["Sv"]), (base["skill"] - 1, base["save"]["Sv"] - 1))
        # the JSON adapter takes each side's choices in its side object
        side = {"view": V, "datasheet": "Cadian Shock Troops"}
        r = compute(Database(DB_ROOT), {
            "attacker": {**side, "selections": {rule: "take_aim"}},
            "defender": {**side, "selections": {rule: "take_cover"}},
            "phase": "shooting", "weapons": ["Lasgun"], "distance": 20, "trials": 100})
        self.assertEqual((r["pools"][0]["skill"], r["pools"][0]["save"]["Sv"]), (both["skill"], both["save"]["Sv"]))

    def test_one_matchup_at_a_time(self):
        # a matchup sets its units' characteristics (Storm Shield +1 W) on the shared cached units, so
        # the engine's methods wait for its lock: a duel cannot run while another thread holds it
        held, release = threading.Event(), threading.Event()

        def hold():
            with self.engine.lock:
                held.set()
                release.wait(5)

        threading.Thread(target=hold).start()
        held.wait(5)
        with ThreadPoolExecutor(1) as pool:
            duel = pool.submit(self.engine.duel, self.boyz, Side.of(SM, "Intercessor Squad"))
            self.assertRaises(TimeoutError, duel.result, timeout=0.3)
            release.set()
            self.assertGreater(duel.result(timeout=30).damage, 0)

    # ------------------------------------------------------------------ lists
    def test_specs_round_trip(self):
        army = self.marines()
        data = json.loads(json.dumps(army.to_dict()))
        self.assertEqual(ArmyList.from_dict(data), army)
        self.assertEqual(army.units[2].name, "Captain + Intercessor Squad")

    def test_validate(self):
        report = self.engine.validate(self.marines())
        self.assertEqual(report.points, 150 + self.engine.build(self.marines().side(1)).points + 80 + 90 + 15)
        self.assertTrue(report.ok, report.warnings)
        bad = self.marines()
        bad.units[0].enhancement = "Artificer Armour"
        bad.detachments.append("Nope")
        warnings = self.engine.validate(bad).warnings
        self.assertTrue(any("not eligible" in w for w in warnings), warnings)
        self.assertTrue(any("unknown detachments" in w for w in warnings), warnings)

    def test_load_newrecruit(self):
        army = self.engine.load_newrecruit("https://www.newrecruit.eu/app/list/AwCnh", cache_dir=FIX)
        self.assertEqual(army.view, "space_marines/blood_angels")
        self.assertEqual(army.force_disposition, "Take and Hold")
        self.assertTrue(any(u.attached for u in army.units))
        orks = self.engine.load_newrecruit("Epg7F", cache_dir=str(FIX))  # a folder given as a string
        self.assertEqual(orks.force_disposition, "Purge the Foe")
        self.assertEqual(self.engine.validate(army).units[0].name, army.units[0].name)

    # ------------------------------------------------------------------ matrix / allocation
    def test_matrix(self):
        m = self.engine.matrix(self.marines(), self.orks())
        self.assertEqual(m.errors, [])
        shooting_ab = [c for c in m.cells if c.direction == "ab" and c.phase == "shooting"]
        self.assertEqual(len(shooting_ab), 3 * 3)
        best = m.best_targets("a", 1, "shooting")[0]
        self.assertGreaterEqual(best.points_removed, m.best_targets("a", 1, "shooting")[-1].points_removed)
        for c in m.cells:
            self.assertLessEqual(c.wounds_fraction, 1.0)
        threats = m.threats_to("a", 0, "fight")
        self.assertTrue(threats and all(c.direction == "ba" for c in threats))
        self.assertEqual(len(m.to_rows()), len(m.cells))

    def test_allocation_spreads_fire(self):
        # three Ballistus Dreadnoughts against three lone Warbosses: one Dreadnought nearly kills
        # a Warboss, so the plan spreads them instead of piling onto the first target
        dreads = ArmyList(SM, [], [UnitSpec("Ballistus Dreadnought") for _ in range(3)])
        bosses = ArmyList("orks", [], [UnitSpec("Warboss") for _ in range(3)])
        plan = self.engine.allocate(dreads, bosses, "shooting", Conditions(distance=20), trials=500)
        self.assertEqual(len(plan.assignments), 3)
        self.assertEqual(len({a.target for a in plan.assignments}), 3)
        for t in plan.targets:
            self.assertIsNotNone(t.p_destroyed)
        with self.assertRaises(ApiError):
            self.engine.allocate(dreads, bosses, objective="glory")


if __name__ == "__main__":
    unittest.main()

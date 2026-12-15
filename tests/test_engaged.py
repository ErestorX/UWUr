"""Shooting while engaged: close-quarters shooting (10.06, 10th edition's Big Guns Never Tire) and
shooting at an engaged MONSTER/VEHICLE (17.03)."""
import unittest

from uwur.api import Conditions, Engine, Side, UnitSpec, select_type

from .helpers import DB_ROOT, SM, needs_db


@needs_db
class Engaged(unittest.TestCase):
    engine = Engine(DB_ROOT)
    tank = Side.of("astra_militarum", "Leman Russ Battle Tank")
    squad = Side.of(SM, "Intercessor Squad")
    boyz, wagon = Side.of("orks", "Boyz"), Side.of("orks", "Battlewagon")

    def pools(self, attacker, defender, *flags):
        r = self.engine.duel(attacker, defender, Conditions(distance=10, flags=list(flags)))
        return {p["id"].split("/", 1)[1]: p for p in r.pools}

    def test_monster_vehicle_shoots_the_unit_it_is_engaged_with(self):
        free = self.pools(self.tank, self.boyz)
        engaged = self.pools(self.tank, self.boyz, "attacker.engaged")
        self.assertIn("Leman Russ battle cannon", free)
        self.assertNotIn("Leman Russ battle cannon", engaged)  # [BLAST]
        self.assertEqual(engaged["Lascannon"]["hit_mod"], free["Lascannon"]["hit_mod"] - 1)
        self.assertIn("Close-quarters shooting", engaged["Lascannon"]["applied"])

    def test_infantry_engaged_uses_close_quarters_weapons_only(self):
        pools = self.pools(self.squad, self.wagon, "attacker.engaged")
        self.assertEqual(list(pools), ["Bolt Pistol"])
        self.assertNotIn("Engaged MONSTER/VEHICLE target", pools["Bolt Pistol"]["applied"])

    def test_shooting_at_an_engaged_target(self):
        rifles = self.pools(self.squad, self.wagon, "target.engaged")["Bolt Rifle - Focused Fire"]
        self.assertIn("Engaged MONSTER/VEHICLE target", rifles["applied"])
        self.assertEqual(self.pools(self.squad, self.boyz, "target.engaged"), {})  # not a MONSTER/VEHICLE

    def test_engaged_elsewhere(self):
        # a MONSTER/VEHICLE engaged with another unit shoots this one: everything, [BLAST] too, at -1
        pools = self.pools(self.tank, self.boyz, "attacker.engaged_elsewhere")
        self.assertEqual(sorted(pools), ["Lascannon", "Leman Russ battle cannon"])
        self.assertEqual({p["hit_mod"] for p in pools.values()}, {-1})
        self.assertEqual(self.pools(self.squad, self.boyz, "attacker.engaged_elsewhere"), {})

    def test_flags_offered(self):
        flags = self.engine.options(self.squad, self.wagon, "shooting").flags
        for flag in ("attacker.engaged", "attacker.engaged_elsewhere", "target.engaged"):
            self.assertIn(flag, flags)


@needs_db
class EngagedRules(unittest.TestCase):
    """Rules lifting the restrictions of shooting while engaged (10th-edition wording: "within
    Engagement Range", "the penalty to Hit rolls for being within Engagement Range")."""
    engine = Engine(DB_ROOT)
    boyz = Side.of("orks", "Boyz")

    def pools(self, attacker, *flags):
        r = self.engine.duel(attacker, self.boyz, Conditions(distance=10, flags=list(flags)))
        return {p["id"].split("/", 1)[1]: p["hit_mod"] for p in r.pools}

    def test_ceaseless_cannonade(self):
        # Steel Hammer: SQUADRON / TITANIC units shoot into engagements, [BLAST] included, with no
        # penalty, except with [INDIRECT FIRE] weapons
        russ = Side.of("astra_militarum", "Leman Russ Battle Tank", detachments=["Steel Hammer"])
        self.assertEqual(self.pools(russ, "attacker.engaged"), {"Lascannon": 0, "Leman Russ battle cannon": 0})
        self.assertEqual(self.pools(russ, "attacker.engaged_elsewhere"), {"Lascannon": 0, "Leman Russ battle cannon": 0})
        basilisk = Side.of("astra_militarum", "Basilisk", detachments=["Steel Hammer"])
        self.assertEqual(self.pools(basilisk, "attacker.engaged"), {"Earthshaker cannon": -1, "Heavy bolter": 0})

    def test_vehicle_abilities(self):
        demolisher = self.pools(Side.of("astra_militarum", "Leman Russ Demolisher"), "attacker.engaged")
        self.assertEqual(demolisher, {"Demolisher battle cannon": 0, "Lascannon": 0})  # Line-breaker
        hellhammer = self.pools(Side.of("astra_militarum", "Hellhammer"), "attacker.engaged")
        self.assertEqual(set(hellhammer.values()), {0})  # Close-quarters Warfare

    def test_stratagems(self):
        paladin = dict(detachments=["Freeblade Company"])
        plain = self.pools(Side.of("imperial_knights", "Knight Paladin", **paladin), "attacker.engaged")
        barrage = self.pools(Side.of("imperial_knights", "Knight Paladin", stratagems=["Point‑blank Barrage"], **paladin),
                             "attacker.engaged")
        self.assertNotIn("Rapid-fire battle cannon", plain)
        self.assertEqual(set(plain.values()), {-1})
        self.assertEqual(barrage["Rapid-fire battle cannon"], 0)
        self.assertEqual(set(barrage.values()), {0})
        # Foebreaker Firestorm: [BLAST] weapons lose [BLAST], so they can fire (at -1)
        castellan = Side.of("imperial_knights", "Knight Castellan", detachments=["Dominus Foebreakers"],
                            stratagems=["Foebreaker Firestorm"])
        self.assertEqual(self.pools(castellan, "attacker.engaged")["Volcano lance"], -1)
        # Callous Sacrifice: an engaged PLATOON unit fires every weapon
        cadians = dict(detachments=["Siege Regiment"])
        self.assertEqual(self.pools(Side.of("astra_militarum", "Cadian Shock Troops", **cadians), "attacker.engaged"), {})
        self.assertEqual(self.pools(Side.of("astra_militarum", "Cadian Shock Troops", stratagems=["Callous Sacrifice"],
                                            **cadians), "attacker.engaged"), {"Lasgun": 0})

    def test_siege_shield(self):
        for view in ("chaos_space_marines", "thousand_sons"):
            vindicator = self.pools(Side.of(view, "Chaos Vindicator"), "attacker.engaged")
            self.assertEqual(vindicator["Demolisher cannon"], 0)

    def test_line_of_fire(self):
        # Ordo Hereticus: shooting enemy units engaged with friendly units, within 12", not with [BLAST]
        agents = dict(detachments=["Ordo Hereticus Purgation Force"])
        plain = Side.of("imperial_agents", "Inquisitorial Agents", **agents)
        line = Side.of("imperial_agents", "Inquisitorial Agents", stratagems=["Line of Fire"], **agents)
        self.assertEqual(self.pools(plain, "target.engaged"), {})
        self.assertIn("Agent firearm", self.pools(line, "target.engaged"))
        far = self.engine.duel(line, self.boyz, Conditions(distance=15, flags=["target.engaged"]))
        self.assertEqual(far.pools, [])


@needs_db
class Sidearms(unittest.TestCase):
    """24.07: each model (excluding MONSTER/VEHICLE models) shoots its [CLOSE-QUARTERS] weapons or
    its other ranged weapons: by default the type it has more of, its other weapons on a tie."""
    engine = Engine(DB_ROOT)
    squad = Side(SM, UnitSpec("Intercessor Squad", wargear={
        "Intercessor Sergeant": ["Bolt Pistol", "Plasma Pistol", "Bolt Rifle", "Knives and Fists"],  # 2 CQ, 1 other
        "Intercessor#0": ["Bolt Pistol", "Bolt Rifle", "Grenade Launcher", "Knives and Fists"],  # 1 CQ, 2 others
        "Intercessor#1": ["Hand Flamer", "Chainsword"]}))  # CQ only

    def counts(self, weapons=None, flags=()):
        r = self.engine.duel(self.squad, Side.of("orks", "Boyz"), Conditions(distance=8, flags=list(flags)), weapons=weapons)
        out = {}
        for p in r.pools:
            name = p["id"].split("/", 1)[1].split(" - ")[0]
            out[name] = out.get(name, 0) + p["count"]
        return out

    def test_default_per_model(self):
        # sergeant: pistols; Intercessor#0: rifle + launcher; #1: flamer; #2, #3 (a tie): rifles
        self.assertEqual(self.counts(), {"Bolt Pistol": 1, "Plasma Pistol": 1, "Bolt Rifle": 3, "Grenade Launcher": 1,
                                         "Hand Flamer": 1})

    def test_selected_type(self):
        choices = self.engine.weapons(self.squad, "shooting")
        cq = [w.arg() for w in select_type(choices, True) if w.default]
        other = [w.arg() for w in select_type(choices, False) if w.default]
        self.assertEqual(self.counts(cq), {"Bolt Pistol": 4, "Plasma Pistol": 1, "Hand Flamer": 1})
        self.assertEqual(self.counts(other), {"Bolt Rifle": 4, "Grenade Launcher": 1})

    def test_monster_vehicle_models_fire_everything(self):
        # Invader ATVs (VEHICLE): bolt pistol, onslaught gatling cannon and twin bolt rifle all fire
        r = self.engine.duel(Side.of(SM, "Invader ATVs"), Side.of("orks", "Boyz"), Conditions(distance=8))
        self.assertEqual({p["id"].split("/", 1)[1] for p in r.pools}, {"Bolt Pistol", "Onslaught Gatling Cannon", "Twin Bolt Rifle"})


if __name__ == "__main__":
    unittest.main()

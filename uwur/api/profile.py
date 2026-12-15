"""What a unit is like, for apps grouping units ("which kind of enemy does my army handle badly")
or showing a datasheet: its models' characteristics and the defensive rules in play (Engine.profile);
and its chance to make a charge (Engine.charge)."""
import math
from dataclasses import dataclass, field, replace
from itertools import product
from typing import TYPE_CHECKING

from .. import abilities as ab
from ..army import ModelInstance, Unit
from ..dice import Dice
from ..effects import BenefitOfCover, Characteristic, GrantCoreAbility, Reroll, RollModifier
from ..engine.resolve import apply_static_characteristics, context, gather, unit_rule_list
from ..model import ModelProfile, Weapon, WeaponProfile
from . import duel as duels, support
from .build import BuiltSide
from .specs import Conditions, Side

if TYPE_CHECKING:
    from .engine import Engine


@dataclass
class BodyProfile:
    """One model type of the unit (characteristics as modified by its own rules: Storm Shield...)."""
    type: str
    count: int
    character: bool
    M: int | None
    T: int
    Sv: int | None
    InSv: int | None
    W: int
    OC: int | None


@dataclass
class UnitProfile:
    """bodies: bodyguard first, then the characters. defences: kind -> the rules giving it, among
    "feel_no_pain", "invulnerable", "save", "save_modifier", "save_reroll", "hit_modifier",
    "skill_modifier", "wound_modifier", "ap_reduction", "damage_reduction", "toughness", "wounds",
    "cover"; best: the strongest value per kind (the lowest Feel No Pain / invulnerable save, the most
    negative hit / skill / wound / damage modifier, the largest AP reduction / save modifier /
    toughness / wounds, the best save; None where it has no number: re-rolls, halved damage)."""
    name: str
    points: int
    models: int
    wounds: int
    keywords: list[str]
    bodies: list[BodyProfile] = field(default_factory=list)
    defences: dict[str, list[str]] = field(default_factory=dict)
    best: dict[str, int | None] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"name": self.name, "points": self.points, "models": self.models, "wounds": self.wounds,
                "keywords": self.keywords, "bodies": [vars(b) for b in self.bodies], "defences": self.defences,
                "best": self.best}


# the attacks the profile is read against: a plain ranged and a plain melee weapon
PROBE_WEAPONS = {"shooting": WeaponProfile("Probe gun", 24, Dice(n=0, plus=1), 3, 4, 0, Dice(n=0, plus=1)),
                 "fight": WeaponProfile("Probe blade", None, Dice(n=0, plus=1), 3, 4, 0, Dice(n=0, plus=1))}
LOWEST = {"feel_no_pain", "invulnerable", "save", "hit_modifier", "skill_modifier", "wound_modifier", "damage_reduction"}


def _probe(phase: str) -> Unit:
    w = PROBE_WEAPONS[phase]
    model = ModelInstance("Probe", ModelProfile(6, 4, 3, 2, 7, 1), [Weapon(w.name, [w])], frozenset({"INFANTRY"}), "Probe")
    return Unit("Probe", [model])


def _defence(m) -> tuple[str, int | None] | None:
    """The defensive kind of a modifier on attacks against the unit, with its value."""
    if isinstance(m, GrantCoreAbility) and isinstance(m.ability, ab.FeelNoPain) and m.ability.against == "all":
        return "feel_no_pain", m.ability.x
    if isinstance(m, BenefitOfCover) or (isinstance(m, GrantCoreAbility) and isinstance(m.ability, ab.Stealth)):
        return "cover", None
    if isinstance(m, RollModifier):
        if m.roll in ("hit", "wound") and m.value < 0:
            return f"{m.roll}_modifier", m.value
        if m.roll == "save" and m.value > 0:
            return "save_modifier", m.value
    if isinstance(m, Reroll) and m.roll == "save":
        return "save_reroll", None
    if isinstance(m, Characteristic):
        value = m.value if isinstance(m.value, int) else None
        if m.stat == "InSv":
            return "invulnerable", value
        if m.stat == "Sv" and m.op in ("set", "best", "improve"):
            return "save", value if m.op != "improve" else None
        if m.stat == "AP" and (m.op == "worsen" or (m.op == "add" and (value or 0) > 0)):
            return "ap_reduction", value
        if m.stat == "D" and (m.op in ("halve", "divide", "worsen") or (m.op == "add" and (value or 0) < 0)):
            return "damage_reduction", (-abs(value) if value is not None and m.op in ("add", "worsen") else None)
        if m.stat in ("BS", "WS", "skill") and m.op == "worsen":
            return "skill_modifier", -value if value is not None else None
        if m.stat in ("T", "W") and m.op in ("add", "improve", "set") and (value or 0) > 0:
            return {"T": "toughness", "W": "wounds"}[m.stat], value
    return None


def _beaten(model: ModelInstance, m: Characteristic) -> bool:
    """A "has a 6+ invulnerable save" that the model's own characteristic already beats."""
    own = getattr(model.profile, m.stat, None)
    return isinstance(m.value, int) and own is not None and own <= m.value


def profile(engine: "Engine", side: Side, conditions: Conditions | None = None) -> UnitProfile:
    """The unit's models and its defensive rules: against a plain attack in the conditions' phase
    (with what applies in them: cover, a stratagem in side.stratagems...), else in the Shooting and
    the Fight phases with no situation (the rules that need none)."""
    phases = [conditions.phase] if conditions else ["shooting", "fight"]
    defences: dict[str, list[str]] = {}
    best: dict[str, int | None] = {}

    def add(kind: str, name: str, value) -> None:
        names = defences.setdefault(kind, [])
        if name not in names:
            names.append(name)
        cur = best.get(kind)
        if value is not None and (cur is None or (value < cur if kind in LOWEST else value > cur)):
            best[kind] = value
        else:
            best.setdefault(kind, cur)

    built = None
    for phase in phases:
        if phase not in PROBE_WEAPONS:
            continue
        cond = replace(conditions or Conditions(), phase=phase)
        built = engine.build(side, duels.own_selections(cond, side))
        lent = support.lent_to(engine, side, cond, built)
        probe = _probe(phase)
        probe_side = BuiltSide(probe, built.faction)
        sit = duels.situation(cond, probe_side, built, None, side, {"defender": lent})
        unit = built.unit
        apply_static_characteristics(unit, probe, sit, "target")
        weapon = PROBE_WEAPONS[phase]
        if phase == "shooting" and "target.in_cover" in cond.flags:  # a board state, not a rule
            add("cover", "Benefit of Cover", None)
        foreign = unit_rule_list(unit, sit.defender_rules)
        seen = set()
        for model in unit.alive:
            if model.type in seen:
                continue
            seen.add(model.type)
            ctx = context(probe, unit, weapon, sit, model)
            found = gather(unit, model, ("defense", "self"), ctx, sit, sit.defender_rules, weapon, [], "defender")
            # the unit's rules acting on its attackers ("enemy units have -1 to hit this unit")
            found += gather(probe, probe.models[0], "offense", ctx, sit, [], weapon, foreign, "attacker")
            for rule, e in found:
                for m in e.modifiers:
                    if isinstance(m, Characteristic) and m.op == "best" and _beaten(model, m):
                        continue
                    if d := _defence(m):
                        add(d[0], rule.name, d[1])
            for c in unit.unit_core_abilities(model):
                if isinstance(c, ab.FeelNoPain) and c.against == "all":
                    add("feel_no_pain", f"Feel No Pain {c.x}+", c.x)
                elif isinstance(c, ab.Stealth) and phase == "shooting":
                    add("cover", "Stealth", None)
    unit = built.unit
    alive = unit.alive
    bodies: dict[str, BodyProfile] = {}
    for m in sorted(alive, key=lambda m: m.is_character):
        b = bodies.get(m.type)
        if b:
            b.count += 1
            continue
        bodies[m.type] = BodyProfile(m.type, 1, m.is_character, m.stat("M"), m.stat("T"), m.stat("Sv"), m.stat("InSv"),
                                     m.stat("W"), m.stat("OC"))
    return UnitProfile(unit.name, built.points, len(alive), sum(m.wounds_left for m in alive), sorted(unit.keywords),
                       list(bodies.values()), defences, best)


# --------------------------------------------------------------------------- charge
def _p_roll(need: int, mod: int, reroll: str | None) -> float:
    """P(2D6 + mod >= need), with a re-roll of the charge roll: "all" / "failed" (both dice
    again), "one" (one die: the lower), "ones" (each 1)."""
    def ok(a, b):
        return a + b + mod >= need

    total = 0.0
    for a, b in product(range(1, 7), repeat=2):
        if ok(a, b):
            total += 1
        elif reroll in ("all", "failed"):
            total += sum(ok(x, y) for x, y in product(range(1, 7), repeat=2)) / 36
        elif reroll == "one":
            keep = max(a, b)
            total += sum(ok(keep, x) for x in range(1, 7)) / 6
        elif reroll == "ones" and 1 in (a, b):
            dice = [(range(1, 7) if d == 1 else (d,)) for d in (a, b)]
            outcomes = list(product(*dice))
            total += sum(ok(x, y) for x, y in outcomes) / len(outcomes)
    return total / 36


REROLL_RANK = {None: 0, "ones": 1, "one": 2, "failed": 3, "all": 3}


def charge(engine: "Engine", side: Side, distance: float, conditions: Conditions | None = None) -> float:
    """The chance that the unit's charge roll (2D6) reaches `distance` inches, with the charge
    modifiers and re-rolls of its rules in the conditions (charge+1, reroll charge, a Command
    Re-roll in side.stratagems)."""
    cond = replace(conditions or Conditions(), phase="charge")
    built = engine.build(side, duels.own_selections(cond, side))
    lent = support.lent_to(engine, side, cond, built)
    sit = duels.situation(cond, built, built, side, None, {"attacker": lent})
    unit = built.unit
    ctx = context(unit, unit, None, sit)
    found = gather(unit, None, "self", ctx, sit, sit.attacker_rules, None, [], "attacker")
    mod = sum(m.value for _, e in found for m in e.modifiers if isinstance(m, RollModifier) and m.roll == "charge")
    rerolls = [m.which for _, e in found for m in e.modifiers if isinstance(m, Reroll) and m.roll == "charge"]
    if any(s.lower() == "command re-roll" for s in side.stratagems):
        rerolls.append("all")
    reroll = max(rerolls, key=lambda r: REROLL_RANK.get(r, 0), default=None)
    return round(_p_roll(math.ceil(distance), mod, reroll), 4)

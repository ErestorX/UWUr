"""Units lending their rules to a fight they are not in, and ad-hoc effects.

A supporting unit (Side.support) lends the duel its own rules -- datasheet abilities, wargear and
enhancements; army and detachment rules are every unit's already -- through their `friendly`
effects (auras, abilities selecting a friendly unit, marks left on the enemy) for the side it
supports and their `enemy` effects for the other side. Each lent rule is a copy named after its
unit ("Purge and Cleanse (Immolator)"), added to the side's situation rules: the engine gathers it
like a detachment rule, and the pools' `applied` lists name where it came from.

Conditions are evaluated as usual: `owner:` / `attacker:` / `model:` tests see the supported unit,
board states (target.marked) are the matchup's flags. A rule giving a range ("within 6\"") lends its
friendly effects only within Support.distance; its enemy effects are lent whenever it is."""
import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from .. import dsl
from ..conditions import AllOf, AnyOf, AttackerHas, Condition, Flag, ModelHas, Not, OwnerHas, TargetHas
from ..keywords import matches
from ..model import Rule
from . import catalog
from .build import ApiError, BuiltSide
from .specs import ArmyList, Conditions, Side, Support

if TYPE_CHECKING:
    from .engine import Engine

RANGE = re.compile(r"within (\d+)(?:\"|”|″| inches)", re.I)
SCOPES = ("friendly", "enemy")


def aura_range(rule: Rule) -> int | None:
    """The first range the rule's text gives ("within 6\" of this model"), None if none."""
    m = RANGE.search(rule.text or "")
    return int(m.group(1)) if m else None


def own_rules(built: BuiltSide) -> list[Rule]:
    """A unit's own rules with effects on other units: its datasheets' abilities, its models'
    wargear and enhancements (not the army and detachment rules every unit has)."""
    sheets = {ds.name for ds in built.datasheets}
    return [x.rule for x in catalog.rules_in_play(built)
            if (x.source in sheets or x.source == "enhancement")
            and any(e.applies_to in SCOPES for e in x.rule.effects)]


def lend(rule: Rule, label: str, distance: float | None) -> Rule | None:
    """The copy of a supporting unit's rule acting on the duel, None if nothing of it applies."""
    reach = aura_range(rule)
    effects = []
    for e in rule.effects:
        if e.applies_to == "friendly":
            if distance is not None and reach is not None and distance > reach:
                continue
            effects.append(replace(e, bearer_only=False))  # "this model" is the supporting one
        elif e.applies_to == "enemy":
            effects.append(e)
    return replace(rule, name=f"{rule.name} ({label})", effects=effects) if effects else None


@dataclass
class Lent:
    """What one side gets from its supporting units and ad-hoc effects."""
    rules: list[Rule] = field(default_factory=list)
    activated: set[str] = field(default_factory=set)  # lent copies' names
    selections: dict[str, str | list[str]] = field(default_factory=dict)  # by lent copy name


def labels(supports: list[Support]) -> list[str]:
    """A name per supporting unit, numbered when two have the same."""
    out, seen = [], {}
    for s in supports:
        seen[s.unit.name] = seen.get(s.unit.name, 0) + 1
        out.append(s.unit.name if seen[s.unit.name] == 1 else f"{s.unit.name} {seen[s.unit.name]}")
    return out


def lent_to(engine: "Engine", side: Side, cond: Conditions, own: BuiltSide) -> Lent:
    """The rules lent to `side` (whose own unit is `own`). A rule the unit already has, or that
    another supporting unit already lends, is not lent again (auras of one name do not stack)."""
    out = Lent()
    have = {x.name for x in catalog.rules_in_play(own)}
    for sup, label in zip(side.support, labels(side.support)):
        sup_side = Side(side.view, sup.unit, list(side.detachments),
                        selections={**side.selections, **sup.selections})
        built = engine.build(sup_side, {**cond.selections, **sup_side.selections})
        for rule in own_rules(built):
            if (sup.rules is not None and rule.name not in sup.rules) or rule.name in have:
                continue
            copy = lend(rule, label, sup.distance)
            if copy is None:
                continue
            have.add(rule.name)
            out.rules.append(copy)
            if rule.name in sup.activated or copy.name in side.activated or rule.name in cond.activated:
                out.activated.add(copy.name)
            for picked in (sup.selections.get(rule.name), side.selections.get(copy.name)):
                if picked is not None:
                    out.selections[copy.name] = picked
                    break
    for text in side.extra_effects:
        try:
            out.rules.append(Rule(name=f"Extra: {text}", encoding=text, effects=dsl.parse(text)))
        except Exception as e:
            raise ApiError(f"extra effect {text!r}: {e}") from None
    return out


# --------------------------------------------------------------------------- what can support
def _could_hold(c: Condition | None, role: str, unit_kws, model_kws: list) -> bool:
    """Can a condition hold for the supported unit, as far as its keywords tell?"""
    if c is None:
        return True
    if isinstance(c, AllOf):
        return all(_could_hold(x, role, unit_kws, model_kws) for x in c.conditions)
    if isinstance(c, AnyOf):
        return any(_could_hold(x, role, unit_kws, model_kws) for x in c.conditions)
    if isinstance(c, Not):
        return True
    if isinstance(c, OwnerHas) or (isinstance(c, AttackerHas) and role == "attacker") or (
            isinstance(c, TargetHas) and role == "defender"):
        return matches(c.keywords, unit_kws)
    if isinstance(c, ModelHas):
        return any(matches(c.keywords, k) for k in model_kws)
    return True


@dataclass
class LentRule:
    name: str  # the rule's name on the supporting unit (Support.rules / .activated / .selections)
    scope: str  # "friendly" (helps the supported unit) | "enemy" (hinders its opponent) | both "friendly/enemy"
    range: int | None  # inches, when the rule gives one
    optional: bool  # to put in Support.activated
    choices: list[str] = field(default_factory=list)  # option labels, for Support.selections
    flags: list[str] = field(default_factory=list)  # board states it tests (to set in Conditions.flags)


@dataclass
class SupportOption:
    unit: int  # index in the army list
    name: str
    rules: list[LentRule] = field(default_factory=list)


def support_options(engine: "Engine", army: ArmyList, unit: int, role: str = "attacker",
                    phase: str = "shooting") -> list[SupportOption]:
    """The list's other units whose rules can change this unit's attacks (role "attacker") or
    the attacks against it (role "defender") in the phase, with the rules concerned."""
    if role not in catalog.ROLES:
        raise ApiError(f"role must be one of {catalog.ROLES}")
    own = engine.build(army.side(unit, support=[]), army.selections)
    target, model_kws = own.unit, [m.keywords for m in own.unit.models]
    have = {x.name for x in catalog.rules_in_play(own)}
    out = []
    for j, spec in enumerate(army.units):
        if j == unit:
            continue
        try:
            built = engine.build(army.side(j, support=[]), army.selections)
        except (ApiError, ValueError):
            continue
        found = []
        for rule in own_rules(built):
            if rule.name in have:
                continue
            useful = [e for e in rule.effects if e.applies_to in SCOPES and catalog.relevant(e, role)
                      and (e.applies_to == "enemy" or _could_hold(e.condition, role, target.keywords, model_kws))
                      and not _phase_excluded(e, phase)]
            if not useful:
                continue
            flags = sorted({c.name for e in useful for c in catalog.walk(e.condition)
                            if isinstance(c, Flag) and not catalog.DERIVED.search(c.name)})
            choices = sorted({e.select[7:] for e in useful if (e.select or "").startswith("option:")})
            scope = "/".join(sorted({e.applies_to for e in useful}, key=SCOPES.index))
            found.append(LentRule(rule.name, scope, aura_range(rule), rule.optional, choices, flags))
        if found:
            out.append(SupportOption(j, spec.name, found))
    return out


def _phase_excluded(e, phase: str) -> bool:
    """An effect limited to the other phase's weapons (melee in shooting, ranged in the fight)."""
    return (e.weapons == "melee" and phase == "shooting") or (e.weapons == "ranged" and phase == "fight")

"""Declarative conditions ("if this unit made a charge move this turn", "against VEHICLE"...).

Conditions are small expression trees evaluated against an :class:`AttackContext`. Anything
that depends on the board state (distances, terrain, movement) is *not* computed by UWUr:
it is supplied by the caller as a **flag** (a plain string). This keeps the representation
calculator-friendly: a mathhammer UI just exposes the flags as checkboxes.

Standard flags (see docs/data-model.md for the full list):
    attacker.charged               unit made a charge move this turn
    attacker.advanced              unit made an advance move this turn
    attacker.remained_stationary   unit did not move this turn
    attacker.moved_over_3in        a model in the unit moved more than 3" this turn
    attacker.set_up_this_turn      unit was set up on the battlefield this turn
    attacker.engaged               unit is engaged with the target: close-quarters shooting (10.06)
    attacker.engaged_elsewhere     unit is engaged with other enemy units, shooting the target
                                   (close-quarters shooting: MONSTER/VEHICLE models only, -1 to hit)
    target.engaged                 target is engaged with other units (17.03: only a MONSTER/VEHICLE
                                   can then be shot, at -1 to hit)
    attacker.on_objective          unit is within range of an objective
    attacker.plunging_fire         Plunging Fire (22.05) applies
    target.within_half_range       target within half range (Rapid Fire / Melta)
    target.in_cover                target has the benefit of cover from terrain (13.08)
    target.on_objective            target within range of an objective
    target.visible_to_friendly     target visible to a friendly unit (Indirect Fire)
    shooting.snap                  attacks are snap shooting (Fire Overwatch)
    shooting.indirect              unit uses indirect shooting (10.07)
Faction / state flags are namespaced freely, e.g. ``attacker.doctrine.assault``,
``attacker.riled_up``, ``target.battle_shocked``.
"""
from dataclasses import dataclass, field

from .keywords import matches
from .schema import register


@dataclass
class AttackContext:
    phase: str  # "shooting" | "fight"
    weapon_type: str  # "ranged" | "melee"
    attacker_keywords: frozenset[str] = frozenset()
    target_keywords: frozenset[str] = frozenset()
    flags: frozenset[str] = frozenset()
    # the attacking model (offense), or the defending model when computing its own stats
    model_keywords: frozenset[str] = frozenset()
    weapon_name: str = ""
    weapon_abilities: frozenset[str] = frozenset()  # printed weapon ability names, lower case
    # numbers rules can test: attacker_models, target_models, target_t, target_max_t, plus any
    # value supplied in Situation.stats (e.g. attacker_embarked)
    stats: dict = field(default_factory=dict)
    # keywords of the unit whose effects are being gathered (the unit a `self` effect applies to);
    # None -> the attacker (offensive questions)
    owner_keywords: frozenset[str] | None = None


class Condition:
    def holds(self, ctx: AttackContext) -> bool:  # pragma: no cover - interface
        raise NotImplementedError


@register
@dataclass
class Flag(Condition):
    name: str

    def holds(self, ctx):
        return self.name in ctx.flags


@register
@dataclass
class TargetHas(Condition):
    keywords: str  # keyword expression, e.g. "MONSTER/VEHICLE" or "non-CHARACTER"

    def holds(self, ctx):
        return matches(self.keywords, ctx.target_keywords)


@register
@dataclass
class AttackerHas(Condition):
    keywords: str

    def holds(self, ctx):
        return matches(self.keywords, ctx.attacker_keywords)


@register
@dataclass
class OwnerHas(Condition):
    """The unit affected by a `self` effect has the keyword(s) (same data as AttackerHas
    when evaluated for an attack)."""

    keywords: str

    def holds(self, ctx):
        owner = ctx.owner_keywords if ctx.owner_keywords is not None else ctx.attacker_keywords
        return matches(self.keywords, owner)


@register
@dataclass
class ModelHas(Condition):
    """The attacking model itself has the keywords (e.g. 'one CHARACTER model in your unit')."""

    keywords: str

    def holds(self, ctx):
        return matches(self.keywords, ctx.model_keywords)


@register
@dataclass
class WeaponIs(Condition):
    """'Thunder Hammer weapons': the weapon's name contains this text (case-insensitive)."""

    name: str

    def holds(self, ctx):
        return self.name.lower() in ctx.weapon_name.lower()


@register
@dataclass
class WeaponHas(Condition):
    """'[PSYCHIC] attacks': the weapon's own profile has this ability (e.g. 'psychic', 'blast')."""

    ability: str

    def holds(self, ctx):
        return self.ability.lower().replace("_", " ") in ctx.weapon_abilities


@register
@dataclass
class Stat(Condition):
    """Compare a number from the context: 'stat:attacker_models>=11', 'stat:target_max_t<7'."""

    name: str
    op: str
    value: int

    def holds(self, ctx):
        v = ctx.stats.get(self.name)
        if v is None:
            return False
        return {"<": v < self.value, "<=": v <= self.value, ">": v > self.value,
                ">=": v >= self.value, "=": v == self.value, "==": v == self.value}[self.op]


@register
@dataclass
class InPhase(Condition):
    phase: str

    def holds(self, ctx):
        return ctx.phase == self.phase


@register
@dataclass
class AllOf(Condition):
    conditions: list[Condition] = field(default_factory=list)

    def holds(self, ctx):
        return all(c.holds(ctx) for c in self.conditions)


@register
@dataclass
class AnyOf(Condition):
    conditions: list[Condition] = field(default_factory=list)

    def holds(self, ctx):
        return any(c.holds(ctx) for c in self.conditions)


@register
@dataclass
class Not(Condition):
    condition: Condition

    def holds(self, ctx):
        return not self.condition.holds(ctx)

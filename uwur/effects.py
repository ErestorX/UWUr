"""Effects: the machine-readable part of a rule.

A rule (datasheet ability, enhancement, stratagem, detachment rule, army rule...) is encoded
as one or more :class:`Effect`. An effect says *which attacks* it touches (side, weapon
type, condition, bearer-only) and *what* it changes (a list of modifiers).

    "Each time this model makes a melee attack, if it charged, +1 to wound"
        -> Effect(side="offense", weapons="melee",
                  condition=Flag("attacker.charged"),
                  modifiers=[RollModifier("wound", +1)])

    "Attacks that target your unit have -1 AP" (Armour of Contempt)
        -> Effect(side="defense", modifiers=[Characteristic("AP", "worsen", 1)])
"""
from dataclasses import dataclass, field

from .abilities import CoreAbility, WeaponAbility
from .conditions import Condition
from .dice import Dice
from .schema import register


class Modifier:
    pass


@register
@dataclass
class Characteristic(Modifier):
    """Change a characteristic.

    op:
      improve / worsen  -- direction-aware (02.02.06): improving BS 3+ by 1 gives 2+, improving
                           AP -1 by 1 gives -2, improving S 4 by 1 gives 5.
      add               -- raw arithmetic (+1 A, -1 D...). Prefer improve/worsen when the text
                           says improve/worsen.
      set               -- replace the value ("This model has a 2+ Sv").
      best              -- set, unless the current value is already better ("has a 5+ InSv").
      multiply          -- multiply by `value` ("double the A characteristic").
      divide / halve    -- divide by `value` / by 2.

    Order of application (11th ed., docs/core-rules-11e.md): set (stop if 0 or '-'), multiply,
    addition, division, subtraction, then round fractions up, then bound (02.02.06).
    """

    stat: str
    op: str
    value: int | Dice = 1


@register
@dataclass
class RollModifier(Modifier):
    """'+1 to hit rolls', '-1 to wound rolls' ... (applied to the dice result)."""

    roll: str
    value: int


@register
@dataclass
class Reroll(Modifier):
    """Re-roll permission. which: 'ones' | 'failed' | 'all' (you *may* re-roll any result;
    the engine picks the best use)."""

    roll: str
    which: str = "all"


@register
@dataclass
class CriticalOn(Modifier):
    """Unmodified `roll` of `threshold`+ is a critical hit/wound (e.g. 'critical hit on 5+')."""

    roll: str
    threshold: int


@register
@dataclass
class GrantWeaponAbility(Modifier):
    """'Your unit's melee attacks have [LANCE]'."""

    ability: WeaponAbility


@register
@dataclass
class GrantCoreAbility(Modifier):
    """'This model has Feel No Pain 5+'."""

    ability: CoreAbility


@register
@dataclass
class IgnoreModifiers(Modifier):
    """'You can ignore any or all modifiers to ...' -- the engine ignores the detrimental ones.

    target: 'hit' | 'wound' | 'skill' (BS/WS characteristic) | 'ap' (Armour Penetration) |
    'characteristics' | 'all'."""

    target: str


@register
@dataclass
class BenefitOfCover(Modifier):
    """The target has the benefit of cover against this attack (13.08): worsen BS by 1."""


@register
@dataclass
class GrantKeyword(Modifier):
    """'Your unit has MOBILE'."""

    keyword: str


@register
@dataclass
class RemoveKeyword(Modifier):
    """'This model does not have INFANTRY'."""

    keyword: str


@register
@dataclass
class SetFlag(Modifier):
    """A permanent state: 'This unit is riled up', 'the assault doctrine is active for this
    unit'. Turns into the derived flag attacker.<name> / target.<name>."""

    name: str


@register
@dataclass
class BoostWeaponAbility(Modifier):
    """'[RAPID FIRE 1]. Or: if it already has [RAPID FIRE], +1 to its value': grant the
    ability, or add its value to the existing instance."""

    ability: WeaponAbility


@register
@dataclass
class RemoveWeaponAbility(Modifier):
    """'Do not have [HEAVY]'."""

    ability: WeaponAbility


@register
@dataclass
class Tweak(Modifier):
    """A named engine behaviour switch for one-off rules (see docs/data-model.md):
    rapid_fire_any_range, ..."""

    name: str
    value: int | None = None


@register
@dataclass
class OnCritical(Modifier):
    """Modifiers that only apply to attacks that scored a critical hit / critical wound
    (05.03.02 attack pools), e.g. 'each critical wound has +1 D'. Supported inner modifiers:
    Characteristic on AP and D."""

    roll: str  # "hit" | "wound"
    modifiers: list[Modifier] = field(default_factory=list)


# Kinds of Action (effects outside the attack sequence) and the parameters they take. The values are
# free tokens (a Dice "D3+3", a number, a roll "4+", a word); `_` stands for a space, `+` joins several
# values (through=models+terrain).
ACTIONS = {
    "move": "type=normal|advance|fall_back|pile_in|consolidate|surge|ingress|reposition|redeploy|any, "
            "dist=<inches or dice>, "
            "toward=enemy|objective|any, through=models|terrain, auto (no roll), embarked",
    "charge": "after=advance|fall_back|disembark|arrive|shoot, dist=<inches>, auto (succeeds), declare (can declare one)",
    "reserves": "action=place|arrive|deep_strike, where=strategic|board_edge|anywhere, dist=<inches from enemy>, turn=<n>",
    "transport": "action=embark|disembark, after=move|advance|charge|shoot, dist=<inches>",
    "shoot": "when=now|again|overwatch|on_death|after_advance|after_fall_back|after_charge, snap, target=<keywords>",
    "fight": "when=now|first|last|again|on_death, pile_in, consolidate",
    "mortal_wounds": "dice=<dice or n>, roll=<n+>, per=die|model|unit|wound, max=<n>, to=enemy|self|each, "
                     "within=<inches>, on=<roll name>",
    "heal": "wounds=<dice or n>, models=<n> (destroyed models returned), full (all lost wounds)",
    "battle_shock": "test, pass, fail, mod=<n>, reroll, ignore",
    "objective": "control, sticky, secure, corrupt, contest, oc=<n>, within=<inches>",
    "cp": "gain=<n>, refund, cost=<n> (to another stratagem: name=<name>)",
    "visibility": "not_targetable, only_within=<inches>, lone_operative, stealth, hidden",
    "cannot": "what=shoot|charge|fight|move|advance|fall_back|be_targeted|overwatch|heroic_intervention|stratagems|"
              "battle_shock|embark|disembark|reserves|..., who=enemy|self",
    "deploy": "scouts=<inches>, infiltrate, redeploy, set_up=<where>",
    "roll": "name=<the roll: advance, charge, battle_shock, hazard, d6...>, reroll, mod=<n>, set=<n>",
    "rule": "name=<a rule or ability the unit gains or uses outside attacks: Deep Strike, Lone Operative...>",
    "other": "what=<a short description of what the engine has no kind for>",
}


@register
@dataclass
class Action(Modifier):
    """An effect outside the attack sequence that the engine does not compute (yet): a move, reserves,
    mortal wounds outside attacks, healing, Battle-shock, objective control... Encoded so that its
    timing, conditions and targets are data (`act <kind> key=value ...`); kinds in ACTIONS. (The
    kind is `action`: "kind" is the schema's type tag.)"""

    action: str
    params: dict[str, str] = field(default_factory=dict)


@register
@dataclass
class Effect:
    # "offense": attacks made by the affected unit | "defense": attacks targeting it |
    # "self": static properties of the affected unit (OC, M, charge rolls, Deep Strike...)
    side: str
    modifiers: list[Modifier] = field(default_factory=list)
    condition: Condition | None = None
    weapons: str = "any"  # "any" | "ranged" | "melee"
    bearer_only: bool = False  # "this model ..." rather than "this unit ..."
    # "select one weapon / one model": applies only to the weapon or model the player picked,
    # given as Situation.selections[<rule name>].
    select: str | None = None  # None | "weapon" | "model" | "option:<label>"
    # Who is affected: the rule's owner unit, other friendly units (auras, army-wide rules),
    # or enemy units ("that enemy unit's attacks have -1 to hit").
    applies_to: str = "owner"  # "owner" | "friendly" | "enemy"

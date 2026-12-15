"""Runtime (in-battle) units built from datasheets: concrete models with wargear, wounds
lost, enhancements, and attached units (19)."""
import copy
from dataclasses import dataclass, field

from .abilities import CoreAbility
from .keywords import keyword_set
from .model import Datasheet, Enhancement, ModelProfile, Rule, Weapon


def model_type(name: str) -> str:
    """A model's type from its name: models of a type are numbered ("Intercessor#3" -> "Intercessor")."""
    return name.split("#")[0]


@dataclass
class ModelInstance:
    """One model of a unit on the battlefield: its profile, weapons, carried rules and wounds."""
    name: str
    profile: ModelProfile
    weapons: list[Weapon]
    keywords: frozenset[str]
    component: str  # datasheet name of the unit this model came from (leader vs bodyguard)
    core_abilities: list[CoreAbility] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)  # bearer-only: enhancements, wargear
    wounds_lost: int = 0
    destroyed: bool = False  # removed earlier in the battle (UnitState.lost)
    bonus_wounds: int = 0  # W modifiers from rules (e.g. Relic Shield +1 W), set by the engine
    # Modified characteristics outside any attack (Storm Shield +1 W, 'this model has +1 T'),
    # set by the engine (resolve.apply_static_characteristics); only changed ones are listed.
    stats: dict[str, int | None] = field(default_factory=dict)

    def stat(self, name: str) -> int | None:
        """Current value of a profile characteristic (M, T, Sv, InSv, W, Ld, OC)."""
        return self.stats.get(name, getattr(self.profile, name))

    @property
    def type(self) -> str:
        return model_type(self.name)

    @property
    def is_character(self) -> bool:
        return "CHARACTER" in self.keywords

    @property
    def wounds_left(self) -> int:
        return 0 if self.destroyed else self.profile.W + self.bonus_wounds - self.wounds_lost

    def weapon(self, name: str) -> Weapon:
        for w in self.weapons:
            if w.name == name:
                return w
        raise KeyError(f"{self.name} has no weapon {name!r}")


@dataclass
class UnitRule:
    """A rule applying to a unit, remembering which component unit it came from (19.04)."""

    rule: Rule
    source: str | None = None  # component name; None = army/detachment rule or stratagem


@dataclass
class Unit:
    """A unit on the battlefield, attached units included: its models and the rules it has."""
    name: str
    models: list[ModelInstance]
    rules: list[UnitRule] = field(default_factory=list)
    core_abilities: dict[str, list[CoreAbility]] = field(default_factory=dict)  # per component
    bodyguard: str | None = None  # component name of the bodyguard unit, if attached

    @property
    def keywords(self) -> frozenset[str]:
        # An attached unit has the keywords of all its (living) models (19.03 + FAQ).
        out: set[str] = set()
        for m in self.alive:
            out |= m.keywords
        return frozenset(out)

    @property
    def alive(self) -> list[ModelInstance]:
        return [m for m in self.models if m.wounds_left > 0]

    def component_alive(self, component: str | None) -> bool:
        return component is None or any(m.component == component for m in self.alive)

    def toughness(self) -> int:
        """19.02: highest T among bodyguard models, else among leader/support models."""
        alive = self.alive
        guards = [m for m in alive if self.bodyguard and m.component == self.bodyguard]
        return max(m.stat("T") for m in (guards or alive or self.models))

    # 01.02.01 starting strength / half-strength (starting strength = models built)
    def strength_state(self) -> set[str]:
        alive, total = len(self.alive), len(self.models)
        if total == 1:
            m = self.models[0]
            w, left = m.profile.W + m.bonus_wounds, m.wounds_left
            below, half, below_half = left < w, left * 2 == w, left * 2 < w
        else:
            below, half, below_half = alive < total, alive * 2 == total, alive * 2 < total
        out = set()
        if below:
            out.add("below_starting_strength")
        if half or below_half:
            out.add("at_or_below_half_strength")
        if below_half:
            out.add("below_half_strength")
        # 19: attached while the bodyguard and a leader/support model are both left
        if self.bodyguard is not None and self.component_alive(self.bodyguard) and any(
                m.component != self.bodyguard for m in self.alive):
            out.add("attached")
        if any(m.is_character for m in self.alive):
            out.add("has_character")
        return out

    def unit_core_abilities(self, model: ModelInstance) -> list[CoreAbility]:
        return [*self.core_abilities.get(model.component, []), *model.core_abilities]

    def model(self, name: str) -> ModelInstance:
        return next(m for m in self.models if m.name == name)

    def give(self, enhancement: Enhancement, model_name: str | None = None) -> "Unit":
        """Give an enhancement to a model (or, for an UPGRADE, to the unit)."""
        if enhancement.upgrade or model_name is None:
            self.rules.append(UnitRule(enhancement, None))
        else:
            model = self.model(model_name)
            model.rules.append(enhancement)
            model.weapons.extend(enhancement.weapons)
        return self

    def add_rules(self, *rules: Rule) -> "Unit":
        self.rules.extend(UnitRule(r, None) for r in rules)
        return self

    def reset(self) -> None:
        for m in self.models:
            m.wounds_lost = 0
            m.bonus_wounds = m.stat("W") - m.profile.W


def build_unit(ds: Datasheet, counts: dict[str, int] | None = None,
               wargear: dict[str, list[str]] | None = None,
               army_rules: list[Rule] = (), keyword_choice: str | None = None, bounded: bool = True) -> Unit:
    """Instantiate a unit from a datasheet.

    counts:  model type name -> number of models (defaults to composition minimum)
    wargear: model type name -> weapon / wargear names, replacing that model type's default
             wargear. Names matching a wargear ability (e.g. "Relic Shield") give that rule.
             Use "<Model name>#<i>" keys to equip only the i-th model of a type.
    army_rules: Faction rules, included when named in ds.army_rules.
    keyword_choice: one of ds.keyword_choices (default: the one whose wargear is already given,
             else the first); every model gets that keyword and its additional wargear.
    bounded: check the counts against the composition (not for the halves of a split unit).
    """
    counts = counts or {}
    wargear = wargear or {}
    chosen, extra_gear = None, []
    if ds.keyword_choices:
        given = {w for names in wargear.values() for w in names}
        chosen = keyword_choice if keyword_choice in ds.keyword_choices else next(
            (k for k, g in ds.keyword_choices.items() if given & set(g)), next(iter(ds.keyword_choices)))
        extra_gear = ds.keyword_choices[chosen]
    models: list[ModelInstance] = []
    bounds = ds.count_bounds(counts)
    for line in ds.composition:
        mt = ds.model_type(line.model)
        n = counts.get(line.model, line.min)
        lo, hi = bounds[line.model]
        if bounded and not lo <= n <= hi:
            raise ValueError(f"{ds.name}: {n} x {line.model} outside {lo}-{hi}")
        for i in range(n):
            names = wargear.get(f"{line.model}#{i}", wargear.get(line.model, line.wargear))
            names = list(names) + [w for w in extra_gear if w not in names]
            gear_rules = {r.name: r for r in ds.wargear_abilities}
            # default wargear can name a datasheet ability the unit already has (Drakolithe tokens)
            abilities = {r.name for r in ds.abilities}
            models.append(ModelInstance(
                name=f"{line.model}#{i}" if n > 1 else line.model,
                profile=copy.copy(mt.profile),
                weapons=[ds.weapon(w) for w in names if w not in gear_rules and w not in abilities],
                rules=[gear_rules[w] for w in names if w in gear_rules],
                keywords=ds.all_keywords(mt) | keyword_set([chosen] if chosen else []),
                component=ds.name,
            ))
    rules = [UnitRule(r, ds.name) for r in ds.abilities]
    # Army rules named on the datasheet, plus army-wide rules (all effects `friendly`).
    rules += [UnitRule(r, None) for r in army_rules if r.name in ds.army_rules or (
        r.effects and all(e.applies_to == "friendly" for e in r.effects))]
    unit = Unit(name=ds.name, models=models, rules=rules,
                core_abilities={ds.name: list(ds.core_abilities)})
    return apply_static_keywords(unit)


def apply_static_keywords(unit: Unit, rules=()) -> Unit:
    """Apply unconditional / keyword-conditioned keyword grants and removals from the unit's
    `self` effects (and army-wide `friendly` rules), e.g. The Deathwing, Painboss mounted."""
    from .conditions import AttackContext
    from .effects import GrantKeyword, RemoveKeyword
    sources = [ur.rule for ur in unit.rules] + list(rules)
    for _ in range(2):  # a granted keyword can enable another grant
        kws = unit.keywords
        ctx = AttackContext(phase="", weapon_type="", attacker_keywords=kws, target_keywords=kws)
        for rule in sources:
            if rule.optional:
                continue
            for e in rule.effects:
                if e.side != "self" or e.applies_to == "enemy" or e.select:
                    continue
                if e.condition is not None:
                    try:
                        if not e.condition.holds(ctx):
                            continue
                    except Exception:
                        continue
                for mod in e.modifiers:
                    for m in unit.models:
                        if isinstance(mod, GrantKeyword):
                            m.keywords = m.keywords | {mod.keyword.upper()}
                        elif isinstance(mod, RemoveKeyword):
                            m.keywords = m.keywords - {mod.keyword.upper()}
    return unit


def attach(leader: Unit, bodyguard: Unit) -> Unit:
    """Form an attached unit (19.01). The bodyguard's datasheet determines T (19.02)."""
    return attach_all(bodyguard, [leader])


def attach_all(bodyguard: Unit, others: list[Unit]) -> Unit:
    """Attached unit made of a bodyguard and any number of leader/support units (19.01:
    normally one leader and one support)."""
    rules = list(bodyguard.rules)
    core = dict(bodyguard.core_abilities)
    models = list(bodyguard.models)
    for o in others:
        rules += [r for r in o.rules if r not in rules]
        core.update(o.core_abilities)
        models += o.models
    # Every model keeps a name of its own (allocation, Precision and per-model stats name it): a
    # model type whose names repeat (two Lieutenants attached together) is numbered across the unit.
    names: dict[str, list[str]] = {}
    for m in models:
        names.setdefault(m.type, []).append(m.name)
    for kind, found in names.items():
        if len(set(found)) < len(found):
            for i, m in enumerate(m for m in models if m.type == kind):
                m.name = f"{kind}#{i}"
    return Unit(
        name=" + ".join([o.name for o in others] + [bodyguard.name]),
        models=models, rules=rules, core_abilities=core, bodyguard=bodyguard.name,
    )


__all__ = ["ModelInstance", "Unit", "UnitRule", "attach", "build_unit", "keyword_set", "model_type"]

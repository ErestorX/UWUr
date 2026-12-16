"""Turn (attacker, weapon, target, situation, rules in play) into a fully resolved attack
profile: every modifier applied, every ability turned into a number or a switch.

The analytic and Monte-Carlo engines only consume these resolved profiles, so all rules
interpretation lives here.

Two halves:
  * resolve_attack()  -- the attacker's side + defensive effects on hit/wound rolls
  * defender_stats()  -- per target model: Sv/InSv/W/FNP and defensive modifiers to the
                         attack's AP and D (they can differ per model, e.g. an enhancement
                         that reduces damage allocated to its bearer).
AP and damage are combined per allocation group by ResolvedAttack.ap() / .damage().
"""
import dataclasses
import math
import re
from dataclasses import dataclass, field

from .. import abilities as ab
from ..army import ModelInstance, Unit
from ..conditions import AttackContext
from ..dice import Dice
from ..effects import (BenefitOfCover, BoostWeaponAbility, Characteristic, CriticalOn, Effect,
                       GrantCoreAbility, GrantWeaponAbility, IgnoreModifiers, OnCritical,
                       RemoveWeaponAbility, Reroll, RollModifier, SetFlag, Tweak)
from ..keywords import matches
from ..model import Rule, WeaponProfile

LOWER_IS_BETTER = {"BS", "WS", "skill", "Sv", "InSv", "Ld"}
# 02.02.06 "After all modifiers have been applied" bounds: (min, max), None = unbounded.
BOUNDS = {"M": (1, None), "T": (1, None), "Sv": (2, None), "InSv": (2, None), "Ld": (5, 8),
          "OC": (0, None), "range": (1, None), "A": (1, None), "skill": (2, 6), "BS": (2, 6),
          "WS": (2, 6), "S": (1, None), "AP": (None, 0), "D": (1, None)}


@dataclass
class RulesConfig:
    """Engine knobs."""

    roll_mod_cap: int | None = 1  # Q1: max net +/- on hit/wound/save rolls
    fish_for_crits: bool = False  # with full re-rolls, also re-roll non-critical successes
    use_lethal_hits: bool = True  # Lethal Hits is optional (24.23 designer's note)
    torrent_ignores_snap: bool = True  # Q6


@dataclass
class Situation:
    """Everything about the board state and player choices that rules can depend on."""

    phase: str = "shooting"
    flags: set[str] = field(default_factory=set)
    distance: float | None = None  # inches between the units: derives target.within_<X>in flags
    attacker_rules: list[Rule] = field(default_factory=list)  # stratagems etc. on the attacker
    defender_rules: list[Rule] = field(default_factory=list)  # stratagems etc. on the target
    activated: set[str] = field(default_factory=set)  # names of optional rules being used
    # rule name -> weapon/model/option picked (Q9); a list for rules allowing several picks
    selections: dict[str, str | list[str]] = field(default_factory=dict)
    # The same per side ("attacker" / "defender"), for the rules that side owns: they replace the
    # shared values, so both sides can pick differently in the same rule (Voice of Command: Take
    # Aim for the attacker, Take Cover for the defender).
    side_selections: dict[str, dict[str, str | list[str]]] = field(default_factory=dict)
    side_activated: dict[str, set[str]] = field(default_factory=dict)
    # Defender's preferred allocation order (Q5), as model types ("Intercessor") or model names
    # ("Intercessor#3"): bodyguard groups in this order (groups not listed follow, worst save
    # first), then CHARACTER models in this order; a model named comes first within its group, but
    # wounded models still come first (05.03).
    allocation: list[str] = field(default_factory=list)
    # The CHARACTER model (name or type) that [PRECISION] attacks are allocated to first (24.28:
    # the attacker's pick, e.g. the target of an Epic Challenge); default: the first character.
    precision_target: str | None = None
    # Order in which the attack pools are resolved, as AttackPool.id ("<component>/<profile>");
    # pools not listed follow in weapon order. Only the simulation depends on it.
    pool_order: list[str] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)  # extra numbers for stat: conditions
    config: RulesConfig = field(default_factory=RulesConfig)

    def picked(self, rule_name: str, owner: str | None = None):
        """The choice made in a rule owned by `owner` ("attacker" / "defender", None = unknown)."""
        own = self.side_selections.get(owner) or {}
        return own[rule_name] if rule_name in own else self.selections.get(rule_name)

    def is_activated(self, rule_name: str, owner: str | None = None) -> bool:
        return rule_name in self.activated or rule_name in self.side_activated.get(owner, ())


# --------------------------------------------------------------------------- modifier pipeline
UNSET = type("Unset", (), {"__repr__": lambda self: "UNSET"})()


@dataclass(frozen=True)
class Ops:
    """A characteristic change, normalised to the 11th-ed order of operations (Q3)."""

    set: object = UNSET  # replacement value (int, Dice or None for '-'), applied first
    mult: float = 1
    add: int = 0
    div: float = 1
    sub: int = 0

    def apply(self, value):
        """Apply to a number (a rolled value for random characteristics). Rounds up."""
        v = ((value * self.mult) + self.add) / self.div - self.sub
        return math.ceil(v - 1e-9)

    def __add__(self, other: "Ops") -> "Ops":
        return Ops(set=other.set if other.set is not UNSET else self.set, mult=self.mult * other.mult,
                   add=self.add + other.add, div=self.div * other.div, sub=self.sub + other.sub)


def _signed(stat: str, m: Characteristic) -> int:
    """improve/worsen/add as a signed change of the printed number."""
    v = int(m.value)
    if m.op == "add":
        return v
    if stat in LOWER_IS_BETTER or stat == "AP":
        return -v if m.op == "improve" else v
    return v if m.op == "improve" else -v


def _detrimental(stat: str, delta: float) -> bool:
    """A change that is bad for the owner of the characteristic (for 'ignore modifiers')."""
    return delta > 0 if (stat in LOWER_IS_BETTER or stat == "AP") else delta < 0


def ops_for(stat: str, mods: list[Characteristic], current=None, ignore_detrimental=False) -> Ops:
    set_v = UNSET
    mult, add, div, sub = 1.0, 0, 1.0, 0
    for m in mods:
        if m.op == "set":
            set_v = m.value
        elif m.op == "best":
            base = set_v if set_v is not UNSET else current
            if base is None:
                set_v = m.value
            else:
                better = min(base, m.value) if stat in LOWER_IS_BETTER else max(base, m.value)
                set_v = better
        elif m.op == "multiply":
            if not (ignore_detrimental and _detrimental(stat, m.value - 1)):
                mult *= m.value
        elif m.op in ("halve", "divide"):
            d = 2 if m.op == "halve" else m.value
            if not (ignore_detrimental and _detrimental(stat, -1)):
                div *= d
        else:
            delta = _signed(stat, m)
            if ignore_detrimental and _detrimental(stat, delta):
                continue
            if delta >= 0:
                add += delta
            else:
                sub -= delta
    return Ops(set_v, mult, add, div, sub)


def bound(stat: str, value):
    lo, hi = BOUNDS.get(stat, (None, None))
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


def apply_characteristic(stat: str, value, mods: list[Characteristic], ignore_detrimental=False):
    """Apply modifiers to a fixed characteristic: set, x, +, /, -, round up, then bound."""
    if value is None:
        # '-' can never be modified; but a model *without* an InSv can be given one.
        if stat != "InSv" or not any(m.op in ("set", "best") for m in mods):
            return None
    ops = ops_for(stat, mods, value, ignore_detrimental)
    if ops.set is not UNSET:
        value = ops.set
        if value is None or value == 0:
            return value  # set to 0 or '-': stop processing further modifiers
    if value is None:
        return None
    return bound(stat, ops.apply(value))


@dataclass(frozen=True)
class DamageSpec:
    """Damage characteristic: dice + modifier pipeline applied to each rolled value."""

    dice: Dice
    ops: Ops = Ops()
    reroll: bool = False  # may re-roll the damage roll (re-rolled when below average)

    def value(self, rolled: int) -> int:
        return bound("D", self.ops.apply(rolled))

    def _base_dist(self) -> dict[int, float]:
        out: dict[int, float] = {}
        for v, p in self.dice.dist().items():
            dv = self.value(v)
            out[dv] = out.get(dv, 0.0) + p
        return out

    def _threshold(self, base: dict[int, float]) -> float:
        return sum(v * p for v, p in base.items())

    def roll(self, rng) -> int:
        v = self.value(self.dice.roll(rng))
        if self.reroll and self.dice.is_random and v < self._threshold(self._base_dist()):
            v = self.value(self.dice.roll(rng))
        return v

    def dist(self) -> dict[int, float]:
        base = self._base_dist()
        if not (self.reroll and self.dice.is_random):
            return base
        mean = self._threshold(base)
        out: dict[int, float] = {}
        for v, p in base.items():
            if v < mean:
                for v2, p2 in base.items():
                    out[v2] = out.get(v2, 0.0) + p * p2
            else:
                out[v] = out.get(v, 0.0) + p
        return out

    def mean(self) -> float:
        return sum(v * p for v, p in self.dist().items())

    def __str__(self) -> str:
        o = self.ops
        s = str(self.dice)
        if o.mult != 1:
            s = f"({s})x{o.mult:g}"
        if o.add:
            s += f"+{o.add}"
        if o.div != 1:
            s = f"({s})/{o.div:g}"
        if o.sub:
            s += f"-{o.sub}"
        return s


@dataclass
class DefenderStats:
    Sv: int | None
    InSv: int | None
    W: int
    fnp: int | None
    fnp_mortal: int | None = None  # FNP against mortal wounds (includes general FNP)
    ap_mods: list[Characteristic] = field(default_factory=list)  # defensive changes to the attack
    d_mods: list[Characteristic] = field(default_factory=list)
    save_mod: int = 0
    save_reroll: str | None = None


@dataclass
class ResolvedAttack:
    """One weapon profile of one model attacking the target, every rule applied: what the analytic
    and simulation engines consume (with the per-model DefenderStats for AP / D / saves)."""
    label: str
    model: ModelInstance
    weapon: WeaponProfile
    attacks: Dice  # attack dice per weapon (A + Blast/Rapid Fire/Cleave dice)
    skill: int | None
    auto_hit: bool
    S: int
    base_AP: int
    base_D: Dice
    ap_mods: list[Characteristic] = field(default_factory=list)  # offensive AP changes
    d_mods: list[Characteristic] = field(default_factory=list)  # offensive D changes (incl. Melta)
    crit_mods: dict[str, list[Characteristic]] = field(default_factory=dict)  # "hit"/"wound" -> AP/D
    ignore_ap: bool = False  # detrimental AP modifiers are ignored ("ignore ap")
    hit_mod: int = 0
    wound_mod: int = 0
    save_mod: int = 0  # offensive modifiers to the target's save rolls
    roll_mod_cap: int | None = 1
    hit_reroll: str | None = None
    wound_reroll: str | None = None
    crit_hit: int = 6
    crit_wound: int = 6
    lethal: bool = False
    sustained: Dice | None = None
    devastating: bool = False
    precision: bool = False
    snap: bool = False
    snap_hit_on: int = 6  # snap shooting hits on this unmodified result or more
    hit_fail_max: int = 1  # unmodified results <= this always fail (Indirect Fire: 3 or 5)
    hazardous: bool = False
    hazard_mod: int = 0
    damage_reroll: bool = False
    t_mods: list[Characteristic] = field(default_factory=list)  # target's T changes (unit-wide)
    applied: list[str] = field(default_factory=list)  # human-readable trace
    range: int | None = None  # ranged attacks: the weapon's Range after modifiers (None: melee)
    cannot_target: str | None = None  # why this attack cannot be made at the target (engaged units)
    close_quarters: bool = False  # a [CLOSE-QUARTERS] weapon (printed or granted): 24.07 weapon choice
    extra_attacks: bool = False  # an [EXTRA ATTACKS] weapon (24.11): used besides the one melee weapon chosen

    def _crit(self, stat: str, crit_hit: bool, crit_wound: bool) -> list[Characteristic]:
        out = []
        for roll, on in (("hit", crit_hit), ("wound", crit_wound)):
            if on:
                out += [m for m in self.crit_mods.get(roll, []) if m.stat == stat]
        return out

    def ap(self, d: DefenderStats, crit_hit: bool = False, crit_wound: bool = False) -> int:
        mods = self.ap_mods + self._crit("AP", crit_hit, crit_wound) + d.ap_mods
        return apply_characteristic("AP", self.base_AP, mods, ignore_detrimental=self.ignore_ap)

    def damage(self, d: DefenderStats, crit_hit: bool = False, crit_wound: bool = False) -> DamageSpec:
        mods = self.d_mods + self._crit("D", crit_hit, crit_wound) + d.d_mods
        ops = ops_for("D", mods)
        dice = Dice.parse(ops.set) if ops.set not in (UNSET, None) else self.base_D
        return DamageSpec(dice, Ops(UNSET, ops.mult, ops.add, ops.div, ops.sub), self.damage_reroll)

    def toughness(self, target: Unit) -> int:
        """Target T for this attack: 19.02 (bodyguard T) + unit-wide T modifiers."""
        return apply_characteristic("T", target.toughness(), self.t_mods)

    def total_save_mod(self, d: DefenderStats) -> int:
        return _cap(self.save_mod + d.save_mod, self.roll_mod_cap)

    @property
    def has_crit_variants(self) -> bool:
        return any(self.crit_mods.values())


def wound_target(S: int, T: int) -> int:
    """05.02 Strength vs Toughness table."""
    if S >= 2 * T:
        return 2
    if S > T:
        return 3
    if S == T:
        return 4
    if 2 * S <= T:
        return 6
    return 5


# --------------------------------------------------------------------------- effect gathering
OTHER = {"attacker": "defender", "defender": "attacker"}


def _rule_active(rule: Rule, sit: Situation, owner: str | None = None) -> bool:
    return not rule.optional or sit.is_activated(rule.name, owner)


def _effect_applies(rule: Rule, e: Effect, side: str, ctx: AttackContext, sit: Situation,
                    weapon: WeaponProfile | None, model: ModelInstance | None, owner: str | None = None) -> bool:
    if e.side not in (side if isinstance(side, tuple) else (side,)) or e.weapons not in ("any", ctx.weapon_type):
        return False
    if e.select and e.select.startswith("option:"):
        picked = sit.picked(rule.name, owner)
        picked = picked if isinstance(picked, (list, tuple, set)) else [picked]
        if e.select.split(":", 1)[1] not in picked:
            return False
    elif e.select:
        picked = sit.picked(rule.name, owner)
        if picked is None:
            return False
        if e.select == "weapon" and (weapon is None or picked not in (weapon.name, _weapon_root(weapon))):
            return False
        if e.select == "model" and (model is None or picked not in (model.name, model.type)):
            return False
    return e.condition is None or e.condition.holds(ctx)


def _weapon_root(w: WeaponProfile) -> str:
    for sep in (" - ", " – "):
        if sep in w.name:
            return w.name.split(sep)[0]
    return w.name


def gather(unit: Unit, model: ModelInstance | None, side, ctx: AttackContext,
           sit: Situation, extra: list[Rule], weapon: WeaponProfile | None = None,
           foreign: list[Rule] = (), owner: str | None = None) -> list[tuple[Rule, Effect]]:
    """Effects of `side` that apply to `unit`. With model=None, bearer-only effects are skipped
    (unit-wide question); otherwise they apply when `model` is their bearer.

    `foreign` are the opposing side's rules: only their enemy-scoped effects apply here, and
    the unit's own enemy-scoped effects never apply to itself. owner: "attacker" / "defender", the
    side `unit` is on (its choices and activations apply to its rules, the other side's to `foreign`)."""
    out = []
    # `owner:<KW>` conditions test the unit gathered for (the defender's own effects included)
    ctx = dataclasses.replace(ctx, owner_keywords=unit.keywords)
    sources = [(ur.rule, ur.source) for ur in unit.rules if unit.component_alive(ur.source)]
    sources += [(r, None) for r in extra]
    own = {id(r) for r in model.rules} if model is not None else set()
    if model is not None:
        sources += [(r, "__bearer__") for r in model.rules]
    # Rules carried by the unit's other models (enhancements, wargear): their unit-wide effects
    # ("the bearer's unit...") apply to every model; their bearer-only effects stay with the bearer.
    # A rule carried by several models (3 Storm Shields) counts once.
    carried: dict[int, Rule] = {}
    for m in unit.alive:
        if m is not model:
            for r in m.rules:
                if id(r) not in own:
                    carried.setdefault(id(r), r)
    sources += [(r, "__carried__") for r in carried.values()]
    for rule, source in sources:
        if not _rule_active(rule, sit, owner):
            continue
        for e in rule.effects:
            if e.applies_to == "enemy":
                continue
            if e.bearer_only and source != "__bearer__" and (
                    model is None or (source is not None and model.component != source)):
                continue
            if _effect_applies(rule, e, side, ctx, sit, weapon, model, owner):
                out.append((rule, e))
    other = OTHER.get(owner)
    for rule in foreign:
        if not _rule_active(rule, sit, other):
            continue
        for e in rule.effects:
            if e.applies_to == "enemy" and _effect_applies(rule, e, side, ctx, sit, weapon, model, other):
                out.append((rule, e))
    return out


def unit_rule_list(unit: Unit, sit_rules: list[Rule]) -> list[Rule]:
    rules = [ur.rule for ur in unit.rules if unit.component_alive(ur.source)]
    rules += [r for m in unit.alive for r in m.rules]
    return rules + list(sit_rules)


def state_flags(unit: Unit, prefix: str, sit: Situation, base: AttackContext,
                extra: list[Rule] = ()) -> set[str]:
    """Permanent states granted by `flag` modifiers in the unit's own rules and its side's
    situation rules (`extra`: detachment rules, stratagems). Repeated until stable, so a state can
    depend on another (Touch of the Arkifane: "if this unit makes a Dark Pact" -> both abilities)."""
    out: set[str] = set()
    owner = "attacker" if prefix == "attacker" else "defender"
    rules = [r for r in unit_rule_list(unit, extra) if _rule_active(r, sit, owner)]
    while True:
        ctx = AttackContext(phase=base.phase, weapon_type=base.weapon_type, attacker_keywords=unit.keywords,
                            target_keywords=unit.keywords, flags=base.flags | out, stats=base.stats)
        found = set(out)
        for rule in rules:
            for e in rule.effects:
                if e.applies_to == "enemy" or not _effect_applies(rule, e, "self", ctx, sit, None, None, owner):
                    continue
                found |= {f"{prefix}.{m.name}" for m in e.modifiers if isinstance(m, SetFlag)}
        if found == out:
            return out
        out = found


def _mods(effects, kind):
    for rule, e in effects:
        for m in e.modifiers:
            if isinstance(m, kind):
                yield rule, m


def _cap(value: int, cap: int | None) -> int:
    return value if cap is None else max(-cap, min(cap, value))


def _dedupe(abilities: list[ab.WeaponAbility]) -> list[ab.WeaponAbility]:
    """24.02: duplicated abilities are not cumulative -- keep the best instance."""
    best: dict[str, ab.WeaponAbility] = {}
    for a in abilities:
        cur = best.get(a.key)
        if cur is None:
            best[a.key] = a
        elif isinstance(a, ab.Anti):
            if a.threshold < cur.threshold:
                best[a.key] = a
        elif isinstance(a, ab.SustainedHits):
            if a.x.mean() > cur.x.mean():
                best[a.key] = a
        elif hasattr(a, "x") and _mean(a.x) > _mean(cur.x):
            best[a.key] = a
    return list(best.values())


def _mean(x) -> float:
    return x.mean() if isinstance(x, Dice) else x


def _reroll(effects, roll: str) -> str | None:
    order = {"one": 0, "ones": 1, "le2": 2, "failed": 3, "all": 4}
    best = None
    for _, m in _mods(effects, Reroll):
        if m.roll == roll and (best is None or order[m.which] > order[best]):
            best = m.which
    return best


ATTACK_STATS = {"A", "BS", "WS", "skill", "S", "AP", "D", "range"}
ATTACK_ROLLS = {"hit", "wound", "save", "damage", "hazard"}


def _affects_attack(e: Effect) -> bool:
    """For the 'applied rules' trace: does this effect change the attack being resolved?
    (`self` effects such as +1 OC or 2+ Sv are gathered with the attacker but do not.)"""
    if e.side != "self":
        return True
    for m in e.modifiers:
        if isinstance(m, Characteristic) and m.stat in ATTACK_STATS:
            return True
        if isinstance(m, (RollModifier, Reroll)) and m.roll in ATTACK_ROLLS:
            return True
        if isinstance(m, (GrantWeaponAbility, RemoveWeaponAbility, BoostWeaponAbility, CriticalOn,
                          IgnoreModifiers, OnCritical, Tweak)):
            return True
    return False


# --------------------------------------------------------------------------- resolution
def derived_flags(attacker: Unit, target: Unit) -> set[str]:
    """Flags computed from unit state (01.02.01 strength, attached units...)."""
    out = ({f"attacker.{f}" for f in attacker.strength_state()}
           | {f"target.{f}" for f in target.strength_state()})
    # "a unit with a T greater than this unit's T" (Allarus Custodians: Slayer of Tyrants)
    if target.toughness() > attacker.toughness():
        out.add("attack.target_t_gt_own_t")
    return out


DISTANCES = (1, 2, 3, 6, 8, 9, 12, 18, 24, 36, 48)


def situation_flags(sit: Situation, weapon: WeaponProfile | None) -> set[str]:
    """Flags derived from the situation: distance bands, half range, abilities being used."""
    out = set()
    if sit.distance is not None:
        out |= {f"target.within_{x}in" for x in DISTANCES if sit.distance <= x}
        if weapon is not None and weapon.range and sit.distance <= weapon.range / 2:
            out.add("target.within_half_range")
    if weapon is not None and (weapon.D == 1 or (getattr(weapon.D, "n", None) == 0 and weapon.D.plus == 1)):
        out.add("attack.d1")  # unmodified Damage characteristic of 1 (Rubricae Phalanx: All is Dust)
    from ..dsl import used_flag
    out |= {used_flag(n) for n in sit.activated.union(*sit.side_activated.values())}
    return out


def _ability_names(weapon: WeaponProfile) -> frozenset[str]:
    from ..dsl import ability_text
    out = set()
    for a in weapon.abilities:
        try:
            t = ability_text(a)
        except Exception:
            t = getattr(a, "text", type(a).__name__)
        t = t.split(":")[0].lower()
        out.add(re.sub(r"\s+\S*\d\S*$", "", t))  # "rapid fire 1" -> "rapid fire"
        out.add(t)
    return frozenset(out)


def context(attacker: Unit, target: Unit, weapon: WeaponProfile | None, sit: Situation,
            model: ModelInstance | None = None, extra: set[str] = frozenset()) -> AttackContext:
    """weapon=None: outside any attack (a model's own characteristics)."""
    alive_t = [m.stat("T") for m in target.alive] or [0]
    stats = {"attacker_models": len(attacker.alive), "target_models": len(target.alive),
             "target_t": target.toughness(), "target_max_t": max(alive_t), **sit.stats}
    ctx = AttackContext(
        model_keywords=model.keywords if model else frozenset(),
        phase=sit.phase,
        weapon_type="" if weapon is None else "melee" if weapon.is_melee else "ranged",
        attacker_keywords=attacker.keywords,
        target_keywords=target.keywords,
        flags=frozenset(set(sit.flags) | derived_flags(attacker, target) | situation_flags(sit, weapon)
                        | set(extra)),
        weapon_name=weapon.name if weapon else "",
        weapon_abilities=_ability_names(weapon) if weapon else frozenset(),
        stats=stats,
    )
    states = (state_flags(attacker, "attacker", sit, ctx, sit.attacker_rules)
              | state_flags(target, "target", sit, ctx, sit.defender_rules))
    if states:
        ctx.flags = ctx.flags | states
    return ctx


def strength_flags(S: int | None, T: int) -> set[str]:
    if S is None:
        return set()
    return {f for f, ok in (("attack.s_gt_t", S > T), ("attack.s_ge_t", S >= T),
                            ("attack.s_lt_t", S < T), ("attack.s_le_t", S <= T)) if ok}


def resolve_attack(attacker: Unit, model: ModelInstance, weapon: WeaponProfile, target: Unit,
                   sit: Situation) -> ResolvedAttack:
    """Gather the rules in play for this attack (the attacker's, the situation's, the target's
    defensive and enemy-scoped ones) and turn them into a ResolvedAttack."""
    cfg = sit.config
    ctx = context(attacker, target, weapon, sit, model)
    att_rules = unit_rule_list(attacker, sit.attacker_rules)
    def_rules = unit_rule_list(target, sit.defender_rules)
    off = gather(attacker, model, ("offense", "self"), ctx, sit, sit.attacker_rules, weapon, def_rules, "attacker")
    dfn = gather(target, None, "defense", ctx, sit, sit.defender_rules, weapon, att_rules, "defender")
    # Second pass with flags comparing the (modified) Strength to the target's Toughness.
    s_mods = [m for _, m in _mods(off + dfn, Characteristic) if m.stat == "S"]
    t_mods = target_t_mods(target, attacker, weapon, sit, ctx)
    T = apply_characteristic("T", target.toughness(), t_mods)
    ctx.stats["target_t"] = T
    ctx = context(attacker, target, weapon, sit, model,
                  strength_flags(apply_characteristic("S", weapon.S, s_mods), T))
    flags = ctx.flags
    off = gather(attacker, model, ("offense", "self"), ctx, sit, sit.attacker_rules, weapon, def_rules, "attacker")
    dfn = gather(target, None, "defense", ctx, sit, sit.defender_rules, weapon, att_rules, "defender")
    target_self = gather(target, None, ("self", "defense"), ctx, sit, sit.defender_rules, weapon, att_rules, "defender")
    applied = sorted({r.name for r, e in off + dfn if _affects_attack(e)})

    # Weapon abilities (base + granted), restricted by target keywords (24.01), deduped (24.02).
    granted = [m.ability for _, m in _mods(off, GrantWeaponAbility)]
    removed = {m.ability.key for _, m in _mods(off, RemoveWeaponAbility)}
    pool = [*weapon.abilities, *granted]  # boosts apply to printed or granted instances
    for _, m in _mods(off, BoostWeaponAbility):
        same = [a for a in pool if a.key == m.ability.key]
        if same and hasattr(same[0], "x"):
            import dataclasses as _dc
            best = max(same, key=lambda a: a.x if isinstance(a.x, int) else a.x.mean() if isinstance(a.x, Dice) else 0)
            bonus = m.ability.x
            if isinstance(bonus, Dice) and not bonus.is_random:
                bonus = bonus.plus  # "+1" stored as Dice(plus=1)
            pool = [a for a in pool if a is not best]
            pool.append(_dc.replace(best, x=best.x + bonus))
        else:
            pool.append(m.ability)
    abil = _dedupe([a for a in pool
                    if matches(a.keywords, ctx.target_keywords) and a.key not in removed])
    tweaks = {m.name: m.value for _, m in _mods(off + dfn, Tweak)}
    snap_on = [m.value for _, m in _mods(off + dfn, Tweak) if m.name == "snap_hit_on" and m.value]
    if snap_on:  # several rules set the snap-shooting threshold: the best one applies
        tweaks["snap_hit_on"] = min(snap_on)

    def has(t):
        return any(isinstance(a, t) for a in abil)

    ignore = {m.target for _, m in _mods(off, IgnoreModifiers)}
    psychic = has(ab.Psychic)
    ranged = not weapon.is_melee
    snap = "shooting.snap" in flags and ranged

    # ---- characteristics (offense + defensive effects that target the attack)
    char = [m for _, m in _mods(off + dfn, Characteristic)]
    off_char = [m for _, m in _mods(off, Characteristic)]

    def stat_mods(source, *names):
        return [m for m in source if m.stat in names]

    skill_name = "WS" if weapon.is_melee else "BS"
    skill_mods = stat_mods(char, skill_name, "skill")
    cover = ranged and not has(ab.IgnoresCover) and (
        "target.in_cover" in flags
        or any(True for _ in _mods(dfn, BenefitOfCover)) or any(True for _ in _mods(off, BenefitOfCover))
        or _all_have(target, ab.Stealth)
        or any(isinstance(m.ability, ab.Stealth) for _, m in _mods(target_self, GrantCoreAbility))
        or (has(ab.IndirectFire) and "shooting.indirect" in flags))
    if cover:
        skill_mods.append(Characteristic(skill_name, "worsen", 1))
        applied.append("Benefit of Cover")
    if ranged and "attacker.plunging_fire" in flags:
        skill_mods.append(Characteristic(skill_name, "improve", 1))
        applied.append("Plunging Fire")
    skill = apply_characteristic(skill_name, weapon.skill, skill_mods,
                                 ignore_detrimental=psychic or bool(ignore & {"skill", "all", "characteristics"}))
    S = apply_characteristic("S", weapon.S, stat_mods(char, "S"))
    rng = apply_characteristic("range", weapon.range, stat_mods(char, "range")) if ranged and weapon.range else None

    # Attacks: A modifiers, then extra dice from Rapid Fire / Blast / Cleave (24.05/06/30).
    a_ops = ops_for("A", stat_mods(char, "A"))
    attacks = Dice.parse(a_ops.set) if a_ops.set not in (UNSET, None) else weapon.A
    if a_ops.mult != 1 or a_ops.div != 1:
        if attacks.is_random:
            applied.append("(A multiplication/division on random A not supported)")
        else:
            attacks = Dice(plus=bound("A", a_ops.apply(attacks.plus)))
    else:
        attacks = attacks + (a_ops.add - a_ops.sub)
    extra = Dice()
    for a in abil:
        if isinstance(a, ab.RapidFire) and ("target.within_half_range" in flags
                                             or "rapid_fire_any_range" in tweaks):
            extra += a.x
        elif isinstance(a, (ab.Blast, ab.Cleave)):
            extra += a.x * (len(target.alive) // 5)
    attacks = attacks + extra

    # AP / D: only the offensive half here; defensive mods live in DefenderStats.
    d_mods = stat_mods(off_char, "D")
    for a in abil:
        if isinstance(a, ab.Melta) and "target.within_half_range" in flags:
            d_mods.append(Characteristic("D", "add", a.x))  # 24.25 adds X to D
            applied.append(f"[MELTA {a.x}]")
    crit_mods: dict[str, list[Characteristic]] = {}
    for _, m in _mods(off, OnCritical):
        crit_mods.setdefault(m.roll, []).extend(x for x in m.modifiers if isinstance(x, Characteristic))

    # ---- roll modifiers
    def roll_mods(roll, effects):
        return [m.value for _, m in _mods(effects, RollModifier) if m.roll == roll]

    hit_vals = roll_mods("hit", off + dfn)
    if has(ab.Heavy) and sit.phase == "shooting" and not flags & {
            "attacker.engaged", "attacker.engaged_elsewhere", "attacker.set_up_this_turn", "attacker.moved_over_3in"}:
        hit_vals.append(1)
        applied.append("[HEAVY]")
    damaged = next((c for c in attacker.unit_core_abilities(model) if isinstance(c, ab.Damaged)), None)
    if damaged and model.wounds_left <= damaged.x:
        hit_vals.append(-1)
        applied.append(f"Damaged {damaged.x}")
    # 10.06 close-quarters shooting (what 10th edition's Big Guns Never Tire became): with
    # attacker.engaged the unit shoots the enemy unit it is engaged with, with
    # attacker.engaged_elsewhere another unit. 17.03: with target.engaged the target is engaged with
    # other units, and only a MONSTER/VEHICLE one can be shot. Rules lifting these restrictions set
    # tweaks: engaged_blast, engaged_no_penalty, engaged_any_weapon, engaged_target.
    cannot_target = None
    if ranged and sit.phase == "shooting":
        close_quarters = has(ab.CloseQuarters)
        mv_model = bool({"MONSTER", "VEHICLE"} & model.keywords)
        mv_target = bool({"MONSTER", "VEHICLE"} & target.keywords)
        any_weapon = "engaged_any_weapon" in tweaks

        def penalty(label):
            if label == "Close-quarters shooting" and "engaged_no_penalty" in tweaks:
                return
            hit_vals.append(-1)
            applied.append(label)

        if "attacker.engaged" in flags:
            if has(ab.Blast) and "engaged_blast" not in tweaks:
                cannot_target = "[BLAST] cannot target a unit it is engaged with"
            elif not mv_model and not close_quarters and not any_weapon:
                cannot_target = "close-quarters shooting: [CLOSE-QUARTERS] weapons only"
            elif mv_model and not close_quarters:
                penalty("Close-quarters shooting")
                if mv_target:
                    penalty("Engaged MONSTER/VEHICLE target")
        else:
            if "attacker.engaged_elsewhere" in flags:
                if not mv_model and not any_weapon:
                    cannot_target = "close-quarters shooting: only the units it is engaged with"
                elif mv_model:
                    penalty("Close-quarters shooting")
            if not cannot_target and "target.engaged" in flags:
                if has(ab.Blast):
                    cannot_target = "[BLAST] cannot target an engaged unit"
                elif mv_target:
                    penalty("Engaged MONSTER/VEHICLE target")
                elif "engaged_target" not in tweaks:
                    cannot_target = "an engaged unit cannot be shot unless it is a MONSTER/VEHICLE"
    if not cannot_target and not weapon.hunts(target.keywords):  # 04.01.03
        cannot_target = f"Hunter profile: {weapon.hunter} units only"
    if (psychic or ignore & {"hit", "all"}) and any(v < 0 for v in hit_vals):
        hit_vals = [v for v in hit_vals if v > 0]
        applied.append("(negative hit modifiers ignored)")
    wound_vals = roll_mods("wound", off + dfn)
    if has(ab.Lance) and "attacker.charged" in flags:
        wound_vals.append(1)
        applied.append("[LANCE]")
    if ignore & {"wound", "all"}:
        wound_vals = [v for v in wound_vals if v > 0]

    # ---- re-rolls and critical thresholds
    hit_reroll = _reroll(off, "hit")
    wound_reroll = _reroll(off, "wound")
    if has(ab.TwinLinked):
        wound_reroll = "all"
    crit_hit = min([6] + [m.threshold for _, m in _mods(off, CriticalOn) if m.roll == "hit"])
    crit_wound = min([6] + [m.threshold for _, m in _mods(off, CriticalOn) if m.roll == "wound"]
                     + [a.threshold for a in abil if isinstance(a, ab.Anti)])

    hit_fail_max = max(1, tweaks.get("hit_fail_max") or 1)
    if has(ab.IndirectFire) and "shooting.indirect" in flags:
        hit_reroll = None
        stationary_spotted = {"attacker.remained_stationary", "target.visible_to_friendly"} <= flags
        hit_fail_max = max(hit_fail_max, 3 if stationary_spotted else 5)
        applied.append("[INDIRECT FIRE]")
    if snap:
        # 15.09 + Q6: hits only on unmodified 6, never critical; re-rolls and critical
        # effects applied to the hit roll are ignored.
        hit_reroll = None
        crit_hit = 7
        crit_mods.pop("hit", None)
        applied.append("Snap shooting")

    auto_hit = has(ab.Torrent) and (not snap or cfg.torrent_ignores_snap)
    sustained = next((a.x for a in abil if isinstance(a, ab.SustainedHits)), None)

    return ResolvedAttack(
        label=f"{model.name} / {weapon.name}",
        model=model, weapon=weapon, attacks=attacks, skill=skill, auto_hit=auto_hit,
        S=S, base_AP=weapon.AP, base_D=weapon.D,
        ap_mods=stat_mods(off_char, "AP"), d_mods=d_mods, crit_mods=crit_mods,
        ignore_ap=bool(ignore & {"ap", "all", "characteristics"}),
        hit_mod=_cap(sum(hit_vals), cfg.roll_mod_cap),
        wound_mod=_cap(sum(wound_vals), cfg.roll_mod_cap),
        save_mod=sum(m.value for _, m in _mods(off, RollModifier) if m.roll == "save"),
        roll_mod_cap=cfg.roll_mod_cap,
        hit_reroll=hit_reroll, wound_reroll=wound_reroll,
        crit_hit=crit_hit, crit_wound=crit_wound,
        lethal=has(ab.LethalHits) and cfg.use_lethal_hits and not snap,
        sustained=None if snap else sustained, devastating=has(ab.DevastatingWounds),
        precision=has(ab.Precision), snap=snap, hit_fail_max=hit_fail_max,
        snap_hit_on=tweaks.get("snap_hit_on") or 6,
        hazardous=has(ab.Hazardous), applied=applied,
        hazard_mod=sum(m.value for _, m in _mods(off, RollModifier) if m.roll == "hazard"),
        damage_reroll=_reroll(off, "damage") in ("failed", "all"),
        t_mods=target_t_mods(target, attacker, weapon, sit, ctx),
        range=rng, cannot_target=cannot_target, close_quarters=has(ab.CloseQuarters),
        extra_attacks=has(ab.ExtraAttacks),
    )


STATIC_STATS = ("M", "T", "Sv", "InSv", "W", "Ld", "OC")


def apply_static_characteristics(unit: Unit, other: Unit, sit: Situation, role: str) -> None:
    """Set each model's characteristics outside any attack (ModelInstance.stats): its profile
    plus the `self` characteristic modifiers that apply to it -- wargear (Storm Shield +1 W,
    Relic Shield, 4+ InSv), enhancements, unit abilities. role: "attacker" | "target".

    T only takes bearer-only changes: a unit-wide T change applies to the unit's T (19.02, see
    target_t_mods), a model's own T matters when it is the one whose T the unit uses."""
    attacking = role == "attacker"
    rules = sit.attacker_rules if attacking else sit.defender_rules
    foreign = unit_rule_list(other, sit.defender_rules if attacking else sit.attacker_rules)
    for model in unit.models:
        model.stats = {}
    for model in unit.models:
        ctx = (context(unit, other, None, sit, model) if attacking
               else context(other, unit, None, sit, model))
        found = [(e, m) for _, e in gather(unit, model, "self", ctx, sit, rules, None, foreign,
                                         "attacker" if attacking else "defender")
                 for m in e.modifiers if isinstance(m, Characteristic) and m.stat in STATIC_STATS]
        for stat in STATIC_STATS:
            mods = [m for e, m in found if m.stat == stat and (stat != "T" or e.bearer_only)]
            base = getattr(model.profile, stat)
            if mods and (stat == "InSv" or isinstance(base, int)):
                value = apply_characteristic(stat, base, mods)
                if value != base:
                    model.stats[stat] = value
        model.bonus_wounds = model.stat("W") - model.profile.W


def target_t_mods(target: Unit, attacker: Unit, weapon: WeaponProfile, sit: Situation,
                  ctx: AttackContext) -> list[Characteristic]:
    effects = gather(target, None, ("self", "defense"), ctx, sit, sit.defender_rules, weapon,
                     unit_rule_list(attacker, sit.attacker_rules), "defender")
    return [m for _, m in _mods(effects, Characteristic) if m.stat == "T"]


def defender_stats(target: Unit, model: ModelInstance, weapon: WeaponProfile, attacker: Unit,
                   sit: Situation) -> DefenderStats:
    """Per-model defensive characteristics and defensive modifiers to the attack."""
    ctx = context(attacker, target, weapon, sit, model, strength_flags(weapon.S, target.toughness()))
    effects = gather(target, model, ("defense", "self"), ctx, sit, sit.defender_rules, weapon,
                     unit_rule_list(attacker, sit.attacker_rules), "defender")
    char = [m for _, m in _mods(effects, Characteristic)]
    p = model.profile
    stats = {s: apply_characteristic(s, getattr(p, s), [m for m in char if m.stat == s])
             for s in ("Sv", "InSv", "W")}
    fnp_all = [c for c in target.unit_core_abilities(model) if isinstance(c, ab.FeelNoPain)]
    fnp_all += [m.ability for _, m in _mods(effects, GrantCoreAbility) if isinstance(m.ability, ab.FeelNoPain)]
    psychic = weapon.has(ab.Psychic)
    fnps = [f.x for f in fnp_all if f.against == "all" or (f.against == "psychic" and psychic)]
    fnps_mw = fnps + [f.x for f in fnp_all if f.against == "mortal"]
    return DefenderStats(
        Sv=stats["Sv"], InSv=stats["InSv"], W=stats["W"], fnp=min(fnps) if fnps else None,
        fnp_mortal=min(fnps_mw) if fnps_mw else None,
        ap_mods=[m for m in char if m.stat == "AP"], d_mods=[m for m in char if m.stat == "D"],
        save_mod=sum(m.value for _, m in _mods(effects, RollModifier) if m.roll == "save"),
        save_reroll=_reroll(effects, "save"))


def _all_have(unit: Unit, ability_type) -> bool:
    alive = unit.alive
    return bool(alive) and all(
        any(isinstance(c, ability_type) for c in unit.unit_core_abilities(m)) for m in alive)

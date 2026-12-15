"""Rules browser: what a unit has in play, which situation toggles and choices matter for a
matchup, which stratagems and enhancements it can use, and its weapons per phase.

Python port of the mathhammer page's logic (ui/mathhammer.html: unitRules, analyseRules,
stratAllowed, equippedWeapons, defaultWeaponChoice), so apps don't re-implement it."""
import re
from dataclasses import dataclass, field, replace

from .. import abilities as ab, eligibility
from ..conditions import AllOf, AnyOf, Condition, Flag, Not
from ..db import slug
from ..effects import Effect, SetFlag
from ..model import Enhancement, Faction, Rule, Stratagem
from .build import BuiltSide

# Flags the engine derives itself (distance bands, strength states, rules being used...).
DERIVED = re.compile(r"(^attack\.)|(\.within_)|(^used\.)|(^owner\.)|"
                     r"\.(below_starting_strength|at_or_below_half_strength|below_half_strength|attached|has_character)$")
STANDARD_FLAGS = {
    "shooting": ["attacker.engaged", "attacker.engaged_elsewhere", "target.engaged", "attacker.remained_stationary",
                 "attacker.moved_over_3in", "attacker.advanced", "attacker.on_objective", "target.on_objective",
                 "target.in_cover", "attacker.plunging_fire", "shooting.snap", "shooting.indirect",
                 "target.visible_to_friendly"],
    "fight": ["attacker.charged", "attacker.on_objective", "target.on_objective"],
}
ROLES = ("attacker", "defender")


@dataclass
class RuleInPlay:
    rule: Rule
    source: str  # datasheet name, "army", detachment name, "enhancement", "stratagem"

    @property
    def name(self) -> str:
        return self.rule.name


@dataclass
class Choice:
    """A rule needing a player choice: its options ("option"), a weapon or a model."""
    rule: str
    kind: str  # "option" | "weapon" | "model"
    labels: list[str]
    side: str  # "attacker" | "defender"
    picks: int = 1


@dataclass
class SituationOptions:
    """What matters for one matchup.

    flags: flag -> rules testing it ([] for the standard board states of the phase)
    optional: side -> its optional rules (to put in that Side.activated)
    choices: side -> rule name -> Choice (to put in that Side.selections, or ArmyList.selections)
    stratagems: side -> stratagem names usable in this phase that change the attack
    Sides are "attacker" / "defender"; both can own the same rule and choose differently."""
    flags: dict[str, list[str]] = field(default_factory=dict)
    optional: dict[str, list[str]] = field(default_factory=lambda: {k: [] for k in ROLES})
    choices: dict[str, dict[str, Choice]] = field(default_factory=lambda: {k: {} for k in ROLES})
    stratagems: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class WeaponChoice:
    """A weapon the unit carries, with its profiles usable in the phase.
    default: the profile used by default (None: off by default).
    close_quarters: a [CLOSE-QUARTERS] weapon. Each model (excluding MONSTER/VEHICLE models) shoots
    either its [CLOSE-QUARTERS] weapons or its other ranged weapons (24.07): with both types
    selected, the engine picks per model the type it has more of (other weapons on a tie);
    selecting only one type's weapons makes every model use that type (select_type).
    hunter: Hunter profiles (04.01.03) -> the keywords they can target ("MONSTER/VEHICLE"). Not a
    choice to offer: the duel uses the Hunter profile against those targets, the other otherwise
    (choices() lists the profiles left to choose)."""
    name: str
    count: int
    profiles: list[str]
    melee: bool
    default: str | None
    close_quarters: bool = False
    hunter: dict[str, str] = field(default_factory=dict)

    def arg(self, profile: str | None = None) -> str:
        """Matchup weapon argument ("Weapon" or "Weapon:Profile")."""
        profile = profile or self.default or self.profiles[0]
        suffix = profile_suffix(self.name, profile)
        return f"{self.name}:{suffix}" if len(self.profiles) > 1 and suffix else self.name

    def choices(self) -> list[str]:
        """The profiles a player picks between: the ones that are not Hunter profiles."""
        return [p for p in self.profiles if p not in self.hunter]


def profile_suffix(weapon: str, profile: str) -> str:
    return re.sub(r"^\s*[-–]\s*", "", profile[len(weapon):]) if profile.startswith(weapon) else profile


# --------------------------------------------------------------------------- rules in play
def rules_in_play(built: BuiltSide) -> list[RuleInPlay]:
    """Every rule the built unit has (alive components only), once, with where it comes from."""
    unit = built.unit
    enh = {id(e) for e in built.enhancements}
    det_rule = {id(r): d.name for d in built.detachments for r in d.rules}
    sheets = {ds.name for ds in built.datasheets}
    out, seen = [], set()

    def add(rule: Rule, source: str) -> None:
        if id(rule) not in seen:
            seen.add(id(rule))
            out.append(RuleInPlay(rule, source))

    for ur in unit.rules:
        if not unit.component_alive(ur.source):
            continue
        add(ur.rule, "enhancement" if id(ur.rule) in enh else ur.source if ur.source in sheets else "army")
    for m in unit.alive:
        for r in m.rules:
            add(r, "enhancement" if id(r) in enh else m.component)
    for r in built.rules:
        add(r, "stratagem" if isinstance(r, Stratagem) else det_rule.get(id(r), "army"))
    return out


# --------------------------------------------------------------------------- relevance
def walk(c: Condition | None):
    if c is None:
        return
    yield c
    if isinstance(c, (AllOf, AnyOf)):
        for x in c.conditions:
            yield from walk(x)
    elif isinstance(c, Not):
        yield from walk(c.condition)


def relevant(e: Effect, role: str) -> bool:
    """Does an effect of a rule owned by the attacker / defender matter for the attack?"""
    if role == "attacker":
        return e.side != "offense" if e.applies_to == "enemy" else e.side != "defense"
    return e.side == "offense" if e.applies_to == "enemy" else e.side != "offense"


def rule_relevant(rule: Rule, role: str) -> bool:
    return any(relevant(e, role) for e in rule.effects)


def set_flags(rules) -> set[str]:
    return {m.name for r in rules for e in r.effects for m in e.modifiers if isinstance(m, SetFlag)}


def _tested_states(rules: list[Rule], role: str) -> set[str]:
    prefix = "attacker." if role == "attacker" else "target."
    return {c.name[len(prefix):] for r in rules for e in r.effects if relevant(e, role)
            for c in walk(e.condition) if isinstance(c, Flag) and c.name.startswith(prefix)}


def _choice_matters(e: Effect, tested: set[str]) -> bool:
    """A choice that only sets states matters only if this side's effects test one of them
    (Dark Pacts: its states feed attacks only, so a defending unit is never offered the choice)."""
    if not e.modifiers or any(not isinstance(m, SetFlag) for m in e.modifiers):
        return True
    return any(m.name in tested for m in e.modifiers)


def chosen_flags(rules) -> set[str]:
    """States set by `flag` modifiers of a choice (an `option:` or an optional rule)."""
    return {m.name for r in rules for e in r.effects if r.optional or (e.select or "").startswith("option:")
            for m in e.modifiers if isinstance(m, SetFlag)}


def faction_states(f: Faction, core: list[Stratagem]) -> set[str]:
    """States the faction's rules set through a choice (Dark Pacts, Orders): such a state is
    offered as a flag only if one of the side's own rules can set it. States some rule also sets
    outright (Dark Vitality: Empowered) stay board-state flags anyone can toggle."""
    return chosen_flags([*f.army_rules, *core,
                         *(x for d in f.detachments for x in [*d.rules, *d.enhancements, *d.stratagems]),
                         *(x for ds in f.datasheets for x in [*ds.abilities, *ds.wargear_abilities])])


def stratagem_allowed(st: Stratagem, role: str, phase: str, show_all: bool = False) -> bool:
    if st.phases and phase not in st.phases:
        return False
    if phase == "shooting":
        if role == "attacker" and st.turn == "opponent":
            return False
        if role == "defender" and st.turn == "your":
            return False
    return show_all or (st.fidelity != "none" and rule_relevant(st, role))


def situation_options(att: BuiltSide, dfn: BuiltSide, phase: str, managed: set[str],
                      pools: dict[str, list[Stratagem]]) -> SituationOptions:
    """managed: states set anywhere in either faction (faction_states); pools: role -> the side's
    stratagem pool (detachments + core)."""
    sides = {"attacker": att, "defender": dfn}
    in_play = {k: [x.rule for x in rules_in_play(b)] for k, b in sides.items()}
    own = {"attacker": set_flags(in_play["attacker"]), "target": set_flags(in_play["defender"])}

    def offered(name: str) -> bool:
        who, _, state = name.partition(".")
        return who not in own or state not in managed or state in own[who]

    out = SituationOptions()
    for k in ROLES:
        rules = in_play[k]
        tested = _tested_states(rules, k)
        optional, choices = out.optional[k], out.choices[k]
        for rule in rules:
            if rule.optional and rule_relevant(rule, k) and rule.name not in optional:
                optional.append(rule.name)
            for e in rule.effects:
                if not relevant(e, k):
                    continue
                for c in walk(e.condition):
                    if not isinstance(c, Flag):
                        continue
                    if c.name.startswith("used."):
                        n = c.name[5:]
                        if not any(slug(o) == n for o in optional) and n not in optional:
                            optional.append(n)
                    elif not DERIVED.search(c.name) and offered(c.name):
                        sources = out.flags.setdefault(c.name, [])
                        if rule.name not in sources:
                            sources.append(rule.name)
                if e.select and _choice_matters(e, tested):
                    kind = "option" if e.select.startswith("option:") else e.select
                    picks = 1 if rule.picks_detachment and rule.picks_detachment not in {
                        d.name for d in sides[k].detachments} else rule.picks
                    ch = choices.setdefault(rule.name, Choice(rule.name, kind, [], k, picks))
                    if kind == "option":
                        label = e.select[7:]
                        if label not in ch.labels:
                            ch.labels.append(label)
            # options a grant depends on (Blood Tithe's Might of Khorne gives Blessings of Khorne)
            for need in rule.grants.values():
                for n in need:
                    if n.startswith("option:"):
                        ch = choices.setdefault(rule.name, Choice(rule.name, "option", [], k, rule.picks))
                        if n[7:] not in ch.labels:
                            ch.labels.append(n[7:])
    for ch in (c for k in ROLES for c in out.choices[k].values()):  # weapon / model: the owner's
        unit = sides[ch.side].unit
        if ch.kind == "weapon":
            ch.labels = sorted({w.name for m in unit.models for w in m.weapons})
        elif ch.kind == "model":
            ch.labels = sorted({m.type for m in unit.models})
    for f in STANDARD_FLAGS.get(phase, []):
        out.flags.setdefault(f, [])
    out.stratagems = {k: [s.name for s in pools[k] if stratagem_allowed(s, k, phase)
                          and stratagem_targets(s, sides[k]) is not False] for k in ROLES}
    return out


# --------------------------------------------------------------------------- eligibility
def _words(built: BuiltSide) -> list[set[str]]:
    """Keyword words of each datasheet of the unit, with the keywords the army's rules grant."""
    rules = [r for d in built.detachments for r in d.rules] + built.enhancements
    out = []
    for ds in built.datasheets:
        words = eligibility.sheet_words(ds)
        for k in eligibility.granted_keywords(ds, rules):
            words |= {k, *k.split()}
        out.append(words)
    return out


def stratagem_targets(st: Stratagem, built: BuiltSide) -> bool | None:
    """Can the stratagem target this unit (any of its datasheets)? None: its TARGET names no keyword."""
    alts = eligibility.parse(st.target)
    if not alts:
        return None
    return any(eligibility.matches(alts, w) for w in _words(built))


def enhancement_eligible(enh: Enhancement, words: set[str]) -> bool:
    """Enhancements go to CHARACTER models (an UPGRADE to a unit), never an EPIC HERO, and only
    to the units their eligibility names."""
    if "EPIC HERO" in words or (not enh.upgrade and "CHARACTER" not in words):
        return False
    return eligibility.matches(eligibility.parse(enh.eligibility), words) is not False


# --------------------------------------------------------------------------- weapons
def weapons(built: BuiltSide, phase: str) -> list[WeaponChoice]:
    """Weapons carried by the unit's models with profiles usable in the phase (a weapon can have
    a ranged and a melee profile: Guardian Spear), all used by default: the engine applies the
    [CLOSE-QUARTERS] / other weapons choice per model (24.07, see WeaponChoice)."""
    melee = phase == "fight"
    found: dict[str, WeaponChoice] = {}
    for m in built.unit.alive:
        for w in m.weapons:
            profiles = [p for p in w.profiles if p.is_melee == melee]
            if not profiles:
                continue
            if w.name in found:
                found[w.name].count += 1
                continue
            cq = not melee and any(isinstance(a, ab.CloseQuarters) for p in profiles for a in p.abilities)
            found[w.name] = WeaponChoice(w.name, 1, [p.name for p in profiles], melee, profiles[0].name, cq,
                                         {p.name: p.hunter for p in profiles if p.hunter})
    return list(found.values())


def select_type(choices: list[WeaponChoice], close_quarters: bool) -> list[WeaponChoice]:
    """The user selected a weapon of one type: every ranged weapon of that type on, the other
    type off (24.07), melee weapons unchanged."""
    return [w if w.melee else replace(w, default=(w.default or w.profiles[0]) if w.close_quarters == close_quarters else None)
            for w in choices]

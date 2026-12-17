"""Rules browser: what a unit has in play, which situation toggles and choices matter for a
matchup, which stratagems and enhancements it can use, and its weapons per phase.

Python port of the mathhammer page's logic (ui/mathhammer.html: unitRules, analyseRules,
stratAllowed, equippedWeapons, defaultWeaponChoice), so apps don't re-implement it."""
import re
from dataclasses import dataclass, field, replace

from .. import abilities as ab, eligibility
from ..conditions import AllOf, AnyOf, AttackerHas, Condition, Flag, ModelHas, Not, OwnerHas
from ..db import slug
from ..effects import Characteristic, Effect, GrantKeyword, Reroll, RollModifier, SetFlag
from ..engine.resolve import ATTACK_ROLLS
from ..keywords import keyword_set, matches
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
    """A rule needing a player choice: its options ("option"), a weapon or a model.
    scope: "army" (one choice for the whole army: an army or detachment rule, such as Combat
    Doctrines) or "unit" (each unit's own); window: how long a choice holds before it can change
    ("phase" | "turn" | "battle_round" | "battle"), None where the rule does not say."""
    rule: str
    kind: str  # "option" | "weapon" | "model"
    labels: list[str]
    side: str  # "attacker" | "defender"
    picks: int = 1
    scope: str = "unit"
    window: str | None = None


@dataclass
class Resource:
    """Something limited a side can spend in this matchup: a stratagem (CP, once per phase across
    the army by the core rules unless its own text says more) or an optional rule with a usage
    limit ("once per battle, per unit"). Rules with no limit are not resources.
    key: as the options name it ("strat:<name>", "rule:<name>"); limit: "phase" | "turn" |
    "battle_round" | "battle" (None: none); scope: "army" (one use per limit for the whole army) or
    "unit" (each unit its own); turn: "your" | "opponent" | "either"; usage: the rule's text for
    it when it says more than `limit` and `scope` ("once per turn, twice per battle, per unit");
    lasts: how long one use's effect lasts (duration(): "attack", "phase", "turn", "command",
    "battle", None), see covers()."""
    key: str
    name: str
    kind: str  # "stratagem" | "optional"
    cp: int
    limit: str | None
    scope: str
    phases: list[str] = field(default_factory=list)
    turn: str = "either"
    usage: str = ""
    lasts: str | None = None


@dataclass
class SituationOptions:
    """What matters for one matchup.

    flags: flag -> rules testing it ([] for the standard board states of the phase)
    optional: side -> its optional rules (to put in that Side.activated)
    choices: side -> rule name -> Choice (to put in that Side.selections, or ArmyList.selections)
    stratagems: side -> stratagem names usable in this phase that change the attack
    resources: side -> the limited things among them (its stratagems, its optional rules with a
    usage limit)
    Sides are "attacker" / "defender"; both can own the same rule and choose differently."""
    flags: dict[str, list[str]] = field(default_factory=dict)
    optional: dict[str, list[str]] = field(default_factory=lambda: {k: [] for k in ROLES})
    choices: dict[str, dict[str, Choice]] = field(default_factory=lambda: {k: {} for k in ROLES})
    stratagems: dict[str, list[str]] = field(default_factory=dict)
    resources: dict[str, list[Resource]] = field(default_factory=lambda: {k: [] for k in ROLES})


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
    # melee weapons a model carrying this one must choose between (making attacks, step 1: one
    # melee weapon, plus the [EXTRA ATTACKS] ones): show them as one choice; the duel uses the best
    alternatives: list[str] = field(default_factory=list)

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


TURNS = ("attacker", "defender")


def turn_allowed(st: Stratagem, role: str, phase: str, turn: str | None = None) -> bool:
    """Can the side in this role use the stratagem in this turn (Conditions.turn: whose turn it is;
    None: the Shooting phase is the attacker's, the Fight phase either player's)?"""
    if lasting(st, phase) in ("command", "battle"):
        return True  # used in an earlier phase, its effect lasts into either player's turn
    if turn is None and phase == "shooting":
        turn = "attacker"
    if turn is None:
        return True
    mine = role == turn
    return not ((st.turn == "your" and not mine) or (st.turn == "opponent" and mine))


PHASES = ("command", "movement", "shooting", "charge", "fight")


# how long an effect lasts, from the rule text: the first of these phrases in it
DURATIONS = [(re.compile(p, re.I), d) for p, d in (
    (r"until (?:that|the attacking|your|that enemy) (?:enemy )?unit has (?:attacked|finished making its attacks?"
     r"|resolved all of its attacks?)|until there are no (?:wounds|hits) to resolve", "attack"),
    (r"until the end of the phase", "phase"),
    (r"until the end of (?:the|this) turn", "turn"),
    (r"until the start of (?:your|the) next (?:command phase|turn)|until the end of the battle round"
     r"|until the end of your opponent's next turn", "command"),
    (r"until the end of the battle\b(?! round)|for the rest of the battle", "battle"))]
ATTACK_PHASES = ("shooting", "fight")


def duration(rule: Rule) -> str | None:
    """How long one use of the rule's effect lasts: "attack" (one attacking unit's attacks: Armour
    of Contempt, "until that enemy unit has attacked"), "phase", "turn", "command" (until the start
    of its player's next Command phase: the rest of that turn and the opponent's turn), "battle";
    None: instantaneous, or not about attacks (Command Re-Roll, a move). Read from the text; a
    stratagem it says nothing for lasts its phase when it changes attacks in a Shooting or Fight
    phase."""
    found = [(m.start(), d) for p, d in DURATIONS for m in [p.search(rule.text or "")] if m]
    if found:
        return min(found)[1]
    if isinstance(rule, Stratagem) and rule.effects and set(rule.phases) & set(ATTACK_PHASES):
        return "phase"
    return None


def covers(lasts: "str | Resource | Rule | None", played_in: str, turn: str = "your") -> set[tuple[str, str]]:
    """The (turn, phase) pairs with attacks (Shooting, Fight) that one use covers, played in phase
    `played_in` of `turn` ("your": its player's own turn, "opponent"): Instant of Grace played in
    your Command phase covers your Shooting and Fight phases and the opponent's next ones. "attack"
    covers one attacking unit's attacks in that phase."""
    if isinstance(lasts, Resource):
        lasts = lasts.lasts
    elif isinstance(lasts, Rule):
        lasts = duration(lasts)
    other = "opponent" if turn == "your" else "your"
    start = PHASES.index(played_in) if played_in in PHASES else 0
    rest = {(turn, p) for p in ATTACK_PHASES if PHASES.index(p) >= start}
    if lasts in ("attack", "phase"):
        return {(turn, played_in)} if played_in in ATTACK_PHASES else set()
    if lasts == "turn":
        return rest
    if lasts == "command":  # the opponent's turn comes before its player's next Command phase
        return rest | ({(other, p) for p in ATTACK_PHASES} if turn == "your" else set())
    if lasts == "battle":
        return {(t, p) for t in ("your", "opponent") for p in ATTACK_PHASES}
    return set()


def lasting(st: Stratagem, phase: str) -> str | None:
    """A stratagem used in an earlier phase whose effect is still on in this one: "turn" (the later
    phases of the same turn), "command" or "battle" (either turn), else None."""
    if not st.phases or phase in st.phases:
        return None
    lasts = duration(st)
    if lasts not in ("turn", "command", "battle"):
        return None
    if lasts == "turn" and not (phase in PHASES and all(p in PHASES and PHASES.index(p) < PHASES.index(phase)
                                                        for p in st.phases)):
        return None
    return lasts


def _matters_later(st: Stratagem, role: str, rules: list[Rule], keywords: frozenset[str]) -> bool:
    """A stratagem used in an earlier phase matters in this attack when it changes attacks itself,
    or gives the unit a keyword one of its rules tests (Instant of Grace's CHARACTER with Angelic
    Inheritors' Legacy of the Angel: "if attacker:CHARACTER")."""
    if any(e.side != "self" and relevant(e, role) for e in st.effects):
        return True
    tested = _tested_states(rules, role)
    mods = [m for e in st.effects if e.side == "self" for m in e.modifiers]
    if any(_self_matters(m, tested) for m in mods):
        return True
    granted = keyword_set([m.keyword for m in mods if isinstance(m, GrantKeyword)])
    if not granted - keywords:
        return False
    tests = (AttackerHas, OwnerHas, ModelHas)
    return any(isinstance(c, tests) and matches(c.keywords, keywords | granted) != matches(c.keywords, keywords)
               for r in rules for e in r.effects if relevant(e, role) for c in walk(e.condition))


def _self_matters(m, tested: set[str]) -> bool:
    """A `self` modifier the attacks read: a state a rule of the side tests (a Combat Doctrine), a
    core ability (Feel No Pain), a characteristic other than M / OC / Ld, an attack roll; not
    movement, charge or objective control. Keywords: see _matters_later."""
    if isinstance(m, GrantKeyword):
        return False
    if isinstance(m, SetFlag):
        return m.name in tested
    if isinstance(m, Characteristic):
        return m.stat not in ("M", "OC", "Ld", "detection")
    if isinstance(m, (RollModifier, Reroll)):
        return m.roll in ATTACK_ROLLS
    return True


def stratagem_allowed(st: Stratagem, role: str, phase: str, show_all: bool = False, turn: str | None = None) -> bool:
    if st.phases and phase not in st.phases:
        return False
    if not turn_allowed(st, role, phase, turn):
        return False
    return show_all or (st.fidelity != "none" and rule_relevant(st, role))


LIMITS = {"phase": "phase", "turn": "turn", "battle round": "battle_round", "battle": "battle"}
USAGE = re.compile(r"^once per (phase|turn|battle round|battle), per (army|unit)$")
# how long a choice holds, from the rule text: the first pattern found, in this order
WINDOWS = [(re.compile(p, re.I), w) for p, w in (
    (r"until the end of the battle\b(?! round)|for the rest of the battle", "battle"),
    (r"until the (?:start|end) of (?:your|the) next command phase|until the end of the battle round"
     r"|at the start of (?:the|each) battle round", "battle_round"),
    (r"until the (?:end of the|end of your|start of your next) turn", "turn"),
    (r"until the end of the phase", "phase"),
    (r"declare battle formations|at the start of the (?:first battle round|battle)\b", "battle"))]


def usage_limit(usage: str | None) -> tuple[str | None, str, str]:
    """A rule's usage ("once per battle round, per army") as (limit, scope, the text when it says
    more than that)."""
    if not usage:
        return None, "army", ""
    m = USAGE.match(usage.strip().lower())
    if m:
        return LIMITS[m.group(1)], m.group(2), ""
    m = re.search(r"once per (phase|turn|battle round|battle)", usage, re.I)
    return (LIMITS[m.group(1).lower()] if m else None), ("unit" if "per unit" in usage.lower() else "army"), usage


def choice_window(rule: Rule) -> str | None:
    return next((w for p, w in WINDOWS if p.search(rule.text or "")), None)


def resources(names: list[str], optional: list[str], rules: list[Rule], pool: list[Stratagem]) -> list[Resource]:
    """The limited things among a side's offered stratagems and optional rules."""
    out = []
    by_name = {s.name: s for s in pool}
    for name in names:
        st = by_name[name]
        limit, scope, more = usage_limit(st.usage) if st.usage else ("phase", "army", "")
        out.append(Resource(f"strat:{name}", name, "stratagem", st.cp or 0, limit, scope, list(st.phases),
                            st.turn or "either", more, duration(st)))
    named = {r.name: r for r in rules} | {slug(r.name): r for r in rules}
    for name in optional:
        rule = named.get(name)
        if rule is None or not rule.usage:
            continue
        limit, scope, more = usage_limit(rule.usage)
        out.append(Resource(f"rule:{rule.name}", rule.name, "optional", 0, limit, scope, usage=more, lasts=duration(rule)))
    return out


def situation_options(att: BuiltSide, dfn: BuiltSide, phase: str, managed: set[str],
                      pools: dict[str, list[Stratagem]], turn: str | None = None) -> SituationOptions:
    """managed: states set anywhere in either faction (faction_states); pools: role -> the side's
    stratagem pool (detachments + core); turn: Conditions.turn."""
    sides = {"attacker": att, "defender": dfn}
    played = {k: rules_in_play(b) for k, b in sides.items()}
    in_play = {k: [x.rule for x in v] for k, v in played.items()}
    # rules owned army-wide (army and detachment rules): one choice for the whole army
    army_wide = {k: {x.rule.name for x in v if x.source not in {ds.name for ds in sides[k].datasheets}
                     and x.source not in ("enhancement", "stratagem")} for k, v in played.items()}
    own = {"attacker": set_flags(in_play["attacker"]), "target": set_flags(in_play["defender"])}

    def offered(name: str) -> bool:
        who, _, state = name.partition(".")
        return who not in own or state not in managed or state in own[who]

    out = SituationOptions()
    out.stratagems = {k: [s.name for s in pools[k] if stratagem_targets(s, sides[k]) is not False and (
        stratagem_allowed(s, k, phase, turn=turn)
        or (lasting(s, phase) and s.fidelity != "none" and turn_allowed(s, k, phase, turn)
            and _matters_later(s, k, in_play[k], sides[k].unit.keywords)))] for k in ROLES}
    for k in ROLES:
        rules = in_play[k]
        # the stratagems the side may use count too: an option or a board state only one of them
        # tests (Gene-Wrought Might: "if attacker.doctrine.assault") is offered without it being used
        have = {r.name for r in rules}
        usable = [s for s in pools[k] if s.name in out.stratagems[k] and s.name not in have]
        tested = _tested_states(rules + usable, k)
        optional, choices = out.optional[k], out.choices[k]
        for st in usable:
            for e in st.effects:
                if relevant(e, k):
                    for c in walk(e.condition):
                        if isinstance(c, Flag) and not c.name.startswith("used.") and not DERIVED.search(c.name) \
                                and offered(c.name):
                            sources = out.flags.setdefault(c.name, [])
                            if st.name not in sources:
                                sources.append(st.name)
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
                    ch = choices.setdefault(rule.name, Choice(
                        rule.name, kind, [], k, picks,
                        "army" if kind == "option" and rule.name in army_wide[k] else "unit", choice_window(rule)))
                    if kind == "option":
                        label = e.select[7:]
                        if label not in ch.labels:
                            ch.labels.append(label)
            # options a grant depends on (Blood Tithe's Might of Khorne gives Blessings of Khorne)
            for need in rule.grants.values():
                for n in need:
                    if n.startswith("option:"):
                        ch = choices.setdefault(rule.name, Choice(
                            rule.name, "option", [], k, rule.picks, "army" if rule.name in army_wide[k] else "unit",
                            choice_window(rule)))
                        if n[7:] not in ch.labels:
                            ch.labels.append(n[7:])
    rule_of = {(k, r.name): r for k in ROLES for r in in_play[k]}
    for ch in (c for k in ROLES for c in out.choices[k].values()):  # weapon / model: the owner's
        unit = sides[ch.side].unit
        if ch.kind == "weapon":
            ch.labels = sorted({w.name for m in unit.models for w in m.weapons})
        elif ch.kind == "model":
            ch.labels = sorted({m.type for m in model_candidates(rule_of[ch.side, ch.rule], unit)})
    for f in STANDARD_FLAGS.get(phase, []):
        out.flags.setdefault(f, [])
    out.resources = {k: resources(out.stratagems[k], out.optional[k], in_play[k], pools[k]) for k in ROLES}
    return out


def model_candidates(rule: Rule, unit) -> list:
    """The living models a rule's "select one model" can pick: those its effect's model
    conditions allow (Epic Challenge: a CHARACTER model)."""
    needs = [c.keywords for e in rule.effects if e.select == "model" for c in walk(e.condition)
             if isinstance(c, ModelHas)]
    return [m for m in unit.alive if all(matches(k, m.keywords) for k in needs)]


def default_model(rule: Rule, unit, phase: str) -> str | None:
    """The model a "select one model" rule goes to when none is chosen: the only one it can pick,
    else the one making the most attacks in the phase (the most to gain from [Precision] and the
    like)."""
    found = model_candidates(rule, unit)
    if not found:
        return None
    melee = phase == "fight"

    def attacks(m) -> float:
        return sum(max((p.A.mean() for p in w.profiles if p.is_melee == melee), default=0) for w in m.weapons)

    return max(found, key=attacks).name


# --------------------------------------------------------------------------- eligibility
def _words(built: BuiltSide) -> list[set[str]]:
    """Keyword words of each datasheet of the unit, with the keywords the army's rules grant."""
    rules = [r for d in built.detachments for r in d.rules] + built.enhancements
    out = []
    for ds in built.datasheets:
        words = eligibility.sheet_words(ds)
        for k in eligibility.granted_keywords(ds, rules):
            words |= {k, *k.split()}
        for m in built.unit.models:  # the keywords it took at muster (UnitSpec.keywords) among them
            if m.component == ds.name:
                words |= {w for k in m.keywords for w in (k, *k.split())}
        out.append(words)
    return out


def muster_options(ds, dets) -> list[str]:
    """The keywords the detachments let this datasheet take when mustering (Rule.muster)."""
    words = eligibility.sheet_words(ds)
    return [k for d in dets for r in d.rules for m in r.muster
            if eligibility.matches(eligibility.parse(m.units), words) is not False for k in m.keywords]


def enhancement_words(ds, dets, keywords=None) -> set[str]:
    """The keyword words an enhancement's eligibility is checked against: the datasheet's, those the
    detachments' rules grant it, and those it takes at muster (`keywords`: the unit's own, None:
    any it could take)."""
    rules = [r for d in dets for r in d.rules]
    words = eligibility.sheet_words(ds)
    taken = muster_options(ds, dets) if keywords is None else keywords
    for k in [*eligibility.granted_keywords(ds, rules), *taken]:
        words |= {k.upper(), *k.upper().split()}
    return words


def enhancement_waivers(enh: Enhancement, sheets_words: list[set[str]]) -> set[str]:
    """"Unless otherwise stated" (Muster Armies: only CHARACTER units, never EPIC HEROES): an
    enhancement whose eligibility names only non-CHARACTER datasheets (Trygon Prime: TRYGON) or only
    EPIC HEROES (Pirate Prince: PRINCE YRIEL) states otherwise for them."""
    alts = eligibility.parse(enh.eligibility)
    named = [w for w in sheets_words if eligibility.matches(alts, w)] if alts else []
    out = set()
    if named and all("CHARACTER" not in w for w in named):
        out.add("character")
    if named and all("EPIC HERO" in w for w in named):
        out.add("epic hero")
    return out


def stratagem_targets(st: Stratagem, built: BuiltSide) -> bool | None:
    """Can the stratagem target this unit (any of its datasheets)? None: its TARGET names no keyword."""
    alts = eligibility.parse(st.target)
    if not alts:
        return None
    return any(eligibility.matches(alts, w) for w in _words(built))


def enhancement_eligible(enh: Enhancement, words: set[str], waive: set[str] = frozenset()) -> bool:
    """Enhancements go to CHARACTER models (an UPGRADE to a unit), never an EPIC HERO, and only
    to the units their eligibility names; waive: what the enhancement states otherwise
    (enhancement_waivers)."""
    if "EPIC HERO" in words and "epic hero" not in waive:
        return False
    if not enh.upgrade and "CHARACTER" not in words and "character" not in waive:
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
    if melee:
        for m in built.unit.alive:
            chosen = [w.name for w in m.weapons if w.name in found and not any(
                p.has(ab.ExtraAttacks) for p in w.profiles if p.is_melee)]
            for n in chosen:
                found[n].alternatives += [o for o in chosen if o != n and o not in found[n].alternatives]
    return list(found.values())


def select_type(choices: list[WeaponChoice], close_quarters: bool) -> list[WeaponChoice]:
    """The user selected a weapon of one type: every ranged weapon of that type on, the other
    type off (24.07), melee weapons unchanged."""
    return [w if w.melee else replace(w, default=(w.default or w.profiles[0]) if w.close_quarters == close_quarters else None)
            for w in choices]

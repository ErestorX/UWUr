"""UWUr encoding DSL: a compact, human-readable way to write a rule's effects.

One effect per line:

    <side> [ranged|melee] [bearer] [friendly|enemy] [select:weapon|select:model] [option:<label>]
           [if <condition>] : <mod>, <mod>, ...

side       off (attacks made by the affected unit) | def (attacks targeting it)
           | self (static properties: OC, M, charge/advance rolls, granted core abilities...)
scope      (default) the rule's owner | friendly: other friendly units (auras, army-wide rules)
           | enemy: enemy units (e.g. "that enemy unit's attacks have -1 to hit")
option     applies only when Situation.selections[<rule name>] == <label> ("select one of...")
condition  boolean expression with and / or / not / parentheses over:
             <flag>            e.g. attacker.charged, target.on_objective, attacker.doctrine.assault
             phase:<name>      shooting | fight
             target:<KW expr>  e.g. target:MONSTER/VEHICLE, target:non-CHARACTER
             attacker:<KW>     the attacking unit has the keyword(s)
             owner:<KW>        the affected unit has the keyword(s) (for `self` effects)
             model:<KW>        the attacking model has the keyword(s)
             weapon:<name>     the weapon's name contains <name> ("Thunder Hammer weapons")
             ability:<name>    the weapon's own profile has that ability (ability:Psychic)
             used:<name>       the optional ability <name> is being used (Situation.activated)
             stat:<name><op><n>  numeric test, e.g. stat:attacker_models>=11, stat:target_max_t<7
           (use '_' for spaces inside an atom: weapon:Thunder_Hammer)
mods       hit+1 | wound-1 | save+1                           RollModifier
           <stat> <op> [value]   e.g. A add 3, AP improve 1, Sv set 2, InSv best 5, D halve,
                                 D worsen 1, S improve 2, BS improve 1, A multiply 2
           reroll <roll> ones|le2|failed|all|one              Reroll (one = a single die)
           remove [<weapon ability>]                          RemoveWeaponAbility
           keyword <KEYWORD> / nokeyword <KEYWORD>            GrantKeyword / RemoveKeyword
           flag <state>                                       SetFlag (permanent state, e.g. riled_up)
           boost [<weapon ability>]                           BoostWeaponAbility
           tweak <name> [value]                               Tweak (engine switch)
           crit <hit|wound> <n>                               CriticalOn (n+)
           grant [<weapon ability>]                           GrantWeaponAbility
           core <core ability>                                GrantCoreAbility
           ignore <hit|wound|skill|ap|characteristics|all>    IgnoreModifiers
           cover                                              BenefitOfCover
           oncrit <hit|wound> { <mod>, ... }                  OnCritical
           act <kind> [key=value | flag ...]                  Action: an effect the engine does not
                                                              compute (move, reserves, mortal wounds
                                                              outside attacks, heal, Battle-shock,
                                                              objectives...), kinds in effects.ACTIONS

Example (Laurels of Triumph):
    off melee bearer if not attacker.doctrine.assault: S improve 1, AP improve 1
    off melee bearer if attacker.doctrine.assault: S improve 2, AP improve 2
Lines starting with '#' are comments.
"""
import re

from .abilities import parse_core_ability, parse_weapon_ability
from .conditions import (AllOf, AnyOf, AttackerHas, Condition, Flag, InPhase, ModelHas, Not, OwnerHas,
                         Stat, TargetHas, WeaponHas, WeaponIs)
from .dice import Dice
from .effects import (ACTIONS, Action, BenefitOfCover, Characteristic, CriticalOn, Effect, GrantCoreAbility,
                      BoostWeaponAbility, GrantKeyword, GrantWeaponAbility, IgnoreModifiers, Modifier,
                      OnCritical, RemoveKeyword, RemoveWeaponAbility, Reroll, RollModifier, SetFlag, Tweak)

STAT_OPS = {"improve", "worsen", "add", "set", "best", "multiply", "divide", "halve"}


class DSLError(ValueError):
    pass


# --------------------------------------------------------------------------- conditions
_TOKEN = re.compile(r"\s*(\(|\)|[^\s()]+)")


def parse_condition(text: str) -> Condition:
    tokens = _TOKEN.findall(text)
    pos = 0

    def peek():
        return tokens[pos] if pos < len(tokens) else None

    def take():
        nonlocal pos
        pos += 1
        return tokens[pos - 1]

    def atom():
        t = take()
        if t == "(":
            c = expr()
            if take() != ")":
                raise DSLError(f"missing ')' in {text!r}")
            return c
        if t == "not":
            return Not(atom())
        if t.startswith("stat:"):
            m = re.fullmatch(r"stat:(\w+)(<=|>=|==|<|>|=)(-?\d+)", t)
            if not m:
                raise DSLError(f"bad stat condition {t!r}")
            return Stat(m.group(1), m.group(2), int(m.group(3)))
        if ":" in t:
            kind, val = t.split(":", 1)
            val = val.replace("_", " ")
            if kind == "used":
                return Flag(used_flag(val))
            return {"phase": InPhase, "target": TargetHas, "attacker": AttackerHas,
                    "model": ModelHas, "weapon": WeaponIs, "ability": WeaponHas,
                    "owner": OwnerHas}[kind](val)
        return Flag(t)

    def conj():
        parts = [atom()]
        while peek() == "and":
            take()
            parts.append(atom())
        return parts[0] if len(parts) == 1 else AllOf(parts)

    def expr():
        parts = [conj()]
        while peek() == "or":
            take()
            parts.append(conj())
        return parts[0] if len(parts) == 1 else AnyOf(parts)

    c = expr()
    if pos != len(tokens):
        raise DSLError(f"unexpected {tokens[pos]!r} in condition {text!r}")
    return c


def used_flag(name: str) -> str:
    return "used." + re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def unparse_condition(c: Condition, top: bool = True) -> str:
    if isinstance(c, Flag):
        return c.name
    if isinstance(c, Stat):
        return f"stat:{c.name}{c.op}{c.value}"
    if isinstance(c, WeaponIs):
        return f"weapon:{c.name.replace(' ', '_')}"
    if isinstance(c, WeaponHas):
        return f"ability:{c.ability.replace(' ', '_')}"
    if isinstance(c, InPhase):
        return f"phase:{c.phase}"
    for cls, k in ((TargetHas, "target"), (AttackerHas, "attacker"), (ModelHas, "model"), (OwnerHas, "owner")):
        if isinstance(c, cls):
            return f"{k}:{c.keywords.replace(' ', '_')}"
    if isinstance(c, Not):
        return f"not {unparse_condition(c.condition, False)}"
    if isinstance(c, (AllOf, AnyOf)):
        op = " and " if isinstance(c, AllOf) else " or "
        s = op.join(unparse_condition(x, False) for x in c.conditions)
        return s if top else f"({s})"
    raise DSLError(f"cannot unparse {c!r}")


# --------------------------------------------------------------------------- modifiers
def _split_top(text: str, sep: str = ",") -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in text:
        if ch in "[{(":
            depth += 1
        elif ch in "]})":
            depth -= 1
        if ch == sep and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [s.strip() for s in out if s.strip()]


def parse_modifier(text: str) -> Modifier:
    t = text.strip()
    if m := re.fullmatch(r"([a-z_]+)\s*([+-]\d+)", t):
        return RollModifier(m.group(1), int(m.group(2)))
    if m := re.fullmatch(r"reroll\s+(\w+)\s+(ones|le2|failed|all|one)", t):
        return Reroll(m.group(1), m.group(2))
    if m := re.fullmatch(r"keyword\s+([A-Z][A-Z' -]*)", t):
        return GrantKeyword(m.group(1).strip())
    if m := re.fullmatch(r"nokeyword\s+([A-Z][A-Z' -]*)", t):
        return RemoveKeyword(m.group(1).strip())
    if m := re.fullmatch(r"flag\s+([\w.]+)", t):
        return SetFlag(m.group(1))
    if m := re.fullmatch(r"boost\s+(\[.*\])", t):
        return BoostWeaponAbility(parse_weapon_ability(m.group(1)))
    if m := re.fullmatch(r"remove\s+(\[.*\])", t):
        return RemoveWeaponAbility(parse_weapon_ability(m.group(1)))
    if m := re.fullmatch(r"tweak\s+(\w+)(?:\s+(-?\d+))?", t):
        return Tweak(m.group(1), int(m.group(2)) if m.group(2) else None)
    if m := re.fullmatch(r"crit\s+(hit|wound)\s+(\d)\+?", t):
        return CriticalOn(m.group(1), int(m.group(2)))
    if m := re.fullmatch(r"grant\s+(\[.*\])", t):
        return GrantWeaponAbility(parse_weapon_ability(m.group(1)))
    if m := re.fullmatch(r"core\s+(.+)", t):
        return GrantCoreAbility(parse_core_ability(m.group(1)))
    if m := re.fullmatch(r"ignore\s+(hit|wound|skill|ap|characteristics|all)", t):
        return IgnoreModifiers(m.group(1))
    if t == "cover":
        return BenefitOfCover()
    if m := re.fullmatch(r"act\s+(\w+)((?:\s+[\w.+-]+(?:=[^\s,]+)?)*)", t):
        if m.group(1) not in ACTIONS:
            raise DSLError(f"unknown action {m.group(1)!r} (kinds: {', '.join(ACTIONS)})")
        params = {}
        for tok in m.group(2).split():
            k, _, v = tok.partition("=")
            params[k] = v
        return Action(m.group(1), params)
    if m := re.fullmatch(r"oncrit\s+(hit|wound)\s*\{(.*)\}", t):
        return OnCritical(m.group(1), [parse_modifier(x) for x in _split_top(m.group(2))])
    if m := re.fullmatch(r"(\w+)\s+(\w+)(?:\s+(\S+))?", t):
        stat, op, val = m.groups()
        if op in STAT_OPS:
            if op == "halve":
                return Characteristic(stat, "halve", 2)
            if val is None:
                raise DSLError(f"missing value in {t!r}")
            value = int(val) if re.fullmatch(r"-?\d+", val) else Dice.parse(val)
            return Characteristic(stat, op, value)
    raise DSLError(f"cannot parse modifier {t!r}")


def unparse_modifier(m: Modifier) -> str:
    if isinstance(m, RollModifier):
        return f"{m.roll}{m.value:+d}"
    if isinstance(m, Reroll):
        return f"reroll {m.roll} {m.which}"
    if isinstance(m, CriticalOn):
        return f"crit {m.roll} {m.threshold}"
    if isinstance(m, GrantWeaponAbility):
        return f"grant [{ability_text(m.ability)}]"
    if isinstance(m, GrantCoreAbility):
        return f"core {core_text(m.ability)}"
    if isinstance(m, GrantKeyword):
        return f"keyword {m.keyword}"
    if isinstance(m, RemoveKeyword):
        return f"nokeyword {m.keyword}"
    if isinstance(m, SetFlag):
        return f"flag {m.name}"
    if isinstance(m, BoostWeaponAbility):
        return f"boost [{ability_text(m.ability)}]"
    if isinstance(m, RemoveWeaponAbility):
        return f"remove [{ability_text(m.ability)}]"
    if isinstance(m, Tweak):
        return f"tweak {m.name}" + (f" {m.value}" if m.value is not None else "")
    if isinstance(m, IgnoreModifiers):
        return f"ignore {m.target}"
    if isinstance(m, BenefitOfCover):
        return "cover"
    if isinstance(m, OnCritical):
        return f"oncrit {m.roll} {{{', '.join(unparse_modifier(x) for x in m.modifiers)}}}"
    if isinstance(m, Action):
        return " ".join(["act", m.action, *(f"{k}={v}" if v else k for k, v in m.params.items())])
    if isinstance(m, Characteristic):
        return f"{m.stat} halve" if m.op == "halve" else f"{m.stat} {m.op} {m.value}"
    raise DSLError(f"cannot unparse {m!r}")


def ability_text(a) -> str:
    from . import abilities as ab
    names = {ab.Assault: "Assault", ab.CloseQuarters: "Close-quarters", ab.DevastatingWounds: "Devastating Wounds",
             ab.ExtraAttacks: "Extra Attacks", ab.Hazardous: "Hazardous", ab.Heavy: "Heavy",
             ab.IgnoresCover: "Ignores Cover", ab.IndirectFire: "Indirect Fire", ab.Lance: "Lance",
             ab.LethalHits: "Lethal Hits", ab.OneShot: "One Shot", ab.Precision: "Precision",
             ab.Psychic: "Psychic", ab.Torrent: "Torrent", ab.TwinLinked: "Twin-linked"}
    if isinstance(a, ab.Anti):
        return f"Anti-{a.keywords} {a.threshold}+"
    if type(a) in names:
        s = names[type(a)]
    else:
        label = {ab.Blast: "Blast", ab.Cleave: "Cleave", ab.Melta: "Melta", ab.RapidFire: "Rapid Fire",
                 ab.SustainedHits: "Sustained Hits"}[type(a)]
        s = f"{label} {a.x}"
    return f"{s}: {a.keywords}" if a.keywords else s


def core_text(c) -> str:
    from . import abilities as ab
    if isinstance(c, ab.FeelNoPain):
        vs = {"mortal": " vs mortal wounds", "psychic": " vs psychic attacks"}.get(c.against, "")
        return f"Feel No Pain {c.x}+{vs}"
    if isinstance(c, ab.DeadlyDemise):
        return f"Deadly Demise {c.x}"
    if isinstance(c, ab.Scouts):
        return f'Scouts {c.distance}"'
    if isinstance(c, ab.LoneOperative):
        return f'Lone Operative {c.distance}"'
    if isinstance(c, ab.FiringDeck):
        return f"Firing Deck {c.x}"
    if isinstance(c, ab.Damaged):
        return f"Damaged {c.x}"
    return {"FightsFirst": "Fights First", "DeepStrike": "Deep Strike",
            "SuperHeavyWalker": "Super-heavy Walker"}.get(type(c).__name__, type(c).__name__)


# --------------------------------------------------------------------------- effects
_HEAD = re.compile(r"^(off|def|self)\b(.*?)(?:\bif\b(.*))?$")


def parse_effect(line: str) -> Effect:
    if ":" not in line:
        raise DSLError(f"missing ':' in {line!r}")
    head, mods = _split_head(line)
    m = _HEAD.match(head.strip())
    if not m:
        raise DSLError(f"bad effect head {head!r}")
    side = {"off": "offense", "def": "defense", "self": "self"}[m.group(1)]
    words = m.group(2).split()
    weapons, bearer, select, applies = "any", False, None, "owner"
    for w in words:
        if w in ("ranged", "melee"):
            weapons = w
        elif w == "bearer":
            bearer = True
        elif w in ("friendly", "enemy"):
            applies = w
        elif w.startswith("select:"):
            select = w.split(":", 1)[1]
        elif w.startswith("option:"):
            select = w
        else:
            raise DSLError(f"unknown qualifier {w!r} in {line!r}")
    cond = parse_condition(m.group(3)) if m.group(3) and m.group(3).strip() else None
    return Effect(side=side, modifiers=[parse_modifier(x) for x in _split_top(mods)], condition=cond,
                  weapons=weapons, bearer_only=bearer, select=select, applies_to=applies)


def _split_head(line: str) -> tuple[str, str]:
    """Split at the ':' that ends the head (not the one inside 'phase:fight' etc.)."""
    depth = 0
    for i, ch in enumerate(line):
        if ch in "[{(":
            depth += 1
        elif ch in "]})":
            depth -= 1
        elif ch == ":" and depth == 0:
            nxt = line[i + 1:i + 2]
            if nxt == "" or nxt.isspace():
                return line[:i], line[i + 1:]
    raise DSLError(f"missing ': ' separator in {line!r}")


def parse(text: str) -> list[Effect]:
    effects = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip() if not raw.strip().startswith("#") else ""
        if line:
            effects.append(parse_effect(line))
    return effects


def unparse_effect(e: Effect) -> str:
    head = [{"offense": "off", "defense": "def", "self": "self"}[e.side]]
    if e.weapons != "any":
        head.append(e.weapons)
    if e.bearer_only:
        head.append("bearer")
    if e.applies_to != "owner":
        head.append(e.applies_to)
    if e.select:
        head.append(e.select if e.select.startswith("option:") else f"select:{e.select}")
    if e.condition is not None:
        head.append("if " + unparse_condition(e.condition))
    return " ".join(head) + ": " + ", ".join(unparse_modifier(m) for m in e.modifiers)


def unparse(effects: list[Effect]) -> str:
    return "\n".join(unparse_effect(e) for e in effects)

"""Why each rule of a duel applied or not (Engine.explain): for both sides, every rule in play (abilities,
wargear, enhancements, detachment and army rules, stratagems used or offered, supporting units' lent
rules), the weapon abilities of the attacks made and the core abilities that matter, with a status:

    applied                    it changed the attacks (pools: which)
    condition_not_met          a flag / keyword / phase / number its condition tests does not hold
    optional_off               an optional rule not activated, a stratagem offered but not used
    choice_not_made            it needs a choice (option, weapon, model) that was not made
    not_this_phase_or_weapon   not for these attacks (ranged / melee, attacking / attacked, no attack made)
    not_modelled               not encoded (fidelity none): its notes say why
    no_effect_in_duel          encoded, but nothing it does is part of the attack sequence (moves, CP...)

Built from the engine's own gather() on each attack pool, so it reports what the duel used."""
import dataclasses
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .. import abilities as ab
from ..conditions import (AllOf, AnyOf, AttackerHas, Flag, InPhase, ModelHas, Not, OwnerHas, Stat, TargetHas,
                          WeaponHas, WeaponIs)
from ..dsl import unparse_condition
from ..effects import Action
from ..engine import Matchup
from ..engine.resolve import context, gather, strength_flags, unit_rule_list
from ..keywords import matches as kw_matches
from ..model import Stratagem
from . import catalog, duel as duels
from .specs import Conditions, Side

if TYPE_CHECKING:
    from .engine import Engine

STATUSES = ("applied", "condition_not_met", "optional_off", "choice_not_made", "not_this_phase_or_weapon",
            "not_modelled", "no_effect_in_duel")


@dataclass
class ExplainEntry:
    """name: as the options name it (rule / stratagem name; lent rules "<rule> (<unit>)"; weapon abilities
    "[LANCE]"); side: attacker | defender; source: the datasheet, enhancement, detachment, army, stratagem,
    support, weapon or core; condition: what to change for it to apply, machine-readable ({"flag": ...},
    {"keyword": ..., "of": "target"}, {"phase": ...}, {"weapons": "melee"}, {"choice": rule},
    {"activate": rule}, {"stat": ...}); pools: the attack pools it changed (DuelResult.pools[i]["id"])."""
    name: str
    side: str
    source: str
    status: str
    reason: str = ""
    condition: dict | None = None
    pools: list[str] = field(default_factory=list)
    fidelity: str = "full"
    notes: str = ""
    kind: str = "rule"  # rule | stratagem | weapon ability | core ability
    # applied rules that only grant weapon abilities / set states: what they grant ("[RAPID FIRE 1]",
    # "riled_up"), and, when none of it is active in this duel, why ("[RAPID FIRE 1]: needs half range")
    granted: list[str] = field(default_factory=list)
    inert_because: str = ""


@dataclass
class Explanation:
    attacker: str
    defender: str
    phase: str
    entries: list[ExplainEntry] = field(default_factory=list)

    def by_name(self, side: str | None = None) -> dict[str, ExplainEntry]:
        return {e.name: e for e in self.entries if side is None or e.side == side}

    def to_dict(self) -> dict:
        return {"attacker": self.attacker, "defender": self.defender, "phase": self.phase,
                "entries": [dataclasses.asdict(e) for e in self.entries]}


# --------------------------------------------------------------------------- conditions
def _failing(c, ctx) -> list:
    """The atoms of a condition that make it fail in this context."""
    if c is None or c.holds(ctx):
        return []
    if isinstance(c, AllOf):
        return [x for sub in c.conditions for x in _failing(sub, ctx)]
    if isinstance(c, AnyOf):
        return _failing(c.conditions[0], ctx) or [c]
    return [c]


def _describe(c) -> tuple[str, dict]:
    if isinstance(c, Flag):
        return f"needs {c.name}", {"flag": c.name}
    if isinstance(c, Not) and isinstance(c.condition, Flag):
        return f"not while {c.condition.name}", {"flag": c.condition.name, "value": False}
    if isinstance(c, TargetHas):
        return f"target not {c.keywords}", {"keyword": c.keywords, "of": "target"}
    if isinstance(c, (AttackerHas, OwnerHas)):
        return f"unit not {c.keywords}", {"keyword": c.keywords, "of": "owner"}
    if isinstance(c, ModelHas):
        return f"model not {c.keywords}", {"keyword": c.keywords, "of": "model"}
    if isinstance(c, InPhase):
        return f"only in the {c.phase.title()} phase", {"phase": c.phase}
    if isinstance(c, WeaponIs):
        return f"only {c.name.replace('_', ' ')} weapons", {"weapon": c.name}
    if isinstance(c, WeaponHas):
        return f"only [{c.ability.upper()}] attacks", {"ability": c.ability}
    if isinstance(c, Stat):
        return f"needs {c.name} {c.op} {c.value}", {"stat": c.name, "op": c.op, "value": c.value}
    text = unparse_condition(c)
    return f"needs {text}", {"expr": text}


def _attack_effects(rule, role: str) -> list:
    return [e for e in rule.effects if catalog.relevant(e, role)
            and any(not isinstance(m, Action) for m in e.modifiers)]


def _why_not(rule, effects, role: str, ctx, sit, has_attacks: bool) -> tuple[str, str, dict | None]:
    """The status, reason and condition of a rule none of whose effects applied (the first effect's)."""
    owner = role
    for e in effects:
        if e.weapons != "any" and e.weapons != ctx.weapon_type:
            return "not_this_phase_or_weapon", f"only {e.weapons} attacks", {"weapons": e.weapons}
        if e.select:
            picked = sit.picked(rule.name, owner)
            if picked is None:
                return "choice_not_made", ("no option chosen" if e.select.startswith("option:") else
                                           f"no {e.select} chosen"), {"choice": rule.name}
            if e.select.startswith("option:"):
                labels = picked if isinstance(picked, (list, tuple, set)) else [picked]
                if e.select[7:] not in labels:
                    continue  # another option of the rule was chosen: look at the others
        bad = _failing(e.condition, ctx)
        if bad:
            reason, cond = _describe(bad[0])
            status = "not_this_phase_or_weapon" if "phase" in cond else "condition_not_met"
            return status, reason, cond
    if not has_attacks:
        return "not_this_phase_or_weapon", "no attack made", None
    return "no_effect_in_duel", "no effect on these attacks", None


# --------------------------------------------------------------------------- granted abilities
def _inactive(a, sit, pools, target_keywords) -> str:
    """Why a weapon ability does nothing in this duel ("" if it may act): its own unmet condition."""
    if isinstance(a, ab.Anti) and not kw_matches(a.keywords, target_keywords):
        return f"target not {a.keywords}"
    if type(a) in WEAPON_NEEDS:
        flag, why = WEAPON_NEEDS[type(a)]
        if flag in sit.flags:
            return ""
        if flag == "target.within_half_range":
            if sit.distance is not None and any(p.ra.range and sit.distance <= p.ra.range / 2 for p in pools):
                return ""
            return why
        return why
    if isinstance(a, NO_DUEL_EFFECT):
        return "no effect on the attack rolls"
    return ""


def _granted(applied_mods, sit, pools, target_keywords, tested: set[str]) -> tuple[list[str], str]:
    """For a rule whose applied modifiers only grant / boost weapon abilities or set states: what it
    grants, and why none of it acts here ("" when something does, or when it does more than grant)."""
    from ..dsl import ability_text
    from ..effects import BoostWeaponAbility, GrantWeaponAbility, SetFlag
    if not applied_mods or not all(isinstance(m, (GrantWeaponAbility, BoostWeaponAbility, SetFlag)) for m in applied_mods):
        return [], ""
    granted, reasons, active = [], [], False
    for m in applied_mods:
        if isinstance(m, SetFlag):
            name = m.name
            why = "" if m.name in tested else "nothing it enables applies here"
        else:
            name = f"[{ability_text(m.ability).upper()}]"
            why = _inactive(m.ability, sit, pools, target_keywords)
        if name in granted:
            continue
        granted.append(name)
        if why:
            reasons.append(f"{name}: {why}")
        else:
            active = True
    return granted, "" if active else "; ".join(reasons)


# --------------------------------------------------------------------------- weapon / core abilities
WEAPON_NEEDS = {ab.Melta: ("target.within_half_range", "needs half range"),
                ab.RapidFire: ("target.within_half_range", "needs half range"),
                ab.Lance: ("attacker.charged", "needs attacker.charged"),
                ab.Heavy: ("attacker.remained_stationary", "needs attacker.remained_stationary")}
NO_DUEL_EFFECT = (ab.Assault, ab.OneShot, ab.CloseQuarters)


def _weapon_entries(pools, sit, target_keywords) -> list[ExplainEntry]:
    from ..dsl import ability_text
    found: dict[str, ExplainEntry] = {}
    for p in pools:
        ra, flags = p.ra, set(sit.flags)
        for a in ra.weapon.abilities:
            try:
                name = f"[{ability_text(a).upper()}]"
            except Exception:  # noqa: BLE001 - an ability the DSL cannot print
                name = f"[{getattr(a, 'text', type(a).__name__).upper()}]"
            entry = found.get(name)
            if entry is None:
                entry = found[name] = ExplainEntry(name, "attacker", "weapon", "", kind="weapon ability")
            if isinstance(a, ab.Anti) and not kw_matches(a.keywords, target_keywords):
                status, reason, cond = "condition_not_met", f"target not {a.keywords}", {"keyword": a.keywords, "of": "target"}
            elif type(a) in WEAPON_NEEDS:
                flag, why = WEAPON_NEEDS[type(a)]
                on = any(t.startswith(f"[{type(a).__name__.upper()}") for t in ra.applied) or flag in flags \
                    or (flag == "target.within_half_range" and sit.distance is not None and ra.range
                        and sit.distance <= ra.range / 2)
                status, reason, cond = ("applied", "", None) if on else ("condition_not_met", why, {"flag": flag})
            elif isinstance(a, NO_DUEL_EFFECT):
                status, reason, cond = "no_effect_in_duel", "no effect on the attack rolls", None
            else:
                status, reason, cond = "applied", "", None
            if status == "applied":
                entry.status, entry.reason, entry.condition = "applied", "", None
                entry.pools.append(p.id)
            elif entry.status != "applied":  # applied for one pool (one profile, one model) wins
                entry.status, entry.reason, entry.condition = status, reason, cond
    return list(found.values())


def _core_entries(att_unit, dfn_unit, pools, phase: str) -> list[ExplainEntry]:
    out = []
    traces = {t for p in pools for t in p.ra.applied}
    for side, unit in (("attacker", att_unit), ("defender", dfn_unit)):
        seen = set()
        for m in unit.alive:
            for c in unit.unit_core_abilities(m):
                key = type(c).__name__
                if key in seen:
                    continue
                seen.add(key)
                if isinstance(c, ab.Damaged):
                    name = f"Damaged 1-{c.x}"
                    if side == "attacker":
                        on = f"Damaged {c.x}" in traces
                        out.append(ExplainEntry(name, side, "core", "applied" if on else "condition_not_met",
                                                "" if on else f"needs {c.x} or fewer wounds left",
                                                None if on else {"stat": "wounds_left", "op": "<=", "value": c.x},
                                                [p.id for p in pools if f"Damaged {c.x}" in p.ra.applied], kind="core ability"))
                    continue
                if isinstance(c, ab.FeelNoPain) and side == "defender":
                    on = any(s.fnp is not None or s.fnp_mortal is not None for p in pools for s in p.stats.values())
                    out.append(ExplainEntry(f"Feel No Pain {c.x}+", side, "core", "applied" if on else "not_this_phase_or_weapon",
                                            "" if on else "no attack made", None,
                                            [p.id for p in pools] if on else [], kind="core ability"))
                    continue
                if isinstance(c, ab.Stealth) and side == "defender":
                    on = phase == "shooting" and "Benefit of Cover" in traces
                    out.append(ExplainEntry("Stealth", side, "core", "applied" if on else "not_this_phase_or_weapon",
                                            "" if on else "only against ranged attacks", None if on else {"weapons": "ranged"},
                                            [p.id for p in pools if "Benefit of Cover" in p.ra.applied], kind="core ability"))
    return out


# --------------------------------------------------------------------------- explain
def explain(engine: "Engine", attacker: Side, defender: Side, conditions: Conditions | None = None,
            weapons: list[str] | None = None) -> Explanation:
    cond = conditions or Conditions()
    att, dfn, sit = engine.matchup(attacker, defender, cond)
    chosen = duels.chosen_weapons(att, dfn, sit, weapons)
    pools = Matchup(att.unit, dfn.unit, chosen, sit).pools()
    out = Explanation(att.unit.name, dfn.unit.name, cond.phase)
    att_rules = unit_rule_list(att.unit, sit.attacker_rules)
    def_rules = unit_rule_list(dfn.unit, sit.defender_rules)
    owner_of = {id(r): "attacker" for r in att_rules} | {id(r): "defender" for r in def_rules}
    applied: dict[int, list[str]] = {}

    mods: dict[int, list] = {}  # rule -> the modifiers of its effects that applied
    tests: list = []  # the effects that applied (the flags they test enable them)

    def note(found, pool_id):
        for rule, e in found:
            if any(not isinstance(m, Action) for m in e.modifiers):
                ids = applied.setdefault(id(rule), [])
                if pool_id not in ids:
                    ids.append(pool_id)
                mods.setdefault(id(rule), []).extend(m for m in e.modifiers if not isinstance(m, Action))
                tests.append(e)

    contexts = []
    for p in pools:
        ra = p.ra
        extra = strength_flags(ra.S, ra.toughness(dfn.unit))
        ctx = context(att.unit, dfn.unit, ra.weapon, sit, ra.model, extra)
        contexts.append(ctx)
        note(gather(att.unit, ra.model, ("offense", "self"), ctx, sit, sit.attacker_rules, ra.weapon, def_rules,
                    "attacker"), p.id)
        for m in {mo.type: mo for mo in dfn.unit.alive}.values():
            mctx = context(att.unit, dfn.unit, ra.weapon, sit, m, extra)
            note(gather(dfn.unit, m, ("defense", "self"), mctx, sit, sit.defender_rules, ra.weapon, att_rules,
                        "defender"), p.id)
    base_ctx = contexts[0] if contexts else context(att.unit, dfn.unit, None, sit)
    # a state a rule sets acts only if an effect testing it applied (attacker.<state> / target.<state>)
    # and does something itself (not only grant an ability that does nothing here: [ASSAULT])
    from ..effects import BoostWeaponAbility, GrantWeaponAbility
    used_flags = {c.name for e in tests for c in catalog.walk(e.condition) if isinstance(c, Flag)
                  and not all(isinstance(m, (GrantWeaponAbility, BoostWeaponAbility))
                              and _inactive(m.ability, sit, pools, dfn.unit.keywords) for m in e.modifiers)}
    tested = {"attacker": {f[9:] for f in used_flags if f.startswith("attacker.")},
              "defender": {f[7:] for f in used_flags if f.startswith("target.")}}

    for role, built, rules in (("attacker", att, sit.attacker_rules), ("defender", dfn, sit.defender_rules)):
        own, lent = {id(r) for r in built.rules}, {id(r) for r in rules}
        unit = built.unit
        for x in catalog.rules_in_play(dataclasses.replace(built, rules=rules)):
            rule = x.rule
            source = "support" if id(rule) in lent and id(rule) not in own else x.source
            kind = "stratagem" if isinstance(rule, Stratagem) else "rule"
            entry = ExplainEntry(rule.name, role, source if kind == "rule" else "stratagem", "applied",
                                 fidelity=rule.fidelity, notes=rule.notes, kind=kind)
            effects = _attack_effects(rule, role)
            if id(rule) in applied:
                entry.pools = list(applied[id(rule)])
                entry.granted, entry.inert_because = _granted(mods[id(rule)], sit, pools, dfn.unit.keywords,
                                                              tested[role])
            elif not rule.effects:
                entry.status, entry.reason = "not_modelled", f"fidelity {rule.fidelity}" + (f": {rule.notes}" if rule.notes else "")
            elif not effects and any(not isinstance(m, Action) for e in rule.effects for m in e.modifiers):
                entry.status = "not_this_phase_or_weapon"
                entry.reason = "only when this unit is attacked" if role == "attacker" else "only when this unit attacks"
            elif not effects:
                entry.status, entry.reason = "no_effect_in_duel", "nothing it does is part of the attacks"
            elif rule.optional and not sit.is_activated(rule.name, role):
                entry.status, entry.reason, entry.condition = "optional_off", "not used", {"activate": rule.name}
            else:
                ctx = dataclasses.replace(base_ctx, owner_keywords=unit.keywords)
                entry.status, entry.reason, entry.condition = _why_not(rule, effects, role, ctx, sit, bool(pools))
            out.entries.append(entry)
    # stratagems offered but not used: the options' tick boxes
    try:
        offered = engine.options(attacker, defender, cond.phase, cond.turn)
    except Exception:  # noqa: BLE001 - e.g. an invalid turn: no offered stratagems to list
        offered = None
    if offered:
        used = {(e.side, e.name) for e in out.entries}
        pools_by_role = {"attacker": engine.stratagems(attacker.view, attacker.detachments),
                         "defender": engine.stratagems(defender.view, defender.detachments)}
        for role in catalog.ROLES:
            by_name = {s.name: s for s in pools_by_role[role]}
            for name in offered.stratagems[role]:
                if (role, name) not in used and name in by_name:
                    s = by_name[name]
                    out.entries.append(ExplainEntry(name, role, "stratagem", "optional_off", "not used",
                                                    {"activate": name}, fidelity=s.fidelity, notes=s.notes,
                                                    kind="stratagem"))
    out.entries += _weapon_entries(pools, sit, dfn.unit.keywords)
    out.entries += _core_entries(att.unit, dfn.unit, pools, cond.phase)
    return out

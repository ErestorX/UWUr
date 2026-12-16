"""One unit attacking another in one phase: expected values and, optionally, a simulation."""
from dataclasses import dataclass, field

from ..army import Unit, model_type
from ..engine import Matchup, RulesConfig, Situation
from ..engine.analytic import expected as pool_expected
from ..engine.simulate import allocation_groups, precision_pick
from ..model import hunts
from .build import ApiError, BuiltSide
from ..engine.resolve import unit_rule_list
from .catalog import WeaponChoice, default_model, profile_suffix, weapons as unit_weapons
from .specs import Conditions, Side
from .support import Lent


def situation(cond: Conditions, att: BuiltSide, dfn: BuiltSide, attacker: Side | None = None,
              defender: Side | None = None, lent: dict[str, Lent] | None = None) -> Situation:
    """The engine situation: the shared choices of `cond`, and each side's own (Side.selections /
    .activated), which apply to the rules that side owns. lent: role -> the rules its supporting
    units and ad-hoc effects add to it (support.lent_to)."""
    sides = {"attacker": attacker, "defender": defender}
    lent = lent or {}
    empty = Lent()
    side_selections = {k: {**(s.selections if s else {}), **lent.get(k, empty).selections} for k, s in sides.items()}
    side_activated = {k: set(s.activated if s else ()) | lent.get(k, empty).activated for k, s in sides.items()}
    # a "select one model" rule with no model chosen goes to a default one (Epic Challenge's CHARACTER)
    for k, built, extra in (("attacker", att, lent.get("attacker", empty).rules),
                            ("defender", dfn, lent.get("defender", empty).rules)):
        for rule in unit_rule_list(built.unit, built.rules + extra):
            if any(e.select == "model" for e in rule.effects) and rule.name not in side_selections[k] \
                    and rule.name not in cond.selections:
                pick = default_model(rule, built.unit, cond.phase)
                if pick:
                    side_selections[k][rule.name] = pick
    return Situation(
        phase=cond.phase, flags=set(cond.flags), distance=cond.distance,
        attacker_rules=att.rules + lent.get("attacker", empty).rules,
        defender_rules=dfn.rules + lent.get("defender", empty).rules, activated=set(cond.activated),
        selections=dict(cond.selections), stats=dict(cond.stats), allocation=list(cond.allocation),
        precision_target=cond.precision_target, pool_order=list(cond.pool_order),
        side_selections={k: v for k, v in side_selections.items() if v},
        side_activated={k: v for k, v in side_activated.items() if v},
        config=RulesConfig(roll_mod_cap=cond.roll_mod_cap, fish_for_crits=cond.fish_for_crits,
                           use_lethal_hits=cond.use_lethal_hits))


def own_selections(cond: Conditions, side: Side) -> dict:
    """The choices seen by one side's rules: the shared ones, then its own."""
    return {**cond.selections, **side.selections}


def _pool_row(pool, target: Unit, sit: Situation) -> dict:
    ra = pool.ra
    first = allocation_groups(target, pool.stats, ra, False, False, sit.allocation)
    st = pool.stats[first[0][0].name]
    e = pool_expected(ra, pool.n_weapons, ra.toughness(target), st, sit.config.fish_for_crits)
    return {
        "id": pool.id, "carrier": ra.model.component,
        "weapon": ra.weapon.name, "count": pool.n_weapons, "attacks": str(ra.attacks),
        "skill": ra.skill, "auto_hit": ra.auto_hit, "hit_mod": ra.hit_mod, "wound_mod": ra.wound_mod,
        "S": ra.S, "T": ra.toughness(target), "AP": ra.ap(st), "D": str(ra.damage(st)),
        "hit_reroll": ra.hit_reroll, "wound_reroll": ra.wound_reroll,
        "crit_hit": ra.crit_hit, "crit_wound": ra.crit_wound,
        "lethal": ra.lethal, "sustained": str(ra.sustained) if ra.sustained else None,
        "devastating": ra.devastating, "precision": ra.precision, "hazardous": ra.hazardous,
        "save": {"Sv": st.Sv, "InSv": st.InSv, "fnp": st.fnp, "W": st.W},
        "applied": ra.applied,
        # this pool's expected values on its own (against the first allocation group, as `expected`)
        "expected": {**{k: round(v, 3) for k, v in vars(e).items()}, "total": round(e.total, 3)},
    }


@dataclass
class DuelResult:
    """What Engine.duel returns: both units, the attack pools, the expected values and, with
    trials, the simulation. damage / kills / points_removed summarise it."""
    attacker: dict
    # with "model_types": allocation candidates, bodyguard first then characters, and "instances":
    # every model in allocation order ("models" is their number)
    defender: dict
    weapons: list[str]
    pools: list[dict] = field(default_factory=list)  # in resolution order
    expected: dict | None = None  # uwur.engine.Expectation fields + "total"
    sim: dict | None = None  # with trials > 0

    @property
    def damage(self) -> float:
        """Expected wounds inflicted (mortals included), at most the target's remaining wounds."""
        if not self.expected:
            return 0.0
        return min(self.expected["total"], self.defender["wounds"])

    @property
    def wounds_fraction(self) -> float:
        return self.damage / max(self.defender["wounds"], 1)

    @property
    def kills(self) -> float:
        """Models destroyed: the simulated mean, else an estimate from the expected damage
        (damage / average wounds per model)."""
        if self.sim:
            return self.sim["mean_kills"]
        models = self.defender["models"]
        return min(models, self.damage / (self.defender["wounds"] / max(models, 1))) if models else 0.0

    @property
    def points_removed(self) -> float:
        """The target's points in proportion of the wounds removed."""
        wounds = self.sim["mean_wounds"] if self.sim else self.damage
        return self.defender["points"] * min(1.0, wounds / max(self.defender["wounds"], 1))

    def to_dict(self) -> dict:
        return {"attacker": self.attacker, "defender": self.defender, "weapons": self.weapons,
                "pools": self.pools, "expected": self.expected, "sim": self.sim}


def model_types(unit: Unit, sit: Situation, pools=()) -> list[dict]:
    """The unit's model types in the order damage is allocated to them: bodyguard types then
    CHARACTER ones, following Situation.allocation, else the engine's default against the first
    attack pool (worst save first)."""
    found: dict[str, dict] = {}
    for m in unit.alive:
        t = found.setdefault(m.type, {"name": m.type, "character": m.is_character, "count": 0, "W": m.stat("W"),
                                      "component": m.component})
        t["count"] += 1
    order = []
    for n in sit.allocation:  # model types, or the types of the models named
        if model_type(n) not in order:
            order.append(model_type(n))
    if pools:
        p = pools[0]
        for g in allocation_groups(unit, p.stats, p.ra, False, False, sit.allocation):
            for m in g:
                if m.type not in order:
                    order.append(m.type)
    types = sorted(found.values(), key=lambda t: (t["character"], order.index(t["name"]) if t["name"] in order
                                                   else len(order)))
    for t in types:
        t["precision_target"] = t["character"] and t["name"] == model_type(sit.precision_target or "")
    return types


def instances(unit: Unit, sit: Situation, pools=()) -> list[dict]:
    """Every living model in allocation order (against the first attack pool: bodyguard groups,
    the models named in Situation.allocation first within theirs, then CHARACTER models), for an app
    to show and reorder by name in Conditions.allocation."""
    if pools:
        p = pools[0]
        ordered = [m for g in allocation_groups(unit, p.stats, p.ra, False, False, sit.allocation) for m in g]
    else:
        ordered = sorted(unit.alive, key=lambda m: m.is_character)
    chars = [m for m in ordered if m.is_character]
    star = precision_pick(chars, lambda m: m.name, sit.precision_target)
    return [{"name": m.name, "type": m.type, "component": m.component,
             "character": m.is_character, "W": m.stat("W"), "wounds_left": m.wounds_left,
             "Sv": m.stat("Sv"), "InSv": m.stat("InSv"),
             "wargear": [w.name for w in m.weapons] + [r.name for r in m.rules],
             "precision_target": m is star} for m in ordered]


def best_weapons(att: BuiltSide, dfn: BuiltSide, sit: Situation) -> list[str]:
    """Default weapons for the phase; a weapon with several profiles (frag / krak) uses the one
    with the best expected damage against this target, a Hunter profile only against the units
    it can target (04.01.03)."""
    out = []
    choices: list[WeaponChoice] = unit_weapons(att, sit.phase)
    keywords = dfn.unit.keywords
    for w in choices:
        if w.default is None:
            continue
        profiles = [p for p in w.profiles if hunts(w.hunter.get(p), keywords)]
        if len(profiles) == 1:
            out.append(w.arg(profiles[0]))
            continue
        best, best_dmg = w.arg(profiles[0]), -1.0
        for p in profiles:
            dmg = _damage(att, dfn, sit, w.arg(p))
            if dmg > best_dmg:
                best, best_dmg = w.arg(p), dmg
        out.append(best)
    return best_first(att, dfn, sit, out, choices)


def _damage(att: BuiltSide, dfn: BuiltSide, sit: Situation, weapon: str) -> float:
    e = Matchup(att.unit, dfn.unit, [weapon], sit).expected()
    return e.total if e else 0.0


def best_first(att: BuiltSide, dfn: BuiltSide, sit: Situation, weapons: list[str],
               choices: list[WeaponChoice]) -> list[str]:
    """The selected weapons with the melee weapons a model must choose between
    (WeaponChoice.alternatives) ordered best first (expected damage per model carrying it): the
    engine has each model fight with the first of them it carries."""
    by_name = {w.name: w for w in choices}
    alt = [s for s in weapons if (w := by_name.get(s.partition(":")[0])) and w.alternatives]
    if len(alt) < 2:
        return weapons
    score = {s: _damage(att, dfn, sit, s) / max(by_name[s.partition(":")[0]].count, 1) for s in alt}
    ranked = iter(sorted(alt, key=lambda s: -score[s]))
    return [next(ranked) if s in score else s for s in weapons]


def hunting(choices: list[WeaponChoice], weapons: list[str], keywords) -> list[str]:
    """Selected weapons with their Hunter profiles applied (04.01.03): a weapon whose only other
    choice is its base profile ("Melta Rifle", "Melta Rifle:Melta Rifle") uses its Hunter profile
    against the units that profile can target; a Hunter profile selected against another unit is
    an ApiError."""
    by_name = {w.name: w for w in choices}
    out = []
    for sel in weapons:
        name, _, suffix = sel.partition(":")
        w = by_name.get(name)
        if not w or not w.hunter:
            out.append(sel)
            continue
        profile = next((p for p in w.profiles if suffix and suffix in (p, profile_suffix(name, p))), None)
        if profile in w.hunter:
            if not hunts(w.hunter[profile], keywords):
                raise ApiError(f"{profile}: a Hunter profile, it can only target {w.hunter[profile]} units")
        elif len(w.choices()) == 1:
            sel = next((w.arg(p) for p, kw in w.hunter.items() if hunts(kw, keywords)), sel)
        out.append(sel)
    return out


def chosen_weapons(att: BuiltSide, dfn: BuiltSide, sit: Situation, weapons: list[str] | None) -> list[str]:
    """The weapons a matchup uses: best_weapons for None, else the named ones with their Hunter
    profiles applied; a model carrying several of the melee weapons named fights with the best of
    them against this target (best_first)."""
    if weapons is None:
        return best_weapons(att, dfn, sit)
    choices = unit_weapons(att, sit.phase)
    return best_first(att, dfn, sit, hunting(choices, weapons, dfn.unit.keywords), choices)


def defender_info(dfn: BuiltSide, sit: Situation, pools) -> dict:
    """DuelResult.defender: the defending unit as the attack finds it (after Matchup set its
    characteristics), its allocation order against the first pool."""
    alive = dfn.unit.alive
    return {"name": dfn.unit.name, "points": dfn.points, "models": len(alive),
            "wounds": sum(m.wounds_left for m in alive), "notes": dfn.notes,
            "model_types": model_types(dfn.unit, sit, pools), "instances": instances(dfn.unit, sit, pools)}


def run(att: BuiltSide, dfn: BuiltSide, sit: Situation, weapons: list[str] | None = None,
        trials: int = 0, seed: int | None = 1) -> DuelResult:
    """Resolve a built matchup (Engine.matchup): weapons None = best_weapons."""
    weapons = chosen_weapons(att, dfn, sit, weapons)
    m = Matchup(att.unit, dfn.unit, weapons, sit)
    pools = m.pools()
    r = DuelResult(
        attacker={"name": att.unit.name, "points": att.points, "models": len(att.unit.alive), "notes": att.notes},
        defender=defender_info(dfn, sit, pools), weapons=list(weapons),
        pools=[_pool_row(p, dfn.unit, sit) for p in pools])
    models, wounds = r.defender["models"], r.defender["wounds"]
    if not pools:
        return r
    e = m.expected()
    r.expected = {k: round(v, 3) for k, v in vars(e).items()}
    r.expected["total"] = round(e.total, 3)
    if trials:
        s = m.simulate(max(100, min(int(trials), 200000)), seed=seed)
        r.sim = {
            "trials": s.trials, "mean_kills": round(s.mean_kills, 3), "mean_wounds": round(s.mean_wounds, 3),
            "p_wipe": round(s.p_wipe, 4), "kills_dist": [round(s.kills.get(k, 0) / s.trials, 4) for k in range(models + 1)],
            "wounds_dist": [round(s.wounds.get(k, 0) / s.trials, 4) for k in range(wounds + 1)],
            "hazard_mortals": round(s.hazard_mortals, 3),
            "alive": {k: round(v, 4) for k, v in s.alive.items()},  # model name -> chance it survives
        }
        if dfn.points:
            r.sim["points_killed"] = round(dfn.points * s.mean_wounds / max(wounds, 1), 1)
    return r

"""Monte-Carlo resolution of the full 11th-edition attack sequence (05) against a real unit:
allocation groups and order (05.03), save rolls resolved lowest-first (05.04), random damage
rolled per attack, overkill lost, Feel No Pain, Devastating Wounds limited to one model per
critical wound (24.10), Precision (24.28), mortal wound allocation (06.02), attack pools
split by critical-dependent profiles (05.03.02).
"""
import random
from collections import Counter
from dataclasses import dataclass, field

from ..army import ModelInstance, Unit, model_type
from .analytic import CRIT, FAIL, SUCCESS, hit_classifier, p_unsaved, save_fails, wound_classifier
from .resolve import DefenderStats, ResolvedAttack


@dataclass
class AttackPool:
    ra: ResolvedAttack
    n_weapons: int
    stats: dict[str, DefenderStats] = field(default_factory=dict)  # target model name -> stats
    # allocation groups by target state (which models are wounded / destroyed), see _groups
    groups_cache: dict = field(default_factory=dict, repr=False, compare=False)

    @property
    def id(self) -> str:
        """Stable name of the pool: the carrying datasheet and the weapon profile."""
        return f"{self.ra.model.component}/{self.ra.weapon.name}"


@dataclass
class SimResult:
    """Distributions over the simulated trials (vsim.simulate, or this module's reference)."""
    trials: int
    kills: Counter  # models destroyed -> number of trials
    wounds: Counter  # wounds lost by the target -> number of trials
    wipes: int
    hazard_mortals: float  # mean mortal wounds suffered by the attacker from [HAZARDOUS]
    alive: dict[str, float] = field(default_factory=dict)  # model name -> chance it is left alive

    @property
    def mean_kills(self) -> float:
        return sum(k * n for k, n in self.kills.items()) / self.trials

    @property
    def mean_wounds(self) -> float:
        return sum(k * n for k, n in self.wounds.items()) / self.trials

    @property
    def p_wipe(self) -> float:
        return self.wipes / self.trials

    def p_at_least(self, kills: int) -> float:
        return sum(n for k, n in self.kills.items() if k >= kills) / self.trials


def d6(rng) -> int:
    """One D6 (several times faster than rng.randint(1, 6), same distribution)."""
    return int(rng.random() * 6) + 1


def _roll(rng, classify, reroll, fish) -> int:
    r = d6(rng)
    o = classify(r)
    if (reroll == "ones" and r == 1) or (reroll == "le2" and r <= 2 and o == FAIL) or (
            reroll in ("failed", "all") and o == FAIL) or (reroll == "all" and fish and o == SUCCESS):
        o = classify(d6(rng))
    return o


def _roll_many(rng, n: int, classify, reroll, fish) -> list[int]:
    """n dice; with reroll == 'one', a single failed die may be re-rolled."""
    classify = (None, *map(classify, range(1, 7))).__getitem__  # outcome per result, computed once
    out = [_roll(rng, classify, reroll, fish) for _ in range(n)]
    if reroll == "one" and FAIL in out:
        out[out.index(FAIL)] = classify(d6(rng))
    return out


def preference_rank(preference: list[str], name: str) -> int:
    """Place of a model in the defender's preference: its own name ("Intercessor#3") or its model
    type, whichever comes first; unlisted models after the listed ones."""
    found = [i for i, p in enumerate(preference) if p == name or p == model_type(name)]
    return min(found, default=len(preference))


def instance_rank(preference: list[str], name: str) -> int:
    """Place of a model named individually in the preference (models of one group)."""
    return preference.index(name) if name in preference else len(preference)


def precision_pick(chars: list, name_of, target: str | None):
    """The character [PRECISION] attacks go to: the one named, else the first of the named model
    type, else None (the caller's default)."""
    if not target:
        return None
    return (next((c for c in chars if name_of(c) == target), None)
            or next((c for c in chars if model_type(name_of(c)) == target), None))


def allocation_groups(unit: Unit, stats: dict[str, DefenderStats], ra: ResolvedAttack,
                      ch: bool, cw: bool, preference: list[str]) -> list[list[ModelInstance]]:
    """05.03 Create Groups + Allocation Order.

    Constraints: wounded non-character groups first, characters last (wounded ones first).
    Defender's free choice (Q5): groups listed in `preference` (model type names, or model names
    such as "Intercessor#3") first, in that order; then worst save against this attack first.
    Characters follow `preference` too. Within a group, the models named in `preference` come
    first, in that order (a wounded model still goes before them)."""
    chars, others = [], {}
    for m in unit.alive:
        if m.is_character:
            chars.append([m])
        else:
            s = stats[m.name]
            others.setdefault((s.W, s.Sv, s.InSv), []).append(m)

    def wounded(g):
        return any(m.wounds_lost for m in g)

    def key(g):
        pref = min(preference_rank(preference, m.name) for m in g)
        st = stats[g[0].name]
        return pref, -p_unsaved(ra.ap(st, ch, cw), ra.total_save_mod(st), st)

    def char_key(g):
        return preference_rank(preference, g[0].name)

    if preference:
        for g in others.values():
            g.sort(key=lambda m: instance_rank(preference, m.name))  # stable: unit order otherwise
    groups = sorted(others.values(), key=key)
    chars = sorted(chars, key=char_key)
    return ([g for g in groups if wounded(g)] + [g for g in groups if not wounded(g)]
            + [g for g in chars if wounded(g)] + [g for g in chars if not wounded(g)])


def _lose_wounds(rng, model: ModelInstance, n: int, fnp: int | None) -> int:
    lost = 0
    for _ in range(n):
        if model.wounds_left <= 0:
            break
        if fnp is not None and d6(rng) >= fnp:
            continue
        model.wounds_lost += 1
        lost += 1
    return lost


def _pick(group: list[ModelInstance]) -> ModelInstance | None:
    alive = [m for m in group if m.wounds_left > 0]
    if not alive:
        return None
    return next((m for m in alive if m.wounds_lost), alive[0])


def _mortal_target(unit: Unit, precision_group: list[ModelInstance] | None) -> ModelInstance | None:
    """06.02 Select Model (24.28.01: precision devastating wounds go to the chosen character)."""
    if precision_group and (m := _pick(precision_group)):
        return m
    alive = unit.alive
    for pool in ([m for m in alive if not m.is_character and m.wounds_lost],
                 [m for m in alive if not m.is_character],
                 [m for m in alive if m.is_character and m.wounds_lost],
                 [m for m in alive if m.is_character]):
        if pool:
            return pool[0]
    return None


def _groups(cache: dict | None, target: Unit, stats, ra: ResolvedAttack, ch: bool, cw: bool,
            preference: list[str]) -> list[list[ModelInstance]]:
    """allocation_groups, memoised per pool: the groups only change when a model of the target is
    wounded or destroyed (stats, attack and preference are fixed for a pool)."""
    if cache is None:
        return allocation_groups(target, stats, ra, ch, cw, preference)
    key = (ch, cw, tuple(preference), tuple((m.wounds_lost > 0, m.wounds_left > 0) for m in target.models))
    groups = cache.get(key)
    if groups is None:
        groups = cache[key] = allocation_groups(target, stats, ra, ch, cw, preference)
    return groups


def _saves_and_damage(rng, ra: ResolvedAttack, stats, target: Unit, n: int, ch: bool, cw: bool,
                      preference: list[str], save_one: list[int] | None = None,
                      precision_target: str | None = None, cache: dict | None = None) -> list[ModelInstance] | None:
    """Steps 05.03-05.04 for `n` wounds sharing one profile variant. Returns the precision group.
    save_one: re-rolls left for "re-roll one saving throw" (shared by the pool's variants).
    precision_target: character model (or model type) [PRECISION] attacks go to first (else the
    first character)."""
    groups = _groups(cache, target, stats, ra, ch, cw, preference)
    precision_group = None
    if ra.precision:
        chars = [g for g in groups if g[0].is_character]
        precision_group = precision_pick(chars, lambda g: g[0].name, precision_target) or (
            chars[0] if chars else None)
        if precision_group:
            groups = [precision_group] + [g for g in groups if g is not precision_group]
    saves = sorted(d6(rng) for _ in range(n))
    gi, model = 0, None
    profiles = {}  # id(stats) -> (AP, save modifier, damage): fixed for this attack and variant
    for r in saves:
        # the model being allocated to stays the pick until destroyed (it is the group's wounded one)
        if model is None or model.wounds_left <= 0:
            model = None
            while gi < len(groups) and (model := _pick(groups[gi])) is None:
                gi += 1
            if model is None:
                break  # unit destroyed: excess attacks are lost
        st = stats[model.name]
        prof = profiles.get(id(st))
        if prof is None:
            prof = profiles[id(st)] = (ra.ap(st, ch, cw), ra.total_save_mod(st), ra.damage(st, ch, cw))
        ap, smod, dmg = prof
        failed = save_fails(ap, smod, st, r)
        # Q7: a save re-roll is used in context, against the group the result is resolved on.
        if failed and (st.save_reroll in ("failed", "all") or (st.save_reroll == "ones" and r == 1)):
            failed = save_fails(ap, smod, st, d6(rng))
        elif failed and st.save_reroll == "one" and save_one and save_one[0] > 0:
            save_one[0] -= 1
            failed = save_fails(ap, smod, st, d6(rng))
        if failed:
            _lose_wounds(rng, model, dmg.roll(rng), st.fnp)
    return precision_group


def resolve_pool(rng: random.Random, pool: AttackPool, target: Unit, fish: bool,
                 preference: list[str], precision_target: str | None = None) -> int:
    """Resolve one pool of identical attacks against `target` (mutates wounds). Returns hazard rolls."""
    ra = pool.ra
    if not target.alive:
        return 0
    for m in target.models:
        m.bonus_wounds = pool.stats[m.name].W - m.profile.W
    n_attacks = sum(ra.attacks.roll(rng) for _ in range(pool.n_weapons))

    # 1. Hit rolls -> wound dice tagged with "came from a critical hit"
    wound_dice: list[bool] = []
    auto_wounds = 0
    if ra.auto_hit:
        wound_dice = [False] * n_attacks
    else:
        classify = hit_classifier(ra)
        for o in _roll_many(rng, n_attacks, classify, ra.hit_reroll, fish):
            if o == CRIT:
                if ra.lethal:
                    auto_wounds += 1
                else:
                    wound_dice.append(True)
                if ra.sustained:
                    wound_dice += [False] * ra.sustained.roll(rng)
            elif o == SUCCESS:
                wound_dice.append(False)

    # 2. Wound rolls (T read now: it can change once bodyguards die, 19.02)
    classify = wound_classifier(ra, ra.toughness(target))
    wounds: Counter = Counter({(True, False): auto_wounds})
    for from_crit, o in zip(wound_dice, _roll_many(rng, len(wound_dice), classify, ra.wound_reroll, fish)):
        if o != FAIL:
            wounds[(from_crit, o == CRIT)] += 1

    # 3-4. Saves and damage, one attack pool per profile variant (05.03.02); devastating
    # critical wounds skip saves and become mortal wounds after all normal damage.
    precision_group = None
    devastating: list[tuple[bool, bool]] = []
    variants = sorted(wounds, key=lambda k: (not k[1], not k[0]))  # critical pools first
    save_one = [1]
    for ch, cw in variants:
        n = wounds[(ch, cw)]
        if not n:
            continue
        if cw and ra.devastating:
            devastating += [(ch, cw)] * n
            continue
        if not ra.has_crit_variants:  # single pool: merge all non-devastating wounds
            n = sum(v for k, v in wounds.items() if not (k[1] and ra.devastating))
            precision_group = _saves_and_damage(rng, ra, pool.stats, target, n, False, False, preference, save_one,
                                                precision_target, pool.groups_cache)
            break
        pg = _saves_and_damage(rng, ra, pool.stats, target, n, ch, cw, preference, save_one, precision_target,
                               pool.groups_cache)
        precision_group = precision_group or pg

    for ch, cw in devastating:  # 24.10: D mortal wounds, max one model each
        model = _mortal_target(target, precision_group)
        if model is None:
            break
        st = pool.stats[model.name]
        _lose_wounds(rng, model, ra.damage(st, ch, cw).roll(rng), st.fnp_mortal)

    return pool.n_weapons if ra.hazardous else 0


def _hazard_fails(rng, mod: int) -> bool:
    r = d6(rng)
    return r == 1 or r + mod <= 2


def simulate(pools: list[AttackPool], target: Unit, attacker_all_monster_vehicle: bool = False,
             trials: int = 10000, seed: int | None = None, fish: bool = False,
             preference: list[str] = (), precision_target: str | None = None) -> SimResult:
    """Pools are resolved in list order, damage carrying over from one pool to the next."""
    rng = random.Random(seed)
    kills, wounds = Counter(), Counter()
    survived = Counter()
    wipes, hazard_mw = 0, 0
    start = len(target.alive)
    snapshot = [(m.wounds_lost, m.bonus_wounds) for m in target.models]
    preference = list(preference)
    for _ in range(trials):
        for m, (lost, bonus) in zip(target.models, snapshot):
            m.wounds_lost, m.bonus_wounds = lost, bonus
        before = sum(m.wounds_lost for m in target.models)
        for p in pools:
            for _ in range(resolve_pool(rng, p, target, fish, preference, precision_target)):  # 06.03
                if _hazard_fails(rng, p.ra.hazard_mod):
                    hazard_mw += 3 if attacker_all_monster_vehicle else 1
        kills[start - len(target.alive)] += 1
        wounds[sum(m.wounds_lost for m in target.models) - before] += 1
        wipes += not target.alive
        survived.update(m.name for m in target.alive)
    for m, (lost, bonus) in zip(target.models, snapshot):
        m.wounds_lost, m.bonus_wounds = lost, bonus
    return SimResult(trials=trials, kills=kills, wounds=wounds, wipes=wipes,
                     hazard_mortals=hazard_mw / trials,
                     alive={m.name: survived[m.name] / trials for m in target.models})

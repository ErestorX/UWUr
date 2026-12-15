"""Vectorised Monte-Carlo resolution (NumPy): every trial at once, one array row per trial.

Same rules as the reference implementation (simulate.py, one trial at a time): hit and wound rolls
with re-rolls, critical hits, Sustained / Lethal Hits, the target's T read when wound rolls are
made (19.02), allocation groups and order (05.03: wounded groups first, characters last, the
defender's preference, the precision target), saves resolved lowest-first (05.04) with save
re-rolls, random damage, Feel No Pain, Devastating Wounds as mortal wounds after normal damage
(24.10, one model each), Hazardous (06.03), damage carried over from one pool to the next.

Random numbers differ from the reference implementation (results agree statistically, see
tests/test_vsim.py). One simplification: with "re-roll one Wound roll" and critical-hit dependent
profiles, the re-rolled die is a random failed one rather than the first in hit order.
"""
from collections import Counter

import numpy as np

from ..army import Unit
from .analytic import CRIT, FAIL, SUCCESS, hit_classifier, p_unsaved, wound_classifier
from .resolve import apply_characteristic
from .simulate import AttackPool, SimResult, instance_rank, preference_rank

NONE = 99  # a characteristic of '-' (no save / no invulnerable save): never reached by a D6


# --------------------------------------------------------------------------- sampling helpers
class Sampler:
    """Draws from a discrete distribution {value: probability}."""

    def __init__(self, dist: dict[int, float]):
        items = sorted(dist.items())
        self.values = np.array([v for v, _ in items], dtype=np.int64)
        self.cum = np.cumsum([p for _, p in items])
        self.cum[-1] = 1.0
        self.fixed = len(items) == 1

    def draw(self, rng, shape) -> np.ndarray:
        if self.fixed:
            return np.full(shape, self.values[0], dtype=np.int64)
        return self.values[np.searchsorted(self.cum, rng.random(shape), side="right")]


def d6(rng, shape) -> np.ndarray:
    return rng.integers(1, 7, size=shape)


def _ragged_sum(rng, sampler: Sampler, counts: np.ndarray) -> np.ndarray:
    """Per row, the sum of `counts[row]` draws."""
    top = int(counts.max(initial=0))
    if not top:
        return np.zeros(len(counts), dtype=np.int64)
    draws = sampler.draw(rng, (len(counts), top))
    return np.where(np.arange(top) < counts[:, None], draws, 0).sum(axis=1)


def _outcomes(table: np.ndarray, rolls: np.ndarray) -> np.ndarray:
    """Outcome of each die: table is (7,) for every row, or (rows, 7) per row."""
    if table.ndim == 1:
        return table[rolls]
    return np.take_along_axis(table, rolls, axis=1)


def _roll_dice(rng, counts: np.ndarray, table: np.ndarray, reroll: str | None, fish: bool):
    """Dice per row (`counts`), classified FAIL / SUCCESS / CRIT, with re-rolls. Returns the outcome
    matrix and its mask of real dice."""
    rows = len(counts)
    top = int(counts.max(initial=0))
    mask = np.arange(top) < counts[:, None]
    rolls = d6(rng, (rows, top))
    out = _outcomes(table, rolls)
    if reroll and top:
        if reroll == "one":  # a single failed die per row
            fail = (out == FAIL) & mask
            has = fail.any(axis=1)
            # which failed die is irrelevant for counting (dice are identical): a random one
            pick = np.argmax(fail * rng.random((rows, top)), axis=1)
            again = _outcomes(table[has] if table.ndim == 2 else table, d6(rng, (int(has.sum()), 1)))[:, 0]
            out[np.nonzero(has)[0], pick[has]] = again
        else:
            if reroll == "ones":
                redo = rolls == 1
            elif reroll == "le2":
                redo = (rolls <= 2) & (out == FAIL)
            else:  # "failed" / "all"
                redo = out == FAIL
                if reroll == "all" and fish:
                    redo |= out == SUCCESS
            redo &= mask
            if redo.any():
                fresh = _outcomes(table, d6(rng, (rows, top)))
                out = np.where(redo, fresh, out)
    return out, mask


def _table(classify) -> np.ndarray:
    return np.array([FAIL] + [classify(r) for r in range(1, 7)], dtype=np.int8)


# --------------------------------------------------------------------------- target state
class TargetState:
    """The target unit in every trial: wounds lost per model (trials x models); models destroyed
    before (ModelInstance.destroyed) stay out."""

    def __init__(self, unit: Unit, trials: int):
        self.unit = unit
        self.models = list(unit.models)
        self.trials = trials
        self.names = [m.name for m in self.models]
        self.types = [m.type for m in self.models]
        self.is_char = np.array([m.is_character for m in self.models])
        self.guard = np.array([bool(unit.bodyguard) and m.component == unit.bodyguard for m in self.models])
        self.T = np.array([m.stat("T") for m in self.models], dtype=np.int64)
        self.pos = np.arange(len(self.models))
        self.lost = np.tile(np.array([m.wounds_lost for m in self.models], dtype=np.int64), (trials, 1))
        self.W = np.array([m.profile.W + m.bonus_wounds for m in self.models], dtype=np.int64)
        self.gone = np.array([m.destroyed for m in self.models], dtype=bool)

    def alive(self) -> np.ndarray:
        return (self.lost < self.W) & ~self.gone

    def toughness(self) -> np.ndarray:
        """19.02 per trial: highest T among living bodyguard models, else among the living."""
        alive = self.alive()
        guards = alive & self.guard
        use = np.where(guards.any(axis=1, keepdims=True), guards, alive)
        use = np.where(use.any(axis=1, keepdims=True), use, True)  # all dead: any value
        return np.where(use, self.T, np.iinfo(np.int64).min).max(axis=1)


# --------------------------------------------------------------------------- saves and damage
class _Profiles:
    """Per-model save / damage profile for one attack variant (crit hit / crit wound)."""

    def __init__(self, ra, stats: dict, names: list[str], ch: bool, cw: bool):
        cache: dict[int, int] = {}
        self.samplers: list[Sampler] = []
        idx, ap, smod, sv, insv, fnp_fail, reroll = [], [], [], [], [], [], []
        for n in names:
            st = stats[n]
            if id(st) not in cache:
                cache[id(st)] = len(self.samplers)
                self.samplers.append(Sampler(ra.damage(st, ch, cw).dist()))
            idx.append(cache[id(st)])
            ap.append(ra.ap(st, ch, cw))
            smod.append(ra.total_save_mod(st))
            sv.append(NONE if st.Sv is None else st.Sv)
            insv.append(NONE if st.InSv is None else st.InSv)
            fnp_fail.append(1.0 if st.fnp is None else (st.fnp - 1) / 6)
            reroll.append(st.save_reroll or "")
        self.sampler_idx = np.array(idx)
        self.ap, self.smod = np.array(ap), np.array(smod)
        self.Sv, self.InSv = np.array(sv), np.array(insv)
        self.fnp_fail = np.array(fnp_fail)
        self.reroll = np.array(reroll, dtype=object)

    def fails(self, model: np.ndarray, r: np.ndarray) -> np.ndarray:
        """05.04 per die: True if the save fails (the attack inflicts damage)."""
        inv = r >= self.InSv[model]
        armour = r + self.ap[model] + self.smod[model] >= self.Sv[model]
        return (r == 1) | ~(inv | armour)

    def damage(self, rng, model: np.ndarray) -> np.ndarray:
        out = np.zeros(len(model), dtype=np.int64)
        for i, s in enumerate(self.samplers):
            sel = self.sampler_idx[model] == i
            if sel.any():
                out[sel] = s.draw(rng, int(sel.sum()))
        return out


def _lose(rng, st: TargetState, rows: np.ndarray, model: np.ndarray, dmg: np.ndarray, p_fail: np.ndarray) -> None:
    """Each damage point is lost unless Feel No Pain succeeds; points past the model's last wound
    are lost (overkill)."""
    if not len(rows):
        return
    failed = np.where(p_fail >= 1.0, dmg, rng.binomial(dmg, np.minimum(p_fail, 1.0)))
    left = st.W[model] - st.lost[rows, model]
    st.lost[rows, model] += np.minimum(failed, left)


def _groups(ra, stats, st: TargetState, ch: bool, cw: bool, preference: list[str]):
    """Fixed part of 05.03 for this attack: each model's group, and the groups' rank (defender's
    preference, then worst save against this attack first); characters are ranked by preference."""
    keys: dict[tuple, int] = {}
    group = np.zeros(len(st.models), dtype=np.int64)
    first: dict[int, int] = {}
    for i, m in enumerate(st.models):
        if m.is_character:
            group[i] = -1 - i  # each character is its own group
            continue
        s = stats[m.name]
        g = keys.setdefault((s.W, s.Sv, s.InSv), len(keys))
        group[i] = g
        first.setdefault(g, i)
    rank = np.zeros(len(st.models), dtype=np.float64)
    for g, i in first.items():
        pref = min(preference_rank(preference, st.names[j]) for j in range(len(st.models)) if group[j] == g)
        s = stats[st.names[i]]
        rank[group == g] = pref * 10 - p_unsaved(ra.ap(s, ch, cw), ra.total_save_mod(s), s)
    for i, m in enumerate(st.models):
        if m.is_character:
            rank[i] = preference_rank(preference, st.names[i])
    # groups tied on rank keep their first-appearance order and stay together
    gfirst = np.array([first.get(g, i) if g >= 0 else i for i, g in enumerate(group)])
    # within a group: the models named in the preference first, in that order
    inst = np.array([instance_rank(preference, n) for n in st.names])
    return group, rank, gfirst, inst


def _order(st: TargetState, group: np.ndarray, rank: np.ndarray, gfirst: np.ndarray, inst: np.ndarray,
           precision: np.ndarray | None) -> np.ndarray:
    """Per trial, the models in allocation order (dead ones last): wounded groups first, then by
    rank; characters after the bodyguard (wounded first); within a group the wounded model first,
    then the models named in the preference, then by position. A precision target goes first."""
    alive = st.alive()
    wounded = alive & (st.lost > 0)
    # a group is wounded if one of its living models is
    gw = np.zeros_like(wounded)
    for g in np.unique(group):
        cols = group == g
        gw[:, cols] = wounded[:, cols].any(axis=1, keepdims=True)
    T, M = alive.shape
    keys = [np.broadcast_to(st.pos, (T, M)),                      # last key: position
            np.broadcast_to(inst, (T, M)),                         # models named in the preference
            ~wounded,                                              # wounded model first in its group
            np.broadcast_to(gfirst, (T, M)),                       # one group at a time
            np.broadcast_to(rank, (T, M)),                         # group rank
            ~gw,                                                   # wounded groups first
            np.broadcast_to(st.is_char, (T, M))]                   # characters after bodyguard
    if precision is not None:
        keys.append(st.pos[None, :] != precision[:, None])        # precision target first
    keys.append(~alive)                                           # dead models last
    return np.lexsort(keys, axis=1)


def _precision_model(st: TargetState, rank: np.ndarray, target: str | None) -> np.ndarray:
    """Per trial, the character model [PRECISION] attacks go to: the named model, else one of the
    named model type, else the first character in allocation order (wounded first); -1 when no
    character is alive."""
    alive = st.alive()
    chars = alive & st.is_char
    wounded = st.lost > 0
    T, M = alive.shape
    exact = np.array([n == target for n in st.names]) if target else np.zeros(M, bool)
    named = exact | (np.array([t == target for t in st.types]) if target else np.zeros(M, bool))
    keys = [np.broadcast_to(st.pos, (T, M)), np.broadcast_to(rank, (T, M)), ~wounded,
            np.broadcast_to(~exact, (T, M)), np.broadcast_to(~named, (T, M)), ~chars]
    pick = np.lexsort(keys, axis=1)[:, 0]
    return np.where(chars.any(axis=1), pick, -1)


def _saves_and_damage(rng, ra, stats, st: TargetState, n: np.ndarray, ch: bool, cw: bool, preference,
                      save_one: np.ndarray, precision_target) -> np.ndarray:
    """05.03-05.04 for n[t] wounds per trial sharing one profile variant. Returns the precision
    model per trial (-1: none)."""
    rows_all = np.arange(st.trials)
    group, rank, gfirst, inst = _groups(ra, stats, st, ch, cw, preference)
    precision = _precision_model(st, rank, precision_target) if ra.precision else np.full(st.trials, -1)
    order = _order(st, group, rank, gfirst, inst, precision if ra.precision else None)
    n_alive = st.alive().sum(axis=1)
    prof = _Profiles(ra, stats, st.names, ch, cw)
    top = int(n.max(initial=0))
    saves = np.sort(np.where(np.arange(top) < n[:, None], d6(rng, (st.trials, top)), 7), axis=1)
    ptr = np.zeros(st.trials, dtype=np.int64)
    for k in range(top):
        act = (k < n) & (ptr < n_alive)
        if not act.any():
            break
        rows = rows_all[act]
        model = order[rows, ptr[act]]
        r = saves[rows, k]
        failed = prof.fails(model, r)
        rr = prof.reroll[model]
        redo = failed & ((rr == "failed") | (rr == "all") | ((rr == "ones") & (r == 1)))
        one = failed & ~redo & (rr == "one") & (save_one[rows] > 0)
        save_one[rows[one]] -= 1
        redo |= one
        if redo.any():
            failed[redo] = prof.fails(model[redo], d6(rng, int(redo.sum())))
        hit = rows[failed]
        if len(hit):
            m = model[failed]
            _lose(rng, st, hit, m, prof.damage(rng, m), prof.fnp_fail[m])
        dead = st.lost[rows, model] >= st.W[model]
        ptr[rows[dead]] += 1
    return precision


def _mortal_targets(st: TargetState, precision: np.ndarray) -> np.ndarray:
    """06.02 per trial: the precision character if alive, else a wounded non-character, a
    non-character, a wounded character, a character (in unit order); -1 if none."""
    alive = st.alive()
    T, M = alive.shape
    keys = [np.broadcast_to(st.pos, (T, M)), ~(st.lost > 0), np.broadcast_to(st.is_char, (T, M)), ~alive]
    pick = np.lexsort(keys, axis=1)[:, 0]
    rows = np.arange(T)
    prec_ok = (precision >= 0) & alive[rows, np.maximum(precision, 0)]
    pick = np.where(prec_ok, precision, pick)
    return np.where(alive.any(axis=1), pick, -1)


# --------------------------------------------------------------------------- a pool
def resolve_pool(rng, pool: AttackPool, st: TargetState, fish: bool, preference: list[str],
                 precision_target: str | None = None) -> np.ndarray:
    """Resolve one pool against the target in every trial (updates st.lost). Returns the number
    of Hazardous tests per trial."""
    ra = pool.ra
    T = st.trials
    st.W = np.array([pool.stats[n].W for n in st.names], dtype=np.int64)
    live = st.alive().any(axis=1)
    attacks = Sampler(ra.attacks.dist())
    n_att = np.where(live, attacks.draw(rng, (T, pool.n_weapons)).sum(axis=1), 0)

    # 1. hits -> wound dice from critical hits / from other hits, automatic wounds (Lethal Hits)
    zeros = np.zeros(T, dtype=np.int64)
    if ra.auto_hit:
        crit_dice, norm_dice, auto = zeros, n_att, zeros
    else:
        out, mask = _roll_dice(rng, n_att, _table(hit_classifier(ra)), ra.hit_reroll, fish)
        crits = ((out == CRIT) & mask).sum(axis=1)
        succ = ((out == SUCCESS) & mask).sum(axis=1)
        extra = _ragged_sum(rng, Sampler(ra.sustained.dist()), crits) if ra.sustained else zeros
        auto = crits if ra.lethal else zeros
        crit_dice = zeros if ra.lethal else crits
        norm_dice = succ + extra

    # 2. wound rolls, T per trial (it changes once bodyguards die)
    raw_t = st.toughness()
    values, inverse = np.unique(raw_t, return_inverse=True)
    tables = np.stack([_table(wound_classifier(ra, apply_characteristic("T", int(v), ra.t_mods))) for v in values])
    per_row = tables[inverse]
    both = crit_dice + norm_dice
    out, mask = _roll_dice(rng, both, per_row, ra.wound_reroll, fish)
    from_crit = np.arange(out.shape[1]) < crit_dice[:, None]  # crit-tagged dice first in each row
    wounds = {}
    for ch in (True, False):
        tag = from_crit if ch else ~from_crit
        wounds[(ch, True)] = ((out == CRIT) & mask & tag).sum(axis=1)
        wounds[(ch, False)] = ((out == SUCCESS) & mask & tag).sum(axis=1)
    wounds[(True, False)] = wounds[(True, False)] + auto

    # 3-4. saves and damage per profile variant (05.03.02); devastating critical wounds become
    # mortal wounds after all normal damage
    precision = np.full(T, -1)
    save_one = np.ones(T, dtype=np.int64)
    devastating: list[tuple[tuple[bool, bool], np.ndarray]] = []
    for ch, cw in sorted(wounds, key=lambda k: (not k[1], not k[0])):
        n = wounds[(ch, cw)]
        if not n.any():
            continue
        if cw and ra.devastating:
            devastating.append(((ch, cw), n))
            continue
        if not ra.has_crit_variants:  # single pool: every non-devastating wound together
            n = sum(v for k, v in wounds.items() if not (k[1] and ra.devastating))
            precision = _saves_and_damage(rng, ra, pool.stats, st, n, False, False, preference, save_one,
                                          precision_target)
            break
        pg = _saves_and_damage(rng, ra, pool.stats, st, n, ch, cw, preference, save_one, precision_target)
        precision = np.where(precision >= 0, precision, pg)

    for (ch, cw), n in devastating:  # 24.10: D mortal wounds, max one model each
        prof = _Profiles(ra, pool.stats, st.names, ch, cw)
        fnp_mortal = np.array([1.0 if pool.stats[nm].fnp_mortal is None else (pool.stats[nm].fnp_mortal - 1) / 6
                               for nm in st.names])
        for k in range(int(n.max(initial=0))):
            model = _mortal_targets(st, precision)
            act = (k < n) & (model >= 0)
            if not act.any():
                break
            rows, m = np.nonzero(act)[0], model[act]
            _lose(rng, st, rows, m, prof.damage(rng, m), fnp_mortal[m])

    return np.where(live, pool.n_weapons, 0) if ra.hazardous else zeros


def hazard_fails(rng, tests: np.ndarray, mod: int) -> np.ndarray:
    """06.03: a test fails on a 1, or when the modified result is 2 or less."""
    p = sum(1 for r in range(1, 7) if r == 1 or r + mod <= 2) / 6
    return rng.binomial(tests, p) if p else np.zeros_like(tests)


# --------------------------------------------------------------------------- a whole attack
def simulate(pools: list[AttackPool], target: Unit, attacker_all_monster_vehicle: bool = False,
             trials: int = 10000, seed: int | None = None, fish: bool = False,
             preference: list[str] = (), precision_target: str | None = None) -> SimResult:
    """Pools are resolved in list order, damage carrying over from one pool to the next."""
    rng = np.random.default_rng(seed)
    st = TargetState(target, trials)
    start_alive = st.alive().sum(axis=1)
    start_lost = st.lost.sum(axis=1)
    hazard = np.zeros(trials, dtype=np.int64)
    preference = list(preference)
    for p in pools:
        tests = resolve_pool(rng, p, st, fish, preference, precision_target)
        hazard += hazard_fails(rng, tests, p.ra.hazard_mod) * (3 if attacker_all_monster_vehicle else 1)
    alive = st.alive()
    kills = start_alive - alive.sum(axis=1)
    wounds = st.lost.sum(axis=1) - start_lost
    return SimResult(trials=trials, kills=Counter(kills.tolist()), wounds=Counter(wounds.tolist()),
                     wipes=int((~alive.any(axis=1)).sum()), hazard_mortals=float(hazard.mean()),
                     alive=dict(zip(st.names, alive.mean(axis=0).tolist())))

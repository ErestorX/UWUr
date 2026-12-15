"""Closed-form expected values for a resolved attack (classic mathhammer).

Exact per-die probabilities (with re-rolls, criticals, Sustained/Lethal/Devastating, and
critical-dependent AP/D), and expected damage. "Capped" damage assumes each failed save lands
on a fresh model of the primary allocation group (no carry-over), which is what most
calculators report; use uwur.engine.simulate for exact kill distributions.
"""
from dataclasses import dataclass
from math import comb, prod

from .resolve import DefenderStats, ResolvedAttack, wound_target

FAIL, SUCCESS, CRIT = 0, 1, 2


def die_probs(classify, reroll: str | None, fish: bool = False) -> tuple[float, float, float]:
    """P(fail), P(success, non-critical), P(critical) for one D6 with an optional re-roll."""

    def wants_reroll(r: int, outcome: int) -> bool:
        if reroll == "ones":
            return r == 1
        if reroll == "le2":
            return r <= 2 and outcome == FAIL
        if reroll in ("failed", "all"):
            return outcome == FAIL or (reroll == "all" and fish and outcome == SUCCESS)
        return False

    p = [0.0, 0.0, 0.0]
    for r in range(1, 7):
        o = classify(r)
        if wants_reroll(r, o):
            for r2 in range(1, 7):
                p[classify(r2)] += 1 / 36
        else:
            p[o] += 1 / 6
    return p[FAIL], p[SUCCESS], p[CRIT]


def hit_classifier(ra: ResolvedAttack):
    def classify(r: int) -> int:
        if ra.snap:
            return SUCCESS if r >= ra.snap_hit_on else FAIL
        if r <= ra.hit_fail_max:  # unmodified 1 (or 1-3 / 1-5 for Indirect Fire) fails
            return FAIL
        if r >= ra.crit_hit:
            return CRIT
        return SUCCESS if r + ra.hit_mod >= ra.skill else FAIL
    return classify


def wound_classifier(ra: ResolvedAttack, T: int):
    need = wound_target(ra.S, T)

    def classify(r: int) -> int:
        if r == 1:
            return FAIL
        if r >= ra.crit_wound:
            return CRIT
        return SUCCESS if r + ra.wound_mod >= need else FAIL
    return classify


def save_fails(ap: int, save_mod: int, d: DefenderStats, r: int) -> bool:
    """05.04 Check Save Roll: True if the attack inflicts damage."""
    if r == 1:
        return True
    if d.InSv is not None and r >= d.InSv:  # invulnerable save uses the unmodified result
        return False
    if d.Sv is not None and r + ap + save_mod >= d.Sv:
        return False
    return True


def p_unsaved(ap: int, save_mod: int, d: DefenderStats) -> float:
    """P(one save roll inflicts damage), with the defender's re-roll if any."""
    p = 0.0
    for r in range(1, 7):
        if not save_fails(ap, save_mod, d, r):
            continue
        if d.save_reroll in ("failed", "all") or (d.save_reroll == "ones" and r == 1):
            p += sum(save_fails(ap, save_mod, d, r2) for r2 in range(1, 7)) / 36
        else:
            p += 1 / 6
    return p


@dataclass
class Expectation:
    """Expected numbers along the attack sequence, for one pool or summed over pools."""
    attacks: float
    hits: float
    crit_hits: float
    wounds: float
    crit_wounds: float
    unsaved: float
    mortal_wounds: float  # from Devastating Wounds, after the one-model cap, after FNP
    damage: float  # normal damage after FNP, no overkill cap
    damage_capped: float  # normal damage after FNP, capped at the target model's W per attack

    @property
    def total(self) -> float:
        return self.damage_capped + self.mortal_wounds

    def __add__(self, other: "Expectation") -> "Expectation":
        return Expectation(*(a + b for a, b in zip(vars(self).values(), vars(other).values())))


def single_reroll(n: float, probs: tuple[float, float, float], reroll: str | None, classify,
                  ) -> tuple[float, float]:
    """Per-attack (success, critical) probabilities when ONE failed die of n may be re-rolled."""
    pf, ps, pc = probs
    if reroll != "one" or n <= 0:
        return ps, pc
    p_any = 1 - (1 - pf) ** n
    _, rs, rc = die_probs(classify, None)
    return ps + p_any * rs / n, pc + p_any * rc / n


def expected(ra: ResolvedAttack, n_weapons: int, T: int, d: DefenderStats,
             fish_for_crits: bool = False) -> Expectation:
    """Closed-form expected values of n_weapons copies of a resolved attack against one model
    profile (the target's first allocation group): no overkill across models, see the simulation."""
    attacks = ra.attacks.mean() * n_weapons
    if ra.auto_hit:
        ph, pc = 1.0, 0.0
    else:
        hc = hit_classifier(ra)
        probs = die_probs(hc, ra.hit_reroll, fish_for_crits)
        ph, pc = single_reroll(attacks, probs, ra.hit_reroll, hc)
    crit_hits = attacks * pc
    extra_hits = crit_hits * (ra.sustained.mean() if ra.sustained else 0.0)
    auto_wounds = crit_hits if ra.lethal else 0.0
    rolls_from_crit = 0.0 if ra.lethal else crit_hits  # wound rolls made by critical hits
    rolls_normal = attacks * ph + extra_hits  # Sustained extra hits are not critical hits

    wc = wound_classifier(ra, T)
    pw, pcw = single_reroll(rolls_from_crit + rolls_normal, die_probs(wc, ra.wound_reroll, fish_for_crits),
                            ra.wound_reroll, wc)
    # Wounds by (from critical hit, critical wound) -- they can have different AP/D (05.03.02)
    cats = {(True, False): auto_wounds + rolls_from_crit * pw,
            (True, True): rolls_from_crit * pcw,
            (False, False): rolls_normal * pw,
            (False, True): rolls_normal * pcw}
    keep = 1.0 if d.fnp is None else (d.fnp - 1) / 6  # P(a wound is actually lost)
    keep_mw = 1.0 if d.fnp_mortal is None else (d.fnp_mortal - 1) / 6

    unsaved = dmg = dmg_cap = mortals = 0.0
    saves = {}  # variant -> (save rolls, P(unsaved))
    for (ch, cw), n in cats.items():
        if n and not (cw and ra.devastating):
            saves[(ch, cw)] = (n, p_unsaved(ra.ap(d, ch, cw), ra.total_save_mod(d), d))
    rescued = {}
    if d.save_reroll == "one" and saves:
        # one failed saving throw of the pool re-rolled: P(any failed) x P(the re-roll passes),
        # shared between the variants by their failed saves
        failed = sum(n * f for n, f in saves.values())
        p_any = 1 - prod((1 - f) ** n for n, f in saves.values())
        rescued = {k: p_any * (n * f / failed) * (1 - f) for k, (n, f) in saves.items()} if failed else {}
    for (ch, cw), n in cats.items():
        if not n:
            continue
        dist = ra.damage(d, ch, cw).dist()
        if cw and ra.devastating:
            # D mortal wounds, but they can damage at most one model (24.10); FNP per wound.
            mortals += n * sum(p * _expected_lost_capped(v, d.W, keep_mw) for v, p in dist.items())
            continue
        u = n * saves[(ch, cw)][1] - rescued.get((ch, cw), 0.0)
        unsaved += u
        dmg += u * sum(v * p for v, p in dist.items()) * keep
        dmg_cap += u * sum(min(v, d.W) * p for v, p in dist.items()) * keep
    crit_wounds = cats[(True, True)] + cats[(False, True)]
    return Expectation(attacks=attacks, hits=attacks * (ph + pc) + extra_hits, crit_hits=crit_hits,
                       wounds=sum(cats.values()), crit_wounds=crit_wounds, unsaved=unsaved,
                       mortal_wounds=mortals, damage=dmg, damage_capped=dmg_cap)


def _expected_lost_capped(n: int, cap: int, p: float) -> float:
    """E[min(Binomial(n, p), cap)]."""
    return sum(min(k, cap) * comb(n, k) * p ** k * (1 - p) ** (n - k) for k in range(n + 1))

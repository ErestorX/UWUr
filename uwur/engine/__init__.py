"""Mathhammer engine: resolve a unit's attacks against a target unit.

    m = Matchup(attacker, target, ["Bolt Rifle:Focused Fire", "Bolt Pistol"], Situation(...))
    m.expected()          # closed-form expected values
    m.simulate(20000)     # Monte-Carlo kill distribution
"""
from dataclasses import dataclass

from ..army import Unit
from .analytic import Expectation, expected
from .resolve import RulesConfig, Situation, apply_static_characteristics, defender_stats, resolve_attack
from .simulate import AttackPool, SimResult, allocation_groups
from .vsim import simulate  # vectorised (NumPy); simulate.simulate is the one-trial-at-a-time reference

__all__ = ["Matchup", "Situation", "RulesConfig", "Expectation", "SimResult"]


def _pool_key(ra):
    """04.03.01 identical attacks: same characteristics and same applicable abilities/rules."""
    return (ra.weapon.name, ra.model.component, str(ra.attacks), ra.skill, ra.auto_hit, ra.S,
            ra.base_AP, str(ra.base_D), repr(ra.ap_mods), repr(ra.d_mods), repr(ra.crit_mods),
            ra.hit_mod, ra.wound_mod, ra.save_mod, ra.hit_reroll, ra.wound_reroll, ra.crit_hit,
            ra.crit_wound, ra.lethal, str(ra.sustained), ra.devastating, ra.precision, ra.snap,
            ra.hit_fail_max)


def in_range(ra, distance: float | None) -> bool:
    """04.01: a ranged attack reaches a target within its (modified) Range; distance None = in range."""
    return distance is None or ra.range is None or distance <= ra.range


def one_weapon_type(attacks: list) -> list:
    """24.07: each model (excluding MONSTER/VEHICLE models) shoots either its [CLOSE-QUARTERS]
    weapons or its other ranged weapons: among the selected weapons that can make their attacks,
    the type it has more of, its other weapons on a tie. Selecting a single type picks it."""
    by_model: dict[int, list] = {}
    for ra in attacks:
        if ra.range is not None and not {"MONSTER", "VEHICLE"} & ra.model.keywords:
            by_model.setdefault(id(ra.model), []).append(ra)
    dropped: set[int] = set()
    for ras in by_model.values():
        cq = [ra for ra in ras if ra.close_quarters]
        other = [ra for ra in ras if not ra.close_quarters]
        if cq and other:
            dropped |= {id(ra) for ra in (other if len(cq) > len(other) else cq)}
    return [ra for ra in attacks if id(ra) not in dropped]


@dataclass
class Matchup:
    """A unit attacking another with some weapons in a situation. Building it applies both units'
    static characteristics for this matchup (Storm Shield +1 W...)."""
    attacker: Unit
    target: Unit
    weapons: list[str]  # "Weapon name" or "Weapon name:Profile name"
    situation: Situation

    def __post_init__(self) -> None:
        # Models' own characteristics (Storm Shield +1 W...): unit wounds, strength, T (19.02).
        apply_static_characteristics(self.attacker, self.target, self.situation, "attacker")
        apply_static_characteristics(self.target, self.attacker, self.situation, "target")

    def pools(self) -> list[AttackPool]:
        """04.03 Gather Attack Dice: one pool per set of identical attacks."""
        attacks = []
        for sel in self.weapons:
            wname, _, pname = sel.partition(":")
            # A model can carry several copies of a weapon (e.g. a vehicle with 4 Big Shootas).
            for model, weapon in ((m, w) for m in self.attacker.alive for w in m.weapons if w.name == wname):
                profile = weapon.profile(pname or None, melee=self.situation.phase == "fight")
                ra = resolve_attack(self.attacker, model, profile, self.target, self.situation)
                if in_range(ra, self.situation.distance) and not ra.cannot_target:
                    attacks.append(ra)
        pools: dict[tuple, AttackPool] = {}
        for ra in one_weapon_type(attacks):
            key = _pool_key(ra)
            if key in pools:
                pools[key].n_weapons += 1
            else:
                stats = {m.name: defender_stats(self.target, m, ra.weapon, self.attacker, self.situation)
                         for m in self.target.models}
                pools[key] = AttackPool(ra, 1, stats)
        out = list(pools.values())
        order = self.situation.pool_order
        if order:  # the attacker's chosen resolution order (sorted() is stable: same id stays together)
            out.sort(key=lambda p: order.index(p.id) if p.id in order else len(order))
        return out

    def expected(self) -> Expectation:
        """Expected values against the first allocation group of each pool (05.03 order)."""
        total = None
        for pool in self.pools():
            T = pool.ra.toughness(self.target)
            groups = allocation_groups(self.target, pool.stats, pool.ra, False, False,
                                       self.situation.allocation)
            primary = groups[0][0]
            e = expected(pool.ra, pool.n_weapons, T, pool.stats[primary.name],
                         self.situation.config.fish_for_crits)
            total = e if total is None else total + e
        return total

    def simulate(self, trials: int = 10000, seed: int | None = None) -> SimResult:
        mv = all({"MONSTER", "VEHICLE"} & m.keywords for m in self.attacker.alive)
        return simulate(self.pools(), self.target, mv, trials, seed,
                        self.situation.config.fish_for_crits, self.situation.allocation,
                        self.situation.precision_target)

    def report(self) -> str:
        lines = []
        for p in self.pools():
            ra = p.ra
            first = allocation_groups(self.target, p.stats, ra, False, False, self.situation.allocation)
            st = p.stats[first[0][0].name]
            lines.append(f"  {p.n_weapons} x {ra.weapon.name}: A {ra.attacks} | "
                         f"{'auto-hit' if ra.auto_hit else f'{ra.skill}+ ({ra.hit_mod:+d})'} | "
                         f"S{ra.S} AP{ra.ap(st)} D{ra.damage(st)} | "
                         f"crit {ra.crit_hit}+/{ra.crit_wound}+"
                         + (f" | rules: {', '.join(ra.applied)}" if ra.applied else ""))
        return "\n".join(lines)

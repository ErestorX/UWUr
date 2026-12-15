"""Target allocation: which of my units should attack which enemy unit in a phase.

Greedy on marginal value: each step assigns the (attacker, target) pair worth the most, given
the expected wounds the target has left after the attackers already assigned to it (damage past
a target's last wound is wasted). The plan is then simulated in order, damage carrying over
between attackers, to report each target's chance of being destroyed."""
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from ..engine import Matchup
from ..engine.vsim import TargetState, resolve_pool
from .build import ApiError
from .specs import ArmyList, Conditions

if TYPE_CHECKING:
    from .engine import Engine

OBJECTIVES = ("points", "kills", "wipe")
WIPE_BONUS = 0.5  # "wipe": share of the target's points added when the plan is expected to destroy it


@dataclass
class Assignment:
    attacker: int
    attacker_name: str
    target: int
    target_name: str
    damage: float  # expected damage against the undamaged target
    weapons: list[str] = field(default_factory=list)


@dataclass
class TargetOutcome:
    target: int
    name: str
    points: int
    wounds: int
    attackers: list[int] = field(default_factory=list)
    expected_damage: float = 0.0  # sum of the assigned attackers' expected damage, capped
    p_destroyed: float | None = None  # simulated
    mean_wounds: float | None = None
    mean_kills: float | None = None
    points_removed: float = 0.0


@dataclass
class Plan:
    """Engine.allocate's result: who attacks whom, and each target's expected / simulated outcome."""
    phase: str
    objective: str
    assignments: list[Assignment] = field(default_factory=list)
    targets: list[TargetOutcome] = field(default_factory=list)
    unassigned: list[str] = field(default_factory=list)  # attackers with nothing useful to do
    errors: list[str] = field(default_factory=list)

    @property
    def points_removed(self) -> float:
        return sum(t.points_removed for t in self.targets)

    def to_dict(self) -> dict:
        return {"phase": self.phase, "objective": self.objective, "points_removed": round(self.points_removed, 1),
                "assignments": [asdict(a) for a in self.assignments], "targets": [asdict(t) for t in self.targets],
                "unassigned": self.unassigned, "errors": self.errors}


def allocate(engine: "Engine", attackers: ArmyList, targets: ArmyList, phase: str = "shooting",
             conditions: Conditions | None = None, objective: str = "points", units=None,
             target_units=None, trials: int = 2000, seed: int | None = 1) -> Plan:
    """units / target_units: indices of the units taking part (default: all); trials = 0 skips the
    simulation."""
    if objective not in OBJECTIVES:
        raise ApiError(f"objective must be one of {OBJECTIVES}")
    cond = (conditions or Conditions()).with_phase(phase)
    units = list(range(len(attackers.units))) if units is None else list(units)
    target_units = list(range(len(targets.units))) if target_units is None else list(target_units)
    plan = Plan(phase, objective)

    duels, info = {}, {}
    for j in target_units:
        try:
            built = engine.build(targets.side(j), targets.selections)
        except (ApiError, ValueError) as e:
            plan.errors.append(f"{targets.units[j].name}: {e}")
            continue
        alive = built.unit.alive
        info[j] = {"points": built.points, "wounds": sum(m.wounds_left for m in alive), "models": len(alive)}
    for i in units:
        for j in info:
            try:
                r = engine.duel(attackers.side(i), targets.side(j), cond)
            except (ApiError, ValueError, KeyError) as e:
                plan.errors.append(f"{attackers.units[i].name} vs {targets.units[j].name}: {e}")
                continue
            if r.pools:
                duels[i, j] = r

    def weight(j: int) -> float:
        t = info[j]
        per = t["models"] if objective == "kills" else t["points"]
        return per / max(t["wounds"], 1)

    remaining = {j: float(t["wounds"]) for j, t in info.items()}
    free = set(units)
    while free:
        best, best_value = None, 0.0
        for (i, j), r in duels.items():
            if i not in free or remaining[j] <= 0:
                continue
            dealt = min(r.damage, remaining[j])
            value = dealt * weight(j)
            if objective == "wipe" and r.damage >= remaining[j]:
                value += WIPE_BONUS * info[j]["points"]
            if value > best_value:
                best, best_value = (i, j), value
        if best is None:
            break
        i, j = best
        r = duels[best]
        plan.assignments.append(Assignment(i, attackers.units[i].name, j, targets.units[j].name,
                                           round(r.damage, 3), r.weapons))
        remaining[j] -= r.damage
        free.discard(i)
    plan.unassigned = [attackers.units[i].name for i in units if i in free]

    for j, t in info.items():
        mine = [a for a in plan.assignments if a.target == j]
        if not mine:
            continue
        dealt = min(sum(a.damage for a in mine), t["wounds"])
        plan.targets.append(TargetOutcome(j, targets.units[j].name, t["points"], t["wounds"],
                                          [a.attacker for a in mine], round(dealt, 3),
                                          points_removed=round(t["points"] * dealt / max(t["wounds"], 1), 1)))
    if trials and plan.assignments:
        _simulate(engine, plan, attackers, targets, cond, trials, seed)
    return plan


def _simulate(engine: "Engine", plan: Plan, attackers: ArmyList, targets: ArmyList, cond: Conditions,
              trials: int, seed: int | None) -> None:
    """Resolve the plan's attacks in order, each target keeping the damage of earlier attackers."""
    sequence = []  # (target index, target unit, pools)
    for a in plan.assignments:
        att, dfn, sit = engine.matchup(attackers.side(a.attacker), targets.side(a.target), cond)
        sequence.append((a.target, dfn.unit, Matchup(att.unit, dfn.unit, a.weapons, sit).pools(), sit))
    # every trial at once (vectorised): one state per target, damage carrying over between attackers
    states = {j: TargetState(u, trials) for j, u, _, _ in sequence}
    start = {j: (s.alive().sum(axis=1), s.lost.sum(axis=1)) for j, s in states.items()}
    rng = np.random.default_rng(seed)
    for j, _, pools, sit in sequence:
        for p in pools:
            resolve_pool(rng, p, states[j], sit.config.fish_for_crits, list(sit.allocation), sit.precision_target)
    for t in plan.targets:
        st, (alive0, lost0) = states[t.target], start[t.target]
        alive = st.alive()
        t.p_destroyed = round(float((~alive.any(axis=1)).mean()), 4)
        t.mean_wounds = round(float((st.lost.sum(axis=1) - lost0).mean()), 3)
        t.mean_kills = round(float((alive0 - alive.sum(axis=1)).mean()), 3)
        t.points_removed = round(t.points * min(1.0, t.mean_wounds / max(t.wounds, 1)), 1)

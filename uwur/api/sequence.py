"""Several attacks into one unit, in order: damage carrying over from one attack to the next (models
lost, wounds left, the toughness of what is left), every trial at once.

    engine.sequence(defender, [Attack(army.side(0), Conditions(phase="shooting")),
                               Attack(army.side(3), Conditions(phase="fight", flags=["attacker.charged"]))])

The dice are drawn as Engine.duel draws them: a sequence of one attack gives the duel's
distributions with the same seed. Rules testing the defender's losses (below half strength...) see
its state at the start of each attack (as in a duel), not the losses within it."""
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

import numpy as np

from ..engine import Matchup
from ..engine.vsim import TargetState, hazard_fails, resolve_pool
from .build import ApiError
from .duel import chosen_weapons, defender_info
from .specs import Conditions, Side, UnitState

if TYPE_CHECKING:
    from .engine import Engine


@dataclass
class Attack:
    """One attack of a sequence. side: the attacking unit (its stratagems, optional rules, support,
    state); conditions: its phase, distance, flags, allocation, precision target; weapons: as
    duel() takes them (None: as duel() picks them); defense: the defender's stratagems / optional
    rules / choices for this attack (None: the defender Side's own; its unit and state are
    ignored). An "until the end of the phase" stratagem goes in every attack of that phase."""
    side: Side
    conditions: Conditions = field(default_factory=Conditions)
    weapons: list[str] | None = None
    defense: Side | None = None

    def to_dict(self) -> dict:
        out = {"side": self.side.to_dict(), "conditions": self.conditions.to_dict()}
        if self.weapons is not None:
            out["weapons"] = list(self.weapons)
        if self.defense is not None:
            out["defense"] = self.defense.to_dict()
        return out

    @classmethod
    def from_dict(cls, d: dict) -> "Attack":
        return cls(Side.from_dict(d["side"]), Conditions.from_dict(d.get("conditions") or {}), d.get("weapons"),
                   Side.from_dict(d["defense"]) if d.get("defense") else None)


@dataclass
class StepResult:
    """One attack of the sequence. p_destroyed: the unit destroyed by the end of this attack
    (cumulative); mean_wounds / mean_kills: what this attack added; wounds_dist / kills_dist: the
    unit's wounds / models lost since the start of the sequence, after this attack (index = number).
    With trials=0: expected values, each capped by what is left, and no distributions
    (p_destroyed None)."""
    attacker: str
    weapons: list[str]
    p_destroyed: float | None
    mean_wounds: float
    mean_kills: float
    wounds_dist: list[float] = field(default_factory=list)
    kills_dist: list[float] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class SequenceResult:
    """defender: as DuelResult.defender, at the start (its state applied); outcomes: the unit's end
    states and their probabilities, most likely first (the destroyed unit is one entry: every model
    lost); other: the probability of the end states left out of `outcomes`."""
    defender: dict
    steps: list[StepResult] = field(default_factory=list)
    p_destroyed: float | None = None
    outcomes: list[tuple[UnitState, float]] = field(default_factory=list)
    other: float = 0.0
    trials: int = 0

    def to_dict(self) -> dict:
        return {"defender": self.defender, "steps": [vars(s) for s in self.steps], "p_destroyed": self.p_destroyed,
                "outcomes": [[s.to_dict(), p] for s, p in self.outcomes], "other": self.other, "trials": self.trials}


def _dist(values: np.ndarray, top: int) -> list[float]:
    counts = np.bincount(values, minlength=top + 1)[:top + 1]
    return [round(float(c) / len(values), 4) for c in counts]


def run(engine: "Engine", defender: Side, attacks: list[Attack], trials: int = 4000, seed: int | None = 1,
        max_outcomes: int = 20) -> SequenceResult:
    if not attacks:
        raise ApiError("a sequence needs at least one attack")
    # Each attack's matchup sets the units' characteristics for it (cached units are shared between
    # attacks): what the simulation needs is read as each one is built.
    steps = []  # (built attacker, situation, weapons, pools, the defender's T per model, expected damage)
    names = None
    for a in attacks:
        dside = defender if a.defense is None else replace(a.defense, view=defender.view, unit=defender.unit,
                                                           state=defender.state)
        att, dfn, sit = engine.matchup(a.side, dside, a.conditions)
        weapons = chosen_weapons(att, dfn, sit, a.weapons)
        m = Matchup(att.unit, dfn.unit, weapons, sit)
        pools = m.pools()
        if names is None:
            names, start, unit = [mo.name for mo in dfn.unit.models], defender_info(dfn, sit, pools), dfn.unit
        elif [mo.name for mo in dfn.unit.models] != names:
            raise ApiError(f"{defender.unit.name}: its models differ between attacks")
        e = m.expected() if pools and not trials else None
        steps.append((att, sit, weapons, pools, np.array([mo.stat("T") for mo in dfn.unit.models], dtype=np.int64),
                      e.total if e else 0.0))
    out = SequenceResult(start)
    wounds0, models0 = start["wounds"], start["models"]
    if not trials:
        dealt = kills = 0.0
        for att, sit, weapons, pools, T, total in steps:
            add = min(total, wounds0 - dealt)
            per_model = wounds0 / max(models0, 1)
            k = min(models0 - kills, add / per_model) if models0 else 0.0
            dealt, kills = dealt + add, kills + k
            out.steps.append(StepResult(att.unit.name, list(weapons), None, round(add, 3), round(k, 3),
                                        notes=_notes(att, pools)))
        return out

    trials = max(100, min(int(trials), 200000))
    out.trials = trials
    rng = np.random.default_rng(seed)
    st = TargetState(unit, trials)
    alive0, lost0 = st.alive().sum(axis=1), st.lost.sum(axis=1)
    for att, sit, weapons, pools, T, _ in steps:
        st.T = T
        alive_before, lost_before = st.alive().sum(axis=1), st.lost.sum(axis=1)
        for p in pools:  # as vsim.simulate does in a duel (the hazard dice keep the same random stream)
            tests = resolve_pool(rng, p, st, sit.config.fish_for_crits, list(sit.allocation), sit.precision_target)
            hazard_fails(rng, tests, p.ra.hazard_mod)
        alive = st.alive()
        lost = st.lost.sum(axis=1)
        n_alive = alive.sum(axis=1)
        out.steps.append(StepResult(
            att.unit.name, list(weapons), round(float((~alive.any(axis=1)).mean()), 4),
            round(float((lost - lost_before).mean()), 3), round(float((alive_before - n_alive).mean()), 3),
            _dist(lost - lost0, wounds0), _dist(alive0 - n_alive, models0), _notes(att, pools)))
    out.p_destroyed = out.steps[-1].p_destroyed
    # end states: per model its wounds lost, -1 when lost
    alive = st.alive()
    keys = np.where(alive, st.lost, -1)
    states, counts = np.unique(keys, axis=0, return_counts=True)
    order = np.argsort(-counts, kind="stable")
    for i in order[:max_outcomes]:
        row = states[i]
        out.outcomes.append((UnitState([n for n, v in zip(names, row) if v < 0],
                                       {n: int(v) for n, v in zip(names, row) if v > 0}),
                             round(float(counts[i]) / trials, 4)))
    out.other = round(float(counts[order[max_outcomes:]].sum()) / trials, 4)
    return out


def _notes(att, pools) -> list[str]:
    notes = list(att.notes)
    if not pools:
        notes.append("no attack can be made (out of range, or no weapon can target the unit)")
    return notes

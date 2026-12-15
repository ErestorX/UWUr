"""List vs list: every unit of each army attacking every unit of the other, per phase."""
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING

from .build import ApiError
from .specs import ArmyList, Conditions

if TYPE_CHECKING:
    from .engine import Engine

DIRECTIONS = ("ab", "ba")  # "ab": army a's units attack army b's units


@dataclass
class Cell:
    direction: str  # "ab" | "ba"
    attacker: int  # unit index in the attacking army
    defender: int  # unit index in the defending army
    phase: str
    damage: float  # expected wounds inflicted, capped at the target's wounds
    wounds_fraction: float  # damage / target wounds
    kills: float  # models destroyed (simulated mean, or estimated from damage)
    points_removed: float  # target points in proportion of the wounds removed
    efficiency: float  # points_removed per 100 points of the attacker
    p_wipe: float | None = None  # with trials > 0
    weapons: list[str] = field(default_factory=list)


@dataclass
class Matrix:
    """Engine.matrix's result: one Cell per (direction, attacker unit, defender unit, phase)."""
    a: ArmyList
    b: ArmyList
    phases: tuple[str, ...]
    cells: list[Cell] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def _army(self, direction: str, attacking: bool) -> ArmyList:
        return (self.a if (direction == "ab") == attacking else self.b)

    def cell(self, direction: str, attacker: int, defender: int, phase: str) -> Cell | None:
        return next((c for c in self.cells if (c.direction, c.attacker, c.defender, c.phase)
                     == (direction, attacker, defender, phase)), None)

    def best_targets(self, army: str, unit: int, phase: str | None = None, key: str = "points_removed") -> list[Cell]:
        """Cells of one unit of army "a" or "b" attacking, best first."""
        direction = "ab" if army == "a" else "ba"
        cells = [c for c in self.cells if c.direction == direction and c.attacker == unit
                 and (phase is None or c.phase == phase)]
        return sorted(cells, key=lambda c: getattr(c, key), reverse=True)

    def threats_to(self, army: str, unit: int, phase: str | None = None, key: str = "points_removed") -> list[Cell]:
        """Cells of the other army's units attacking one unit of army "a" or "b", most dangerous first."""
        direction = "ba" if army == "a" else "ab"
        cells = [c for c in self.cells if c.direction == direction and c.defender == unit
                 and (phase is None or c.phase == phase)]
        return sorted(cells, key=lambda c: getattr(c, key), reverse=True)

    def to_rows(self) -> list[dict]:
        """Flat rows with unit names, for tables / dataframes."""
        rows = []
        for c in self.cells:
            att, dfn = self._army(c.direction, True), self._army(c.direction, False)
            rows.append({**asdict(c), "attacker_name": att.units[c.attacker].name,
                         "defender_name": dfn.units[c.defender].name})
        return rows

    def to_dict(self) -> dict:
        return {"a": self.a.to_dict(), "b": self.b.to_dict(), "phases": list(self.phases),
                "cells": [asdict(c) for c in self.cells], "errors": self.errors}


def build(engine: "Engine", a: ArmyList, b: ArmyList, phases=("shooting", "fight"),
          conditions: Conditions | None = None, trials: int = 0) -> Matrix:
    """conditions: the situation for every cell (its phase is replaced by each of `phases`).
    Analytic expected values by default; trials > 0 adds a simulation per cell (slower)."""
    base = conditions or Conditions()
    out = Matrix(a, b, tuple(phases))
    for direction in DIRECTIONS:
        att_army, dfn_army = (a, b) if direction == "ab" else (b, a)
        for phase in phases:
            cond = base.with_phase(phase)
            for i in range(len(att_army.units)):
                for j in range(len(dfn_army.units)):
                    try:
                        r = engine.duel(att_army.side(i), dfn_army.side(j), cond, trials=trials)
                    except (ApiError, ValueError, KeyError) as e:
                        msg = f"{att_army.units[i].name} vs {dfn_army.units[j].name}: {e}"
                        if msg not in out.errors:
                            out.errors.append(msg)
                        continue
                    if not r.pools:
                        continue  # no weapon for this phase
                    out.cells.append(Cell(
                        direction, i, j, phase, round(r.damage, 3), round(r.wounds_fraction, 3), round(r.kills, 3),
                        round(r.points_removed, 1), round(100 * r.points_removed / max(r.attacker["points"], 1), 2),
                        r.sim["p_wipe"] if r.sim else None, r.weapons))
    return out

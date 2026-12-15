"""Dice expressions: fixed values, D3, D6, 2D6, D6+2, ...

Core rules 01.05: a D3 is a D6 halved rounding up. Where a characteristic includes an
operator (e.g. D6+1) the value after the operator is part of the characteristic, not a
modifier (02.02.03).
"""
import random
import re
from dataclasses import dataclass
from functools import cache
from itertools import product

_DICE_RE = re.compile(r"^\s*(\d*)\s*[dD]\s*(3|6)\s*(?:([+-])\s*(\d+))?\s*$")


@dataclass(frozen=True)
class Dice:
    """`n` dice of `sides` faces plus a constant `plus`. A fixed value has n == 0."""

    n: int = 0
    sides: int = 6
    plus: int = 0

    @classmethod
    def parse(cls, value: "int | str | Dice") -> "Dice":
        if isinstance(value, Dice):
            return value
        if isinstance(value, int):
            return cls(plus=value)
        text = str(value).strip()
        if text.lstrip("-").isdigit():
            return cls(plus=int(text))
        m = _DICE_RE.match(text)
        if not m:
            raise ValueError(f"Cannot parse dice expression {value!r}")
        n = int(m.group(1) or 1)
        plus = int(m.group(4) or 0) * (-1 if m.group(3) == "-" else 1)
        return cls(n=n, sides=int(m.group(2)), plus=plus)

    @property
    def is_random(self) -> bool:
        return self.n > 0

    def __add__(self, other: "int | Dice") -> "Dice":
        if isinstance(other, Dice):  # D6+3 + D6+3 = 2D6+6 (dice of the same size only)
            if other.n and self.n and other.sides != self.sides:
                raise ValueError(f"cannot add {self} and {other}")
            return Dice(self.n + other.n, self.sides if self.n else other.sides, self.plus + other.plus)
        return Dice(self.n, self.sides, self.plus + other)

    def dist(self) -> dict[int, float]:
        return dict(_dist(self.n, self.sides, self.plus))

    def mean(self) -> float:
        return sum(v * p for v, p in self.dist().items())

    def roll(self, rng: random.Random) -> int:
        total = self.plus
        for _ in range(self.n):
            r = int(rng.random() * 6) + 1  # D6 (faster than rng.randint)
            total += (r + 1) // 2 if self.sides == 3 else r
        return total

    def __str__(self) -> str:
        if not self.n:
            return str(self.plus)
        s = f"{'' if self.n == 1 else self.n}D{self.sides}"
        if self.plus:
            s += f"{'+' if self.plus > 0 else '-'}{abs(self.plus)}"
        return s


@cache
def _dist(n: int, sides: int, plus: int) -> tuple[tuple[int, float], ...]:
    faces = [1, 2, 3] if sides == 3 else [1, 2, 3, 4, 5, 6]
    out: dict[int, float] = {}
    p = 1 / len(faces) ** n
    for combo in product(faces, repeat=n):
        v = sum(combo) + plus
        out[v] = out.get(v, 0.0) + p
    return tuple(sorted(out.items()))

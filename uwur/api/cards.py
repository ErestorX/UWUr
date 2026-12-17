"""A stratagem as an app or a rules agent shows it: when it is used, on what, how long it lasts, what it
does (what the engine computes and what it does not) and the datasheets it can target."""
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING

from .. import eligibility
from ..dsl import unparse_effect
from ..effects import Action
from ..model import Stratagem, Targeting, Timing
from ..structure import duration, targeting as read_targeting, timing as read_timing
from .build import ApiError, stratagem_pool
from .catalog import enhancement_words, usage_limit

if TYPE_CHECKING:
    from .engine import Engine


@dataclass
class EffectCard:
    """One effect line: its encoding, whether the engine computes it (attack maths), and the kinds of
    what it does outside attacks (uwur.effects.ACTIONS: move, reserves, mortal_wounds...)."""
    encoding: str
    modelled: bool
    actions: list[str] = field(default_factory=list)


@dataclass
class StratagemCard:
    name: str
    category: str
    cp: int
    text: str
    when: str
    target: str
    timing: Timing
    targeting: Targeting
    lasts: str | None
    limit: str | None
    scope: str
    usage: str
    fidelity: str
    notes: str
    effects: list[EffectCard] = field(default_factory=list)
    targets: list[str] = field(default_factory=list)  # datasheets of the view it can target (friendly)

    @property
    def modelled(self) -> str:
        """"full" (every effect computed), "partial", "none"."""
        if not self.effects:
            return "none"
        done = sum(e.modelled for e in self.effects)
        return "full" if done == len(self.effects) else "partial" if done else "none"

    def to_dict(self) -> dict:
        return {**asdict(self), "modelled": self.modelled}


def find(engine: "Engine", view: str, name: str, detachments=()) -> Stratagem:
    pool = stratagem_pool(engine.db, engine._dets(view, detachments or [d.name for d in engine.detachments(view)]))
    st = next((s for s in pool if s.name.lower() == name.lower()), None)
    if st is None:
        raise ApiError(f"Unknown stratagem {name!r} in {view}")
    return st


def targets(engine: "Engine", view: str, st: Stratagem, detachments=()) -> list[str]:
    """The view's datasheets (with these detachments) the stratagem can target: its TARGET's keywords
    against each datasheet's (granted and muster keywords included); [] for an enemy target."""
    tg = st.targeting or read_targeting(st)
    if tg.side == "enemy":
        return []
    dets = engine._dets(view, detachments)
    alts = eligibility.parse(st.target)
    sheets = engine.datasheets(view, detachments)
    return [ds.name for ds in sheets if not alts or eligibility.matches(alts, enhancement_words(ds, dets))]


def card(engine: "Engine", view: str, name: str, detachments=()) -> StratagemCard:
    st = find(engine, view, name, detachments)
    limit, scope, more = usage_limit(st.usage) if st.usage else ("phase", "army", "")
    effects = [EffectCard(unparse_effect(e), any(not isinstance(m, Action) for m in e.modifiers),
                          [m.action for m in e.modifiers if isinstance(m, Action)]) for e in st.effects]
    dets = detachments or [d.name for d in engine.detachments(view) if st in d.stratagems]
    return StratagemCard(st.name, st.category, st.cp, st.text, st.when, st.target, st.timing or read_timing(st),
                         st.targeting or read_targeting(st), duration(st), limit, scope, more or (st.usage or ""),
                         st.fidelity, st.notes, effects, targets(engine, view, st, dets))

"""Army lists: import from NewRecruit, check points and legality."""
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .build import ApiError
from .catalog import enhancement_eligible, enhancement_waivers, enhancement_words
from .specs import ArmyList, UnitSpec

if TYPE_CHECKING:
    from .engine import Engine

MAX_DP = 3  # Detachment Points per army (25.03)


def load_newrecruit(engine: "Engine", url: str, cache_dir=None) -> ArmyList:
    """A NewRecruit shared list as an ArmyList: each bodyguard unit with its attached Leader /
    support units is one UnitSpec. Mapping warnings are in ArmyList.warnings."""
    from ..importers import newrecruit
    key = newrecruit.share_key(url)
    roster = newrecruit.parse(engine.db, newrecruit.fetch(key, cache_dir), key)
    units = {u.uid: u for u in roster.units}

    def spec(u) -> UnitSpec:
        return UnitSpec(u.datasheet, counts=u.counts(), wargear=u.wargear() or None, enhancement=u.enhancement)

    out = []
    for u in roster.units:
        if u.attached_to and u.attached_to in units:
            continue  # inside its bodyguard's UnitSpec
        others = sorted((o for o in roster.units if o.attached_to == u.uid), key=lambda o: o.role != "leader")
        s = spec(u)
        s.attached = [spec(o) for o in others]
        out.append(s)
    return ArmyList(view=roster.view, detachments=list(roster.detachments), units=out, name=roster.name,
                    points=roster.points, warnings=list(roster.warnings),
                    force_disposition=roster.force_disposition)


@dataclass
class UnitReport:
    name: str
    points: int
    notes: list[str] = field(default_factory=list)


@dataclass
class ListReport:
    points: int
    units: list[UnitReport] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.warnings


def validate(engine: "Engine", army: ArmyList) -> ListReport:
    """Points per unit (UWUr's points data) and rule checks: detachments, Detachment Points,
    UNIQUE detachments, datasheets needing or excluded by a detachment, enhancement eligibility."""
    warnings: list[str] = []
    f = engine.faction(army.view)
    dets = [d for d in f.detachments if d.name in set(army.detachments)]
    missing = set(army.detachments) - {d.name for d in dets}
    if missing:
        warnings.append(f"unknown detachments: {sorted(missing)}")
    if sum(d.dp for d in dets) > MAX_DP:
        warnings.append(f"{sum(d.dp for d in dets)} Detachment Points (max {MAX_DP})")
    uniques = [d.unique for d in dets if d.unique]
    for u in sorted({u for u in uniques if uniques.count(u) > 1}):
        warnings.append(f"several UNIQUE {u} detachments")
    allowed = {ds.name for ds in engine.datasheets(army.view, army.detachments)}
    report = ListReport(points=0, warnings=warnings)
    for i, spec in enumerate(army.units):
        for part in [spec, *spec.attached]:
            if part.datasheet not in allowed:
                warnings.append(f"{part.datasheet} cannot be included with these detachments")
            if part.enhancement:
                enh = next((e for d in dets for e in d.enhancements if e.name == part.enhancement), None)
                words = enhancement_words(engine.datasheet(army.view, part.datasheet), dets, part.keywords)
                waive = enhancement_waivers(enh, list(engine.enhancement_words(army.view, army.detachments).values())) \
                    if enh else set()
                if enh and not enhancement_eligible(enh, words, waive):
                    warnings.append(f"{part.datasheet} is not eligible for {enh.name}")
        try:
            built = engine.build(army.side(i), army.selections)
        except (ApiError, ValueError) as e:
            warnings.append(f"{spec.name}: {e}")
            continue
        report.units.append(UnitReport(spec.name, built.points, list(built.notes)))
        report.points += built.points
    if army.points is not None and army.points != report.points:
        warnings.append(f"declared {army.points} pts, UWUr counts {report.points} pts")
    return report

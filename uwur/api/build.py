"""Build engine units from specs: datasheet + models + wargear, attached units, enhancements,
army rules granted by detachments, and the side's situation rules (detachment rules, stratagems)."""
from dataclasses import dataclass, field

from ..army import Unit, apply_static_keywords, attach_all, build_unit
from ..db import Database
from ..keywords import keyword_set
from ..model import Datasheet, Detachment, Enhancement, Faction, PointsCost, Rule, Stratagem
from .specs import Side, UnitSpec, UnitState


class ApiError(ValueError):
    pass


@dataclass
class BuiltSide:
    unit: Unit
    faction: Faction
    rules: list[Rule] = field(default_factory=list)  # situation rules (detachment rules, stratagems)
    points: int = 0
    notes: list[str] = field(default_factory=list)
    datasheets: list[Datasheet] = field(default_factory=list)  # bodyguard first
    enhancements: list[Enhancement] = field(default_factory=list)
    detachments: list[Detachment] = field(default_factory=list)


def sheet(f: Faction, name: str) -> Datasheet:
    for ds in f.datasheets:
        if ds.name == name:
            return ds
    raise ApiError(f"Unknown datasheet {name!r} in {f.name}")


def points_row(ds: Datasheet, n_models: int, counts: dict[str, int] | None = None, copy: int = 1) -> PointsCost | None:
    """The row pricing the list's copy-th unit of the datasheet with these models: its tier
    ("1st-2nd units" / "3rd+ units") covers the copy, then by model count and composition."""
    rows = [p for p in ds.points if p.item is None]
    rows = [p for p in rows if p.covers(copy)] or rows
    exact = [p for p in rows if p.models == n_models]
    # rows pricing a model breakdown (3 Headtakers + 3 Hunting Wolves vs 6 Headtakers)
    if counts and any(p.composition for p in exact):
        exact = [p for p in exact if p.composition and all(counts.get(k, 0) == v for k, v in p.composition.items())] or exact
    return exact[0] if exact else (min(rows, key=lambda p: abs(p.models - n_models)) if rows else None)


def points(ds: Datasheet, n_models: int, counts: dict[str, int] | None = None, copy: int = 1) -> int:
    pick = points_row(ds, n_models, counts, copy)
    return pick.points if pick else 0


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def item_points(ds: Datasheet, unit: Unit) -> int:
    """Wargear surcharges ("+5 per Storm Shield") for the copies the models carry."""
    items = {p.item: p.points for p in reversed(ds.points) if p.item}
    carried = [n for m in unit.models for n in [w.name for w in m.weapons] + [r.name for r in m.rules]]
    return sum(items[n] for n in carried if n in items)


def _component(f: Faction, spec: UnitSpec, notes: list[str], detachments: list[str] = (),
               dets: list[Detachment] = ()) -> tuple[Unit, Datasheet, int]:
    ds = sheet(f, spec.datasheet)
    # one of the two halves of a split unit: its own counts, under the composition's minimum
    counts = {ln.model: (spec.counts or {}).get(ln.model, 0) for ln in ds.composition} if spec.split         else ds.clamp_counts(spec.counts)
    known = {w.name for w in ds.weapons} | {r.name for r in ds.wargear_abilities}
    wargear = {}
    for key, names in (spec.wargear or {}).items():
        kept = [n for n in names if n in known]
        if len(kept) != len(names):
            notes.append(f"{ds.name}: ignored unknown wargear {sorted(set(names) - known)}")
        wargear[key] = kept
    unit = build_unit(ds, counts, wargear or None, army_rules=f.army_rules, keyword_choice=spec.keyword_choice,
                      bounded=not spec.split)
    extra = {k.upper() for d in detachments for k in ds.detachment_keywords.get(d, [])}
    if spec.keywords:  # taken at muster (Rule.muster: Steel Hammer's CHARACTER, a Mark of Chaos)
        from .catalog import muster_options
        offered = set(muster_options(ds, dets))
        refused = [k for k in spec.keywords if k.upper() not in offered]
        if refused:
            notes.append(f"{ds.name}: keywords not offered by the detachments ignored: {refused}")
        extra |= {k.upper() for k in spec.keywords if k.upper() in offered}
    if extra:  # e.g. SHADOW LEGION in the Shadow Legion detachment
        for m in unit.models:
            m.keywords = m.keywords | extra
    copy = spec.copy or 1
    whole = ds.clamp_counts(spec.split.whole) if spec.split else counts
    row = points_row(ds, ds.starting_models(whole), whole, copy)
    if row and row.tier and not row.covers(1):  # a later copy's stepped cost
        notes.append(f"{ds.name}: {_ordinal(copy)} copy, {row.points} pts ({row.tier})")
    cost = row.points if row else 0
    if spec.split:  # the unit's cost shared by model count, the first unit rounding down
        n, mine = ds.starting_models(whole), len(unit.models)
        first = cost * (mine if spec.split.part == 1 else n - mine) // n
        cost = first if spec.split.part == 1 else cost - first
    return unit, ds, cost + item_points(ds, unit)


def grant_army_rules(unit: Unit, f: Faction, sources: list[Rule], selections: dict | None = None) -> None:
    """Army rules that detachment rules / enhancements give to units with some keywords
    (Rule.grants: Dark Pacts for SHADOW LEGION UNDIVIDED units). A required "option:<label>" holds
    when Situation.selections[<that rule>] includes the label (Blood Tithe's Might of Khorne)."""
    have = {ur.rule.name for ur in unit.rules}
    for rule in sources:
        picked = (selections or {}).get(rule.name)
        picked = set(picked if isinstance(picked, (list, tuple, set)) else [picked])
        for name, need in rule.grants.items():
            options = {n[7:] for n in need if n.startswith("option:")}
            kws = [n for n in need if not n.startswith("option:")]
            army_rule = next((r for r in f.army_rules if r.name == name), None)
            if army_rule and name not in have and options <= picked and keyword_set(kws) <= unit.keywords:
                unit.add_rules(army_rule)
                have.add(name)


def stratagem_pool(db: Database, dets: list[Detachment]) -> list[Stratagem]:
    """The detachments' stratagems then the core ones, first of each name."""
    out, seen = [], set()
    for s in [s for d in dets for s in d.stratagems] + db.core_stratagems():
        if s.name not in seen:
            out.append(s)
            seen.add(s.name)
    return out


def apply_state(unit: Unit, state: UnitState) -> None:
    """A unit part-way through the battle: its lost models destroyed, wounds left on the others
    (under their W, wargear such as a Storm Shield included)."""
    from ..engine.resolve import Situation, apply_static_characteristics
    models = {m.name: m for m in unit.models}
    unknown = [n for n in [*state.lost, *state.wounds] if n not in models]
    if unknown:
        raise ApiError(f"{unit.name} has no model {unknown[0]!r} (its models: {', '.join(models)})")
    apply_static_characteristics(unit, unit, Situation(), "target")
    for name, n in state.wounds.items():
        m = models[name]
        if name not in state.lost and not 0 <= n < m.stat("W"):
            raise ApiError(f"{name}: {n} wounds lost, its W is {m.stat('W')}")
    for m in unit.models:
        m.stats, m.bonus_wounds = {}, 0
        m.destroyed = m.name in state.lost
        m.wounds_lost = 0 if m.destroyed else state.wounds.get(m.name, 0)


def build_side(db: Database, f: Faction, side: Side, selections: dict | None = None) -> BuiltSide:
    """selections: Situation.selections (options a granted army rule may need)."""
    notes: list[str] = []
    wanted = set(side.detachments)
    dets: list[Detachment] = [d for d in f.detachments if d.name in wanted]
    unknown = wanted - {d.name for d in dets}
    if unknown:
        notes.append(f"unknown detachments ignored: {sorted(unknown)}")
    rules: list[Rule] = [r for d in dets for r in d.rules]
    enhancements = {e.name: e for d in dets for e in d.enhancements}

    specs = [side.unit] + list(side.unit.attached)
    parts = [_component(f, spec, notes, side.detachments, dets) for spec in specs]
    total = sum(p for _, _, p in parts)
    body = parts[0][0]
    unit = attach_all(body, [u for u, _, _ in parts[1:]]) if len(parts) > 1 else body

    given: list[Enhancement] = []

    def give(enh_name: str, component: str | None) -> None:
        nonlocal total
        enh: Enhancement | None = enhancements.get(enh_name)
        if enh is None:
            raise ApiError(f"Enhancement {enh_name!r} not in the selected detachments")
        if enh.upgrade:
            unit.give(enh)
            notes.append(f"{enh.name} (upgrade) on the unit")
        else:
            pool = [m for m in unit.models if component is None or m.component == component]
            chars = [m for m in pool if m.is_character]
            bearer = (chars or pool or unit.models)[-1]
            unit.give(enh, bearer.name)
            notes.append(f"{enh.name} given to {bearer.name}")
        total += enh.points
        given.append(enh)

    for spec, (_, ds, _) in zip(specs, parts):
        if spec.enhancement:
            give(spec.enhancement, ds.name)
    if side.enhancement:
        give(side.enhancement, None)

    grant_army_rules(unit, f, [r for d in dets for r in d.rules] + given, selections)
    if side.state:
        apply_state(unit, side.state)

    wanted_strats = set(side.stratagems)
    picked = [s for s in stratagem_pool(db, dets) if s.name in wanted_strats]
    missing = wanted_strats - {s.name for s in picked}
    if missing:
        notes.append(f"unknown stratagems ignored: {sorted(missing)}")
    apply_static_keywords(unit, picked)  # "your unit has CHARACTER" (Instant of Grace)
    return BuiltSide(unit=unit, faction=f, rules=rules + picked, points=total, notes=notes,
                     datasheets=[ds for _, ds, _ in parts], enhancements=given, detachments=dets)

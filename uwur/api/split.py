"""Splitting units in the Declare Battle Formations step.

A unit can be split into two by a rule of its own datasheet:
- "you can split this unit into two units, each containing as equal a number of models as
  possible" (Combat Squads, Old Greymanes): two halves;
- "... each with a starting strength of 5" (Kommandos' Taktikal Know-wotz): two halves, only when
  the unit has twice that many models;
- "... one containing all Wolf Guard Headtaker models and all leader/support models, the other
  containing all Hunting Wolves models" (Let Loose the Wolves): by model type;
or by a TRANSPORT of the army, once per transport: "select one KABALITE WARRIORS, HAND OF THE
ARCHON or WYCHES unit from your army that has not already been split. If you do, that unit is
split into two units, each containing as equal a number of models as possible" (Venom, Kapricus
Carrier, Sagitaur, Immolator...). A unit is split once at most.

Halves keep the special models together: models with the same type and wargear form a group, the
rarest groups go to the first unit (with the attached Leader / support units), the most common
loadout fills the rest of it and makes up the second unit. Not modelled: which half keeps an
ability the rule gives to one of them (Kommandos' Bomb Squig / Found 'Em!, the Cherub), and which
half starts embarked in the transport."""
import re
from collections import Counter
from dataclasses import dataclass, field, replace

from ..eligibility import _phrase_in, sheet_words
from ..model import Datasheet, Faction
from .build import ApiError, sheet
from .specs import ArmyList, Support, UnitSpec, UnitSplit

OWN = re.compile(r"you can split this unit into two units", re.I)
SIZE = re.compile(r"each with a starting strength of (\d+)", re.I)
BY_TYPE = re.compile(r"one containing all (.+?) models( and all leader/support models)?, the other containing all", re.I)
TRANSPORT = re.compile(r"select one (.+?)(?: units?)? from your army[^.]*\.\s*If you do, that unit is split into two", re.I)


@dataclass
class SplitRule:
    """How a rule splits a unit. by_type: the model types of the first unit (the others make the
    second); size: the starting strength of each unit; neither: two halves."""
    name: str  # the datasheet ability, or the transport's datasheet name
    by_type: list[str] = field(default_factory=list)
    size: int | None = None
    transport: bool = False
    units: list[str] = field(default_factory=list)  # transport: keyword phrases of the units it splits


@dataclass
class SplitOption:
    """A split available to a list's unit: Engine.split(army, {unit: rule})."""
    unit: int  # index in ArmyList.units
    rule: str  # the datasheet ability, or the transport's datasheet name
    transport: bool
    parts: list[UnitSpec]  # the two units it makes


def own_rule(ds: Datasheet) -> SplitRule | None:
    for r in ds.abilities:
        if not OWN.search(r.text or ""):
            continue
        if m := BY_TYPE.search(r.text):
            first = m.group(1).lower()
            types = [mt.name for mt in ds.models if first.startswith(mt.name.lower()[:-1])]
            return SplitRule(r.name, by_type=types)
        size = SIZE.search(r.text)
        return SplitRule(r.name, size=int(size.group(1)) if size else None)
    return None


def transport_rule(ds: Datasheet) -> SplitRule | None:
    m = TRANSPORT.search(ds.transport or "")
    if not m:
        return None
    units = [p.strip().upper() for p in re.split(r",\s*|\s+or\s+", m.group(1)) if p.strip()]
    return SplitRule(ds.name, transport=True, units=units)


def _models(ds: Datasheet, spec: UnitSpec) -> list[tuple[str, tuple | None]]:
    """The unit's models in composition order: (model type, its wargear, None = default)."""
    counts = ds.clamp_counts(spec.counts)
    gear = spec.wargear or {}
    out = []
    for ln in ds.composition:
        for i in range(counts[ln.model]):
            names = gear.get(f"{ln.model}#{i}", gear.get(ln.model))
            out.append((ln.model, tuple(names) if names is not None else None))
    return out


def _halves(models: list) -> tuple[list, list]:
    """Rarest loadouts first (composition order among equals), the first unit taking the larger half."""
    sizes = Counter(models)
    first_at = {m: i for i, m in reversed(list(enumerate(models)))}
    ordered = sorted(models, key=lambda m: (sizes[m], first_at[m]))
    cut = (len(models) + 1) // 2
    return ordered[:cut], ordered[cut:]


def _part(ds: Datasheet, spec: UnitSpec, models: list, part: int, rule: str, whole: dict) -> UnitSpec:
    counts = {ln.model: 0 for ln in ds.composition}
    wargear: dict[str, list[str]] = {}
    for model, names in models:
        if names is not None:
            wargear[f"{model}#{counts[model]}"] = list(names)
        counts[model] += 1
    return replace(spec, counts=counts, wargear=wargear or None, attached=list(spec.attached) if part == 1 else [],
                   enhancement=spec.enhancement if part == 1 else None, copy=None,
                   split=UnitSplit(rule, part, dict(whole)))


def split_spec(ds: Datasheet, spec: UnitSpec, rule: SplitRule) -> list[UnitSpec] | None:
    """The two units the rule makes of the unit, or None if it cannot split it."""
    models = _models(ds, spec)
    if rule.by_type:
        first = [m for m in models if m[0] in rule.by_type]
        second = [m for m in models if m[0] not in rule.by_type]
    else:
        if rule.size and len(models) != 2 * rule.size:
            return None
        first, second = _halves(models)
    if not first or not second:
        return None
    whole = ds.clamp_counts(spec.counts)
    return [_part(ds, spec, first, 1, rule.name, whole), _part(ds, spec, second, 2, rule.name, whole)]


def _transports(f: Faction, army: ArmyList) -> dict[str, tuple[SplitRule, int]]:
    """The army's transports that split a unit: name -> (rule, how many the army has)."""
    out: dict[str, tuple[SplitRule, int]] = {}
    for name, n in Counter(u.datasheet for u in army.units).items():
        try:
            rule = transport_rule(sheet(f, name))
        except ApiError:
            continue
        if rule:
            out[name] = (rule, n)
    return out


def options(engine, army: ArmyList) -> list[SplitOption]:
    f = engine.faction(army.view)
    transports = _transports(f, army)
    out = []
    for i, spec in enumerate(army.units):
        if spec.split:
            continue
        try:
            ds = sheet(f, spec.datasheet)
        except ApiError:
            continue
        rules = [own_rule(ds)]
        words = sheet_words(ds)
        rules += [r for r, _ in transports.values() if any(_phrase_in(p, words) for p in r.units)]
        for rule in filter(None, rules):
            parts = split_spec(ds, spec, rule)
            if parts:
                out.append(SplitOption(i, rule.name, rule.transport, parts))
    return out


def split(engine, army: ArmyList, choices: dict[int, str]) -> ArmyList:
    """The list with the chosen units (index -> SplitOption.rule) each replaced by its two units,
    in place; Support.supports indices follow. A transport splits one unit per copy in the list."""
    available = {(o.unit, o.rule): o for o in options(engine, army)}
    used = Counter()
    for i, rule in choices.items():
        if (i, rule) not in available:
            raise ApiError(f"{army.units[i].name if 0 <= i < len(army.units) else i}: cannot be split by {rule!r}")
        if available[(i, rule)].transport:
            used[rule] += 1
    have = Counter(u.datasheet for u in army.units)
    for rule, n in used.items():
        if n > have[rule]:
            raise ApiError(f"{n} units split by {rule}, the list has {have[rule]}")
    units, where = [], {}
    for i, spec in enumerate(army.units):
        parts = available[(i, choices[i])].parts if i in choices else [spec]
        where[i] = list(range(len(units), len(units) + len(parts)))
        units += parts

    def moved(s: Support) -> Support:
        if s.supports is None:
            return s
        return replace(s, supports=[j for i in s.supports if i in where for j in where[i]])

    return replace(army, units=units, support=[moved(s) for s in army.support])

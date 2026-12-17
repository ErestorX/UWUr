"""Test lists for every faction view: made to exercise the rules, not to be legal.

    python tools/make_corpus.py                       # -> corpus/<view>/*.json
    python tools/make_corpus.py --out DIR --views orks,necrons

Taken over from the 40k App's scripts/make_test_lists.py, with UWUr's eligibility instead of keyword
scraping. Each list is written in the app's list format: {"format": 1, "source": "", "army":
ArmyList.to_dict()}, with its points and warnings (Engine.validate). Kinds of lists, per view:

- **Detachment** (one per detachment):
  - a CHARACTER per enhancement, each enhancement given once, to a datasheet
    Engine.enhancements says may take it (taking the muster keyword it needs: a Mark of Chaos,
    Steel Hammer's CHARACTER), attached as a Leader where it can lead;
  - the datasheets its stratagems can target (stratagem TARGET, as the options use it) and its
    rules name, each target weighing less the more datasheets share it;
  - its Force Disposition in turn;
  - supporting units: the list's units that lend another one rules (Engine.support_options).
- **Coverage**: every datasheet no detachment list took, ten per list.
- **Max size**: the datasheets with a variable model count, at their largest.
- **Stepped points**: three copies of datasheets whose cost steps up from the 3rd copy.
- **Split units**: the units that can be split (Combat Squads, a TRANSPORT that splits units), with
  their transports.

Units are at their smallest size (except Max size). Their first model of each type also carries the
option weapons its datasheet's wargear options name for that type ("armoury" loadouts): illegal on
purpose, so that every weapon profile fires somewhere. The panel of targets used against every unit
(UWUr's test plan, L2) is written to corpus/_panel."""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from .. import eligibility
from ..api import ArmyList, Engine, Support, UnitSpec
from ..api.catalog import enhancement_words

FORMAT = 1                      # the 40k App's list file format
UNITS = 10                      # the units a detachment list takes for its stratagems and rules
COVERAGE = 10                   # the datasheets of a coverage / max-size list
SUPPORTS = 3                    # supporting units given to a detachment list
CAPS = re.compile(r"\b[A-Z][A-Z'’\-]+(?:\s+[A-Z][A-Z'’\-]+)*\b")
NOT_KEYWORDS = {"CP", "OC", "AP", "D", "A", "S", "T", "W", "M", "BS", "WS", "LD", "SV", "VP", "OR", "AND", "D3", "D6",
                "KEYWORDS", "WARLORD"}

# the targets every unit is tested against (test plan L2): view, datasheet, extra UnitSpec fields
PANEL = [
    ("space_marines/_space_marines", "Intercessor Squad", {}),                 # MEQ
    ("orks", "Boyz", {}),                                                      # GEQ
    ("space_marines/_space_marines", "Terminator Squad", {}),                  # TEQ, 4++
    ("space_marines/_space_marines", "Land Raider", {}),                       # T10 VEHICLE, Damaged
    ("tyranids", "Carnifexes", {}),                                            # MONSTER
    ("space_marines/_space_marines", "Intercessor Squad", {"attached": [UnitSpec("Captain")]}),  # CHARACTER-led
    ("death_guard", "Plague Marines", {}),                                     # Feel No Pain
    ("adeptus_custodes", "Custodian Guard Sodality", {}),                      # 2+ / 4++, T7 W5
]


def caps(text: str) -> list[str]:
    """The keywords a text names: its runs of capitals ("ADEPTUS ASTARTES", "MONSTER")."""
    out = []
    for m in CAPS.findall(text or ""):
        m = m.replace("’", "'").strip("-'")
        if m and m not in NOT_KEYWORDS and len(m) > 1:
            out.append(m)
    return out


def is_character(ds) -> bool:
    return "CHARACTER" in {k.upper() for k in ds.keywords}


def option_weapons(ds) -> dict[str, list[str]]:
    """Per model type, the weapons its wargear options name and its default wargear hasn't."""
    names = [w.name for w in ds.weapons]
    default = {c.model: set(c.wargear) for c in ds.composition}
    out: dict[str, list[str]] = {}
    types = [m.name for m in ds.models]
    for option in ds.wargear_options:
        named = types if len(types) == 1 else ([t for t in types if t.lower() in option.lower()] or types[:1])
        for t in named[:1]:
            for w in names:
                if re.search(rf"\b{re.escape(w)}\b", option, re.I) and w not in default.get(t, set()) \
                        and w not in out.setdefault(t, []):
                    out[t].append(w)
    return {t: ws for t, ws in out.items() if ws}


def leaders_of(ds) -> list[str]:
    return [u for a in ds.attachments if a.role == "leader" for u in a.units]


class Maker:
    """The lists of one view."""

    def __init__(self, engine: Engine, view: str):
        self.e, self.view = engine, view
        self.all = {d.name: d for d in engine.datasheets(view, [])}
        self.used: set[str] = set()
        self.disposition = 0
        self.mark = 0

    # ------------------------------------------------------------------ units
    def unit(self, name: str, armoury: bool = True, largest: bool = False) -> UnitSpec:
        ds = self.e.datasheet(self.view, name)
        counts = {c.model: (c.max if largest else c.min) for c in ds.composition if (c.max if largest else c.min)}
        spec = UnitSpec(name, counts=counts if (len(ds.composition) > 1 or largest) else {})
        if armoury:
            default = {c.model: list(c.wargear) for c in ds.composition}
            wargear = {}
            for t, extra in option_weapons(ds).items():
                if counts and not counts.get(t):
                    continue
                key = t if counts.get(t, 1) == 1 else f"{t}#0"
                wargear[key] = default.get(t, []) + extra
            spec.wargear = wargear or None
        return spec

    def muster(self, spec: UnitSpec, dets, enhancement=None) -> None:
        """The keywords the unit takes at muster: the one its enhancement needs (a Mark of Chaos,
        Steel Hammer's CHARACTER), else for a "one of" choice (Marks of Chaos) the next in turn."""
        ds = self.e.datasheet(self.view, spec.datasheet)
        words = eligibility.sheet_words(ds)
        for rule in (r for d in dets for r in d.rules):
            for m in rule.muster:
                if eligibility.matches(eligibility.parse(m.units), words) is False:
                    continue
                if enhancement is not None:
                    alts = eligibility.parse(enhancement.eligibility)
                    need = [k for k in m.keywords if k.upper() not in words
                            and eligibility.matches(alts, enhancement_words(ds, dets, [k])) is not False
                            and (enhancement.upgrade or "CHARACTER" in words or k == "CHARACTER")]
                    if need:
                        spec.keywords.append(need[0])
                        continue
                if m.one_of and not any(k.upper() in words for k in m.keywords):
                    spec.keywords.append(m.keywords[self.mark % len(m.keywords)])
                    self.mark += 1

    # ------------------------------------------------------------------ lists
    def detachment_list(self, d) -> ArmyList:
        e, view = self.e, self.view
        pool = {ds.name: ds for ds in e.datasheets(view, [d.name])}
        dets = [d]
        words = {n: enhancement_words(ds, dets) for n, ds in pool.items()}
        score: Counter = Counter()
        # stratagems: the datasheets their TARGET names (as Engine.options does), 1 / holders each
        for st in d.stratagems:
            alts = eligibility.parse(st.target)
            holders = [n for n, w in words.items() if alts and eligibility.matches(alts, w)]
            if holders and len(holders) < max(3, 0.6 * len(pool)):
                for n in holders:
                    score[n] += 1 / len(holders)
        # the detachment rule's text: the keywords it names
        for k, times in Counter(w for r in d.rules for w in caps(r.text)).items():
            holders = [n for n, w in words.items() if all(x in w for x in k.split())]
            if holders and len(holders) < max(3, 0.6 * len(pool)):
                for n in holders:
                    score[n] += times / len(holders)
        units: list[UnitSpec] = []
        chars: list[str] = []
        for en in d.enhancements:  # a bearer per enhancement
            eligible = [n for n in pool if any(x.name == en.name for x in e.enhancements(view, [d.name], n))]
            eligible.sort(key=lambda n: (n in chars, not is_character(pool[n]), -score[n], n))
            if eligible:
                chars.append(eligible[0])
                c = self.unit(eligible[0])
                c.enhancement = en.name
                self.muster(c, dets, en)
                units.append(c)
        picked = [n for n, _ in score.most_common() if n not in chars and not is_character(pool[n])][:UNITS]
        picked += [n for n, _ in score.most_common() if is_character(pool[n]) and n not in chars][:2]
        for n in sorted(picked, key=lambda n: (-score[n], n)):
            spec = self.unit(n)
            self.muster(spec, dets)
            units.append(spec)
        self._attach(units, pool)
        army = self._army(d.name, [d.name], units, d)
        return self._supported(army)

    def _attach(self, units: list[UnitSpec], pool: dict) -> None:
        """Each character that can lead goes with a bodyguard: one of the list's, else one added for it."""
        hosts: set[int] = set()
        for c in [u for u in units if is_character(pool[u.datasheet]) and leaders_of(pool[u.datasheet])]:
            can = leaders_of(pool[c.datasheet])
            host = next((u for u in units if u.datasheet in can and id(u) not in hosts
                         and not is_character(pool[u.datasheet])), None)
            if host is None:
                name = next((n for n in can if n in pool), None)
                if name is None:
                    continue
                host = self.unit(name)
                units.append(host)
            hosts.add(id(host))
            host.attached.append(c)
            units.remove(c)

    def _supported(self, army: ArmyList) -> ArmyList:
        """Up to SUPPORTS of the list's units lending another one rules, as ArmyList.support."""
        found: list[Support] = []
        for i in range(len(army.units)):
            if len(found) >= SUPPORTS:
                break
            try:
                options = self.e.support_options(army, i)
            except Exception:  # noqa: BLE001 - a unit UWUr can't build: validate() says so
                continue
            for o in options:
                if all(s.unit is not army.units[o.unit] for s in found):
                    found.append(Support(army.units[o.unit], supports=[i]))
                    break
        army.support = found
        return army

    def _army(self, name: str, detachments: list[str], units: list[UnitSpec], d=None) -> ArmyList:
        for u in units:
            self.used.update([u.datasheet, *(a.datasheet for a in u.attached)])
        fds = list(getattr(d, "force_dispositions", None) or [])
        fd = fds[self.disposition % len(fds)] if fds else ""
        self.disposition += 1
        army = ArmyList(self.view, detachments, units, name=name, force_disposition=fd)
        report = self.e.validate(army)
        army.points, army.warnings = report.points, list(report.warnings)
        return army

    def coverage_lists(self, detachment: str) -> list[ArmyList]:
        left = sorted(n for n in self.all if n not in self.used)
        lists = []
        for i in range(0, len(left), COVERAGE):
            units = [self.unit(n) for n in left[i:i + COVERAGE]]
            self._attach(units, self.all)
            lists.append(self._army(f"Coverage {i // COVERAGE + 1}", [detachment], units))
        return lists

    def max_size_lists(self, detachment: str) -> list[ArmyList]:
        names = sorted(n for n, ds in self.all.items() if any(c.max > c.min for c in ds.composition))
        return [self._army(f"Max size {i // COVERAGE + 1}", [detachment],
                           [self.unit(n, largest=True) for n in names[i:i + COVERAGE]])
                for i in range(0, len(names), COVERAGE)]

    def stepped_points_list(self, detachment: str) -> list[ArmyList]:
        names = sorted(n for n, ds in self.all.items() if any(p.tier and not p.covers(1) for p in ds.points))[:3]
        if not names:
            return []
        return [self._army("Stepped points", [detachment], [self.unit(n, armoury=False) for n in names for _ in range(3)])]

    def split_list(self, detachment: str) -> list[ArmyList]:
        """The view's splittable units, each with the transports that split it."""
        from ..api.split import own_rule, transport_rule
        own = sorted(n for n, ds in self.all.items() if own_rule(ds))
        transports = {n: transport_rule(ds) for n, ds in self.all.items() if transport_rule(ds)}
        carried = sorted({n for n, ds in self.all.items() for r in transports.values()
                          if any(eligibility._phrase_in(p, eligibility.sheet_words(ds)) for p in r.units)})
        names = list(dict.fromkeys([*own, *carried, *sorted(transports)]))[:COVERAGE]
        if not names:
            return []
        return [self._army("Split units", [detachment], [self.unit(n, armoury=False) for n in names])]


def panel(engine: Engine) -> list[ArmyList]:
    """The targets every unit is tested against: one single-unit list each."""
    out = []
    for view, name, extra in PANEL:
        dets = sorted(d.name for d in engine.detachments(view))[:1]  # some datasheets need one
        army = ArmyList(view, dets, [UnitSpec(name, **{k: list(v) for k, v in extra.items()})], name=f"Panel - {name}"
                        + (" + " + ", ".join(a.datasheet for a in extra.get("attached", [])) if extra.get("attached") else ""))
        report = engine.validate(army)
        army.points, army.warnings = report.points, list(report.warnings)
        out.append(army)
    return out


def view_lists(engine: Engine, view: str) -> list[ArmyList]:
    m = Maker(engine, view)
    dets = sorted(engine.detachments(view), key=lambda d: d.name)
    lists = []
    for d in dets:
        try:
            lists.append(m.detachment_list(d))
        except Exception as x:  # noqa: BLE001 - one detachment UWUr can't build: said, the others made
            print(f"  {view} / {d.name}: not made ({x})")
    if dets:
        first = dets[0].name
        lists += m.coverage_lists(first) + m.max_size_lists(first) + m.stepped_points_list(first) + m.split_list(first)
    return lists


def file_name(n: int, name: str) -> str:
    return f"{n:02d} " + re.sub(r'[\\/:*?"<>|]', "-", name) + ".json"


def write(lists: list[ArmyList], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.json"):
        old.unlink()
    for n, army in enumerate(lists, 1):
        data = {"format": FORMAT, "source": "", "army": army.to_dict()}
        (folder / file_name(n, army.name)).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def make(out: Path, views: list[str] | None = None, engine: Engine | None = None, verbose: bool = True) -> Counter:
    e = engine or Engine()
    all_views = [v["view"] for f in e.factions() for v in f["views"]]
    total = Counter()
    for view in [v for v in all_views if not views or v in views]:
        lists = view_lists(e, view)
        write(lists, out / view.replace("/", "__"))
        total["views"] += 1
        total["lists"] += len(lists)
        if verbose:
            print(f"{view}: {len(lists)} lists")
    write(panel(e), out / "_panel")
    return total

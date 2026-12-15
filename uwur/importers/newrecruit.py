"""Import army lists shared on NewRecruit (https://www.newrecruit.eu/app/list/<key>) and map
them onto UWUr_db: faction view, detachments, units (with real model counts and wargear),
leader/support attachments and enhancements.

NewRecruit stores a roster as a tree of selections ({name, option_id, amount, options[],
associated[]}); the public share link resolves through the RPC call `open_share_link`.
Everything is matched to the database by name (normalised + fuzzy); anything that cannot be
matched is reported in `warnings` instead of being guessed silently.
"""
import difflib
import json
import re
import unicodedata
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from ..db import Database
from ..model import Datasheet, Faction

API = "https://www.newrecruit.eu/api/rpc"
UA = {"User-Agent": "Mozilla/5.0 (UWUr importer)", "Accept": "application/json"}


# --------------------------------------------------------------------------- fetching
def share_key(url_or_key: str) -> str:
    m = re.search(r"/list/([A-Za-z0-9_-]+)", url_or_key)
    key = m.group(1) if m else url_or_key.strip().strip("/")
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,64}", key):
        raise ValueError(f"Not a NewRecruit list link or key: {url_or_key!r}")
    return key


def fetch(url_or_key: str, cache_dir: Path | None = None) -> dict:
    """Raw roster JSON for a shared list (cached on disk when cache_dir is given)."""
    key = share_key(url_or_key)
    cached = Path(cache_dir) / f"{key}.json" if cache_dir else None
    if cached and cached.exists():
        return json.loads(cached.read_text(encoding="utf-8"))
    req = urllib.request.Request(f"{API}?p0=open_share_link&p1={key}", headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))
    if not data or "army" not in data:
        raise ValueError(f"NewRecruit list {key!r} not found (deleted or private?)")
    if cached:
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


# --------------------------------------------------------------------------- name matching
def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.replace("’", "'").replace("‘", "'")).encode("ascii", "ignore").decode()
    s = s.lower()  # Kâhl -> kahl
    s = re.sub(r"\bw/\s*", "with ", s)
    s = re.sub(r"\s*\((upgrade|aura)\)", "", s)
    s = re.sub(r"[^a-z0-9' -]+", " ", s)
    return " ".join(s.split())


def singular(s: str) -> str:
    return " ".join(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in s.split())


def best_match(name: str, candidates: list[str], cutoff: float = 0.8) -> str | None:
    """Exact → singular/plural → containment → base name (before 'with') → fuzzy."""
    if not candidates:
        return None
    n = norm(name)
    table = {norm(c): c for c in candidates}
    if n in table:
        return table[n]
    sing = {singular(k): v for k, v in table.items()}
    if singular(n) in sing:
        return sing[singular(n)]
    contained = [v for k, v in table.items() if len(k) > 3 and (k in n or n in k)]
    if len(contained) == 1:
        return contained[0]
    base = singular(n.split(" with ")[0])
    bases = [v for k, v in table.items() if singular(k.split(" with ")[0]) == base]
    if len(bases) == 1:
        return bases[0]
    close = difflib.get_close_matches(n, list(table), n=1, cutoff=cutoff)
    return table[close[0]] if close else None


# --------------------------------------------------------------------------- roster model
@dataclass
class RosterModel:
    model: str  # datasheet model type
    count: int
    wargear: list[str] = field(default_factory=list)  # weapon / wargear-ability names, per model


@dataclass
class RosterUnit:
    uid: str
    datasheet: str
    models: list[RosterModel] = field(default_factory=list)
    enhancement: str | None = None
    attached_to: str | None = None  # uid of the bodyguard unit this leader/support joins
    role: str | None = None  # "leader" | "support" when attached

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for m in self.models:
            out[m.model] = out.get(m.model, 0) + m.count
        return out

    def wargear(self) -> dict[str, list[str]]:
        """build_unit() wargear argument: per model index ("Model#i") when variants differ."""
        out: dict[str, list[str]] = {}
        index: dict[str, int] = {}
        for m in self.models:
            for _ in range(m.count):
                i = index.get(m.model, 0)
                index[m.model] = i + 1
                if m.wargear:
                    out[f"{m.model}#{i}"] = list(m.wargear)
        return out


@dataclass
class Roster:
    key: str
    name: str
    catalogue: str
    view: str
    points: int
    detachments: list[str]
    units: list[RosterUnit]
    warnings: list[str] = field(default_factory=list)
    force_disposition: str = ""  # "Take and Hold", "Purge the Foe"... (sets the primary mission)


# --------------------------------------------------------------------------- parsing
IGNORED_LEAVES = {"warlord"}


def _find_view(db: Database, catalogue: str) -> str:
    """'Imperium - Adeptus Astartes - Blood Angels' -> 'space_marines/blood_angels'."""
    last = norm(catalogue.split(" - ")[-1])
    playable = []
    for folder in db.folders():
        man = db.manifest(folder)
        if man.family and man.chapter is None:
            continue  # book folders (Forge World) are not playable views
        playable.append((folder, man))
        if norm(man.name) == last or norm(man.book) == last:
            return folder
    for folder, man in playable:  # e.g. "Space Marines" catalogue -> codex folder
        if man.chapter == "C0" and last in (norm(man.name), "adeptus astartes"):
            return folder
    raise ValueError(f"No UWUr_db faction for NewRecruit catalogue {catalogue!r}")


def _detachments(node: dict, faction: Faction, warnings: list[str]) -> list[str]:
    names = [d.name for d in faction.detachments]
    out = []
    for leaf in _leaves(node):
        m = best_match(leaf["name"], names, cutoff=0.85)
        if m:
            out.append(m)
        else:
            warnings.append(f"Unknown detachment {leaf['name']!r}")
    return out


def _leaves(node: dict):
    kids = node.get("options") or []
    if not kids:
        yield node
    for k in kids:
        yield from _leaves(k)


def _parse_unit(node: dict, ds: Datasheet, faction: Faction, warnings: list[str]) -> RosterUnit:
    unit = RosterUnit(uid=node.get("uid", ""), datasheet=ds.name)
    model_names = [c.model for c in ds.composition]
    gear_names = [w.name for w in ds.weapons] + [r.name for r in ds.wargear_abilities]
    enh_names = [e.name for d in faction.detachments for e in d.enhancements]
    default_model = model_names[0] if len(model_names) == 1 else None
    found_models: list[RosterModel] = []
    loose_gear: list[str] = []

    def walk(n: dict, current: RosterModel | None) -> None:
        for child in n.get("options") or []:
            name = child.get("name", "")
            amount = int(child.get("amount") or 0)
            low = norm(name)
            if low in IGNORED_LEAVES:
                continue
            if low == "enhancements" or low.endswith(" enhancements"):
                for leaf in _leaves(child):
                    if leaf is child:
                        continue
                    m = best_match(leaf["name"], enh_names, cutoff=0.85)
                    if m:
                        unit.enhancement = m
                    else:
                        warnings.append(f"{ds.name}: unknown enhancement {leaf['name']!r}")
                continue
            if amount:
                has_kids = bool(child.get("options"))
                if not has_kids:  # leaf: a weapon / wargear (or a model with default gear)
                    gear = best_match(name, gear_names, cutoff=0.8)
                    if gear:
                        (current.wargear if current else loose_gear).extend([gear] * amount)
                        continue
                    model = best_match(name, model_names, cutoff=0.8)
                    if model:
                        found_models.append(RosterModel(model, amount))
                    else:
                        warnings.append(f"{ds.name}: unmatched selection {name!r}")
                    continue
                # node with children: a model group ("Nob w/ ...") or a wargear bundle
                model = best_match(name, model_names, cutoff=0.8) if current is None else None
                if model:
                    rm = RosterModel(model, amount)
                    found_models.append(rm)
                    walk(child, rm)
                    continue
            walk(child, current)

    walk(node, None)
    if not found_models and default_model:
        found_models = [RosterModel(default_model, 1)]
    if loose_gear:
        targets = found_models or ([RosterModel(default_model, 1)] if default_model else [])
        if targets:
            for t in targets:
                t.wargear = loose_gear + t.wargear
        else:
            warnings.append(f"{ds.name}: wargear {loose_gear} not attached to a model")
    # Models without explicit wargear keep the datasheet default (build_unit does that).
    unit.models = found_models
    return unit


def parse(db: Database, raw: dict, key: str = "") -> Roster:
    """A NewRecruit roster (the share link's JSON) matched to the database: view, detachments and
    units with their models, wargear, enhancements and attachments; what is not matched is warned."""
    warnings: list[str] = []
    army = raw["army"]
    catalogue_node = (army.get("options") or [{}])[0]
    catalogue = catalogue_node.get("name", "")
    view = _find_view(db, catalogue)
    faction = db.faction(view)
    sheet_names = [d.name for d in faction.datasheets]
    by_name = {d.name: d for d in faction.datasheets}
    detachments: list[str] = []
    disposition = ""
    units: list[RosterUnit] = []
    associations: list[tuple[str, str, str]] = []  # (bodyguard uid, other uid, label)

    for force in catalogue_node.get("options") or []:  # "Army Roster"
        for category in force.get("options") or []:
            cname = norm(category.get("name", ""))
            if cname == "configuration":
                for cfg in category.get("options") or []:
                    if norm(cfg.get("name", "")) == "detachment":
                        detachments += _detachments(cfg, faction, warnings)
                    elif norm(cfg.get("name", "")) == "force disposition":
                        disposition = next((leaf["name"] for leaf in _leaves(cfg) if leaf is not cfg), "")
                continue
            for node in category.get("options") or []:
                if not node.get("amount"):
                    continue
                name = node.get("name", "")
                ds_name = best_match(name, sheet_names, cutoff=0.85)
                if ds_name is None:
                    warnings.append(f"Unknown datasheet {name!r} (not in {faction.name})")
                    continue
                for _ in range(int(node.get("amount") or 1)):
                    units.append(_parse_unit(node, by_name[ds_name], faction, warnings))
                for a in node.get("associated") or []:
                    associations.append((node.get("uid", ""), a.get("uid", ""), a.get("label", "")))

    by_uid = {u.uid: u for u in units}
    for bodyguard_uid, other_uid, label in associations:
        other = by_uid.get(other_uid)
        if other and bodyguard_uid in by_uid:
            other.attached_to = bodyguard_uid
            other.role = "support" if label.lower().startswith("support") else "leader"
    return Roster(key=key, name=raw.get("name") or army.get("name", ""), catalogue=catalogue, view=view,
                  points=int(raw.get("totalCost") or 0), detachments=list(dict.fromkeys(detachments)),
                  units=units, warnings=warnings, force_disposition=disposition)

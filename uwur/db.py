"""The UWUr database (UWUr_db/): one JSON file per datasheet, detachment and faction rule.

Layout:
    UWUr_db/
      core_rules/stratagems/<name>.json
      <faction>/                          single-book faction (e.g. orks)
        faction.json                      FactionManifest
        faction_rules/  detachments/  datasheets/
      <family>/<book>/                    multi-book family (space_marines/_space_marines, .../blood_angels)
        faction.json  faction_rules/  detachments/  datasheets/

Folders follow the book a rule is printed in; *availability* follows `chapters` masks
(None = every sub-faction). `Database.faction("space_marines/blood_angels")` therefore
returns every item of the space_marines family usable by the BA chapter, with chapter-only
variants (points, attachments, weapon profiles) filtered for that chapter.
"""
import copy
import os
import re
import dataclasses
from pathlib import Path

from .model import Datasheet, Faction, FactionManifest, Rule, Stratagem
from .schema import load


def default_root() -> Path:
    """Where the database is: $UWUR_DB, else the copy packaged in the wheel (uwur/_db), else the
    repository's UWUr_db (source checkout / editable install), else an encrypted bundle (packaged
    uwur/_db.enc, or the repository's UWUr_db.enc) opened with the key (uwur.sealed.read_key)."""
    if os.environ.get("UWUR_DB"):
        return Path(os.environ["UWUR_DB"])
    here = Path(__file__).resolve().parent
    for root in (here / "_db", here.parent / "UWUr_db"):
        if (root / "core_rules").exists():
            return root
    for bundle in (here / "_db.enc", here.parent / "UWUr_db.enc"):
        if bundle.is_file():
            from .sealed import open_bundle
            return open_bundle(bundle)
    raise FileNotFoundError("UWUr database not found: set UWUR_DB to the UWUr_db folder")


def slug(name: str) -> str:
    import re
    import unicodedata
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()  # Kâhl -> kahl
    s = name.lower().replace("'", "").replace("’", "")
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


# --------------------------------------------------------------------------- reading
INCLUDE = re.compile(r"You can include ([A-Z][A-Z' -]*[A-Z]) units in your army")


def _available(item, chapter: str | None) -> bool:
    chapters = getattr(item, "chapters", None)
    return chapter is None or chapters is None or chapter in chapters


def _filter_variants(ds: Datasheet, chapter: str | None) -> Datasheet:
    ds = copy.deepcopy(ds)
    for w in ds.weapons:
        w.profiles = [p for p in w.profiles if _available(p, chapter)]
    ds.weapons = [w for w in ds.weapons if w.profiles]
    ds.abilities = [r for r in ds.abilities if _available(r, chapter)]
    ds.wargear_abilities = [r for r in ds.wargear_abilities if _available(r, chapter)]
    ds.points = [p for p in ds.points if _available(p, chapter)]
    ds.attachments = [a for a in ds.attachments if _available(a, chapter)]
    return ds


class Database:
    """Reads the database. Its folder list and the core stratagems are read once (a Database
    does not see files added after); callers get a new list but share the stratagems: copy one
    before changing it."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self._folders: list[str] | None = None
        self._core: list[Stratagem] | None = None

    def manifest(self, path: str) -> FactionManifest:
        return load(self.root / path / "faction.json")

    def folders(self) -> list[str]:
        if self._folders is None:
            self._folders = sorted(str(p.parent.relative_to(self.root)).replace("\\", "/")
                                   for p in self.root.rglob("faction.json"))
        return list(self._folders)

    def _items(self, folder: Path, sub: str) -> list:
        d = folder / sub
        return [load(f) for f in sorted(d.glob("*.json"))] if d.exists() else []

    def faction(self, path: str) -> Faction:
        """A playable faction: the folder's own content plus, for a family member, every
        family item available to its sub-faction."""
        man = self.manifest(path)
        folders = [self.root / path]
        if man.family:
            folders = [self.root / f for f in self.folders() if f.startswith(man.family + "/")]
        chapter = man.chapter
        rules, dets, sheets = [], [], []
        for folder in folders:
            rules += [r for r in self._items(folder, "faction_rules") if _available(r, chapter)]
            dets += [d for d in self._items(folder, "detachments") if _available(d, chapter)]
            sheets += [_filter_variants(s, chapter) for s in self._items(folder, "datasheets")
                       if _available(s, chapter) and not s.legends]
        own = {s.name for s in sheets}
        if man.family:
            # another sub-faction's datasheets a detachment lets in ("You can include DEATHWATCH
            # units in your army": Deathwatch Support), listed only with that detachment
            for det in dets:
                for kw in {k for r in det.rules for k in INCLUDE.findall(r.text)}:
                    for folder in folders:
                        for s in self._items(folder, "datasheets"):
                            if s.name not in own and not s.legends and kw in s.faction_keywords:
                                sheet = _filter_variants(s, (s.chapters or [None])[0])
                                sheet.requires_detachment = [det.name]
                                sheets.append(sheet)
                                own.add(s.name)
        # Only this army's army rules apply: a datasheet of another faction (allies, Cult units)
        # has none of its own here; another faction's army rule is loaded only when one of this
        # army's detachment rules / enhancements grants it (Disciples of Be'lakor: Dark Pacts).
        granted = {n for d in dets for r in [*d.rules, *d.enhancements] for n in r.grants}
        for ref in man.shared:  # datasheets stored with the faction whose book prints them
            sheet = load(self.root / ref)
            if sheet.name in own:
                continue
            for det, kws in man.shared_keywords.get(sheet.name, {}).items():
                sheet.detachment_keywords[det] = sorted(set(sheet.detachment_keywords.get(det, [])) | set(kws))
            sheets.append(sheet)
            folder = (self.root / ref).parent.parent
            names = {r.name for r in rules}
            rules += [r for r in self._items(folder, "faction_rules") if r.name in granted and r.name not in names]
            sheet.army_rules = []
            for key, value in man.shared_overrides.get(sheet.name, {}).items():
                setattr(sheet, key, list(value))  # e.g. HERETIC ASTARTES as Faction keyword
        return Faction(name=man.name, keywords=man.keywords, army_rules=rules, detachments=dets,
                       datasheets=sheets)

    def core_stratagems(self) -> list[Stratagem]:
        if self._core is None:
            self._core = self._items(self.root / "core_rules", "stratagems")
        return list(self._core)


# --------------------------------------------------------------------------- rules
def iter_rules(obj, path=()):
    """Yield (key, Rule) for every Rule nested in obj; key identifies it across imports."""
    if isinstance(obj, Rule):
        yield (*path, type(obj).__name__, obj.name), obj
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        for f in dataclasses.fields(obj):
            if f.name in ("effects",):
                continue
            v = getattr(obj, f.name)
            if isinstance(v, list):
                for x in v:
                    yield from iter_rules(x, (*path, f.name))
            elif dataclasses.is_dataclass(v):
                yield from iter_rules(v, (*path, f.name))


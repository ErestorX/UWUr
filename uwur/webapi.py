"""JSON adapter used by the mathhammer UI (tools/serve_ui.py) over uwur.api: payload dicts in,
JSON-ready dicts out. Applications should use uwur.api directly.

Payload:
{
  "attacker": Side, "defender": Side,
  "phase": "shooting" | "fight",
  "weapons": ["Bolt Rifle:Focused Fire", "Bolt Pistol", ...],     # attacker weapons used (default: all)
  "distance": 12, "flags": [...], "activated": [...], "selections": {rule: choice},
  "stats": {...}, "trials": 4000, "seed": 1,
  "allocation": ["Boy", "Boss Nob"],       # defender's model order (types or "Boy#3"; bodyguard, then characters)
  "precision_target": "Warboss",           # CHARACTER (type or name) [PRECISION] attacks go to first
  "pool_order": ["Intercessor Squad/Bolt Rifle - Focused Fire", ...],   # pools[i].id, resolution order
  "config": {"fish_for_crits": false, "use_lethal_hits": true, "roll_mod_cap": 1}
}
Side:
{
  "view": "space_marines/blood_angels", "datasheet": "Intercessor Squad",
  "counts": {"Intercessor": 9}, "wargear": {"Intercessor#0": [...]}, "keyword_choice": null,
  "attached": [{"datasheet": "Lieutenant", ...}],      # Leader / support units (UnitSpec fields)
  "leader": {"datasheet": "Captain", "counts": {}} | null,   # one more attached unit
  "detachments": ["Gladius Task Force"],
  "enhancement": "Artificer Armour" | null,            # on the CHARACTER model; the bodyguard's own: "component_enhancement"
  "stratagems": ["Armour of Contempt", "Command Re-Roll"],
  "selections": {rule: choice}, "activated": [...],    # this side's own, for the rules it owns
  "support": [Support dict], "extra_effects": ["off: hit+1"]   # see uwur.api.specs
}
The top-level "selections" / "activated" apply to both sides.
"""
from pathlib import Path

from .api import Engine
from .api.build import ApiError, BuiltSide
from .api.specs import Conditions, Side, Support, UnitSpec
from .db import Database

_ENGINES: dict[str, Engine] = {}


def engine(db: Database) -> Engine:
    key = str(Path(db.root).resolve())
    if key not in _ENGINES:
        _ENGINES[key] = Engine(db=db)
    return _ENGINES[key]


def _unit(spec: dict) -> UnitSpec:
    return UnitSpec(spec["datasheet"], counts=spec.get("counts"), wargear=spec.get("wargear"),
                    keyword_choice=spec.get("keyword_choice"), enhancement=spec.get("enhancement"))


def to_side(side: dict) -> Side:
    """Payload Side -> api.Side (the bodyguard's own enhancement is "component_enhancement")."""
    unit = _unit({**side, "enhancement": side.get("component_enhancement")})
    unit.attached = [_unit(a) for a in side.get("attached") or []]
    if side.get("leader"):
        unit.attached.append(_unit(side["leader"]))
    return Side(side["view"], unit, list(side.get("detachments") or []), list(side.get("stratagems") or []),
                dict(side.get("selections") or {}), list(side.get("activated") or []), side.get("enhancement"),
                [Support.from_dict(x) for x in side.get("support") or []], list(side.get("extra_effects") or []))


def build_side(db: Database, side: dict, selections: dict | None = None) -> BuiltSide:
    try:
        return engine(db).build(to_side(side), selections)
    except KeyError as e:
        raise ApiError(f"Missing field {e}") from None


def conditions(payload: dict) -> Conditions:
    cfg = payload.get("config") or {}
    return Conditions(phase=payload.get("phase", "shooting"), distance=payload.get("distance"),
                      flags=list(payload.get("flags") or []), activated=list(payload.get("activated") or []),
                      selections=dict(payload.get("selections") or {}), stats=dict(payload.get("stats") or {}),
                      allocation=list(payload.get("allocation") or []), precision_target=payload.get("precision_target"),
                      pool_order=list(payload.get("pool_order") or []),
                      roll_mod_cap=cfg.get("roll_mod_cap", 1), fish_for_crits=bool(cfg.get("fish_for_crits", False)),
                      use_lethal_hits=bool(cfg.get("use_lethal_hits", True)))


def compute(db: Database, payload: dict) -> dict:
    from .api.duel import run
    cond = conditions(payload)
    try:
        sides = to_side(payload["attacker"]), to_side(payload["defender"])
    except KeyError as e:
        raise ApiError(f"Missing field {e}") from None
    # "trials": 0 -> expected values only (the page's fast first step); else a simulation too
    trials = int(payload.get("trials", 4000))
    trials = 0 if trials <= 0 else max(100, min(trials, 200000))
    eng = engine(db)
    with eng.lock:  # the matchup sets its units' characteristics: one at a time (Engine)
        att, dfn, sit = eng.matchup(*sides, cond)
        r = run(att, dfn, sit, list(payload.get("weapons") or []), trials, payload.get("seed", 1))
    out = r.to_dict()
    del out["weapons"]
    return out


def options(db: Database, payload: dict) -> dict:
    """{attacker: Side, defender: Side, phase} -> flags / optional / choices / stratagems."""
    from dataclasses import asdict
    o = engine(db).options(to_side(payload["attacker"]), to_side(payload["defender"]),
                           payload.get("phase", "shooting"))
    return asdict(o)


def matrix(db: Database, payload: dict) -> dict:
    """{a: ArmyList, b: ArmyList, phases?, conditions?, trials?} (uwur.api.specs dicts)."""
    from .api import ArmyList
    return engine(db).matrix(ArmyList.from_dict(payload["a"]), ArmyList.from_dict(payload["b"]),
                             tuple(payload.get("phases") or ("shooting", "fight")),
                             Conditions.from_dict(payload.get("conditions") or {}),
                             int(payload.get("trials", 0))).to_dict()


def allocate(db: Database, payload: dict) -> dict:
    """{attackers: ArmyList, targets: ArmyList, phase?, conditions?, objective?, units?, target_units?, trials?}"""
    from .api import ArmyList
    return engine(db).allocate(ArmyList.from_dict(payload["attackers"]), ArmyList.from_dict(payload["targets"]),
                               payload.get("phase", "shooting"), Conditions.from_dict(payload.get("conditions") or {}),
                               payload.get("objective", "points"), payload.get("units"), payload.get("target_units"),
                               int(payload.get("trials", 2000))).to_dict()


# --------------------------------------------------------------------------- NewRecruit
def load_lists(db: Database, urls: list[str], cache_dir=None) -> list[dict]:
    """Fetch and map NewRecruit shared lists; each unit group = bodyguard + attached units."""
    from dataclasses import asdict

    from .importers import newrecruit
    out = []
    for url in urls:
        if not url or not url.strip():
            continue
        try:
            key = newrecruit.share_key(url)
            roster = newrecruit.parse(db, newrecruit.fetch(key, cache_dir), key)
        except Exception as e:  # report per list, keep the other one usable
            out.append({"url": url, "error": str(e)})
            continue
        units = {u.uid: u for u in roster.units}
        groups = []
        for u in roster.units:
            if u.attached_to and u.attached_to in units:
                continue  # shown inside its bodyguard's group
            members = [u] + [o for o in roster.units if o.attached_to == u.uid]
            members = [members[0]] + sorted(members[1:], key=lambda m: m.role != "leader")
            label = " + ".join([m.datasheet for m in members[1:]] + [u.datasheet])
            groups.append({"uid": u.uid, "label": label, "members": [
                {**asdict(m), "counts": m.counts(), "wargear": m.wargear()} for m in members]})
        out.append({"url": url, "key": roster.key, "name": roster.name, "catalogue": roster.catalogue,
                    "view": roster.view, "points": roster.points, "detachments": roster.detachments,
                    "groups": groups, "warnings": roster.warnings})
    return out

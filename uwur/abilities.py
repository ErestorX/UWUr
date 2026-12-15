"""Weapon abilities (24.xx, shown in [BRACKETS]) and core unit/model abilities.

Weapon abilities may be restricted to targets with given keywords, e.g.
[LETHAL HITS: VEHICLE] or [SUSTAINED HITS 1: INFANTRY/BEASTS] (24.01): that restriction is
the `keywords` field shared by every weapon ability.

Abilities only *describe* the rule; their mechanics live in uwur.engine.
"""
import re
from dataclasses import dataclass, field

from .dice import Dice
from .schema import register


# --------------------------------------------------------------------------- weapon abilities
@dataclass
class WeaponAbility:
    keywords: str | None = field(default=None, kw_only=True)

    @property
    def key(self) -> str:
        """Identity used for the 'duplicated abilities are not cumulative' rule (24.02)."""
        return type(self).__name__


def _simple(name: str):
    cls = dataclass(type(name, (WeaponAbility,), {"__module__": __name__}))
    return register(cls)


Assault = _simple("Assault")                      # 24.04 can shoot after advancing
CloseQuarters = _simple("CloseQuarters")          # 24.07 ([PISTOL] is an alias, 24.27)
DevastatingWounds = _simple("DevastatingWounds")  # 24.10
ExtraAttacks = _simple("ExtraAttacks")            # 24.11
Hazardous = _simple("Hazardous")                  # 24.15
Heavy = _simple("Heavy")                          # 24.16 +1 hit if braced
IgnoresCover = _simple("IgnoresCover")            # 24.18
IndirectFire = _simple("IndirectFire")            # 24.19
Lance = _simple("Lance")                          # 24.21 +1 wound after charging
LethalHits = _simple("LethalHits")                # 24.23
OneShot = _simple("OneShot")                      # 24.26
Precision = _simple("Precision")                  # 24.28
Psychic = _simple("Psychic")                      # 24.29 may ignore BS/WS & hit modifiers
Torrent = _simple("Torrent")                      # 24.37 auto-hit
TwinLinked = _simple("TwinLinked")                # 24.38 re-roll wound roll


@register
@dataclass
class Anti(WeaponAbility):
    """[ANTI-X Y+] (24.03): unmodified wound roll of Y+ vs X is a critical wound.

    The X keyword is stored in the shared `keywords` field."""

    threshold: int = 6


@register
@dataclass
class Blast(WeaponAbility):
    """[BLAST] / [BLAST X] (24.05): +X attack dice per 5 models in the target."""

    x: int = 1


@register
@dataclass
class Cleave(WeaponAbility):
    """[CLEAVE X] (24.06): as Blast, melee, only if the weapon picked a single target."""

    x: int = 1


@register
@dataclass
class Melta(WeaponAbility):
    """[MELTA X] (24.25): +X to D if target within half range."""

    x: int = 1


@register
@dataclass
class RapidFire(WeaponAbility):
    """[RAPID FIRE X] (24.30): +X attack dice if target within half range (X can be random:
    [RAPID FIRE D6+3])."""

    x: int | Dice = 1


@register
@dataclass
class SustainedHits(WeaponAbility):
    """[SUSTAINED HITS X] (24.36): a critical hit scores X additional hits."""

    x: Dice = Dice(plus=1)


@register
@dataclass
class OtherWeaponAbility(WeaponAbility):
    """A weapon ability the engine does not know (kept verbatim, flagged for review)."""

    text: str = ""

    @property
    def key(self) -> str:
        return f"Other:{self.text.upper()}"


# --------------------------------------------------------------------------- core abilities
@dataclass
class CoreAbility:
    @property
    def key(self) -> str:
        return type(self).__name__


def _core(name: str):
    return register(dataclass(type(name, (CoreAbility,), {"__module__": __name__})))


DeepStrike = _core("DeepStrike")
FightsFirst = _core("FightsFirst")
Hover = _core("Hover")
Infiltrators = _core("Infiltrators")
Leader = _core("Leader")
Stealth = _core("Stealth")
Support = _core("Support")
SuperHeavyWalker = _core("SuperHeavyWalker")


@register
@dataclass
class FeelNoPain(CoreAbility):
    x: int = 6
    against: str = "all"  # "all" | "mortal" (mortal wounds only) | "psychic" (psychic attacks)


@register
@dataclass
class LoneOperative(CoreAbility):
    distance: int = 12


@register
@dataclass
class DeadlyDemise(CoreAbility):
    x: Dice = Dice(plus=1)


@register
@dataclass
class Scouts(CoreAbility):
    distance: int = 6


@register
@dataclass
class FiringDeck(CoreAbility):
    x: int = 1


@register
@dataclass
class Damaged(CoreAbility):
    """Damaged X (24.39): while remaining wounds <= X, the model's attacks have -1 to hit."""

    x: int = 1


@register
@dataclass
class OtherCoreAbility(CoreAbility):
    """A core ability the engine does not know (kept verbatim, flagged for review)."""

    text: str = ""


# --------------------------------------------------------------------------- parsing
_NAMES = {
    "assault": Assault, "close-quarters": CloseQuarters, "pistol": CloseQuarters,
    "devastating wounds": DevastatingWounds, "extra attacks": ExtraAttacks,
    "hazardous": Hazardous, "heavy": Heavy, "ignores cover": IgnoresCover,
    "indirect fire": IndirectFire, "lance": Lance, "lethal hits": LethalHits,
    "one shot": OneShot, "precision": Precision, "psychic": Psychic,
    "torrent": Torrent, "twin-linked": TwinLinked,
}
_WITH_X = {"blast": Blast, "cleave": Cleave, "melta": Melta, "rapid fire": RapidFire,
           "sustained hits": SustainedHits}
_ANTI_RE = re.compile(r"^anti-(.+?)\s+(\d)\+$")


def parse_weapon_ability(text: str) -> WeaponAbility:
    """Parse one ability as printed on a datasheet, e.g. 'Sustained Hits 1: INFANTRY',
    'Anti-Fly 2+', 'Melta 2', 'Rapid Fire 1', 'Blast', 'PISTOL'."""
    raw = " ".join(text.strip().strip("[]").split())
    raw = re.sub(r"(?i)\bnon-\s+", "non-", raw).replace(" / ", "/")
    restriction = None
    if ":" in raw:
        raw, restriction = (s.strip() for s in raw.split(":", 1))
    low = raw.lower()
    if m := _ANTI_RE.match(low):
        return Anti(keywords=m.group(1).upper(), threshold=int(m.group(2)))
    if low in _NAMES:
        return _NAMES[low](keywords=restriction)
    for name, cls in _WITH_X.items():
        if low == name:
            return cls(keywords=restriction)
        if low.startswith(name + " "):
            arg = low[len(name) + 1:]
            x = Dice.parse(arg) if cls is SustainedHits or (cls is RapidFire and not arg.isdigit()) else int(arg)
            return cls(x=x, keywords=restriction)
    raise ValueError(f"Unknown weapon ability {text!r}")


_CORE_SIMPLE = {"deep strike": DeepStrike, "fights first": FightsFirst, "hover": Hover,
                "infiltrators": Infiltrators, "leader": Leader, "stealth": Stealth,
                "support": Support, "super-heavy walker": SuperHeavyWalker,
                "lone operative": LoneOperative}


def parse_core_ability(text: str) -> CoreAbility:
    """'Deep Strike', 'Feel No Pain 5+', 'Deadly Demise D3', 'Scouts 6"', 'Damaged 1-4' ...
    Unknown text becomes OtherCoreAbility."""
    raw = " ".join(text.replace("’", "'").replace("”", '"').split())
    low = raw.lower().rstrip(".")
    if low in _CORE_SIMPLE:
        return _CORE_SIMPLE[low]()
    if m := re.fullmatch(r"feel no pain (\d)\+(?: (?:vs|against) (mortal wounds|psychic attacks))?", low):
        against = {"mortal wounds": "mortal", "psychic attacks": "psychic"}.get(m.group(2) or "", "all")
        return FeelNoPain(int(m.group(1)), against)
    if m := re.fullmatch(r"deadly demise (.+?)(?: \(.+ only\))?", low):  # "D6+3 (Szarekh model only)"
        return DeadlyDemise(Dice.parse(m.group(1)))
    if m := re.fullmatch(r'scouts (\d+)"?', low):
        return Scouts(int(m.group(1)))
    if m := re.fullmatch(r'lone operative (\d+)"?', low):
        return LoneOperative(int(m.group(1)))
    if m := re.fullmatch(r"firing deck (\d+)", low):
        return FiringDeck(int(m.group(1)))
    if m := re.fullmatch(r"damaged (?:1-)?(\d+)(?: wounds remaining)?", low):
        return Damaged(int(m.group(1)))
    return OtherCoreAbility(text=raw)


def defined_by_rules(ability: str, rule_names: set[str]) -> bool:
    """A weapon ability the datasheet defines itself: [CONVERSION] by its Conversion ability,
    [C'TAN POWER] by Powers of the C'tan."""
    a = ability.lower()
    return a in rule_names or any(f"{m.group(1)} power" == a for n in rule_names
                                  if (m := re.fullmatch(r"powers of the (.+)", n)))


def parse_weapon_abilities(text: str) -> list[WeaponAbility]:
    """Parse a comma-separated ability list."""
    return [parse_weapon_ability(t) for t in text.split(",") if t.strip()]

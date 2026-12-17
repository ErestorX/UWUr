"""What the app stores and sends: units, army lists, sides of a matchup and the situation.

All plain dataclasses with to_dict() / from_dict() (JSON-friendly, defaults omitted)."""
from dataclasses import MISSING, dataclass, field, fields, replace


def _to_dict(obj) -> dict:
    out = {}
    for f in fields(obj):
        value = getattr(obj, f.name)
        default = f.default_factory() if f.default_factory is not MISSING else f.default
        if value == default:
            continue
        if isinstance(value, list):
            value = [v.to_dict() if hasattr(v, "to_dict") else v for v in value]
        elif hasattr(value, "to_dict"):
            value = value.to_dict()
        out[f.name] = value
    return out


@dataclass
class UnitSplit:
    """One of the two units a unit was split into in the Declare Battle Formations step
    (Engine.split): the rule that split it ("Combat Squads", or the TRANSPORT, "Venom"), which of
    the two it is (1 carries the attached units) and the model counts of the unit before the split
    (its points are shared between the two by model count)."""

    rule: str
    part: int
    whole: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return _to_dict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "UnitSplit":
        return cls(**d)


@dataclass
class UnitState:
    """What a unit has lost part-way through the battle (Side.state).

    lost:   the models removed, by name as DuelResult.defender["instances"] names them
            ("Intercessor#3", "Captain")
    wounds: model name -> wounds lost by a model still on the table (under its W)
    Whatever the rules derive from losses (below starting / half strength, a Leader whose bodyguard
    is gone, Damaged X) follows from it."""

    lost: list[str] = field(default_factory=list)
    wounds: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return _to_dict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "UnitState":
        return cls(**d)


@dataclass
class UnitSpec:
    """One unit of a list: a datasheet, its models and wargear, plus attached Leader/support units.

    counts:  model type -> number of models (default: composition minimum)
    wargear: model type (or "<model type>#<i>" for one model) -> weapon / wargear names, replacing
             the default wargear
    enhancement: enhancement carried by this datasheet's CHARACTER model (or the unit, UPGRADE)
    attached: Leader / support units joined to this one (bodyguard first, attached after)
    copy:    which unit of its datasheet this is in the list (2 for the 2nd...), for stepped
             points ("1st-2nd units" / "3rd+ units"); None = the 1st. ArmyList.side fills it.
    keywords: keywords the army's detachments let this unit take when mustering
             (Rule.muster: Steel Hammer's CHARACTER on a Baneblade, a Pactbound Zealots Mark of Chaos)
    split:   set on the units Engine.split makes: their counts may be under the datasheet's minimum"""

    datasheet: str
    counts: dict[str, int] | None = None
    wargear: dict[str, list[str]] | None = None
    keyword_choice: str | None = None
    enhancement: str | None = None
    attached: list["UnitSpec"] = field(default_factory=list)
    label: str | None = None  # display name in the app (default: "Leader + Bodyguard")
    copy: int | None = None
    split: UnitSplit | None = None
    keywords: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        part = f" ({self.split.part}/2)" if self.split else ""
        if self.label:
            return self.label + part
        return " + ".join([a.datasheet for a in self.attached] + [self.datasheet + part])

    def to_dict(self) -> dict:
        return _to_dict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "UnitSpec":
        d = dict(d)
        d["attached"] = [cls.from_dict(a) for a in d.get("attached") or []]
        if d.get("split"):
            d["split"] = UnitSplit.from_dict(d["split"])
        return cls(**d)


@dataclass
class Support:
    """A unit of the side's army that is not in the fight but lends it its rules: auras ("while a
    friendly unit is within 6\" of this model"), abilities that select a friendly unit, marks left
    on the enemy (Purge and Cleanse), and its enemy-scoped rules ("enemy units within 6\"...").

    activated / selections: its optional rules being used and its rules' choices (by rule name)
    distance: inches to the supported unit (None: within any aura range); a rule giving a range
              ("within 6\"") only lends its friendly effects within it
    rules: the rules it lends (None: all that apply)
    supports: in ArmyList.support, the indices of the list's units it supports (None: all others)"""

    unit: UnitSpec
    activated: list[str] = field(default_factory=list)
    selections: dict[str, str | list[str]] = field(default_factory=dict)
    distance: float | None = None
    rules: list[str] | None = None
    supports: list[int] | None = None

    def to_dict(self) -> dict:
        return _to_dict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Support":
        d = dict(d)
        d["unit"] = UnitSpec.from_dict(d["unit"])
        return cls(**d)


@dataclass
class ArmyList:
    """An army: its faction view (a UWUr_db folder, e.g. "space_marines/blood_angels"), detachments
    and units. selections: army-wide choices of rule options (Voice of Command orders, Prioritised
    Efficiency, Combat Drugs...), as Situation.selections."""

    view: str
    detachments: list[str] = field(default_factory=list)
    units: list[UnitSpec] = field(default_factory=list)
    name: str = ""
    selections: dict[str, str | list[str]] = field(default_factory=dict)
    points: int | None = None  # as declared by the list source (NewRecruit); see Engine.validate
    warnings: list[str] = field(default_factory=list)  # from the list import
    force_disposition: str = ""  # "Take and Hold", "Purge the Foe"... as declared by the list source
    # units of the list lending their rules to others in every matchup (Support.supports says which)
    support: list[Support] = field(default_factory=list)

    def side(self, unit: "UnitSpec | int | str", stratagems: list[str] = (), selections: dict | None = None,
             activated: list[str] = (), support: list["Support | int"] | None = None) -> "Side":
        """The side of a matchup for one of the list's units (an index, a UnitSpec or its name).
        selections: this matchup's choices for the side, over the army-wide ones.
        support: the list's units lending it their rules (indices or Support); default: the list's
        own `support` entries for this unit.
        The unit and its attached units get their copy number in the list (UnitSpec.copy)."""
        if isinstance(unit, int):
            index, unit = unit, self.units[unit]
        elif isinstance(unit, str):
            unit = next(u for u in self.units if u.name == unit)
            index = self.units.index(unit)
        else:
            index = next((i for i, u in enumerate(self.units) if u is unit), None)
        if support is None:
            helpers = [s for s in self.support if self._index(s.unit) != index
                       and (s.supports is None or index in s.supports)]
        else:
            helpers = [Support(self.units[s]) if isinstance(s, int) else s for s in support]
        if index is not None:
            unit = self._numbered(index)
        return Side(self.view, unit, list(self.detachments), list(stratagems),
                    {**self.selections, **(selections or {})}, list(activated), support=helpers)

    def _numbered(self, index: int) -> UnitSpec:
        """The list's index-th unit with the copy number of it and of its attached units: their
        place among the list's units of the same datasheet, attached ones included, in list order
        (bodyguard, then its attached units). The second unit of a split one is the same copy."""
        seen: dict[str, int] = {}
        for i, spec in enumerate(self.units):
            copies = []
            for part in [spec, *spec.attached]:
                if not (part.split and part.split.part > 1):
                    seen[part.datasheet] = seen.get(part.datasheet, 0) + 1
                copies.append(seen[part.datasheet] if seen[part.datasheet] > 1 else None)
            if i == index:
                return replace(spec, copy=copies[0],
                               attached=[replace(a, copy=c) for a, c in zip(spec.attached, copies[1:])])
        raise IndexError(index)

    def _index(self, unit: UnitSpec) -> int | None:
        """The list position of a unit: the same object, else the first equal one."""
        return next((i for i, u in enumerate(self.units) if u is unit),
                    next((i for i, u in enumerate(self.units) if u == unit), None))

    def to_dict(self) -> dict:
        return _to_dict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ArmyList":
        d = dict(d)
        d["units"] = [UnitSpec.from_dict(u) for u in d.get("units") or []]
        d["support"] = [Support.from_dict(s) for s in d.get("support") or []]
        return cls(**d)


@dataclass
class Side:
    """One unit with its army context, as it fights in a matchup."""

    view: str
    unit: UnitSpec
    detachments: list[str] = field(default_factory=list)
    stratagems: list[str] = field(default_factory=list)  # used by this side in the matchup
    # this side's choices in the rules it owns (army-wide ones and the matchup's): they apply to its
    # rules only, so both sides can pick differently in the same rule (Take Aim vs Take Cover)
    selections: dict[str, str | list[str]] = field(default_factory=dict)
    activated: list[str] = field(default_factory=list)  # this side's optional rules being used
    enhancement: str | None = None  # legacy: one enhancement for the side, on its CHARACTER model
    support: list[Support] = field(default_factory=list)  # units of the army lending it their rules
    # ad-hoc effects in the UWUr DSL ("off: hit+1", "def: core Feel No Pain 5+"), each applied as one more rule of
    # the side: a buff from outside the list, or a "what if"
    extra_effects: list[str] = field(default_factory=list)
    state: UnitState | None = None  # what the unit has lost (None: the full unit)

    @classmethod
    def of(cls, view: str, datasheet: str, **kw) -> "Side":
        """A one-off side: Side.of("orks", "Boyz", counts={"Boy": 19, "Boss Nob": 1})."""
        side_kw = {k: kw.pop(k) for k in ("detachments", "stratagems", "selections", "activated", "enhancement",
                                          "support", "extra_effects", "state") if k in kw}
        return cls(view, UnitSpec(datasheet, **kw), **side_kw)

    def to_dict(self) -> dict:
        return _to_dict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Side":
        d = dict(d)
        d["unit"] = UnitSpec.from_dict(d["unit"])
        d["support"] = [Support.from_dict(s) for s in d.get("support") or []]
        if d.get("state"):
            d["state"] = UnitState.from_dict(d["state"])
        return cls(**d)


@dataclass
class Conditions:
    """The situation of a matchup (uwur.engine.Situation without the rules).

    distance: inches between the units; None = in range but not within half range or any
              "within X inches" band
    flags: board states, e.g. "attacker.charged", "target.in_cover" (see Engine.options)
    activated: optional rules used ("you can...", once per battle), by both sides
    selections: rule name -> chosen option / weapon / model, for both sides; a side's own
                Side.selections / Side.activated replace these for the rules it owns
    turn:     whose turn it is: "attacker" (the attacking unit's player), "defender", or None (the
              Shooting phase is the attacker's, the Fight phase either); the stratagems offered and
              used follow it"""

    phase: str = "shooting"
    distance: float | None = None
    flags: list[str] = field(default_factory=list)
    activated: list[str] = field(default_factory=list)
    selections: dict[str, str | list[str]] = field(default_factory=dict)
    stats: dict[str, int] = field(default_factory=dict)
    # Defender's allocation order, as model type names ("Intercessor") or model names
    # ("Intercessor#3"): bodyguard groups first, then CHARACTER models; a model named comes before
    # the other models of its group (wounded models still come first). See
    # DuelResult.defender["model_types"] and ["instances"].
    allocation: list[str] = field(default_factory=list)
    # CHARACTER model (or model type) [PRECISION] attacks go to first
    precision_target: str | None = None
    # Order the attack pools are resolved in (DuelResult.pools[i]["id"]); simulation only.
    pool_order: list[str] = field(default_factory=list)
    roll_mod_cap: int | None = 1
    fish_for_crits: bool = False
    use_lethal_hits: bool = True
    turn: str | None = None

    def with_phase(self, phase: str) -> "Conditions":
        return replace(self, phase=phase)

    def to_dict(self) -> dict:
        return _to_dict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Conditions":
        return cls(**d)

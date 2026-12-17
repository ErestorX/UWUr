"""Static game data: profiles, weapons, datasheets, rules, stratagems, enhancements,
detachments and factions. Everything here is plain data, JSON-serialisable via uwur.schema.

Each rule keeps its verbatim `text` next to its machine-readable `effects`, plus a
`fidelity` flag saying how much of the text the effects capture (docs/encoding.md).
"""
import re
from dataclasses import dataclass, field

from .abilities import CoreAbility, WeaponAbility
from .dice import Dice
from .effects import Effect
from .keywords import keyword_set
from .schema import register

MELEE = None  # WeaponProfile.range for melee weapons


@register
@dataclass
class ModelProfile:
    """Datasheet profile line (02.02). Sv/InSv/Ld are the number before the '+'.
    Sv of 7 (e.g. Bloodletters '7+') means no usable armour save; None means '-'."""

    M: int | None
    T: int
    Sv: int | None
    W: int
    Ld: int | None
    OC: int | None
    InSv: int | None = None


@register
@dataclass
class WeaponProfile:
    name: str
    range: int | None  # inches; None == Melee
    A: Dice
    skill: int | None  # BS or WS; None == '-' (e.g. Torrent weapons)
    S: int | None
    AP: int
    D: Dice
    abilities: list[WeaponAbility] = field(default_factory=list)
    hunter: str | None = None  # Hunter profile: only targets units with these keywords (04.01.03), "MONSTER/VEHICLE"
    chapters: list[str] | None = None  # only available to these sub-factions (None = all)

    @property
    def is_melee(self) -> bool:
        return self.range is None

    def hunts(self, keywords) -> bool:
        """Can target a unit with these keywords: always, unless a Hunter profile whose keywords
        it has none of."""
        return hunts(self.hunter, keywords)

    def has(self, ability_type: type) -> bool:
        return any(isinstance(a, ability_type) for a in self.abilities)


def hunts(hunter: str | None, keywords) -> bool:
    """A profile with these Hunter keywords ("MONSTER/VEHICLE", None: not a Hunter profile) can
    target a unit with these keywords."""
    return not hunter or any(k.strip() in keywords for k in re.split(r"[/,]", hunter))


@register
@dataclass
class Weapon:
    """A weapon with one or more profiles (04.01.03), e.g. Bolt Rifle (Focused Fire / Saturation)."""

    name: str
    profiles: list[WeaponProfile]

    def profile(self, name: str | None = None, melee: bool | None = None) -> WeaponProfile:
        """`melee`: prefer a profile of that type (a weapon with a ranged and a melee profile,
        possibly of the same name: Guardian Spear)."""
        found = [p for p in self.profiles if name is None or p.name == name
                 or p.name.endswith(f"- {name}") or p.name.endswith(f"– {name}")]
        if not found:
            raise KeyError(f"{self.name} has no profile {name!r}")
        return next((p for p in found if melee is None or p.is_melee == melee), found[0])


@register
@dataclass
class MusterKeywords:
    """Keywords a detachment lets units take when the army is mustered: Steel Hammer's "select one
    or more ASTRA MILITARUM TITANIC units ... to gain the CHARACTER keyword", Pactbound Zealots'
    Mark of Chaos. units: the units it applies to (a TARGET-like phrase, uwur.eligibility);
    one_of: the unit takes one of `keywords` (a choice), else it may take them all."""

    keywords: list[str]
    units: str
    one_of: bool = False


@register
@dataclass
class Rule:
    """Any rule: datasheet ability, wargear ability, army rule, detachment rule..."""

    name: str
    text: str = ""
    encoding: str = ""  # effects written in the UWUr DSL (uwur/dsl.py); compiled into `effects`
    effects: list[Effect] = field(default_factory=list)
    # "full" | "partial" | "none" (analysed: not combat math) | "todo" (not analysed yet)
    fidelity: str = "full"
    optional: bool = False  # player chooses to use it (once-per-battle abilities, "you can"...)
    picks: int = 1  # how many of its `option:` labels can be selected together
    picks_detachment: str | None = None  # ...only with this detachment (otherwise 1)
    # army rules this rule gives to units with all the listed keywords (Shadow Legion's Disciples
    # of Be'lakor: Dark Pacts to SHADOW LEGION UNDIVIDED units): rule name -> keywords
    grants: dict[str, list[str]] = field(default_factory=dict)
    usage: str | None = None  # e.g. "once per battle, per unit"
    notes: str = ""
    tags: list[str] = field(default_factory=list)  # e.g. ["psychic"], section names
    chapters: list[str] | None = None  # only for these sub-factions (None = all)
    ref: str = ""  # rulebook reference number, e.g. "15.02"
    muster: list[MusterKeywords] = field(default_factory=list)  # keywords units may take at muster
    # how long one use's effect lasts (uwur.structure.duration): attack | phase | turn | command |
    # battle | instant; "" = not structured (derived from the text when asked)
    lasts: str = ""


@register
@dataclass
class Timing:
    """When a stratagem is used (uwur.structure.timing). phases: [] = any phase; turn: your |
    opponent | either; step: start | end | during (on a trigger) | None (any time in the phase);
    trigger: what it answers (TRIGGERS in uwur.structure: selected_to_shoot, enemy_has_shot,
    enemy_declared_charge, destroyed... "other" with the text kept); actor: friendly | enemy, the
    unit whose action triggers it."""

    phases: list[str] = field(default_factory=list)
    turn: str = "either"
    step: str | None = None
    trigger: str | None = None
    actor: str | None = None
    text: str = ""


@register
@dataclass
class Targeting:
    """What a stratagem targets (uwur.structure.targeting). side: friendly | enemy; count: 1, 2...
    or "all"; what: unit | model; that: the unit of its trigger ("That ... unit"); units: the
    phrase naming them (uwur.eligibility); conditions: tokens such as within:6, unengaged, engaged,
    wounded, below_starting_strength, in_reserves, embarked, charged, on_objective, battle_shocked,
    not_selected_to_shoot..."""

    side: str = "friendly"
    count: str = "1"
    what: str = "unit"  # ("kind" is the schema's type tag)
    that: bool = False
    units: str = ""
    conditions: list[str] = field(default_factory=list)
    text: str = ""


@register
@dataclass
class Stratagem(Rule):
    cp: int = 1
    category: str = ""  # "Core", "<Detachment name>"...
    turn: str = "either"  # "your" | "opponent" | "either"
    when: str = ""
    target: str = ""
    restrictions: str = ""
    phases: list[str] = field(default_factory=list)  # phases in which it is usable
    timing: Timing | None = None  # structured `when` (uwur.structure)
    targeting: Targeting | None = None  # structured `target`


@register
@dataclass
class Enhancement(Rule):
    points: int = 0
    eligibility: str = ""  # keyword expression, e.g. "CAPTAIN" or "ADEPTUS ASTARTES INFANTRY"
    upgrade: bool = False  # 11th ed. UPGRADE: given to a unit rather than a model
    weapons: list["Weapon"] = field(default_factory=list)  # "This model has the following weapon"


@register
@dataclass
class Detachment:
    name: str
    dp: int = 1  # Detachment Points cost (25.03)
    rules: list[Rule] = field(default_factory=list)
    enhancements: list[Enhancement] = field(default_factory=list)
    stratagems: list[Stratagem] = field(default_factory=list)
    flavour: str = ""
    code: str = ""  # source identifier
    book: str = ""
    force_dispositions: list[str] = field(default_factory=list)
    unique: str | None = None  # UNIQUE tag: one detachment per tag in an army
    chapters: list[str] | None = None  # sub-factions that can use it (None = all)


@register
@dataclass
class ModelType:
    name: str
    profile: ModelProfile
    base: str = ""
    keywords: list[str] | None = None  # None -> same as datasheet keywords


@register
@dataclass
class CompositionLine:
    model: str
    min: int
    max: int
    wargear: list[str] = field(default_factory=list)  # default wargear (weapon names)
    # models added during the battle (Horrors' Split): split_per of them for each destroyed
    # split_from model; 0 at the start, the source line can then drop to 0 (Datasheet.count_bounds)
    split_from: str | None = None
    split_per: int = 1


@register
@dataclass
class PointsCost:
    """One line of a datasheet's points: a unit size (or a wargear surcharge), for some copies."""
    models: int
    points: int
    tier: str = ""  # e.g. "1st-2nd units", "3rd+ units"
    item: str | None = None  # wargear surcharge: "per <item>" (models is then 0)
    chapters: list[str] | None = None  # only for these sub-factions (None = all)
    # model counts this row prices ({"Wolf Guard Headtaker": 3, "Hunting Wolf": 3}) when the
    # source breaks the unit size down; None = any composition with `models` models
    composition: dict[str, int] | None = None

    def covers(self, copy: int) -> bool:
        """Whether this row prices the list's copy-th unit of the datasheet ("1st-2nd units",
        "3rd+ units", "1st units"); a row without a tier prices every copy."""
        m = re.match(r"(\d+)\D*?(?:-(\d+)\D*?)?(\+)?\s+units?$", self.tier)
        if not m:
            return True
        first, last, plus = m.groups()
        return int(first) <= copy and (plus is not None or copy <= int(last or first))


@register
@dataclass
class Attachment:
    """LEADER / SUPPORT section: which bodyguard units this unit can join (19.01)."""

    role: str  # "leader" | "support"
    units: list[str]
    chapters: list[str] | None = None  # only for these sub-factions (None = all)


@register
@dataclass
class Datasheet:
    """A unit's datasheet: profiles, weapons, composition, rules, points, and where it comes from."""
    name: str
    faction_keywords: list[str]
    keywords: list[str]
    models: list[ModelType]
    weapons: list[Weapon]
    composition: list[CompositionLine] = field(default_factory=list)
    core_abilities: list[CoreAbility] = field(default_factory=list)
    army_rules: list[str] = field(default_factory=list)  # names, resolved against the Faction
    abilities: list[Rule] = field(default_factory=list)
    wargear_abilities: list[Rule] = field(default_factory=list)
    wargear_options: list[str] = field(default_factory=list)  # verbatim text for now
    attachments: list[Attachment] = field(default_factory=list)
    points: list[PointsCost] = field(default_factory=list)
    transport: str = ""  # TRANSPORT section text
    book: str = ""  # publication, e.g. "Space Marines", "Blood Angels"
    chapters: list[str] | None = None  # sub-factions that can include it (None = all)
    legends: bool = False
    unavailable_in: list[str] = field(default_factory=list)  # detachments that cannot include it
    source: str = ""  # where the data comes from
    errata: list[str] = field(default_factory=list)  # corrections applied to the source data
    # datasheets of models that belong to this unit but are targeted separately (Canis Rex and
    # its pilot Sir Hekhtur): the calculator lets the user pick which one is attacked / attacks
    linked: list[str] = field(default_factory=list)
    # keywords the datasheet has only in some detachments (Chaos Daemons: SHADOW LEGION in the
    # Shadow Legion detachment): detachment name -> keywords
    detachment_keywords: dict[str, list[str]] = field(default_factory=dict)
    # detachments through which alone the unit can be included (a World Eaters army includes
    # BLOOD LEGIONS units only with Khorne Daemonkin): listed only while one of them is selected
    requires_detachment: list[str] = field(default_factory=list)
    # "select one of the keywords below: this model has that keyword and the additional wargear"
    # (Soul Grinder's Daemonic Allegiance): keyword -> extra wargear; the first is the default
    keyword_choices: dict[str, list[str]] = field(default_factory=dict)

    def weapon(self, name: str) -> Weapon:
        for w in self.weapons:
            if w.name == name:
                return w
        raise KeyError(f"{self.name} has no weapon {name!r}")

    def model_type(self, name: str) -> ModelType:
        for m in self.models:
            if m.name == name:
                return m
        raise KeyError(f"{self.name} has no model {name!r}")

    def count_bounds(self, counts: dict[str, int] | None = None) -> dict[str, tuple[int, int]]:
        """Allowed model counts per composition line given the (clamped) current counts: a split
        line holds at most split_per x (destroyed source models), and its source can drop to 0."""
        counts = counts or {}
        sources = {ln.split_from for ln in self.composition if ln.split_from}
        destroyed: dict[str, int] = {}
        out = {}
        for ln in self.composition:
            if ln.split_from:
                made = ln.split_per * destroyed.get(ln.split_from, 0)
                lo, hi = 0, min(ln.max, made)
            else:
                lo, hi = (0 if ln.model in sources else ln.min), ln.max
            out[ln.model] = (lo, hi)
            n = max(lo, min(hi, counts.get(ln.model, ln.min)))
            destroyed[ln.model] = max(0, (made if ln.split_from else ln.max) - n)
        return out

    def clamp_counts(self, counts: dict[str, int] | None = None) -> dict[str, int]:
        bounds = self.count_bounds(counts)
        return {ln.model: max(bounds[ln.model][0], min(bounds[ln.model][1], int((counts or {}).get(ln.model, ln.min))))
                for ln in self.composition}

    def starting_models(self, counts: dict[str, int] | None = None) -> int:
        """Models the unit starts with (points): split lines are added during the battle."""
        counts = counts or {}
        sources = {ln.split_from for ln in self.composition if ln.split_from}
        return sum(ln.max if ln.model in sources else counts.get(ln.model, ln.min)
                   for ln in self.composition if not ln.split_from)

    def all_keywords(self, model: ModelType | None = None) -> frozenset[str]:
        own = model.keywords if model and model.keywords is not None else self.keywords
        # The datasheet name is itself a keyword (02.01.01).
        return keyword_set([*own, *self.faction_keywords, self.name])


@register
@dataclass
class Faction:
    name: str
    keywords: list[str]
    army_rules: list[Rule] = field(default_factory=list)
    detachments: list[Detachment] = field(default_factory=list)
    datasheets: list[Datasheet] = field(default_factory=list)


@register
@dataclass
class FactionManifest:
    """faction.json at the root of each database folder."""

    name: str
    keywords: list[str]  # faction keywords
    book: str = ""  # publication whose content lives in this folder
    edition: int = 11
    chapter: str | None = None  # sub-faction code (e.g. "BA"; "C0" = codex, no supplement)
    family: str | None = None  # folder grouping sub-factions that share content ("space_marines")
    # datasheets printed in another faction's book and stored there (paths under UWUr_db), e.g.
    # the Imperial Knights' Adeptus Mechanicus allies; loaded with the army rules they name
    shared: list[str] = field(default_factory=list)
    # detachment keywords this faction gives to shared datasheets (Chaos Daemons' Shadow Legion
    # gives SHADOW LEGION to Chaos Space Marines units): datasheet name -> detachment -> keywords
    shared_keywords: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    # shared datasheets only included through a detachment ("you can include the following
    # HERETIC ASTARTES units": Shadow Legion): datasheet name -> detachments
    shared_detachments: dict[str, list[str]] = field(default_factory=dict)
    # how a shared datasheet changes in this army: datasheet name -> {"army_rules": [...],
    # "faction_keywords": [...]}. Units included through a rule of this army have no army rule of
    # their own (a detachment may grant one, Rule.grants); Cult of the Dark Gods also replaces
    # their Faction keywords with HERETIC ASTARTES.
    shared_overrides: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    source: str = ""
    notes: str = ""

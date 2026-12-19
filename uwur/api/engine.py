"""Engine: the entry point for apps. Holds the database, caches factions and built units."""
import functools
import json
import threading
from dataclasses import replace
from pathlib import Path

from ..db import Database, default_root
from ..model import Detachment, Enhancement, Faction, Stratagem
from . import (allocation, cards, catalog, explain as explains, duel as duels, lists, matrix as matrices, profile as profiles,
               sequence as sequences, split as splits, support)
from .build import ApiError, BuiltSide, build_side, sheet, stratagem_pool
from .specs import ArmyList, Conditions, Side


def _locked(method):
    """Run the method holding the engine's lock (see Engine)."""
    @functools.wraps(method)
    def run(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return run


def _check_turn(phase: str, turn: str | None) -> None:
    if turn not in (None, *catalog.TURNS):
        raise ApiError(f"turn must be one of {catalog.TURNS} or None, not {turn!r}")
    if phase == "shooting" and turn == "defender":
        raise ApiError("a unit shoots in its own player's turn: the Shooting phase with turn='defender'")


def _in_turn(built: BuiltSide, role: str, cond: Conditions) -> BuiltSide:
    """The side without the stratagems it cannot use in this turn (Stratagem.turn)."""
    kept = [r for r in built.rules if not isinstance(r, Stratagem) or catalog.turn_allowed(r, role, cond.phase, cond.turn)]
    if len(kept) == len(built.rules):
        return built
    dropped = sorted(r.name for r in built.rules if all(r is not k for k in kept))
    return replace(built, rules=kept, notes=built.notes + [f"not in this turn: {', '.join(dropped)}"])


class Engine:
    """    engine = Engine()                      # packaged database (or UWUR_DB, or a path)
    army = engine.load_newrecruit(url)     # -> ArmyList
    engine.duel(army.side(0), Side.of("orks", "Boyz"), Conditions(phase="shooting"))
    engine.matrix(army_a, army_b)
    engine.allocate(army_a, army_b, phase="shooting")

    Built units are cached and shared: treat what build() returns as read-only. A matchup sets its
    units' characteristics for its situation (Storm Shield +1 W...), so the engine computes one at a
    time: its methods hold `lock` (re-entrant), and code resolving a matchup() itself holds it too."""

    def __init__(self, db_root: str | Path | None = None, db: Database | None = None):
        self.db = db or Database(db_root or default_root())
        self._factions: dict[str, Faction] = {}
        self._built: dict[str, BuiltSide] = {}
        self._states: dict[str, set[str]] = {}
        self._enh_words: dict[tuple, dict[str, set[str]]] = {}
        self.lock = threading.RLock()

    # ------------------------------------------------------------------ catalogue
    def faction(self, view: str) -> Faction:
        if view not in self._factions:
            try:
                self._factions[view] = self.db.faction(view)
            except FileNotFoundError:
                raise ApiError(f"Unknown faction view {view!r}") from None
        return self._factions[view]

    def core_stratagems(self) -> list[Stratagem]:
        return self.db.core_stratagems()

    def factions(self) -> list[dict]:
        """Playable factions and their views (sub-factions): [{key, name, views: [{view, name}]}]."""
        out: dict[str, dict] = {}
        for folder in self.db.folders():
            if folder == "core_rules":
                continue
            m = self.db.manifest(folder)
            if m.family:
                if m.chapter is None:
                    continue  # book folder (e.g. Forge World): content reached through the sub-factions
                fam = out.setdefault(m.family, {"key": m.family, "name": m.family.replace("_", " ").title(), "views": []})
                fam["views"].append({"view": folder, "name": "Codex (no supplement)" if m.chapter == "C0" else m.name})
            else:
                out[folder] = {"key": folder, "name": m.name, "views": [{"view": folder, "name": m.name}]}
        for f in out.values():
            f["views"].sort(key=lambda v: (not v["name"].startswith("Codex"), v["name"]))
        return sorted(out.values(), key=lambda f: f["name"])

    def detachments(self, view: str) -> list[Detachment]:
        return list(self.faction(view).detachments)

    def _dets(self, view: str, names) -> list[Detachment]:
        names = set(names)
        return [d for d in self.faction(view).detachments if d.name in names]

    def datasheets(self, view: str, detachments=()):
        """Datasheets an army of this view can include with these detachments."""
        dets = set(detachments)
        return [ds for ds in self.faction(view).datasheets
                if (not ds.requires_detachment or dets & set(ds.requires_detachment))
                and not dets & set(ds.unavailable_in)]

    def datasheet(self, view: str, name: str):
        return sheet(self.faction(view), name)

    def stratagems(self, view: str, detachments=()) -> list[Stratagem]:
        return stratagem_pool(self.db, self._dets(view, detachments))

    def enhancements(self, view: str, detachments=(), datasheet: str | None = None) -> list[Enhancement]:
        """The detachments' enhancements; with a datasheet, only those it is eligible for."""
        out = [e for d in self._dets(view, detachments) for e in d.enhancements]
        if datasheet is None:
            return out
        words = self.enhancement_words(view, detachments)
        mine = words.get(datasheet) or catalog.enhancement_words(self.datasheet(view, datasheet), self._dets(view, detachments))
        return [e for e in out if catalog.enhancement_eligible(e, mine, catalog.enhancement_waivers(e, list(words.values())))]

    def enhancement_words(self, view: str, detachments=()) -> dict[str, set[str]]:
        """Each datasheet's keyword words for enhancement eligibility with these detachments
        (catalog.enhancement_words), cached."""
        key = (view, tuple(sorted(detachments)))
        if key not in self._enh_words:
            dets = self._dets(view, detachments)
            self._enh_words[key] = {ds.name: catalog.enhancement_words(ds, dets) for ds in self.datasheets(view, detachments)}
        return self._enh_words[key]

    # ------------------------------------------------------------------ units
    @_locked
    def build(self, side: Side, selections: dict | None = None) -> BuiltSide:
        # the unit alone: what supports it is added per matchup (support.lent_to)
        key = json.dumps([replace(side, support=[], extra_effects=[]).to_dict(), selections or {}],
                         sort_keys=True, default=str)
        if key not in self._built:
            self._built[key] = build_side(self.db, self.faction(side.view), side, selections)
        return self._built[key]

    @_locked
    def rules(self, side: Side) -> list[catalog.RuleInPlay]:
        """Rules in play for the side's unit, with where each comes from."""
        return catalog.rules_in_play(self.build(side, side.selections))

    @_locked
    def weapons(self, side: Side, phase: str = "shooting") -> list[catalog.WeaponChoice]:
        """The unit's weapons in the phase, all used by default (catalog.weapons)."""
        return catalog.weapons(self.build(side, side.selections), phase)

    @_locked
    def options(self, attacker: Side, defender: Side, phase: str = "shooting",
                turn: str | None = None) -> catalog.SituationOptions:
        """Flags, optional rules, choices, stratagems and resources that matter for this matchup
        (with the rules the sides' supporting units lend, named "<rule> (<unit>)"); turn: whose
        turn it is (Conditions.turn)."""
        _check_turn(phase, turn)
        cond = Conditions(phase=phase, turn=turn)
        att, dfn = self.build(attacker, attacker.selections), self.build(defender, defender.selections)
        att = replace(att, rules=att.rules + support.lent_to(self, attacker, cond, att).rules)
        dfn = replace(dfn, rules=dfn.rules + support.lent_to(self, defender, cond, dfn).rules)
        managed = self._faction_states(attacker.view) | self._faction_states(defender.view)
        pools = {"attacker": self.stratagems(attacker.view, attacker.detachments),
                 "defender": self.stratagems(defender.view, defender.detachments)}
        return catalog.situation_options(att, dfn, phase, managed, pools, turn)

    def _faction_states(self, view: str) -> set[str]:
        if view not in self._states:
            self._states[view] = catalog.faction_states(self.faction(view), self.core_stratagems())
        return self._states[view]

    # ------------------------------------------------------------------ computations
    @_locked
    def duel(self, attacker: Side, defender: Side, conditions: Conditions | None = None,
             weapons: list[str] | None = None, trials: int = 0, seed: int | None = 1) -> duels.DuelResult:
        """attacker's unit attacks defender's unit. weapons: "Name" / "Name:Profile" (default: every
        weapon of the phase, best profile against this target); trials > 0 adds a simulation."""
        cond = conditions or Conditions()
        att, dfn, sit = self.matchup(attacker, defender, cond)
        return duels.run(att, dfn, sit, weapons, trials, seed)

    @_locked
    def matchup(self, attacker: Side, defender: Side, cond: Conditions):
        """The built units and the engine situation of a matchup, supporting units included. With
        Conditions.turn, a stratagem its side cannot use in that turn is left out (with a note)."""
        _check_turn(cond.phase, cond.turn)
        att = self.build(attacker, duels.own_selections(cond, attacker))
        dfn = self.build(defender, duels.own_selections(cond, defender))
        if cond.turn:
            att, dfn = _in_turn(att, "attacker", cond), _in_turn(dfn, "defender", cond)
        lent = {"attacker": support.lent_to(self, attacker, cond, att),
                "defender": support.lent_to(self, defender, cond, dfn)}
        return att, dfn, duels.situation(cond, att, dfn, attacker, defender, lent)

    def stratagem_card(self, view: str, name: str, detachments=()) -> "cards.StratagemCard":
        """A stratagem as data (cards.py): timing, targeting, lasts, CP and limits, its effects (computed
        or not: Actions) and the datasheets it can target."""
        return cards.card(self, view, name, detachments)

    def stratagem_targets(self, view: str, name: str, detachments=()) -> list[str]:
        """The view's datasheets the stratagem can target (with these detachments)."""
        return cards.targets(self, view, cards.find(self, view, name, detachments), detachments)

    @_locked
    def explain(self, attacker: Side, defender: Side, conditions: Conditions | None = None,
                weapons: list[str] | None = None) -> explains.Explanation:
        """Why each rule of the duel (same arguments as duel()) applied or not, both sides (explain.py)."""
        return explains.explain(self, attacker, defender, conditions, weapons)

    @_locked
    def sequence(self, defender: Side, attacks: list[sequences.Attack], trials: int = 4000,
                 seed: int | None = 1, max_outcomes: int = 20) -> sequences.SequenceResult:
        """Several attacks into one unit, in order, damage carrying over (sequence.py); a sequence
        of one attack draws the same dice as duel() with the same seed."""
        return sequences.run(self, defender, attacks, trials, seed, max_outcomes)

    @_locked
    def profile(self, side: Side, conditions: Conditions | None = None) -> profiles.UnitProfile:
        """The unit's models and defensive rules (profile.py)."""
        return profiles.profile(self, side, conditions)

    @_locked
    def charge(self, side: Side, distance: float, conditions: Conditions | None = None) -> float:
        """The chance that the unit's charge roll reaches `distance` inches (profile.charge)."""
        return profiles.charge(self, side, distance, conditions)

    @_locked
    def support_options(self, army: ArmyList, unit: int, role: str = "attacker",
                        phase: str = "shooting") -> list[support.SupportOption]:
        """The list's other units that can lend this unit rules that matter in the phase, as
        attacker or defender (to put in Side.support / ArmyList.side(support=...))."""
        return support.support_options(self, army, unit, role, phase)

    def load_newrecruit(self, url: str, cache_dir: str | Path | None = None) -> ArmyList:
        return lists.load_newrecruit(self, url, cache_dir)

    @_locked
    def split_options(self, army: ArmyList) -> list[splits.SplitOption]:
        """The list's units that can be split in two (Combat Squads, Let Loose the Wolves, or a
        TRANSPORT of the list such as a Venom), each with the two units it would make."""
        return splits.options(self, army)

    @_locked
    def split(self, army: ArmyList, choices: dict[int, str]) -> ArmyList:
        """The list with the chosen units (index -> SplitOption.rule) replaced by their two units."""
        return splits.split(self, army, choices)

    @_locked
    def validate(self, army: ArmyList) -> lists.ListReport:
        return lists.validate(self, army)

    @_locked
    def matrix(self, a: ArmyList, b: ArmyList, phases=("shooting", "fight"),
               conditions: Conditions | None = None, trials: int = 0) -> matrices.Matrix:
        return matrices.build(self, a, b, phases, conditions, trials)

    @_locked
    def allocate(self, attackers: ArmyList, targets: ArmyList, phase: str = "shooting",
                 conditions: Conditions | None = None, objective: str = "points",
                 units=None, target_units=None, trials: int = 2000, seed: int | None = 1) -> allocation.Plan:
        return allocation.allocate(self, attackers, targets, phase, conditions, objective,
                                   units, target_units, trials, seed)

"""UWUr engine API for applications.

    from uwur.api import Engine, Side, Conditions
    engine = Engine()
    army = engine.load_newrecruit("https://www.newrecruit.eu/app/list/XXXX")
    enemy = engine.load_newrecruit("https://www.newrecruit.eu/app/list/YYYY")
    engine.duel(army.side(0), enemy.side(2), Conditions(phase="fight", flags=["attacker.charged"]))
    engine.matrix(army, enemy)                      # every unit against every unit, both ways
    engine.allocate(army, enemy, phase="shooting")  # who shoots what

See docs/api.md."""
from .allocation import Assignment, Plan, TargetOutcome
from .build import ApiError, BuiltSide
from .cards import EffectCard, StratagemCard
from .catalog import Choice, Resource, RuleInPlay, SituationOptions, WeaponChoice, select_type
from .duel import DuelResult
from .explain import ExplainEntry, Explanation
from .engine import Engine
from .lists import ListReport, UnitReport
from .matrix import Cell, Matrix
from .profile import BodyProfile, UnitProfile
from .sequence import Attack, SequenceResult, StepResult
from .specs import ArmyList, Conditions, Side, Support, UnitSpec, UnitSplit, UnitState
from .split import SplitOption
from .support import LentRule, SupportOption

__all__ = ["Engine", "ArmyList", "UnitSpec", "Side", "Support", "Conditions", "DuelResult", "Matrix", "Cell", "Plan",
           "Assignment", "TargetOutcome", "SituationOptions", "Choice", "RuleInPlay", "WeaponChoice", "select_type",
           "ListReport", "UnitReport", "BuiltSide", "ApiError", "SupportOption", "LentRule", "UnitSplit",
           "SplitOption", "UnitState", "Attack", "StepResult", "SequenceResult", "Resource", "UnitProfile",
           "BodyProfile", "StratagemCard", "EffectCard", "Explanation", "ExplainEntry"]

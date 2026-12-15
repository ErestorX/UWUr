"""UWUr -- Universal Warhammer 40k Unit representation (11th edition).

Importing the package registers every serialisable class (see uwur.schema). Applications use
uwur.api (Engine, ArmyList, UnitSpec, Side, Conditions): see docs/api.md."""
from . import abilities, conditions, effects, model  # noqa: F401  (registration side effects)
from .army import Unit, attach, build_unit
from .dice import Dice
from .schema import dump, from_data, load, to_data
from .api import Engine  # noqa: E402  (after the registrations above)

__all__ = ["Dice", "Engine", "Unit", "attach", "build_unit", "dump", "load", "to_data", "from_data"]

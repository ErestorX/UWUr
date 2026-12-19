# UWUr engine API

UWUr is a Warhammer 40,000 (11th edition) rules engine: every faction's datasheets, detachments,
enhancements and stratagems, with their rules encoded so the engine applies them to attacks.
Applications use it through `uwur.api`.

## Install

```
pip install -e path/to/UWUr          # while developing both
pip install path/to/UWUr             # a wheel with the database packaged inside
pip install git+https://github.com/<owner>/<repo>.git
```

Python 3.10+, with `numpy` (the simulation) and `cryptography` (the encrypted database). The database is published **encrypted**
(`UWUr_db.enc`, packaged as `uwur/_db.enc`): it opens with a key read from `$UWUR_KEY`, from the
file named by `$UWUR_KEY_FILE`, or from a `uwur.key` file (repository root, then home folder). The
key is never in the repository. The first use decrypts the database once into a cache folder
(`$UWUR_CACHE`, else `~/.cache/uwur`).

The database is found at `$UWUR_DB`, else a plain `UWUr_db` folder (packaged, or in the
repository), else the encrypted bundle. `Engine("path/to/UWUr_db")` overrides all of them.

## Quick start

```python
from uwur.api import Engine, ArmyList, UnitSpec, Side, Conditions

engine = Engine()

# Lists: from NewRecruit, or built by hand
mine = engine.load_newrecruit("https://www.newrecruit.eu/app/list/AwCnh")
theirs = ArmyList("orks", ["War Horde"], [
    UnitSpec("Boyz", counts={"Boy": 19, "Boss Nob": 1}),
    UnitSpec("Warboss"),
    UnitSpec("Meganobz", attached=[UnitSpec("Big Mek")]),
])
engine.validate(theirs)          # ListReport: points per unit, warnings

# One unit against another
r = engine.duel(mine.side(0), theirs.side(1),
                Conditions(phase="fight", flags=["attacker.charged"]), trials=4000)
r.damage, r.kills, r.points_removed, r.sim["p_wipe"]

# Every unit against every unit, both ways, shooting and fight
m = engine.matrix(mine, theirs)
m.best_targets("a", 0, "shooting")   # my unit 0's targets, best first
m.threats_to("a", 0)                 # what hurts my unit 0 most
m.to_rows()                          # flat rows for a table / DataFrame

# Who should shoot what
plan = engine.allocate(mine, theirs, phase="shooting", objective="points")
plan.assignments, plan.targets       # with each target's simulated chance of being destroyed
```

## Specs (what the app stores)

All are dataclasses with `to_dict()` / `from_dict()` (JSON, defaults omitted).

| Spec | Fields |
|---|---|
| `UnitSpec` | `datasheet`, `counts` (model type -> number), `wargear` (model type or `"Model#i"` -> weapon/wargear names), `keyword_choice`, `enhancement`, `attached` (Leader/support `UnitSpec`s), `label`, `copy` (which unit of its datasheet it is in the list, for stepped points; `army.side(i)` fills it), `split` (`UnitSplit`: set on the two units `engine.split` makes), `keywords` (keywords the list's detachments let the unit take at muster, `Rule.muster`: Steel Hammer's CHARACTER on a TITANIC unit, Houndpack Lance's on a WAR DOG, a Pactbound Zealots Mark of Chaos; a keyword no detachment offers is ignored with a note) |
| `ArmyList` | `view` (faction folder, e.g. `"space_marines/blood_angels"`), `detachments`, `units`, `name`, `selections` (army-wide rule choices), `points`, `warnings`, `force_disposition`, `support` (`Support`s lent to its units in every matchup) |
| `Side` | one unit in its army context: `view`, `unit`, `detachments`, `stratagems` used, `selections` and `activated` (this side's own choices and optional rules, see below), `support` (units of its army lending it their rules), `extra_effects` (ad-hoc effects in the DSL). `army.side(i, selections=..., support=[j, k])` or `Side.of("orks", "Boyz", counts=...)` |
| `Support` | a unit of the army not in the fight that lends it its rules: `unit`, `activated` / `selections` (its own optional rules and choices), `distance` (inches to the supported unit; `None` = within any aura range), `rules` (the rules it lends; `None` = all), `supports` (in `ArmyList.support`: the list's units it supports; `None` = all others) |
| `UnitState` | what a unit has lost part-way through the battle (`Side.state`, `None` = the full unit): `lost` (the models removed, by name as `DuelResult.defender["instances"]` names them: `"Intercessor#3"`, `"Captain"`), `wounds` (model name -> wounds lost by a model still on the table, under its W). It applies in both roles: a defender keeps it (damage carries on), an attacker attacks with the models left, with their own state (Damaged X). What the rules derive from losses follows: below starting / half strength, a Leader whose bodyguard is gone is no longer attached (its "while leading a unit" rules stop, the bodyguard's rules are gone). An unknown model, or wounds at or over the model's W, is an `ApiError` |
| `Conditions` | `phase` (`"shooting"`/`"fight"`), `distance` (inches; `None` = in range, no half-range bonus), `flags`, `activated` (optional rules used), `selections`, `stats`, `allocation` (defender's model order: bodyguard groups, then characters, by model type or model name), `precision_target` (the CHARACTER model, or model type, [PRECISION] attacks go to first), `pool_order` (attack pools' resolution order, by pool `id`), `roll_mod_cap`, `fish_for_crits`, `use_lethal_hits`, `turn` (whose turn it is: `"attacker"` = the attacking unit's player's, `"defender"`, `None` = the Shooting phase is the attacker's, the Fight phase either: a stratagem its side cannot use in that turn is left out of the duel with a note `"not in this turn: ..."`, and of `options`; the Shooting phase with `"defender"` is an `ApiError`) |

Views are listed by `engine.factions()`.

### Splitting units

In the Declare Battle Formations step some units can be split in two: by a rule of their own
datasheet (Combat Squads, Old Greymanes: two halves; Let Loose the Wolves: the Headtakers and the
Hunting Wolves; Taktikal Know-wotz: two units of 5) or by a TRANSPORT of the list, one unit per
transport (Venom: KABALITE WARRIORS, HAND OF THE ARCHON or WYCHES; Ynnari Venom, Kapricus Carrier,
Sagitaur, Immolator, Sisters of Battle Immolator). A unit is split once at most.

```python
for o in engine.split_options(army):      # SplitOption: unit (index), rule, transport, parts
    print(o.unit, o.rule, [p.name for p in o.parts])
split = engine.split(army, {0: "Venom", 3: "Combat Squads"})   # a new ArmyList
engine.matrix(split, enemy)               # the two units are ordinary units of the list
```

`engine.split` replaces each chosen unit, in place, by its two units ("Kabalite Warriors (1/2)",
"Kabalite Warriors (2/2)"); `Support.supports` indices follow. Halves are as equal as possible (the
first unit takes the extra model) and keep the special models together: models with the same type
and wargear form a group, the rarest groups go to the first unit, the most common loadout fills the
rest of it and makes up the second. Attached Leader / support units and the enhancement go with the
first unit. Each unit's counts can be under the datasheet's minimum, its starting strength is its
own models, and the unit's points are shared by model count (both stay the same copy of the
datasheet for stepped points). Not modelled: which unit keeps an ability the rule gives to one of
them (Kommandos' Bomb Squig / Found 'Em!, the Cherub) and which starts embarked in the transport.

## Rules browser

| Call | Returns |
|---|---|
| `factions()` | `[{key, name, views: [{view, name}]}]` |
| `detachments(view)`, `datasheets(view, detachments)`, `datasheet(view, name)` | model objects (`uwur.model`) |
| `stratagems(view, detachments)` | the detachments' stratagems + core stratagems |
| `enhancements(view, detachments, datasheet=None)` | with a datasheet, only those it is eligible for |
| `rules(side)` | `RuleInPlay(rule, source)` for the unit: abilities, army rules, detachment rules, enhancements, stratagems |
| `weapons(side, phase)` | `WeaponChoice(name, count, profiles, melee, default, close_quarters, hunter)`, all used by default. `hunter` maps each Hunter profile (04.01.03) to the keywords it can target (`{"Melta Rifle - Hunter": "MONSTER/VEHICLE"}`): not a choice to offer, the duel uses it against those targets and the other profile otherwise; `choices()` lists the profiles left to pick from. `alternatives` (Fight phase): the melee weapons a model carrying this one must choose between (making attacks, step 1: one melee weapon, plus all its [EXTRA ATTACKS] ones), to show as one choice like a weapon's profiles: Lucius' Blade of the Laer and Lash of Torment. The engine has each model fight with the first of the selected weapons it carries; `duel()` puts the best against the target first, among all of them with `weapons=None`, among the ones named otherwise (name only one to force it). Each model (not MONSTER/VEHICLE) shoots its [CLOSE-QUARTERS] weapons or its other ranged weapons (24.07): with both types selected, the engine picks per model the type it has more of (other weapons on a tie); `select_type(choices, close_quarters)` selects one type for every model (the user picked a weapon of that type) |
| `options(attacker, defender, phase, turn=None)` | `SituationOptions`: `flags` (flag -> rules testing it), `optional` (side -> its optional rules), `choices` (side -> rule -> `Choice(kind, labels, side, picks, scope, window)`), `stratagems` (side -> usable ones that change the attack, in that turn: `Conditions.turn`; the states they test count as tested, so a choice's option or a board flag only such a stratagem tests is offered without it being used: Gene-Wrought Might's `attacker.doctrine.assault`; a stratagem used in an earlier phase whose effect is still on, "until the end of the turn" or "until the start of your next Command phase", is offered in the later phases (and either turn for the latter) when it changes the attack, sets a state or gives a keyword one of the side's rules tests: Instant of Grace's CHARACTER for Angelic Inheritors' Legacy of the Angel, Adaptive Strategy's doctrines; a keyword a stratagem in `Side.stratagems` gives is applied to the unit), `resources` (side -> `Resource`s, below); the rules the sides' supporting units lend are included, named `"<rule> (<unit>)"`. `Choice.scope`: `"army"` (an army or detachment rule's option: one choice for the whole army, such as Combat Doctrines) or `"unit"`; a `"model"` choice lists only the models the rule's model conditions allow (Epic Challenge: CHARACTER models), and with none chosen the rule goes to the only one, else to the one making the most attacks in the phase; `Choice.window`: how long the choice holds, read from the rule text (`"phase"`, `"turn"`, `"battle_round"`, `"battle"`, `None` where it does not say) |
| `Resource` | what a side can spend: `key` (`"strat:<name>"`, `"rule:<name>"`), `name`, `kind` (`"stratagem"` / `"optional"`), `cp` (0 for rules), `limit` (`"phase"` / `"turn"` / `"battle_round"` / `"battle"`, `None` = none), `scope` (`"army"`: one use per limit for the whole army; `"unit"`: each unit its own), `phases`, `turn` (`"your"` / `"opponent"` / `"either"`), `usage` (the rule's text when it says more than limit and scope, "twice per battle"), `lasts` (how long one use's effect lasts, from the text: `"attack"` = one attacking unit's attacks, "until that enemy unit has attacked"; `"phase"`, the default for a stratagem changing attacks in a Shooting or Fight phase; `"turn"`; `"command"` = until the start of its player's next Command phase, the rest of that turn and the opponent's turn; `"battle"`; `None` = instantaneous or not about attacks: Command Re-Roll). `catalog.duration(rule)` gives the same for any rule, and `catalog.covers(resource, played_in, turn="your")` the `(turn, phase)` pairs with attacks one use covers (Instant of Grace played in your Command phase: your Shooting and Fight phases and the opponent's). Stratagems: once per phase across the army (core rules) unless their own usage says more; optional rules with a usage limit (`Rule.usage`, "once per battle, per unit"); optional rules without one are not resources |
| `profile(side, conditions=None)` | `UnitProfile`: `name`, `points`, `models`, `wounds`, `keywords`, `bodies` (`BodyProfile` per model type, bodyguard first then characters: `type`, `count`, `character`, `M`, `T`, `Sv`, `InSv`, `W`, `OC`, as its own rules make them), `defences` (kind -> the rules giving it: `feel_no_pain`, `invulnerable`, `save`, `save_modifier`, `save_reroll`, `hit_modifier`, `skill_modifier`, `wound_modifier`, `ap_reduction`, `damage_reduction`, `toughness`, `wounds`, `cover`), `best` (the strongest value per kind, `None` without a number). Read against a plain attack: in the conditions' phase with what applies in them (cover, its stratagems), else in the Shooting and Fight phases with no situation. A save a rule gives that the model already beats (a 6+ invulnerable aura on a 4++ model) is left out |
| `explain(attacker, defender, conditions=None, weapons=None)` | `Explanation` (same arguments as `duel()`): `entries` (`ExplainEntry`), both sides, one per rule in play (abilities, wargear, enhancements, detachment and army rules, stratagems used, supporting units' lent rules named `"<rule> (<unit>)"`), per stratagem offered but not used, per weapon ability of the attacks made (`"[MELTA 2]"`) and per core ability that matters (Damaged, Feel No Pain, Stealth). Each has `name` (as `options()` names it), `side`, `source` (datasheet, enhancement, detachment, army, stratagem, support, weapon, core), `kind` (rule, stratagem, weapon ability, core ability), `status` (`applied`, `condition_not_met`, `optional_off`, `choice_not_made`, `not_this_phase_or_weapon`, `not_modelled`, `no_effect_in_duel`), `reason` ("needs attacker.charged", "target not INFANTRY", "only melee attacks", "fidelity none: ..."), `condition` (what to change: `{"flag": ...}`, `{"keyword": ..., "of": "target"}`, `{"phase": ...}`, `{"weapons": ...}`, `{"choice": rule}`, `{"activate": rule}`, `{"stat": ...}`), `pools` (the `DuelResult.pools[i]["id"]` it changed), `fidelity`, `notes`, and for an applied rule that only grants weapon abilities or sets states: `granted` (`["[RAPID FIRE 1]"]`, `["riled_up"]`) and `inert_because` when none of it acts in this duel (`"[RAPID FIRE 1]: needs half range"`, `"riled_up: nothing it enables applies here"`): applied, but the damage does not change. Built from the engine's own `gather()` on each pool; about 10 ms. `by_name(side)` indexes the entries |
| `stratagem_card(view, name, detachments=())` | `StratagemCard`: `name`, `category`, `cp`, `text` / `when` / `target`, `timing` (`Timing`: `phases`, `turn`, `step` start / end / during, `trigger` such as `selected_to_shoot`, `enemy_has_shot`, `enemy_declared_charge`, `destroyed`, `actor` friendly / enemy), `targeting` (`Targeting`: `side`, `count`, `what` unit / model, `that` (the trigger's unit), `units`, `conditions` such as `within:9`, `unengaged`, `wounded`, `not_selected_to_shoot`), `lasts`, `limit` / `scope` / `usage`, `fidelity`, `notes`, `effects` (`EffectCard`: `encoding`, `modelled` (the engine computes it), `actions`: the kinds of what it does outside attacks), `modelled` (full / partial / none over its effects) and `targets` (the view's datasheets it can target) |
| `stratagem_targets(view, name, detachments=())` | the view's datasheets the stratagem can target (granted and muster keywords included; [] for an enemy target) |
| `charge(side, distance, conditions=None)` | the chance that the unit's charge roll (2D6) reaches `distance` inches, with the charge modifiers and re-rolls of its rules (`charge+1`, `reroll charge`) and a Command Re-Roll in `side.stratagems` |
| `support_options(army, unit, role, phase)` | the list's other units whose rules can change this unit's attacks (`role="attacker"`) or the attacks against it (`"defender"`): `SupportOption(unit, name, rules)`, each rule a `LentRule(name, scope, range, optional, choices, flags)` |

`options` is what a matchup screen offers: put toggled flags in `Conditions.flags`, and each side's
optional rules, choices and stratagems in that side's `Side.activated`, `Side.selections` and
`Side.stratagems` (`ArmyList.selections` holds army-wide choices, copied into every side of the
list). A side's choices apply only to the rules it owns, so both sides can own the same rule and
choose differently:

```python
rule = "Voice of Command"
attacker = Side.of("astra_militarum", "Cadian Shock Troops", selections={rule: "take_aim"})
defender = Side.of("astra_militarum", "Cadian Shock Troops", selections={rule: "take_cover"})
engine.duel(attacker, defender, Conditions(distance=20))  # BS 3+ against a 4+ save
```

`Conditions.selections` / `Conditions.activated` apply to both sides; a side's own values replace
them for its rules.

### Supporting units and ad-hoc effects

A duel is one unit (with its attached units) against another, but other units of the army change
that fight: auras, abilities selecting a friendly unit, marks left on the enemy by a unit that shot
earlier, enemy-scoped rules ("enemy units within 6\" of this model..."). Put those units in
`Side.support`; they lend the duel their own rules (datasheet abilities, wargear, enhancements; army
and detachment rules are every unit's already): the `friendly` effects to the side they support, the
`enemy` effects to the other side.

```python
army = ArmyList("adepta_sororitas", ["Army of Faith"], [UnitSpec("Battle Sisters Squad"), UnitSpec("Immolator")])
engine.support_options(army, 0)        # Immolator: Purge and Cleanse (flag target.marked)
side = army.side(0, support=[1])        # or [Support(army.units[1], activated=[...], distance=5)]
r = engine.duel(side, enemy, Conditions(distance=18, flags=["target.in_cover", "target.marked"]))
r.pools[0]["applied"]                   # ["Purge and Cleanse (Immolator)"]
```

- Each lent rule is a copy named after its unit (`"Martial Exemplar (Lion El'jonson)"`): that name
  shows in `applied` and in `options`. Its optional rules are used when named in
  `Support.activated` (or by their lent name in `Side.activated`); its choices are read from
  `Support.selections`.
- Conditions are evaluated as usual: `owner:` / `attacker:` / `model:` tests see the supported unit,
  board states (`target.marked`) are the matchup's flags, which `options` lists.
- A rule whose text gives a range ("within 6\"") lends its friendly effects only when
  `Support.distance` is within it; its enemy effects are lent whenever the rule is.
- A rule the unit already has, or that another supporting unit already lends, is not lent again
  (auras of one name do not stack).
- `ArmyList.support` lends units in every matchup of the list (`matrix`, `allocate`), to the units
  in `Support.supports` (default: all the others).
- `Side.extra_effects`: effects written in the DSL (`"off: hit+1"`, `"def: core Feel No Pain 5+"`, see
  docs/encoding.md), each applied to the side as one more rule named `"Extra: <effect>"`: a buff
  from outside the list, or a "what if".

### Shooting while engaged

Three flags of `Conditions.flags` place the units:
- `attacker.engaged`: the attacker is engaged with the target and uses close-quarters shooting
  (10.06, what 10th edition called Big Guns Never Tire): [BLAST] weapons cannot fire at it, models
  other than MONSTER/VEHICLE fire only [CLOSE-QUARTERS] weapons, MONSTER/VEHICLE models fire the
  rest at -1 to hit.
- `attacker.engaged_elsewhere`: the attacker is engaged with other units and shoots this one: only
  MONSTER/VEHICLE models can, every attack at -1 to hit.
- `target.engaged`: the target is engaged with other units: only a MONSTER/VEHICLE target can be
  shot (17.03), not with [BLAST], at -1 to hit.

Rules allowing more (Ceaseless Cannonade, Line of Fire...) are encoded and apply as usual; using one
means its conditions ("no other friendly unit engaged with that enemy") are met. Attacks that cannot
be made are dropped, like attacks out of range.

### Models one by one

Every model of a unit has its own name: `"Intercessor#3"` (as in `UnitSpec.wargear`), and a model
type found more than once in an attached unit is numbered across it (`"Lieutenant#0"`,
`"Lieutenant#1"`). `DuelResult.defender["instances"]` lists them in allocation order, each with its
type, component, CHARACTER or not, W, wounds left, Sv / InSv, wargear and whether it is the precision
target. `Conditions.allocation` takes model names as well as model types: a model named comes before
the other models of its group, in the given order, as far as 05.03 allows (wounded models first,
CHARACTERs last). `Conditions.precision_target` takes a model name the same way. With a simulation,
`sim["alive"]` gives each model's chance to survive: the damage of two orders of identical models is
the same, which models are left is not.

## Computations

- `duel(attacker, defender, conditions=None, weapons=None, trials=0)` -> `DuelResult` (`trials=0`:
  expected values only, in milliseconds; a simulation of 20,000 trials typically takes 0.05-0.2 s): `pools`
  (each set of identical attacks with its characteristics and the rules applied), `expected`,
  `sim` (with `trials`; `sim["alive"]`: each model's chance to survive), and `damage` / `kills` / `points_removed`. Pools come in resolution order,
  each with an `id` (`"<datasheet>/<weapon profile>"`) to reorder them with `Conditions.pool_order`;
  `defender["model_types"]` lists the defender's model types in allocation order (bodyguard first,
  characters last, the precision target flagged), `defender["instances"]` its models one by one, to
  reorder with `Conditions.allocation` (`defender["models"]` is their number). Only the
  simulation depends on these orders: damage carries over from one pool to the next. `weapons=None` fires every
  weapon of the phase, choosing for each multi-profile weapon (frag / krak) the profile with the
  best expected damage against this target; a Hunter profile only against the keywords it names.
  Named weapons: a weapon whose only other profile is its base one ("Melta Rifle") uses its Hunter
  profile against those targets; a Hunter profile named against another unit is an `ApiError`.
- `matrix(a, b, phases=("shooting", "fight"), conditions=None, trials=0)` -> `Matrix` of `Cell`s
  (`direction` `"ab"`/`"ba"`, `attacker`, `defender` unit indices, `phase`, `damage`,
  `wounds_fraction`, `kills`, `points_removed`, `efficiency` = points removed per 100 points of
  the attacker, `p_wipe` with `trials`). Analytic by default: `kills` is then an estimate
  (damage / average wounds per model).
- `allocate(attackers, targets, phase, conditions=None, objective="points"|"kills"|"wipe",
  units=None, target_units=None, trials=2000)` -> `Plan`. Greedy: each step assigns the attacker
  and target worth the most given what the target has left after earlier assignments; then the
  plan is simulated in order, damage carrying over. Whole units are assigned (no weapon split).
- `sequence(defender, attacks, trials=4000, seed=1, max_outcomes=20)` -> `SequenceResult`: several
  attacks into one unit, in order, in every trial (damage spills over models, the toughness of what
  is left changes on the way, nothing resolves once the unit is destroyed), from `defender.state`.
  `Attack(side, conditions, weapons=None, defense=None)`: the attacking unit and its situation,
  its weapons (`None`: as `duel()` picks them) and the defender's stratagems / optional rules /
  choices for this attack (`defense`, a `Side` whose unit and state are ignored; `None`: the
  defender's own); an "until the end of the phase" stratagem goes in every attack of that phase.
  `SequenceResult`: `defender` (as `DuelResult.defender`, at the start), `steps` (`StepResult`:
  `attacker`, `weapons`, `p_destroyed` by the end of this attack, this attack's own `mean_wounds` /
  `mean_kills`, `wounds_dist` / `kills_dist` of the unit's losses since the start after this
  attack, `notes`), `p_destroyed`, `outcomes` (the unit's end states as `(UnitState, probability)`,
  most likely first; the destroyed unit is one entry) and `other` (the probability of the end
  states past `max_outcomes`). The dice are drawn as `duel()` draws them: one attack gives the
  duel's distributions with the same seed. `trials=0`: expected values per step, each capped by
  what is left, no distributions or outcomes (`p_destroyed` `None`). Rules testing the defender's
  losses see its state at the start of each attack.
- `validate(army)` -> `ListReport`: `points`, `units` (each unit's points and notes), `warnings`
  (detachments, Detachment Points, datasheets and enhancements allowed, declared points). Stepped
  costs ("1st-2nd units" / "3rd+ units") are charged to the list's later copies of the datasheet,
  attached units included, in list order, with a note ("Lord Exultant: 3rd copy, 105 pts"); a
  `Side` built outside a list is priced as a 1st copy. `BuiltSide.points`, and through it the duel,
  matrix and allocation points, use the same copy numbers when the side comes from `army.side(i)`.

Built units are cached by the engine: treat what `engine.build(side)` returns as read-only. An
engine can be shared between threads: it computes one matchup at a time (`engine.lock`, which code
resolving an `engine.matchup(...)` itself must hold too).

## Test lists

`python tools/make_corpus.py` writes test lists for every faction view to `corpus/<view>/*.json`
(`uwur.testing.corpus`), in the 40k App's list format `{"format": 1, "source": "", "army":
ArmyList.to_dict()}` with points and `validate()` warnings: a list per detachment (a bearer for each
enhancement, with the muster keyword it needs; the datasheets its stratagems target; supporting
units), coverage lists for the other datasheets, max-size, stepped-points and split-unit lists, and
`corpus/_panel`, the targets every unit is tested against. Units carry "armoury" loadouts (the option
weapons their wargear options name): not legal lists, made to exercise the rules.
`tests/test_corpus.py` checks two views, every view with `UWUR_SLOW=1`.

## What is not modelled

Movement, Battle-shock, objectives, CP budgets (`Resource` says what each stratagem costs; spending is the app's), and resources such as Pain tokens, Yield Points or Battle
Focus tokens (rules that spend them are options or flags). Each rule's `fidelity` says how well its
attack effects are encoded (`full`, `partial`, `none`); see docs/encoding.md.

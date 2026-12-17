# Data model

Code: `uwur/`. Canonical storage: JSON produced by `uwur.schema` (`dump` / `load`).
Every object is `{"kind": "<ClassName>", ...fields}`; fields at their default are omitted;
dice are `"D6+2"` strings (fixed values are plain integers).

## Static data (`uwur/model.py`)

| Class | Key fields |
|---|---|
| `FactionManifest` | name, keywords, book, edition, chapter (sub-faction code), family, `shared` (datasheets stored with another faction) and their per-faction `shared_keywords` / `shared_detachments` / `shared_overrides` |
| `Faction` | name, keywords, `army_rules`, `detachments`, `datasheets` (assembled by `Database.faction`) |
| `Detachment` | name, `dp`, `code`, `book`, `force_dispositions`, `unique`, `chapters`, `rules`, `enhancements`, `stratagems` |
| `Datasheet` | name, faction_keywords, keywords, `models`, `weapons`, `composition`, `core_abilities`, `army_rules` (names), `abilities`, `wargear_abilities`, `wargear_options` (text), `attachments`, `points`, `transport`, `book`, `chapters`, `legends`, `unavailable_in`, `source`, `errata`, `linked` (a model fielded with it: Canis Rex's pilot), `detachment_keywords` (keywords gained in a detachment), `requires_detachment`, `keyword_choices` ("select one of the following keywords") |
| `ModelType` | name, `profile: ModelProfile`, base, optional per-model keywords |
| `ModelProfile` | M, T, Sv, W, Ld, OC, InSv (Sv/InSv/Ld store the number before "+"; `null` = "-") |
| `Weapon` | name, `profiles: [WeaponProfile]` (≥ 1; "Bolt Rifle - Focused Fire" …) |
| `WeaponProfile` | name, range (`null` = Melee), A, skill (BS/WS, `null` = "-"), S, AP, D, `abilities`, hunter, `chapters` |
| `CompositionLine` | model, min, max, default `wargear` (weapon / wargear-ability names), `split_from` / `split_per` (models added during the battle: Horrors' Split) |
| `PointsCost` | models, points, `tier` ("1st-2nd units", "3rd+ units": `covers(copy)`, D46), `item` (wargear surcharge), `chapters`, `composition` (the model breakdown a row prices) |
| `Attachment` | role (leader / support), `units`, `chapters` |
| `Rule` | name, **text**, **encoding** (DSL), **effects**, **fidelity**, optional, picks (options selected together), picks_detachment, grants (army rules given to keyworded units), usage, notes, tags, chapters, ref, `muster` (`MusterKeywords`: keywords units may take when the army is mustered, `UnitSpec.keywords`: all of `keywords`, or one of them with `one_of`, for the `units` a TARGET-like phrase names) |
| `Stratagem(Rule)` | + cp, category, turn (your / opponent / either), when, target, restrictions, phases, `timing` (`Timing`: phases, turn, step start / end / during, trigger, actor), `targeting` (`Targeting`: side, count, what unit / model, that, units, conditions), read from the texts by `uwur.structure` (with hand corrections where the reading is wrong) |
| `Rule.lasts` | how long one use lasts: attack / phase / turn / command / battle / instant ("" = not structured) |
| `Action` (modifier) | an effect outside the attack sequence: `kind` (uwur.effects.ACTIONS) + `params` (`act <kind> key=value` in the DSL) |
| `Enhancement(Rule)` | + points, eligibility, upgrade (unit-level: UPGRADE, or a text starting "<KEYWORD> unit only"), `weapons` (granted weapons) |

Abilities (`uwur/abilities.py`): one class per weapon ability (`Anti`, `Blast`, `Cleave`, `Melta`,
`RapidFire`, `SustainedHits` carry a value; the rest are markers; unknown ones become
`OtherWeaponAbility`), all with an optional `keywords` restriction; one class per core ability
(`FeelNoPain(x, against)`, `Damaged`, `DeadlyDemise`, `Leader`, `Support`, `Stealth`, … ,
`OtherCoreAbility`). Parsers: `parse_weapon_ability`, `parse_core_ability`.

## Rules as effects (`uwur/effects.py`, `uwur/conditions.py`, `uwur/dsl.py`)

```
Effect
  side        offense | defense | self
  applies_to  owner | friendly | enemy
  weapons     any | ranged | melee
  bearer_only bool
  select      None | weapon | model | option:<label>
  condition   Flag | TargetHas | AttackerHas | OwnerHas | ModelHas | WeaponIs | WeaponHas | Stat
              | InPhase | AllOf | AnyOf | Not
  modifiers   Characteristic | RollModifier | Reroll | CriticalOn | GrantWeaponAbility
              | RemoveWeaponAbility | BoostWeaponAbility | GrantCoreAbility | GrantKeyword
              | RemoveKeyword | SetFlag | IgnoreModifiers | BenefitOfCover | OnCritical | Tweak
```
The DSL and all conventions are in [encoding.md](encoding.md).

## Runtime (`uwur/army.py`)

- `build_unit(datasheet, counts, wargear, army_rules)` → `Unit` of `ModelInstance`s (named
  `"<type>#<i>"` when a type has several models: `ModelInstance.type`, `model_type(name)`); includes the
  army rules named on the datasheet plus army-wide (`friendly`) rules, then applies static keyword
  grants (`apply_static_keywords`).
- `attach(leader, bodyguard)` / `attach_all(bodyguard, others)` → attached `Unit` (T = bodyguard
  T, 19.02; rules keep their source component, 19.04; a model type repeated across components is
  numbered across the unit).
- `unit.give(enhancement, model_name)` — upgrades go to the unit, enhancements to a model (with
  any granted weapon).
- `Unit.strength_state()` — starting strength / half-strength per 01.02.01.

## Database (`uwur/db.py`)

`Database(root).faction("space_marines/blood_angels")`, `.core_stratagems()`, `.folders()`;
`default_root()` finds the database (`$UWUR_DB`, a plain `UWUr_db` folder, else the encrypted
`UWUr_db.enc` opened with the key, `uwur/sealed.py`).

### Layout

```
UWUr_db/
  core_rules/stratagems/*.json
  orks/                                   single-book faction
  leagues_of_votann/                      single-book faction (11th-ed Faction Pack)
  chaos_space_marines/                    single-book faction
  imperial_knights/                       single-book faction (+ Forge World); AdMech allies shared
  adeptus_mechanicus/                     single-book faction (11th-ed Faction Pack)
  chaos_daemons/                          single-book faction; CSM allies shared
  necrons/                                single-book faction (+ Forge World)
  tau_empire/                             single-book faction (+ Forge World)
  adeptus_custodes/                       single-book faction (+ Forge World, Anathema Psykana units)
  adepta_sororitas/                       single-book faction (11th-ed Faction Pack)
  chaos_knights/                          single-book faction (+ Forge World); CSM DAMNED shared (Iconoclast Fiefdom)
  aeldari/                                ASURYANI + HARLEQUINS (+ Forge World); YNNARI-only units need Devoted of Ynnead
  drukhari/                               single-book faction; Harlequins / Corsairs shared from aeldari/
  tyranids/ astra_militarum/ grey_knights/ imperial_agents/   single-book factions (+ Forge World)
  genestealer_cults/                      Astra Militarum (Brood Brothers) and Tyranids allies shared
    faction.json                          FactionManifest
    faction_rules/*.json  detachments/*.json  datasheets/*.json
  space_marines/                          family: books sharing content
    _space_marines/                       Codex: Space Marines (chapter code C0 = no supplement)
    black_templars/ blood_angels/ dark_angels/ deathwatch/ imperial_fists/ iron_hands/
    raven_guard/ salamanders/ space_wolves/ ultramarines/ white_scars/
    space_marines_forge_world/            2 Forge World datasheets (Astraeus, Thunderhawk)
```
One JSON file per datasheet / detachment (with its rules, enhancements and stratagems) / faction
rule; files are named by slug. `faction.json` gives the sub-faction's name, keywords, book,
chapter code and family.

### Where content lives vs who can use it

- **Folder = the book the content is printed in**, except that chapter-exclusive content goes to
  its chapter folder even when printed in the codex (e.g. Adrax Agatone, printed in Codex: Space
  Marines, is in `salamanders/`). "Chapter-exclusive" = second faction keyword on the datasheet,
  or a chapter mask naming one chapter.
- **Availability = `chapters` masks** (codes: C0 BA BT DA DW IF IH RG SA SW UL WS; `null` =
  everyone). Masks exist on datasheets, detachments, rules, enhancements,
  stratagems, and on individual points rows, weapon profiles and LEADER/SUPPORT entries.
  Examples:
  - Codex *Gladiator Lancer* has `chapters` without BT (Heirs of Sigismund); Black Templars have
    their own *Gladiator Lancer* (different points) in `black_templars/`.
  - *Librarius* (army rule) excludes BT; *Deathwatch Support* (Deathwatch book) is available to
    every chapter.
  - The codex *Captain* can lead *Victrix Honour Guard* only for Ultramarines
    (`attachments[].chapters = ["UL"]`).
- `Database("UWUr_db").faction("space_marines/blood_angels")` returns everything of the family
  available to BA, with chapter-specific variants filtered (this is the "inheritance": BA
  datasheets are the BA folder + every codex datasheet whose mask includes BA).
- `Datasheet.unavailable_in` lists detachments that cannot include the datasheet.

## Engine (`uwur/engine/`)

```python
Matchup(attacker, target, ["Weapon", "Weapon:Profile", ...], Situation(
    phase="shooting" | "fight",
    flags={...},                 # situation flags (encoding.md)
    distance=None,               # inches -> target.within_<X>in, half range
    attacker_rules=[...],        # stratagems / detachment rules / auras in play for the attacker
    defender_rules=[...],        # ... for the target
    activated={...},             # optional abilities being used
    selections={rule: choice},   # option:/select: choices
    side_selections={"attacker": {...}}, side_activated={"defender": {...}},  # a side's own, for its rules
    allocation=[...],            # defender's allocation order, model types or names (Q5)
    precision_target=None,       # CHARACTER model (type or name) [PRECISION] attacks go to first
    pool_order=[...],            # resolution order of the pools (AttackPool.id), simulation only
    stats={"attacker_embarked": 6},
    config=RulesConfig(roll_mod_cap=1, fish_for_crits=False, use_lethal_hits=True)))
.pools()      # identical-attack pools with fully resolved profiles (+ trace of applied rules); attacks
              # out of range or not allowed (engaged units, D50) dropped, one weapon type per model (24.07)
.expected()   # closed-form expectations
.simulate(n)  # Monte-Carlo: kills distribution, wipe probability, hazard self-damage
.report()     # one line per pool
```
- `resolve.py`: gathers applicable effects (own, situation, and the opponent's enemy-scoped ones)
  and produces a `ResolvedAttack`; defensive per-model stats in `DefenderStats` (Sv, InSv, W, FNP,
  FNP vs mortal wounds, defensive AP/D modifiers, save modifiers/re-rolls).
- `analytic.py`: exact per-die probabilities incl. re-rolls (ones/le2/failed/all/one), criticals,
  Sustained/Lethal/Devastating, critical-dependent AP/D, FNP.
- `vsim.py`: the Monte-Carlo simulation, every trial at once (NumPy, D43): 11th-ed allocation
  groups (worst save first by default, the defender's order, wounded models first), saves resolved
  lowest first with in-context re-rolls, random damage, overkill, FNP, Precision, Devastating
  Wounds as mortal wounds, carry-over between pools, hazard rolls.
- `simulate.py`: the same rules one trial at a time, kept as the reference tests/test_vsim.py
  checks vsim against; its allocation helpers (`allocation_groups`, `precision_pick`) are shared.

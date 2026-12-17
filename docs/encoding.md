# Encoding rules (the UWUr DSL)

Every rule in `UWUr_db` (datasheet ability, wargear ability, enhancement, stratagem, detachment
rule, army rule) carries:

| Field | Meaning |
|---|---|
| `text` | the printed rules text (flavour text excluded) |
| `encoding` | the rule written in the DSL below — **the editable source** |
| `effects` | `encoding` compiled to JSON (language-agnostic form, `uwur.dsl.parse`) |
| `fidelity` | `full` everything in the text is represented · `partial` some parts are not (see `notes`) · `none` analysed, nothing representable / not combat-related · `todo` not analysed yet · `review` the text changed since it was encoded |
| `optional` | the player chooses to use it (once-per-battle abilities, psychic abilities, "you can…"): the engine applies it only if its name is in `Situation.activated` |
| `notes` | what is approximated or left out, and which flags/selections the rule expects |

`fidelity` measures the **representation**. Some represented modifiers are not (yet) used by the
attack engine (e.g. `charge+1`, `OC add 1`, `tweak fight_on_death 4`); they are still data for
other tools (list builders, game assistants).

Random values ("+D3 Attacks") are encoded as their rounded average (D26).

## Grammar

```
<side> [ranged|melee] [bearer] [friendly|enemy] [select:weapon|select:model] [option:<label>] [if <condition>] : <mod>, <mod>, ...
```

| Part | Values |
|---|---|
| side | `off` attacks made by the affected unit · `def` attacks targeting it · `self` static properties of the affected unit (Sv, InSv, W, T, OC, M, Ld, charge/advance rolls, keywords, core abilities, states) |
| weapon type | `ranged` / `melee` (default: any) — for `self` effects it restricts the attacks it is considered against (e.g. `self ranged: InSv best 4` = "4+ InSv against ranged attacks") |
| `bearer` | "this model …": only the bearer (enhancement/wargear) or the models of the component that has the ability (attached units, 19.04) |
| scope | default: the rule's owner · `friendly`: other friendly units too (auras, detachment-wide "friendly X units …") · `enemy`: enemy units ("that enemy unit's attacks have -1 to hit"); enemy-scoped effects are applied by the engine to the opposing side and never to the owner |
| `select:` | the rule applies to one selected weapon or model: `Situation.selections[rule] = <weapon or model name>` |
| `option:` | "select one of the following": `Situation.selections[rule] = <label>` |

### Conditions
`and`, `or`, `not`, parentheses, over atoms:

| Atom | Meaning |
|---|---|
| `<flag>` | a situation flag (see below), e.g. `attacker.charged` |
| `phase:shooting` / `phase:fight` | |
| `target:<KW>` / `attacker:<KW>` / `owner:<KW>` / `model:<KW>` | keyword expressions: `A/B` either, `non-A/B` neither, `_` for spaces (`target:MONSTER/VEHICLE`, `attacker:SWORD_BRETHREN_SQUAD`). `model:` is the attacking model (offense) or the defending model (its own stats) |
| `weapon:<name>` | weapon name contains (`weapon:Thunder_Hammer`) |
| `ability:<name>` | the weapon's own profile has the ability (`ability:Psychic`, `ability:Torrent`) |
| `used:<ability>` | an optional ability is being used (`used:War_Cry`) |
| `stat:<name><op><n>` | numbers: `attacker_models`, `target_models`, `target_t`, `target_max_t`, plus any `Situation.stats` entry (e.g. `attacker_embarked`) |

### Modifiers

| DSL | Meaning |
|---|---|
| `hit+1`, `wound-1`, `save+1`, `charge+1`, `advance+2`, `hazard+1`, `leadership-1` | roll modifiers (hit/wound/save capped at ±1) |
| `<stat> <op> [value]` | characteristic change. ops: `improve` / `worsen` (direction-aware: improve BS 3+→2+, improve AP -1→-2), `add` (raw), `set`, `best` (set unless already better: "has a 5+ InSv"), `multiply`, `divide`, `halve`. Applied in the 11th-ed order: set → × → + → ÷ → − → round up → bounds. Stats: M T Sv InSv W Ld OC A BS WS S AP D range, plus free names (`detection`, `psyker_level`) |
| `reroll <roll> ones\|le2\|failed\|all\|one` | re-roll permission (`one` = a single die per unit's attacks; `le2` = results of 1-2); rolls: hit wound save damage charge advance leadership attacks hazard psychic |
| `crit hit 5` | critical hit on unmodified 5+ |
| `grant [Lethal Hits]`, `remove [Heavy]`, `boost [Rapid Fire 1]` | weapon abilities (boost = grant, or +X to an existing instance) |
| `core Feel No Pain 5+`, `core Feel No Pain 4+ vs mortal wounds`, `core Stealth`, `core Scouts 6"` … | core abilities |
| `keyword BATTLELINE`, `nokeyword INFANTRY` | keyword grant / removal (unconditional or keyword-conditioned grants are applied when units are built) |
| `flag riled_up`, `flag doctrine.assault`, `flag entrenched` | permanent state → derived flag `attacker.<state>` / `target.<state>` |
| `ignore hit\|wound\|skill\|ap\|characteristics\|all` | may ignore (detrimental) modifiers (`ap`: the attack's AP; `characteristics` / `all` include skill and AP) |
| `cover` | the target has the benefit of cover (worsen BS by 1) |
| `oncrit hit\|wound {AP improve 1, D add 1}` | modifiers applying only to attacks that scored a critical hit / wound |
| `act <kind> [key=value \| flag ...]` | an effect outside the attack sequence the engine does not compute (yet), encoded so that it is data: `act move type=normal dist=D3+3`, `act reserves action=place where=strategic`, `act mortal_wounds dice=D6 roll=4+ max=6 to=enemy`, `act battle_shock test`, `act objective sticky`, `act cannot what=be_targeted`. Kinds and keys: `uwur.effects.ACTIONS` (move, charge, reserves, transport, shoot, fight, mortal_wounds, heal, battle_shock, objective, cp, visibility, cannot, deploy, roll, rule, other). An effect made only of actions never counts as changing an attack (the options don't offer it, `fidelity` stays about attack maths) |
| `tweak <name> [value]` | named special behaviour: `rapid_fire_any_range`, `snap_hit_on 4`, `hit_fail_max 3`, `engaged_blast` / `engaged_no_penalty` / `engaged_any_weapon` / `engaged_target` (shooting while engaged or into combat, D50) (engine); `fight_on_death 4`, `deadly_demise_auto` (representation only for now) |

## Flags

Flags describe the situation **from the point of view of the attack**: `attacker.*` is the
attacking unit, `target.*` the attacked unit. In `self` effects: use `target.*` for defensive
properties (Sv, InSv, FNP… are computed when the unit is attacked), `attacker.*` for offensive
ones, and `owner.*` for purely static properties (OC, M, keywords) that the attack engine never
evaluates.

**Derived automatically** (no need to set them):

| Flag | Source |
|---|---|
| `attacker./target.below_starting_strength`, `.at_or_below_half_strength`, `.below_half_strength` | 01.02.01, from models alive / wounds left |
| `attacker./target.attached`, `target.has_character` | unit composition |
| `attack.s_gt_t`, `attack.s_ge_t`, `attack.s_lt_t`, `attack.s_le_t` | modified S vs modified T |
| `attack.target_t_gt_own_t` | the target's T is greater than the attacking unit's T |
| `target.within_<X>in` (X in 1 2 3 6 8 9 12 18 24 36 48), `target.within_half_range` | `Situation.distance` |
| `used.<ability>` | `Situation.activated` |
| `attacker./target.<state>` | `flag <state>` modifiers (riled_up, doctrine.*, entrenched…) |

**Supplied by the caller** (checkboxes in a calculator):

| Flag | Meaning |
|---|---|
| `attacker.charged`, `.advanced`, `.fell_back`, `.normal_moved`, `.remained_stationary`, `.moved_over_3in`, `.set_up_this_turn`, `.ingressed`, `.disembarked` | movement this turn |
| `attacker.engaged` (engaged with the target: close-quarters shooting), `attacker.engaged_elsewhere` (engaged with other units, shooting the target), `target.engaged` (engaged with other units), `attacker./target.on_objective` (within range), `.controlling_objective`, `.in_terrain`, `.hidden` | position |
| `target.in_cover`, `target.visible_to_friendly`, `attacker.plunging_fire` | terrain / visibility |
| `shooting.snap`, `shooting.indirect` | shooting type |
| `attacker./target.doctrine.<assault\|devastator\|tactical>`, `.riled_up`, `.battle_shocked`, `.entrenched` | faction states (or derived from rules) |
| `target.selected` | the enemy unit selected by the rule being used ("select one visible enemy unit…") |
| `target.marked` | the enemy unit designated by a persistent rule (mark, quarry, oath, hunted, busted…) |
| `target.scanned`, `.assailed`, `.hated`, `.isolated_6in`, `.closest_eligible`, `.near_vowed_objective` … | rule-specific states, documented in each rule's `notes` |

## Conventions used while encoding

- "This unit has X" (X = InSv, FNP, T, W, Stealth…) → `self`; "attacks that target this unit have …" → `def`; "this unit's attacks have …" → `off`.
- "This model …" on a datasheet ability / enhancement / wargear → `bearer`.
- "X. Or: if C, Y" → two effects with complementary conditions (or a base + an extra under `C` when Y ⊇ X). "Select one of the following" → `option:`.
- Stratagems are not `optional` (they are in play only when passed in `Situation.attacker_rules` / `defender_rules`); abilities used at will are `optional: yes`.
- Psychic abilities: the "on a 1 the unit is battle-shocked" risk is noted, not modelled.
- Auras: encoded as `friendly` (or `enemy`) effects; whether a unit is in range is the caller's choice (pass the rule in that unit's rule list / Situation).
- Non-attack mortal wound sources (charge impacts, bombs, Haywire Mines, Death Visions…) and fight-on-death are `none` / `tweak fight_on_death` until the engine models them; their effect is still encoded with `act` (`act mortal_wounds ...`, `act fight when=on_death`), so that nothing is only text.
- Every stratagem also carries its structure (`uwur.structure`): `timing` (phases, turn, step, trigger, actor), `targeting` (side, count, unit / model, conditions) and `lasts`, read from its When / Target / text. When the reading is wrong, override it in the stratagem's block: `when: trigger=enemy_has_shot actor=enemy`, `target: side=enemy conditions=within:12,unengaged`, `lasts: turn`.

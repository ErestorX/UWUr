# UWUr test and improvement plan (from Command Center's large-scale testing)

This is UWUr's side of the Command Center test plan (`40k App/docs/test-plan.md`). The app tests what a
user sees. UWUr tests that what it hands the app is right: the rules in play, the options offered, and
the numbers. The goal is that a wrong number or a missing option in the Auspex, the Optimizer or the
Holomap can be traced to a UWUr test that should have caught it, and that each class of bug fixed so
far stays fixed.

## 0. Where UWUr stands (2026-12-17, published `80bb27f`)

| | |
|---|---|
| Tests | 187 in 26 files. `test_db.py` builds every datasheet and fires every weapon at a dummy; the others are targeted cases per faction / feature. |
| Data | 35 views, 2,047 datasheets (counted per view), 962 with stepped points, 16 with no base size. |
| Encoded rules | see the table below |
| Speed (one process) | `duel` analytic ~23 ms, with 4,000 trials ~74 ms; `options` ~3 ms |

Fidelity by kind of rule (per view, so Space Marines chapters count their shared rules once each):

| Kind | full | partial | none |
|---|---|---|---|
| Datasheet abilities | 2,033 | 112 | 1,467 |
| Detachment rules | 291 | 64 | 126 |
| Enhancements | 785 | 82 | 398 |
| Stratagems | 584 | 28 | 590 |
| Army rules | 14 | 25 | 103 |

`none` mostly means "not about attacks" (movement, objectives, Battle-shock, deployment), which is
correct. But 383 stratagems usable in the Shooting or Fight phase are `none`: those are what a user will
see offered and doing nothing. They are the first target of section 4.

---

## 1. A shared test corpus: generated lists

The app's plan asks for lists per faction view: one per detachment, built to maximise interactions,
plus coverage lists and "armoury" loadouts. UWUr owns the eligibility logic (keywords, `TARGET:` of
stratagems, enhancement eligibility, leaders' `attachments`), so **UWUr should generate them** and the app
should consume them. The two plans then test the same lists.

**Proposed: `uwur.testing.corpus`** (public, no private data), with `tools/make_corpus.py` writing
`ArmyList` JSON in the app's `lists/` format:

- **Detachment lists**, one per (view, detachment):
  - **Pick the units:**
    1. Score each datasheet by how many of the detachment's rule, enhancements and stratagems can apply
       to it. That uses `stratagem_targets`, `enhancement_eligible`, the rule's `grants` / keyword
       conditions (`AttackerHas` / `OwnerHas`), and `requires_detachment`.
    2. Pick greedily until every stratagem and enhancement has at least one eligible unit.
  - **Enhancements:** each goes on an eligible CHARACTER, attached to a bodyguard it can lead
    (`Datasheet.attachments`). Then Leader-granted rules are in play.
  - **Supporting units:** add one or two (auras, Orders) in `ArmyList.support` to exercise
    `support_options` / lent rules.
  - **Split units:** include a TRANSPORT that splits units when the faction has one, and a unit with
    Combat Squads / Let Loose the Wolves.
- **Coverage lists:** every datasheet not used above, in lists of ~10 per view.
- **Armoury loadouts:** units at minimum size, each model given every weapon its datasheet lists (the
  option weapons too), deliberately illegal.
  - **Gap:** UWUr keeps wargear options as text only. It doesn't know which model type may take which
    weapon, so "every weapon on every model" is the honest fallback.
  - A structured `WargearOption` (model type, replaces, with, per N models) would make legal
    "max-loadout" lists possible, and `validate()` could warn on illegal wargear. See section 6.
- **Determinism:** the same DB gives the same lists (sorted, no randomness) so diffs are reviewable.

Size: one list per detachment is about 230 lists (fewer once views share books), plus about 200
coverage lists.

**Starting point.** The app already has an interim generator, `40k App/scripts/make_test_lists.py`:
- **Output:** 478 lists across 34 views, written to `40k App/test_lists/<view>/` in the app's format
  `{"format": 1, "source": "", "army": ...}`.
- **Unit selection:** scores datasheets by the capitalised keywords in the detachment rule, stratagem
  target / when / text and enhancement eligibility, each keyword weighted 1/holders.
- **Characters:** enhancements go on eligible characters, and characters are attached as Leaders.
- **Armoury loadouts:** option weapons named in the wargear options text go on the first model of the
  type they name. That is closer to legal than "every weapon on every model".
- **Validation:** every list loads, and 3,968 units fire in both phases with no error.

`uwur.testing.corpus` should start from that script: keep its scoring, and replace its keyword guessing
with UWUr's eligibility (`stratagem_targets`, `enhancement_eligible`, `attachments`). The app then drops
the script.

---

## 2. Test layers

The layers run in `unittest` like today. Layers 2-5 run over the corpus and are slow, so they are behind
`UWUR_SLOW=1` (or `python -m unittest tests.corpus`) and are run before each publish and on each DB
update.

### L1. Data integrity (exists, extend)
- Existing: schema loads, every encoding compiles, every weapon resolves, BEAST keywords.
- Add: the data-quality checks in section 7.

### L2. Invariants over every datasheet × a target panel
The panel has eight targets chosen to hit different branches:
- **Infantry:** MEQ (Intercessors), GEQ (Boyz), TEQ with 4++ (Terminators).
- **Vehicle:** T10 3+ Damaged (Land Raider).
- **Monster:** T9 W12 MONSTER (a Carnifex, or a Daemon Prince).
- **Characters:** a CHARACTER-led unit (Captain + Intercessors); a lone CHARACTER (Lone Operative /
  Precision targets).
- **Defences:** Feel No Pain (Plague Marines or Death Company); −1 Damage (a Custodes or Necron unit
  with it).

Each corpus unit (the attached form when it leads) attacks each target in both phases, at 6", 12" and
24". Checked for every duel:
- **Damage bounds:** `expected.total ≥ 0`. `damage` (capped) ≤ `defender.wounds`; `kills` ≤ `models`.
- **Simulation consistency:**
  - `wounds_dist` and `kills_dist` each sum to 1 (±1e-3), and their means equal `sim.mean_wounds` /
    `mean_kills`;
  - `p_wipe` = `kills_dist[-1]` (within rounding);
  - `alive` probabilities are in [0, 1], and their sum's complement matches `mean_kills`.
- **Analytic vs simulation:** analytic `expected.total` and simulated `mean_wounds` agree within a
  tolerance, before the overkill cap. The flag is only raised when the gap exceeds 4 standard errors,
  to catch modelling divergences between `analytic.py` and `vsim.py`.
- **Allocation (05.03):** with `allocation=[]`, the first `model_types` entry is a bodyguard type.
  CHARACTER types come last, and the precision target first when [PRECISION] attacks exist.
- **Weapons:**
  - **One melee weapon per model:** in a Fight-phase duel, no model appears in two pools of non-[EXTRA
    ATTACKS] melee weapons.
  - **Hunter:** no pool of a Hunter profile against a target lacking its keywords; against one that has
    them, the Hunter profile is chosen.
  - **Close-quarters (24.07):** no non-MONSTER/VEHICLE model has both a [CLOSE-QUARTERS] pool and
    another ranged pool.
- **Engaged shooting (10.06):** with `attacker.engaged`, a non-MONSTER/VEHICLE unit only has
  [CLOSE-QUARTERS] pools.
- **Re-rolls:** at most one pool has `hit_reroll == "one"` (same for wound and save).
- **Determinism:** the same seed gives the same `sim`.
- **No crash:** any exception is a failure, with the list, unit, target and phase in the message.

### L3. Every encoded rule does something somewhere ("inert rule" sweep)
For each rule with fidelity `full` / `partial` that changes attacks (`_affects_attack`):
1. Turn it on: activate it, choose each of its options, add the stratagem, or give the enhancement.
2. Check that it changes at least one duel of its unit against the panel, in a phase it names and with
   the board flags its conditions test set.
3. A rule that changes nothing anywhere is **inert**.

This one sweep would have caught most of the bugs the app found:
- keyword grants not applied (Instant of Grace);
- `select:model` with no default (Epic Challenge);
- choices only a stratagem tests;
- Hunter profiles;
- re-roll options doing nothing on the defender.

The output is `inert.json`, reviewed by hand. Each entry is fixed (engine or encoding) or explained, by
lowering its fidelity to `partial` with a note.

### L4. `options()` offers exactly what matters
For corpus units × panel × phase × turn (None / attacker / defender):
- **Flags:** every flag in `flags` is tested by an effect of a rule in play or of an offered stratagem
  (or is a STANDARD flag). Conversely, every non-derived flag such a rule tests is offered.
- **Stratagems:**
  - every offered stratagem passes `stratagem_allowed`, or `lasting` with `_matters_later`;
  - none is offered against its `turn`;
  - none whose `TARGET` excludes the unit;
  - lasting ones are covered: `covers(duration(st), played_in, turn)` contains the asked phase / turn.
- **Choices:**
  - every option label offered changes a duel for that unit (ties into L3);
  - a `model` choice lists only models its `model:` conditions allow, and is non-empty when the rule
    can apply;
  - `scope` is `army` only for army or detachment rules.
- **Resources:** every stratagem offered is a resource. `limit` / `scope` agree with `usage_limit`, and
  `lasts` with `duration()`.
- **Support:** for each corpus unit with supporting units, `support_options` lists them. The lent rules
  appear named `"<rule> (<unit>)"`, and adding them changes the duel when the rule is not inert.

### L5. Lists, round-trips and the importer
- `validate()` over every corpus list:
  - **Detachment lists:** no warnings except the ones the generator expects (Detachment Points,
    illegal armoury wargear once structured).
  - **Points:** the total equals the sum of unit points. Stepped costs apply to the 3rd+ copies, in
    list order, attached units included.
- **Splits:** `split_options` / `split` keep total points. Every split unit builds, and `Support.supports`
  follows the split.
- **Round-trips:** `ArmyList`, `Side`, `Conditions`, `UnitState`, `Attack` and `SequenceResult` survive
  `to_dict` → JSON → `from_dict`, for every corpus list.
- **NewRecruit:**
  - a fixture per faction (the lists the app has in `lists/` and more), cached HTML / JSON;
  - `load_newrecruit` gives the same `ArmyList` as the stored one;
  - unknown entries produce a warning, never a silent drop.
- **Keywords:**
  - for every datasheet, `sheet_words` contains its unit-type keyword (INFANTRY, VEHICLE, MONSTER,
    MOUNTED, BEAST, SWARM, FLY where printed);
  - no keyword appears in two spellings (the BEASTS class);
  - every stratagem `TARGET` and enhancement eligibility parses (`eligibility.parse` non-empty) or is
    listed as free text.

### L6. Sequences and states
- **One attack:** a one-attack `sequence` equals `duel` (same seed) for a sample of corpus duels.
- **Two attacks:** `p_destroyed` ≥ the larger of the single ones, and ≥ 1 − (1 − p₁)(1 − p₂).
- **Outcomes:** probabilities plus `other` sum to 1, and each outcome builds as a `UnitState` on the same
  unit.
- **UnitState:** a unit with `lost` = all but N models equals the N-model unit, attacking and defending,
  for every datasheet with a variable model count.

### L7. Golden numbers (regression snapshot)
- A committed snapshot `tests/golden/*.json` of the analytic `expected.total` for each (corpus unit,
  panel target, phase). The analytic engine is deterministic, so exact compare is fine.
- A run diffs against it. Any change must be explained: in the commit message or a D-record when it is
  a rule fix, or regenerated with `--update-golden`.
- This is the main guard when the DB is refreshed from the source (a points or profile change shows up
  as a diff to read), and when the engine changes.

---

## 3. Bug classes fixed through the app's requests, and their general guard

| Class | Fixed in | Narrow test today | General guard |
|---|---|---|---|
| Hunter profile used against any target | `af842b8` (D54) | `test_hunter_profiles` | L2 Hunter invariant over every Hunter weapon × panel |
| [CLOSE-QUARTERS] / engaged shooting (24.07, 10.06) | D50 | `test_engaged.py` | L2 close-quarters and engaged invariants |
| Stepped points (1st-2nd / 3rd+ copies) | D46 | `test_points.py` | L5 list totals over corpus lists with 3 copies of tiered sheets |
| Lent rules from supporting units, naming | D49 | `test_support.py` | L4 support check |
| Choice scope / window | D55 | `test_choice_scope` | L4 scope check; window spot-checked by L3 |
| Melee: every weapon fired (no alternatives, [EXTRA ATTACKS]) | D56 | `test_one_melee_weapon` | L2 "one melee weapon per model" |
| Re-roll "one" per pool instead of per unit; no defender save re-roll | D56 | `test_command_reroll_and_epic_challenge` | L2 re-roll invariant; L3 (defender options) |
| `select:model` needing a choice; ineligible labels | D56 | same | L3 + L4 model-choice checks |
| Options only an offered stratagem tests | `c7eb109` | `test_choices_tested_by_stratagems` | L4 flags/choices both directions |
| Lasting stratagems not offered; keyword grants ignored | `509ba95` | `test_lasting_stratagems` | L3 (keyword grants) + L4 coverage |
| Stratagem duration unknown | `c92af53` | `test_durations` | L4 `lasts` vs `duration`; section 7 text audit |
| BEASTS vs BEAST; unit type only per model | D52 | `test_unit_type_keywords` | L5 keyword checks |
| Split units | D53 | `test_split.py` | L5 split checks over every splittable unit |
| Leader alone still "attached" | D55 | `test_leader_left_alone` | L6 UnitState sweep over every Leader pairing |

The pattern so far is that the app finds a case, UWUr fixes the class, and a test pins the case.
L2-L4 turn each pinned case into a property over the whole database, so the next instance of the same
class is caught before the app sees it.

---

## 4. "Does nothing" survey: what the app would show as inert

A report per faction, generated from L3 by the database audit tool. Its purpose is for the app to
mark these, and for UWUr to work through them in order of how often lists use them. Each rule falls in
one of five groups:

1. **`none`, not about attacks:** correct, and the app shouldn't offer them as matchup options. Most
   already aren't offered.
2. **`none`, about attacks:** 383 Shooting / Fight stratagems, Space Marines counted per chapter view.
   These are the encoding backlog: worked through per faction, the most played
   detachments first.
3. **`partial`:** the note says what is missing. The app should show the note.
4. **`full` but inert:** engine bugs or wrong encodings. Each is a fix.
5. **Not modellable as a duel:** mortal wounds on a 6 when shot at, Deadly Demise, Overwatch,
   movement. These go in `docs/encoding.md` as a known limit, with `fidelity: none` and a note.

**API proposal:** `Engine.inert(view)` (or a JSON in the package) listing, per rule, its fidelity, its
note, and whether L3 found it inert. The app can then badge "not modelled" in the Auspex instead of
the user discovering it.

---

## 5. What an embedded rules agent ("servitor") needs from UWUr

The user already has `E:\Developement\WarhammerServitor`. Its `servitor-mcp` provides rules search,
core rules by number with FAQ / errata, missions, datasheets, detachments, points history, list
validation, and mathhammer on UWUr. The app's plan builds the in-app agent as a client of it plus UWUr.
The tools below should therefore be UWUr API that `servitor-mcp` can wrap, not a second agent stack.
Where `servitor-mcp` already has the tool (search, datasheets), the UWUr side is what it lacks:
fidelity, how the engine reads the rule, and why a rule applied or didn't.

The servitor is an LLM using tools in the app. It should answer from UWUr's data and say where each
answer comes from, never from memory. Needed tools, with what exists and what to add:

| Tool | Exists | To add |
|---|---|---|
| Search rules / datasheets / stratagems / enhancements by text and name, per view | no | `Engine.search(query, view=None, kinds=None, limit=20)`: ranked over names, then texts; each hit with kind, view, source (datasheet / detachment / army / core) |
| A rule's card | `Rule.text`, `encoding`, `fidelity`, `notes`, `usage`, `ref` | `Engine.rule(name, view)` returning them with its source, and for stratagems cp / phases / turn / target / `duration` |
| A datasheet's card | `Engine.datasheet` + `profile()` | a `card()` view: profiles, weapons with abilities, abilities with fidelity, keywords, points rows, leaders / attachable units, base sizes |
| What a stratagem / enhancement can target | `stratagem_targets` per built unit | `Engine.targets(view, stratagem_or_enhancement, detachments)` → the datasheets it can go on, with the matching keywords |
| Units by keyword | `eligibility` internals | `Engine.datasheets_with(view, "INFANTRY and not CHARACTER")` using `eligibility.parse` |
| Which rules apply in a matchup, and why | `DuelResult.pools[].applied`, notes | **`Engine.explain(attacker, defender, conditions)`**: every rule in play for both sides, each with a status: *applied* (to which pools), *condition not met* (which flag / keyword / phase, e.g. "needs attacker.charged"), *optional, not activated*, *choice not made*, *not this weapon type / phase*, *not modelled* (fidelity none, with note) |
| Explain a duel's numbers | pools with skill, S, T, AP, D, rerolls, crits, expected per step | a per-pool "worked example": hits → wounds → unsaved → damage with each modifier's source, which the agent can recite |
| Citations | `ref` on core rules / core stratagems only (0 of 1,916 faction stratagems have one) | a source on every rule: book, datasheet or detachment, and the core-rules section numbers the engine uses (05.03, 24.07...), so the agent cites "Angelic Inheritors, Instant of Grace" rather than a page |
| Fidelity disclosure | `fidelity`, `notes` | carried in every tool result, so the agent can say "this rule is not modelled" |

The `explain` trace is the single most useful addition. It answers "why didn't my rule apply?", the
most common question the app's testing produced, and it is what the agent needs to be trustworthy. It
can be built from `gather()`, recording why each effect was skipped instead of only collecting the ones
that apply.

**Out of UWUr's scope:**
- meta analysis (tournament results, win rates): no such data in UWUr;
- the LLM itself and its prompts.

UWUr can give "what this list does well against what" through `matrix` / `profile`.

**A decision for the user:** UWUr's database is published encrypted on purpose. A servitor sends rule
texts to an LLM provider in its prompts. Whether that is acceptable for this data, and with which
provider, should be settled before the servitor is built. Quoting short excerpts and keeping texts
local is one option. Sending only structured fields and names is another.

---

## 6. API and data gaps found while planning

1. **Structured wargear options:** needed for legal max-loadout lists, `validate()` on wargear, and the
   Auspex's loadout editor. Parse the WARGEAR OPTIONS text into (model type, replaced, options, per N
   models, max).
2. **`Engine.explain`:** see section 5.
3. **`Engine.search`, `targets`, `datasheets_with`:** see section 5.
4. **Inert report:** see section 4.
5. **Allocation re-uses `sequence`:** `allocate()` still has its own simulation (D55). Moving it onto
   `sequence` gives one code path to test.
6. **The defender's state within an attack:** rules testing the defender's losses (below half
   strength) see its state at the start of each attack. That is documented, but L6 should measure how
   often it matters.
7. **Damage and Feel No Pain re-rolls** (Command Re-Roll's other uses) are not modelled. Add them if L3
   shows they matter.
8. **Enhancements no datasheet can take.** The app's interim corpus found 22 enhancements that
   `enhancements(view, [det], ds)` gives to no datasheet. Checked on `80bb27f`, they come down to four
   gaps in UWUr:

   | Cause | Enhancements | Fix |
   |---|---|---|
   | The detachment's KEYWORDS section lets the player give CHARACTER to units while mustering ("select one or more ASTRA MILITARUM TITANIC units ... to gain the CHARACTER keyword"; "select three WAR DOG units ... have the CHARACTER keyword") | Steel Hammer (3, TITANIC CHARACTER), Houndpack Lance (4, WAR DOG) | Read the muster-time keyword grants into the detachment (like `Rule.grants`), let eligibility count them, and let the `UnitSpec` take the granted keyword (a per-unit `keyword_choice`-like field) |
   | A keyword the detachment makes every unit choose (Pactbound Zealots' Marks of Chaos: KHORNE / TZEENTCH / NURGLE / SLAANESH / CHAOS UNDIVIDED) that the datasheet's own `keyword_choices` don't have | Pactbound Zealots (4: Eye of Tzeentch, Intoxicating Elixir, Orbs of Unlife, Talisman of Burning Blood) | The same mechanism, as a choice: eligible if one of the marks fits, and `UnitSpec.keyword_choice` takes the mark |
   | Unit enhancements worded "ANHRATHE unit only" are not marked `upgrade`, so they need a CHARACTER, and the Anhrathe units have none (Voidreavers, Skyreavers, Voidscarred, Starfangs) | Corsair Coterie (4), Eldritch Raiders (3) | Importer: "<KEYWORD> unit only" → `upgrade=True`; recheck Contagion Engines' Parasitic Woe-Reaper (already `upgrade`, CONTAGION ENGINE) for a keyword spelling issue |
   | An enhancement naming an EPIC HERO is refused because EPIC HEROES never take enhancements | Eldritch Raiders' Pirate Prince (PRINCE YRIEL) | When the eligibility names the datasheet itself, the EPIC HERO exclusion does not apply |

   Space Wolves' Narthecis Gauntlet (APOTHECARY BIOLOGIS) and Tyranids' Trygon Prime (TRYGON) are still
   to diagnose: probably a datasheet name used as a keyword, or a non-CHARACTER unit.

   **Guard:** an L1 check that every enhancement has at least one eligible datasheet in its view, or is
   listed as an explained exception.

---

## 7. Data-quality checks (L1 additions)

- **Text vs encoding:** numbers and keywords in the text that the encoding doesn't have. For example,
  "+1 to the Hit roll" with no `hit+1`, or "Lethal Hits" in the text with no `[Lethal Hits]` grant.
  - Heuristic, so it produces a review list, not failures.
  - It also flags encodings whose condition names a phase the text doesn't ("in the Fight phase").
- **Durations:** stratagems whose text has an "until ..." phrase that `duration()` doesn't recognise.
  The survey found "until your opponent controls...", "until that unit is destroyed (whichever
  happens first)", "until the end of your next Movement phase".
- **Base sizes:** 16 datasheets have none. The Holomap needs them: fill them from the source or a
  corrections table.
- **Chapters and Legends:**
  - every view's datasheets respect `chapters`, `requires_detachment` and `unavailable_in` (extends
    `test_chapter_availability` to all chapters);
  - no Legends datasheet leaks in.
- **Points:**
  - every datasheet's composition sizes (min to max, by allowed steps) has a points row;
  - tiered rows (`1st-2nd` / `3rd+`) come in pairs;
  - item surcharges name existing wargear.
- **Attachments:** every `Datasheet.attachments` unit exists in the view, and every Leader can attach to
  at least one unit.
- **Stratagem targets and enhancement eligibility parse:** a list of the ones that fall back to free text.
- **Duplicates:** the same rule name with different texts in one view (two versions of a book).

---

## 8. Performance at scale

Measured: a duel takes ~23 ms analytic and ~74 ms with 4,000 trials, and `options` ~3 ms. The L2 sweep
is about 2,000 units × 8 targets × 2 phases × 3 distances, roughly 96,000 duels. That is about 37
minutes in one process: fine for a nightly run, too slow before each publish.

- **Parallelism:**
  - the engine is one-matchup-at-a-time (`engine.lock`, D51), so parallelise with processes, one
    `Engine` per worker. A `tools/sweep.py` on a process pool over the corpus brings it to about 5
    minutes on 8 cores;
  - a sample of about 10% (stratified by faction) runs before a publish, the full sweep on DB updates.
- **Hot spots to profile:**
  - `best_weapons` builds one `Matchup` per profile and per melee alternative, so units with many
    weapons pay several times. A cache of per-(attacker, target, situation) resolved attacks would
    serve `best_weapons`, `best_first` and the duel itself;
  - `context()` / `state_flags()` recompute for each model;
  - `one_reroll_per_unit` runs the analytic engine twice per pool that has a "one" re-roll.
- **Targets:**
  - a 10×10 `matrix`, both ways, two phases (400 duels): under 5 s;
  - an Optimizer plan with sequences of 4,000 trials: under 1 s per target.
- **Memory:** `Engine._built` caches every built side forever. Sweeps of thousands of sides need an LRU
  bound, or a `clear_cache()`.

---

## 9. Order of work

| # | Work | Why first | Size |
|---|---|---|---|
| 0 | Enhancement eligibility gaps (section 6, item 8) | 22 enhancements unusable today; small, self-contained | 1 day |
| 1 | Corpus generator (section 1, from the app's interim script) + L2 invariants | Shared with the app's plan; catches crashes and gross errors at once | 2 days |
| 1b | `Engine.explain` (moved up: the Auspex's "applied / why not" marks need it) | The app's top priority too | 2 days |
| 2 | L3 inert sweep + report (sections 3, 4) | Finds the bug class the app kept finding, all at once | 2 days, then fixes |
| 3 | L4 options checks | Second biggest source of app requests | 1-2 days |
| 4 | Golden snapshot (L7) | Guards everything after it | 0.5 day |
| 6 | Search / targets / keyword queries | Servitor tools | 1 day |
| 7 | Data-quality checks (section 7) | Review lists for the encoding backlog | 1-2 days |
| 8 | Sweep tooling + performance (section 8) | Makes 1-4 cheap to run | 1-2 days |
| 9 | Structured wargear options | Legal max-loadouts, wargear validation | 2-3 days |
| 10 | Encoding backlog: 383 attack-phase `none` stratagems, most played detachments first | Ongoing | — |

## 10. Coordination with the app

- **Lists:** UWUr generates the corpus, and the app loads it from its `lists/generated/` (or UWUr ships
  it in the package). Both test the same lists.
- **Bugs from the app's testing:** reported as `docs/request-*.md` as today. Each fix comes with its
  narrow test, and the class is added to L2-L4 when it is a new one (the table in section 3 grows).
- **New API:** UWUr publishes each item of section 6 with a note in the app's `docs/`, and the app pins
  the commit.

---

## 11. Stratagems as structured data (the user's task, started 2026-12-17)

The goal: no stratagem is an opaque text blob. Each one carries, as data:
- when it is used;
- what it targets;
- how long it lasts;
- what it does, including what the engine does not compute.

A future engine feature (movement, objective control, morale) can then use the data without
re-encoding, and the app and the Servitor can show timing and targets for every stratagem.

### Model (published with the first step)
- **`Stratagem.timing`** (`Timing`):
  - `phases`, `turn` (your / opponent / either);
  - `step` (start / end / during / None);
  - `trigger`, from a fixed vocabulary in `uwur.structure.TRIGGERS`: selected_to_shoot / fight /
    attack, has_shot, has_fought, enemy_selected_targets, targeted, enemy_has_shot,
    enemy_has_fought, enemy_declared_charge, enemy_ends_charge, enemy_falls_back, enemy_ends_move,
    falls_back, advances, declares_charge, ends_charge, consolidates, piles_in, surge_move, moves,
    destroyed, destroys_enemy, enemy_destroyed, wounded, uses_rule, action, reinforcements,
    battle_shock_test, roll, set_up;
  - `actor` (friendly / enemy);
  - the When text.
  - All 1,212 stratagems have a trigger from the vocabulary; none is left as "other".
- **`Stratagem.targeting`** (`Targeting`):
  - `side` (friendly / enemy), `count` (1, 2, all);
  - `what` (unit / model), `that` (the trigger's unit);
  - `units` (the phrase `uwur.eligibility` reads);
  - `conditions`: within:N, unengaged, engaged, wounded, below_starting_strength,
    below_half_strength, in_reserves, embarked, charged, on_objective, battle_shocked, arrived,
    advanced, fell_back, stationary, not_selected[_to_shoot / _to_fight], destroyed, visible,
    not_split.
- **`Rule.lasts`:** attack / phase / turn / command / battle / instant, on every stratagem and every
  rule whose text gives a duration.
- **How it is filled:**
  - the database's structuring step derives timing, targeting and lasts from the texts, then applies the
    `when:` / `target:` / `lasts:` overrides of the encodings;
  - the pipeline is import → encode → structure; the order doesn't matter, because structure
    re-applies the overrides;
  - `tests/test_structure.py` checks that every stratagem has a timing, a targeting and a lasts, and
    that no trigger is "other".
- **Effects outside attacks:** the new DSL modifier `act <kind> key=value ...` (`Action`; kinds in
  `uwur.effects.ACTIONS`):
  - **movement:** move, charge, reserves, transport, deploy;
  - **outside attacks:** shoot and fight (out of sequence), mortal_wounds, heal;
  - **morale, objectives and CP:** battle_shock, objective, cp;
  - **targeting:** visibility, cannot;
  - **generic:** roll, rule, other.
  - It sits on the ordinary effect line (side, scope, conditions), so conditions and targets use the
    existing grammar.
  - An effect made only of actions never counts as changing an attack: the options don't offer it,
    and `fidelity` keeps meaning "attack maths modelled".
- **API:**
  - `Engine.stratagem_card(view, name, detachments)` gives the timing, targeting, lasts, CP and
    limits, and the effects. Each effect is marked modelled or not, with its action kinds, and the
    card has an overall `modelled`.
  - `Engine.stratagem_targets(view, name, detachments)` gives the datasheets it can target.

### Encoding the effects (done 2026-12-17: every stratagem has effects; D58)
- About 625 stratagems are fidelity `none` or `partial`. Their effects get `act` lines; attack effects
  already encoded stay.
- Order: the factions with the most unencoded stratagems first (no play-frequency data in UWUr), the
  core stratagems first.
- Each batch is reviewed by hand; parser readings that are wrong get `when:` / `target:` overrides.
- Done when `stratagem_card(...).effects` is non-empty for every stratagem that has an effect, and
  every effect is either computed or a typed action.

**Status (2026-12-17):**
- **Drafting:** all 625 fidelity none / partial stratagems got `act` lines from a drafting pass over
  their texts, written into their encoding blocks.
  - Counts by kind: move 167, charge 89, reserves 77, rule 72, mortal_wounds 71, shoot 70,
    battle_shock 56, heal 36, transport 31, objective 30, cannot 20, visibility 17, fight 8.
  - Some effects became ordinary DSL modifiers: enemy charge / advance roll penalties, M, OC,
    detection, MOBILE.
  - 35 fall back to `act other what=...`.
- **Review:** by samples. Several pattern errors were corrected: a condition read as an effect ("after
  it has made a Normal move", "not eligible to ... embark"), signs of roll modifiers, triggers.
- **Fallbacks and checks:**
  - the 38 `act other` fallbacks were hand-encoded with typed kinds (redirected wounds / hits,
    set-up restrictions, extra consolidation, on-death fights...); none is left;
  - heuristic checks over all drafts (mortal-wound direction, charge readings, Battle-shock and
    `cannot` scope) found and fixed 3 more.
- **Next:**
  - a full per-faction read-through, fixing wrong drafts in the encodings;
  - the same treatment for detachment rules, enhancements and datasheet abilities.

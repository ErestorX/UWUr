# Core rules (11th edition) — notes for a calculator

Source: the 11th-edition core rules, read 2026-10-16.
Section numbers (e.g. `05.03`) are the rulebook's own and are used throughout the code.
Only rules that matter for computing attack outcomes are covered in depth.

> Caveat: some tables of the rules are images (dice faces). The numbers below marked *(image)*
> were reconstructed from examples and FAQs.

## Profiles (02.02, 02.04)

| Model | Meaning | Weapon | Meaning |
|---|---|---|---|
| M | move (`-` = cannot move) | R | range, or `Melee` |
| T | toughness | A | attack dice (may be random: D6, D3+3 …) |
| Sv | armour save `n+` | BS / WS | skill `n+` (`-` for Torrent weapons) |
| **InSv** | invulnerable save — **now a proper characteristic** | S | strength (can be absent, 02.04.01) |
| W | wounds | AP | ≤ 0, a modifier to the save roll |
| Ld | leadership `n+` (2D6 roll) | D | damage (may be random) |
| OC | objective control (`-` = cannot control) | | |

- Some datasheets print **Sv 7+** with an InSv (Bloodletters 7+/5++): no usable armour save.
- A weapon can have several **profiles** (Bolt Rifle *Focused Fire* / *Saturation*); one is chosen per
  model in Select Weapons. **Hunter profiles** can only target units with given keywords (04.01.03): `WeaponProfile.hunter` ("MONSTER/VEHICLE"), an attack the target's keywords exclude cannot be made (`cannot_target`).
- "+1 A to ranged attacks" raises the weapon's A characteristic, not each attack die (FAQ).

### Order of modifiers (confirmed, Q3)
1. Apply anything that sets a value (stop if set to 0 or '-'). 2. Multiplication. 3. Addition.
4. Division. 5. Subtraction. 6. Round fractions up. Roll modifiers (hit/wound/save) are capped at ±1
(Q1).

### Characteristic bounds after modifiers (02.02.06 "When Modifying Characteristics")
`-`/`*`/`N/A` can never be modified. Then: M ≥ 1", T ≥ 1, Sv and InSv never 1+ or better,
Ld between 5+ and 8+, OC ≥ 0, Range ≥ 1", A ≥ 1, **WS/BS between 2+ and 6+**, S ≥ 1, **AP never worse
than 0**, D ≥ 1. *Improve/worsen* are direction-aware (improve BS 3+ → 2+, improve AP -1 → -2).
Modifying a model's BS/WS modifies every weapon it carries.

## Making attacks (04) and the attack sequence (05)

1. **Select weapons** — shooting: any number of ranged weapons; fighting: **one** melee weapon
   (+ all `[EXTRA ATTACKS]` weapons).
2. **Select targets** — ranged: visible, in range, unengaged. Melee: engaged; you can split a melee
   weapon's attacks between up to A targets (declare counts).
3. **Resolve attacks** — gather attack dice of *identical attacks* (same BS/WS, S, AP, D and same
   applicable abilities) and roll them together. Random A is rolled per weapon.

| Step | Rule |
|---|---|
| **Hit roll** (05.01) | unmodified 1 fails *(image)*; unmodified 6 = **critical hit** *(image)*; else ≥ BS/WS hits. |
| **Wound roll** (05.02) | unmodified 1 fails; unmodified 6 = **critical wound**; S ≥ 2T: 2+, S > T: 3+, S = T: 4+, S < T: 5+, S ≤ T/2: 6+ *(image; example S4 vs T3 → 3+ confirms)*. |
| **Save rolls** (05.03) | Defender **creates allocation groups** (each CHARACTER alone; others by identical W/Sv/InSv), declares an **order** (wounded non-character groups first, characters last, wounded characters before unwounded ones), then rolls **all** saves at once. |
| **Inflict damage** (05.04) | Save results are resolved **from lowest to highest**. Each result goes to the *current group* (a wounded model in it if possible): unmodified 1 → damage *(image)*; else **unmodified ≥ InSv → saved**; else **result + AP ≥ Sv → saved**; else damage. Damage = D (random D rolled now, per attack). Excess damage is lost; when a group is wiped the next one becomes current; once the unit is dead remaining attacks are lost. |

Notable consequences:
- **Invulnerable saves are not affected by save modifiers or AP** (they check the unmodified roll).
- Because rolls are made *before* allocation and sorted, the lowest results always hit the first group.
  The defender's ordering of groups is a real decision (core example: put the better-save group first).
- **Feel No Pain** is rolled in the Resolve Damage step, once per wound that would be lost (24.12).
- Attacks whose profile changes because of hit/wound results (e.g. "critical hits get +1 AP") are split
  into separate **attack pools** after the wound step (05.03.02).
- **Mortal wounds** (06.02) skip the sequence; each inflicts 1 wound: wounded non-character → any
  non-character → wounded character → character. Mixed with normal damage, normal damage first.
- **Critical** hits/wounds are still hits/wounds. *Automatically* successful hits/wounds are **not** criticals
  (01.05.01).
- **Re-rolls** (01.05.02): a die is re-rolled at most once, before modifiers; 2D6 re-rolls are all-or-nothing.
- **Hazard roll** (06.03): D6, 1-2 fails → 1 MW to the unit (3 if every model is MONSTER/VEHICLE).

## Things that moved from the save roll to the BS characteristic

| Rule | Effect in 11th |
|---|---|
| **Benefit of cover** (13.08) | Ranged attacks only. *Every* model must be INFANTRY/BEASTS/SWARM within a terrain area, or not fully visible due to terrain. Effect: **worsen the attack's BS by 1** (not +1 save). |
| **Stealth** (24.33) | If every model has it, the unit has the benefit of cover vs ranged attacks. |
| **Plunging Fire** (22.05) | Attacker 3"+ up a terrain feature, or TOWERING within 12": **improve BS by 1** vs targets on ground level. |
| **[IGNORES COVER]** (24.18) | Target cannot have cover (including from Stealth). |

Since cover is a BS characteristic change, it is bounded by the 2+..6+ BS limits and can be ignored
by `[PSYCHIC]` weapons, which may ignore modifiers to BS/WS and to the hit roll (24.29).

## Weapon abilities (24)

General: `[ABILITY: KEYWORDS]` applies only vs targets with those keywords (24.01).
**Duplicates are never cumulative**, even with different numbers/keywords: the controlling player
picks one instance each time the unit attacks (24.02).

| Ability | Effect |
|---|---|
| ANTI-X Y+ | unmodified wound roll Y+ vs X is a critical wound; `ANTI-NON-X` triggers vs units *without* X |
| ASSAULT | may shoot after advancing (assault shooting, only ASSAULT weapons) |
| BLAST [X] | +X attack dice per 5 models in the target (default X = 1); cannot target units it is engaged with |
| **CLEAVE X** *(new)* | melee Blast: +X dice per 5 target models, only if the weapon picked a single target |
| **CLOSE-QUARTERS** *(new name)* | = PISTOL. Enables close-quarters shooting while engaged; non-M/V models choose either CQ weapons or other guns |
| DEVASTATING WOUNDS | critical wound → sequence ends, target suffers D mortal wounds after normal damage; **those MW can damage at most one model per critical wound, the rest is lost** *(new)*; with PRECISION, applied to the chosen character group first |
| EXTRA ATTACKS | used in addition to the one chosen melee weapon |
| HAZARDOUS | after attacking, 1 hazard roll per hazardous weapon selected (MW go to the unit, not the bearer) |
| HEAVY | Shooting phase: +1 to hit if unengaged, not set up this turn, no model moved more than 3" |
| IGNORES COVER | see above |
| INDIRECT FIRE | indirect shooting: target need not be visible, gets cover, **no hit re-rolls**, unmodified 1-5 fail (1-3 if the unit remained stationary and a friendly unit sees the target) |
| LANCE | +1 to wound if the unit charged this turn |
| LETHAL HITS | a critical hit *may* automatically wound (optional; then it can't be a critical wound) |
| MELTA X | +X to D vs targets within half range |
| ONE SHOT | once per battle |
| PRECISION | at the Allocation Order step, the attacker may make a visible CHARACTER group the current group until it dies or the attacks end |
| PSYCHIC | may ignore modifiers to BS/WS and to the hit roll; counts as psychic attack |
| RAPID FIRE X | +X attack dice within half range |
| SUSTAINED HITS X | a critical hit scores X additional hits (X may be random, e.g. D3) |
| TORRENT | automatically hits (so never a critical hit); cannot have INDIRECT FIRE or PRECISION |
| TWIN-LINKED | may re-roll the wound roll |

## Core abilities (24) relevant to combat

Feel No Pain X+, Stealth, Lone Operative [X"] (not visible beyond 12"/X" unless attached),
Deadly Demise X (on death, 6: X MW to each unit within 6"), Fights First, **Damaged X** (24.39 — while
remaining wounds ≤ X, -1 to hit; it used to be a datasheet block), Leader / **Support** (a bodyguard can
have one leader *and* one support unit), Deep Strike, Infiltrators, Scouts X", Firing Deck X, Hover,
Super-Heavy Walker.

## Attached units (19)

- A single unit for all rules purposes; has all keywords of its living models (destroyed models stop
  contributing keywords).
- **Toughness: the highest T among bodyguard models; if none remain, among the leader models** (19.02).
- Abilities of a component apply to the whole attached unit until the last model of that component dies
  (until the attacking unit finishes if killed by an attack). Abilities that name a single model
  (enhancement, wargear, "this model") stay on that model.

## Phases (summary of what matters for a calculator)

- **Shooting types**: normal, assault (after advancing, ASSAULT weapons only), close-quarters (engaged;
  M/V models get -1 to hit unless CQ weapon vs engaged target), indirect, snap (Fire Overwatch: one
  visible unit within 24", hits **only on unmodified 6, never critical**, no hit re-rolls).
  Close-quarters shooting (10.06) replaced 10th edition's Big Guns Never Tire: non-M/V models fire
  only CQ weapons, at units they are engaged with; [BLAST] never targets a unit engaged with the
  shooter. An engaged enemy unit can be shot only if it is M/V (17.03), at -1 to hit (except CQ
  weapons of a unit engaged with it), not with [BLAST]. Engine flags: api.md, *Shooting while engaged*.
- **Charge**: 2D6, charging gives **Fights First** until end of turn. Engagement range 2" horizontal.
- **Fight**: pile-in 3", Fights First units alternate first, then the rest; normal or **overrun fight**
  (unengaged unit piles in again then fights); consolidation modes.
  Errata (app 2.8.1): after an Ongoing Consolidation, the opponent must select each engaged enemy
  unit that has not fought yet to fight. A destroyed WARLORD no longer gains the start-of-round 1CP.
- **Command phase**: both players gain 1 "Core CP"; battle-shock rolls (2D6 ≥ Ld) for units at or below
  half strength or already shocked. Shocked: OC `-`, no stratagems, no actions.

## Stratagems (15)

Each states **CP cost, WHEN, TARGET, EFFECT, RESTRICTIONS** (+ some have an optional `+1CP` section,
e.g. Heroic Intervention *Into the Fray*). Same stratagem at most once per phase; a unit can be targeted
by one stratagem per phase. Core stratagems: Command Re-roll, Epic Challenge, Insane Bravery,
Explosives (ex-Grenade), Crushing Impact (ex-Tank Shock), Rapid Ingress, Fire Overwatch, Smokescreen,
Heroic Intervention, Counteroffensive (2CP).

## Army building (25)

Battle size sets points, **Detachment Points (DP)**, duplicates limit and number of enhancements.
Detachments cost DP (Gladius Task Force 3DP, most others 1DP) and can be combined (cannot pick the same
one twice). Leaders/support units are attached in the roster; support units *must* be attached.

## Differences from 10th edition spotted so far

- InSv is a characteristic; invuln checked on the unmodified roll, separately from Sv+AP.
- Allocation groups + saves rolled in bulk and resolved lowest-first (replaces "allocate to wounded model").
- Cover/Plunging Fire modify BS instead of the save.
- Devastating Wounds mortal wounds capped to one model per critical wound.
- New: CLEAVE, CLOSE-QUARTERS, Support units, Damaged as a core ability, Hidden/Gone to Ground (terrain
  visibility), Overrun fight, Detachment Points, unit UPGRADES, Hunter profiles, psychic levels.
- Many datasheets still carry 10th-ed wording (e.g. Riptide "Fell Back", "Engagement Range", a DAMAGED
  block) — the data is in transition.

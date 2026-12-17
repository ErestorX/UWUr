# UWUr docs

UWUr — **U**niversal **W**arhammer 40k **U**nit **r**epresentation: a standardised, modular
representation of 40k (11th edition) models, units, rules, detachments, enhancements and
stratagems, designed to plug into a mathhammer-style calculator.

| File | Content |
|---|---|
| [api.md](api.md) | The engine API for applications (`uwur.api`): install, lists, duels, matrix, allocation |
| [data-model.md](data-model.md) | The Python/JSON representation, the database layout and the engine |
| [encoding.md](encoding.md) | How rules are encoded: the DSL, flags, conventions |
| [core-rules-11e.md](core-rules-11e.md) | What matters in the 11th-ed core rules, 10th→11th differences |
| [test-plan-from-command-center.md](test-plan-from-command-center.md) | Large-scale test and improvement plan (with the 40k App), structured stratagems (section 11) |

## Layout

```
uwur/              library: dice, keywords, abilities, conditions, effects, model, army, schema, dsl,
                   db, eligibility, structure (stratagem timing / targeting / lasts), sealed (encrypted
                   bundle), webapi (JSON adapter for the UI); testing/ (generated test lists)
uwur/api/          the engine facade for applications (docs/api.md): specs, catalog, duel, matrix,
                   allocation, lists, support, split, sequence, profile, cards
uwur/engine/       resolve (rules -> numbers), analytic (expected values), vsim (Monte-Carlo,
                   vectorised), simulate (one-trial-at-a-time reference)
uwur/importers/    NewRecruit list importer
UWUr_db.enc        the database, encrypted (uwur/sealed.py; opened with the key, docs/api.md)
tools/             build_ui, serve_ui, make_corpus (test lists -> corpus/)
ui/                mathhammer page and datasheet browser (data.js is generated)
tests/             python -m unittest  (tests/test_db.py runs over the whole database)
```

## Try it

```python
from uwur.db import Database, default_root
from uwur import build_unit
from uwur.engine import Matchup, Situation

db = Database(default_root())
sm, orks = db.faction("space_marines/_space_marines"), db.faction("orks")
inter = build_unit(next(d for d in sm.datasheets if d.name == "Intercessor Squad"),
                   {"Intercessor": 9}, army_rules=sm.army_rules)
boyz = build_unit(next(d for d in orks.datasheets if d.name == "Boyz"), army_rules=orks.army_rules)
m = Matchup(inter, boyz, ["Bolt Rifle:Focused Fire"],
            Situation("shooting", {"attacker.on_objective"}, distance=10))
print(m.report(), m.expected(), m.simulate(10000).mean_kills)
```

## Mathhammer UI

```
python tools/serve_ui.py      # local server on http://127.0.0.1:8765/ (opens the browser)
```
Three panels:
- **Attacker / Defender**: faction, sub-faction, datasheet, model counts, leader/support
  attachment, detachments (3 DP, UNIQUE enforced), enhancement (✗ = probably not eligible; given
  to the unit's CHARACTER model). The attacker also picks the weapons used in the current phase,
  and the profile for multi-profile weapons. Every weapon starts checked: each model shoots its
  [CLOSE-QUARTERS] weapons or its other guns, whichever it has more of (24.07); checking a weapon
  selects its type for every model. Default wargear only: wargear options are not applied yet.
- **Mathhammer**: Shooting/Fight, distance (drives Rapid Fire, Melta and "within X"" rules),
  then the toggles, generated from the encodings of the rules in play. Only effects that can
  matter for this attack are listed:
  - situation flags;
  - optional abilities (Finest Hour, War Cry…);
  - choices for "select one of the following" rules;
  - stratagems for each side, filtered by phase and turn.

  Results update after every change: models killed, wounds dealt, wipe probability, points removed,
  the expected attacks → hits → wounds → unsaved → damage funnel, the resolved profile of each
  weapon with the rules applied, and the kill distribution.
- The setup is saved in the URL (`#s=…`, shareable) and in local storage.

The server runs the real engine (`uwur/webapi.py`, `POST /api/matchup`) and only listens on
127.0.0.1. Restart it after changing `UWUr_db`.

### NewRecruit lists

Paste two NewRecruit share links (or keys) in the header and click **Load lists**, or open
`mathhammer.html?lists=AwCnh,Epg7F`. List A goes to the attacker and List B to the defender; each
side can switch between **Database / List A / List B**, and **⇄ Swap** reverses the attack.
- In list mode you pick a unit group: a bodyguard with its leader and/or support, as attached in
  the list. Model counts, **actual wargear** (several copies of a weapon count separately),
  enhancements (on the right component) and the list's detachments all come from the list.
  Stratagems, situation flags and choices work as in database mode.
- Import (`uwur/importers/newrecruit.py`): the share link resolves through NewRecruit's
  `open_share_link` RPC; names are matched to the database (normalised, then singular/plural,
  then containment, then "X w/ …" base name, then fuzzy). Anything unmatched is listed under
  "import warnings" instead of being guessed.
- Lists are fetched live on each load (nothing cached).

## Datasheet browser

```
python tools/build_ui.py      # bundles UWUr_db into ui/data.js
```
Then open `ui/index.html` in a browser (works from disk, no server).

- Pick a faction and sub-faction, then a datasheet. You see its profiles, weapons, abilities with
  their encodings and fidelity, composition, wargear options, leader targets, points and keywords.
  Chapter-specific variants are filtered for the selected sub-faction.
- Select up to 3 DP of detachments. UNIQUE tags are enforced. Your selection is kept while you
  browse datasheets in the same faction/sub-faction and is reset when you change it. The selected
  detachments' rules, enhancements and stratagems are shown next to the datasheet, and the core
  stratagems can be toggled on.
- Keyword heuristics (not rules-exact): enhancements the datasheet looks eligible for get a
  "✓ eligible" badge, and stratagems whose TARGET it can't match are dimmed. A warning appears if the
  datasheet cannot be included in one of the selected detachments.
- The URL hash keeps the view, datasheet and detachments, so reloads and bookmarks work.

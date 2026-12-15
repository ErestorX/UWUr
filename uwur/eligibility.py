"""Which datasheets a stratagem's TARGET / an enhancement's eligibility names (a keyword heuristic).

`parse(text)` turns e.g. "One HERETIC ASTARTES INFANTRY or HERETIC ASTARTES MOUNTED unit from your
army (excluding DAMNED units)." into alternatives, each a list of required keyword runs (every run
lists candidate phrases, one of which must match) and the phrases it excludes:

    [{"need": [["HERETIC ASTARTES INFANTRY"]], "not": ["DAMNED"]},
     {"need": [["HERETIC ASTARTES MOUNTED"]], "not": ["DAMNED"]}]

`matches(alts, words)` is True if one alternative matches the unit's keyword words (every word of
every keyword, plus the datasheet name), None when the text names no keyword. The browser pages use
the same structure (built into ui/data.js by tools/build_ui.py) with the same matching function.

Only the first sentence counts ("If that unit is BATTLELINE, you can also target one friendly
SKITARII unit (excluding BATTLELINE units)" adds a second target, it does not restrict the first),
and only the noun phrase naming the unit: keywords after "unit", "from your army", "that",
"within"... describe other units ("a TRANSPORT unit that has a BATTLELINE unit embarked within it").
Keywords given by the army's rules (Contagion Engines: CONTAGION ENGINE) count: `granted_keywords`.
"""
import re

RUN = re.compile(r"\b[A-Z][A-Z'’-]+(?:[ /][A-Z][A-Z'’-]+)*\b")
IGNORE = {"CP", "WHEN", "TARGET", "EFFECT", "RESTRICTIONS", "OR", "D6", "D3", "YP", "BTP", "WARLORD"}
# end of the noun phrase naming the unit
PHRASE_END = re.compile(r"\b(?:units?|models?|from your army|that|which|within|with|if)\b")
EXCLUSION = re.compile(r"\(\s*excluding\b[^)\]]*[)\]]|\bexcluding\b[^,.;()]*")
ALT_SPLIT = re.compile(r",?\s+or\s+|,\s+|\s+and\s+(?=one\b|up to\b)")


def _first_sentence(text: str) -> str:
    return re.split(r"\.(?:\s|$)|\n", text.strip(), maxsplit=1)[0]


def _split_top(text: str) -> list[str]:
    """Split on ', ', ' or ', ' and one' outside parentheses."""
    out, depth, start, i = [], 0, 0, 0
    while i < len(text):
        ch = text[i]
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif depth == 0 and (m := ALT_SPLIT.match(text, i)):
            out.append(text[start:i])
            start = i = m.end()
            continue
        i += 1
    out.append(text[start:])
    return [p for p in (s.strip() for s in out) if p]


# typos in the source text: "That CHAPLIN/JUDICIAR unit." (Pious Enmity)
TYPOS = {"CHAPLIN": "CHAPLAIN"}


def _runs(text: str) -> list[str]:
    runs = (" ".join(w for w in r.replace("’", "'").split(" ") if w not in IGNORE) for r in RUN.findall(text))
    runs = (re.sub(r"[A-Z'-]+", lambda m: TYPOS.get(m.group(0), m.group(0)), r) for r in runs)
    return [r for r in runs if r]


def _candidates(run: str) -> list[str]:
    """Phrases a keyword run can stand for: "SORCERER/EXALTED SORCERER", "WATCH MASTER/CAPTAIN"
    (prefix + each last-word alternative), "INFANTRY/MOUNTED THOUSAND SONS PSYKER" (each first-word
    alternative + the shared rest)."""
    segs = run.split("/")
    if len(segs) == 1:
        return [run]
    first, last = segs[0], segs[-1]
    if " " not in first and " " in last and all(" " not in s for s in segs[:-1]):
        head, rest = last.split(" ", 1)
        return [f"{s} {rest}" for s in [*segs[:-1], head]]
    toks = run.split(" ")
    if any("/" in t for t in toks[:-1]):  # "TECH-PRIEST DOMINUS/TECH-PRIEST MANIPULUS/MARSHAL"
        return segs
    prefix = " ".join(toks[:-1])
    return list(dict.fromkeys([*segs, *(f"{prefix} {a}".strip() for a in toks[-1].split("/"))]))


def parse(text: str | None) -> list[dict]:
    if not text:
        return []
    alts = []
    text = re.sub(r"\s*/\s*", "/", text)  # "DEATHLEAPER/LICTOR/ NEUROLICTOR"
    for part in _split_top(_first_sentence(text)):
        excluded = [c for m in EXCLUSION.finditer(part) for r in _runs(m.group(0)) for c in r.split("/")]
        named = EXCLUSION.sub(" ", part)
        named = named[:m.start()] if (m := PHRASE_END.search(named)) else named
        need = [_candidates(r) for r in _runs(named)]
        alts.append({"need": need, "not": excluded})
    # an exclusion applies to every alternative ("INFANTRY or MOUNTED unit (excluding DAMNED
    # units)"), except where the alternative names it ("units (excluding MONSTERS), or one MONSTER")
    excluded = list(dict.fromkeys(x for a in alts for x in a["not"]))
    out = []
    for a in alts:
        if not a["need"]:
            continue
        own = {_singular(w) for cands in a["need"] for c in cands for w in c.split(" ")}
        out.append({"need": a["need"], "not": [x for x in excluded if not {_singular(w) for w in x.split(" ")} <= own]})
    return out


def _singular(word: str) -> str:
    return word[:-1] if word.endswith("S") and len(word) > 3 else word


def _phrase_in(phrase: str, words: set[str]) -> bool:
    return all(w in words or (w.endswith("S") and w[:-1] in words) for w in phrase.split(" "))


def matches(alts: list[dict], words: set[str]) -> bool | None:
    if not alts:
        return None
    return any(all(any(_phrase_in(c, words) for c in cands) for cands in a["need"])
               and not any(_phrase_in(x, words) for x in a["not"]) for a in alts)


def sheet_words(ds) -> set[str]:
    """Keyword words of a datasheet: whole keywords and their words, faction keywords, its name,
    per-model and detachment keywords; plural words also in the singular ("SCOUT SENTINEL" names
    the Scout Sentinels)."""
    kws = [*ds.keywords, *ds.faction_keywords, ds.name]
    kws += [k for m in ds.models for k in (m.keywords or [])]
    kws += [k for ks in ds.detachment_keywords.values() for k in ks]
    out = set()
    for k in kws:
        u = k.upper().replace("’", "'")
        out.add(u)
        out.update(u.split())
        out.update(_singular(w) for w in u.split())
    return out


def granted_keywords(ds, rules) -> set[str]:
    """Keywords the army's rules (detachment rules, the unit's enhancement) give this datasheet:
    `keyword X` modifiers of `self` effects whose keyword conditions hold for it (other
    conditions and `option:` choices are assumed to hold, state flags and selected models not to)."""
    from .conditions import AllOf, AnyOf, AttackerHas, Flag, ModelHas, Not, OwnerHas, TargetHas
    from .effects import GrantKeyword
    from .keywords import keyword_set, matches as kw_matches

    kws = keyword_set([*ds.keywords, *ds.faction_keywords, ds.name,
                       *(k for ks in ds.detachment_keywords.values() for k in ks)])

    def holds(c) -> bool:
        if c is None:
            return True
        if isinstance(c, (OwnerHas, AttackerHas, TargetHas, ModelHas)):
            return kw_matches(c.keywords, kws)
        if isinstance(c, Flag):
            return False
        if isinstance(c, AllOf):
            return all(holds(x) for x in c.conditions)
        if isinstance(c, AnyOf):
            return any(holds(x) for x in c.conditions)
        if isinstance(c, Not):
            return not holds(c.condition)
        return True

    return {m.keyword.upper() for r in rules for e in r.effects if e.side == "self" and e.applies_to != "enemy"
            and not (e.select and not e.select.startswith("option:")) and holds(e.condition) for m in e.modifiers if isinstance(m, GrantKeyword)}

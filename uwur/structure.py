"""Stratagems (and rules) as structured data: when they are used, what they target, how long their
effect lasts. Read from their When / Target / effect texts; the database's encodings can override
any part.

    timing(st)     -> Timing(phases, turn, step, trigger, actor)
    targeting(st)  -> Targeting(side, count, what, that, units, conditions)
    duration(rule) -> "attack" | "phase" | "turn" | "command" | "battle" | None

What a stratagem does is its effects: the attack modifiers the engine computes, and Actions
(`act <kind> ...`, uwur.effects.ACTIONS) for what happens outside the attack sequence."""
import re

from .effects import Action
from .model import Rule, Stratagem, Targeting, Timing

# --------------------------------------------------------------------------- duration
# how long an effect lasts, from the rule text: the first of these phrases in it
DURATIONS = [(re.compile(p, re.I), d) for p, d in (
    (r"until (?:that|the attacking|your|that enemy) (?:enemy )?unit has (?:attacked|finished making its attacks?"
     r"|resolved all of its attacks?)|until there are no (?:wounds|hits) to resolve", "attack"),
    (r"until the end of the phase", "phase"),
    (r"until the end of (?:the|this) turn", "turn"),
    (r"until the start of (?:your|the) next (?:command phase|turn)|until the end of the battle round"
     r"|until the end of your opponent's next turn", "command"),
    (r"until the end of the battle\b(?! round)|for the rest of the battle", "battle"))]
ATTACK_PHASES = ("shooting", "fight")


def duration(rule: Rule) -> str | None:
    """How long one use of the rule's effect lasts: "attack" (one attacking unit's attacks: Armour
    of Contempt, "until that enemy unit has attacked"), "phase", "turn", "command" (until the start
    of its player's next Command phase: the rest of that turn and the opponent's turn), "battle";
    None: instantaneous, or not about attacks (Command Re-Roll, a move). The structured value
    (Rule.lasts) when there is one, else read from the text; a stratagem the text says nothing for
    lasts its phase when it changes attacks in a Shooting or Fight phase."""
    if rule.lasts:
        return None if rule.lasts == "instant" else rule.lasts
    return read_duration(rule)


def read_duration(rule: Rule) -> str | None:
    found = [(m.start(), d) for p, d in DURATIONS for m in [p.search(rule.text or "")] if m]
    if found:
        return min(found)[1]
    attacks = any(not isinstance(m, Action) for e in rule.effects for m in e.modifiers)
    if isinstance(rule, Stratagem) and attacks and set(rule.phases) & set(ATTACK_PHASES):
        return "phase"
    return None


# --------------------------------------------------------------------------- timing
# what a stratagem answers, from its When text: the first pattern found (enemy actions first)
TRIGGERS = [(re.compile(p, re.I), name, actor) for p, name, actor in (
    (r"enemy unit has shot or fought|enemy unit has attacked", "enemy_has_attacked", "enemy"),
    (r"enemy unit (?:that [^,]*?)?has (?:shot|resolved its (?:ranged )?attacks)", "enemy_has_shot", "enemy"),
    (r"enemy unit (?:that [^,]*?)?has fought", "enemy_has_fought", "enemy"),
    (r"enemy unit (?:has selected|selects) (?:its|ts) targets", "enemy_selected_targets", "enemy"),
    (r"enemy unit targets|selected as the target|enemy unit that targeted", "targeted", "enemy"),
    (r"enemy unit (?:has )?declare[sd]? a charge|enemy unit is selected to (?:declare a )?charge"
     r"|enemy unit (?:selects|has selected its) charge target", "enemy_declared_charge", "enemy"),
    (r"enemy unit ends a charge move", "enemy_ends_charge", "enemy"),
    (r"enemy unit[^.]*?(?:fall[- ]back move|falls? back)|fall-back move, if that unit is engaged", "enemy_falls_back", "enemy"),
    (r"enemy unit ends (?:a|an) [^.]*?move|enemy unit (?:is set up|arrives)", "enemy_ends_move", "enemy"),
    (r"enemy unit is selected to (?:shoot|fight|attack)", "enemy_selected_to_attack", "enemy"),
    (r"enemy unit destroys", "destroyed", "enemy"),
    (r"enemy (?:unit|model)[^.]*? is destroyed", "enemy_destroyed", "friendly"),
    (r"destroy(?:s|ed) (?:one or more |an |a |one )?(?:enemy )?[A-Z ]*?(?:unit|model)", "destroys_enemy", "friendly"),
    (r"\bis destroyed\b", "destroyed", "friendly"),
    (r"suffers a mortal wound|loses a wound|is allocated an attack|(?:mortal wound|attack) is allocated"
     r"|allocate a mortal wound", "wounded", "friendly"),
    (r"becomes battle-?shocked", "battle_shock_test", "friendly"),
    (r"has used a|uses a|makes a [\w ]*surge|detachment rule|complete a contract|becomes your army's", "uses_rule", "friendly"),
    (r"psychic test", "roll", "friendly"),
    (r"targets an? [A-Z ]*unit", "selected_to_attack", "friendly"),
    (r"has selected its targets", "selected_to_attack", "friendly"),
    (r"ingress move", "moves", "friendly"),
    (r"has shot or fought|has resolved its attacks", "has_attacked", "friendly"),
    (r"has shot", "has_shot", "friendly"),
    (r"has fought", "has_fought", "friendly"),
    (r"selected to shoot or fight|selected to attack", "selected_to_attack", "friendly"),
    (r"selected to shoot", "selected_to_shoot", "friendly"),
    (r"selected to fight", "selected_to_fight", "friendly"),
    (r"fall[- ]back move|falls back", "falls_back", "friendly"),
    (r"advance move|advances\b|has advanced|selected to advance", "advances", "friendly"),
    (r"declares? a charge|selected to (?:declare a )?charge|selected to move or declares a charge", "declares_charge", "friendly"),
    (r"ends a charge move|charge move", "ends_charge", "friendly"),
    (r"consolidat", "consolidates", "friendly"),
    (r"pile[- ]in", "piles_in", "friendly"),
    (r"surge move", "surge_move", "friendly"),
    (r"selected to (?:make a )?(?:normal )?move|ends a (?:normal )?move", "moves", "friendly"),
    (r"starts an action|completes an action", "action", "friendly"),
    (r"reinforcements step", "reinforcements", "friendly"),
    (r"battle-?shock test", "battle_shock_test", "friendly"),
    (r"\broll(?:s|ed)?\b|\bdice\b", "roll", "friendly"),
    (r"is set up|arrives|disembarks|embarks", "set_up", "friendly"))]


def timing(st: Stratagem) -> Timing:
    """When the stratagem is used, from its When text and its phases / turn fields."""
    when = (st.when or "").strip()
    low = when.lower()
    step, trigger, actor = None, None, None
    if re.match(r"(?:the )?start of|at the start", low):
        step = "start"
    elif re.match(r"(?:the )?end of|at the end", low):
        step = "end"
    if re.search(r"\b(?:just after|just before|when|after|each time|before)\b", low):
        for p, name, who in TRIGGERS:
            if p.search(when):
                trigger, actor = name, who
                break
        else:
            trigger = "other"
        step = step or "during"
    if "reinforcements step" in low and trigger is None:
        trigger, actor, step = "reinforcements", "friendly", "during"
    return Timing(list(st.phases), st.turn or "either", step, trigger, actor, when)


# --------------------------------------------------------------------------- targeting
CONDITIONS = [(re.compile(p, re.I), c) for p, c in (
    (r"\bunengaged\b|not within engagement range", "unengaged"),
    (r"\bengaged\b|within engagement range", "engaged"),
    (r"lost one or more wounds|has lost (?:a|one) wound|is damaged", "wounded"),
    (r"below (?:its )?half[- ]strength", "below_half_strength"),
    (r"below (?:its )?starting strength", "below_starting_strength"),
    (r"strategic reserves|in reserves", "in_reserves"),
    (r"\bembarked\b|embarked within", "embarked"),
    (r"made a charge move this turn|charged this turn|that charged", "charged"),
    (r"within range of (?:an|one or more) objective markers?|on an objective", "on_objective"),
    (r"battle-?shocked", "battle_shocked"),
    (r"(?:arrived|was set up|were set up) (?:on the battlefield )?this turn", "arrived"),
    (r"advanced this turn", "advanced"),
    (r"fell back this turn", "fell_back"),
    (r"remained stationary", "stationary"),
    (r"has not been selected to shoot", "not_selected_to_shoot"),
    (r"has not been selected to fight", "not_selected_to_fight"),
    (r"(?:that was|has been|just been) destroyed|destroyed (?:model|unit)", "destroyed"),
    (r"visible to", "visible"),
    (r"not (?:been )?split|has not already been split", "not_split"))]
COUNTS = {"one": "1", "a": "1", "an": "1", "two": "2", "three": "3", "four": "4", "each": "all", "every": "all", "all": "all"}


def targeting(st: Stratagem) -> Targeting:
    """What the stratagem targets, from its Target text."""
    text = (st.target or "").strip()
    first = re.split(r"\.(?:\s|$)", text, maxsplit=1)[0]
    low = first.lower()
    that = low.startswith("that ") or low.startswith("the ") or low.startswith("your unit")
    count = "1"
    if m := re.match(r"up to (\w+)", low):
        count = COUNTS.get(m.group(1), m.group(1))
    elif m := re.match(r"(\w+)\b", low):
        count = COUNTS.get(m.group(1), "1")
    head = re.split(r"\b(?:unit|units|model|models)\b", low, maxsplit=1)[0]
    side = "enemy" if re.search(r"\benemy\b", head) else "friendly"
    what = "model" if re.search(r"\bmodels?\b", low) and not re.search(r"\bunits?\b", low.split("model")[0]) else "unit"
    conditions = []
    for p, c in CONDITIONS:
        if p.search(first) and c not in conditions and not (c == "engaged" and "unengaged" in conditions):
            conditions.append(c)
    if re.search(r"has not (?:already )?been selected", first, re.I) and not any(c.startswith("not_selected") for c in conditions):
        conditions.append("not_selected")
    for m in re.finditer(r"within (\d+)\"", first):
        conditions.append(f"within:{m.group(1)}")
    return Targeting(side, count, what, that, first, conditions, text)


def structure(st: Stratagem) -> None:
    """Fill the stratagem's timing, targeting and lasts from its texts."""
    st.timing, st.targeting = timing(st), targeting(st)
    st.lasts = read_duration(st) or "instant"

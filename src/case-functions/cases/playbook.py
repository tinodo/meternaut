"""The Playbook: what the AI found, stated so that code can check it on every other resource of the kind (docs/proposals/34-playbook.md).

A pattern is the unit that is learned. The AI states it with a finding: conditions on typed values that the tools showed (a property of a resource, or a number of a measurement over some days) and
the change that the finding proposes. Code keeps only a pattern that is true of the resources that the finding was made on, replays it over the other resources of the kind, and counts what it meets;
an independent check confirms it (a planted resource, an Azure Advisor item, a saving that Cost Management showed, a resource that somebody else deleted or lowered). It goes in use by itself once code has
checked it on the estate (`started`, 2026-12-09, the owner's order), and the owner stops it: a pattern that was stopped stays stopped. What the owner prefers (a purchase that is not done here) is kept apart
from whether something is waste.

Nothing here names a kind of resource, a measurement or a limit: a kind comes in as the word that the tools gave and goes out as the same word, a condition names a property or a metric as a tool
showed it, and the numbers are the AI's. The pure functions only: no store call is made here, no model is asked and nothing of Azure is read.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, replace
from typing import Callable, Iterable, Mapping, Sequence

from .models import (ADVISE, CONFIRMATIONS, DECLINE_REASONS, INVESTIGATION, MISSING_EVIDENCE, OBSERVATION_FATES, PATTERN_FLAGS, PATTERN_STATUSES, TIME_FORMAT, LessonRecord, ObservationRecord, PatternRecord,
                     PolicyRecord)

OPS = ("lt", "le", "gt", "ge", "eq", "ne")
STATS = ("total", "max", "average", "daysWithData")
MEASURED_DAYS = 20  # the days of values that a measured zero needs (cases/brief.py MEASURED_DAYS and cases/signals.py, which a test holds equal to this): the pages know this module and nothing else of the app, so it keeps its own
ONS = ("property", "metric", "fact")
FACT_PREFIX = "fact:"  # the key under which the toolbox holds a fact of a resource among its typed properties (cases/toolbox.py held): no property path has a colon, so none is mistaken for it
MAX_CONDITIONS = 4  # the conditions of one pattern
MAX_DAYS = 30  # the longest window of a measurement (the tools read 30 closed days at most)
MAX_PER_KIND = 6  # the patterns of one kind that are not retired: a pattern beyond it is not kept, and the AI that states it again is not counted
MAX_PROPOSED = 3  # the patterns that one run keeps
KNOWN_PER_KIND = 3  # the patterns of one kind that a beat is given
FOUND_FATES = ("request", "person", "held")  # what became of a resource that an investigation assessed, when it led to something that a person looks at: the others (dropped, guarded, none) found nothing
FOLLOWUP_BEATS = 2  # the beats that go to the kinds of resources with a follow-up, after the places where a change may be made
FOLLOWUP_DAYS = 21  # a follow-up stays open this long while nobody decided the resource (the days of `followups`)
RATE_DAYS = 90  # the investigations that count for how often a kind has something to find: those of the last days
EXPIRE_DAYS = 90  # a pattern that nobody activated expires after this many days without a new reason to keep it
FLAG_UNDONE = 2  # an active pattern whose changes were undone this many times goes back to the owner
FLAG_WRONG = 3  # and one that people declined as wrong this many times, with no change that was approved
FLAG_DAYS = 180  # and one with approved changes and no saving that Cost Management showed, this many days after it was activated (advice that a person called worth acting on is no change: `changed`)
BROAD_MIN = 6  # a pattern that fits every one of at least this many resources that it was checked on tells none of them from the others: its counts on the page say so (more than the 5 resources up to which a finding is a case for each)
BY_DEFAULT = "default"  # `activated_by` of a pattern that went in use by itself, and not because the owner pressed "Use this pattern"
METRIC_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._:/%()-]{0,98}")  # the name of a metric exactly as a tool returned it
PROPERTY_PATH = re.compile(r"[A-Za-z][A-Za-z0-9.]{0,100}")  # the key path of a property exactly as a tool returned it
WORD = re.compile(r"[A-Za-z0-9_.-]{1,32}")
FACT_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]{0,40}")  # the name of a fact as the tool that shows what is around a resource returned it (a column: no dot, no colon)
KIND = re.compile(r"[a-z0-9][a-z0-9.]{0,59}(?:/[a-z0-9][a-z0-9._-]{0,49}){1,4}")  # a resource type as Azure names it, in lower case; no part is a run of dots
HASH = re.compile(r"[0-9a-f]{12}")
# The bars that a pattern has to pass to count as learned, written before any pattern was measured (2026-12-07): the share of the planted resources of its kind that it fits, when it has met any. A pattern that
# met none is not failed by them, and is not counted as passed: the page says that it has no planted resource to be measured on.
BAR_FIXTURE_RECALL = 0.8
USD_PER_MILLION_TOKENS = 5.0  # what the AI costs for a million tokens, about: the estimate that the scoreboard shows for a run (its tokens are counted, the price is not read)

OP_WORDS = {"lt": "is below", "le": "is at most", "gt": "is above", "ge": "is at least", "eq": "equals", "ne": "does not equal"}
STAT_WORDS = {"total": "the total", "max": "the highest value", "average": "the average", "daysWithData": "the number of days with data"}
PROPOSAL_WORDS = {"delete": "Delete the resource.", "change": "Change the resource, for example to a smaller size or count.", "investigate": "A person looks at the resource."}
STATUS_WORDS = {"proposed": "Proposed", "shadow": "Checked on the estate", "active": "In use", "retired": "Stopped"}
CONFIRMATION_WORDS = {"fixture": "a planted resource", "advisor": "an Azure Advisor cost item for a resource that fits it", "read-back": "a saving that Cost Management showed", "by-hand": "a change that somebody else made by hand"}
FLAG_WORDS = {"undone": "a change that it led to was undone", "wrong": "people declined its requests as wrong", "no-saving": "no change that it led to showed a saving"}
MISSING_WORDS = {"longer-window": "a longer window of a measurement", "finer-grain": "a measurement at a finer grain", "other-measure": "another measurement", "dependencies": "what depends on the resource",
                 "history": "the age and the last changes of the resource", "price": "a price for the saving", "alternative": "what would carry the load after the change",
                 "documentation": "what the documentation says of its limits and billing"}


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def parse(text: str) -> dt.datetime:
    """A time of the records (`YYYY-MM-DDTHH:MM:SSZ`) as a moment in UTC."""
    return dt.datetime.strptime(text, TIME_FORMAT).replace(tzinfo=dt.timezone.utc)


def stamp(moment: dt.datetime) -> str:
    return moment.astimezone(dt.timezone.utc).strftime(TIME_FORMAT)


def _plain(value: float | int) -> int | float:
    """A number as the pattern keeps it: a whole number stays whole, any other is rounded to six places, so that the same number gives the same id."""
    if isinstance(value, int):
        return value
    return int(value) if float(value).is_integer() and abs(value) < 1e15 else round(float(value), 6)


# -- the conditions ------------------------------------------------------------------------------------------------------------------------------------

def _condition(raw: object) -> dict | None:
    """One condition as the pattern keeps it, or None when it is not valid. A property is named by its key path as a tool showed it and compared with a number, a flag or a short word; a fact by the column that the
    tool that shows what is around a resource gave it, and compared in the same way; a metric by its name as a tool showed it, the number of its measurement that is compared (`stat`) and the window in days,
    and is compared with a number."""
    if not isinstance(raw, Mapping):
        return None
    on, op, name, value = raw.get("on"), raw.get("op"), raw.get("name"), raw.get("value")
    if on not in ONS or op not in OPS or not isinstance(name, str):
        return None
    if on == "metric":
        stat, days = raw.get("stat"), raw.get("days", MAX_DAYS)
        number = _number(value)
        if not METRIC_NAME.fullmatch(name) or stat not in STATS or number is None or isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_DAYS:
            return None
        return {"on": "metric", "name": name, "stat": stat, "days": days, "op": op, "value": _plain(number)}
    if not (FACT_NAME if on == "fact" else PROPERTY_PATH).fullmatch(name):
        return None
    if isinstance(value, bool):
        kept: object = value
    elif (number := _number(value)) is not None:
        kept = _plain(number)
    elif isinstance(value, str) and WORD.fullmatch(value):
        kept = value
    else:
        return None
    if op in ("lt", "le", "gt", "ge") and (isinstance(kept, bool) or isinstance(kept, str)):
        return None
    return {"on": on, "name": name, "op": op, "value": kept}


def parse_conditions(raw: object) -> tuple[dict, ...] | None:
    """The conditions of a pattern from the AI's list, in a fixed order, or None when there are none, too many, or one is not valid: a pattern is kept whole or not at all."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_CONDITIONS:
        return None
    found: list[dict] = []
    for item in raw:
        condition = _condition(item)
        if condition is None:
            return None
        if condition not in found:
            found.append(condition)
    return tuple(sorted(found, key=lambda c: json.dumps(c, sort_keys=True)))


def holds(condition: Mapping, value: object) -> bool | None:
    """Whether a value satisfies a condition: True or False, and None when the value is not known or is not of the kind that the condition compares (a text with a number). A value that is not known is never
    taken for a value that fails the condition."""
    if value is None:
        return None
    op, want = condition["op"], condition["value"]
    if isinstance(want, bool):
        if not isinstance(value, bool) or op not in ("eq", "ne"):
            return None
        return (value == want) if op == "eq" else (value != want)
    if isinstance(want, (int, float)):
        number = _number(value)
        if number is None:
            return None
        wanted = float(want)
        return {"lt": number < wanted, "le": number <= wanted, "gt": number > wanted, "ge": number >= wanted, "eq": number == wanted, "ne": number != wanted}[op]
    if isinstance(value, bool) or op not in ("eq", "ne"):
        return None
    same = str(value).strip().lower() == str(want).strip().lower()
    return same if op == "eq" else not same


def guarded(conditions: Iterable[Mapping]) -> tuple[Mapping, ...]:
    """The conditions of a pattern and, for each condition on the total, the highest value or the average of a metric that a measured zero passes, the condition that the same metric has a value on at least
    MEASURED_DAYS days of the same window: a zero over a few days of data is no measured zero (cases/signals.py), and a pattern whose pass depends on a zero is held to the rule that a claim of no use is. A
    condition of the days with data that asks for as many days already is not added again, and the stored pattern is not changed: this is what is evaluated."""
    found = list(conditions)
    for condition in list(found):
        if condition.get("on") != "metric" or condition.get("stat") not in ("total", "max", "average") or holds(condition, 0) is not True:
            continue
        window = {"on": "metric", "name": condition["name"], "stat": "daysWithData", "days": condition["days"], "op": "ge", "value": MEASURED_DAYS}
        covered = any(other.get("on") == "metric" and other.get("name") == condition["name"] and other.get("days") == condition["days"] and other.get("stat") == "daysWithData"
                      and other.get("op") in ("ge", "gt", "eq") and (_number(other.get("value")) or 0) >= MEASURED_DAYS for other in found)
        if not covered:
            found.append(window)
    return tuple(found)


def fits(conditions: Iterable[Mapping], lookup: Callable[[Mapping], object]) -> bool | None:
    """Whether a resource fits all the conditions: False as soon as one is known to fail, None when none fails and some value is not known, else True. `lookup` gives the value that a condition
    compares, as the tools showed it for the resource, or None."""
    unknown = False
    for condition in conditions:
        held = holds(condition, lookup(condition))
        if held is False:
            return False
        if held is None:
            unknown = True
    return None if unknown else True


def _condition_text(condition: object) -> str | None:
    """One condition in words, or None when it is not of the shape that `_condition` keeps (a record from another version, or a record that somebody edited)."""
    if not isinstance(condition, Mapping):
        return None
    op, name, value, stat = condition.get("op"), condition.get("name"), condition.get("value"), condition.get("stat")
    if not isinstance(op, str) or op not in OP_WORDS or not isinstance(name, str):
        return None
    if isinstance(value, bool):
        value = "yes" if value else "no"
    elif not isinstance(value, (int, float, str)):
        return None
    if condition.get("on") == "property":
        return f"the property {name} {OP_WORDS[op]} {value}"
    if condition.get("on") == "fact":
        return f"the fact {name} {OP_WORDS[op]} {value}"
    days = condition.get("days")
    if condition.get("on") == "metric" and isinstance(stat, str) and stat in STAT_WORDS and isinstance(days, int) and not isinstance(days, bool):
        return f"{STAT_WORDS[stat]} of the metric {name} over {days} days {OP_WORDS[op]} {value}"
    return None


def conditions_text(conditions: Sequence[Mapping]) -> str:
    """The conditions in plain words, for the page: each says what it compares and with what. A condition that cannot be read is said so, and never hides the others."""
    return "; ".join(_condition_text(c) or "a condition that cannot be read" for c in conditions) or "no condition"


# -- the pattern ---------------------------------------------------------------------------------------------------------------------------------------

def pattern_id(kind: str, proposal: str, when: Sequence[Mapping]) -> str:
    """The id of a pattern: the first 12 hex characters of the SHA-256 of its kind, its proposal and its conditions, so that the AI that states the same pattern again finds the same one."""
    text = json.dumps({"kind": kind, "proposal": proposal, "when": list(when)}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def propose(known: Mapping[str, PatternRecord], kind: str, basis: str, proposal: str, when: Sequence[Mapping], run_id: str, now: str) -> tuple[PatternRecord, bool] | None:
    """What a run keeps of a pattern that the AI stated: the pattern (new, or the one that is kept already with `refound` counted) and whether it is new; None when the kind is not a kind, or
    when the kind has MAX_PER_KIND patterns that are not retired already. A pattern that was retired and is stated again stays retired: the owner stopped it."""
    if not KIND.fullmatch(kind or ""):
        return None
    ident = pattern_id(kind, proposal, when)
    old = known.get(ident)
    if old is not None:
        return replace(old, refound=old.refound + 1, updated_at=now), False
    if sum(1 for p in known.values() if p.kind == kind and p.status != "retired") >= MAX_PER_KIND:
        return None
    return PatternRecord(pattern_id=ident, kind=kind, basis=basis, proposal=proposal, when=tuple(dict(c) for c in when), source="ai", status="proposed", proposed_at=now, proposed_run=run_id,
                         updated_at=now), True


def replayed(pattern: PatternRecord, seen: int, hits: int, now: str, *, fixture_seen: int = 0, fixture_hits: int = 0, advisor_hits: int = 0) -> PatternRecord:
    """The pattern after code replayed it over the resources of its kind that a run held. `seen` is how many of them had every value that the conditions compare and `hits` how many of those fit: the
    latest replay replaces the earlier counts, so that the same resource is never counted twice. The planted resources that it met are kept from the replay that met the most of them (the
    later one when it met as many): they decide whether it passes the bar, and a run that held none must not take that evidence away. A proposed pattern is now checked on the estate. `advisor_hits` is how
    many of the resources that it fits had an Azure Advisor cost item that a tool showed in the run (cases/replay.py advised): one is an independent confirmation, kept once."""
    better = fixture_seen >= pattern.fixture_seen
    found = replace(pattern, status="shadow" if pattern.status == "proposed" else pattern.status, replayed=max(0, seen), hits=max(0, hits), replays=pattern.replays + 1, last_replay_at=now,
                    fixture_seen=max(0, fixture_seen) if better else pattern.fixture_seen, fixture_hits=max(0, fixture_hits) if better else pattern.fixture_hits, updated_at=now)
    found = confirmed_by(found, "fixture", now) if found.fixture_hits > 0 else found  # a planted resource of its kind that it fits is an independent check: planted waste has a known answer
    return confirmed_by(found, "advisor", now) if advisor_hits > 0 else found  # Azure Advisor listed a resource that it fits: Advisor's list is not an input of the AIs


def attempted(pattern: PatternRecord, now: str) -> PatternRecord:
    """The pattern after a replay that could count no resource for it: its counts stay what they were, and the day of the attempt is kept, so that it does not go first in every run and keep the patterns that can be counted out."""
    return replace(pattern, last_replay_at=now)


def confirmed_by(pattern: PatternRecord, how: str, now: str) -> PatternRecord:
    """The pattern with one more independent confirmation, when it is a kind of confirmation and the pattern has not got it yet."""
    if how not in CONFIRMATIONS or how in pattern.confirmed:
        return pattern
    return replace(pattern, confirmed=pattern.confirmed + (how,), confirmed_at=now, updated_at=now)


def used(pattern: PatternRecord, now: str) -> PatternRecord:
    return replace(pattern, used_at=now)


def applied(pattern: PatternRecord, found: int, now: str) -> PatternRecord:
    """The pattern after a run applied it as code: how many resources it found in that run (the latest run replaces the count of the one before it) and the day, which is also the day that it was last used."""
    return replace(pattern, applied=max(0, found), applied_at=now, used_at=now, updated_at=now)


def activate(pattern: PatternRecord, who: str, now: str) -> PatternRecord | None:
    """The pattern when the owner says that it may run as code, or None when it is active already. A pattern that was stopped may be used again: the owner decides."""
    if pattern.status == "active":
        return None
    return replace(pattern, status="active", flag="", activated_at=now, activated_by=who[:80], retired_at="", retired_by="", updated_at=now)


def stop(pattern: PatternRecord, now: str, by: str = "owner") -> PatternRecord | None:
    """The pattern after the owner stopped it (or it expired), or None when it is stopped already."""
    if pattern.status == "retired":
        return None
    return replace(pattern, status="retired", retired_at=now, retired_by=by if by in ("owner", "expired") else "owner", updated_at=now)


def expired(pattern: PatternRecord, now: str) -> PatternRecord | None:
    """The pattern, stopped, when nobody activated it and it is older than EXPIRE_DAYS since the last time that it was stated again, replayed or changed."""
    if pattern.status not in ("proposed", "shadow"):
        return None
    last = parse(pattern.updated_at or pattern.proposed_at) if (pattern.updated_at or pattern.proposed_at) else None
    return stop(pattern, now, "expired") if last is not None and (parse(now) - last).days >= EXPIRE_DAYS else None


def broad(pattern: PatternRecord) -> bool:
    """Whether the pattern fits every one of at least BROAD_MIN resources that it was checked on: it tells none of them from the others. The page says so in its counts; the owner decides what that is worth (a fleet that
    nothing uses is a finding of its own, and a metric that no resource reports is not), so it keeps no pattern out of use."""
    return pattern.replayed >= BROAD_MIN and pattern.hits >= pattern.replayed


def started(pattern: PatternRecord, now: str) -> PatternRecord | None:
    """The pattern gone in use by itself, or None when it does not go in use by itself (the owner's order of 2026-12-09: a pattern that code kept runs until the owner stops it). It goes in use when code has
    checked it on the estate (`replays`). It does not when it is in use already, when code sent it back to the owner (`flag`), when it was in use before (`activated_at`) or when it is stopped: a pattern
    that the owner stopped stays stopped, and an AI that states it again does not turn it on (`propose`)."""
    if pattern.status not in ("proposed", "shadow") or pattern.flag or pattern.activated_at or pattern.replays < 1:
        return None
    return replace(pattern, status="active", activated_at=now, activated_by=BY_DEFAULT, updated_at=now)


def request_made(pattern: PatternRecord) -> PatternRecord:
    return replace(pattern, requests=pattern.requests + 1)


def answered(pattern: PatternRecord, answer: str, reason: str = "", change: bool = True) -> PatternRecord:
    """The pattern after a person answered a request that it led to: an approval (of a change, or, when `change` is false, of advice that a person called worth acting on: nothing is changed or measured
    for it), or a decline with its reason (`policy` is the person's preference, and counts against nothing)."""
    if answer == "approve":
        return replace(pattern, approved=pattern.approved + 1, changed=pattern.changed + (1 if change else 0))
    if answer == "decline":
        key = reason if reason in DECLINE_REASONS else "none"
        return replace(pattern, declined={**pattern.declined, key: int(pattern.declined.get(key, 0)) + 1})
    return pattern


def measured(pattern: PatternRecord, predicted: float | None, saving: float | None) -> PatternRecord:
    """The pattern after Cost Management showed the saving of a change that it led to, in US dollars a month."""
    return replace(pattern, measured=pattern.measured + 1, predicted_usd_month=round((pattern.predicted_usd_month or 0.0) + (predicted or 0.0), 2),
                   measured_usd_month=round((pattern.measured_usd_month or 0.0) + (saving or 0.0), 2))


def undone(pattern: PatternRecord) -> PatternRecord:
    return replace(pattern, undone=pattern.undone + 1)


def pattern_of(learned: object) -> str:
    """The id of the pattern that the `learned` record of a case names, or empty when it names none or something that is not an id."""
    found = learned.get("pattern") if isinstance(learned, Mapping) else None
    return found if isinstance(found, str) and HASH.fullmatch(found) else ""


def outcomes(pattern: PatternRecord, lessons: Iterable[LessonRecord], now: str) -> PatternRecord:
    """The pattern with what became of the requests that it led to, counted from their lessons: approvals, declines by their reason (`policy` is the owner's preference, and `review` counts it against nothing),
    changes that were undone, and for the changes of which Cost Management showed the saving how many, what was predicted and what was measured. The counts are those of the lessons that stand, so that
    a sweep that counts again counts the same: a lesson that a later answer about the same resource contradicts (`superseded`) is left out. A change whose saving the bill showed is an independent
    confirmation of the pattern (`read-back`). The pattern itself, unchanged, when nothing changed; one that no lesson names keeps its counts."""
    mine = [lesson for lesson in lessons if lesson.pattern == pattern.pattern_id and not lesson.superseded]
    if not mine:
        return pattern
    found = replace(pattern, approved=0, changed=0, declined={}, undone=0, measured=0, predicted_usd_month=None, measured_usd_month=None)
    for lesson in mine:
        found = answered(found, lesson.answer, lesson.reason, change=lesson.family != ADVISE)
        if lesson.measured_usd_month is not None:
            found = measured(found, lesson.predicted_usd_month, lesson.measured_usd_month)
        if lesson.boomerang:
            found = undone(found)
    if any(lesson.result == "verified" and (lesson.measured_usd_month or 0) > 0 for lesson in mine):
        found = confirmed_by(found, "read-back", now)
    return replace(found, updated_at=now) if found != pattern else pattern


def wrong(pattern: PatternRecord) -> int:
    """How many requests that the pattern led to people declined as wrong."""
    return sum(int(pattern.declined.get(reason, 0)) for reason in ("still-needed", "figure-wrong"))


def review(pattern: PatternRecord, now: str) -> PatternRecord | None:
    """An active pattern that has gone wrong goes back to the owner, checked on the estate and no longer run as code, with the reason: its changes were undone FLAG_UNDONE times, people declined FLAG_WRONG of
    its requests as wrong and none was approved, or FLAG_DAYS days after it was activated changes had been approved and none showed a saving. Advice that a person called worth acting on is no change and
    has no saving to show, so it counts for neither side of that last rule (a pattern of flags would otherwise be sent back at 180 days whatever people said). None when it is fine, or is not active."""
    if pattern.status != "active" or pattern.flag:
        return None
    flag = ""
    if pattern.undone >= FLAG_UNDONE:
        flag = "undone"
    elif wrong(pattern) >= FLAG_WRONG and pattern.approved == 0:
        flag = "wrong"
    elif pattern.changed >= 2 and pattern.measured == 0 and pattern.activated_at and (parse(now) - parse(pattern.activated_at)).days >= FLAG_DAYS:
        flag = "no-saving"
    return replace(pattern, status="shadow", flag=flag, updated_at=now) if flag else None


def fixture_recall(pattern: PatternRecord) -> float | None:
    """The share of the planted resources of its kind that the pattern fitted, or None when it met none."""
    return None if pattern.fixture_seen <= 0 else pattern.fixture_hits / pattern.fixture_seen


def passed(pattern: PatternRecord) -> bool | None:
    """Whether the pattern passes the bar for what it met: True or False by BAR_FIXTURE_RECALL, None when it met no planted resource."""
    recall = fixture_recall(pattern)
    return None if recall is None else recall >= BAR_FIXTURE_RECALL


def learned(pattern: PatternRecord) -> bool:
    """Whether a pattern counts as learned: an AI stated it, it is in use (it goes in use by itself, and the owner may stop it) and it did not fail the bar. What the app was given is never learned."""
    return pattern.source == "ai" and pattern.status == "active" and passed(pattern) is not False


def usable(pattern: PatternRecord) -> bool:
    """Whether a run may hand the pattern to the Investigator or replay it: it is checked on the estate or in use, and the conditions that it holds are still valid (a record that was edited is neither)."""
    return pattern.status in ("shadow", "active") and valid(pattern) is not None


def valid(pattern: PatternRecord) -> tuple[dict, ...] | None:
    """The conditions of a stored pattern as `parse_conditions` keeps them, or None when the record holds none that are valid."""
    return parse_conditions(list(pattern.when)) if isinstance(pattern.when, (list, tuple)) else None


def known(pattern: PatternRecord) -> dict:
    """The pattern as the Investigator is given it for a beat: typed values only, in the shape that it states a rule in (`when`), with how many resources of the kind it fitted when code checked it on the
    estate and what confirmed it. It is a lead and never proof, and says nothing of any resource by name."""
    return {"kind": pattern.kind, "basis": pattern.basis, "proposal": pattern.proposal, "when": [dict(c) for c in (valid(pattern) or ())], "state": "in use" if pattern.status == "active" else "checked",
            "fitted": {"of": pattern.replayed, "fit": pattern.hits}, **({"confirmedBy": list(pattern.confirmed)} if pattern.confirmed else {})}


def chosen_for(patterns: Iterable[PatternRecord], kinds: Iterable[str]) -> list[PatternRecord]:
    """The patterns that a beat is given: those of its kinds that are checked on the estate or in use, the ones in use and the ones that more resources fit first, KNOWN_PER_KIND for each kind."""
    wanted, found = list(dict.fromkeys(kinds)), []
    for kind in wanted:
        mine = sorted((p for p in patterns if p.kind == kind and usable(p)), key=lambda p: (p.status != "active", -len(p.confirmed), -p.hits, p.pattern_id))
        found += mine[:KNOWN_PER_KIND]
    return found


def known_for(patterns: Iterable[PatternRecord], kinds: Iterable[str]) -> list[dict]:
    """The patterns of `chosen_for`, as the Investigator is given them (`known`)."""
    return [known(p) for p in chosen_for(patterns, kinds)]


# -- what a run is told of what the runs before it concluded ------------------------------------------------------------------------------------------------

def rates(observations: Iterable[ObservationRecord], since: str) -> dict[str, tuple[int, int]]:
    """For each kind of resource, how many of the resources that investigations assessed since `since` led to something that a person looks at (a request, a question or a held finding), and how many
    were assessed in all. The records of a pattern are left out: they say what a pattern met, not what an investigation concluded."""
    counts: dict[str, list[int]] = {}
    for o in observations:
        if o.source != "i" or o.at < since:
            continue
        line = counts.setdefault(o.kind, [0, 0])
        line[1] += 1
        line[0] += o.fate in FOUND_FATES
    return {kind: (found, assessed) for kind, (found, assessed) in counts.items()}


def worth(cost: float, seen: tuple[int, int] | None) -> float:
    """What a read of a kind is expected to be worth: its cost, times how often the investigations that assessed its resources found something. With no record the rate is the one of a coin (a rate of
    one half), so that kinds that nobody has assessed keep the order of their cost, and a kind with nothing found in many resources comes after the ones with none recorded."""
    found, assessed = seen if seen is not None else (0, 0)
    return cost * (found + 1) / (assessed + 2)


def followup_kinds(follow: Iterable[ObservationRecord]) -> list[str]:
    """The kinds of the resources that have a follow-up, the one with the most first (then in the order of the records)."""
    counts: Counter[str] = Counter(o.kind for o in follow)
    return [kind for kind, _ in sorted(counts.items(), key=lambda item: -item[1])]


def followup_words(follow: Iterable[ObservationRecord]) -> dict[str, tuple[str, ...]]:
    """For each resource that has a follow-up (its short hash, the part of the id of the record before the source), the words of what the second review said was missing."""
    return {o.obs_id.rpartition("-")[0]: o.missing for o in follow if HASH.fullmatch(o.obs_id.rpartition("-")[0])}


# -- what the owner prefers ------------------------------------------------------------------------------------------------------------------------------

def policy_id(scope: str) -> str:
    return hashlib.sha256(scope.encode("utf-8")).hexdigest()[:12]


def policy_for(known: Iterable[PolicyRecord], scope: str, who: str, now: str) -> PolicyRecord:
    """The preference of the owner for a scope (a detector, or a resource type), with one more answer counted. It lowers no pattern and drops no finding: it says what the owner does not do."""
    old = next((p for p in known if p.scope == scope), None)
    return PolicyRecord(policy_id=policy_id(scope), scope=scope, count=(old.count if old else 0) + 1, by=who[:80], at=now)


def scope_of(detector: object, resource_type: object) -> str:
    """The scope that a decline as "it is not our policy" is about: the detector of the case when a detector of the app made it, and the type of the resource when the investigation did (its one detector
    says nothing about what the finding is of). Empty when neither is a word or a type."""
    word = detector.strip().lower() if isinstance(detector, str) else ""
    kind = resource_type.strip().lower() if isinstance(resource_type, str) else ""
    if word and word != INVESTIGATION and WORD.fullmatch(word):
        return word
    return kind if KIND.fullmatch(kind) else ""


# -- what a run concluded --------------------------------------------------------------------------------------------------------------------------------

def observation_id(resource_hash: str, source: str) -> str:
    return f"{resource_hash}-{source}"


def observe(old: ObservationRecord | None, *, resource_hash: str, kind: str, source: str, at: str, run_id: str, basis: str = "", proposal: str = "", confidence: float | None = None, verdict: str = "",
            missing: Iterable[str] = (), fate: str = "none", cost_usd_30d: float | None = None) -> ObservationRecord:
    """What a run concluded about one resource, as the record that replaces the earlier one for the same resource and source, with `times` counted."""
    return ObservationRecord(obs_id=observation_id(resource_hash, source), kind=kind, source=source, at=at, run_id=run_id, basis=basis, proposal=proposal,
                             confidence=None if confidence is None else round(float(confidence), 2), verdict=verdict if verdict in ("agree", "disagree", "unsure") else "",
                             missing=tuple(word for word in dict.fromkeys(missing) if word in MISSING_EVIDENCE), fate=fate if fate in OBSERVATION_FATES else "none",
                             cost_usd_30d=None if cost_usd_30d is None else round(float(cost_usd_30d), 2), times=(old.times + 1) if old else 1, first_at=old.first_at if old and old.first_at else at)


# -- the scoreboard --------------------------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Scoreboard:
    """What the page shows at its top: the numbers that say whether the system learns. All of them are counts of the records, and none is a claim."""

    learned: int = 0  # patterns that count as learned (`learned`)
    in_use: int = 0  # patterns that run as code, learned or not
    waiting: int = 0  # proposed or checked on the estate and not in use: ones that code sent back to the owner and ones that were not checked yet
    stopped: int = 0
    confirmed: int = 0  # patterns with at least one independent confirmation
    given: int = 0  # what the app was given: not learned
    advisor_items: int = 0  # the Advisor items about one resource
    advisor_found: int = 0  # of them, the items whose resource a check of Meternaut's own found as well
    assessed: int = 0  # the resources that investigations concluded something about
    verdicts: tuple[tuple[str, int], ...] = ()  # agree, unsure, disagree, none
    followups: int = 0  # resources whose second review was not sure and said what was missing
    runs: int = 0  # the investigations that the figures below are of
    tokens: int = 0  # their tokens in all
    usd_per_run: float | None = None


def followups(observations: Iterable[ObservationRecord], now: str, days: int = FOLLOWUP_DAYS) -> list[ObservationRecord]:
    """The observations of investigations that say what to read first next time: the second review was not sure and said what was missing, nobody has decided, and the run was not longer ago than `days`. The
    records of a pattern say what it met, never what a second review said, so they are left out as `rates` leaves them out."""
    since = stamp(parse(now) - dt.timedelta(days=days))
    return [o for o in observations if o.source == "i" and o.verdict == "unsure" and o.missing and o.fate in ("person", "held") and o.at >= since]


def scoreboard(patterns: Iterable[PatternRecord], observations: Iterable[ObservationRecord], investigations: Iterable, given: int, advisor: tuple[int, int], now: str) -> Scoreboard:
    """The scoreboard from the records. `investigations` are the records of the latest runs (their tokens give what a run cost, about), `given` how many detectors the app was given and `advisor` the
    items of Azure Advisor about one resource and how many of them a check of Meternaut's own found as well."""
    patterns, observations, runs = list(patterns), list(observations), [r for r in investigations if getattr(r, "tokens", 0) > 0]
    verdicts = Counter(o.verdict or "none" for o in observations if o.source == "i")
    tokens = sum(int(r.tokens) for r in runs)
    return Scoreboard(
        learned=sum(1 for p in patterns if learned(p)), in_use=sum(1 for p in patterns if p.status == "active"), waiting=sum(1 for p in patterns if p.status in ("proposed", "shadow")),
        stopped=sum(1 for p in patterns if p.status == "retired"), confirmed=sum(1 for p in patterns if p.confirmed and p.status != "retired"), given=given, advisor_items=advisor[0],
        advisor_found=advisor[1], assessed=sum(1 for o in observations if o.source == "i"), verdicts=tuple((word, verdicts.get(word, 0)) for word in ("agree", "unsure", "disagree", "none")),
        followups=len(followups(observations, now)), runs=len(runs), tokens=tokens, usd_per_run=round(tokens / len(runs) / 1_000_000 * USD_PER_MILLION_TOKENS, 2) if runs else None)

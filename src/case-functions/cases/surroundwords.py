"""The words of what is around a resource (cases/surroundings.py): the sentences and the rows of a digest, in the words of code.

They are here and not in cases/surroundings.py because that module is part of what the lock of the agents holds (cases/harness.py module_digest: the tool `surroundings` runs it), and a change of a
word on a page is no change of a tool. Nothing here reads anything: it makes sentences from the counts that a read kept, and Azure's own text (a name, a tag, a record) is in none of them.
"""
from __future__ import annotations

from collections import Counter
from typing import Callable, NamedTuple

from .brief import MEASURED_DAYS, plain
from .ownership import NOT_RECORDED, OLDER, RECENT_DAYS, WINDOW_DAYS

WINDOW = 30  # the days of queries that are read
STATES = ("live", "empty", "unmatched", "unlinked", "unknown")  # the states of a private DNS zone
STATE_WORDS = {"live": ("is in use by a record or by queries", "are in use by a record or by queries"), "empty": ("holds no record", "hold no record"),
               "unmatched": ("holds records that match nothing that was read", "hold records that match nothing that was read"), "unlinked": ("is linked to no network", "are linked to no network"),
               "unknown": ("could not be read", "could not be read")}
ROUTES = ("where-defined", "look")
ANY_STATES = ("referenced", "unreferenced", "unknown")  # the states of a resource of any other kind
ANY_WORDS = {"referenced": ("is referred to by another resource", "are referred to by another resource"),
             "unreferenced": ("is referred to by no resource that was read", "are referred to by no resource that was read"), "unknown": ("could not be read", "could not be read")}
IDENTITY_WORDS = {"person": "a person", "application": "an application", "managed-identity": "a managed identity", "unknown": "an identity of another kind", NOT_RECORDED: "not recorded"}


class Saying(NamedTuple):
    """How a kind of research says what it found: the states that a resource can be in (the order of its sentences), the sentences of a digest and the rows of what was read."""

    states: tuple[str, ...]
    lines: Callable[[int, Counter, Counter], list[str]]
    rows: Callable[[dict[str, dict]], list[list[str]]]


def plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _total(members: dict[str, dict], key: str) -> int:
    return sum(member[key] for member in members.values() if isinstance(member.get(key), int) and not isinstance(member.get(key), bool))


def _lines(count: int, states: Counter, routes: Counter) -> list[str]:
    parts = [f"{states[state]} {STATE_WORDS[state][0 if states[state] == 1 else 1]}" for state in STATES if states[state]]
    lines = [f"Of the {count}: {', '.join(parts)}."] if parts else []
    where = routes["where-defined"]
    if routes:  # nothing is said of what names or writes a resource when no resource was read
        lines.append(f"{where} of {count} {'is' if where == 1 else 'are'} named by a policy assignment or written by an application. {count - where} {'is' if count - where == 1 else 'are'} named by none."
                     if where else f"None of the {count} is named by a policy assignment or written by an application.")
    return [plain(line, 240) for line in lines]


def _rows(members: dict[str, dict]) -> list[list[str]]:
    """The rows of what was read: the fact, its value, and where it was read."""
    shown = len(members)
    known = [member for member in members.values() if isinstance(member.get("l"), int)]
    linked = sum(1 for member in known if member["l"] > 0)
    empty = sum(1 for member in members.values() if member.get("k") == 0)
    full = sum(1 for member in members.values() if isinstance(member.get("k"), int) and member["k"] > 0)
    rows = [["Linked to a network", f"{linked} of {len(known)}" + (f". {len(known) - linked} {'is' if len(known) - linked == 1 else 'are'} linked to none." if len(known) > linked else ""), "Azure Resource Graph"],
            ["Record sets", f"{empty} hold none besides the start-of-authority record. {full} hold {_total(members, 'k')} in all.", "Azure Resource Graph"]]
    creators = _total(members, "c")
    if creators:
        rows.append(["Records made by a private endpoint", f"{_total(members, 'g')} of {creators} by an endpoint that exists." + (f" {_total(members, 'o')} by one that is not in what was read." if _total(members, 'o') else ""),
                     "Azure Resource Graph"])
    if _total(members, "a"):
        rows.append(["Records made by none", f"{_total(members, 'h')} of {_total(members, 'a')} point at an address that a network interface or a load balancer holds.", "Azure Resource Graph"])
    assignments = [member for member in members.values() if (member.get("n") or 0) > 0]
    named, above = len(assignments), sum(1 for member in assignments if member.get("m"))
    if named:
        value = f"{named} of {shown}" + (", by an assignment above the subscription" if above == named else f", {above} of them by an assignment above the subscription" if above else "") + "."
        value += f" {_total(members, 'e')} of the assignments {'is' if _total(members, 'e') == 1 else 'are'} not enforced." if _total(members, "e") else ""
    else:
        value = f"None of {shown}."
    rows.append(["Named by a policy assignment", value, "Azure Resource Graph"])
    tally = Counter(member.get("q", "unmeasured") for member in members.values())
    said = [text for text in (f"Counted for {tally['some']}." if tally["some"] else "", f"None counted on at least {MEASURED_DAYS} days for {tally['zero']}." if tally["zero"] else "",
                              f"No data for {tally['unmeasured']}." if tally["unmeasured"] else "") if text]
    rows.append([f"Queries, last {WINDOW} days", " ".join(said), "Azure Monitor"])
    written = sum(1 for member in members.values() if (member.get("w") or 0) > 0)
    rows.append([f"Written by an application, last {WINDOW_DAYS} days", f"{written} of {shown}" if written else "None found", "Activity Log"])
    return [[plain(cell, 240) for cell in row] for row in rows]


def _day_count(n: int) -> str:
    return f"{n} {'day' if n == 1 else 'days'}"


def _age(n: int) -> str:
    return "less than a day" if n == 0 else _day_count(n)


def _when(n: int) -> str:
    return "Today" if n == 0 else f"{_day_count(n)} ago"


def _any_lines(count: int, states: Counter, routes: Counter) -> list[str]:
    """The sentences of a digest of resources of any kind: what refers to them, and whether a policy assignment names them or an application wrote them."""
    if count == 1:
        said = next((state for state in ANY_STATES if states[state]), "unknown")
        lines = [{"referenced": "Another resource refers to it.", "unreferenced": "No resource that was read refers to it.", "unknown": "What refers to it could not be read."}[said]]
        if routes:
            lines.append(f"A policy assignment names it or an application wrote it in the last {WINDOW_DAYS} days." if routes["where-defined"]
                         else f"No policy assignment names it, and no application wrote it in the last {WINDOW_DAYS} days.")
        return [plain(line, 240) for line in lines]
    parts = [f"{states[state]} {ANY_WORDS[state][0 if states[state] == 1 else 1]}" for state in ANY_STATES if states[state]]
    lines = [f"Of the {count}: {', '.join(parts)}."] if parts else []
    where, read = routes["where-defined"], sum(routes.values())
    if read:
        lines.append(f"{where} of {read} {'is' if where == 1 else 'are'} named by a policy assignment or written by an application. {read - where} {'is' if read - where == 1 else 'are'} named by none."
                     if where else f"None of the {read} is named by a policy assignment or written by an application.")
    return [plain(line, 240) for line in lines]


def _any_rows(members: dict[str, dict]) -> list[list[str]]:
    """The rows of what was read of resources of any kind: the fact, its value, and where it was read. A resource that Resource Graph did not return has no fact, and a row counts only those that have one.
    A digest of one resource says each fact of it, and a digest of more says how many."""
    shown = len(members)
    read = [member for member in members.values() if "a" in member]
    if not read:
        return []
    one = len(read) == 1 and shown == 1
    log = "Azure Resource Graph and the Activity Log"
    rows: list[list[str]] = []
    ages = [member["a"] for member in read if isinstance(member["a"], int) and not isinstance(member["a"], bool)]
    older = sum(1 for member in read if member["a"] == OLDER)
    if one:
        age = read[0]["a"]
        value = (_age(age)[:1].upper() + _age(age)[1:]) if isinstance(age, int) else f"More than {WINDOW_DAYS} days." if age == OLDER else "Not recorded."
    else:
        bits = ([f"youngest {_age(min(ages))}, oldest {_age(max(ages))}"] if ages else []) + ([f"{older} more than {WINDOW_DAYS} days"] if older else [])
        bits += [f"{len(read) - len(ages) - older} not recorded"] if len(read) - len(ages) - older else []
        value = "; ".join(bits) + "."
    rows.append(["Age", value, log])
    tally = Counter(member["b"] if member.get("b") in IDENTITY_WORDS else NOT_RECORDED for member in read)
    if one:
        word = IDENTITY_WORDS[next(iter(tally))]
        value = word[:1].upper() + word[1:] + "."
    else:
        value = ", ".join(f"{count} not recorded" if kind == NOT_RECORDED else f"{count} by {IDENTITY_WORDS[kind]}" for kind, count in tally.most_common()) + "."
    rows.append(["Made by", value, log])
    changed = [member["d"] for member in read]
    if one:
        days, by = changed[0], read[0].get("y")
        value = (f"{_when(days)}" + (f", by {IDENTITY_WORDS[by]}" if by in IDENTITY_WORDS and by != NOT_RECORDED else "") + "." if isinstance(days, int)
                 else f"Not in the last {WINDOW_DAYS} days." if days == OLDER else "Not recorded.")
    else:
        recent = sum(1 for days in changed if isinstance(days, int) and days <= RECENT_DAYS)
        quiet = sum(1 for days in changed if days == OLDER)
        value = f"{recent} of {len(read)} in the last {RECENT_DAYS} days." + (f" {quiet} not in the last {WINDOW_DAYS} days." if quiet else "")
    rows.append(["Last written", value, log])
    known = [member for member in read if isinstance(member.get("f"), int)]
    if one:
        if known:
            refs, types = known[0]["f"], known[0].get("u") if isinstance(known[0].get("u"), dict) else {}
            value = "No resource that was read." if not refs else f"{plural(refs, 'resource', 'resources')}" + (f" ({', '.join(f'{count} {kind}' for kind, count in types.items())})" if types else "") + "."
        else:
            value = "Not read."
    elif known:
        referred = sum(1 for member in known if member["f"] > 0)
        value = f"{referred} of {len(known)}. {len(known) - referred} by none that was read." + (f" Not read for {len(read) - len(known)}." if len(read) > len(known) else "")
    else:
        value = "Not read."
    rows.append(["Referred to by", value, "Azure Resource Graph"])
    parts = sum(member["p"] for member in known if isinstance(member.get("p"), int))
    if parts:
        rows.append(["Parts that Resource Graph lists under it" if one else "Parts that Resource Graph lists under them", f"{parts}." if one else f"{parts} in all.", "Azure Resource Graph"])
    assigned = [member for member in members.values() if (member.get("n") or 0) > 0]
    above = sum(1 for member in assigned if member.get("m"))
    if one:
        value = "No." if not assigned else "Yes" + (", by an assignment above the subscription" if above else "") + (", which is not enforced" if _total(members, "e") else "") + "."
    elif assigned:
        value = f"{len(assigned)} of {shown}" + (", by an assignment above the subscription" if above == len(assigned) else f", {above} of them by an assignment above the subscription" if above else "") + "."
        value += f" {_total(members, 'e')} of the assignments {'is' if _total(members, 'e') == 1 else 'are'} not enforced." if _total(members, "e") else ""
    else:
        value = f"None of {shown}."
    rows.append(["Named by a policy assignment", value, "Azure Resource Graph"])
    written = sum(1 for member in members.values() if (member.get("w") or 0) > 0)
    rows.append([f"Written by an application, last {WINDOW_DAYS} days", ("Yes." if written else "None found.") if one else f"{written} of {shown}" if written else "None found", "Activity Log"])
    owned = sum(member.get("o", 0) for member in read)
    rows.append(["Tags that name an owner", ("Yes." if owned else "No.") if one else f"{owned} of {len(read)}", "Azure Resource Graph"])
    managed = sum(member.get("g", 0) for member in read)
    if managed:
        rows.append(["Managed by another resource", "Yes." if one else f"{managed} of {len(read)}", "Azure Resource Graph"])
    return [[plain(cell, 240) for cell in row] for row in rows]


ZONE_SAYS = Saying(STATES, _lines, _rows)
ANY_SAYS = Saying(ANY_STATES, _any_lines, _any_rows)

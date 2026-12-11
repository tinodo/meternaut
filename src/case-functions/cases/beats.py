"""The beats of an investigation (docs/proposals/25-beats.md): the estate is looked at in parts, the dearest first, each part in a short session of the Investigator that starts from
pictures that code has already read. A single long session starves: its model reads everything said so far again at every step, so it costs the square of its steps, and it ends where its
budget ends, whatever is left. Here code chooses the parts from what the kinds of resource cost, reads the picture of the dearest resources of each part and the list prices of the dearest meter of
the dearest one, and tells each part what the parts before it concluded.

Everything is made from the bill, by dollars, and from what the tools showed. No kind of resource, no measurement and no rule of what is waste is written in this file: a kind comes in as a
word that the cost lines gave, and goes out as the same word.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from itertools import zip_longest
from types import SimpleNamespace
from typing import Callable, Collection, Mapping, Sequence

from . import activity, playbook
from .costs import scope_of
from .detectors import Context
from .dossier import PER_HANDLE
from .toolbox import ERRORS, MAX_LISTED, MAX_RESULT_CHARS, METER_PATTERN, TOOLS, result_cap, seen_hash, type_of_id, type_word

FLOOR_PERCENT = 95  # the dearest kinds that together make this share of the cost of the last 30 days have a beat of their own; the cheaper ones are left to the last beat
BEAT_KINDS = 2  # the most kinds of one beat: the dearest one that no beat has, and at most one more of the same service (it was three: the dearest things then had a third of a session)
ACTING_BEATS = 3  # the beats that go first, to the kinds of the resources that stand in a group where a change may be made and that no run of the last days acted on, a turn for each group (`acting`): the cost of a kind alone may never bring a run there
ACTING_KINDS = 2  # the most kinds of such a beat, whatever their services: it is made for the groups, and the kinds of two groups share it
FOLLOWUP_BEATS = playbook.FOLLOWUP_BEATS  # the beats that go next, to the kinds of the resources that a second review was not sure of and said what it was missing
CATCH_ALL_KINDS = 8  # the kinds that the last beat names when it holds what the others did not
SEED_RESOURCES = 5  # the resources whose picture code reads for a beat before the Investigator starts (cases/dossier.py takes five at most)
SEED_HOURLY = 3  # of those, the dearest few have their picture at the grain of the hour, which adds the peak and the 95th percentile of the finer buckets (what a thing must carry decides what it needs); the others, at the day
SEED_CALLS = SEED_RESOURCES + 2 + 2  # the reads that this takes at most: a listing for each kind that is seeded, a picture at the hour and one at the day, and the list prices of the dearest meter of the dearest resource, which are read twice when the product of the meter shows none or only the line of the meter itself
REFERRER_SEEDS = 2  # the dearest seeds whose referrers are read: the use of a resource that others refer to is in them, and a picture of the resource alone does not show it
REFERRER_EACH = 2  # the resources of other types that refer to one seed and whose picture is read, at most
REFERRER_PICTURES = 3  # and of all the seeds of a beat
MIN_SECONDS = 90  # a beat does not start with less time than this (its reads and a step of the model), and not with fewer tokens than MIN_TOKENS
SOFT_SHARE = 0.5  # the share of the seconds of a beat after which its tool calls are refused and the agent is told to write its answer (it was 0.7 for the whole run): the model and its tools have this much, and the rest is for the answer
ANSWER_SECONDS = 60  # what the agent has after that to write its answer: the hard time of a beat is its soft time and this (never more than the seconds of the beat), so that the rounds of an answer always fit
SALVAGE_SECONDS = 25  # a beat that is cut off (its hard time, its tokens, or three rounds that gave no text) is asked once more to write its answer, with no tool, and this long to do it
SALVAGE_MIN_LEFT = 40  # and only when at least this many seconds are left in the time of the beats
SEED_ESTIMATE_SECONDS = 60  # what the reads of a beat are expected to take before any beat has been read; later, what the beats before it took (on average)
SEED_PICTURE_SECONDS = 25  # the time that each picture that code reads for a beat may take (the toolbox's budget of one measurement, 60 seconds, is lowered to this for those two calls): a part that did not finish is `unread` and named, and the Investigator may read it itself
STEP_SECONDS = 30  # nor does it ask the model when less than this is left after the reads that code made for it: one step could not end inside its hard time
OPEN_SECONDS = 480  # the time that one open session has for tool calls, as it had it when the investigation had 600 seconds: the way back (INVESTIGATE_BEATS=1) is the old behaviour
MIN_TOKENS = 60_000  # nor with fewer tokens than this: one step of the model costs 13 to 20 thousand, and a beat that starts with less cannot ask and be answered inside its hard limit (harness.beat_limit)
CARRY_CHARS = 3000  # what a beat is told of the beats before it, at most
CARRY_ITEMS = 6
KNOWN_CHARS = 3000  # what a beat is told of the patterns of its kinds and of the follow-ups, at most: the patterns that do not fit are left out, the last first
ALTERNATIVES_SOURCE = "Azure's public pay-as-you-go list prices for one meter of the dearest resource of this beat, read by code. They are not the prices that this customer pays, and a line of another size or tier is not shown to be equivalent."  # what the alternatives of an input say of themselves
INPUT_CHARS = result_cap("profile") + REFERRER_PICTURES * PER_HANDLE + result_cap("signals") + CARRY_CHARS + KNOWN_CHARS + MAX_RESULT_CHARS + 1000 + len(ALTERNATIVES_SOURCE) + 60  # the first input of a beat: its pictures (and those of what refers to them) and the signals of their resources, what the beats before it concluded, what is known of its kinds and one answer of the tool for alternatives, each at its cap, the source text and the frame of that block (60 is more than it takes), and a little for the rest; when it would be longer the alternatives are left out
BILLING = "billing-only"  # stands in the ranking for the lines of the bill that no resource owns; it has no slash, so it is never a kind
EMPTY = "empty"  # the end of a beat that code did not give to the Investigator, because no resource of its kinds was listed
PRELOAD = "preload"  # the name that the line of the History gives to the read ahead that code makes of the resources of a beat's kinds (Toolbox.preload); it is no tool of the agent
REFUSED_LINES = 8  # the tool calls that a beat asked for after its budget was used up, and that get a line each in the History; the line of the beat counts the others
BUDGET_USED_UP = "budget-used-up"  # what the client answers a call that it does not run (cases/foundry.py)
CALL_ERRORS = ERRORS + (BUDGET_USED_UP,)  # the words that a line of a tool call may give as the reason why a call has no answer: the toolbox's own, and the refusal of a budget


@dataclass(frozen=True)
class Beat:
    """One part of the estate: its kinds of resource, as the cost lines name them, dearest first. `billing` says that the lines of the bill that no resource owns belong to it, and `rest` how
    many more kinds the last beat holds than it names. A beat with no kind and no billing is open: the whole estate, as one session looks at it. `acting` says that its kinds were put first for the
    groups where a change may be made (`plan`), which its seed lists first. `followup` says that its kinds were put next because a second review of an earlier run was not sure of a resource of them and said what
    it was missing."""

    number: int = 1
    kinds: tuple[str, ...] = ()
    billing: bool = False
    rest: int = 0
    of: int = 1
    acting: bool = False
    followup: bool = False

    @property
    def open(self) -> bool:
        return not self.kinds and not self.billing


def spend(contexts: Mapping[str, Context]) -> tuple[dict[str, float], float]:
    """What the Watch read of the cost lines, in US dollars: the cost of each kind of resource, and the cost of the lines that no resource owns. A subscription whose cost was not read in dollars counts for nothing."""
    kinds, _ = activity.costs_by_kind(contexts)
    return kinds, sum(max(0.0, c.costs.get("", 0.0)) for c in contexts.values() if c.costs is not None and c.currency in ("USD", None))


def _service(kind: str) -> str:
    return kind.partition("/")[0]


def acting(contexts: Mapping[str, Context], groups: Collection[tuple[str, str]], looked: frozenset[str] = frozenset()) -> list[str]:
    """The kinds of the resources that stand in the groups where a change may be made and that no run of the last days acted on (`looked`: the hashes that the records of the runs keep of the resources whose
    picture a beat for these groups read), each kind once. `groups` are the places that the owner allows a change in, each as the subscription id and the name of the group in lower case.
    Each group has its turn, so that no group waits behind the dearest kinds of another: the first kind of each group in turn (its dearest unseen resource names it), then the next kind of each that is
    not placed yet, and so on. A group in which no run of the last days acted on any resource takes its turn first, because nothing of it has been seen, and then the groups follow by the cost of their
    dearest unseen resource. Only a resource that the cost lines show to cost something counts, in a subscription whose cost was read in dollars, as in `spend`; a kind comes in as the word that the cost
    lines gave and goes out as the same word. Nothing here says what a kind is or what is worth a look: it is where a change is allowed, and what no run has seen. With no group, or nothing unseen in
    them, there is none."""
    if not groups:
        return []
    found: list[tuple[tuple[str, str], float, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for context in contexts.values():
        if context.costs is None or context.currency not in ("USD", None):
            continue
        for resource_id, amount in context.costs.items():
            where = scope_of(resource_id)
            group = (where.subscription, where.group.lower())
            if where.kind != "resource" or group not in groups:
                continue
            if seen_hash(resource_id.lower()) in looked:
                seen.add(group)
                continue
            kind = type_of_id(resource_id)
            if kind and len(kind) <= activity.MAX_KIND and amount > 0:
                found.append((group, amount, resource_id.lower(), kind))
    kinds_of: dict[tuple[str, str], dict[str, None]] = {}
    dearest: dict[tuple[str, str], float] = {}
    for group, amount, _, kind in sorted(found, key=lambda item: (-item[1], item[2])):
        kinds_of.setdefault(group, {}).setdefault(kind)
        dearest.setdefault(group, amount)
    turns = [iter(kinds_of[group]) for group in sorted(kinds_of, key=lambda group: (group in seen, -dearest[group], group))]
    order: dict[str, None] = {}
    while turns:
        for turn in list(turns):
            for kind in turn:
                if kind not in order:
                    order[kind] = None
                    break
            else:
                turns.remove(turn)
    return list(order)


def _lead(first: Sequence[str], costs: Mapping[str, float], count: int = ACTING_BEATS, taken: Collection[str] = (), unrelated: bool = False) -> list[list[str]]:
    """The beats that go first: the kinds of `first`, in its order, that the cost lines show a cost for and that no earlier beat has (`taken`), `count` at most. A beat takes a kind and at most one more
    of its service, as the other beats do; with `unrelated` it takes the next ACTING_KINDS kinds of the list, whatever their services."""
    kinds = [kind for kind in dict.fromkeys(first) if kind != BILLING and costs.get(kind, 0.0) > 0 and kind not in taken]
    leading: list[list[str]] = []
    while kinds and len(leading) < count:
        group = [kinds.pop(0)]
        if unrelated:
            group += [kinds.pop(0) for _ in range(min(ACTING_KINDS - 1, len(kinds)))]
        else:
            for kind in [k for k in kinds if _service(k) == _service(group[0])][: BEAT_KINDS - 1]:
                group.append(kind)
                kinds.remove(kind)
        leading.append(group)
    return leading


def plan(costs: Mapping[str, float], unowned: float, limit: int, touched: frozenset[str] = frozenset(), first: Sequence[str] = (), follow: Sequence[str] = (),
         found: Mapping[str, tuple[int, int]] | None = None) -> list[Beat]:
    """The beats, at most `limit`, from the dearest kinds down to FLOOR_PERCENT of the cost. A beat opens with the dearest kind that no beat has and takes the dearer-first kinds of the same
    service after it, BEAT_KINDS at most; the lines that no resource owns are ranked like a kind and make a beat of their own. What is left, the kinds below the floor and those that do not
    fit in `limit` beats, is the last beat, which names CATCH_ALL_KINDS of them, the kinds that no run of the last days touched (`touched`) first and then the dearest, so that over the runs every
    kind gets its turn. Nothing is known to cost anything: no beat, and the caller makes one open beat.
    The kinds of `first` (`acting`: the places where a change may be made) have the first beats, ACTING_BEATS at most, ACTING_KINDS kinds each whatever their services, and whatever they cost, so that the
    places where a finding can lead to a change are looked at before the cost of a kind decides; then the kinds of `follow` (the kinds of the resources that a second review was not sure of and said what it was missing), FOLLOWUP_BEATS at most;
    the other kinds follow in their own order, and a kind is in one beat only. A plan that has room for no more than one beat leaves them out, and one that has room for two keeps no follow-up beat.
    The order of the other named kinds is the one of what a read is expected to be worth (`found`: for each kind how many of the resources that earlier investigations assessed led to something that a person
    looks at, and how many were assessed): its cost times how often something was found (playbook.worth). With no record for any kind it is the order of cost, as it always was; which kinds are
    named at all is still decided by cost, by the floor."""
    ranked = sorted([(usd, kind) for kind, usd in costs.items() if usd > 0] + ([(unowned, BILLING)] if unowned > 0 else []), key=lambda entry: (-entry[0], entry[1]))
    total = sum(usd for usd, _ in ranked)
    if limit < 1 or total <= 0:
        return []
    cut, running = len(ranked), 0.0
    for index, (usd, _) in enumerate(ranked):
        if running * 100 >= FLOOR_PERCENT * total:
            cut = index
            break
        running += usd
    order = [kind for _, kind in ranked]
    named, left = order[:cut], order[cut:]
    leading = _lead(first, costs, ACTING_BEATS, unrelated=True) if limit > 1 else []
    following = _lead(follow, costs, FOLLOWUP_BEATS, {kind for group in leading for kind in group}) if limit > 2 else []
    following = following[: max(0, limit - 1 - len(leading))]  # a beat is always left for the rest of the kinds
    taken = {kind for group in leading + following for kind in group}
    named, left = [kind for kind in named if kind not in taken], [kind for kind in left if kind not in taken]
    if found:
        spent = {kind: usd for usd, kind in ranked}
        named = sorted(named, key=lambda kind: (-playbook.worth(spent.get(kind, 0.0), found.get(kind)), kind))
    groups: list[list[str]] = [*leading, *following]
    while named:
        group = [named.pop(0)]
        if group[0] != BILLING:
            for kind in [k for k in named if k != BILLING and _service(k) == _service(group[0])][: BEAT_KINDS - 1]:
                group.append(kind)
                named.remove(kind)
        groups.append(group)
    fits = not left and len(groups) <= limit
    chosen = groups if fits else groups[: limit - 1]
    placed = {kind for group in chosen for kind in group}
    rest = [] if fits else [kind for kind in order if kind not in placed]
    beats = [Beat(number, tuple(k for k in group if k != BILLING), BILLING in group, acting=number <= len(leading), followup=len(leading) < number <= len(leading) + len(following))
             for number, group in enumerate(chosen, 1)]
    if rest:
        kinds = sorted((k for k in rest if k != BILLING), key=touched.__contains__)  # the sort is stable: the untouched first, and the dearest first in each group
        beats.append(Beat(len(beats) + 1, tuple(kinds[:CATCH_ALL_KINDS]), BILLING in rest, max(0, len(kinds) - CATCH_ALL_KINDS)))
    return [replace(beat, of=len(beats)) for beat in beats]


@dataclass
class Seed:
    """What code read for a beat before the Investigator started: how many resources each kind has, the handles of the dearest ones, their pictures (the answers of the tool `profile`: the dearest few at
    the grain of the hour, the others at the day), how many reads gave no answer or no answer in full (a listing that says that it could not read some subscriptions) and the list prices of the dearest
    meter of the dearest resource (the answers of the tool for alternatives that showed prices; a refusal leaves none and is no read that failed)."""

    counts: dict[str, int] = field(default_factory=dict)
    handles: list[str] = field(default_factory=list)
    pictures: list[dict] | None = None
    signals: dict | None = None  # the answer of the tool `signals` for the resources of the pictures: what each was billed for, what its logs hold, how often its alert rule fired and what the metrics of its parent show
    failed: int = 0
    alternatives: list[dict] = field(default_factory=list)
    seen: int = 0  # how many of the resources of the beat's kinds the runs of the last days looked at (Toolbox.seen_in): the input of the beat says so when it is not 0
    referrers: dict[str, list[str]] = field(default_factory=dict)  # the handles of the resources of other types that refer to a seed, whose picture code read as well (`_referrers`), by the handle of the seed


def _said(text: object) -> dict:
    try:
        found = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return {}
    return found if isinstance(found, dict) and found and "error" not in found else {}


def _dearest_meter(found: Seed, handle: str) -> str | None:
    """The handle of the dearest meter of a resource, from its picture: the first cell of the first row of its meters, which come in the order of their cost (cases/dossier.py). None when the picture
    of the resource was not read or shows none."""
    for picture in found.pictures or []:
        for part in picture.get("profiles") if isinstance(picture.get("profiles"), list) else []:
            meters = part.get("meters") if isinstance(part, dict) and part.get("handle") == handle else None
            cols, rows = (meters.get("cols"), meters.get("rows")) if isinstance(meters, dict) else (None, None)
            if isinstance(cols, list) and cols[:1] == ["meter"] and isinstance(rows, list) and rows and isinstance(rows[0], list) and rows[0]:
                return rows[0][0] if isinstance(rows[0][0], str) and re.fullmatch(METER_PATTERN, rows[0][0]) else None
    return None


def _cost(listing: dict, row: list) -> float:
    """What a listing says that a resource costs: its cell of the column `usd30d`, or the value that every row shares (the listing then gives it once, in `same`); -1 when it says nothing."""
    cols, same = listing.get("cols"), listing.get("same")
    at = cols.index("usd30d") if isinstance(cols, list) and "usd30d" in cols else None
    cost = row[at] if at is not None and len(row) > at else same.get("usd30d") if isinstance(same, dict) else None
    return cost if isinstance(cost, (int, float)) and not isinstance(cost, bool) else -1.0


def _prices(call: Callable[[str, dict], str], meter: str) -> dict:
    """The answer of the tool for alternatives for a meter: the lines of its product, which is what the tool shows by default, so that a call of the Investigator for the same lines is answered from what
    this read kept; when the product shows no more than the line of the meter itself, or no price, or the price list could not be read, the answer for every product of its service (a tier can be a product
    of its own), when that shows all of its lines (it would else show its cheapest lines and not the siblings of the meter), and the one that shows more is kept. {} when there is none: a meter that the
    price list does not take is not asked about again."""
    kept: dict = {}
    for within in ("product", "service"):
        text = call("price_alternatives", {"meter": meter, "within": within, "offset": None})
        prices = _said(text)
        rows = prices.get("rows")
        if rows and (within == "product" or (prices.get("next_offset") is None and prices.get("complete") is not False)):
            if len(rows) > 1:
                return prices
            kept = kept or prices
        if _error_of(text) not in (None, "unavailable"):
            break
    return kept


def _referrers(call: Callable[[str, dict], str], found: Seed, allow: Callable[[int], object] | None = None) -> None:
    """Reads the picture of the resources of other types that refer to the first seeds, so that the Investigator judges a resource together with what it carries: the use of a resource that others refer
    to is in them, and a picture of the resource alone does not show it. For each of the first REFERRER_SEEDS seeds whose picture shows a reference to it from another type, one look at what refers to it
    (the tool `neighbors`), and then one picture, by the day, of at most REFERRER_EACH of those for a seed and REFERRER_PICTURES in all, which is added to the pictures; `found.referrers` names them by
    the seed. `allow` is told before each of these reads, so that the calls that a beat has for its session are not spent on them. A read that fails leaves the seeds as they were and counts as a read
    that gave no answer in full."""
    parts = {part["handle"]: part for picture in found.pictures or [] for part in (picture.get("profiles") if isinstance(picture.get("profiles"), list) else []) if isinstance(part, dict) and isinstance(part.get("handle"), str)}
    chosen: dict[str, list[str]] = {}
    taken = set(found.handles)
    for handle in found.handles[:REFERRER_SEEDS]:
        part = parts.get(handle) or {}
        links = part.get("links") if isinstance(part.get("links"), dict) else {}
        side = links.get("referred_by") if isinstance(links.get("referred_by"), dict) else {}
        shown = [row for row in side.get("rows", []) if isinstance(row, list) and len(row) > 1 and row[0] != part.get("type") and row[1] == "refers"] if isinstance(side.get("rows"), list) else []
        if not shown or sum(len(each) for each in chosen.values()) >= REFERRER_PICTURES:
            continue
        if allow is not None:
            allow(1)
        answer = _said(call("neighbors", {"handle": handle, "direction": "referred_by", "offset": None}))
        table = answer.get("referred_by") if isinstance(answer.get("referred_by"), dict) else {}
        cols = table.get("cols") if isinstance(table.get("cols"), list) else []
        if not {"handle", "type", "relation"} <= set(cols) or not isinstance(table.get("rows"), list):
            found.failed += 1
            continue
        at = {name: cols.index(name) for name in ("handle", "type", "relation")}
        rows = [row for row in table["rows"] if isinstance(row, list) and len(row) > max(at.values())]
        names = [row[at["handle"]] for row in rows if row[at["relation"]] == "refers" and row[at["type"]] != part.get("type") and isinstance(row[at["handle"]], str) and row[at["handle"]] not in taken]
        wanted = list(dict.fromkeys(names))[:min(REFERRER_EACH, REFERRER_PICTURES - sum(len(each) for each in chosen.values()))]
        if wanted:
            chosen[handle] = wanted
            taken.update(wanted)
    handles = [name for each in chosen.values() for name in each]
    if not handles:
        return
    if allow is not None:
        allow(1)
    picture = _said(call("profile", {"handles": handles, "days": None, "grain": "day"}))
    if picture:
        found.pictures = [*(found.pictures or []), picture]
        found.referrers = chosen
    else:
        found.failed += 1


def seed(call: Callable[[str, dict], str], beat: Beat, warm: Callable[[Sequence[str]], object] | None = None, prefer: Callable[[str], bool] | None = None,
         allow: Callable[[int], object] | None = None) -> Seed:
    """Reads, with the tools that the Investigator has and through the same toolbox, the dearest resources of the beat's kinds that no run of the last days looked at (the dearest when all were looked at:
    cases/investigate.py asks the toolbox for that order for these reads, and for no other), one of each kind first, then the next of each, SEED_RESOURCES in all,
    and their pictures: the first SEED_HOURLY at the grain of the hour and the others at the day, so that two calls of `profile` with handles that the Investigator could pass itself. Then, for the
    dearest resource of the beat (the one that costs most of the first resources that the listings of its kinds give; the first kind when they cost the same or the listings give no
    cost), the list prices of the dearest meter of its picture (`price_alternatives`, see `_prices`): what a change to another size or tier of it would cost. It costs no model tokens, and what it shows is
    registered as evidence like any answer of a tool.
    A beat that was put first for the places where a change may be made (`Beat.acting`) lists a whole answer of each kind, MAX_LISTED resources, and `prefer` says of a handle whether its resource
    stands in such a place: those come first, each group in the order of the listing, so that the resources that the owner allows a change in are the ones whose pictures are read, wherever they
    stand in the order of the kind.
    A refusal of the prices (a meter that the price list does not take, a list that could not be read, no price) leaves `alternatives` empty and is no read that failed: the Investigator may ask for them
    itself. `warm` reads the resources of the kinds at the same time first (the toolbox's `preload`), so that the listings find them in its caches; a read ahead that fails leaves the listings to make
    their own."""
    found, lists, firsts = Seed(), [], []
    listed = MAX_LISTED if (beat.acting or beat.followup) and prefer is not None else SEED_RESOURCES
    if warm is not None and len(beat.kinds) > 1:
        try:
            warm(beat.kinds[:SEED_RESOURCES])
        except Exception:  # noqa: BLE001 (nothing is lost by a read ahead that did not work: the listings read for themselves)
            pass
    for kind in beat.kinds[:SEED_RESOURCES]:
        listing = _said(call("list_resources", {"type": kind, "order_by": "cost", "limit": listed, "offset": None}))
        if not listing:
            found.failed += 1
            continue
        if listing.get("unavailable") or listing.get("not_read"):
            found.failed += 1  # some subscriptions were not read: what it lists is not all that there is, and the beat must not be called empty for it
        total = listing.get("total")
        if isinstance(total, int) and not isinstance(total, bool) and total >= 0:
            found.counts[kind] = total
        rows = [row for row in listing.get("rows", []) if isinstance(row, list) and row and isinstance(row[0], str)] if isinstance(listing.get("rows"), list) else []
        if listed > SEED_RESOURCES:
            rows = [row for row in rows if prefer(row[0])] + [row for row in rows if not prefer(row[0])]  # type: ignore[misc]
        lists.append([row[0] for row in rows])
        if rows:
            firsts.append((_cost(listing, rows[0]), rows[0][0]))
    found.handles = [handle for rank in zip_longest(*lists) for handle in rank if handle][:SEED_RESOURCES]
    for grain, handles in (("hour", found.handles[:SEED_HOURLY]), ("day", found.handles[SEED_HOURLY:])):
        if not handles:
            continue
        picture = _said(call("profile", {"handles": handles, "days": None, "grain": grain}))
        if picture:
            found.pictures = [*(found.pictures or []), picture]
        else:
            found.failed += 1
    _referrers(call, found, allow)
    meter = _dearest_meter(found, max(firsts, key=lambda first: first[0])[1]) if firsts else None  # max keeps the first of equals: the first kind
    prices = _prices(call, meter) if meter else {}
    if prices.get("rows"):
        found.alternatives.append(prices)
    return found


def empty(beat: Beat, seeded: Seed | None) -> bool:
    """Whether a beat has nothing for the Investigator to look at: it names kinds and no lines of the bill that no resource owns, code listed every one of them (a seed lists SEED_RESOURCES at most, and a
    beat may hold kinds that it does not name) and no listing gave a handle or a count above 0, and every read gave its whole answer. A listing that gave no answer, or could not read every subscription,
    shows no resource that may be there: that beat is not empty, and the Investigator may list again."""
    return (seeded is not None and bool(beat.kinds) and not beat.billing and not beat.rest and len(beat.kinds) <= SEED_RESOURCES and not seeded.handles
            and not any(seeded.counts.values()) and not seeded.failed)


@dataclass
class Result:
    """What one beat came to: its numbers and how it ended (a word of models.INVESTIGATION_ENDS), the pictures that code read for it, how many of its kinds its tools touched, what the
    Investigator said that it examined (cleaned) and a typed line for each finding that it wrote: the basis, the proposal and the handles that the tools showed."""

    beat: Beat
    calls: int = 0
    max_calls: int = 0
    tokens: int = 0
    seconds: int = 0
    end: str = "failed"
    seeded: int = 0
    looked: int = 0
    found: int = 0
    note: str = ""
    salvaged: bool = False
    examined: list[str] = field(default_factory=list)
    lines: list[dict] = field(default_factory=list)
    context: tuple[str, ...] = ()  # the handles of the resources that code pictured with a seed because they refer to it: read for context, and no resource that this beat was for


def times(allowed: float) -> tuple[float, float]:
    """The soft time and the hard time of a beat that has `allowed` seconds for the model and its tool calls, on top of the reads that code made for it: its tool calls are refused after SOFT_SHARE of
    them, and it has ANSWER_SECONDS more to write its answer, never more than `allowed` in all. The seconds of the beat are the setting, whatever the reads took."""
    soft = SOFT_SHARE * allowed
    return soft, min(soft + ANSWER_SECONDS, allowed)


def looked(toolbox: object, beat: Beat, start: int) -> int:
    """How many of the beat's kinds the tools touched in the calls of the log from `start` on."""
    part = SimpleNamespace(handles=getattr(toolbox, "handles", {}), log=list(getattr(toolbox, "log", []))[start:])
    return len(activity.touched(part, set(beat.kinds)))


def pictured(toolbox: object, start: int, skip: Collection[str] = ()) -> frozenset[str]:
    """The hashes (toolbox.seen_hash) of the resources of which a call of `profile` in the log from `start` on read some of the picture, as `Toolbox.looked_at` says it for the whole log, except the
    handles in `skip` (the resources that code pictured with a seed because they refer to it: they are context, and no resource that the beat was for). What the record of the investigation keeps
    of the beats that went first for the places where a change may be made (`acted`)."""
    shown = getattr(toolbox, "handles", {})
    return frozenset(seen_hash(shown[handle].resource_id.lower()) for call in list(getattr(toolbox, "log", []))[start:] if call.get("name") == "profile" for handle in call.get("read", ())
                     if handle in shown and handle not in skip)


def carry(results: Sequence[Result]) -> list[dict]:
    """What a beat is told of the beats before it, as typed lines that fit in CARRY_CHARS: for each, its kinds and, when it gave an answer, the basis, the proposal and the handles of its findings and what
    it said that it examined; when it gave none, only that it did not conclude. The oldest phrases go first when it is too long."""
    lines = [{"beat": r.beat.number, "kinds": list(r.beat.kinds), **({"billingOnly": True} if r.beat.billing else {}),
              **({"findings": r.lines[:CARRY_ITEMS], "examined": r.examined[:CARRY_ITEMS]} if r.end not in ("failed", EMPTY) else {"concluded": False})} for r in results]
    while len(json.dumps(lines, separators=(",", ":"))) > CARRY_CHARS:
        for key in ("examined", "findings"):
            line = next((line for line in lines if line.get(key)), None)
            if line is not None:
                line[key] = line[key][:-1]
                break
        else:
            break
    return lines


def beat_input(beat: Beat, calls: int, seeded: Seed | None, earlier: Sequence[dict], known: Mapping[str, object] | None = None) -> str:
    """What the Investigator is given for a beat: the budget of tool calls, the beat (its number, how many there are, its kinds), how many resources each kind has, the pictures that code read, what the beats
    before it concluded, what is known of its kinds (`known`: the patterns that earlier runs stated and code checked, and the follow-ups, which code chose; both as typed values) and, after all of that, the list
    prices that code read for the dearest meter of the dearest resource (`alternatives`: the answers of the tool for alternatives, whose price handles a change may cite, and what they say of their own source).
    When that is longer than INPUT_CHARS the alternatives are left out. An open beat is given the budget alone, as one session always was."""
    where: dict = {"number": beat.number, "of": beat.of, "focus": list(beat.kinds)}
    if beat.billing:
        where["billingOnly"] = True
    if beat.rest:
        where["moreKinds"] = beat.rest
    body: dict = {"budget": {"toolCalls": calls}}
    if not beat.open:
        body["beat"] = where
    if seeded is not None and seeded.counts:
        body["counts"] = seeded.counts
    if seeded is not None and seeded.seen:
        body["lookedAt"] = {"days": activity.LOOKED_DAYS, "resources": seeded.seen}
    if seeded is not None and seeded.pictures:
        body["pictures"] = seeded.pictures
    if seeded is not None and seeded.referrers:
        body["referrersOf"] = seeded.referrers  # the pictures of these resources are there to be read with the seed that they refer to: what a resource carries shows how much it is used
    if seeded is not None and seeded.signals:
        body["signals"] = seeded.signals
    if earlier:
        body["earlier"] = list(earlier)
    for key, entries in (known or {}).items():
        kept = list(entries) if isinstance(entries, (list, tuple)) else []
        while kept and len(json.dumps(kept, sort_keys=True, separators=(",", ":"))) > KNOWN_CHARS // 2:
            kept.pop()  # the last are the weakest: patterns come in the order of how much confirms them
        if kept:
            body[key] = kept
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))[:-1]
    if seeded is not None and seeded.alternatives:
        longer = text + ',"alternatives":' + json.dumps({"answers": seeded.alternatives, "source": ALTERNATIVES_SOURCE}, sort_keys=True, separators=(",", ":")) + "}"
        if len(longer) <= INPUT_CHARS:
            return longer
    return text + "}"


def _error_of(text: object) -> str | None:
    """None when a tool answered, else the word of the toolbox that says why not; a word that is not on its list is `other`, and an answer that is no JSON object is `failed`."""
    try:
        answer = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        return "failed"
    if "error" not in answer:
        return None
    return answer["error"] if answer["error"] in CALL_ERRORS else "other"


def call_fields(name: object, arguments: object, text: object, seconds: float, *, refused: bool = False) -> dict:
    """The fields of the History line of one tool call (`investigation.call`): words and numbers that code checks, and no text of the estate or of the agent. The tool (a name that the toolbox has, else
    `unknown`), the resource type (`resourceType`, as the lines of the cases call it: not `type`, which is the kind of the line) when the arguments hold one that has the shape of a platform type
    and never any other text of them, how many handles and metrics it asked about, whether it worked and, when it did not, the word of the toolbox that says why, the size of the answer and the
    seconds that it took. A call that was refused for a budget ran nothing: it says so and has no answer and no time."""
    asked = arguments if isinstance(arguments, dict) else {}
    handles, metrics, kind = asked.get("handles"), asked.get("metrics"), asked.get("type")
    count = len(handles) if isinstance(handles, list) else 1 if isinstance(asked.get("handle"), str) else 0
    measured = len(metrics) if isinstance(metrics, list) else 1 if isinstance(asked.get("metric"), str) else 0
    word = type_word(kind.lower()) if isinstance(kind, str) else None
    error = BUDGET_USED_UP if refused else _error_of(text)
    return {"tool": name if isinstance(name, str) and name in TOOLS else "unknown", **({"resourceType": word} if word else {}), "handles": min(count, 999), **({"metrics": min(measured, 99)} if measured else {}),
            "ok": error is None, **({"error": error} if error else {}), "chars": 0 if refused or not isinstance(text, str) else len(text), "seconds": 0.0 if refused else round(max(0.0, float(seconds)), 1)}

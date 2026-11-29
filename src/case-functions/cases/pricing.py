"""What a finding's change would save, worked out by code from the bill and from nothing that an AI wrote as an amount (rules 26 (d) and 30).

The Investigator states a change in typed form (the key `change` of a finding): an action and, for each resource that it covers, the meters that the change would shrink (the handles that
cost_meters gave for that resource, cases/meters.py) and what remains of them. A saving is a figure a month about what is to come, so the base is what those meters cost a month NOW, from their daily
cost at two rates (cases/meters.py `rates`): the last 7 closed days, and the mean since the first day that has a cost (or over a month, for a meter that is older than the window). The low end of the
saving rests on the lower rate and the high end on the higher one, times the share that goes away, never above what the resource costs a month on the same rates. How much remains is one of a few
forms that code can check against what the tools showed in the same run:

  none           everything that the meters bill goes away: a figure that follows from the bill alone (Expected)
  quantity       how much of one billed meter is used goes from the quantity that the meter shows to a quantity that the AI proposes, in the meter's own unit (Scenario)
  ratio          a count or a size goes from a number that a tool returned for the resource to a number that the AI proposes (Scenario)
  share_of_days  the resource is needed on some days of every so many, which the AI states (Scenario)
  assumed        a share that the AI assumes, as a low and a high, always said to be the AI's own (Scenario)
  alternative    a switch of one billed meter to a price of the same service that the tool for alternatives showed for it, in the same unit: what remains is the alternative's list price over what the bill
                 pays for a unit now, with the rate that the bill pays against list carried over and, for the other end of a range, at list prices alone (Scenario). The digest keeps the plain name of
                 each end (`now`, `to`) and, when the list prices came from a copy of the price book that is at least a day old, how many days old it is (`listAge`: the sentence of the figure says it), and
                 a switch whose alternative cannot be named in plain words is not priced

In a switch the form `none` says that the new price has no counterpart for those charges. Nothing in the bill checks that, so it is read as the form `assumed` with nothing remaining (Scenario, and
never Expected). Under `reduce`, `schedule` and `commit` it is still no form, and under `remove` it keeps its old meaning: everything goes away, which the bill alone says (Expected). A switch that has some
of its charges on a price of the list and the others gone has the form `mixed`: its digest says how many bill lines rest on a price of the list (`switched`) and how many the AI says go away in full
(`gone`), and the words of the figure of one resource say so.

A charge of a switch whose new price costs more than the charge now (a share of 1 or more like for like) is counted against the saving, not left out: what it adds a month is taken off the saving of the other
charges of the same resource, at the higher rate and the larger share for the low end and at the lower rate and the smaller share for the high end. The digest says how many such charges there are
(`dearer`), what they add (`moreUsd`) and, when there is one, the name that the bill gives it (`dearName`), and the words of the figure say so. A figure is kept only when its low end, to the cent, is above
nothing once they are taken off. Without one the reason is `dearer` when even the high end is not above nothing and every charge that the way names was priced, so that its charges cost as much as now or more
at best is a fact; it is `unsure` when the high end is above nothing and the low end is not (the saving may be nothing or less), and when a share is at the cap (`DEAREST`), for the extra cost then has no
upper bound. A charge that could not be priced is not one that costs more, and then the reason is its own, which a resource whose charges fail for several gives as the first of WHY, whatever the order of
its effects. A new line that is below the old list price like for like and not below what the bill pays is `unsure` too: the bill pays less than list, and nothing says that the new line gets the same rate.

A ratio on a property is right only when the meter follows that property, which code cannot know: a meter that bills the units above those that are included is not halved when the units are. The
quantity of a meter is what the bill measures, so it is checked against the meter itself. The quantity of an alternative is the same quantity at the same monthly rate as the cost that it replaces, so the
share that remains is one number for every rate: the price of the alternative per unit over the list price of the meter's own line, like for like (the rate that the bill pays against list is carried over),
and over what the bill paid per unit over the window for the other end of the range (list prices alone); a share of 1 or more like for like is a charge that costs more, and a meter whose own list price the tool did not find is not priced. The price must be
one that the tool showed in this run for that meter, or for a meter of the same resource that has its service, product and unit (the list of a product in a unit is theirs too: the toolbox registers it
for each of them, cases/toolbox.py), in its unit, one price for the whole quantity, and above nothing.

A meter that no tool showed, that belongs to another resource or to a whole type, or that gives no rate (a read of under 7 days, or fewer than 3 days of cost) is not counted; a bill line is counted
once in a finding; what could not be checked is said, and no figure is made of it. The point that a case keeps is the low end. The digest is numbers and closed words, which the brief reads again.
A change may also state `set` and `others` (the settings to lower, the other ways to save); this module reads them as they were stated, and cases/proposals.py checks them and prices each other way with `price`.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass, field
from typing import Callable, Collection, Iterable, Mapping, NamedTuple, Sequence

from .costs import money
from .meters import FEWEST, MONTH, WEEK, Meter, Rates, rates, shape
from .roles import MAX_CITED_NAME, clean_text

KEY = "change"  # the key of the facts of a case
LIST_AGE = "listAge"  # the key of a digest that says how many days old the copy of the price book was that the list prices of a switch came from (only a copy of at least a day)
MAX_LIST_AGE = 366  # the days of a copy that a digest may say: a number above it is not an age that the app keeps (a copy is shown for 45 days at most)
ACTIONS = ("remove", "reduce", "switch", "schedule", "commit", "none")
FORMS = ("none", "quantity", "ratio", "share_of_days", "assumed", "alternative")
ALLOWED = {"remove": ("none",), "reduce": ("quantity", "ratio", "assumed"), "schedule": ("share_of_days", "quantity", "assumed"), "switch": ("alternative", "assumed", "none"), "commit": ("assumed",)}
SHOWN = ("none", "quantity", "ratio", "share_of_days", "assumed", "alternative", "mixed")  # the forms that a digest may have: mixed is a sum of resources whose rules differ
MAX_EFFECTS, MAX_METERS, MAX_HOW = 60, 40, 300
UNEVEN = 1.0  # a meter whose daily cost spreads by more than its mean is uneven: a rate worked out from it is a rough guide (a statistic about the bill, not a rule about what is waste)
MATERIAL = 0.1  # an uneven meter makes a figure rough only when it carries at least this share of what the figure rests on
ALIKE = 0.05  # two rates that differ by no more than this share of the larger are the same one
DIFFER = 0.25  # two rates that differ by more than this share of the larger are far apart: the figure is then a Scenario whatever its form, because the bill alone does not say what it will be
DEAREST = 1e6  # the most that a share of a switch can be: a price a million times what the bill pays is a mistake of a price or a quantity. A share at the cap says only that the extra cost is at least that much, so it has no upper bound, and the way has no figure (`unsure`, or `dearer` when even the high end saves nothing)
EXPECTED, SCENARIO = "Expected", "Scenario"
METER = re.compile(r"m[0-9]{1,4}")
NAME = re.compile(rf"[A-Za-z][A-Za-z0-9 ._/-]{{0,{MAX_CITED_NAME - 1}}}")  # the name of a property or a measurement as a tool returned it: a plain word, which a sentence may hold
UNIT = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._/,-]{0,23}")  # the unit of a meter as Cost Management words it ("1 Hour", "100 GB/Month"): plain characters, which a sentence may hold
PLAIN = re.compile(r"[A-Za-z0-9]+(?: [A-Za-z0-9]+){0,5}")  # a word of an alternative that the Skeptic is shown, beside the check of the tools: letters, digits and single spaces, at most 6 words and 40 characters
WORDS_FOR_A_PERSON = ("read", "charge")  # what a quantity says to a person (the days that the meter was read and the name of the charge) and the second AI is not shown
WHY = {
    "none": "No saving was worked out, because the AI did not say which charges on the bill the change would shrink.",
    "lines": f"No saving was worked out. The charges that the AI named were not found for this resource, or they have less than {FEWEST} days of cost to work from.",
    "remains": "No saving was worked out, because the AI did not say what would remain of those charges in a form that Meternaut can check.",
    "range": "No saving was worked out, because the number that the AI proposes is outside the range that Microsoft's reference page gives for the setting.",
    "currency": "No saving was worked out, because the cost is not in US dollars.",
    "credit": "No saving was worked out, because what the resource gets back on its bill is as much as the charges that the AI named cost.",
    "alternative": "No saving was worked out. Meternaut did not find the alternative that the AI named as a price for this charge in this run, or its price changes with the quantity, or Meternaut cannot name it in plain words.",
    "units": "No saving was worked out, because the units differ, so the alternative cannot be priced against this charge.",
    "listed": "No saving was worked out, because Meternaut does not know the list price of the current meter, so it cannot compare the alternative with it like for like.",
    "unsure": "No saving was worked out, because the bill and the price list do not show whether the new prices save: at best they save, and at worst they cost as much as the charges do now, or more.",
    "dearer": "No saving was worked out, because after the switch the charges that the AI named would cost as much as they do now, or more, even at best.",
    "quantity": "No saving was worked out, because this charge has no cost per unit to price the alternative by.",
    "nothing": f"No saving was worked out, because the charges that the AI named cost nothing in the last {WEEK} days.",
}
REASONS = {word: place for place, word in enumerate(WHY)}  # the order of WHY is the order of the reasons: a resource whose effects fail for several says the first, whatever the order of the effects. `nothing` is last, for it is also what an effect says whose bill line an earlier one counted


@dataclass(frozen=True)
class Effect:
    handle: str
    meters: tuple[str, ...]
    remains: dict


@dataclass(frozen=True)
class Change:
    action: str
    effects: tuple[Effect, ...]
    how: str  # the AI's words for a person, cleaned: never an input of a model
    settings: tuple = ()  # what the AI stated in `set` and `others`, as it stated it: cases/proposals.py checks every entry against the tools and drops the ones that fail
    others: tuple = ()


class Row(NamedTuple):
    """The figure of one resource: US dollars a month (low and high), what the meters that it rests on cost a month at the higher of their rates (`bill`), at the rate of the last 7 days (`week`) and at
    the mean since their first day (`since`, None when no read can say it), and at a typical day (`steady`, only when that is the lowest of the rates), how many there are and what remains of them, how
    many days ago the youngest that began inside the window began (`life`) and how many are uneven."""

    handle: str
    low: float
    high: float
    bill: float
    lines: int
    form: str
    said: dict
    away: tuple[float, float] | None  # the smallest and the largest share that goes away, when one rule says it
    skipped: int
    meters: tuple[str, ...]
    week: float
    since: float | None
    life: int | None
    uneven: int
    steady: float | None
    alts: tuple = ()  # for a switch, what the Skeptic is shown of the alternative: the meter, the words of the price, its list price, the rate that the bill pays against list and the shares that remain
    after: float | None = None  # for a switch, what the same use costs a month on the alternative at the rate of `low`: the lowest rate of each meter times the larger share that remains
    gone: int | None = None  # for a mix, how many of its bill lines the AI says go away in full (the form assumed, with nothing remaining): the words of the figure say it
    more: float | None = None  # for a switch, what the charges that cost more on their new price add a month, at the higher rate and the larger share: the figure is net of it
    dearer: int | None = None  # how many charges cost more on their new price
    dear_name: str | None = None  # the name that the bill gives the charge, when one costs more and the name is plain
    guessed: bool = False  # something in the figure rests on a share that only the AI states (a part of the form assumed, `none` in a switch included): an other way with it is an estimate

    @property
    def level(self) -> str:
        return EXPECTED if self.form == "none" and _firm(self.digest()) else SCENARIO

    @property
    def base(self) -> float:
        return min(self.week, self.week if self.since is None else self.since, self.week if self.steady is None else self.steady)

    def digest(self, advisor: float | None = None) -> dict:
        out: dict = {"lowUsd": self.low, "highUsd": self.high, "billUsd": self.bill, "weekUsd": self.week, "lines": self.lines, "resources": 1, "form": self.form, **self.said}
        if self.away is not None and self.form == "assumed":
            out["away"] = list(self.away)
        for key, value in (("sinceUsd", self.since), ("steadyUsd", self.steady), ("life", self.life), ("uneven", self.uneven or None), ("skipped", self.skipped or None),
                           ("switched", (len(self.alts) or None) if self.form == "mixed" else None), ("gone", self.gone), ("afterUsd", self.after), ("moreUsd", self.more), ("dearer", self.dearer),
                           ("dearName", self.dear_name), ("advisorUsd", advisor)):
            if value is not None:
                out[key] = value
        return out


@dataclass
class Priced:
    """What code made of a change: a row for each resource that has a figure, and the word of WHY for each that has none."""

    action: str
    rows: dict[str, Row] = field(default_factory=dict)
    why: dict[str, str] = field(default_factory=dict)


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def _whole(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _days(value: object) -> int:
    """The age of a list in whole days, from a register of the toolbox or from a digest: a whole number from 1 up to MAX_LIST_AGE, else 0, which says nothing."""
    days = _whole(value)
    return days if days is not None and 1 <= days <= MAX_LIST_AGE else 0


def _listed(value: object) -> tuple:
    """The entries of a list that the answer states, as stated, at most MAX_EFFECTS: what is wrong with them is for cases/proposals.py to say."""
    return tuple(value[:MAX_EFFECTS]) if isinstance(value, list) else ()


def parse(raw: object) -> Change | None:
    """The change that an answer states, read strictly. None when the answer states none; a block that cannot be read is a change of the action none, which the finding says."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        return Change("none", (), "")
    action = raw.get("action").strip().lower() if isinstance(raw.get("action"), str) else ""
    items = raw.get("effects") if action in ACTIONS and action != "none" and isinstance(raw.get("effects"), list) else []
    effects = []
    for item in items[:MAX_EFFECTS]:
        if isinstance(item, dict) and isinstance(item.get("handle"), str):
            named = item.get("meters") if isinstance(item.get("meters"), list) else []
            effects.append(Effect(item["handle"], tuple(dict.fromkeys(m for m in named[:MAX_METERS] if isinstance(m, str))), item["remains"] if isinstance(item.get("remains"), dict) else {}))
    return Change(action if action in ACTIONS else "none", tuple(effects), clean_text(raw.get("how"), MAX_HOW), _listed(raw.get("set")), _listed(raw.get("others")))


def _cited(block: Mapping, name: object, said: float) -> bool:
    """Whether a number is one that the tools returned for the resource under this name: a property, or the total, the highest value, the average or any recorded total of a measurement."""
    if not isinstance(name, str):
        return False
    properties, measured = block.get("properties"), block.get("metrics")
    found = [properties.get(name)] if isinstance(properties, Mapping) else []
    aggregate = measured.get(name) if isinstance(measured, Mapping) else None
    if isinstance(aggregate, Mapping):
        totals = aggregate.get("totals")
        found += [aggregate.get(key) for key in ("total", "max", "average")] + (list(totals) if isinstance(totals, (list, tuple)) else [])
    return any(number is not None and math.isclose(said, number, rel_tol=1e-6, abs_tol=0.0) for number in map(_number, found))


def bounds_of(block: object, name: object) -> dict[str, int]:
    """The documented range that the tools showed for a property of a resource (the `limits` of its evidence block, from the reference page of its type: cases/ranges.py), as {"lowest": N, "highest": M}:
    a bound that is no whole number, and one that the page does not give, is left out."""
    limits = block.get("limits") if isinstance(block, Mapping) else None
    found = limits.get(name) if isinstance(limits, Mapping) else None
    return {side: bound for side in ("lowest", "highest") if isinstance(found, Mapping) and (bound := _whole(found.get(side))) is not None}


def outside(block: object, name: object, number: float) -> tuple[str, int] | None:
    """The side of the documented range that a number lies beyond, and that bound: ("lowest", N) or ("highest", M). None when the number is inside the range, and when the tools showed none for the
    property."""
    found = bounds_of(block, name)
    if "lowest" in found and number < found["lowest"]:
        return "lowest", found["lowest"]
    return ("highest", found["highest"]) if "highest" in found and number > found["highest"] else None


def _remains(said: Mapping, action: str, block: Mapping) -> tuple[str, float, float, dict] | str:
    """(the form, the smallest and the largest share that remains, the numbers that the AI stated) or the word of WHY."""
    form = said.get("form")
    if form not in FORMS or form not in ALLOWED.get(action, ()):
        return "remains"
    if form == "none":
        return "assumed" if action == "switch" else form, 0.0, 0.0, {}  # in a switch it says that the new price has no counterpart: nothing in the bill checks that, so it is a share that the AI assumes
    if form == "alternative":
        offer = said.get("price")
        return (form, 0.0, 0.0, {"offer": offer}) if isinstance(offer, str) else "alternative"
    if form == "quantity":
        start, target = _number(said.get("from")), _number(said.get("to"))
        return (form, target / start, target / start, {"from": start, "to": target}) if start is not None and target is not None and 0 <= target < start else "remains"
    if form == "ratio":
        start, target, name = _number(said.get("from")), _number(said.get("to")), said.get("on")
        if start is None or target is None or not 0 <= target < start or not _cited(block, name, start) or not NAME.fullmatch(str(name)):
            return "remains"
        if outside(block, name, target) is not None:
            return "range"
        return form, target / start, target / start, {"from": start, "to": target, "on": name, **bounds_of(block, name)}
    if form == "share_of_days":
        days, span = _whole(said.get("days")), _whole(said.get("of"))
        if days is None or span is None or not 1 <= days < span <= 31:
            return "remains"
        return form, days / span, days / span, {"days": days, "span": span}
    low, high = _number(said.get("low")), _number(said.get("high"))
    return (form, low, high, {}) if low is not None and high is not None and 0 <= low <= high <= 1 else "remains"


class Part(NamedTuple):
    """One effect of a resource: what remains (the form, the smallest and the largest share, the numbers that the AI stated), what its meters cost a month at the rate of the last 7 days (`week`), at the
    mean since their first day (`since`, None when no read can say it) and at a typical day (`steady`, the week for a meter with too few days to have one), the meters that count, how many were not
    counted, how many days ago the youngest that began inside the window began (`life`) and how many are uneven."""

    form: str
    least: float
    most: float
    said: dict
    week: float
    since: float | None
    steady: float
    names: tuple[str, ...]
    skipped: int
    life: int | None
    uneven: int
    alts: tuple = ()

    @property
    def low(self) -> float:
        return min(self.week, self.week if self.since is None else self.since, self.steady)

    @property
    def high(self) -> float:
        return self.week if self.since is None else max(self.week, self.since)


class Market(NamedTuple):
    """What the run showed of the price list (the registers `prices`, `retail`, `offers` and `ages` of cases/toolbox.py): the lines by price handle, the list price of the line of each meter, the price
    handles that were shown for each meter (or for a meter of its resource that shares its list), and how many days old the copy of the price book was that showed a meter or a price, when it was a copy of at least a day. Read, never written."""

    prices: Mapping
    retail: Mapping
    offers: Mapping
    ages: Mapping = {}


def _name(text: object, word: Callable[[object], str | None] | None) -> str:
    """A word of a price as a person reads it: the text when it is plain (_plain) and passes the check of the tools, else nothing. Without that check no word is kept."""
    return text if word is not None and _plain(text, word) == text else ""


def _switch(effect: Effect, offer: str, used: Sequence[tuple[str, Rates, Meter]], market: Market, word: Callable[[object], str | None] | None) -> tuple[float, float, dict, tuple] | str:
    """The smallest and the largest share of what the meter costs that remains after a switch to the price `offer`, the numbers and the plain names of both ends that go into the digest and what the
    Skeptic is shown, or the word of WHY. The same quantity at the same monthly rate as the cost that it replaces is the cost per unit that the bill paid over the window (`paid`) against the alternative's
    price: the share is one number for every rate. Like for like, the alternative costs its list price over the list price of the meter's own line (`retail`: the rate that the bill pays against list is
    carried over, whether it is above 1 or below); at list prices alone it costs its list price over `paid`. A new line that is below the old list price like for like and not below what the bill pays is `unsure`:
    the bill pays less than list, and nothing in it says that the new line gets the same rate. Any other share of 1 or more is a charge that costs more: it is returned as it is, and `_row` takes it off the
    saving of the others. A share is held at `DEAREST`, so that a price or a quantity that is a mistake cannot overflow a sum: `_row` reads a share at the cap as an extra cost with no upper bound. A meter whose own
    list price is not known is not priced. A request must name its target: the meter name of the alternative's line, or else its SKU, that is plain and is not the
    name that the bill already has; a switch whose alternative cannot be named is not priced, unless it costs more, which needs no name."""
    if len(effect.meters) != 1:
        return "remains"
    name, _, meter = used[0]
    held = market.offers.get(name)
    line = market.prices.get(offer) if isinstance(held, (set, frozenset, list, tuple)) and offer in held else None
    usd, unit, service, tiers = (getattr(line, key, None) for key in ("usd", "unit", "service", "tiers"))
    if _number(usd) is None or usd <= 0 or tiers != 1 or len(meter.words) != 6 or service != meter.words[0]:
        return "alternative"
    if unit != meter.words[5]:
        return "units"
    retail = _number(market.retail.get(name))
    if retail is None or retail <= 0:
        return "listed"
    if not (_number(meter.quantity) and meter.quantity > 0 and meter.usd > 0):
        return "quantity"
    paid = meter.usd / meter.quantity
    like, alone = min(usd / retail, DEAREST), min(usd / paid, DEAREST)
    if like < 1 <= alone:
        return "unsure"  # below the old list price, and not below what the bill pays: the bill pays less than list, and nothing in it says that the new price gets the same discount
    least, most = min(like, alone), max(like, alone)
    words = tuple(getattr(line, key, "") for key in ("product", "sku", "meter"))
    target = next((text for text in (words[2], words[1]) if _name(text, word) and text != meter.words[2]), "")
    if not target and most < 1:
        return "alternative"
    ratio = round(paid / retail, 4)
    old = max(_days(market.ages.get(key)) for key in (name, offer))  # the older of the two lists that the figure rests on: the meter's own line and the alternative's
    named = {**({"to": target} if target else {}), **({"now": meter.words[2]} if _name(meter.words[2], word) else {}), **({LIST_AGE: old} if old else {})}
    return least, most, {"offer": offer, "list": usd, "ratio": ratio, **named}, ({"meter": name, "words": words, "list": usd, "ratio": ratio, "remains": (least, most)},)


def _part(effect: Effect, action: str, block: Mapping, registry: Mapping, seen: set, word: Callable[[object], str | None] | None, market: Market) -> Part | str:
    """One effect as a Part, or the word of WHY."""
    found = _remains(effect.remains, action, block)
    if isinstance(found, str):
        return found
    used: list[tuple[str, Rates, Meter]] = []
    skipped = 0
    for name in effect.meters:
        meter = registry.get(name) if METER.fullmatch(name) else None
        if not isinstance(meter, Meter) or meter.scope != effect.handle or _number(meter.usd) is None:
            skipped += 1
        elif meter.usd == 0:
            continue  # it cost nothing: that is a reason of its own, not a lack of days
        elif (got := rates(meter)) is None:
            skipped += 1
        elif (meter.scope, meter.words) not in seen and got.high > 0:
            seen.add((meter.scope, meter.words))  # a bill line counts once, however many calls showed it
            used.append((name, got, meter))
    if not effect.meters:
        return "none"
    if not used:
        return "lines" if skipped else "nothing"
    form, least, most, said = found
    alts: tuple = ()
    if form == "alternative":  # a switch is priced for one meter, from a price that the tool showed for it
        switched = _switch(effect, said["offer"], used, market, word)
        if isinstance(switched, str):
            return switched
        least, most, said, alts = switched
    if form == "quantity":  # a quantity is the quantity of one meter, in its own unit, and is the one that the tool showed for it
        if len(effect.meters) != 1 or not math.isclose(said["from"], used[0][2].quantity, rel_tol=1e-5, abs_tol=0.0):  # the tool shows a quantity with six significant digits
            return "remains"
        unit = (used[0][2].words or ("",))[-1]
        words = used[0][2].words
        charge = words[2] if len(words) > 2 else ""
        said = {**said, "read": used[0][2].days, **({"unit": unit} if word is not None and word(unit) == unit and UNIT.fullmatch(unit) else {}),  # the unit and the name of the charge pass the check of the tools, and are plain
                **({"charge": charge} if word is not None and word(charge) == charge and PLAIN.fullmatch(charge) and len(charge) <= 40 else {})}
    since = math.fsum(got.week if got.since is None else got.since for _, got, _ in used) if any(got.since is not None for _, got, _ in used) else None
    total = math.fsum(got.high for _, got, _ in used)
    return Part(form, least, most, said, math.fsum(got.week for _, got, _ in used), since, math.fsum(got.week if got.steady is None else got.steady for _, got, _ in used),
                tuple(name for name, _, _ in used), skipped, min((got.life for _, got, _ in used if got.began), default=None),
                sum(1 for _, got, _ in used if got.cv is not None and got.cv > UNEVEN and got.high >= MATERIAL * total), alts)


def _own(meters: Iterable[Meter]) -> tuple[float, float] | None:
    """What a resource costs a month at the lower and at the higher of its two rates, from every meter of it that a tool showed (a bill line once). A meter that cost less than nothing in its window is a
    credit: it takes off what it gave back in the window, scaled to a month, and never its rate of the last days, which a single day of it would make a hundred and fifty a month."""
    seen: set = set()
    week, since = [], []
    for meter in meters:
        if meter.words in seen or _number(meter.usd) is None:
            continue
        got = None if meter.usd < 0 else rates(meter)
        if meter.usd < 0 or got is not None:
            seen.add(meter.words)
            week.append(meter.usd * MONTH / meter.days if got is None else got.week)
            since.append(week[-1] if got is None or got.since is None else got.since)
    return (min(math.fsum(week), math.fsum(since)), max(math.fsum(week), math.fsum(since))) if week else None


def _rule(part: Part) -> tuple:
    """What makes the rule of a part the one of another: for a switch the price that it goes to (the rate of the bill that was carried over differs from one meter to the next), else the form and the
    shares."""
    if part.form == "alternative":
        return part.form, part.said.get("offer"), part.said.get("list")
    return part.form, part.least, part.most, tuple(sorted(part.said.items()))


def _row(handle: str, parts: list[Part], cost: float | None, failed: int, own: tuple[float, float] | None) -> Row | str:
    low = math.fsum((part.low if part.most <= 1 else part.high) * (1 - part.most) for part in parts)  # a charge that costs more takes off the most at its higher rate, and the least at its lower
    high = math.fsum((part.high if part.least <= 1 else part.low) * (1 - part.least) for part in parts)
    week = math.fsum(part.week for part in parts)
    since = math.fsum(part.week if part.since is None else part.since for part in parts) if any(part.since is not None for part in parts) else None
    steady = math.fsum(part.steady for part in parts)
    life = min((part.life for part in parts if part.life is not None), default=None)
    if any(part.form == "alternative" and part.most >= 1 for part in parts):  # a charge that costs more takes off all that the others save at the low end, and may at the high end
        if round(high, 2) <= 0:
            return "dearer"  # even at best the charges cost as much as now or more
        if round(low, 2) <= 0 or any(part.most >= DEAREST for part in parts):
            return "unsure"  # the saving may be nothing or less: a figure that rounds to nothing is no figure, and a share at the cap has no upper bound on what it adds
    if high <= 0 or math.fsum(part.low for part in parts) <= 0:
        return "nothing"
    if own is not None:  # never above what the resource costs a month on the same rates
        capped = max(0.0, min(low, own[0])), min(high, own[1])
        if capped[1] <= 0 or capped[0] <= 0 < low:
            return "credit"
        low, high = capped
    if cost is not None:  # its own 30 days bound a rate only as far as the days of life allow: a meter of 4 days has a rate of 7.5 times what the 30 days show
        reach = cost * MONTH / min(WEEK, life or WEEK)
        low, high = min(low, reach), min(high, reach)
        if high <= 0:
            return "nothing"
    alike = len({_rule(part) for part in parts}) == 1
    form = parts[0].form if alike else "mixed"
    said = {key: value for key, value in parts[0].said.items() if not (form == "alternative" and key in ("ratio", "now", "to") and len({part.said.get(key) for part in parts}) > 1)} if alike else {}
    if alike and (oldest := max(part.said.get(LIST_AGE, 0) for part in parts)):
        said[LIST_AGE] = oldest  # the parts of a resource may rest on copies of different ages: the figure says the oldest
    away = (round(1 - max(part.most for part in parts), 4), round(1 - min(part.least for part in parts), 4)) if alike else None
    dear = [part for part in parts if part.form == "alternative" and part.high * (part.most - 1) >= 0.01]  # a charge that adds under a cent a month is no charge that costs more
    return Row(handle, round(low, 2), round(high, 2), round(math.fsum(part.high for part in parts), 2), sum(len(part.names) for part in parts), form, said, away,
               failed + sum(part.skipped for part in parts), tuple(name for part in parts for name in part.names), round(week, 2), None if since is None else round(since, 2), life,
               sum(part.uneven for part in parts), round(steady, 2) if steady < min(week, week if since is None else since) - 0.005 else None, tuple(alt for part in parts for alt in part.alts),
               round(math.fsum(part.low * part.most for part in parts), 2) if alike and form == "alternative" else None,
               (sum(len(part.names) for part in parts if part.form == "assumed" and part.most == 0) or None) if form == "mixed" else None,
               round(math.fsum(part.high * (part.most - 1) for part in dear), 2) if dear else None, len(dear) or None, dear[0].said.get("now") if len(dear) == 1 else None,
               any(part.form == "assumed" for part in parts))


def _held(toolbox: object, name: str) -> Mapping:
    found = getattr(toolbox, name, None)
    return found if isinstance(found, Mapping) else {}


def _plain(text: object, word: Callable[[object], str | None]) -> str:
    """A word of an alternative as the Skeptic is shown it: the text when it passes the check of the tools and is made of letters, digits and single spaces, in at most 6 words and 40 characters
    (a sentence in Title Case passes the check of the tools and is not a name), else `other`."""
    return text if isinstance(text, str) and len(text) <= 40 and PLAIN.fullmatch(text) and word(text) == text else "other"


def price(change: Change | None, handles: Collection[str], toolbox: object, costs: Mapping[str, float | None], blocked: Mapping[str, str] | None = None,
          word: Callable[[object], str | None] | None = None) -> Priced:
    """The rows of a change for the resources `handles` of a finding. `toolbox` holds the meters (`meters`) and the evidence of the run, and the prices of the list that the tool for alternatives showed
    (`prices`, `retail`, `offers`, and `ages` for the copies of the price book that were at least a day old), `costs` the 30-day cost of each resource (None when it was not read), `blocked` the resources
    that have no figure from outside, by the word of WHY (a cost that is not in US dollars), and `word` the check that the tools make of a word of a meter (none: a unit is not kept, and no switch is priced,
    because its alternative cannot be named)."""
    out = Priced(change.action if change is not None else "")
    if change is None:
        return out
    registry, evidence = _held(toolbox, "meters"), _held(toolbox, "evidence")
    market = Market(_held(toolbox, "prices"), _held(toolbox, "retail"), _held(toolbox, "offers"), _held(toolbox, "ages"))
    owned: dict[str, list[Meter]] = {}
    for meter in registry.values():
        if isinstance(meter, Meter):
            owned.setdefault(meter.scope, []).append(meter)
    seen: set = set()
    parts: dict[str, list[Part]] = {}
    failed: dict[str, list[str]] = {}
    for effect in change.effects:
        if effect.handle not in handles:
            continue  # an effect for a resource that is not one of the finding's is not read
        if blocked and effect.handle in blocked:
            failed.setdefault(effect.handle, []).append(blocked[effect.handle])
        else:
            block = evidence.get(effect.handle)
            got = _part(effect, change.action, block if isinstance(block, Mapping) else {}, registry, seen, word, market)
            if isinstance(got, str):
                failed.setdefault(effect.handle, []).append(got)
            else:
                parts.setdefault(effect.handle, []).append(got)
    for handle in dict.fromkeys([*parts, *failed]):
        row = _row(handle, parts[handle], costs.get(handle), len(failed.get(handle, ())), _own(owned.get(handle, ()))) if handle in parts else None
        if row is None or row in ("dearer", "unsure") and any(word != "nothing" for word in failed.get(handle, ())):  # a way with a charge that could not be priced is not shown to cost as much as now or more, nor to be unsure of it; a charge that costs nothing, or that an earlier effect counted, cannot save
            row = min(failed[handle], key=lambda word: REASONS.get(word, len(REASONS)))
        if isinstance(row, str):
            out.why[handle] = row
        else:
            out.rows[handle] = row
    return out


# -- what a case keeps ------------------------------------------------------------------------------------------------------------------------------

def digest(change: Change | None, priced: Priced, handle: str, advisor: float | None = None) -> dict | None:
    """The `change` of the facts of the case of one resource: the action, the AI's words for a person, and either the typed figure or the word that says why there is none."""
    if change is None:
        return None
    out: dict = {"action": change.action, **({"how": change.how} if change.how else {})}
    row = priced.rows.get(handle)
    if row is not None:
        out["price"] = row.digest(advisor)
    else:
        out["missing"] = priced.why.get(handle) or "none"
    return out


def _switched(price: Mapping) -> int:
    """How many bill lines of a digest rest on an alternative."""
    if price.get("form") == "alternative":
        return _whole(price.get("lines")) or 0
    held = _whole(price.get("switched"))
    return held if held is not None and held > 0 else 0


def combine(digests: Sequence[object], members: int) -> dict | None:
    """The `change` of the case of a group from those of its resources: the sums of the figures, and the rule only when it is the same for all of them (for a switch: the same price, whatever rate of
    the bill each carried over, which is kept when it is the same). A figure that is a sum of rules says how many of its bill lines rest on an alternative and how many the AI says go away in full. None when there is none."""
    kept = [item for item in digests if isinstance(item, Mapping)]
    if not kept:
        return None
    out: dict = {"action": kept[0].get("action"), **({"how": how} if (how := next((item["how"] for item in kept if item.get("how")), "")) else {})}
    prices = [item["price"] for item in kept if isinstance(item.get("price"), Mapping)]
    if not prices:
        return {**out, "missing": next((item["missing"] for item in kept if item.get("missing") in WHY), "none")}
    keys = ("form", "from", "on", "unit", "read", "charge", "days", "span", "away", "offer", "list") + (() if prices[0].get("form") == "alternative" else ("to",))  # the `to` of a switch is a name, which one price can have twice
    alike = len({tuple(str(price.get(key)) for key in keys) for price in prices}) == 1
    rated = all("weekUsd" in price for price in prices)  # a digest made before the rates has none, and a sum of such digests has none either
    total = {key: round(math.fsum(price.get(key) or 0 for price in prices), 2) for key in ("lowUsd", "highUsd", "billUsd", *(("weekUsd",) if rated else ()))}
    if rated and any("sinceUsd" in price for price in prices):
        total["sinceUsd"] = round(math.fsum(price.get("sinceUsd", price["weekUsd"]) for price in prices), 2)
    if rated and any("steadyUsd" in price for price in prices):
        total["steadyUsd"] = round(math.fsum(price.get("steadyUsd", min(price["weekUsd"], price.get("sinceUsd", price["weekUsd"]))) for price in prices), 2)
    if alike and all("afterUsd" in price for price in prices):  # a digest made before it has none, and a sum with one of those has none either
        total["afterUsd"] = round(math.fsum(price["afterUsd"] for price in prices), 2)
    lives, uneven = [price["life"] for price in prices if "life" in price], sum(price.get("uneven") or 0 for price in prices)
    price = {**total, "lines": sum(price.get("lines") or 0 for price in prices), "resources": len(prices), "members": members,
             **({key: prices[0][key] for key in keys if key in prices[0]} if alike else {"form": "mixed"}), **({"life": min(lives)} if rated and lives else {}), **({"uneven": uneven} if uneven else {})}
    for key in ("ratio", "now", "to"):  # what each resource carries of its own is kept only when it is the same for all
        if alike and key in prices[0] and len({str(item.get(key)) for item in prices}) == 1:
            price[key] = prices[0][key]
    if alike and (oldest := max(_days(item.get(LIST_AGE)) for item in prices)):
        price[LIST_AGE] = oldest  # the resources of a group may rest on copies of different ages: the figure says the oldest
    if price["form"] == "mixed" and (switched := sum(_switched(item) for item in prices)):
        price["switched"] = switched
    if price["form"] == "mixed" and (gone := sum(_whole(item.get("gone")) or 0 for item in prices)):
        price["gone"] = gone
    if dear := sum(_whole(item.get("dearer")) or 0 for item in prices):
        price["dearer"], price["moreUsd"] = dear, round(math.fsum(_number(item.get("moreUsd")) or 0 for item in prices), 2)  # a sum, and no name: each resource has its own
    skipped = sum(price.get("skipped") or 0 for price in prices)
    return {**out, "price": {**price, **({"skipped": skipped} if skipped else {})}}


def _change(facts: object) -> Mapping:
    found = facts.get(KEY) if isinstance(facts, Mapping) else None
    return found if isinstance(found, Mapping) else {}


class Saved(NamedTuple):
    low: float
    high: float
    level: str
    basis: str  # the sentences that say what the figure rests on, from closed words and numbers: no text of the estate
    bill: float  # what the bill lines that the figure rests on cost: a month at the lower of their two rates, or in the last 30 days for a figure made before the rates
    lines: int
    per: str = f"in the last {MONTH} days"  # the period of `bill`
    dearer: int = 0  # how many of the charges cost more on their new price: the figure is net of them


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" + ("" if number == 1 else "s")


def _firm(found: Mapping) -> bool:
    """Whether a figure follows from the bill alone: no line that is uneven, and the rates that the digest holds within DIFFER of each other. A digest made before the rates holds none, and does."""
    held = [number for key in ("weekUsd", "sinceUsd", "steadyUsd") if (number := _number(found.get(key))) is not None]
    return not _whole(found.get("uneven")) and (not held or min(held) >= (1 - DIFFER) * max(held))


def _when(found: Mapping) -> str:
    """Which rate the figure is, as the start of a sentence, from the numbers of the digest: what the resource costs a month at the rate of the last 7 days, of a typical day, or of the days since it
    began. A digest made before the rates counts what was paid in the last 30 days."""
    week, since, steady, life = _number(found.get("weekUsd")), _number(found.get("sinceUsd")), _number(found.get("steadyUsd")), _whole(found.get("life"))
    if week is None:
        return f"Over the last {MONTH} days"
    if steady is not None and steady < (1 - ALIKE) * (week if since is None else min(week, since)):
        return "At the rate of a typical day,"
    if since is not None and abs(week - since) > ALIKE * max(week, since):
        return f"At the lower of the rates of the last {WEEK} days and " + ("the time since it began," if life else f"the last {MONTH} days,")
    return f"At the rate of the {life} days since it began," if life and life < WEEK and (_whole(found.get("resources")) or 1) == 1 else f"At the rate of the last {WEEK} days"


def _read(value: object) -> str:
    """A name of a digest as it is read again: plain letters, digits and single spaces, in at most 40 characters, else nothing."""
    return value if isinstance(value, str) and len(value) <= 40 and PLAIN.fullmatch(value) else ""


def _shown(value: float) -> float:
    """A figure as `money` shows it: whole dollars from 100 up, cents below."""
    amount = round(value, 2)
    return float(math.floor(amount + 0.5)) if amount >= 100 else amount


UNIT_WORD = re.compile(r"[A-Z]?[a-z]{2,}")  # a plain word of a unit ("Hour"), against an abbreviation ("GB", "GiB") that a bill gives as it is


def billed(value: float, unit: object = None) -> str:
    """A quantity as a person says it, with the unit as the bill gives it: "250 GB", "1,440 hours" for "1 Hour" (a plain word of a unit is in lower case and takes an s, an abbreviation neither),
    "1,440 units of 100 GB/Month" for any other plain unit, and the bare number when the digest keeps none."""
    number = f"{value:,.10g}"
    if not (isinstance(unit, str) and UNIT.fullmatch(unit)):
        return number
    one = re.fullmatch(r"1 ([A-Za-z]+)", unit)
    if not one:
        return f"{number} units of {unit}"
    word = one.group(1)
    if not UNIT_WORD.fullmatch(word):
        return f"{number} {word}"
    return f"{number} {word.lower()}" + ("" if value == 1 or word.lower().endswith("s") else "s")


def window(found: Mapping, several: bool = False) -> str:
    """The days that the quantity of a meter covers: those since it began, when it began inside the window, else the days that the read had; nothing when the digest does not say (one made before it kept them)."""
    life, read = _whole(found.get("life")), _whole(found.get("read"))
    if life:
        return "the days that the figure counts" if several else f"the {life} days since it began"
    return f"the last {read} days" if read else ""


def _gone(share: float) -> str:
    return "all of it" if share >= 1 else f"{round(100 * share)} percent of it"


def _basis(found: Mapping, form: str, low: float, high: float, base: float, noun: str = "resource") -> str:
    """What a figure rests on, as whole sentences: what the resource costs a month and at which rate (`base`), what the bill shows and what the AI says that the change would do to it, which number
    Meternaut checked against the bill and which it did not, the range when there is one, and what the figure leaves out. A figure of many resources says it of all of them: a quantity as the sum, and a
    number or a share of days of each. A switch names both ends when the digest holds their names, and says how old its list prices are when the digest holds the age of the copy of the price book that
    they came from (`listAge`)."""
    from .proposals import label  # the shape of what a finding proposes reads this module too, so it is imported where it is used and not at the top

    many, members = _whole(found.get("resources")) or 1, _whole(found.get("members"))
    uneven = _whole(found.get("uneven"))
    who = f"{many} of the {members} resources" if members and members > many else (f"this {noun}" if many == 1 else f"these {many} resources")  # how many of the resources are priced comes first: a card cuts the end of the text
    each, one = ("", "it") if many == 1 else (" on each of them", "each")
    when = _when(found)
    start, target, days, span, away, on, unit = (found.get(key) for key in ("from", "to", "days", "span", "away", "on", "unit"))
    numbers = _number(start) is not None and _number(target) is not None
    to, now, ratio = _read(target) if form == "alternative" else "", _read(found.get("now")), _number(found.get("ratio"))
    dear, more, costly = _whole(found.get("dearer")) or 0, _number(found.get("moreUsd")) or 0.0, _read(found.get("dearName"))  # saved() has read the first two strictly: both are there or neither
    rated = _number(found.get("weekUsd")) is not None
    paid = f"{when}{',' if who[0].isdigit() and not when.endswith(',') else ''} {who} " + (f"{'costs' if many == 1 else 'cost'} about {money(base)} a month" if rated else f"paid about {money(base)}") + " for " + (
        "what the change would remove" if form == "none" else now or "what would be switched" if form == "alternative" else "what would be switched" if dear else "what the change would shrink") + "."
    if form == "quantity":
        where = window(found, many > 1)
        text = paid + (f" The bill shows {billed(start * many, unit)} of it{' in ' + where if where else ''}{f', {billed(start, unit)} for each of them,' if many > 1 else ','} and Meternaut checked that number against the bill. "
                       f"The AI says the change would lower that to {billed(target * many, unit)}, which takes away {_gone(1 - target / start)}, and Meternaut did not check that."
                       if numbers else " The AI proposes a lower quantity, and Meternaut did not check it.")
    elif form == "ratio":
        name = label(on) if isinstance(on, str) and len(on) <= 24 and NAME.fullmatch(on) else ""
        text = paid + (f" The tools read {name or ('one of its numbers' if many == 1 else 'one of their numbers')} as {start:g}{each}, and Meternaut checked that. The AI says the change would lower it to {target:g}{each}, "
                       f"which takes away {_gone(1 - target / start)}. Meternaut did not check that. Nor did it check that the charge falls in step with {name or ('it' if many == 1 else 'them')}."
                       if numbers else " The AI proposes a change, and Meternaut did not check it.")
        lowest, highest = _whole(found.get("lowest")), _whole(found.get("highest"))
        if numbers and many == 1 and (lowest is not None or highest is not None):
            gives = " and ".join(f"{bound:,} as the {side}" for bound, side in ((lowest, "lowest"), (highest, "highest")) if bound is not None)
            text += f" Microsoft's reference page gives {gives} number for {name or 'it'}, and Meternaut checked that {target:g} is inside that range."
    elif form == "share_of_days":
        text = paid + (f" The AI says {one} is needed {days} days of every {span}, so the change would turn {one} off on {span - days} of every {span} days, which takes away {_gone(1 - days / span)}. "
                       "Those days are the AI's own, and Meternaut did not check them." if _whole(days) and _whole(span) else f" The AI says {one} is needed only on some days, and Meternaut did not check that.")
    elif form == "assumed":
        pair = [round(share * 100) for share in away] if isinstance(away, list) and len(away) == 2 and all(_number(share) is not None for share in away) else []
        said = f"{pair[0]}" + (f" to {pair[1]}" if pair[1] != pair[0] else "") + " percent" if pair else "a share"
        text = paid + f" The AI assumes that {said} of that would go away. That is the AI's own assumption, and Meternaut did not check it."
    elif form == "alternative":
        after, goal = _number(found.get("afterUsd")), to or "another price of the same service"
        pct = round(ratio * 100) if ratio is not None and 0 < ratio < 1e9 else 0
        listed = bool(pct) and abs(ratio - 1) < 0.005
        # What remains is said only when it adds up: a credit on the resource, or resources whose rates differ, make the saving something other than what is paid less what remains. It is then the
        # difference of the two amounts that the sentence shows, so that its three amounts add up to the dollar (or the cent) as printed, and the saving is the figure that the page states above it.
        left = round(_shown(base) - _shown(low), 2)
        cost = f"would cost about {money(left)} a month for the same use, so it " if after is not None and abs(base - after - low) < 0.02 and 0 < left == _shown(left) else ""
        # How old the list is, when the prices came from a copy of the price book that is at least a day old: one fact, said once, and for a figure of many resources the oldest of their lists. A read of the list
        # and a copy of today say nothing, and neither does a digest made before it.
        old = _days(found.get(LIST_AGE))
        was = f"{'up to ' if many > 1 else ''}{_count(old, 'day')} ago" if old else ""
        at_list = "At list prices" + (f" as they were {was}" if was else "") + ", a"
        text = paid + f" {at_list if listed else 'A'} switch to {goal} {cost}would save about {money(low)} a month."
        if not listed:
            text += " " + (f"Your bill pays about {pct} percent of the list price" + (f" of {now}" if now else "") + (f" as it was {was}" if was else "")
                           + f". Meternaut prices {to or 'it'} both at its list price and at {pct} percent of it."
                           if pct else f"Meternaut prices {to or 'it'} both at list prices and at the same share of the list prices that your bill pays" + (f", as they were {was}" if was else "") + ".")
        text += " Meternaut did not check whether " + (f"this {noun} can be switched to it, or whether it has what this {noun} needs." if many == 1
                                                      else "these resources can be switched to it, or whether it has what they need.")
    elif form == "mixed" and many == 1 and 0 < (hit := _whole(found.get("switched")) or 0) <= (lines := _whole(found.get("lines")) or 0):  # one resource: what each part of it rests on
        rest, gone, named = lines - hit, _whole(found.get("gone")) or 0, "those prices" if hit > 1 else "that price"
        which = f"{hit if hit > 1 else 'One'} of its {lines} charges" if rest else f"Each of its {lines} charges"
        text = paid + f" {which} would be switched to another price. Meternaut took {named} from the price list and compared {'each' if hit > 1 else 'it'} with the bill like for like."
        if rest:
            others, they = ("charge", "it") if rest == 1 else (f"{rest} charges", "they")
            text += f" For the other {others}, the AI " + (f"says that {they} would go away in full" if gone == rest else "assumes how much would go away") + ", and Meternaut did not check that."
        text += f" Meternaut did not check whether this {noun} can be switched to what {named} {'are' if hit > 1 else 'is'} for, or whether {'those have' if hit > 1 else 'that has'} what this {noun} needs."
    elif form == "mixed":
        text = paid + " Each part of it has its own rule for what would remain. Part of it rests on the AI's own proposals, and Meternaut did not check them."
        text += " Meternaut did not check whether the resources can be switched to the alternatives, or whether those have what the resources need." if (_whole(found.get("switched")) or 0) > 0 else ""
    else:
        text = paid + " That comes from your bill." + ("" if _firm(found) or uneven else f" The cost of {who} has changed over the days that the figure counts, so the figure is less certain.")
    if dear and more:
        what = f"The {costly} charge" if dear == 1 and many == 1 and costly else "One charge" if dear == 1 else f"{dear} charges"
        text += (f" {what}{f' of these {many} resources' if many > 1 else ''} would cost {'up to' if high > low else 'about'} {money(more)} a month more{'' if dear == 1 else ' in all'}"
                 f" on {'its new price' if dear == 1 else 'their new prices'}, and Meternaut takes that off the saving.")
    if high > low:
        text += f" The saving could be anywhere from {money(low)} to {money(high)} a month, and Meternaut counts the low end."
    if uneven:
        text += f" {_count(uneven, 'charge')} {'is' if uneven == 1 else 'are'} uneven from day to day{', so the figure is less certain' if form == 'none' else ''}."
    skipped = _whole(found.get("skipped"))
    if skipped:
        text += f" Meternaut could not count {_count(skipped, 'more thing')} that the AI named."
    advisor = _number(found.get("advisorUsd"))
    if advisor is not None and advisor > 0:
        text += f" Azure Advisor's {money(advisor)} is not added."
    return text


def saved(facts: object, cost: float | None = None, noun: str = "resource") -> Saved | None:
    """The figure that a case keeps, read again: None when there is none or when a number is not as it should be (a high above what the bill lines cost on their higher rate, or above what the finding
    cost in 30 days allows for the days of life of its youngest line, a low of nothing, a form that is not one). The level follows from the form and from whether the rates agree, never from a word of
    the digest: Expected only when the figure follows from the bill alone."""
    found = _change(facts).get("price")
    if not isinstance(found, Mapping):
        return None
    low, high, bill = (_number(found.get(key)) for key in ("lowUsd", "highUsd", "billUsd"))
    form, life = found.get("form"), found.get("life")
    if low is None or high is None or bill is None or form not in SHOWN or not 0 < low <= high <= bill + 0.005:
        return None
    more, dear = _number(found.get("moreUsd")), _whole(found.get("dearer"))
    if ("moreUsd" in found or "dearer" in found) and not (form in ("alternative", "mixed") and more is not None and 0 < more <= bill + 0.005 and dear is not None and 1 <= dear <= (_whole(found.get("lines")) or 0)):
        return None  # the charges that cost more are a count and an amount together, in a switch, and never more than the lines that the figure rests on cost
    rated = "weekUsd" in found
    bases = [_number(found.get(key)) for key in ("weekUsd", "sinceUsd", "steadyUsd") if key in found]
    if rated and (any(base is None or base <= 0 for base in bases) or ("life" in found and (_whole(life) is None or not FEWEST <= life <= MONTH))):
        return None
    if cost is not None and high > (cost * MONTH / min(WEEK, life or WEEK) if rated else cost) + 0.005:
        return None
    base = round(min(bases) if rated else bill, 2)
    return Saved(round(low, 2), round(high, 2), EXPECTED if form == "none" and _firm(found) else SCENARIO, _basis(found, str(form), low, high, base, noun), base, _whole(found.get("lines")) or 0,
                 "a month" if rated else f"in the last {MONTH} days", dear or 0)


def ends(facts: object) -> tuple[str, str]:
    """The plain names of the two ends of a switch that a case keeps, read again: what the bill pays now and what it would switch to, each "" when the digest holds no such name (a digest made before the
    names, a figure that is not a switch, or a word that is not plain). Never text of the estate: the platform's words, which passed the check of the tools when the figure was made."""
    found = _change(facts).get("price")
    return (_read(found.get("now")), _read(found.get("to"))) if isinstance(found, Mapping) and found.get("form") == "alternative" else ("", "")


def one_price(facts: object) -> bool:
    """Whether the figure of a switch that a case keeps is one alternative (named or not), and not a mix of rules: only then is it a switch to one other price."""
    found = _change(facts).get("price")
    return isinstance(found, Mapping) and found.get("form") == "alternative"


def point(facts: object, cost: float | None = None) -> float | None:
    """The figure that a case counts: the low end of what code computed from the bill lines."""
    found = saved(facts, cost)
    return found.low if found is not None else None


def stated(facts: object) -> bool:
    """Whether the facts of a case hold the change that a finding states, priced or not: the case then says what it is worth now, its own price or why it has none."""
    return bool(_change(facts))


def action_of(facts: object) -> str:
    """The action of the change that a finding states in typed form (one of ACTIONS), or "" when it states none."""
    word = _change(facts).get("action")
    return word if isinstance(word, str) and word in ACTIONS else ""


def is_switch(facts: object) -> bool:
    """Whether the change that a finding states is a switch to another price of the list: its action is `switch` (priced from an alternative that the tool showed, or from a share that the AI assumes:
    nothing in the bill checks either), or its figure is a sum of rules that holds an alternative (the group of a mixed change)."""
    price = _change(facts).get("price")
    return action_of(facts) == "switch" or (isinstance(price, Mapping) and _switched(price) > 0)


def missing(facts: object) -> str:
    """The plain sentence that says why a finding that states a change has no figure, or "" when it has none to explain."""
    word = _change(facts).get("missing")
    return WHY.get(word, "") if isinstance(word, str) else ""


def refused(facts: object) -> bool:
    """Whether the finding stated a change and code could not price it (the AI not naming any bill line is no such change)."""
    word = _change(facts).get("missing")
    return isinstance(word, str) and word in WHY and word != "none"


# -- what the second AI is shown ----------------------------------------------------------------------------------------------------------------------

def view(change: Change | None, priced: Priced, registry: Mapping, word: Callable[[object], str | None], limit: int, skip: Collection[str]) -> dict | None:
    """The change in typed form for the Skeptic: for each resource its rule, what the bill lines that it rests on cost a month at the lower of their two rates (`usd`) and at each of them, and at most
    `limit` of them with their words (as the tools show them: `word` is the check of the tools), what each cost in its window, what it costs a month at the rate of its last 7 days and at the mean since
    its first day (None when its read cannot say it), the days of life and how steady it was; or the word that says why it has no figure. In a switch whose other lines the AI says all go away in full, each of those
    lines also says `remains` [0.0, 0.0], as an alternative does, because the figure rests on the AI's word for them and on nothing in the bill. Not the AI's words for a person."""
    if change is None:
        return None
    effects: list[dict] = []
    for handle in dict.fromkeys(effect.handle for effect in change.effects):
        row = priced.rows.get(handle)
        if handle in skip or (row is None and handle not in priced.why):
            continue
        if row is None:
            effects.append({"handle": handle, "unpriced": priced.why[handle]})
            continue
        lines = []
        for name in row.meters[:limit]:
            meter = registry[name]
            numbers, got = shape(meter, meter.start + dt.timedelta(days=meter.days)), rates(meter)
            lines.append({"meter": name, "words": [word(text) or "other" for text in meter.words], "usd": round(meter.usd, 2), "days": numbers["days"], "week": round(got.week, 2),
                          "since": None if got.since is None else round(got.since, 2), "steady": None if got.steady is None else round(got.steady, 2), "life": got.life,
                          "cv": None if got.cv is None else round(got.cv, 3)})
        more = {"remains": [round(1 - row.away[1], 4), round(1 - row.away[0], 4)]} if row.form == "assumed" and row.away is not None else {}
        if row.form == "quantity":  # the share is the window's: say when the meter's last week is not the window's mean
            got = rates(registry[row.meters[0]])
            more["moved"] = got.since is not None and abs(got.week - got.since) > DIFFER * max(got.week, got.since)
        said = {key: (word(value) or "other" if key == "unit" else value) for key, value in row.said.items() if key not in WORDS_FOR_A_PERSON} if row.form != "alternative" else {}  # the unit of a meter is a word of the platform, shown through the check of the tools
        if row.alts:  # a switch: the words of the price (through the same check), its list price, the rate of the bill against list and the shares that remain
            more["alternatives"] = [{"meter": alt["meter"], "words": [_plain(text, word) for text in alt["words"]], "list": alt["list"], "ratio": alt["ratio"],
                                     "remains": [round(alt["remains"][0], 4), round(alt["remains"][1], 4)]} for alt in row.alts]
            if row.gone == len(row.meters) - len(row.alts):  # every line that no alternative covers is one that the AI says goes away in full: nothing but its word says so
                switched = {alt["meter"] for alt in row.alts}
                for line in lines:
                    if line["meter"] not in switched:
                        line["remains"] = [0.0, 0.0]
        effects.append({"handle": handle, "form": row.form, "usd": round(row.base, 2), "week": row.week, "since": row.since, "lines": lines, **said, **more})
    return {"action": change.action, "effects": effects}

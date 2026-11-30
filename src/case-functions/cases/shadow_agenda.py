"""Choose billing questions in shadow. The ledger records questions, not usage, advice or savings."""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, localcontext
from typing import Callable, Collection, Literal, Mapping

from . import bill_evidence as bill
from .http import GUID
from .models import StoreError
from .scope import MAX_SUBSCRIPTIONS, SOURCE_ESTATE, SOURCE_SETTING
from .shadow import SOURCE, checked_finish, receipt_bytes

Lane = Literal["material", "dispersed", "attribution", "exploration"]
LANES: tuple[Lane, ...] = ("material", "dispersed", "attribution", "exploration")
MAX_INQUIRIES = 12
QUESTIONS: dict[Lane, str] = {
    "material": "What is this charge for, and what required outcome does it support?",
    "dispersed": "Why does the same meter bill on several resources, and what needs each one?",
    "attribution": "What does this charge belong to? Its resource or meter was not identified on the bill.",
    "exploration": "What drives this charge? Check whether the workload requires it.",
}
REASONS: dict[Lane, str] = {
    "material": "The recorded cost ranked high among meters in this currency.",
    "dispersed": "The same meter had positive charges on more than one resource.",
    "attribution": "The bill did not tie these charges to both a resource in scope and a meter.",
    "exploration": "This slot rotates through billed meters instead of ranking by cost.",
}
Reader = Callable[[str], Mapping[str, object] | None]
Key = tuple[str, str, str]  # currency, meter (empty when unknown), scope (only for an attribution gap)


class AgendaError(ValueError):
    """A billing snapshot cannot support a replayed agenda."""


def _entry(read: Reader, key: str) -> Mapping[str, object]:
    result = read(key)
    if not isinstance(result, Mapping):
        raise AgendaError("the snapshot is missing a required checkpoint")
    return result


def _integer(value: object, maximum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= maximum:
        raise AgendaError("a snapshot count is outside its supported range")
    return value


def _items(read: Reader, key: str, receipt: Mapping[str, object], count: int) -> list:
    parts = _integer(receipt.get("parts"), count)
    items, digest = [], hashlib.sha256()
    for number in range(1, parts + 1):
        part = _entry(read, f"{key}-{number:04d}").get("items")
        if not isinstance(part, list) or not part or len(items) + len(part) > count:
            raise AgendaError("a checkpoint part has an invalid number of entries")
        for item in part:
            digest.update(receipt_bytes(item))
        items.extend(part)
    if len(items) != count or digest.hexdigest() != receipt.get("digest"):
        raise AgendaError("the checkpoint parts do not match their recorded count or digest")
    return items


def _period(started: Mapping[str, object]) -> tuple[str, str]:
    first, last = started.get("first"), started.get("last")
    if type(started.get("version")) is int and started["version"] == 1 and started.get("source") == SOURCE and isinstance(first, str) and isinstance(last, str):
        try:
            start, end = dt.date.fromisoformat(first), dt.date.fromisoformat(last)
            recorded = started.get("at")
            if (start.isoformat() == first and end.isoformat() == last and start.day == 1 and start.month == end.month and start.year == end.year
                    and (end + dt.timedelta(days=1)).day == 1 and isinstance(recorded, str)
                    and dt.datetime.strptime(recorded, "%Y-%m-%dT%H:%M:%SZ").date() > end):
                return first, last
        except (ValueError, OverflowError):
            pass
    raise AgendaError("the source or complete billing month could not be verified")


def _decimal(value: object) -> Decimal:
    if isinstance(value, str) and len(value) <= 64:
        try:
            number = Decimal(value)
        except InvalidOperation:
            pass
        else:
            if number.is_finite() and number.adjusted() <= 20 and number.as_tuple().exponent >= -20:
                return number
    raise AgendaError("a stored cost is not a finite billing amount")


def _lines(read: Reader, subscription: str, grain: bill.Grain) -> tuple[bill.Read, str]:
    key = f"{subscription}-ActualCost-{grain.name}"
    receipt = _entry(read, key)
    if (receipt.get("source") != SOURCE or receipt.get("subscription") != subscription or receipt.get("basis") != "ActualCost"
            or receipt.get("dimensions") != list(grain.dimensions) or receipt.get("quantityRequested") is not False or receipt.get("state") != "read"):
        raise AgendaError("a checkpoint does not contain a complete actual-cost read at the requested grain")
    raw = _items(read, key, receipt, _integer(receipt.get("lines"), bill.MAX_ROWS))
    lines, seen = [], set()
    for item in raw:
        if not isinstance(item, dict) or item.keys() != {"dimensions", "currency", "cost", "quantity"} or item["quantity"] is not None:
            raise AgendaError("a stored billing cell has an unknown shape")
        dimensions, currency = item["dimensions"], item["currency"]
        if (not isinstance(dimensions, list) or len(dimensions) != len(grain.dimensions)
                or any(val is not None and (not isinstance(val, str) or not val or val != val.strip().lower() or len(val) > 2048) for val in dimensions)
                or not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency)):
            raise AgendaError("a stored billing cell has invalid dimensions or currency")
        if grain == bill.RESOURCE_METER and dimensions[1] is not None and not re.fullmatch(GUID, dimensions[1]):
            raise AgendaError("a stored billing cell has an invalid meter identity")
        cell = (tuple(dimensions), currency)
        if cell in seen:
            raise AgendaError("a stored billing cell occurs twice")
        seen.add(cell)
        lines.append(bill.Line(cell[0], currency, _decimal(item["cost"]), None))
    return bill.Read(grain, "read", tuple(lines)), str(receipt["digest"])


def _scopes(read: Reader, finish: Mapping[str, object]) -> list[str]:
    scope = _entry(read, "scope")
    n = _integer(scope.get("subscriptions"), MAX_SUBSCRIPTIONS)
    if scope.get("complete") is not True or scope.get("source") not in (SOURCE_ESTATE, SOURCE_SETTING) or not n or n != finish["read"]:
        raise AgendaError("the checkpoint did not establish its recorded scope")
    ids = _items(read, "scope", scope, n)
    if any(not isinstance(sub, str) or sub != sub.lower() or not re.fullmatch(GUID, sub) for sub in ids) or len(set(ids)) != n:
        raise AgendaError("the snapshot scope does not contain distinct subscription ids")
    return ids


@dataclass
class Charge:
    cost: Decimal = Decimal(0)
    resources: set[str] = field(default_factory=set)
    evidence: dict[str, str] = field(default_factory=dict)
    cells: int = 0


def _question(lane: Lane, key: Key, charge: Charge) -> dict:
    currency, meter, scope = key
    return {"id": hashlib.sha256(receipt_bytes(key)).hexdigest()[:24], "lane": lane, "question": QUESTIONS[lane], "why": REASONS[lane],
            "currency": currency, "meter": meter or None, "unattributed": bool(scope), "billedCost": str(charge.cost),
            "resourceCount": len(charge.resources), "cellCount": charge.cells,
            "billingReceipts": [{"scope": sub, "digest": digest} for sub, digest in sorted(charge.evidence.items())],
            "state": "not-investigated"}


def _matches(lane: Lane, key: Key, charge: Charge) -> bool:
    if lane == "attribution":
        return bool(key[2])
    return not key[2] and (lane != "dispersed" or len(charge.resources) > 1)


def _pick(charges: dict[Key, Charge], *, limit: int, rotation: int, lanes: tuple[Lane, ...] = LANES) -> tuple[list[dict], list[dict], dict[str, int]]:
    candidates = {key: value for key, value in charges.items() if value.cost > 0}
    by_currency: dict[str, list[Key]] = defaultdict(list)
    for key in candidates:
        by_currency[key[0]].append(key)
    currencies = sorted(by_currency)
    for keys in by_currency.values():
        keys.sort(key=lambda key: (-candidates[key].cost, key[1:]))
    selected, used = [], set()
    ordered = lanes[rotation % len(lanes):] + lanes[:rotation % len(lanes)]
    for slot in range(limit):
        for lane_offset in range(len(ordered)):
            lane = ordered[(slot + lane_offset) % len(ordered)]
            for offset in range(len(currencies)):
                currency = currencies[(rotation // len(lanes) + slot + offset) % len(currencies)]
                keys = [key for key in by_currency[currency] if key not in used and _matches(lane, key, candidates[key])]
                if keys:
                    key = sorted(keys)[(rotation + slot) % len(keys)] if lane == "exploration" else keys[0]
                    used.add(key)
                    selected.append(_question(lane, key, candidates[key]))
                    break
            if len(selected) > slot:
                break
        else:
            break
    alternatives, deferred = [], Counter(key[0] for key in candidates if key not in used)
    shown = set(used)
    for lane in lanes:
        for currency in currencies:
            if len(alternatives) == MAX_INQUIRIES:
                break
            key = next((key for key in by_currency[currency] if key not in shown and _matches(lane, key, candidates[key])), None)
            if key is not None:
                shown.add(key)
                alternatives.append({**_question(lane, key, candidates[key]), "deferredBecause": "outside-inquiry-budget"})
    return selected, alternatives, dict(sorted(deferred.items()))


def prepare(request: str, read: Reader, *, limit: int = len(LANES), rotation: int = 0, authorized_scopes: Collection[str] | None = None, lanes: tuple[Lane, ...] = LANES) -> dict:
    """Replay the recorded billing evidence. The callable reads row keys within one already authorized snapshot. `lanes` are the kinds of question to choose from, in the order that the rotation turns."""
    if (not isinstance(request, str) or not re.fullmatch(r"[a-f0-9]{32}", request) or type(limit) is not int or not 1 <= limit <= MAX_INQUIRIES
            or type(rotation) is not int or not 0 <= rotation <= 1_000_000 or not lanes or not set(lanes) <= set(LANES)):
        raise AgendaError("a request id, a positive inquiry limit, a rotation and known kinds of question are required")
    try:
        finish = checked_finish(dict(_entry(read, "finished")))
    except StoreError as error:
        raise AgendaError(str(error)) from None
    if not finish["ok"]:
        raise AgendaError("the billing check did not pass; no inquiry was selected")
    started = _entry(read, "started")
    first, last = _period(started)
    scopes = _scopes(read, finish)
    if authorized_scopes is not None and set(scopes) != set(authorized_scopes):
        raise AgendaError("the saved billing scope differs from the current authorized scope")
    charges: dict[Key, Charge] = defaultdict(Charge)
    actual_cells, unallocated = 0, 0
    with localcontext() as context:
        context.prec = 64
        for subscription in scopes:
            total, _ = _lines(read, subscription, bill.TOTAL)
            detail, digest = _lines(read, subscription, bill.RESOURCE_METER)
            if bill.compare(total, detail).state not in ("reconciled", "observed-zero"):
                raise AgendaError("actual resource-and-meter cells do not reconcile to their subscription total")
            actual_cells += len(detail.lines)
            for line in detail.lines:
                resource, meter = line.dimensions
                attributed = bool(meter and resource and resource.startswith(f"/subscriptions/{subscription}/") and "/providers/" in resource)
                unallocated += not attributed
                charge = charges[line.currency, meter or "", "" if attributed else subscription]
                charge.cost += line.cost
                charge.cells += 1
                charge.evidence[subscription] = digest
                if attributed and resource is not None and line.cost > 0:
                    charge.resources.add(resource)
        inquiries, alternatives, deferred = _pick(charges, limit=limit, rotation=rotation, lanes=lanes)
    return {"version": 1, "billingRequest": request, "period": {"first": first, "last": last}, "billedEvidenceRecordedAt": started["at"],
            "scopeCount": len(scopes), "actualCostCells": actual_cells,
            "unallocatedCells": unallocated, "inquiryLimit": limit, "rotation": rotation, "selected": inquiries, "otherQuestions": alternatives,
            "deferredByCurrency": deferred}


def spread(charged: Mapping[str, Decimal], limit: int, salt: str) -> tuple[str, ...]:
    """The dearest resources first. Resources that cost the same come in an order that the salt decides, so a meter that bills the same on many resources is not always sampled from the front of the alphabet."""
    return tuple(sorted(charged, key=lambda resource: (-charged[resource], hashlib.sha256(f"{salt}|{resource}".encode()).hexdigest()))[:limit])


def billed_resources(read: Reader, question: Mapping[str, object], *, limit: int, salt: str = "") -> tuple[str, ...]:
    """Resolve the question's positive resource cells privately; never attach resource identities to the model input."""
    if question["unattributed"]:
        return ()
    refs = question["billingReceipts"]
    if not isinstance(refs, list) or not refs:
        raise AgendaError("the selected question does not have billing receipts")
    charged: dict[str, Decimal] = {}
    for ref in refs:
        subscription = ref["scope"]
        detail, digest = _lines(read, subscription, bill.RESOURCE_METER)
        if digest != ref["digest"]:
            raise AgendaError("the selected question's billing receipt changed")
        for line in detail.lines:
            resource, meter = line.dimensions
            if (resource and resource.startswith(f"/subscriptions/{subscription}/") and meter == question["meter"]
                    and line.currency == question["currency"] and line.cost > 0):
                charged[resource] = line.cost
    return spread(charged, limit, salt)

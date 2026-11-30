"""Cost Management observations for the read-only shadow check. None of these views is a price or a savings estimate."""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
from typing import Literal
from urllib.parse import urlsplit

from .arm import MAX_PAGES, Arm, cost_query_body, cost_query_url
from .http import GUID, HttpError, Refused, Response
from .identity import IdentityError

Basis = Literal["ActualCost", "AmortizedCost"]
BASES: tuple[Basis, ...] = ("ActualCost", "AmortizedCost")
ReadState = Literal["read", "partial", "denied", "unavailable", "not-offered", "rejected", "invalid", "not-read"]
MAX_PAGE_BYTES = 2_000_000
MAX_ROWS = 5_000
TOLERANCE = Decimal("0.01")  # C13, docs/build-plan/03-first-checks.md


@dataclass(frozen=True)
class Grain:
    name: str
    dimensions: tuple[str, ...]
    quantity: bool = False


TOTAL = Grain("total", ())
RESOURCE_METER = Grain("resource-meter", ("ResourceId", "ResourceGuid"))
METER_UNIT = Grain("meter-unit", ("ResourceGuid", "UnitOfMeasure"), quantity=True)
DETAILS = (RESOURCE_METER, METER_UNIT)


@dataclass(frozen=True)
class Line:
    dimensions: tuple[str | None, ...]
    currency: str
    cost: Decimal
    quantity: Decimal | None


@dataclass(frozen=True)
class Read:
    grain: Grain
    state: ReadState
    lines: tuple[Line, ...] = ()
    reason: str = ""
    provider_code: str = ""


@dataclass(frozen=True)
class Comparison:
    state: Literal["reconciled", "observed-zero", "unreconciled", "unresolved-grain", "not-compared"]
    residual: dict[str, Decimal]


class InvalidAnswer(ValueError):
    """Cost Management did not supply the stated grain and fields."""


def _decimal(value: object) -> Decimal:
    if not isinstance(value, (int, Decimal)) or isinstance(value, bool):
        raise InvalidAnswer("invalid-number")
    number = Decimal(value)
    if not number.is_finite() or number.adjusted() > 20 or number.as_tuple().exponent < -20:
        raise InvalidAnswer("invalid-number")
    return number


def _dimension(name: str, value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 2048:
        raise InvalidAnswer("invalid-dimension")
    value = value.strip()
    if name == "ResourceGuid" and value and not re.fullmatch(GUID, value):
        raise InvalidAnswer("invalid-meter-identity")
    return (value.lower() if name in ("ResourceId", "ResourceGuid") else value) or None


def _line(row: object, grain: Grain, positions: dict[str, int], cost: str) -> Line:
    if not isinstance(row, list) or len(row) != len(positions):
        raise InvalidAnswer("invalid-row")
    currency = row[positions["currency"]]
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Za-z]{3}", currency):
        raise InvalidAnswer("missing-currency")
    values = tuple(_dimension(name, row[positions[name.lower()]]) for name in grain.dimensions)
    raw_quantity = row[positions["usagequantity"]] if grain.quantity else None
    quantity = _decimal(raw_quantity) if raw_quantity is not None else None
    if grain.quantity and values[-1] is None:  # no quantity without its billing unit
        quantity = None
    return Line(values, currency.upper(), _decimal(row[positions[cost]]), quantity)


def _page(response: Response, grain: Grain) -> tuple[list[Line], str | None, str]:
    try:
        document = json.loads(response.body.decode("utf-8"), parse_float=Decimal)
    except (ValueError, InvalidOperation, RecursionError):
        raise InvalidAnswer("invalid-json") from None
    props = document.get("properties") if isinstance(document, dict) else None
    if not isinstance(props, dict) or not isinstance(props.get("rows"), list) or not isinstance(props.get("columns"), list):
        raise InvalidAnswer("missing-rows-or-columns")
    names = [col["name"].lower() for col in props["columns"] if isinstance(col, dict) and isinstance(col.get("name"), str)]
    if len(names) != len(props["columns"]) or len(set(names)) != len(names):
        raise InvalidAnswer("invalid-columns")
    positions = {name: index for index, name in enumerate(names)}
    costs = [name for name in ("cost", "pretaxcost") if name in positions]
    if len(costs) == 2:
        raise InvalidAnswer("ambiguous-cost-column")
    cost = costs[0] if costs else ""
    required = (cost, "currency", *(name.lower() for name in grain.dimensions), *(("usagequantity",) if grain.quantity else ()))
    if any(name not in positions for name in required):
        raise InvalidAnswer("missing-grain")
    lines, problem = [], ""
    for row in props["rows"]:
        try:
            lines.append(_line(row, grain, positions, cost))
        except InvalidAnswer as error:
            problem = problem or str(error)
    link = props.get("nextLink")
    if link is not None and (not isinstance(link, str) or len(link) > 8192):
        return lines, None, problem or "invalid-continuation"
    return lines, link or None, problem


def read(arm: Arm, subscription: str, start: dt.date, end: dt.date, basis: Basis, grain: Grain, *,
         where: tuple[str, tuple[str, ...]] | None = None, also: tuple[str, tuple[str, ...]] | None = None) -> Read:
    """Keep earlier observations on a failed or bounded read, but never declare them complete."""
    origin = url = cost_query_url(subscription)
    body = cost_query_body(start, end, grain.dimensions, kind=basis, usage=grain.quantity, where=where, also=also)
    lines: dict[tuple[tuple[str | None, ...], str], Line] = {}
    seen = {url}

    def failed(state: ReadState, reason: str, provider_code: str = "") -> Read:
        return Read(grain, "partial" if lines else state, tuple(lines.values()), reason, provider_code)

    for _ in range(MAX_PAGES):
        try:
            response = arm.cost_query_page(url, body, limit=MAX_PAGE_BYTES)
            remaining = arm.client.remaining()
            if remaining is not None and remaining <= 0:
                return failed("unavailable", "read-deadline")
            if response.status == 204:
                return failed("unavailable", "no-content")
            page, link, problem = _page(response, grain)
            for line in page:
                key = (line.dimensions, line.currency)
                if key in lines:
                    return failed("invalid", "duplicate-billing-cell")
                if len(lines) == MAX_ROWS:
                    return failed("partial", "row-limit")
                lines[key] = line
            if problem:
                return failed("invalid", problem)
            if not link:
                ordered = sorted(lines.values(), key=lambda row: (row.currency, tuple(value or "" for value in row.dimensions)))
                return Read(grain, "read", tuple(ordered))
            next_url, first = urlsplit(link), urlsplit(origin)
            if next_url.scheme != "https" or next_url.netloc.lower() != first.netloc or next_url.path.lower() != first.path.lower() or next_url.fragment or link in seen:
                return failed("invalid", "invalid-continuation")
            seen.add(link)
            url = link
        except HttpError as error:
            if error.status in (401, 403):
                return failed("denied", "billing-access-denied", error.code)
            if error.status == 400:
                return failed("rejected", "query-rejected", error.code)
            if error.status == 501:
                return failed("not-offered", "query-not-implemented", error.code)
            return failed("unavailable", "read-budget-or-network" if error.unsent else "query-failed", error.code)
        except IdentityError:
            return failed("unavailable", "identity-unavailable")
        except Refused:
            return failed("invalid", "read-not-allowed")
        except ValueError as error:
            return failed("invalid", str(error) if isinstance(error, InvalidAnswer) else "invalid-continuation")
    return failed("partial", "page-limit")


def compare(total: Read, detail: Read) -> Comparison:
    """Reconcile complete observations of the same subscription, period and cost basis, once per currency."""
    if total.state != "read" or detail.state != "read":
        return Comparison("not-compared", {})
    if not total.lines and not detail.lines:
        return Comparison("observed-zero", {})
    with localcontext() as context:
        context.prec = 64
        expected = {line.currency: line.cost for line in total.lines}
        observed: dict[str, Decimal] = defaultdict(Decimal)
        for line in detail.lines:
            observed[line.currency] += line.cost
        residual = {code: expected.get(code, Decimal(0)) - observed.get(code, Decimal(0)) for code in sorted(expected.keys() | observed.keys())}
        matches = expected.keys() == observed.keys() and all(abs(delta) <= abs(expected[code]) * TOLERANCE for code, delta in residual.items())
    if not matches:
        return Comparison("unreconciled", residual)
    if not any(line.cost for line in detail.lines):
        return Comparison("observed-zero", residual)
    if not any(line.cost and all(value is not None for value in line.dimensions) for line in detail.lines):
        return Comparison("unresolved-grain", residual)
    return Comparison("reconciled", residual)

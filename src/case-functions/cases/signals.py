"""What shows that a resource is used, as typed numbers (docs/proposals/36-usage-evidence.md).

A signal is one measurement of the shape that the investigation already checks (a total, the highest and the lowest value, an average, the days that its source observed, the window and the unit),
with the source that it was read from, a word that code gives it and, for the bill, what the unit of the meter says that the quantity measures. There are four sources: the bill (what each meter
of the resource billed, by day), the logs of the resource (the rows that a diagnostic setting sends to a workspace), the alert history (how often a rule fired) and the metrics of the parent of
a resource (a series that is split by a dimension and names the resource).

Nothing here reads Azure: cases/arm.py reads, the toolbox runs the reads, and this module turns what they gave into signals and says what each may do in the checks of the investigation: only a
platform metric, of the resource or of its parent, can back a claim of no use, a missing line, row or alert is never a zero, and a signal that shows use takes a resource out of a finding of no
use whether or not the agent cited it. It names a kind of resource only where it says what to read (the alert rules), and never what counts as waste. Standard library only.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass
from typing import Iterable, Mapping, NamedTuple, Sequence

from . import metrics as mx

BILL, LOGS, ALERTS, PARENT = "bill", "logs", "alerts", "parent-metric"
SOURCES = (BILL, LOGS, ALERTS, PARENT)
NONZERO, FLAT, SILENT, SHORT, ABSENT, UNREAD = "nonzero", "flat", "silent", "short", "absent", "unread"
WORDS = (NONZERO, FLAT, SILENT, SHORT, ABSENT, UNREAD)
VOLUME, CAPACITY, UNKNOWN = "volume", "capacity", "unknown"
KINDS = (VOLUME, CAPACITY, UNKNOWN)
ROWS, NO_LOGS, NONE_FOUND, NOT_VISIBLE = "rows", "no-logs", "none-found", "not-visible"
LOG_WORDS = (ROWS, NO_LOGS, NONE_FOUND, NOT_VISIBLE, UNREAD)
OTHER = "other"

WINDOW_DAYS = 30  # the days that a signal looks back
BILL_LAG_DAYS = 4  # the bill window ends this many days before the day of the read: usage takes up to 72 hours to arrive (Learn, "Understand Cost Management data"), and a day is read as a whole
FLAT_DAYS = 3  # the fewest observed days on which a quantity can be the same every day
MEASURED_DAYS = 20  # the days that a measured zero needs: cases/brief.py MEASURED_DAYS, which a test holds equal to this
MAX_SIGNALS = 6  # the signals of one resource that an answer shows, and the meters of the bill that are kept for one
MAX_OPERATIONS = 8  # the operations of the logs that are counted
MAX_TABLES = 3  # the tables of the logs that are kept as signals
MAX_PEER_METERS = 3  # the meters that peers have and that the resource lacks, which are named as absent
MAX_PARENT_READS = 8  # the reads of a parent's metric that are made for one parent
MAX_NAME = 99  # a name of a measurement (cases/investigate.py METRIC_NAME)
MAX_ADDRESSES = 4  # the private addresses of a resource that are searched for
# The publisher types that mean that the platform wrote the name of a meter, and not a company that sells through it (Learn, "Understand usage details fields": Microsoft for a Customer Agreement,
# Azure for an Enterprise Agreement or pay-as-you-go, and Marketplace for a third party).
PLATFORM_PUBLISHERS = frozenset({"microsoft", "azure"})
COPIES = frozenset({"azureactivity", "azuremetrics"})  # the tables that hold a copy of the Activity Log and a copy of the metrics: neither is a log of the resource
# What reads which: the types of the alert rules, whose firing the history of the alerts counts. The list says what to read, never what counts as waste.
ALERT_RULES = frozenset({"microsoft.insights/scheduledqueryrules", "microsoft.insights/metricalerts", "microsoft.insights/activitylogalerts", "microsoft.alertsmanagement/smartdetectoralertrules"})
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._:/()-]{0,62}")  # what a meter, a table or an operation may be called to reach an agent: the alphabet of a name of a measurement
TABLE = re.compile(r"[A-Za-z][A-Za-z0-9]{0,62}")
OPERATION = re.compile(r"[A-Za-z][A-Za-z0-9._:/-]{0,62}")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
SERIES_NAME = re.compile(r".{1,90} by [A-Za-z][A-Za-z0-9]{0,40}")  # the name of a series of a parent's metric: `<metric> by <dimension>`
RULE_BLOCKED = frozenset({BILL, LOGS, ALERTS})  # the sources that a rule never names: they are evidence for a reader and no material for a rule, and a label that was numbered in one resource has to match in no other
# The two reads of the logs of one resource, as texts that code made (the id of the resource and the window are the only things that vary, and neither is in the text): the rows of every table by day,
# and the rows of the diagnostic logs by operation. The first line is the marker that the audit of the queries of the app looks for.
LOG_TABLES = "// meternaut:signals-logs\nunion *\n| summarize n = count() by Type, day = bin(TimeGenerated, 1d)"
LOG_OPERATIONS = ("// meternaut:signals-operations\nAzureDiagnostics\n| summarize n = count() by operation = tostring(column_ifexists('OperationName', ''))\n"
                  f"| top {MAX_OPERATIONS} by n desc")
TIME_UNIT = re.compile(r"\b(?:hours?|hrs?|days?|months?|years?|weeks?)\b|/(?:h|hr|mo|month|day)\b")  # a unit that has a time in it: a charge for something that exists
COUNT_UNIT = re.compile(r"(?:\d[\d,]*)?\s?(?:k|m|thousand|million|billion)")  # a count of operations, messages or requests: 1M, 10K
DATA_UNIT = re.compile(r"\d[\d,]*\s?(?:[kmgtp]i?b|bytes?)")  # a quantity of data: 1 GB


def measure(value: float) -> int | float | None:
    """A number as the answers of the tools give it: a whole number as it is, any other with six significant digits, so that a small value is never rounded to zero (cases/toolbox.py _measure)."""
    if not math.isfinite(value):
        return None
    if value == int(value) and abs(value) < 1e15:
        return int(value)
    return float(f"{value:.6g}")


def unit_kind(unit: object) -> str:
    """What a quantity of the bill measures, from the unit that the bill gives and from nothing else: `capacity` when the unit has an hour, a day or a month in it (a charge for something that exists or
    for a size that was provisioned), `volume` for a count of operations or a quantity of data, `unknown` for any other unit, a bare number included."""
    text = " ".join(str(unit or "").lower().split())
    if not text:
        return UNKNOWN
    if TIME_UNIT.search(text):
        return CAPACITY
    return VOLUME if DATA_UNIT.fullmatch(text) or COUNT_UNIT.fullmatch(text) else UNKNOWN


def label_of(text: object, *, platform: bool = True, pattern: "re.Pattern[str]" = LABEL) -> str:
    """The words of a meter, a table or an operation as an agent may be shown them: the text when its source is the platform's own and it fits the plain alphabet of a name, else `other`. Syntax does not
    show who wrote a text, so a source that a company or a customer writes in is `other` whatever it says."""
    value = " ".join(text.split()) if isinstance(text, str) else ""
    return value if platform and value and pattern.fullmatch(value) else OTHER


def is_flat(values: Sequence[float]) -> bool:
    """Whether the quantity is the same on every observed day after the first, on at least FLAT_DAYS days, to the rounding of the source, and above nothing: the first day may be a part of a day, a
    quantity of nothing after it is use that stopped, and neither is a charge that repeats."""
    if len(values) < FLAT_DAYS:
        return False
    rest = values[1:]
    return rest[0] > 0 and all(math.isclose(value, rest[0], rel_tol=1e-6, abs_tol=1e-9) for value in rest)


def word_of(source: str | None, total: float | None, observed: int, flat: bool = False) -> str:
    """The word of a signal. A number above nothing is `nonzero`, or `flat` when it repeats every day. Nothing is a measured zero (`silent`, or `short` for fewer than MEASURED_DAYS days) only for a
    platform metric, of the resource or of its parent, which is the one source that reports a zero; for any other source it is `absent`, which backs nothing. A signal with no number is `unread`."""
    if total is None:
        return UNREAD
    if total > 0:
        return FLAT if flat else NONZERO
    if source in (None, PARENT):
        return SILENT if observed >= MEASURED_DAYS else SHORT
    return ABSENT


def _numbers(totals: Iterable[object]) -> list[float]:
    return [float(total) for total in totals if isinstance(total, (int, float)) and not isinstance(total, bool) and math.isfinite(total)]


def shows_use(source: object, kind: object, totals: Iterable[object]) -> bool:
    """Whether a measurement shows that something used the resource, from its source and kind: a platform metric, of the resource or of its parent, when a total is not nil; the bill only when the
    quantity is a volume; the alert history when the rule fired; the logs never, because rows may be a poll or a management call. The unit of a charge for capacity changes with the size and says
    nothing of use."""
    numbers = _numbers(totals)
    if source == BILL:
        return kind == VOLUME and any(number > 0 for number in numbers)
    if source == LOGS:
        return False
    if source == ALERTS:
        return any(number > 0 for number in numbers)
    return any(number != 0 for number in numbers)


def backs_no_use(source: object) -> bool:
    """Whether a measurement can back a claim of no use: only a platform metric of the resource (no source) or of its parent, when it is a measured zero (cases/investigate.py _quiet)."""
    return source is None or source == PARENT


def is_series_name(name: object) -> bool:
    """Whether a name of a measurement has the form of a series of the metrics of a parent (`<metric> by <dimension>`): a pattern that compares one needs it read first (Toolbox.hold_series)."""
    return isinstance(name, str) and SERIES_NAME.fullmatch(name) is not None


def is_alert_rule(resource_type: object) -> bool:
    return isinstance(resource_type, str) and resource_type.strip().lower() in ALERT_RULES


def parent_of(resource_id: object) -> str | None:
    """The id of the resource that keeps this one below it (a type and a name more in its path), or None for a resource of the top: the id without its last two segments, when two or more pairs of a type
    and a name follow the namespace of the provider."""
    if not isinstance(resource_id, str):
        return None
    parts = resource_id.strip().split("/")
    lowered = [part.lower() for part in parts]
    if "providers" not in lowered:
        return None
    rest = parts[lowered.index("providers") + 2:]
    return "/".join(parts[:-2]) if len(rest) >= 4 and len(rest) % 2 == 0 else None


def bill_window(today: dt.date) -> tuple[dt.date, dt.date]:
    """The days of the bill that a signal reads: WINDOW_DAYS days that end BILL_LAG_DAYS days before the day of the read."""
    end = today - dt.timedelta(days=BILL_LAG_DAYS)
    return end - dt.timedelta(days=WINDOW_DAYS - 1), end


def closed_window(today: dt.date) -> tuple[dt.date, dt.date]:
    """The closed days that the logs, the alert history and the metrics are read over: WINDOW_DAYS days that end yesterday."""
    end = today - dt.timedelta(days=1)
    return end - dt.timedelta(days=WINDOW_DAYS - 1), end


def trimmed(start: dt.date, end: dt.date, created: dt.date | None) -> tuple[dt.date, dt.date]:
    """The window that starts no earlier than the day that the resource was made, so that a resource made again under the same id does not take the lines of the one before it."""
    return (created, end) if created is not None and start < created <= end else (start, end)


@dataclass
class Signal:
    """One signal of one resource. `total`, `low`, `high` and `average` are as the answers show them (`measure`), None when the source gave no number; `observed` is the days of the window on which the
    source observed the resource, and `days` is the length of the window."""

    name: str
    source: str
    word: str
    total: float | None = None
    low: float | None = None
    high: float | None = None
    average: float | None = None
    observed: int = 0
    days: int = WINDOW_DAYS
    unit: str | None = None
    kind: str | None = None
    flat: bool = False
    start: str | None = None
    end: str | None = None
    peers_with: int | None = None
    peers_of: int | None = None
    aggregation: str | None = None

    @property
    def shows_use(self) -> bool:
        return shows_use(self.source, self.kind, [self.total])

    def summary(self) -> dict:
        """The numbers that the investigation keeps of a measurement (cases/toolbox.py _record_metric)."""
        return {"total": self.total, "max": self.high, "average": self.average, "days_with_data": self.observed}

    def extras(self) -> dict:
        """What a measurement of a signal holds beside the numbers of a metric: where it came from, what it measures, the word, the window and the peers."""
        return {key: value for key, value in (("min", self.low), ("source", self.source), ("kind", self.kind), ("word", self.word), ("flat", self.flat), ("start", self.start), ("end", self.end),
                                              ("peers_with", self.peers_with), ("peers_of", self.peers_of), ("aggregation", self.aggregation)) if value is not None or key in ("source", "word")}


def carried(record: object) -> dict:
    """The keys of a signal that a record of the evidence holds, checked once more: a word, a source or a kind of the lists, a flag, a number, a date, and nothing else. An empty dict for a measurement
    of a platform metric of the resource."""
    if not isinstance(record, Mapping) or record.get("source") not in SOURCES:
        return {}
    found: dict = {"source": record["source"]}
    for key, allowed in (("kind", KINDS), ("word", WORDS)):
        if record.get(key) in allowed:
            found[key] = record[key]
    if isinstance(record.get("flat"), bool):
        found["flat"] = record["flat"]
    for key in ("start", "end"):
        if isinstance(record.get(key), str) and DAY.fullmatch(record[key]):
            found[key] = record[key]
    for key in ("peers_with", "peers_of"):
        if isinstance(record.get(key), int) and not isinstance(record.get(key), bool) and 0 <= record[key] < 1_000_000:
            found[key] = record[key]
    if isinstance(record.get("min"), (int, float)) and not isinstance(record.get("min"), bool) and math.isfinite(record["min"]):
        found["min"] = record["min"]
    if isinstance(record.get("aggregation"), str) and re.fullmatch(r"[a-z]{3,10}", record["aggregation"]):
        found["aggregation"] = record["aggregation"]
    return found


def name_of(prefix: str, label: str, taken: set[str]) -> str:
    """The name of a signal: its source word, a space and the label, at most MAX_NAME characters (the label is cut, the source word never), and not one that this resource has already: a second `other`
    of a source is numbered."""
    base = f"{prefix} {label}".strip()[:MAX_NAME]
    name, number = base, 2
    while name in taken:
        suffix = f" {number}"
        name, number = base[:MAX_NAME - len(suffix)] + suffix, number + 1
    taken.add(name)
    return name


def _figures(values: Sequence[float]) -> tuple[float | None, float | None, float | None, float | None]:
    """The total, the lowest, the highest and the mean of the daily values, as the answers show them."""
    if not values:
        return None, None, None, None
    total = math.fsum(values)
    return measure(total), measure(min(values)), measure(max(values)), measure(total / len(values))


class BillLine(NamedTuple):
    """One line of the bill of one resource for one day and one meter, as Cost Management gives it: the quantity is None when it gave none, which is unknown and never 0."""

    day: dt.date
    category: str
    subcategory: str
    meter: str
    unit: str
    publisher: str
    quantity: float | None
    cost: float


def meter_key(line: "BillLine | Sequence[str]") -> tuple[str, str, str, str, str]:
    """What a meter is, for the lines of the bill and for the peers: its category, subcategory, name, unit and the publisher type of its line."""
    if isinstance(line, BillLine):
        return (line.category, line.subcategory, line.meter, line.unit, line.publisher)
    category, subcategory, meter, unit, publisher = line
    return (category, subcategory, meter, unit, publisher)


def bill_signals(lines: Iterable[BillLine], start: dt.date, end: dt.date, *, created: dt.date | None = None, peers: "Mapping[tuple, int] | None" = None,
                 cohort: int | None = None, limit: int = MAX_SIGNALS) -> list[Signal]:
    """The signals of the bill of one resource: one for each meter that has a line in the window, the meters whose quantity varies first and then by cost, at most `limit` in all; and, after them, a
    signal with no total for each of the MAX_PEER_METERS meters that most of the peers (`peers`: how many resources of the type have a line for a meter, `cohort`: how many there are) have and that this
    resource lacks, which is `absent`. The observed days are the days on which the resource has a line of any meter; on each of them a meter that has no line has a value of 0. A line with no quantity
    makes its meter `unread`. Only a line of the platform's own publisher gives the name of its meter."""
    first, last = trimmed(start, end, created)
    kept = [line for line in lines if first <= line.day <= last]
    days = sorted({line.day for line in kept})
    window = {"start": first.isoformat(), "end": last.isoformat()}
    meters: dict[tuple, dict] = {}
    for line in kept:
        item = meters.setdefault(meter_key(line), {"daily": {}, "unknown": False, "cost": 0.0})
        item["cost"] += line.cost if isinstance(line.cost, (int, float)) and math.isfinite(line.cost) else 0.0
        if line.quantity is None or not math.isfinite(line.quantity):
            item["unknown"] = True
        else:
            item["daily"][line.day] = item["daily"].get(line.day, 0.0) + line.quantity
    found: list[tuple[bool, float, Signal]] = []
    for key, item in meters.items():
        category, subcategory, meter, unit, publisher = key
        platform = publisher.strip().lower() in PLATFORM_PUBLISHERS
        shown = {"unit": " ".join(unit.split())[:24] if platform and unit.strip() else None, "kind": unit_kind(unit), "peers_with": None if peers is None else peers.get(key, 0), "peers_of": cohort}
        if item["unknown"]:
            found.append((False, -item["cost"], Signal(label_of(meter, platform=platform), BILL, UNREAD, observed=len(days), **shown, **window)))
            continue
        values = [item["daily"].get(day, 0.0) for day in days]
        total, low, high, average = _figures(values)
        flat = bool(total and total > 0 and is_flat(values))
        signal = Signal(label_of(meter, platform=platform), BILL, word_of(BILL, total, len(days), flat), total, low, high, average, len(days), **shown, flat=flat, **window)
        found.append((flat, -item["cost"], signal))
    found.sort(key=lambda row: (row[0], row[1], row[2].name))
    taken: set[str] = set()
    signals = []
    for _, _, signal in found[:limit]:
        signal.name = name_of("Billed", signal.name, taken)
        signals.append(signal)
    if peers is not None and cohort and len(signals) < limit:
        lacking = sorted(((count, key) for key, count in peers.items() if key not in meters and count > 0), key=lambda item: (-item[0], item[1]))[:MAX_PEER_METERS]
        for count, key in lacking[:limit - len(signals)]:
            category, subcategory, meter, unit, publisher = key
            platform = publisher.strip().lower() in PLATFORM_PUBLISHERS
            signals.append(Signal(name_of("Billed", label_of(meter, platform=platform), taken), BILL, ABSENT, observed=len(days), unit=" ".join(unit.split())[:24] if platform and unit.strip() else None,
                                  kind=unit_kind(unit), peers_with=count, peers_of=cohort, **window))
    return signals


def cohort_counts(rows: Iterable[tuple[str, tuple]], cohort: "set[str] | frozenset[str]") -> tuple[dict[tuple, int], int]:
    """How many resources of the cohort have a line for each meter, from the totals that Cost Management gave for the whole type (resource id in lower case and the key of a meter), and how many billed
    resources are not in the cohort (they no longer exist, or are not in the estate that the run reads)."""
    carriers: dict[tuple, set[str]] = {}
    outside: set[str] = set()
    for resource_id, key in rows:
        if resource_id in cohort:
            carriers.setdefault(key, set()).add(resource_id)
        else:
            outside.add(resource_id)
    return {key: len(ids) for key, ids in carriers.items()}, len(outside)


class LogsRead(NamedTuple):
    """What the logs of one resource gave: the word for them, the signals, what the platform offers and what is on, the rows of the table of the diagnostic logs and the rows that the list of its
    operations covers (so that a reader sees whether the list is all of them), and how many workspaces the caller may not read."""

    word: str
    signals: list[Signal]
    offered: int | None
    on: int | None
    table_rows: int | None
    listed_rows: int | None
    partial: int


def _lowered(values: Iterable[object]) -> set[str]:
    return {str(value).strip().lower() for value in values if isinstance(value, str) and value.strip()}


def log_categories(categories: Iterable[Mapping]) -> int:
    """How many categories of logs the platform offers for a resource: the items of the list of its diagnostic settings categories whose type is Logs."""
    return len({str(item.get("name") or "").lower() for item in categories if isinstance(item, Mapping) and isinstance(item.get("properties"), Mapping)
                and str(item["properties"].get("categoryType") or "").lower() == "logs" and item.get("name")})


def log_settings(settings: Iterable[Mapping]) -> tuple[int, set[str]]:
    """What the diagnostic settings of a resource send to a workspace: the number of categories or groups of logs that are on, and the ids (lower case) of the workspaces that they go to. A setting that
    sends no log to a workspace is not counted."""
    on: set[str] = set()
    workspaces: set[str] = set()
    for item in settings:
        properties = item.get("properties") if isinstance(item, Mapping) and isinstance(item.get("properties"), Mapping) else {}
        workspace = str(properties.get("workspaceId") or "").strip().lower()
        enabled = {str(log.get("category") or log.get("categoryGroup") or "").lower() for log in properties.get("logs") or [] if isinstance(log, Mapping) and log.get("enabled") is True}
        enabled.discard("")
        if workspace and enabled:
            on |= enabled
            workspaces.add(workspace)
    return len(on), workspaces


def _count(value: object) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0 else 0


def has_diagnostics(rows: Iterable[Mapping]) -> bool:
    """Whether the rows of a resource by table hold rows of the table of the diagnostic logs, whose rows are then counted by operation (LOG_OPERATIONS)."""
    return any(isinstance(row, Mapping) and str(row.get("Type") or "").strip().lower() == "azurediagnostics" and _count(row.get("n")) > 0 for row in rows)


def logs_read(offered: int | None, on: int, workspaces: "set[str] | frozenset[str]", answer: "tuple[Sequence[Mapping], Mapping | None] | None", operations: "Sequence[Mapping] | None",
              start: dt.date, end: dt.date, *, refused: bool = False) -> LogsRead:
    """The logs of one resource, from what its diagnostic settings and their categories say and from the answer of the query by resource (`answer`: the rows by table and day, and the permissions that the
    answer lists; None when the read failed). `no-logs` when the platform offers no category or no setting sends logs to a workspace; `unread` when the read failed or ran out of time; `not-visible`
    when it was refused or when the workspaces that the settings name are not among those that the caller may read, and no row was seen; `none-found` when they may be read and hold no row of the
    resource; and `rows` otherwise. The copy of the Activity Log and the copy of the metrics are no logs of the resource. A log signal is never a zero and never shows use."""
    if offered == 0 or not workspaces:
        return LogsRead(NO_LOGS, [], offered, on, None, None, 0)
    if refused:
        return LogsRead(NOT_VISIBLE, [], offered, on, None, None, 0)
    if answer is None:
        return LogsRead(UNREAD, [], offered, on, None, None, 0)
    rows, permissions = answer
    listed_workspaces = permissions.get("workspaces") if isinstance(permissions, Mapping) else None
    readable = {str(item.get("resourceId") or "").strip().lower() for item in listed_workspaces if isinstance(item, Mapping)} if isinstance(listed_workspaces, list) else None
    denied = len(set(workspaces) - readable) if readable is not None else 0
    first, last = start, end
    by_table: dict[str, dict[dt.date, int]] = {}
    for row in rows:
        table, day, count = str(row.get("Type") or "").strip(), str(row.get("day") or "")[:10], _count(row.get("n"))
        if not table or table.lower() in COPIES or not DAY.fullmatch(day):
            continue
        try:
            moment = dt.date.fromisoformat(day)
        except ValueError:
            continue
        if first <= moment <= last:
            by_table.setdefault(table, {})[moment] = by_table.setdefault(table, {}).get(moment, 0) + count
    if not by_table:
        return LogsRead(NOT_VISIBLE if readable is not None and denied == len(workspaces) else NONE_FOUND, [], offered, on, None, None, denied)
    days = sorted({day for counts in by_table.values() for day in counts})
    window = {"start": first.isoformat(), "end": last.isoformat()}
    taken: set[str] = set()
    signals: list[Signal] = []
    ranked = sorted(by_table.items(), key=lambda item: (-sum(item[1].values()), item[0]))
    for table, counts in ranked[:MAX_TABLES]:
        platform = not table.lower().endswith("_cl")
        values = [float(counts.get(day, 0)) for day in days]
        total, low, high, average = _figures(values)
        flat = bool(is_flat(values))
        signals.append(Signal(name_of("Logged", label_of(table, platform=platform, pattern=TABLE), taken), LOGS, word_of(LOGS, total, len(days), flat), total, low, high, average, len(days), flat=flat, **window))
    diagnostics = next((counts for table, counts in by_table.items() if table.lower() == "azurediagnostics"), None)
    table_rows = sum(diagnostics.values()) if diagnostics is not None else None
    listed = 0
    for row in (operations or [])[:MAX_OPERATIONS]:
        count = _count(row.get("n"))
        if count <= 0:
            continue
        listed += count
        label = label_of(row.get("operation"), pattern=OPERATION)
        signals.append(Signal(name_of("Logged AzureDiagnostics", label, taken), LOGS, NONZERO, measure(float(count)), observed=len(days), **window))
    return LogsRead(ROWS, signals, offered, on, table_rows, listed if operations is not None else None, denied)


def alert_signal(fired: int | None, start: dt.date, end: dt.date) -> Signal:
    """How often an alert rule fired in the window, from the history of the alerts that Azure keeps for 30 days. Its observed days are 0: the platform does not say on which days a rule was enabled
    and evaluating, a stateful alert can stay open after its instance leaves the history and so stop new ones, and the time of the last change of a rule is rewritten by Azure Policy. A rule that
    fired shows use; a rule that did not fire is `absent`."""
    window = {"start": start.isoformat(), "end": end.isoformat()}
    if fired is None:
        return Signal("Alerts fired", ALERTS, UNREAD, **window)
    total = measure(float(fired))
    return Signal("Alerts fired", ALERTS, word_of(ALERTS, total, 0), total, observed=0, **window)


def dimension_rank(name: object) -> int | None:
    """How well a dimension of a metric may name the parts of a resource, from its name alone: 0 when it ends in ResourceId, 1 when it ends in Id, 2 when it holds the word endpoint, instance or resource,
    3 when it ends in Name, and None for any other, which is not read. The rank only orders the reads of a parent: the series that come back are matched by structure (`series_of`)."""
    text = str(name or "").strip().lower()
    if not text:
        return None
    if text.endswith("resourceid"):
        return 0
    if text.endswith("id"):
        return 1
    if any(word in text for word in ("endpoint", "instance", "resource")):
        return 2
    return 3 if text.endswith("name") else None


def parent_reads(offered: Iterable[tuple[str, mx.Plan, Sequence[str]]]) -> tuple[list[tuple[str, str, mx.Plan]], int]:
    """The reads of the metrics of a parent that are made for its parts: for each metric (its name, the plan that its definition gives and its dimensions) and each dimension that may name a part, one read
    of the metric split by that dimension, over the whole window in one request, so that a plan whose grain is finer than a request holds (MAX_POINTS) is not read. At most MAX_PARENT_READS, the best
    ranked dimension first and then by metric name. Returns the reads and how many were left out, for the grain or for the cap."""
    found: list[tuple[int, str, str, str, mx.Plan]] = []
    left = 0
    for metric, plan, dimensions in offered:
        for dimension in dimensions:
            rank = dimension_rank(dimension)
            if rank is None:
                continue
            if WINDOW_DAYS * 86400 / mx.GRAINS[plan.grain] > mx.MAX_POINTS:
                left += 1
            else:
                found.append((rank, metric.lower(), dimension, metric, plan))
    found.sort(key=lambda item: item[:3])
    return [(item[3], item[2], item[4]) for item in found[:MAX_PARENT_READS]], left + max(0, len(found) - MAX_PARENT_READS)


def series_of(child_id: str, parent_id: str, series: Iterable[tuple[str, object]]) -> list[tuple[str, object]]:
    """The series of a metric of a parent, split by a dimension, that belong to its child: those whose value is the id of the child, or the path below the parent that holds the type of the child and its
    name (`<type>/<name>`). The type is part of the identity and a name alone is not: another child, or a value of another dimension, may carry the same name."""
    below = "/".join(child_id.split("/")[len(parent_id.split("/")):]).lower()
    full = child_id.strip().lower()
    return [(value, points) for value, points in series if str(value).strip().lower() in (full, below) and below.count("/") == 1]


def parent_signal(metric: str, dimension: str, summary: Mapping, unit: str | None, aggregation: str, start: dt.date, end: dt.date) -> Signal:
    """The signal of a series of the metric of a parent that names the resource: a platform metric with the days that it has values, so that every check of a metric applies to it, including `silent`."""
    total, observed = summary.get("total"), int(summary.get("days_with_data") or 0)
    return Signal(f"{metric} by {dimension}"[:MAX_NAME], PARENT, word_of(PARENT, None if total is None else float(total), observed), total, None, summary.get("max"), summary.get("average"), observed,
                  unit=unit, start=start.isoformat(), end=end.isoformat(), aggregation=aggregation)


COLUMNS = ("handle", "signal", "source", "kind", "unit", "total", "min", "max", "avg", "observed", "word", "flat", "peers_with", "peers_of")  # the columns of a table of signals, in order


def cells(handle: str, signal: Signal) -> list:
    """One row of a table of signals, in the order of COLUMNS, with the cells that a signal does not have as None and the trailing ones dropped."""
    row = [handle, signal.name, signal.source, signal.kind, signal.unit, signal.total, signal.low, signal.high, signal.average, signal.observed, signal.word, signal.flat or None, signal.peers_with,
           signal.peers_of]
    while len(row) > 11 and row[-1] is None:
        row.pop()
    return row


def importance(signal: Signal) -> tuple[int, int, int, str]:
    """The order in which the signals of a resource are shown when there are more than an answer holds: what shows use first, then what the review needs most (a measured zero or an absence), then the
    rest, each by its source and its name."""
    return (0 if signal.shows_use else 1, 0 if signal.word in (SILENT, ABSENT) else 1, SOURCES.index(signal.source), signal.name)

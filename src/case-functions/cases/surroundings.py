"""What is around the resources of a finding, read by code with reads only, and said as facts (docs/proposals/35-research-per-finding.md).

A finding names resources that look wasted. A person asks the same questions of them before acting: what is each one connected to, what registers records in it, who writes it, what uses it. This
module reads what Azure states about that, for a whole group at once, and `Result.digest` makes one digest for the facts of a case, under KEY: typed counts, a state and a route for each resource, the
rows of what was read with where it was read, and what could not be read. No model makes it, explains it or sees it. It judges nothing: it never says that a resource is waste, and nothing here drops or
closes a finding. A read that fails is never "none": the fact is unknown, the digest says so, and the state of the resource is unknown.

The kinds that have a module are in MODULES (today the private DNS zone). A module takes the ids of a group and reads in bulk: a few queries of Azure Resource Graph for all of them, one read of the
Activity Log for each resource group, one read of a metric for each resource, inside the budget of reads that the reader holds. Every read is made with the reader identity of the cases app and goes
through the calls that cases/http.py allows (reads and queries only): no role, no host and no write is added (AGENTS.md rules 24 and 29).

Whose words: the rows are in the words of code, and Azure's own text (a name, a tag, a record) is never in them. The tag that a private endpoint writes on the records that it registers is read here for
the guid in it and for nothing else.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Collection, Sequence

from .arm import DNS_ZONE_ID
from .brief import MEASURED_DAYS, SURROUNDINGS as KEY, SURROUNDINGS_VERSION as VERSION, plain
from .impact import READ_ERRORS, WORDS, Reader
from .ownership import NOT_VISIBLE, UNAVAILABLE, WINDOW_DAYS, changes

STAMP = "%Y-%m-%dT%H:%M:%SZ"  # the time of the read, in UTC
ZONES = "microsoft.network/privatednszones"
CHUNK = 40  # the resource ids in one query of Resource Graph
MAX_MEMBERS = 200  # the resources that one digest covers (the case of a group keeps this many ids)
MAX_ADDRESSES = 300  # the addresses that the lookup of records that no endpoint made searches for, in all
MAX_STORED = 12  # the resources of which the digest of a case keeps each one's facts: a record of the store holds 30,000 characters in all, so a group keeps its counts and no list
ADDRESS_CHUNK = 100
MAX_QUERY_READS = 120  # the reads of the metric of queries for one group
QUERY_WORKERS = 8  # the reads of that metric that are made at the same time: one read takes seconds, and Azure Monitor allows far more than this
READS = 250  # the reads of one run or one Watch for this, a query of Resource Graph counting as one
WINDOW = 30  # the days of queries that are read
QUERY_METRIC = "QueryVolume"
STATES = ("live", "empty", "unmatched", "unlinked", "unknown")
STATE_WORDS = {"live": ("is in use by a record or by queries", "are in use by a record or by queries"), "empty": ("holds no record", "hold no record"),
               "unmatched": ("holds records that match nothing that was read", "hold records that match nothing that was read"), "unlinked": ("is linked to no network", "are linked to no network"),
               "unknown": ("could not be read", "could not be read")}
ROUTES = ("where-defined", "look")
POLICY_SCOPE = "AtScopeAboveAndBelow"  # Learn, QueryRequestOptions.AuthorizationScopeFilter: without it a query over subscriptions returns no assignment of a management group above them
CREATOR = re.compile(r"private endpoint .{1,200}? with resource guid ([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I)
ADDRESS = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
LEVELS = (("/providers/microsoft.management/managementgroups/", "management group"), ("/resourcegroups/", "resource group"))
LABELS = {"zones": "the zones themselves", "records": "their records", "endpoints": "the private endpoints", "addresses": "the addresses of their records", "policy": "the policy assignments",
          "queries": "the queries that were counted", "log": "the Activity Log"}
ALWAYS_UNREAD = ("policy exemptions", "what each policy does")  # what this version does not read about the policies that it names
COMPACT = (("c", "creators"), ("g", "registered"), ("o", "orphaned"), ("a", "others"), ("h", "held"), ("n", "named"), ("m", "above"), ("e", "unenforced"), ("w", "writes"), ("q", "queries"),
           ("u", "unsure"))  # kept in a member when not nil

ZONES_Q = """// meternaut:research-zones
resources
| where type =~ 'microsoft.network/privatednszones'
| where id in~ ({ids})
| project id, recordSets = toint(properties.numberOfRecordSets), links = toint(properties.numberOfVirtualNetworkLinks)"""
RECORDS_Q = """// meternaut:research-records
dnsresources
| where type startswith 'microsoft.network/privatednszones/' and type !~ 'microsoft.network/privatednszones/soa'
| extend marker = indexof(tolower(id), '/privatednszones/')
| extend zone = tolower(substring(id, 0, indexof(id, '/', marker + 17)))
| where zone in ({ids})
| project zone, rtype = tolower(type), creator = tostring(tags.creator), records = properties.records"""
ENDPOINTS_Q = """// meternaut:research-endpoints
resources
| where type =~ 'microsoft.network/privateendpoints'
| project guid = tolower(tostring(properties.resourceGuid))"""
NICS_Q = """// meternaut:research-nics
resources
| where type =~ 'microsoft.network/networkinterfaces'
| mv-expand config = properties.ipConfigurations
| extend address = tostring(config.properties.privateIPAddress)
| where address in ({addresses})
| project address"""
BALANCERS_Q = """// meternaut:research-balancers
resources
| where type =~ 'microsoft.network/loadbalancers'
| mv-expand config = properties.frontendIPConfigurations
| extend address = tostring(config.properties.privateIPAddress)
| where address in ({addresses})
| project address"""
POLICY_Q = """// meternaut:research-policy
policyresources
| where type =~ 'microsoft.authorization/policyassignments'
| where tostring(properties.parameters) has 'privatednszones'
| project scope = tostring(properties.scope), enforcement = tostring(properties.enforcementMode), parameters = tostring(properties.parameters)"""
POLICY_SEEN_Q = """// meternaut:research-policy-seen
policyresources
| where type =~ 'microsoft.authorization/policyassignments'
| summarize total = count(), aboveSubscription = countif(tolower(tostring(properties.scope)) startswith '/providers/microsoft.management/managementgroups/')"""


def member_key(resource_id: str) -> str:
    """The short key of a resource in a digest: ten hexadecimal characters of its lower-case id, so that a digest of a group stays small and holds no name."""
    return hashlib.sha1(resource_id.strip().lower().encode("utf-8")).hexdigest()[:10]


def _quoted(items: Sequence[str]) -> str:
    return ", ".join(f"'{item}'" for item in items)


def _chunks(items: Sequence[str], size: int) -> list[list[str]]:
    return [list(items[start:start + size]) for start in range(0, len(items), size)]


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _level(scope: str) -> str:
    text = scope.strip().lower()
    return next((word for part, word in LEVELS if part in text), "subscription" if re.fullmatch(r"/subscriptions/[^/]+", text) else "other")


class Context:
    """The reads of one run or one Watch for this, inside one budget of reads (the reader's), and what they kept so that nothing is read twice. `stop` says that no time is left for reads that can be left
    out (the metric of queries): they are then not read, and the digest says so."""

    def __init__(self, reader: Reader, own: Collection[str] = (), stop: Callable[[], bool] | None = None) -> None:
        self.reader = reader
        self.own = {text.lower() for text in own if text}
        self.stop = stop or (lambda: False)
        self.logs: dict[tuple[str, str], tuple[list[dict] | None, bool]] = {}
        self.endpoints: set[str] | None | bool = False  # the guids of the private endpoints that were read: False when not read yet, None when the read failed
        self.policy_seen: dict | None | bool = False  # what the policy assignments that this access sees amount to: False when not read yet, None when the read failed

    def now(self) -> dt.datetime:
        return self.reader.now


class Result:
    """What one research came to for a group of resources of one kind: what each resource has, and what could not be read. `digest` makes the digest of the facts of a case for some of them."""

    def __init__(self, kind: str, members: dict[str, dict], unread: list[str], context: dict, read_at: str, reads: int) -> None:
        self.kind, self.members, self.unread, self.context, self.read_at, self.reads = kind, members, unread, context, read_at, reads

    def digest(self, ids: Sequence[str], total: int | None = None) -> dict:
        """The digest for the resources `ids` (those of a case): the facts of each, how many are in each state and on each route, the sentences and rows that a page shows, and what was not read. `total`
        is how many resources the case stands for, when more than the digest covers."""
        keys = {resource_id.strip().lower(): member_key(resource_id) for resource_id in ids}
        found = {key: self.members[key] for key in keys.values() if key in self.members}
        count = max(total or 0, len(keys))
        states = Counter(member["s"] for member in found.values())
        states["unknown"] += len(keys) - len(found)
        routes = Counter(member["r"] for member in found.values())
        unread = list(self.unread)
        if len(keys) > len(found):
            unread.append(f"{_count(len(keys) - len(found), 'resource', 'resources')} that {'was' if len(keys) - len(found) == 1 else 'were'} not researched")
        if count > len(keys):
            unread.append(f"{_count(count - len(keys), 'resource', 'resources')} beyond the first {len(keys)}")
        return {"v": VERSION, "readAt": self.read_at, "kind": self.kind, "count": count, "complete": not unread, "states": {state: states[state] for state in STATES if states[state]},
                "routes": {route: routes[route] for route in ROUTES if routes[route]}, "lines": _lines(count, states, routes), "rows": _rows(found),
                "unchecked": [plain(text, 160) for text in unread][:8], "members": found if len(found) <= MAX_STORED else {}, "reads": self.reads}


# -- reading ---------------------------------------------------------------------------------------------------------------------------------------

def _rows_of(ctx: Context, failed: dict[str, str], what: str, query: str, **options: object) -> tuple[list[dict], bool]:
    """The rows of one query of Resource Graph, and whether the read worked: a read that failed puts its word in `failed` (the first one of a kind stays) and gives no row."""
    own: dict[str, str] = {}
    rows = [row for row in ctx.reader.graph(own, what, query, **options) if isinstance(row, dict)]
    if own:
        failed.setdefault(what, own[what])
    return rows, not own


def _assignments(ctx: Context, failed: dict[str, str], ids: Sequence[str]) -> dict[str, list[tuple[str, bool]]]:
    """For each resource id (lower case) the assignments that name it in their parameters, as (the level that the assignment is at, whether it is enforced). The query asks for the assignments above the
    subscriptions too (POLICY_SCOPE). An assignment says that a policy names the resource, and nothing more: what the policy does, and its exemptions, are not read."""
    named: dict[str, list[tuple[str, bool]]] = {resource_id.lower(): [] for resource_id in ids}
    rows, _ = _rows_of(ctx, failed, "policy", POLICY_Q, authorization_scope=POLICY_SCOPE)
    for row in rows:
        text, level, enforced = str(row.get("parameters") or "").lower(), _level(str(row.get("scope") or "")), str(row.get("enforcement") or "").lower() != "donotenforce"
        for resource_id in named:
            if re.search(re.escape(resource_id) + r"(?![a-z0-9._()~-])", text):  # the whole id: a zone whose name only begins like this one's is not this one
                named[resource_id].append((level, enforced))
    return named


def _policy_seen(ctx: Context, failed: dict[str, str]) -> dict | None:
    """How many assignments this access sees, and how many of them are above the subscriptions: once for the run. None when the read failed."""
    if ctx.policy_seen is False:
        rows, ok = _rows_of(ctx, failed, "policy", POLICY_SEEN_Q, authorization_scope=POLICY_SCOPE)
        ctx.policy_seen = {"total": _int(rows[0].get("total")) or 0, "above": _int(rows[0].get("aboveSubscription")) or 0} if ok and rows else None
    if ctx.policy_seen is None:
        failed.setdefault("policy", UNAVAILABLE)
    return ctx.policy_seen or None


def _writes(ctx: Context, failed: dict[str, str], ids: Sequence[str]) -> tuple[dict[str, dict[str, int]], bool]:
    """What the Activity Log shows of the writes to each resource in the last WINDOW_DAYS, as counts by who made them (an application, a person, Meternaut's own identity), read once for each resource
    group of the resources, and whether every page of every group was read."""
    by_group: dict[tuple[str, str], list[str]] = {}
    for resource_id in ids:
        found = re.fullmatch(r"/subscriptions/([0-9a-fA-F-]{36})/resourceGroups/([^/]+)/.+", resource_id.strip(), re.I)
        if found is not None:
            by_group.setdefault((found.group(1).lower(), found.group(2).lower()), []).append(resource_id.strip().lower())
    counts: dict[str, dict[str, int]] = {resource_id.strip().lower(): {"application": 0, "person": 0, "own": 0} for resource_id in ids}
    whole = True
    for (subscription, group), members in by_group.items():
        if (subscription, group) not in ctx.logs:
            now = ctx.now()
            read = ctx.reader.read(failed, "log", lambda: ctx.reader.arm.activity_events(subscription, now - dt.timedelta(days=WINDOW_DAYS), now, group=group, max_pages=3))
            ctx.logs[(subscription, group)] = (read[0], bool(read[1])) if read is not None else (None, False)
        events, complete = ctx.logs[(subscription, group)]
        if events is None:
            failed.setdefault("log", UNAVAILABLE)
            whole = False
            continue
        whole = whole and complete
        for member in members:
            mine = [event for event in events if isinstance(event, dict) and str(event.get("resourceId") or "").lower() == member]
            for _, caller in changes(mine):
                counts[member]["person" if "@" in caller else "own" if caller.lower() in ctx.own else "application"] += 1
    return counts, whole


def _queries(points: Sequence[object]) -> str:
    """What the metric of queries counted for a zone: "some" when any day shows a count, "zero" when every reading is nil on at least MEASURED_DAYS days, and "unmeasured" for everything else: no
    data, a few days and a read that failed show nothing (the rule of cases/impact.py and cases/brief.py measured_zero)."""
    totals = [point.total for point in points if getattr(point, "total", None) is not None]
    days = sum(1 for point in points if any(getattr(point, name, None) is not None for name in ("total", "maximum", "average")))
    if any(total > 0 for total in totals):
        return "some"
    return "zero" if totals and all(total == 0 for total in totals) and days >= MEASURED_DAYS else "unmeasured"


def _read_queries(arm: object, resource_id: str, start: dt.datetime, end: dt.datetime) -> tuple[list, str]:
    """One read of the metric of queries (it runs in a pool of threads): its points, or the word of why it failed."""
    try:
        return arm.metrics(resource_id, QUERY_METRIC, start, end)[1], ""  # type: ignore[attr-defined]
    except READ_ERRORS as error:
        return [], NOT_VISIBLE if getattr(error, "status", None) in (401, 403) else UNAVAILABLE


def _state(fact: dict) -> str:
    """The state of one zone from its facts. A count of queries shows use whatever else is known. A zone that was not read, or that a needed read failed for, is unknown and never anything else."""
    if not fact["read"] or fact["links"] is None or fact["records"] is None:
        return "unknown"
    if fact["queries"] == "some":
        return "live"
    if fact["unsure"]:
        return "unknown"
    if fact["links"] == 0:
        return "unlinked"
    if fact["records"] == 0:
        return "empty"
    return "live" if fact["registered"] or fact["held"] else "unmatched"


def _zones(ctx: Context, ids: Sequence[str]) -> Result:
    """The research of a group of private DNS zones: each zone's own counts of record sets and linked networks, its records and whether the private endpoint that made each of them is there, where a
    record was made by no endpoint whether a network interface or a load balancer holds its address, the policy assignments that name it, who wrote it, and the queries that were counted."""
    failed: dict[str, str] = {}
    ids = [resource_id.strip().lower() for resource_id in ids if DNS_ZONE_ID.fullmatch(resource_id.strip())][:MAX_MEMBERS]
    zones = {resource_id: {"read": False, "links": None, "sets": None, "records": None, "creators": [], "others": [], "unsure": False, "queries": "unmeasured"} for resource_id in ids}
    for chunk in _chunks(ids, CHUNK):
        rows, _ = _rows_of(ctx, failed, "zones", ZONES_Q.format(ids=_quoted(chunk)))
        for row in rows:
            found = zones.get(str(row.get("id") or "").lower())
            if found is not None:
                found.update(read=True, links=_int(row.get("links")), sets=_int(row.get("recordSets")))
    for zone in zones.values():
        zone["records"] = max(zone["sets"] - 1, 0) if zone["sets"] is not None else None  # one record set of a zone is the start of authority
    for chunk in _chunks([resource_id for resource_id, zone in zones.items() if (zone["sets"] or 0) > 1], CHUNK):
        rows, ok = _rows_of(ctx, failed, "records", RECORDS_Q.format(ids=_quoted(chunk)))
        if not ok:
            for resource_id in chunk:
                zones[resource_id]["unsure"] = True
            continue
        read = Counter(str(row.get("zone") or "").lower() for row in rows)
        for resource_id in chunk:
            zones[resource_id]["records"] = read[resource_id]
        for row in rows:
            zone = zones.get(str(row.get("zone") or "").lower())
            made = CREATOR.search(str(row.get("creator") or ""))
            if zone is None:
                continue
            if made is not None:
                zone["creators"].append(made.group(1).lower())
            elif str(row.get("rtype") or "").endswith("/a"):
                zone["others"] += [match for record in (row.get("records") if isinstance(row.get("records"), list) else []) if isinstance(record, dict)
                                   for match in ADDRESS.findall(str(record.get("ipv4Address") or ""))]
    if any(zone["creators"] for zone in zones.values()):
        if ctx.endpoints is False:
            rows, ok = _rows_of(ctx, failed, "endpoints", ENDPOINTS_Q)
            ctx.endpoints = {str(row.get("guid") or "") for row in rows if row.get("guid")} if ok else None
        if ctx.endpoints is None:
            failed.setdefault("endpoints", UNAVAILABLE)
            for zone in zones.values():
                zone["unsure"] = zone["unsure"] or bool(zone["creators"])
    wanted = sorted({address for zone in zones.values() for address in zone["others"]})[:MAX_ADDRESSES]
    held: set[str] = set()
    searched = True
    for query in (NICS_Q, BALANCERS_Q) if wanted else ():
        for chunk in _chunks(wanted, ADDRESS_CHUNK):
            rows, ok = _rows_of(ctx, failed, "addresses", query.format(addresses=_quoted(chunk)))
            searched = searched and ok
            held |= {str(row.get("address") or "") for row in rows}
    if not searched:
        for zone in zones.values():
            zone["unsure"] = zone["unsure"] or bool(zone["others"])
    named = _assignments(ctx, failed, ids)
    seen = _policy_seen(ctx, failed)
    writes, whole = _writes(ctx, failed, ids)
    todo = [resource_id for resource_id in ids if zones[resource_id]["read"]][:MAX_QUERY_READS]  # a zone that Resource Graph did not return has no queries to ask for
    stopped = sum(1 for resource_id in ids if zones[resource_id]["read"]) - len(todo)
    start, end = ctx.now() - dt.timedelta(days=WINDOW), ctx.now()
    for first in range(0, len(todo), QUERY_WORKERS):
        wave = todo[first:first + QUERY_WORKERS]
        if ctx.stop() or ctx.reader.reads + len(wave) > ctx.reader.max_reads:
            stopped += len(todo) - first
            break
        ctx.reader.reads += len(wave)
        with ThreadPoolExecutor(max_workers=len(wave)) as pool:
            answers = list(pool.map(lambda resource_id: _read_queries(ctx.reader.arm, resource_id, start, end), wave))
        for resource_id, (points, word) in zip(wave, answers):
            if word:
                failed.setdefault("queries", word)
            else:
                zones[resource_id]["queries"] = _queries(points)
    pe = ctx.endpoints if isinstance(ctx.endpoints, set) else set()
    done: dict[str, dict] = {}
    for resource_id, zone in zones.items():
        registered = sum(1 for guid in zone["creators"] if guid in pe)
        applied = writes.get(resource_id, {}).get("application", 0)
        fact = {"read": zone["read"], "links": zone["links"], "records": zone["records"], "creators": len(zone["creators"]), "registered": registered,
                "orphaned": len(zone["creators"]) - registered if isinstance(ctx.endpoints, set) else 0, "others": len(zone["others"]),
                "held": sum(1 for address in zone["others"] if address in held), "named": len(named.get(resource_id, [])), "writes": applied, "queries": zone["queries"], "unsure": zone["unsure"],
                "above": int(any(level == "management group" for level, _ in named.get(resource_id, []))), "unenforced": sum(1 for _, enforced in named.get(resource_id, []) if not enforced)}
        done[member_key(resource_id)] = {"s": _state(fact), "r": "where-defined" if fact["named"] or applied else "look", "l": fact["links"], "k": fact["records"],
                                         **{short: fact[name] for short, name in COMPACT if fact[name] not in (0, False, None, "unmeasured")}}
    unread = [f"{LABELS[what]} ({WORDS.get(word, word)})" for what, word in failed.items()]
    if seen is not None and seen["above"] == 0:
        unread.append("policy assignments above the subscriptions (none was returned)")
    unread += list(ALWAYS_UNREAD)
    if stopped:
        unread.append(f"the queries of {_count(stopped, 'zone', 'zones')}")
    if not whole and "log" not in failed:
        unread.append("the Activity Log (read in part)")
    missing = sum(1 for zone in zones.values() if not zone["read"])
    if missing:
        unread.append(f"{_count(missing, 'zone', 'zones')} that Resource Graph did not return")
    if any(guid not in pe for zone in zones.values() for guid in zone["creators"]) and isinstance(ctx.endpoints, set):
        unread.append("private endpoints in subscriptions that this access does not read")
    return Result(ZONES, done, list(dict.fromkeys(unread)), {}, ctx.now().strftime(STAMP), ctx.reader.reads)


# -- saying ----------------------------------------------------------------------------------------------------------------------------------------

def _lines(count: int, states: Counter, routes: Counter) -> list[str]:
    parts = [f"{states[state]} {STATE_WORDS[state][0 if states[state] == 1 else 1]}" for state in STATES if states[state]]
    lines = [f"Of the {count}: {', '.join(parts)}."] if parts else []
    where = routes["where-defined"]
    lines.append(f"{where} of {count} {'is' if where == 1 else 'are'} named by a policy assignment or written by an application. {count - where} {'is' if count - where == 1 else 'are'} named by none."
                 if where else f"None of the {count} is named by a policy assignment or written by an application.")
    return [plain(line, 240) for line in lines]


def _total(members: dict[str, dict], key: str) -> int:
    return sum(member[key] for member in members.values() if isinstance(member.get(key), int) and not isinstance(member.get(key), bool))


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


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


# -- the registry ----------------------------------------------------------------------------------------------------------------------------------

MODULES: dict[str, Callable[[Context, Sequence[str]], Result]] = {ZONES: _zones}


def has_module(kind: object) -> bool:
    """Whether a kind of resource has a module here."""
    return isinstance(kind, str) and kind.strip().lower() in MODULES


def analyse(ctx: Context, kind: object, ids: Sequence[str]) -> Result | None:
    """The research of a group of resources of one kind, or None when the kind has no module. It never raises: a fault of the module is a result that says that nothing was read."""
    module = MODULES.get(kind.strip().lower()) if isinstance(kind, str) else None
    if module is None:
        return None
    try:
        return module(ctx, ids)
    except Exception:  # noqa: BLE001 (this never stops an investigation or a Watch)
        return Result(kind.strip().lower(), {}, [f"everything ({WORDS[UNAVAILABLE]})"], {}, ctx.now().strftime(STAMP), ctx.reader.reads)


def digest_of(facts: object) -> dict | None:
    """The digest that a case keeps in its facts, or None when it holds none of the current shape."""
    found = facts.get(KEY) if isinstance(facts, dict) else None
    return found if isinstance(found, dict) and found.get("v") == VERSION and isinstance(found.get("members"), dict) else None


def read_at(facts: object) -> str:
    """When the digest that a case keeps was read (a stamp), or "" when it holds none."""
    found = digest_of(facts)
    return str(found.get("readAt") or "") if found is not None else ""

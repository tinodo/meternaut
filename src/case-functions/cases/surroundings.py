"""What is around the resources of a finding, read by code with reads only, and said as facts (docs/proposals/35-research-per-finding.md).

A finding names resources that look wasted. A person asks the same questions of them before acting: what is each one connected to, what registers records in it, who writes it, what uses it. This
module reads what Azure states about that, for a whole group at once, and `Result.digest` makes one digest for the facts of a case, under KEY: typed counts, a state and a route for each resource, the
rows of what was read with where it was read, and what could not be read. No model makes it, explains it or sees it. It judges nothing: it never says that a resource is waste, and nothing here drops or
closes a finding. A read that fails is never "none": the fact is unknown, the digest says so, and the state of the resource is unknown.

The kinds that have a module of their own are in MODULES (today the private DNS zone). Every other kind gets the generic read (`_any`, used by the Watch for the open cases of any kind): how old each resource is
and what kind of identity made it and last wrote it, what other resources refer to it, which policy assignments name it, who wrote it in the Activity Log, whether a tag names an owner, and whether another
resource manages it. A module takes the ids of a group and reads in bulk: a few queries of Azure Resource Graph for all of them, one read of the
Activity Log for each resource group, one read of a metric for each resource, inside the budget of reads that the reader holds. Every read is made with the reader identity of the cases app and goes
through the calls that cases/http.py allows (reads and queries only): no role, no host and no write is added (AGENTS.md rules 24 and 29).

Whose words: the rows are in the words of code, and Azure's own text (a name, a tag, a record) is never in them. The tag that a private endpoint writes on the records that it registers is read here for
the guid in it and for nothing else. A tag of a resource is read only to say whether one of the tags that conventionally name an owner is there, and the identity that made a resource is a kind
(person, application, managed identity) and never the identity.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Collection, NamedTuple, Sequence

from .arm import DNS_ZONE_ID, SCOPE_ID
from .brief import MEASURED_DAYS, SURROUNDINGS as KEY, SURROUNDINGS_VERSION as VERSION, plain
from .impact import READ_ERRORS, WORDS, Reader, has_check
from .ownership import NOT_RECORDED, NOT_VISIBLE, OLDER, RECENT_DAYS, UNAVAILABLE, WINDOW_DAYS, changes, history, tag_hints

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
ANY_STATES = ("referenced", "unreferenced", "unknown")
ANY_WORDS = {"referenced": ("is referred to by another resource", "are referred to by another resource"),
             "unreferenced": ("is referred to by no resource that was read", "are referred to by no resource that was read"), "unknown": ("could not be read", "could not be read")}
MAX_REF_READS = 24  # the resources of one group of which what refers to each is searched: one query for each
MAX_TYPES = 3  # the types of the resources that refer to one resource that a row says
OWNER_NAMING = ("owner", "contact", "team", "manager", "createdby")  # the tags (ownership.OWNER_TAGS) that name a person or a team, as against a cost center, a project or an environment
IDENTITY_WORDS = {"person": "a person", "application": "an application", "managed-identity": "a managed identity", "unknown": "an identity of another kind", NOT_RECORDED: "not recorded"}
POLICY_SCOPE = "AtScopeAboveAndBelow"  # Learn, QueryRequestOptions.AuthorizationScopeFilter: without it a query over subscriptions returns no assignment of a management group above them
CREATOR = re.compile(r"private endpoint .{1,200}? with resource guid ([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I)
ADDRESS = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
LEVELS = (("/providers/microsoft.management/managementgroups/", "management group"), ("/resourcegroups/", "resource group"))
LABELS = {"zones": "the zones themselves", "records": "their records", "endpoints": "the private endpoints", "addresses": "the addresses of their records", "policy": "the policy assignments",
          "queries": "the queries that were counted", "log": "the Activity Log", "ages": "the age and the tags of the resources", "refs": "what refers to the resources"}
ALWAYS_UNREAD = ("policy exemptions", "what each policy does")  # what this version does not read about the policies that it names
ANY_UNREAD = (*ALWAYS_UNREAD, "references from subscriptions that this access does not read")  # and what the generic read does not read about what refers to a resource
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
POLICY_NAMED_Q = """// meternaut:research-policy-named
policyresources
| where type =~ 'microsoft.authorization/policyassignments'
| where tostring(properties.parameters) has_any ({ids})
| project scope = tostring(properties.scope), enforcement = tostring(properties.enforcementMode), parameters = tostring(properties.parameters)"""
AGES_Q = """// meternaut:research-ages
resources
| where id in~ ({ids})
| project id, sd = systemData, tags, managed = isnotempty(tostring(managedBy)), made = coalesce(tostring(properties.timeCreated), tostring(properties.creationTime), tostring(properties.createdTime), tostring(properties.creationDate), tostring(properties.CreationDate), tostring(properties.createdDate), tostring(properties.dateCreated), tostring(properties.createdAt))"""
REFS_Q = """// meternaut:research-refs
resources
| where id !~ '{id}'
| where id startswith '{id}/' or tostring(properties) has '{id}'
| summarize n = count() by type, part = id startswith '{id}/'"""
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


class Saying(NamedTuple):
    """How a kind of research says what it found: the states that a resource can be in (the order of its sentences), the sentences of a digest and the rows of what was read."""

    states: tuple[str, ...]
    lines: Callable[[int, Counter, Counter], list[str]]
    rows: Callable[[dict[str, dict]], list[list[str]]]


class Result:
    """What one research came to for a group of resources of one kind: what each resource has, and what could not be read. `digest` makes the digest of the facts of a case for some of them."""

    def __init__(self, kind: str, members: dict[str, dict], unread: list[str], context: dict, read_at: str, reads: int, says: Saying | None = None) -> None:
        self.kind, self.members, self.unread, self.context, self.read_at, self.reads, self.says = kind, members, unread, context, read_at, reads, says

    def digest(self, ids: Sequence[str], total: int | None = None) -> dict:
        """The digest for the resources `ids` (those of a case): the facts of each, how many are in each state and on each route, the sentences and rows that a page shows, and what was not read. `total`
        is how many resources the case stands for, when more than the digest covers. When no resource was read there are no rows: a row of nothing read would say "0 of 0"."""
        says = self.says or ZONE_SAYS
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
        return {"v": VERSION, "readAt": self.read_at, "kind": self.kind, "count": count, "complete": not unread, "states": {state: states[state] for state in says.states if states[state]},
                "routes": {route: routes[route] for route in ROUTES if routes[route]}, "lines": says.lines(count, states, routes), "rows": says.rows(found) if found else [],
                "unchecked": [plain(text, 160) for text in unread][:8], "members": found if len(found) <= MAX_STORED else {}, "reads": self.reads}


# -- reading ---------------------------------------------------------------------------------------------------------------------------------------

def _rows_of(ctx: Context, failed: dict[str, str], what: str, query: str, **options: object) -> tuple[list[dict], bool]:
    """The rows of one query of Resource Graph, and whether the read worked: a read that failed puts its word in `failed` (the first one of a kind stays) and gives no row."""
    own: dict[str, str] = {}
    rows = [row for row in ctx.reader.graph(own, what, query, **options) if isinstance(row, dict)]
    if own:
        failed.setdefault(what, own[what])
    return rows, not own


def _assignments(ctx: Context, failed: dict[str, str], ids: Sequence[str], queries: Sequence[str] | None = None) -> dict[str, list[tuple[str, bool]]]:
    """For each resource id (lower case) the assignments that name it in their parameters, as (the level that the assignment is at, whether it is enforced). The query asks for the assignments above the
    subscriptions too (POLICY_SCOPE). An assignment says that a policy names the resource, and nothing more: what the policy does, and its exemptions, are not read. `queries` are the queries that find the
    assignments to look through: the one that finds those about private DNS zones, unless it is given others (the generic read names the ids)."""
    named: dict[str, list[tuple[str, bool]]] = {resource_id.lower(): [] for resource_id in ids}
    for query in (queries if queries is not None else (POLICY_Q,)):
        rows, _ = _rows_of(ctx, failed, "policy", query, authorization_scope=POLICY_SCOPE)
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


def _events_of(ctx: Context, failed: dict[str, str], ids: Sequence[str]) -> dict[str, tuple[list[dict] | None, bool]]:
    """The events of the Activity Log of each resource (lower case id) in the last WINDOW_DAYS, and whether every page of its resource group was read: the log is read once for each resource group of the
    resources, kept in the context, and a resource gets the events that name it. None when the log of its group could not be read (and `failed["log"]` says so)."""
    by_group: dict[tuple[str, str], list[str]] = {}
    for resource_id in ids:
        found = re.fullmatch(r"/subscriptions/([0-9a-fA-F-]{36})/resourceGroups/([^/]+)/.+", resource_id.strip(), re.I)
        if found is not None:
            by_group.setdefault((found.group(1).lower(), found.group(2).lower()), []).append(resource_id.strip().lower())
    out: dict[str, tuple[list[dict] | None, bool]] = {}
    for (subscription, group), members in by_group.items():
        if (subscription, group) not in ctx.logs:
            now = ctx.now()
            read = ctx.reader.read(failed, "log", lambda: ctx.reader.arm.activity_events(subscription, now - dt.timedelta(days=WINDOW_DAYS), now, group=group, max_pages=3))
            ctx.logs[(subscription, group)] = (read[0], bool(read[1])) if read is not None else (None, False)
        events, complete = ctx.logs[(subscription, group)]
        if events is None:
            failed.setdefault("log", UNAVAILABLE)
        for member in members:
            out[member] = (None, False) if events is None else ([event for event in events if isinstance(event, dict) and str(event.get("resourceId") or "").lower() == member], complete)
    return out


def _writes(ctx: Context, failed: dict[str, str], ids: Sequence[str]) -> tuple[dict[str, dict[str, int]], bool]:
    """What the Activity Log shows of the writes to each resource in the last WINDOW_DAYS, as counts by who made them (an application, a person, Meternaut's own identity), read once for each resource
    group of the resources, and whether every page of every group was read."""
    counts: dict[str, dict[str, int]] = {resource_id.strip().lower(): {"application": 0, "person": 0, "own": 0} for resource_id in ids}
    whole = True
    for member, (events, complete) in _events_of(ctx, failed, ids).items():
        if events is None:
            whole = False
            continue
        whole = whole and complete
        for _, caller in changes(events):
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


def _any(ctx: Context, ids: Sequence[str], kind: str = "") -> Result:
    """The research of resources of any kind: what Resource Graph holds of each (its age, whether another resource manages it, whether a tag names an owner), what refers to each (one query for each, up to
    MAX_REF_READS: another resource that names its id, or a part of it), the policy assignments that name it, and the Activity Log (who made it, who wrote it last, and whether an application wrote it
    in the last WINDOW_DAYS). A resource that Resource Graph does not return has nothing read and is unknown, and so is one whose references could not be searched: the state is `unreferenced` only when
    the search worked and found nothing."""
    failed: dict[str, str] = {}
    ids = list(dict.fromkeys(resource_id.strip().lower() for resource_id in ids if isinstance(resource_id, str) and SCOPE_ID.fullmatch(resource_id.strip()) and "'" not in resource_id))[:MAX_MEMBERS]
    held: dict[str, dict] = {resource_id: {"read": False, "sd": None, "made": None, "tags": None, "managed": False, "refs": None, "parts": None, "types": Counter()} for resource_id in ids}
    for chunk in _chunks(ids, CHUNK):
        rows, _ = _rows_of(ctx, failed, "ages", AGES_Q.format(ids=_quoted(chunk)))
        for row in rows:
            mine = held.get(str(row.get("id") or "").lower())
            if mine is not None:
                mine.update(read=True, sd=row.get("sd"), made=row.get("made"), tags=row.get("tags"), managed=bool(row.get("managed")))
    read = [resource_id for resource_id, mine in held.items() if mine["read"]]
    for resource_id in read[:MAX_REF_READS]:
        rows, ok = _rows_of(ctx, failed, "refs", REFS_Q.format(id=resource_id))
        if ok:
            held[resource_id].update(refs=sum(_int(row.get("n")) or 0 for row in rows if not row.get("part")), parts=sum(_int(row.get("n")) or 0 for row in rows if row.get("part")),
                                     types=Counter({str(row.get("type") or "").lower(): _int(row.get("n")) or 0 for row in rows if not row.get("part") and row.get("type")}))
    named = _assignments(ctx, failed, ids, [POLICY_NAMED_Q.format(ids=_quoted(chunk)) for chunk in _chunks(ids, CHUNK)])
    seen = _policy_seen(ctx, failed)
    logs = _events_of(ctx, failed, ids)
    done: dict[str, dict] = {}
    for resource_id, mine in held.items():
        log, complete = logs.get(resource_id, (None, False))
        applied = sum(1 for _, caller in changes(log or []) if "@" not in caller and caller.lower() not in ctx.own)
        assigned = named.get(resource_id, [])
        member: dict = {"s": "unknown" if not mine["read"] or mine["refs"] is None else "referenced" if mine["refs"] else "unreferenced",
                        "r": "where-defined" if assigned or applied else "look"}
        if mine["read"]:
            past = history(ctx.now(), mine["sd"], mine["made"], log, complete, resource_id)
            member.update(a=past["age_days"], b=past["created_by"], d=past["changed_days"], y=past["changed_by"],
                          o=int(any(key in OWNER_NAMING for key in tag_hints(mine["tags"] if isinstance(mine["tags"], dict) else None))), g=int(bool(mine["managed"])))
            if mine["refs"] is not None:
                member.update(f=mine["refs"], p=mine["parts"], u=dict(mine["types"].most_common(MAX_TYPES)))
        for short, value in (("n", len(assigned)), ("m", int(any(level == "management group" for level, _ in assigned))), ("e", sum(1 for _, enforced in assigned if not enforced)), ("w", applied)):
            if value:
                member[short] = value
        done[member_key(resource_id)] = member
    unread = [f"{LABELS[what]} ({WORDS.get(word, word)})" for what, word in failed.items()]
    if seen is not None and seen["above"] == 0:
        unread.append("policy assignments above the subscriptions (none was returned)")
    unread += list(ANY_UNREAD)
    if len(read) > MAX_REF_READS and "refs" not in failed:
        unread.append(f"what refers to {_count(len(read) - MAX_REF_READS, 'resource', 'resources')} (the first {MAX_REF_READS} were searched)")
    if any(log is not None and not complete for log, complete in logs.values()) and "log" not in failed:
        unread.append("the Activity Log (read in part)")
    if len(read) < len(ids):
        unread.append(f"{_count(len(ids) - len(read), 'resource', 'resources')} that Resource Graph did not return")
    return Result(kind, done, list(dict.fromkeys(unread)), {}, ctx.now().strftime(STAMP), ctx.reader.reads, ANY_SAYS)


# -- saying ----------------------------------------------------------------------------------------------------------------------------------------

def _lines(count: int, states: Counter, routes: Counter) -> list[str]:
    parts = [f"{states[state]} {STATE_WORDS[state][0 if states[state] == 1 else 1]}" for state in STATES if states[state]]
    lines = [f"Of the {count}: {', '.join(parts)}."] if parts else []
    where = routes["where-defined"]
    if routes:  # nothing is said of what names or writes a resource when no resource was read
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
            value = "No resource that was read." if not refs else f"{_count(refs, 'resource', 'resources')}" + (f" ({', '.join(f'{count} {kind}' for kind, count in types.items())})" if types else "") + "."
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


# -- the registry ----------------------------------------------------------------------------------------------------------------------------------

MODULES: dict[str, Callable[[Context, Sequence[str]], Result]] = {ZONES: _zones}


def has_module(kind: object) -> bool:
    """Whether a kind of resource has a module of its own here."""
    return isinstance(kind, str) and kind.strip().lower() in MODULES


def reads(kind: object) -> bool:
    """Whether code reads the surroundings of resources of this kind: a kind with a module of its own, and every other kind with the generic read. The exception is a kind that cases/impact.py checks (the
    private endpoint): its findings are asked about on the digest of that check and by the older detectors, and they stay so."""
    return isinstance(kind, str) and bool(kind.strip()) and (has_module(kind) or not has_check(kind))


def analyse(ctx: Context, kind: object, ids: Sequence[str], *, any_kind: bool = False) -> Result | None:
    """The research of a group of resources of one kind, or None when the kind has no module and `any_kind` is not set (the generic read). It never raises: a fault of the module is a result that says that
    nothing was read."""
    key = kind.strip().lower() if isinstance(kind, str) else ""
    module = MODULES.get(key) or ((lambda ctx, ids: _any(ctx, ids, key)) if any_kind and key else None)
    if module is None:
        return None
    try:
        return module(ctx, ids)
    except Exception:  # noqa: BLE001 (this never stops an investigation or a Watch)
        return Result(key, {}, [f"everything ({WORDS[UNAVAILABLE]})"], {}, ctx.now().strftime(STAMP), ctx.reader.reads, None if key in MODULES else ANY_SAYS)


def digest_of(facts: object) -> dict | None:
    """The digest that a case keeps in its facts, or None when it holds none of the current shape."""
    found = facts.get(KEY) if isinstance(facts, dict) else None
    return found if isinstance(found, dict) and found.get("v") == VERSION and isinstance(found.get("members"), dict) else None


def read_at(facts: object) -> str:
    """When the digest that a case keeps was read (a stamp), or "" when it holds none."""
    found = digest_of(facts)
    return str(found.get("readAt") or "") if found is not None else ""

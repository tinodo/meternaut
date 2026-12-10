"""Read-only calls to Azure Resource Manager and to the Logs query API: Resource Graph, Cost Management, Advisor, management locks, Azure Monitor metrics, the pricing settings of
Microsoft Defender for Cloud, and the reads of the investigation's deeper tools (a Log Analytics workspace, its tables, its usage records and its readers, the deployments of an AI
services account, the diagnostic settings of a resource, the activity log, the DNS records of a private endpoint, the platform's own purchase recommendations).

Nothing here writes. The POSTs ask a question (a query), and `http.Client` refuses every other call. Every read cites the page of Microsoft Learn that it was written from.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import sys
import threading
from typing import Callable, Mapping, NamedTuple, Sequence
from urllib.parse import quote, urlsplit

from .http import AI_ACCOUNT, ARM_HOST, DNS_ZONE, ENDPOINT, GUID, LOG_ANALYTICS_HOST, LOG_ANALYTICS_RESOURCE, NAMESPACE, SCOPE, WORKSPACE, Client, HttpError, Response, retry_after
from .identity import IdentityError
from .metrics import DAILY, GRAINS, MAX_POINTS, MetricPoint, Plan
from .signals import BillLine

ARM = f"https://{ARM_HOST}"
GRAPH_API = "2022-10-01"
COST_API = "2023-11-01"
ADVISOR_API = "2023-01-01"
LOCKS_API = "2016-09-01"
METRICS_API = "2023-10-01"
METRIC_DEFINITIONS_API = "2018-01-01"
SECURITY_API = "2024-01-01"
SUBSCRIPTIONS_API = "2022-12-01"
# Learn, REST reference "Workspaces - Get", "Tables - List By Workspace" and "Saved Searches - List By Workspace" (Log Analytics): 2026-03-01 is the version of all three pages; the first two were
# read in the pilot with 2025-02-01 and with this one.
LOG_ANALYTICS_API = "2026-03-01"
DIAGNOSTIC_API = "2021-05-01-preview"  # Learn, "Diagnostic Settings - List"
WORKBOOKS_API = "2023-06-01"  # Learn, "Workbooks - List By Subscription": the content of a workbook is returned only with canFetchContent=true
SENTINEL_API = "2025-09-01"  # Learn, "Alert Rules - List" (Microsoft Sentinel)
DEPLOYMENTS_API = "2026-09-01"  # Learn, the template reference of Microsoft.CognitiveServices/accounts/deployments lists it as the latest version that is not a preview
ACTIVITY_API = "2015-04-01"  # Learn, "Activity Logs - List"
DNS_GROUPS_API = "2026-01-01"  # Learn, "Private Dns Zone Groups - List" (Microsoft.Network/privateEndpoints/privateDnsZoneGroups)
DNS_RECORDS_API = "2018-09-01"  # Learn, "Record Sets - List By Type" (Microsoft.Network/privateDnsZones, type A)
BENEFITS_API = "2026-06-01"  # Learn, "Benefit Recommendations - List"
RESERVATIONS_API = "2024-08-01"  # Learn, "Reservation Recommendations - List" (Microsoft.Consumption)
# The reads of the capability profile (cases/capability.py), each the first page of a list that holds only what the identity may see, or one read of the price sheet.
BILLING_API = "2024-04-01"  # Learn, "Billing Accounts - List": the billing accounts that a user has access to, each with properties.agreementType
CAPACITY_API = "2022-11-01"  # Learn, "Reservation Order - List": the reservation orders that the user has access to in the current tenant
SAVINGS_PLAN_ORDERS_API = "2026-06-01"  # Learn, "Savings Plan Order - List"
PRICE_SHEET_API = "2026-06-01"  # Learn, "Price Sheet - Get": the price sheet of a subscription, with $top to read one line of it
PROVIDERS_API = "2021-04-01"  # Learn, "Providers - Get": $expand=resourceTypes/aliases adds the property aliases of Azure Policy to each resource type of the provider
ALIAS_BYTES = 12_000_000  # the largest answer of that read that is parsed: the largest namespace of an estate measured 5.5 million
ALIAS_PAGES = 3  # the pages of that answer that are followed: the platform gives it in one
ALIAS_PATHS = 120_000  # the paths that one namespace may hold
ALIAS_PATH = re.compile(r"[A-Za-z0-9_]+(?:\[\*\])?(?:\.[A-Za-z0-9_]+(?:\[\*\])?)*")
TYPE_NAME = re.compile(r"[A-Za-z0-9._-]{1,60}(?:/[A-Za-z0-9._-]{1,60}){0,3}")
NAMESPACE_NAME = re.compile(NAMESPACE)
# Cost Management throttles by the type of the client as well as by the tenant, and a call that names no client type shares the quota of every caller that does not either: in the pilot it got
# HTTP 429 with a wait of 2 to 21 seconds while the same call with this header got 200. The header is described in Microsoft Q&A (learn.microsoft.com/answers/a/8268839) and by the owners
# of the REST specifications (Azure/azure-rest-api-specs issue 24407), and not on a page of the REST reference.
CLIENT_TYPE = "Meternaut"
# A read of Cost Management that is told to wait (HTTP 429, with Retry-After or one of its own x-ms-ratelimit-microsoft.costmanagement-*-retry-after headers) waits as long as it is told, up to
# COST_WAIT_MAX seconds each time, and is made again up to COST_RETRIES times: a read that is still refused after that is an error, and the figure then says that the cost could not be read just now
# (cases/costs.py, FAILED), never a cost of nothing. The pauses stay inside the deadline of the run (http.Client).
COST_RETRIES = 4
COST_WAIT_MAX = 60
MAX_PAGES = 10
MAX_SUBSCRIPTION_NAME = 120  # the characters of the display name of a subscription that the app keeps
SUBSCRIPTION_PAGES = 30  # the pages of the list of subscriptions that are followed, at most
SCOPE_ID = re.compile(SCOPE, re.I)
WORKSPACE_ID = re.compile(WORKSPACE, re.I)
AI_ACCOUNT_ID = re.compile(AI_ACCOUNT, re.I)
ENDPOINT_ID = re.compile(ENDPOINT, re.I)
DNS_ZONE_ID = re.compile(DNS_ZONE, re.I)
GROUP_NAME = re.compile(r"[A-Za-z0-9._()-]{1,90}")
WORKSPACE_GUID = re.compile(GUID)
GROUP_SCOPE = re.compile(r"^(/subscriptions/[^/]+/resourceGroups/[^/]+)", re.I)
RESOURCE_PATH = re.compile(r"/providers/[^/]+/[^/]+/[^/]+", re.I)
DIMENSION = re.compile(r"[A-Za-z][A-Za-z0-9]{0,40}")  # the name of a dimension of a metric, as Azure Monitor gives it
METRIC_TIME = "%Y-%m-%dT%H:%M:%SZ"
METER_DIMENSIONS = ("UsageDate", "MeterCategory", "MeterSubCategory", "Meter", "PricingModel", "ChargeType", "UnitOfMeasure")  # a day, and what a line was billed for
# What the signals of the bill read (cases/signals.py): a day, what a line was billed for, its unit and the publisher type of the line, over the lines of usage only (a purchase or a refund is no use).
SIGNAL_DIMENSIONS = ("UsageDate", "MeterCategory", "MeterSubCategory", "Meter", "UnitOfMeasure", "PublisherType")
SIGNAL_TYPE_DIMENSIONS = ("ResourceId", "MeterCategory", "MeterSubCategory", "Meter", "UnitOfMeasure", "PublisherType")
USAGE_LINES = ("ChargeType", ("Usage",))
# The history of the alerts that fired in a window, counted for each rule (Learn, "Manage your alert instances": alerts are stored for 30 days). The two dates are made by code; no text of the estate is in it.
ALERT_COUNTS = ("// meternaut:signals-alerts\nalertsmanagementresources\n| where type =~ 'microsoft.alertsmanagement/alerts'\n| extend started = todatetime(properties.essentials.startDateTime)\n"
                "| where started >= datetime({start}) and started < datetime({end})\n| summarize fired = count() by rule = tolower(tostring(properties.essentials.alertRule))")
TABLE_FIELDS = ("plan", "retentionInDays", "totalRetentionInDays", "retentionInDaysAsDefault", "totalRetentionInDaysAsDefault", "protectionLevel", "provisioningState")


class CostLine(NamedTuple):
    """The cost of one resource under one service over the period: the resource id in lower case, the service name, the sum and the currency ("" when the
    answer has no currency column)."""

    resource_id: str
    service: str
    amount: float
    currency: str


class ScopeCost(NamedTuple):
    """The cost of one subscription or of one resource group over the period, from every cost line in it: the sum, the currency (None when there are no lines, "mixed" when the lines are in more
    than one), the cost of each service (a line with no service under "Other") and how many rows Cost Management gave. The lines that no resource and no resource group have are in it: a plan of
    Microsoft Defender for Cloud and a purchase are in the subscription's."""

    total: float
    currency: str | None
    services: dict[str, float]
    rows: int


def _bad(what: str) -> HttpError:
    return HttpError(200, f"{what} gave an answer that the app does not understand")


class TooManyPages(HttpError):
    """A Resource Graph result that has more pages than the app reads. It is an HttpError (status 0) as it always was; graph_many tells it from the others."""


class Truncated(HttpError):
    """A Resource Graph result that the platform cut short and offers no further page of: what it holds is not the whole answer, and a count of it would be a guess."""


class TimeUp(HttpError):
    """A read that was not started because the time that its caller set aside for it was used up: nothing was asked of Azure."""


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def cost_query_body(start: dt.date, end: dt.date, dimensions: tuple[str, ...], *, kind: str = "ActualCost", daily: bool = False, usage: bool = False,
                    where: tuple[str, tuple[str, ...]] | None = None, also: tuple[str, tuple[str, ...]] | None = None) -> dict:
    grouping = [{"type": "Dimension", "name": name} for name in dimensions if name != "UsageDate"]
    aggregation = {"totalCost": {"name": "Cost", "function": "Sum"}, **({"totalQuantity": {"name": "UsageQuantity", "function": "Sum"}} if usage else {})}
    dataset: dict[str, object] = {"granularity": "Daily" if daily else "None", "aggregation": aggregation}
    if grouping:
        dataset["grouping"] = grouping
    filters = [{"dimensions": {"name": pair[0], "operator": "In", "values": list(pair[1])}} for pair in (where, also) if pair is not None]
    if filters:
        dataset["filter"] = filters[0] if len(filters) == 1 else {"and": filters}
    return {"type": kind, "timeframe": "Custom", "timePeriod": {"from": f"{start.isoformat()}T00:00:00Z", "to": f"{end.isoformat()}T23:59:59Z"}, "dataset": dataset}


def cost_query_url(subscription: str) -> str:
    return f"{ARM}/subscriptions/{subscription}/providers/Microsoft.CostManagement/query?api-version={COST_API}"


def _utc(moment: dt.datetime) -> dt.datetime:
    return moment.replace(tzinfo=dt.timezone.utc) if moment.tzinfo is None else moment.astimezone(dt.timezone.utc)


def scopes_of(resource_id: str) -> list[str]:
    """The resource itself and its resource group: the two scopes whose locks are asked for one by one."""
    group = GROUP_SCOPE.match(resource_id)
    scopes = [resource_id]
    if group and group.group(1).lower() != resource_id.lower():
        scopes.append(group.group(1))
    return scopes


def _alias_paths(item: object) -> set[tuple[str, ...]]:
    """The property paths of one resource type in the answer of a provider: the default path of each alias and each path that it has (they differ between API versions), as tuples of keys in the
    platform's own spelling, without the array marks and without the first `properties`, which the properties of a resource do not hold (the paths of the envelope, `sku.name`, stay as they are). A
    text that is not a dotted name of letters, digits and underscores is no path."""
    found: set[tuple[str, ...]] = set()
    for alias in (item.get("aliases") if isinstance(item, dict) else None) or []:
        if not isinstance(alias, dict):
            continue
        more = alias.get("paths") if isinstance(alias.get("paths"), list) else []
        for text in (alias.get("defaultPath"), *(path.get("path") for path in more if isinstance(path, dict))):
            if isinstance(text, str) and ALIAS_PATH.fullmatch(text):
                keys = text.replace("[*]", "").split(".")
                found.add(tuple(map(sys.intern, keys[1:] if keys[0].lower() == "properties" and len(keys) > 1 else keys)))
    return found


class Arm:
    def __init__(self, client: Client, token: Callable[[str], str]) -> None:
        self.client, self.token = client, token
        # The cost lines of a subscription for one period are read once for as long as this object lives (a run): the Watch and the tools of the investigation ask for the same lines, and Cost
        # Management is the slowest and the most throttled of the reads. Only a read that succeeded is kept, so a read that failed is made again by the next caller.
        self._lines: dict[tuple[str, dt.date, dt.date], tuple[CostLine, ...]] = {}
        self._line_locks: dict[tuple[str, dt.date, dt.date], threading.Lock] = {}
        self._memo_lock = threading.Lock()
        # The display name of a subscription, asked for once in a run (the list of the subscriptions has it already, and a read of one subscription gives it otherwise): "" when it could not be read.
        self._names: dict[str, str] = {}

    def _headers(self, resource: str = ARM) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(resource)}"}

    def _next(self, link: object, subscription: str, service: str) -> str | None:
        """A next-page link, only when it stays on the same service of the same subscription."""
        if not link:
            return None
        parts = urlsplit(str(link))
        path = parts.path.lower()
        if parts.scheme != "https" or parts.netloc.lower() != ARM_HOST or not path.startswith(f"/subscriptions/{subscription}/".lower()) \
                or f"/providers/{service}/".lower() not in path + "/":
            raise _bad(service)
        return str(link)

    def graph(self, subscription: "str | Sequence[str]", query: str, *, authorization_scope: str | None = None, complete: bool = False) -> list[dict]:
        """The rows of one Resource Graph query in one subscription, or in a list of them (a row names its own subscription in `subscriptionId`), every page of them. `authorization_scope` is the option
        authorizationScopeFilter of the query (Learn, "QueryRequestOptions.AuthorizationScopeFilter"): for the tables of policy and of roles a query over subscriptions returns only what is assigned at them or
        below, unless it asks for what is assigned above them too (AtScopeAboveAndBelow). With `complete` a result that the platform cut short and offers no further page of (`resultTruncated`) is an error,
        Truncated: a caller that counts rows has to know that they are all of them."""
        subscriptions = [subscription] if isinstance(subscription, str) else list(subscription)
        rows: list[dict] = []
        skip = None
        for _ in range(MAX_PAGES):
            options: dict[str, object] = {"resultFormat": "objectArray", "$top": 1000}
            if authorization_scope:
                options["authorizationScopeFilter"] = authorization_scope
            if skip:
                options["$skipToken"] = skip
            body = {"subscriptions": subscriptions, "query": query, "options": options}
            data = self.client.request("POST", f"{ARM}/providers/Microsoft.ResourceGraph/resources?api-version={GRAPH_API}", headers=self._headers(),
                                       body=body, timeout=60).json()
            if not isinstance(data, dict) or not isinstance(data.get("data"), list):
                raise _bad("Resource Graph")
            rows += [row for row in data["data"] if isinstance(row, dict)]
            skip = data.get("$skipToken")
            if not skip:
                if complete and str(data.get("resultTruncated", "")).strip().lower() == "true":
                    raise Truncated(200, "Resource Graph cut the result short and gave no further page")
                return rows
        raise TooManyPages(0, f"Resource Graph returned more than {MAX_PAGES} pages")

    def graph_many(self, subscriptions: Sequence[str], query: str, *, authorization_scope: str | None = None, complete: bool = False) -> list[dict]:
        """The rows of one query across several subscriptions, from one query for all of them: Learn recommends grouping subscriptions (fewer than 300 in a group) over a query for
        each one, because a group costs less of the quota (the quota is 15 queries in 5 seconds, and a page of a result is a query too). A result of more than MAX_PAGES pages
        does not fit: the same query is then made for each half of the list, and so on down to one subscription, whose own result may be as long as it always could be."""
        try:
            return self.graph(list(subscriptions), query, authorization_scope=authorization_scope, complete=complete)
        except TooManyPages:
            if len(subscriptions) < 2:
                raise
            middle = len(subscriptions) // 2
            return (self.graph_many(subscriptions[:middle], query, authorization_scope=authorization_scope, complete=complete)
                    + self.graph_many(subscriptions[middle:], query, authorization_scope=authorization_scope, complete=complete))

    def graph_page(self, subscriptions: Sequence[str], query: str, skip: str | None = None, top: int = 1000) -> tuple[list[dict], str | None]:
        """One page of a Resource Graph query over the subscriptions, and the token of the next page (None after the last). The caller keeps the token, so that a pass of many pages can stop and go on. When
        the quota of the user is used up and another page follows, it waits as long as the platform says that the quota resets after (Learn, "Guidance for throttled requests in Azure Resource Graph")."""
        options: dict[str, object] = {"resultFormat": "objectArray", "$top": top, **({"$skipToken": skip} if skip else {})}
        response = self.client.request("POST", f"{ARM}/providers/Microsoft.ResourceGraph/resources?api-version={GRAPH_API}", headers=self._headers(),
                                       body={"subscriptions": list(subscriptions), "query": query, "options": options}, timeout=60)
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise _bad("Resource Graph")
        token = data.get("$skipToken") or None
        remaining, wait = str(response.headers.get("x-ms-user-quota-remaining", "")).strip(), retry_after(response.headers)
        if token and wait and remaining.isdigit() and int(remaining) <= 1 and wait < (self.client.remaining() or 3600):
            self.client.sleep(min(wait, 30.0))
        return [row for row in data["data"] if isinstance(row, dict)], token

    def subscriptions(self) -> list[dict]:
        """The subscriptions that the identity can read, as Azure Resource Manager lists them (every state of them), every page. The next-page link is followed only on the same
        host and the same path."""
        found: list[dict] = []
        link: str | None = f"{ARM}/subscriptions?api-version={SUBSCRIPTIONS_API}"
        for _ in range(SUBSCRIPTION_PAGES):
            data = self.client.request("GET", link, headers=self._headers(), timeout=60).json()
            if not isinstance(data, dict) or not isinstance(data.get("value", []), list):
                raise _bad("Azure Resource Manager")
            page = [item for item in data.get("value", []) if isinstance(item, dict)]
            found += page
            for item in page:
                self._remember_name(item.get("subscriptionId"), item.get("displayName"))
            link = self._next_subscriptions(data.get("nextLink"))
            if not link:
                return found
        raise HttpError(0, f"the list of subscriptions has more than {SUBSCRIPTION_PAGES} pages")

    def _remember_name(self, subscription: object, name: object) -> str:
        """Keeps the display name of a subscription (one line, cut) for the rest of the run, and gives it: "" for a name that is not text or a subscription that is not an id."""
        key = str(subscription or "").strip().lower()
        shown = " ".join(name.split())[:MAX_SUBSCRIPTION_NAME] if isinstance(name, str) else ""
        if not WORKSPACE_GUID.fullmatch(key):
            return ""
        with self._memo_lock:
            if shown or key not in self._names:
                self._names[key] = shown
        return shown

    def subscription_name(self, subscription: str) -> str:
        """The display name of a subscription, as a person named it: from the list of subscriptions when the run has read it, else from one read of the subscription (Learn, "Subscriptions - Get":
        GET /subscriptions/{id}, with the identity that reads the rest). It is asked for once in a run, whatever came of it: "" when it could not be read, and then a page shows the start of the id."""
        key = str(subscription or "").strip().lower()
        if not WORKSPACE_GUID.fullmatch(key):
            return ""
        with self._memo_lock:
            if key in self._names:
                return self._names[key]
        shown = ""
        try:
            data = self.client.request("GET", f"{ARM}/subscriptions/{key}?api-version={SUBSCRIPTIONS_API}", headers=self._headers(), timeout=30, retries=1).json()
            name = data.get("displayName") if isinstance(data, dict) else None
            shown = " ".join(name.split())[:MAX_SUBSCRIPTION_NAME] if isinstance(name, str) else ""
        except (HttpError, IdentityError):
            shown = ""
        with self._memo_lock:
            self._names[key] = shown
        return shown

    @staticmethod
    def _next_subscriptions(link: object) -> str | None:
        """The next page of the list of subscriptions, only when it is on the same host and the same path (a link to anywhere else is not followed)."""
        if not link:
            return None
        parts = urlsplit(str(link))
        if parts.scheme != "https" or parts.netloc.lower() != ARM_HOST or parts.path.lower().rstrip("/") != "/subscriptions":
            raise _bad("Azure Resource Manager")
        return str(link)

    def _cost_rows(self, subscription: str, start: dt.date, end: dt.date, dimensions: tuple[str, ...], *, kind: str = "ActualCost", daily: bool = False,
                   where: tuple[str, tuple[str, ...]] | None = None, usage: bool = False, also: tuple[str, tuple[str, ...]] | None = None, keep_null: bool = False) -> list[tuple]:
        """Every row of one Cost Management query (Learn, "Query - Usage") that groups the cost from start to end (both days included) by the dimensions: the value of each
        dimension in the order asked for, the sum of the cost and its currency ("" when the answer has no currency column). `kind` is ActualCost or AmortizedCost. With `daily` the
        granularity is Daily and the answer has a column UsageDate (a number such as 20261031), which a dimension of that name asks for: it is not a grouping. `where` and `also` are a dimension
        and the values that a row must have (an In filter each; both when both are given). With `usage` the sum of the quantity (UsageQuantity) is asked for too, and is the fourth value of a row; a
        quantity that the answer leaves empty is 0 as it always was, and None with `keep_null`, which is unknown and never 0."""
        body = cost_query_body(start, end, dimensions, kind=kind, daily=daily, usage=usage, where=where, also=also)
        url: str | None = cost_query_url(subscription)
        found: list[tuple] = []
        for _ in range(MAX_PAGES):
            data = self.cost_query_page(url, body).json()
            properties = data.get("properties") if isinstance(data, dict) else None
            if not isinstance(properties, dict):
                raise _bad("Cost Management")
            names = [str(c.get("name", "")).lower() for c in properties.get("columns") or [] if isinstance(c, dict)]
            cost = next((names.index(n) for n in ("cost", "pretaxcost") if n in names), None)
            places = [names.index(name.lower()) if name.lower() in names else None for name in dimensions]
            currency = names.index("currency") if "currency" in names else None
            quantity = names.index("usagequantity") if "usagequantity" in names else None
            if cost is None or None in places or (usage and quantity is None):
                raise _bad("Cost Management")
            for row in properties.get("rows") or []:
                try:
                    values, amount = [str(row[place]) for place in places], float(row[cost])
                    code = str(row[currency]).upper() if currency is not None else ""
                    used = ((None if row[quantity] is None and keep_null else float(row[quantity] or 0)),) if usage else ()
                except (IndexError, TypeError, ValueError):
                    raise _bad("Cost Management") from None
                if not math.isfinite(amount) or not all(number is None or math.isfinite(number) for number in used):
                    raise _bad("Cost Management")
                found.append((values, amount, code, *used))
            url = self._next(properties.get("nextLink"), subscription, "Microsoft.CostManagement")
            if not url:
                return found
        raise TooManyPages(0, f"Cost Management returned more than {MAX_PAGES} pages")

    def cost_query_page(self, url: str, body: dict, *, limit: int | None = None) -> Response:
        return self.client.request("POST", url, headers={**self._headers(), "ClientType": CLIENT_TYPE}, body=body, timeout=60, retries=COST_RETRIES,
                                   retry_after_max=COST_WAIT_MAX, limit=limit)

    def costs(self, subscription: str, start: dt.date, end: dt.date) -> tuple[dict[str, float], str | None]:
        """Actual cost lines of every resource from start to end (both days included), by lower-case resource id, and their currency.

        The currency is None when there are no lines and "mixed" when the lines are in more than one.

        The totals are added up from the cost lines of cost_lines, which are read once for the period (the tools of the investigation use them too). When the lines do not fit in the pages
        that are read (a subscription with very many resources), the totals are asked for by themselves, as they always were."""
        totals: dict[str, float] = {}
        currencies: set[str] = set()
        try:
            lines = self.cost_lines(subscription, start, end)
        except TooManyPages:
            for (resource,), amount, code in self._cost_rows(subscription, start, end, ("ResourceId",)):
                key = resource.lower()
                totals[key] = totals.get(key, 0.0) + amount
                if code:
                    currencies.add(code)
        else:
            for line in lines:
                totals[line.resource_id] = totals.get(line.resource_id, 0.0) + line.amount
                if line.currency:
                    currencies.add(line.currency)
        return totals, (None if not currencies else currencies.pop() if len(currencies) == 1 else "mixed")

    def cost_lines(self, subscription: str, start: dt.date, end: dt.date) -> list[CostLine]:
        """The actual cost of every resource under every service from start to end (both days included): one line for each pair, with the resource id in
        lower case. A line that Cost Management cannot tie to a resource has an empty id.

        The lines of one subscription and period are read once for as long as this object lives, by whoever asks first; a caller that asks while another is reading waits for that read."""
        key = (subscription.lower(), start, end)
        with self._memo_lock:
            kept = self._lines.get(key)
            gate = self._line_locks.setdefault(key, threading.Lock())
        if kept is None:
            with gate:
                with self._memo_lock:
                    kept = self._lines.get(key)
                if kept is None:
                    kept = tuple(CostLine(resource.lower(), service.strip(), amount, code)
                                 for (resource, service), amount, code in self._cost_rows(subscription, start, end, ("ResourceId", "ServiceName")))
                    with self._memo_lock:
                        self._lines[key] = kept
        return list(kept)

    def cost_days(self, subscription: str, start: dt.date, end: dt.date, *, amortized: bool = False,
                  where: tuple[str, tuple[str, ...]] | None = None) -> list[tuple[dt.date, str, float, str]]:
        """The cost of each day from start to end (both days included) of one subscription, by resource: (day, resource id in lower case, cost, currency). `amortized` asks for the amortized
        cost (a purchase spread over its term) instead of the actual cost. `where` is a dimension and the values that a row must have, such as ResourceId or ResourceType. Learn, "Query - Usage"."""
        rows = self._cost_rows(subscription, start, end, ("UsageDate", "ResourceId"), kind="AmortizedCost" if amortized else "ActualCost", daily=True, where=where)
        found = []
        for (day, resource), amount, code in rows:
            try:
                moment = dt.datetime.strptime(day[:8], "%Y%m%d").date()
            except ValueError:
                raise _bad("Cost Management") from None
            found.append((moment, resource.lower(), amount, code))
        return found

    @staticmethod
    def _in_group(group: str) -> tuple[str, tuple[str, ...]] | None:
        """The filter that keeps the cost lines of one resource group: Cost Management names the dimension ResourceGroup (Learn, "Query - Usage") and gives the name in lower case, so the filter
        names it in lower case, and in the case that the caller wrote it when that differs. Nothing for no group: the whole subscription, with the lines that no group has."""
        name = str(group or "").strip()
        return ("ResourceGroup", tuple(dict.fromkeys((name.lower(), name)))) if name else None

    def scope_costs(self, subscription: str, start: dt.date, end: dt.date, group: str = "") -> ScopeCost:
        """What every cost line of one subscription (or of one resource group of it, when `group` is given) cost from start to end (both days included), by service. This is the sum that Cost
        analysis shows for the scope: a line that has no resource id and no resource group (a plan of Microsoft Defender for Cloud, a purchase) is in the subscription's. One query grouped by
        service, which has a few rows however many resources there are."""
        rows = self._cost_rows(subscription, start, end, ("ServiceName",), where=self._in_group(group))
        services: dict[str, float] = {}
        currencies: set[str] = set()
        for (service,), amount, code in rows:
            label = " ".join(service.split()) or "Other"
            services[label] = services.get(label, 0.0) + amount
            if code:
                currencies.add(code)
        return ScopeCost(sum(services.values()), None if not currencies else currencies.pop() if len(currencies) == 1 else "mixed", services, len(rows))

    def scope_days(self, subscription: str, start: dt.date, end: dt.date, group: str = "") -> list[tuple[dt.date, float, str]]:
        """The cost of each day from start to end (both days included) of one subscription, or of one resource group of it: (day, cost of every line of that day, currency). A day that has no
        cost line is not in it. One query, a row for each day."""
        found = []
        for (day,), amount, code in self._cost_rows(subscription, start, end, ("UsageDate",), daily=True, where=self._in_group(group)):
            try:
                found.append((dt.datetime.strptime(day[:8], "%Y%m%d").date(), amount, code))
            except ValueError:
                raise _bad("Cost Management") from None
        return found

    def cost_models(self, subscription: str, start: dt.date, end: dt.date) -> list[tuple[str, str, float, str]]:
        """The amortized cost from start to end (both days included) of one subscription by how it was paid for and what kind of charge it is: (pricing model, charge type, cost, currency),
        with the words as Cost Management gives them. A purchase is spread over its term, and a part of a commitment that nothing used is a charge of its own. Learn, "Query - Usage"."""
        return [(values[0], values[1], amount, code) for values, amount, code in self._cost_rows(subscription, start, end, ("PricingModel", "ChargeType"), kind="AmortizedCost")]

    def meter_days(self, subscription: str, start: dt.date, end: dt.date, where: tuple[str, tuple[str, ...]],
                   also: tuple[str, tuple[str, ...]] | None = None) -> list[tuple[dt.date, tuple[str, ...], float, float, str]]:
        """What the actual cost was billed for, for each day from start to end (both days included): (day, the six words of the meter as Cost Management gives them (category, subcategory, name,
        pricing model, kind of charge, unit of measure), cost, quantity, currency). `where` (and `also`) is the dimension and the values that a line must have (ResourceId, ResourceType, ServiceName).
        Learn, "Query - Usage"."""
        found = []
        for values, amount, code, quantity in self._cost_rows(subscription, start, end, METER_DIMENSIONS, daily=True, where=where, usage=True, also=also):
            try:
                found.append((dt.datetime.strptime(values[0][:8], "%Y%m%d").date(), tuple(values[1:]), amount, quantity, code))
            except ValueError:
                raise _bad("Cost Management") from None
        return found

    def meter_resources(self, subscription: str, start: dt.date, end: dt.date, where: tuple[str, tuple[str, ...]], also: tuple[str, tuple[str, ...]] | None = None) -> dict[tuple[str, ...], int]:
        """How many resources have a cost line for each meter over the same days: one query by meter and by resource, with no days."""
        found: dict[tuple[str, ...], set[str]] = {}
        for values, _, _ in self._cost_rows(subscription, start, end, METER_DIMENSIONS[1:] + ("ResourceId",), where=where, also=also):
            found.setdefault(tuple(values[:-1]), set()).add(values[-1].lower())
        return {meter: len(resources - {""}) for meter, resources in found.items()}

    def meter_totals(self, subscription: str, start: dt.date, end: dt.date, resource_ids: tuple[str, ...]) -> list[tuple[str, str, str, float, str]]:
        """What the resources (by id) were billed for from start to end (both days included), by the category and the subcategory of the meter: one query for all of them, with no days. (resource id in
        lower case, category, subcategory, cost, currency). Learn, "Query - Usage"."""
        rows = self._cost_rows(subscription, start, end, ("ResourceId", "MeterCategory", "MeterSubCategory"), where=("ResourceId", resource_ids))
        return [(resource.lower(), category, subcategory, amount, code) for (resource, category, subcategory), amount, code in rows]

    def signal_lines(self, subscription: str, start: dt.date, end: dt.date, resource_id: str) -> list[BillLine]:
        """The lines of usage that one resource was billed for, from start to end (both days included), for each day and each meter (Learn, "Query - Usage"): the words of the meter, its unit, the publisher
        type of the line, the quantity (None when the answer gives none: unknown, never 0) and the cost. One query; the signals of the bill (cases/signals.py) are made of it."""
        found = []
        for values, amount, _, quantity in self._cost_rows(subscription, start, end, SIGNAL_DIMENSIONS, daily=True, where=("ResourceId", (resource_id.lower(),)), usage=True, also=USAGE_LINES,
                                                           keep_null=True):
            try:
                day = dt.datetime.strptime(values[0][:8], "%Y%m%d").date()
            except ValueError:
                raise _bad("Cost Management") from None
            found.append(BillLine(day, values[1], values[2], values[3], values[4], values[5], quantity, amount))
        return found

    def signal_totals(self, subscription: str, start: dt.date, end: dt.date, resource_type: str) -> list[tuple[str, tuple[str, str, str, str, str]]]:
        """Which meters the resources of one type were billed for from start to end (both days included): one pair for each resource and meter that has a line of usage, the resource id in lower case and the
        category, subcategory, name, unit and publisher type of the meter. One query for the whole type, with no days; the peers of a signal are counted from it."""
        rows = self._cost_rows(subscription, start, end, SIGNAL_TYPE_DIMENSIONS, where=("ResourceType", (resource_type.lower(),)), usage=True, also=USAGE_LINES, keep_null=True)
        return [(values[0].lower(), (values[1], values[2], values[3], values[4], values[5])) for values, _, _, _ in rows]

    def alert_counts(self, subscriptions: Sequence[str], start: dt.date, end: dt.date) -> dict[str, int]:
        """How many alerts each rule fired from start to end (both days included), by the id of the rule in lower case: the history of the alerts that Azure keeps for 30 days, counted by Resource Graph
        (Learn, "Manage your alert instances"). A rule that did not fire is not in it. A result that the platform cut short is an error (Truncated), never a count that leaves rules out."""
        query = ALERT_COUNTS.format(start=start.isoformat(), end=(end + dt.timedelta(days=1)).isoformat())
        counts: dict[str, int] = {}
        for row in self.graph_many(list(subscriptions), query, complete=True):
            rule, fired = str(row.get("rule") or "").strip().lower(), row.get("fired")
            if rule and isinstance(fired, (int, float)) and not isinstance(fired, bool) and fired >= 0:
                counts[rule] = counts.get(rule, 0) + int(fired)
        return counts

    def _pages(self, subscription: str, url: str, service: str, headers: dict[str, str] | None = None) -> list[dict]:
        found: list[dict] = []
        link: str | None = url
        for _ in range(MAX_PAGES):
            data = self.client.request("GET", link, headers={**self._headers(), **(headers or {})}, timeout=60).json()
            if not isinstance(data, dict) or not isinstance(data.get("value", []), list):
                raise _bad(service)
            found += [item for item in data.get("value", []) if isinstance(item, dict)]
            link = self._next(data.get("nextLink"), subscription, service)
            if not link:
                return found
        raise HttpError(0, f"{service} returned more than {MAX_PAGES} pages")

    def advisor_cost(self, subscription: str) -> list[dict]:
        url = (f"{ARM}/subscriptions/{subscription}/providers/Microsoft.Advisor/recommendations?api-version={ADVISOR_API}"
               "&$filter=Category%20eq%20%27Cost%27")
        return self._pages(subscription, url, "Microsoft.Advisor")

    def security_pricings(self, subscription: str) -> list[dict]:
        """The pricing settings of the Microsoft Defender for Cloud plans of one subscription."""
        url = f"{ARM}/subscriptions/{subscription}/providers/Microsoft.Security/pricings?api-version={SECURITY_API}"
        return self._pages(subscription, url, "Microsoft.Security")

    @staticmethod
    def _resource_scope(resource_id: str) -> str:
        """The id of one resource, when it is one: a subscription or a resource group has no metrics of its own, and a dot segment would walk out of the id."""
        if not SCOPE_ID.fullmatch(resource_id) or not RESOURCE_PATH.search(resource_id) or {".", ".."} & set(resource_id.split("/")):
            raise HttpError(0, "the scope is not the id of an Azure resource")
        return resource_id

    def metric_definitions(self, resource_id: str) -> list[dict]:
        """The metric definitions that Azure Monitor has for one resource (the platform metrics: no custom namespace is asked for)."""
        scope = self._resource_scope(resource_id)
        url = f"{ARM}{scope}/providers/Microsoft.Insights/metricDefinitions?api-version={METRIC_DEFINITIONS_API}"
        return self._pages(scope.split("/")[2], url, "Microsoft.Insights")

    def _metric_items(self, scope: str, names: Sequence[str], plan: Plan, start: dt.datetime, end: dt.datetime, extra: str = "", stop: Callable[[], bool] | None = None) -> dict[str, list]:
        """One read of Azure Monitor (Learn, "Metrics - List": at most 20 names, which must have the grain in common) of the metrics `names` of one resource at the grain and with the
        aggregations of `plan`, in windows of at most MAX_POINTS points to a series; `extra` is more of the query. For each name that the answer holds, in lower case: [the name, its unit,
        its code (Success, or the platform's own word) and its series, each by the values of its dimensions: (the metadata, the points)]. No window is started once `stop` says that the time is used up."""
        if not names or any(not name.strip() or len(name) > 100 or "," in name for name in names):
            raise HttpError(0, "the metric name is not a plain name")
        total = "count" if plan.aggregations == ("Count",) else "total"
        found: dict[str, list] = {}
        start, end = _utc(start), _utc(end)
        step, first = dt.timedelta(seconds=GRAINS[plan.grain] * MAX_POINTS), start
        while first < end:
            if stop is not None and stop():
                raise TimeUp(0, "the time for reading the metrics was used up", unsent=True)
            last = min(first + step, end)
            span = "/".join(_utc(moment).strftime(METRIC_TIME) for moment in (first, last))
            url = (f"{ARM}{scope}/providers/Microsoft.Insights/metrics?api-version={METRICS_API}&metricnames={','.join(quote(name, safe='') for name in names)}"
                   f"&timespan={span}&interval={plan.grain}&aggregation={','.join(plan.aggregations)}{extra}")
            data = self.client.request("GET", url, headers=self._headers(), timeout=30, retries=1).json()
            if not isinstance(data, dict) or not isinstance(data.get("value"), list):
                raise _bad("Azure Monitor")
            for item in (item for item in data["value"] if isinstance(item, dict)):
                code = re.sub(r"[^A-Za-z0-9]", "", str(item.get("errorCode") or "Success"))[:40]
                series = item.get("timeseries")
                if code.lower() == "success" and not isinstance(series, list):
                    raise _bad("Azure Monitor")
                label = item.get("name")
                label = str(label.get("value") or "") if isinstance(label, dict) else ""
                entry = found.setdefault(names[0].lower() if len(names) == 1 else label.lower(), [label, "", code, {}])
                entry[1], entry[2] = str(item.get("unit") or entry[1]), code if code.lower() != "success" else entry[2]
                for element in [element for element in (series if isinstance(series, list) else []) if isinstance(element, dict)][:None if extra else 1]:
                    meta = [value for value in element.get("metadatavalues") or [] if isinstance(value, dict)]
                    points = entry[3].setdefault(tuple(str(value.get("value")) for value in meta), (meta, []))[1]
                    points += [MetricPoint(str(point.get("timeStamp") or ""), _number(point.get(total)), _number(point.get("maximum")), _number(point.get("average")))
                               for point in element.get("data") or [] if isinstance(point, dict)]
            first = last
        return found

    def metrics(self, resource_id: str, metric: str, start: dt.datetime, end: dt.datetime) -> tuple[str, list[MetricPoint]]:
        """One metric of one resource in daily buckets from start to end (a time without a zone is UTC): its unit, and a point for each bucket that Azure
        Monitor returned. Without a filter the answer holds one time series, with the dimensions of the metric summed up."""
        found = next(iter(self._metric_items(self._resource_scope(resource_id), [metric], DAILY, start, end).values()), None)
        if found is None:
            return "", []
        if found[2].lower() != "success":
            raise HttpError(200, f"Azure Monitor could not read the metric ({found[2]})", code=found[2])
        return found[1], next(iter(found[3].values()), ([], []))[1]

    def metric_reads(self, resource_id: str, plans: Mapping[str, Plan], start: dt.datetime, end: dt.datetime, stop: Callable[[], bool] | None = None) -> "dict[str, tuple[str, list[MetricPoint]] | HttpError]":
        """Several metrics of one resource, one request for each group of them that has its time grain and its aggregations in common (Azure Monitor refuses names that have no grain in common, and
        takes 20 at most): for each metric, as asked, its unit and its buckets at the grain of its plan, or the error that it ended in. A request that is refused with 400 is made again for each name of
        its group, so that a name that is refused does not take the others with it. A metric that the answer does not hold has no unit and no bucket. `stop` ends the read with TimeUp."""
        scope, groups, done = self._resource_scope(resource_id), {}, {}
        for name, plan in plans.items():
            groups.setdefault(plan[:2], []).append(name)

        def read(names: list[str], plan: Plan) -> None:
            try:
                found = self._metric_items(scope, names, plan, start, end, stop=stop)
            except TimeUp:
                raise
            except HttpError as error:
                if error.status == 400 and len(names) > 1:
                    for name in names:
                        read([name], plan)
                else:
                    done.update(dict.fromkeys(names, error))
                return
            for name in names:
                item = found.get(name.lower())
                done[name] = ("", []) if item is None else HttpError(200, f"Azure Monitor could not read the metric ({item[2]})", code=item[2]) if item[2].lower() != "success" \
                    else (item[1], next(iter(item[3].values()), ([], []))[1])

        for names in groups.values():
            for place in range(0, len(names), 20):
                read(names[place:place + 20], plans[names[0]])
        return done

    @staticmethod
    def _lock_scopes(locks: list[dict]) -> list[str]:
        scopes = []
        for lock in locks:
            lock_id = str(lock.get("id", ""))
            index = lock_id.lower().find("/providers/microsoft.authorization/locks/")
            if index > 0:
                scopes.append(lock_id[:index].lower())
        return scopes

    def locks(self, subscription: str) -> list[str]:
        """The scope of every management lock that the subscription-wide list returns, lower case. Without a filter the list returns the locks at, above and
        below its scope (the documentation of Get-AzResourceLock -AtScope says so), but it is paged and can be throttled, so a case also asks for its own
        scopes one by one (locks_at)."""
        url = f"{ARM}/subscriptions/{subscription}/providers/Microsoft.Authorization/locks?api-version={LOCKS_API}"
        return self._lock_scopes(self._pages(subscription, url, "Microsoft.Authorization"))

    def locks_at(self, subscription: str, scope: str) -> list[str]:
        """The scope of every lock that applies to one scope (a subscription, a group or a resource), lower case. With $filter=atScope() the list returns the
        locks at and above the scope: the documentation of Get-AzResourceLock -AtScope says "all locks at or above the specified scope"."""
        if not SCOPE_ID.fullmatch(scope) or not scope.lower().startswith(f"/subscriptions/{subscription}".lower()):
            raise HttpError(0, "the scope is not an Azure resource id of the subscription")
        url = f"{ARM}{scope}/providers/Microsoft.Authorization/locks?api-version={LOCKS_API}&$filter=atScope()"
        return self._lock_scopes(self._pages(subscription, url, "Microsoft.Authorization"))

    def metrics_split(self, resource_id: str, metric: str, dimension: str, start: dt.datetime, end: dt.datetime, top: int = 50,
                      plan: Plan = DAILY) -> tuple[str, list[tuple[str, list[MetricPoint]]]]:
        """One metric of one resource from start to end at the grain of `plan` (daily buckets by default), with one time series for each value of one dimension of the metric (Learn, "Metrics - List":
        $filter=<dimension> eq '*' returns a series for every value, `top` is the most that it returns for the resource): the unit, and for each series the value of the dimension as Azure Monitor
        gives it (text from the estate: the caller turns it into a handle or a label and never shows it) with its points. A time without a zone is UTC."""
        scope = self._resource_scope(resource_id)
        if not DIMENSION.fullmatch(dimension):
            raise HttpError(0, "the dimension is not a plain name")
        everything = quote(f"{dimension} eq '*'", safe="")
        found = next(iter(self._metric_items(scope, [metric], plan, start, end, f"&$filter={everything}&top={int(top)}").values()), None)
        if found is None:
            return "", []
        if found[2].lower() != "success":
            raise HttpError(200, f"Azure Monitor could not read the metric ({found[2]})", code=found[2])
        result: list[tuple[str, list[MetricPoint]]] = []
        for meta, points in found[3].values():
            values = [item.get("value") for item in meta if isinstance(item.get("name"), dict) and str(item["name"].get("value", "")).lower() == dimension.lower()]
            label = values[0] if values and isinstance(values[0], (str, int)) and not isinstance(values[0], bool) else ""
            result.append((str(label), points))
        return found[1], result

    # -- the deeper reads: Log Analytics, deployments, diagnostic settings, the activity log, the platform's purchase recommendations ----------------------------------------------

    @staticmethod
    def _workspace_scope(resource_id: str) -> str:
        """The id of one Log Analytics workspace, when it is one (a dot segment would walk out of the id)."""
        if not WORKSPACE_ID.fullmatch(resource_id) or {".", ".."} & set(resource_id.split("/")):
            raise HttpError(0, "the scope is not the id of a Log Analytics workspace")
        return resource_id

    def workspace(self, resource_id: str) -> dict:
        """One Log Analytics workspace as Azure Resource Manager gives it (Learn, "Workspaces - Get"): its pricing tier (sku), retention, daily cap and the id (customerId) that the query API
        names it by."""
        scope = self._workspace_scope(resource_id)
        data = self.client.request("GET", f"{ARM}{scope}?api-version={LOG_ANALYTICS_API}", headers=self._headers(), timeout=60).json()
        if not isinstance(data, dict) or not isinstance(data.get("properties"), dict):
            raise _bad("Log Analytics")
        return data

    def workspace_tables(self, resource_id: str) -> list[dict]:
        """The tables of one workspace (Learn, "Tables - List By Workspace"), cut to what the tools use: the name, the creator of the table (type, subType: Microsoft or a customer) and the
        fields of TABLE_FIELDS (the plan, the retention, how long the data is kept in all, whether those come from the workspace, the protection level). The answer holds the columns of
        every table, a few megabytes for a workspace, and none of it is kept."""
        scope = self._workspace_scope(resource_id)
        items = self._pages(scope.split("/")[2], f"{ARM}{scope}/tables?api-version={LOG_ANALYTICS_API}", "Microsoft.OperationalInsights")
        found = []
        for item in items:
            properties = item.get("properties") if isinstance(item.get("properties"), dict) else {}
            schema = properties.get("schema") if isinstance(properties.get("schema"), dict) else {}
            found.append({"name": item.get("name"), "type": schema.get("tableType"), "subType": schema.get("tableSubType"), **{field: properties.get(field) for field in TABLE_FIELDS}})
        return found

    def saved_searches(self, resource_id: str) -> list[dict]:
        """The saved searches and functions of one workspace (Learn, "Saved Searches - List By Workspace"), as Azure gives them: each has its query (text from the estate)."""
        scope = self._workspace_scope(resource_id)
        return self._pages(scope.split("/")[2], f"{ARM}{scope}/savedSearches?api-version={LOG_ANALYTICS_API}", "Microsoft.OperationalInsights")

    def sentinel_rules(self, resource_id: str) -> list[dict]:
        """The analytics rules of Microsoft Sentinel on one workspace (Learn, "Alert Rules - List"). A workspace that is not onboarded to Sentinel answers HTTP 400."""
        scope = self._workspace_scope(resource_id)
        return self._pages(scope.split("/")[2], f"{ARM}{scope}/providers/Microsoft.SecurityInsights/alertRules?api-version={SENTINEL_API}", "Microsoft.OperationalInsights")

    def workbooks(self, subscription: str, category: str = "workbook") -> list[dict]:
        """The workbooks of one category in a subscription, with their content (Learn, "Workbooks - List By Subscription": canFetchContent=true). The content is text from the estate."""
        url = (f"{ARM}/subscriptions/{subscription}/providers/Microsoft.Insights/workbooks?category={quote(category, safe='')}&canFetchContent=true"
               f"&api-version={WORKBOOKS_API}")
        return self._pages(subscription, url, "Microsoft.Insights")

    @staticmethod
    def _log_rows(data: object) -> list[dict]:
        """The rows of an answer of the Logs query API: one dict for each row, by column name. An answer that holds no table, or that says it is partial, is an error."""
        tables = data.get("tables") if isinstance(data, dict) else None
        if not isinstance(tables, list) or not tables or not isinstance(tables[0], dict):
            raise _bad("Log Analytics")
        if isinstance(data.get("error"), dict):
            code = re.sub(r"[^A-Za-z0-9]", "", str(data["error"].get("code") or "Error"))[:40]
            raise HttpError(200, f"Log Analytics gave a partial answer ({code})")
        columns = [str(column.get("name")) for column in tables[0].get("columns") or [] if isinstance(column, dict)]
        return [dict(zip(columns, row)) for row in tables[0].get("rows") or [] if isinstance(row, list)]

    def log_query(self, workspace_id: str, query: str, start: dt.datetime, end: dt.datetime, *, timeout: float = 60) -> list[dict]:
        """The rows of one query of the Logs query API (Learn, "Request format for the Azure Monitor Logs query API") on one workspace, which is named by its id (a GUID), over the time from
        start to end: one dict for each row, by column name. The query is a text that code made (logs.py); a slow query is not asked again, and an answer that is partial is an error."""
        if not WORKSPACE_GUID.fullmatch(workspace_id):
            raise HttpError(0, "the workspace id is not a GUID")
        if not query.strip() or len(query) > 8000:
            raise HttpError(0, "the query is empty or too long")
        span = "/".join(_utc(moment).strftime(METRIC_TIME) for moment in (start, end))
        url = f"https://{LOG_ANALYTICS_HOST}/v1/workspaces/{workspace_id}/query"
        data = self.client.request("POST", url, headers=self._headers(LOG_ANALYTICS_RESOURCE), body={"query": query, "timespan": span}, timeout=timeout, retries=1,
                                   retry_network=False).json()
        return self._log_rows(data)

    def resource_logs(self, resource_id: str, query: str, start: dt.datetime, end: dt.datetime, *, timeout: float = 60) -> tuple[list[dict], dict]:
        """The rows of one query of the Logs query API on one Azure resource (Learn, "Querying logs for Azure resources"): the logs of the resource in the workspaces that the caller may read, over the
        time from start to end, and the permissions that the answer lists with the header `Prefer: include-permissions=true` (which workspaces and tables the caller may read; a workspace that it may
        not read is silently left out of the rows, so a caller that counts them needs the list). The query is a text that code made."""
        scope = self._resource_scope(resource_id)
        if not query.strip() or len(query) > 8000:
            raise HttpError(0, "the query is empty or too long")
        span = "/".join(_utc(moment).strftime(METRIC_TIME) for moment in (start, end))
        url = f"https://{LOG_ANALYTICS_HOST}/v1{scope}/query"
        data = self.client.request("POST", url, headers={**self._headers(LOG_ANALYTICS_RESOURCE), "Prefer": "include-permissions=true"}, body={"query": query, "timespan": span}, timeout=timeout,
                                   retries=1, retry_network=False).json()
        permissions = data.get("permissions") if isinstance(data, dict) and isinstance(data.get("permissions"), dict) else {}
        return self._log_rows(data), permissions

    def diagnostic_settings(self, resource_id: str) -> list[dict]:
        """The diagnostic settings of one resource (Learn, "Diagnostic Settings - List"): where it sends its logs and metrics, and which categories."""
        scope = self._resource_scope(resource_id)
        return self._pages(scope.split("/")[2], f"{ARM}{scope}/providers/Microsoft.Insights/diagnosticSettings?api-version={DIAGNOSTIC_API}", "Microsoft.Insights")

    def diagnostic_categories(self, resource_id: str) -> list[dict]:
        """The categories of logs and of metrics that the platform offers for one resource (Learn, "Diagnostic Settings Category - List"): each with its name and its type, Logs or Metrics."""
        scope = self._resource_scope(resource_id)
        return self._pages(scope.split("/")[2], f"{ARM}{scope}/providers/Microsoft.Insights/diagnosticSettingsCategories?api-version={DIAGNOSTIC_API}", "Microsoft.Insights")

    def deployments(self, resource_id: str) -> list[dict]:
        """The deployments of one AI services account (Learn, template reference of Microsoft.CognitiveServices/accounts/deployments; they are not in Resource Graph): each with its model,
        its SKU and capacity and its rate limits."""
        if not AI_ACCOUNT_ID.fullmatch(resource_id) or {".", ".."} & set(resource_id.split("/")):
            raise HttpError(0, "the scope is not the id of an AI services account")
        return self._pages(resource_id.split("/")[2], f"{ARM}{resource_id}/deployments?api-version={DEPLOYMENTS_API}", "Microsoft.CognitiveServices")

    def zone_groups(self, endpoint_id: str) -> list[dict]:
        """The DNS zone groups of one private endpoint (Learn, "Private Dns Zone Groups - List"): the zones that it keeps records in, and the record sets that it made there."""
        if not ENDPOINT_ID.fullmatch(endpoint_id) or {".", ".."} & set(endpoint_id.split("/")):
            raise HttpError(0, "the scope is not the id of a private endpoint")
        return self._pages(endpoint_id.split("/")[2], f"{ARM}{endpoint_id}/privateDnsZoneGroups?api-version={DNS_GROUPS_API}", "Microsoft.Network")

    def zone_records(self, zone_id: str) -> list[dict]:
        """The address records (type A) of one private DNS zone (Learn, "Record Sets - List By Type"), each with its addresses."""
        if not DNS_ZONE_ID.fullmatch(zone_id) or {".", ".."} & set(zone_id.split("/")):
            raise HttpError(0, "the scope is not the id of a private DNS zone")
        return self._pages(zone_id.split("/")[2], f"{ARM}{zone_id}/A?api-version={DNS_RECORDS_API}&$top=1000", "Microsoft.Network")

    def activity_events(self, subscription: str, since: dt.datetime, until: dt.datetime, *, resource_id: str | None = None, group: str | None = None,
                        max_pages: int = 3) -> tuple[list[dict], bool]:
        """The management events of the activity log of one subscription from `since` to `until`, newest first (Learn, "Activity Logs - List": only the filters of that page are allowed), for
        one resource or one resource group, at most `max_pages` pages of them. Returns the events as Azure gives them and whether every page was read."""
        flt = f"eventTimestamp ge '{_utc(since).strftime(METRIC_TIME)}' and eventTimestamp le '{_utc(until).strftime(METRIC_TIME)}'"
        if resource_id is not None:
            if not SCOPE_ID.fullmatch(resource_id) or not resource_id.lower().startswith(f"/subscriptions/{subscription}".lower()) or "'" in resource_id:
                raise HttpError(0, "the scope is not an Azure resource id of the subscription")
            flt += f" and resourceUri eq '{resource_id}'"
        elif group is not None:
            if not GROUP_NAME.fullmatch(group):
                raise HttpError(0, "the resource group is not a plain name")
            flt += f" and resourceGroupName eq '{group}'"
        link: str | None = (f"{ARM}/subscriptions/{subscription}/providers/Microsoft.Insights/eventtypes/management/values?api-version={ACTIVITY_API}"
                            f"&$filter={quote(flt, safe='')}")
        events: list[dict] = []
        for _ in range(max_pages):
            data = self.client.request("GET", link, headers=self._headers(), timeout=75, retries=1).json()
            if not isinstance(data, dict) or not isinstance(data.get("value", []), list):
                raise _bad("the activity log")
            events += [item for item in data.get("value", []) if isinstance(item, dict)]
            link = self._next(data.get("nextLink"), subscription, "Microsoft.Insights")
            if not link:
                return events, True
        return events, False

    def benefit_recommendations(self, subscription: str, term: str) -> list[dict]:
        """The platform's own recommendations to buy a savings plan for one subscription (Learn, "Benefit Recommendations - List"), for the single scope, the last 30 days and one term (P1Y or
        P3Y), as Azure gives them."""
        if term not in ("P1Y", "P3Y"):
            raise HttpError(0, "the term is P1Y or P3Y")
        flt = quote(f"properties/scope eq 'Single' AND properties/lookBackPeriod eq 'Last30Days' AND properties/term eq '{term}'", safe="")
        url = f"{ARM}/subscriptions/{subscription}/providers/Microsoft.CostManagement/benefitRecommendations?api-version={BENEFITS_API}&$filter={flt}"
        return self._pages(subscription, url, "Microsoft.CostManagement", {"ClientType": CLIENT_TYPE})

    def reservation_recommendations(self, subscription: str) -> list[dict]:
        """The platform's own recommendations to buy reservations for one subscription (Learn, "Reservation Recommendations - List", Microsoft.Consumption), for the single scope, as Azure
        gives them."""
        flt = quote("properties/scope eq 'Single'", safe="")
        url = f"{ARM}/subscriptions/{subscription}/providers/Microsoft.Consumption/reservationRecommendations?api-version={RESERVATIONS_API}&$filter={flt}"
        return self._pages(subscription, url, "Microsoft.Consumption")

    # -- the reads of the capability profile: what the identity can see, as the first page of each list ------------------------------------------------------------------------------------
    def _first_page(self, url: str, service: str) -> list[dict]:
        """The first page of a list at the tenant, as Azure gives it. The lists of the profile hold only what the identity may see, so the first page says whether anything is visible, and the
        next page is never read."""
        data = self.client.request("GET", url, headers=self._headers(), timeout=60, retries=1).json()
        if not isinstance(data, dict) or not isinstance(data.get("value", []), list):
            raise _bad(service)
        return [item for item in data.get("value", []) if isinstance(item, dict)]

    def billing_accounts(self) -> list[dict]:
        """The billing accounts that the identity has access to (Learn, "Billing Accounts - List"), each with its agreement type in properties.agreementType."""
        return self._first_page(f"{ARM}/providers/Microsoft.Billing/billingAccounts?api-version={BILLING_API}", "Microsoft.Billing")

    def reservation_orders(self) -> list[dict]:
        """The reservation orders that the identity has access to in the tenant (Learn, "Reservation Order - List")."""
        return self._first_page(f"{ARM}/providers/Microsoft.Capacity/reservationOrders?api-version={CAPACITY_API}", "Microsoft.Capacity")

    def savings_plan_orders(self) -> list[dict]:
        """The savings plan orders that the identity has access to (Learn, "Savings Plan Order - List")."""
        return self._first_page(f"{ARM}/providers/Microsoft.BillingBenefits/savingsPlanOrders?api-version={SAVINGS_PLAN_ORDERS_API}", "Microsoft.BillingBenefits")

    def price_sheet(self, subscription: str) -> bool:
        """Whether the price sheet of one subscription can be read (Learn, "Price Sheet - Get"): one line of it is asked for, and nothing of it is kept. Raises HttpError when it cannot."""
        url = f"{ARM}/subscriptions/{subscription}/providers/Microsoft.Consumption/pricesheets/default?api-version={PRICE_SHEET_API}&$top=1"
        if not isinstance(self.client.request("GET", url, headers=self._headers(), timeout=60, retries=1).json(), dict):
            raise _bad("Microsoft.Consumption")
        return True

    def provider_paths(self, subscription: str, namespace: str) -> dict[str, frozenset[tuple[str, ...]]]:
        """The property paths that the platform lists for each resource type of one namespace (Learn, "Providers - Get" with $expand=resourceTypes/aliases: the aliases of Azure Policy):
        {the type without its namespace, in lower case: its paths}, each path as _alias_paths gives it, in the platform's spelling. A type that lists no path is not in it. An answer larger than
        ALIAS_BYTES or with more than ALIAS_PATHS paths, or one that goes on for more than ALIAS_PAGES pages, is an error, and nothing of it is kept."""
        if not NAMESPACE_NAME.fullmatch(namespace):
            raise HttpError(0, "the namespace is not the name of a resource provider")
        found: dict[str, set[tuple[str, ...]]] = {}
        link: str | None = f"{ARM}/subscriptions/{subscription}/providers/{namespace}?$expand=resourceTypes/aliases&api-version={PROVIDERS_API}"
        for _ in range(ALIAS_PAGES):
            response = self.client.request("GET", link, headers=self._headers(), timeout=60, retries=1)
            if len(response.body) > ALIAS_BYTES:
                raise HttpError(response.status, "the list of property paths is larger than the app reads")
            data = response.json()
            kinds = data.get("resourceTypes", []) if isinstance(data, dict) else None
            if not isinstance(kinds, list):
                raise _bad("Microsoft.Resources")
            for item in kinds:
                name = item.get("resourceType") if isinstance(item, dict) else None
                if isinstance(name, str) and TYPE_NAME.fullmatch(name):
                    found.setdefault(name.lower(), set()).update(_alias_paths(item))
            if sum(len(paths) for paths in found.values()) > ALIAS_PATHS:
                raise HttpError(response.status, "the list of property paths is longer than the app keeps")
            link = self._next(data.get("nextLink"), subscription, namespace)
            if not link:
                return {name: frozenset(paths) for name, paths in found.items() if paths}
        raise TooManyPages(0, f"the list of property paths has more than {ALIAS_PAGES} pages")

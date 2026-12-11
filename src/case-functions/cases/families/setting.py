"""The family `change-setting`: lower a number of a resource, when a person approves it, in a group of the owner's real resources.

The Investigator states what a finding proposes as data (cases/proposals.py: a key path, the value that the tools showed and a smaller one), and code checked it against the tools of the same
run. This family makes it, as the person who approved it and with that person's own token (AGENTS.md rule 29). It knows no kind of resource and no setting: it takes the key path as the
platform spells it and reads the rest from the resource itself. It is held by the owner's line and the list of real groups (gates.py), and not by the planted gates of the other families.
It has never changed a real resource: it is built and tested against fakes of Azure.

It changes numbers that go down only (`0 <= to < from`), one to three on one resource, by a path of plain keys with no list in it, and only what `proposals.countlike` lets pass: a count or a size of what
the resource holds (a capacity, a count, units, replicas, cores, a size, a bandwidth), never a period, a version, a state, a flag or a setting that decides how much is kept (a retention, a backup, a
snapshot). A lower size or count can still cut off what a resource holds: the confirm step and the undo sentence say so. A path is relative to `properties`, as the tools show it, except a path whose
first key is exactly `sku`, which is at the root (words.at_root). A path that is not in the live resource, runs through a list or does not hold a plain number equal to `from` is refused. A tier, a
flag, a text, a list and a rebuild are other decisions and are not made here.

What Azure documents, as it was read on 2026-11-20:
- "Providers - Get", api-version 2021-04-01: the resource types of a namespace, each with its `apiVersions`. The newest that is not a preview is used; none means no plan.
- The resource provider contract of Azure Resource Manager (v1.0, in a public copy of it, because the page of the Azure repository did not load): a PUT states the whole resource and updates it when it
  exists (200, or 201 or 202 with Azure-AsyncOperation or Location); `name`, `type` and `id` belong to a GET; "if the user does a PUT with provisioningState (e.g. after doing a GET), the resource
  provider should treat the field as a normal readonly property". So the body here is the resource as it was read without `id`, `name`, `type`, `systemData` and `etag` at the root and without the
  `provisioningState` that is a direct child of the root `properties` (Azure's one place for it), with the numbers changed and nothing else. Nothing deeper is touched: a part of the resource with an
  etag or a state of its own, a tag and a map that somebody filled in are sent back as they were read, as `az resource update` sends them.
  No PATCH (many providers allow tags only). The PUT carries `If-Match` with the ETag of the reading that the body is made from, so that a change in between is refused (412) and a resource that was
  deleted in between is not made again; a provider that returns no etag has the short window of that reading.
- "Status of asynchronous operations": the address of Azure-AsyncOperation or Location is followed (families/lro.py) with the same token, on the reads that the client of this one request allows.

The re-check is the family's own safety and no rule of what counts as waste: it is the same resource in a real group, with no lock and no do-not-touch note, its last operation worked, every number
is as it was, and each cited measurement, read again over the same days, is not above what the plan recorded. A reading that cannot be made counts against the change. After the write, the check
compares every number and boolean that was sent with what Azure shows (a short hash of each part that holds one, kept in the action, a list compared without its order): it never promises that nothing
else changes, and says when Azure also changed a number or a flag. A text is not compared, so what Azure rewrites by itself (a timestamp, a state) is no difference.
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import math
import re
from dataclasses import replace
from urllib.parse import quote

from .. import proposals
from ..http import HttpError, Refused
from ..models import CaseRecord, PlanRecord
from ..roles import clean_text
from . import calls, words
from .base import Env, Family, Located, Planned, Stop, Unreadable, Verdict, evidence_text, per_day_check, read_answer, read_resource, refusal, skeptic_sentence
from .gates import Gates

ENVELOPE = frozenset({"id", "name", "type", "systemdata", "etag"})  # what only a GET has, at the root of the resource and nowhere deeper
METRIC_TIME = "%Y-%m-%dT%H:%M:%SZ"
BUSY = "something else is changing the resource right now, or its last operation did not work"
KEPT_MOST, KEPT_DEPTH, KEPT_BYTES = 120, 6, 8000  # the most entries of what the write keeps of the body that it sent, the deepest that they go and the most bytes of them (the check afterwards compares each, and a deeper part as a whole)
# The words of a refusal right before the change, as the end of "Meternaut did not change the <kind>: ...", for the two gates of the owner.
GATES = {"outside": "the resource is not in a resource group on the owner's list of places where a real change may be made", "switch-off": "the owner has not allowed changes of real resources"}
Aim = tuple[str, float, float]


class Cannot(Stop, Unreadable):
    """No change can be made: `key` is the key of cases/proposals.py CANNOT that says why (the request that asks the person instead keeps it), and the text is the end of a sentence for a refusal."""

    def __init__(self, key: str, text: str = "") -> None:
        super().__init__(text or proposals.CANNOT[key])
        self.key = key


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _whole(value: object) -> bool:
    return _number(value) and value == int(value)  # type: ignore[arg-type]


def _countlike(path: str) -> bool:
    """Whether the last key of a path names a count or a size of what the resource holds (proposals.countlike, the one gate of the AI side too): the only numbers that Meternaut lowers, because lowering a
    period (a retention in days), a version, a state or a flag can destroy what is kept or means something else. It is asked at the plan and again at the re-check right before the write."""
    return proposals.countlike(path)


def aims_of(settings: tuple[proposals.Setting, ...]) -> list[Aim]:
    """The settings that this family may make, as (path, from, to), or Cannot('unsupported'): one to three, each a path of plain keys, a number that goes down to one that is not below nothing, and a
    whole number only to a whole number. A path is not named twice. Or Cannot('not-a-count') when the last key of a path is not a count of units."""
    found = [(item.path, item.now, item.to) for item in settings]
    if not found or len({path.lower() for path, _, _ in found}) != len(found):
        raise Cannot("unsupported")
    if any(not words.SETTING_PATH.fullmatch(path) or not _number(now) or not _number(to) or not 0 <= to < now or (_whole(now) and not _whole(to)) for path, now, to in found):
        raise Cannot("unsupported")
    if not all(_countlike(path) for path, _, _ in found):
        raise Cannot("not-a-count")
    return found  # type: ignore[return-value]


def _key(node: object, word: str) -> str | None:
    """The one key of a dict that is this word in any case; None when there is none or two."""
    found = [key for key in node if isinstance(key, str) and key.lower() == word.lower()] if isinstance(node, dict) else []
    return found[0] if len(found) == 1 else None


def find(resource: dict, path: str) -> tuple[dict, str, str] | None:
    """Where a key path is in the live resource: the dict that holds it, its key and the path in the live spelling (relative to `properties`, as the tools show it, except a path at the root, words.at_root).
    None when it is not there or runs through a list."""
    keys = path.split(".")
    node: object = resource
    if not words.at_root(path):
        node = resource.get(_key(resource, "properties") or "")
    spelled = []
    for word in keys:
        key = _key(node, word)
        if key is None:
            return None
        spelled.append(key)
        parent, node = node, node[key]  # type: ignore[index]
    return parent, key, ".".join(spelled)  # type: ignore[return-value]


def provisioning_of(resource: dict) -> str:
    """The provisioning state of the resource in lower case, from `provisioningState` in any case under `properties` and at the root; a state that is not `succeeded` wins over one that is, and empty
    when none is shown."""
    states = []
    for node in (resource.get(_key(resource, "properties") or ""), resource):
        state = node.get(_key(node, "provisioningState") or "") if isinstance(node, dict) else None
        if isinstance(state, str) and state.strip():
            states.append(state.strip().lower()[:30])
    return next((state for state in states if state != "succeeded"), states[0] if states else "")


def values_of(resource: dict, aims: list[Aim]) -> list[object]:
    """What the live resource shows at each path of the settings: the plain number, or None when the path is not there or is no plain number."""
    shown = [find(resource, path) for path, _, _ in aims]
    return [w[0][w[1]] if w is not None and _number(w[0][w[1]]) else None for w in shown]


def judge(resource: dict, aims: list[Aim]) -> tuple[str, str] | None:
    """What stops the change on the live resource, as (the key of CANNOT, the end of a sentence), in the order unsupported, busy, mismatch; None when nothing does."""
    shown = values_of(resource, aims)
    for (path, _, _), value in zip(aims, shown):
        if value is None:
            return "unsupported", f"{proposals.label(path)} is not a plain number of the resource as Azure shows it now"
    if provisioning_of(resource) not in ("", "succeeded"):
        return "busy", BUSY
    for (path, now, _), value in zip(aims, shown):
        if value != now:
            return "mismatch", f"{proposals.label(path)} is {proposals.shown(value)} now and was {proposals.shown(now)} when the request was made"
    return None


def api_version(listing: object, collection: str) -> str | None:
    """The newest api-version of a resource type that is not a preview, from the answer of "Providers - Get"; None when the type is not listed or has none."""
    kinds = listing.get("resourceTypes") if isinstance(listing, dict) else None
    for item in kinds if isinstance(kinds, list) else []:
        if isinstance(item, dict) and str(item.get("resourceType", "")).lower() == collection.lower():
            return max((v for v in item.get("apiVersions", []) if isinstance(v, str) and calls.RELEASED.fullmatch(v)), default=None)
    return None


def aim_of(plan: PlanRecord) -> tuple[list[Aim], str]:
    """What a plan changes: its settings as (path, from, to) and the api-version that it is made with. A plan that names anything else is refused before it is used in a call."""
    target = plan.target if isinstance(plan.target, dict) else {}
    items = target.get("set") if isinstance(target.get("set"), list) else []
    api = target.get("apiVersion")
    try:
        aims = aims_of(tuple(proposals.Setting(i.get("path"), i.get("from"), i.get("to")) for i in items if isinstance(i, dict) and isinstance(i.get("path"), str)))
    except Cannot as error:
        raise Stop("a number of the request is not a count of units, and only counts of units are lowered" if error.key == "not-a-count"
                   else "the request names a change of a number that Meternaut does not make") from error
    if len(aims) != len(items) or not isinstance(api, str) or not calls.RELEASED.fullmatch(api):
        raise Stop("the request names a change of a number that Meternaut does not make")
    return aims, api


def _strip(resource: dict) -> dict:
    """The body without what Azure fills in itself, and only at the root: `id`, `name`, `type`, `systemData` and `etag`, and the `provisioningState` that is a direct child of the root `properties` (Azure's one
    place for it: a `provisioningState` at the root is a value like any other and stays). Nothing deeper is touched, whatever its key is called: a part of the resource with an etag or a state of its own, a tag
    and a map that somebody filled in are sent back as they were read, as `az resource update` sends them."""
    return {key: ({name: found for name, found in value.items() if str(name).lower() != "provisioningstate"} if str(key).lower() == "properties" and isinstance(value, dict) else value)
            for key, value in resource.items() if str(key).lower() not in ENVELOPE}


def put_body(resource: dict, aims: list[Aim]) -> dict:
    """The body of the PUT: the resource as it was read, without what Azure fills in itself, with the numbers changed and nothing else. Raises Stop when a number is not where it was."""
    body = copy.deepcopy(resource)
    for path, _, to in aims:
        where = find(body, path)
        if where is None:
            raise Stop("the resource changed after it was checked: a number of the request is not in it any more")
        where[0][where[1]] = int(to) if isinstance(where[0][where[1]], int) and _whole(to) else to
    return _strip(body)


_NOTHING = object()  # what a value holds when it holds no number and no boolean


def _counted(node: object) -> object:
    """The numbers and the booleans of a value, and nothing else, in a form that does not depend on how Azure writes them or in what order it lists them: a whole number is one number whether Azure writes 2
    or 2.0, `systemData` is left out, and the items of a list are sorted (a list is compared as a multiset: a reorder is no difference, a changed item is). A text is not compared, so that what Azure
    rewrites by itself (a timestamp, a state) is no difference, and no text of the approver's reading is kept. `_NOTHING` when the value holds none."""
    if isinstance(node, bool):
        return node
    if isinstance(node, (int, float)):
        return int(node) if isinstance(node, float) and node.is_integer() else node
    if isinstance(node, dict):
        found = {key: item for key, value in node.items() if str(key).lower() != "systemdata" and (item := _counted(value)) is not _NOTHING}
        return found or _NOTHING
    if isinstance(node, list):
        found = sorted((item for value in node if (item := _counted(value)) is not _NOTHING), key=lambda item: json.dumps(item, sort_keys=True, separators=(",", ":")))
        return found or _NOTHING
    return _NOTHING


def _entries(node: object, depth: int, path: str = "") -> dict[str, str]:
    """A short hash for each part of a body that holds a number or a boolean, by its path: each key down to `depth` keys, and a part below that, or a list, as one. A part that holds none has no entry."""
    if isinstance(node, dict) and node and depth:
        return {name: found for key, value in node.items() if str(key).lower() != "systemdata"
                for name, found in _entries(value, depth - 1, f"{path}.{key}" if path else str(key)).items()}
    counted = _counted(node)
    return {} if counted is _NOTHING else {path: hashlib.sha256(json.dumps(counted, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:6]}


def kept_of(body: dict) -> dict:
    """What the write keeps of the body that it sent, for the check that comes after it (possibly in another request): the hash of each part of it that holds a number or a boolean, as deep as KEPT_MOST
    entries and KEPT_BYTES bytes allow; nothing when even the first level is too large (the check then says that it could not compare)."""
    for depth in range(KEPT_DEPTH, 0, -1):
        found = _entries(body, depth)
        if len(found) <= KEPT_MOST and len(json.dumps(found)) <= KEPT_BYTES:
            return {"depth": depth, "hashes": found}
    return {}


def differences(resource: dict, kept: object) -> list[str] | None:
    """The parts of the body that was sent, with a number or a boolean in them, which Azure shows differently now (a part that is not shown any more too), by path and in the order of the body; None
    when nothing was kept to compare with. What Azure adds that was not sent is not a difference, and neither is a text that Azure rewrites."""
    if not (isinstance(kept, dict) and isinstance(kept.get("hashes"), dict) and isinstance(kept.get("depth"), int) and 0 < kept["depth"] <= KEPT_DEPTH):
        return None
    now = _entries(_strip(resource), kept["depth"])
    return [path for path, found in kept["hashes"].items() if now.get(path) != found]


def read_total(env: Env, located: Located, name: str, days: int) -> float:
    """The total of a measurement over the last `days` days (Learn, "Metrics - List": the sum of the daily totals), read with the token of `env`. Raises Stop when it cannot be read."""
    end = env.clock().astimezone(dt.timezone.utc)
    span = "/".join(moment.strftime(METRIC_TIME) for moment in (end - dt.timedelta(days=days), end))
    try:
        data = env.azure.get(located.url(calls.METRICS, f"metricnames={quote(name, safe='')}&timespan={span}&interval=P1D&aggregation=Total", api=calls.METRICS_API)).json()
    except HttpError as error:
        if error.status in (401, 403):
            raise Stop(refusal(error, f"read {name}"), "azure_refused") from error
        raise Stop(f"{name} could not be read again ({error.status or 'no answer'})", unread=True) from error
    except Refused as error:
        raise Stop(f"the app may not read {name}", unread=True) from error
    found = data.get("value") if isinstance(data, dict) else None
    series = found[0].get("timeseries") if isinstance(found, list) and found and isinstance(found[0], dict) else None
    totals = [p.get("total") for item in series or [] if isinstance(item, dict) for p in item.get("data", []) if isinstance(p, dict)]
    totals = [value for value in totals if _number(value) and value >= 0]
    if not totals:
        raise Stop(f"Azure Monitor shows no value of {name} to compare with, and a reading that cannot be made counts against the change", unread=True)
    return math.fsum(totals)


def cited(facts: object) -> list[dict]:
    """The measurements that the case cites, as typed values (name, total, days, and the unit and the days that had a value when the finding holds them), at most three: the ones that Azure Monitor can be
    asked for again by name, which are the platform metrics of the resource itself. A signal of another source (cases/signals.py: the bill, the logs, the alert history, the metrics of a parent) is
    evidence that stays in the facts and on the page, and is not read again by a name that only a metric of the resource has. The plan keeps them so that its words say a measurement as the page does."""
    facts = facts if isinstance(facts, dict) else {}
    metrics, days, units, seen, sources = (facts.get(key) if isinstance(facts.get(key), dict) else {} for key in ("metrics", "metricDays", "metricUnits", "metricDaysWithData", "metricSources"))
    rows = [{"name": name, "total": total, "days": days[name], "unit": units.get(name), "daysWithData": seen.get(name)} for name, total in metrics.items() if name in days and name not in sources]
    return [{"name": m.name, "total": m.total, "days": m.days, **({"unit": m.unit} if m.unit else {}), **({"daysWithData": m.seen} if m.seen is not None else {})}
            for m in words.measures({"measured": rows})]


def rests_on_signals_only(facts: object) -> bool:
    """Whether the measurements that a case cites are all signals of another source than a platform metric of the resource (`metricSources` names them): nothing that the plan could read again by name."""
    facts = facts if isinstance(facts, dict) else {}
    metrics, sources = (facts.get(key) if isinstance(facts.get(key), dict) else {} for key in ("metrics", "metricSources"))
    return bool(metrics) and all(name in sources for name in metrics)


class ChangeSetting(Family):
    """Lowers numbers of one resource to the smaller ones that a finding proposes, by a PUT of the resource as it was read. The numbers are data that code checked, never a model's words."""

    name = "change-setting"
    summary = words.SHOWN["change-setting"].summary
    does = "change the resource"
    recommendations = ("change",)
    reads_to_plan = True
    real = True  # held by the owner's line and the list of real groups (gates.py), and not by the planted gates

    def matches(self, resource_type: str) -> bool:
        return True

    def locate(self, resource_id: str, gates: Gates, api: str = "") -> Located:
        """The resource of an id in a group of REAL_CHANGE_SCOPES, at the api-version `api` when it is given. Raises Cannot (a Stop) when the id is not one that this family may change."""
        if calls.GENERIC_ID.fullmatch(resource_id or "") is None:
            raise Cannot("unsupported", "the request names a resource that is not a resource of the top level of a group")
        found = calls.located_for(resource_id, gates)
        if found is None:
            raise Cannot("outside", GATES["outside"])
        located = Located(*found)
        return replace(located, kind=replace(located.kind, api=api))

    # -- the facts and the plan ------------------------------------------------------------------------------------------------------------------------------

    def closed(self, env: Env, lead: object) -> tuple[list[Aim], Located]:
        """The checks that need no read, in the order that the plan is made in: the settings (the count gate), the resource in a group of the owner's list while his line is on, and the do-not-touch note.
        Returns the settings and the located resource; raises Cannot with the key of the gate that is closed. `facts` runs it first, and so does the Watch, which takes a request back for a closed gate
        whatever else stops it short of the family."""
        found = proposals.settings(getattr(lead, "facts", {}))
        if not found:
            raise Unreadable("the finding proposes no number to change")  # the family does not apply: nothing is said about it
        aims = aims_of(found)
        located = self.locate(getattr(lead, "resource_id"), env.gates)
        why = env.gates.why_not_real(located.scope.subscription, located.scope.group)
        if why:
            raise Cannot(why, GATES[why])
        if located.path.lower() in env.do_not_touch():
            raise Cannot("do-not-touch")
        return aims, located

    def own(self, plan: PlanRecord) -> str:
        """The key of proposals.CANNOT that refuses the plan's own target (the count gate, a path or a number that is no plain lowering), or "": the check that the re-check right before the write makes
        (`aim_of`), with no read. A plan that was made under another gate is judged by the gate of today, whatever the finding proposes now."""
        try:
            aim_of(plan)
        except Stop as stop:
            return stop.__cause__.key if isinstance(stop.__cause__, Cannot) else "unsupported"
        return ""

    def facts(self, env: Env, lead: object, located: Located | None = None) -> dict:
        """What the plan needs from Azure, in this order: the settings, the owner's gates, the do-not-touch note (`closed`), the api-version that the provider lists, the resource and its locks. Raises Cannot."""
        aims, located = self.closed(env, lead)
        try:
            listing = env.azure.get(f"https://{calls.ARM_HOST}/subscriptions/{located.scope.subscription}/providers/{located.kind.provider}?api-version={calls.PROVIDERS_API}").json()
            api = api_version(listing, located.kind.collection)
            if api is None:
                raise Cannot("no-version")
            located = replace(located, kind=replace(located.kind, api=api))
            resource = read_resource(env, located)
            locked = resource is not None and self.locked(env, located)
        except Cannot:
            raise
        except (Stop, HttpError, Refused) as error:
            raise Cannot("unreadable") from error
        if resource is None:
            raise Cannot("unreadable")
        if locked:
            raise Cannot("locked")
        return {"resource": resource, "api": api, "aims": aims}

    def plan(self, case: CaseRecord, lead: object, facts: dict, located: Located, gates: Gates) -> Planned:
        resource, api, aims = facts["resource"], facts["api"], facts["aims"]
        stopped = judge(resource, aims)
        if stopped is not None:
            raise Cannot(stopped[0])
        if rests_on_signals_only(getattr(lead, "facts", {})):
            raise Cannot("unsupported", "the measurements that the request rests on cannot be read again by name just before a change")
        target = {"set": [{"path": find(resource, path)[2], "from": now, "to": to} for path, now, to in aims],  # type: ignore[index]
                  "apiVersion": api, "location": clean_text(str(resource.get("location") or ""), 40)}
        group, name = clean_text(getattr(lead, "resource_group"), 90), clean_text(getattr(lead, "name"), 120)
        pre = {"family": self.name, "resourceType": getattr(lead, "resource_type").lower(), "resourceGroup": group.lower(), "measured": cited(getattr(lead, "facts", {}))}
        kind = words.kind_words(getattr(lead, "resource_id"), getattr(lead, "resource_type"))
        said = words.setting_words(kind, name, group, target, pre)  # the words that the pages show are the words of the record: one text
        reading = words.measured_text(pre)
        return Planned(
            title=said.headline, what_changes=f"{said.change} {said.rechecked}", could_go_wrong=f"{said.risk} {skeptic_sentence(case)}", undo=said.undo,
            evidence=evidence_text(lead, f"the {kind} shows {words.changes_text(target, 'now')} as Azure returns it now (read by code)." + (f" {reading}, which the AI's tools read and code checked." if reading else ""), case),
            target=target, preconditions=pre, saving_usd_month=case.saving_usd_month if (case.saving_usd_month or 0) > 0 else None)

    # -- the re-check -------------------------------------------------------------------------------------------------------------------------------------------

    def recheck(self, env: Env, plan: PlanRecord) -> tuple[Located, dict | None]:
        """Reads the resource again with the token of `env` and checks everything that the plan states: the same resource in a real group while the owner's line is on, no lock and no do-not-touch
        note, the last operation worked, every number as it was, and each cited measurement not above what the plan recorded. Raises Stop. Makes no call but reads."""
        aims, api = aim_of(plan)
        located = self.locate(plan.resource_id, env.gates, api)
        pre = plan.preconditions if isinstance(plan.preconditions, dict) else {}
        if pre.get("family") != plan.family or str(pre.get("resourceGroup", "")).lower() != located.scope.group.lower():
            raise Stop("the details of the request do not fit the resource that it names")
        why = env.gates.why_not_real(located.scope.subscription, located.scope.group)
        if why:
            raise Stop(GATES[why])
        resource = self.read(env, located)
        if resource is None:
            return located, None
        if str(resource.get("id", "")).lower() != plan.resource_id.lower():
            raise Stop("Azure answered with another resource than the one in the request")
        if plan.resource_id.lower() in env.do_not_touch():
            raise Stop("a person marked the resource do-not-touch after the request was made")
        if self.locked(env, located):
            raise Stop("the resource or its resource group has a management lock")
        if not self.already(plan, resource):
            stopped = judge(resource, aims)
            if stopped is not None:
                raise Stop(stopped[1])
            for m in words.measures(pre):
                now = read_total(env, located, m.name, m.days)
                if now > m.total:
                    raise Stop(f"{m.name} is {words.quantity(now, m.unit)} in {words.days_text(m.days)}, above the {words.quantity(m.total, m.unit)} that the request was made with, so something may use the resource")
        return located, resource

    def already(self, plan: PlanRecord, resource: dict) -> str:
        try:
            aims, _ = aim_of(plan)
        except Stop:
            return ""
        if provisioning_of(resource) in ("", "succeeded") and values_of(resource, aims) == [to for _, _, to in aims]:
            return f"The {words.plan_kind(plan)} already showed {words.changes_text(plan.target, 'new')}. Nothing to change."
        return ""

    # -- the change and the check after it ---------------------------------------------------------------------------------------------------------------------

    def call(self) -> calls.Call:
        return calls.RESOURCE_PUT

    def write(self, env: Env, plan: PlanRecord, located: Located):
        aims, _ = aim_of(plan)
        read = read_answer(env, located)  # read once more, as late as it can be: the body is this reading with the numbers changed
        if read is None:
            raise Stop("the resource does not exist any more")
        resource, etag = read
        stopped = judge(resource, aims)
        if stopped is not None:
            raise Stop(f"the resource changed after it was checked: {stopped[1]}")
        body = put_body(resource, aims)
        try:
            answer = env.azure.write(self.call(), located.url(), body, {"If-Match": etag} if etag else None)  # the reading and the write are one: a change in between is refused (412), and so is a resource that is gone
        except HttpError as error:
            if error.status == 412:
                raise Stop(f"the {words.plan_kind(plan)} changed just before the change was made") from error
            raise
        env.kept["sent"] = kept_of(body)
        return answer

    def verify(self, env: Env, plan: PlanRecord) -> Verdict:
        try:
            aims, api = aim_of(plan)
            resource = read_resource(env, self.locate(plan.resource_id, env.gates, api))
        except Stop:
            return Verdict("unknown", "The resource could not be read, so it is not known what it shows now.")
        if resource is None:
            return Verdict("unknown", "The resource could not be found, so it is not known what it shows now.")
        state, shown = provisioning_of(resource), values_of(resource, aims)
        evidence: dict = {"values": shown, "provisioning": state}
        if state in ("failed", "canceled"):
            return Verdict("failed", "Azure shows that the last operation on the resource did not work. The numbers that it shows may be the ones that were asked for, and the resource may keep running as it did.", evidence)
        if state in ("", "succeeded"):
            kind = words.plan_kind(plan)
            if shown == [to for _, _, to in aims]:
                now = words.changes_text(plan.target, "new")
                more = differences(resource, env.kept.get("sent"))
                evidence.update(now=f"{now}.", compared=more is not None, **({"differences": clean_text(", ".join(more[:3]) + (f" and {len(more) - 3} more" if len(more) > 3 else ""), 300)} if more else {}))
                return Verdict("done", f"Azure shows the {kind} with {now}, and its last operation worked. {words.compared_text(evidence)}".strip(), evidence)
            if state == "succeeded":  # a third number is a failure only when Azure shows that it is done: with no state shown it may still be on its way, and the timer reads it again
                for (path, old, new), found in zip(aims, shown):
                    if found != new and found != old:
                        at = "no number" if found is None else proposals.shown(found)
                        return Verdict("failed", f"Azure shows {proposals.label(path)} at {at}, which is neither the old value {proposals.shown(old)} nor the new value {proposals.shown(new)}.", evidence)
        return Verdict("pending" if state in ("", "succeeded", "updating") else "unknown", "Azure does not show the new numbers as made yet.", evidence)

    def cost_check(self, before_30d, after_total, days_after):
        return per_day_check(before_30d, after_total, days_after, "the resource")

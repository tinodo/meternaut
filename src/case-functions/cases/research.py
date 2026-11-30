"""A manual, bounded investigation of one automatically selected question. There is no case publisher."""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import time
from types import SimpleNamespace
from typing import Callable, Collection, Mapping

from . import agents, bill_evidence as bill, config, harness, scope, shadow, shadow_agenda as agenda, switches
from .arm import Arm
from .events import History
from .foundry import Foundry, FoundryError
from .http import GUID, Client, HttpError, Refused, Transport, allowed_calls, default_transport, foundry_calls
from .identity import Identity, IdentityError
from .investigate import _metrics, parse_answer, parse_finding
from .loop_config import STORE_ACCOUNT_NAME
from .memory_store import stamp, utc_now
from .models import StoreError
from .redact import Redactor
from .roles import MAX_CITED_NAME, RoleError, clean_text
from .store import KEY, RESEARCH as TABLE, SWITCHES, TableStore
from .toolbox import SCOPE_ID, Toolbox, type_of_id

JOB = "research-shadow"
ID = re.compile(r"[a-f0-9]{32}")
MAX_SNAPSHOT_AGE = dt.timedelta(days=7)
MAX_RESOURCES = 5
MAX_CALLS = 20
MAX_TOKENS = 120_000
MAX_RESPONSES = 14
SALVAGE_SECONDS = 60.0
MAX_OUTPUT_TOKENS = 4_096
RESERVE_TOKENS = harness.BEAT_STEP_TOKENS + MAX_OUTPUT_TOKENS  # what one more model request may use: no request starts unless it fits under the target, except the one that asks for the answer
MAX_MEASUREMENTS = 6
MAX_FACTS = 30
MAX_SAMPLED = 14
MAX_FAILURE = 300  # the words of the service when it fails: its code and message, cut
MAX_RESULT_CHARS = 26_000  # a property of a table row holds at most 32,768 characters
PREPARE_SECONDS = 180.0
INVESTIGATE_SECONDS = 360.0
LEDGER_SECONDS = 30.0
INQUIRY_LANES = ("material", "dispersed", "exploration")  # a charge that the bill ties to no resource names nothing to look at
WITHHELD = frozenset({"advisor_items"})  # the comparison with Azure Advisor is a later, separate proof; no other tool of the Investigator is withheld
ARM_READS = tuple(call for call in allowed_calls() if "Advisor" not in call[1].pattern)  # every read that the tools of a Watch make (a query is the only POST), but the read of Advisor
METER_LABEL = bill.Grain("meter-label", ("ResourceGuid", "Meter"))
BLOCKERS = ("workload-requirements-not-established", "exact-transition-not-checked", "net-cost-not-verified", "advisor-not-compared")
RESULTS = ("investigated", "no-question", "unattributed", "invalid-snapshot", "snapshot-stale", "scope-unavailable", "resources-not-observed", "inventory-unavailable", "meter-unresolved",
           "agent-unavailable", "agent-failed", "agent-answer-unreadable", "agent-budget", "no-evidence-read", "paused", "checkpoint-unavailable", "configuration-unavailable")


def store_calls(account: str, billing: str, request: str) -> tuple[tuple[str, re.Pattern[str]], ...]:
    host = re.escape(f"https://{account}.table.core.windows.net")
    return (
        ("POST", re.compile(host + "/Tables", re.I)),
        ("POST", re.compile(host + f"/{TABLE}", re.I)),
        ("GET", re.compile(host + rf"/{TABLE}\(PartitionKey='{request}',RowKey='result'\)", re.I)),
        ("GET", re.compile(host + rf"/{shadow.TABLE}\(PartitionKey='{billing}',RowKey='{KEY}'\)", re.I)),
        ("GET", re.compile(host + rf"/{SWITCHES}\(PartitionKey='w',RowKey='(?:all|investigation)'\)", re.I)),
    )


class ResearchStore(TableStore):
    def _ensure(self, table: str) -> None:
        if table != TABLE:
            raise StoreError("research can only write its own ledger")
        super()._ensure(table)

    def evidence(self, table: str, request: str, key: str) -> dict | None:
        row, _ = self._get(table, request, key)
        if row is None:
            return None
        try:
            data = shadow.Checkpoint.from_json(row["data"]).evidence
        except (ValueError, KeyError, TypeError, RecursionError):
            raise StoreError("the research checkpoint is unreadable") from None
        if not isinstance(data, dict):
            raise StoreError("the research checkpoint is not an object")
        return data

    def enter(self, request: str, key: str, evidence: dict) -> bool:
        return self._insert(TABLE, request, key, shadow.Checkpoint(evidence))


def _read_back(st: ResearchStore, request: str, history: History) -> None:
    record = st.evidence(TABLE, request, "result")
    if record is None:
        history.emit("research.skipped", reason="no-finish-checkpoint")
        return
    fields = ("questions", "resources", "observations", "hypotheses")
    state = record.get("state")
    if state not in RESULTS or any(type(record.get(key)) is not int or record[key] < 0 for key in fields):
        raise StoreError("the research result has invalid fields")
    tokens = {"tokens": record["tokens"]} if type(record.get("tokens")) is int and record["tokens"] >= 0 else {}
    history.emit("research.finished", state=state, **{key: record[key] for key in fields}, **tokens)


def _policy_states(arm: Arm, subscriptions: tuple[str, ...], resources: tuple[str, ...]) -> dict:
    query = ("// meternaut:research-policy-states\npolicyresources | where type =~ 'microsoft.policyinsights/policystates' "
             "| where tolower(tostring(properties.resourceId)) in (" + ", ".join(json.dumps(value) for value in resources) + ") "
             "| summarize evaluations=count() by state=tostring(properties.complianceState)")
    try:
        rows = arm.graph_many(subscriptions, query)
    except (HttpError, Refused, IdentityError):
        return {"source": "azure-policy-state", "read": "unavailable", "transition": "unknown"}
    wanted = {"Compliant", "NonCompliant", "Exempt", "Conflicting", "NotStarted", "Unknown"}
    counts: dict[str, int] = {}
    for row in rows:
        state = row.get("state")
        label = state if isinstance(state, str) and state in wanted else "Unknown"
        n = row.get("evaluations")
        if type(n) is not int or n < 0:
            return {"source": "azure-policy-state", "read": "invalid", "transition": "unknown"}
        counts[label] = counts.get(label, 0) + n
    return {"source": "azure-policy-state", "read": "observed" if counts else "no-evaluations-returned", "counts": counts, "transition": "unknown"}


def _meter_label(arm: Arm, resource: str, question: Mapping, period: Mapping, redact: Redactor) -> dict[str, str]:
    """Resolve the selected GUID's label; the cost remains the amount in the reconciled receipt."""
    meter = question["meter"]
    read = bill.read(arm, resource.split("/")[2], dt.date.fromisoformat(period["first"]), dt.date.fromisoformat(period["last"]),
                     "ActualCost", METER_LABEL, where=("ResourceGuid", (meter,)), also=("ResourceId", (resource,)))
    record = {"source": shadow.SOURCE, "state": read.state}
    if read.state != "read":
        return record
    names = {line.dimensions[1] for line in read.lines if line.currency == question["currency"]}
    if any(line.dimensions[0] != meter for line in read.lines) or len(names) != 1:
        return {**record, "state": "label-unresolved"}
    name = next(iter(names))
    if not name or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .&'()+,/%_-]{0,119}", name) or re.search(GUID, name) or redact(name) != name:
        return {**record, "state": "label-unresolved"}
    return {**record, "name": name}


class QuestionTools(Toolbox):
    def select(self, resources: tuple[str, ...]) -> dict[str, str]:
        """Use the toolbox's exact-ID resolver and give handles to the billed resources, so that the Investigator has somewhere to start."""
        self._resolve(list(resources))
        found = {}
        for resource in resources:
            entry = self._entries.get(resource)
            if entry is not None and (handle := self._show(entry, {})) is not None:
                found[handle] = entry.resource.resource_type.lower()
        return found


def _toolbox_read(toolbox: Toolbox, name: str, args: dict) -> str:
    """Every read tool of the Investigator works, as in a Watch. What a tool may reach is bounded by the calls that this job's client lists, which holds reads only."""
    if name in WITHHELD:
        return '{"error":"not-available-in-this-inquiry"}'
    return toolbox.call(name, args)


def _inquiry(question: Mapping, label: Mapping, period: Mapping, handles: Mapping[str, str], policy: Mapping, max_calls: int) -> str:
    """What the Investigator is asked, in the shape that its instructions describe for a part of the estate (a budget of tool calls and a beat with its kinds), and the question that the bill raised.
    It holds no method: what to look at, and how, is the agent's own choice."""
    return json.dumps({"budget": {"toolCalls": max_calls},
                       "beat": {"number": 1, "of": 1, "focus": sorted(set(handles.values()))},
                       "inquiry": {"question": question["question"],
                                   "charge": {"meter": label["name"], "period": period, "currency": question["currency"], "billed": question["billedCost"],
                                              "resources": question["resourceCount"]},
                                   "startingPoints": handles, "policy": policy}},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _hypotheses(answer: str, toolbox: Toolbox, redact: Redactor) -> tuple[list[dict], list[dict], list[str]]:
    """What the answer held and what it did not. A finding about resources that the tools showed is held for an independent review, with its cited measurements that code confirmed: the Watch's rule,
    that a finding without a confirmed measurement is left to a person. Code drops a finding that is not well formed, one about a handle that no tool showed, one that cites a measurement that
    the tools did not return, and a claim of no use that no confirmed measurement supports. The reason is a word, and what the AI says that it examined is kept."""
    findings, examined = parse_answer(answer)
    hypotheses, dropped = [], []
    for index, raw in enumerate(findings[:agents.MAX_FINDINGS], 1):
        finding, claimed, citations = parse_finding(index, raw)
        confirmed: list[dict] = []
        mismatched = 0
        if finding.reason or not claimed:
            why = "malformed"
        elif not set(claimed).issubset(toolbox.handles):
            why = "unknown-handle"
        else:
            for item in citations[:12] if isinstance(citations, list) else []:
                handle, metric, value = (item.get("handle"), item.get("metric"), item.get("total")) if isinstance(item, dict) else (None, None, None)
                if (isinstance(handle, str) and handle in claimed and isinstance(metric, str) and type(value) in (int, float)
                        and _metrics(toolbox.evidence, handle).get(metric) == value):
                    confirmed.append({"handle": handle, "metric": metric, "total": value})
                else:
                    mismatched += 1
            why = "citation-mismatch" if mismatched else "no-usage-unconfirmed" if finding.basis == "no-usage" and not confirmed else ""
        if why:
            dropped.append({"why": why, "basis": finding.basis, "proposal": finding.proposal, "summary": redact(finding.summary)})
            continue
        about = [{"type": toolbox.handles[handle].resource_type.lower(), "name": clean_text(toolbox.handles[handle].name, 100)} for handle in claimed[:12]]
        hypotheses.append({"handles": claimed, "about": about, "basis": finding.basis, "proposal": finding.proposal, "hypothesis": redact(finding.summary), "measurements": confirmed,
                           "confirmed": bool(confirmed) and {item["handle"] for item in confirmed} == set(claimed), "status": "needs-independent-review", "blockers": BLOCKERS})
    return hypotheses, dropped, [redact(phrase) for phrase in examined]


def _number(value: object) -> int | float | None:
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _fact(value: object) -> bool | int | float | str | list | None:
    """A value that a tool showed of a resource: a flag, a number or a short word, or up to three of them where the items of a list differ."""
    if isinstance(value, list):
        kept = [item for item in (_fact(item) for item in value[:3]) if item is not None and not isinstance(item, list)]
        return kept or None
    if isinstance(value, bool) or type(value) is int or (type(value) is float and math.isfinite(value)):
        return value
    return clean_text(value, 60) if isinstance(value, str) else None


def _sample(toolbox: Toolbox, handles: Mapping[str, str], cited: Collection[str]) -> list[dict]:
    """What the tools showed of the resources that the Investigator looked at: the billed resources that it started from, those that its findings name and those that a tool read more of than a
    name and a type. For each, the type, the name, whether it was billed or found, the typed properties that a tool showed and the totals of the measurements. A private record for the operations role."""
    looked = [handle for handle, shown in toolbox.evidence.items() if shown.get("properties") or shown.get("metrics") or shown.get("history")]
    sample = []
    for handle in list(dict.fromkeys([*handles, *cited, *looked]))[:MAX_SAMPLED]:
        resource = toolbox.handles.get(handle)
        if resource is None:
            continue
        shown = toolbox.evidence.get(handle, {})
        metrics, properties = shown.get("metrics"), shown.get("properties")
        measurements = []
        for metric, aggregate in (list(metrics.items())[:MAX_MEASUREMENTS] if isinstance(metrics, dict) else []):
            if isinstance(aggregate, dict):
                measurements.append({"metric": clean_text(metric, 80), "total": _number(aggregate.get("total")), "unit": clean_text(aggregate.get("unit") or "", 24),
                                     "days": _number(aggregate.get("days")), "daysWithData": _number(aggregate.get("days_with_data"))})
        facts = {}
        for key, value in (list(properties.items())[:MAX_FACTS] if isinstance(properties, dict) else []):
            kept = _fact(value)
            if kept is not None:
                facts[clean_text(key, MAX_CITED_NAME)] = kept
        sample.append({"type": resource.resource_type.lower(), "name": clean_text(resource.name, 100), "origin": "billed" if handle in handles else "found", "cited": handle in cited,
                       "facts": facts, "measurements": measurements})
    return sample


def _asked(arguments: object) -> str:
    """What the Investigator asked of a tool, as short `name=value` words: its own arguments, which hold handles and the words that tools offer."""
    if not isinstance(arguments, dict):
        return ""
    words = []
    for key, value in list(arguments.items())[:6]:
        if isinstance(value, (list, tuple)):
            value = ",".join(str(item) for item in value[:6] if isinstance(item, (str, int, float)) and not isinstance(item, bool))
        if value is None or value == "" or isinstance(value, (dict, list, tuple)):
            continue
        words.append(f"{clean_text(key, 24)}={clean_text(value, 60)}")
    return " ".join(words)[:160]


def _reads(toolbox: Toolbox, since: int, redact: Redactor, seconds: Mapping[int, float] | None = None) -> list[dict]:
    """The calls that the Investigator made, in order: the tool, whether it answered, what it asked and how long the tool took."""
    return [{"tool": call["name"], "answered": bool(call["ok"]), "asked": redact(_asked(call.get("arguments"))),
             **({"seconds": seconds[number]} if seconds is not None and number in seconds else {})} for number, call in enumerate(toolbox.log[since:], since)]


def _within_limit(result: dict) -> dict:
    """The result as it is saved. A row of the table holds at most 32,768 characters, so what is longest and least needed is left out in steps (the settings of the resources that no idea names
    first), and the result says so."""
    kept = dict(result)
    for step in ("uncited", "facts", "measurements", "sample", "reads"):
        if len(json.dumps(kept, separators=(",", ":"), ensure_ascii=True)) <= MAX_RESULT_CHARS:
            break
        kept["trimmed"] = True
        if step in ("sample", "reads"):
            kept.pop(step, None)
        elif step == "uncited":
            kept["sample"] = [entry if entry.get("cited") else {key: value for key, value in entry.items() if key != "facts"} for entry in kept.get("sample", [])]
        else:
            kept["sample"] = [{key: value for key, value in entry.items() if key != step} for entry in kept.get("sample", [])]
    return kept


def _explore(settings: config.Settings, env: Mapping[str, str], st: ResearchStore, arm: Arm, resources: tuple[str, ...], estate: tuple[str, ...], question: Mapping, period: Mapping,
             clock: Callable[[], dt.datetime], monotonic: Callable[[], float], redact: Redactor, identity: Identity,
             transport: Transport, sleep: Callable[[float], None]) -> tuple[str, dict]:
    subscriptions = tuple(dict.fromkeys(value.split("/")[2] for value in resources))
    toolbox = QuestionTools(arm, tuple(dict.fromkeys([*subscriptions, *estate])), clock(), [])
    toolbox.monotonic = monotonic
    try:
        handles = toolbox.select(resources)
    except (HttpError, Refused, IdentityError):
        return "inventory-unavailable", {"sampledResources": len(resources), "blockers": BLOCKERS}
    facts: dict = {"resources": len(handles), "sampledResources": len(resources), "observations": 0, "hypotheses": 0, "blockers": BLOCKERS}
    if not handles:
        return "resources-not-observed", facts
    if not settings.investigate or not settings.foundry_endpoint or "/" not in settings.foundry_model_investigator:
        return "agent-unavailable", facts
    label = _meter_label(arm, resources[0], question, period, redact)
    facts["meterLabel"] = label
    if "name" not in label:
        return "meter-unresolved", facts
    control_state = _policy_states(arm, subscriptions, resources)
    facts["policy"] = control_state
    remaining = st.client.remaining()
    seconds = min(INVESTIGATE_SECONDS, remaining - LEDGER_SECONDS) if remaining is not None else INVESTIGATE_SECONDS
    if seconds <= 0:
        return "agent-unavailable", facts
    client = Client(foundry_calls(settings.foundry_endpoint, definitions=False), redact, transport=transport, sleep=sleep, monotonic=monotonic)
    client.deadline = monotonic() + seconds
    foundry = Foundry(settings.foundry_endpoint, client, lambda resource: identity.token(resource, within=client.remaining()), redact)
    gate = harness.build(settings, foundry, SimpleNamespace(store=st), env=env, clock=clock, monotonic=monotonic, redact=redact)
    gate.brake = harness.Brake(None, None, clock, redact)
    spec = agents.investigator(settings, toolbox.specs)
    admitted = None
    prefilled = len(toolbox.log)
    took: dict[int, float] = {}  # how long each tool call took, by its place in the log of the toolbox
    token_target = min(MAX_TOKENS, settings.investigate_max_tokens)
    if token_target < RESERVE_TOKENS:
        return "agent-budget", facts
    try:
        admitted = gate.use_stored(spec)
        seconds = client.remaining()
        if seconds is None or seconds <= 0:
            return "agent-unavailable", facts
        arm.client.deadline = monotonic() + seconds
        user_input = _inquiry(question, label, period, handles, control_state, min(MAX_CALLS, settings.investigate_max_calls))

        def read(name: str, args: dict) -> str:
            began, place = monotonic(), len(toolbox.log)
            try:
                return _toolbox_read(toolbox, name, args)
            finally:
                if len(toolbox.log) > place:
                    took[place] = round(monotonic() - began, 1)

        answer = gate.run(admitted, spec, user_input, read,
                          max_calls=min(MAX_CALLS, settings.investigate_max_calls), max_seconds=seconds,
                          max_tokens=token_target, max_responses=MAX_RESPONSES, reserve_tokens=RESERVE_TOKENS,
                          max_output_tokens=MAX_OUTPUT_TOKENS, salvage=lambda: SALVAGE_SECONDS)
        facts["tokens"] = answer.input_tokens + answer.output_tokens
        facts["forcedAnswer"] = bool(getattr(answer, "salvaged", False))
        if facts["tokens"] > token_target + RESERVE_TOKENS:  # the one request that asks for the answer at the limit may end over the target by what a step reserves
            return "agent-budget", facts
        hypotheses, dropped, examined = _hypotheses(answer.text, toolbox, redact)
        facts.update(hypotheses=len(hypotheses), notes=hypotheses, dropped=dropped, examined=examined)
        return ("investigated" if any(call["ok"] for call in toolbox.log[prefilled:]) else "no-evidence-read"), facts
    except FoundryError as error:
        partial = getattr(error, "partial", None)
        if partial is not None and partial.responses:
            facts["tokens"] = partial.input_tokens + partial.output_tokens
        facts["failure"] = redact(clean_text(str(error), MAX_FAILURE))
        if isinstance(error, harness.HarnessRefused) and error.reason == "request-budget":
            return "agent-budget", facts
        return ("agent-unavailable" if admitted is None else "agent-failed"), facts
    except RoleError as error:
        facts["failure"] = redact(clean_text(str(error), MAX_FAILURE))
        return "agent-answer-unreadable", facts
    finally:
        cited = [handle for note in facts.get("notes", []) for handle in note.get("handles", [])]
        facts.update(agentVersion=admitted,
                     observations=sum(bool(call["ok"]) for call in toolbox.log[prefilled:]),
                     reads=_reads(toolbox, prefilled, redact, took),
                     sample=_sample(toolbox, handles, cited))
        gate.close()


def run_research(request: str, billing: str, env: Mapping[str, str] | None = None, *, checkpoint_only: bool = False, clock: Callable[[], dt.datetime] = utc_now,
                 monotonic: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 transport: Transport = default_transport, fetch=None) -> None:
    if not ID.fullmatch(request) or not ID.fullmatch(billing):
        raise ValueError("the research needs valid billing and inquiry request ids")
    env = os.environ if env is None else env
    redact = Redactor()
    history = History(request, request, clock, redact)
    now = clock()
    try:
        account = (env.get(STORE_ACCOUNT_NAME) or "").strip()
        identity = Identity(env, sleep=sleep, **({"fetch": fetch} if fetch else {}))
        data_client = Client(store_calls(account, billing, request), redact, transport=transport, sleep=sleep, monotonic=monotonic)
        data_client.deadline = monotonic() + (LEDGER_SECONDS if checkpoint_only else PREPARE_SECONDS + INVESTIGATE_SECONDS + LEDGER_SECONDS)
        store = ResearchStore(data_client, lambda resource: identity.token(resource, within=data_client.remaining()), account, clock=clock)
        if checkpoint_only:
            _read_back(store, request, history)
            return
        settings = config.load(env)
        if switches.pulled(store, "all", "investigation"):
            history.emit("research.finished", state="paused")
            return
        if not store.enter(request, "started", {"billingRequest": billing, "at": stamp(now), "agendaVersion": 1, "maxTools": MAX_CALLS,
                                               "tokenTarget": MAX_TOKENS, "maxResponses": MAX_RESPONSES, "maxOutputTokens": MAX_OUTPUT_TOKENS,
                                               "maxAgentSeconds": INVESTIGATE_SECONDS}):
            _read_back(store, request, history)
            return
        history.emit("research.started")
        client = Client(ARM_READS, redact, transport=transport, sleep=sleep, monotonic=monotonic)
        client.deadline = monotonic() + PREPARE_SECONDS
        arm = Arm(client, lambda resource: identity.token(resource, within=client.remaining()))
        cached: dict[str, dict | None] = {}

        def recorded(key: str) -> dict | None:
            if key not in cached:
                cached[key] = store.evidence(shadow.TABLE, billing, key)
            return cached[key]

        result = {"questions": 0, "resources": 0, "observations": 0, "hypotheses": 0}
        try:
            present = scope.resolve(arm, settings, redact=redact)
            if present.notes:
                raise scope.ScopeError("the current scope is incomplete")
            ledger = agenda.prepare(billing, recorded, limit=1, rotation=int(request[:8], 16) % 1_000_001, authorized_scopes=present.subscriptions, lanes=INQUIRY_LANES)
            result["questions"] = len(ledger["selected"])
            store.enter(request, "agenda", ledger)
            recorded_at = dt.datetime.fromisoformat(ledger["billedEvidenceRecordedAt"].replace("Z", "+00:00"))
            if not dt.timedelta(0) <= now - recorded_at <= MAX_SNAPSHOT_AGE:
                state = "snapshot-stale"
            elif not ledger["selected"]:
                state = "no-question"
            else:
                question = ledger["selected"][0]
                targets = tuple(value for value in agenda.billed_resources(recorded, question, limit=MAX_RESOURCES, salt=request)
                                if SCOPE_ID.fullmatch(value) and type_of_id(value) and all(part not in (".", "..") for part in value.split("/")))
                if not targets:
                    state = "unattributed"
                else:
                    state, findings = _explore(settings, env, store, arm, targets, present.subscriptions, question, ledger["period"], clock, monotonic, redact, identity, transport, sleep)
                    result.update(findings)
        except agenda.AgendaError:
            state = "invalid-snapshot"
        except scope.ScopeError:
            state = "scope-unavailable"
        store.enter(request, "result", _within_limit({**result, "state": state, "decisionReady": False, "advisor": "not-compared", "finishedAt": stamp(clock())}))
        _read_back(store, request, history)
    except config.ConfigError:
        history.emit("research.finished", state="configuration-unavailable")
    except (StoreError, IdentityError, HttpError, Refused):
        history.emit("research.finished", state="checkpoint-unavailable")

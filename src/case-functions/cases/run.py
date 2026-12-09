"""One run of the Watch: find leads, let the investigation look for waste by itself, take the leads that are left through the two model roles, apply the guards,
write the History.

Nothing here changes Azure. The limits of docs/proposals/02-first-cases.md are applied here: the cases per run, the tokens per run and per
call, the deadline, the retries (in http.py) and the refusals of the model service. The investigation (investigate.py) has a budget of its own, and the time that it
takes is not taken from the deadline of the cases that follow it.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import logging
import os
import time
import uuid
from collections import Counter
from dataclasses import dataclass, replace
from typing import Callable, Mapping, Sequence

from . import config as cfg
from . import costs as cost_words
from . import advisor, decide, detectors, escalation, evidence, follow, guards, impact, investigate, restore, roles, surroundings, upkeep, usage, verify, wiring
from . import brief as brief_mod
from . import harness as harness_module
from . import scope as scope_mod
from .approvals import HELD_BACK, HELD_CASES, HELD_STATUSES, NOTHING_TO_SAY, UNUSED, is_fixture, is_own_part, lead_of
from .arm import Arm, scopes_of
from .brief import held_of, taken_back
from .detectors import DETECTOR_NAMES, Context, Estate, Lead
from .events import History, collapse
from .evidence import EvidenceError
from .foundry import Foundry
from .http import Client, HttpError, allowed_calls, default_transport, docs_calls
from .identity import Identity
from .memory_store import parse, stamp
from .modelcalls import ModelError, Models
from .models import ADVISE, AUTOMATED, COST_DAYS, GROUP_FACT, INVESTIGATION, CaseRecord, PlanRecord, RunRecord, StoreError, members
from .ownership import OwnerReader
from .redact import Redactor
from .roles import RoleError, clean_text

MAX_LEAD_EVENTS = 50
PROMPT_TOKEN_RESERVE = 2000
# What the reading of the subscriptions may use of the run's deadline. The rest is for the cases that follow (the Detective and the Skeptic) and for the checks around them; the
# investigation has a time of its own, which is not taken from the deadline. A subscription that the share has no time for is not read, and the History says which.
READ_SHARE = 0.6
# A subscription that was started inside the share may finish its own reads (Advisor, locks, cost lines) this much later; a call after that is refused by the client, as after the deadline.
READ_GRACE = 0.1
SCOPES_SHOWN = 5  # the subscriptions that run.started names, at eight characters each; it also carries their count
COST_IDS = 50  # the resource ids that one Cost Management query asks about
USE_MAX_RESOURCES = 30  # the resources whose use one Watch reads (one read of Azure Monitor for each of their metrics): the others wait for the next Watch
USE_MIN_SECONDS = 30  # the use of a resource is not read when the run has less time than this left: one read of Azure Monitor may take that long
# Who changed a resource is looked up with the Activity Log, for each finding that a person is to be asked about. The lookups of the Watch itself (the cases that it judges and the held findings that it
# finishes) have a budget of their own, so that the investigation's reads do not use it up; and no more than FINISH_LOOKUPS held findings are finished in one Watch.
LOOKUP_READS, LOOKUP_SECONDS = 30, 40.0
FINISH_LOOKUPS = 10
LOG = logging.getLogger("meternaut.run")


@dataclass
class Services:
    settings: cfg.Settings
    client: Client
    arm: Arm
    models: Models
    history: History
    redact: Redactor
    clock: Callable[[], dt.datetime]
    monotonic: Callable[[], float]
    extras: "wiring.Extras | None" = None
    foundry: "Foundry | None" = None
    # What surrounds the agents (cases/harness.py). The client of the Foundry project that run_watch makes always has one; a test that plays the agents gives none, or its own.
    harness: "harness_module.Harness | None" = None
    trigger: str = ""  # what started the run (execute sets it): cases/activity.py
    docs: "Client | None" = None  # the public documentation pages and nothing else (http.docs_calls): the investigation reads the reference page of a kind of resource with it (cases/ranges.py)


@dataclass
class Summary:
    ok: bool = True
    leads: int = 0
    cases: int = 0
    proposed: int = 0
    needs_human: int = 0
    dropped: int = 0
    errors: int = 0
    tokens: int = 0
    seconds: int = 0
    held: int = 0  # the findings held back because they cannot say what to look at, or by a rule (cases/upkeep.py)


class CaseEnded(Exception):
    """A case that cannot go on; the text says why."""


@dataclass
class Lookups:
    """The reader of the Activity Log that the lookups of one Watch share. investigate.owner_of takes anything that holds a reader in `owners`, and makes one at the first lookup when there is none."""

    owners: OwnerReader | None = None


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _figure(value: float | None) -> float | None:
    return None if value is None else round(value, 2)


def _cases(number: int) -> str:
    return "1 case was" if number == 1 else f"{number} cases were"


# The daily timer fires at the same minute every day, so a run is a few seconds or minutes short of whole days after the last one: this much slack keeps "seven days" from becoming eight.
TIMER_SLACK = dt.timedelta(hours=1)


def investigation_wait(s: Services, trigger: str) -> str | None:
    """None when the investigation is due; else the plain reason why it waits. A run that a person starts (any trigger but the daily timer) always investigates. The daily timer investigates when
    INVESTIGATE_EVERY_DAYS have passed since the last run that investigated, because a run costs about half a US dollar and the owner's standing limit of 10 a day and 40 a month for each caller is
    shared with the evaluations, the red team and the runs that people start.
    A store that cannot be read, or a time that cannot be read, means that the investigation waits: nothing is spent on a guess."""
    if trigger != "timer" or s.extras is None:
        return None
    every = s.settings.investigate_every_days
    try:
        runs = s.extras.store.runs_recent(60)
    except StoreError:
        return "the earlier runs could not be read, so the cost of another investigation was not weighed"
    now = s.clock()
    # A run that is dated after now (a clock that went back, or a record that somebody wrote) counts for nothing: it would hold the timer off for days that have not come.
    last = max((parsed for parsed in (_when(run.started_at) for run in runs if run.investigated) if parsed is not None and parsed <= now), default=None)
    if last is None:
        return None
    waited = now - last
    if waited >= dt.timedelta(days=every) - TIMER_SLACK:
        return None
    days = waited.days
    return f"the last investigation ran {days} day{'' if days == 1 else 's'} ago, and the timer investigates every {every} days (INVESTIGATE_EVERY_DAYS); a run that a person starts does it at once"


def _when(value: object) -> dt.datetime | None:
    try:
        return parse(str(value))
    except ValueError:
        return None


def work_case(s: Services, number: int, lead: Lead, context: Context, tokens_before: int, held: list[str] | None = None, owners: "Lookups | None" = None) -> tuple[str, int]:
    """One case, from the evidence to the result. Returns its status and the tokens that it used. `held` collects the words of the History for each case whose request was not made because the finding
    cannot say what to look at, or because a rule holds it back (cases/upkeep.py, cases/brief.py held_reason): the Watch counts them. `owners` holds the reader of the Activity Log for the lookup of who
    changed the resource, which a finding that asks to delete it needs before a request is made (cases/brief.py held_reason)."""
    h, st = s.history, s.settings
    case_id = f"{h.run_id[:8]}-c{number}"
    used = 0
    h.emit("case.started", caseId=case_id, leadId=lead.lead_id)
    identity = {"caseId": case_id, "leadId": lead.lead_id, "detector": lead.detector, "resourceName": clean_text(lead.name, 120),
                "resourceType": clean_text(lead.resource_type, 120), "resourceGroup": clean_text(lead.resource_group, 90), "costUsd30d": lead.cost_usd_30d}
    steps: list[dict] = []
    models: dict[str, str | None] = {"detective": st.model_detective, "skeptic": None}

    def save(status: str, recommendation: str | None, confidence: float | None, saving: float | None, summary: str, objections: list[str], flags_on: list[str],
             facts: dict, skeptic: str = "none") -> None:
        """The case goes to the store, when there is one, and a plan is made when a person could approve a change for it. A store that fails never stops the run."""
        ex = s.extras
        if ex is None:
            return
        now = stamp(s.clock())
        try:
            old = ex.store.case_get(f"k{lead.lead_id}")
            owner = _owner_for(s, owners, lead, old) if status in ("proposed", "needs_human") else {}  # a case that nobody is asked about takes no lookup: the reads of the Activity Log are few
            record = CaseRecord(
                case_id=f"k{lead.lead_id}", resource_id=lead.resource_id, resource_name=clean_text(lead.name, 120), resource_type=clean_text(lead.resource_type, 120),
                resource_group=clean_text(lead.resource_group, 90), subscription_id=lead.subscription_id, detector=lead.detector, run_id=h.run_id, status=status,
                recommendation=recommendation, confidence=confidence, saving_usd_month=saving, summary=clean_text(summary, 600),
                objections=tuple(clean_text(o, 300) for o in objections), guards=tuple(flags_on), models=dict(models), steps=tuple(steps), facts=facts,
                first_seen_at=old.first_seen_at if old and old.first_seen_at else now, updated_at=now, runs_seen=(old.runs_seen + 1) if old else 1, owner=owner, learned={"skeptic": skeptic},
                subscription_name=lead.subscription_name or (old.subscription_name if old else ""), advice=lead.advice or (old.advice if old else {}), **upkeep.cost_fields(lead, old))
            ex.store.case_put(record)
            if status in ("proposed", "needs_human"):
                upkeep.ask(ex, h, record, lead, held)
        except (StoreError, ValueError) as error:
            h.emit("run.note", note=clean_text(s.redact(f"the case could not be kept in the store: {error}"), 300))

    def ended(note: str) -> tuple[str, int]:
        h.emit("case.result", **identity, status="error", recommendation=None, confidence=None, monthlySavingUsd=None, summary=note, objections=[], guards=[])
        save("error", None, None, None, note, [], [], {})
        return "error", used

    def step(name: str, model: str | None, started: float, ok: bool, note: str | None = None, chat_tokens: tuple[int, int] | None = None) -> None:
        ms = int((s.monotonic() - started) * 1000)
        steps.append({"step": name, "model": model, "promptTokens": chat_tokens[0] if chat_tokens else None,
                      "completionTokens": chat_tokens[1] if chat_tokens else None, "ms": ms, "ok": ok, "note": note})
        h.emit("case.step", caseId=case_id, step=name, model=model, promptTokens=chat_tokens[0] if chat_tokens else None,
               completionTokens=chat_tokens[1] if chat_tokens else None, ms=ms, ok=ok, note=note)

    def role(name: str, model: str, system: str, user: str, parse: Callable[[str], object]):
        nonlocal used
        started = s.monotonic()
        if tokens_before + used + st.max_completion_tokens + PROMPT_TOKEN_RESERVE > st.max_tokens_per_run:
            step(name, model, started, False, "the token budget of the run was reached")
            raise CaseEnded("the token budget of the run was reached")
        chat = None
        try:
            chat = s.models.chat(model, system, user, st.max_completion_tokens)
            used += chat.total_tokens
            answer = parse(chat.text)
        except (ModelError, RoleError) as error:
            note = clean_text(s.redact(error), 200)
            step(name, model, started, False, note, (chat.prompt_tokens, chat.completion_tokens) if chat else None)
            raise CaseEnded(note) from error
        step(name, model, started, True, None, (chat.prompt_tokens, chat.completion_tokens))
        return answer

    started = s.monotonic()
    try:
        scope_locks: list[str] | None = []
        for scope in scopes_of(lead.resource_id):
            scope_locks += s.arm.locks_at(lead.subscription_id, scope)
    except HttpError:
        scope_locks = None
    fixture = s.extras is not None and is_fixture(lead, wiring.approval_settings(s.extras.settings))
    flags = guards.evaluate(lead, context, scope_locks, fixture=fixture)
    try:
        case = evidence.case_dto(number, evidence.model_lead(lead, fixture), flags)
    except EvidenceError as error:
        step("evidence", None, started, False, clean_text(error, 200))
        return ended(clean_text(error, 200))
    step("evidence", None, started, True)
    step("guards", None, s.monotonic(), True, ", ".join(flags.names) or "none")
    try:
        detective = role("detective", st.model_detective, roles.DETECTIVE_SYSTEM, roles.detective_user(case), roles.parse_detective)
        skeptic = None
        if detective.recommendation != "keep":
            skeptic = role("skeptic", st.model_skeptic, roles.SKEPTIC_SYSTEM, roles.skeptic_user(case, detective), roles.parse_skeptic)
    except CaseEnded as error:
        return ended(str(error))
    outcome = decide.decide(lead, flags, detective, skeptic)
    h.emit("case.result", **identity, status=outcome.status, recommendation=outcome.recommendation, confidence=outcome.confidence,
           monthlySavingUsd=_figure(outcome.monthly_saving_usd), summary=outcome.summary, objections=list(outcome.objections), guards=outcome.guards)
    models["skeptic"] = st.model_skeptic if skeptic else None
    save(outcome.status, outcome.recommendation, outcome.confidence, _figure(outcome.monthly_saving_usd), outcome.summary, list(outcome.objections), outcome.guards,
         case["facts"], skeptic.verdict if skeptic else "none")
    return outcome.status, used


def _recently_judged(s: Services, lead: Lead) -> bool:
    """A lead whose case was judged within the last days (and did not end in an error or a failed change) is not taken up again: the slot goes to a lead that was not judged. A case whose request was
    taken back because the rules changed is taken up again at the next search, as the page of the held finding says: the rules of today may ask about it."""
    ex = s.extras
    if ex is None:
        return False
    try:
        old = ex.store.case_get(f"k{lead.lead_id}")
        if old is None or old.status in ("error", "failed") or not old.updated_at:
            return False
        plan = ex.store.plan_get(old.plan_id) if old.plan_id else None
    except StoreError:
        return False
    if "rules" in (held_of(plan), taken_back(plan, old)):
        return False
    age = s.clock() - dt.datetime.strptime(old.updated_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    return age < dt.timedelta(days=ex.settings.recheck_days)


def _asked_ids(s: Services) -> set[str]:
    """The resources that a request which stands now is about, or that its case stands for when it is about many (models.members): a lead of a fixed detector about one of them is left to that request. A
    store that cannot be read gives none, so that nothing is left to a request that was not seen."""
    ex = s.extras
    if ex is None:
        return set()
    try:
        found: set[str] = set()
        for plan in ex.store.plans_open():
            found.add(plan.resource_id.lower())
            case = ex.store.case_get(plan.case_id)
            if case is not None:
                found.update(members(case))
        return found
    except StoreError:
        return set()


def _owner_for(s: Services, owners: "Lookups | None", lead: Lead, old: CaseRecord | None) -> dict:
    """Who the resource probably belongs to, read for a finding that a person is to be asked about (investigate.owner_of: its tags and its Activity Log). A look that failed this time (the read was refused,
    failed or was not made) keeps what an earlier look at the same case found: a deletion is not asked on nothing, and it is not asked on less than it was."""
    found = investigate.owner_of(s, owners if owners is not None else Lookups(), lead)
    kept = old.owner if old is not None and isinstance(old.owner, dict) else {}
    return kept if kept.get("lookedUp") and not found.get("lookedUp") else found


def _lookup_reader(s: Services, investigation: "investigate.Investigation") -> OwnerReader:
    """The reader of the Activity Log for the lookups of the Watch itself. It has a budget of its own and starts with what the investigation read (nothing is read twice), but not with a read that the
    investigation could not make: its reads were used up, or one failed, and these lookups try again (OwnerReader.inheriting)."""
    base = getattr(investigation, "owners", None)
    if isinstance(base, OwnerReader):
        return base.inheriting(max_reads=LOOKUP_READS, seconds=LOOKUP_SECONDS)
    return OwnerReader(s.arm, s.clock(), max_reads=LOOKUP_READS, seconds=LOOKUP_SECONDS)


def _finish_lookups(s: Services, ranked: Sequence[Lead], lookups: Lookups, holds: list[str], say: Callable[[str], None], deadline: float) -> int:
    """Looks up who changed the resource of each finding that waits for a person and is held back because nobody did (cases/brief.py held_reason `unchecked`: the read failed, the reads of a run were
    used up, or the case was made by a Watch that never looked), and asks about it as a judgment does, so that what the page of a held finding says (Meternaut looks it up at its next search) is true at
    every Watch. No model is called and nothing is judged again: the case that stands keeps its judgment and gets its owner. The dearest go first, at most FINISH_LOOKUPS in one Watch, and none after
    the deadline. Returns how many requests were made."""
    ex = s.extras
    if ex is None:
        return 0
    try:
        waiting = [case for status in HELD_STATUSES for case in ex.store.cases_recent(HELD_CASES, status)]
    except StoreError:
        return 0
    wanted = sorted((case for case in waiting if case.detector != detectors.ADVISOR and ex.approvals.held_why(case) == "unchecked"), key=lambda case: (-(case.cost_usd_30d or 0.0), case.case_id))
    found = {f"k{lead.lead_id}": lead for lead in ranked}
    tried = looked = made = 0
    for case in wanted:
        if tried >= FINISH_LOOKUPS or s.monotonic() >= deadline:
            break
        tried += 1
        lead = found.get(case.case_id) or lead_of(case)
        owner = investigate.owner_of(s, lookups, lead)
        if not owner.get("lookedUp"):
            continue
        looked += 1
        try:
            if ex.store.case_update(case.case_id, lambda kept, owner=owner: None if (kept.owner or {}).get("lookedUp") else replace(kept, owner=owner)):
                fresh = ex.store.case_get(case.case_id)
                if fresh is not None and upkeep.ask(ex, s.history, fresh, lead, holds) is not None:
                    made += 1
        except StoreError as error:
            s.history.emit("run.note", note=clean_text(s.redact(f"a held finding could not be finished: {error}"), 300))
    if tried:
        say(f"who changed the resource was looked up again for {tried} held finding{'s' if tried != 1 else ''}: {looked} found, {made} request{'s' if made != 1 else ''} made")
    return made


def _finish_rhythms(s: Services, ranked: Sequence[Lead], lookups: "Lookups | None", say: Callable[[str], None], deadline: float) -> int:
    """Keeps how far apart the runs are of what writes to the resource by itself, for each open request that carries the warning of an automation and whose case was judged before that was kept (its
    owner record has no `automatedEvery`): the Activity Log is read again (investigate.owner_of) and only that field is put in the owner record, which the pages read (brief.heads_up_of). No model is
    called, nothing is judged again and the request stands as it is. The dearest go first, at most FINISH_LOOKUPS in one Watch, none after the deadline, and a case is looked at once: the field is
    kept even when there is no rhythm. Returns how many cases were updated."""
    ex = s.extras
    if ex is None or lookups is None:
        return 0
    try:
        plans = [plan for plan in ex.store.plans_open() if plan.family == ADVISE and (plan.preconditions or {}).get(AUTOMATED)]
    except StoreError:
        return 0
    found = {f"k{lead.lead_id}": lead for lead in ranked}
    tried = kept = 0
    for plan in sorted(plans, key=lambda plan: (-(plan.saving_usd_month or 0.0), plan.plan_id)):
        if tried >= FINISH_LOOKUPS or s.monotonic() >= deadline:
            break
        try:
            case = ex.store.case_get(plan.case_id)
            owner = case.owner if case is not None and isinstance(case.owner, dict) else {}
            if case is None or "automatedEvery" in owner or not owner.get("lookedUp"):
                continue
            tried += 1
            looked = investigate.owner_of(s, lookups, found.get(case.case_id) or lead_of(case))
            if looked.get("lookedUp") and ex.store.case_update(case.case_id, lambda stored, every=looked.get("automatedEvery", 0): None if "automatedEvery" in (stored.owner or {}) else
                                                               replace(stored, owner={**(stored.owner or {}), "automatedEvery": every})):
                kept += 1
        except StoreError as error:
            s.history.emit("run.note", note=clean_text(s.redact(f"how often something writes to a resource could not be kept: {error}"), 300))
    if kept:
        say(f"how often something that runs by itself writes to the resource was read again for {kept} open request{'s' if kept != 1 else ''}")
    return kept


def _currency_notes(contexts: Mapping[str, Context]) -> list[str]:
    """What the cost lines said about their currency: a note for each currency that is not US dollars, naming the subscription when it is one and counting them when they are more."""
    by_currency: dict[str, list[str]] = {}
    for subscription, context in contexts.items():
        if context.currency not in (None, "USD"):
            by_currency.setdefault(str(context.currency), []).append(subscription)
    notes = []
    for currency, found in by_currency.items():
        if len(found) == 1:
            notes.append(f"{found[0][:8]}: the cost lines are in {currency}, so no figure is shown in US dollars")
        else:
            notes.append(f"the cost lines of {len(found)} subscriptions ({detectors.some(found)}) are in {currency}, so no figure is shown in US dollars for them")
    return notes


def _unread_note(estate: Estate, deadline_seconds: int) -> str:
    """Which subscriptions were not read, and why: a count and the first few ids, never the whole list."""
    count = len(estate.unread)
    what = f"{count} subscription{' was' if count == 1 else 's were'} not read ({detectors.some(estate.unread)})"
    if estate.stopped == "identity":
        return f"{what}: {estate.reason}"
    return f"{what}: the time for reading them ({int(READ_SHARE * deadline_seconds)} of the {deadline_seconds} seconds of the run) was used up"


def _subscription(resource_id: str) -> str:
    return resource_id.split("/")[2] if resource_id.startswith("/subscriptions/") else ""


def _read_today(case: CaseRecord, last: dt.date) -> bool:
    """Whether the daily cost of a case was read for yesterday already: it holds the thirty days that end yesterday, or it was read for yesterday and Azure has no cost line for it (a series of
    nothing is not kept: cost_state says none, and the end says on which day that was found)."""
    if case.cost_series_end != last.isoformat():
        return False
    return len(case.cost_series or ()) == COST_DAYS or (case.cost_series is None and case.cost_state == cost_words.NONE)


def _with_series(kept: CaseRecord, series: list[float] | None, last: dt.date, container: bool) -> CaseRecord:
    """The case with the daily cost that was read. A series that has a day with a line is kept as it is; no line on any of the thirty days is no series (never thirty zeros): the case says that
    Azure has no cost line for it, with the day on which that was read, and a case that held no figure for its 30 days gets that figure, 0.0 as it always meant. For a subscription or a resource
    group the series is the cost of every line in it, so its sum is the cost of the 30 days, and it makes right a case whose figure was looked up by its own id."""
    if series is None:
        if (kept.cost_usd_30d or 0.0) > 0:
            return kept  # the 30 days have a cost: a day that has none is no reason to say that there is no line
        # A case that says already that Azure has no line keeps the number that it has (0.0, or none for a subscription that has no cost line at all): they mean the same.
        none = kept.cost_state == cost_words.NONE
        figure = kept.cost_usd_30d if kept.cost_usd_30d is not None or none or GROUP_FACT in (kept.facts if isinstance(kept.facts, dict) else {}) else 0.0
        return replace(kept, cost_series=None, cost_series_end=last.isoformat(), cost_state=cost_words.NONE, cost_usd_30d=figure)
    changes: dict = {"cost_series": series, "cost_series_end": last.isoformat()}
    if container and (kept.cost_state != cost_words.LINES or not kept.cost_usd_30d):
        changes.update(cost_usd_30d=round(sum(series), 2), cost_state=cost_words.LINES if sum(series) > 0 else cost_words.NONE)
    return replace(kept, **changes)


def _daily(s: Services, due: Mapping[str, list[str]], last: dt.date, amortized: bool = False) -> tuple[dict[str, list[float] | None], str, bool]:
    """The daily cost of each key of `due` (a case or a request, with the resources that its cost is the sum of) on the COST_DAYS closed days that end on `last`, in US dollars, one query for each
    subscription and COST_IDS resources: the actual cost, or the amortized one (a purchase spread over its term). A key whose resources were not all read has no entry, and None is no cost line on any
    of the days. Then the first reason that a read failed, and whether Azure asked to slow down: that ends the reading."""
    first = last - dt.timedelta(days=COST_DAYS - 1)
    by_sub: dict[str, list[str]] = {}
    for resource in sorted({i for ids in due.values() for i in ids}):
        by_sub.setdefault(_subscription(resource), []).append(resource)
    daily: dict[str, list[float]] = {}
    read: set[str] = set()
    why = ""
    stopped = False
    for sub, chunk in [(sub, ids[n:n + COST_IDS]) for sub, ids in by_sub.items() for n in range(0, len(ids), COST_IDS)]:
        try:
            rows = s.arm.cost_days(sub, first, last, amortized=amortized, where=("ResourceId", tuple(chunk)))
        except HttpError as error:
            why = why or clean_text(s.redact(error), 200)
            if error.status == 429:
                stopped = True
                break
            continue
        if any(code != "USD" for _, _, _, code in rows):
            why = why or "the cost lines are not in US dollars"
            continue
        for day, resource, amount, _ in rows:
            if 0 <= (day - first).days < COST_DAYS:
                daily.setdefault(resource, [0.0] * COST_DAYS)[(day - first).days] += amount
        read.update(chunk)
    found = {key: [round(sum(daily[i][n] for i in ids if i in daily), 4) or 0.0 for n in range(COST_DAYS)] if any(i in daily for i in ids) else None for key, ids in due.items() if read.issuperset(ids)}
    return found, why, stopped


def _amortized(s: Services, cases: Mapping[str, CaseRecord], last: dt.date) -> dict[str, list[float] | None]:
    """The amortized daily cost of the cases that cases/verify.py asks about, by the key that it gave: a commitment (a reservation, a savings plan) is spread over its term there, so that it does not
    make the cost of a resource that it covers fall to nothing, as the actual cost does. A case that was not read in whole has no entry."""
    return _daily(s, {key: members(case) for key, case in cases.items()}, last, True)[0]


def read_cost_series(s: Services, contexts: Mapping[str, Context], say: Callable[[str], None]) -> None:
    """A step of a Watch: reads the daily cost (CaseRecord.cost_series) of each case with an open plan whose series does not end yesterday, in US dollars only, one query for each
    subscription and COST_IDS resources, and one query for a case about a whole subscription or resource group (the cost of every line in it: Arm.scope_days). A case that Azure has no cost line
    for on any of the thirty days gets no series, and says so (cost_state), never thirty zeros. A failure leaves the case as it was and is one line in the History; a limit ends the step. It
    never fails the run."""
    ex = s.extras
    if ex is None:
        return
    try:
        last = s.clock().astimezone(dt.timezone.utc).date() - dt.timedelta(days=1)
        first = last - dt.timedelta(days=COST_DAYS - 1)
        other = {sub for sub, context in contexts.items() if context.currency not in (None, "USD")}  # the Watch said already that these are not in dollars
        due: dict[str, list[str]] = {}
        wholes: dict[str, tuple[str, str]] = {}  # the case about a whole subscription or resource group -> (the subscription, the resource group or "")
        for plan in ex.store.plans_open():
            case = ex.store.case_get(plan.case_id)
            if case is None or case.case_id in due or case.case_id in wholes or _read_today(case, last):
                continue
            scope = cost_words.scope_of(case.resource_id)
            if scope.kind in ("subscription", "group") and GROUP_FACT not in (case.facts if isinstance(case.facts, dict) else {}):
                if scope.subscription not in other:
                    wholes[case.case_id] = (scope.subscription, scope.group)
                continue
            ids = members(case)
            subs = {_subscription(i) for i in ids}
            if ids and "" not in subs and subs.isdisjoint(other):
                due[case.case_id] = ids
        series_of, why, stopped = _daily(s, due, last)
        whole_series: dict[tuple[str, str], list[float] | None] = {}
        for sub, group in sorted(set(wholes.values())):
            if stopped:
                break
            try:
                rows = s.arm.scope_days(sub, first, last, group)
            except HttpError as error:
                why = why or clean_text(s.redact(error), 200)
                if error.status == 429:
                    stopped = True
                    break
                continue
            if any(code != "USD" for _, _, code in rows):
                why = why or "the cost lines are not in US dollars"
                continue
            found = [0.0] * COST_DAYS
            seen = False
            for day, amount, _ in rows:
                if 0 <= (day - first).days < COST_DAYS:
                    found[(day - first).days] += amount
                    seen = True
            whole_series[(sub, group)] = [round(value, 4) or 0.0 for value in found] if seen else None
        done = 0
        left_over: list[str] = [case_id for case_id in due if case_id not in series_of]
        for case_id, series in series_of.items():
            try:
                ex.store.case_update(case_id, lambda kept, series=series: _with_series(kept, series, last, False))  # only these fields, on the case as it is stored now
                done += 1
            except StoreError as error:
                why = why or clean_text(s.redact(error), 200)
                left_over.append(case_id)
        for case_id, key in wholes.items():
            if key not in whole_series:
                left_over.append(case_id)
                continue
            try:
                ex.store.case_update(case_id, lambda kept, series=whole_series[key]: _with_series(kept, series, last, True))
                done += 1
            except StoreError as error:
                why = why or clean_text(s.redact(error), 200)
                left_over.append(case_id)
        if left_over:
            say(f"the daily cost of {len(left_over)} open request{'' if len(left_over) == 1 else 's'} could not be read ({why}); what was read before stays")
    except Exception as error:  # noqa: BLE001 (this step never stops the run)
        say(f"the daily cost of the open requests could not be read ({clean_text(s.redact(f'{type(error).__name__}: {error}'), 200)})")


def _read_use_of(arm: Arm, resource_id: str, kind: usage.Use, start: dt.datetime, end: dt.datetime, first: dt.date) -> list[float | None]:
    """The use of one resource on each of the thirty days from `first`, from the metrics of its kind in daily buckets of Azure Monitor (the days between `start` and `end`, UTC), or an HttpError
    (also for a bucket that is not a UTC day: that is an answer of another shape than the one that Learn documents, and the History says so).
    A kind that takes the larger of its metrics does without one that the resource does not have (Azure answers 400 for a name that it does not offer for that resource) and fails on any other
    answer, so that a failed read is never a day of nothing; a kind that adds its metrics needs every one of them."""
    parts: list[list[float | None]] = []
    missing: HttpError | None = None
    for metric in kind.metrics:
        try:
            _, points = arm.metrics(resource_id, metric, start, end)
        except HttpError as error:
            if kind.combine != "max" or error.status != 400:
                raise
            missing = missing or error
            continue
        if any(usage.day_of(point.time) is None for point in points):  # a bucket that is not a UTC day is an answer that the app does not understand, and not a day without a value
            raise HttpError(200, "Azure Monitor gave a bucket that is not a UTC day")
        parts.append(usage.daily(((point.time, getattr(point, kind.aggregate)) for point in points), first, usage.DAYS))
    if not parts:
        raise missing if missing is not None else HttpError(0, "the use of the resource has no metric to read")
    return usage.combine(parts, kind.combine)


def _read_use(s: Services, ex: "wiring.Extras", say: Callable[[str], None]) -> None:
    last = s.clock().astimezone(dt.timezone.utc).date() - dt.timedelta(days=1)
    first = last - dt.timedelta(days=usage.DAYS - 1)
    start, end = (dt.datetime.combine(day, dt.time.min, tzinfo=dt.timezone.utc) for day in (first, last + dt.timedelta(days=1)))  # the thirty closed days, as UTC days
    due: dict[str, tuple[usage.Use, list[CaseRecord]]] = {}
    seen: set[str] = set()
    for plan in ex.store.plans_open():
        case = ex.store.case_get(plan.case_id)
        if case is None or case.case_id in seen:
            continue
        seen.add(case.case_id)
        kind = usage.for_resource(case.resource_id, case.resource_type)
        if kind is None or (isinstance(case.facts, dict) and GROUP_FACT in case.facts):  # a case that stands for many resources has no use of its own
            continue
        if case.use_series_end == last.isoformat() and case.use_kind == kind.kind and len(case.use_series or ()) == usage.DAYS:
            continue
        due.setdefault(case.resource_id.lower(), (kind, []))[1].append(case)
    ranked = sorted(due.values(), key=lambda item: min(case.use_series_end or "" for case in item[1]))  # a resource that was never read goes first, then the one read longest ago
    chosen, waiting = ranked[:USE_MAX_RESOURCES], sum(len(cases) for _, cases in ranked[USE_MAX_RESOURCES:])
    failed = late = 0
    why = ""
    for position, (kind, cases) in enumerate(chosen):
        left = s.client.remaining()  # the clock of the run's deadline
        if left is not None and left < USE_MIN_SECONDS:
            late = sum(len(rest) for _, rest in chosen[position:])
            break
        try:
            series = _read_use_of(s.arm, cases[0].resource_id, kind, start, end, first)
        except HttpError as error:
            why = why or clean_text(s.redact(error), 200)
            failed += len(cases)
            if error.status == 429:
                failed += sum(len(rest) for _, rest in chosen[position + 1:])  # a limit ends the step: the others are not asked
                break
            continue
        if usage.days_with_value(series) < usage.MIN_DAYS:
            continue
        try:
            for case in cases:
                ex.store.case_update(case.case_id, lambda kept: replace(kept, use_series=series, use_series_end=last.isoformat(), use_kind=kind.kind))  # only these fields, on the case as it is stored now
        except StoreError as error:
            why = why or clean_text(s.redact(error), 200)
            failed += len(cases)
    if failed:
        say(f"the use of {failed} open request{'' if failed == 1 else 's'} could not be read ({why}); what was read before stays")
    if late:
        say(f"the use of {late} open request{'' if late == 1 else 's'} was not read: the run had too little time left")
    if waiting:
        say(f"{waiting} more open request{'' if waiting == 1 else 's'} {'waits' if waiting == 1 else 'wait'} for the next search: at most {USE_MAX_RESOURCES} resources are read in one search")


def read_use_series(s: Services, say: Callable[[str], None]) -> None:
    """The step after read_cost_series: reads the use (CaseRecord.use_series) of each case with an open plan whose series is missing or does not end yesterday, for a case of one resource of a
    type that the table of cases/usage.py has. The days are the thirty closed days to yesterday (UTC), a day that Azure Monitor has no value for is a gap, and nothing is stored unless
    usage.MIN_DAYS of the days have a value. At most USE_MAX_RESOURCES resources are read in a Watch, and none when the run has less than USE_MIN_SECONDS left. A failure leaves the case as it
    was and is one line in the History for its kind of problem; a limit ends the step. It only reads, and it never fails the run."""
    ex = s.extras
    if ex is None:
        return
    try:
        _read_use(s, ex, say)
    except Exception as error:  # noqa: BLE001 (this step never stops the run)
        say(f"the use of the open requests could not be read ({clean_text(s.redact(f'{type(error).__name__}: {error}'), 200)})")


def _keep_requests_up_to_date(s: Services, ranked: Sequence[Lead], say: Callable[[str], None]) -> None:
    """Gives the open requests what this Watch learned since they were made: the name of the subscription, Advisor's words and the cost (cases/upkeep.py refresh), and the people that the list names
    now (keep_approvers: no clock makes a request again, so nothing else would). It writes the records of the app only, and it never fails the run."""
    try:
        upkeep.refresh(s.extras.store, ranked)
        upkeep.keep_approvers(s.extras, s.history)
    except Exception as error:  # noqa: BLE001 (this step never stops the run)
        say(f"the open requests could not be brought up to date ({clean_text(s.redact(f'{type(error).__name__}: {error}'), 200)})")


def _take_back_empty(s: Services, say: Callable[[str], None]) -> Counter:
    """Takes back the open requests that cannot say what to look at, that a rule holds back or that were made under rules that have changed (cases/upkeep.py take_back), and returns how many there
    were of each reason, in the words of the History. It never fails the run."""
    try:
        return upkeep.take_back(s.extras, s.history)
    except Exception as error:  # noqa: BLE001 (this step never stops the run)
        say(f"the requests that say nothing could not be taken back ({clean_text(s.redact(f'{type(error).__name__}: {error}'), 200)})")
        return Counter()


def _upgrade(s: Services, say: Callable[[str], None]) -> None:
    """Makes the open requests of findings that propose a change what Meternaut can make of them now (cases/upkeep.py upgrade), and says so in a note of the run. It never fails the run."""
    try:
        for text in upkeep.upgrade(s.extras, s.history):
            say(text)
    except Exception as error:  # noqa: BLE001 (this step never stops the run)
        say(f"the requests for a change could not be brought up to date ({clean_text(s.redact(f'{type(error).__name__}: {error}'), 200)})")


def _revive(s: Services, say: Callable[[str], None]) -> None:
    """Opens again the requests that a clock closed before requests were kept open, with their own start (cases/escalation.py revive), and says how many in the History. It never fails the run."""
    try:
        opened = escalation.revive(s.extras.store, s.clock(), s.history.emit)
        if opened:
            say(f"{len(opened)} request{'s that a clock had closed were' if len(opened) != 1 else ' that a clock had closed was'} opened again, with {'their' if len(opened) != 1 else 'its'} first start: nobody had answered")
    except Exception as error:  # noqa: BLE001 (this step never stops the run)
        say(f"the requests that a clock closed could not be opened again ({clean_text(s.redact(f'{type(error).__name__}: {error}'), 200)})")


def _read_in_full(estate: "detectors.Estate") -> Callable[[str], bool]:
    """Whether this Watch read a subscription in full: no source failed, and what was recently created and the managed groups were read. Only in a subscription that was read so can a resource be called
    gone: one that was read in part, whose read failed or was asked to wait is never judged."""
    def full(subscription: str) -> bool:
        found = estate.collected.get(subscription)
        return found is not None and found.sources_failed == 0 and found.context.recent is not None and found.context.managed_groups is not None
    return full


def _existence_of(s: Services, estate: "detectors.Estate", plans: Sequence[PlanRecord]) -> dict[str, str]:
    """What the read of Resource Graph says of the resource of each request (cases/escalation.py existence): `gone`, `there` or the word of why nobody knows. Only a subscription that this Watch read
    in full is judged: one that was read in part, whose read failed or was asked to wait never is. A request of a group is gone only when every resource of it is."""
    def ids_of(plan):
        case = s.extras.store.case_get(plan.case_id)
        grouped = case is not None and isinstance(case.facts, dict) and GROUP_FACT in case.facts
        return members(case) if grouped else [plan.resource_id]  # a group is gone only when every resource of it is
    return escalation.existence(s.arm, plans, _read_in_full(estate), ids_of)


def _renewed(owner: object, found: dict) -> dict:
    """The owner record of a case with what the check of what depends on the resource has just read of who changes it, when the last writer is an automation (an application, never a person: the name
    in the record is then still the one that wrote): the day of the last change when that is newer, and who the Activity Log says rewrites the resource (`automatedBy`: Azure Policy, or something that no
    policy explains). The check reads the Activity Log as the owner lookup does, so the page gives one day for the last change and not two ("Whose is it" said the day of the first lookup, and the
    block "Impact" the day of the last). Nothing is read here, and nothing else in the record changes."""
    kept = owner if isinstance(owner, dict) else {}
    facts = found.get("facts") if isinstance(found, dict) else None
    if not kept.get("lookedUp") or not isinstance(facts, dict) or facts.get("changedBy") != "automation" or "@" in str(kept.get("changedBy") or ""):
        return kept
    renewed = dict(kept)
    at = str(facts.get("changedAt") or "")
    if at and at > str(kept.get("changedAt") or ""):
        renewed.update(changedAt=at, automatedAt=max(at, str(kept.get("automatedAt") or "")))
    if isinstance(facts.get("writer"), dict):
        renewed["automatedBy"] = facts["writer"]
    return renewed


IMPACT_CHECKS = 8  # the open requests about a resource with a check of what depends on it that one Watch reads: each takes about a dozen reads, and the reader has a budget of its own (impact.MAX_READS)
IMPACT_AGE_DAYS = 7  # a digest that is older is read again; a request to delete is made only on one that is not older than brief.IMPACT_FRESH_DAYS
IMPACT_STATUSES = ("proposed", "needs_human", "awaiting_ok", "acknowledged")  # a finding that a person has still to answer, or answered "worth acting on"
SURROUNDINGS_CHECKS = 8  # the cases whose surroundings one Watch reads: a group of zones takes about ten queries and a read of a metric for each of them, about a minute, and one resource of any other kind a few queries (cases/surroundings.py)
SURROUNDINGS_SECONDS = 150.0  # the seconds after which a Watch starts no more of them, and no more reads of a metric
SURROUNDINGS_AGE_DAYS = 7  # a digest of what is around the resources of a case that is older is read again
SURROUNDINGS_RETRY_DAYS = 1  # and one in which no resource could be read is read again after this many
FLAG_ASKS = 2  # the requests for flags (brief.is_flag) that one Watch makes: the places of the flags (models.FLAG_OPEN_MAX) bound how many are open, and a Watch that finds more asks the rest at the next one
FLAG_TRIES = 20  # the flags that one Watch tries to ask about, the dearest first: a flag that the rules of asking do not let through (a place is not free, a person answered lately) is no request, and costs a read of the store
RESTORE_READS = 40  # the resources whose file that makes them again one Watch reads
RESTORE_CHUNK = 25  # the ids in one query of Resource Graph


def _check_impacts(s: Services, estate: "detectors.Estate", say: Callable[[str], None]) -> None:
    """Gives each finding that a person is asked about, or answered "worth acting on", and whose resource has a check of what depends on it (cases/impact.py: today the private endpoint), the digest of that
    check, kept in the facts of its case where the pages read it. No request to delete such a resource is made without it (cases/families/real_delete.py depends). The cases with an open request to delete
    go first, then those with no digest, then the oldest digest; a digest that is younger than IMPACT_AGE_DAYS is kept; at most IMPACT_CHECKS are read in a Watch. It reads with the reader identity of
    the app, writes the records of the app only, and never fails the run. A service that an endpoint points at is called gone only in a subscription that this Watch read in full."""
    try:
        ex, now = s.extras, s.clock()
        deleting = {plan.case_id for plan in ex.store.plans_open() if plan.state == "open" and plan.family == UNUSED}
        asking = [case for case in ex.store.cases_recent(advisor.CASES_READ) if case.detector != detectors.ADVISOR and case.status in IMPACT_STATUSES and impact.has_check(case.resource_type)
                  and not (isinstance(case.facts, dict) and GROUP_FACT in case.facts)]  # a finding about several resources is no one resource's check

        def due(case: CaseRecord) -> bool:
            read = _when(brief_mod.impact_read_at(case.facts))
            return read is None or now - read >= dt.timedelta(days=IMPACT_AGE_DAYS) or not brief_mod.impact_names_writer(case.facts)  # a digest from before it named who rewrites the resource is read again

        wanted = sorted((case for case in asking if due(case)), key=lambda case: (case.case_id not in deleting, brief_mod.impact_read_at(case.facts), case.case_id))[:IMPACT_CHECKS]
        if not wanted:
            return
        reader = impact.Reader(s.arm, s.settings.subscriptions, now, own=investigate.own_ids(s), full=_read_in_full(estate))
        done = 0
        for case in wanted:
            found = impact.analyse(reader, case.resource_id, case.resource_type)
            if found is None:
                continue
            owner = _renewed(case.owner, found)
            if ex.store.case_update(case.case_id, lambda kept, found=found, owner=owner: replace(kept, facts={**kept.facts, impact.KEY: found}, owner=owner)):
                done += 1
        for text in reader.notes:
            say(clean_text(s.redact(text), 300))
        say(f"what depends on the resource was checked for {done} open request{'s' if done != 1 else ''} about a resource that has such a check")
    except Exception as error:  # noqa: BLE001 (this step never stops the run)
        say(f"what depends on the resources of the open requests could not be checked ({clean_text(s.redact(f'{type(error).__name__}: {error}'), 200)})")


def _group_of_case(case: CaseRecord) -> dict:
    found = case.facts.get(GROUP_FACT) if isinstance(case.facts, dict) else None
    return found if isinstance(found, dict) else {}


def _kind_of(case: CaseRecord) -> str:
    """The kind of the resources of a case, as cases/surroundings.py reads it: the one kind of the resources of a group ("other" when they differ), or the kind of the resource."""
    group = _group_of_case(case)
    return str(group.get("type") or "").lower() if group else (case.resource_type or "").strip().lower()


def _check_surroundings(s: Services, say: Callable[[str], None]) -> None:
    """Gives each case that a person has still to answer, or answered "worth acting on", the digest of what is around its resources (cases/surroundings.py: the private DNS zone has a module of its own and every
    other kind the generic read), kept in the facts of its case where the pages read it: for the resources of a group as well as for one. The findings that ask for a look and state no saving go first
    (brief.would_flag: this digest makes them flags), then the cases with no digest, then the oldest, the dearest first; a digest younger than SURROUNDINGS_AGE_DAYS is kept (one in which nothing could be read, only
    SURROUNDINGS_RETRY_DAYS); at most SURROUNDINGS_CHECKS cases are read in a Watch, and none is started after SURROUNDINGS_SECONDS. A kind that cases/impact.py checks (the private endpoint) is not read here.
    It reads with the reader identity of the app, writes the records of the app only, and never fails the run."""
    try:
        ex, now = s.extras, s.clock()
        asking = [case for case in ex.store.cases_recent(advisor.CASES_READ)
                  if case.detector == INVESTIGATION and case.status in IMPACT_STATUSES and surroundings.reads(_kind_of(case))]

        def due(case: CaseRecord) -> bool:
            read = _when(brief_mod.surroundings_read_at(case.facts))
            wait = SURROUNDINGS_AGE_DAYS if brief_mod.read_around(case.facts) else SURROUNDINGS_RETRY_DAYS
            return read is None or now - read >= dt.timedelta(days=wait)

        wanted = sorted((case for case in asking if due(case)),
                        key=lambda case: (not brief_mod.would_flag(case), brief_mod.surroundings_read_at(case.facts), -(case.cost_usd_30d or 0.0), case.case_id))[:SURROUNDINGS_CHECKS]
        if not wanted:
            return
        own = investigate.own_ids(s)
        began = s.monotonic()
        ctx = surroundings.Context(impact.Reader(s.arm, s.settings.subscriptions, now, own=own, max_reads=surroundings.READS), own=own, stop=lambda: s.monotonic() - began >= SURROUNDINGS_SECONDS)
        done = 0
        for case in wanted:
            if ctx.stop():
                break
            group = _group_of_case(case)
            ids = [text for text in (group.get("resourceIds") if group else [case.resource_id]) or [] if isinstance(text, str)]
            result = surroundings.analyse(ctx, _kind_of(case), ids, any_kind=True)
            if result is None:
                continue
            found = result.digest(ids, total=group.get("count") if group and isinstance(group.get("count"), int) else None)
            if ex.store.case_update(case.case_id, lambda kept, found=found: replace(kept, facts={**kept.facts, surroundings.KEY: found})):
                done += 1
                states = ", ".join(f"{count} {state}" for state, count in found["states"].items())
                say(f"what is around the {len(ids)} resource{'s' if len(ids) != 1 else ''} of an open case was read ({states}; {found['routes'].get('where-defined', 0)} named by a policy or written by an application; "
                    f"{ctx.reader.reads} reads in all). Not read: {'; '.join(found['unchecked'][:3])}")
        for text in ctx.reader.notes:
            say(clean_text(s.redact(text), 300))
    except Exception as error:  # noqa: BLE001 (this step never stops the run)
        say(f"what is around the resources of the open cases could not be read ({clean_text(s.redact(f'{type(error).__name__}: {error}'), 200)})")


def _ask_flags(s: Services, say: Callable[[str], None]) -> None:
    """Asks about each flag (brief.is_flag: no saving was priced, nothing was measured of the use of its resources, and code read what is around them) that nobody is asked about yet, as a judgment does
    (upkeep.ask): the digest that `_check_surroundings` just kept is what makes a finding a flag, and the investigation that judged it may be days old. No model is called and nothing is judged again; the rules
    of asking decide each one (the places of the flags, the quiet days after an answer, a guard). The dearest go first, at most FLAG_ASKS requests in a Watch. It never fails the run."""
    ex = s.extras
    if ex is None:
        return
    try:
        flags = sorted((case for status in HELD_STATUSES for case in ex.store.cases_recent(HELD_CASES, status) if brief_mod.is_flag(case) and not ex.approvals.has_request(case)),
                       key=lambda case: (-(case.cost_usd_30d or 0.0), case.case_id))
        made = 0
        for case in flags[:FLAG_TRIES]:
            if made >= FLAG_ASKS:
                break
            if upkeep.ask(ex, s.history, case, lead_of(case), None) is not None:
                made += 1
        if flags:
            say(f"{len(flags)} finding{'s' if len(flags) != 1 else ''} that ask{'s' if len(flags) == 1 else ''} for a look at a cost, with no request open: {made} request{'s' if made != 1 else ''} made")
    except StoreError as error:
        say(f"the findings that ask for a look at a cost could not be asked about ({clean_text(s.redact(str(error)), 200)})")


def _keep_restores(s: Services, say: Callable[[str], None]) -> None:
    """Gives each finding that a person is asked about, or answered "worth acting on", about deleting a resource of a kind that cases/restore.py has a file for, that file: the Bicep that makes the resource
    again, kept in the facts of its case where the page reads it. It is read from Azure Resource Graph, one query for each RESTORE_CHUNK resources, with the reader identity of the app, and written to the
    records of the app only. The cases with an open request to delete go first, then those with no file, then the oldest file; a file that is younger than restore.AGE_DAYS is kept; at most RESTORE_READS
    resources are read in a Watch. A case that the file would make longer than the store keeps is left as it is. It never fails the run."""
    try:
        ex, now = s.extras, s.clock()
        if not s.settings.subscriptions:
            return
        deleting = {plan.case_id for plan in ex.store.plans_open() if plan.state == "open" and plan.family == UNUSED}
        asking = [case for case in ex.store.cases_recent(advisor.CASES_READ) if case.detector != detectors.ADVISOR and case.status in IMPACT_STATUSES and restore.has_file(case.resource_type)
                  and restore.TOP.fullmatch(case.resource_id or "") is not None and not (isinstance(case.facts, dict) and GROUP_FACT in case.facts)
                  and (case.case_id in deleting or brief_mod.about_use(case.facts, case.recommendation))]

        def held(case: CaseRecord) -> dict | None:
            return restore.kept(case.facts.get(restore.KEY))

        wanted = sorted((case for case in asking if restore.due(case.facts.get(restore.KEY), now)),
                        key=lambda case: (case.case_id not in deleting, (held(case) or {}).get("readAt", ""), case.case_id))[:RESTORE_READS]
        if not wanted:
            return
        done = unseen = unmade = too_long = 0
        for start in range(0, len(wanted), RESTORE_CHUNK):
            chunk = wanted[start:start + RESTORE_CHUNK]
            rows = {str(row.get("id", "")).lower(): row for row in s.arm.graph_many(list(s.settings.subscriptions), restore.read_query([case.resource_id for case in chunk])) if isinstance(row, dict)}
            for case in chunk:
                row = rows.get(case.resource_id.lower())
                if row is None:
                    unseen += 1
                    continue
                found = restore.restore_of(row, now)
                if found is None:
                    unmade += 1
                    continue

                def put(kept: CaseRecord, found: dict = found) -> CaseRecord | None:
                    candidate = replace(kept, facts={**kept.facts, restore.KEY: found})
                    return candidate if len(candidate.to_json()) <= restore.MAX_RECORD else None

                if ex.store.case_update(case.case_id, put):
                    done += 1
                else:
                    too_long += 1
        say(f"the file that makes the resource again was read for {done} of {len(wanted)} resources that a person is asked to delete"
            + "".join(f"; {count} {why}" for count, why in ((unseen, "were not found"), (unmade, "have no file"), (too_long, "were left as they are, because the file would make the record too long")) if count))
    except Exception as error:  # noqa: BLE001 (this step never stops the run)
        say(f"the files that make the resources of the open requests again could not be read ({clean_text(s.redact(f'{type(error).__name__}: {error}'), 200)})")


def _take_back_gone(s: Services, estate: "detectors.Estate", say: Callable[[str], None]) -> dict[str, str]:
    """Takes back the open requests whose resource is not in Azure any more (cases/escalation.py existence), and only in a subscription that this Watch read in full: one that was read in part, whose read
    failed or was asked to wait is never judged, and the note says how many requests were not checked and why. Returns what the check said of each open request (`gone`, `there` or the word of why not),
    which cases/verify.py reads. It never fails the run."""
    try:
        answer = _existence_of(s, estate, [plan for plan in s.extras.store.plans_open() if plan.state == "open"])
        closed = s.extras.approvals.take_back_gone([plan_id for plan_id, word in answer.items() if word == "gone"])
        if closed:
            say(f"{len(closed)} request{'s were' if len(closed) != 1 else ' was'} taken back: the resource is gone")
        for word, count in Counter(word for word in answer.values() if word in escalation.UNCHECKED).items():
            say(f"{count} request{'s' if count != 1 else ''}: whether the resource is still there was not checked ({escalation.UNCHECKED[word]})")
        return answer
    except Exception as error:  # noqa: BLE001 (this step never stops the run)
        say(f"whether the resources of the open requests are still there could not be checked ({clean_text(s.redact(f'{type(error).__name__}: {error}'), 200)})")
        return {}


FOLLOW_LOOK = 400  # how many of the newest requests are looked through for the ones that a person answered "worth acting on"


def _follow(s: Services, estate: "detectors.Estate", say: Callable[[str], None]) -> None:
    """After the requests that wait: what became of the requests that a person answered "worth acting on" (cases/follow.py). Their resource is read again, with the read that the open requests get, and
    the plan keeps whether it is still there, gone, or back (it was gone and is listed again). The notes say what changed and how many could not be looked at, never a name or an id. It changes nothing in
    Azure, closes nothing and never fails the run."""
    try:
        store = s.extras.store
        now = s.clock()
        plans = follow.due(store.plans_recent(FOLLOW_LOOK), store.decisions_of_plan, now)
        if not plans:
            return
        answer = _existence_of(s, estate, plans)
        today = now.astimezone(dt.timezone.utc).date().isoformat()
        changes = {}
        for plan in plans:
            word = answer.get(plan.plan_id)
            new = follow.after(follow.kept(plan), word, today) if word in (follow.THERE, follow.GONE) else None
            if new is not None:
                changes[plan.plan_id] = new
        became = Counter(plan.preconditions[follow.FOLLOWED]["state"] for before, plan in s.extras.approvals.keep_followed(changes) if before != plan.preconditions[follow.FOLLOWED]["state"])
        for state, said in ((follow.GONE, "gone from Azure now"), (follow.BACK, "back in Azure: the resource was made again")):
            if became[state]:
                say(f"{became[state]} request{'s' if became[state] != 1 else ''} that a person answered \"worth acting on\" {'are' if became[state] != 1 else 'is'} {said}")
        for word, count in Counter(word for word in answer.values() if word in escalation.UNCHECKED).items():
            say(f"{count} request{'s' if count != 1 else ''} that a person answered \"worth acting on\": whether the resource is still there was not checked ({escalation.UNCHECKED[word]})")
    except Exception as error:  # noqa: BLE001 (this step never stops the run)
        say(f"what became of the requests that were answered \"worth acting on\" could not be read ({clean_text(s.redact(f'{type(error).__name__}: {error}'), 200)})")


def execute(s: Services, trigger: str) -> Summary:
    h, st = s.history, s.settings
    started = s.monotonic()
    deadline = started + st.deadline_seconds
    s.client.deadline = deadline
    summary = Summary()
    notes: list[str] = []
    started_at = stamp(s.clock())
    investigated = False  # set when the investigation has run: the record of the run says so, and the timer counts its days from it

    def keep(finished: bool, reason: str | None = None) -> RunRecord | None:
        """The run goes to the store, when there is one. A store that fails never stops the run."""
        if s.extras is None:
            return None
        record = RunRecord(
            run_id=h.run_id, trigger=trigger, started_at=started_at, finished_at=stamp(s.clock()) if finished else None, ok=summary.ok and reason is None,
            leads=summary.leads, cases=summary.cases, proposed=summary.proposed, needs_human=summary.needs_human, dropped=summary.dropped, errors=summary.errors,
            tokens=summary.tokens, seconds=summary.seconds, notes=tuple(collapse(clean_text(n, 300) for n in notes)[:20]), reason=reason, investigated=investigated, held=summary.held)
        try:
            s.extras.store.run_put(record)
        except StoreError as error:
            LOG.warning(s.redact(f"the run could not be kept in the store: {error}"))
        return record

    # The subscriptions of this run are listed once, here. Every later read, the tools of the investigation and the History work with this list (a copy of the settings that
    # holds it), so that they cannot differ. What a change may touch does not depend on it: plans and changes are keyed on the resource groups of the change scopes.
    loop_subscriptions = tuple(dict.fromkeys(scope.subscription for scope in s.extras.settings.change_scopes)) if s.extras is not None else ()
    refusal = None
    try:
        scope = scope_mod.resolve(s.arm, st, loop_subscriptions, s.redact)
    except scope_mod.ScopeError as error:
        scope, refusal = scope_mod.Scope((), "none"), clean_text(s.redact(error), 300)
    notes.extend(scope.notes)
    st = replace(st, subscriptions=scope.subscriptions, quota_ids=scope.quotas)
    s = replace(s, settings=st, trigger=trigger)
    # With many subscriptions the line carries their count and the first few ids, not all of them.
    h.emit("run.started", trigger=trigger, subscriptions=len(scope.subscriptions), scopes=[x[:8] for x in scope.subscriptions[:SCOPES_SHOWN]], scopeFrom=scope.source,
           detectors=list(DETECTOR_NAMES))
    keep(False)
    s.models.open()
    if refusal:
        for note in notes:
            h.emit("run.note", note=clean_text(note, 300))
        h.emit("run.failed", reason=refusal)
        summary.ok = False
        keep(True, refusal)
        return summary

    # The share of the deadline for reading: the subscriptions of the loop first (the waste that Meternaut plants itself is there), then the others in the order of their ids.
    read_deadline = started + READ_SHARE * st.deadline_seconds
    s.client.deadline = min(deadline, started + (READ_SHARE + READ_GRACE) * st.deadline_seconds)
    estate = detectors.collect_estate(s.arm, sorted(st.subscriptions, key=lambda sub: sub not in loop_subscriptions), s.clock(), notes,
                                      out_of_time=lambda: s.monotonic() >= read_deadline)
    s.client.deadline = deadline
    found: list[Lead] = estate.leads
    contexts: dict[str, Context] = estate.contexts
    read = estate.sources_read
    notes.extend(_currency_notes(contexts))
    if estate.unread:
        notes.append(_unread_note(estate, st.deadline_seconds))
    for note in notes:
        h.emit("run.note", note=clean_text(note, 300))
    if read == 0:
        too_late = s.monotonic() >= deadline
        if too_late:
            reason = f"the deadline of {st.deadline_seconds} seconds was reached before any detector could read"
        elif estate.stopped == "time":
            reason = f"the time for reading the subscriptions ({int(READ_SHARE * st.deadline_seconds)} of the {st.deadline_seconds} seconds of the run) was used up before any detector could read"
        else:
            reason = "no detector could read any subscription"
        h.emit("run.failed", reason=reason)
        summary.ok = False
        keep(True, reason)
        return summary

    ranked = detectors.rank(found, contexts)
    approval = wiring.approval_settings(s.extras.settings) if s.extras is not None else None

    def planted(lead: Lead) -> bool:
        """Waste that Meternaut planted itself in the one group where a change may be made: the loop is proved on it, so it still goes through the two roles."""
        return approval is not None and is_fixture(lead, approval)

    def own(lead: Lead) -> bool:
        """A part of Meternaut itself (its AI account, its app, its storage, its logs): in the same group, and not planted. No role judges it and nobody is asked about it."""
        return approval is not None and is_own_part(lead, approval)

    if approval is not None:
        ranked = sorted(ranked, key=lambda lead: not planted(lead))  # stable: the waste that Meternaut planted itself goes first, it is the one kind that a change may be made on
    summary.leads = len(ranked)
    for position, lead in enumerate(ranked[:MAX_LEAD_EVENTS], 1):
        h.emit("lead.found", leadId=lead.lead_id, detector=lead.detector, resourceId=lead.resource_id, resourceType=clean_text(lead.resource_type, 120),
               resourceName=clean_text(lead.name, 120), resourceGroup=clean_text(lead.resource_group, 90), costUsd30d=lead.cost_usd_30d, rank=position)
    if len(ranked) > MAX_LEAD_EVENTS:
        counts = Counter(lead.detector for lead in ranked[MAX_LEAD_EVENTS:])
        h.emit("run.note", note=f"{len(ranked) - MAX_LEAD_EVENTS} more leads are not listed: " + ", ".join(f"{name} {n}" for name, n in sorted(counts.items())))

    def say(text: str) -> None:
        notes.append(text)
        h.emit("run.note", note=clean_text(text, 300))

    # The investigation goes first, with a budget and a time of its own: what it takes is not taken from the deadline of the cases after it.
    before = s.monotonic()
    waits = investigation_wait(s, trigger)
    provisional = waits is None  # the investigation is about to spend money
    if provisional:
        investigated = True  # until it says what it spent: a run that the platform kills in the middle of it (its time limit) has spent the money, and the timer must not pay for another one tomorrow
        keep(False)
        investigation = investigate.investigate(s, contexts, notes)
    else:
        investigation = investigate.Investigation(off=True, note=waits)
    investigated = investigation.ran or investigation.tokens > 0  # a run that spent tokens starts the wait, whatever came of it: the daily timer must not repeat it tomorrow
    if investigated or provisional:
        keep(False)  # the money is spent: the clock starts now, and a fault or a restart later in the run does not make the timer pay for another investigation tomorrow (and a run that spent nothing takes the provisional clock back)
    deadline += s.monotonic() - before
    s.client.deadline = deadline
    summary.cases += investigation.cases
    summary.proposed += investigation.proposed
    summary.needs_human += investigation.needs_human
    summary.dropped += investigation.dropped
    summary.errors += investigation.errors
    if s.extras is not None:
        closed = s.extras.approvals.supersede()
        if closed:
            say(f"{len(closed)} earlier request{'s' if len(closed) != 1 else ''} about single resources {'were' if len(closed) != 1 else 'was'} closed: the request for the group of resources that "
                f"{'they belong' if len(closed) != 1 else 'it belongs'} to waits")
    # What the two roles may judge: the leads of the fixed detectors, but not an Advisor recommendation (its case is made by code, below, whether or not the investigation ran) and not the lead
    # of a resource that Advisor also names, which that case holds (waste that Meternaut planted itself keeps its own case, which then holds what Advisor says).
    advised = advisor.resources(ranked)
    mine = [lead for lead in ranked if lead.detector != detectors.ADVISOR and own(lead)]
    judgeable = [lead for lead in ranked if lead.detector != detectors.ADVISOR and not own(lead) and (lead.resource_id.lower() not in advised or planted(lead))]
    if mine:
        say(f"{len(mine)} lead{'s' if len(mine) != 1 else ''} about Meternaut's own parts {'were' if len(mine) != 1 else 'was'} left alone: nobody is asked about what Meternaut is made of")
    if (covered := sum(1 for lead in ranked if lead.detector != detectors.ADVISOR) - len(mine) - len(judgeable)):
        say(f"{covered} lead{'s' if covered != 1 else ''} about a resource that Azure Advisor also names {'are' if covered != 1 else 'is'} held by Advisor's case, which says that both found it")
    candidates = judgeable
    if investigation.ran or investigation.held:
        # The investigation found the waste by itself, so a lead of a fixed detector about a resource that a request already stands for is left to that request. It stays in the History as a lead. A resource that no
        # request stands for is not left: the investigation may have named it in a finding that no request came of (nothing priced, nothing measured, the second AI did not agree), and a lead of a fixed
        # detector is a fact that code read (a connection that is gone, an unattached disk), so its lead goes through the two roles, as on a day that the investigation does not run, and no lead falls between
        # the two. When the harness held the investigation (a pulled switch, a lock that does not hold, a stored definition that differs) no new case of the investigation is opened, and these leads are not
        # judged by the two roles either: only the waste that Meternaut planted itself goes on, so that the loop stays proved.
        asked = _asked_ids(s) if investigation.ran else set()
        candidates = [lead for lead in judgeable if planted(lead) or (investigation.ran and lead.resource_id.lower() not in asked)]
        left_to_it = len(judgeable) - len(candidates)
        unasked = sum(1 for lead in candidates if not planted(lead))
        if investigation.held:
            say(f"the investigation is held: {investigation.note}")
        if left_to_it:
            say(f"{left_to_it} lead{'s were' if left_to_it != 1 else ' was'} left to the investigation and not judged by the Detective and the Skeptic")
        if unasked:
            say(f"{unasked} lead{'s' if unasked != 1 else ''} that no request stands for {'go' if unasked != 1 else 'goes'} to the Detective and the Skeptic, as on a day that the investigation does not run")
    else:
        say(f"the investigation did not run: {investigation.note}")

    tokens = 0
    wanted: list[Lead] = []
    skipped = 0
    for lead in candidates:
        if len(wanted) >= st.max_cases:
            break
        if _recently_judged(s, lead):
            skipped += 1
            continue
        wanted.append(lead)
    if skipped:
        note = f"{skipped} lead{'s were' if skipped != 1 else ' was'} judged within the last {s.extras.settings.recheck_days} days and not taken up again"
        notes.append(note)
        h.emit("run.note", note=note)
    held_ids: list[str] = []
    lookups = Lookups(_lookup_reader(s, investigation)) if s.extras is not None else None  # the reads of the Activity Log for who changed a resource, which a deletion is not asked without
    for number, lead in enumerate(wanted, 1):
        left = len(wanted) - number + 1
        if s.monotonic() >= deadline:
            h.emit("run.note", note=f"the deadline of {st.deadline_seconds} seconds was reached; {_cases(left)} not taken up")
            break
        if tokens + st.max_completion_tokens + PROMPT_TOKEN_RESERVE > st.max_tokens_per_run:
            h.emit("run.note", note=f"the token budget of {st.max_tokens_per_run} for the run was reached; {_cases(left)} not taken up")
            break
        status, used = work_case(s, number, lead, contexts.get(lead.subscription_id, Context()), tokens, held_ids, lookups)
        tokens += used
        summary.cases += 1
        if status == "proposed":
            summary.proposed += 1
        elif status == "needs_human":
            summary.needs_human += 1
        elif status == "dropped":
            summary.dropped += 1
        else:
            summary.errors += 1
    if s.extras is not None:
        _finish_lookups(s, ranked, lookups, held_ids, say, deadline)  # the findings that wait for a person and were held back for want of who changed the resource: looked up again, and asked about
        _finish_rhythms(s, ranked, lookups, say, deadline)  # the open requests with the warning of an automation that were made before its rhythm was kept: they get it, with no new judgment
        read_lists = [sub for sub, found in estate.collected.items() if found.advisor_read]
        made = advisor.make(s, ranked, contexts, say, held_ids, read_lists)  # every recommendation of Azure Advisor is a case that a person is asked about, and none is judged by a model
        summary.cases += made
        summary.needs_human += made
        advisor.compare(s, ranked, read_lists, say)  # whether Advisor's list names the resource of each finding of Meternaut's own: nobody is asked, and nothing is changed in Azure
    held = Counter(held_ids)  # the words of the History for each finding that was held back by a case of this Watch
    held[NOTHING_TO_SAY] += investigation.said_nothing
    held.update({HELD_BACK[why]: count for why, count in investigation.held_back.items()})
    there: dict[str, str] = {}  # whether the resource of each open request is still in Azure (_take_back_gone), which verify.step reads after the daily cost
    if s.extras is not None:
        _keep_requests_up_to_date(s, ranked, say)  # what open requests show: the names, Advisor's words and the cost that this Watch read
        _revive(s, say)  # before the take-back: a request that comes back and that the rules hold back is taken back in the same Watch, and the ladder never chases it
        held.update(_take_back_empty(s, say))  # the requests that cannot say what to look at, that a rule holds back or that were made under rules that have changed, are taken back before the cost of the others is read
        _check_impacts(s, estate, say)  # what depends on a resource that has such a check (the private endpoint), before the upgrade: a request to delete it is made only on that digest
        _check_surroundings(s, say)  # what is around the resources of an open case whose kind cases/surroundings.py reads (the private DNS zone): a digest that asks for nothing
        _ask_flags(s, say)  # the findings that ask for a look at a cost and that code read the surroundings of: a request is made for each, in the places of the flags, with no new judgment
        _keep_restores(s, say)  # the file that makes a resource again, for each request to delete one: the person reads it before they answer
        _upgrade(s, say)  # a request that only asks whether a change is worth it becomes the request of the change when Meternaut can make it, and a request of a change that does not hold any more is made again
        there = _take_back_gone(s, estate, say)  # after the revival: a request that comes back for a resource that is gone is taken back at once
        _follow(s, estate, say)  # what became of the requests that a person answered "worth acting on": is the resource still there, gone, or back
        if not s.extras.escalating:
            h.emit("escalation.off", reason="no mail sender")  # a request that nobody answers is not passed on without one: the History says so at each Watch
    summary.held += sum(held.values())
    for reason, count in held.items():
        if count:
            say(f"{count} finding{'s' if count != 1 else ''} {reason}")
    read_cost_series(s, contexts, say)
    verify.step(s, there, say, _amortized)
    read_use_series(s, say)
    summary.tokens = tokens
    summary.seconds = int(s.monotonic() - started)
    h.emit("run.finished", ok=summary.ok, leads=summary.leads, cases=summary.cases, proposed=summary.proposed, needsHuman=summary.needs_human,
           dropped=summary.dropped, errors=summary.errors, tokens=summary.tokens, seconds=summary.seconds, investigation=investigation.state,
           investigationLines=h.lines("investigation."), heldBack=summary.held)
    finished = keep(True)
    if finished is not None and s.extras is not None:
        try:
            s.extras.on_run(finished)
        except Exception as error:  # noqa: BLE001 (a letter never stops the run)
            LOG.warning(s.redact(f"the weekly desk could not be sent: {type(error).__name__}"))
    return summary


def run_watch(trigger: str, request_id: str | None, env: Mapping[str, str] | None = None, *, clock: Callable[[], dt.datetime] = utc_now,
              monotonic: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep, transport=default_transport, fetch=None,
              new_id: Callable[[], str] = lambda: uuid.uuid4().hex, extras: "wiring.Extras | None" = None, foundry: "Foundry | None" = None,
              harness: "harness_module.Harness | None" = None) -> Summary:
    """The whole run, with a History line for whatever goes wrong. It never raises: the History says how the run ended.

    `extras` is the loop (the store, the people, the approvals); None builds it from the settings, and a run without the settings of the loop is the Watch alone.
    `foundry` is the client of the Foundry project of the investigation; None builds it from the settings, and without an endpoint there is none. The harness around its agents is built
    with it (cases/harness.py): a caller that hands in a client of its own hands in the harness too, or none."""
    env = os.environ if env is None else env
    redact = Redactor()
    history = History(new_id(), request_id, clock, redact)
    try:
        settings = cfg.load(env)
        identity = Identity(env, sleep=sleep, **({"fetch": fetch} if fetch else {}))
        client = Client(allowed_calls(foundry_endpoint=settings.foundry_endpoint, ai_gateway_host=settings.ai_gateway_host), redact, transport=transport, sleep=sleep, monotonic=monotonic)
        if extras is None:
            extras = wiring.build_extras(env, identity.token, redact, transport=transport, sleep=sleep, monotonic=monotonic, clock=clock)
        if foundry is None and settings.foundry_endpoint:
            foundry = Foundry(settings.foundry_endpoint, client, identity.token, redact)
            harness = harness_module.build(settings, foundry, extras, env=env, clock=clock, monotonic=monotonic, redact=redact)
        services = Services(settings, client, Arm(client, identity.token), Models(settings, client, identity.token, redact), history, redact, clock, monotonic, extras,
                            foundry, harness, docs=Client(docs_calls(), redact, transport=transport, sleep=sleep, monotonic=monotonic))
        with extras.store.reading() if extras is not None and hasattr(extras.store, "reading") else contextlib.nullcontext():  # each list of plans is read once for the whole run
            return execute(services, trigger)
    except Exception as error:  # noqa: BLE001 (the History must say how every run ended)
        reason = clean_text(redact(f"{type(error).__name__}: {error}"), 300)
        history.emit("run.failed", reason=reason)
        LOG.error(redact(f"the run failed: {reason}"))
        return Summary(ok=False)

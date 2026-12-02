"""What a Watch keeps right on the findings that wait for a person, and the findings that it holds back.

A finding is made into a request only when it can say what to look at (brief.says_nothing): the request of a finding that cannot is never made, and one that was made before is taken back. Both
are said in the History with the reason `held back: nothing to say` and counted in the run. The Watch also gives a finding that has an open request what it has learned about it since the
request was made (the name of its subscription, the words of Advisor, what it costs), so that a request made by an earlier version shows what a request made now shows.

Nothing here changes Azure. It reads and writes the records of the app only.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
from typing import Sequence

from . import brief
from . import costs as cost_words
from . import learning
from .approvals import HELD_BACK, HELD_WORDS, LEFT_ALONE, NOT_ASKED, NOTHING_TO_SAY, RELEASED
from .detectors import Lead
from .events import History
from .models import ADVISE, HELD, CaseRecord, PlanRecord, StoreError
from .roles import clean_text


def cost_fields(lead: Lead, old: CaseRecord | None) -> dict:
    """What a case keeps of the cost that the lead says, as the fields of the record. A read that failed this time (the lead's state is FAILED) keeps what an earlier read of the same case
    found, so that one run that Azure turned away does not take a figure from a request that has one: the state FAILED is for a case that never had a figure."""
    if lead.cost_state == cost_words.FAILED and old is not None and old.cost_usd_30d is not None:
        return {"cost_usd_30d": old.cost_usd_30d, "cost_state": old.cost_state, "cost_by_service": old.cost_by_service, "estimate": old.estimate}
    return {"cost_usd_30d": lead.cost_usd_30d, "cost_state": lead.cost_state, "cost_by_service": lead.cost_by_service, "estimate": lead.estimate}


def _brought_up(kept: CaseRecord, lead: Lead) -> CaseRecord | None:
    """The case as it is when it holds what the lead says now: the name of the subscription, the words of Advisor and, when this Watch could read the cost (lines, none or not in dollars), the cost.
    None when it holds that already."""
    changes: dict = {}
    if lead.subscription_name and kept.subscription_name != lead.subscription_name:
        changes["subscription_name"] = lead.subscription_name
    if lead.advice and kept.advice != lead.advice:
        changes["advice"] = lead.advice
    if lead.cost_state in (cost_words.LINES, cost_words.NONE, cost_words.CURRENCY):
        wanted = {"cost_usd_30d": lead.cost_usd_30d, "cost_state": lead.cost_state, "cost_by_service": lead.cost_by_service, "estimate": lead.estimate if lead.cost_state == cost_words.NONE else {}}
        if lead.cost_state == cost_words.NONE and kept.cost_state == cost_words.NONE:
            del wanted["cost_usd_30d"]  # no cost line is 0.0 or no number at all (a subscription that has no line anywhere): the two say the same, and neither is moved to the other
        changes.update({name: value for name, value in wanted.items() if getattr(kept, name) != value})
    elif lead.cost_state == cost_words.FAILED and kept.cost_usd_30d is None and kept.cost_state != cost_words.FAILED:
        changes["cost_state"] = cost_words.FAILED  # a case that never had a figure says that it could not be read just now
    return replace(kept, **changes) if changes else None


def refresh(store, ranked: Sequence[Lead]) -> int:
    """Gives each case that has an open request, and that a lead of this Watch is about, what the lead says now (_brought_up). Only a request that is still open is touched: the cost that a change
    is checked against is never moved after the person has approved it. Returns how many cases changed. A store that fails leaves the rest as it is."""
    try:
        waiting = {plan.case_id for plan in store.plans_open() if plan.state == "open"}
    except StoreError:
        return 0
    changed = 0
    for lead in ranked:
        case_id = f"k{lead.lead_id}"
        if case_id not in waiting:
            continue
        try:
            if store.case_update(case_id, lambda kept, lead=lead: _brought_up(kept, lead)):
                changed += 1
        except StoreError:
            continue
    return changed


def keep_approvers(ex, history: History) -> None:
    """Gives the open requests the people that the list names now (Approvals.keep_approvers, with the same rule that chose them: `ex.approvers()`, and the owners as the floor) and says so in the
    History in one line of counts, and only when something changed: a person who was added can answer the requests that were made before, and a person who is gone cannot."""
    plans, added, dropped = ex.approvals.keep_approvers(ex.approvers(), tuple(p.oid for p in ex.people.with_role("owner")))
    if plans:
        history.emit("plan.approvers", plans=plans, added=added, dropped=dropped)
    if getattr(ex.store, "truncated", None):
        history.emit("plans.truncated", **ex.store.truncated)  # the lists of requests that the store cut at its cap, with how many rows it kept: counts only, one line for a Watch


def held(history: History, case: CaseRecord, why: str = "") -> str:
    """Says in the History that a finding was held back, because it cannot say what to look at (`why` empty), by a rule of cases/brief.py held_reason (`why` is its reason) or because the rules of asking
    count no saving for it (`why` is a key of NOT_ASKED): its case stays, no request is made. Returns the words that it said."""
    reason = HELD_BACK.get(why) or (f"held back: {NOT_ASKED[why]}" if why in NOT_ASKED else NOTHING_TO_SAY)
    history.emit("case.held", caseId=case.case_id, detector=case.detector, resourceType=clean_text(case.resource_type, 120), resourceName=clean_text(case.resource_name, 120), reason=reason)
    return reason


def ask(ex, history: History, record: CaseRecord, lead: Lead, holds: list[str] | None) -> PlanRecord | None:
    """Makes the request for a case that a person has to look at (the plan of a change when Meternaut may make one, else the advise plan) and says so in the History; when none is made, a finding
    that a rule holds back or that cannot say what to look at is said, and counted in `holds` (the rules of cases/brief.py held_reason, whichever detector or AI made the case). Returns the request that
    was made, or None."""
    plan = ex.approvals.plan_for(record, lead, ex.approvers())
    if plan is not None:
        record = learning.remember(ex.store, record, plan)  # how past requests like this were answered: the one line of the brief
        history.emit("plan.created", planId=plan.plan_id, caseKey=record.case_id, family=plan.family, approvers=len(plan.approvers))
        ex.on_plan(plan, ex.store.case_get(record.case_id) or record)
        return plan
    why = ex.approvals.held_why(record) or (brief.NO_FIGURE if brief.why_not_ask(record) == brief.NO_FIGURE and not ex.approvals.has_request(record) else "")
    if (why or brief.says_nothing(record)) and holds is not None:
        holds.append(held(history, record, why))
    return None


def upgrade(ex, history: History) -> list[str]:
    """Makes the open requests of the findings that propose a change what Meternaut can make of them now (Approvals.upgrade): a request that only asked is taken back, with the reason `upgraded`, when the
    change can be made now, and the request of a change that does not hold any more, with `changed` (or `left-alone`); each new request keeps the start of the wait of the one it replaces, and is
    announced like any request of a change (on_plan: once, for the new request, and nothing for a request that only asks). Says each in the History with `plan.created` and `was` (the family of
    the plan that was taken back), and returns one plain sentence for each kind of change. Advice that a person answered "worth acting on" gets the request of the change as well, when Meternaut can make
    it now (Approvals.reoffer), with `plan.created` and `was` advise, announced like any request of a change."""
    done = ex.approvals.upgrade(ex.approvers())
    for old, new, case in done:
        if new is None:
            continue  # taken back, and the rules of asking make no other request: the note of the Watch says how many
        history.emit("plan.created", planId=new.plan_id, caseKey=case.case_id, family=new.family, approvers=len(new.approvers), was=old.family)
        ex.on_plan(new, ex.store.case_get(case.case_id) or case)
    again = ex.approvals.reoffer(ex.approvers())
    for old, new, case in again:
        history.emit("plan.created", planId=new.plan_id, caseKey=case.case_id, family=new.family, approvers=len(new.approvers), was=old.family)
        ex.on_plan(new, ex.store.case_get(case.case_id) or case)
    made = sum(1 for old, new, _ in done if new is not None and new.family != ADVISE)
    back = sum(1 for old, new, _ in done if new is not None and new.family == ADVISE or new is None and old.family != ADVISE)
    return [text for count, text in ((made, f"{made} request{'s' if made != 1 else ''} that only asked whether a change is worth it {'were' if made != 1 else 'was'} taken back, because Meternaut can make the change itself now: "
                                            "a request to approve it takes its place"),
                                     (back, f"{back} request{'s' if back != 1 else ''} to approve a change {'were' if back != 1 else 'was'} taken back, because the finding or the resource changed: "
                                            "a new request takes its place when one is made"),
                                     (len(again), f"{len(again)} request{'s' if len(again) != 1 else ''} that a person answered \"worth acting on\" {'have' if len(again) != 1 else 'has'} a new request to approve the change itself, "
                                                  "because Meternaut can make it now")) if count]


def take_back(ex, history: History) -> Counter:
    """Takes back the open requests of the findings that cannot say what to look at, that the rules hold back or that were made under rules that have changed, when nobody has answered them
    (Approvals.hold_back_empty), says each in the History and returns how many there were of each reason, in the words that the History says. Then it keeps the held requests (Approvals.settle: a
    finding that a guard holds back is shown, and one that nothing holds back any more is closed and said in the History with `case.released`, which no count of what was held back includes). A held
    request of a finding that an automation manages becomes an ordinary request, in place (`plan.created` with `was` held, as for any request that is made)."""
    taken = Counter(held(history, case, brief.taken_back(plan)) for plan, case in ex.approvals.hold_back_empty())
    for plan, case in ex.approvals.settle(ex.approvers()):
        released(history, plan, case)
    for plan, case in ex.approvals.promoted:
        history.emit("plan.created", planId=plan.plan_id, caseKey=case.case_id, family=plan.family, approvers=len(plan.approvers), was="held")
    return taken


def released(history: History, plan: PlanRecord, case: CaseRecord | None) -> str:
    """Says in the History that a finding is held back no longer (`no longer held back`), or that its note was closed because a person marked the resource do-not-touch, with the reason that it was held
    for. It holds no figure: the History keeps no amount of money. Returns the words that it said."""
    reason = (plan.preconditions or {}).get(HELD)  # the reason that the request was made for stays in its preconditions when it is closed
    said = LEFT_ALONE if (plan.preconditions or {}).get("takenBack") == "left-alone" else RELEASED
    history.emit("case.released", caseId=plan.case_id, detector=case.detector if case is not None else "", resourceType=clean_text(case.resource_type, 120) if case is not None else "",
                 resourceName=clean_text(case.resource_name, 120) if case is not None else "", reason=said, was=HELD_WORDS.get(reason, "") if isinstance(reason, str) else "")
    return said

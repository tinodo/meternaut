"""The approval loop: a plan is made for a case that a person may approve, the person answers it on a page, and the answer is recorded.

Nothing here changes Azure, and Meternaut holds no right to change Azure. An approval is made when the person signs in to Azure, and the change is made
with that person's own token (delegated.py and runner.py), so Azure checks the person's own rights. The plan is computed by code from the lead's typed
facts and never from a model's words. A finding about a resource that Meternaut may not change gets an advise plan: a person says whether it is worth acting on,
and the answer is recorded and changes nothing in Azure. A finding that a guard holds back gets one too, in the state held (`Approvals.settle`): nothing asks a person to approve it.
"""
from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, replace
from typing import Callable, Collection, Mapping, Sequence

from . import brief, playbook, proposals, switches, twopeople
from .brief import NO_FIGURE, NOT_ASKED, UNCONFIRMED, UNMEASURED, UNPRICED, stated_saving, why_not_ask  # noqa: F401  (the rule of asking is in the brief, which the pages read too: this applies it, and others import it from here)
from .detectors import ADVISOR, Lead
from .families import digest as plan_digest
from .families import registry
from .families.azure import Azure
from .families.base import Env, Family, Stop, Unreadable
from .families.gates import ChangeScope, Gates, on_planted_list
from .families.real_delete import DeleteUnusedResource
from .families.setting import Cannot, ChangeSetting
from .follow import FOLLOW_DAYS, answered_at
from .memory_store import parse, stamp, utc_now
from .models import (ADVICE_OPEN_HARD, ADVICE_OPEN_MAX, ADVICE_QUIET_DAYS, ADVISE, AUTOMATED, AUTOMATED_EVERY, COST_AT_ASK, COST_OF, COST_SEEN, COST_SPREAD, DECLINE_REASONS, FLAG_OPEN_HARD, FLAG_OPEN_MAX, FOLLOWED,
                     GROUP_FACT, HELD, INVESTIGATION, PROPOSES, REOFFERED, STAKE,
                     ActionRecord, CaseRecord, DecideResult, DecisionRecord, EscalationRecord, PlanRecord, Principal, Store, StoreError, TwoPeopleRule, escalated_to, may_answer, started)
from .roles import clean_text

# The answers that a person can give (a request that changes nothing in Azure takes all of them on the page; a change takes the sign-in for its approval). `confirm` is the first of two
# people on a change that needs two (cases/twopeople.py): it changes nothing and is taken on the page only.
ANSWERS = ("approve", "decline", "ask", "not_mine", "later", "confirm")
ADVICE_STATUSES = ("proposed", "needs_human")
# A person's time is the scarce thing: a request that gives nothing to decide with, or that comes in dozens, is noise. A finding of the investigation is asked about only when code priced a saving
# for it from the bill (`case.saving_usd_month`, cases/pricing.py), whatever the resource costs (a figure of what a resource costs is not what a change saves), when something was measured of the
# resource's use, whatever it saves, and, for a switch to another price of the price list, when the second AI agreed and the first was sure enough (code cannot know whether this resource can move to
# that tier): a person is not handed the AI's unfinished work. It stays a case and an open question that the AIs look at again at the next investigation (cases/learning.py). The reasons, one for each
# rule, are in cases/brief.py (why_not_ask), and every path to a request asks it.
# A request of the investigation that was made under these rules keeps ASKING_RULES under ASKED_UNDER in its preconditions: a finding that is judged again later without a measurement, or with another
# verdict, does not take it back for them (hold_back_empty). One that was made before gets it at the first Watch that finds it meets the rules, and one that does not meet them then is taken back.
ASKED_UNDER, ASKING_RULES = "askedUnder", 2
# What the History says about a finding that is not made into a request because it cannot say what to look at (brief.says_nothing): it stays a case, and the run counts it.
NOTHING_TO_SAY = "held back: nothing to say"
# What the History says about a finding of the investigation about a resource that an automation changed lately (an application or service identity that is not Meternaut's own): it was held back
# once, and its words stay for the History lines and the held requests of that time. An automation holds nothing back now: the request carries a warning (cases/brief.py automation_note).
MANAGED_BY_AUTOMATION = "held back: managed by an automation"
# And of one that asks to delete a resource when nobody looked up who changed it, or the look could not be made (the Watch that never looks one up is the older detectors'): an unread Activity Log
# shows nothing, and a deletion is not asked on nothing.
NOT_CHECKED = "held back: not checked who changed it"
# And of one that asks to delete a resource of the network that others do not share, when what depends on it was not checked to the end (cases/impact.py): nobody removes what was not looked at.
IMPACT_NOT_CHECKED = "held back: impact not checked"
# And of an open request that was made when a deletion could be asked on less than the rules ask for now: it is taken back when nobody has answered it.
RULES_CHANGED = "held back: Meternaut's rules changed"
# And of a finding about a part of Meternaut itself: a resource in a group of Meternaut's own that Meternaut did not plant (own_part). Nobody is asked about what Meternaut is made of.
OWN_PART = "held back: it is one of Meternaut's own parts"
HELD_BACK = {"automation": MANAGED_BY_AUTOMATION, "unchecked": NOT_CHECKED, "impact": IMPACT_NOT_CHECKED, "rules": RULES_CHANGED, "own": OWN_PART}  # the reason of cases/brief.py held_reason (and `rules`, `own`) -> the words of the History
# What the History says when a finding that a guard held back is held no longer (cases/upkeep.py released), and the words of each reason that it was held for.
RELEASED = "no longer held back"
LEFT_ALONE = "closed: a person marked it do-not-touch"
WAITING_FOR_PLACE = "held back: waiting for a free place"
HELD_WORDS = {**HELD_BACK, "nothing": NOTHING_TO_SAY, "waiting": WAITING_FOR_PLACE}
# A finding that a guard holds back is shown in a request of its own, in the state HELD (Approvals.settle): nothing asks a person to approve a change for it, and it takes no more than the
# answers that ask for nothing. It is no open request, so ADVICE_OPEN_MAX does not count it, no card is made for it, and the Decisions page and the letters of a request do not list it.
HELD_STATUSES = ("needs_human", "proposed")  # the statuses of the cases that wait with no request
HELD_CASES = 300  # the latest cases of each of those statuses that settle reads (the start page and cases/learning.py read the same number)
HELD_ANSWERS = 200  # the latest plans that settle looks at for the answers that people gave lately (the number that advise reads)
HELD_NEW = 50  # the most held requests that one Watch makes: a Watch that finds more makes the rest at the next one
PROMOTE_NEW = 5  # the most held requests of findings that an automation manages that one Watch turns into ordinary requests (Approvals.settle): the rest wait, and no person gets a burst of them
FLAG_PROMOTE_NEW = 1  # and of flags (brief.is_flag) that wait for a place: counted apart, so that neither kind of request keeps the other from a Watch's allowance
HELD_NO_APPROVAL = "This finding is held back, so there is no request to approve."
# And no more than ADVICE_OPEN_MAX (cases/models.py) requests wait at the same time for a finding that the AIs did not settle, unless a finding is worth more than the smallest of them, which is then asked
# about all the same, up to ADVICE_OPEN_HARD: nothing is asked about beyond that, whatever it is worth (a finding that both AIs agree on and that code re-checked is not held by either: places_full). What
# is not asked about waits, shown as held (`waiting`), and a request is made for it when a place is free, the dearest first.
GROUP_CASES_READ = 200  # the latest cases that are read to find the groups whose requests are open
# The recommendations that may lead to a plan of a change (the family that matches picks among them: cases/families).
CHANGE_RECOMMENDATIONS = ("delete", "change")
SETTING = ChangeSetting.name  # the family that lowers a number of a resource in a group that the owner listed (cases/families/setting.py)
UNUSED = DeleteUnusedResource.name  # the family that deletes what nothing uses in a group that the owner listed (cases/families/real_delete.py)
REOFFER_LOOK = 400  # the latest plans that `reoffer` looks through for advice that a person answered "worth acting on"
REOFFER_MAX = 10  # the most requests of a change that one Watch makes for advice that was answered (Approvals.reoffer): the rest wait for the next one
REOFFER_RECOMMENDATIONS = ("delete", "investigate")  # what the finding asked, for the request of a delete: a delete, or a look closer (which a finding of a kind that others share is held to, and which a doubt of the second AI leads to)
LOWER = "change"  # what a finding asked that carries a number to lower: the request of that change follows the answer too, whatever the second AI said (Approvals.reoffer)
PAUSED_MESSAGE = brief.PAUSED_CHANGES
PAUSED_ADVICE = brief.PAUSED_ADVICE


@dataclass(frozen=True)
class ApprovalSettings:
    change_scopes: tuple[ChangeScope, ...]  # the resource groups of Meternaut's own in which a plan is made and a change may be made: each in one subscription
    planted_tag: str = "meternaut-planted"
    real_change_scopes: tuple[ChangeScope, ...] = ()  # the groups of the owner's real resources, for the families `change-setting` and `delete-unused-resource` and nothing else (cases/families/gates.py)

    @property
    def gates(self) -> Gates:
        return Gates(self.change_scopes, self.planted_tag, self.real_change_scopes)


def is_fixture(lead: Lead, settings: ApprovalSettings) -> bool:
    """A resource that Meternaut planted itself, in a group of its own where a change may be made (inside a scope, with the tag, on the planted list): the one kind of resource that is
    not held back for being new."""
    gates = settings.gates
    return gates.why_outside(lead.subscription_id, lead.resource_group) is None and gates.why_not_planted(lead.tags, lead.resource_type, lead.name) is None


def is_own_part(lead: Lead, settings: ApprovalSettings) -> bool:
    """A resource of Meternaut itself: it is in a group of Meternaut's own (the group that the app is deployed in) and is not named as the planting names its waste. Such a group holds two things, the
    waste that Meternaut planted to prove its loop on and what Meternaut is made of: its AI account, its gateway, its app, its storage and its logs. Nobody is asked about the second. The tag of the
    planted waste is not asked for here: a disk named as the planting names it is asked about as before, and only a change needs its tag (gates.py)."""
    return settings.gates.why_outside(lead.subscription_id, lead.resource_group) is None and not on_planted_list(lead.resource_type, lead.name)


def why_not(case: CaseRecord, lead: Lead, settings: ApprovalSettings, store: Store, family: Family | None = None, replacing: str = "") -> str | None:
    """None when a plan can be made for the case; otherwise the plain reason why not. The gates come in this order: what the case recommends, a family that matches, the scope, the
    planted tag and list, a person's do-not-touch note and an open plan. The family that works on real resources has gates of its own (gates.py: the owner's line and the list of real groups,
    which it checks itself, with its reasons) and is never offered a resource in a group of Meternaut's own; `replacing` is the plan that a new one takes the place of, which is no open plan."""
    if case.status != "proposed" or case.recommendation not in CHANGE_RECOMMENDATIONS:
        return "the case is not proposed for a change"
    if family is None and not registry.candidates(lead.detector, lead.resource_type, case.recommendation):
        return "Meternaut has no change for this kind of resource"
    real = family is not None and family.real
    outside = settings.gates.why_outside(lead.subscription_id, lead.resource_group)
    if real and outside is None:
        return "the resource is in a group of Meternaut's own, where its own planted waste lives"
    if not real and outside is not None:
        return outside
    not_planted = None if real else settings.gates.why_not_planted(lead.tags, lead.resource_type, lead.name)
    if not_planted is not None:
        return not_planted
    try:
        if lead.resource_id.lower() in store.do_not_touch() and not real:
            return "a person marked the resource do-not-touch"
        if any(p.resource_id.lower() == lead.resource_id.lower() and p.plan_id != replacing for p in store.plans_open()):
            return "a plan for this resource is open already"
    except StoreError:
        return "the store could not be read"
    return None


def _asked_on_less(case: CaseRecord, plan: PlanRecord) -> bool:
    """Whether an open request was made on less than the rules of asking ask for now (why_not_ask): it states no saving when none was priced or counted (UNPRICED, NO_FIGURE: a request that was asked
    with a saving stays), or it was made before the other rules (no ASKED_UNDER)."""
    why = why_not_ask(case)
    return bool(why) and (not (plan.saving_usd_month or 0) > 0 if why in (UNPRICED, NO_FIGURE) else ASKED_UNDER not in (plan.preconditions or {}))


def build_plan(case: CaseRecord, lead: Lead, approvers: tuple[str, ...], now: dt.datetime, settings: ApprovalSettings,
               new_id: Callable[[], str] = lambda: uuid.uuid4().hex, family: Family | None = None, facts: dict | None = None, rule: TwoPeopleRule | None = None) -> PlanRecord:
    """The plan of a change, written by code: the family decides its text, its target and its preconditions from the lead's typed facts and the case's cost lines; the rest of the record
    is the same for every family. The rule of when a change needs two people (`rule`, off when it is None) decides the approval class. The digest is made last, over every field
    (families/digest.py). Raises ValueError when the family has no plan for this resource."""
    family = family or next(iter(registry.candidates(lead.detector, lead.resource_type, case.recommendation)), None)
    if family is None:
        raise ValueError("Meternaut has no change for this kind of resource")
    try:
        located = family.locate(lead.resource_id, settings.gates)
    except Stop as stop:
        raise ValueError(str(stop)) from stop
    planned = family.plan(case, lead, facts or {}, located, settings.gates)
    if isinstance(planned, str):
        raise ValueError(planned)
    saving = planned.saving_usd_month
    automated = "" if own_group(case, settings) else brief.automation_since(case, now)  # what something that runs by itself changed lately is a warning on the request, as on advice (build_advice)
    every = brief.automation_every(case) if automated else 0
    return plan_digest.sealed(PlanRecord(
        plan_id=new_id(), case_id=case.case_id, family=family.name, resource_id=lead.resource_id, resource_name=clean_text(lead.name, 120),
        resource_group=clean_text(lead.resource_group, 90), subscription_id=lead.subscription_id, code="", title=planned.title, what_changes=planned.what_changes,
        saving_usd_month=saving, waiting_costs_usd_day=round(saving / 30, 2) if saving else None, could_go_wrong=planned.could_go_wrong, undo=planned.undo,
        evidence_level=planned.evidence, approvers=approvers, created_at=stamp(now), expires_at="", state="open",
        approval_class=twopeople.CLASS if rule is not None and twopeople.applies(rule, family.name, saving) else "R2",
        preconditions={**planned.preconditions, **({AUTOMATED: automated} if automated else {}), **({AUTOMATED_EVERY: every} if every else {})}, target=planned.target))


def own_group(case: CaseRecord, settings: ApprovalSettings) -> bool:
    """Whether the case is about something in a group of Meternaut's own where a change may be made: the waste that it planted lives there, and so does what it is made of (own_part)."""
    return settings.gates.why_outside(case.subscription_id, case.resource_group) is None


def own_part(case: CaseRecord, settings: ApprovalSettings) -> bool:
    """Whether the case is about a part of Meternaut itself: something in a group of its own that is not named as the planting names its waste (is_own_part, which a lead is asked)."""
    return own_group(case, settings) and not on_planted_list(case.resource_type, case.resource_name)


def build_advice(case: CaseRecord, approvers: tuple[str, ...], now: dt.datetime, settings: ApprovalSettings, new_id: Callable[[], str] = lambda: uuid.uuid4().hex, held: str = "",
                 cannot: str = "") -> PlanRecord:
    """The plan that asks a person whether a finding is worth acting on. It changes nothing in Azure: the words are code's, and the figures are the case's own (what code computed from the bill lines that the
    finding names, decide.py). A finding that has no figure of its own but whose facts hold what Azure Advisor says takes Advisor's. `held` (a key of brief.HOLD_WORDS) makes it the request of a finding
    that a guard holds back: the state HELD, and the reason kept in the preconditions. A request about a resource that something that runs by itself changed lately keeps the time of that change
    (`automated`), so that every page, card and letter says the same warning (brief.automation_note); what Meternaut planted is exempt. `cannot` (a key of proposals.CANNOT) is why Meternaut cannot make
    the change that the finding proposes: the request keeps it, and the pages say it in words (proposals.cannot)."""
    saving = _saving(case)
    flag = brief.is_flag(case)  # asked about although no saving was priced (cases/brief.py): its stake is what it costs, and the request says that no saving was priced
    proposed = _proposed(case)  # the number that the finding proposes: the answer is about it (reoffer)
    by_advisor = case.detector == ADVISOR  # Azure Advisor's own recommendation, made by code: no AI looked at it
    automated = "" if held or own_group(case, settings) else brief.automation_since(case, now)
    every = brief.automation_every(case) if automated else 0
    judged = ("Azure Advisor's own recommendation. No AI looked at it." if by_advisor else
              "A check held it back from a request." if held else
              "Two reviews agree that this looks wasted, and the numbers that the first one cited match Azure." if case.status == "proposed" else
              "The reviews did not settle it, or a check held it back, so a person has to decide.")
    return plan_digest.sealed(PlanRecord(
        plan_id=new_id(), case_id=case.case_id, family=ADVISE, resource_id=case.resource_id, resource_name=clean_text(case.resource_name, 120),
        resource_group=clean_text(case.resource_group, 90), subscription_id=case.subscription_id, code="",
        title=brief.headline_of(ADVISE, case.resource_name, case.resource_group, case.resource_type, case.recommendation, together=brief.group_of(case), case=case),
        what_changes=brief.ADVICE_CHANGE,
        saving_usd_month=saving, waiting_costs_usd_day=round(saving / 30, 2) if saving else None, could_go_wrong=brief.acting_risk(case).text, undo=brief.ADVICE_UNDO,
        evidence_level=judged + (" No saving was priced." if flag else " Not measured yet: the saving, which cost lines confirm after a change."), approvers=approvers, created_at=stamp(now), expires_at="",
        state=HELD if held else "open", approval_class="R1", preconditions={"family": ADVISE, "caseStatus": case.status, **({"source": ADVISOR} if by_advisor else {}), **({HELD: held} if held else {}),
                                                                           **({AUTOMATED: automated} if automated else {}), **({AUTOMATED_EVERY: every} if every else {}),
                                                                           **({proposals.CANNOT_KEY: cannot} if cannot in proposals.CANNOT else {}),
                                                                           **({ASKED_UNDER: ASKING_RULES} if case.detector == INVESTIGATION and not held else {}),
                                                                           **({PROPOSES: proposed} if proposed else {}),
                                                                           **({STAKE: round(_figure(case), 2)} if flag else {})}))


def about_the_same(plan: PlanRecord, case: CaseRecord) -> bool:
    """Whether a request is about what a case is about: the same resource, but for an Advisor recommendation about a whole subscription the same case (many of them are about one subscription)."""
    if case.detector == ADVISOR and brief.scope_of_case(case) == "subscription":
        return plan.case_id == case.case_id
    return plan.resource_id.lower() == case.resource_id.lower()


class Approvals:
    """The Decider that the pages call, and the rest of the loop around a plan."""

    def __init__(self, store: Store, settings: ApprovalSettings, clock: Callable[[], dt.datetime] = utc_now, reader: Azure | None = None) -> None:
        # `reader` reads a resource to write the plan of a family that needs facts from Azure (a machine's size, a disk's tier): the Watch's own reader, with a list of calls that holds
        # reads only and only the resource groups of the change scopes. Without it, only a family that needs no read makes a plan, and every other finding gets the advise plan.
        self.store, self.settings, self.clock, self.reader = store, settings, clock, reader
        self.promoted: list[tuple[PlanRecord, CaseRecord]] = []  # the held requests that the last `settle` turned into ordinary ones (cases/upkeep.py says each in the History)
        self.cannot = ""

    def _set_case(self, case_id: str, status: str) -> None:
        case = self.store.case_get(case_id)
        if case is not None and case.status != status:
            self.store.case_put(_with(case, status=status, updated_at=stamp(self.clock())))

    def _gate(self, principal: Principal, plan_id: str, decision: str, code: str, now: dt.datetime) -> tuple[PlanRecord | None, DecideResult | None]:
        """The checks that every answer shares, in this order. Returns the plan, or the refusal. It records nothing and uses no one-time token."""
        if decision not in ANSWERS:
            return None, DecideResult(False, "error", "That answer is not one of the answers on the page.")
        plan = self.store.plan_get(plan_id)
        if plan is None:
            return None, DecideResult(False, "refused_state", "This request does not exist.")
        advice = plan.family == ADVISE
        # A change is approved by a named approver. An advise plan only records an opinion, so the owner may answer it too, and so may a person that a step of its ladder was delivered to (models.may_answer).
        if not may_answer(principal, plan, lambda: escalated_to(self.store.escalations_of(plan.plan_id), principal.oid)):
            return None, DecideResult(False, "refused_role", "Meternaut cannot take your OK on this request.")
        if plan.state == "expired":  # the stored word for a request that Meternaut took back: no clock ends a request (AGENTS.md rule 38)
            return None, DecideResult(False, "expired", "This request was taken back, so it cannot be answered.", plan)
        if plan.state not in ("open", HELD):
            return None, DecideResult(False, "refused_state", f"This request is {_words(plan.state)}. Nothing more can be recorded.", plan)
        if plan.state == HELD and decision in ("approve", "confirm"):
            return None, DecideResult(False, "refused_state", HELD_NO_APPROVAL, plan)
        if decision in ("approve", "confirm") and switches.pulled(self.store, *(("all",) if advice else ("all", "changes"))):  # no change is made for advice, so only the full stop holds it
            return None, DecideResult(False, "refused_paused", PAUSED_ADVICE if advice else PAUSED_MESSAGE, plan)
        if (code or "").strip().upper() != plan.code:
            return None, DecideResult(False, "refused_code", "This request changed. A new message brings the new request and its code.")
        return plan, None

    def decide(self, principal: Principal, plan_id: str, decision: str, code: str, nonce: str, note: str = "", reason: str = "") -> DecideResult:
        """An answer that changes nothing in Azure: decline, a question, "not mine", "later", the confirmation that is the first of two people on a change that needs two, and the answer
        "worth acting on" of an advise plan (sent as approve). The approval of a change is made at the person's sign-in to Azure (delegated.py)."""
        now = self.clock()
        try:
            return self._decide(principal, plan_id, decision, code, nonce, clean_text(note, 300), now, reason)
        except StoreError:
            return DecideResult(False, "error", "The records cannot be reached right now. Try again in a few minutes.")

    def _decide(self, principal: Principal, plan_id: str, decision: str, code: str, nonce: str, note: str, now: dt.datetime, reason: str = "") -> DecideResult:
        if decision == "approve":
            known = self.store.plan_get(plan_id)
            if known is None or known.family != ADVISE:
                return DecideResult(False, "error", "A change is approved on the page of its request, not here.")
        plan, refusal = self._gate(principal, plan_id, decision, code, now)
        if refusal is not None or plan is None:
            return refusal or DecideResult(False, "error", "")
        if decision == "confirm":
            return self._confirm(principal, plan, nonce, note, now)
        if not self.store.nonce_use(nonce, principal.oid, plan.plan_id):
            return DecideResult(False, "error", "This form is no longer valid. Open the link in the message again.", plan)
        record = DecisionRecord(plan_id=plan.plan_id, approver_oid=principal.oid, approver_name=clean_text(principal.name, 80), decision=decision,
                                at=stamp(now), plan_code=plan.code, note=note, reason=reason if decision == "decline" and reason in DECLINE_REASONS else "")
        if not self.store.decision_put(record):
            return DecideResult(False, "duplicate", "You answered this request already. Your answer stands.", plan)
        if decision == "ask":
            return DecideResult(True, "asked", "Recorded. The request stays open.", plan)
        if decision == "later":
            if plan.state == HELD:  # a held finding has no request that can be put off, and nobody to pass it on to
                return DecideResult(True, "later", "Noted. The finding stays held back, in your list.", plan)
            self._ladder(plan, "snooze", principal, now)
            return DecideResult(True, "later", "Noted. The request stays open, in your list. If nobody answers it, it goes on to the next person.", plan)
        if decision == "decline":
            plan = _plan_with(plan, state="declined", **_answered(plan, now))
            self.store.plan_put(plan)
            self._set_case(plan.case_id, "declined")
            if record.reason == "policy":
                self._prefer(plan, principal, now)
            return DecideResult(True, "declined", "Declined.", plan)
        if decision == "approve":  # only the answer of an advise plan gets here: worth acting on, and nothing is changed in Azure
            plan = _plan_with(plan, state="consumed")
            self.store.plan_put(plan)
            self._set_case(plan.case_id, "acknowledged")
            return DecideResult(True, "acknowledged", "Recorded: worth acting on.", plan)
        if plan.family == ADVISE and plan.state != HELD:  # nobody's answer ends a request that is passed on: it goes to the next person at once, and stays open (cases/escalation.py)
            self._ladder(plan, "pass", principal, now)
            return DecideResult(True, "not_mine", "Recorded: this is not yours. The request goes on to the next person.", plan)
        plan = _plan_with(plan, state="withdrawn", **_answered(plan, now))
        self.store.plan_put(plan)
        self._set_case(plan.case_id, "needs_human")
        return DecideResult(True, "not_mine", "Recorded: this resource is not yours.", plan)

    def _prefer(self, plan: PlanRecord, principal: Principal, now: dt.datetime) -> None:
        """What a decline as "it is not our policy" says about the owner and not about the finding (docs/proposals/34-playbook.md): the scope of the request (`playbook.scope_of`) is kept as a preference, with one
        more answer counted, and the investigation holds back what it covers (the guard `preference`) until the owner deletes the preference on the page of what Meternaut has learned. It lowers no pattern. A store
        that cannot be read or written keeps the answer, which stands, and not the preference."""
        try:
            case = self.store.case_get(plan.case_id)
            scope = playbook.scope_of(case.detector if case is not None else "", (case.resource_type if case is not None else "") or "")
            if scope:
                self.store.policy_put(playbook.policy_for(self.store.policies_all(), scope, clean_text(principal.name, 80), stamp(now)))
        except StoreError:
            pass

    def _ladder(self, plan: PlanRecord, kind: str, principal: Principal, now: dt.datetime) -> None:
        """Keeps a put-off ("later") or a pass-on ("not mine") of a person for the ladder of the request (cases/escalation.py): the ladder reads it, and the page shows it."""
        count = sum(1 for r in self.store.escalations_of(plan.plan_id) if r.kind == kind)
        self.store.escalation_claim(EscalationRecord(plan.plan_id, kind, count + 1, stamp(now), who=(principal.oid,), names=(clean_text(principal.name, 80),)))

    def _confirm(self, principal: Principal, plan: PlanRecord, nonce: str, note: str, now: dt.datetime) -> DecideResult:
        """The first of two people on a change that needs two (cases/twopeople.py): records that this person confirms this exact plan, bound to its code and its digest. It changes nothing
        in Azure and needs no sign-in to it: the change is made by a second person, who approves the plan with their own sign-in. Refused for a plan that needs one person only, for a plan
        whose digest is not the one that its fields give, for a request that fewer than two people can approve, and for a plan that somebody confirmed already."""
        if not twopeople.needs(plan):
            return DecideResult(False, "refused_state", "This request does not need a second person, so there is nothing to confirm.", plan)
        problem = plan_digest.problem(plan, plan.digest)
        if problem:
            return DecideResult(False, "refused_code", plan_digest.refusal(problem), plan)
        found = twopeople.standing(plan, self.store.decisions_of_plan(plan.plan_id), principal.oid)
        if found.stage == "alone":
            return DecideResult(False, "refused_state", twopeople.ALONE, plan)
        if found.stage == "mine":
            return DecideResult(False, "duplicate", "You confirmed this request already. Your confirmation stands.", plan)
        if found.stage == "second":
            return DecideResult(False, "refused_state", f"{found.by} confirmed this request already. A second person approves it now, so nothing more is needed here.", plan)
        if not self.store.nonce_use(nonce, principal.oid, plan.plan_id):
            return DecideResult(False, "error", "This form is no longer valid. Open the link in the message again.", plan)
        record = DecisionRecord(plan_id=plan.plan_id, approver_oid=principal.oid, approver_name=clean_text(principal.name, 80), decision="confirm", at=stamp(now), plan_code=plan.code,
                                note=note, plan_digest=plan.digest)
        if not self.store.decision_put(record):
            return DecideResult(False, "duplicate", "You answered this request already. Your answer stands.", plan)
        return DecideResult(True, "confirmed", "Recorded: you confirmed this request. A second person has to approve it.", plan)

    def check_approve(self, principal: Principal, plan_id: str, code: str) -> tuple[PlanRecord | None, DecideResult | None]:
        """The checks before an approval is recorded, without a one-time token: the person, the plan's state and expiry, the switches and the plan code, and for a change that needs two
        people a confirmation of this exact plan by somebody else."""
        try:
            return self._second(*self._no_advice(*self._gate(principal, plan_id, "approve", code, self.clock())), principal)
        except StoreError:
            return None, DecideResult(False, "error", "The records cannot be reached right now. Try again in a few minutes.")

    def check_form(self, principal: Principal, plan_id: str, code: str, nonce: str) -> tuple[PlanRecord | None, DecideResult | None]:
        """The checks of the approve form, in the order of every other answer: the person, the plan, the switches, the plan code, for a change that needs two people the confirmation
        of somebody else, and then the one-time token."""
        try:
            plan, refusal = self._second(*self._no_advice(*self._gate(principal, plan_id, "approve", code, self.clock())), principal)
            if refusal is not None or plan is None:
                return None, refusal or DecideResult(False, "error", "")
            if not self.store.nonce_use(nonce, principal.oid, plan.plan_id):
                return None, DecideResult(False, "error", "This form is no longer valid. Open the link in the message again.", plan)
            return plan, None
        except StoreError:
            return None, DecideResult(False, "error", "The records cannot be reached right now. Try again in a few minutes.")

    def _second(self, plan: PlanRecord | None, refusal: DecideResult | None, principal: Principal) -> tuple[PlanRecord | None, DecideResult | None]:
        """A change that needs two people is approved only by a person who did not confirm it, after a confirmation of this exact plan (cases/twopeople.py)."""
        if plan is not None and refusal is None and twopeople.needs(plan):
            text = twopeople.problem(plan, self.store.decisions_of_plan(plan.plan_id), principal.oid)
            if text:
                return None, DecideResult(False, "refused_state", text, plan)
        return plan, refusal

    @staticmethod
    def _no_advice(plan: PlanRecord | None, refusal: DecideResult | None) -> tuple[PlanRecord | None, DecideResult | None]:
        """An advise plan makes no change in Azure, so there is no sign-in to Azure for it: it is answered on its page. A plan of a change has to be sealed: its digest is there and is the
        one that its fields give (cases/families/digest.py)."""
        if plan is not None and plan.family == ADVISE:
            return None, DecideResult(False, "refused_state", "This request makes no change in Azure, so there is no change to approve. Answer it on its page.", plan)
        if plan is not None and refusal is None:
            problem = plan_digest.problem(plan, plan.digest)
            if problem:
                return None, DecideResult(False, "refused_code", plan_digest.refusal(problem), plan)
        return plan, refusal

    def check_stepup(self, principal: Principal, plan_id: str, code: str, resource_id: str) -> tuple[PlanRecord | None, ActionRecord | None, DecideResult | None]:
        """The checks before the change is tried again, after the approver's extra sign-in check: the plan is approved (not open: the approval is recorded already), with this
        code and this resource, this person's approval is recorded, the action of the plan waits in the queue for that check, and the switches are not pulled.

        Returns the plan and the action, or the refusal. It records nothing and uses no one-time token: the state of the sign-in was used up when the person came back."""
        try:
            return self._stepup(principal, plan_id, code, resource_id)
        except StoreError:
            return None, None, DecideResult(False, "error", "The records cannot be reached right now.")

    def _stepup(self, principal: Principal, plan_id: str, code: str, resource_id: str) -> tuple[PlanRecord | None, ActionRecord | None, DecideResult | None]:
        plan = self.store.plan_get(plan_id)
        if plan is None:
            return _refused_stepup("refused_state", "This request does not exist.")
        if not principal.has("approver") or principal.oid.lower() not in {a.lower() for a in plan.approvers}:
            return _refused_stepup("refused_role", "You cannot answer this request.")
        if plan.state != "approved":
            return _refused_stepup("refused_state", f"This request is {_words(plan.state)}. Nothing more can be recorded.", plan)
        if switches.pulled(self.store, "all", "changes"):
            return _refused_stepup("refused_paused", PAUSED_MESSAGE, plan)
        if (code or "").strip().upper() != plan.code or plan.resource_id != resource_id:
            return _refused_stepup("refused_code", "This request changed. A new message brings the new request and its code.", plan)
        mine = principal.oid.lower()
        if not any(d.decision == "approve" and d.plan_code == plan.code and d.plan_digest == plan.digest and d.approver_oid.lower() == mine for d in self.store.decisions_of_plan(plan_id)):
            return _refused_stepup("refused_state", "Your OK on this request is not recorded.", plan)
        action = self.store.action_get(plan_id)
        if action is None or action.plan_id != plan.plan_id or action.state != "queued" or not action.step_up:
            return _refused_stepup("refused_state", "The change of this request does not wait for an extra sign-in check.", plan)
        return plan, action, None

    def close_waiting(self, plan: PlanRecord, action: ActionRecord, text: str) -> ActionRecord:
        """The approved change that waited for the approver's extra sign-in check will not be made: the action and the plan fail, and the case with them. Nothing was changed."""
        failed = replace(action, state="failed", result=text, error=text, finished_at=stamp(self.clock()))
        self.store.plan_put(_plan_with(plan, state="failed"))  # the plan first: if the next write fails, the timer still closes the action that is queued
        self.store.action_put(failed)
        self._set_case(plan.case_id, "failed")
        return failed

    def reopen(self, plan: PlanRecord, action: ActionRecord, text: str) -> ActionRecord:
        """A check right before the change refused it, and nothing was written: the approval is not used, and the request is open again, as it was before the person approved it.

        The action stays as the record of the try, withdrawn, with the reason in plain words; a new approval takes its place (`Store.action_claim`). The person's approval is taken back
        (`Store.decision_release`: a confirmation of the first of two people stays), the plan is open and the case waits for an OK again. A new approval is a new one: it goes through the form
        and the sign-in once more, with a one-time token of its own, and it is bound to the digest of the plan as the plan is then; the tokens of the try that was refused were used up, and
        a plan that changed since has another digest, which no earlier approval fits.

        The action is written first, and the plan last. If a write fails between them, the plan stays approved with a withdrawn action, which the timer finishes (`runner.tick` calls this
        again: every step is the same when it is repeated). Returns the withdrawn action."""
        withdrawn = replace(action, state="withdrawn", result=text, error=None, finished_at=stamp(self.clock()))
        self.store.action_put(withdrawn)
        for decision in self.store.decisions_of_plan(plan.plan_id):
            if decision.decision == "approve":
                self.store.decision_release(plan.plan_id, decision.approver_oid)
        self.store.plan_put(_plan_with(plan, state="open"))
        self._set_case(plan.case_id, "awaiting_ok")
        return withdrawn

    def record_approval(self, principal: Principal, plan: PlanRecord, note: str) -> tuple[DecideResult, ActionRecord | None]:
        """Records the approval of a person who has signed in to Azure, and the action that the change is made under. The change itself is made by the caller.

        The action of a plan is claimed first, and once: of two approvers who answer at the same moment (or one person in two windows) only one records
        an approval and makes the change, and the other records nothing. A change that needs two people is refused here once more unless a confirmation of this exact plan by somebody
        else is recorded: the one place where the approval is written does not rely on the checks before it."""
        now = self.clock()
        claimed = False
        problem = plan_digest.problem(plan, plan.digest)
        if problem:
            return DecideResult(False, "refused_code", plan_digest.refusal(problem), plan), None
        try:
            if switches.pulled(self.store, "all", "changes"):
                return DecideResult(False, "refused_paused", PAUSED_MESSAGE, plan), None  # the switch can be pulled while the person signs in
            action = ActionRecord(plan_id=plan.plan_id, case_id=plan.case_id, family=plan.family, resource_id=plan.resource_id, state="queued",
                                  queued_at=stamp(now), correlation_id=uuid.uuid4().hex, plan_digest=plan.digest)
            if not self.store.action_claim(action):
                return DecideResult(False, "refused_state", "This request is being approved at this moment, by you in another window or by somebody else.", plan), None
            claimed = True
            if twopeople.needs(plan):
                # The last look, after the claim: the confirmation of somebody else must be there for this exact plan right now (a person may have withdrawn theirs while this one signed in).
                text = twopeople.problem(plan, self.store.decisions_of_plan(plan.plan_id), principal.oid)
                if text:
                    self.store.action_release(plan.plan_id)
                    return DecideResult(False, "refused_state", text, plan), None
            record = DecisionRecord(plan_id=plan.plan_id, approver_oid=principal.oid, approver_name=clean_text(principal.name, 80), decision="approve",
                                    at=stamp(now), plan_code=plan.code, note=clean_text(note, 300), plan_digest=plan.digest)
            if not self.store.decision_put(record):
                self.store.action_release(plan.plan_id)  # this person's earlier answer stands; the claim must not block another approver
                return DecideResult(False, "duplicate", "You answered this request already. Your answer stands.", plan), None
            plan = _plan_with(plan, state="approved")
            self.store.plan_put(plan)
            self._set_case(plan.case_id, "approved")
            return DecideResult(True, "recorded", "Recorded.", plan), action
        except StoreError:
            if claimed:
                try:
                    self.store.action_release(plan.plan_id)  # a claim that no change follows must not block the next try
                except StoreError:
                    pass
            return DecideResult(False, "error", "The records cannot be reached right now. Try again in a few minutes.", plan), None

    def supersede(self) -> list[PlanRecord]:
        """Takes back, with the reason `group` (stored as expired, ending now), the open advice requests of the resources that an open group request stands for, other than the group's own, and the
        request of a group that a fresher request of a group stands for (the group changed its first resource): the first version asked about each resource on its own, and the group asks once. A plan
        of a change and an answered plan are never touched. Returns the plans that it took back."""
        try:
            open_plans = [plan for plan in self.store.plans_open() if plan.family == ADVISE and plan.state == "open"]
            waiting = {plan.case_id for plan in open_plans}
            groups: set[str] = set()
            members_of: dict[str, set[str]] = {}
            for case in self.store.cases_recent(GROUP_CASES_READ):
                together = case.facts.get(GROUP_FACT) if isinstance(case.facts, dict) else None
                if isinstance(together, dict):
                    groups.add(case.case_id)
                    members = together.get("members")
                    if case.case_id in waiting and isinstance(members, list):
                        members_of[case.case_id] = {f"k{member}" for member in members if isinstance(member, str)}

            def stands_for(plan: PlanRecord, other: PlanRecord) -> bool:
                """A request of a group that has the resource among its members, or a later request of a group that shares most of its members: the finding changed its first resource."""
                mine, theirs = members_of.get(plan.case_id, set()), members_of.get(other.case_id, set())
                return other.plan_id != plan.plan_id and ((plan.case_id in theirs and plan.case_id not in groups) or (other.created_at > plan.created_at and len(mine & theirs) * 2 > len(mine)))
            closed = []
            for plan in open_plans:
                standing = [other for other in open_plans if stands_for(plan, other)]
                if standing:
                    plan = self.store.plan_get(plan.plan_id)  # read again: a person may have answered it since the list was read
                    if plan is None or plan.state != "open" or self.store.decisions_of_plan(plan.plan_id):
                        continue  # a person who put it off or asked about it has answered it
                    plan = _plan_with(plan, state="expired", expires_at=stamp(self.clock()), preconditions={**(plan.preconditions or {}), "takenBack": "group"})  # the field keeps the time of the end
                    self.store.plan_put(plan)
                    self._set_case(plan.case_id, "expired")
                    self._carry(plan, max(standing, key=lambda other: (other.created_at, other.plan_id)))
                    closed.append(plan)
            return closed
        except StoreError:
            return []

    def keep_approvers(self, approvers: tuple[str, ...], floor: tuple[str, ...]) -> tuple[int, int, int]:
        """Gives each open request the people that the list names now, by the rule that chose them when the request was made (`approvers`: the role approver; `floor`, the owners, when nobody has the
        role): who was added can answer it, who is gone cannot, and a request is never left with nobody (when nobody is named at all it keeps its people). Its approvers are in its digest, so a request
        that changes is sealed again (one that was never sealed stays unsealed), and the people who were added are kept (`EscalationRecord` kind `added`) so that the next step of its ladder tells them. Only
        a request that is open is touched, read again first: not a held one, not one that was answered or is being changed. Changes no right: a change is still made with the approver's own token.
        Returns the requests that changed, the people added and the people dropped, summed over the requests."""
        wanted = tuple(dict.fromkeys(oid.lower() for oid in (approvers or floor)))
        plans = added = dropped = 0
        if not wanted:
            return plans, added, dropped
        try:
            for plan in self.store.plans_open():
                if plan.state != "open" or {a.lower() for a in plan.approvers} == set(wanted):
                    continue
                fresh = self.store.plan_get(plan.plan_id)  # read again: a person may have answered it since the list was read
                if fresh is None or fresh.state != "open":
                    continue
                kept = {a.lower() for a in fresh.approvers}
                new = tuple(oid for oid in wanted if oid not in kept)
                if new:
                    self.store.escalation_claim(EscalationRecord(fresh.plan_id, "added", 1 + sum(1 for r in self.store.escalations_of(fresh.plan_id) if r.kind == "added"), stamp(self.clock()), who=new))
                changed = replace(fresh, approvers=wanted)
                if fresh.digest:
                    changed = plan_digest.sealed(changed)
                    if fresh.family == ADVISE:
                        changed = replace(changed, code=fresh.code)  # advice changes nothing in Azure, so its code stays: a card or a letter that was sent before keeps working
                self.store.plan_put(changed)
                plans, added, dropped = plans + 1, added + len(new), dropped + len(kept - set(wanted))
        except StoreError:
            pass
        return plans, added, dropped

    def _carry(self, old: PlanRecord, new: PlanRecord) -> None:
        """The request that stands for another keeps the oldest start, and the steps of the ladder that were made for the other count as made for it (cases/escalation.py): a request that is made again
        does not start its wait again. What the other cost while it waited (at its own figure, for its own days, up to the day that this one was made) is carried too, so the cost of waiting of a group
        is the sum of what each of its members cost for the days that it waited, and not the whole figure of the group for the days of the oldest member. A request that asks another question (the
        rules changed, another lead) is made by another path and starts when it is made."""
        fresh = self.store.plan_get(new.plan_id)
        if fresh is not None and fresh.state == "open":
            days = max((parse(fresh.created_at) - parse(started(old))).total_seconds() / 86400, 0.0)
            changes: dict = {"waited_usd": round(fresh.waited_usd + old.waited_usd + (old.saving_usd_month or 0.0) / 30 * days, 2)}
            if started(old) < started(fresh):
                changes["waiting_since"] = started(old)
            self.store.plan_put(replace(fresh, **changes))
        for record in self.store.escalations_of(old.plan_id):
            self.store.escalation_claim(replace(record, plan_id=new.plan_id))

    def _own_group(self, case: CaseRecord) -> bool:
        return own_group(case, self.settings)

    def held_why(self, case: CaseRecord) -> str:
        """Why no request is made for a case (cases/brief.py held_reason), whichever detector or AI made it, or "" when none is held. The one place that every path to an advise plan passes. A part of
        Meternaut itself is held for `own`, whatever else is true of it; the waste that Meternaut planted in its own group is held by no guard."""
        if self._own_group(case):
            return "own" if own_part(case, self.settings) else ""
        return brief.held_reason(case, self.clock())

    def hold_back_empty(self) -> list[tuple[PlanRecord, CaseRecord]]:
        """Takes back the open advice requests of the findings that cannot say what to look at (brief.says_nothing), that the rules of today hold back (held_why), that were made when a deletion
        could be asked on less than they ask for now (brief.made_under_old_rules) or that are a finding of the investigation that the rules of asking hold back (why_not_ask) and whose request was
        made on less (_asked_on_less: it states no saving, or it has no ASKED_UNDER: a request that was asked with a saving stays, whatever a later judgment names, and so does one that was made under
        today's rules, whatever a later judgment finds), when nobody has answered them: no request is made for such a finding, and one that was made before is closed, as
        expired and ending now, like the requests that supersede() takes back, and the plan keeps why (`preconditions["takenBack"]`, written with its end: the page, the letter and the card say so in
        words, and a case that is judged again cannot lose it). The case is not touched: it keeps its status (a finding that no person has seen). A request that a person put off or asked about is
        theirs and stays, and so is a change that is running or done. A request of the investigation that has no ASKED_UNDER and meets the rules of asking today gets it here (_keep_asked), before a later
        judgment can fail it. Returns the plans that it closed, each with its case."""
        try:
            closed: list[tuple[PlanRecord, CaseRecord]] = []
            for plan in [p for p in self.store.plans_open() if p.family == ADVISE and p.state == "open"]:
                case = self.store.case_get(plan.case_id)
                why = "" if case is None else self.held_why(case) or ("rules" if not self._own_group(case) and (brief.made_under_old_rules(case, plan) or _asked_on_less(case, plan)) else "")
                if why == "rules" and why_not_ask(case) == NO_FIGURE:
                    why = NO_FIGURE  # its own words: it was asked about although no saving was counted, which is not "less evidence"
                if case is None or not (why or brief.says_nothing(case)):
                    if case is not None and case.detector == INVESTIGATION and ASKED_UNDER not in (plan.preconditions or {}) and not why_not_ask(case):
                        self._keep_asked(plan.plan_id)
                    continue
                fresh = self.store.plan_get(plan.plan_id)  # read again: a person may have answered it since the list was read
                if fresh is None or fresh.state != "open" or self.store.decisions_of_plan(fresh.plan_id):
                    continue
                fresh = _plan_with(fresh, state="expired", expires_at=stamp(self.clock()), preconditions={**(fresh.preconditions or {}), "takenBack": why or "nothing"})
                self.store.plan_put(fresh)
                closed.append((fresh, case))
            return closed
        except StoreError:
            return []

    def _keep_asked(self, plan_id: str) -> None:
        """Marks an open request of the investigation that was made before the marker as asked under the rules of asking (ASKED_UNDER), when nobody has answered it: it meets them today, and a later judgment
        of its finding must not say that Meternaut's rules changed. Read again first; sealed again, with its code (_resealed)."""
        try:
            fresh = self.store.plan_get(plan_id)  # read again: a person may have answered it since the list was read
            if fresh is not None and fresh.state == "open" and not self.store.decisions_of_plan(plan_id):
                self.store.plan_put(_resealed(fresh, {ASKED_UNDER: ASKING_RULES}))
        except StoreError:
            pass

    def take_back_gone(self, plan_ids: Collection[str]) -> list[PlanRecord]:
        """Takes back, as expired and ending now with the reason `gone`, the open requests whose resource is not in Azure any more (cases/escalation.py existence says which): there is nothing left
        to decide, and nothing else ends a request now that no clock does. It is read again first, and a request that a person answered since stays. Returns the plans that it took back."""
        closed = []
        try:
            for plan_id in plan_ids:
                fresh = self.store.plan_get(plan_id)
                if fresh is None or fresh.state != "open":
                    continue
                fresh = _plan_with(fresh, state="expired", expires_at=stamp(self.clock()), preconditions={**(fresh.preconditions or {}), "takenBack": "gone"})
                self.store.plan_put(fresh)
                self._set_case(fresh.case_id, "expired")
                closed.append(fresh)
        except StoreError:
            pass
        return closed

    def keep_cost(self, costs: Mapping[str, tuple[float, float, str]]) -> None:
        """Keeps in each open request of advice that is named here, and has none yet, what a month cost by the cheapest of the whole weeks before the Watch first looked at it (`COST_AT_ASK`), how far apart
        those weeks were (`COST_SPREAD`) and a digest of the resources that this is the cost of (`COST_OF`): the cost that the bill is held against when it may show that the request was acted on
        (cases/verify.py). The cost that a case records moves with every Watch that still finds it, so it is kept apart, once. It is read again first, and written only while the request is open. A request
        that is sealed is sealed again, as when its people change (keep_approvers), and advice keeps its code: it changes nothing in Azure, and a card or a letter that was sent before keeps working."""
        try:
            for plan_id, (usd, spread, subject) in costs.items():
                fresh = self.store.plan_get(plan_id)
                if fresh is None or fresh.state != "open" or COST_SPREAD in (fresh.preconditions or {}):
                    continue
                self.store.plan_put(_resealed(fresh, {COST_AT_ASK: round(usd, 2), COST_SPREAD: round(spread, 2), COST_OF: subject}))
        except StoreError:
            pass

    def keep_followed(self, changes: Mapping[str, Mapping[str, str]]) -> list[tuple[str, PlanRecord]]:
        """Keeps in each request of advice that a person answered "worth acting on" what Meternaut saw of the resource since (`FOLLOWED`: cases/follow.py says what and when), sealed again with its code
        (_resealed): advice changes nothing in Azure, and a card or a letter that was sent before keeps working. It is read again first, and written only while the request is still that answered advice,
        and it never touches the case or the answer. Returns, for each plan that it wrote, the state that it kept before ("" for none) and the plan as it is now, for the notes of the Watch."""
        written: list[tuple[str, PlanRecord]] = []
        try:
            for plan_id, seen in changes.items():
                fresh = self.store.plan_get(plan_id)
                if fresh is None or fresh.family != ADVISE or fresh.state != "consumed":
                    continue
                before = (fresh.preconditions or {}).get(FOLLOWED)
                kept = _resealed(fresh, {FOLLOWED: dict(seen)})
                self.store.plan_put(kept)
                written.append((before.get("state", "") if isinstance(before, dict) else "", kept))
        except StoreError:
            pass
        return written

    def take_back_verified(self, seen: Mapping[str, float]) -> list[PlanRecord]:
        """Takes back, as expired and ending now with the reason `verified`, the open requests of advice whose cost has gone down as they suggested (cases/verify.py says which, with what a month cost by
        the dearer of the two newest weeks, which the plan keeps as `COST_SEEN` for the page of the request): nothing is left to ask, and nothing else ends such a request now that no clock does. The
        case goes to `expired`, as for any request that Meternaut took back: its status `verified` is for a change that was made and confirmed, and a finding with that status is added up as one. It is
        read again first, and a request that a person answered since, in any way, stays theirs. Meternaut changed nothing: the cost is lower, and why is not known. Returns the plans that it took back."""
        closed = []
        try:
            for plan_id, after in seen.items():
                fresh = self.store.plan_get(plan_id)
                if fresh is None or fresh.state != "open" or self.store.decisions_of_plan(plan_id):
                    continue
                fresh = _plan_with(fresh, state="expired", expires_at=stamp(self.clock()), preconditions={**(fresh.preconditions or {}), "takenBack": "verified", COST_SEEN: round(after, 2)})
                self.store.plan_put(fresh)
                self._set_case(fresh.case_id, "expired")
                closed.append(fresh)
        except StoreError:
            pass
        return closed

    def _guard(self, case: CaseRecord) -> str:
        """The reason (a key of brief.HOLD_WORDS) that a guard holds a finding back now, or "" when none does: a rule of brief.held_reason, or a finding that cannot say what to look at."""
        return self.held_why(case) or ("nothing" if brief.says_nothing(case) else "")

    def settle(self, approvers: tuple[str, ...]) -> list[tuple[PlanRecord, CaseRecord | None]]:
        """Keeps the request of each finding that a guard holds back (state HELD, brief.held_of): a person sees the finding with its figure, why no request was made, what the guard needs and who may
        know, and may ask, say that it is not theirs, put it off or say that it is not worth it. It asks for no approval and changes nothing in Azure. A held request is made for a finding that waits
        with no request (status needs_human or proposed, and no request open for it, nobody has answered it lately, nobody marked it do-not-touch, and the rules of asking do not hold it back,
        approvals.why_not_ask): when a guard holds it back (brief.held_reason, nothing to say), or when its request was taken back because the rules changed. At most HELD_NEW are made at a time, and none
        when nobody can answer.

        A held request is closed when its finding is not one that waits any more (a person answered it, it was dropped, or a request or a change was made), when a request is open for the resource, when a
        person marked the resource do-not-touch (`left-alone`), or when the finding was judged again, no guard holds it back now and nobody is to be asked (why_not_ask holds it back, or a person answered it
        lately). When the finding was judged again and no guard holds it back, but no request exists for it (the places for requests are full), the request stays, with the reason `waiting`, until a real
        request exists: the finding is then asked about as any other, by the normal path, and the held one ends. A guard that ends by itself (an automation that stopped changing the resource) does not
        close it: only a judgment does, with the facts of that day. A reason that changed is kept, and so is the figure of the case. Returns the requests that it closed, each with its case; it makes no
        History line (cases/upkeep.py does, and counts none of them as held back).

        An automation that manages the resource is no guard (brief.automation_note is a warning on a request of advice). The held requests that were made for it before (the reason `automation`), and the
        ones that wait for a place (`waiting`), become ordinary open requests, in place: the same request and case, the held mark gone, the warning kept (`automated`) and the start of the wait the time
        that it was made (`waiting_since`), so that the ladder of cases/escalation.py counts from there. In the order of the pages (the largest figure first, then the finding that has waited longest), at
        most PROMOTE_NEW in one Watch: the others stay exactly as they were, with their reason and their words, and the next Watch goes on. None becomes an open request while the places for requests are
        full (places_full): it then waits for a place, held with the reason `waiting`, and the dearest of what waits takes a place when an answer, or a request that Meternaut took back, frees one. A finding
        that places_full holds back is shown as such a held request. Every held request that is kept stays linked to its case, whatever a judgment wrote. `promoted` lists them. A finding that nobody is to
        be asked about (why_not_ask holds it back, or a person answered it lately) is closed as released."""
        self.promoted = []
        try:
            now = self.clock()
            open_plans = self.store.plans_open()
            silenced = {key.lower() for key in self.store.do_not_touch()}
            quiet = now - dt.timedelta(days=ADVICE_QUIET_DAYS)
            answered = [p for p in self.store.plans_recent(HELD_ANSWERS) if p.family == ADVISE and p.state in ("declined", "consumed", "withdrawn") and parse(p.created_at) >= quiet]
            held: dict[str, PlanRecord] = {}
            for plan in self.store.plans_held():  # newest first
                if plan.case_id in held:
                    self._release(plan, now, "released")  # a second request for one case (two Watches at once made it): the newest stays
                else:
                    held[plan.case_id] = plan
            released: list[tuple[PlanRecord, CaseRecord | None]] = []
            managed: list[tuple[PlanRecord, CaseRecord]] = []
            for case_id, plan in held.items():
                case = self.store.case_get(case_id)
                how = ""  # why the request ends, when it does
                if case is None or case.status not in HELD_STATUSES or any(about_the_same(open_plan, case) for open_plan in open_plans):
                    how = "released"
                elif case.resource_id.lower() in silenced:
                    how = "left-alone"
                elif self.held_why(case) == "own":
                    how = "released"  # a part of Meternaut itself is shown to nobody, not even as a finding that a guard holds back
                else:
                    why = self._guard(case)
                    if not why and _was_managed(plan):
                        if why_not_ask(case) is not None or any(about_the_same(p, case) for p in answered):
                            how = "released"  # nobody is to be asked: why_not_ask holds it back, or a person answered it lately
                        else:
                            self._link(case, plan.plan_id)  # a judgment writes the case again with no link to a request: it keeps this one, whether it is made an open request now or later
                            managed.append((plan, case))
                            continue
                    elif not why and (case.updated_at > plan.created_at or brief.held_of(plan) == "unchecked"):
                        # Judged again (or, for a finding that was held for want of who changed the resource, looked up since: the Watch does that without judging, cases/run.py _finish_lookups), and nothing
                        # holds it back now: the normal path asks about it, and the request ends when there is a real one. Until then it stays shown (the places for requests may be full),
                        # unless nobody is to be asked: why_not_ask holds it back, or a person answered it lately.
                        why = "" if why_not_ask(case) is not None or any(about_the_same(p, case) for p in answered) else "waiting"
                        how = "" if why else "released"
                    if not how:
                        self._refresh(plan.plan_id, case, why)
                        self._link(case, plan.plan_id)
                if how:
                    fresh = self._release(plan, now, how)
                    if fresh is not None:
                        released.append((fresh, case))
            for plan, case in sorted(managed, key=lambda item: (-_figure(item[1]), item[1].first_seen_at or item[0].created_at, item[0].plan_id)) if approvers else ():  # the order of the pages: the largest figure first, then the finding that has waited longest
                flag = brief.is_flag(case)  # a flag has an allowance of its own: a Watch that promotes five of the others promotes one flag too
                if places_full(case, open_plans):
                    self._refresh(plan.plan_id, case, "waiting")  # it waits for a place, and says so
                elif sum(1 for _, other in self.promoted if brief.is_flag(other) == flag) >= (FLAG_PROMOTE_NEW if flag else PROMOTE_NEW):
                    self._refresh(plan.plan_id, case, "")  # it waits for the next Watch and nothing else: its reason and its words stay as they were
                else:
                    opened = self._promote(plan, case, approvers, now)
                    if opened is not None:
                        open_plans = [*open_plans, opened]
                        self.promoted.append((opened, case))
            if not approvers:
                return released
            made = 0
            for status in HELD_STATUSES:
                for case in self.store.cases_recent(HELD_CASES, status):
                    if made >= HELD_NEW:
                        return released
                    if (case.case_id in held or case.resource_id.lower() in silenced or any(about_the_same(p, case) for p in (*open_plans, *answered, *held.values()))
                            or why_not_ask(case) is not None):
                        continue
                    why = self._guard(case)
                    if why == "own":
                        continue  # a part of Meternaut itself: nobody is shown it, not even as a finding that a guard holds back
                    if not why and case.plan_id:
                        before = self.store.plan_get(case.plan_id)
                        why = "rules" if brief.taken_back(before) == "rules" else ""
                    if not why and places_full(case, open_plans):
                        why = "waiting"  # nothing holds it back, but the places are full and it is worth no more than the least of the requests that are open: it is shown, and asked about when a place is free
                    if not why:
                        continue
                    plan = build_advice(case, approvers, now, self.settings, held=why)
                    self.store.plan_put(plan)
                    self.store.case_update(case.case_id, lambda kept, plan_id=plan.plan_id: _with(kept, plan_id=plan_id))
                    held[case.case_id] = plan
                    made += 1
            return released
        except StoreError:
            return []

    def _release(self, plan: PlanRecord, now: dt.datetime, how: str) -> PlanRecord | None:
        """Closes a held request, as expired and ending now, with the reason that it ends (`how`: released, when nothing holds the finding back any more or it does not wait any more, or left-alone, when
        a person marked the resource do-not-touch). It is read again first: a person may have answered it since the list was read, and an answer is never taken back. Returns the plan that it closed, or None."""
        fresh = self.store.plan_get(plan.plan_id)
        if fresh is None or fresh.state != HELD:
            return None
        fresh = _plan_with(fresh, state="expired", expires_at=stamp(now), preconditions={**(fresh.preconditions or {}), "takenBack": how})
        self.store.plan_put(fresh)
        return fresh

    def _promote(self, plan: PlanRecord, case: CaseRecord, approvers: tuple[str, ...], now: dt.datetime) -> PlanRecord | None:
        """Turns a held request that nothing holds back any more (the reason `automation`, which holds nothing now, or `waiting` for a place) into an ordinary open request of advice, in place: the plan of
        a request that is made now for the case (the figure, the words and the warning of today, the people of the list), with the id of the held one, its code, its time and the start of its wait. It is
        read again first: an answer that came in since is never undone. Returns the open request, or None when the request is not held any more."""
        fresh = self.store.plan_get(plan.plan_id)
        if fresh is None or fresh.state != HELD:
            return None
        made = build_advice(case, approvers, now, self.settings, new_id=lambda: fresh.plan_id)
        sealed = plan_digest.sealed(replace(made, created_at=fresh.created_at, waiting_since=fresh.waiting_since or fresh.created_at, waited_usd=fresh.waited_usd))
        opened = replace(sealed, code=fresh.code)  # advice changes nothing in Azure, so its code stays, as when its people change (keep_approvers): a page that was open keeps working
        self.store.plan_put(opened)
        self._link(case, opened.plan_id)
        return opened

    def _link(self, case: CaseRecord, plan_id: str) -> None:
        """Links a case to its request when it is not linked to it: every judgment of the investigation writes the case again with no link, and the page of the finding finds its request through the link."""
        if case.plan_id != plan_id:
            self.store.case_update(case.case_id, lambda kept: _with(kept, plan_id=plan_id))

    def _refresh(self, plan_id: str, case: CaseRecord, why: str) -> None:
        """Gives a held request that is still held what the case says now: the reason when it changed, and the figure (the page and the letter read the figure of the request, which the Watch
        judged earlier). It is read again first, and written only while it is still held: an answer that came in since is not undone."""
        fresh = self.store.plan_get(plan_id)
        if fresh is None or fresh.state != HELD:
            return
        saving = _saving(case)
        changes: dict = {name: value for name, value in (("saving_usd_month", saving), ("waiting_costs_usd_day", round(saving / 30, 2) if saving else None)) if getattr(fresh, name) != value}
        kept = {**(fresh.preconditions or {}), **({HELD: why} if why else {})}
        if kept != (fresh.preconditions or {}):
            changes["preconditions"] = kept
        if changes:
            self.store.plan_put(_plan_with(fresh, **changes))

    def create(self, case: CaseRecord, lead: Lead, approvers: tuple[str, ...]) -> PlanRecord | None:
        """The plan for a case, or None when no plan can be made (why_not says why). The case moves to awaiting_ok.

        The model's recommendation only chooses among the families that match the resource (cases/families). Each of them that passes the gates reads what its plan needs from Azure with
        the reader (when it needs to) and writes the plan itself, in code; the first that has a plan wins. A family that cannot read, or finds the resource not as a plan needs it, makes none,
        and the finding gets the advise plan instead."""
        plan, self.cannot = self._create(case, lead, approvers)
        return plan

    def _create(self, case: CaseRecord, lead: Lead, approvers: tuple[str, ...]) -> tuple[PlanRecord | None, str]:
        """`create`, and when the family that works on real resources could not make a plan, the key of proposals.CANNOT that says why (the advise plan keeps it)."""
        plan, cannot = self._make(case, lead, approvers)
        if plan is not None:
            self.store.plan_put(plan)
            self.store.case_put(_with(case, status="awaiting_ok", plan_id=plan.plan_id, updated_at=stamp(self.clock())))
        return plan, cannot

    def _asks(self, case: CaseRecord, open_plans: Sequence[PlanRecord], now: dt.datetime) -> bool:
        """The rules of asking that every request about a finding passes, an advise plan and the plan of a change alike, in one place so that a change is never asked on less: the finding gives a person
        something to decide with (why_not_ask), can say what to look at (says_nothing), is held back by no guard (held_why), has a place free (places_full), and nobody answered a request about what it is
        about within the quiet days (an advise plan, or a change of the family that works on real resources: a declined change is not asked again at the next judgment). The quiet days count from the
        answer, and from the day that the request was made when no answer is on record: a request that waited forty days and was then declined is quiet for thirty days more."""
        if why_not_ask(case) is not None or brief.says_nothing(case) or self.held_why(case) or places_full(case, open_plans):
            return False
        quiet = now - dt.timedelta(days=ADVICE_QUIET_DAYS)
        return not any(about_the_same(plan, case) and plan.family in (ADVISE, SETTING, UNUSED) and plan.state in ("declined", "consumed", "withdrawn") and self._answered_at(plan) >= quiet
                       for plan in self.store.plans_recent(200))

    def _answered_at(self, plan: PlanRecord) -> dt.datetime:
        """When the quiet days of a request that a person answered begin: the time of the latest answer, and never before the day that the request was made."""
        return max([parse(plan.created_at), *(parse(decision.at) for decision in self.store.decisions_of_plan(plan.plan_id) if decision.at)])

    def _asked(self, case: CaseRecord) -> bool:
        try:
            return self._asks(case, self.store.plans_open(), self.clock())
        except StoreError:
            return False

    def _reason(self, case: CaseRecord, approvers: tuple[str, ...]) -> str:
        """The key of proposals.CANNOT for a finding that carries settings and gets no plan of a change although no family named a reason, so that the request that asks instead always says why: nobody
        who may approve is known, the AIs did not settle it, the recommendation is not a change, the resource is in a group of Meternaut's own, or it could not be read."""
        if not proposals.settings(case.facts):
            return ""
        return ("approvers" if not approvers else "unsettled" if case.status != "proposed" else "unsupported" if case.recommendation != "change"
                else "outside" if own_group(case, self.settings) else "unreadable")

    def _make(self, case: CaseRecord, lead: Lead, approvers: tuple[str, ...], replacing: str = "", asked: bool = False) -> tuple[PlanRecord | None, str]:
        """The plan of a change for the case, not stored, or None and the reason of the family that works on real resources (a key of proposals.CANNOT, or empty). `replacing` is the open plan that the
        new one takes the place of. The family that works on real resources is asked about only a finding that the rules of asking let through (_asks), unless `asked`: the request of a change that is open
        was asked already, and the rules of asking decide whether a request is made, not whether the one that exists still holds (the family reads the resource and says)."""
        if not approvers:
            return None, ""
        rule = self.store.rule_get()  # a store that cannot be read makes no plan now: the Watch tries again at its next run
        cannot = ""
        for family in registry.candidates(lead.detector, lead.resource_type, case.recommendation):
            if why_not(case, lead, self.settings, self.store, family, replacing) is not None or (family.real and not asked and not self._asked(case)):
                continue
            try:
                facts = self._facts(family, lead)
                if facts is None:
                    continue
                return build_plan(case, lead, approvers, self.clock(), self.settings, family=family, facts=facts, rule=rule), ""
            except Cannot as error:
                cannot = cannot or error.key
            except ValueError:
                continue
        return None, cannot

    def _facts(self, family: Family, lead: Lead) -> dict | None:
        """What the family reads to write its plan, or None when it cannot: there is no reader here, or Azure shows the resource as no plan of the family can use. The family that works on real resources
        locates the resource itself, and says why it cannot (Cannot)."""
        if not family.needs_reads(lead):
            return {}
        if self.reader is None:
            return None
        env = Env(self.reader, self.settings.gates, self.store.do_not_touch, self.clock)
        try:
            return family.facts(env, lead, None if family.real else family.locate(lead.resource_id, self.settings.gates))
        except Cannot:
            raise
        except (Stop, Unreadable):
            return None

    def _closed(self, case: CaseRecord, lead: Lead, plan: PlanRecord | None = None) -> str:
        """The key of proposals.CANNOT of a gate that is closed for the change of a finding, from the checks that need no read (ChangeSetting.closed, DeleteUnusedResource.closed: the count gate, the owner's
        line and list of real groups, the do-not-touch note) and, when `plan` is given, the count gate on the plan's own target (own), or "". Nothing here reads Azure, so it holds with no reader, with Azure
        unreadable and with another request open for the resource: a closed gate takes an open request back whatever else stops a plan short of the family (`_make` can return nothing before the family judges)."""
        family = registry.get(UNUSED if plan is not None and plan.family == UNUSED else SETTING)
        try:
            family.closed(Env(self.reader, self.settings.gates, self.store.do_not_touch, self.clock), lead)
        except Cannot as error:
            return error.key
        except (Stop, Unreadable):
            return ""
        return family.own(plan) if plan is not None else ""

    def upgrade(self, approvers: tuple[str, ...]) -> list[tuple[PlanRecord, PlanRecord | None, CaseRecord]]:
        """Makes the open requests of findings that propose a change what Meternaut can make of them now, and takes back the ones that are not (no clock closes anything: AGENTS.md rule 38). A request
        that asks whether the change is worth it, for a case that proposes settings or asks to delete a kind of resource that a family deletes in a real group, is taken back, with the reason `upgraded`,
        when the plan of a change can be made for it now (the owner's line was switched on, the group was listed, the resource changed), and the plan of the change takes its place, with the start of the
        wait of the request that it replaces (_carry). An open plan of a family that works on real resources whose case no longer holds, because the resource or the finding is not as the plan says, is
        taken back (`changed`, or `left-alone` when a person marked the resource do-not-touch), and the plan that can be made now takes its place, or else the advise plan, made as any other (advise: the
        rules of asking hold it back when they hold it back, and then nothing takes its place). A reading of Azure that fails, or a resource that is being changed right now, takes nothing back, and neither does a
        later judgment that has no price, or that a guard or a full place holds back: nothing says that the change does not hold, and a request is taken back only for a reason that is true. A gate that is closed
        (the count gate, the owner's line or list of real groups, a do-not-touch note) is checked first, with no read, and takes the request back whatever else stops a new plan (another request open for the
        resource, no reader). A request that asks only keeps the reason why Meternaut cannot make the
        change, brought up to date. A request that a person answered is never touched. A request that only asks, about a private endpoint that the check of what depends on it found to point at a service that
        is gone (brief.service_gone: no connection is approved or pending), becomes the request of the delete in the same way, whether the AIs settled the finding or not: code settled what the second AI
        doubted, and the page shows both. A request that a person's answer led to (reoffer) is kept or taken back in the same way, and when no request takes its place its case is what the AIs left it
        (`needs_human`: the second AI did not agree), never `proposed`. Returns (the plan that was taken back, the plan that took its place or None, its case) for each."""
        done: list[tuple[PlanRecord, PlanRecord | None, CaseRecord]] = []
        try:
            for plan in [p for p in self.store.plans_open() if p.state == "open" and p.family in (ADVISE, SETTING, UNUSED)]:
                case = self.store.case_get(plan.case_id)
                gone = case is not None and plan.family == ADVISE and brief.service_gone(case.facts, self.clock())  # the check found that the service that a private endpoint pointed at is gone, and nothing is connected
                if case is None or case.status not in ("proposed", "awaiting_ok", *(("needs_human",) if gone else ())) or not approvers:
                    continue  # a finding that the AIs did not settle is for a person to decide first, unless code settled what the second AI doubted: the endpoint cannot be reached, and a service that is gone does not come back by waiting for it
                numbers = case.recommendation == "change" and plan.family != UNUSED and bool(proposals.settings(case.facts))  # a finding that proposes a number to lower
                removal = ((case.recommendation == "delete" or plan.family == UNUSED or gone) and plan.family != SETTING and not proposals.settings(case.facts)
                           and any(f.real and f.deletes for f in registry.candidates(case.detector, case.resource_type, "delete")))  # or asks to delete a kind of resource that a family deletes in a real group (a delete that a person asked for after "worth acting on" is one: Approvals.reoffer)
                if not (numbers or removal):
                    continue
                real = plan.family in (SETTING, UNUSED)  # the plan of a change of a real resource: asked once, and kept or taken back by what Azure shows
                view = _with(case, status="proposed", **({"recommendation": "delete"} if plan.family == UNUSED or gone else {}))  # the case of an open request of a change waits for an OK, and the rules of making a plan ask for a proposal
                lead = _lead_of(case)
                closed = self._closed(view, lead, plan) if real else ""  # a closed gate needs no read, and takes the request back whatever `_make` finds
                made, cannot = (None, closed) if closed else self._make(view, lead, approvers, replacing=plan.plan_id, asked=real)
                if real and (cannot in ("unreadable", "busy", "impact") or made is not None and made.target == plan.target or made is None and not cannot and not self._own_group(view)):
                    continue  # it still holds, Azure could not be read or is changing the resource, the digest of what depends on it is being renewed (the Watch reads it again), or nothing says that it does not hold (no price now, a guard, a place): nothing is taken back for that
                if plan.family == ADVISE and made is None:
                    if cannot and (plan.preconditions or {}).get(proposals.CANNOT_KEY, "") != cannot and not self.store.decisions_of_plan(plan.plan_id):
                        self._keep_reason(plan.plan_id, cannot)
                    continue
                fresh = self.store.plan_get(plan.plan_id)  # read again: a person may have answered it since the list was read
                if fresh is None or fresh.state != "open" or self.store.decisions_of_plan(plan.plan_id):
                    continue
                why = "upgraded" if made is not None and plan.family == ADVISE else "left-alone" if cannot == "do-not-touch" else "changed"
                taken = _plan_with(fresh, state="expired", expires_at=stamp(self.clock()), preconditions={**(fresh.preconditions or {}), "takenBack": why})
                self.store.plan_put(taken)
                if made is not None and (not real or self._asked(view)):  # the change that was asked for does not hold as asked: a new one takes its place only when the rules of asking let it through
                    new: PlanRecord | None = made
                    self.store.plan_put(made)
                    self.store.case_put(_with(case, status="awaiting_ok", plan_id=made.plan_id, updated_at=stamp(self.clock())))
                else:
                    settled = _with(view, status="needs_human") if brief.not_agreed(case) else view  # a request that a person's answer led to is about a finding that the AIs did not settle: a new advice, and the case, say so
                    new = self.advise(settled, approvers, cannot or self._reason(settled, approvers))  # the old request is closed: the rules of asking decide whether another is made
                    if new is None and case.status == "awaiting_ok":
                        self.store.case_put(_with(case, status=settled.status, updated_at=stamp(self.clock())))
                if new is not None:
                    self._carry(taken, new)
                done.append((taken, new, case))
        except StoreError:
            pass
        return done

    def reoffer(self, approvers: tuple[str, ...]) -> list[tuple[PlanRecord, PlanRecord, CaseRecord]]:
        """Asks for the change that a person already called worth making. A request of advice that a person answered "worth acting on" (state `consumed`, its case `acknowledged`) is their word that the
        finding is worth acting on, and the button said "show me what to do": the next question is the exact change. A request to approve it is made, new, with a start of its own, for a finding that asked
        to delete a kind of resource that a family deletes in a real group, or to look closer at one (a finding of a kind that others share is held to that, and so is one that the second AI doubted: the
        person's word is the human's answer to the doubt), and for a finding that asked to change a resource and carries a number to lower that code checked (`LOWER`), whatever the second AI said of
        it. For a number the answer is about the number that the advice asked about (`_still_about`): a finding that was judged again since keeps the answer only while it proposes the same. The request
        is made when the family of that change can make the plan now: the owner's line is on, the group is listed, the resource is there as the finding says (a delete: nothing uses it by what its reader
        finds in Azure), no lock, no do-not-touch note, and, for a number, the measurements that the finding cites not above what they were. The case keeps what the AI recommended and what the
        second AI said, and the request says both: the status `proposed`, which only a second AI that agreed gives (decide.py), is given to nothing here (the plan is made for a view of the case, and the case
        goes to `awaiting_ok`), and no page says "agreed" of a finding that the second AI did not agree on (brief._agreed). It is made once: the advice keeps `REOFFERED` with the id of the new request,
        and a pattern that found the finding counts the request (playbook.request_made). Nothing is made while a gate is closed, Azure cannot be read, the resource is in use or another request is open for
        it, and nothing is kept, so the next Watch tries again. It never touches the answer. The rules of asking do not hold it back (the person asked already), the advice has to be of the last
        FOLLOW_DAYS days, and at most REOFFER_MAX are made in a Watch. Returns (the advice, the new request, its case) for each."""
        done: list[tuple[PlanRecord, PlanRecord, CaseRecord]] = []
        if not approvers:
            return done
        try:
            oldest = self.clock() - dt.timedelta(days=FOLLOW_DAYS)
            for advice in self.store.plans_recent(REOFFER_LOOK):
                if len(done) >= REOFFER_MAX:
                    break
                if advice.family != ADVISE or advice.state != "consumed" or REOFFERED in (advice.preconditions or {}):
                    continue
                case = self.store.case_get(advice.case_id)
                if case is None:
                    continue
                lowering = case.recommendation == LOWER and bool(proposals.settings(case.facts))  # a number to lower: the request of that change
                if lowering:
                    if not _still_about(advice, case):
                        continue
                elif case.status != "acknowledged" or case.plan_id != advice.plan_id or case.recommendation not in REOFFER_RECOMMENDATIONS or proposals.settings(case.facts):
                    continue
                answered = answered_at(self.store.decisions_of_plan(advice.plan_id))
                if answered is None or answered < oldest:
                    continue
                if not lowering and not any(f.real and f.deletes for f in registry.candidates(case.detector, case.resource_type, "delete")):
                    continue
                view = _with(case, status="proposed") if lowering else _with(case, status="proposed", recommendation="delete")  # the plan is made as for a finding that asks for that change
                made, _ = self._make(view, _lead_of(case), approvers, asked=True)
                fresh = self.store.plan_get(advice.plan_id)  # read again: nothing else keeps this answer
                if made is None or fresh is None or fresh.state != "consumed" or REOFFERED in (fresh.preconditions or {}):
                    continue
                self.store.plan_put(made)
                self.store.case_put(_with(case, status="awaiting_ok", plan_id=made.plan_id, updated_at=stamp(self.clock())))
                self.store.plan_put(_resealed(fresh, {REOFFERED: made.plan_id}))
                done.append((fresh, made, case))
                named = playbook.pattern_of(case.learned)  # found by a pattern that the app kept: this is a second request that it led to, counted as the first was (cases/investigate.py)
                counted = self.store.pattern_get(named) if named else None
                if counted is not None:
                    self.store.pattern_put(playbook.request_made(counted))
        except StoreError:
            pass
        return done

    def _keep_reason(self, plan_id: str, cannot: str) -> None:
        """Brings the reason why Meternaut cannot make the change up to date in an open request that only asks, sealed again with its code (a card or a letter that was sent keeps working)."""
        fresh = self.store.plan_get(plan_id)
        if fresh is not None and fresh.state == "open":
            self.store.plan_put(_resealed(fresh, {proposals.CANNOT_KEY: cannot}))

    def asked_saving(self, case: CaseRecord | None) -> float | None:
        """The saving that the open request of a case states, or None, whether it asks about the finding or is the change itself. A case that is judged again with no price keeps what its open request was asked with (cases/investigate.py): the figure and the
        price that it rests on, with its level and basis, so that the page of the request does not say that nothing was measured or that Azure Advisor gave it, and hold_back_empty does not take it back."""
        try:
            return next((s for p in self.store.plans_open() if case and p.case_id == case.case_id and p.family in (ADVISE, SETTING, UNUSED) and (s := p.saving_usd_month or 0) > 0), None)
        except StoreError:
            return None

    def has_request(self, case: CaseRecord) -> bool:
        """Whether a request is open for what the case is about. A finding that the rules of asking would not ask about today, and that has one (it was asked under them, or before them and is taken back
        at the Watch), is no case that nobody is asked about: the end note of the investigation does not count it."""
        try:
            return any(plan.state == "open" and about_the_same(plan, case) for plan in self.store.plans_open())
        except StoreError:
            return False

    def advise(self, case: CaseRecord, approvers: tuple[str, ...], cannot: str = "") -> PlanRecord | None:
        """The advise plan for a finding that a person has to look at and that Meternaut may not change: it makes no change in Azure, and the person's answer is recorded.

        None when the case is not a finding for a person (its status is not proposed or needs_human), when nobody can answer, when a person marked the resource do-not-touch,
        when a plan for the resource is open already (the case is linked to it when it is the case's own), or when a person answered an advise plan for the resource lately.
        None also when the finding is not worth a request (why_not_ask), when it cannot say what to look at (brief.says_nothing: NOTHING_TO_SAY, which the caller says in the History and counts),
        or when it needs a person only because the AIs did not settle it and the places are full (places_full: ADVICE_OPEN_MAX requests wait already and the finding is worth no more than the least of
        them, or ADVICE_OPEN_HARD wait): the case is then an open question, and nothing is made for it until a place is free.
        The status of the case is left as it is while the plan is open: it still says what the AIs came to."""
        if case.status not in ADVICE_STATUSES or not approvers:
            return None
        try:
            if case.resource_id.lower() in self.store.do_not_touch():
                return None
            open_plans = self.store.plans_open()
            for plan in open_plans:
                if about_the_same(plan, case):
                    if plan.state == "open" and plan.case_id == case.case_id and case.plan_id != plan.plan_id:
                        self.store.case_put(_with(case, plan_id=plan.plan_id))
                    return None
            if not self._asks(case, open_plans, now := self.clock()):
                return None
            plan = build_advice(case, approvers, now, self.settings, cannot=cannot)
            self.store.plan_put(plan)
            self.store.case_put(_with(case, plan_id=plan.plan_id, updated_at=stamp(now)))
            return plan
        except StoreError:
            return None

    def plan_for(self, case: CaseRecord, lead: Lead, approvers: tuple[str, ...]) -> PlanRecord | None:
        """The plan for a case that a person has to look at: the plan of a change when Meternaut may make one for it, else the advise plan, with the reason why not when the finding proposes a change
        that Meternaut cannot make (proposals.CANNOT)."""
        self.cannot = ""  # why the last `create` made no plan of a change (a key of proposals.CANNOT), for the advise plan that follows it
        if case.status == "proposed":
            plan = self.create(case, lead, approvers)
            if plan is not None:
                return plan
        return self.advise(case, approvers, self.cannot or self._reason(case, approvers))


def places_full(case: CaseRecord, open_plans: Sequence[PlanRecord]) -> bool:
    """Whether no place is free for a request about this finding. ADVICE_OPEN_HARD requests wait already for findings that the AIs did not settle: no finding is asked about then, whatever it is worth.
    Or ADVICE_OPEN_MAX wait already, and this finding is worth no more than the least of them (its stated saving; a finding with none is worth nothing, so a finding that nobody priced never takes the place
    of one that somebody did). Nothing that is open is displaced or closed by it. Azure Advisor's own recommendations are neither held by the cap nor counted by it: they are claims with a figure, and the
    cap is for the findings that the AIs did not settle. A flag (brief.is_flag) has places of its own, counted apart from those: FLAG_OPEN_HARD flags wait already, or FLAG_OPEN_MAX wait and the flag costs
    no more than the least of them (its stake, what it cost in 30 days when its request was made)."""
    if case.status != "needs_human" or case.detector == ADVISOR:
        return False
    waiting = [plan for plan in open_plans if plan.family == ADVISE and plan.state == "open" and (plan.preconditions or {}).get("caseStatus") == "needs_human"
               and (plan.preconditions or {}).get("source") != ADVISOR]
    stakes = [stake for plan in waiting if (stake := _stake_of(plan)) is not None]
    if brief.is_flag(case):
        return len(stakes) >= FLAG_OPEN_HARD or (len(stakes) >= FLAG_OPEN_MAX and _figure(case) <= min(stakes))
    worth = [plan.saving_usd_month or 0.0 for plan in waiting if _stake_of(plan) is None]
    return len(worth) >= ADVICE_OPEN_HARD or (len(worth) >= ADVICE_OPEN_MAX and (_saving(case) or 0.0) <= min(worth))


def _stake_of(plan: PlanRecord) -> float | None:
    """What the finding of a flag cost in 30 days when its request was made (STAKE), or None for a request that is no flag."""
    found = (plan.preconditions or {}).get(STAKE) if isinstance(plan.preconditions, dict) else None
    return float(found) if isinstance(found, (int, float)) and not isinstance(found, bool) else None


_saving = stated_saving  # the saving of a finding as its request states it: the case's own figure, else Azure Advisor's (cases/brief.py)


def _figure(case: CaseRecord) -> float:
    """What is at stake in a finding, for the order of a list: its saving, else what it costs in 30 days."""
    return _saving(case) or case.cost_usd_30d or 0.0


def _proposed(case: CaseRecord) -> list[dict]:
    """The settings that a finding proposes, as the advice about it keeps them (PROPOSES), or none."""
    return [{"path": s.path, "from": s.now, "to": s.to} for s in proposals.settings(case.facts)]


def _still_about(advice: PlanRecord, case: CaseRecord) -> bool:
    """Whether a person's answer "worth acting on" is still about the number that the finding proposes. The advice keeps the settings that it asked about (PROPOSES): a finding that proposes
    others now (it was judged again) is another question, which the rules of asking put to a person after the quiet days. The case is as the answer left it (`acknowledged`, linked to the
    advice), or was judged again since (a doubt again, or an agreement) and proposes the same: only advice that kept its settings can say that. Advice made before has none, and the case must be as it was."""
    asked = (advice.preconditions or {}).get(PROPOSES)
    if asked is not None and asked != _proposed(case):
        return False
    return case.status == "acknowledged" and case.plan_id == advice.plan_id or asked is not None and case.status in ("needs_human", "proposed")


def _was_managed(plan: PlanRecord) -> bool:
    """Whether a held request is one that Meternaut turns into an ordinary request as soon as it can: its reason is `automation` (which holds nothing now) or `waiting` (nothing holds it back, and it
    waits for a place: a place that frees up, or a finding that is worth more than the least of the open requests, is all that it needs)."""
    return brief.held_of(plan) in ("automation", "waiting")


def _answered(plan: PlanRecord, now: dt.datetime) -> dict:
    """What a held request keeps of an answer that closes it (declined, or "not mine"): the time of the answer in `created_at`, so that the quiet days of the finding count from the answer, as they do
    for a request that is answered within the days that it is open, and not from the day that the held request was made (it can be weeks old)."""
    return {"created_at": stamp(now)} if plan.state == HELD else {}


def _words(state: str) -> str:
    return {"consumed": "closed: it ran", "declined": "declined", "withdrawn": "withdrawn", "approved": "approved: its change is being made",
            "failed": "closed: the change failed", "expired": "taken back by Meternaut"}.get(state, state)


def _refused_stepup(kind: str, message: str, plan: PlanRecord | None = None) -> tuple[None, None, DecideResult]:
    return None, None, DecideResult(False, kind, message, plan)


def _with(case: CaseRecord, **changes) -> CaseRecord:
    return replace(case, **changes)


def _lead_of(case: CaseRecord) -> Lead:
    """The lead of a case whose finding was not found again just now: the family reads the rest from Azure, and the settings and the cited measurements are in the case's own facts."""
    return Lead(detector=case.detector, resource_id=case.resource_id, resource_type=case.resource_type, name=case.resource_name, resource_group=case.resource_group,
                subscription_id=case.subscription_id, location="", tags={}, managed_by="", facts=case.facts if isinstance(case.facts, dict) else {}, cost_usd_30d=case.cost_usd_30d,
                subscription_name=case.subscription_name)


lead_of = _lead_of  # for the Watch (cases/run.py), which looks up again who changed the resource of a finding that was held back for want of it


def _plan_with(plan: PlanRecord, **changes) -> PlanRecord:
    return replace(plan, **changes)


def _resealed(plan: PlanRecord, more: Mapping[str, object]) -> PlanRecord:
    """The plan with more in its preconditions, sealed again when it was sealed and with the code that it had: advice changes nothing in Azure, and a card or a letter that was sent before keeps working."""
    changed = _plan_with(plan, preconditions={**(plan.preconditions or {}), **more})
    return replace(plan_digest.sealed(changed), code=plan.code) if plan.digest else changed
"""The record of one finding: the story of one finding, in plain rows, for the page of its request (the rescue plan of 2026-11-30, section 4: "What the AI checked and learned").

A person who opens a request sees what to decide, and the evidence under it. This is the same record in the order that things happened: what found the resource, what was read, what the AI concluded and
what spoke against it, what the person said, and what followed (the request of the change that was made after the answer, what Meternaut saw of the resource afterwards, and what the change did). How
requests like this were answered before, and what the access cannot see, are on the page under "How sure it is" (once: a test holds that), so the ledger does not repeat them. Every row is written by
code from what the records hold, and a step that did not happen has no row. The one text of a model that it holds, the doubt of the second AI, is marked as such (`LedgerRow.ai`) so that the page shows
it as a quote that says so. A person's note is theirs alone (the page shows it to them in its own place), so it is not here.

It claims nothing that was not shown. What a person's answer changed for later requests is a claim that the plan wants an independent comparison for, so the last row says that the answer is recorded
and that it has not been shown to change what Meternaut decides next time. It reads nothing from Azure, writes nothing and calls no model. The brief (cases/brief.py) holds the result, `Brief.ledger`.
"""
from __future__ import annotations

from typing import Sequence

from .brief import Brief, LedgerRow, day_text, text_of
from .models import ADVISE, FOLLOWED_BACK, FOLLOWED_GONE, INVESTIGATION, REOFFERED, CaseRecord, DecisionRecord, PlanRecord, followed

RECOMMENDED = {"delete": "to delete it", "change": "to change it", "investigate": "to look closer", "keep": "to keep it"}
ANSWER_ADVICE = {"approve": "that it is worth acting on", "decline": "that it is not worth it", "ask": "something about it", "not_mine": "that it is not theirs", "later": "that they will decide later"}
ANSWER_CHANGE = {"approve": "yes, make the change", "decline": "no, do not make it", "ask": "something about it", "not_mine": "that it is not theirs", "later": "that they will decide later",
                 "confirm": "that they confirm the change"}
DECLINE = {"still-needed": "it is still needed", "figure-wrong": "the figure is wrong", "handled": "it is already handled", "policy": "it is not our policy", "other": "another reason"}
CHANGED = ("approved", "running", "done", "unchanged", "verified", "failed", "expired")  # what a brief says of a change that was answered or of a request that Meternaut took back
RECORDED = ("Answers are recorded with the name of the person. No independent comparison of a later decision has been made, so no change in what Meternaut decides is shown.")
ADVISOR_VIEW = {"named": "On {day}, Azure Advisor's list also named this resource, and no later reading says otherwise. That does not mean that it suggests the same change: nobody has compared the two.",
                "none": "On {day}, Azure Advisor's list named nothing about this resource, and no later reading says otherwise."}


def _advisor(case: CaseRecord) -> LedgerRow | None:
    """What Azure Advisor's list said of the resource when a Watch first read it so (`CaseRecord.advisor_view`), with that day. A Watch that reads the same writes nothing, and a later reading that
    differs replaces the record. Nothing when the finding was not compared."""
    view = case.advisor_view if isinstance(case.advisor_view, dict) else {}
    day = day_text(view.get("on"))
    text = ADVISOR_VIEW.get(str(view.get("state")))
    return LedgerRow("Compared with Azure Advisor", text.format(day=day)) if text and day else None


def _found(brief: Brief, case: CaseRecord) -> LedgerRow:
    if brief.by_code:
        text = "Azure Advisor listed it. No AI looked at it."
    elif brief.by_pattern:
        text = "A pattern that you put in use found it. No AI looked at it in this run."
    elif case.detector == INVESTIGATION:
        text = "The investigation found it while it looked over the estate."
    elif case.models:
        text = "A built-in check found it, and two reviews judged it."
    else:
        text = "A built-in check found it."
    if case.runs_seen > 1:
        text += f" It has been found in {case.runs_seen} searches."
    return LedgerRow("Found", text, case.first_seen_at)


def _answers(plan: PlanRecord | None, decisions: Sequence[DecisionRecord]) -> list[LedgerRow]:
    words = ANSWER_ADVICE if plan is None or plan.family == ADVISE else ANSWER_CHANGE
    rows = []
    for decision in sorted(decisions, key=lambda found: found.at or ""):
        text = f"{text_of(decision.approver_name, 80) or 'A person'} said {words.get(decision.decision, 'something about it')}."
        if decision.reason in DECLINE:
            text += f" The reason: {DECLINE[decision.reason]}."
        rows.append(LedgerRow("Answered", text, decision.at))
    return rows


def _followed(brief: Brief, plan: PlanRecord | None) -> list[LedgerRow]:
    """What followed the request: for advice that was answered "worth acting on", what Meternaut saw of the resource and the request of the change that it made after the answer; for a change, what
    the brief says became of it (the words of its outcome)."""
    if plan is None:
        return []
    rows: list[LedgerRow] = []
    if plan.family == ADVISE:
        seen = followed(plan)
        if seen is not None:
            since, checked = day_text(seen["since"]), day_text(seen.get("checked", seen["since"]))
            if seen["state"] == FOLLOWED_GONE:
                rows.append(LedgerRow("What followed", f"Azure no longer lists the resource (seen on {since})."))
            elif seen["state"] == FOLLOWED_BACK:
                rows.append(LedgerRow("What followed", f"The resource was gone on {day_text(seen['goneOn'])}, and Azure lists it again since {since}: something made it again."))
            else:
                rows.append(LedgerRow("What followed", f"On {checked}, the resource was still in Azure."))
        if isinstance(plan.preconditions, dict) and plan.preconditions.get(REOFFERED):
            rows.append(LedgerRow("What followed", "A request to approve the change was made."))
    elif brief.outcome.state in CHANGED:
        rows.append(LedgerRow("What followed", " ".join(line for line in brief.outcome.lines if line), brief.outcome.at))
    return rows


def rows(brief: Brief, case: CaseRecord | None, plan: PlanRecord | None, decisions: Sequence[DecisionRecord]) -> tuple[LedgerRow, ...]:
    """The ledger of one request, in the order that things happened. Nothing for a finding that has no case. A step that did not happen has no row."""
    if case is None:
        return ()
    found: list[LedgerRow] = [_found(brief, case)]
    sources = tuple(dict.fromkeys(fact.source for fact in brief.facts if fact.source))
    if sources:
        found.append(LedgerRow("Read", f"{', '.join(sources)}."))
    if not brief.by_code and not brief.by_pattern and case.recommendation in RECOMMENDED:
        found.append(LedgerRow("Concluded", f"The first review recommended {RECOMMENDED[case.recommendation]}. {brief.confidence.because}".strip()))
    if (compared := _advisor(case)) is not None:
        found.append(compared)
    if brief.doubt:
        found.append(LedgerRow("Objection of the second review", brief.doubt, ai=True))
    if plan is not None:
        found.append(LedgerRow("Asked", brief.headline, plan.created_at))
    answers = _answers(plan, decisions)
    found += answers
    found += _followed(brief, plan)
    if answers:
        found.append(LedgerRow("Recorded", RECORDED))
    return tuple(found)

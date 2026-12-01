"""What becomes of a request that a person answered "worth acting on": Meternaut looks again whether the resource is still in Azure.

Advice changes nothing in Azure (AGENTS.md rule 29), so a person who answers "worth acting on" does the change themselves, by hand. Until now nothing looked at what became of it: the request was
closed and the Watch never came back to it. After the other checks of a Watch (cases/run.py), this step takes the requests of advice that were answered "worth acting on" in the last FOLLOW_DAYS days
and reads, with the read that the Watch already makes for the open requests (cases/escalation.py existence: Resource Graph, only a subscription that was read in full, and only a resource whose type
Resource Graph lists), whether the resource is still in Azure. The plan keeps what it saw (`models.FOLLOWED`), so that the page of the request, its card and the list of what was decided say what became of
the advice without a person having to look: `there` (still in Azure), `gone`, or `back` (it was gone, and Azure lists it again: something made it again, as an automation does).

It changes nothing in Azure, closes nothing and moves no case: the case stays "worth acting on" and no clock ends anything (rule 38). It does not say that anything was saved: a resource that is gone
is seen gone, and what its cost does afterwards is for the bill. A request is followed for FOLLOW_DAYS days after the answer and at most FOLLOW_MAX requests are read in a Watch, the ones that were never
looked at first and then the ones looked at longest ago, so that none waits for ever and no read is larger than the Watch can afford.
"""
from __future__ import annotations

import datetime as dt
from typing import Callable, Iterable, Mapping, Sequence

from .memory_store import parse
from .models import ADVISE, FOLLOWED, FOLLOWED_BACK, FOLLOWED_GONE, FOLLOWED_THERE, DecisionRecord, PlanRecord, followed as kept

FOLLOW_DAYS = 120  # how long after the answer a request is looked at again
FOLLOW_MAX = 50  # the most requests whose resource is read in one Watch
THERE, GONE, BACK = FOLLOWED_THERE, FOLLOWED_GONE, FOLLOWED_BACK


def answered_at(decisions: Iterable[DecisionRecord]) -> dt.datetime | None:
    """When a person answered "worth acting on" (the newest such answer), or None."""
    found = [parse(decision.at) for decision in decisions if decision.decision == "approve" and decision.at]
    return max(found) if found else None


def due(plans: Iterable[PlanRecord], decisions_of: Callable[[str], Sequence[DecisionRecord]], now: dt.datetime) -> list[PlanRecord]:
    """The requests to look at in this Watch: advice that a person answered "worth acting on" (state `consumed`) within FOLLOW_DAYS days, the ones that were never looked at first and then the ones
    looked at longest ago, at most FOLLOW_MAX."""
    oldest = now - dt.timedelta(days=FOLLOW_DAYS)
    chosen = []
    for plan in plans:
        if plan.family != ADVISE or plan.state != "consumed":
            continue
        answered = answered_at(decisions_of(plan.plan_id))
        if answered is not None and answered >= oldest:
            seen = kept(plan)
            chosen.append((seen["checked"] if seen and "checked" in seen else "", plan.plan_id, plan))
    return [plan for _, _, plan in sorted(chosen, key=lambda item: item[:2])[:FOLLOW_MAX]]


def after(old: Mapping[str, str] | None, word: str, today: str) -> dict | None:
    """What the plan should keep after a look on `today` that said `word` (THERE or GONE), or None when it keeps what it has: the same state, looked at on the same day. A state keeps the day it was first
    seen; a resource that is gone and is there again is `back`, with the day it was gone."""
    state = old["state"] if old else ""
    if word == GONE:
        new = {"state": GONE, "since": old["since"] if state == GONE else today}
    elif state == GONE:
        new = {"state": BACK, "since": today, "goneOn": old["since"]}
    elif state in (THERE, BACK):
        new = {key: old[key] for key in ("state", "since", "goneOn") if key in old}
    else:
        new = {"state": THERE, "since": today}
    new["checked"] = today
    return None if old is not None and dict(old) == new else new

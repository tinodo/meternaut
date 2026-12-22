"""History, "What happened": a feed of the last 30 days, newest day first, drawn from the style guide.

At the top three tiles count what happened (decisions, changes made, new findings). Under them each day is a list of lines, and a line is a chip that says what kind of thing it was, the title of
the request as a link (or, for the findings of a day, how many) and one quiet part: who, why, or what came of it. Four kinds of line: what people decided (with their reason, for a decline),
the changes that were made and checked, for each day how many new findings there were, and for each day how many messages were sent to the person (letters and cards, by kind). A person sees the
decisions and the changes of the requests that they are named in, the number of findings and the messages that were sent to them; the run tables and the cases are on the pages of the platform team
(ops.py). The old addresses of "My decisions" and "What I did here" answer with this page.
"""
from __future__ import annotations

import datetime as dt
from collections import Counter
from dataclasses import dataclass

from ..brief import TIMER_CLOSED, because_text, plan_headline, taken_back, taken_back_words
from ..models import HELD, TWO_PEOPLE_CLASS, ActionRecord, DecisionRecord, MailRecord, PlanRecord
from .common import answerable, closed_by_the_bill, read
from .core import Ctx, Response, Safe, fmt, join, link_part, stamp
from .figures import chip, short_title
from .layout import head, kpi, kpis, link, notice, page, paragraph

DAYS = 30
PLANS_READ = 40
PLANS_ASKED, ACTIONS_ASKED, CASES_ASKED = 100, 100, 1000  # what each read asks the store for: a window that holds more than that is read in part, and the page says so
MAX_DECISION_AGE = 15  # a request is answered within days of its making; an older plan has nothing to say in the last 30 days
COUNTED = ("proposed", "needs_human", "awaiting_ok", "approved", "running", "done", "failed", "declined", "expired", "verified", "acknowledged")
# What kind of line it is, as the chip says it: the word, the colour class and the shape (the guide: a chip is a word and a shape, never a colour alone).
KINDS = {"approved": ("Approved", "info", "square"), "confirmed": ("Confirmed", "info", "square"), "worth": ("Worth acting on", "info", "square"),
         "declined": ("Declined", "", "square"), "not-worth": ("Not worth it", "", "square"),
         "not-mine": ("Not theirs", "", "square"), "made": ("Change made", "low", "circle"), "unchanged": ("Nothing to change", "", "square"), "failed": ("Change not made", "high", "diamond"),
         "checked": ("Checked", "low", "circle"), "expired": ("Taken back", "", "square"), "closed": ("Cost went down", "low", "circle"), "search": ("Search", "info", "square"),
         "message": ("Message", "info", "square")}
DECISIONS = ("approved", "confirmed", "worth", "declined", "not-worth", "not-mine")
# What each message that Meternaut sends is called, once and many: the letters (cases/mail.py) and the cards (cases/offers.py). A card that closes itself is edited in place and is no message.
MESSAGES = {"first_contact": ("introduction letter", "introduction letters"), "first-contact-card": ("introduction card", "introduction cards"),
            "approval": ("letter about a request", "letters about a request"), "approval-card": ("card about a request", "cards about a request"),
            "advice-card": ("card about a finding", "cards about a finding"), "notice": ("letter about a change", "letters about a change"),
            "notice-card": ("card about a change", "cards about a change"), "verified": ("letter about a confirmed saving", "letters about a confirmed saving"),
            "verified-card": ("card about a confirmed saving", "cards about a confirmed saving"), "unsure": ("letter about a finding", "letters about a finding"),
            "digest": ("letter that lists decisions", "letters that list decisions"), "alert": ("alert letter", "alert letters"), "escalation": ("escalation letter", "escalation letters"),
            "escalation-weekly": ("weekly letter", "weekly letters")}


@dataclass(frozen=True)
class Event:
    """One line of the feed: when, what kind (a key of KINDS), the main part, the quiet part, and how many findings it counts (a line of findings only)."""

    at: str
    kind: str
    what: Safe | str
    note: Safe | str = ""
    count: int = 0


@dataclass(frozen=True)
class Feed:
    """What the page could read: the lines, the sources that could not be read ("plans", "actions", "decisions", "cases"), and the sources that hold more of the window than the page reads.
    A count that rests on a source that failed cannot be given, and one that rests on a source that was cut is at least that many."""

    events: list[Event]
    failed: frozenset[str]
    cut: frozenset[str]


def _title(plan: PlanRecord) -> str:
    return short_title(plan_headline(plan), plan.resource_group)


def _headline(ctx: Ctx, plan: PlanRecord) -> Safe:
    return link(ctx.url(f"/ok/{link_part(plan.plan_id)}"), _title(plan))


def _decision_event(ctx: Ctx, plan: PlanRecord, decision: DecisionRecord) -> Event | None:
    advice = plan.family == "advise"
    who = decision.approver_name or "A person"
    if decision.decision == "decline":
        because = because_text(decision.reason)
        return Event(decision.at, "not-worth" if advice else "declined", _headline(ctx, plan), fmt("{who} said it is not worth acting on{because}.", who=who, because=because) if advice
                     else fmt("Declined by {who}{because}.", who=who, because=because))
    if decision.decision == "not_mine":
        return Event(decision.at, "not-mine", _headline(ctx, plan), fmt("{who} said that this is not theirs.", who=who))
    if decision.decision == "approve":
        second = not advice and plan.approval_class == TWO_PEOPLE_CLASS
        return Event(decision.at, "worth" if advice else "approved", _headline(ctx, plan), fmt("{who} said this is worth acting on.", who=who) if advice
                     else fmt("Approved by {who}, as the second of two people.", who=who) if second else fmt("Approved by {who}.", who=who))
    if decision.decision == "confirm":
        return Event(decision.at, "confirmed", _headline(ctx, plan), fmt("Confirmed by {who}, as the first of two people.", who=who))
    return None


def _action_events(ctx: Ctx, plan: PlanRecord, action: ActionRecord) -> list[Event]:
    events: list[Event] = []
    if action.finished_at and action.state in ("done", "verified", "unknown"):
        events.append(Event(action.finished_at, "unchanged" if action.no_change else "made", _headline(ctx, plan), action.result))  # an approval that found nothing to change wrote nothing
    elif action.finished_at and action.state in ("failed", "withdrawn"):  # withdrawn: a check refused the change before anything was written, and the request is open again
        events.append(Event(action.finished_at, "failed", _headline(ctx, plan), action.error or action.result))
    if action.verified_at:
        note = action.verification.get("note", "") if isinstance(action.verification, dict) else ""
        events.append(Event(action.verified_at, "checked", _headline(ctx, plan), note or "The bill confirms the change."))
    return events


def _events(ctx: Ctx, since: str) -> Feed:
    """The lines of the feed, each with its time: the decisions and the changes of the requests that the person is named in, then the findings of each day."""
    failed: set[str] = set()
    cut: set[str] = set()
    plans, ok = read(lambda: ctx.store.plans_recent(PLANS_ASKED), [])
    closed, closed_ok = closed_by_the_bill(ctx)
    if not (ok and closed_ok):
        failed.add("plans")
    old = stamp(ctx.now - dt.timedelta(days=DAYS + MAX_DECISION_AGE))
    if len(plans) >= PLANS_ASKED and plans[-1].created_at >= old:  # the oldest plan that was read is still inside the window, so older ones may be as well
        cut.add("plans")
    quiet: dict[str, list[str]] = {}  # the advice that Meternaut took back, for each day: one line, not one for each, and none of them takes a place of the plans that are read
    mine = []
    bill = {plan.plan_id for plan in closed}
    for plan in [*closed, *(plan for plan in plans if plan.plan_id not in bill)]:  # a request that the bill closed is listed on the day that it was closed, however old it is, and only in the window of the feed
        if answerable(ctx, plan) and (plan.expires_at >= since if plan.plan_id in bill else plan.created_at >= old):
            held = (plan.preconditions or {}).get(HELD)
            if (plan.preconditions or {}).get("takenBack") in ("released", "left-alone") and isinstance(held, str):
                continue  # the note of a finding that was held back, closed because nothing holds it back any more or a person marked the resource do-not-touch: nobody was asked, so nobody failed to answer. A request that was asked of people and closed for the same mark has its row
            if plan.family == "advise" and plan.state == "expired" and taken_back(plan) not in ("verified", "upgraded"):  # one that a change took the place of is a line of its own: the change is what happened to it
                quiet.setdefault(ctx.day_key(plan.expires_at), []).append(plan.expires_at)
            else:
                mine.append(plan)
    if ctx.told_failed:  # the index of the person is read by `answerable`: without it the requests that they were told about are missing
        failed.add("plans")
    if len(mine) > PLANS_READ:
        cut.add("plans")
    mine = mine[:PLANS_READ]
    recent, ok = read(lambda: ctx.store.actions_recent(ACTIONS_ASKED), [])
    if not ok:
        failed.add("actions")
    if len(recent) >= ACTIONS_ASKED and recent[-1].queued_at >= old:
        cut.add("actions")
    actions = {a.plan_id: a for a in recent}
    events: list[Event] = []
    for plan in mine:
        decisions, ok = read(lambda plan=plan: ctx.store.decisions_of_plan(plan.plan_id), [])
        if not ok:
            failed.add("decisions")
        for decision in decisions:
            event = _decision_event(ctx, plan, decision)
            if event is not None:
                events.append(event)
        if plan.family != "advise" and plan.plan_id in actions:
            events += _action_events(ctx, plan, actions[plan.plan_id])
        if plan.state == "expired":
            why = taken_back(plan)
            events.append(Event(plan.expires_at, "closed" if why == "verified" else "expired", _headline(ctx, plan), taken_back_words(plan, why) if why else TIMER_CLOSED))
    for found in quiet.values():
                    events.append(Event(max(found), "expired", f"{len(found)} request{'' if len(found) == 1 else 's'} to look at a finding",
                            "Taken back. The reason is on its page." if len(found) == 1 else "Taken back. The reason of each is on its page."))
    cases, ok = read(lambda: ctx.store.cases_recent(CASES_ASKED), [])
    if not ok:
        failed.add("cases")
    if len(cases) >= CASES_ASKED and cases[-1].updated_at >= since:  # a finding of the window was updated inside it, so the oldest finding that was read tells whether more are left out
        cut.add("cases")
    per_day: dict[str, list[str]] = {}
    for case in cases:
        if case.status in COUNTED and case.first_seen_at >= since:
            per_day.setdefault(ctx.day_key(case.first_seen_at), []).append(case.first_seen_at)
    for found in per_day.values():
        events.append(Event(max(found), "search", f"{len(found)} new finding{'' if len(found) == 1 else 's'}", "", len(found)))
    sent, ok = read(lambda: ctx.store.mails_since(ctx.principal.oid, since), [])  # type: ignore[union-attr]  (every kind: a filter of the table service takes at most 15 comparisons, and these kinds are 14)
    if not ok:
        failed.add("messages")
    messages: dict[str, list[MailRecord]] = {}
    for mail in sent:
        if mail.status == "sent" and mail.kind in MESSAGES:
            messages.setdefault(ctx.day_key(mail.sent_at), []).append(mail)
    for day in messages.values():
        events.append(Event(max(m.sent_at for m in day), "message", f"{len(day)} message{'' if len(day) == 1 else 's'} sent to you", _kinds_of(day)))
    return Feed([event for event in events if event.at >= since], frozenset(failed), frozenset(cut))


def _kinds_of(day: list[MailRecord]) -> str:
    """The messages of a day by kind, the most first: "3 weekly letters, 1 card about a finding."."""
    counted = Counter(m.kind for m in day)
    return ", ".join(f"{n} {MESSAGES[kind][0 if n == 1 else 1]}" for kind, n in sorted(counted.items(), key=lambda item: (-item[1], item[0]))) + "."


def _line(event: Event) -> Safe:
    label, kind, shape = KINDS[event.kind]
    note = fmt('<span class="quiet">{note}</span>', note=event.note) if event.note else Safe("")
    return fmt("<li>{chip}<span>{what}</span>{note}</li>", chip=chip(label, kind, shape), what=event.what, note=note)


def _tile(feed: Feed, label: str, count: int, note: str, rests_on: set[str]) -> Safe:
    """One tile: the count, or a dash when a source that it rests on could not be read, or the count with a plus when a source that it rests on holds more than the page reads."""
    if feed.failed & rests_on:
        return kpi(label, "—", "", "This cannot be read now.")
    if feed.cut & rests_on:
        return kpi(label, f"{count}+", "", "There are at least this many, because the page reads only the latest records.")
    return kpi(label, str(count), "", note)


def _tiles(feed: Feed) -> Safe:
    events = feed.events
    decided = sum(1 for e in events if e.kind in DECISIONS)
    made = sum(1 for e in events if e.kind == "made")
    found = sum(e.count for e in events)
    return kpis(_tile(feed, "Decisions", decided, f"The answers to the requests that you may answer, in the last {DAYS} days.", {"plans", "decisions"}),
                _tile(feed, "Changes made", made, "The changes made in Azure on those requests.", {"plans", "actions"}),
                _tile(feed, "New findings", found, f"The findings that the search found for the first time in the last {DAYS} days.", {"cases"}), label=f"The last {DAYS} days")


def history(ctx: Ctx) -> Response:
    since = stamp(ctx.now - dt.timedelta(days=DAYS))
    feed = _events(ctx, since)
    parts: list[object] = [head("What happened", f"What people decided, what was changed and checked, how many new findings there were and what was sent to you, each day in the last {DAYS} days.")]
    if "plans" in feed.failed:
        parts.append(notice("error", "The history cannot be read", "The requests cannot be read now."))
    elif feed.failed:
        parts.append(notice("error", "Part of the history cannot be read", "Not all of it can be read now, so some lines and counts are missing."))
    if not feed.events and not feed.failed:
        parts.append(paragraph(f"Nothing has happened in the last {DAYS} days."))
    else:
        parts.append(_tiles(feed))
    days: dict[str, list[Event]] = {}
    for event in sorted(feed.events, key=lambda item: item.at, reverse=True):
        days.setdefault(ctx.day_key(event.at), []).append(event)
    for key in sorted(days, reverse=True):
        anchor = f"day-{link_part(key)}"
        parts.append(fmt('<section aria-labelledby="{anchor}"><div class="sec"><h2 id="{anchor}">{day}</h2></div><ul class="recent">{rows}</ul></section>', anchor=anchor,
                         day=ctx.day(days[key][0].at, weekday=True), rows=join(_line(event) for event in days[key])))
    return page(ctx, "What happened", join(parts), current="/history", ai=True, why="you are signed in and listed as a person who may use this page")

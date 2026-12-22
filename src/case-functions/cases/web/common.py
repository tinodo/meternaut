"""What more than one page needs: reading the store without failing a whole page, the switches, who may answer a plan, what happened to a change,
and the rows of the tables of cases and runs."""
from __future__ import annotations

import math
from typing import Callable, Iterable, TypeVar

from ..brief import ESCALATION_OFF, Brief, also_changed, build_brief, needs as needs_two_people, taken_back  # the pages know the brief, and the brief knows when a change needs two people
from ..costs import is_container
from ..models import ADVISE, ADVISOR, SWITCH_NAMES, UNKNOWN, ActionRecord, CaseRecord, DecisionRecord, PlanRecord, Principal, Readiness, RunRecord, SwitchRecord, escalated_to, may_answer
from . import words
from .core import Ctx, Safe, esc, fmt, join, link_part, number, parse_time, usd
from .figures import Figure, a_year, a_year_text, chip, cost_of, dollars, figure_for
from .layout import code, kpi, link, nowrap, notice, paragraph, summary

T = TypeVar("T")
MORE = " Not all of it could be read, so there may be more."  # ends a tile's note when its figure was read in part


def read(fn: Callable[[], T], default: T) -> tuple[T, bool]:
    """Calls a store read. A read that fails gives the default and False, so that one section of a page can say so and the rest still shows."""
    try:
        return fn(), True
    except Exception:  # noqa: BLE001 (any failure of a read is a section that cannot be read)
        return default, False


def closed_by_the_bill(ctx: Ctx) -> tuple[list[PlanRecord], bool]:
    """The requests that the bill closed (cases/verify.py), the newest closing first, whenever they were made. None times out and the bill needs two weeks, so a request is closed long after it was
    made, and a list of the requests that were made lately (plans_recent) is not where to look for it."""
    plans, ok = read(ctx.store.plans_expired, [])
    return sorted((plan for plan in plans if taken_back(plan) == "verified"), key=lambda plan: plan.expires_at, reverse=True), ok


def cases_by_id(ctx: Ctx, wanted: set[str]) -> dict[str, CaseRecord]:
    """The cases with these ids: the recent cases in one read, and the others one by one. A case that cannot be read is left out."""
    recent, _ = read(lambda: ctx.store.cases_recent(1000), [])
    found = {case.case_id: case for case in recent if case.case_id in wanted}
    for case_id in sorted(wanted - found.keys()):
        case, _ = read(lambda case_id=case_id: ctx.store.case_get(case_id), None)
        if case is not None:
            found[case_id] = case
    return found


def brief_of(ctx: Ctx, plan: PlanRecord | None, case: CaseRecord | None, *, action: ActionRecord | None = None, decisions: Iterable[DecisionRecord] = (), answerable: bool = False,
             ready: Readiness | None = None, ladder: bool = True) -> Brief:
    """The brief of one request, as the signed-in person sees it. A switch that holds this kind of answer (a change is held by `all` and `changes`, advice by `all`) takes the
    answer that it holds out of the brief. For a change that needs two people the brief says where it stands for this person, from `decisions`. `ready` is a look at the resource
    (look_at): when it says that the change would be refused, the brief has no answer that approves. `ladder` False leaves out the steps of the request (one read of the table for each request):
    its days of waiting are still there."""
    paused = answerable and plan is not None and plan.state == "open" and pulled(ctx, *(("all",) if plan.family == ADVISE else ("all", "changes")))
    return build_brief(case, plan, action, list(decisions), now=ctx.now, may_answer=answerable, changes_paused=paused, viewer=ctx.principal.oid if ctx.principal else "", ready=ready,
                       ladder=ctx.ladder(plan.plan_id) if ladder and plan is not None and plan.state == "open" else ())


def off_notice(ctx: Ctx) -> Safe:
    """What a page that says a request is passed on says when it is not: the ladder runs only where a mail sender is set up."""
    return Safe("") if ctx.services.escalating else notice("warning", "", ESCALATION_OFF)


CUT_OPEN = "More requests are open than Meternaut can read at once, so some of them are not listed here. Ask the person named under About this page."


def cut_notice(ctx: Ctx) -> Safe:
    """The one sentence that the start page says when the store cut the list of open requests at its cap (store.TableStore.truncated): nothing is lost silently."""
    return notice("warning", "", CUT_OPEN) if getattr(ctx.store, "truncated", {}).get("open") else Safe("")


def paused_notice(ctx: Ctx) -> Safe:
    """The start page's notice for a person who may resume work (the role ops): each switch that is pulled, by whom and since when, why, and what it stops, and the link to the page that resumes it.
    Nothing for anybody else, and nothing while every switch runs. Switches that cannot be read count as pulled, as they do everywhere, and are said once."""
    if ctx.principal is None or not ctx.principal.has("ops"):
        return Safe("")
    lines: list[Safe] = []
    unread: list[str] = []
    for name, record in switch_states(ctx):
        label, stops, _ = words.SWITCH[name]
        if record is None:
            unread.append(label.lower())
        elif record.paused:
            who = f" by {record.by}" if record.by else ""
            since = fmt(" since {when}", when=ctx.moment(record.at)) if record.at else ""
            reason = f" Reason: {record.reason}" if record.reason else ""
            lines.append(paragraph(fmt("{label}: paused{who}{since}.{reason} {stops}", label=label, who=who, since=since, reason=reason, stops=stops)))
    if unread:
        lines.append(paragraph(f"The state of {', '.join(unread)} cannot be read, so each counts as paused."))
    if not lines:
        return Safe("")
    return notice("warning", "Paused", *lines, paragraph(link(ctx.url("/ops/pause"), "Resume on the page of the switches")))


def verified_brief(ctx: Ctx, plan: PlanRecord | None, action: ActionRecord | None) -> Brief | None:
    """The brief of a change whose saving Cost Management confirmed (the level Verified), or None: what code measured after the change, never what was expected."""
    if plan is None or action is None or action.state != "verified":
        return None
    brief = brief_of(ctx, plan, None, action=action)
    return brief if brief.saving.level == "Verified" and brief.saving.monthly else None


def counted(n: int, noun: str) -> str:
    return f"{n:,} {noun}{'' if n == 1 else 's'}"


def advisor_coverage(cases: Iterable[CaseRecord]) -> tuple[list[CaseRecord], list[CaseRecord]]:
    """The items of Azure Advisor that are about one resource (a purchase is about a subscription, and names no resource to find), one for each resource, and those of them whose resource a finding that
    Meternaut made itself (any detector but Advisor's) is about as well. Both the Savings page and the page of what was learned say it, so that they cannot disagree."""
    every = list(cases)
    own = {case.resource_id.lower() for case in every if case.detector != ADVISOR and case.resource_id}
    items: dict[str, CaseRecord] = {}
    for case in every:
        key = case.resource_id.lower()
        if case.detector == ADVISOR and key and key not in items and not is_container(case.resource_id):
            items[key] = case
    return list(items.values()), [case for key, case in items.items() if key in own]


def advisor_monthly(ctx: Ctx, case: CaseRecord) -> float:
    """What Azure Advisor estimates that one of its items would save in a month, as the page of the item says it (the figure of its brief), or 0.0 when it has no estimate."""
    brief = brief_of(ctx, None, case)
    figure = figure_for([brief], [cost_of(brief, case)])
    return (figure.monthly or 0.0) if figure.state == "save" else 0.0


def measured_tile(total: float, count: int, lower: bool = False) -> Safe:
    """The tile "Saving measured": what Cost Management confirmed after changes; `lower` when what was read may be only a part of them."""
    if total <= 0:
        return kpi("Saving measured", "—", "", "Nothing is measured yet. Cost Management shows the effect of a change 8 to 72 hours later." + (MORE if lower else ""))
    note = f"Cost Management confirmed {dollars(total)} a month after {counted(count, 'change')}."
    return kpi("Saving measured", a_year(total) + ("+" if lower else ""), "a year", note + (MORE if lower else ""), True)


def look_at(ctx: Ctx, plan: PlanRecord) -> Readiness | None:
    """The look at the resource of a change that waits for an OK (cases/precheck.py), made through the checker of the services: the page makes no call itself. None when there is no checker, or
    the plan is not the open plan of a change. A look that fails in any way is `unknown`: the page is shown without it, and never fails because of it."""
    checker = ctx.services.checker
    if checker is None or plan.family == ADVISE or plan.state != "open":
        return None
    try:
        found = checker.check(plan)
    except Exception:  # noqa: BLE001 (a look that cannot be made is not a reason to refuse the page)
        return Readiness(UNKNOWN)
    return found if isinstance(found, Readiness) else Readiness(UNKNOWN)


def checked_brief(ctx: Ctx, plan: PlanRecord | None, case: CaseRecord | None, *, action: ActionRecord | None = None, decisions: Iterable[DecisionRecord] = (), answerable: bool = False,
                  ready: Readiness | None = None) -> Brief:
    """The brief of one request for a page that offers the answers: when Approve (or the confirmation of the first of two people) is on offer, the resource is looked at first, and what the
    look says is in the brief (`ready`, which the caller may have made already). A request that offers no such answer is not looked at: nothing is read for it."""
    decisions = list(decisions)
    brief = brief_of(ctx, plan, case, action=action, decisions=decisions, answerable=answerable)
    if plan is None or not ({"approve", "confirm"} & set(brief.answers)):
        return brief
    ready = look_at(ctx, plan) if ready is None else ready
    return brief if ready is None else brief_of(ctx, plan, case, action=action, decisions=decisions, answerable=answerable, ready=ready)


def decisions_for(ctx: Ctx, plan: PlanRecord) -> list[DecisionRecord]:
    """What a page needs of the decisions of a plan to say where it stands: only a change that needs two people has anything to read, so no other plan costs a read."""
    return read(lambda: ctx.store.decisions_of_plan(plan.plan_id), [])[0] if needs_two_people(plan) else []


def switch_states(ctx: Ctx) -> list[tuple[str, SwitchRecord | None]]:
    """Each switch with its record, or None when it cannot be read."""
    states: list[tuple[str, SwitchRecord | None]] = []
    for name in SWITCH_NAMES:
        record, ok = read(lambda name=name: ctx.store.switch_get(name), None)
        states.append((name, record if ok else None))
    return states


def pulled(ctx: Ctx, *names: str) -> bool:
    """True when a named switch is pulled. A switch that cannot be read counts as pulled."""
    for name in names:
        record, ok = read(lambda name=name: ctx.store.switch_get(name), None)
        if not ok or record is None or record.paused:
            return True
    return False


def answerable(ctx: Ctx, plan: PlanRecord) -> bool:
    """`models.may_answer` for a LIST: the requests that the person of this page may answer, where the advice that a step of the ladder was delivered to them for comes from their index (`Ctx.told`: one small
    read for the whole page, not the ladder of every request). It only decides what to list: the page of one request and the decider ask the ladder of that request (`may_open`)."""
    return may_answer(ctx.principal, plan, lambda: plan.plan_id in ctx.told())  # type: ignore[arg-type]


def may_open(ctx: Ctx, plan: PlanRecord) -> bool:
    """`models.may_answer` for the page of ONE request: a step that was delivered is looked up in the ladder of this request itself, never in the index."""
    return may_answer(ctx.principal, plan, lambda: escalated_to(ctx.ladder(plan.plan_id), ctx.principal.oid))  # type: ignore[arg-type, union-attr]


# -- what happened to the change ---------------------------------------------------------------------------------------------------------------------

def _money_in(amount: object, currency: object) -> str:
    if currency in (None, "", "USD"):
        return usd(amount)
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount):
        return "not known"
    return f"{amount:,.2f} {currency}"


def verification_text(ctx: Ctx, data: object) -> Safe:
    """What the check after a change found, in words. Only the fields of the record are shown."""
    if not isinstance(data, dict) or not data:
        return esc("Not checked yet.")
    if data.get("noChange") is True:
        return esc("The resource was not changed, so nothing is checked afterwards.")
    lines: list[object] = []
    if data.get("back"):
        lines.append(f"Azure lists the resource again (seen on {data['back']}).")
    elif "gone" in data:
        lines.append("Azure no longer lists the resource." if data["gone"] else "Azure still lists the resource.")
    if data.get("checkedAt"):
        lines.append(fmt("Checked {when}.", when=ctx.when(data["checkedAt"])))
    if "costAfterUsd" in data:
        lines.append(f"Cost lines after the change: {_money_in(data['costAfterUsd'], data.get('currency'))}.")
    if data.get("costLinesFrom"):
        lines.append(f"Cost lines read from {data['costLinesFrom']}" + (f" to {data['costLinesTo']}." if data.get("costLinesTo") else "."))
    if "costBeforeUsd30d" in data:
        lines.append(f"Cost lines of the 30 days before: {usd(data['costBeforeUsd30d'])}.")
    if data.get("costAskedOn") and "costAfterUsd" not in data:
        lines.append(f"Cost lines were last asked for on {data['costAskedOn']}.")
    if data.get("note"):
        lines.append(f"Note: {data['note']}")
    if data.get("differences"):
        lines.append(also_changed(str(data["differences"])))
    elif data.get("compared") is False:
        lines.append("The other numbers and flags could not be compared with what was sent.")
    known = {"gone", "back", "checkedAt", "costAfterUsd", "currency", "costLinesFrom", "costLinesTo", "costBeforeUsd30d", "costAskedOn", "costGaveUp", "note", "differences", "compared"}
    lines += [f"{name}: {value}" for name, value in sorted(data.items()) if name not in known and isinstance(value, (str, int, float, bool))][:5]
    return join((paragraph(line) for line in lines)) if lines else esc("Not checked yet.")


def action_rows(ctx: Ctx, action: ActionRecord) -> list[tuple[str, object]]:
    """What happened to the change of one plan, and what the check afterwards found, as names and values."""
    state = words.ACTION_STATE.get(action.state, action.state)
    if action.no_change and action.state in ("done", "verified", "unknown"):
        state = words.NOTHING_CHANGED_STATE
    rows: list[tuple[str, object]] = [("State", state), ("Queued", ctx.when(action.queued_at))]
    if action.started_at:
        rows.append(("Started", ctx.when(action.started_at)))
    if action.finished_at:
        rows.append(("Finished", ctx.when(action.finished_at)))
    if action.result and action.result != state:
        rows.append(("Result", action.result))
    if action.error and action.error != action.result:
        rows.append(("Error", action.error))
    if action.verification or action.state in ("done", "verified", "unknown"):
        rows.append(("Checked afterwards", verification_text(ctx, action.verification)))
    if action.verified_at:
        rows.append(("Verified", ctx.when(action.verified_at)))
    return rows


def action_block(ctx: Ctx, action: ActionRecord) -> Safe:
    return summary(action_rows(ctx, action))


# -- tables of runs and cases ----------------------------------------------------------------------------------------------------------------------

def kind_text(resource_type: str) -> Safe:
    """The kind of a resource in words, with its type name."""
    plain = words.resource_type_words(resource_type)
    return fmt("{plain} ({type})", plain=plain, type=code(resource_type)) if plain else code(resource_type)


def resource_cell(name: str, resource_type: str, group: str) -> Safe:
    """The name, the kind and the group of a resource: text from the estate, escaped."""
    return fmt('{name}<br><span class="muted">{kind}. Resource group {group}.</span>', name=name, kind=kind_text(resource_type), group=group)


def detector_cell(detector: str) -> Safe:
    """How a finding was found, in words. The id of the detector follows in code type, unless the words hold it already ("Found by the Watch's own investigation")."""
    plain = words.DETECTOR.get(detector)
    if not plain:
        return code(detector)
    return esc(plain) if detector.lower() in plain.lower() else fmt("{plain} ({id})", plain=plain, id=code(detector))


def confidence(value: object) -> str:
    return f"{value:.2f}" if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else "none"


def figure_cell(figure: Figure, note: str, lower: bool = False) -> Safe:
    """A figure in a cell: what it comes to as a short phrase ("Could save about $1,682 a year ($140 a month)", "Costs $848 a month, about $10,180 a year"), then the sentences that say what it rests
    on (rule 13). `lower` says "at least" for a sum that may be more than what was read."""
    month = dollars(figure.monthly)  # type: ignore[arg-type]
    if figure.state == "cost":
        amount = f"{month} a month, {a_year_text(figure.monthly)}"  # type: ignore[arg-type]
    else:
        amount = f"{'at least ' + a_year(figure.monthly) + ' a year' if lower else a_year_text(figure.monthly)} ({month} a month)"  # type: ignore[arg-type]
    return fmt('{label} {amount}<br><span class="muted">{note}</span>', label=figure.label, amount=amount, note=note)


def saving_cell(ctx: Ctx, case: CaseRecord) -> Safe:
    """What a finding would save, said as the pages of the guide say it and from the same code: what it could save or costs in a year and a month, and what that rests on; or why no figure can be
    shown."""
    brief = brief_of(ctx, None, case)
    figure = figure_for([brief], [cost_of(brief, case)])
    note = figure.note if figure.state == "save" or not brief.saving.specific else brief.saving.why_none
    if figure.monthly is None:
        return fmt('{label}<br><span class="muted">{note}</span>', label=figure.label, note=note)
    return figure_cell(figure, note)


CASE_HEADERS = ["Resource", "Found by", "Status", "Recommendation", "Confidence (0 to 1)", "What it would save", "Last updated", "Page"]


def case_rows(ctx: Ctx, cases: Iterable[CaseRecord]) -> list[list[object]]:
    """The rows of a table of findings, in the order of CASE_HEADERS."""
    rows: list[list[object]] = []
    for case in cases:
        rows.append([
            resource_cell(case.resource_name, case.resource_type, case.resource_group), detector_cell(case.detector), status_chip(case.status),
            words.recommendation_word(case.recommendation), confidence(case.confidence), saving_cell(ctx, case), nowrap(ctx.when(case.updated_at)),
            fmt('<a href="{href}">Open<span class="visually-hidden"> the page of {name}</span></a>', href=ctx.url(f"/why/{link_part(case.case_id)}"),
                name=case.resource_name),
        ])
    return rows


# The look of each status word of a case: a colour class and a shape (the guide: a chip is a word and a shape). A status that is not listed is shown as it is stored, as a plain chip.
STATUS_LOOK = {"proposed": ("info", "square"), "needs_human": ("mid", "triangle"), "dropped": ("", "square"), "error": ("high", "diamond"), "awaiting_ok": ("info", "square"),
               "approved": ("info", "square"), "running": ("info", "square"), "done": ("low", "circle"), "failed": ("high", "diamond"), "declined": ("", "square"),
               "expired": ("", "square"), "verified": ("low", "circle"), "acknowledged": ("info", "square")}


def status_chip(status: str) -> Safe:
    kind, shape = STATUS_LOOK.get(status, ("", "square"))
    return chip(words.case_status(status), kind, shape)


def run_result(run: RunRecord) -> Safe:
    """How a run ended, as a chip and, for a failure, the reason after it (the text reads "Failed: the reason")."""
    if not run.ok:
        return fmt("{chip}{reason}", chip=chip("Failed", "high", "diamond"), reason=f": {run.reason}" if run.reason else "")
    return chip("OK", "low", "circle") if run.finished_at else chip("Started, not finished", "info", "square")


def count(value: object) -> str:
    return number(value) if isinstance(value, int) and not isinstance(value, bool) else "0"


def legend() -> Safe:
    """What each status word means."""
    return summary([(word, meaning) for word, meaning in words.CASE_STATUS.values()])

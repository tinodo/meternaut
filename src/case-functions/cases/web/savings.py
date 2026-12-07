"""Savings found, for the roles ops and owner: every saving that Meternaut found, each finding counted once, by what became of it. Counts and money only; it changes nothing.

A line of the table is one level of figure (what the records call Scenario, Expected or Verified: an assumption, a figure worked out from the bill, a saving that Cost Management confirmed) with one
sentence of what it rests on, and no page shows the level as a label. A confirmed finding shows what Cost Management confirmed. What was declined, dropped or not finished is counted
and not added up. It reads at most PER findings of each status and says "at least" for what may be more, or could not be read.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..brief import BILL_BASIS, HOLD_WORDS, NOT_WORKED_OUT, WITH_WHOM, from_advisor, taken_back, waited_text
from ..models import ADVISOR, HELD, PlanRecord, started
from . import words
from .common import MORE, advisor_coverage, advisor_monthly, brief_of, counted, figure_cell, measured_tile, off_notice, read, saving_cell, verified_brief
from .core import Ctx, Response, Safe, fmt, join, link_part, number
from .figures import ADDED_ADVISOR, ADDED_FINDINGS, NO_LINES, WEAKEST_FIRST, Figure, a_year, a_year_text, cost_of, figure_for, title_of
from .layout import head, kpi, kpis, link, notice, page, paragraph, table

PER = 1000  # the most that one read of the store gives
LEAD = ("Every saving found, each finding once, by what became of it. A saving is an estimate until Cost Management confirms it.")
COST_ONLY = NOT_WORKED_OUT  # why a finding that has a cost and no saving is in the column of the findings with no saving figure
NOTE = (f'It reads up to {PER:,} findings of each status, and a status that holds that many says "at least". '
        "No saving is added up for a finding that was declined, taken back, dropped or not finished. "
        '"Saving measured" counts every change that Cost Management confirmed, so it can be larger than the row "Confirmed by Cost Management".')
# Row, statuses, what became of them, and whether their savings are added up
GROUPS = (
    ("Waiting for a person", ("needs_human", "proposed", "awaiting_ok"), "A person has to answer or look at it. If nobody answers, it goes on to the next person. "
     "Findings that are held back, with no request yet, are here too.", True),
    ("Being made", ("approved", "running"), "A person approved. The change is being made now.", True),
    ("Made, not yet confirmed", ("done",), f"The change was made. {NO_LINES}", True),
    ("Confirmed by Cost Management", ("verified",), words.CASE_STATUS["verified"][1], True),
    ("Worth acting on", ("acknowledged",), words.CASE_STATUS["acknowledged"][1], True),
    ("Declined", ("declined",), "A person said no.", False),
    ("Taken back", ("expired",), "The request was taken back, and it says why. A finding that is still true is asked about again.", False),
    ("Dropped", ("dropped",), "No change is suggested. The reviews advised keeping the resource.", False),
    ("Could not be finished", ("error", "failed"), "A check or a model call failed, or the change failed or was stopped.", False),
)
HELD_NAME = "Found, and held back from a request"
HELD_MEANING = "Found, with no request made, for the reason under each heading."
HELD_LEAD = ("Found, with nobody asked to approve a change, for the reason under each heading. Each finding has a page with its evidence, "
             "where a person who is named for it can ask, say that it is not theirs, decide later or say that it is not worth it.")
HELD_HEADERS = ["Finding", "Saving or cost", "How sure", "Why no request was made", "Who may know"]
SEEN_NAME = "Cost went down (seen on the bill)"
SEEN_MEANING = ("The cost of these went down after the request was made, as it suggested, and the request was closed. A cost can also go down for another reason.")
SEEN_CLAIM = "The figures are on the page of each finding. None is added up here."
VIEW_LEAD = ("Azure Advisor is Microsoft's own list of savings. This sets the findings that Meternaut made itself against that list, resource by resource, by what the Watches read of it. "
             "Advisor's own recommendations are not counted here.")
VIEW_ROWS = (
    ("none", "Advisor's list names nothing about the resource", "Meternaut found it, and Advisor's list does not show it."),
    ("named", "Advisor's list also names the resource", "That is not always the same change: nobody has compared the two."),
    ("", "Not compared", "Advisor's list was not read for it, or it is about no one resource."),
)
VIEW_NOTE = "A finding that Advisor's list does not show is not a better finding: that needs the two compared change by change."
GAP_LEAD = "Advisor's list is the reference here and is not an input of the AIs."
GAP_HEADERS = ["Resources that Advisor names", "Resources", "Advisor's estimate for them"]
GAP_NOTE = "Advisor's estimate is for the change that Advisor suggests."


@dataclass
class Group:
    """A row: its findings, what could not be read, and its savings by level (a month, what each is based on, how many findings)."""

    name: str
    meaning: str
    added: bool
    cases: list = field(default_factory=list)
    failed: bool = False  # a status could not be read
    cut: bool = False  # a status holds as many findings as one read gives
    dead: bool = False  # no status could be read
    levels: dict = field(default_factory=dict)
    none: dict = field(default_factory=dict)  # why a finding has no saving figure -> how many
    claim: str = "No saving is added up."  # what the column of the saving says for a row that is not added up

    @property
    def lower(self) -> bool:
        return self.failed or self.cut


def _read(ctx: Ctx, name: str, statuses: tuple, meaning: str, added: bool) -> Group:
    group, readable = Group(name, meaning, added), []
    for status in statuses:
        found, ok = read(lambda status=status: ctx.store.cases_recent(PER, status), [])
        group.cases += found
        readable.append(ok)
        group.cut = group.cut or len(found) >= PER
    group.failed, group.dead = not all(readable), not any(readable)
    return group


def _changes(ctx: Ctx) -> tuple[list, dict, bool, bool, set]:
    """What Cost Management confirmed (the id of the finding, the brief of the change), the newest action of each finding with its plan, whether a read failed or is full, and the findings whose request
    Meternaut closed because the bill showed the cost going down (cases/verify.py)."""
    plans, ok = read(lambda: ctx.store.plans_recent(PER), [])
    actions, ok_actions = read(lambda: ctx.store.actions_recent(PER), [])
    by_id, newest = {plan.plan_id: plan for plan in plans}, {}
    for action in actions:  # newest first
        newest.setdefault(action.case_id, (action, by_id.get(action.plan_id)))
    confirmed = [(action.case_id, brief) for action in actions if action.state == "verified" and (brief := verified_brief(ctx, by_id.get(action.plan_id), action)) is not None]
    return confirmed, newest, not (ok and ok_actions), max(len(plans), len(actions)) >= PER, {plan.case_id for plan in plans if taken_back(plan) == "verified"}


def _add(ctx: Ctx, group: Group, confirmed: dict, newest: dict, tally: dict | None = None) -> None:
    for case in group.cases:
        action, plan = newest.get(case.case_id, (None, None))
        if case.status == "done" and action is not None and action.no_change:
            brief = brief_of(ctx, plan, case, action=action)  # nothing was written: the brief claims no saving
        else:
            brief = (confirmed.get(case.case_id) if case.status == "verified" else None) or brief_of(ctx, None, case)
        figure = figure_for([brief], [cost_of(brief, case)])
        if figure.state == "save":
            line = group.levels.setdefault(figure.level, [0.0, set(), 0])
            line[0] += figure.monthly  # type: ignore[operator]
            line[1].add(figure.note)
            line[2] += 1
        else:
            why = brief.saving.why_none if brief.saving.specific else (COST_ONLY if figure.state == "cost" and not figure.whole else figure.note)
            group.none[why] = group.none.get(why, 0) + 1
        if tally is not None and case.detector != ADVISOR:  # a finding of Meternaut's own, by what Advisor's list said of its resource (the last Watch that read it)
            seen = case.advisor_view.get("state") if isinstance(case.advisor_view, dict) else None
            line = tally.setdefault(seen if seen in ("none", "named") else "", [0, 0.0])
            line[0] += 1
            line[1] += (figure.monthly or 0.0) if figure.state == "save" else 0.0


def _tile(label: str, groups: list, value: str, unit: str, note: str, good: bool = False) -> Safe:
    """A tile over some rows: a dash when none could be read, and a plus and "there may be more" when one could not be read in full."""
    if all(group.dead for group in groups):
        return kpi(label, "—", "", "Cannot be read now.")
    lower = any(group.lower for group in groups)
    return kpi(label, value + ("+" if lower and value != "—" else ""), unit, note + (MORE if lower else ""), good)


def _held_of(n: int, held: int) -> str:
    """The sentence that says how many of the n findings in a sum are held back."""
    if not held:
        return ""
    if n == 1:
        return " It is held back."
    return " All of them are held back." if held == n else f" Of the {n:,}, {held} {'is' if held == 1 else 'are'} held back."


def _money(label: str, groups: list, tails: tuple[str, str], held: int = 0) -> Safe:
    """A tile of money over some rows. `tails` is what its note ends with, for one finding and for several."""
    lines = [line for group in groups for line in group.levels.values()]
    if not lines:
        return _tile(label, groups, "—", "", "No saving is known yet.")
    n, found = sum(line[2] for line in lines), sum(len(group.cases) for group in groups)
    others = "The other has" if found - n == 1 else "The others have"
    rest = f"It is the saving of {counted(n, 'finding')}." if n == found else f"It is the saving of {n:,} of {found:,} findings. {others} no saving figure."
    return _tile(label, groups, a_year(sum(line[0] for line in lines)), "a year", f"{rest}{_held_of(n, held)} {tails[0] if n == 1 else tails[1]}", True)


def _tiles(groups: list, measured: list, failed: bool, cut: bool, held: int = 0) -> Safe:
    """Saving measured adds up every confirmed change, as the Decisions page does for the changes of one person. The tile of everything that was found says how many of those findings are held back."""
    saved = kpi("Saving measured", "—", "", "Cannot be read now.") if failed else measured_tile(sum(measured), len(measured), cut)
    return kpis(_money("Found in all", [group for group in groups if group.added], ("The table says what its figure rests on.", "The table says what each figure rests on."), held),
                _money("Waiting for a person", groups[:1], ("It waits for a person to answer or look at it.", "They wait for a person to answer or look at them.")), saved)


def _basis_of(line: list) -> str:
    """What a cell that adds up the figures of some findings says that they rest on: the sentence of the one finding that it holds; for several, the sentence that they share when it is about no
    resource in particular (the bill), that it adds up Advisor's estimate of each when all are Advisor's, and else that it adds up the figure of each (a note about "this resource" or about its
    range would stand beside a total that is not its own)."""
    notes = line[1]
    if line[2] == 1 and len(notes) == 1:
        return next(iter(notes))
    if notes == {BILL_BASIS}:
        return BILL_BASIS
    return ADDED_ADVISOR if notes and all(from_advisor(note) for note in notes) else ADDED_FINDINGS


def _row(group: Group) -> list:
    name = fmt('{name}<br><span class="muted">{meaning}</span>', name=group.name, meaning=group.meaning)
    if group.dead:
        return [name, "Cannot be read now.", "Not known.", "Not known."]
    lead = "At least " if group.lower else ""
    found = fmt("{lead}{n}{part}", lead=lead, n=number(len(group.cases)), part=Safe("<br>Part of it cannot be read now.") if group.failed else "")
    if not group.added:
        return [name, found, group.claim, "Not added up."]
    saving = [figure_cell(Figure("save", "Saves" if level == "Verified" else "Could save", line[0], level, ""), _basis_of(line), group.lower)
              for level in WEAKEST_FIRST if (line := group.levels.get(level))]
    none = [f"{lead}{counted(n, 'finding')}. {why}" for why, n in sorted(group.none.items(), key=lambda item: (-item[1], item[0]))]
    return [name, found, join(saving, "<br>") if saving else "Nothing to add up.", join(none, "<br>") if none else "None."]


def _longest_wait(ctx: Ctx) -> Safe:
    """The request that has waited longest: how long, with whom it is now and what waiting has cost it so far (by code, from its own figure). Nothing when none waits or the store cannot say."""
    plans, ok = read(lambda: ctx.store.plans_open(), [])
    waiting = [p for p in plans if p.state == "open"]
    if not ok or not waiting:
        return Safe("")
    plan = min(waiting, key=lambda p: (started(p), p.plan_id))
    case, _ = read(lambda: ctx.store.case_get(plan.case_id), None)
    waited = brief_of(ctx, plan, case).waiting
    if waited is None:
        return Safe("")
    passed = f" Now with {waited.with_whom}." if waited.with_whom != WITH_WHOM["same"] else ""
    return join([paragraph(f"The request that has waited longest has been open for {waited_text(waited.days)}.{passed} {waited.cost}".rstrip()), off_notice(ctx)])


def _seen_out(groups: list[Group], seen: set) -> Group | None:
    """Takes the findings whose request Meternaut closed because the bill showed the cost going down out of the row of what was taken back, and makes their own row of them, so that no finding is in two
    rows. A resource counts once, and what Azure Advisor says of the same resource is not counted again in a row that is added up. The row is never added up, and holds no figure: each finding's own are on
    its page. None when no finding was closed so."""
    taken = next((group for group in groups if group.name == "Taken back"), None)
    mine = {case.resource_id.lower(): case for case in taken.cases if case.case_id in seen} if taken is not None else {}
    if taken is None or not mine:
        return None
    taken.cases = [case for case in taken.cases if case.case_id not in seen]
    for group in groups:
        if group.added:
            group.cases = [case for case in group.cases if not (case.detector == ADVISOR and case.resource_id.lower() in mine)]
    return Group(SEEN_NAME, SEEN_MEANING, False, list(mine.values()), taken.failed, taken.cut, taken.dead, claim=SEEN_CLAIM)


def _held_out(ctx: Ctx, waiting: Group) -> tuple[Group | None, dict[str, PlanRecord]]:
    """Takes the findings that a guard holds back (the request of each is in the state HELD) out of the row of what waits for a person and makes their own row of them, so that no finding is in
    two rows and no figure is added twice. None when no finding is held, or the plans cannot be read (they stay where they were)."""
    plans, ok = read(lambda: ctx.store.plans_held(), [])
    held = {plan.case_id: plan for plan in reversed(plans)}  # the newest request of a finding wins
    mine = [case for case in waiting.cases if ok and case.case_id in held and case.status in ("needs_human", "proposed")]
    if not mine:
        return None, {}
    waiting.cases = [case for case in waiting.cases if case not in mine]
    return Group(HELD_NAME, HELD_MEANING, True, mine, waiting.failed, waiting.cut, waiting.dead), held


def _held_section(ctx: Ctx, group: Group, held: dict[str, PlanRecord]) -> Safe:
    """The findings that are held back, one table for each reason under its heading: the finding with a link to its page, its figure with its level and its basis, how sure the AIs are, the guard's
    sentence and who may know. The sentences are those of cases/brief.py HOLD_WORDS, the ones of the page of the finding and of the weekly letter."""
    parts: list[object] = [Safe("<h2>Found, and held back from a request</h2>"), paragraph(HELD_LEAD)]
    for reason, (heading, _, needs) in HOLD_WORDS.items():
        rows = []
        for case in group.cases:
            plan = held[case.case_id]
            if plan.preconditions.get(HELD) != reason:
                continue
            brief = brief_of(ctx, plan, case)
            title = title_of(brief)[1]
            kind = fmt('<span class="muted">{kind}{place}</span>', kind=brief.where.kind, place=f", resource group {brief.where.group}" if brief.where.group else "")
            stake = figure_for([brief], [cost_of(brief, case)]).monthly or 0.0
            rows.append((-stake, title, [fmt('{title}<br>{kind}', title=link(ctx.url(f"/why/{link_part(case.case_id)}"), title), kind=kind), saving_cell(ctx, case),
                                         brief.confidence.because, brief.hold.why if brief.hold else "", brief.owner.text]))
        if rows:
            ordered = [row for _, _, row in sorted(rows, key=lambda item: item[:2])]  # what is at stake first
            parts += [fmt("<h3>{heading}</h3>", heading=heading), paragraph(needs), table(f"held-{reason}", heading, HELD_HEADERS, ordered, row_header=True, quiet_caption=True)]
    return join(parts)


def _compared(tally: dict) -> Safe:
    """The findings that Meternaut made itself, by what Azure Advisor's list said of their resource when a Watch first read it so (cases/advisor.py compare): how many, and what each kind could save. It
    claims no more than that: a resource that Advisor names is not always the same change, and nobody has compared the two. Nothing when no finding of its own is counted."""
    rows = [[fmt('{name}<br><span class="muted">{meaning}</span>', name=name, meaning=meaning), f"{tally[state][0]:,}",
             f"Could save {a_year_text(tally[state][1])}" if tally[state][1] > 0 else "No saving figure."] for state, name, meaning in VIEW_ROWS if state in tally]
    if not rows:
        return Safe("")
    return join([Safe("<h2>Compared with Azure Advisor</h2>"), paragraph(VIEW_LEAD),
                 table("advisor", "Meternaut's own findings, by what Azure Advisor's list says of their resource", ["Meternaut's own findings", "Findings", "Saving a year"], rows,
                       row_header=True, quiet_caption=True), paragraph(VIEW_NOTE)])


def _gap(ctx: Ctx) -> Safe:
    """Azure Advisor's list against Meternaut, in counts and money: the resources that Advisor's cost recommendations name (a purchase names no resource), and how many of them a finding that Meternaut
    made itself is about as well. It is the check of what the AIs find, and gives the AIs nothing: Advisor's list is never an input. The kinds of resource are on the page of what was learned. Nothing when
    Advisor names no resource."""
    cases, ok = read(lambda: ctx.store.cases_recent(PER), [])
    if not ok:
        return join([Safe("<h2>Azure Advisor's list against Meternaut</h2>"), notice("error", "Advisor's list cannot be compared", "The findings cannot be read now.")])
    items, found = advisor_coverage(cases)
    if not items:
        return Safe("")
    seen = {case.resource_id.lower() for case in found}
    totals = {True: [0, 0.0], False: [0, 0.0]}
    for case in items:
        line = totals[case.resource_id.lower() in seen]
        line[0] += 1
        line[1] += advisor_monthly(ctx, case)
    rows = [[name, f"{totals[known][0]:,}", a_year_text(totals[known][1]) if totals[known][1] > 0 else "No estimate."] for known, name in ((False, "Meternaut did not find them"), (True, "Meternaut found them too"))]
    return join([Safe("<h2>Azure Advisor's list against Meternaut</h2>"),
                 paragraph(f"Advisor names {counted(len(items), 'resource')} with a cost recommendation. Meternaut found {len(found):,} of them itself. {GAP_LEAD}"),
                 table("advisor-gap", "Resources that Azure Advisor names, by whether Meternaut found them too", GAP_HEADERS, rows, row_header=True, quiet_caption=True), paragraph(GAP_NOTE)])


def savings_page(ctx: Ctx) -> Response:
    groups = [_read(ctx, *spec) for spec in GROUPS]
    held_group, held = _held_out(ctx, groups[0])
    if held_group is not None:
        groups.insert(1, held_group)
    changes, newest, failed, cut, seen = _changes(ctx)
    saved = _seen_out(groups, seen)
    if saved is not None:
        groups.insert(next(n for n, group in enumerate(groups) if group.name == "Confirmed by Cost Management") + 1, saved)
    confirmed = dict(reversed(changes))  # the newest change of a finding wins
    tally: dict = {}
    for group in groups:
        if group.added:
            _add(ctx, group, confirmed, newest, tally)
    counted_held = sum(line[2] for line in held_group.levels.values()) if held_group is not None else 0
    parts = [head("Savings found", LEAD), _tiles(groups, [brief.saving.monthly for _, brief in changes], failed, cut, counted_held)]
    if failed or any(group.failed for group in groups):
        title = "The findings cannot be read" if all(group.dead for group in groups) else "Part of the findings cannot be read"
        parts.append(notice("error", title, "Not all of the findings can be read now. Some counts and figures are missing, and some may be higher than shown."))
    headers = ["What became of it", "Findings", "Saving a year", "Findings with no saving figure"]
    parts += [table("savings", "Savings found, by what became of each finding", headers, [_row(group) for group in groups], row_header=True), _compared(tally), _gap(ctx), _longest_wait(ctx), paragraph(NOTE)]
    if held_group is not None:
        parts.append(_held_section(ctx, held_group, held))
    if ctx.principal.has("ops"):  # the page of every run is for that role alone
        parts.append(paragraph(link(ctx.url("/ops/runs"), "Every run and every finding")))
    return page(ctx, "Savings found", join(parts), current="/ops/savings", ai=True, why="your role ops or owner lets you see every saving that was found", wide=True)

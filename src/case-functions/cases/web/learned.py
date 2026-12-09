"""What Meternaut has learned, for the roles ops and owner (docs/proposals/34-playbook.md): the scoreboard that says whether the system learns, every pattern that an AI stated with what code made of it and
the buttons that decide it, what the app was given (not learned) and what the owner prefers. Only the owner uses, stops or deletes a pattern or a preference; a person with the role ops reads.
"""
from __future__ import annotations

import re

from .. import playbook
from ..models import PatternRecord, PolicyRecord, StoreError
from ..playbook import CONFIRMATION_WORDS, FLAG_WORDS, STATUS_WORDS, Scoreboard
from . import words
from .common import advisor_coverage, advisor_monthly, counted, kind_text, read
from .core import Ctx, Response, Safe, fmt, join, stamp
from .figures import a_year_text
from .layout import button, details, form, head, hidden, kpi, kpis, message_page, notice, page, paragraph, table

LEAD = ("What an AI found, stated as conditions that code can check on every resource of the same kind. What became of each pattern, what Azure Advisor names that Meternaut did not find, "
        "and what you prefer.")
WHY = "your role ops or owner lets you see what Meternaut has learned"
BACK = ("/ops/learned", "Back to what Meternaut has learned")
PURPOSE = "learned"
PATTERN_ID = re.compile(r"[0-9a-f]{12}")
POLICY_ID = re.compile(r"[0-9a-f]{12}")
WORDS = (
    "Pattern: a set of conditions on the properties and the measurements of the resources of one kind, stated by an AI with a finding.",
    "Proposed: an AI stated it. Checked on the estate: code counted the resources that fit it. In use: it runs as code. A pattern goes in use by itself once code has checked it on the estate, and you can stop it. "
    "In every run code then checks the resources of its kind that the run measured against it and opens a case for those that meet it, and no AI judges those cases. "
    "A pattern that code sent back to you does not go in use by itself: you can use it. "
    f"Stopped: you stopped it, or it was not in use and nothing changed for {playbook.EXPIRE_DAYS} days.",
    "A pattern that fits every one of the resources that it was checked on does not tell one from another: its counts say so, and you decide what that is worth.",
    "Stop keeps a pattern stopped: an AI that states it again does not turn it on. Delete removes it: an AI that states it again makes a new pattern, which goes in use by itself.",
    f"Learned: an AI stated it, it is in use and it fits at least {round(playbook.BAR_FIXTURE_RECALL * 100)} percent of the planted resources of its kind that it met.",
    "Given: a check that a person wrote. The scoreboard does not count it as learned.",
)
GIVEN_SKIP = ("advisor-cost", "investigation")  # the two detectors of the records that are not checks of the app's own
GAP_HEADERS = ["Kind of resource", "Advisor names", "Meternaut found it too", "Meternaut did not", "Advisor's estimate for those that Meternaut did not"]
GAP_LEAD = ("Azure Advisor's cost recommendations about one resource, by kind of resource, and whether a finding that Meternaut made itself is about the same resource. "
            "Advisor's list is the reference here and is not an input of the AIs. Advisor's estimate is for the change that Advisor suggests.")


def _board(ctx: Ctx, patterns: list[PatternRecord], cases: list) -> Safe:
    """The scoreboard: four tiles, each a count of the records."""
    observations, _ = read(lambda: ctx.store.observations_recent(3000), [])
    runs, _ = read(lambda: ctx.store.investigations_recent(10), [])
    items, found = advisor_coverage(cases)
    given = sum(1 for name in words.DETECTOR if name not in GIVEN_SKIP)
    board: Scoreboard = playbook.scoreboard(patterns, observations, runs, given, (len(items), len(found)), stamp(ctx.now))
    verdicts = ", ".join(f"{word} {count}" for word, count in board.verdicts if count) or "none yet"
    states = f"{board.in_use} in use, {board.waiting} not in use, {board.stopped} stopped."
    return kpis(
        kpi("Learned patterns", str(board.learned), "", f"{states} {board.confirmed} confirmed by an independent check.", good=bool(board.learned)),
        kpi("Advisor items that Meternaut's own checks found", f"{board.advisor_found} of {board.advisor_items}", "", "Items about one resource. A purchase is about a subscription and is not counted."),
        kpi("What the second review said", str(board.assessed), "resources", f"{verdicts}. {board.followups} not sure and said what was missing."),
        kpi("What an investigation costs", "no run" if board.usd_per_run is None else f"about ${board.usd_per_run:.2f}", "",
            f"Estimated from the tokens of {counted(board.runs, 'investigation')} at ${playbook.USD_PER_MILLION_TOKENS:.0f} for a million." if board.runs else "No investigation is recorded."),
        label="The scoreboard")


def _gap_section(ctx: Ctx, cases: list, ok: bool) -> list[object]:
    """What Azure Advisor names that Meternaut did not find, by kind of resource, the kinds with the most that Meternaut did not find first: where the AIs find less than Advisor's list shows. It is a check,
    never an input: nothing of it is given to an AI. Advisor's estimate is Advisor's, for the change that Advisor suggests."""
    heading = Safe("<h2>What Azure Advisor names that Meternaut did not find</h2>")
    if not ok:
        return [heading, notice("error", "Advisor's list cannot be compared", "The findings cannot be read now.")]
    items, found = advisor_coverage(cases)
    if not items:
        return [heading, paragraph("Advisor names no resource with a cost recommendation that Meternaut has read.")]
    seen = {case.resource_id.lower() for case in found}
    by_kind: dict[str, list] = {}
    for case in items:
        line = by_kind.setdefault(case.resource_type.lower(), [0, 0, 0.0])
        line[0] += 1
        if case.resource_id.lower() in seen:
            line[1] += 1
        else:
            line[2] += advisor_monthly(ctx, case)
    ordered = sorted(by_kind.items(), key=lambda item: (item[1][1] - item[1][0], -item[1][2], item[0]))
    rows = [[kind_text(kind), f"{line[0]:,}", f"{line[1]:,}", f"{line[0] - line[1]:,}", a_year_text(line[2]) if line[0] > line[1] and line[2] > 0 else "No estimate."] for kind, line in ordered]
    return [heading, paragraph(GAP_LEAD), table("advisor-gap", "Resources that Azure Advisor names, by kind, and whether Meternaut found them too", GAP_HEADERS, rows, quiet_caption=True)]


def _confirmed_text(pattern: PatternRecord) -> str:
    if not pattern.confirmed:
        return "Not confirmed by an independent check."
    return "Confirmed by " + ", ".join(CONFIRMATION_WORDS.get(how, how) for how in pattern.confirmed) + "."


def _checked_text(pattern: PatternRecord) -> str:
    text = f"Fits {pattern.hits} of the {pattern.replayed} resources that it was checked on." if pattern.replayed else "Not checked on the estate yet."
    if playbook.broad(pattern):
        text += " It fits every one, so it does not tell one from another."
    if pattern.fixture_seen:
        text += f" Fits {pattern.fixture_hits} of {pattern.fixture_seen} planted."
    return text


def _requests_text(pattern: PatternRecord) -> str:
    if not pattern.requests:
        return "No request."
    declined = sum(int(n) for n in pattern.declined.values())
    parts = [f"{pattern.requests} made", f"{pattern.approved} approved"]
    if declined:
        parts.append("declined: " + ", ".join(f"{words_of(reason)} {int(n)}" for reason, n in sorted(pattern.declined.items())))
    if pattern.undone:
        parts.append(f"{pattern.undone} undone")
    return ", ".join(parts) + "."


def words_of(reason: str) -> str:
    return {"still-needed": "still needed", "figure-wrong": "figure wrong", "handled": "already handled", "policy": "not our policy", "other": "other reason", "none": "no reason"}.get(reason, reason)


def _saving_text(pattern: PatternRecord) -> str:
    if not pattern.measured:
        return "No saving measured."
    return f"Cost Management showed ${pattern.measured_usd_month or 0:,.2f} a month for {counted(pattern.measured, 'change')}, against ${pattern.predicted_usd_month or 0:,.2f} predicted."


def _status_text(pattern: PatternRecord) -> str:
    text = STATUS_WORDS.get(pattern.status, pattern.status)
    if pattern.flag:
        text += f". Sent back to you: {FLAG_WORDS.get(pattern.flag, pattern.flag)}"
    elif pattern.status == "retired":
        text += " by you" if pattern.retired_by == "owner" else " after it expired"
    elif pattern.status == "active" and pattern.activated_by:
        text += ", on by default" if pattern.activated_by == playbook.BY_DEFAULT else f", turned on by {pattern.activated_by}"
    return text + "."


def _actions(ctx: Ctx, pattern: PatternRecord, nonce: str) -> Safe:
    """The buttons of one pattern, for the owner: they say what they do, and the one that removes the pattern for good is solid red."""
    if not (ctx.principal and ctx.principal.has("owner")):
        return Safe("")
    base = (hidden("pattern", pattern.pattern_id), hidden("nonce", nonce))
    if pattern.status == "active":
        use = form(ctx.url("/ops/learned/stop"), *base, fmt('<div class="acts">{b}</div>', b=button("Stop using this pattern", kind="secondary")))
    else:
        use = form(ctx.url("/ops/learned/use"), *base, fmt('<div class="acts">{b}</div>', b=button("Use this pattern", kind="primary")))
    delete = form(ctx.url("/ops/learned/delete"), *base, fmt('<div class="acts">{b}</div>', b=button("Delete this pattern", kind="destroy")))
    return join([use, delete])


def _pattern_rows(ctx: Ctx, patterns: list[PatternRecord], nonce: str) -> list[list[object]]:
    rows = []
    for p in patterns:
        what = fmt('{kind}<br><span class="muted">When {when}. {proposal}</span>', kind=kind_text(p.kind), when=playbook.conditions_text(p.when), proposal=playbook.PROPOSAL_WORDS.get(p.proposal, p.proposal))
        state = fmt('{status}<br><span class="muted">{source}. Stated {when}.{since}</span>', status=_status_text(p), source="Stated by an AI" if p.source == "ai" else "Given",
                    when=ctx.when(p.proposed_at, "at a time that is not recorded"),
                    since=fmt(" In use since {when}.", when=ctx.when(p.activated_at)) if p.status == "active" and p.activated_at else "")
        evidence = fmt('{checked}<br><span class="muted">{confirmed}</span>', checked=_checked_text(p), confirmed=_confirmed_text(p))
        outcome = fmt('{requests}<br><span class="muted">{saving}</span>', requests=_requests_text(p), saving=_saving_text(p))
        used = fmt("{when}{applied}", when=ctx.when(p.used_at, "Not used yet"),
                   applied=fmt('<br><span class="muted">Code applied it and found {n}.</span>', n=counted(p.applied, "resource")) if p.applied_at else "")
        rows.append([what, state, evidence, outcome, used, _actions(ctx, p, nonce)])
    return rows


PATTERN_HEADERS = ["Pattern", "State", "On the estate", "Requests and savings", "Last used", "Decide"]


def _given_rows(ctx: Ctx, cases: list) -> list[list[object]]:
    made: dict[str, int] = {}
    for case in cases:
        made[case.detector] = made.get(case.detector, 0) + 1
    return [[description, name, made.get(name, 0)] for name, description in words.DETECTOR.items() if name not in GIVEN_SKIP]


def _policy_rows(ctx: Ctx, policies: list[PolicyRecord], nonce: str) -> list[list[object]]:
    owner = bool(ctx.principal and ctx.principal.has("owner"))
    rows = []
    for policy in policies:
        shown = words.DETECTOR.get(policy.scope) or policy.scope
        action = (form(ctx.url("/ops/learned/forget"), hidden("policy", policy.policy_id), hidden("nonce", nonce),
                       fmt('<div class="acts">{b}</div>', b=button("Delete this preference", kind="destroy"))) if owner else Safe(""))
        rows.append([shown, str(policy.count), fmt("{when}", when=ctx.when(policy.at)), action])
    return rows


def learned_page(ctx: Ctx, *, banner: Safe | None = None, status: int = 200) -> Response:
    patterns, ok = read(lambda: ctx.store.patterns_all(), [])
    policies, policies_ok = read(lambda: ctx.store.policies_all(), [])
    cases, cases_ok = read(lambda: ctx.store.cases_recent(1000), [])
    owner = bool(ctx.principal and ctx.principal.has("owner"))
    nonce = ctx.nonce(PURPOSE) if owner else ""
    parts: list[object] = [head("What Meternaut has learned", LEAD)]
    if banner is not None:
        parts.append(banner)
    parts += [_board(ctx, patterns, cases), details("What the words on this page mean", *WORDS), Safe("<h2>What the AI found, as patterns</h2>")]
    if not ok:
        parts.append(notice("error", "The patterns cannot be read", "The patterns cannot be read now."))
    elif not patterns:
        parts.append(paragraph("No pattern is recorded."))
    else:
        parts.append(table("patterns", "Every pattern that an AI stated, newest change first", PATTERN_HEADERS, _pattern_rows(ctx, patterns, nonce), quiet_caption=True))
    parts += _gap_section(ctx, cases, cases_ok)
    parts.append(Safe("<h2>What you prefer</h2>"))
    if not policies_ok:
        parts.append(notice("error", "The preferences cannot be read", "The preferences cannot be read now."))
    elif not policies:
        parts.append(paragraph("No preference is recorded."))
    else:
        parts.append(table("policies", "What you answered \"It is not our policy\"", ["About", "Answers", "Last answer", "Decide"], _policy_rows(ctx, policies, nonce), quiet_caption=True))
    parts += [Safe("<h2>What the app was given</h2>"),
              paragraph("Checks that a person wrote. The scoreboard counts none of them as learned."),
              table("given", "The checks that the app was given", ["Looks for", "Check", "Findings made"], _given_rows(ctx, cases), quiet_caption=True)]
    return page(ctx, "What Meternaut has learned", join(p if isinstance(p, Safe) else paragraph(p) for p in parts), current="/ops/learned", ai=True, why=WHY, wide=True, status=status)


def _refuse(ctx: Ctx, status: int, title: str, *lines: object) -> Response:
    return message_page(ctx, status, title, *lines, back=BACK, why=WHY)


def _acting(ctx: Ctx, key: str, pattern_re: re.Pattern[str]) -> tuple[str, Response | None]:
    """The checks that every button of the page shares: the token of the form, and the id of what it is about."""
    form_data = ctx.request.form
    if not ctx.store.nonce_use(form_data.get("nonce", ""), ctx.principal.oid, PURPOSE):  # type: ignore[union-attr]
        return "", _refuse(ctx, 403, "This form cannot be used", "The form is out of date, was used already or has no token.", "Open the page again and use the form there.")
    ident = form_data.get(key, "")
    if not pattern_re.fullmatch(ident):
        return "", _refuse(ctx, 400, "The form is incomplete", "The form did not name what it is about.")
    return ident, None


def pattern_use(ctx: Ctx) -> Response:
    """The owner says that a pattern may run as code."""
    ident, refused = _acting(ctx, "pattern", PATTERN_ID)
    if refused is not None:
        return refused
    pattern, ok = read(lambda: ctx.store.pattern_get(ident), None)
    if pattern is None:
        return _refuse(ctx, 404 if ok else 503, "The pattern was not found" if ok else "The pattern cannot be read", "No pattern has this id." if ok else "The store did not answer.")
    changed = playbook.activate(pattern, ctx.principal.name, stamp(ctx.now))  # type: ignore[union-attr]
    if changed is None:
        return learned_page(ctx, banner=notice("info", "Already in use", "This pattern is in use."))
    try:
        ctx.store.pattern_put(changed)
    except StoreError:
        return _refuse(ctx, 503, "The pattern was not changed", "The store did not take the change.")
    return learned_page(ctx, banner=notice("success", "Pattern in use", f"{ctx.principal.name} said that this pattern may run as code."))  # type: ignore[union-attr]


def pattern_stop(ctx: Ctx) -> Response:
    """The owner stops a pattern: it is kept, with the count of what it did, and runs no more."""
    ident, refused = _acting(ctx, "pattern", PATTERN_ID)
    if refused is not None:
        return refused
    pattern, ok = read(lambda: ctx.store.pattern_get(ident), None)
    if pattern is None:
        return _refuse(ctx, 404 if ok else 503, "The pattern was not found" if ok else "The pattern cannot be read", "No pattern has this id." if ok else "The store did not answer.")
    changed = playbook.stop(pattern, stamp(ctx.now))
    if changed is None:
        return learned_page(ctx, banner=notice("info", "Already stopped", "This pattern is stopped."))
    try:
        ctx.store.pattern_put(changed)
    except StoreError:
        return _refuse(ctx, 503, "The pattern was not changed", "The store did not take the change.")
    return learned_page(ctx, banner=notice("success", "Pattern stopped", f"{ctx.principal.name} stopped this pattern."))  # type: ignore[union-attr]


def pattern_delete(ctx: Ctx) -> Response:
    """The owner deletes a pattern for good, with what was counted for it. An AI that states the same pattern again makes a new one, which goes in use by itself: to keep a pattern off, the owner stops it."""
    ident, refused = _acting(ctx, "pattern", PATTERN_ID)
    if refused is not None:
        return refused
    try:
        ctx.store.pattern_delete(ident)
    except StoreError:
        return _refuse(ctx, 503, "The pattern was not deleted", "The store did not take the change.")
    return learned_page(ctx, banner=notice("success", "Pattern deleted", f"{ctx.principal.name} deleted this pattern."))  # type: ignore[union-attr]


def policy_forget(ctx: Ctx) -> Response:
    """The owner deletes a preference: the answers that it rests on stay as they are."""
    ident, refused = _acting(ctx, "policy", POLICY_ID)
    if refused is not None:
        return refused
    try:
        ctx.store.policy_delete(ident)
    except StoreError:
        return _refuse(ctx, 503, "The preference was not deleted", "The store did not take the change.")
    return learned_page(ctx, banner=notice("success", "Preference deleted", f"{ctx.principal.name} deleted this preference."))  # type: ignore[union-attr]

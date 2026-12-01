"""The page of a request and what happens when a person answers it.

The page is the decision brief (brief_page.py), built from the stored records and never from a model's prose. An answer is a POST of the one form of the page, with the plan
code and a one-time token. Declining, asking, "not mine", "later" and the answer "worth acting on" of an advise plan (which changes nothing in Azure) are recorded by the
decider. Approving a change sends the person to the sign-in to Azure (Microsoft Entra), and the page that the person comes back to (`/arm/return`) shows what came of it:
the change is made right there, with the person's own token. When Azure asks for an extra sign-in check, that page is a redirect to the sign-in once more, and the page that
the person comes back to then shows what came of it. Each kind of result has a plain page of its own.

A button on a Teams card opens a GET of `card_answer` (/ok/<request>/approve, /confirm or /decline, with the plan's code and a link token: cardlinks.py). A GET changes nothing, so a link preview is
harmless: the page checks the person, the request, the code and the token, and shows a small page that sends the form of that answer by itself (one fixed script that the page's policy allows by its
hash, and a button for a browser without scripts). The form is the page's own, with the link token as its one-time token, so every check after it stays and no second page asks again.
"""
from __future__ import annotations

import re

from ..brief import PAUSED_ADVICE, Brief, called_of, heads_up_of
from ..cardlinks import PAGE_LABEL, label, read as read_link, sure_label
from ..models import ADVISE, DECLINE_REASONS, HELD, MAX_SIGNIN_PATH, REFUSED, DecideResult, PlanRecord, Readiness
from . import brief_page
from .common import brief_of, checked_brief, decisions_for, may_open, read
from .core import MAX_NOTE, Ctx, Response, Safe, clean_line, fmt, join, link_part
from .figures import risk_chip, title_of
from .home import walk
from .layout import SEND_SCRIPT, SIGNIN_ORIGIN, button, form, head, hidden, link, message_page, notice, page, paragraph, summary

REFUSED_ROLE = "Meternaut cannot take your OK on this request."
PAUSED = brief_page.PAUSED
CHANGED = "This request changed. Nothing is approved. A new message will bring the new request and its code."
CARD_WHY = "you pressed a button on a card that Meternaut sent you"
SENDING = "Your answer is being sent. If nothing happens, press the button."
STALE_BUTTON = ("It was used already, it ran out of time, or the request changed since the card was sent. Nothing was changed. "
                "The request has its own page, where you can answer it.")
# The only address that an approval may send a person to: the sign-in of Microsoft Entra, with a query that holds nothing but escaped characters. The same check holds for the
# first sign-in (`begin`) and for the second one that Azure's claims challenge asks for (the result of `finish`).
SIGNIN_ADDRESS = re.compile(re.escape(SIGNIN_ORIGIN) + rf"/[A-Za-z0-9._~%/+=&?-]{{1,{MAX_SIGNIN_PATH}}}")
STATUS = {"declined": 200, "asked": 200, "not_mine": 200, "later": 200, "acknowledged": 200, "confirmed": 200, "ran": 200, "ran_unconfirmed": 200, "running": 200, "unchanged": 200,
          "stopped": 409, "azure_refused": 403, "failed": 502, "signin_failed": 400, "step_up_failed": 400, "refused_code": 409, "refused_state": 409, "refused_role": 403,
          "refused_paused": 409, "expired": 410, "duplicate": 409, "error": 500}
WHY = "you answered a request on this page"
CONFIRM_WHY = "you asked to approve a change that cannot be undone"  # the page that asks twice before a delete
CONFIRM_WHY_REAL = "you asked to approve a change to a real resource, and every change to a real resource asks once more"  # and before a change that can be undone but changes a real resource
ANSWERS = ("approve", "decline", "ask", "not_mine", "later", "confirm")
HELD_WHERE = 'The finding stays held back until nothing holds it back any more. You find it under "Held back" on the Decisions page, and on the page Savings found.'
# What kind of news each result is, for the box that the page of the result puts its lines in: a change made is a success, an answer recorded or a change that was not needed is information, a
# check that stopped a change, a sign-in that was not completed or an answer that cannot be taken now is a warning, and a refusal or a failure of Azure is an error.
TONE = {"ran": "success", "ran_unconfirmed": "info", "running": "info", "unchanged": "info", "stopped": "warning", "azure_refused": "error", "failed": "error", "signin_failed": "warning",
        "step_up_failed": "warning", "declined": "info", "asked": "info", "not_mine": "info", "later": "info", "acknowledged": "info", "confirmed": "info", "refused_code": "warning",
        "refused_state": "warning", "refused_paused": "warning", "expired": "warning", "duplicate": "info", "error": "error"}
# The results after which the person has nothing more to do with this request, so the page offers the next request that waits for them (docs/proposals/04-the-loop.md, "Review all").
NEXT_AFTER = frozenset({"declined", "asked", "not_mine", "later", "acknowledged", "confirmed", "ran", "ran_unconfirmed", "running", "unchanged", "stopped", "azure_refused", "failed",
                        "step_up_failed", "expired"})


def _base(ctx: Ctx, plan_id: str) -> str:
    return ctx.url(f"/ok/{link_part(plan_id)}")


def _refused_role(ctx: Ctx) -> Response:
    return message_page(ctx, 403, REFUSED_ROLE, "Nothing is approved. If this request should be yours, ask the person named under About this page at the foot of this page.",
                        back=("/", "Back to the decisions"), ai=True, why="you opened a request that is not yours to answer")


def _not_found(ctx: Ctx) -> Response:
    # AGENTS.md rule 28 names this heading as the proof that a post reached the app: it changes only together with that rule.
    return message_page(ctx, 404, "I cannot find this request", "No request has this address. Nothing has changed.", back=("/", "Back to the decisions"), ai=True,
                        why="you opened an address that holds no request")


def _gate(ctx: Ctx, plan_id: str) -> tuple[PlanRecord | None, Response | None]:
    """Who may see and answer a plan: the people that `answerable` says (a person named in it, with the role approver, or the owner for advice, or a person that a step of the ladder of this advice
    was delivered to). Nobody else sees its details, and a person who may not approve a change learns nothing about which ids exist."""
    principal = ctx.principal
    plan = ctx.store.plan_get(plan_id)
    if plan is None:
        return None, (_not_found(ctx) if principal.has("approver") else _refused_role(ctx))  # type: ignore[union-attr]
    if not may_open(ctx, plan):  # type: ignore[arg-type]
        return None, _refused_role(ctx)
    return plan, None


# -- the page ------------------------------------------------------------------------------------------------------------------------------------

def render_plan(ctx: Ctx, plan: PlanRecord, *, values: dict[str, str] | None = None, errors: dict[str, str] | None = None, status: int = 200, ready: Readiness | None = None) -> Response:
    """The page of a request, for a person who may answer it. The form appears only while the request is open; the approve button is left out while changes are paused, and while a look at
    the resource shows that the change would be refused (`ready` is that look when the caller made it already, else it is made here). A person who comes from "Review all" (`?walk=1`) is
    told how many requests wait after this one."""
    values, errors = values or {}, errors or {}
    case, _ = read(lambda: ctx.store.case_get(plan.case_id), None)
    decisions, _ = read(lambda: ctx.store.decisions_of_plan(plan.plan_id), [])
    action, _ = read(lambda: ctx.store.action_get(plan.plan_id), None)
    brief = checked_brief(ctx, plan, case, action=action, decisions=decisions, answerable=True, ready=ready)
    answer = brief_page.answer_form(ctx, plan, brief, values, errors) if brief.answers else None
    named = ctx.principal.oid.lower() in {a.lower() for a in plan.approvers}  # type: ignore[union-attr]
    return brief_page.render(ctx, brief, case=case, plan=plan, action=action, decisions=decisions, answer=answer, errors=errors, status=status,
                             why="you are named as an approver of this request, and you have the role approver" if named else "the ladder of this request came to you",
                             banner=_walking(ctx, plan))


def _walking(ctx: Ctx, plan: PlanRecord) -> Safe | None:
    """The line at the top of a request that was opened from "Review all": how many more wait after it. Nothing for a request that is not open."""
    if ctx.request.query.get("walk") != "1" or plan.state != "open":
        return None
    left = len(walk(ctx, skip=plan.plan_id))
    text = (f"You are going through your requests one by one. {left} more wait{'s' if left == 1 else ''} after this one, and the next opens when you have answered this one."
            if left else "You are going through your requests one by one. This is the last one that waits for you.")
    return notice("info", "", text)


def approval_page(ctx: Ctx, plan_id: str) -> Response:
    plan, refused = _gate(ctx, plan_id)
    return refused if refused is not None else render_plan(ctx, plan)  # type: ignore[arg-type]


# -- Teams card buttons --

def _stale_button(ctx: Ctx, plan_id: str) -> Response:
    return message_page(ctx, 409, "This button cannot be used now", STALE_BUTTON, back=(f"/ok/{link_part(plan_id)}", PAGE_LABEL), ai=True, why=CARD_WHY)


def _sending(ctx: Ctx, plan: PlanRecord, brief: Brief, answer: str, sure: bool, token: str) -> Response:
    """The page that sends the form of the answer with the link's token; the button, with the word of the card, is for a browser without script."""
    _, title = title_of(brief)
    word = sure_label(called_of(plan.family)) if sure else label(brief.kind, answer, brief.act_short, brief.state == HELD, card=True)
    fields = [hidden("code", plan.code), hidden("nonce", token), hidden("decision", answer), *([hidden("confirm", "yes")] if sure else [])]
    red = brief.destroys and (sure or answer == "approve")  # solid red only for what is lost for good: a change that keeps the resource asks once more with the outlined red of a danger
    send = button(word, kind="destroy" if red else "danger" if sure else "primary" if answer in ("approve", "confirm") else "secondary")
    body = join([head(title, SENDING), form(_base(ctx, plan.plan_id), *fields, fmt('<p class="acts">{send}</p>', send=send), ident="send"), fmt("<script>{script}</script>", script=Safe(SEND_SCRIPT))])
    return page(ctx, title, body, ai=True, models=brief.models or None, why=CARD_WHY, sends=True)


def card_answer(ctx: Ctx, plan_id: str, answer: str) -> Response:
    """The page that a button on a Teams card opens (GET /ok/<request>/<answer>?code=...&token=...). It records nothing. It checks that the person may answer, that the request is open, the code, that
    the link token is this person's for this answer and code, and that the answer exists now (a switch may hold it); then it shows `_sending`. A link that fails a check says why."""
    plan, refused = _gate(ctx, plan_id)
    if refused is not None:
        return refused
    state = plan.state  # type: ignore[union-attr]
    if state != "open":
        return outcome(ctx, DecideResult(False, "expired" if state == "expired" else "refused_state", "", plan), plan_id)  # type: ignore[arg-type]
    if ctx.request.query.get("code", "").strip().upper() != plan.code:  # type: ignore[union-attr]
        return outcome(ctx, DecideResult(False, "refused_code", "", plan), plan_id)
    token = ctx.request.query.get("token", "")
    link_kept = read_link(ctx.store.nonce_peek, ctx.principal.oid, plan.plan_id, token)  # type: ignore[union-attr]
    if link_kept is None or link_kept.verb != answer or link_kept.code.upper() != plan.code:  # type: ignore[union-attr]
        return _stale_button(ctx, plan_id)
    case, _ = read(lambda: ctx.store.case_get(plan.case_id), None)  # type: ignore[union-attr]
    make = brief_of if answer == "decline" else checked_brief  # the look at the resource (cases/precheck.py) is for the answers that go on to a change
    brief = make(ctx, plan, case, decisions=decisions_for(ctx, plan), answerable=True)  # type: ignore[arg-type]
    if brief.ready is not None and brief.ready.state == REFUSED:
        # Like the page of the request: the runner would refuse the change now, so the person gets that page, which says why and has no Approve.
        return render_plan(ctx, plan, ready=brief.ready, status=409)  # type: ignore[arg-type]
    if answer not in brief.answers:
        return outcome(ctx, DecideResult(False, "refused_paused", "", plan), plan_id) if brief.held else _stale_button(ctx, plan_id)
    return _sending(ctx, plan, brief, answer, link_kept.sure, token)  # type: ignore[arg-type]


def card_approve(ctx: Ctx, plan_id: str) -> Response:
    return card_answer(ctx, plan_id, "approve")


def card_confirm(ctx: Ctx, plan_id: str) -> Response:
    return card_answer(ctx, plan_id, "confirm")


def card_decline(ctx: Ctx, plan_id: str) -> Response:
    return card_answer(ctx, plan_id, "decline")


# -- the answers ---------------------------------------------------------------------------------------------------------------------------------

def _back(ctx: Ctx, plan_id: str | None) -> tuple[str, str]:
    return (f"/ok/{link_part(plan_id)}", "Back to the request") if plan_id else ("/", "Back to the decisions")


def _no_token(ctx: Ctx, plan_id: str) -> Response:
    return message_page(ctx, 403, "This form cannot be used", "The form has no token, so it was not accepted. Nothing was changed.",
                        "Open the request again and use the buttons on its page.", back=_back(ctx, plan_id), ai=True, why=WHY)


def _call(fn) -> DecideResult:
    try:
        result = fn()
    except Exception:  # noqa: BLE001 (a decider that fails has recorded nothing that this page knows of)
        return DecideResult(False, "error", "")
    return result if isinstance(result, DecideResult) else DecideResult(False, "error", "")


def _plan_of(ctx: Ctx, result: DecideResult, plan_id: str | None) -> PlanRecord | None:
    stored, _ = read(lambda: ctx.store.plan_get(plan_id), None) if plan_id else (None, False)
    return stored or result.plan


def _called(plan: PlanRecord | None) -> str:
    """The change as a noun of a sentence ("delete", "stop", "resize"), as the family of the plan calls it; "change" when no plan is known."""
    return called_of(plan.family if plan is not None else None)


def _following(ctx: Ctx, plan_id: str | None) -> str:
    """The id of the next request that waits for this person and that they have not answered, in the order of the Decisions page: empty when there is none or when it cannot be read."""
    try:
        ids = walk(ctx, skip=plan_id or "")
    except Exception:  # noqa: BLE001 (the page of a result is shown without the next request)
        return ""
    return ids[0] if ids else ""


def _next_steps(ctx: Ctx, plan: PlanRecord | None) -> object:
    """What to do next after "worth acting on" (brief_page.next_steps), from the request and its case: nothing when the request is not known, and then the page says only what was recorded."""
    if plan is None:
        return ""
    case, _ = read(lambda: ctx.store.case_get(plan.case_id), None)
    return brief_page.next_steps(brief_of(ctx, plan, case, ladder=False), heads_up_of(plan, ctx.now, answered=True, case=case))


def outcome(ctx: Ctx, result: DecideResult, plan_id: str | None) -> Response:
    """Every kind of result as a plain page. A refusal says that nothing changed; a change says that it was made with the person's own permissions; an approval that found nothing to
    change says that nothing was changed."""
    kind = result.kind if result.kind in STATUS else "error"
    status = STATUS[kind]
    back = _back(ctx, plan_id)
    following = _following(ctx, plan_id) if kind in NEXT_AFTER else ""

    def show(title, *lines, back_to=back, after=""):
        if following:  # the person has more requests waiting: the next one is the main button, and the way back is a link under the words
            lines, back_to = (*lines, paragraph(link(ctx.url(back_to[0]), back_to[1]))), (f"/ok/{link_part(following)}?walk=1", "Next request")
        return message_page(ctx, status, title, *lines, back=back_to, ai=True, why=WHY, kind=TONE.get(kind, "info"), after=after)

    text = clean_line(result.message)[:400]
    history = paragraph(link(ctx.url("/history"), "See the history"))
    if kind == "ran":
        return show("The change was made", text or "Done.",
                    "It was made with your own permissions: Azure's Activity Log shows your name as the person who made it. Meternaut holds no right of its own to change Azure.",
                    history)
    if kind == "ran_unconfirmed":
        called = _called(_plan_of(ctx, result, plan_id))
        return show(f"The {called} was accepted", text or f"Azure accepted the {called}.", "Meternaut looks again in a few minutes and records what it finds. It was made with your own permissions.")
    if kind == "running":
        return show("The change is being made", text or "Azure accepted the change and is still making it.",
                    "Meternaut reads the resource again in a few minutes and records what it finds. It was made with your own permissions, and it is not made a second time.", history)
    if kind == "unchanged":
        return show("Nothing was changed", text or "Nothing was changed.",
                    "The resource was already as the request asks, so Meternaut wrote nothing, and no saving is claimed for this approval.", history)
    if kind == "stopped":
        plan = _plan_of(ctx, result, plan_id)
        if plan is None:
            after = "Nothing was changed. Open the request to see where it stands."
        elif plan.state == "open":
            after = ("Nothing was changed. The request is still open: you can decline it, decide later, or ask or tell. "
                     "When what stopped the change is put right, this page offers the change again.")
        else:
            after = "Nothing was changed. The request is closed. A new request is made when Meternaut finds the resource again."
        return show("The change was not made", text or "Meternaut did not make the change.", after)
    if kind == "azure_refused":
        return show("Azure refused the change", text or "Azure refused the change.",
                    "Meternaut holds no right of its own: the change is made with your permissions. If you should be able to make it, ask whoever manages access to this resource group.")
    if kind == "failed":
        return show("The change failed", text or "The change failed.", "Look at the resource in Azure before anything is tried again.")
    if kind == "signin_failed":
        return show("The sign-in to Azure was not completed", text or "Nothing is approved.", "The request stays open. Open it again to try again.")
    if kind == "step_up_failed":
        return show("The extra sign-in check was not completed", text or "The extra sign-in check that Azure asked for was not completed. The change was not made.",
                    "Nothing was changed. The request is closed.")
    if kind == "declined":
        plan = _plan_of(ctx, result, plan_id)
        if plan is not None and plan.family == ADVISE:
            return show("Recorded: not worth it", "Recorded. Nothing was changed. The request is closed.", history)
        return show("Declined", "Declined. Nothing has changed. The request is closed.", history)
    if kind == "acknowledged":
        return show("Recorded: worth acting on", "Recorded. Nothing was changed in Azure.", history, after=_next_steps(ctx, _plan_of(ctx, result, plan_id)))
    if kind == "confirmed":
        return show("Recorded: you confirmed the request", "Recorded with your name. Nothing was changed. A second person has to approve it. The change then runs with their own permissions.", history)
    if kind == "asked":
        plan = _plan_of(ctx, result, plan_id)
        until = paragraph(HELD_WHERE) if plan is not None and plan.state == HELD else paragraph("The request stays open.")
        return show("Recorded: your words", "Recorded with your name. It approves nothing, and Meternaut does not answer yet.", until)
    if kind == "later":
        plan = _plan_of(ctx, result, plan_id)
        where = HELD_WHERE if plan is not None and plan.state == HELD else "The request stays in your list. If nobody answers it, it goes on to the next person."
        return show("Noted", f"Noted. Nothing is approved and nothing has changed. {where}", back_to=("/", "Back to the decisions"))
    if kind == "not_mine":
        plan = _plan_of(ctx, result, plan_id)
        if plan is not None and (plan.preconditions or {}).get(HELD):
            after = "The finding is not brought up again for a month."
        elif plan is not None and plan.family == "advise":
            after = "The request goes on to the next person."
        else:
            after = "The request goes back to finding the right owner."
        return show("Recorded: not yours", f"Recorded. Nothing is approved. {after}", back_to=("/", "Back to the decisions"))
    if kind == "refused_code":
        return show("This request changed", CHANGED)
    if kind == "refused_state":
        return show("This request cannot take an answer", text or "This request is not open for an answer now. It may be answered or taken back. Nothing has changed.")
    if kind == "refused_role":
        return _refused_role(ctx)
    if kind == "refused_paused":
        plan = _plan_of(ctx, result, plan_id)
        if plan is not None and plan.family == ADVISE:
            return show("Meternaut is paused", PAUSED_ADVICE)
        return show("Changes are paused", PAUSED)
    if kind == "expired":
        return show("This request was taken back", "Meternaut took this request back, so it cannot be answered. Nothing has changed.")
    if kind == "duplicate":
        return show("Already answered", "You answered this request already. Your first answer stands, and nothing has changed.")
    return show("Meternaut could not take your answer", text or "The approval service did not answer.", "Open the request again to see where it stands.")


def _post(ctx: Ctx, plan_id: str) -> tuple[PlanRecord | None, str, Response | None]:
    """The checks that every answer shares. Returns the plan, the token and a page when the answer is refused here."""
    plan, refused = _gate(ctx, plan_id)
    if refused is not None:
        return None, "", refused
    nonce = ctx.request.form.get("nonce", "")
    if not nonce:
        return None, "", _no_token(ctx, plan_id)
    return plan, nonce, None


def _to_sign_in(ctx: Ctx, location: str, plan_id: str | None) -> Response:
    """To the sign-in of Microsoft Entra: the address is taken only if it is the one that an approval may send a person to, whatever made it."""
    if not isinstance(location, str) or not SIGNIN_ADDRESS.fullmatch(location):
        # The delegate builds this address from its settings. A page that is told to send the person anywhere else refuses: the policy of the page would stop only a browser
        # that checks a redirect after a form post.
        return outcome(ctx, DecideResult(False, "error", ""), plan_id)
    return Response(303, {"Location": location, "Cache-Control": "no-store"}, b"")


def _begin(ctx: Ctx, plan_id: str, nonce: str) -> Response:
    """Approving: the person is sent to the sign-in to Azure. Nothing is recorded yet, and nothing changes: the approval is made when the person comes back."""
    form_data = ctx.request.form
    try:
        begun = ctx.services.delegate.begin(ctx.principal, plan_id, form_data.get("code", ""), nonce, form_data.get("note", ""),  # type: ignore[arg-type]
                                            ctx.request.headers.get("x-ms-client-principal-name", ""))
    except Exception:  # noqa: BLE001 (nothing was recorded that this page knows of)
        return outcome(ctx, DecideResult(False, "error", ""), plan_id)
    if begun.refusal is not None or not begun.location:
        return outcome(ctx, begun.refusal or DecideResult(False, "error", ""), plan_id)
    return _to_sign_in(ctx, begun.location, plan_id)


def confirm_page(ctx: Ctx, plan: PlanRecord, brief: Brief, code: str, nonce: str, note: str) -> Response:
    """The second step before a change that cannot be undone, or that changes a real resource (`Brief.confirm`): what would be lost, who does it and with whose rights, and two buttons, of which the safe one is the main one. Nothing is
    recorded and nothing is changed until the person confirms here and then signs in to Azure. The form carries what the first form carried (the plan code, the one-time token and the
    note) and the word that says that the person saw this page."""
    called = called_of(plan.family)
    _, title = title_of(brief)
    back = ctx.url(f"/ok/{link_part(plan.plan_id)}")
    yes = button(f"Yes, {called} it", name="decision", value="approve", kind="destroy" if brief.destroys else "danger")  # solid red only for what is lost for good
    answer = form(back, hidden("code", code), hidden("nonce", nonce), hidden("note", note), hidden("confirm", "yes"),
                  fmt('<div class="acts"><a class="btn primary" href="{back}">No, go back</a>{yes}</div>', back=back, yes=yes))
    rows = [(name, value) for name, value in brief_page.consequences(brief) if name not in ("Undo", "What could go wrong")]  # the notice says both
    place = f" in resource group {brief.where.group}" if brief.where.group else ""
    named = f", subscription {brief.where.subscription_name or brief.where.subscription}" if (brief.where.subscription_name or brief.where.subscription) else ""
    real = brief.undo.reversible and brief.confirm  # a change that can be undone and changes a real resource: the words say what is true, and the old words stay for what cannot be undone
    # The lead says that a real resource changes, so the notice under it is titled by what it holds (the risk) and does not say it again; the line of the footer says why this person sees the page, and it is true of each kind.
    body = join([head("Confirm this change", "This changes a real resource. Nothing is changed until you confirm here." if real else "This change cannot be undone. Nothing is changed until you confirm here."),
                 paragraph(fmt("<strong>{title}</strong>", title=title if title.endswith((".", "!", "?")) else f"{title}.")),  # the title has its own line and ends it: a heading with a colon in it and a title with one made two
                 notice("warning", "What could go wrong" if real else "This cannot be undone", brief.risk.text, paragraph(risk_chip(brief.risk.level))), summary(rows),
                 fmt('<p class="m">{where}</p>', where=f"This is the {brief.where.noun} {brief.where.name}{place}{named}."),
                 answer])
    return page(ctx, f"Confirm this change: {title}", body, ai=True, models=brief.models or None, why=CONFIRM_WHY_REAL if real else CONFIRM_WHY)


def _answer(ctx: Ctx, plan: PlanRecord, nonce: str, decision: str) -> Response:
    """One answer of the form, after the checks that every answer shares. A change is approved at the sign-in to Azure, and one that cannot be undone, or that changes a real resource, asks once more
    first; every other answer is the decider's."""
    plan_id = plan.plan_id
    form_data = ctx.request.form
    note, reason = form_data.get("note", ""), form_data.get("reason", "")
    if len(note) > MAX_NOTE:
        return render_plan(ctx, plan, values={"note": note, "reason": reason}, errors={"note": f"The note has {len(note)} characters. The most is {MAX_NOTE}."}, status=400)
    if decision == "ask" and not note:
        return render_plan(ctx, plan, values={"note": note, "reason": reason}, errors={"note": "Write your question, your objection or what to remember."}, status=400)
    if reason and reason not in DECLINE_REASONS:
        return render_plan(ctx, plan, values={"note": note}, errors={"reason": "Choose one of the reasons in the list."}, status=400)
    if decision == "approve" and plan.family != ADVISE:
        if form_data.get("confirm") != "yes":
            case, _ = read(lambda: ctx.store.case_get(plan.case_id), None)
            brief = checked_brief(ctx, plan, case, decisions=decisions_for(ctx, plan), answerable=True)
            if brief.ready is not None and brief.ready.state == REFUSED:
                # The page that this person pressed Approve on is older than the look: the checks of the runner would refuse the change now. They are not sent to the sign-in to Azure for it.
                return render_plan(ctx, plan, ready=brief.ready, status=409)
            if "approve" in brief.answers and (not brief.undo.reversible or brief.confirm):  # a request that cannot be approved now (paused, closed) is refused by `begin`, in its own words
                return confirm_page(ctx, plan, brief, form_data.get("code", ""), nonce, note)
        return _begin(ctx, plan_id, nonce)
    return outcome(ctx, _call(lambda: ctx.services.decider.decide(ctx.principal, plan_id, decision, form_data.get("code", ""), nonce, note, reason)), plan_id)  # type: ignore[arg-type]


def approval_decide(ctx: Ctx, plan_id: str) -> Response:
    plan, nonce, refused = _post(ctx, plan_id)
    if refused is not None:
        return refused
    decision = ctx.request.form.get("decision", "")
    if decision not in ANSWERS:
        return message_page(ctx, 400, "Choose an answer", "The form did not say which answer you chose. Nothing was recorded.", back=_back(ctx, plan_id), ai=True, why=WHY)
    return _answer(ctx, plan, nonce, decision)  # type: ignore[arg-type]


def arm_return(ctx: Ctx) -> Response:
    """Where the sign-in to Azure sends the person back to. The approval is recorded and the change is made here, with the person's own token.

    When Azure asks for an extra sign-in check, the answer is a redirect to the sign-in of Microsoft Entra once more (the kind step_up, with its address), through the same
    check as the first one. Anything else is the page of what came of it."""
    result = _call(lambda: ctx.services.delegate.finish(ctx.principal, ctx.request.query))  # type: ignore[arg-type]
    plan_id = result.plan.plan_id if result.plan is not None else None
    if result.kind == "step_up" or result.location:
        if result.kind == "step_up" and result.location:
            return _to_sign_in(ctx, result.location, plan_id)
        return outcome(ctx, DecideResult(False, "error", ""), plan_id)
    return outcome(ctx, result, plan_id)


def approval_ask(ctx: Ctx, plan_id: str) -> Response:
    """The older address of the question: the same answer as the button of the form."""
    plan, nonce, refused = _post(ctx, plan_id)
    return refused if refused is not None else _answer(ctx, plan, nonce, "ask")  # type: ignore[arg-type]


def approval_not_mine(ctx: Ctx, plan_id: str) -> Response:
    """The older address of "not mine": the same answer as the button of the form."""
    plan, nonce, refused = _post(ctx, plan_id)
    return refused if refused is not None else _answer(ctx, plan, nonce, "not_mine")  # type: ignore[arg-type]

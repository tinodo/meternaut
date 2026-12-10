"""What the AI looked at, for the roles ops and owner: the latest investigation as its two AIs left it, and which kinds of resource its tools read (docs/proposals/23).

It shows what the app kept of each investigation (cases/activity.py): no name, tag, id or amount of money; the labels that the AI used inside a run (r1, r53) stay as written. It changes nothing.
The one exception is the Research Ledger (`research_page`), the private record of one inquiry for the role ops: it names the resources that the AI looked at, shows the settings and measurements that the tools returned of them, and gives the sum, added up by code, of the charge that the question is about.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from ..brief import BASIS_WORDS, plain, without_ids
from ..models import INVESTIGATION_TOUCHES, KEPT_INVESTIGATIONS, InvestigationRecord
from . import words
from .common import counted, kind_text, read
from .core import Ctx, Response, Safe, fmt, join
from .layout import head, items, kpi, kpis, link, message_page, notice, nowrap, page, paragraph, quoted, table

EARLIER = 10
WHY = "your role ops or owner lets you see what the AI looked at"
LEAD = "The AI's own account of its latest investigation: what it looked at, what it concluded and what became of its findings."
LABELS = "Labels such as r1 and r53 stand for a resource inside that run only. This page does not say which resource they were."
LIMITS = ('The phrases are the AI\'s own claims. "Looked at" means that a tool read the kind of resource, not that the AI judged all of it. '
          "A run from before this page existed was not recorded, which is not the same as nothing.")
KINDS = ("A kind of resource is a type that Azure gives to a resource. The estate has the kinds that the cost lines and the tools showed. They are in the order of what each cost in "
         "the last 30 days, the dearest first, and no amount is shown. \"Looked at\" means that a tool read that kind in the last investigation, not that the AI judged all of it.")
NOT_RECORDED = "Not recorded for earlier runs"
NO_KINDS = "No kind of resource is known for this run: no cost line was read and no tool showed a resource."
STARTED = {"timer": "the daily timer", "request": "a person or a tool that asked for a run"}
# How the Investigator's run ended: the word of the tile, and what it means.
ENDS = {"answered": ("It gave its answer", "It gave its answer within its limits."), "time": ("Its time ran out", "Its time for tool calls ran out, so it was told to answer with what it had."),
        "calls": ("Its calls ran out", "It used all its tool calls, so it was told to answer with what it had."),
        "tokens": ("Its tokens ran out", "The tokens that it was allowed ran out, so it was told to answer with what it had."),
        "refused": ("It was not allowed to run", "A safeguard around the agents did not let it run, or stopped it."),
        "empty": ("It had nothing to look at", "No resource of its kinds was listed, so it was not asked."),
        "failed": ("It failed", "It gave no answer that could be read.")}
BEATS = ("The AI looked at the estate in parts, one after the other. Code chose the parts by what each kind of resource cost in the last 30 days, the dearest first, and no amount is shown. "
         "Each part is a short session of its own, with its own tool calls, seconds and tokens, and the lines of the bill that no resource owns can be a part too.")
STOPS = {"tokens": "its token limit was used up", "switch": "a switch that holds the agents is pulled", "refusals": "too many of its tool calls were refused"}
VERDICTS = {"agree": "Agrees", "disagree": "Disagrees", "unsure": "Is not sure"}
# What became of the resources of a finding (the words of cases/approvals.py for a request that was held back). `managed` is a request that was made, with the warning that an automation manages the resource.
# `automation` is what the runs before that said of such a resource, which they held back: the records of those runs are shown as they were.
FATES = {"request": "a request was made", "person": "left for a person, no request yet", "dropped": "dropped, no change is suggested", "nothing": "held back, nothing to say",
         "automation": "held back, managed by an automation", "managed": "a request was made; an automation manages the resource", "unchecked": "held back, not checked who changed it",
         "impact": "held back, impact not checked", "own": "held back, one of Meternaut's own parts"}
LEFT = {"unknown": "that no tool showed", "unproven": "with no measurement that proves it", "repeated": "that an earlier finding has", "guarded": "held back by a guard",
        "recent": "judged lately", "capped": "beyond the cap of one run", "small": "in a finding that together costs too little to open a case"}


def _text(value: object, limit: int = 300) -> str:
    """Text that an AI wrote, as one safe line with no id: never trusted, escaped where it is put in."""
    return plain(without_ids("" if value is None else str(value)), limit)


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _of(record: InvestigationRecord) -> str:
    """How many of the kinds of resource that the estate is known to have the tools read: "12 of 41"."""
    return f"{_count(record.looked)} of {_count(record.known)}"


def _tiles(record: InvestigationRecord | None) -> Safe:
    if record is None:
        gone = "No investigation is recorded yet."
        return kpis(kpi("Looked at in the last run", "—", "", gone), kpi("Findings kept", "—", "", gone), kpi("Stopped because", "—", "", gone), label="The latest investigation")
    if record.known:
        looked = kpi("Looked at in the last run", _of(record), "kinds of resource", f"A tool read {_count(record.looked)} of the {counted(_count(record.known), 'kind')} of resource that the estate is known to have.")
    else:
        looked = kpi("Looked at in the last run", "—", "", NO_KINDS)
    if record.answered:
        kept = sum(1 for found in record.findings if found.get("kept"))
        found_tile = kpi("Findings kept", f"{kept} of {len(record.findings)}", "findings", f"The checks of code kept {kept} of the {len(record.findings)} findings that the AI wrote.")
    else:
        found_tile = kpi("Findings kept", "—", "", "The AI gave no answer that code could read, so there is no finding to check.")
    word, meaning = ENDS.get(record.end, ENDS["failed"])
    used = f"It made {record.calls} of the {record.max_calls} tool calls that it was allowed and used {record.seconds} of the {record.max_seconds} seconds."
    why = f" {STOPS[record.stop].capitalize()}." if record.end == "refused" and record.stop in STOPS else ""
    unread = " Its answer could not be read." if not record.answered and record.end in ("time", "calls", "tokens") else ""
    return kpis(looked, found_tile, kpi("Stopped because", word, "", f"{used} {meaning}{why}{unread}"), label="The latest investigation")


def _how(ctx: Ctx, record: InvestigationRecord) -> Safe:
    phrases = [_text(phrase, 100) for phrase in record.examined]
    body: list[object] = [paragraph(fmt("The investigation began {when}, started by {trigger}. The first AI was {first} and the second AI was {second}.", when=ctx.when(record.at),
                                        trigger=STARTED.get(record.trigger, "a source that was not recorded"), first=_text(record.investigator, 60) or "not recorded",
                                        second=_text(record.skeptic, 60) or "not recorded"))]
    body += [quoted("Written by the AI", items(phrases)), paragraph(LABELS)] if phrases else [paragraph("The AI wrote no phrase about what it examined in this run.")]
    return join(body)


def _fates(found: dict) -> Safe:
    fates = found.get("fates") if isinstance(found.get("fates"), dict) else {}
    left = found.get("left") if isinstance(found.get("left"), dict) else {}
    lines = [f"{counted(_count(n), 'resource')}: {FATES.get(name, 'not known')}" for name, n in fates.items()]
    gone = ", ".join(f"{counted(_count(n), 'resource')} {LEFT[name]}" for name, n in left.items() if name in LEFT and _count(n))
    if not found.get("kept"):
        lines.append("Dropped: no resource of it was left" + (f" ({gone})" if gone else ""))
    elif gone:
        lines.append(f"Left out: {gone}")
    return join((fmt("{line}", line=line) for line in lines), "<br>") if lines else Safe("Not recorded")


def _second(found: dict) -> Safe:
    if not found.get("kept"):
        return Safe("Not asked: the finding was dropped before it")
    if found.get("by") == "pattern":
        return Safe("Not asked: a pattern that is in use found it")
    doubts = [_text(doubt, 120) for doubt in (found.get("doubts") if isinstance(found.get("doubts"), list) else [])]
    return fmt("{verdict}{doubts}", verdict=VERDICTS.get(found.get("verdict"), "Gave no verdict"), doubts=fmt("<br>{list}", list=items(doubts)) if doubts else "")


def _finding(found: dict) -> list[object]:
    basis = BASIS_WORDS.get(found.get("basis"), "Another reason") if found.get("basis") else "No reason that code could read"
    proposal = words.recommendation_word(found.get("proposal")).lower() if found.get("proposal") else "none"
    sure = found.get("sure")
    says = fmt('{says}<br><span class="muted">{basis}. Proposal: {proposal}.{code}</span>{note}', says=_text(found.get("says")) or "The AI wrote no sentence.", basis=basis, proposal=proposal,
               code=" Found by a pattern that is in use. Written by code, not by the AI." if found.get("by") == "pattern" else "",
               note=fmt('<br><span class="muted">Code: {note}</span>', note=_text(found.get("note"), 160)) if found.get("note") else "")
    resources = _count(found.get("resources"))
    return [says, f"{sure:.2f}" if isinstance(sure, (int, float)) and not isinstance(sure, bool) else "none", str(resources) if found.get("kept") else f"{resources} listed", _second(found), _fates(found)]


def _findings(record: InvestigationRecord) -> Safe:
    if not record.findings:
        return paragraph("The AI wrote no finding." if record.answered else "There is no finding: the AI gave no answer that code could read.")
    parted = bool(record.beats)
    rows = [([("Pattern" if found.get("by") == "pattern" else str(_count(found.get("beat"))))] if parted else []) + _finding(found) for found in record.findings]
    more = [paragraph(f"The record has room for {len(record.findings)} findings. {_count(record.more)} more were written, and they are not listed here.")] if _count(record.more) else []
    return join([paragraph("The sentences of the first column were written by the AI.") if not parted else paragraph("The sentences of the second column were written by the AI."),
                 table("findings", "Findings of the last run", (["Part"] if parted else []) + ["What it says", "How sure (0 to 1)", "Resources", "The second AI", "What became of it"], rows), *more])


def _beats(record: InvestigationRecord) -> Safe:
    """One row for each part that the AI looked at: its kinds, what it used and how it ended, how many of its kinds its tools read, how many findings it wrote and what it said that it examined."""
    rows = []
    for beat in record.beats:
        kinds = [kind_text(str(kind)) for kind in (beat.get("kinds") if isinstance(beat.get("kinds"), list) else [])]
        if beat.get("billing"):
            kinds.append(Safe("the lines of the bill that no resource owns"))
        if _count(beat.get("more")):
            kinds.append(Safe(counted(_count(beat.get("more")), "more kind")))
        said = [_text(phrase, 100) for phrase in (beat.get("says") if isinstance(beat.get("says"), list) else [])]
        rows.append([str(_count(beat.get("n"))), join(kinds, ", ") if kinds else Safe("—"), f"{_count(beat.get('calls'))} of {_count(beat.get('max_calls'))}", str(_count(beat.get("seconds"))),
                     f"{_count(beat.get('tokens')):,}", ENDS.get(beat.get("end"), ENDS["failed"])[0], f"{_count(beat.get('looked'))} of {len(beat.get('kinds') or [])}" if beat.get("kinds") else "—",
                     str(_count(beat.get("found"))), join((fmt("{phrase}", phrase=phrase) for phrase in said), "<br>") if said else Safe("—")])
    return join([paragraph(BEATS), table("beats", "The parts that the AI looked at, in order", ["Part", "Kinds of resource", "Tool calls", "Seconds", "Tokens", "Stopped because", "Kinds looked at", "Findings",
                                                                                              "What the AI said it examined"], rows)])


def _kinds(record: InvestigationRecord) -> Safe:
    known, looked = _count(record.known), _count(record.looked)
    if not known:
        return paragraph(NO_KINDS)
    parts: list[object] = [paragraph(KINDS)]
    if not record.subs_costed:
        parts.append(paragraph("No cost was read in US dollars, so the kinds are in the order of their names."))
    elif record.subs_costed < record.subs:
        parts.append(paragraph(f"The order rests on the cost of {record.subs_costed} of {record.subs} subscriptions."))
    done = [[kind_text(str(k[0])), ", ".join(INVESTIGATION_TOUCHES[x] for x in str(k[1]) if x in INVESTIGATION_TOUCHES)] for k in record.kinds if isinstance(k, (list, tuple)) and len(k) == 2]
    for table_id, title, count, rows, headers in (("looked", "Looked at", looked, done, ["Kind of resource", "What the tools did"]),
                                                  ("unread", "Not looked at", max(0, known - looked), [[kind_text(str(k))] for k in record.unread], ["Kind of resource"])):
        parts.append(paragraph(f"{title}: {count} of {counted(known, 'kind')}." + (f" The {len(rows)} dearest are shown." if count > len(rows) else "")))
        if rows:
            parts.append(table(table_id, f"{title}: kinds of resource, the dearest first", headers, rows, row_header=True))
    return join(parts)


def _earlier(ctx: Ctx, records: list[InvestigationRecord], unrecorded: list) -> Safe:
    lines = sorted([(r.at, r) for r in records] + [(run.started_at, run) for run in unrecorded], key=lambda line: line[0], reverse=True)[:EARLIER]
    if not lines:
        return paragraph("No earlier investigation is recorded.")
    rows: list[list[object]] = []
    for _, line in lines:
        if isinstance(line, InvestigationRecord):
            kept = sum(1 for found in line.findings if found.get("kept"))
            rows.append([nowrap(ctx.when(line.at)), f"{line.calls} of {line.max_calls}", f"{kept} of {len(line.findings)}" if line.answered else "none: no answer",
                         _of(line) if line.known else "not known", ENDS.get(line.end, ENDS["failed"])[0]])
        else:
            rows.append([nowrap(ctx.when(line.started_at)), NOT_RECORDED, "—", "—", "—"])
    return table("earlier", f"The {EARLIER} investigations before the latest, newest first", ["Started", "Tool calls", "Findings kept", "Kinds looked at", "Stopped because"], rows)


def activity_page(ctx: Ctx) -> Response:
    records = ctx.store.investigations_recent(KEPT_INVESTIGATIONS)  # a store that cannot be read is the fault page of the router: "Meternaut cannot reach its records"
    runs, runs_ok = read(lambda: ctx.store.runs_recent(KEPT_INVESTIGATIONS * 2), [])
    latest = records[0] if records else None
    recorded = {record.run_id for record in records}
    unrecorded = [run for run in runs if run.investigated and run.run_id not in recorded]
    parts: list[object] = [head("What the AI looked at", LEAD), _tiles(latest)]
    newer = [run for run in unrecorded if latest is not None and run.started_at > latest.at]
    if newer:
        parts.append(notice("warning", "The newest investigation was not recorded", fmt("It began {when}. What follows is from the latest one that is recorded.", when=ctx.when(newer[0].started_at))))
    if not runs_ok:
        parts.append(notice("error", "The runs cannot be read", "The runs cannot be read now, so a run with no record is not listed."))
    if latest is not None:
        if latest.end in ("failed", "refused") and latest.note:
            parts.append(notice("warning", "It did not finish", _text(latest.note, 200)))
        parts += [Safe("<h2>What the AI looked at and concluded</h2>"), _how(ctx, latest), *([Safe("<h2>The parts that the AI looked at</h2>"), _beats(latest)] if latest.beats else []),
                  Safe("<h2>Findings of the last run</h2>"), _findings(latest), Safe("<h2>Which kinds of resource the AI looked at</h2>"), _kinds(latest)]
    else:
        parts.append(notice("info", "", "No investigation is recorded yet. An investigation that ran before this page existed was not recorded."))
    parts += [Safe("<h2>Earlier runs</h2>"), _earlier(ctx, records[1:], unrecorded), Safe("<h2>What this page cannot tell</h2>"), paragraph(LIMITS)]
    if ctx.principal.has("ops"):  # the page of every run is for that role alone
        parts.append(paragraph(link(ctx.url("/ops/runs"), "Every run and every finding")))
    return page(ctx, "What the AI looked at", join(parts), current="/ops/activity", ai=True, why=WHY, wide=True)


RESEARCH_STATES = {
    "investigated": "The Investigator read resource evidence and returned an answer. This does not establish what drove the charge.",
    "no-question": "The saved bill did not yield a question.",
    "unattributed": "The charge could not be tied to a supported resource in scope.",
    "invalid-snapshot": "The billing checkpoint or its scope did not validate.",
    "snapshot-stale": "The billing evidence was too old to start an inquiry.",
    "scope-unavailable": "The app could not confirm what it was allowed to read.",
    "resources-not-observed": "The resources billed for the selected charge were not observed.",
    "inventory-unavailable": "The scoped inventory could not be read.",
    "meter-unresolved": "Cost Management did not resolve the selected meter's name. No model was called.",
    "agent-unavailable": "The safeguards did not admit an existing Investigator version.",
    "agent-failed": "The Investigator did not finish in the time and service limits available.",
    "agent-answer-unreadable": "The Investigator did not return a readable answer.",
    "agent-budget": "The Investigator stopped at the inquiry's response or token budget.",
    "no-evidence-read": "The Investigator answered without completing an evidence read.",
}
RESEARCH_READS = {
    "estate_overview": "Overview of the estate", "list_resources": "List of the resources of a type", "metric_names": "Available usage measurements", "metric_summary": "Recorded usage",
    "measure": "Recorded usage across a type", "cost_lines": "Cost lines", "advisor_items": "Azure Advisor items", "paid_features": "Paid plans and features", "describe": "Resource settings",
    "data_volume": "Volume of data written", "data_readers": "What reads the data", "data_writers": "What writes the data", "children": "Parts kept inside a resource",
    "metric_split": "Usage split by one dimension", "commitments": "How the cost was paid for", "cost_history": "Cost day by day", "cost_meters": "Charges meter by meter",
    "price_alternatives": "List prices of the alternatives", "neighbors": "What a resource refers to and what refers to it", "profile": "The whole picture of a few resources",
    "changes": "Age and last change", "surroundings": "What is around a resource", "signals": "What the bill, the logs, the alerts and the parent's usage show of a resource",
    "recall_knowledge": "What the documentation was read to say"}
RESEARCH_WHY = {"malformed": "The idea was not well formed.", "unknown-handle": "It named a resource that no tool had shown.", "no-citations": "It cited no measurement.",
                "citation-mismatch": "The numbers it cited did not match what the tools returned.",
                "no-usage-unconfirmed": "It claimed that nothing uses the resource, but no measurement that code could confirm backs that claim."}
RESEARCH_ORIGIN = {"billed": "Billed for this charge", "found": "Found by the AI"}


def _amount(value: object) -> str:
    """A figure that code worked out, with two decimals and a thousands separator; '' when it is not a plain number."""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return ""
    return f"{number:,.2f}" if number.is_finite() else ""


def _measured(value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "no data"
    return f"{value:,}" if isinstance(value, int) else f"{value:,.2f}"


def _shown(value: object) -> str:
    """A value that a tool showed: a flag, a number, a word, or a few of them."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return _measured(value)
    if isinstance(value, list):
        return ", ".join(_shown(item) for item in value[:3])
    return _text(value, 60)


def _billed(entry: dict) -> str:
    """The charge that the question is about, as code added it up from the saved bill."""
    amount, currency = _amount(entry.get("billedCost")), entry.get("currency")
    if not amount or not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        return ""
    return (f"Billed in the period: {amount} {currency} for this meter, on {_count(entry.get('resourceCount'))} resources and {_count(entry.get('cellCount'))} billing lines. "
            "Source: Cost Management actual cost, added up by code.")


def _who(entry: dict) -> str:
    return f"{_text(entry.get('name'), 80) or 'a resource'} ({_text(entry.get('type'), 80)})"


def _calls(reads: object) -> list[list[object]]:
    """One row for each call that the AI made, in order: which tool, what it asked, how long the tool took and whether it answered."""
    rows: list[list[object]] = []
    for number, entry in enumerate(reads[:40] if isinstance(reads, list) else [], 1):
        if isinstance(entry, dict) and isinstance(entry.get("tool"), str):
            took = entry.get("seconds")
            rows.append([number, RESEARCH_READS.get(entry["tool"]) or _text(entry["tool"], 40), _text(entry.get("asked"), 160),
                         f"{took:g}" if isinstance(took, (int, float)) and not isinstance(took, bool) and took >= 0 else "",
                         "Answered" if entry.get("answered") is True else "Not answered"])
    return rows


def _settings(sample: object) -> list[list[object]]:
    """One row for each setting that the tools showed of each resource that the AI looked at."""
    rows: list[list[object]] = []
    for entry in sample[:14] if isinstance(sample, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("facts"), dict):
            continue
        who, origin = _who(entry), RESEARCH_ORIGIN.get(entry.get("origin"), "")
        if entry.get("cited") is True:
            origin += ", named in an idea" if origin else "Named in an idea"
        shown = list(entry["facts"].items())[:30]
        rows.extend([who, origin, _text(name, 96), _shown(value)] for name, value in shown)
        if not shown:
            rows.append([who, origin, "No setting was shown", ""])
    return rows


def _sampled(sample: object) -> list[list[object]]:
    """One row for each measurement that the tools showed of each resource that the AI looked at."""
    rows: list[list[object]] = []
    for entry in sample[:14] if isinstance(sample, list) else []:
        if not isinstance(entry, dict):
            continue
        who = _who(entry)
        measured = [item for item in entry.get("measurements", []) if isinstance(item, dict)][:8] if isinstance(entry.get("measurements"), list) else []
        if not measured:
            rows.append([who, "No measurement was read", "", "", ""])
        for item in measured:
            days, with_data = item.get("days"), item.get("daysWithData")
            rows.append([who, _text(item.get("metric"), 80), _measured(item.get("total")), _text(item.get("unit"), 24),
                         f"{_count(with_data)} of {_count(days)}" if days is not None and with_data is not None else "unknown"])
    return rows


def _held(entry: dict) -> Safe:
    """An idea that the AI wrote and that code held: its words, the resources that it names and what code could check of it."""
    about = [f"{_text(item.get('name'), 80)} ({_text(item.get('type'), 80)})" for item in entry.get("about", [])[:6] if isinstance(item, dict)] if isinstance(entry.get("about"), list) else []
    checked = {True: "Code confirmed every measurement that it cited against what the tools returned.",
               False: "Code could not confirm this with a measurement that it cited, so a person has to judge it."}.get(entry.get("confirmed"), "")
    return notice("warning", "AI hypothesis, not a recommendation", _text(entry.get("hypothesis"), 500), *([paragraph("About: " + "; ".join(about))] if about else []),
                  *([paragraph(checked)] if checked else []))


def research_page(ctx: Ctx, request_id: str) -> Response:
    agenda, result = ctx.store.research_get(request_id)
    if agenda is None and result is None:
        return message_page(ctx, 404, "Research record not found", "No research record was found for this request.", back=("/ops", "Back to operations"))
    title = "Research Ledger"
    parts = [head(title, "What Meternaut picked and checked in a read-only inquiry. Nothing on this page is an approval or a saving.")]
    if agenda is not None:
        period = agenda.get("period", {})
        if isinstance(period, dict) and period.get("first") and period.get("last"):
            parts.append(paragraph(f"Billing period: {_text(period['first'], 16)} to {_text(period['last'], 16)}."))
        selected = agenda.get("selected")
        if isinstance(selected, list) and selected and isinstance(selected[0], dict):
            selected_entry = selected[0]
            parts.extend((notice("info", "Question selected", _text(selected_entry.get("question"))), paragraph(_text(selected_entry.get("why")))))
            billed = _billed(selected_entry)
            if billed:
                parts.append(paragraph(billed))
    if result is None:
        parts.append(notice("warning", "No final result recorded", "The inquiry may still be running or may have stopped before it could save the result."))
    else:
        state = result.get("state")
        explanation = RESEARCH_STATES.get(state, "") if isinstance(state, str) else ""
        parts.append(paragraph(explanation or "This record did not include a recognized result."))
        if result.get("forcedAnswer") is True:
            parts.append(paragraph("The AI reached the inquiry's budget and was asked to write its answer from what it had already read."))
        label = result.get("meterLabel")
        if isinstance(label, dict) and isinstance(label.get("name"), str):
            parts.append(paragraph(f"Meter name from Cost Management: {_text(label['name'], 120)}."))
        reads = _calls(result.get("reads"))
        if reads:
            parts.append(table("research-reads", "What the AI asked of its tools, in order", ["Step", "Tool", "What it asked", "Seconds", "Result"], reads))
        if isinstance(result.get("failure"), str) and result["failure"]:
            parts.append(notice("warning", "What stopped the AI, in the words of the service", _text(result["failure"], 300)))
        settings = _settings(result.get("sample"))
        if settings:
            parts.append(table("research-settings", "The settings that the tools showed of the resources that the AI looked at", ["Resource", "Where it came from", "Setting", "Value"], settings))
        sampled = _sampled(result.get("sample"))
        if sampled:
            parts.append(table("research-sample", "What the tools measured of the resources that the AI looked at, over the days shown",
                               ["Resource", "Measurement", "Total", "Unit", "Days with data"], sampled))
        if result.get("trimmed") is True:
            parts.append(paragraph("Some detail of what the tools showed was left out of this record to fit the space that it has."))
        examined = [_text(phrase, 100) for phrase in result.get("examined", [])[:12] if isinstance(phrase, str)] if isinstance(result.get("examined"), list) else []
        if examined:
            parts.append(notice("info", "What the AI says it examined (its own words, not checked by code)", items(examined)))
        if result.get("policy") is not None:
            parts.append(paragraph("The policy check could not establish whether an exact change would be permitted."))
        notes = result.get("notes")
        if isinstance(notes, list):
            parts.extend(_held(entry) for entry in notes if isinstance(entry, dict))
        dropped = [[_text(entry.get("summary"), 300) or "No summary", _text(entry.get("proposal"), 24) or "not given", RESEARCH_WHY.get(entry.get("why"), "It was not held.")]
                   for entry in result.get("dropped", [])[:8] if isinstance(entry, dict)] if isinstance(result.get("dropped"), list) else []
        if dropped:
            parts.append(table("research-dropped", "Ideas that the AI wrote and that were not held (its words, not checked by code)", ["What it wrote", "Kind", "Why it was not held"], dropped))
        if isinstance(result.get("tokens"), int) and not isinstance(result.get("tokens"), bool):
            parts.append(paragraph(f"The AI used {_count(result['tokens']):,} model tokens in this inquiry."))
        parts.append(paragraph("No change is ready. Workload requirements, the exact change, net cost, and comparison with Azure Advisor need separate proof."))
    return page(ctx, title, join(parts), current="/ops/activity", ai=True, why="your ops role lets you read this private inquiry")

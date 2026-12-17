"""The History: one line of the app's telemetry for each step, `meternaut_event ` and one compact JSON object.

The workbook (environment/cases/history.workbook.json) and tools/cases-check.py read these lines. A line never holds a secret, a key,
a token or an e-mail address: every line passes through the redactor, and a line that is too long is shortened, not split.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from collections import Counter
from typing import Callable, Iterable

EVENT_PREFIX = "meternaut_event "
VERSION = 1
MAX_LINE = 8000
KINDS = ("run.started", "run.note", "lead.found", "case.started", "case.step", "case.result", "run.finished", "run.failed")
# The lines of the loop that follows a case: a plan, the change and its check, a message, and a finding that was held back because it cannot say what to look at (cases/upkeep.py). The tools
# that read a run's History know the kinds above only.
LOOP_KINDS = ("plan.created", "signin.started", "signin.stepup", "signin.failed", "approval.recorded", "action.started", "action.finished", "action.verified", "mail.result", "mail.record",
              "tick.result", "case.held", "case.released", "case.verified", "plan.revived", "plan.approvers", "plans.truncated", "escalation.step", "escalation.cursor", "escalation.off")
# The lines of the investigation (cases\investigate.py): its start, one line for each beat when the estate was looked at in beats (cases/beats.py), one line for each tool call that ran (and for the first few
# that were refused), one line for each finding and its end. The cases that it opens end in `case.result`, as every case does.
INVESTIGATION_KINDS = ("investigation.started", "investigation.beat", "investigation.call", "investigation.finding", "investigation.finished")
# The lines of the Study (cases\study.py): its start, a note, one line for each claim that code kept and its end.
STUDY_KINDS = ("study.started", "study.note", "study.claim", "study.finished")
# The lines of the job `ready` (cases\ready.py): one for each agent and its end. Typed values only: one of the three agent names, a version number, 12 hex digits of the lock and words of closed lists.
READY_KINDS = ("agents.ready", "agents.ready.finished")
# The lines of the test of the way to Teams (cases/offers.card_test): one for each step (token, create, send, update) and one at the end: the step, whether it worked, the HTTP status, the number of an error
# of Microsoft Entra, the error code word of Teams (letters alone), one word for why not and, for a refusal, `detail`: Teams' message, only when it is plain words (cases/teamsbot.DETAIL: no digit, slash or at-sign;
# a name or a host name in letters can still pass). Private History only: tools/teams-check.py never prints it, and real cards write no such line.
TEAMS_KINDS = ("teams.test.step", "teams.test.finished")
# One line for each try that reaches the public price list (cases/toolbox.py, cases/prices.py): the service, the product and the region as the platform names them, the HTTP status (0 when no answer came), the
# milliseconds that the try took and, for a 429 that said how long to wait, `retryAfter` in seconds. No address, id or name of an estate; the pass rate of the list is the share of the tries with status 200.
PRICE_KINDS = ("prices.read",)
SHADOW_KINDS = ("shadow.started", "shadow.finished", "shadow.skipped")
RESEARCH_KINDS = ("research.started", "research.finished", "research.skipped")
# The lines of the reset (cases\reset.py): its start, one line for each table that it looked at, and its end. Counts and words of a closed list only: no name and no text of a finding.
RESET_KINDS = ("reset.started", "reset.table", "reset.finished")

LOGGER = logging.getLogger("meternaut.history")

# The texts of a line, in the order in which they are cut and, when that is not enough, dropped.
TEXTS = ("summary", "note", "reason", "recommendation")
END_KINDS = ("run.finished", "run.failed")  # a note that came more than once in a run is told once more, with its count, just before one of these


def collapse(notes: Iterable[str]) -> list[str]:
    """The notes of a run, each once, in the order in which it first came, and `x N` after a note that came N times: the same sentence 50 times (one for each resource) is one note with its count."""
    counts: dict[str, int] = {}
    for text in notes:
        counts[text] = counts.get(text, 0) + 1
    return [text if count == 1 else f"{text} x {count}" for text, count in counts.items()]


def _fit(event: dict) -> str:
    """The line, shortened when it is too long: the objections go first, then each long text is cut to 200 characters, then the texts go."""
    line = _render(event)
    if len(line) <= MAX_LINE:
        return line
    event = dict(event)
    event.pop("objections", None)
    steps = [None] + [(key, True) for key in TEXTS] + [(key, False) for key in TEXTS]
    for step in steps:
        if step:
            key, cut = step
            if cut and isinstance(event.get(key), str) and len(event[key]) > 200:
                event[key] = event[key][:197] + "..."
            elif not cut:
                event.pop(key, None)
        line = _render(event)
        if len(line) <= MAX_LINE:
            return line
    return _render({k: event[k] for k in ("v", "ts", "runId", "requestId", "type") if k in event})


def _render(event: dict) -> str:
    return EVENT_PREFIX + json.dumps(event, separators=(",", ":"), ensure_ascii=True)


class History:
    def __init__(self, run_id: str, request_id: str | None, clock: Callable[[], dt.datetime], redact: Callable[[str], str],
                 logger: logging.Logger = LOGGER) -> None:
        self.run_id, self.request_id, self.clock, self.redact, self.logger = run_id, request_id, clock, redact, logger
        self.counts: Counter[str] = Counter()  # the lines written so far, by kind
        self.said: Counter[str] = Counter()  # the notes of the run so far, by their text: a note that comes again is counted and not written again
        self.told: set[str] = set()  # the notes that came more than once and whose count was written at the end

    def emit(self, kind: str, **fields: object) -> dict:
        if kind not in KINDS + LOOP_KINDS + INVESTIGATION_KINDS + STUDY_KINDS + READY_KINDS + TEAMS_KINDS + PRICE_KINDS + SHADOW_KINDS + RESEARCH_KINDS + RESET_KINDS:
            raise ValueError(f"{kind} is not a kind of History line")
        event = {"v": VERSION, "ts": self.clock().strftime("%Y-%m-%dT%H:%M:%SZ"), "runId": self.run_id, "requestId": self.request_id, "type": kind, **fields}
        if kind == "run.note" and isinstance(fields.get("note"), str):
            self.said[fields["note"]] += 1  # type: ignore[index]
            if self.said[fields["note"]] > 1:  # type: ignore[index]
                return event  # the same note again: it is counted, and told with its count when the run ends
        elif kind in END_KINDS:
            for text, count in list(self.said.items()):
                if count > 1 and text not in self.told:
                    self.told.add(text)
                    self.emit("run.note", note=f"{text} x {count}")
        self.logger.info(self.redact(_fit(event)))
        self.counts[kind] += 1
        return event

    def lines(self, prefix: str = "") -> int:
        """How many lines this History has written, of the kinds that start with `prefix`: `lines("investigation.")` counts the lines of the investigation."""
        return sum(count for kind, count in self.counts.items() if kind.startswith(prefix))

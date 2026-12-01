"""The control message: one Watch now, started by the deployment workflow.

The message sits in the Storage queue of the app's host storage account. It carries the job name and a request id and nothing else, so it cannot choose a scope, a model, a
budget or a detector. A message that is older than 15 minutes (by the time the queue says that it was inserted), names another job or has no valid request id is refused and the
History says so; a refusal is an answer, so the message is consumed and does not go back to the queue. The Functions host base64-decodes the message text before it gets here. The job
`teams-card-test` (cases/offers.card_test) sends one test card to the owner through the bot and replaces it with a closing card, and writes only plain outcomes to the History. The job `ready`
(cases/ready.py) makes the stored version of each agent from the lock and calls no model.
The job `billing-shadow` only reads billing evidence and puts its checkpoints in a separate table. A redelivery of that job only reads its saved result, even if the message is stale.
The job `research-shadow` has a billing checkpoint id as well, resolved by the Operator. It starts no Watch, and redelivery only reads the research result.
The jobs `reset-count` and `reset-clear` (cases/reset.py) carry a job and a request id and nothing else. The first only counts what the second would clear; the second copies each row that it clears to
a table of the day and then deletes it. A reset costs no model call, and one that was begun is never begun again by a redelivery: the owner starts a new one.
A function that raises is tried again, five times in all (the first try included), and the message then goes to the poison queue of the same name with the suffix -poison
(https://learn.microsoft.com/azure/azure-functions/functions-bindings-storage-queue-trigger, "Poison messages"). The host also hands a message over again when the run that had it was cut off. A Watch or a
Study costs money, so a message that the queue says it has handed over before (`dequeue_count` above 1) is refused and recorded, whatever its age: the run that had it was begun, and a new one is started by hand.
The card test and the job `ready` cost no model call, so the count does not hold them; the job makes the same versions again, and finds them made.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import uuid
from typing import Callable

from .events import History
from .ready import run_ready
from .redact import Redactor
from .reset import JOB_CLEAR as RESET_CLEAR_JOB, JOB_COUNT as RESET_COUNT_JOB, run_reset
from .research import JOB as RESEARCH_JOB, run_research
from .roles import clean_text
from .run import run_watch, utc_now
from .shadow import JOB as SHADOW_JOB, run_shadow
from .study import run_study

JOB = "watch"
STUDY_JOB = "study"  # one Study now (cases/study.py), started by the same message: the job name and the request id, and nothing that chooses a scope, a model or a budget
READY_JOB = "ready"  # the three agents made ready from the lock (cases/ready.py): the same two fields, so nothing chooses an agent, a model or a version, and it calls no model
TEAMS_JOB = "teams-card-test"  # one test card to the owner through the bot, replaced at once by a closing card (cases/offers.card_test): no recipient is in the message either
STALE_SECONDS = 900
REQUEST_ID = re.compile(r"^[0-9a-f]{32}$")
CHECKPOINT_JOBS = (SHADOW_JOB, RESEARCH_JOB)
RESET_JOBS = (RESET_COUNT_JOB, RESET_CLEAR_JOB)  # clear the requests that nobody answered, the cases that stand on none that stays and the record of the runs (cases/reset.py), or only count them


def refuse(reason: str, request_id: str | None, clock: Callable[[], dt.datetime]) -> None:
    History(uuid.uuid4().hex, request_id, clock, Redactor()).emit("run.failed", reason=reason)


def handle_message(message, clock: Callable[[], dt.datetime] = utc_now, run: Callable[..., object] = run_watch, study: Callable[..., object] = run_study,
                   teams: Callable[[str], object] | None = None, ready: Callable[..., object] = run_ready, shadow: Callable[..., object] = run_shadow,
                   research: Callable[..., object] = run_research, reset: Callable[..., object] = run_reset) -> bool:
    """Reads one control message and starts the run. Returns whether a run was started."""
    try:
        document = json.loads(message.get_body().decode("utf-8"))
    except (ValueError, AttributeError, UnicodeDecodeError):
        refuse("the control message is not JSON", None, clock)
        return False
    request_id = document.get("requestId") if isinstance(document, dict) else None
    if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
        refuse("the control message has no valid request id", None, clock)
        return False
    job = document.get("job")
    if job not in (JOB, STUDY_JOB, READY_JOB, TEAMS_JOB, *CHECKPOINT_JOBS, *RESET_JOBS):
        refuse(f"the control message names a job that the app does not know: {clean_text(document.get('job'), 40)}", request_id, clock)
        return False
    inserted = getattr(message, "insertion_time", None)
    delivered = getattr(message, "dequeue_count", None)
    redelivered = type(delivered) is int and delivered > 1
    if job == SHADOW_JOB and document.keys() != {"job", "requestId"}:
        refuse("the shadow check takes only a job and a request id", request_id, clock)
        return False
    if job in RESET_JOBS and document.keys() != {"job", "requestId"}:
        refuse("the reset takes only a job and a request id", request_id, clock)
        return False
    billing = document.get("billingRequestId")
    if job == RESEARCH_JOB and (document.keys() != {"job", "requestId", "billingRequestId"} or not isinstance(billing, str) or not REQUEST_ID.fullmatch(billing)):
        refuse("research needs only a request id and a valid billing checkpoint id", request_id, clock)
        return False
    if job not in (TEAMS_JOB, READY_JOB, *CHECKPOINT_JOBS) and redelivered:
        # The host hands a message over again when the run that had it was cut off (a recycled worker, the time of the function) and not deleted. A Watch or a Study that was begun costs money, so it is
        # never begun again: the owner starts a new one.
        refuse(f"the control message was delivered {delivered} times: a run that was begun is never begun again, because each run costs money; start a new one", request_id, clock)
        return False
    if isinstance(inserted, dt.datetime) and not (job in CHECKPOINT_JOBS and redelivered):
        if inserted.tzinfo is None:
            inserted = inserted.replace(tzinfo=dt.timezone.utc)
        if (clock() - inserted).total_seconds() > STALE_SECONDS:
            refuse("stale control message", request_id, clock)
            return False
    if job == SHADOW_JOB:
        shadow(request_id, checkpoint_only=redelivered, clock=clock)
        return True
    if job == RESEARCH_JOB:
        research(request_id, billing, checkpoint_only=redelivered, clock=clock)
        return True
    if job in RESET_JOBS:
        reset(job, request_id, clock=clock)
        return True
    if job == TEAMS_JOB:
        from .offers import card_test  # only this message needs the cards
        (teams or (lambda request: card_test(os.environ, request, clock=clock)))(request_id)
        return True
    (ready if job == READY_JOB else study if job == STUDY_JOB else run)("control", request_id)
    return True

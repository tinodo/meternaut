"""The interface of a family of change, and what every family shares.

A family is one kind of change on one or more kinds of resource (AGENTS.md rule 26 (a)). It has its own plan text, its own re-check right before it acts, its own call to Azure, its own
check afterwards and its own test. The registry (registry.py) holds them; the runner and the approval loop know the interface and nothing of any one family.

The interface, in the order that a change goes through it:

- `matches(resource_type)` and `selects(recommendation)`: which resources and which recommendations of a finding lead to this family. A model's recommendation only selects among the
  families that match; it never makes a plan, and it supplies no parameter of one.
- `facts(env, lead, located)`: what code reads to write the plan (with the reader's token, and only for a resource that passed both gates): typed values, each checked against a pattern.
- `plan(case, lead, facts, located, gates)`: the fields of the plan that the family decides, written by code from the facts and the cost lines: a title (a verb, an object and a place), what
  changes, what could go wrong, how to undo it, the saving with its basis, the target (the parameters of the change) and the preconditions (the facts that are read again).
- `recheck(env, plan)`: right before the change, with the approver's token, read the resource and its locks again and stop unless every precondition still holds. A page takes the same look
  with the app's reader before it offers Approve (cases/precheck.py), so that it never offers a change that this check would refuse.
- `write(env, plan, located)`: the one call, made once. Its method and address are in calls.py, the api-version is the one that Microsoft's page for the call shows.
- `verify(env, plan)`: read the resource and say whether the change took effect: done, still being made, failed or not known. It makes no write, so the timer can run it with the reader's token.
- `words`: what the decision brief shows for a plan of this family (the headline, the change, what is read again, the risk, the undo) is not a method of the family: it is in words.py, which
  holds no way to reach Azure, so that the page, the letter and the card need no special case for any family and the brief can read it without loading the rest.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Callable

from ..costs import money
from ..http import HttpError, Refused, Response
from ..models import CaseRecord, PlanRecord
from ..roles import clean_text
from . import words
from .azure import Azure
from .calls import ARM_HOST, LOCKS_API, NAME, RESOURCE_ID, Call, Kind
from .gates import ChangeScope, Gates

ETAG = re.compile(r'(?:W/)?"[\x21\x23-\x7e]{0,190}"')  # an entity tag as a header carries it: quoted, in printable ASCII, so that a hostile answer cannot put anything else in a header


class Stop(Exception):
    """A check that fails before the change: the text says which, in plain words, as the end of a sentence ("Meternaut did not change the disk: <text>"), and nothing has been changed.

    `kind` is `stopped`, or `azure_refused` when Azure refused a read. `unread` says that the check could not be made at all (a read failed, or Azure answered with something that cannot be used),
    which is not a refusal: what a page that looks before it offers Approve makes of it is "not known", and never "the change cannot be made"."""

    def __init__(self, message: str, kind: str = "stopped", *, unread: bool = False) -> None:
        super().__init__(message)
        self.kind = kind
        self.unread = unread


class Unreadable(Exception):
    """What a plan needs could not be read, or is not as a plan needs it: the text says why in plain words, and no plan of a change is made (the advise plan asks a person instead)."""


@dataclass(frozen=True)
class Env:
    """What a family works with: the calls (with a token), the places and the mark that a change may be made on, the do-not-touch notes (a person's third gate) and the clock (a family that
    reads a measurement of the last days needs the day). `kept` is what a family writes down at its write for the checks that come after it, in the same request or later (the runner keeps it
    in the action and gives it back): nothing of it is trusted but as data, and an old family keeps nothing."""

    azure: Azure
    gates: Gates
    do_not_touch: Callable[[], set[str]] = lambda: set()
    clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.timezone.utc)
    kept: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Located:
    """The resource of a plan, found in a scope: the scope, the kind of resource and its name."""

    scope: ChangeScope
    kind: Kind
    name: str

    @property
    def path(self) -> str:
        return self.kind.path(self.scope, self.name)

    def url(self, suffix: str = "", query: str = "", api: str | None = None) -> str:
        extra = f"&{query}" if query else ""
        return f"https://{ARM_HOST}{self.path}{suffix}?api-version={api or self.kind.api}{extra}"


@dataclass(frozen=True)
class Planned:
    """What a family decides about a plan. The rest of the record (the ids, the approvers, the times, the digest) is the same for every family and is made by the approval loop."""

    title: str
    what_changes: str
    could_go_wrong: str
    undo: str
    evidence: str
    target: dict
    preconditions: dict
    saving_usd_month: float | None = None


@dataclass(frozen=True)
class Verdict:
    """What a read after the change shows: `done`, `pending` (the change is being made), `failed` (Azure says that it did not work), or `unknown` (what is shown is not what the plan
    wanted and not a failure either). `text` is a plain sentence of code; `evidence` is what was read, as typed values."""

    state: str
    text: str
    evidence: dict = field(default_factory=dict)


def sentence(text: str) -> str:
    """A sentence that ends in a full stop, whatever it ended in."""
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else text + "."


def skeptic_sentence(case: CaseRecord) -> str:
    """What the second AI said, as one sentence of code: how many objections it raised."""
    count = len(case.objections)
    return f"The second review raised {count} objection{'s' if count != 1 else ''}. They are in the notebook." if count else "The second review raised no objection."


def subscription_words(lead: object) -> str:
    """The subscription of a request as the plan says it: its display name when it was read (Arm.subscription_name), else the first eight characters of its id. A person reads a name before an id."""
    return clean_text(getattr(lead, "subscription_name", "") or "", 80) or str(getattr(lead, "subscription_id", ""))[:8]


NOT_MEASURED = "Not measured yet: the saving, which cost lines confirm after the change."
JUDGED_ROLES = "Judged: two AI roles running on different models agree."
JUDGED_AGENTS = "Judged: the Investigator proposed it, the Skeptic agreed, and code checked again the numbers that the Investigator cited."
JUDGED_ROLES_DOUBTED = "Judged: two AI roles running on different models, and the second one {said}."
JUDGED_AGENTS_DOUBTED = "Judged: the Investigator proposed it, the Skeptic {said}, and code checked again the numbers that the Investigator cited."
DOUBTS = {"unsure": "was not sure", "disagree": "did not agree", "none": "was not asked"}  # what the second AI said when it did not agree, or that it was not asked (CaseRecord.learned["skeptic"])


def per_day_check(before_30d: float | None, after_total: float, days_after: int, what: str) -> tuple[bool, str, float | None]:
    """What the cost lines after a change that lowers a cost without ending it say: the daily rate after against the daily rate before. Confirmed when it is lower; the saving that it
    shows is the difference over thirty days. `after_total` is the cost of the whole days after the day of the change, `days_after` how many they are. A resource that still bills has
    some cost in them: a total of nothing means that its lines are not in yet, and is never a confirmation (the runner does not even ask the family then)."""
    if before_30d is None or before_30d <= 0 or days_after <= 0:
        return False, "Not confirmed: there are no cost lines from before the change to compare with.", None
    if after_total <= 0:
        return False, f"Not confirmed: there is no cost line of {what} after the day of the change to compare with yet.", None
    before_day, after_day = before_30d / 30, after_total / days_after
    if after_day < before_day:
        saved = round((before_day - after_day) * 30, 2)
        return True, f"Confirmed: the cost lines of {what} after the day of the change are lower: {money(after_day)} a day against {money(before_day)} before.", saved
    return False, f"Not confirmed: the cost lines of {what} after the day of the change are {money(after_day)} a day against {money(before_day)} before.", None


def evidence_text(lead: object, observed: str, case: CaseRecord | None = None) -> str:
    """What the plan rests on, in three parts: what code read (`observed`), who judged it, and what is not measured yet. The judges differ by where the finding came from. A finding that the
    second AI did not agree with, and that a person asked to act on (cases/approvals.py reoffer), says so: its words are never "agreed" then."""
    learned = case.learned if case is not None and isinstance(case.learned, dict) else {}
    skeptic = learned.get("skeptic")
    said = DOUBTS.get(skeptic) if isinstance(skeptic, str) else None
    if getattr(lead, "detector", "") == "investigation":
        judged = JUDGED_AGENTS_DOUBTED.format(said=said) if said else JUDGED_AGENTS
    else:
        judged = JUDGED_ROLES_DOUBTED.format(said=said) if said else JUDGED_ROLES
    return f"Observed now: {observed} {judged} {NOT_MEASURED}"


def locate(resource_id: str, gates: Gates, kinds: tuple[Kind, ...]) -> Located:
    """The resource of an id, found in a scope and of one of these kinds. Raises Stop when the id is not one that may be changed."""
    found = RESOURCE_ID.fullmatch(resource_id or "")
    if found is None:
        raise Stop("the request names a resource that is not in the one resource group, subscription and kind that a change may be made on")
    subscription, group, provider, collection, name = found.groups()
    scope = gates.scope_of(subscription, group)
    kind = next((k for k in kinds if k.provider.lower() == provider.lower() and k.collection.lower() == collection.lower()), None)
    if scope is None or kind is None or not re.fullmatch(NAME, name):
        raise Stop("the request names a resource that is not in the one resource group, subscription and kind that a change may be made on")
    return Located(scope, kind, name)


def read_answer(env: Env, located: Located, suffix: str = "", query: str = "") -> tuple[dict, str] | None:
    """The resource as Azure shows it now and its ETag (the header, else the `etag` of the body, else empty); None when Azure says that it does not exist. Raises Stop when the person may not
    read it or it cannot be read."""
    try:
        answer = env.azure.get(located.url(suffix, query))
        data = answer.json()
    except HttpError as error:
        if error.status == 404:
            return None
        if error.status in (401, 403):
            raise Stop(refusal(error, "read the resource"), "azure_refused") from error
        raise Stop(f"the resource could not be read ({error.status or 'no answer'})", unread=True) from error
    except Refused as error:
        raise Stop("the app may not read this resource", unread=True) from error
    if not isinstance(data, dict):
        raise Stop("Azure answered with something that is not a resource", unread=True)
    tag = next((value for name, value in answer.headers.items() if str(name).lower() == "etag"), None)
    if tag is None:  # the etag of the body is a bare string at some providers: a header carries it in quotes
        tag = next((value for name, value in data.items() if str(name).lower() == "etag"), "")
        tag = f'"{tag}"' if isinstance(tag, str) and tag and not tag.startswith(('"', 'W/"')) else tag
    return data, tag.strip() if isinstance(tag, str) and ETAG.fullmatch(tag.strip()) else ""


def read_resource(env: Env, located: Located, suffix: str = "", query: str = "") -> dict | None:
    """The resource as Azure shows it now; None when Azure says that it does not exist. Raises Stop when the person may not read it or it cannot be read."""
    found = read_answer(env, located, suffix, query)
    return None if found is None else found[0]


class Family:
    """One family of change. A subclass sets the class attributes and the methods that differ; the gates, the re-check and the reads are here."""

    name: str = ""
    summary: str = ""  # what the family does, as the console says it: "delete an unattached managed disk"
    kinds: tuple[Kind, ...] = ()
    recommendations: tuple[str, ...] = ()
    detectors: tuple[str, ...] = ()  # the older detectors whose leads this family takes (they stay only for waste that Meternaut plants itself)
    deletes: bool = False  # the change removes the resource: a resource that is not there is the aim, not a fault
    real: bool = False  # the family changes the owner's real resources, held by the owner's line and the list of real groups (gates.py) and not by the planted gates (`change-setting`)
    gate: str = "why_not_real"  # for a real family: the method of Gates that says whether the owner's line and list let it act (registry.acts_on)
    reads_to_plan: bool = False  # a plan needs facts that code reads from Azure first (a delete of an unattached disk or address needs none: the lead says it)
    does: str = "delete the resource"  # what the change does, for the words of a refusal: "Azure refused to delete the resource ..."
    read_query: str = ""  # asked for with the re-check's read (a machine's power state is in its instance view)

    @property
    def called(self) -> str:
        """The change as a noun of a sentence ("The delete was refused or failed ..."): the family's own word in words.py, where the brief reads it too."""
        return words.SHOWN[self.name].called

    @property
    def cost_ends(self) -> bool:
        """Whether the change ends the cost of the resource (a delete, a stop), so that no cost line after it is the aim. A resize or a change of tier only lowers the cost: the resource still
        bills, so a missing cost line after it means that the line is not in yet. The flag is in words.py, where the brief reads it too."""
        return words.SHOWN[self.name].cost_ends

    # -- which resources and which findings ------------------------------------------------------------------------------------------------------------------

    def matches(self, resource_type: str) -> bool:
        return (resource_type or "").lower() in {kind.type for kind in self.kinds}

    def selects(self, recommendation: str | None) -> bool:
        return (recommendation or "") in self.recommendations

    def locate(self, resource_id: str, gates: Gates) -> Located:
        """The resource of an id, found in a scope and of a kind of this family. Raises Stop when the id is not one that this family may change."""
        return locate(resource_id, gates, self.kinds)

    # -- the facts and the plan ------------------------------------------------------------------------------------------------------------------------------

    def facts(self, env: Env, lead: object, located: Located) -> dict:
        """What code reads to write the plan. The default reads nothing: the lead already says what the plan needs. Raises Unreadable."""
        return {}

    def needs_reads(self, lead: object) -> bool:
        """Whether the plan needs facts that code reads from Azure first."""
        return self.reads_to_plan

    def plan(self, case: CaseRecord, lead: object, facts: dict, located: Located, gates: Gates) -> Planned | str:
        """The plan as the family writes it, or the plain reason why there is none."""
        raise NotImplementedError

    def saving(self, case: CaseRecord, lead: object, facts: dict) -> float | None:
        """What the change is worth a month, from the cost lines of the case, or None. Never a model's figure."""
        return case.saving_usd_month if case.cost_usd_30d else None

    # -- the re-check -----------------------------------------------------------------------------------------------------------------------------------------

    def check_state(self, env: Env, plan: PlanRecord, located: Located, resource: dict) -> None:
        """The checks that are the family's own, on the resource as it is now. Raises Stop."""
        raise NotImplementedError

    def already(self, plan: PlanRecord, resource: dict) -> str:
        """A sentence that says that the end state that the plan wants holds already (so nothing is changed and the change is done), or an empty text."""
        return ""

    def recheck(self, env: Env, plan: PlanRecord) -> tuple[Located, dict | None]:
        """Reads the resource again and checks everything the plan states. Returns where it is and the resource, or None when it is gone already. Raises Stop when a check fails.

        This is the one look that the runner takes right before a change (with the approver's token) and that a page takes before it offers Approve (with the app's reader, cases/precheck.py):
        it makes no call but reads, so the same checks stand behind both. Its words are those of a person: they end the sentence "Meternaut did not change the disk: ..."."""
        located = self.locate(plan.resource_id, env.gates)
        pre = plan.preconditions if isinstance(plan.preconditions, dict) else {}
        if pre.get("family") != plan.family or str(pre.get("resourceGroup", "")).lower() != located.scope.group.lower() or str(pre.get("resourceType", located.kind.type)).lower() != located.kind.type:
            raise Stop("the details of the request do not fit the resource that it names")
        resource = self.read(env, located)
        if resource is None:
            return located, None
        if str(resource.get("id", "")).lower() != plan.resource_id.lower():
            raise Stop("Azure answered with another resource than the one in the request")
        tags = resource.get("tags") if isinstance(resource.get("tags"), dict) else {}
        tag = str(pre.get("tag", ""))
        if not tag or not any(str(k).lower() == tag.lower() and str(v).strip() for k, v in tags.items()):
            noun = words.noun_of(located.kind.type)
            raise Stop(f"it no longer carries the test tag {tag}, so it cannot be told apart from a real {noun}" if tag else "the request does not name the tag that marks what Meternaut planted")
        why = env.gates.why_not_planted(tags, located.kind.type, located.name)
        if why is not None:
            raise Stop(why)
        self.check_state(env, plan, located, resource)
        if str(plan.resource_id).lower() in env.do_not_touch():
            raise Stop("a person marked the resource do-not-touch after the request was made")
        if self.locked(env, located):
            raise Stop("the resource or its resource group has a management lock")
        return located, resource

    def read(self, env: Env, located: Located, suffix: str = "", query: str = "") -> dict | None:
        """The resource as Azure shows it now; None when Azure says that it does not exist. Raises Stop when the person may not read it or it cannot be read."""
        return read_resource(env, located, suffix, query or self.read_query)

    def locked(self, env: Env, located: Located) -> bool:
        for scope in (located.path, f"/subscriptions/{located.scope.subscription}/resourceGroups/{located.scope.group}"):
            url = f"https://{ARM_HOST}{scope}/providers/Microsoft.Authorization/locks?api-version={LOCKS_API}"
            try:
                data = env.azure.get(url).json()
            except HttpError as error:
                if error.status in (401, 403):
                    raise Stop(refusal(error, "read the locks"), "azure_refused") from error
                raise
            except Refused as error:
                raise Stop("this app may not read the locks, and a lock that cannot be read counts as there", unread=True) from error
            if not isinstance(data, dict) or not isinstance(data.get("value", []), list):
                raise Stop("the locks could not be read, and a lock that cannot be read counts as there", unread=True)
            if data.get("value"):
                return True
        return False

    # -- the change and the check after it --------------------------------------------------------------------------------------------------------------------

    def call(self) -> Call:
        """The write call of this family: one of calls.WRITES."""
        raise NotImplementedError

    def write(self, env: Env, plan: PlanRecord, located: Located) -> Response:
        raise NotImplementedError

    def verify(self, env: Env, plan: PlanRecord) -> Verdict:
        """Reads the resource and says whether the change took effect. Never writes. Raises Stop only for a plan that names a resource that is not a family's to change."""
        raise NotImplementedError

    def cost_check(self, before_30d: float | None, after_total: float, days_after: int) -> tuple[bool, str, float | None]:
        """What the cost lines after the change say, once they are there: whether they confirm the saving, a plain sentence, and the saving a month that they show (or None).
        The default is that of a change that stops a cost altogether (a delete, a stop): no cost line is left."""
        if after_total == 0:
            return True, "Confirmed: no cost lines for this resource after the day of the change.", None
        return False, f"Not confirmed: cost lines of {money(after_total)} still exist after the day of the change.", None


def refusal(error: HttpError, what: str) -> str:
    """The plain words for an answer of Azure that says that the person may not do this, with the error's name."""
    named = re.search(r": \d{3} ([A-Za-z]{4,60})", str(error))
    return f"Azure refused to {what} ({error.status}{', ' + named.group(1) if named else ''}): your account has no right to do this here."


def unreadable(error: Exception) -> str:
    """Why a read for a plan failed, in plain words."""
    if isinstance(error, Refused):
        return "the app may not read this resource"
    if isinstance(error, HttpError):
        return f"Azure did not answer the read ({error.status or 'no answer'})"
    return "the read failed"

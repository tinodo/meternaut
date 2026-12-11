"""The decision brief: what a person needs in order to decide, built from the records of one case, its plan and its action.

A stranger who has never seen Meternaut must be able to answer eight questions from a brief, in a minute, without opening anything else: what am I asked to decide, what
do I get, how sure is it and on what evidence, what exactly happens if I say yes (who does it, with whose rights), can it be undone, what could go wrong, whose resource is
it, and what are my choices. A field of the brief answers one of them. What does not stay out of the default view.

The web page, the letter and (later) the card are renders of this one object; the answer is recorded once, by the approval loop. Everything here is a pure function of the
records and of the time that the caller passes in: no clock, no store, no network. Text that came from the estate (names, tags, a model's words) is cut to one line and kept
as data; the renders escape it, and nothing here trusts it. The words that code writes (the change, the undo, the risk, how sure) never come from a model.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import unicodedata
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Mapping, Sequence

from . import costs as cost_words
from . import estimate as estimates
from . import pricing, restore
from .twopeople import confirmations, counts, needs, standing
from .families import words as family_words  # the words of the family that lowers a number: its level of risk is the one that advice about the same act uses
from .families.words import TYPE_WORDS, act_of, also_changed, called_of, days_text, figure as _figure, kinds, measured_value, number_text, quantity as _quantity, short_of, shown, type_noun, type_of, words_of  # the measurement helpers are the words' own, which a plan of a change says its measurements with too; called_of, also_changed and kinds are also read by the pages, which know the brief and the records and nothing else
from .models import (ADVICE_OPEN_HARD, ADVICE_OPEN_MAX, ADVISE, ADVISOR, AUTOMATED, AUTOMATED_EVERY, COST_AT_ASK, COST_SEEN, FLAG_OPEN_HARD, FLAG_OPEN_MAX, FOLLOWED_BACK, FOLLOWED_GONE, GROUP_FACT, HELD, INVESTIGATION,
                     REFUSED, REOFFERED, TIME_FORMAT, TWO_PEOPLE_CLASS, ActionRecord, CaseRecord, DecisionRecord, PlanRecord, Readiness, followed, started)

if TYPE_CHECKING:
    from . import proposals  # the shape of what a finding proposes reads the toolbox, which reads the approvals, which read this module: it is imported where it is used, never at the top

MAX_FACTS = 5
MAX_REASON = 240  # the most characters of what an AI wrote that a brief shows
RISK_CHARS = 800  # the most characters of "What could go wrong" that code can make: two measurements (at most 215 and 185) and what the second AI doubts (22 and MAX_REASON): a card and a letter have room for all of it, and a text of a change is cut only at the end of a sentence
ASKED_CHARS = 480  # the room that a card and a letter have for the question ("You are asked whether to let Meternaut scale down the virtual machine scale set x in resource group g by lowering ..."): a name of 80 characters, a group of 90 and three settings need about 360
UNDO_CHARS = 260  # the room that a card and a letter have for an undo: the longest that was measured is 257 characters (the undo of a disk plan with the longest tier name), a gateway of a hub gives up to 195; the brief holds at most 300 of a plan's
MAX_NAME = 120
MAX_GROUP_NAMES = 12  # the names of the other resources that a case which stands for many resources keeps (cases/investigate.py keeps the same number)
MAX_GROUP = 100000  # the most resources that the digest of such a case may count and still be believed
MAX_EXAMPLES = 6  # the resources that the row "Examples" of such a case names: the one that the case belongs to and the next five
MAX_EXAMPLE = 48  # the characters of one of those names
CONFIDENT = 0.85  # the first AI's own confidence that "High" asks for; the gate for a proposal is decide.PROPOSE_CONFIDENCE
SURE_ENOUGH = 0.7
# A case that has this status was proposed, so its second AI agreed (decide.py gives the status proposed to nothing else, and a plan of a change is made for no other case).
AGREED = ("proposed", "awaiting_ok", "approved", "running", "done", "failed", "verified")
# What code wrote among the objections of a case (decide.py, investigate.py): they are notes of code and not the second AI's doubt.
CODE_NOTES = ("no measurement backs this finding", "the Investigator gave a confidence of", "past cases like this", "nothing measured shows that", "others share this kind of resource")
# What the capability profile (cases/capability.py) says that the identity cannot see, as the one sentence of a brief that its advice rests on: said only when it changes what Meternaut can say.
ACCESS_WORDS = {
    "reservations-not-visible": "This estate's reservations are not visible with the current access, so no commitment advice.",
    "savings-plans-not-visible": "This estate's savings plans are not visible with the current access, so no commitment advice.",
    "commitments-not-visible": "This estate's reservations and savings plans are not visible with the current access, so no commitment advice.",
    "savings-plans-not-offered": "Savings plans are not offered under this estate's agreement, so there is no savings plan advice.",
}
RESOURCE_GRAPH = "Azure Resource Graph"
MONITOR = "Azure Monitor"
# Where a signal was read from (cases/signals.py SOURCES, which a test holds to this list), as a person reads it: the source of a row of evidence that is not a platform metric of the resource.
SOURCE_LABELS = {"bill": "Azure Cost Management", "logs": "Resource logs", "alerts": "Alert history", "parent-metric": "Azure Monitor, metric of the resource that keeps it"}
BACKING_SOURCES = frozenset({"parent-metric"})  # the sources of a signal that can show a measured zero: a platform metric of the parent (a measurement of the resource itself has no source)
CHECKED = "Azure"
# The verb of a headline, from what the first AI recommends and states: a finding that asks for a look (investigate, a change that no typed action names, or no recommendation that is known) is
# "Look at", and then the title may say why, from the finding's typed basis (BASIS_TITLES). A change that the finding states in typed form is named by its action, in the words of what it does to the
# resource: a reduction lowers a number ("Scale down"), a schedule turns the resource off on some days (TURN_OFF_WHEN), and no title says "reduce".
LOOK = "Look at"
VERBS = {"delete": "Consider deleting", "keep": "Keep"}
CHANGE_VERBS = {"remove": "Remove", "reduce": "Scale down", "switch": "Switch", "schedule": "Turn off", "commit": "Buy a commitment for"}
BASIS_TITLES = {"no-usage": "nothing may be using it", "low-usage": "it may be used very little", "oversized": "it may be larger than its use needs",
                "duplicate": "it may duplicate another resource", "unused-feature": "one of its features may be unused", "commitment-misfit": "its commitment may not fit what it uses"}  # each fits any resource, whether or not Azure reports a cost for it
# Missing data is not zero: a measurement shows that nothing used a resource only when at least this many days of its window had a value (the chart of use asks the same, usage.MIN_DAYS).
MEASURED_DAYS = 20
USE_BASES = ("no-usage", "low-usage", "unused-feature")  # what a finding of the investigation has for a basis when it says that something is not used
# Platform resources that others share, as the start of their type in lower case: private endpoints, private DNS zones and their links, gateways of networks, firewalls, route tables, NAT gateways,
# API Management, Bastion, ExpressRoute and VPN objects, virtual networks with their peerings, network security groups, application gateways, Virtual WAN and its hubs, DNS resolvers, DDoS plans,
# network managers and Key Vaults. Meternaut never asks to delete one, however quiet it looks, because what depends on it cannot be seen from here.
SHARED = ("microsoft.network/privateendpoints", "microsoft.network/privatednszones", "microsoft.network/privatelinkservices", "microsoft.network/virtualnetworkgateways",
          "microsoft.network/azurefirewalls", "microsoft.network/firewallpolicies", "microsoft.network/routetables", "microsoft.network/natgateways", "microsoft.apimanagement/service",
          "microsoft.network/bastionhosts", "microsoft.network/expressroute", "microsoft.network/vpn", "microsoft.network/p2svpngateways", "microsoft.network/localnetworkgateways",
          "microsoft.network/connections", "microsoft.network/virtualnetworks", "microsoft.network/networksecuritygroups", "microsoft.network/applicationgateways",
          "microsoft.network/virtualwans", "microsoft.network/virtualhubs", "microsoft.network/dnsresolvers", "microsoft.network/ddosprotectionplans",
          "microsoft.network/networkmanagers", "microsoft.keyvault/vaults")
HELD_UNPROVEN = "nothing measured shows that nothing uses it, so this asks for a look and not for a deletion"  # what code notes when it turns a finding that asks to delete into a look
HELD_SHARED = "others share this kind of resource, so this asks for a look and not for a deletion"
# A resource that an automation manages gets a warning on its request, not a hold: the Activity Log names a write within this many days by an identity that is no person and not Meternaut's own
# (automation_note). Advice changes nothing in Azure, and the right advice for such a resource is to change it where it is defined. A finding that asks to delete a resource whose Activity Log
# was not read is held back: an unread log shows nothing, and nothing is not "nobody changed it".
AUTOMATION_DAYS = 14
# And a finding that asks to delete a resource of the network that others do not share is held back when what depends on it was not checked to the end (cases/impact.py): `impact`.
HELD_REASONS = ("unchecked", "impact")
HEADS_UP = "Automation"  # the label of the warning line of a request about a resource that an automation manages (the page, the card, the letters)
AUTOMATION_ACT = "Change it where it is defined (the template or pipeline that deploys it)."
AUTOMATION_UNDONE = "A change by hand would be undone."
# Why a finding has no request, as every page and letter says it: the heading (a short label), the guard's sentence and what the guard still needs. `{when}` is how long ago something that runs
# by itself changed the resource. A finding that a guard holds back is shown, in a request of its own that no person is asked to approve (cases/approvals.py Approvals.settle). `automation` is no
# guard now (automation_note is a warning on a request): its words stay for the held requests that were made before, and are shown as they were.
HOLD_WORDS = {
    "automation": ("An automation changes it",
                   "An automation changed this {when}.",
                   f"Whoever looks after the automation can change it there. It is asked about as usual when no automation has changed it for {AUTOMATION_DAYS} days."),
    "unchecked": ("Who changed it is not known",
                  "Who changed this resource is not known yet, so nobody is asked to delete it.",
                  "Looked up again at the next search."),
    "impact": ("What depends on it is not known",
               "What depends on this resource is not checked yet, so nobody is asked to remove it.",
               "Checked again at the next search. Meanwhile you can look at what uses it."),
    "nothing": ("Nothing to say about it yet",
                "There is no figure, no name and no Azure Advisor text for this finding, so it is not clear what to look at.",
                "Asked again when it can say what to look at."),
    "rules": ("The rules changed",
              "It was asked on less evidence than the rules need now.",
              "Looked at again at the next search."),
    "waiting": ("Waiting for a free place",
                f"Nothing holds it back any more, but {ADVICE_OPEN_MAX} requests about findings that the reviews did not settle are open already (up to {ADVICE_OPEN_HARD} when a finding is worth more than the smallest of them).",
                "Asked about when a place is free."),
}
# The same reason for a flag (is_flag), whose places are its own.
FLAG_WAITING = (f"Nothing holds it back any more, but {FLAG_OPEN_MAX} requests that ask for a look at a cost are open already (up to {FLAG_OPEN_HARD} when a finding costs more than the least of them).")
# What removing the resource would do (cases/impact.py makes the digest of the check, code gives the verdict and no model sees it), kept in the facts of the case under IMPACT.
IMPACT = "impact"
IMPACT_VERSION = 2  # the version of the words and rows of a digest: the Watch reads a digest of an older version again, so that a change of words reaches the pages that hold one
# What is around the resources of a finding (cases/surroundings.py reads it, code makes the digest and no model makes or sees it), kept in the facts of the case under SURROUNDINGS.
SURROUNDINGS = "surroundings"
SURROUNDINGS_VERSION = 1  # the version of the words and rows of that digest: the Watch reads a digest of an older version again
CHANGE = pricing.KEY  # the key of the change that a finding states, kept in the facts of the case (cases/pricing.py makes its digest)
RESTORE = restore.KEY  # the key of the file that makes a deleted resource again, kept in the facts of the case (cases/restore.py makes it)


def __getattr__(name: str) -> str:
    """`PROPOSED`, the key of what a finding proposes (cases/proposals.py), is read when it is asked for and not when this module starts: that module reads the toolbox, which reads the approvals, which
    read this module. The titles and the words about what each way gives up are the AI's own, so the Details list the key as no typed fact."""
    if name == "PROPOSED":
        from . import proposals

        return proposals.KEY
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


IMPACT_VERDICTS = {"safe": "Safe to remove", "check": "Check first", "keep": "Do not remove"}
IMPACT_SAYS = {"safe": "Safe to remove.", "check": "Check what depends on it first.", "keep": "Do not remove it."}  # the verdict as the first sentence of the line of a card or a letter
NOT_ANALYSED = "What depends on it was not checked."
NEVER_SEEN: tuple[str, ...] = ()  # what no impact check can see: no page says it any more, because a list of what is never seen says nothing about this resource
SAFE_RISK = "Not everything that depends on it could be read."
KEEP_RISK = "It is in use. Removing it breaks what uses it."
MADE_AGAIN = "The {noun} can be made again from the Bicep file below."  # the undo of a delete that has a file (cases/restore.py), and the same on a card and a letter, which have no file in them
MADE_AGAIN_SHORT = "The {noun} can be made again from the Bicep file on the request page."
# The risk of doing what an advice suggests, which is not the risk of answering: the second says so on every page, letter and card. Each sentence says what acting does, so that it stands alone
# (Risk.acting marks them).
IF_ACTED = " if you act"  # what the chip of such a risk adds to its word: "High risk if you act"
UNPROVEN = "Nothing shows that it is unused. Acting on it may break what still uses it."
SHARED_RISK = "Traffic that you cannot see from here may depend on it."
RARE_USE = "Something may use it less often than the period that was measured."
CHANGE_RISK = "What depends on it may slow down or stop."
NOT_MEASURED_USE = "Its use was not measured, so what depends on it is not known."  # what could go wrong, for a finding of the investigation that nothing measured: said instead of a stock sentence
NO_FINDING = "The finding behind this request is not on record."  # for a request whose finding is not in the records
COMMIT_RISK = "You pay for the full term."  # the risk of a commitment that a finding names (a purchase, which no resource is changed or removed for)
NOT_MEASURED = "Its use was not measured."
NOT_LOOKED_UP = "Who changed it was not looked up."
TAKEN_BACK = {"rules": "Withdrawn: it was asked on less evidence than the rules need now.",
              "no-figure": "Withdrawn: no saving was counted for this recommendation.",
              "automation": "Withdrawn: an application changed the resource lately, so an automation may manage it.",
              "unchecked": "Withdrawn: who changed the resource was not looked up.",
              "impact": "Withdrawn: what depends on the resource was not checked.",
              "advisor": "Withdrawn: each Azure Advisor recommendation about this subscription has its own request now.",
              "delisted": "Withdrawn: Azure Advisor no longer lists this recommendation.",
              "group": "Withdrawn: one request for the whole group replaces the requests about single resources.",
              "nothing": "Withdrawn: the finding does not say what to look at.",
              "gone": "Withdrawn: the resource no longer exists in Azure.",
              "own": "Withdrawn: the resource is one of Meternaut's own parts.",
              "upgraded": "Replaced by a request to make the change itself.",
              "changed": "Withdrawn: the finding or the resource changed after the request was made.",
              "verified": "Closed: the cost went down after the request was made.",
              "released": "Closed: nothing holds this finding back any more.",
              "left-alone": "Closed: a person asked to leave this resource alone.",
              "left-alone-request": "Closed: a person marked the resource do-not-touch."}  # why Meternaut took a request back (cases/approvals.py hold_back_empty, cases/advisor.py), or closed the note of a held finding, in a sentence; `left-alone` is stored for both, and taken_back_words says the sentence that is true for the one that it was
TIMER_CLOSED = "Closed by a timer."  # a request that the clock of before rule 38 closed: the page and the History say it the same way
LOOK_IN_AZURE = "Check the resource in Azure before doing anything else with it."  # what a change that did not complete asks of a person: the page, the card and the letter say it the same way
# What a step of the ladder is, in words for "with whom it is now" (cases/escalation.py).
WITH_WHOM = {"same": "the people it was sent to", "manager": "the manager of the person first asked", "tag": "the person named in the escalation tag",
             "contact": "the escalation contact", "owners": "the owners of Meternaut"}
SAID_HOW = {"same": "asked", "manager": "the manager", "tag": "named in the escalation tag", "contact": "an escalation contact", "owners": "an owner"}
ADDED_HOW = "added to the people of the request"
ESCALATION_OFF = "Escalation is off: no mail sender is set up, so a request that nobody answers is not passed on."
CHECK_FIRST = ("Open it in the Azure portal and check what it points at and what uses it.",
               "Ask the owner named on this page, or the team that runs its subscription, whether it is still needed.",
               "Check its metrics in Azure Monitor over a month or more, and ask what uses it only now and then.")
CHECK_FIRST_SHORT = "Before you act, check what it connects to, who owns it and what its traffic looks like."

GUARD_WORDS = {
    "locked": "A management lock covers the resource.",
    "keep-tag": "A tag asks to keep the resource.",
    "too-new": "The resource is less than 7 days old.",
    "managed-group": "A platform manages the resource group.",
    "unverified": "A guard could not be read, so it counts as on.",
    "preference": "You said that a request like this is not your policy.",
}
REASON_WORDS = {"still-needed": "it is still needed", "figure-wrong": "the figure is wrong", "handled": "it is already handled", "policy": "it is not our policy", "other": "another reason"}
# What the query of each detector asserts, which code read from Azure: the one fact that says why the resource is a lead (its label and its value in the table of facts), and the same fact as the end of a
# sentence about the resource, which is what a person who is asked about it reads first (asked_of).
DETECTOR_STATE = {
    "orphan-managed-disk": ("State", "Not attached to any virtual machine", "which is not attached to any virtual machine"),
    "orphan-public-ip": ("State", "Not assigned to anything", "which is not assigned to anything"),
    "load-balancer-without-backends": ("Backends", "None in any pool", "which has nothing behind it to send traffic to"),
    "empty-app-service-plan": ("Apps", "None run on this plan", "which has no app running on it"),
    "stopped-vm": ("State", "Stopped", "which is stopped but still billed"),  # a stopped machine that is not deallocated is billed: Learn, States and billing status of Azure virtual machines
    "orphan-private-endpoint": ("Connection", "No approved connection", "which has no approved connection"),
}
BASIS_WORDS = {"no-usage": "No recorded usage", "low-usage": "Little recorded usage", "oversized": "Larger than its use needs", "duplicate": "Duplicated",
               "unused-feature": "A paid feature that is unused", "commitment-misfit": "A commitment that does not fit the use"}
DISK_TYPES = {"standard_lrs": "Standard HDD (LRS)", "standardssd_lrs": "Standard SSD (LRS)", "premium_lrs": "Premium SSD (LRS)", "ultrassd_lrs": "Ultra Disk",
              "premiumv2_lrs": "Premium SSD v2", "standardssd_zrs": "Standard SSD (ZRS)", "premium_zrs": "Premium SSD (ZRS)"}

# The words of each family (what changes, what is read again, what could go wrong, and whether it can be undone) are the family's own, in cases/families/words.py, which holds no way to
# reach Azure: the families feed this brief, so that a page, a letter and a card show a new family without a line of its own here. No page says who makes the change or with whose rights:
# the one who approves is the one whose rights Azure checks, and the Activity Log shows their name.
WHO_ACTS = ""
TWO_PEOPLE = "Needs two approvers: one confirms, then another approves."
# What a request that needs two people says, by where it stands for the person who reads it (cases/twopeople.py). A letter has no reader that it knows, so it says TWO_PEOPLE only.
SECOND_WORDS = {
    "first": "Needs two approvers: one confirms, then another approves. Nobody has confirmed yet.",
    "second": "Needs two approvers. {name} confirmed {when}. You approve now.",
    "mine": "Needs two approvers. You confirmed {when}. A second person approves.",
    "stale": "Needs two approvers. The request changed after {name} confirmed it {when}, so that confirmation no longer counts. It must be confirmed again.",
    "alone": ("Needs two approvers, but fewer than two are listed, so nobody can approve it. You can decline it, say that it is not yours, "
              "or ask the people responsible for Meternaut to add a second approver."),
}
ADVICE_CHANGE = ""  # an answer to advice records the answer and changes nothing in Azure: the buttons say what they do, so the page says nothing more
ADVICE_WHO = ""
ADVICE_UNDO = "No change is made."  # what the plan of an advice keeps in its record: no page, letter or card shows it, because advice changes nothing
# What an answer does to advice that the investigation made, for the kind of change that it is: the finding proposes a setting and Meternaut cannot make that change (its reason is a sentence of
# proposals.CANNOT); it is a reduction of a count and the AI named no setting that Meternaut could check (it named none, or code dropped what it named), so there is nothing for Meternaut to change, or it
# named one that code dropped as no count; it is a removal, a switch, a
# schedule, a commitment or a deletion, which Meternaut cannot make at all (ADVICE_ONLY_COUNT); or it asks only for a look, and nothing changes. A request of Azure Advisor and of an older check keeps
# ADVICE_CHANGE.
ADVICE_CANNOT = "Meternaut cannot make this change.{why}"
ADVICE_NONE = "Meternaut cannot make this change. No setting to lower was named."  # only for a reduction of a count, the one kind of change that a setting could have been named for: the AI named none, or code dropped what it named, and the brief cannot tell which
ADVICE_NOT_COUNT = "Meternaut cannot make this change. {what} is not a count of units."  # the change that the finding states is a ratio on a property that is no count
ADVICE_ONLY_COUNT = "Meternaut cannot make this change. It only lowers counts of units."  # a removal, a switch, a schedule, a commitment or a deletion: the AI was never asked for a setting for them
ONLY_COUNT_VERBS = (VERBS["delete"], CHANGE_VERBS["remove"], CHANGE_VERBS["switch"], CHANGE_VERBS["schedule"], CHANGE_VERBS["commit"])  # the verbs of the changes that Meternaut cannot make at all
# What a person who is asked about advice is asked, in one sentence that the page, the card and the letters all say as it is (asked_of): whether to do what the title names, with what changes from what
# to what when the finding states it. It says it as a statement: a page, a letter and a card ask the reader nothing (no question mark, which the tests of each pin).
ASKED = "You are asked whether to {what}."
ASKED_CHANGE = "You are asked whether to {what}."  # what a person who may approve a change is asked: what would be done, in the words of the title
ASKED_CONFIRM = "You are asked whether to confirm that Meternaut may {what}."  # what the first of two people is asked: that person can only confirm, and the lines under it say that a second person approves
# What the person who reads a change that needs two people is asked, by where the request stands for that person (cases/twopeople.py): the first, and a person whose confirmation went stale, can only
# confirm; the second approves (ASKED_CHANGE); and a person who confirmed already, or a request that has no second approver, asks nothing, because nobody can act: the lines of the stage say what is true.
ASKED_BY_STAGE = {"first": ASKED_CONFIRM, "stale": ASKED_CONFIRM, "mine": "", "alone": ""}
ASKED_WHAT = {VERBS["delete"]: "delete {thing}", CHANGE_VERBS["remove"]: "remove {part}{thing}", CHANGE_VERBS["reduce"]: "scale down {thing}{how}", CHANGE_VERBS["switch"]: "switch {thing}{ends}",
              CHANGE_VERBS["schedule"]: "turn off {thing} {when}", CHANGE_VERBS["commit"]: "buy a commitment for {thing}", LOOK: "look closer at {thing}"}
REMOVES_ALL = 0.98  # a removal takes away the whole cost of a finding when the saving is at least this share of it
TURN_OFF_WHEN = ("when it is not needed", "when they are not needed")  # what a schedule turns a resource off for, for one resource and for many, when the finding says no days
IN_PLACE = {True: "Azure changes the {noun} in place.", False: "Azure makes the {noun} again."}  # what Azure does for another way to save (proposals.Other.in_place), which no code checked, and nothing when it is not known
OTHER_PRICE = " to another price of the same service"  # what a switch is to, when its figure is one alternative and the digest holds no name for the target (one made before the names)
NO_CHANGE = "No request is open for this finding."
# What a plan says while its change waits in the queue: Azure asked the approver for an extra sign-in check, and the check is not completed yet.
WAITING_FOR_THE_CHECK = "Azure asked for an extra sign-in check. The change has not been made yet."
# What a plan says while Azure carries out a change that it accepted and has not finished (a machine takes minutes to stop or resize): the runner records its own words in the action.
RUNNING_IN_AZURE = "Azure is still making the change. It is checked again in a few minutes."
# What a request says when it was approved and nothing had to be changed: when Meternaut looked, the resource was in the state that the plan wants (somebody else got there first) or was
# gone already. No write was made, so the saving is not claimed for this approval.
NOTHING_CHANGED = "Nothing to change"
NOTHING_CHANGED_SAVING = "The resource was already as asked, so no saving is counted."
NO_COST_AFTER = "The bill since the change shows no cost for this resource."  # what a verified saving of a change that ends the cost rests on; the lines of the check do not say it again
# What a person is told while a switch holds the answer that approves: all of them hold a change, and only the full stop holds advice (nothing changes in Azure for it).
PAUSED_CHANGES = "Changes are paused. Your OK cannot be recorded now."
PAUSED_ADVICE = "Meternaut is paused. Your answer cannot be recorded now."
# What a request says when a look at the resource (cases/precheck.py) shows that the checks which the runner makes right before the change would refuse it: the title of the box, what happens
# next, and the answers that are left. The reason is the check's own, in plain words. When the look could not be made, one line says so.
NOT_NOW_TITLE = "Cannot change this {noun} now"
NOT_NOW_NEXT = ("This page checks again each time it opens, and offers the change when it can be made. "
                "Until then you can decline this request, decide later, or add a note.")
COULD_NOT_LOOK = "The {noun} could not be read just now, so it is not known whether the change can be made."
LOOKS_AGAIN = "It is checked again right before the change."
# What a request that was refused before and is open again says at the top, when the look made now cannot say whether the reason still holds (the reason itself is the record's).
NOT_MADE_BEFORE = "The last attempt did not make this change"
# What a person could do about a finding, in one line for a letter that has no room for the section of the page (the options are those of a commitment that Azure Advisor recommends).
OPTIONS_END = ""


@dataclass(frozen=True)
class Fact:
    """One row of evidence: what was found, the value with its unit, and where it was read."""

    label: str
    value: str
    source: str


@dataclass(frozen=True)
class Saving:
    """What it is worth, in US dollars a month as the data holds it. `level` is Verified, Expected or Scenario; `basis` says what the figure is computed from.
    Without a figure `monthly` is None and `why_none` says why in one phrase; `specific` is set when that phrase is the finding's own reason (a family's, a workspace whose volume was
    not read, a change that was not needed) and not only that no saving was worked out from the cost that was read."""

    monthly: float | None
    level: str
    basis: str
    waiting_per_day: float | None
    why_none: str
    specific: bool = False


@dataclass(frozen=True)
class Confidence:
    level: str  # High, Medium or Low
    because: str


@dataclass(frozen=True)
class Undo:
    reversible: bool
    how: str
    short: str = ""  # a short undo of whole sentences instead of `how`, for a card and a letter, which never cut a command in half; empty when `how` may be cut as it is


@dataclass(frozen=True)
class Risk:
    level: str  # low, medium or high
    text: str
    acting: bool = False  # the risk of doing what a request suggests, not of answering it (the chip then says "if you act")
    short: str = ""  # what a card and a letter say of it when the family that makes the change has short words that keep what was measured: they never cut a sentence that carries a fact of the request


@dataclass(frozen=True)
class OwnerLine:
    known: bool
    text: str


@dataclass(frozen=True)
class Where:
    subscription: str  # the first eight characters of the id
    group: str
    kind: str  # the resource in words ("Managed disk"), or its type as Azure names it
    name: str
    portal_url: str  # the address in the Azure portal, only for an id of one resource; empty otherwise
    noun: str = "resource"  # the kind as a noun of a sentence ("disk"), "resource" when the kind has no words
    subscription_name: str = ""  # the display name of the subscription, when it was read: a person reads a name before an id


@dataclass(frozen=True)
class Outcome:
    """What became of a request that is no longer open, in plain lines without a time; `at` is the time of the answer (or of the expiry), or when a change was made the time that it ended, and `decided` is
    the time of the person's own answer, which a change that waited for an extra check ends days after."""

    state: str  # expired, declined, withdrawn, answered, approved, running, done, unchanged (approved, and nothing had to be changed), verified, failed or empty while the request is open
    title: str
    lines: tuple[str, ...]
    result: str  # one short phrase for a list
    by: str
    at: str
    decided: str = ""


@dataclass(frozen=True)
class Waiting:
    """How long an open request has waited since it was first made, with whom it is now, who was told and when, how often it was put off, and what the waiting has cost so far (by code, from the
    figure of the request; empty when no saving was measured). Made from the ladder of cases/escalation.py."""

    days: int
    since: str  # the day as words ("2 November"), without the year in the year of the request
    with_whom: str  # in words: "the people it was sent to", "the manager of the person first asked", ...
    told: tuple[str, ...]
    put_off: int
    cost: str
    pending: tuple[str, ...] = ()  # the people that a step has come to and that no message has reached yet, with why (held, not delivered)


@dataclass(frozen=True)
class Option:
    """One thing that a person could do about it, in words that code wrote, and what is lost or at risk if they do it."""

    what: str
    risk: str


@dataclass(frozen=True)
class Group:
    """What a case stands for when its finding covers many resources and a person is asked about the finding, not about each resource: how many, what they cost together (None when no cost
    line was read), the type that they share ("other" when they differ), in how many resource groups they are (0 when that is not known), the names of the first few that follow the
    resource that the case belongs to, and how many more of the finding the limit of cases in one run left out."""

    count: int
    cost: float | None
    kind: str
    groups: int
    names: tuple[str, ...]
    capped: int = 0


@dataclass(frozen=True)
class Second:
    """Where a request that needs two people stands for the person who reads it: `stage` is a stage of twopeople.standing (alone, first, second, mine or stale), `line` is the plain
    sentence for it, `by` the name of the person who confirmed the plan ("" when nobody did)."""

    stage: str
    line: str
    by: str = ""


@dataclass(frozen=True)
class Impact:
    """What removing a resource would do, from the check of cases/impact.py in the words of a page, a card and a letter: `verdict` is a key of IMPACT_VERDICTS ("" when nothing was analysed), `rows`
    what was read with where it was read, `removal` what happens to traffic and DNS, `unchecked` the line "Not read: ..." ("" when everything was read, and when a reason of the verdict says it already), `line` the one line of a card and a letter,
    `read` the sentence that says when it was read ("" when nothing was analysed): a page may be opened days after the read, and the verdict is as of that day."""

    verdict: str
    reasons: tuple[str, ...]
    rows: tuple[tuple[str, str, str], ...]
    removal: tuple[str, ...]
    undo: str
    unchecked: str
    line: str
    read: str = ""


@dataclass(frozen=True)
class Surroundings:
    """What is around the resources of a finding, from the digest of cases/surroundings.py in the words of a page: `lines` the sentences, `rows` what was read with where it was read, `unchecked` the line
    "Not read: ..." ("" when everything was read), `read` the sentence that says when it was read (a page may be opened days after the read)."""

    lines: tuple[str, ...]
    rows: tuple[tuple[str, str, str], ...]
    unchecked: str
    read: str


@dataclass(frozen=True)
class Restore:
    """The Bicep file that makes a deleted resource again (cases/restore.py), as the case keeps it: its name, its text, the notes of what it does not bring back, the day the resource was read and whether
    the data of the resource is lost with it (a disk)."""

    file: str
    bicep: str
    notes: tuple[str, ...]
    read: str
    data: bool = False


@dataclass(frozen=True)
class Hold:
    """Why no request is made for a finding that a guard holds back, in plain sentences (HOLD_WORDS): `reason` is a key of it, `heading` one line, `why` the guard's sentence and `needs` what the guard
    still needs. Nothing asks a person to approve a change for such a finding, and nothing changes in Azure when a person answers."""

    reason: str
    heading: str
    why: str
    needs: str


@dataclass(frozen=True)
class LedgerRow:
    """One line of the ledger of a finding (cases/ledger.py): what it is about, what it says, when it happened (a time as the records hold it, or ""), and whether the text is a model's, which the page
    shows as a quote that says so."""

    label: str
    text: str
    when: str = ""
    ai: bool = False


@dataclass(frozen=True)
class Brief:
    case_id: str
    plan_id: str
    plan_code: str
    kind: str  # change (a change in Azure that a person may approve), advice (an advise plan: nothing changes) or info (no plan)
    family: str
    state: str  # the state of the plan as it is now: open, expired (taken back by Meternaut, with its reason), declined, approved, consumed, failed, withdrawn; none without a plan
    headline: str
    saving: Saving
    confidence: Confidence
    facts: tuple[Fact, ...]
    reasoning: str
    doubt: str
    change: str
    who_acts: str
    rechecked: str
    undo: Undo
    risk: Risk
    owner: OwnerLine
    where: Where
    answers: tuple[str, ...]  # the answers that exist for this person right now, in the order of the page
    found_at: str
    age_days: int | None
    models: tuple[str, ...]
    outcome: Outcome
    two_people: bool
    # The one line about how past requests like this were answered ("Past cases like this: 3 of 4 approved; ..."), and, only when what the identity cannot see changes what can be said,
    # one sentence about that. Both are written by code from the case's own record of them (CaseRecord.learned); empty when the case has none.
    past: str = ""
    access: str = ""
    # What a person could do about a commitment that Azure Advisor recommends (written by code from the typed digest in the facts of the case; () for every other finding). And, for a case that
    # stands for many resources, the group (also from the facts of the case; None for every other). `how` is what the AI says that a person would do, in its own words: text of an AI, never trusted.
    options: tuple[Option, ...] = ()
    group: Group | None = None
    how: str = ""
    # What the finding costs in 30 days, from the cost lines (everything that it stands for when it is a group); None when no cost line was read. A request that has no saving shows this cost as
    # the most that a change could save. The letter and the card read it from here, because the card has no case at hand: it is the number that the pages read with cost_of (a test holds the two together).
    cost: float | None = None
    # A switch holds the answer that approves (and the confirmation): the page and the card say so in words of their own instead of showing that answer.
    held: bool = False
    # A change that needs two people: where it stands for the reader (None for every other request).
    second: Second | None = None
    # What a look at the resource, made when the page was built, said about a change that waits for an OK (cases/precheck.py): None when no look was made (a letter and a card make none). When it
    # says `refused`, the answers that approve are not in `answers`, and the page says why in plain words.
    ready: Readiness | None = None
    # Why the last try of an open change was refused before anything was written, in the words that the record keeps (the action is `withdrawn`); empty for every other request. The page shows it at
    # the top when the look made now cannot say more: a person who opens a request that was refused sees at once that it was, and why.
    refused_before: str = ""
    # What the cost says (cases/costs.py): how it was read (lines, none, failed, currency, or "" when it was not read), what the finding is about (resource, group or subscription), what a
    # cost of a whole subscription or resource group is made of ("Made of: ..."), an estimate at list price for a managed disk that Azure has no cost line for (never a cost: it is not in `cost`),
    # and the address of Cost analysis in the Azure portal for the scope of the finding (only the page shows it: a letter and a card have one link, the page of the request).
    cost_state: str = ""
    scope: str = "resource"
    made_of: str = ""
    estimate: estimates.Estimate | None = None
    cost_url: str = ""
    cost_scope: str = ""  # the scope of that address in words ("resource group rg-demo", "subscription contoso-dev"), for the line that holds the link
    # What to check before acting on advice about a resource that others share, or that may not be used any more (CHECK_FIRST); empty for every other request.
    check_first: tuple[str, ...] = ()
    # What removing the resource would do (impact_of); None for every request that is not advice about the use of a resource.
    impact: Impact | None = None
    # What is around the resources of the finding (surroundings_of): None when the case holds no digest of it.
    surroundings: Surroundings | None = None
    # The file that makes the resource again after a delete (restore_file): None when the case holds none.
    restore: Restore | None = None
    # What Azure Advisor says (advisor_of): its figure, its rows and what was not counted. None for a case that holds nothing of Advisor's. `by_code` is a request that Advisor's own recommendation made
    # by code: no AI looked at it.
    advisor: Advisor | None = None
    by_code: bool = False
    by_pattern: bool = False  # a pattern that is in use found it, by code: no AI looked at it in this run
    # How long an open request has waited, with whom it is now and what waiting has cost (cases/escalation.py); None for a request that is not open (a held finding is not waiting: nobody is asked).
    waiting: Waiting | None = None
    # Why no request was made, for a finding that a guard holds back (hold_of): None for every other request.
    hold: Hold | None = None
    # The warning of an open request of advice about a resource that something that runs by itself changed (heads_up_of): "" for every other request.
    heads_up: str = ""
    # The verb of its headline (verb_of): the title of a request for many resources is this verb and how many of what.
    verb: str = LOOK
    # What a person is asked about this request of advice while it waits (asked_of): the same text on the page, the card and the letters; empty for every other request.
    asked: str = ""
    # The arithmetic under a figure that code worked out from the bill (worked_of), and the other ways to save that the finding proposes (cases/proposals.py): empty for every other request.
    worked: tuple[tuple[str, ...], ...] = ()
    others: tuple[proposals.Other, ...] = ()
    # The change asks once more before the sign-in although it can be undone, because it changes a real resource (words.Words.confirm): False for every family that was before it.
    confirm: bool = False
    # What the button that approves a change says (the verb and the thing: "Delete the disk"), and whether the change loses something for good, so that the button is solid red and its words are in capitals.
    # Empty for every request that is not a change of a family. The page that sends the card's answer says the same as the page of the request (cardlinks.label); a card says `act_short`, because a title
    # of a card has at most 24 characters ("Delete it").
    act: str = ""
    destroys: bool = False
    act_short: str = ""
    # What a card and a letter say of the change, in whole short sentences that keep the one that says that nothing else is promised (words.Words.short_change): empty when `change` may be cut as it is.
    change_short: str = ""
    # What the AI checked and learned, in the order that it happened (cases/ledger.py): for the page, which shows it in its Details. A card and a letter do not carry it.
    ledger: tuple[LedgerRow, ...] = ()

    @property
    def again(self) -> bool:
        """Whether the resource that a request deletes can be made again from the file that its case keeps, with nothing lost that the file cannot bring back: a disk loses its data, so it is not."""
        return self.restore is not None and not self.restore.data


# -- small helpers ------------------------------------------------------------------------------------------------------------------------------

HIDDEN = ("Cc", "Cf", "Cs", "Co", "Cn")  # control, format (direction and zero-width), surrogate, private-use and unassigned characters
BRACKETS = str.maketrans("[]", "()")
AUTOLINK = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*):(?=//)")


def visible(value: object) -> str:
    """The text of a value without the characters that hide it or change its order on a screen: control characters (a line break and a tab stay), format characters such as
    the direction overrides and the zero-width ones, and characters that are unassigned or private. The Unicode line and paragraph separators become the line break that they
    are. The one rule that every page, letter and card applies to text that did not come from code."""
    raw = "" if value is None else str(value)
    return "".join("\n" if unicodedata.category(ch) in ("Zl", "Zp") else ch for ch in raw if ch in "\n\t" or unicodedata.category(ch) not in HIDDEN)


def plain(value: object, limit: int = MAX_NAME) -> str:
    """Text from the estate, from a person or from a model as one safe line, for every render (a page, a letter, a card). It has no hidden or direction character, no line
    break (so it cannot start a header, a list or a paragraph of its own), at most `limit` characters, and no link: the square brackets of a Markdown link become round ones,
    and the scheme of an address is split from its slashes, so that no client turns the text into a link that Meternaut did not make. A link is made from an id, never from text."""
    kept = " ".join(visible(" ".join(("" if value is None else str(value)).split())).split()).translate(BRACKETS)
    kept = AUTOLINK.sub(r"\1: ", kept)
    return kept if len(kept) <= limit else kept[: limit - 3].rstrip() + "..."


text_of = plain  # the name that the first modules of the decision brief use


def plain_sentences(value: object, limit: int) -> str:
    """Words that code wrote, as one safe line (plain) of at most `limit` characters, cut at the end of a sentence: the sentences that fit, and never half of one. A first sentence that is longer than the
    limit is cut as `plain` cuts."""
    whole = plain(value, 10_000)
    if len(whole) <= limit:
        return whole
    kept = ""
    for sentence in re.split(r"(?<=[.!?])\s+", whole):
        if len(kept) + len(sentence) + bool(kept) > limit:
            break
        kept = f"{kept} {sentence}".strip()
    return kept or plain(whole, limit)

# An id of the estate (a resource path or a GUID): the page "What the AI looked at" shows none.
ID_TEXT = re.compile(r"(?i)/subscriptions/\S*|\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b")


def without_ids(text: str) -> str:
    return ID_TEXT.sub("(id removed)", text)


def parse_time(value: object) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(str(value), TIME_FORMAT).replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def _utc(moment: dt.datetime) -> dt.datetime:
    return moment.replace(tzinfo=dt.timezone.utc) if moment.tzinfo is None else moment.astimezone(dt.timezone.utc)


def usd_text(value: object) -> str:
    """Money as every page, letter and card writes it (cost_words.money): whole dollars from 100 up ($1,682) and cents below ($41.20). Empty for what is not a finite number."""
    number = _figure(value)
    return "" if number is None else cost_words.money(number)


def quantity(total: object, unit: object) -> str:
    """A total of a measurement with its unit in words (the one function of cases/families/words.py, which a plan of a change says its measurements with too). A unit that has no words there is text of the
    tools: it is cleaned and cut here, before it is said."""
    return _quantity(total, text_of(unit, 24) if unit else "")


def waited_text(days: int) -> str:
    """How long a request has waited, in words: "less than a day", "1 day", "9 days"."""
    return "less than a day" if days < 1 else "1 day" if days == 1 else f"{days} days"


def waiting_line(waiting: Waiting) -> str:
    """How long a request has been open, in one sentence: "Open for 3 days, since 29 November." and, once it was passed on, with whom it is now ("Now with the manager of the person first asked.")."""
    passed = f" Now with {waiting.with_whom}." if waiting.with_whom != WITH_WHOM["same"] else ""
    return f"Open for {waited_text(waiting.days)}, since {waiting.since}.{passed}"


def waiting_short(waiting: Waiting) -> str:
    """The same for a list, without the day: "Open for 3 days.", and once it was passed on, "Now with the manager of the person first asked."."""
    passed = f" Now with {waiting.with_whom}." if waiting.with_whom != WITH_WHOM["same"] else ""
    return f"Open for {waited_text(waiting.days)}.{passed}"


def times_text(count: int) -> str:
    """How often something happened, in words: "once", "twice", "3 times"."""
    return {1: "once", 2: "twice"}.get(count, f"{count} times")


def _stop(text: str) -> str:
    """A sentence of code or of a person's own words with a full stop at its end, and nothing for no text."""
    return text if not text or text[-1] in ".!?" else f"{text}."


GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def who_text(value: object, limit: int = 80) -> str:
    """Who made or changed a resource, as the Activity Log names the caller. A person is a sign-in name. An application, a managed identity or a service principal is only an id (a GUID), which
    names nobody: it is called "an application", and the id stays in the Details of the page."""
    text = text_of(value, limit)
    return "an application" if GUID.fullmatch(text) else text


def day_text(value: object, now: dt.datetime | None = None) -> str:
    """A day as a person reads it: "11 November 2026", and "11 November" when it is a day of the year of `now`. Empty for what is not a date (a stamp or a day of the form YYYY-MM-DD)."""
    try:
        day = dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return ""
    text = f"{day.day} {MONTH_NAMES[day.month - 1]}"
    return text if now is not None and day.year == _utc(now).year else f"{text} {day.year}"


def kind_words(resource_type: str, resource_id: str = "") -> tuple[str, str]:
    """What a resource is: the label of its kind ("Managed disk") and the noun of a sentence ("disk"). A kind that has no words here is said in those of the type segment of its id, when the id is that
    of the type ("bastionHosts" is a "bastion host", "publicIPPrefixes" a "public IP prefix"; cases/families/words.py holds the table and the rule, so that the change that replaces a request of advice
    calls the resource the same); with no id to say it, a kind is shown as Azure names it and a sentence says "resource"."""
    found = TYPE_WORDS.get((resource_type or "").lower())
    if found:
        return found
    parts = resource_id.split("/") if isinstance(resource_id, str) else []
    segment = parts[-2] if len(parts) > 6 and "providers" in (part.lower() for part in parts[:-2]) else ""
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{2,40}", segment) and segment.lower() == (resource_type or "").lower().rpartition("/")[2]:
        noun = type_noun(segment)
        return noun[:1].upper() + noun[1:], noun
    return text_of(resource_type, 80) or "Resource", "resource"


def ago_text(now: dt.datetime, found_at: str) -> tuple[int | None, str]:
    """How long ago something was found, as days and as a sentence part: today, yesterday, N days ago, N weeks ago, N months ago."""
    moment = parse_time(found_at)
    if moment is None:
        return None, ""
    days = max(0, (_utc(now) - moment).days)
    if days == 0:
        return days, "today"
    if days == 1:
        return days, "yesterday"
    if days < 14:
        return days, f"{days} days ago"
    if days < 60:
        return days, f"{days // 7} weeks ago"
    return days, f"{days // 30} months ago"


def portal_url(resource_id: str) -> str:
    """The address of the resource in the Azure portal, for the id of one resource and for nothing else: an id of the estate is text, and this is a link."""
    if isinstance(resource_id, str) and re.fullmatch(r"/subscriptions/[0-9A-Fa-f-]{36}/resourceGroups/[A-Za-z0-9._()-]{1,90}/providers/[A-Za-z0-9.]{1,80}(?:/[A-Za-z0-9._()~-]{1,100}){2,16}", resource_id):
        return f"https://portal.azure.com/#resource{resource_id}"
    return ""


def models_of(case: CaseRecord | None) -> tuple[str, ...]:
    values = case.models.values() if case is not None and isinstance(case.models, dict) else ()
    return tuple(dict.fromkeys(text_of(v, 60) for v in values if isinstance(v, str) and v.strip()))


AI_WROTE = "An AI wrote this, and a person approves every change."
WHY_APPROVER = "You are named as an approver of this request."
WHY_LISTED = "You are on Meternaut's list of people who get letters."


def contact_text(name: object, address: object = "") -> str:
    """A person to talk to, as plain text: the name and, when there is one, the address in brackets. Never a link."""
    who, mail = plain(name, 60), plain(address, 80)
    return f"{who} ({mail})" if who and mail else (who or mail)


def footer_line(why: str, people: Sequence[str] = ()) -> str:
    """The one line at the foot of a letter and of a card: that an AI wrote it and a person approves every change, why this person got it, and who answers for Meternaut, as plain text with the
    address and no link (the words of "About this page" on a page, which also names the models). Without a person to name the line leaves the last sentence out."""
    answers = f" {', '.join(people)} answers for Meternaut." if people else ""
    return f"{AI_WROTE} {why}{answers}"


# -- the parts ------------------------------------------------------------------------------------------------------------------------------

def _subject(case: CaseRecord | None, plan: PlanRecord | None) -> tuple[str, str, str, str, str]:
    """The name, the resource group, the subscription, the id and the type of the resource, from the plan or else from the case."""
    if plan is not None:
        rtype = case.resource_type if case is not None else ""
        return plan.resource_name, plan.resource_group, plan.subscription_id, plan.resource_id, rtype or type_of(plan.family, plan.preconditions)  # a plan of a change knows what it changes
    if case is not None:
        return case.resource_name, case.resource_group, case.subscription_id, case.resource_id, case.resource_type
    return "", "", "", "", ""


def advice_of(case: CaseRecord | None) -> tuple[str, str] | None:
    """Advisor's own words for a finding that is an Advisor recommendation, as (what it found, what to do about it): each one safe line. The solution stands for the problem when Advisor gave
    only one. None when the case holds none (cases/detectors.py advisor_words makes them)."""
    found = case.advice if case is not None and isinstance(case.advice, dict) else {}
    problem = text_of(found.get("problem"), 160) if isinstance(found.get("problem"), str) else ""
    if not problem:
        return None
    solution = text_of(found.get("solution"), MAX_REASON) if isinstance(found.get("solution"), str) else ""
    return problem, solution or problem


def _id_like(label: str) -> bool:
    """Whether a name is no name: it is empty, an id (a GUID) or the path of an id. A request that has only that to call its subject says nothing."""
    return not label or bool(GUID.fullmatch(label)) or label.startswith("/")


def says_nothing(case: CaseRecord | None) -> bool:
    """Whether a finding cannot say what to look at, so that no request is made for it: it has no words of Advisor and no group, no figure that code computed from the bill lines that it names and
    no recommendations of Advisor to say it with, and it is about a whole subscription or resource group (a subscription costs what its resources cost: what to look at in it is not said by its name), or it is about
    a thing of a kind that has no words here whose name is no name at all (an id). A finding that stays in the History with the reason "held back: nothing to say"."""
    if case is None or advice_of(case) is not None or group_of(case) is not None or _priced(case) is not None or advisor_says(advisor_digest(case)):
        return False
    if cost_words.is_container(case.resource_id):
        return True
    return kind_words(case.resource_type)[1] == "resource" and _id_like(text_of(case.resource_name, MAX_NAME))


def _automated_at(owner: dict) -> object:
    """When something that is no person last changed the resource, as the owner record keeps it: the newest write of one (`automatedAt`), and for a record from before it the last change when its
    author has no @ in the name."""
    return owner.get("automatedAt") if "automatedAt" in owner else (owner.get("changedAt") if "@" not in str(owner.get("changedBy") or "@") else "")


def automation_since(case: CaseRecord | None, now: dt.datetime) -> str:
    """The time (a stamp) of the newest write to the resource by something that is no person, when it is within AUTOMATION_DAYS days of `now`, else "": the Activity Log names it (the owner record keeps
    the newest, `automatedAt`; a record from before it has only the last change). A request keeps it (`preconditions["automated"]`), so that every channel says the same words."""
    owner = case.owner if case is not None and isinstance(case.owner, dict) else {}
    when = parse_time(_automated_at(owner))
    return when.strftime(TIME_FORMAT) if when is not None and _utc(now) - when <= dt.timedelta(days=AUTOMATION_DAYS) else ""


def automation_every(case: CaseRecord | None) -> int:
    """How far apart, in minutes, the runs of the thing that keeps writing to the resource are, as the owner record keeps it (`automatedEvery`, ownership.rhythm); 0 when it has none or the record is
    from before it."""
    owner = case.owner if case is not None and isinstance(case.owner, dict) else {}
    every = owner.get("automatedEvery")
    return every if isinstance(every, int) and not isinstance(every, bool) and every > 0 else 0


def every_text(minutes: int) -> str:
    """How far apart the runs of an automation are, in words: minutes below an hour and a half, hours below a day and a half, then days."""
    if minutes < 90:
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    return f"{round(minutes / 60)} hours" if minutes < 36 * 60 else f"{round(minutes / 1440)} days"


def automation_by(case: CaseRecord | None) -> dict:
    """What the Activity Log says rewrites the resource, as the owner record keeps it (`automatedBy`, ownership.writer_of); {} when it says nothing or the record is from before it."""
    owner = case.owner if case is not None and isinstance(case.owner, dict) else {}
    found = owner.get("automatedBy")
    return found if isinstance(found, dict) else {}


def policy_fields(fields: object) -> str:
    """The fields that an Azure Policy manages, as a person reads them: a tag as "the tag Name", any other as its path; at most three. "" when none is named."""
    parts: list[str] = []
    for name in (fields[:3] if isinstance(fields, list) else []):
        found = re.fullmatch(r"tags\[(.+)\]", name.strip()) if isinstance(name, str) else None
        text = f"the tag {plain(found.group(1), 60)}" if found and plain(found.group(1), 60) else plain(name, 60) if isinstance(name, str) and not found else ""
        if text:
            parts.append(text)
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}" if parts else ""


def policy_phrase(writer: object) -> str:
    """The policy that rewrites a resource, as one noun phrase: `Azure Policy "its display name"` (the newest), or "An Azure Policy" when Azure gave no name. Azure's words, cleaned and cut."""
    policy = writer.get("policy") if isinstance(writer, dict) else None
    names = [plain(name, 80) for name in (policy.get("names") if isinstance(policy, dict) and isinstance(policy.get("names"), list) else []) if isinstance(name, str)]
    first = next((name for name in names if name), "")
    return f'Azure Policy "{first}"' if first else "An Azure Policy"


def modifies_only(writer: object) -> bool:
    """Whether everything that rewrites the resource is Azure Policy with an effect that only changes what exists (modify, append), as ownership.writer_of says: nothing that rewrites it can make it again
    once it is deleted."""
    policy = writer.get("policy") if isinstance(writer, dict) else None
    return isinstance(policy, dict) and writer.get("direct") == 0 and bool(policy.get("effects")) and set(policy["effects"]) <= {"modify", "append"}


def may_deploy(writer: object) -> bool:
    """Whether Azure Policy with the effect deployIfNotExists rewrote the resource: it deploys what is missing, so it may make a deleted resource again."""
    policy = writer.get("policy") if isinstance(writer, dict) else None
    return isinstance(policy, dict) and "deployIfNotExists" in (policy.get("effects") or ())


def policy_words(writer: object, ago: str, again: str) -> str:
    """The warning of a request about a resource that only Azure Policy rewrites (ownership.writer_of), or "" when something else does too or nothing says so. A policy that modifies or appends changes
    what exists and never makes a resource that was deleted, so a delete is not undone by it; one that deploys what is missing can make a deleted resource again. `ago` is how long ago it last wrote,
    and `again` says how often (" and repeats about every 83 minutes") or nothing."""
    if not isinstance(writer, dict) or not isinstance(writer.get("policy"), dict) or writer.get("direct") != 0 or not ago:
        return ""
    if modifies_only(writer):
        what = policy_fields(writer["policy"].get("fields")) or "what it lists"
        return f"{policy_phrase(writer)} changed this {ago}{again}. It only modifies {what}. A delete is not undone by it."
    if may_deploy(writer):
        return f"{policy_phrase(writer)} changed this {ago}{again}. It deploys what is missing, so a deleted resource may be made again. Change it in the policy."
    return ""


def automation_words(since: object, now: dt.datetime, every: object = 0, writer: object = None) -> str:
    """The warning for a request about a resource that something that runs by itself changed at `since` (a stamp): the guard's sentence of HOLD_WORDS with how long ago, how far apart its runs are when it
    has a rhythm (`every`, in minutes), that a change by hand is undone, and where to change it. When the Activity Log shows that only Azure Policy rewrites it (`writer`), the words are the policy's
    (policy_words): what it changes, and whether a delete lasts. Code's words, with no name and no id; "" without a time that can be read."""
    _, ago = ago_text(now, since) if isinstance(since, str) else (None, "")
    rhythm = isinstance(every, int) and not isinstance(every, bool) and every > 0
    repeats = f" It repeats about every {every_text(every)}." if rhythm else ""
    if (said := policy_words(writer, ago, f" and repeats about every {every_text(every)}" if rhythm else "")):
        return said
    return f"{HOLD_WORDS['automation'][1].format(when=ago)}{repeats} {AUTOMATION_UNDONE} {AUTOMATION_ACT}" if ago else ""


def automation_note(case: CaseRecord | None, now: dt.datetime) -> str:
    """The warning that goes with a request about this finding, or "" when nothing that runs by itself changed the resource within AUTOMATION_DAYS days. It holds nothing back: nothing changes in
    Azure when a person answers, and a change by hand on a resource that something rewrites would be undone, so the advice is to change it where it is defined. The caller exempts what Meternaut planted."""
    return automation_words(automation_since(case, now), now, automation_every(case), automation_by(case))


def heads_up_of(plan: PlanRecord | None, now: dt.datetime, *, answered: bool = False, case: CaseRecord | None = None) -> str:
    """The warning of an open request of advice, or of a change of the family that works on real resources, from the time that it kept (automation_words), as one safe line; "" for any other request.
    `answered` asks for it of a request that a person answered too: the page that says what to do next after "worth acting on" still warns that a change by hand would not last. A request that
    was made before the rhythm was kept takes it from its case, when the Watch has looked at the resource since."""
    found = shown(plan.family) if plan is not None else None
    pre = plan.preconditions if plan is not None and (plan.family == ADVISE or found is not None and found.real) and (plan.state == "open" or answered) and isinstance(plan.preconditions, dict) else {}
    every = pre.get(AUTOMATED_EVERY) or automation_every(case)
    return plain(automation_words(pre.get(AUTOMATED), now, every, automation_by(case)), 300)


def held_reason(case: CaseRecord | None, now: dt.datetime) -> str:
    """Why no request is made for a finding, or one that was made is taken back (one of HELD_REASONS), and "" when none is held. `unchecked`: the finding asks to delete the resource and who
    changed it was not looked up, or could not be (a read that failed, or a run whose reads were used up, or a Watch that never looks it up). `impact`: the finding still asks to delete a resource of
    the network (a measured zero, and a kind that others do not share) and the check of what depends on it was not made to the end (cases/impact.py). An automation that manages the resource holds
    nothing back: it is a warning on the request (automation_note). The caller exempts what Meternaut planted."""
    if case is None:
        return ""
    owner = case.owner if isinstance(case.owner, dict) else {}
    about_a_resource = advice_of(case) is None and not cost_words.is_container(case.resource_id)  # a recommendation of Advisor, or about a whole subscription or group, is not the deletion of a resource
    if about_a_resource and _asked_delete(case) and not owner.get("lookedUp"):
        return "unchecked"
    return "impact" if about_a_resource and case.recommendation == "delete" and needs_impact(case.resource_type) and not shared(case.resource_type) and measured_zero(case.facts) and not _checked(case.facts) else ""


def taken_back(plan: PlanRecord | None, case: CaseRecord | None = None) -> str:
    """The reason that Meternaut gave when it took an open request back (a key of TAKEN_BACK), or "" when it did not. The plan keeps it (`preconditions["takenBack"]`), written with its end: what a
    case keeps in `learned` is made again at every judgment. A request that was taken back before that has it in the `learned` of its case."""
    pre = plan.preconditions if plan is not None and isinstance(plan.preconditions, dict) else {}
    learned = case.learned if case is not None and isinstance(case.learned, dict) else {}
    taken = pre.get("takenBack") or learned.get("taken")
    return taken if isinstance(taken, str) and taken in TAKEN_BACK else ""


def taken_back_words(plan: PlanRecord | None, why: str) -> str:
    """The sentence of TAKEN_BACK for a reason that `taken_back` gave: `left-alone` is the reason that closes the note of a held finding (the reason that it was held stays in its preconditions) and
    the reason that takes back a request of a change when a person marked the resource do-not-touch, and each has the words that are true for it."""
    pre = plan.preconditions if plan is not None and isinstance(plan.preconditions, dict) else {}
    return TAKEN_BACK["left-alone-request" if why == "left-alone" and not isinstance(pre.get(HELD), str) else why]


def made_under_old_rules(case: CaseRecord | None, plan: PlanRecord) -> bool:
    """Whether an open advise request asks to delete (the words of its title) although the case would not be a deletion now (proposal_of): a resource that others share, or a measurement that does not
    show that nothing used it. It was made when a deletion could be asked on less than the rules ask for."""
    return (plan.family == ADVISE and plan.title.startswith(VERBS["delete"]) and case is not None and case.recommendation == "delete" and proposal_of(case) != "delete")


# Why no request is made for a finding of the investigation or an Advisor recommendation (why_not_ask), in the order that it is judged: their keys, and their words in the History and in the end note of the
# investigation. The first that holds is the one that is said. The pages read it too (the start page counts the findings that nobody is asked about by reason), so it is here, with the other rules of what is asked.
UNPRICED, UNMEASURED, UNCONFIRMED, NO_FIGURE = "unpriced", "unmeasured", "unconfirmed", "no-figure"
NOT_ASKED = {UNPRICED: "no saving was priced from the bill", UNMEASURED: "nothing was measured of {their} use",
             UNCONFIRMED: "the second review did not agree that the switch can be made, or the first was not sure",  # {their}: "its" for one case and "their" for more, so that the words agree with the number
             NO_FIGURE: "no saving in dollars is counted from Azure Advisor"}  # an alternative of a purchase that saves more has a figure of its own that is not counted, so this is not "Advisor gave none"
NO_MEASUREMENT = "no measurement backs this finding; a person has to judge it"  # what a case says when no measurement that code confirmed backs it (cases/decide.py): it is never proposed


def stated_saving(case: CaseRecord) -> float | None:
    """The saving of a finding as its request states it: the case's own figure, else Azure Advisor's."""
    return case.saving_usd_month if (case.saving_usd_month or 0) > 0 else advisor_saving(case)


def would_flag(case: CaseRecord | None) -> bool:
    """Whether a finding of the investigation asks for a look (proposal_of: a resource that others share is never asked to be deleted, and nothing that was not measured to zero is either) and no saving
    was priced for it. It is a flag once code has read what is around its resources (is_flag)."""
    return case is not None and case.detector == INVESTIGATION and not stated_saving(case) and proposal_of(case) == "investigate"


def read_around(facts: object) -> bool:
    """Whether code read something of what is around the resources of a case: its digest of cases/surroundings.py holds a resource that was read (a digest of resources that are all unknown is no read). The
    check of cases/impact.py, which a private endpoint has, is no such digest: that kind keeps the way that its findings were asked about."""
    found = _surroundings_digest(facts)
    states = found.get("states") if found is not None else None
    return isinstance(states, dict) and any(isinstance(n, int) and not isinstance(n, bool) and n > 0 for state, n in states.items() if state != "unknown")


def is_flag(case: CaseRecord | None) -> bool:
    """Whether a finding of the investigation is a flag: it asks for a look, no saving was priced for it, and code read what is around its resources (the digest of cases/surroundings.py). A flag is asked
    about although no saving is stated and nothing was measured of the use of its resources: what a person is given to look at is what code read, with where it read it, and the page says that nothing was
    measured and what the finding costs. A finding that asks for a change, or that has a saving, or that nothing was read around is judged by the rules of asking as it always was (why_not_ask)."""
    return would_flag(case) and read_around(case.facts)  # type: ignore[union-attr]


def why_not_ask(case: CaseRecord) -> str | None:
    """None when a finding gives a person something to decide with; otherwise why not, the first key of NOT_ASKED that holds. A recommendation of Azure Advisor (its own case, made by code) that states
    no saving is held back (NO_FIGURE): none in dollars, or an alternative of a purchase that saves more, whose figure is not counted; one that cannot say what to look at keeps its own words
    (says_nothing), and one that carries the finding of an older check about the same resource (`also` in its digest: the check's lead is left to this case) is asked about as before, because nothing else
    would ask about the resource. A finding of the investigation is held back when code priced no saving for it, whatever its resource costs (UNPRICED); when no measurement of the resource was read
    (NO_MEASUREMENT: UNMEASURED), whatever it saves; or, when the finding is a switch to another price of the price list (pricing.is_switch), unless the second AI agreed and the first was sure enough
    (UNCONFIRMED): nothing in the bill or in a measurement can check that this resource can move to that tier, so both AIs must be sure. A flag (is_flag) is held back by none of the first two: it asks
    for a look, and what it gives a person to decide with is what code read around its resources. The older detectors state their own figure or none, and a person is
    asked about them as ever."""
    if case.detector == ADVISOR:
        return None if stated_saving(case) or says_nothing(case) or (advisor_digest(case) or {}).get("also") else NO_FIGURE
    if case.detector != INVESTIGATION:
        return None
    flag = is_flag(case)  # asked about as a look: nothing is stated or measured, and what code read of its surroundings is what a person is given
    if not stated_saving(case) and not flag:
        return UNPRICED
    if NO_MEASUREMENT in case.objections and not flag:
        return UNMEASURED
    return UNCONFIRMED if pricing.is_switch(case.facts) and ((case.learned or {}).get("skeptic") != "agree" or (case.confidence or 0) < SURE_ENOUGH) else None


def held_of(plan: PlanRecord | None) -> str:
    """The reason that the request of a held finding (state HELD) was made for, a key of HOLD_WORDS, or "" for every other request."""
    reason = plan.preconditions.get(HELD) if plan is not None and plan.state == HELD and isinstance(plan.preconditions, dict) else None
    return reason if isinstance(reason, str) and reason in HOLD_WORDS else ""


def hold_of(plan: PlanRecord | None, case: CaseRecord | None, now: dt.datetime) -> Hold | None:
    """Why no request is made for the held finding of this request, in the sentences of HOLD_WORDS (the same for the page, the letter and the proposal); None for every other request. How long ago
    something that runs by itself changed the resource comes from the owner record of the case."""
    reason = held_of(plan)
    if not reason:
        return None
    heading, why, needs = HOLD_WORDS[reason]
    if reason == "waiting" and is_flag(case):
        why = FLAG_WAITING
    owner = case.owner if case is not None and isinstance(case.owner, dict) else {}
    return Hold(reason, heading, why.format(when=ago_text(now, str(_automated_at(owner) or ""))[1] or "lately"), needs)


def _advisor_headline(problem: str, scope: str, name: str, group: str, subscription_name: str, subscription: str) -> str:
    """The title of an Advisor recommendation: Advisor's own sentence, and then what it is about in brackets: the subscription by its name (the start of its id when the name was not read), the
    resource group, or the resource and its group."""
    problem = problem.rstrip(".")
    if scope == "subscription":
        label = text_of(subscription_name, 80) or text_of(subscription, 40)[:8]
        return f"{problem} (subscription {label})" if label else problem
    if scope == "group":
        label = text_of(group or name, 90)
        return f"{problem} (resource group {label})" if label else problem
    label = text_of(name, MAX_NAME)
    place = f" in group {text_of(group, 90)}" if group else ""
    return f"{problem} ({label}{place})" if label and not _id_like(label) else f"{problem}{place}"


def shared(rtype: object) -> bool:
    """Whether a type of resource is one that others share (SHARED)."""
    return isinstance(rtype, str) and rtype.strip().lower().startswith(SHARED)


def needs_impact(rtype: object) -> bool:
    """Whether a proposal to delete a resource of this type needs a check of what depends on it to the end (cases/impact.py): a resource of the network, and any that others share."""
    return isinstance(rtype, str) and (rtype.strip().lower().startswith("microsoft.network/") or shared(rtype))


def _impact_digest(facts: object) -> dict | None:
    """The digest of the impact check that a case keeps in its facts, or None when it holds none that has a verdict of IMPACT_VERDICTS."""
    found = facts.get(IMPACT) if isinstance(facts, Mapping) else None
    return found if isinstance(found, dict) and found.get("verdict") in IMPACT_VERDICTS else None


def _checked(facts: object) -> bool:
    """Whether the impact check of a case read everything that it asks (a read that failed, or one that was not made, is not a check)."""
    found = _impact_digest(facts)
    return found is not None and found.get("complete") is True


def impact_read_at(facts: object) -> str:
    """When the digest of the impact check that a case keeps was read (a stamp), or "" when it holds none."""
    found = _impact_digest(facts)
    return str(found.get("readAt") or "") if found is not None else ""


IMPACT_FRESH_DAYS = 14  # a request to delete a resource that has a check of what depends on it is made only while the digest of that check is not older: the Watch reads it again after IMPACT_AGE_DAYS (cases/run.py)


def impact_names_writer(facts: object) -> bool:
    """Whether the digest of the check of what depends on a resource is of the current version (IMPACT_VERSION) and says who rewrites the resource (`writer` in its facts, even when that is nobody):
    an older digest is read again."""
    found = _impact_digest(facts)
    inner = found.get("facts") if found is not None else None
    return isinstance(inner, dict) and isinstance(inner.get("writer"), dict) and found.get("v") == IMPACT_VERSION


def impact_known(facts: object, now: dt.datetime) -> str:
    """What the check of what depends on a resource lets a request to delete it say: "" when the case holds no digest of the check, or one that was read more than IMPACT_FRESH_DAYS ago (a check that nobody
    renewed is not one), "keep" when its verdict is that something uses the resource, and "ok" for any other verdict: the person reads the digest, with what could not be read, before they approve."""
    found = _impact_digest(facts)
    read = parse_time(found.get("readAt")) if found is not None else None
    if found is None or read is None or _utc(now) - read > dt.timedelta(days=IMPACT_FRESH_DAYS):
        return ""
    return "keep" if found["verdict"] == "keep" else "ok"


def service_gone(facts: object, now: dt.datetime) -> bool:
    """Whether the check of what depends on a private endpoint found, lately (IMPACT_FRESH_DAYS), that the service that it points at is gone and that no connection of the endpoint is approved or pending:
    nothing can reach the resource through it, and a service that is gone does not come back by waiting for it, which is what the second AI doubted. Only the facts that code wrote are read, never a
    word of an AI."""
    found = _impact_digest(facts)
    inner = found.get("facts") if found is not None else None
    return impact_known(facts, now) == "ok" and isinstance(inner, dict) and inner.get("service") == "gone" and inner.get("state") in ("disconnected", "rejected")


def _priced(case: CaseRecord | None) -> pricing.Saved | None:
    """What code computed from the bill lines that a finding of the investigation names (cases/pricing.py), read again; None when the finding has no figure of that kind. The cost of the finding bounds
    it, except for a group, whose resources are each bounded by their own cost when the figure is made."""
    if case is None:
        return None
    return pricing.saved(case.facts, None if group_of(case) is not None else _figure(case.cost_usd_30d), kind_words(case.resource_type, case.resource_id)[1])


CHARGES_SHRUNK, CHARGES_SWITCHED = "Charges it would shrink", "Charges it would switch"  # the label of the row of the charges that a change touches: one that costs more on its new price does not shrink, so the figure says switch


def _charges(priced: pricing.Saved) -> str:
    return CHARGES_SWITCHED if priced.dearer else CHARGES_SHRUNK


def advisor_estimate(case: CaseRecord | None) -> bool:
    """Whether the figure of a case is Azure Advisor's own estimate, which no cost line of the resource backs (the page calls it a Scenario and says so): a recommendation of Advisor, or a finding of the
    investigation that asks for a change and that code could not price from the bill lines that it names. The bill has nothing to hold such a figure against (cases/verify.py)."""
    return case is not None and (case.detector == "advisor-cost" or (case.detector == "investigation" and case.recommendation == "change" and _priced(case) is None))


def restore_file(case: CaseRecord | None) -> Restore | None:
    """The file that makes the resource of a finding again (cases/restore.py), as the case keeps it in its facts and checked again here: None when the case holds none that the module accepts."""
    found = restore.kept(case.facts.get(restore.KEY)) if case is not None and isinstance(case.facts, Mapping) else None
    return None if found is None else Restore(found["file"], found["bicep"], tuple(text_of(note, 240) for note in found["notes"]), found["readAt"], found["data"])


def undo_of(made: Restore | None, noun: str, undo: Undo) -> Undo:
    """The undo of a delete: what the family says, or, when the case holds a file that makes the resource again, that file and what it does not bring back."""
    if made is None:
        return undo
    return Undo(False, text_of(" ".join([MADE_AGAIN.format(noun=noun), *made.notes]), 400), short=MADE_AGAIN_SHORT.format(noun=noun))


def impact_of(case: CaseRecord | None, now: dt.datetime | None = None, digest_only: bool = False) -> Impact | None:
    """What removing the resource of a finding would do: the digest of cases/impact.py (the verdict is code's: no model sees it or changes it), cleaned again here. A finding of the investigation that
    asks whether the resource is used or asks to delete it has the block whatever its digest: with none, the line that says that nothing was analysed. A finding that holds a digest has it whatever
    found the finding (the older checks of Meternaut read the private endpoint too), and `digest_only` (a request of a change that deletes the resource) shows nothing for a finding that holds none.
    None for every other finding. A figure that code worked out from the bill lines does not switch it off: what a change would save is not whether anything depends on the resource."""
    if case is None or not (_impact_digest(case.facts) is not None or (_idle(case) and not digest_only)):
        return None
    found = _impact_digest(case.facts)
    if found is None:
        return Impact("", (), (), (), "", "", NOT_ANALYSED)

    def lines(key: str, limit: int) -> tuple[str, ...]:
        value = found.get(key)
        return tuple(text for text in (text_of(item, limit) for item in value if isinstance(item, str)) if text) if isinstance(value, list) else ()

    rows = found.get("rows")
    rows = tuple((text_of(row[0], 60), text_of(row[1], 240), text_of(row[2], 90)) for row in rows if isinstance(row, list) and len(row) == 3) if isinstance(rows, list) else ()
    reasons, missing = lines("reasons", 240), lines("unchecked", 160)
    first = text_of(reasons[0].partition(". ")[0].rstrip("."), 190) + "." if reasons else ""  # a card and a letter have room for the first sentence of the first reason: the page has them all
    when = parse_time(found.get("readAt"))
    read = f"Checked {day_text(when.date().isoformat(), now)}." if when else "The day of this check is not known."  # the day of the read, in UTC: nothing here says "today" or "yesterday"
    gaps = [item for item in missing if item not in NEVER_SEEN]
    unchecked = f"Not read: {and_list(gaps)}." if gaps and not any(reason.startswith("Not read:") for reason in reasons) else ""  # the reasons of a verdict to check first say it already
    return Impact(found["verdict"], reasons, rows, lines("removal", 400), text_of(found.get("undo"), 300), unchecked,
                  " ".join(part for part in (IMPACT_SAYS[found["verdict"]], first, read, "" if found.get("complete") is True else "Not everything could be read.") if part), read)


def _surroundings_digest(facts: object) -> dict | None:
    """The digest of cases/surroundings.py that a case keeps in its facts, or None when it holds none of the current version."""
    found = facts.get(SURROUNDINGS) if isinstance(facts, Mapping) else None
    return found if isinstance(found, dict) and found.get("v") == SURROUNDINGS_VERSION and isinstance(found.get("rows"), list) else None


def surroundings_read_at(facts: object) -> str:
    """When the digest of what is around the resources of a case was read (a stamp), or "" when it holds none."""
    found = _surroundings_digest(facts)
    return str(found.get("readAt") or "") if found is not None else ""


def surroundings_of(case: CaseRecord | None, now: dt.datetime | None = None) -> Surroundings | None:
    """What is around the resources of a finding: the digest of cases/surroundings.py, cleaned again here (code made it, no model sees it). None for a case that holds none."""
    found = _surroundings_digest(case.facts) if case is not None else None
    if found is None:
        return None

    def lines(key: str, limit: int) -> tuple[str, ...]:
        value = found.get(key)
        return tuple(text for text in (text_of(item, limit) for item in value if isinstance(item, str)) if text) if isinstance(value, list) else ()

    rows = tuple((text_of(row[0], 60), text_of(row[1], 240), text_of(row[2], 90)) for row in found["rows"] if isinstance(row, list) and len(row) == 3)
    gaps = lines("unchecked", 160)
    when = parse_time(found.get("readAt"))
    return Surroundings(lines("lines", 240), rows, f"Not read: {and_list(gaps)}." if gaps else "",
                        f"Read {day_text(when.date().isoformat(), now)}." if when else "The day of this read is not known.")


def measured_zero(facts: object) -> bool:
    """Whether the facts of a finding hold a measurement that shows that nothing used the resource: a total of nil over a window that had a value on at least MEASURED_DAYS days, and no cited
    measurement of it that shows anything (a deletion needs that none of its cited totals is above nil). No data, a read that failed and a few days are not a measurement. Only a platform metric,
    of the resource or of its parent, is one (`metricSources` names the source of a signal), and a case that holds a signal that shows use (`showsUse`) has none."""
    found = facts if isinstance(facts, Mapping) else {}
    totals, days = found.get("metrics"), found.get("metricDaysWithData")
    if not isinstance(totals, dict) or not isinstance(days, dict) or any(_figure(total) for total in totals.values()) or found.get("showsUse"):
        return False
    sources = found.get("metricSources") if isinstance(found.get("metricSources"), dict) else {}
    return any(_figure(total) == 0 and isinstance(days.get(name), int) and not isinstance(days.get(name), bool) and days[name] >= MEASURED_DAYS
               and (not isinstance(sources.get(name), dict) or sources[name].get("source") in BACKING_SOURCES) for name, total in totals.items())


def _asked_delete(case: CaseRecord) -> bool:
    facts = case.facts if isinstance(case.facts, dict) else {}
    return case.recommendation == "delete" or facts.get("asked") == "delete"


def about_use(facts: object, recommendation: object) -> bool:
    """Whether a finding of the investigation says that a resource is not used, or asks to delete it (its recommendation, or what its facts say it was asked)."""
    found = facts if isinstance(facts, Mapping) else {}
    return recommendation == "delete" or found.get("asked") == "delete" or found.get("basis") in USE_BASES


def _idle(case: CaseRecord) -> bool:
    """Whether a finding of the investigation says that a resource is not used, or asked to delete it."""
    return case.detector == "investigation" and about_use(case.facts, case.recommendation)


def proposal_of(case: CaseRecord | None) -> str | None:
    """What a case asks for. A resource that others share is never asked to be deleted, whichever check or AI found it: it asks for a look (the older checks judge a disconnected private endpoint worth
    deleting, and a person is asked to look at it). Any other resource is asked to be deleted only on a measured zero, whichever check or AI found it: a finding that asks to delete one that nothing
    measured asks for a look instead (the older checks read a fact, such as an address that nothing uses, and measure nothing). The investigation makes its cases so (investigate.py); this holds a
    case that an earlier version made to the same, and the cases of the older checks. Any other case asks what it recorded: the waste that Meternaut planted keeps its words (its facts say so)."""
    if case is not None and case.recommendation == "delete" and (shared(case.resource_type) or (not measured_zero(case.facts) and not _planted(case))):
        return "investigate"
    return case.recommendation if case is not None else None


def _planted(case: CaseRecord) -> bool:
    """Whether the facts of the case declare the waste as planted by Meternaut itself (evidence.model_lead): it is deleted on what code read, and it keeps its words."""
    return isinstance(case.facts, dict) and case.facts.get("planted") is True


def still_used(case: CaseRecord | None) -> bool:
    """Whether a finding of the investigation is the question whether one resource is still used: it asks for a look, it asked to delete the resource or says that nothing uses it, and either the
    resource is one that others share or no measured zero lets it ask for more. A figure that code worked out from the bill lines does not change that: what a change would save is not whether
    anything uses the resource."""
    return (case is not None and _idle(case) and proposal_of(case) == "investigate" and group_of(case) is None
            and (shared(case.resource_type) or _asked_delete(case) or not measured_zero(case.facts)))


def acting_risk(case: CaseRecord | None) -> Risk:
    """The risk of doing what a request suggests, which is not the risk of answering it (that changes nothing in Azure): worked out by code from the kind of resource and the evidence level. Never
    low, because a change is at least a medium risk; high for a resource that others share when nothing measured shows that nothing uses it. What could go wrong is said from the facts of the
    finding of the investigation: what was measured of the use of the resource, or that nothing was, and what the second AI doubts. A request of Azure Advisor and of an older check keeps its sentences."""
    if case is None:
        return Risk("medium", NO_FINDING, True)
    if _commitment(case):
        return Risk("high", ADVISOR_RISK, True)  # a commitment is a one-way door, whatever else is known
    verb = verb_of(case)  # the sentence follows the verb of the title: it says what that verb does, and not what the basis of the finding would suggest
    if verb == CHANGE_VERBS["commit"]:
        return Risk("high", COMMIT_RISK, True)
    verdict = (_impact_digest(case.facts) or {}).get("verdict")  # what the check of what depends on it found outranks the guess from the kind of resource
    if verdict in ("safe", "keep"):
        return Risk("medium" if verdict == "safe" else "high", SAFE_RISK if verdict == "safe" else KEEP_RISK, True)  # a change is never a low risk: the reads cannot see everything
    group = group_of(case)
    others = shared(group.kind if group is not None else case.resource_type)
    proven = group is None and measured_zero(case.facts)
    removes = verb in (VERBS["delete"], CHANGE_VERBS["remove"], LOOK)  # a title that deletes, removes or asks whether the resource is used: the use of the resource is what is at stake
    level = "high" if others and not proven else "medium"
    if case.detector == INVESTIGATION:
        from . import proposals

        if group is None and proposals.settings(case.facts):
            level = family_words.setting_level()  # a finding that carries a setting is the act that the family lowering a number makes: it has that family's level, so the risk does not change with the owner's gate
        # What could go wrong is said from the facts of the finding: what was measured of the use, and what the second review doubts. No sentence made from the kind of the resource alone: it would read the same for every request about it.
        return Risk(level, " ".join(part for part in (use_words(case), doubt_said(doubt_of(case))) if part), True)
    parts = ([UNPROVEN] if removes and _idle(case) and not proven else []) + ([SHARED_RISK] if others else [])
    return Risk(level, " ".join(parts or [RARE_USE if proven and removes else CHANGE_RISK]), True)


def doubt_said(doubt: str) -> str:
    """What the second review doubts, as one sentence that marks the words as its own: `Objection: "..."`. The same sentence in the risk of advice, on the card and in the letter of a change; empty when it raised none."""
    return f'Objection: "{doubt}"' if doubt else ""


def doubt_line(brief: "Brief") -> str:
    """The sentence of what the second review doubts that a card and a letter of a change add under "What could go wrong": the words of the family that makes the change say what is not known, and
    nothing of what the second review doubted, which "A second review agreed, with a caution." says that there is. Empty when it raised no objection, and for advice, whose risk says it already."""
    return doubt_said(brief.doubt) if brief.doubt and brief.doubt not in brief.risk.text else ""


def use_words(case: CaseRecord) -> str:
    """What was measured of the use of the resource, one sentence for each measurement (at most two), each with what a measurement cannot show: "The Sessions metric was 0 in 30 days, which does not
    show what depends on it." The second says "either" and does not say it again. A finding that no metric was cited for and that no check of what depends on it looked at says that nothing was
    measured, and what a read of Azure cannot see; when that check ran (its traffic and its reads of Resource Graph are in the block "Impact") nothing is said here, because "nothing was measured" would
    be false. A finding about many resources says that the first measurement is the first resource's."""
    facts = _metric_facts(case)
    many = group_of(case) is not None
    if not facts:
        if _impact_digest(case.facts) is not None:
            return ""
        return NOT_MEASURED_USE.replace("Its use", "Their use").replace("on it", "on them") if many else NOT_MEASURED_USE
    sentences = []
    for place, fact in enumerate(facts):
        shows = "it either" if place else f"what depends on {'them' if many else 'it'}"
        sentences.append(f"the {fact.label} metric was {fact.value}, which does not show {shows}.")
    first = f"For the first of them, {sentences[0]}" if many else f"{sentences[0][:1].upper()}{sentences[0][1:]}"
    return " ".join([first, *(f"{said[:1].upper()}{said[1:]}" for said in sentences[1:])])


def check_first(case: CaseRecord | None) -> tuple[str, ...]:
    """What to check before acting on a finding that asks whether a resource is still used (CHECK_FIRST), unless the impact check made that: its reasons say what to check."""
    return CHECK_FIRST if still_used(case) and _impact_digest(case.facts) is None else ()


def verb_of(case: CaseRecord | None, recommendation: str | None = None) -> str:
    """The verb of the headline of a finding, from what it asks for: "Consider deleting" for a deletion that a measured zero backs, "Scale down", "Switch", "Turn off", "Remove" or "Buy a commitment for"
    for a change that the finding states in typed form and names by its action (a setting that it proposes to lower makes it a "Scale down" when it names no action), "Keep", and "Look at" for every
    finding that names no change (a look, or a change that no typed action names: the AI's words are never part of a title)."""
    proposal = proposal_of(case) if case is not None else recommendation
    if proposal == "change":
        from . import proposals

        facts = case.facts if case is not None else None
        return CHANGE_VERBS.get(pricing.action_of(facts) or ("reduce" if proposals.settings(facts) else ""), LOOK)
    return VERBS.get(proposal or "", LOOK)


def switch_ends(case: CaseRecord | None, otherwise: str = "") -> str:
    """What a switch is from and to, as the end of a phrase (" from Standard Deployment to Basic Deployment"), from the names that the digest of its figure keeps (pricing.ends): only the target when the
    bill's own name is not kept, and `otherwise` when no name is. Never a word that is not plain."""
    now, to = pricing.ends(case.facts if case is not None else None)
    return f" from {now} to {to}" if now and to else f" to {to}" if to else otherwise


def _price(case: CaseRecord | None) -> Mapping:
    """The typed digest of the figure that code worked out (cases/pricing.py), read again; empty when the case has none or it is not as it should be."""
    found = case.facts.get(pricing.KEY) if case is not None and isinstance(case.facts, dict) else None
    price = found.get("price") if isinstance(found, Mapping) else None
    return price if isinstance(price, Mapping) and _priced(case) is not None else {}


def change_of(case: CaseRecord | None) -> str:
    """What a reduction changes, from what to what, as the end of a phrase ("capacity units from 4 to 2"): the settings that the finding proposes, else the numbers that code priced it from (one charge
    of the bill from a quantity to another, or a number that a tool read). Empty when the finding states none, and for a finding about many resources."""
    if case is None or group_of(case) is not None:
        return ""
    from . import proposals

    found = proposals.settings(case.facts)
    if found:
        return and_list([f"{proposals.label(item.path)} from {proposals.shown(item.now)} to {proposals.shown(item.to)}" for item in found])
    price = _price(case)
    start, target, on = _figure(price.get("from")), _figure(price.get("to")), price.get("on")
    if start is None or target is None:
        return ""
    if price.get("form") == "quantity":
        charge, where = price.get("charge"), pricing.window(price)
        named = f"the {charge} charge" if isinstance(charge, str) and len(charge) <= 40 and pricing.PLAIN.fullmatch(charge) else "one charge"
        return f"{named} from {number_text(start)} to {pricing.billed(target, price.get('unit'))}" + (f" in {where}" if where else "")
    return f"{proposals.label(on)} from {number_text(start)} to {number_text(target)}" if price.get("form") == "ratio" and isinstance(on, str) and pricing.NAME.fullmatch(on) else ""


def off_words(case: CaseRecord | None, many: bool = False) -> str:
    """When a schedule turns the resource off: "on 2 of every 7 days" when the AI states on how many days of how many it is needed, else "when it is not needed"."""
    price = _price(case)
    days, span = price.get("days"), price.get("span")
    return f"on {span - days} of every {span} days" if not many and _whole(days) and _whole(span) and days < span else TURN_OFF_WHEN[many]


def part_of(case: CaseRecord | None, verb: str) -> str:
    """"part of " for a removal that takes away less than the finding costs, else "": what a removal removes is the charges that the finding names, and "Remove the gateway" says that the whole cost goes.
    That is so when the saving that code worked out is the whole cost of the last 30 days; with charges that stay, or with no cost to hold it against, only part is removed. With no figure at all nothing
    says either, and the title says what it always said."""
    found = _priced(case) if verb == CHANGE_VERBS["remove"] else None
    cost = _figure(case.cost_usd_30d) if case is not None else None
    return "" if found is None or (cost is not None and found.low >= REMOVES_ALL * cost) else "part of "


def headline_of(family: str, name: str, group: str, rtype: str, recommendation: str | None, plan_title: str = "", plan: PlanRecord | None = None, together: Group | None = None,
                case: CaseRecord | None = None) -> str:
    """The request in one line: a verb, the thing and the place. Written by code from the kind of change, never by a model. `together` is the group that a case stands for (group_of), when it
    stands for many resources: the line then says how many, of what kind and in how many groups, and names the first. A case that is an Advisor recommendation (`case`) says it in Advisor's
    own words (advice_of), then what it is about. A finding that only asks for a look says why when its typed basis can say it in a fixed phrase that fits any resource (BASIS_TITLES): "Look at the
    disk x, because nothing may be using it". A change says what it does and, when the finding states it, from what to what: "Scale down the gateway x: capacity units from 4 to 2", "Switch the
    firewall x from Standard Deployment to Basic Deployment" (the names of both ends of its figure), "Turn off the machine x on 2 of every 7 days"."""
    place = f" in group {text_of(group, 90)}" if group else ""
    label = text_of(name, MAX_NAME) or "this resource"
    said = words_of(family, plan, rtype, text_of(name, MAX_NAME), text_of(group, 90))
    if said is not None:
        return said.headline
    if shown(family) is None and family and family != ADVISE and plan_title:
        return text_of(plan_title, 160)
    if together is not None:
        return group_headline(together, name, verb_of(case, recommendation))
    words = advice_of(case)
    if words is not None and case is not None:
        return _advisor_headline(words[0], cost_words.scope_of(case.resource_id).kind or "resource", name, group, case.subscription_name, case.subscription_id)
    noun = kind_words(rtype, case.resource_id if case is not None else plan.resource_id if plan is not None else "")[1]
    if still_used(case):
        return f"Check whether the {noun} {label}{place} is still used"
    verb = verb_of(case, recommendation)
    facts = case.facts if case is not None and isinstance(case.facts, dict) else {}
    why = BASIS_TITLES.get(str(facts.get("basis"))) if verb == LOOK else None
    change = change_of(case)
    then = {CHANGE_VERBS["switch"]: switch_ends(case), CHANGE_VERBS["reduce"]: f": {change}" if change else "", CHANGE_VERBS["schedule"]: f" {off_words(case)}"}.get(verb, "")
    return f"{verb} {part_of(case, verb)}the {noun} {label}{place}{then}" + (f", because {why}" if why else "")


def asked_of(case: CaseRecord | None, rtype: str, together: Group | None) -> str:
    """What a person is asked about a request of advice that waits, in the words of its verb (ASKED): whether to switch, scale down, remove, delete, turn off or buy a commitment for what the title names,
    or to look closer, with what changes from what to what when the finding states it. A switch names both ends when its figure keeps them, and says "another price of the same service" when it keeps
    none. A finding of one of the checks of Meternaut says what the check found ("look closer at the disk, which is not attached to any virtual machine"), because that is what a person asks first. Code's
    words: no name of the estate is in it, only the kind of the resource."""
    thing = f"these {number_text(together.count)} {group_things(together)}" if together is not None else f"the {kind_words(rtype, case.resource_id if case is not None else '')[1]}"
    if advice_of(case) is not None:
        return ASKED.format(what="act on this recommendation of Azure Advisor")
    if still_used(case):
        return f"You are asked to find out whether {thing} is still used."
    change = change_of(case)
    what = ASKED_WHAT.get(verb_of(case), ASKED_WHAT[LOOK]).format(thing=thing, how=f" by lowering {change}" if change else "", when=off_words(case, together is not None), part=part_of(case, verb_of(case)),
                                                                  ends=switch_ends(case, OTHER_PRICE if case is not None and pricing.one_price(case.facts) else ""))
    found = DETECTOR_STATE.get(case.detector) if case is not None and together is None else None
    return ASKED.format(what=f"{what}, {found[2]}" if found else what)


LEGACY_TITLES = {"Consider reducing": CHANGE_VERBS["reduce"], "Consider switching": CHANGE_VERBS["switch"], "Consider scheduling": CHANGE_VERBS["schedule"],
                 "Consider a commitment for": CHANGE_VERBS["commit"]}  # how the title of a request made before 20 November 2026 begins: the lists of what was asked say it in the words of now (not "Consider removing": whether the whole cost went is not in the title)


def plan_headline(plan: PlanRecord) -> str:
    """The headline of a request from the plan alone (a list of decided requests needs no case): the stored title of an advise plan (one made before the verbs said what changes is said in them), the
    words of the family otherwise."""
    if plan.family == ADVISE:
        title = text_of(plan.title, 160)
        for old, new in LEGACY_TITLES.items():
            if title.startswith(f"{old} "):
                rest = title[len(old):]
                if new != CHANGE_VERBS["schedule"]:
                    return new + rest
                head, starting, first = rest.partition(", starting with ")  # the title of a group names its first resource at the end: "when they are not needed" goes before that
                return f"{new}{head} {TURN_OFF_WHEN[bool(starting)]}{starting}{first}"
        return title or headline_of(ADVISE, plan.resource_name, plan.resource_group, "", None)
    return headline_of(plan.family, plan.resource_name, plan.resource_group, type_of(plan.family, plan.preconditions), None, plan.title, plan)


def _verdict(case: CaseRecord | None) -> str:
    """What the second AI said, as the case kept it (CaseRecord.learned["skeptic"]: agree, disagree, unsure, or none when it was not asked); empty for a case that kept nothing."""
    learned = case.learned if case is not None and isinstance(case.learned, dict) else {}
    found = learned.get("skeptic")
    return found if isinstance(found, str) and found in ("agree", "disagree", "unsure", "none") else ""


def not_agreed(case: CaseRecord | None) -> bool:
    """Whether the second AI did not agree with the finding, or was not asked, as the case kept it. A request of a change that a person asked for after that is about a finding that the AIs did not settle."""
    return _verdict(case) in ("disagree", "unsure", "none")


def _agreed(case: CaseRecord | None, plan: PlanRecord | None) -> bool | None:
    """Whether the second AI agreed, as far as the records show: True, False, or None when the status moved on and no longer says. What it said (`_verdict`) outranks the status and the family of the
    plan: a case that a check holds back for a person has the verdict of the second AI as well, and a request for a change that a person asked for after the second AI doubted it is a request of
    a change family all the same."""
    verdict = _verdict(case)
    if verdict == "agree":
        return True
    if not_agreed(case):
        return False
    if plan is not None and shown(plan.family) is not None:
        return True
    if case is None:
        return None
    then = (plan.preconditions.get("caseStatus") if plan is not None and isinstance(plan.preconditions, dict) else None) or case.status
    if then in AGREED:
        return True
    if then in ("needs_human", "dropped", "error"):
        return False
    return None


def _code_note(text: str) -> bool:
    return any(text.startswith(prefix) for prefix in CODE_NOTES)


def _skeptic_step(case: CaseRecord) -> dict | None:
    for step in case.steps if isinstance(case.steps, (list, tuple)) else ():
        if isinstance(step, dict) and step.get("step") == "skeptic":
            return step
    return None


def _metrics(case: CaseRecord) -> dict:
    facts = case.facts if isinstance(case.facts, dict) else {}
    metrics = facts.get("metrics")
    return metrics if isinstance(metrics, dict) else {}


def past_line(digest: object) -> str:
    """The one line of a brief about how past requests like this were answered: "Of 4 past cases like this, 3 were approved. Savings came in at 92 percent of the estimate." The digest is what
    cases/learning.py keeps in `CaseRecord.learned["past"]`: n (the requests that a person answered), approved, `enough` (n is at least the smallest sample), ratio (what the cost lines
    showed as a share of what was predicted, when enough changes have both) and boomerangs. Without enough there is no line: with no history there is nothing to say, and nothing is said (no
    "there is no history" for a page, a card or a letter to carry). For a case that has no record of its past at all (it was found before there was one) there is no line either."""
    if not isinstance(digest, dict):
        return ""
    answered, approved = digest.get("n"), digest.get("approved")
    whole = isinstance(answered, int) and isinstance(approved, int) and not isinstance(answered, bool) and not isinstance(approved, bool)
    if digest.get("enough") is not True or not whole or not 0 <= approved <= answered:
        return ""
    text = f"Of {answered} past case{'' if answered == 1 else 's'} like this, {approved} {'was' if approved == 1 else 'were'} approved."
    ratio = _figure(digest.get("ratio"))
    if ratio is not None and ratio >= 0:
        text += f" Savings came in at {round(ratio * 100)} percent of the estimate."
    boomerangs = digest.get("boomerangs")
    if isinstance(boomerangs, int) and not isinstance(boomerangs, bool) and boomerangs > 0:
        text += f" {boomerangs} {'was' if boomerangs == 1 else 'were'} undone within weeks."
    return text


def _held_by_history(case: CaseRecord | None) -> bool:
    """Whether what past requests like this showed held the proposal of this case back for a person (cases/learning.py): both AIs agreed, and a person has to decide."""
    return case is not None and isinstance(case.learned, dict) and case.learned.get("held") == "history"


def _numbers_checked(metrics: dict, cited: int | None) -> str:
    """The sentence about the numbers that the AI quoted and that Meternaut checked against what the tools showed in the same run: how many were quoted and how many are right."""
    if not metrics and not cited:
        return "It cited no number that could be checked against Azure."
    total, right = cited or len(metrics), len(metrics)
    if total == 1:
        return "The figure it cited matches Azure." if right else "The figure it cited does not match Azure."
    return f"All {total} figures it cited match Azure." if right == total else f"None of the {total} figures it cited matches Azure." if not right else f"{right} of {total} figures it cited match Azure."


def confidence_of(case: CaseRecord | None, plan: PlanRecord | None = None) -> Confidence:
    """How sure it is, by code, from the second AI's verdict, the checks that fired and the share of the numbers that the AI cited and that code re-checked.

    High: both AIs agree, no check fired, every cited number was re-checked, and the first AI was sure. Low: a check held it back, the second AI did not agree (or gave no
    verdict), no number backs a finding of the investigation, the first AI was not sure enough, or past requests like this were rarely approved. Medium: the rest. The words say the level,
    what the second AI did, which check held it back, how many of the numbers that the AI quoted are right and what the history says: whole sentences, in that order."""
    if case is None:
        return Confidence("Low", "No record of the review is stored.")
    if _by_advisor(case):
        return Confidence("Medium", ADVISOR_SURE)
    if _by_pattern(case):
        return Confidence("Medium", PATTERN_SURE)
    held = _held_by_history(case)
    agreed = True if held else _agreed(case, plan)
    guards = [g for g in case.guards if isinstance(g, str)]
    investigated = case.detector == "investigation"
    metrics = _metrics(case)
    facts = case.facts if isinstance(case.facts, dict) else {}
    cited = facts.get("citedMetrics")
    cited = cited if isinstance(cited, int) and not isinstance(cited, bool) and cited >= len(metrics) else None
    step = _skeptic_step(case)
    asked = bool(case.models.get("skeptic")) if isinstance(case.models, dict) else step is not None
    first = _figure(case.confidence)
    unsure = first is not None and first < SURE_ENOUGH
    own = [o for o in case.objections if isinstance(o, str) and o.strip() and not _code_note(o)]
    low = bool(guards) or agreed is False or (investigated and not metrics) or unsure or held
    all_checked = not investigated or (bool(metrics) and (cited is None or cited == len(metrics)))
    level = "Low" if low else "High" if agreed is True and all_checked and (first is None or first >= CONFIDENT) else "Medium"
    pieces = ["The first review was not sure (low confidence)." if unsure else f"Confidence is {level.lower()}."]
    if agreed is True:
        pieces.append("A second review agreed, with a caution." if own and _verdict(case) == "agree" else "A second review agreed.")
    elif agreed is None:
        pieces.append("The verdict of the second review is not on record.")
    elif step is not None and step.get("ok") is False:
        pieces.append("The second review gave no verdict.")
    elif not asked:
        pieces.append("Only one review looked at it.")
    elif own:
        pieces.append("A second review doubted it.")
    else:
        pieces.append("The two reviews did not settle it.")
    if guards:
        pieces.append(" ".join(["A check held it back.", *(GUARD_WORDS.get(g, text_of(g, 40)) for g in guards[:2])]))
    if investigated:
        pieces.append(_numbers_checked(metrics, cited))
    if held:
        pieces.append("Past requests like this were rarely approved, so a person has to decide.")
    return Confidence(level, " ".join(pieces))


def why_a_person(case: CaseRecord) -> str:
    """What is true of a finding that needs a person, as sentences, for the Details: Azure Advisor's own recommendation that no AI looked at, or each of these that applies to this one: a check held it
    back, what the second AI said (it agreed with a caution, it did not agree, it was not sure, it was not asked), the first AI was not sure enough, past requests like this were rarely approved.
    The second AI's objections are kept whatever it said (cases/decide.py), so its verdict decides, and a case that kept none says only that it raised an objection. Empty when the record says none."""
    if _by_advisor(case):
        return "Azure Advisor recommends it, and no review looked at it."
    if _by_pattern(case):
        return PATTERN_FOUND
    first = _figure(case.confidence)
    doubted = any(isinstance(o, str) and o.strip() and not _code_note(o) for o in case.objections)
    verdict = _verdict(case)
    second = ("A second review agreed, with a caution." if verdict == "agree" and doubted else "A second review did not agree." if verdict == "disagree" else
              "A second review was not sure." if verdict == "unsure" else "Only one review looked at it." if verdict == "none" else "A second review raised an objection." if doubted and not verdict else "")
    reasons = (("A check held it back.", any(isinstance(g, str) for g in case.guards)), (second, bool(second)),
               ("The first review was not sure enough.", first is not None and first < SURE_ENOUGH), ("Past requests like this were rarely approved.", _held_by_history(case)))
    return " ".join(text for text, applies in reasons if applies)


def reasoning_of(case: CaseRecord | None) -> str:
    if case is None or case.status == "error":
        return ""
    return text_of(case.summary, MAX_REASON)


def how_of(case: CaseRecord | None) -> str:
    """What the first AI says that a person would do about the finding, in its own words (the key `how` of the change that it states), cut to one line: text of an AI, shown as such, never trusted."""
    found = case.facts.get(pricing.KEY) if case is not None and isinstance(case.facts, dict) else None
    how = found.get("how") if isinstance(found, dict) else None
    return text_of(how, MAX_REASON) if isinstance(how, str) and case is not None and case.status != "error" else ""


def doubt_of(case: CaseRecord | None) -> str:
    """The second AI's strongest objection, in its own words: the first of its own, never a note that code wrote. Empty when it raised none: the words about how sure it is say what the second AI did."""
    if case is None or case.status == "error" or _by_advisor(case) or _by_pattern(case):
        return ""
    own = [o for o in case.objections if isinstance(o, str) and o.strip() and not _code_note(o)]
    return text_of(own[0], MAX_REASON) if own else ""


# -- a case that stands for many resources ------------------------------------------------------------------------------------------------------------

def _plural(noun: str) -> str:
    """The plural of the noun of a kind of resource ("private endpoint", "public IP address", "Redis cache")."""
    if noun.endswith(("s", "x", "z", "ch", "sh")):
        return noun + "es"
    if len(noun) > 1 and noun.endswith("y") and noun[-2] not in "aeiou":
        return noun[:-1] + "ies"
    return noun + "s"


def group_of(case: CaseRecord | None) -> Group | None:
    """The group that a case stands for, as the facts of the case keep it (cases/investigate.py), or None for a case that stands for one resource or whose digest is not as it should be. Every
    value is checked again here: a digest that is not as it should be shows less and never something else."""
    facts = case.facts if case is not None and isinstance(case.facts, dict) else {}
    found = facts.get(GROUP_FACT)
    if not isinstance(found, dict):
        return None
    count, groups, kind, names = found.get("count"), found.get("groups"), found.get("type"), found.get("names")
    if isinstance(count, bool) or not isinstance(count, int) or not 2 <= count <= MAX_GROUP:
        return None
    cost = _figure(found.get("costUsd30d"))
    named = tuple(name for name in (text_of(item, MAX_EXAMPLE) for item in (names if isinstance(names, list) else [])[:MAX_GROUP_NAMES] if isinstance(item, str)) if name)
    capped = found.get("capped")
    return Group(count, cost if cost is not None and cost >= 0 else None, text_of(kind, 80) if isinstance(kind, str) and kind else "other",
                 groups if isinstance(groups, int) and not isinstance(groups, bool) and 1 <= groups <= count else 0, named,
                 capped if isinstance(capped, int) and not isinstance(capped, bool) and 0 < capped <= MAX_GROUP else 0)


def _things(group: Group, place: str) -> str:
    """"60 private endpoints in 14 groups": how many, of what kind, and, when it is known, in how many places (`place` is the word for one: group, resource group)."""
    where = f" in {number_text(group.groups)} {place}{'' if group.groups == 1 else 's'}" if group.groups else ""
    return f"{number_text(group.count)} {_plural(kind_words(group.kind)[1])}{where}"


def things(count: int, rtype: str, groups: int = 0, place: str = "resource group") -> str:
    """Resources of one kind and the places that they are in, for a page that shows findings of one kind as one row: "4 storage accounts in 3 resource groups"."""
    return _things(Group(count, None, rtype, groups, ()), place)


def group_things(group: Group) -> str:
    """The kind of the resources that a case stands for, as a plural noun of a sentence: "private endpoints", "resources" when they differ."""
    return _plural(kind_words(group.kind)[1])


def verb_tail(verb: str) -> str:
    """What a title of a change for many resources adds after what it covers: a schedule says when the resources are turned off, and no other verb adds anything."""
    return f" {TURN_OFF_WHEN[True]}" if verb == CHANGE_VERBS["schedule"] else ""


def group_headline(group: Group, name: str, verb: str = LOOK) -> str:
    """The headline of a case that stands for many resources: "Look at 60 private endpoints in 14 groups, starting with pe-1". The first is the one that the case belongs to."""
    first = text_of(name, MAX_NAME)
    return f"{verb} {_things(group, 'group')}{verb_tail(verb)}" + (f", starting with {first}" if first else "")


def _group_facts(group: Group, case: CaseRecord) -> list[Fact]:
    """The rows of a case that stands for many resources: how many there are (and how many more the limit of one run left out), what they cost together, and the names of the first few. They take
    the place of the cost row of one resource."""
    covers = _things(group, "resource group") + (f", and {number_text(group.capped)} more that the limit of one run left out" if group.capped else "")
    rows = [Fact("Covers", covers, RESOURCE_GRAPH)]
    cost = group.cost if group.cost is not None else _figure(case.cost_usd_30d)
    state = cost_state_of(case, group)
    if cost is not None and state == cost_words.NONE:
        rows.append(Fact("Together they cost", "Azure has not reported a cost for them yet", "Azure cost lines"))
    elif cost is not None:
        rows.append(Fact("Together they cost", f"{usd_text(cost)} in the last 30 days", "Azure cost lines"))
    examples = [name for name in [text_of(case.resource_name, MAX_EXAMPLE), *group.names][:MAX_EXAMPLES] if name]
    if examples:
        left = group.count - len(examples)
        rows.append(Fact("Examples", ", ".join(examples) + (f" and {number_text(left)} more" if left > 0 else ""), RESOURCE_GRAPH))
    return rows


def _whole(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


# -- what Azure Advisor says ---------------------------------------------------------------------------------------------------------------------

ADVISOR_KEY = "advisor"  # the key of the digest in the facts of a case (cases/advisor.py)
ADVISOR_ROWS = 12
ADVISOR_COLUMNS = ["What", "Where", "For how long", "Saves a year", "Looked back", "Applies to"]
TERM = re.compile(r"^P([0-9]{1,2})([YM])$")
# What a figure rests on, as the sentence that goes under it on every page, letter and card (Saving.basis). A saving of an Expected level follows from the bill alone; a Scenario says what it assumes.
BILL_BASIS = "Based on your bill for the last 30 days."
NOT_WORKED_OUT = "No saving has been worked out."
ADVISOR_OWN = "Azure Advisor's own estimate"  # how every sentence of what an Advisor figure rests on begins: it is also how a figure is known for Advisor's (from_advisor)
ADVISOR_BASIS = f"{ADVISOR_OWN}. The bill of this resource does not back it."
ADVISOR_BASIS_MANY = f"{ADVISOR_OWN} for the smallest of its options. They are alternatives; only one is bought."
ADVISOR_BASIS_OVERLAP = f"{ADVISOR_OWN} for the largest of its recommendations about one resource. They overlap, so only the largest counts."
ADVISOR_ALT = ("Azure Advisor lists another purchase for this subscription that would save more ({alt}). Only one is bought, so only the larger saving counts, "
               "and this request adds nothing.")
ADVISOR_SURE = "This is Azure Advisor's own estimate. No review looked at it."
PATTERN_FOUND = "A pattern that is in use found it. No AI looked at it in this run."
PATTERN_SURE = "A pattern that is in use found it, and what Azure showed meets every one of its conditions. No AI looked at it in this run."
ADVISOR_FIRST = ("Clean up first: delete what is idle and resize what is too big, then commit. A commitment locks in what runs today, "
                 "and a discount lowers the rate but does not remove waste.")
ADVISOR_FIRST_RISK = "It is not checked whether what these cover is the right size or will keep running."
ADVISOR_BUY = "Then buy the one that fits, in the Azure portal under Reservations or Savings plans."
ADVISOR_BUY_RISK = "A commitment is hard to undo. A refund counts against a yearly cap, and an exchange is limited."
ADVISOR_RISK = "A commitment of one or three years locks in what runs today, and a refund or an exchange is limited."
ADVISOR_SHORT = "Remove what is idle and resize what is too big first, then commit."


@dataclass(frozen=True)
class Advisor:
    """What Azure Advisor says in a case, in the words of code: the sentence that adds its figures up, the same in a short line for a row of evidence, up to ADVISOR_ROWS rows (each a tuple of the
    cells of `columns`, which are those of ADVISOR_COLUMNS that Advisor filled), the line that counts the rest with its sum, and what was counted and not added up."""

    sentence: str
    line: str
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    more: str
    note: str


def advisor_digest(case: CaseRecord | None) -> dict | None:
    """What Advisor says in a case, from its facts (cases/advisor.py), checked again: a digest that is not as it should be shows nothing."""
    found = case.facts.get(ADVISOR_KEY) if case is not None and isinstance(case.facts, dict) else None
    count, usd, rows = (found.get("n"), _figure(found.get("usd")), found.get("rows")) if isinstance(found, dict) else (None, None, None)
    ok = isinstance(count, int) and not isinstance(count, bool) and 1 <= count <= MAX_GROUP and usd is not None and usd >= 0 and isinstance(rows, list) and bool(rows)
    return found if ok else None  # type: ignore[return-value]


def advisor_saving(case: CaseRecord | None) -> float | None:
    """What Advisor's own figures add up to in US dollars a month (a year divided by twelve), or None when none of them has a figure in dollars."""
    found = advisor_digest(case)
    usd = _figure(found.get("usd")) if found is not None else None
    return round(usd / 12, 2) if usd else None


def advisor_says(found: dict | None) -> bool:
    """Whether what Advisor says holds anything to look at: a figure in dollars, a product or a term. A recommendation with none of them, and no words, says nothing."""
    return found is not None and (any((_figure(found.get(name)) or 0) > 0 for name in ("usd", "low", "high"))
                                  or any(isinstance(row, list) and len(row) == 8 and (row[0] or row[3]) for row in found["rows"]))


def _by_advisor(case: CaseRecord | None) -> bool:
    """A case that Advisor's recommendations made, by code: no AI looked at it."""
    return case is not None and case.detector == "advisor-cost" and not case.models and advisor_digest(case) is not None


def _by_pattern(case: CaseRecord | None) -> bool:
    """A case that a pattern that is in use made, by code (cases/patternrun.py): no AI looked at it in this run."""
    return case is not None and case.detector == "investigation" and isinstance(case.learned, dict) and case.learned.get("found") == "pattern"


def _commitment(case: CaseRecord | None) -> bool:
    """Whether a case is about a commitment (a reservation or a savings plan): one of its rows has a term."""
    found = advisor_digest(case)
    return found is not None and any(isinstance(row, list) and len(row) == 8 and row[3] for row in found["rows"])


def from_advisor(basis: str) -> bool:
    """Whether what a figure rests on is Azure Advisor's own estimate (the sentences above): the figure is Advisor's and not Meternaut's, and the sentence that opens its money says so."""
    return basis.startswith(ADVISOR_OWN)


def _advisor_basis(case: CaseRecord | None) -> str:
    found = advisor_digest(case)
    return (ADVISOR_BASIS_MANY if _commitment(case) else ADVISOR_BASIS_OVERLAP) if found is not None and found["n"] > 1 else ADVISOR_BASIS


def _advisor_missing(case: CaseRecord | None) -> str:
    """Why a case that holds Advisor's recommendations has no figure counted: Advisor offers another purchase that saves more, and only the larger is counted."""
    found = advisor_digest(case)
    return ADVISOR_ALT.format(alt=text_of(found.get("alt"), 40)) if found is not None and found.get("alt") else ""


def _term_text(term: object) -> str:
    ended = TERM.match(str(term))
    return f"{int(ended.group(1))} {'year' if ended.group(2) == 'Y' else 'month'}{'' if int(ended.group(1)) == 1 else 's'}" if ended else ""


def _advisor_row(row: object) -> tuple[str, ...] | None:
    """One recommendation as the cells of a row: what (its size or product and quantity), where, for how long, what it saves a year, how far back Advisor looked, and what it applies to."""
    if not isinstance(row, list) or len(row) != 8:
        return None
    sku, qty, region, term, annual, currency, lookback, scope = row
    figure = _figure(annual)
    money = "No figure" if figure is None else (usd_text(figure) if currency == "USD" else f"{number_text(figure)} {text_of(currency, 3) or 'in no currency'}, not added")
    scope_text = {"single": "one subscription", "shared": "all subscriptions"}.get(str(scope).lower(), text_of(scope, 40))
    what = text_of(sku, 64) + (f" × {qty}" if isinstance(qty, int) and not isinstance(qty, bool) and qty > 0 else "")
    back = days_text(lookback) if isinstance(lookback, int) and not isinstance(lookback, bool) else ""
    return (what, text_of(region, 40), _term_text(term), money, back, scope_text)


def advisor_of(case: CaseRecord | None) -> Advisor | None:
    """What Advisor says in a case. The variants of one purchase (they differ by term and look-back) are alternatives, so the case counts the smallest and says the range; recommendations about one
    resource overlap, so it counts the largest; a commitment that Advisor offers in another way that saves more is counted instead (`alt`), and this case counts nothing. A case that Advisor made is
    "Azure Advisor lists", and one that an older check or the investigation made is "Azure Advisor also says so": it keeps its own figure, and this one is not added to it."""
    found = advisor_digest(case)
    if found is None or case is None:
        return None
    rows = tuple(row for row in (_advisor_row(item) for item in found["rows"][:ADVISOR_ROWS]) if row)
    cells = list(zip(*rows)) or [()] * len(ADVISOR_COLUMNS)
    shown = [n for n in range(len(ADVISOR_COLUMNS)) if any(cells[n]) and (n == 3 or len(rows) == 1 or len(set(cells[n])) > 1)]  # what is the same in every row is said once, in the sentence
    same = ", ".join(cells[n][0] for n in range(len(ADVISOR_COLUMNS)) if cells[n] and cells[n][0] and n not in shown)
    columns, rows = tuple(ADVISOR_COLUMNS[n] for n in shown), tuple(tuple(row[n] for n in shown) for row in rows)
    count, usd, low, high = found["n"], _figure(found["usd"]) or 0.0, _figure(found.get("low")) or 0.0, _figure(found.get("high")) or 0.0
    alt, left, commit = text_of(found.get("alt"), 40), _whole(found.get("more")), _commitment(case)
    top = _term_text(found["rows"][-1][3]) if not left and isinstance(found["rows"][-1], list) and len(found["rows"][-1]) == 8 else ""
    many = f"{number_text(count)} {'option' if commit else 'recommendation'}{'' if count == 1 else 's'}"
    rates = ", based on your own rates and usage" if commit else ""  # Learn: reservations and savings plans are priced on actual rates and usage; it says nothing of rates for the others that Advisor lists
    differ = [word for n, word in ((0, "quantity"), (2, "term"), (4, "how far back Advisor looked")) if n in shown] or ["term", "how far back Advisor looked"]
    what = (f"{many} of one purchase{f' ({same})' if same else ''} that differ by {', '.join(differ[:-1])}{' and ' if len(differ) > 1 else ''}{differ[-1]}"
            if commit and count > 1 else many)
    if alt:
        money = ADVISOR_ALT.format(alt=alt)
    elif usd <= 0:
        money = "None of them has a figure in dollars."
    elif count == 1:
        money = f"Its figure is {usd_text(usd)} a year ({usd_text(usd / 12)} a month){rates}."
    elif commit:
        money = (f"You buy only one of them, so they are alternatives. The smallest is counted, which is {usd_text(usd)} a year ({usd_text(usd / 12)} a month){rates}. "
                 f"The largest is {usd_text(high)} a year{f' with a term of {top}' if top else ''}.")
    else:
        money = f"They overlap, so the largest is counted, which is {usd_text(usd)} a year ({usd_text(usd / 12)} a month){rates}."
    skipped = _whole(found.get("skipped"))
    kinds = [text_of(item, 3) for item in found.get("currencies", []) if isinstance(item, str)] if isinstance(found.get("currencies"), list) else []
    note = (f"Advisor gave no figure in dollars for {number_text(skipped)} of the {number_text(count)}{' (' + ', '.join(kinds) + ')' if kinds else ''}. "
            f"Other money is not changed into dollars, so {'that one is' if skipped == 1 else 'those are'} not added up.") if skipped else ""
    line = (f"{many}, none counted, because another purchase saves more" if alt else many if usd <= 0 else f"{many}, {usd_text(usd)} a year" + (f", counting the {'smallest' if commit else 'largest'}" if count > 1 else ""))
    who = "Azure Advisor lists" if case.detector == "advisor-cost" else "Azure Advisor also says so, with"
    return Advisor(f"{who} {what}. {money}", line, columns, rows, f"and {number_text(left)} more options" if left else "", note)


def advisor_options(case: CaseRecord | None) -> tuple[Option, ...]:
    """What a person could do about a commitment that Advisor recommends, in the order of work that the proposal on reservations gives, and what each puts at risk. The words are code's."""
    return (Option(ADVISOR_FIRST, ADVISOR_FIRST_RISK), Option(ADVISOR_BUY, ADVISOR_BUY_RISK)) if _commitment(case) else ()


def _also(case: CaseRecord) -> str:
    """What the check of Meternaut that found the same resource read (the case is Advisor's, and its lead was left to it): its one fact, in the words of DETECTOR_STATE."""
    found = advisor_digest(case) or {}
    return next((DETECTOR_STATE[name][1] for name in found.get("also") or () if isinstance(name, str) and name in DETECTOR_STATE), "")


# -- what the cost says -------------------------------------------------------------------------------------------------------------------------

def cost_state_of(case: CaseRecord | None, together: Group | None = None) -> str:
    """How the 30-day cost of a case was read (cases/costs.py): lines, none, failed, currency, or "" when it was not read. A number above nothing is always lines. A record that holds no state
    (one from before the state existed) is read from its number: 0.0 is none for a resource, which is what it always meant, and unread for a subscription or a resource group, because an
    earlier version looked those up by their own id, which no cost line has, and so said 0.0 for a cost that Cost Management shows."""
    if case is None:
        return ""
    cost = together.cost if together is not None and together.cost is not None else _figure(case.cost_usd_30d)
    stored = case.cost_state if case.cost_state in cost_words.STATES else ""
    if cost is not None and cost > 0:
        return cost_words.LINES
    if stored in (cost_words.FAILED, cost_words.CURRENCY):
        return stored  # a read that failed, or that is not in dollars, is never a figure of nothing, whatever the number beside it says
    if cost is None:
        return cost_words.NONE if stored == cost_words.NONE else ""  # none without a number: the subscription has no cost line at all
    if stored in (cost_words.NONE, cost_words.LINES):
        return stored
    return "" if cost_words.is_container(case.resource_id) else cost_words.NONE


def scope_of_case(case: CaseRecord | None) -> str:
    """What a finding is about, as far as its cost goes: the subscription, a resource group, or a resource (anything else, and a case that is not known)."""
    kind = cost_words.scope_of(case.resource_id).kind if case is not None else ""
    return kind if kind in ("subscription", "group") else "resource"


def made_of_text(case: CaseRecord | None) -> str:
    """What the cost of a finding about a whole subscription or resource group is made of, as one sentence with its largest services ("It is made of Virtual Network $88.10, Microsoft Defender for
    Cloud $41.25, Azure Cognitive Search $19.60 and 5 more services $63.45."); empty for every other finding, and when the services were not kept."""
    if case is None or scope_of_case(case) == "resource":
        return ""
    parts = cost_words.valid_parts(case.cost_by_service)
    if not parts:
        return ""
    items = [f"{text_of(name, cost_words.MAX_SERVICE)} {usd_text(amount)}" for name, amount in parts["services"]]
    if parts["more"] > 0 and parts["moreUsd"] > 0:
        items.append(f"{number_text(parts['more'])} more service{'' if parts['more'] == 1 else 's'} {usd_text(parts['moreUsd'])}")
    return "It is made of " + (items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]) + "."


def estimate_for(case: CaseRecord | None, state: str, together: Group | None = None) -> estimates.Estimate | None:
    """The estimate at list price of what a managed disk costs, only for a finding about one disk that Azure has no cost line for. Never a cost, and never counted as one: it is not in
    `Brief.cost`, and a finding that has cost lines has none."""
    if case is None or together is not None or state != cost_words.NONE or (case.resource_type or "").lower() != "microsoft.compute/disks":
        return None
    return estimates.estimate_of(case.estimate)


def cost_link(subscription: str, resource_id: str, subscription_name: str, scope: str, together: Group | None) -> tuple[str, str]:
    """The address of Cost analysis in the Azure portal for the scope that the cost of a finding is the cost of, and that scope in words: the subscription for a finding about one (or about a
    resource that has no group), the resource group for a finding about one or about a resource in one. A finding about many resources in more than one group has none: what they cost is in
    no one place. The address is made from the id of the subscription and the resource group that the id of the resource names (a name that cannot be one makes no link), never from the
    words that a page shows."""
    if together is not None and together.groups != 1:
        return "", ""
    name = cost_words.scope_of(resource_id).group
    if scope != "subscription" and name:
        url = cost_words.analysis_url(subscription, name)
        return (url, f"resource group {text_of(name, 90)}") if url else ("", "")
    url = cost_words.analysis_url(subscription)
    return (url, f"subscription {text_of(subscription_name, 80) or text_of(subscription, 40)[:8]}") if url else ("", "")


def _saving(case: CaseRecord | None, plan: PlanRecord | None, action: ActionRecord | None, state: str) -> Saving:
    figure = _figure(plan.saving_usd_month if plan is not None else (case.saving_usd_month if case is not None else None))
    if case is not None and (plan is None or plan.family == ADVISE) and case.detector == "investigation" and case.recommendation == "delete" and proposal_of(case) != "delete":
        figure = None  # a finding of the investigation that is only a look has no saving: a record from before this rule kept the cost as one. An older check states its own figure, which is its cost
    fam = shown(plan.family) if plan is not None else None
    priced = _priced(case) if fam is None else None  # what code computed from the bill lines that the finding names: the figure of the case as it stands now, the same as the rows of its evidence
    scenario = advisor_saving(case)  # what Azure Advisor's own figures add up to, for a case that holds what Advisor says
    own = _figure(case.saving_usd_month) if case is not None else None
    # A case that holds what Advisor says and no figure of its own is worth what Advisor says now: the figure of a request is the one that code took when it was made, and a later Watch may have
    # found Advisor's figures moved. That one stays in the plan as the record of what was asked. So is a case that holds the change that a finding states: it is worth what its own record says now (its
    # price, or why it has none), and never the figure that its plan was made with, which would be shown as if Advisor had given it.
    stated = fam is None and case is not None and pricing.stated(case.facts)
    current = fam is None and (stated or (advisor_digest(case) is not None and (own is None or own <= 0)))
    if priced is not None:
        figure = priced.low
    elif stated:
        figure = own
    elif current or (plan is None and (figure is None or figure <= 0)):
        figure = scenario
    waiting = None if current or priced is not None else (_figure(plan.waiting_costs_usd_day) if plan is not None else None)
    check = action.verification if action is not None and isinstance(action.verification, dict) else {}
    before, after = _figure(check.get("costBeforeUsd30d")), _figure(check.get("costAfterUsd"))
    if action is not None and action.no_change:
        return Saving(None, "", "", None, NOTHING_CHANGED_SAVING, True)
    # Cost lines that show no cost confirm only a change that ends the cost (a delete, a stop). A resize or a change of tier leaves the resource billing, so its confirmation is a lower
    # figure, in the branch below, and never "no cost".
    ends = fam is None or fam.cost_ends
    if action is not None and action.state == "verified" and ends and before is not None and after == 0 and before > 0:
        return Saving(round(before, 2), "Verified", NO_COST_AFTER, None, "")
    saved = _figure(check.get("savedUsdMonth"))
    if action is not None and action.state == "verified" and saved is not None and saved > 0:
        return Saving(round(saved, 2), "Verified", "The bill for the whole days since the change is lower than for the 30 days before it.", None, "")
    if figure is None or figure <= 0:
        cost = _figure(case.cost_usd_30d) if case is not None else None
        group = group_of(case)
        read = cost_state_of(case, group)
        costly = read == cost_words.LINES and cost is not None and cost > 0
        why = NOT_WORKED_OUT if costly else cost_words.state_words(read, group is not None)
        specific = False
        said = pricing.missing(case.facts if case is not None else None) or _advisor_missing(case)
        if fam is not None and fam.no_figure:
            why, specific = fam.no_figure, True
        elif said:
            why, specific = said, True
        return Saving(None, "", "", None, why, specific)
    if waiting is None:
        waiting = round(figure / 30, 2)
    if fam is not None and fam.saving_basis:
        return Saving(round(figure, 2), fam.saving_level, fam.saving_basis, waiting, "")
    if priced is not None:
        return Saving(round(figure, 2), priced.level, priced.basis, waiting, "")
    held = _priced(case) if fam is not None else None
    if held is not None and abs(held.low - figure) <= 0.005:  # the plan of a change was made with the figure that the price of the finding still gives: the sentences say what it rests on, as for the request that asked
        return Saving(round(figure, 2), held.level, held.basis, waiting, "")
    if fam is None and scenario is not None and abs(figure - scenario) < 0.005:
        return Saving(round(figure, 2), "Scenario", _advisor_basis(case), waiting, "")
    advisor = advisor_estimate(case)
    if advisor:
        return Saving(round(figure, 2), "Scenario", ADVISOR_BASIS, waiting, "")
    return Saving(round(figure, 2), "Expected", BILL_BASIS, waiting, "")


def _word(value: object) -> str:
    return text_of(str(value).replace("_", " "), 40)


def _size_gb(value: object) -> str:
    text = text_of(value, 24)
    match = re.fullmatch(r"(up to|over) (\d{1,5})", text)
    return f"{match.group(1)} {int(match.group(2)):,} GB" if match else ""


def _typed_facts(case: CaseRecord) -> list[Fact]:
    """The typed facts of a case that say what the resource is like, in the order of what helps a decision: why it is a lead, its age, its size and kind."""
    facts = case.facts if isinstance(case.facts, dict) else {}
    graph = "Azure Advisor" if case.detector == "advisor-cost" else RESOURCE_GRAPH
    rows: list[Fact] = []
    state = DETECTOR_STATE.get(case.detector)
    if state:
        rows.append(Fact(state[0], state[1], graph))
    if case.detector == "investigation" and facts.get("basis") in BASIS_WORDS:
        rows.append(Fact("What the investigation found", BASIS_WORDS[facts["basis"]], "Investigation"))
    age = facts.get("ageDays")
    if isinstance(age, int) and not isinstance(age, bool) and age >= 0:
        rows.append(Fact("Age", "Made today" if age == 0 else days_text(age), graph))
    size = _size_gb(facts.get("sizeGb"))
    if size:
        rows.append(Fact("Size", size, graph))
    sku = facts.get("sku")
    if isinstance(sku, str) and sku and sku != "other":
        rows.append(Fact("Type", DISK_TYPES.get(sku, _word(sku).capitalize()), graph))
    tier = facts.get("tier")
    if isinstance(tier, str) and tier and tier != "other":
        rows.append(Fact("Tier", _word(tier).capitalize(), graph))
    workers = facts.get("workers")
    if isinstance(workers, int) and not isinstance(workers, bool):
        rows.append(Fact("Workers", number_text(workers), graph))
    family, vcpu = facts.get("sizeFamily"), facts.get("vcpu")
    if isinstance(vcpu, int) and not isinstance(vcpu, bool):
        rows.append(Fact("Size", f"{vcpu} vCPUs" + (f", {_word(family)} series" if isinstance(family, str) and family not in ("", "other") else ""), graph))
    allocation = facts.get("allocation")
    if isinstance(allocation, str) and allocation != "other":
        rows.append(Fact("Address", _word(allocation).capitalize(), graph))
    for key, label in (("backendPools", "Backend pools"), ("loadBalancingRules", "Rules"), ("frontends", "Frontends")):
        value = facts.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            rows.append(Fact(label, number_text(value), graph))
    target = facts.get("targetService")
    if isinstance(target, str) and target != "other":
        rows.append(Fact("Target service", _word(target), graph))
    impact = facts.get("impact")
    if isinstance(impact, str) and impact != "other":
        rows.append(Fact("Impact", _word(impact).capitalize(), graph))
    return rows


def _metric_facts(case: CaseRecord) -> list[Fact]:
    """What the tools measured and code re-checked, with unit and period: at most two, the ones with nothing recorded first (they are the idle evidence)."""
    facts = case.facts if isinstance(case.facts, dict) else {}
    units = facts.get("metricUnits") if isinstance(facts.get("metricUnits"), dict) else {}
    spans = facts.get("metricDays") if isinstance(facts.get("metricDays"), dict) else {}
    seen = facts.get("metricDaysWithData") if isinstance(facts.get("metricDaysWithData"), dict) else {}
    sources = facts.get("metricSources") if isinstance(facts.get("metricSources"), dict) else {}
    found = [(name, total) for name, total in _metrics(case).items() if isinstance(name, str) and _figure(total) is not None]
    rows: list[Fact] = []
    for name, total in sorted(found, key=lambda item: (item[1] != 0, item[0]))[:2]:
        days = spans.get(name)
        unit = units.get(name)
        value = measured_value(total, text_of(unit, 24) if unit else "", days, seen.get(name))  # the one wording of a measurement: the sentence of a change that Meternaut makes says it the same way
        where = SOURCE_LABELS.get(sources[name].get("source"), MONITOR) if isinstance(sources.get(name), dict) else MONITOR  # a signal says where it was read from, never "Azure Monitor" for a bill
        rows.append(Fact(text_of(name, 60), value, f"{where}, {days_text(days)}" if days_text(days) else where))
    return rows


def _date(value: object, now: dt.datetime | None = None) -> str:
    text = text_of(value, 40)
    return day_text(text, now) or text


def facts_of(case: CaseRecord | None, now: dt.datetime | None = None) -> tuple[Fact, ...]:
    """At most five rows of evidence, chosen by code from the cost lines, the typed facts, the checks and the owner record, the most decision-relevant first: what Advisor says to look at (for
    an Advisor recommendation), the cost (for a case that stands for many resources: how many they are, what they cost together and the first few), a check that held the resource back,
    what was measured, why it is a lead and its age, its last change, the checks that found nothing, and then what it is like."""
    if case is None:
        return ()
    head: list[Fact] = []
    group = group_of(case)
    priced = _priced(case)
    rows = ([Fact(_charges(priced), f"{number_text(priced.lines)} charge{'' if priced.lines == 1 else 's'}, {usd_text(priced.bill)} {priced.per}", "Azure cost lines")]
            if priced is not None else [])
    cost = _figure(case.cost_usd_30d)
    state = cost_state_of(case, group)
    words = advice_of(case)
    if words is not None:
        head.append(Fact("What to look at", words[1], "Azure Advisor"))  # Advisor's own words say what to look at, before any figure
    said = advisor_of(case)
    if said is not None and case is not None:
        head.append(Fact("Advisor's list" if case.detector == "advisor-cost" else "Azure Advisor also says so", said.line, "Azure Advisor"))
        if case.detector == "advisor-cost" and _also(case):
            head.append(Fact("Also found by a built-in check", _also(case), RESOURCE_GRAPH))
    if group is not None:
        covered = _group_facts(group, case)
        head += covered[:2] + rows + covered[2:]  # the cost of the case is what all of them cost: the row of the group says it; the bill lines that it would shrink come before the examples
    elif state == cost_words.NONE:
        head.append(Fact("Cost, last 30 days", "Azure has not reported a cost for this yet", "Azure cost lines"))
    elif cost is not None and state == cost_words.LINES:
        head.append(Fact("Cost, last 30 days", usd_text(cost), "Azure cost lines"))
    elif state in (cost_words.FAILED, cost_words.CURRENCY):
        head.append(Fact("Cost, last 30 days", "Could not be read just now" if state == cost_words.FAILED else "Not in US dollars", "Azure cost lines"))
    guards = [g for g in case.guards if isinstance(g, str)]
    if guards:
        head.append(Fact("Held back by", " ".join(GUARD_WORDS.get(g, text_of(g, 40)) for g in guards[:2]), CHECKED))
    head += rows if group is None else []
    head += _metric_facts(case) or ([Fact("Use, last 30 days", NOT_MEASURED, CHECKED)] if group is None and _idle(case) and _impact_digest(case.facts) is None else [])  # a check of what depends on it that ran says what was looked at (the block "Impact"): "the AI cited no measurement" beside a verdict that it is in use would contradict it
    typed = _typed_facts(case)
    tail: list[Fact] = []
    owner = case.owner if isinstance(case.owner, dict) else {}
    changed, changed_by = _date(owner.get("changedAt"), now), _written_by(owner, who_text(owner.get("changedBy"), 60))
    if changed:
        tail.append(Fact("Last change", changed + (f", by {changed_by}" if changed_by else ""), "Azure Activity Log"))
    if not guards and case.status != "error":
        tail.append(Fact("Locks and keep tags", "None found", CHECKED))
    return tuple((head + typed[:2] + tail + typed[2:])[:MAX_FACTS])


def shown_facts(facts: Sequence[Fact], most: int = 3) -> tuple[Fact, ...]:
    """The facts that a card and a letter have room for: the check that held the finding back first (it is part of why it is held), then the ones that say why the finding is a lead (what the
    investigation found, what a check of Meternaut read, what a tool measured, what Azure Advisor says), then the others in their order."""
    why = {"What the investigation found", "What to look at", *(state[0] for state in DETECTOR_STATE.values())}
    return tuple(sorted(facts, key=lambda fact: (fact.label != "Held back by", not (fact.label in why or fact.source.startswith(MONITOR)))))[:most]


OWNER_ROLES = {"owner": "owner", "contact": "contact", "team": "team", "manager": "manager", "createdby": "creator"}  # the tags that name an owner (cases/ownership.py), as the one who it names


def _did(past: str, by: str, day: str, last: bool = False) -> str:
    """One sentence of who made or changed the resource and when: "Created on 1 March.", "Last changed by carol@example.com on 1 October.", "Last changed by an application on 11 November.", and for a
    policy that the Activity Log names (policy_phrase) 'Last changed by Azure Policy "x" on 2 December.'."""
    verb = "Created" if past == "created" else "Last changed" if last else "Changed"
    return f"{verb}{f' by {by}' if by else ''}{f' on {day}' if day else ''}."


def _written_by(owner: dict, who: str) -> str:
    """Who last changed a resource, as a person reads it: "an application" becomes the Azure Policy that the Activity Log names when only a policy rewrites the resource (ownership.writer_of)."""
    writer = owner.get("automatedBy")
    named = who == "an application" and isinstance(writer, dict) and isinstance(writer.get("policy"), dict) and writer.get("direct") == 0
    return policy_phrase(writer).replace("An Azure Policy", "an Azure Policy") if named else who


def owner_of(case: CaseRecord | None, now: dt.datetime | None = None, group: Group | None = None) -> OwnerLine:
    """Whose the resource probably is, as short facts from the tags and the Activity Log. Missing is said, and so is a lookup that was not made. A finding about many resources (`group`) says
    "these 50 resources" where nothing is known: the tags and the log that it keeps are those of the first."""
    owner = case.owner if case is not None and isinstance(case.owner, dict) else {}
    parts: list[str] = []
    tag, named = text_of(owner.get("tagOwner"), 80), text_of(owner.get("tagName"), 30).lower() or "owner"
    if tag:
        parts.append(f"The tag names {tag} as the {OWNER_ROLES[named]}." if named in OWNER_ROLES else f"The tag {named} names {tag}.")
    elif owner.get("lookedUp"):
        parts.append("No owner is named in the tags of the first resource." if group is not None else "No owner is named in its tags.")  # the tags and the log are read for the first resource of a finding about many
    made_by, made_at = who_text(owner.get("createdBy"), 80), _date(owner.get("createdAt"), now)
    if made_by or made_at:
        parts.append(_did("created", made_by, made_at))
    last_by, last_at = _written_by(owner, who_text(owner.get("changedBy"), 80)), _date(owner.get("changedAt"), now)
    if last_by or last_at:
        parts.append(_did("changed", last_by, last_at, True))
    if parts:
        if not owner.get("lookedUp"):
            parts.append(NOT_LOOKED_UP)  # a tag is there, but the Activity Log was not read: the line must not read as if nobody had changed the resource
        return OwnerLine(bool(tag or made_by or made_at or last_by or last_at), " ".join(parts))
    return OwnerLine(False, f"Who owns {f'these {number_text(group.count)} resources' if group is not None else 'this resource'} has not been looked up yet.")


def _where(name: str, group: str, subscription: str, resource_id: str, rtype: str, subscription_name: str = "") -> Where:
    kind = kind_words(rtype, resource_id)
    return Where(text_of(subscription, 40)[:8], text_of(group, 90), kind[0], text_of(name, MAX_NAME), portal_url(resource_id), kind[1], text_of(subscription_name, 80))


def _answers(kind: str, state: str, may_answer: bool, changes_paused: bool, stage: str = "", refused: bool = False) -> tuple[str, ...]:
    """The answers that exist for this person right now: a person who may answer, and a request that is open. The answer that approves is missing while a switch holds it (the
    caller says so in `changes_paused`: for a change the switches `all` and `changes`, for advice the switch `all`), and while a look at the resource shows that the change would be refused
    (`refused`): the answers that are left are the ones that approve nothing. A change that needs two people (`stage`, see cases/twopeople.py)
    offers the first person "confirm" in the place of "approve", the second person "approve", and a person who confirmed it only a decline or "not mine": a question or a "later" would
    take the place of their confirmation."""
    if kind == "info" or state not in ("open", HELD) or not may_answer:
        return ()
    answers = ["decline", "not_mine", "ask", "later"] if state == HELD else ["approve", "decline", "not_mine", "ask", "later"]  # there is nothing to approve for a finding that is held back
    if stage == "mine":
        answers = ["decline", "not_mine"]
    elif stage:
        answers[0:1] = {"first": ["confirm"], "stale": ["confirm"], "second": ["approve"]}.get(stage, [])
    if changes_paused or refused:
        answers = [name for name in answers if name not in ("approve", "confirm")]
    return tuple(answers)


def second_of(plan: PlanRecord, decisions: Sequence[DecisionRecord], viewer: str, now: dt.datetime) -> Second:
    """Where a request that needs two people stands for `viewer` (an object id; empty for a letter, which knows no reader), in plain words."""
    found = standing(plan, decisions, viewer)
    name = text_of(found.by, 80) or "A person"
    when = ago_text(now, found.at)[1] if found.at else ""
    if found.stage == "second" and not viewer:
        return Second(found.stage, f"{TWO_PEOPLE} {name} confirmed the request {when}.", name)
    return Second(found.stage, SECOND_WORDS[found.stage].format(name=name, when=when), name if found.by else "")


def _confirmed_line(plan: PlanRecord, decisions: Sequence[DecisionRecord]) -> tuple[str, ...]:
    """The line that says who confirmed a plan first, for the record of a change that needed two people; nothing for any other."""
    if not needs(plan):
        return ()
    good = [d for d in confirmations(plan, decisions) if counts(plan, d)]
    return (f"Confirmed first by {text_of(good[0].approver_name, 80)}.",) if good else ()


def _decisive(decisions: Sequence[DecisionRecord], *kinds: str) -> DecisionRecord | None:
    chosen = [d for d in decisions if d.decision in kinds]
    return max(chosen, key=lambda d: (d.at, d.approver_oid)) if chosen else None


def not_now_reason(why: str) -> str:
    """The reason that a look at the resource gave (cases/precheck.py), as a sentence of its own: a capital letter and a full stop."""
    text = plain(why, 300).rstrip(". ")
    return f"{text[:1].upper()}{text[1:]}." if text else ""


def check_lines(check: Mapping, said: str = "") -> list[str]:
    """What the check after a change found, in plain lines. A line that `said` (the result that is shown next to it) holds already is left out."""
    lines: list[str] = []
    if check.get("back"):
        lines.append(f"Azure lists the resource again (seen on {day_text(check['back'])}).")
    elif "gone" in check:
        lines.append("Azure no longer lists the resource." if check["gone"] else "Azure still lists the resource.")
    if check.get("now"):
        lines.append(text_of(check["now"], 200))
    if check.get("differences"):
        lines.append(also_changed(text_of(check["differences"], 200)))
    after = _figure(check.get("costAfterUsd"))
    if after is not None and check.get("currency") in (None, "", "USD") and not (after == 0 and NO_COST_AFTER in said):
        lines.append(f"The bill since the change shows {usd_text(after)}.")
    before = _figure(check.get("costBeforeUsd30d"))
    if before is not None:
        lines.append(f"The 30 days before the change cost {usd_text(before)}.")
    if check.get("note"):
        lines.append(text_of(check["note"], 200))
    return [line for line in lines if line.lower().rstrip(". ") not in said.lower()]  # the full stop does not count: "Size x." is said already by "... at size x, and ..."


def _nothing_changed(result: object) -> str:
    """The line of an approval that changed nothing: the action's own sentence of code ("The machine was already stopped ... Nothing to change.") without its last short sentence, or that the
    resource was already as asked when the action says no more. The title of the outcome says already that there was nothing to change."""
    why = text_of(result, 300)
    for ending in ("Nothing to change.", "Nothing to delete."):
        if why.endswith(ending):
            why = why[: -len(ending)].rstrip()
    return why or "The resource was already as asked."


def waiting_cost(monthly: float | None, level: str, days: int, before: float = 0.0, own: int | None = None) -> str:
    """What waiting has cost so far, by code, as a sentence: the figure of a month over thirty days, for the days that the request has waited, in whole dollars and always "about", because it is
    the month shared out over the days. Empty without a measured saving. A request that stands for others (a group) adds what they cost while they waited, `before` (each at its own figure for its
    own days), to what it has cost itself for the `own` days since it was made."""
    if monthly is None or monthly <= 0 or days < 0 or level not in ("Verified", "Expected", "Scenario"):
        return ""
    if not before:
        if days < 1:
            return f"Waiting has cost less than {usd_text(monthly / 30)} so far."
        return f"Waiting {waited_text(days)} at {usd_text(monthly)} a month has cost {_spent(monthly / 30 * days)}."
    lead = f"Waiting {waited_text(days)} has cost {_spent(before + monthly / 30 * (days if own is None else own))}."
    if round(before) < 1:
        return lead
    return f"{lead} ${round(before):,} of that is what the requests that this one replaced cost for the days that each of them waited."


def _spent(amount: float) -> str:
    """Money spent while waiting: whole dollars, always "about". Under fifty cents it is "less than $1", because "about $0" reads as if waiting cost nothing."""
    return f"about ${round(amount):,}" if round(amount) >= 1 else "less than $1"


def and_list(names: Sequence[str], word: str = "and") -> str:
    """Names as a person lists them: "Olga", "Olga and Maya", "Olga, Maya and Tino". With `word` "or" a list of three or more has a comma before the last: "a, b, or c" is clearer when a
    name is itself a phrase that holds a comma or an "and"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])}{',' if word == 'or' and len(names) > 2 else ''} {word} {names[-1]}"


def told_lines(steps: Sequence, before: int = 1000, now: dt.datetime | None = None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Who the steps before step `before` told, and who they did not tell yet, as whole sentences: only a message that was sent tells somebody. A held one says why, a failed one says so. A person
    who was added to the approvers of the request (a record of the kind `added` among `steps`) is told by the first step that has them, as one of the people of the request, not as that step's source."""
    told, pending = [], []
    added = {o.lower() for s in steps if s.kind == "added" for o in s.who}
    first: dict[str, int] = {}
    for step in sorted((s for s in steps if s.kind == "step"), key=lambda s: s.number):
        for oid in step.who:
            first.setdefault(oid.lower(), step.number)
    for step in sorted((s for s in steps if s.kind == "step" and s.number < before), key=lambda s: s.number):
        for how, mine in ((SAID_HOW.get(step.source, ""), lambda o: not (o.lower() in added and first[o.lower()] == step.number)), (ADDED_HOW, lambda o: o.lower() in added and first[o.lower()] == step.number)):
            done = [plain(n, 80) for o, n in zip(step.who, step.names) if o in step.delivered and mine(o)]
            left = [plain(n, 80) for o, n in zip(step.who, step.names) if o not in step.delivered and mine(o)]
            who = f", {how}," if how else ""
            day = day_text(step.last_try or step.at, now)
            if done:
                told.append(f"{and_list(done)}{who} {'was' if len(done) == 1 else 'were'} told{f' on {day}' if day else ''}.")
            if left:
                why = f"The message is held. {_stop(plain(step.detail, 120))}".rstrip() if step.outcome == "held" else "The message could not be delivered." if step.outcome == "failed" else "No message was sent yet."
                pending.append(f"{and_list(left)}{who} {'has' if len(left) == 1 else 'have'} not been told yet. {why}")
    return tuple(told), tuple(pending)


def waiting_of(plan: PlanRecord, saving: Saving, ladder: Sequence, now: dt.datetime) -> Waiting:
    """How long the request has waited since `plan.created_at`, from the records of its ladder (cases/escalation.py): with whom it is now, who was
    told and when, how often it was put off."""
    days, _ = ago_text(now, started(plan))
    own, _ = ago_text(now, plan.created_at)
    steps = sorted((r for r in ladder if r.kind == "step"), key=lambda r: r.number)
    told, pending = told_lines(ladder, now=now)
    return Waiting(days or 0, day_text(started(plan), now) or plain(started(plan)[:10], 12), WITH_WHOM.get(steps[-1].source, WITH_WHOM["same"]) if steps else WITH_WHOM["same"], told[-4:],
                   sum(1 for r in ladder if r.kind == "snooze"), waiting_cost(saving.monthly, saving.level, days or 0, plan.waited_usd, own or 0), pending[-4:])


def _seen_line(plan: PlanRecord) -> tuple[str, ...]:
    """What the bill showed when a request was closed because the cost went down, from the numbers that the plan kept (cases/verify.py): what its cheapest week before the request cost a month, what
    the dearer of the last two weeks cost a month, and the saving that the request stated. It is a figure of the case, on the page of the request only, and nothing is added up. Nothing when a number is missing."""
    kept = plan.preconditions if isinstance(plan.preconditions, dict) else {}
    before, after, stated = _figure(kept.get(COST_AT_ASK)), _figure(kept.get(COST_SEEN)), _figure(plan.saving_usd_month)
    if before is None or after is None:
        return ()
    return (f"Before the request, its cheapest week cost {usd_text(before)} a month. In each of the last two weeks of the bill, it cost at most {usd_text(after)} a month. "
            "The newest two days are left out, because the bill is late." + (f" The request stated a saving of {usd_text(stated)} a month." if stated else ""),)


def because_text(reason: object) -> str:
    """Why a person declined, as the end of a sentence: " because it is still needed", " for another reason", or nothing when no reason was given."""
    word = REASON_WORDS.get(reason, "") if isinstance(reason, str) else ""
    return "" if not word else " for another reason" if reason == "other" else f" because {word}"


def _outcome(plan: PlanRecord | None, state: str, action: ActionRecord | None, decisions: Sequence[DecisionRecord], case: CaseRecord | None = None, saying: str = "") -> Outcome:
    none = Outcome("", "", (), "", "", "")
    if plan is None or state in ("open", HELD):
        return none
    advice = plan.family == ADVISE
    if state == "expired":
        why = taken_back(plan, case)
        if why:  # Meternaut took it back itself, and says why: nobody was too late
            title = {"released": "No longer held back", "left-alone": "Left alone", "gone": "Taken back: the resource is gone", "verified": "Closed because the cost went down"}.get(why, "Taken back")
            verified = why == "verified"  # somebody changed something in Azure then: Meternaut did not, and the page says that and not that nothing was changed
            return Outcome("expired", title, (taken_back_words(plan, why), *(_seen_line(plan) if verified else ())),
                           title if why in ("released", "left-alone", "gone", "verified") else "Taken back", "", plan.expires_at)
        return Outcome("expired", "Taken back", (TIMER_CLOSED,),
                       "Closed by a timer", "", plan.expires_at)
    if state == "declined":
        found = _decisive(decisions, "decline")
        who = text_of(found.approver_name, 80) if found else "A person"
        because = because_text(found.reason if found else "")
        said = f"{who} said it is not worth acting on{because}." if advice else f"Declined by {who if found else 'a person'}{because}."
        return Outcome("declined", "Not worth it" if advice else "Declined", (said,), "Not worth it" if advice else "Declined", who, found.at if found else "")
    if state == "withdrawn":
        found = _decisive(decisions, "not_mine")
        who = text_of(found.approver_name, 80) if found else "A person"
        return Outcome("withdrawn", "Not theirs", (f"{who} said that this is not theirs.",), "Not theirs", who, found.at if found else "")
    found = _decisive(decisions, "approve")
    who = text_of(found.approver_name, 80) if found else "A person"
    by = who if found else "a person"  # "Approved by a person", and "A person said ..." at the start of a sentence
    at = found.at if found else ""
    first = _confirmed_line(plan, decisions)
    if advice:
        return _answered_advice(who, at, plan)
    if state == "approved":
        waiting = action is not None and action.state == "queued" and action.step_up
        return Outcome("approved", "Approved", (f"Approved by {by}.", *first, WAITING_FOR_THE_CHECK if waiting else "The change is being made now."), "Being made now", who, at)
    if action is None:
        return Outcome("approved", "Approved", (f"Approved by {by}.", *first), "Approved", who, at)
    check = action.verification if isinstance(action.verification, dict) else {}
    if action.no_change and action.state in ("done", "verified", "unknown") and state == "consumed":
        # The person approved, and when Meternaut looked the resource was as the plan wants (or gone): nothing was written, so no line says that it was made with anyone's rights.
        return Outcome("unchanged", NOTHING_CHANGED, (f"Approved by {by}.", *first, _nothing_changed(action.result)), NOTHING_CHANGED, who, action.finished_at or at)
    if action.state == "verified":
        return Outcome("verified", "Done and checked", (f"Approved by {by}.", *first, *(check_lines(check, saying) or [text_of(action.result, 300)])),
                       "Done and checked", who, action.finished_at or at)
    if action.state == "running":
        return Outcome("running", "Running in Azure", (f"Approved by {by}.", *first, text_of(action.result, 300) or RUNNING_IN_AZURE),
                       "Running in Azure", who, at)
    if action.state in ("done", "unknown") and state == "consumed":
        lines = [f"Approved by {by}.", *first, text_of(action.result, 300), *check_lines(check, action.result or "")]
        differs = bool(check.get("differences"))  # Azure also changed something else than the numbers that were asked for: never a clean success
        back = bool(check.get("back"))  # Azure lists the resource again when the bill was to be checked: the delete did not last, and no saving is counted
        return Outcome("done", "Done, but the resource is back" if back else "Done, with a difference" if differs else "Done", tuple(line for line in lines if line),
                       "Done, but the resource is back" if back else "Done, with a difference" if differs else "Done" if action.state == "done" else "Done, not confirmed yet", who, action.finished_at or at)
    detail = text_of(action.error or action.result, 300) or "The change could not be finished."
    return Outcome("failed", "Not made", (detail, LOOK_IN_AZURE), "Not made", who, action.finished_at or at)


REOFFER_WORDS = "A new request asks you to approve this change."  # the line of an answered "worth acting on" whose request of the change was made after the answer (Approvals.reoffer)


def _answered_advice(who: str, at: str, plan: PlanRecord) -> Outcome:
    """What became of advice that a person answered "worth acting on": that Meternaut changed nothing and, when the step after the answer saw the resource (cases/follow.py), what it saw. Still in Azure:
    the day it was seen, and that Meternaut looks again at every run. Gone: the day it was seen gone, that Meternaut changed nothing (somebody did, or it went by itself) and that the bill shows later what it
    saves. Back: it was gone, and Azure lists it again, so something made it again, which an automation does. Nothing more when the step saw nothing (the subscription was not read in full, or the answer is new).
    When Meternaut made the request of the change itself after the answer (Approvals.reoffer), a line says so (REOFFER_WORDS), unless the resource is gone or back, which no request of a delete is about."""
    said = f"{who} said this is worth acting on."
    seen = followed(plan)
    again = (REOFFER_WORDS,) if isinstance(plan.preconditions, dict) and plan.preconditions.get(REOFFERED) else ()  # the request of the change was made after the answer
    if seen is None:
        return Outcome("answered", "Worth acting on", (said, *again), "Worth acting on", who, at)
    since, checked = day_text(seen["since"]), day_text(seen.get("checked", seen["since"]))
    if seen["state"] == FOLLOWED_GONE:
        return Outcome("answered", "Worth acting on: gone from Azure", (said, f"Azure no longer lists the resource (seen {since}).", "The saving shows on the bill after a few days."), "Gone from Azure", who, at)
    if seen["state"] == FOLLOWED_BACK:
        return Outcome("answered", "Worth acting on: it is back", (said, f"The resource was gone on {day_text(seen['goneOn'])} and is listed again since {since}: something made it again.",
                                                                  "If an automation manages it, change it where it is defined."), "Back in Azure", who, at)
    return Outcome("answered", "Worth acting on", (said, f"Still in Azure on {checked}. Checked again at every run.", *again), "Worth acting on", who, at)


def _decided(outcome: Outcome, decisions: Sequence[DecisionRecord]) -> Outcome:
    """The time of the person's own answer (not the time that a change ended: one that waited for an extra check ends days after it)."""
    found = _decisive(decisions, {"declined": "decline", "withdrawn": "not_mine"}.get(outcome.state, "approve"))
    return replace(outcome, decided=found.at) if found else outcome


def advice_words(case: CaseRecord | None, plan: PlanRecord | None) -> tuple[str, str]:
    """What an answer does to advice, and who acts, for the kind of change that the request is about. For a finding of the investigation that proposes a setting: that Meternaut cannot make the change (with
    the reason that the request keeps, if it keeps one: proposals.CANNOT). For a reduction of a count with no setting: that the AI named no setting that Meternaut could check (it named none, or code dropped
    what it named: the brief cannot tell which), so there is nothing for Meternaut to change, or that the property is no count. For a removal, a switch, a schedule, a commitment or a deletion: that
    Meternaut cannot make it, because it only lowers a count of units. For a request that asks only for a
    look, and for every request of Azure Advisor and of an older check: that nothing changes in Azure. A request that asks to delete a resource in a group that the owner listed keeps the reason why
    Meternaut did not make the delete (the line for deletes is off, a lock, a note), and says it first, whatever found it."""
    if case is None:
        return ADVICE_CHANGE, ADVICE_WHO
    from . import proposals

    why = proposals.cannot(plan.preconditions if plan is not None else None)
    if why and case.recommendation == "delete" and not proposals.settings(case.facts):
        return ADVICE_CANNOT.format(why=f" {why}"), ADVICE_WHO
    if case.detector != INVESTIGATION:
        return ADVICE_CHANGE, ADVICE_WHO
    if proposals.settings(case.facts):
        return ADVICE_CANNOT.format(why=f" {why}" if why else ""), ADVICE_WHO
    verb = verb_of(case)
    if verb in ONLY_COUNT_VERBS:
        return ADVICE_ONLY_COUNT, ADVICE_WHO
    if verb != CHANGE_VERBS["reduce"]:
        return ADVICE_CHANGE, ADVICE_WHO
    price = _price(case)
    on = price.get("on") if price.get("form") == "ratio" else None  # the property that the change states a ratio on: a setting that code dropped as no count leaves this behind
    if isinstance(on, str) and pricing.NAME.fullmatch(on) and not proposals.countlike(on):
        named = proposals.label(on)
        return ADVICE_NOT_COUNT.format(what=f"{named[:1].upper()}{named[1:]}"), ADVICE_WHO
    return ADVICE_NONE, ADVICE_WHO


def _rounded(value: float) -> float:
    """An amount as usd_text shows it, whole dollars from 100 up and cents below, so that the amounts of a table add up as they are shown."""
    amount = round(value, 2)
    return float(math.floor(amount + 0.5)) if amount >= 100 else amount


def worked_of(case: CaseRecord | None, saving: Saving, whole: str, cost: float | None) -> tuple[tuple[str, ...], ...]:
    """The arithmetic under a figure that code worked out from the bill (cases/pricing.py), as the rows of a small table: what is paid now, what would be paid after the change and what is saved, a month,
    in the amounts as they are shown, so that they add up. One row for the charges that the change would shrink and one, named `whole`, for everything that the finding covers when it cost at least that
    much in 30 days. Empty for any other figure (Azure Advisor's, a family's, a confirmed one) and for a case that has none."""
    found = _priced(case)
    if found is None or saving.monthly is None or saving.level == "Verified" or abs(saving.monthly - found.low) > 0.005:
        return ()
    saved, shrunk = _rounded(found.low), _rounded(found.bill)
    whole_cost = _rounded(cost) if cost is not None else None
    if whole_cost is not None and whole_cost == shrunk:  # the charges that the change shrinks are the whole cost: one row says it, and a second row would repeat the same three amounts
        rows = [(f"{_charges(found)} ({whole[:1].lower()}{whole[1:]})", shrunk)]
    else:
        rows = [(_charges(found), shrunk)] + ([(whole, whole_cost)] if whole_cost is not None and whole_cost > shrunk else [])
    return tuple((name, usd_text(now), "$0" if now <= saved else usd_text(round(now - saved, 2)), usd_text(saved)) for name, now in rows)


COUNT_WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")  # how many ways are said: the Investigator names at most three, and a count of things is a word in a sentence about them
AI_WORD_REMAINS = "What would remain after each of them is an estimate."  # what the block of the other ways says once, above its table: the new quantity or share of a way is an estimate even when the saving is worked out from the bill
AI_WORD_REMAINS_ONE = "What would remain after it is an estimate."  # the same for a block of one way
AI_WORD_REMAINS_SOME = "For {count} of them, what would remain is an estimate."  # the same when only some of the ways have a number that the AI chose


def ai_chose_what_remains(other: proposals.Other) -> bool:
    """Whether what would remain after a way is a number that the AI chose: the saving rests on a share that the AI assumed, or the way lowers a quantity or turns the resource off for a share of the
    days (pricing.ALLOWED: a quantity, a ratio, a share of days). A removal leaves nothing, and a switch that is priced from the list leaves what the list says, which a tool read."""
    return other.estimate or other.action in ("reduce", "schedule")


def _count_word(count: int) -> str:
    return COUNT_WORDS[count] if 0 <= count < len(COUNT_WORDS) else str(count)


def _ways_by_figure(others: Sequence[proposals.Other]) -> tuple[int, int, int]:
    """How many of the other ways are worked out from the bill, how many rest on a share that the AI assumed, and how many are not priced."""
    bill = sum(other.low is not None and not other.estimate for other in others)
    guess = sum(other.low is not None and other.estimate for other in others)
    return bill, guess, len(others) - bill - guess


def ways_said(others: Sequence[proposals.Other]) -> str:
    """How the figures of the other ways to save were made, as a clause that is true of each of them, the same on the page, the card and the letter: worked out from the bill (the new quantity or share in
    it is still the AI's word, which the sentence under it and the paragraph "How Meternaut worked it out" say), the AI's estimate (the saving rests on a share that the AI assumed and nothing checks) or not
    priced. For one way the clause says it of that way, for two or three that are alike it says "both" or "all three", and for a mix it counts: "one is worked out from the bill, one is the AI's estimate and
    one is not priced"."""
    many = len(others)
    bill, guess, none = _ways_by_figure(others)
    if many == 1:
        return "its saving is worked out from the bill" if bill else "its saving is an estimate" if guess else "it is not priced"
    if many in (bill, guess, none):
        every = "both" if many == 2 else f"all {_count_word(many)}"
        return f"{every} are worked out from the bill" if bill else f"{every} are estimates" if guess else "neither is priced" if many == 2 else "none of them is priced"
    return and_list([f"{_count_word(count)} {'is' if count == 1 else 'are'} {one if count == 1 else several}"
                     for count, one, several in ((bill, "worked out from the bill", "worked out from the bill"), (guess, "an estimate", "estimates"), (none, "not priced", "not priced")) if count])


def ways_sentences(others: Sequence[proposals.Other], on: str, page: bool = True) -> str:
    """The sentences about the other ways that were named: how many, and how each figure was made. The page says it above the table, and says too, for the ways whose remaining quantity or share
    was chosen (ai_chose_what_remains), that what would remain is an estimate; a card and a letter, which have no table, say that the page shows them."""
    many = len(others)
    first = f"There {'is' if many == 1 else 'are'} {many} other way{'' if many == 1 else 's'} to save on {on}."
    clause = ways_said(others)
    if not page:
        return f"{first} The page shows {'it' if many == 1 else 'them'}: {clause}."
    alike = many == 1 or many in _ways_by_figure(others)  # a mix is counted after "Of them,"; ways that are alike are said once, as a sentence of their own
    said = f"{first} {clause[:1].upper()}{clause[1:]}." if alike else f"{first} Of them, {clause}."
    chosen = sum(ai_chose_what_remains(other) for other in others)
    if not chosen:
        return said  # a removal leaves nothing, and what a switch priced from a list leaves is the price that a tool read: there is no number of the AI's to say so of
    if chosen < many:
        return f"{said} {AI_WORD_REMAINS_SOME.format(count=_count_word(chosen))}"
    return f"{said} {AI_WORD_REMAINS_ONE if many == 1 else AI_WORD_REMAINS}"


def others_line(brief: Brief) -> str:
    """The sentences of a card and of a letter about the other ways to save that the finding proposes: how many the AI named, how each figure was made, and that the page shows them."""
    on = f"these {group_things(brief.group)}" if brief.group is not None else f"this {brief.where.noun}"
    return ways_sentences(brief.others, on, False)


def way_note(other: proposals.Other) -> str:
    """What is missing from the figure of one way, as a whole sentence of its own (under the figure in its cell on the page): why it has no figure, or how many of the things that the AI named its figure
    does not count. Nothing for a way whose figure counts them all, and for a way that was kept before code kept these."""
    from . import proposals

    if other.low is None:
        return proposals.not_priced(other.why)
    return proposals.left_out(other.skipped) if other.skipped else ""


def ways_notes(others: Sequence[proposals.Other]) -> str:
    """What a card and a letter, which have no table, say under the line about the ways of what the cells of the page say of each: why the ways that are not priced have no figure (when every one of them has a
    reason that code kept: once when they share it, and that they differ when they do not, which the page says for each) and how many of the things that the AI named the figures leave out. Nothing when
    there is nothing to say."""
    from . import proposals

    many = len(others)
    unpriced = [other for other in others if other.low is None]
    said: list[str] = []
    if unpriced and all(other.why in proposals.NOT_PRICED for other in unpriced):
        reasons = list(dict.fromkeys(other.why for other in unpriced))
        if many == 1:
            subject, verb = "It", "is not priced"
        else:
            subject = "They" if len(unpriced) == many else "The one that is not priced" if len(unpriced) == 1 else "The ones that are not priced"
            verb = "has no figure" if len(unpriced) == 1 else "have no figure"
        said.append(f"{subject} {verb} " + (f"because {proposals.NOT_PRICED[reasons[0]]}" if len(reasons) == 1 else "for different reasons, and the page says each") + ".")
    left = [other for other in others if other.low is not None and other.skipped]
    if left:
        said.append(proposals.left_out(sum(other.skipped for other in left), ("its figure" if many == 1 else "one of the figures") if len(left) == 1 else f"{_count_word(len(left))} of the figures"))
    return " ".join(said)


# -- the whole -----------------------------------------------------------------------------------------------------------------------------

def build_brief(case: CaseRecord | None, plan: PlanRecord | None, action: ActionRecord | None = None, decisions: Sequence[DecisionRecord] = (), *, now: dt.datetime,
                may_answer: bool = False, changes_paused: bool = False, viewer: str = "", ready: Readiness | None = None, ladder: Sequence = ()) -> Brief:
    """The brief of one case, with its plan and the action of the plan when there are any. `may_answer` says that the person who looks may answer the plan (the role and
    the names are checked by the caller); `changes_paused` that a switch holds the changes; `viewer` is the object id of the person who looks, for a request that needs two people
    (what that person may do depends on whether they confirmed it); `ready` is what a look at the resource said about a change that waits for an OK (cases/precheck.py), when the caller took
    one: it takes the answers that approve out of a change that the checks of the runner would refuse. At least one of `case` and `plan` is given."""
    from . import ledger, proposals

    now = _utc(now)
    name, group, subscription, resource_id, rtype = _subject(case, plan)
    family = plan.family if plan is not None else ""
    kind = "info" if plan is None else ("advice" if family == ADVISE else "change")
    state = "none" if plan is None else plan.state  # no clock ends a request: it is open until it is answered or Meternaut takes it back
    recommendation = case.recommendation if case is not None else None
    said = words_of(family, plan, rtype, text_of(name, MAX_NAME), text_of(group, 90)) if kind == "change" and plan is not None else None
    if said is not None:
        change, who, rechecked = said.change, WHO_ACTS, said.rechecked
        undo, risk = Undo(said.reversible, said.undo, said.short_undo), Risk(said.level, said.risk, short=said.short_risk)
    elif kind == "change":
        change, who, rechecked = text_of(plan.what_changes, 300) or "The change is described in the request.", WHO_ACTS, ""
        irreversible = family.startswith("delete") or not plan.undo.strip()
        undo = Undo(False, text_of(plan.undo, 300)) if irreversible else Undo(True, text_of(plan.undo, 300))
        risk = Risk("high" if irreversible else "medium", plain_sentences(plan.could_go_wrong, RISK_CHARS) or "The risk is not recorded.")  # cut only at the end of a sentence, and the room is the most that code makes
    elif kind == "advice":
        (change, who), rechecked, undo, risk = advice_words(case, plan), "", Undo(True, ""), acting_risk(case)
    else:
        change, who, rechecked, undo, risk = NO_CHANGE, "", "", Undo(True, ""), (acting_risk(case) if case is not None and case.detector == "investigation" else Risk("low", "No change is proposed."))
    found_at = (case.first_seen_at if case is not None and case.first_seen_at else (plan.created_at if plan is not None else ""))
    age, _ = ago_text(now, found_at)
    saving = _saving(case, plan, action, state)
    together = group_of(case)
    read = cost_state_of(case, together)
    scope = scope_of_case(case)
    cost_url, cost_scope = cost_link(subscription, resource_id, case.subscription_name if case is not None else "", scope, together)
    second = second_of(plan, decisions, viewer, now) if kind == "change" and needs(plan) else None
    looked = Readiness(ready.state, plain(ready.why, 300)) if ready is not None and kind == "change" and state == "open" else None
    last_try = text_of(action.result, 300) if kind == "change" and state == "open" and action is not None and action.state == "withdrawn" else ""
    headline = headline_of(family, name, group, rtype, recommendation, plan.title if plan is not None else "", plan, together=together, case=case)
    cost = together.cost if together is not None and together.cost is not None else (_figure(case.cost_usd_30d) if case is not None else None)
    whole = f"All {number_text(together.count)} {group_things(together)}" if together is not None else f"The whole {kind_words(rtype, resource_id)[1]}"
    act, destroys = act_of(plan, family) if kind == "change" else ("", False)
    made_again = restore_file(case) if (kind == "change" and destroys) or kind == "advice" else None
    if kind == "change" and destroys:
        undo = undo_of(made_again, kind_words(rtype, resource_id)[1], undo)
    made = Brief(
        case_id=plain(case.case_id if case is not None else (plan.case_id if plan is not None else ""), 64), plan_id=plain(plan.plan_id if plan is not None else "", 64),
        plan_code=plain(plan.code if plan is not None else "", 16), kind=kind, family=plain(family, 40), state=plain(state, 20), headline=headline,
        saving=saving, confidence=confidence_of(case, plan), facts=facts_of(case, now), reasoning=reasoning_of(case), doubt=doubt_of(case),
        change=change, who_acts=who, rechecked=rechecked, undo=undo, risk=risk, owner=owner_of(case, now, together),
        where=_where(name, group, subscription, resource_id, rtype, case.subscription_name if case is not None else ""),
        answers=_answers(kind, state, may_answer, changes_paused, second.stage if second is not None else "", looked is not None and looked.state == REFUSED), found_at=plain(found_at, 30),
        age_days=age,
        models=models_of(case), outcome=_decided(_outcome(plan, state, action, decisions, case, saving.basis), decisions), two_people=plan is not None and plan.approval_class == TWO_PEOPLE_CLASS,
        past=past_line(case.learned.get("past")) if kind != "info" and case is not None and isinstance(case.learned, dict) and "past" in case.learned else "",
        access=ACCESS_WORDS.get(str(case.learned.get("access")), "") if kind != "info" and case is not None and isinstance(case.learned, dict) else "",
        options=advisor_options(case) if kind == "advice" else (), group=together, how=how_of(case), cost=cost,
        held=bool(changes_paused and may_answer and state == "open" and kind in ("change", "advice")), second=second, ready=looked, refused_before=last_try,
        cost_state=read, scope=scope, made_of=made_of_text(case), estimate=estimate_for(case, read, together), cost_url=cost_url, cost_scope=cost_scope,
        check_first=check_first(case) if kind == "advice" else (), impact=impact_of(case, now, digest_only=kind == "change") if kind in ("advice", "change") else None, restore=made_again,
        surroundings=surroundings_of(case, now) if kind in ("advice", "change") else None,
        advisor=advisor_of(case), by_code=_by_advisor(case), by_pattern=_by_pattern(case),
        waiting=waiting_of(plan, saving, ladder, now) if plan is not None and state == "open" else None,
        hold=hold_of(plan, case, now), heads_up=heads_up_of(plan, now, case=case), verb=verb_of(case, recommendation),
        asked=(asked_of(case, rtype, together) if kind == "advice" else ASKED_BY_STAGE.get(second.stage if second is not None else "", ASKED_CHANGE).format(
            what=said.ask if said is not None and said.ask else f"{headline[:1].lower()}{headline[1:]}") if kind == "change" else "") if state == "open" else "",
        worked=worked_of(case, saving, whole, cost),
        others=proposals.others(case.facts) if case is not None and kind != "info" and state in ("open", HELD) else (),
        confirm=said is not None and said.confirm, change_short=said.short_change if said is not None else "", act=act, destroys=destroys,
        act_short=short_of(family) if kind == "change" else "")
    return replace(made, ledger=ledger.rows(made, case, plan, decisions))


def order_key(brief: Brief) -> tuple:
    """The order of a list of decisions: the larger saving first (a request with no figure last), then the one that has waited longest."""
    figure = brief.saving.monthly
    return (0 if figure is not None else 1, -(figure or 0.0), -(brief.age_days or 0), brief.plan_id)

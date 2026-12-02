# Real deletes: a family that deletes what nothing uses, behind the owner's second line — a decision record

**What this document answers.** What Meternaut can now do to a resource that it did not plant when the finding is that nothing uses it (delete it, after a person approves), what stops it, how the delete runs, which calls can leave the app, and what is not proved. A change is still made by the approver, with the approver's own token and rights ([run as the approver](05-run-as-the-approver.md)). Written on 2026-12-01. The family was merged with the owner's line **closed**. The line is on since 2026-12-02, when the owner told the agent in writing to merge the pull request that turned it on ("You need to merge. I don't do that."). It still deletes only in a group that is on the owner's list, and only after a person approves.

## Why

The families of change ([14](14-families-of-change.md)) delete only what Meternaut planted, and the family that lowers a number ([32](32-real-changes.md)) cannot delete. So for a real resource that nothing uses (a private endpoint whose service was deleted, a network interface that belongs to no machine) the answer to "Worth acting on" was "Recorded. Nothing was changed in Azure.", and a person had to do the rest by hand. That is the gap that the app exists to close: the loop is *found by the AI, decided by a person, made by the person's own OK, then checked* ([recommend, act, verify](../05-recommend-act-verify.md)), and the autonomy ladder's step "Assist" is "prepares everything; one tap runs the Action". The owner's word on 2026-12-01 was to build it and make the tool better. This record adds the family `delete-unused-resource`. It knows no resource by name and no group: the finding names the resource, and the owner's list says where.

## What the family does, and refuses

It deletes one resource of a closed list of kinds, each with its own reader of "nothing uses it", read from Azure itself, at the plan and again right before the delete:

| Kind | Nothing uses it when | Reader |
| --- | --- | --- |
| Public IP address | no IP configuration, NAT gateway or linked address | `public_ip.py` |
| Network interface | no machine, no private endpoint or link service, no backend pool | `idle.py` |
| NAT gateway | serves no subnet | `idle.py` |
| Load balancer | no rules, no inbound NAT, no outbound rules, no backend member | `idle.py` |
| Private endpoint | every connection is `Disconnected` | `idle.py` |
| Disk | Azure shows it as unattached and no machine manages it | `disk.py` |
| Snapshot | Azure shows it as finished and not in use | `idle.py` |

For the private endpoint Microsoft says it in as many words (Learn, [What is a private endpoint?](https://learn.microsoft.com/en-us/azure/private-link/private-endpoint-overview), read on 2026-12-01): a connection that is `Disconnected` "was removed by the private-link resource owner. The private endpoint becomes informative and should be deleted for cleanup." An endpoint with no connection to judge, or with any other state, is not judged unused.

**A disk and a snapshot are on the list since 2026-12-02.** They hold data that a delete loses for good, and [the design](../05-recommend-act-verify.md) says that a deletion gets a snapshot first. Until then the list stopped short of them, because that copy is a write that nothing here makes. The owner ordered it differently on 2026-12-02 ("Delete is an option."): if a copy is wanted, a person keeps the resource or makes the copy; Meternaut makes none. So the request for a disk or a snapshot says in its undo words that Meternaut makes no copy first and that the data is lost for good, its button is solid red, and the page asks once more. The person who approves is the only check of whether anybody needs the data. The planted disks and snapshots are still deleted by their own families.

It is refused, with the reason on the request that asks instead (`proposals.CANNOT`): `delete-off` (the line is False), `outside` (the group is not listed), `do-not-touch`, `locked`, `in-use` (Azure does not show that nothing uses it) and `unreadable`. The first, second and third need no read, so with the line closed nothing of the owner's estate is read for it. A resource in a group of Meternaut's own is never offered to it: the planted families hold that group.

## The line and the list

| | What it is | Who changes it |
| --- | --- | --- |
| The line for deletes (`gates.py`) | True since 2026-12-02 (it was False). While it is False no real resource can be deleted, whatever the list holds. It is not a setting and no variable reaches it; a test pins it True and its comment, and that no other module, template or workflow mentions it. It does not touch the line of proposal 32, which only lowers numbers, and that line does not open this one. | The owner, in a pull request that he reviews himself or orders the agent in writing to merge |
| `REAL_CHANGE_SCOPES` | The groups of the owner's real resources, the same list as proposal 32's, a secret of the environment `hub`. A resource in a group that is not on it is never a target of either family. | The owner |

## How a delete runs

1. **The plan** (the Watch, the app's reader, reads only): the gates that need no read come first (the group on the list while the line is on, the do-not-touch note), then the resource, its reader, and its locks. A plan names no planted tag: its preconditions are the family, the type and the group, and its words say what was read and that nothing planted is claimed (`words.REAL_DELETE_WORDING`).
2. **The request** is the request that asked, made again as the request of the change: a request of advice about a finding that asks to delete a kind of the list is taken back with the reason `upgraded` when the plan can be made (the line was opened, the group was listed, the resource changed), and the change takes its place with the same start of waiting ([rule 38](../../AGENTS.md)). An open change that no longer holds is taken back the same way, and replaced by the plan that can be made now, or by advice that says why not. A failed read takes nothing back.
3. **The approval** is the person's sign-in, as for every family. The button says what it does and is solid red ("Delete the private endpoint"); the page asks once more because a delete cannot be undone. The sign-in's code builds, for that one request, a client whose list holds reads only and whose one write is the DELETE of the plan's own resource at the kind's api-version, compared as a whole address: any other method, host, path, id or version is refused before it is sent (`calls.one_delete`). With the line off, or for a kind that is not on the closed list, it holds no address at all.
4. **Right before the delete**, with the approver's token: the same resource, kind and group in a listed group while the line is on; nothing uses it; no lock on the resource or its group; no do-not-touch note. Any failure stops it, nothing is written and the request is open again.
5. **The write and the check:** one DELETE, never retried, with no `If-Match` (the network providers do not take one on a delete). A 202 is followed with the same token; the check afterwards is that Azure says 404, and the timer settles it when it takes longer. The cost check is the one of a delete: no cost line after the day of the change.

## The calls that can leave the app

The named writes (`calls.WRITES`) are unchanged: eleven. This family adds none: its DELETEs are the seven that were there, made by a client of its own for one request. The static client of the console holds nothing of the real groups. Reads of a real group are those of proposal 32.

## What follows "Worth acting on"

Advice changes nothing in Azure ([rule 29](../../AGENTS.md)), so a person who answers "worth acting on" does the change by hand, and until 2026-12-01 nothing looked at what became of it: the request was closed and the Watch never came back. Now it does ([`cases/follow.py`](../../src/case-functions/cases/follow.py)). After the other checks of a Watch it looks again, for 120 days after the answer and at most 50 requests a Watch (the ones never looked at first, then the ones looked at longest ago), whether the resource is still in Azure, with the read that the open requests get already (Resource Graph, only a subscription that the Watch read in full, and a request of a group only when every resource of it is gone). The plan keeps what it saw (`followed`): `there`, `gone`, or `back`, which is a resource that was gone and that Azure lists again: something made it again, as an automation does (the design's "boomerang"), each with the day it was first seen so and the day of the last look.

The page of the request says it at the top ("Worth acting on: gone from Azure", with the day, and that Meternaut changed nothing), the list of what was decided shows "Gone from Azure" or "Back in Azure", and the History says how many requests changed, never a name or an id. It changes nothing in Azure, makes, opens and closes no request, never moves the case (it stays "worth acting on") and claims no saving: a resource that is gone is seen gone, and what its cost does afterwards is for the bill.

**And when the delete could not be made at the time of the answer** (the owner's line was closed, the group was not listed, or the finding only asked for a look closer because the kind is shared or the second AI doubted it): the answer "worth acting on" asks what to do, so the next Watch makes the request of the delete for the same finding, once, when it can be made now ([`Approvals.reoffer`](../../src/case-functions/cases/approvals.py)): the line is on, the group is listed, the resource is in Azure and nothing uses it by what its reader finds, there is no lock and no do-not-touch note, and nobody has another request open for it. The person's word is the human's answer to the doubt: the new request still says how sure the AI was and what the second AI doubted, and asks the person to approve the delete itself, with their own sign-in. The case keeps what the AI recommended. The new request has a start of its own and is announced like any request of a change. The answer stays as it was (`worth acting on`, consumed), says that the request exists ("Meternaut can make this change itself now. A new request asks you to approve it."), and keeps the id of the new request so that none is made twice. Nothing is made while a gate is closed, Azure cannot be read or something uses the resource; the next Watch tries again. A resource that is gone or that a person declined is not asked about again.

## What Meternaut checks first, for a kind that others may depend on

A private endpoint is the one kind in the closed list that has a check of what depends on it ([`cases/impact.py`](../../src/case-functions/cases/impact.py), [proposal 09](09-the-decision-brief.md)): the state of its connection and what the service says of it, whether the service is still in Azure, the other endpoints to the service, its DNS records, what mentions its addresses, who changed it last and its traffic. The check was made only for the findings of the investigation, so a request to delete an endpoint that an older check had found said that it was disconnected and named the kind of service, and nothing of whether the service was still there.

The Watch now reads that check for every finding about a private endpoint that a person is asked about or answered "worth acting on", at most eight a Watch (those with an open request to delete first, then those with no digest, then the oldest), and keeps the digest in the facts of its case ([`cases/run.py`](../../src/case-functions/cases/run.py) `_check_impacts`). A digest younger than a week is kept. The family does not make the request to delete an endpoint without a digest that was read in the last fourteen days (the reason `impact`), nor with the verdict that something uses it (`impact-keep`); the request that asks says so, in the words of every other reason that Meternaut cannot make a change. A request to delete that is open already is not taken back for want of a digest, because the Watch renews it; it is taken back for a verdict that something uses the resource. A kind that has no check (an address, a disk, a snapshot, a network interface, a NAT gateway, a load balancer) is held to nothing here. The page, the card and the letter of the request say what the check found in the block "Impact" that advice about such a resource has, with the verdict and its reasons. The verdict is code's: no AI sees or makes it.

**A service that is gone is not a service that could not be seen.** Resource Graph lists nothing at the address of a deleted service, and nothing at the address of one that Meternaut cannot read. The check says `gone` only when [`escalation.existence`](../../src/case-functions/cases/escalation.py) is certain: the subscription of the service is one that the Watch read in full and that answered, and either its resource group is gone too or Resource Graph lists the type of the service. In every other case the service is "not seen", the check says that it is not complete, and the verdict is not "safe". That a service is gone is one reason for "safe", and not the only one.

## Which findings are admitted to the first real delete

Registered on 2026-12-02, before Meternaut deleted anything in the owner's estate, so that what is admitted is not decided by what a delete turns out to save. A finding gets the request of a delete only when all of these hold. Code checks each one, and no model can lift any of them.

1. **Meternaut found it itself.** A check of its own code or the investigation found the resource, and nobody named it beforehand. The page of the request says how it was found and what was read ("What the AI checked and learned").
2. **The owner allows it.** His line for deletes is on, and the resource is in a group on his list `REAL_CHANGE_SCOPES` ([rule 42](../../AGENTS.md)). A group of Meternaut's own is never on the list, and a part of Meternaut itself is never asked about.
3. **It is of a kind on the closed list, and nothing uses it.** An address, a disk, a snapshot, a network interface, a NAT gateway, a load balancer or a private endpoint, by the reader of its kind, now and again at the click with the approver's own token.
4. **It has no lock and no do-not-touch note,** now and at the click.
5. **For a private endpoint, what depends on it was checked:** a digest of the check, read in the last fourteen days, whose verdict is not that something uses the resource, and which the request shows.
6. **A person is asked, and answers.** The rules of asking let the request through, or a person answered "worth acting on" to the look that came first, which is their answer to the doubt of the second AI. A request that a person declined is quiet for thirty days.
7. **The one who approves is named for the request and deletes with their own sign-in.** Meternaut holds no right of its own to delete, deletes nothing on a clock and nothing in a group of its own.

**What counts as the first proof**, in the order that the plan asks for it (rescue plan v3, gate C): the click of a person on a request that passed all of the above; Azure's own read after the delete, that the resource is gone (the request says "Done and checked"); no sign that an automation made it again in the days that follow (`cases/follow.py`: `back`); and a fall in the cost of the resource on the bill, which Cost Management shows 8 to 72 hours later. Until the last of these is on the record, the delete is made and not saved, and the page of the savings says that nothing is measured.

## What is not proved

- It has never deleted a real resource. It is built and tested against fakes. A read-only look at one subscription on 2026-12-01 showed four private endpoints with only `Disconnected` connections among seventy: the reader would call each of them unused, and the first real delete is the owner's decision, with the group listed for it.
- That a service that the check calls gone is certain to be: Resource Graph lists what a role lets it list, and a service that the identity of the app is not allowed to see in a subscription that the Watch read in full would look gone. The check cannot tell a hidden resource from a missing one, so its words say what Resource Graph lists, and the page says where it was read.
- That an endpoint whose service still exists is safe to delete: Azure says that an endpoint with only disconnected connections can be deleted to clean up, and the check shows what else mentions its addresses and what the service lists. Whether an automation makes it again is a warning on the request, not a fact that the check can settle.
- Whether the approver's role allows the delete (`Microsoft.Network/privateEndpoints/delete` and the others): when it does not, Azure refuses and nothing changes.
- Which groups the owner lists. The list is a secret of his, and no rule or line of code keeps the resources of a project out of it ([rule 26 (a)](../../AGENTS.md)): where Meternaut may act is what he lists, whoever's project it is.
- That a disk or a snapshot that Azure shows as unattached or finished is one that nobody needs. Meternaut makes no copy first (the owner's order, 2026-12-02), so the person who approves is the only check.
- That a network interface that a deleted private endpoint leaves is found and deleted next: it is a second request.
- That a resource that is gone by an id is gone for good: a resource that was moved or made again under another id looks gone, and one made again under the same id is `back`. The bill is what says whether anything was saved.

## Rule 42 of AGENTS.md

[Rule 42](../../AGENTS.md) holds this decision: the family, the closed list of kinds, the two gates, the one request and the one write, and the same limits as rule 39 gives the family that lowers a number. Rules 26 (a), 29 and 39 name the family as the second exception to the planted gate.

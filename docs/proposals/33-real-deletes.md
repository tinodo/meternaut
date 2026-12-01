# Real deletes: a family that deletes what nothing uses, behind the owner's second line — a decision record

**What this document answers.** What Meternaut can now do to a resource that it did not plant when the finding is that nothing uses it (delete it, after a person approves), what stops it, how the delete runs, which calls can leave the app, and what is not proved. A change is still made by the approver, with the approver's own token and rights ([run as the approver](05-run-as-the-approver.md)). Written on 2026-12-01. The family is merged with the owner's line **closed**: until he opens it, no real resource can be deleted.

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

For the last one Microsoft says it in as many words (Learn, [What is a private endpoint?](https://learn.microsoft.com/en-us/azure/private-link/private-endpoint-overview), read on 2026-12-01): a connection that is `Disconnected` "was removed by the private-link resource owner. The private endpoint becomes informative and should be deleted for cleanup." An endpoint with no connection to judge, or with any other state, is not judged unused.

**Never a disk or a snapshot** (`calls.HOLDS_DATA`). They hold data that a delete loses for good, and [the design](../05-recommend-act-verify.md) says that a deletion gets a snapshot first. That copy is a write that nothing here makes, and adding it widens what Meternaut may write, so it is the owner's decision ([rule 15 (g)](../../AGENTS.md), which rule 32 repeats: a part that widens what may be changed in an estate, or cannot be undone in minutes, is put to the owner in plain words first). A real disk or snapshot stays a request that asks; the planted ones are still deleted by their own families.

It is refused, with the reason on the request that asks instead (`proposals.CANNOT`): `delete-off` (the line is False), `outside` (the group is not listed), `do-not-touch`, `locked`, `in-use` (Azure does not show that nothing uses it) and `unreadable`. The first, second and third need no read, so with the line closed nothing of the owner's estate is read for it. A resource in a group of Meternaut's own is never offered to it: the planted families hold that group.

## The line and the list

| | What it is | Who changes it |
| --- | --- | --- |
| The line for deletes (`gates.py`) | False. While it is False no real resource can be deleted, whatever the list holds. It is not a setting and no variable reaches it; a test pins it and its comment, and that no other module, template or workflow mentions it. It does not touch the line of proposal 32, which only lowers numbers, and that line does not open this one. | The owner, in a pull request that he reviews himself |
| `REAL_CHANGE_SCOPES` | The groups of the owner's real resources, the same list as proposal 32's, a secret of the environment `hub`. A resource in a group that is not on it is never a target of either family. | The owner |

## How a delete runs

1. **The plan** (the Watch, the app's reader, reads only): the gates that need no read come first (the group on the list while the line is on, the do-not-touch note), then the resource, its reader, and its locks. A plan names no planted tag: its preconditions are the family, the type and the group, and its words say what was read and that nothing planted is claimed (`words.REAL_DELETE_WORDING`).
2. **The request** is the request that asked, made again as the request of the change: a request of advice about a finding that asks to delete a kind of the list is taken back with the reason `upgraded` when the plan can be made (the line was opened, the group was listed, the resource changed), and the change takes its place with the same start of waiting ([rule 38](../../AGENTS.md)). An open change that no longer holds is taken back the same way, and replaced by the plan that can be made now, or by advice that says why not. A failed read takes nothing back.
3. **The approval** is the person's sign-in, as for every family. The button says what it does and is solid red ("Delete the private endpoint"); the page asks once more because a delete cannot be undone. The sign-in's code builds, for that one request, a client whose list holds reads only and whose one write is the DELETE of the plan's own resource at the kind's api-version, compared as a whole address: any other method, host, path, id or version is refused before it is sent (`calls.one_delete`). With the line off, or for a kind that holds data, it holds no address at all.
4. **Right before the delete**, with the approver's token: the same resource, kind and group in a listed group while the line is on; nothing uses it; no lock on the resource or its group; no do-not-touch note. Any failure stops it, nothing is written and the request is open again.
5. **The write and the check:** one DELETE, never retried, with no `If-Match` (the network providers do not take one on a delete). A 202 is followed with the same token; the check afterwards is that Azure says 404, and the timer settles it when it takes longer. The cost check is the one of a delete: no cost line after the day of the change.

## The calls that can leave the app

The named writes (`calls.WRITES`) are unchanged: eleven. This family adds none: its DELETEs are five of the seven that were there, made by a client of its own for one request. The static client of the console holds nothing of the real groups. Reads of a real group are those of proposal 32.

## What follows "Worth acting on"

Advice changes nothing in Azure ([rule 29](../../AGENTS.md)), so a person who answers "worth acting on" does the change by hand, and until 2026-12-01 nothing looked at what became of it: the request was closed and the Watch never came back. Now it does ([`cases/follow.py`](../../src/case-functions/cases/follow.py)). After the other checks of a Watch it looks again, for 120 days after the answer and at most 50 requests a Watch (the ones never looked at first, then the ones looked at longest ago), whether the resource is still in Azure, with the read that the open requests get already (Resource Graph, only a subscription that the Watch read in full, and a request of a group only when every resource of it is gone). The plan keeps what it saw (`followed`): `there`, `gone`, or `back`, which is a resource that was gone and that Azure lists again: something made it again, as an automation does (the design's "boomerang"), each with the day it was first seen so and the day of the last look.

The page of the request says it at the top ("Worth acting on: gone from Azure", with the day, and that Meternaut changed nothing), the list of what was decided shows "Gone from Azure" or "Back in Azure", and the History says how many requests changed, never a name or an id. It changes nothing in Azure, makes, opens and closes no request, never moves the case (it stays "worth acting on") and claims no saving: a resource that is gone is seen gone, and what its cost does afterwards is for the bill.

## What is not proved

- It has never deleted a real resource. It is built and tested against fakes. A read-only look at one subscription on 2026-12-01 showed four private endpoints with only `Disconnected` connections among seventy: the reader would call each of them unused, and the first real delete is the owner's decision, with the group listed for it.
- Whether the approver's role allows the delete (`Microsoft.Network/privateEndpoints/delete` and the others): when it does not, Azure refuses and nothing changes.
- Whether the owner's rule that a resource of another project is never a target is lifted for a given group. The list is his, and a group of another project is on it only if he says so in writing ([rule 26 (a)](../../AGENTS.md)).
- That a network interface that a deleted private endpoint leaves is found and deleted next: it is a second request.
- That a resource that is gone by an id is gone for good: a resource that was moved or made again under another id looks gone, and one made again under the same id is `back`. The bill is what says whether anything was saved.

## The text proposed for the rule of AGENTS.md

Not in AGENTS.md until the owner turns the line on, in the same pull request: **a rule 42**, "Meternaut may delete a real resource that nothing uses, after a person approves it, behind two gates that only the owner opens", with rule 26 (a) and rule 39 pointing to it as the second exception to the planted gate, and the same gates, the one request and the one write as rule 39 gives the family that lowers a number.

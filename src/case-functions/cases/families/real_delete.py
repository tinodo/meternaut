"""The family `delete-unused-resource`: delete a resource that Meternaut did not plant, in a group that the owner listed, when nothing uses it.

The other families that delete (an unattached disk, an unassigned address, the closed list of idle resources) are held to what Meternaut planted itself. This one is the same recipe for the owner's real
resources, behind two gates that only the owner opens (gates.py): his line for deletes and the list of groups `REAL_CHANGE_SCOPES`, which the family `change-setting` uses as well
(proposal 33, docs/proposals/33-real-deletes.md). A change is made by the person who approved it, with that person's own token and rights (AGENTS.md rule 29), by a client built for that one request
(`calls.one_delete`) whose one write is the DELETE of the plan's own resource.

It deletes the kinds of a closed list (`calls.DELETED_KINDS`: an address, a network interface, a NAT gateway, a load balancer, a private endpoint, a disk and a snapshot), each with the reader of what
"nothing uses it" means for that kind (the address in public_ip.py, the disk in disk.py, the others in idle.py), read from Azure itself: at the plan, and again right before the delete with the approver's
token. A disk and a snapshot hold data that a delete loses for good: the request says so, asks twice, and no copy is made first (the owner, 2026-12-02: "Delete is an option"). The re-check also stops it
on a lock of the resource or its group, on a note of a person that the resource is do-not-touch, and on a resource that is not in a group of the list while the line is on. It knows no resource by name
and no group: the finding names the resource, and the owner's list says where.
"""
from __future__ import annotations

from dataclasses import replace

from ..http import HttpError, Refused
from ..models import CaseRecord, PlanRecord
from . import calls, words
from .base import Env, Located, Planned, Stop, Unreadable
from .delete import DeleteFamily
from .disk import disk_in_use
from .gates import Gates
from .idle import BY_TYPE
from .public_ip import public_ip_in_use
from .setting import Cannot

# What "nothing uses it" means for each kind that this family deletes, by the type of the resource: the address and the disk have a check of their own, and the other kinds have their readers (idle.py).
READERS = {calls.PUBLIC_IP.type: public_ip_in_use, calls.DISK.type: disk_in_use, **{kind.type: BY_TYPE[kind.type].in_use for kind in calls.DELETED_KINDS if kind.type in BY_TYPE}}
# The words of a refusal right before the delete, as the end of "Meternaut did not change the <kind>: ...", for the two gates of the owner.
GATES = {"outside": "the resource is not in a resource group on the owner's list of places where a real change may be made", "delete-off": "the owner has not allowed Meternaut to delete real resources"}


class DeleteUnusedResource(DeleteFamily):
    """Deletes a resource of one of the kinds in `calls.DELETED_KINDS`, in a group of the owner's list, when its reader finds that nothing uses it."""

    name = "delete-unused-resource"
    summary = words.SHOWN["delete-unused-resource"].summary
    kinds = calls.DELETED_KINDS
    recommendations = ("delete",)
    real = True  # held by the owner's line for deletes and the list of real groups (gates.py), and not by the planted gates
    gate = "why_not_real_delete"

    def wording(self, kind: calls.Kind) -> words.Wording:
        """The words of the kind that this family deletes: those of the planted waste, with no word of the planting (words.REAL_DELETE_WORDING)."""
        return words.REAL_DELETE_WORDING[kind.type]

    def locate(self, resource_id: str, gates: Gates) -> Located:
        """The resource of an id, of one of the kinds that this family deletes, at the top level of a group of REAL_CHANGE_SCOPES. Raises Cannot (a Stop) `outside` when the id is in no such group, and Stop
        for an id that is no resource of the top level or is of another kind."""
        if calls.GENERIC_ID.fullmatch(resource_id or "") is None:
            raise Stop("the request names a resource that is not a resource of the top level of a group")
        found = calls.located_for(resource_id, gates)
        if found is None:
            raise Cannot("outside", GATES["outside"])
        kind = next((k for k in self.kinds if k.type == found[1].type), None)
        if kind is None:
            raise Stop("the request names a kind of resource that this change does not delete")
        return Located(found[0], kind, found[2])

    def why_not_idle(self, located: Located, resource: dict) -> str | None:
        return READERS[located.kind.type](resource)

    # -- the facts and the plan ------------------------------------------------------------------------------------------------------------------------------

    def closed(self, env: Env, lead: object) -> Located:
        """The checks that need no read, in the order that the plan is made in: the resource in a group of the owner's list while his line for deletes is on, and the do-not-touch note. Returns the
        located resource; raises Cannot with the key of the gate that is closed. `facts` runs it first, and so does the Watch, which takes a request back for a closed gate whatever else stops it."""
        located = self.locate(getattr(lead, "resource_id"), env.gates)
        why = env.gates.why_not_real_delete(located.scope.subscription, located.scope.group)
        if why:
            raise Cannot(why, GATES[why])
        if located.path.lower() in env.do_not_touch():
            raise Cannot("do-not-touch")
        return located

    def own(self, plan: PlanRecord) -> str:
        """The key of proposals.CANNOT that refuses the plan's own target, or "": a delete has no target to refuse (the count gate of `change-setting` has no place here)."""
        return ""

    def facts(self, env: Env, lead: object, located: Located | None = None) -> dict:
        """What the plan needs from Azure, in this order: the gates that need no read (`closed`), then the resource, its reader's word that nothing uses it, and its locks. Raises Cannot with the key of
        what stops the plan, or Unreadable when the resource is not there any more (the Watch takes such a request back: run.py)."""
        located = self.closed(env, lead)
        try:
            resource = self.read(env, located)
        except Stop as stop:
            raise Cannot("unreadable", str(stop)) from stop
        if resource is None:
            raise Unreadable("the resource does not exist any more")
        why = self.why_not_idle(located, resource)
        if why is not None:
            raise Cannot("in-use", why)
        try:
            locked = self.locked(env, located)
        except (Stop, HttpError, Refused) as error:
            raise Cannot("unreadable", str(error)) from error
        if locked:
            raise Cannot("locked")
        self.depends(env, lead, located)
        return {"idle": True}

    def depends(self, env: Env, lead: object, located: Located) -> None:
        """A kind that has a check of what depends on it (cases/impact.py: today the private endpoint) is deleted only after that check was made: the case of the finding holds its digest, read lately
        (brief.impact_known), and its verdict is not that something uses the resource. Raises Cannot `impact` when there is no such digest (the Watch reads it for every open request about such a
        resource, so the next Watch has it) and `impact-keep` when the verdict is that something uses it. A kind with no check is not held to it. The module is read here, not at the top: it reads more than
        a family may load when it starts."""
        from .. import brief, impact

        if not impact.has_check(located.kind.type):
            return
        known = brief.impact_known(getattr(lead, "facts", None), env.clock())
        if known != "ok":
            raise Cannot("impact-keep" if known == "keep" else "impact")

    def plan(self, case: CaseRecord, lead: object, facts: dict, located: Located, gates: Gates) -> Planned | str:
        planned = super().plan(case, lead, facts, located, gates)
        if isinstance(planned, str):
            return planned
        pre = {"family": self.name, "resourceType": getattr(lead, "resource_type").lower(), "resourceGroup": getattr(lead, "resource_group").lower()}
        return replace(planned, preconditions=pre)

    # -- the re-check -------------------------------------------------------------------------------------------------------------------------------------------

    def recheck(self, env: Env, plan: PlanRecord) -> tuple[Located, dict | None]:
        """Reads the resource again with the token of `env` and checks everything that the plan states: the same resource of one of the kinds, in a group of the owner's list while his line for deletes
        is on, nothing that uses it, no lock and no do-not-touch note. Returns where it is and the resource, or None when it is gone already. Raises Stop. Makes no call but reads."""
        located = self.locate(plan.resource_id, env.gates)
        pre = plan.preconditions if isinstance(plan.preconditions, dict) else {}
        if pre.get("family") != plan.family or str(pre.get("resourceGroup", "")).lower() != located.scope.group.lower() or str(pre.get("resourceType", "")).lower() != located.kind.type:
            raise Stop("the details of the request do not fit the resource that it names")
        why = env.gates.why_not_real_delete(located.scope.subscription, located.scope.group)
        if why:
            raise Stop(GATES[why])
        resource = self.read(env, located)
        if resource is None:
            return located, None
        if str(resource.get("id", "")).lower() != plan.resource_id.lower():
            raise Stop("Azure answered with another resource than the one in the request")
        self.check_state(env, plan, located, resource)
        if plan.resource_id.lower() in env.do_not_touch():
            raise Stop("a person marked the resource do-not-touch after the request was made")
        if self.locked(env, located):
            raise Stop("the resource or its resource group has a management lock")
        return located, resource

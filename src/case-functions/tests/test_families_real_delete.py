"""The family `delete-unused-resource`: it deletes a resource that Meternaut did not plant, in a group that the owner listed, when nothing uses it, after a person approved it with their own token.

Everything here is invented: the subscription, the groups, the names and the ids. The fake Azure and the states that say what nothing uses and what uses (IDLE, IN_USE) are those of the planted families
(familysupport, test_families_disk_and_idle), because the readers are the same ones; what is new is the owner's line for deletes, the list of real groups, a plan that names no planted tag, and the client of
the one DELETE. The line is never edited by a test: a test leaves it as it is in the repository (True), or turns it off in memory for the time of the test only.
"""
import datetime as dt
import re
import unittest
from dataclasses import replace
from unittest import mock

import familysupport as fs
from familysupport import APPROVER, NOW, OID, SCOPES
from support import APP_ROOT, REPO_ROOT
from test_families_disk_and_idle import IDLE, IN_USE

from cases import brief as brief_mod
from cases import follow, proposals
from cases.approvals import UNUSED, Approvals, ApprovalSettings
from cases.detectors import Lead
from cases.families import calls, registry, words
from cases.families import digest as plan_digest
from cases.families import gates as gates_module
from cases.families.azure import Azure
from cases.families.gates import ChangeScope, Gates
from cases.families.real_delete import READERS
from cases.http import Client, Refused
from cases.memory_store import MemoryStore, stamp
from cases.models import CaseRecord, DecisionRecord, NoteRecord
from cases.runner import RunnerServices, execute, read_calls

REAL_SUB = "dddddddd-4444-4555-8666-777777777777"
REAL_GROUP = "rg-owner-real"
REAL = ChangeScope(REAL_SUB, REAL_GROUP)
LINE, OTHER_LINE = "cases.families.gates.REAL_DELETES_ALLOWED", "cases.families.gates.REAL_CHANGES_ALLOWED"
GATES_SOURCE = (APP_ROOT / "cases" / "families" / "gates.py").read_text(encoding="utf-8")
IP_USES = [{"ipConfiguration": {"id": "/x"}}, {"natGateway": {"id": "/x"}}, {"linkedPublicIPAddress": {"id": "/x"}}]
DISK_USES = [{"diskState": "Attached"}, {"diskState": "Reserved"}, {"diskState": "ActiveSAS"}]
# The digest of cases/impact.py that a Watch keeps in the case of a private endpoint, read now. A private endpoint has a check of what depends on it, and a request to delete it is made only on a digest.
DIGEST = {"verdict": "safe", "complete": True, "readAt": stamp(NOW), "reasons": ["The owner of the service removed the connection."], "rows": [], "removal": [], "undo": "", "unchecked": []}

# short name -> (what a resource that nothing uses looks like, what shows a use, the title of the plan, the address of the kind, its api-version)
KINDS = {"ip": ({}, IP_USES, "Delete an unassigned public IP address", "Microsoft.Network/publicIPAddresses", "2024-05-01"),
         **{kind: (IDLE[kind][0], IN_USE[kind], IDLE[kind][3], IDLE[kind][2], IDLE[kind][1]) for kind in ("nic", "nat", "lb", "pe", "snapshot")},
         "disk": ({"diskState": "Unattached"}, DISK_USES, "Delete an unattached managed disk", "Microsoft.Compute/disks", "2024-03-02")}
# The two kinds that hold data, which a delete loses for good: their words say that no copy is made first.
HOLD_DATA = ("disk", "snapshot")


def real(kind: str, properties: dict | None = None, name: str | None = None, group: str = REAL_GROUP, subscription: str = REAL_SUB) -> dict:
    """A resource of the owner's as Azure shows it: no tag of the planting and no name of it."""
    name = name or f"orphan-{kind}-1"
    return fs.simple(kind, name, tags={"team": "blue"}, properties=KINDS[kind][0] if properties is None else properties, id=fs.rid(kind, name, group, subscription))


def sentences(plan) -> str:
    return " ".join((plan.title, plan.what_changes, plan.could_go_wrong, plan.undo, plan.evidence_level))


class LaterArm(fs.Arm):
    """Azure as the providers answer a delete (Learn, Private Endpoints - Delete: 200, 202 with Location and Retry-After, or 204): 202, with the address of the operation under the subscription's
    locations of the resource's own provider in one header, and the resource gone after the next read."""

    def __init__(self, header: str = "Azure-AsyncOperation") -> None:
        super().__init__()
        self.header = header

    def write(self, method: str, key: str, body):
        if method == "DELETE" and key in self.resources:
            self.effects[key] = fs.Effect(self.reads_before_effect, lambda found: None)
            provider = re.search(r"/providers/([^/]+)/", key).group(1)
            return 202, {"Retry-After": "1", self.header: f"https://management.azure.com/subscriptions/{REAL_SUB}/providers/{provider}/locations/swedencentral/operations/op-1?api-version=2026-01-01"}, b""
        return super().write(method, key, body)


class Owned:
    """The loop around the family: a store, the approvals with a reader that may read the real group, the services of the one request that an approval makes, and the fake Azure."""

    def __init__(self, listed=(REAL,), arm: fs.Arm | None = None) -> None:
        self.clock = fs.Clock()
        self.store = MemoryStore(clock=self.clock)
        self.arm = arm or fs.Arm()
        self.settings = ApprovalSettings(change_scopes=SCOPES, real_change_scopes=tuple(listed))
        self.sleeps: list[float] = []
        self.person_tokens: list[str] = []
        self.regroup(listed)

    def regroup(self, listed) -> None:
        """The owner lists other groups: the settings, the reader and the approvals are made again, over the same records."""
        self.settings = replace(self.settings, real_change_scopes=tuple(listed))
        self.reader = Azure(self.client(read_calls(SCOPES, tuple(listed))), lambda resource: "reader-token")
        self.approvals = Approvals(self.store, self.settings, self.clock, reader=self.reader)

    def client(self, patterns) -> Client:
        return Client(patterns, lambda text: text, transport=self.arm.transport, sleep=lambda seconds: None, monotonic=lambda: 0.0)

    def services(self, plan, token: str = "person-token") -> RunnerServices:
        """What the sign-in's code builds for the approved plan: the client of the one request."""
        client = calls.one_delete(plan.resource_id, self.settings.gates, lambda text: text, transport=self.arm.transport, sleep=lambda seconds: None, monotonic=lambda: 0.0)
        return RunnerServices(self.store, client, lambda resource: (self.person_tokens.append(token), token)[1], self.settings, clock=self.clock, sleep=self.sleeps.append)

    @staticmethod
    def lead(resource: dict, kind: str, detector: str = "investigation", facts: dict | None = None) -> Lead:
        found = {brief_mod.IMPACT: DIGEST} if facts is None and kind == "pe" else dict(facts or {})  # a private endpoint comes with its digest, as a Watch keeps it: `facts` says otherwise
        return Lead(detector=detector, resource_id=resource["id"], resource_type=fs.KINDS[kind][2], name=resource["name"], resource_group=REAL_GROUP, subscription_id=REAL_SUB,
                    location=fs.REGION, tags=dict(resource.get("tags") or {}), managed_by="", facts=found, age_days=60, cost_usd_30d=12.0)

    def case(self, lead: Lead, status: str = "proposed", **more) -> CaseRecord:
        values = dict(case_id="k" + lead.lead_id, resource_id=lead.resource_id, resource_name=lead.name, resource_type=lead.resource_type, resource_group=lead.resource_group,
                      subscription_id=lead.subscription_id, detector=lead.detector, run_id="r1", status=status, recommendation="delete", confidence=0.9, cost_usd_30d=12.0,
                      saving_usd_month=12.0, summary="the model said so", facts=lead.facts, updated_at=stamp(NOW), first_seen_at=stamp(NOW), owner={"lookedUp": True, "automatedAt": ""})
        values.update(more)
        case = CaseRecord(**values)
        self.store.case_put(case)
        return case

    def plan(self, resource: dict, kind: str, detector: str = "investigation", facts: dict | None = None):
        lead = self.lead(resource, kind, detector, facts)
        return self.approvals.create(self.case(lead), lead, (OID,))

    def plan_for(self, resource: dict, kind: str, detector: str = "investigation", facts: dict | None = None):
        lead = self.lead(resource, kind, detector, facts)
        return self.approvals.plan_for(self.case(lead), lead, (OID,))

    def approve(self, plan):
        checked, refusal = self.approvals.check_approve(APPROVER, plan.plan_id, plan.code)
        assert refusal is None, refusal
        result, action = self.approvals.record_approval(APPROVER, checked, "")
        assert result.kind == "recorded", result
        return action

    def run(self, plan):
        self.approve(plan)
        return execute(self.services(plan), self.store.action_get(plan.plan_id), approved_digest=plan.digest)

    def state(self, plan):
        return self.store.plan_get(plan.plan_id).state, self.store.action_get(plan.plan_id).state, self.store.case_get(plan.case_id).status

    def url(self, resource: dict, kind: str) -> str:
        return f"https://management.azure.com{resource['id']}?api-version={KINDS[kind][4]}"


class OnlyWhenTheLineIsOpen(unittest.TestCase):
    """The tests of a family that changes real resources run with the owner's line for deletes on, in memory, for the time of each test."""

    def setUp(self):
        patcher = mock.patch(LINE, True)
        patcher.start()
        self.addCleanup(patcher.stop)


class TheOwnersLineForDeletes(unittest.TestCase):
    def test_it_is_true_since_the_owner_ordered_the_merge_and_the_line_and_its_comment_say_that_only_the_owner_may_change_it(self):
        with mock.patch(LINE, False):
            self.assertIs(gates_module.REAL_DELETES_ALLOWED, False)
        self.assertIs(gates_module.REAL_DELETES_ALLOWED, True)
        self.assertEqual([line for line in GATES_SOURCE.splitlines() if line.startswith("REAL_DELETES_ALLOWED")], ["REAL_DELETES_ALLOWED = True"])
        comment = GATES_SOURCE.split("REAL_DELETES_ALLOWED = True")[0].rsplit("\n\n", 1)[-1]
        for text in ("ONLY THE OWNER MAY CHANGE THIS LINE", "in a pull request that he reviews himself", "It is not a setting", "no environment variable reaches it", "no real resource can be deleted",
                     "the list of groups is empty none can", "a disk and a snapshot hold data that a delete loses for good", "It was False until 2026-12-02", "You need to merge. I don't do that.",
                     "A test pins it True, and pins this comment"):
            self.assertIn(text, " ".join(part.strip("# ") for part in comment.splitlines()))

    def test_no_other_module_no_setting_no_template_and_no_workflow_can_reach_it(self):
        users = sorted(path.relative_to(APP_ROOT).as_posix() for path in (APP_ROOT / "cases").rglob("*.py") if "REAL_DELETES_ALLOWED" in path.read_text(encoding="utf-8"))
        self.assertEqual(users, ["cases/families/gates.py"])
        for folder, pattern in (("environment", "**/*"), (".github", "**/*"), ("tools", "*.py")):
            for path in (REPO_ROOT / folder).glob(pattern):
                if path.is_file() and path.suffix in (".bicep", ".json", ".yml", ".yaml", ".py", ".sh", ".md") and "tests" not in path.parts:
                    self.assertNotIn("REAL_DELETES_ALLOWED", path.read_text(encoding="utf-8", errors="ignore"), path.as_posix())

    def test_the_line_and_the_list_are_its_two_gates_and_the_line_for_numbers_opens_nothing_here(self):
        gates = Gates(SCOPES, real_scopes=(REAL,))
        with mock.patch(LINE, False):
            self.assertEqual(gates.why_not_real_delete(REAL_SUB, REAL_GROUP), "delete-off", "listed, and the owner's line for deletes is off: nothing real can be deleted")
            with mock.patch(OTHER_LINE, True):
                self.assertEqual(gates.why_not_real_delete(REAL_SUB, REAL_GROUP), "delete-off", "the line for numbers does not open the line for deletes")
        with mock.patch(LINE, True):
            self.assertIsNone(gates.why_not_real_delete(REAL_SUB, REAL_GROUP))
            with mock.patch(OTHER_LINE, False):
                self.assertIsNone(gates.why_not_real_delete(REAL_SUB, REAL_GROUP), "nor does it need that line")
                self.assertEqual(gates.why_not_real(REAL_SUB, REAL_GROUP), "switch-off")
            self.assertEqual(gates.why_not_real_delete(REAL_SUB, "another-group"), "outside")
            self.assertEqual(gates.why_not_real_delete(fs.OTHER_SUB, REAL_GROUP), "outside", "the same name in another subscription is not it")
            self.assertEqual(Gates(SCOPES).why_not_real_delete(REAL_SUB, REAL_GROUP), "outside", "no list, no real delete")
            self.assertEqual(gates.why_not_real_delete(fs.SUB, fs.GROUP), "outside", "a group of Meternaut's own is not a real one")


class WhileTheLineIsClosed(unittest.TestCase):
    """The line is turned off in memory for these tests, so that they hold whatever the repository has: what a closed line does is true on the day that the owner closes it again."""

    def setUp(self):
        patcher = mock.patch(LINE, False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_finding_that_asks_to_delete_gets_a_request_that_says_why_meternaut_cannot_and_nothing_is_read(self):
        world = Owned()
        plan = world.plan_for(world.arm.add(real("pe")), "pe")
        self.assertEqual((plan.family, plan.state, plan.preconditions[proposals.CANNOT_KEY]), ("advise", "open", "delete-off"))
        self.assertEqual(world.arm.calls, [], "a closed gate needs no read of the owner's resource")
        said = brief_mod.advice_words(world.store.case_get(plan.case_id), plan)[0]
        self.assertEqual(said, brief_mod.ADVICE_CANNOT.format(why=f" {proposals.CANNOT['delete-off']}"))
        self.assertNotIn("only lowers a count", said)

    def test_a_group_that_is_not_listed_is_said_to_be_outside_with_no_read_either(self):
        world = Owned(listed=())
        plan = world.plan_for(world.arm.add(real("pe")), "pe")
        self.assertEqual((plan.family, plan.preconditions[proposals.CANNOT_KEY]), ("advise", "outside"))
        self.assertEqual(world.arm.calls, [])

    def test_the_client_of_one_delete_holds_no_address_to_delete_and_the_sentence_of_what_meternaut_changes_does_not_name_the_family(self):
        world = Owned()
        resource = world.arm.add(real("pe"))
        client = calls.one_delete(resource["id"], world.settings.gates, lambda text: text, transport=world.arm.transport)
        self.assertIsNone(client.delete_url)
        with self.assertRaises(Refused):
            client.request("DELETE", world.url(resource, "pe"))
        self.assertEqual(world.arm.calls, [])
        self.assertNotIn(registry.get(UNUSED).summary, registry.acts_on("meternaut-planted", SCOPES, (REAL,)))


class WhenTheOwnerHasOpenedTheLine(OnlyWhenTheLineIsOpen):
    def test_an_idle_resource_of_each_kind_gets_a_plan_in_its_own_words_with_no_word_of_the_planting(self):
        for kind, (properties, uses, title, path, version) in KINDS.items():
            with self.subTest(kind):
                world = Owned()
                plan = world.plan(world.arm.add(real(kind)), kind)
                self.assertEqual((plan.family, plan.state, plan.title), (UNUSED, "open", f"{title} in resource group {REAL_GROUP}"))
                self.assertEqual(plan.target, {})
                self.assertEqual(plan.preconditions, {"family": UNUSED, "resourceType": fs.KINDS[kind][2], "resourceGroup": REAL_GROUP})
                said = sentences(plan)
                for planting in ("planted", "test tag", "meternaut-planted"):
                    self.assertNotIn(planting, said.lower(), planting)
                for text in ("The resource is read again before the delete, and the delete goes on only if", "management lock", "do-not-touch", "still in this resource group"):
                    self.assertIn(text, plan.what_changes)
                self.assertTrue(plan.what_changes.startswith("Deletes the "), plan.what_changes)
                self.assertNotIn("permissions", plan.what_changes)
                self.assertEqual(world.store.case_get(plan.case_id).status, "awaiting_ok")
                self.assertTrue(plan_digest.sealed(plan).digest == plan.digest, "the digest binds every field of the plan")

    def test_a_resource_that_something_uses_gets_no_plan_and_the_request_that_asks_says_so(self):
        for kind, (properties, uses, title, path, version) in KINDS.items():
            for state in uses:
                with self.subTest(kind=kind, use=state):
                    world = Owned()
                    asked = world.plan_for(world.arm.add(real(kind, state)), kind)
                    self.assertEqual((asked.family, asked.preconditions[proposals.CANNOT_KEY]), ("advise", "in-use"))

    def test_the_call_of_each_kind_is_one_delete_with_the_api_version_of_learn_and_with_the_approvers_token(self):
        for kind, (properties, uses, title, path, version) in KINDS.items():
            with self.subTest(kind):
                world = Owned()
                resource = world.arm.add(real(kind))
                plan = world.plan(resource, kind)
                done = world.run(plan)
                self.assertEqual((done.kind, done.action.state), ("ran", "done"), done.action.result)
                (delete,) = [(m, u) for m, u in world.arm.calls if m == "DELETE"]
                self.assertEqual(delete[1], f"https://management.azure.com/subscriptions/{REAL_SUB}/resourceGroups/{REAL_GROUP}/providers/{path}/{resource['name']}?api-version={version}")
                index = world.arm.calls.index(delete)
                self.assertEqual((world.arm.bodies[index], world.arm.headers[index]["Authorization"]), (None, "Bearer person-token"))
                self.assertEqual(world.arm.headers[index]["x-ms-correlation-request-id"], done.action.correlation_id)
                self.assertEqual(done.action.result, "Deleted. Azure no longer lists the resource.")
                self.assertNotIn(resource["id"].lower(), world.arm.resources)
                self.assertEqual(world.state(plan), ("consumed", "done", "done"))

    def test_a_delete_that_azure_carries_out_later_is_followed_with_the_approvers_token_on_the_status_address_of_its_provider(self):
        for kind, (properties, uses, title, path, version) in KINDS.items():
            for header in ("Azure-AsyncOperation", "Location"):
                with self.subTest(kind=kind, header=header):
                    arm = LaterArm(header)
                    world = Owned(arm=arm)
                    resource = arm.add(real(kind))
                    done = world.run(world.plan(resource, kind))
                    self.assertEqual((done.kind, done.action.state), ("ran", "done"), done.action.result)
                    self.assertGreaterEqual(arm.operation_looks, 1, "the status of the operation was read")
                    self.assertEqual(len(arm.writes()), 1, "one DELETE and no other write")
                    self.assertNotIn(resource["id"].lower(), arm.resources)
                    self.assertEqual(set(world.person_tokens), {"person-token"})

    def test_the_line_for_numbers_is_not_needed(self):
        with mock.patch(OTHER_LINE, False):
            world = Owned()
            plan = world.plan(world.arm.add(real("nat")), "nat")
            self.assertEqual(world.run(plan).action.state, "done")

    def test_a_lead_of_an_older_detector_for_one_of_these_kinds_leads_to_the_family_as_well_and_only_for_a_delete(self):
        names = lambda detector, kind, rec="delete": [family.name for family in registry.candidates(detector, fs.KINDS[kind][2], rec)]  # noqa: E731
        self.assertEqual(names("orphan-private-endpoint", "pe"), [UNUSED])
        self.assertEqual(names("orphan-public-ip", "ip"), ["delete-public-ip", UNUSED], "the planted family keeps its place before the family of real resources")
        self.assertEqual(names("orphan-private-endpoint", "vm"), [])
        self.assertEqual(names("orphan-private-endpoint", "pe", "change"), [])

    def test_a_disk_and_a_snapshot_are_deleted_like_the_other_kinds_each_with_its_reader(self):
        deleted = {kind.type for kind in registry.get(UNUSED).kinds}
        self.assertEqual(deleted, {fs.KINDS[kind][2] for kind in KINDS})
        self.assertEqual(deleted, {call.kind.type for call in calls.DELETES}, "every delete that the app can make is one that this family may make in a real group")
        self.assertEqual(set(READERS), deleted, "every kind that it deletes has its reader, and no other")
        names = lambda detector, kind: [family.name for family in registry.candidates(detector, fs.KINDS[kind][2], "delete")]  # noqa: E731
        self.assertEqual(names("orphan-managed-disk", "disk"), ["delete-disk", UNUSED], "the planted family keeps its place before the family of real resources")
        self.assertEqual(names("investigation", "disk"), ["delete-disk", UNUSED])
        self.assertEqual(names("investigation", "snapshot"), ["delete-idle-resource", UNUSED])

    def test_a_disk_that_a_machine_manages_is_not_deleted_even_when_azure_shows_it_unattached(self):
        world = Owned()
        machine = fs.rid("vm", "vm-1", REAL_GROUP, REAL_SUB)
        resource = world.arm.add(fs.simple("disk", "orphan-disk-1", tags={}, properties={"diskState": "Unattached"}, id=fs.rid("disk", "orphan-disk-1", REAL_GROUP, REAL_SUB), managedBy=machine))
        asked = world.plan_for(resource, "disk")
        self.assertEqual((asked.family, asked.preconditions[proposals.CANNOT_KEY]), ("advise", "in-use"))

    def test_a_resource_in_a_group_of_meternauts_own_is_never_one_of_these(self):
        world = Owned(listed=(ChangeScope(fs.SUB, fs.GROUP),))
        resource = world.arm.add(fs.simple("pe", tags={}, properties=IDLE["pe"][0]))
        lead = replace(world.lead(resource, "pe"), resource_group=fs.GROUP, subscription_id=fs.SUB)
        self.assertIsNone(world.approvals.create(world.case(lead), lead, (OID,)), "the gate of the planted families holds it, and the real family is never offered it")
        self.assertEqual(world.arm.writes(), [])


class TheRecheckRightBeforeTheDelete(OnlyWhenTheLineIsOpen):
    def setUp(self):
        super().setUp()
        self.world = Owned()
        self.resource = self.world.arm.add(real("pe"))
        self.plan = self.world.plan(self.resource, "pe")

    def stopped(self, why: str, plan=None):
        done = self.world.run(plan or self.plan)
        self.assertEqual((done.kind, done.action.state), ("stopped", "withdrawn"), done.action.result)
        self.assertIn(why, done.action.result)
        self.assertEqual(self.world.arm.writes(), [], "nothing was deleted")
        self.assertEqual(self.world.state(plan or self.plan), ("open", "withdrawn", "awaiting_ok"), "a refusal before the change leaves the request open")

    def test_it_stops_when_something_uses_the_resource_by_then(self):
        for state in IN_USE["pe"]:
            with self.subTest(state):
                self.setUp()
                self.resource["properties"] = dict(state)
                self.stopped("shows no connection to judge" if not state else "is not Disconnected")

    def test_it_stops_on_a_lock_of_the_resource_or_of_its_group(self):
        self.world.arm.locks[self.resource["id"].lower()] = [{"name": "keep"}]
        self.stopped("management lock")
        self.setUp()
        self.world.arm.locks[f"/subscriptions/{REAL_SUB}/resourcegroups/{REAL_GROUP}".lower()] = [{"name": "keep"}]
        self.stopped("management lock")

    def test_it_stops_on_a_note_of_a_person_that_the_resource_is_do_not_touch(self):
        self.world.store.note_put(NoteRecord(note_id="n", oid=OID, kind="do_not_touch", text="no", scope_resource_id=self.resource["id"], expires_at="2099-01-01T00:00:00Z"))
        self.stopped("do-not-touch")

    def test_it_stops_when_the_owner_closes_the_line_or_takes_the_group_off_the_list_after_the_approval(self):
        with mock.patch(LINE, False):
            self.stopped("the owner has not allowed Meternaut to delete real resources")
        self.setUp()
        self.world.regroup(())
        self.stopped("not in a resource group on the owner's list")

    def test_it_stops_on_a_plan_that_does_not_fit_the_resource_that_it_names(self):
        for field, value in (("resourceGroup", "elsewhere"), ("resourceType", "microsoft.network/natgateways"), ("family", "delete-idle-resource")):
            with self.subTest(field):
                self.setUp()
                plan = plan_digest.sealed(replace(self.plan, preconditions={**self.plan.preconditions, field: value}))
                self.world.store.plan_put(plan)
                self.stopped("do not fit the resource", plan)

    def test_a_delete_that_azure_refuses_changes_nothing_and_says_so(self):
        self.world.arm.write_answers.append((403, {}, b'{"error":{"code":"AuthorizationFailed","message":"no right"}}'))
        done = self.world.run(self.plan)
        self.assertEqual(done.action.state, "failed")
        self.assertIn("your account has no right", done.action.result)
        self.assertIn(self.resource["id"].lower(), self.world.arm.resources)


class TheClientOfTheOneDelete(OnlyWhenTheLineIsOpen):
    def setUp(self):
        super().setUp()
        self.world = Owned()
        self.resource = self.world.arm.add(real("pe"))
        self.plan = self.world.plan(self.resource, "pe")
        self.client = calls.one_delete(self.resource["id"], self.world.settings.gates, lambda text: text, transport=self.world.arm.transport, sleep=lambda s: None, monotonic=lambda: 0.0)
        self.world.arm.calls.clear()
        self.url = self.world.url(self.resource, "pe")

    def refuse(self, method, url):
        before = len(self.world.arm.calls)
        with self.assertRaises(Refused):
            self.client.request(method, url)
        self.assertEqual(len(self.world.arm.calls), before, f"{method} {url} was refused before it was sent")

    def test_it_makes_the_one_delete_and_the_reads_of_the_real_group_and_nothing_else(self):
        self.client.request("DELETE", self.url)
        self.assertEqual(self.world.arm.writes(), [("DELETE", self.url)])
        self.client.request("GET", self.url)
        self.client.request("GET", f"https://management.azure.com{self.resource['id']}/providers/Microsoft.Authorization/locks?api-version=2016-09-01")

    def test_a_delete_of_another_resource_group_subscription_name_kind_or_version_is_refused_before_it_is_sent(self):
        base = f"https://management.azure.com/subscriptions/{REAL_SUB}/resourceGroups/{REAL_GROUP}/providers/Microsoft.Network"
        name = self.resource["name"]
        for url in (f"{base}/privateEndpoints/another?api-version=2026-01-01", f"{base}/natGateways/{name}?api-version=2026-01-01",
                    f"https://management.azure.com/subscriptions/{REAL_SUB}/resourceGroups/another/providers/Microsoft.Network/privateEndpoints/{name}?api-version=2026-01-01",
                    f"https://management.azure.com/subscriptions/{fs.OTHER_SUB}/resourceGroups/{REAL_GROUP}/providers/Microsoft.Network/privateEndpoints/{name}?api-version=2026-01-01",
                    f"https://management.azure.com/subscriptions/{REAL_SUB}/resourceGroups/{REAL_GROUP}/providers/Microsoft.Compute/disks/{name}?api-version=2024-03-02",
                    self.url.replace("2026-01-01", "2023-11-01"), self.url + "&x=1", self.url.split("?")[0], self.url.upper(), self.url.replace("https:", "http:"),
                    self.url.replace("management.azure.com", "example.test"), self.url.replace(f"/{name}?", f"/{name}/../another?"), self.url + "#x",
                    self.url.replace(f"/{name}?", f"/{name}/providers/Microsoft.Authorization/locks?")):
            with self.subTest(url):
                self.refuse("DELETE", url)

    def test_every_other_method_is_refused_even_on_the_same_address(self):
        for method in ("PUT", "POST", "PATCH", "HEAD", "delete"):
            with self.subTest(method):
                self.refuse(method, self.url)

    def test_a_read_outside_the_real_groups_is_refused(self):
        self.refuse("GET", f"https://management.azure.com/subscriptions/{fs.SUB}/resourceGroups/{fs.GROUP}/providers/Microsoft.Network/privateEndpoints/x?api-version=2026-01-01")
        self.refuse("GET", f"https://management.azure.com/subscriptions/{REAL_SUB}/resourceGroups/other/providers/Microsoft.Network/privateEndpoints/x?api-version=2026-01-01")

    def test_it_makes_no_delete_for_an_id_that_is_not_in_a_real_group_or_of_a_kind_that_the_family_deletes(self):
        gates = self.world.settings.gates
        for resource_id in ("", self.resource["id"] + "/child/x", self.resource["id"].replace(REAL_GROUP, "elsewhere"), fs.rid("pe"), fs.rid("vm", "x", REAL_GROUP, REAL_SUB), fs.rid("p2s", "x", REAL_GROUP, REAL_SUB),
                            fs.rid("pe", "x", "elsewhere", REAL_SUB)):
            with self.subTest(resource_id):
                self.assertIsNone(calls.one_delete(resource_id, gates, lambda text: text).delete_url)

    def test_its_list_holds_reads_only_and_the_static_clients_gain_no_real_group(self):
        self.assertEqual({method for method, _ in self.client.allowed}, {"GET"})
        with self.assertRaises(ValueError):
            calls.OneDelete(None, (("DELETE", re.compile("x")),), lambda text: text)
        from cases.runner import change_calls
        text = "".join(pattern.pattern for _, pattern in change_calls(SCOPES))
        self.assertNotIn(REAL_SUB, text)
        self.assertEqual(len(calls.WRITES), 11, "the named writes are as they were")


class WhenAFindingIsAskedAboutBeforeAndAfterTheLineOpens(OnlyWhenTheLineIsOpen):
    def test_a_request_that_asks_is_taken_back_for_the_change_when_the_line_opens_and_back_again_when_it_closes(self):
        world = Owned()
        resource = world.arm.add(real("pe"))
        with mock.patch(LINE, False):
            asked = world.plan_for(resource, "pe")
        self.assertEqual((asked.family, asked.preconditions[proposals.CANNOT_KEY]), ("advise", "delete-off"))
        [(taken, change, case)] = world.approvals.upgrade((OID,))
        self.assertEqual((taken.plan_id, taken.state, taken.preconditions["takenBack"], change.family, change.state), (asked.plan_id, "expired", "upgraded", UNUSED, "open"))
        self.assertEqual((world.store.case_get(case.case_id).status, world.store.case_get(case.case_id).plan_id), ("awaiting_ok", change.plan_id))
        self.assertEqual(world.approvals.upgrade((OID,)), [], "a request of the change that still holds is left alone")
        with mock.patch(LINE, False):
            [(back, again, _)] = world.approvals.upgrade((OID,))
        self.assertEqual((back.plan_id, back.preconditions["takenBack"], again.family, again.preconditions[proposals.CANNOT_KEY]), (change.plan_id, "changed", "advise", "delete-off"))

    def test_a_request_of_the_change_is_taken_back_when_something_uses_the_resource_and_never_when_azure_cannot_be_read(self):
        world = Owned()
        resource = world.arm.add(real("pe"))
        plan = world.plan(resource, "pe")
        world.arm.read_status = 500
        self.assertEqual(world.approvals.upgrade((OID,)), [], "a failed read takes nothing back")
        self.assertEqual(world.store.plan_get(plan.plan_id).state, "open")
        world.arm.read_status = 200
        resource["properties"] = {"privateLinkServiceConnections": [{"properties": {"privateLinkServiceConnectionState": {"status": "Approved"}}}]}
        [(back, again, _)] = world.approvals.upgrade((OID,))
        self.assertEqual((back.preconditions["takenBack"], again.family, again.preconditions[proposals.CANNOT_KEY]), ("changed", "advise", "in-use"))

    def test_a_request_that_a_person_answered_is_never_touched(self):
        world = Owned()
        resource = world.arm.add(real("pe"))
        with mock.patch(LINE, False):
            asked = world.plan_for(resource, "pe")
        world.store.decision_put(DecisionRecord(asked.plan_id, OID, "Tino", "ask", stamp(NOW), asked.code, note="is it used?"))
        self.assertEqual(world.approvals.upgrade((OID,)), [], "a person's note is on it: Meternaut does not turn it into another request under their hands")
        self.assertEqual(world.store.plan_get(asked.plan_id).state, "open")


class WhenAPersonAnsweredWorthActingOnBeforeTheChangeCouldBeMade(OnlyWhenTheLineIsOpen):
    """"Worth acting on" says "show me what to do". When the delete can be made after it, a request to approve it follows (Approvals.reoffer), once."""

    def answered(self, world, kind="pe"):
        """A request that only asked (the line was closed when it was made), answered "worth acting on" by a person."""
        resource = world.arm.add(real(kind))
        with mock.patch(LINE, False):
            asked = world.plan_for(resource, kind)
        self.assertEqual((asked.family, asked.preconditions[proposals.CANNOT_KEY]), ("advise", "delete-off"))
        result = world.approvals.decide(APPROVER, asked.plan_id, "approve", asked.code, world.store.nonce_new(OID, asked.plan_id))
        self.assertEqual(result.kind, "acknowledged", result.message)
        return resource, asked

    def test_a_request_that_was_answered_gets_the_request_of_the_change_once_and_the_change_can_be_made(self):
        for kind in KINDS:
            with self.subTest(kind):
                world = Owned()
                resource, asked = self.answered(world, kind)
                [(old, change, case)] = world.approvals.reoffer((OID,))
                self.assertEqual((old.plan_id, change.family, change.state, change.approvers), (asked.plan_id, UNUSED, "open", (OID,)))
                self.assertEqual((world.store.case_get(case.case_id).status, world.store.case_get(case.case_id).plan_id), ("awaiting_ok", change.plan_id))
                kept = world.store.plan_get(asked.plan_id)
                self.assertEqual((kept.state, kept.preconditions["reoffered"]), ("consumed", change.plan_id), "the answer stands and says that the request was made")
                self.assertEqual([d.decision for d in world.store.decisions_of_plan(asked.plan_id)], ["approve"])
                self.assertEqual(world.approvals.reoffer((OID,)), [], "it is made once")
                done = world.run(change)
                self.assertEqual((done.kind, done.action.state), ("ran", "done"), done.action.result)
                self.assertNotIn(resource["id"].lower(), world.arm.resources)

    def test_nothing_is_made_while_the_change_cannot_be_made_and_nothing_is_kept_so_the_next_try_works(self):
        world = Owned()
        resource, asked = self.answered(world)
        with mock.patch(LINE, False):
            self.assertEqual(world.approvals.reoffer((OID,)), [], "the owner's line is off")
        world.regroup(())
        self.assertEqual(world.approvals.reoffer((OID,)), [], "the group is not listed")
        world.regroup((REAL,))
        world.arm.read_status = 500
        self.assertEqual(world.approvals.reoffer((OID,)), [], "Azure cannot be read")
        world.arm.read_status = 200
        resource["properties"] = dict(IN_USE["pe"][0])
        self.assertEqual(world.approvals.reoffer((OID,)), [], "something uses the resource now")
        self.assertEqual(world.approvals.reoffer(()), [], "nobody can approve")
        self.assertNotIn("reoffered", world.store.plan_get(asked.plan_id).preconditions)
        resource["properties"] = dict(IDLE["pe"][0])
        self.assertEqual(len(world.approvals.reoffer((OID,))), 1, "when it holds, the next try makes it")

    def test_an_answer_that_is_not_worth_acting_on_or_is_old_or_has_no_resource_any_more_is_not_asked_again(self):
        world = Owned()
        resource = world.arm.add(real("pe"))
        with mock.patch(LINE, False):
            asked = world.plan_for(resource, "pe")
        self.assertEqual(world.approvals.reoffer((OID,)), [], "nobody answered it: the request that asks is upgraded in place (upgrade), not made again")
        declined = world.approvals.decide(APPROVER, asked.plan_id, "decline", asked.code, world.store.nonce_new(OID, asked.plan_id), reason="still-needed")
        self.assertEqual(declined.kind, "declined")
        self.assertEqual(world.approvals.reoffer((OID,)), [], "not worth it")
        later = Owned()
        self.answered(later)
        later.clock.advance(days=follow.FOLLOW_DAYS + 1)
        self.assertEqual(later.approvals.reoffer((OID,)), [], "answered too long ago")
        gone = Owned()
        found, _ = self.answered(gone)
        del gone.arm.resources[found["id"].lower()]
        self.assertEqual(gone.approvals.reoffer((OID,)), [], "the resource is not in Azure any more")

    def test_advice_that_asked_for_a_look_closer_gets_the_request_of_the_delete_too_and_what_the_ai_recommended_stays(self):
        world = Owned()
        resource = world.arm.add(real("pe"))
        lead = world.lead(resource, "pe")
        case = world.case(lead, recommendation="investigate")
        asked = world.approvals.plan_for(case, lead, (OID,))
        self.assertEqual(asked.family, "advise")
        self.assertEqual(world.approvals.upgrade((OID,)), [], "a look closer is not turned into a delete under a person's hands: nobody has answered yet")
        self.assertEqual(world.approvals.reoffer((OID,)), [], "nobody has answered yet")
        answer = world.approvals.decide(APPROVER, asked.plan_id, "approve", asked.code, world.store.nonce_new(OID, asked.plan_id))
        self.assertEqual(answer.kind, "acknowledged", answer.message)
        [(old, change, _)] = world.approvals.reoffer((OID,))
        self.assertEqual((old.plan_id, change.family, change.state), (asked.plan_id, UNUSED, "open"))
        self.assertEqual(world.store.case_get(case.case_id).recommendation, "investigate", "what the AI recommended stays as it was")
        self.assertEqual(world.approvals.upgrade((OID,)), [], "the request of the change that still holds is left alone")
        shown = brief_mod.build_brief(world.store.case_get(case.case_id), change, None, [], now=NOW, may_answer=True)
        self.assertEqual((shown.act, shown.destroys, shown.undo.reversible), ("Delete the private endpoint", True, False))
        resource["properties"] = dict(IN_USE["pe"][0])
        [(back, _, _)] = world.approvals.upgrade((OID,))
        self.assertEqual((back.plan_id, back.preconditions["takenBack"]), (change.plan_id, "changed"), "something uses it by now: the request of the delete is taken back")

    def test_the_page_of_the_answer_says_that_the_request_of_the_change_was_made_and_the_old_words_stay_otherwise(self):
        world = Owned()
        _, asked = self.answered(world)
        before = brief_mod.build_brief(world.store.case_get(asked.case_id), world.store.plan_get(asked.plan_id), None, world.store.decisions_of_plan(asked.plan_id), now=NOW).outcome
        self.assertNotIn(brief_mod.REOFFER_WORDS, before.lines)
        world.approvals.reoffer((OID,))
        after = brief_mod.build_brief(world.store.case_get(asked.case_id), world.store.plan_get(asked.plan_id), None, world.store.decisions_of_plan(asked.plan_id), now=NOW).outcome
        self.assertEqual(after.lines, (*before.lines, brief_mod.REOFFER_WORDS))
        self.assertEqual(after.title, before.title)


class ADeleteOfAKindThatHasACheckNeedsTheCheck(OnlyWhenTheLineIsOpen):
    """A private endpoint has a check of what depends on it (cases/impact.py). A Watch keeps its digest in the case, and a request to delete it is made only on a digest that was read lately and does not
    say that something uses the resource. The kinds that have no check are not held to it."""

    def digest(self, days_ago: int = 0, **more) -> dict:
        return {brief_mod.IMPACT: {**DIGEST, "readAt": stamp(NOW - dt.timedelta(days=days_ago)), **more}}

    def asked(self, facts):
        world = Owned()
        return world, world.plan_for(world.arm.add(real("pe")), "pe", facts=facts)

    def test_with_no_digest_nothing_is_made_but_a_request_that_says_why_and_a_kind_with_no_check_is_not_held_to_it(self):
        _, plan = self.asked({})
        self.assertEqual((plan.family, plan.preconditions[proposals.CANNOT_KEY]), ("advise", "impact"))
        self.assertIn("What depends on this resource has not been checked yet.", proposals.CANNOT["impact"])
        for kind in (kind for kind in KINDS if kind != "pe"):
            with self.subTest(kind):
                world = Owned()
                self.assertEqual(world.plan_for(world.arm.add(real(kind)), kind, facts={}).family, UNUSED, "no check of what depends on it exists for this kind")

    def test_a_digest_is_one_for_fourteen_days_and_not_after(self):
        self.assertEqual(brief_mod.IMPACT_FRESH_DAYS, 14)
        self.assertEqual(self.asked(self.digest(13))[1].family, UNUSED)
        _, stale = self.asked(self.digest(15))
        self.assertEqual((stale.family, stale.preconditions[proposals.CANNOT_KEY]), ("advise", "impact"))
        _, unread = self.asked({brief_mod.IMPACT: {**DIGEST, "readAt": ""}})
        self.assertEqual(unread.preconditions[proposals.CANNOT_KEY], "impact", "a digest that says no day is not one that was read lately")

    def test_a_check_that_could_not_read_everything_is_still_a_check_and_the_person_reads_what_it_could_not_read(self):
        _, plan = self.asked(self.digest(0, verdict="check", complete=False, unchecked=["its traffic (the read failed)"]))
        self.assertEqual(plan.family, UNUSED)

    def test_a_verdict_that_something_uses_the_resource_stops_the_delete_in_its_own_words(self):
        _, plan = self.asked(self.digest(0, verdict="keep"))
        self.assertEqual((plan.family, plan.preconditions[proposals.CANNOT_KEY]), ("advise", "impact-keep"))
        self.assertEqual(proposals.CANNOT["impact-keep"], "Something depends on this resource.")

    def test_an_open_request_is_kept_while_its_digest_is_renewed_and_taken_back_when_the_digest_says_that_something_uses_the_resource(self):
        world = Owned()
        plan = world.plan(world.arm.add(real("pe")), "pe")
        self.assertEqual(plan.family, UNUSED)

        def keep(facts):
            world.store.case_update(plan.case_id, lambda kept: replace(kept, facts=facts))

        keep({brief_mod.IMPACT: {**DIGEST, "readAt": stamp(NOW - dt.timedelta(days=20))}})
        self.assertEqual(world.approvals.upgrade((OID,)), [], "the digest is old, and the Watch reads it again: the request is not taken back for that")
        keep({})
        self.assertEqual(world.approvals.upgrade((OID,)), [], "nor for want of one")
        self.assertEqual(world.store.plan_get(plan.plan_id).state, "open")
        keep({brief_mod.IMPACT: {**DIGEST, "verdict": "keep"}})
        [(back, again, _)] = world.approvals.upgrade((OID,))
        self.assertEqual((back.plan_id, back.preconditions["takenBack"], again.family, again.preconditions[proposals.CANNOT_KEY]), (plan.plan_id, "changed", "advise", "impact-keep"))

    def test_the_request_of_the_change_shows_what_depends_on_the_resource_when_it_has_a_digest_and_nothing_when_it_has_none(self):
        world = Owned()
        plan = world.plan(world.arm.add(real("pe")), "pe")
        shown = brief_mod.build_brief(world.store.case_get(plan.case_id), plan, None, [], now=NOW, may_answer=True)
        self.assertEqual((shown.kind, shown.impact.verdict, shown.impact.reasons), ("change", "safe", ("The owner of the service removed the connection.",)))
        world = Owned()
        disk = world.plan(world.arm.add(real("disk")), "disk")
        self.assertIsNone(brief_mod.build_brief(world.store.case_get(disk.case_id), disk, None, [], now=NOW, may_answer=True).impact, "a finding that holds no digest says nothing of one")

    def gone(self, **more) -> dict:
        """The digest of a check that found the service gone and nothing connected: the check could not read everything (an endpoint that is disconnected has no address to search), so it says "check"."""
        return {brief_mod.IMPACT: {**DIGEST, "verdict": "check", "complete": False, "facts": {"service": "gone", "state": "disconnected", **more}}}

    def asking(self, facts, status="needs_human"):
        world = Owned()
        resource = world.arm.add(real("pe"))
        lead = world.lead(resource, "pe", facts=facts)
        case = world.case(lead, status=status, recommendation="investigate")
        return world, resource, case, world.approvals.plan_for(case, lead, (OID,))

    def test_advice_about_an_endpoint_whose_service_is_gone_becomes_the_request_of_the_delete_whether_or_not_the_ais_settled_it(self):
        for status in ("proposed", "needs_human"):
            with self.subTest(status):
                world, _, case, asked = self.asking(self.gone(), status)
                self.assertEqual(asked.family, "advise")
                [(taken, change, _)] = world.approvals.upgrade((OID,))
                self.assertEqual((taken.plan_id, taken.preconditions["takenBack"], change.family, change.state), (asked.plan_id, "upgraded", UNUSED, "open"))
                kept = world.store.case_get(case.case_id)
                self.assertEqual((kept.status, kept.plan_id, kept.recommendation), ("awaiting_ok", change.plan_id, "investigate"), "what the AI recommended stays as it was")
                self.assertEqual(world.approvals.upgrade((OID,)), [], "the request of the change that holds is left alone")

    def test_nothing_is_turned_into_a_delete_when_the_service_is_seen_when_something_is_connected_when_the_digest_is_old_or_when_a_person_wrote(self):
        old = {brief_mod.IMPACT: {**self.gone()[brief_mod.IMPACT], "readAt": stamp(NOW - dt.timedelta(days=15))}}
        for why, facts in (("the service is seen", self.gone(service="seen")), ("a connection is approved", self.gone(state="approved")), ("the digest is old", old), ("no digest", {})):
            with self.subTest(why):
                world, _, _, asked = self.asking(facts)
                self.assertEqual((asked.family, world.approvals.upgrade((OID,))), ("advise", []), "a finding that the AIs did not settle is for a person to decide first")
        world, _, _, asked = self.asking(self.gone())
        world.store.decision_put(DecisionRecord(asked.plan_id, OID, "Tino", "ask", stamp(NOW), asked.code, note="is it used?"))
        self.assertEqual(world.approvals.upgrade((OID,)), [], "a person's note is on it: Meternaut does not turn it into another request under their hands")

    def test_a_service_that_is_gone_does_not_outrank_what_azure_shows_now(self):
        world, resource, _, asked = self.asking(self.gone())
        resource["properties"] = dict(IN_USE["pe"][0])
        self.assertEqual(world.approvals.upgrade((OID,)), [], "something uses the resource now: the reader says so, and the request keeps asking")
        self.assertEqual(world.store.plan_get(asked.plan_id).preconditions[proposals.CANNOT_KEY], "in-use")


class WhatAPersonReadsOfTheRequest(OnlyWhenTheLineIsOpen):
    def test_the_button_says_what_it_deletes_and_is_red_and_the_page_asks_once_more(self):
        world = Owned()
        plan = world.plan(world.arm.add(real("pe")), "pe")
        b = brief_mod.build_brief(world.store.case_get(plan.case_id), plan, None, [], now=NOW, may_answer=True)
        self.assertEqual(words.act_of(plan, UNUSED), ("Delete the private endpoint", True))
        self.assertEqual((b.act, b.destroys, b.act_short, b.undo.reversible), ("Delete the private endpoint", True, "Delete it", False))
        self.assertEqual(b.headline, f"Delete the disconnected private endpoint {plan.resource_name} in group {REAL_GROUP}")
        self.assertIn("not locked and not marked do-not-touch", b.rechecked)
        self.assertNotIn("planted", f"{b.rechecked} {b.change} {b.risk.text}".lower())

    def test_every_key_of_the_table_that_this_family_makes_is_made_by_a_case_here_and_says_a_whole_sentence(self):
        made = {}
        with mock.patch(LINE, False):
            world = Owned()
            made["delete-off"] = world.plan_for(world.arm.add(real("pe")), "pe").preconditions[proposals.CANNOT_KEY]
        world = Owned()
        made["in-use"] = world.plan_for(world.arm.add(real("pe", IN_USE["pe"][0])), "pe").preconditions[proposals.CANNOT_KEY]
        world = Owned()
        made["impact"] = world.plan_for(world.arm.add(real("pe")), "pe", facts={}).preconditions[proposals.CANNOT_KEY]
        world = Owned()
        made["impact-keep"] = world.plan_for(world.arm.add(real("pe")), "pe", facts={brief_mod.IMPACT: {**DIGEST, "verdict": "keep"}}).preconditions[proposals.CANNOT_KEY]
        self.assertEqual(set(made), {"delete-off", "in-use", "impact", "impact-keep"})
        for key, found in made.items():
            self.assertEqual(found, key)
            sentence = proposals.CANNOT[key]
            self.assertTrue(sentence[:1].isupper() and sentence.endswith(".") and len(sentence.split()) >= 5, sentence)

    def test_the_sentence_of_what_meternaut_changes_names_the_family_only_while_its_line_is_on_and_a_group_is_listed(self):
        summary = registry.get(UNUSED).summary
        self.assertIn(summary, registry.acts_on("meternaut-planted", SCOPES, (REAL,)))
        self.assertNotIn(summary, registry.acts_on("meternaut-planted", SCOPES, ()))
        with mock.patch(LINE, False):
            self.assertNotIn(summary, registry.acts_on("meternaut-planted", SCOPES, (REAL,)))

    def test_a_disk_and_a_snapshot_say_that_the_data_is_lost_for_good_and_that_no_copy_is_made_first_and_the_other_kinds_do_not(self):
        for kind in KINDS:
            with self.subTest(kind):
                world = Owned()
                plan = world.plan(world.arm.add(real(kind)), kind)
                b = brief_mod.build_brief(world.store.case_get(plan.case_id), plan, None, [], now=NOW, may_answer=True)
                self.assertEqual((b.destroys, b.undo.reversible), (True, False))
                if kind in HOLD_DATA:
                    self.assertIn("No copy is made first.", plan.undo)
                    self.assertIn("lost for good", plan.undo)
                    self.assertIn("lost for good", b.undo.how)
                else:
                    self.assertNotIn("no copy", f"{plan.undo} {b.undo.how}".lower())

    def test_the_family_is_real_and_says_a_delete_that_loses_something_for_good(self):
        self.assertEqual((words.shown(UNUSED).real, words.shown(UNUSED).destroys, words.called_of(UNUSED)), (True, True, "delete"))


if __name__ == "__main__":
    unittest.main()

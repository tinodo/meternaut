"""The file that makes a deleted resource again, from the Watch to the page, the download, the card and the letter (cases/restore.py, cases/run.py `_keep_restores`, the page of a request).

Every name below is invented (AGENTS.md rule 17). No test touches the network.
"""
import dataclasses
import datetime as dt
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import support  # noqa: F401  (puts the app on the path)
from support import NOW
from test_cards import buttons_for, by_id
from test_impact import RUN_PE, Azure
from test_investigate import FakeFoundry, FakeToolbox, Harness, answer, finding, resource
from test_missing_data import ABSENT, ENDPOINTS, PE, endpoint_case
from test_run_loop import Moving, loop_for
from test_web_support import MAYA, NOW as WEB_NOW, STRANGER, SUB, TINO, Console, make_plan

from cases import brief, cards, letters, restore, run
from cases.http import HttpError
from cases.models import GROUP_FACT

SUBNET = f"/subscriptions/{SUB}/resourceGroups/rg-platform/providers/Microsoft.Network/virtualNetworks/vnet-1/subnets/snet-1"
SERVICE = f"/subscriptions/{SUB}/resourceGroups/rg-apim/providers/Microsoft.ApiManagement/service/apim-demo"
DISK_ID = f"/subscriptions/{SUB}/resourceGroups/rg-platform/providers/Microsoft.Compute/disks/disk-demo"
FILE = "restore-pe-apim-demo.bicep"
PE_FACTS = {"basis": "other", "proposal": "delete", "metrics": {}, "costUsd30d": 7.2, "finding": 1}


def pe_row(pe=PE, **more):
    return {"id": pe, "name": pe.rsplit("/", 1)[-1], "type": ENDPOINTS, "location": "swedencentral", "tags": {"SecurityControl": "Ignore"},
            "properties": {"subnet": {"id": SUBNET}, "privateLinkServiceConnections": [],
                           "manualPrivateLinkServiceConnections": [{"name": "c1", "properties": {"privateLinkServiceId": SERVICE, "groupIds": ["Gateway"],
                                                                                                   "privateLinkServiceConnectionState": {"status": "Disconnected"}}}]}, **more}


def disk_row():
    return {"id": DISK_ID, "name": "disk-demo", "type": "microsoft.compute/disks", "location": "westeurope", "tags": {}, "sku": {"name": "Premium_LRS"}, "properties": {"diskSizeGB": 32}}


def open_case(name="pe-apim-demo", resource_id=PE, **more):
    return endpoint_case(case_id=f"case-{name}", plan_id=f"plan-{name}", resource_id=resource_id, resource_name=name, **more)


def delete_plan(case, **more):
    more.setdefault("title", f"Delete the disconnected private endpoint {case.resource_name} in group rg-platform")
    return make_plan(plan_id=case.plan_id, case_id=case.case_id, family="delete-unused-resource", resource_id=case.resource_id, resource_name=case.resource_name,
                     resource_group=case.resource_group, state="open", preconditions={"family": "delete-unused-resource", "resourceType": case.resource_type, "resourceGroup": "rg-platform"}, **more)


class Graph:
    """Azure Resource Graph as the step reads it: the rows of the resources that a query names."""

    def __init__(self, *rows):
        self.rows = {row["id"]: row for row in rows}
        self.queries: list[str] = []
        self.fail = False

    def graph_many(self, subscriptions, query):
        self.queries.append(query)
        if self.fail:
            raise HttpError(500, "POST management.azure.com: 500 not now")
        return [row for key, row in self.rows.items() if f"'{key}'" in query]


class TheWatchKeepsTheFileThatMakesAResourceAgain(unittest.TestCase):
    def setUp(self):
        self.clock = Moving()
        self.extras = loop_for(self.clock)
        self.graph = Graph(pe_row())
        self.said: list[str] = []
        self.s = SimpleNamespace(extras=self.extras, arm=self.graph, settings=SimpleNamespace(subscriptions=[SUB]), clock=self.clock, redact=lambda text: text)

    def step(self):
        run._keep_restores(self.s, self.said.append)

    def kept(self, name="pe-apim-demo"):
        return self.extras.store.case_get(f"case-{name}").facts.get(restore.KEY)

    def test_a_finding_that_asks_to_delete_gets_the_file_in_its_facts_and_keeps_the_rest(self):
        case = open_case()
        self.extras.store.case_put(case)
        self.step()
        found = self.kept()
        self.assertEqual(restore.kept(found), found)
        self.assertEqual((found["file"], found["readAt"], found["data"]), (FILE, self.clock().strftime("%Y-%m-%d"), False))
        self.assertIn("resource restored 'Microsoft.Network/privateEndpoints@2024-05-01' = {", found["bicep"])
        self.assertEqual({key: value for key, value in self.extras.store.case_get(case.case_id).facts.items() if key != restore.KEY}, case.facts, "what the AIs saw is as it was")
        self.assertEqual(len(self.graph.queries), 1)
        self.assertIn(f"'{PE}'", self.graph.queries[0])
        self.assertEqual(self.said, ["the file that makes the resource again was read for 1 of 1 resources that a person is asked to delete"])

    def test_a_file_that_is_young_is_kept_and_one_of_a_week_is_read_again(self):
        self.extras.store.case_put(open_case())
        self.step()
        self.clock.advance(days=restore.AGE_DAYS - 1)
        self.step()
        self.assertEqual(len(self.graph.queries), 1, "six days old: nothing is read")
        self.clock.advance(days=1)
        self.step()
        self.assertEqual(len(self.graph.queries), 2)
        self.assertEqual(self.kept()["readAt"], self.clock().strftime("%Y-%m-%d"))

    def test_the_findings_with_an_open_request_to_delete_go_first_and_the_reads_are_cut_to_the_room_and_to_the_size_of_a_query(self):
        for name in ("a-one", "b-two", "c-three"):
            pe = f"{PE.rsplit('/', 1)[0]}/{name}"
            self.graph.rows[pe] = pe_row(pe)
            self.extras.store.case_put(open_case(name, pe))
        self.extras.store.plan_put(make_plan(plan_id="plan-c-three", case_id="case-c-three", family="delete-unused-resource", state="open"))
        with mock.patch.object(run, "RESTORE_READS", 1):
            self.step()
        self.assertEqual([name for name in ("a-one", "b-two", "c-three") if self.kept(name)], ["c-three"])
        with mock.patch.object(run, "RESTORE_READS", 2), mock.patch.object(run, "RESTORE_CHUNK", 1):
            self.graph.queries.clear()
            self.step()
        self.assertEqual([name for name in ("a-one", "b-two", "c-three") if self.kept(name)], ["a-one", "b-two", "c-three"])
        self.assertEqual(len(self.graph.queries), 2, "one query for each chunk of the room")

    def test_a_finding_that_is_no_deletion_no_one_resource_advisors_answered_no_or_of_a_kind_with_no_file_is_not_read(self):
        store = self.extras.store
        store.case_put(open_case("many", facts={**PE_FACTS, GROUP_FACT: {"count": 3}}))
        store.case_put(open_case("advisor", detector="advisor-cost"))
        store.case_put(open_case("said-no", status="declined"))
        store.case_put(open_case("a-snapshot", resource_id=DISK_ID.replace("disks/disk-demo", "snapshots/snap-1"), resource_type="microsoft.compute/snapshots"))
        store.case_put(open_case("not-an-id", resource_id="x"))
        store.case_put(open_case("a-change", recommendation="change", facts={"basis": "oversized", "proposal": "change"}))
        self.step()
        self.assertEqual((self.graph.queries, [self.kept(name) for name in ("many", "advisor", "said-no", "a-snapshot", "not-an-id", "a-change")]), ([], [None] * 6))
        self.assertEqual(self.said, [])

    def test_a_resource_that_azure_does_not_list_and_a_row_that_makes_no_file_say_so_and_leave_the_case_alone(self):
        self.graph.rows.clear()
        self.extras.store.case_put(open_case())
        self.step()
        self.assertEqual((self.kept(), self.said), (None, ["the file that makes the resource again was read for 0 of 1 resources that a person is asked to delete; 1 were not found"]))
        self.graph.rows[PE] = pe_row(location="")
        self.said.clear()
        self.step()
        self.assertEqual((self.kept(), self.said), (None, ["the file that makes the resource again was read for 0 of 1 resources that a person is asked to delete; 1 have no file"]))

    def test_a_read_that_fails_never_stops_the_step_and_says_why(self):
        self.extras.store.case_put(open_case())
        self.graph.fail = True
        self.step()
        self.assertIsNone(self.kept())
        self.assertEqual(self.said, ["the files that make the resources of the open requests again could not be read (HttpError: POST management.azure.com: 500 not now)"])

    def test_a_case_that_the_file_would_make_too_long_for_the_store_is_left_as_it_is(self):
        case = open_case()
        self.extras.store.case_put(case)
        with mock.patch.object(restore, "MAX_RECORD", len(case.to_json()) + 100):
            self.step()
        self.assertIsNone(self.kept())
        self.assertIn("1 were left as they are, because the file would make the record too long", self.said[0])

    def test_nothing_is_read_for_an_estate_with_no_subscription(self):
        self.extras.store.case_put(open_case())
        self.s.settings.subscriptions = []
        self.step()
        self.assertEqual((self.graph.queries, self.said), ([], []))


class TheInvestigationLeavesTheFileOfACaseAlone(unittest.TestCase):
    def test_a_case_that_a_search_writes_again_keeps_the_file_that_the_watch_read(self):
        clock = Moving()
        extras = loop_for(clock)
        azure = Azure(RUN_PE)

        def search():
            toolbox = FakeToolbox([resource(1, resource_id=RUN_PE, resource_type=ENDPOINTS, name="pe-apim-demo", resource_group="rg-platform", cost_usd_30d=70.0)], {"r1": ABSENT})
            h = Harness(FakeFoundry(answer(finding(handles=["r1"], basis="other", proposal="delete"))), toolbox, with_store=True, clock=clock, extras=extras)
            h.arm = h.s.arm = azure
            h.go()
            return h.store.cases_recent()

        (case,) = search()
        file = restore.restore_of(pe_row(RUN_PE), NOW)
        extras.store.case_update(case.case_id, lambda kept: dataclasses.replace(kept, facts={**kept.facts, restore.KEY: file}))
        clock.advance(days=1)
        (again,) = search()
        self.assertEqual(again.facts.get(restore.KEY), restore.kept(file))
        self.assertIn("impact", again.facts, "and the digest of the check is still kept as it was")


def shown(case, plan):
    """The brief of the request, and the console that holds it."""
    console = Console()
    console.store.case_put(case)
    console.store.plan_put(plan)
    return brief.build_brief(case, plan, now=WEB_NOW, may_answer=True), console


def with_file(row=None, **more):
    case = open_case(facts={**PE_FACTS, restore.KEY: restore.restore_of(row or pe_row(), NOW)}, **more)
    return case, delete_plan(case)


class TheRequestToDeleteSaysThatTheResourceCanBeMadeAgain(unittest.TestCase):
    def test_the_brief_says_so_in_its_undo_and_keeps_the_delete_a_change_that_cannot_be_undone(self):
        case, plan = with_file()
        b, _ = shown(case, plan)
        self.assertEqual((b.restore.file, b.restore.read, b.restore.data, b.again), (FILE, "2026-11-04", False, True))
        self.assertFalse(b.undo.reversible, "the delete itself is not undone: a request of this kind still asks twice")
        self.assertEqual(b.undo.how, "The private endpoint can be made again from the Bicep file below. The owner of the service has to approve the connection again. "
                                     "The DNS zone group of the endpoint is not part of this file, so its DNS records are not made again.")
        self.assertEqual(b.undo.short, "The private endpoint can be made again from the Bicep file on the request page.")

    def test_a_delete_that_has_no_file_says_what_it_said_before(self):
        case = open_case(facts=PE_FACTS)
        b, _ = shown(case, delete_plan(case))
        self.assertEqual((b.restore, b.again, b.undo.reversible), (None, False, False))
        self.assertIn("A deleted private endpoint cannot be restored.", b.undo.how)

    def test_a_file_that_the_module_does_not_accept_is_never_shown(self):
        found = restore.restore_of(pe_row(), NOW)
        for broken in ({**found, "bicep": "<script>alert(1)</script>"}, {**found, "file": "../x"}, "x", {**found, "v": 0}):
            case = open_case(facts={**PE_FACTS, restore.KEY: broken})
            b, console = shown(case, delete_plan(case))
            self.assertIsNone(b.restore)
            self.assertEqual(console.get(f"/ok/{case.plan_id}/restore.bicep").status, 404)

    def test_the_page_has_the_chip_the_row_the_link_and_the_whole_file(self):
        case, plan = with_file()
        b, console = shown(case, plan)
        reply = console.get(f"/ok/{plan.plan_id}")
        self.assertEqual((reply.status, reply.problems), (200, []))
        chips = reply.main.find("p", class_="chips").text()
        self.assertIn("Can be made again", chips)
        self.assertNotIn("Cannot be undone", chips)
        self.assertEqual(reply.facts()["Undo"], b.undo.how)
        self.assertIn(f"/ok/{plan.plan_id}/restore.bicep", reply.links())
        (pre,) = reply.root.find_all("pre", class_="file")
        self.assertEqual((pre.attrs.get("tabindex"), pre.attrs.get("role"), pre.attrs.get("aria-label")), ("0", "region", FILE))
        self.assertEqual("".join(part for part in pre.children if isinstance(part, str)), b.restore.bicep)
        self.assertIn("The file describes the private endpoint as it was read on 4 November. Download restore-pe-apim-demo.bicep", reply.main.text())
        (more,) = [node for node in reply.root.find_all("details", class_="more") if node.find("pre") is not None]
        self.assertEqual(more.find("summary").text(), "Show the Bicep file")

    def test_text_of_the_estate_in_the_file_is_escaped_on_the_page(self):
        row = pe_row(tags={"owner": "</pre><script>alert(1)</script>"})
        case, plan = with_file(row)
        _, console = shown(case, plan)
        reply = console.get(f"/ok/{plan.plan_id}")
        self.assertNotIn("</pre><script>", reply.text)
        self.assertIn("&lt;/pre&gt;&lt;script&gt;alert(1)&lt;/script&gt;", reply.text)

    def test_the_page_of_a_delete_with_no_file_has_none_of_it(self):
        case = open_case(facts=PE_FACTS)
        _, console = shown(case, delete_plan(case))
        reply = console.get(f"/ok/{case.plan_id}")
        self.assertIn("Cannot be undone", reply.main.find("p", class_="chips").text())
        self.assertEqual((reply.root.find_all("pre"), [link for link in reply.links() if link.endswith("restore.bicep")]), ([], []))

    def test_a_disk_is_made_again_empty_and_the_chip_still_says_that_it_cannot_be_undone(self):
        case = open_case("disk-demo", DISK_ID, resource_type="microsoft.compute/disks", facts={**PE_FACTS, restore.KEY: restore.restore_of(disk_row(), NOW)})
        plan = delete_plan(case, title="Delete the unattached disk disk-demo in group rg-platform")
        b, console = shown(case, plan)
        self.assertEqual((b.restore.data, b.again, b.undo.reversible), (True, False, False))
        self.assertIn("The disk can be made again from the Bicep file below. The disk is made again empty: its data is not part of this file.", b.undo.how)
        chips = console.get(f"/ok/{plan.plan_id}").main.find("p", class_="chips").text()
        self.assertIn("Cannot be undone", chips)
        self.assertNotIn("Can be made again", chips)

    def test_the_list_of_decisions_points_to_the_page_for_the_file_and_says_nothing_of_one_below(self):
        case, plan = with_file()
        _, console = shown(case, plan)
        focus = console.get("/").root.find("article", class_="focus").text()
        self.assertIn("The private endpoint can be made again from the Bicep file on the request page.", focus)
        self.assertNotIn("below", focus)

    def test_a_request_of_advice_about_the_resource_shows_the_file_under_how_to_undo_it(self):
        found = {"verdict": "safe", "complete": True, "reasons": ["Nothing uses it."], "rows": [], "removal": [], "undo": "Create the endpoint again.", "unchecked": [], "readAt": "2026-11-04T09:00:00Z",
                 "v": brief.IMPACT_VERSION, "facts": {"writer": {}}}
        case = open_case(recommendation="investigate", saving_usd_month=None, facts={**PE_FACTS, "proposal": "investigate", "asked": "delete", brief.IMPACT: found,
                                                                                     restore.KEY: restore.restore_of(pe_row(), NOW)})
        plan = make_plan(plan_id=case.plan_id, case_id=case.case_id, family="advise", resource_id=PE, resource_name=case.resource_name, resource_group="rg-platform",
                         preconditions={"family": "advise", "caseStatus": "needs_human"})
        b, console = shown(case, plan)
        self.assertEqual((b.kind, b.restore.file), ("advice", FILE))
        reply = console.get(f"/ok/{plan.plan_id}")
        self.assertIn("How to undo it", reply.headings(3))
        self.assertIn(f"/ok/{plan.plan_id}/restore.bicep", reply.links())
        self.assertEqual(len(reply.root.find_all("pre", class_="file")), 1)


class TheFileIsDownloadedAsPlainText(unittest.TestCase):
    def setUp(self):
        self.case, self.plan = with_file()
        self.brief, self.console = shown(self.case, self.plan)
        self.path = f"/ok/{self.plan.plan_id}/restore.bicep"

    def test_the_people_who_may_open_the_request_get_the_file_as_an_attachment_of_plain_text(self):
        reply = self.console.get(self.path)
        self.assertEqual(reply.status, 200)
        self.assertEqual(reply.text, self.brief.restore.bicep)
        self.assertEqual(reply.headers["Content-Type"], "text/plain; charset=utf-8")
        self.assertEqual(reply.headers["Content-Disposition"], f'attachment; filename="{FILE}"')
        self.assertEqual((reply.headers["Cache-Control"], reply.headers["X-Content-Type-Options"]), ("no-store", "nosniff"))
        self.assertTrue(reply.headers["Content-Security-Policy"])

    def test_a_head_request_gets_the_headers_and_no_body_and_another_method_is_refused(self):
        head = self.console.send("HEAD", self.path)
        self.assertEqual((head.status, head.body, head.headers["Content-Disposition"]), (200, b"", f'attachment; filename="{FILE}"'))
        self.assertEqual(self.console.post(self.path).status, 405)

    def test_a_person_who_may_not_open_the_request_and_a_person_who_is_not_listed_get_none_of_it(self):
        for oid in (MAYA, STRANGER):
            with self.subTest(oid):
                reply = self.console.get(self.path, oid=oid)
                self.assertIn(reply.status, (403, 404))
                self.assertNotIn("resource restored", reply.text)
        self.assertEqual(self.console.get(self.path, oid=None).status, 403)

    def test_a_request_that_is_closed_still_gives_the_file_because_the_person_needs_it_after_the_delete(self):
        self.console.store.plan_put(dataclasses.replace(self.plan, state="expired"))
        self.assertEqual(self.console.get(self.path).text, self.brief.restore.bicep)

    def test_a_request_with_no_file_and_a_request_that_does_not_exist_say_so(self):
        plain = open_case("plain", facts=PE_FACTS)
        self.console.store.case_put(plain)
        self.console.store.plan_put(delete_plan(plain))
        reply = self.console.get(f"/ok/{plain.plan_id}/restore.bicep")
        self.assertEqual((reply.status, reply.headings(1)), (404, ["This request has no file"]))
        self.assertEqual(self.console.get("/ok/plan-nobody/restore.bicep").status, 404)


class TheQuestionBeforeTheDelete(unittest.TestCase):
    def confirm_page(self, case, plan):
        _, console = shown(case, plan)
        form = next(f for f in console.get(f"/ok/{plan.plan_id}").forms() if any(value == "approve" for _, value, _ in f.buttons))
        approve = next(text for _, value, text in form.buttons if value == "approve")
        return console.submit(form, approve, confirm=False)

    def test_a_delete_that_a_file_makes_again_says_that_it_deletes_a_real_resource_and_how_it_comes_back(self):
        case, plan = with_file()
        reply = self.confirm_page(case, plan)
        self.assertEqual((reply.status, reply.headings(1)), (200, ["Confirm this change"]))
        text = reply.main.text()
        self.assertIn("This deletes a real resource.", text)
        self.assertNotIn("This change cannot be undone.", text)
        self.assertIn("The private endpoint can be made again from the Bicep file on the request page. The owner of the service has to approve the connection again.", text)
        self.assertEqual(reply.root.find("p", class_="notice-title").text(), "What could go wrong")
        self.assertEqual([node.text() for node in reply.root.find_all("a") if node.text() == "No, go back"], ["No, go back"])

    def test_a_delete_with_no_file_and_a_disk_keep_saying_that_it_cannot_be_undone(self):
        plain = open_case(facts=PE_FACTS)
        disk = open_case("disk-demo", DISK_ID, resource_type="microsoft.compute/disks", facts={**PE_FACTS, restore.KEY: restore.restore_of(disk_row(), NOW)})
        for case in (plain, disk):
            with self.subTest(case.resource_name):
                reply = self.confirm_page(case, delete_plan(case))
                self.assertIn("This change cannot be undone.", reply.main.text())
                self.assertEqual(reply.root.find("p", class_="notice-title").text(), "This cannot be undone")


class TheCardAndTheLetter(unittest.TestCase):
    def setUp(self):
        case, plan = with_file()
        self.brief, _ = shown(case, plan)
        plain = open_case(facts=PE_FACTS)
        self.plain, _ = shown(plain, delete_plan(plain))

    def test_the_card_says_that_it_can_be_made_again_and_the_question_says_what_is_deleted_and_how_it_comes_back(self):
        card = cards.decision_card(self.brief, buttons_for(self.brief))
        ids = by_id(card)
        self.assertEqual(ids["undo"]["text"], "**Undo:** The private endpoint can be made again from the Bicep file on the request page.")
        self.assertIn("Can be made again", ids["chips"]["text"])
        self.assertEqual(ids["sure-text"]["text"], "This deletes a real resource: the private endpoint pe-apim-demo in resource group rg-platform. "
                                                   "The private endpoint can be made again from the Bicep file on the request page.")
        approve = ids["decisions"]["actions"][0]
        self.assertEqual((approve["type"], approve["tooltip"]), ("Action.ToggleVisibility", "Asks once more: this deletes a real resource."))
        self.assertNotIn("Bicep", json.dumps(card["fallbackText"]), "the card carries no file: the page does")

    def test_a_card_without_a_file_says_what_it_said_before(self):
        ids = by_id(cards.decision_card(self.plain, buttons_for(self.plain)))
        self.assertEqual(ids["undo"]["text"], "Undo: This cannot be undone.")
        self.assertIn("Cannot be undone", ids["chips"]["text"])
        self.assertTrue(ids["sure-text"]["text"].startswith("This cannot be undone: "))

    def test_the_letter_has_the_undo_line_and_the_chip_and_none_of_the_file(self):
        rows = dict(letters._decision_rows(self.brief))
        self.assertEqual(rows["Undo"], "The private endpoint can be made again from the Bicep file on the request page.")
        self.assertNotIn("Undo", dict(letters._decision_rows(self.plain)), "a change that cannot be undone says so in its chips")
        from cases import stake

        self.assertIn("Can be made again", stake.chips_of(self.brief))
        self.assertIn("Cannot be undone", stake.chips_of(self.plain))


if __name__ == "__main__":
    unittest.main()

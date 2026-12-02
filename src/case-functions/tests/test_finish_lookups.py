"""Who changed a resource is looked up by the Watch itself, for every finding that asks to delete it and that a person is to be asked about, and again at each Watch for a finding that is held back
for want of it (cases/run.py _owner_for, _finish_lookups). A finding about a kind of resource that others share asks for a look and never for a deletion (cases/brief.py proposal_of).
A fake of Azure (tests/support.py) answers; everything in it is invented.
"""
import datetime as dt
import unittest
from dataclasses import replace
from unittest import mock

from support import NOW, RG, SUBSCRIPTION, FakeEstate, pe_row
from test_run_loop import Moving, estate_with, loop_for, watch
from test_web_support import make_advice, make_advice_case

from cases import brief, run
from cases.memory_store import stamp
from cases.models import ADVICE_OPEN_HARD

PE_TYPE = "microsoft.network/privateendpoints"


def endpoints(count: int = 1) -> FakeEstate:
    """An estate with disconnected private endpoints that cost 7.20 a month each, in a group where no change may be made."""
    estate = estate_with(planted_disk=False, endpoints=count)
    estate.cost_rows = [(7.2, pe_row(f"pe{n}")["id"]) for n in range(count)]
    return estate


def held_endpoint(n: int, **changes):
    """A case that an earlier Watch kept for a private endpoint: judged to delete, and held back because nobody looked up who changed it."""
    name = f"held-pe-{n}"
    base = dict(case_id=f"kheld{n:03d}", detector="orphan-private-endpoint", resource_id=f"{RG}/rg-app/providers/Microsoft.Network/privateEndpoints/{name}", resource_name=name,
                resource_type=PE_TYPE, resource_group="rg-app", subscription_id=SUBSCRIPTION, status="proposed", recommendation="delete", confidence=0.9, saving_usd_month=7.2,
                cost_usd_30d=7.2, cost_state="lines", facts={"states": ["Disconnected"]}, owner={}, plan_id=None, models={}, steps=(), objections=(), advice={},
                first_seen_at=stamp(NOW), updated_at=stamp(NOW), runs_seen=1)
    base.update(changes)
    return make_advice_case(**base)


class WhoChangedItIsLookedUpWhenAFindingIsJudged(unittest.TestCase):
    def setUp(self):
        self.clock = Moving()
        self.extras = loop_for(self.clock)
        self.store = self.extras.store

    def test_a_disconnected_private_endpoint_is_looked_up_and_a_person_is_asked_to_look_at_it_and_never_to_delete_it(self):
        summary, events, _ = watch(endpoints(), self.extras, self.clock)
        (case,) = self.store.cases_recent()
        self.assertEqual((case.detector, case.recommendation, case.owner["lookedUp"], brief.held_reason(case, NOW)), ("orphan-private-endpoint", "delete", True, ""))
        (plan,) = self.store.plans_open()
        self.assertEqual((plan.family, plan.title), ("advise", "Look at the private endpoint pe0 in group rg-app"))
        self.assertEqual((summary.held, [e for e in events if e["type"] == "case.held"], len(self.store.plans_held())), (0, [], 0))

    def test_a_read_of_the_activity_log_that_fails_holds_the_finding_with_the_reason_and_asks_nobody(self):
        estate = endpoints()
        estate.failures["activity"] = 500
        summary, events, _ = watch(estate, self.extras, self.clock)
        (case,) = self.store.cases_recent()
        self.assertEqual((case.owner["lookedUp"], brief.held_reason(case, NOW), self.store.plans_open(), summary.held), (False, "unchecked", [], 1))
        self.assertEqual([e["reason"] for e in events if e["type"] == "case.held"], ["held back: not checked who changed it"])

    def test_a_lookup_that_fails_keeps_what_an_earlier_lookup_of_the_same_case_found(self):
        found = {"tagOwner": "platform", "tagName": "team", "lookedUp": True, "changedBy": "maya@example.com", "changedAt": "2026-10-01T08:00:00Z"}
        older = held_endpoint(1, owner=found)
        with mock.patch.object(run.investigate, "owner_of", return_value={"lookedUp": False}):
            self.assertEqual(run._owner_for(None, None, None, older), found)
            self.assertEqual(run._owner_for(None, None, None, replace(older, owner={})), {"lookedUp": False})
        with mock.patch.object(run.investigate, "owner_of", return_value={"lookedUp": True, "tagOwner": "other"}):
            self.assertEqual(run._owner_for(None, None, None, older)["tagOwner"], "other", "a lookup that worked is the newer word")


class AHeldFindingIsLookedUpAgainAtEveryWatch(unittest.TestCase):
    def setUp(self):
        self.clock = Moving()
        self.extras = loop_for(self.clock)
        self.store = self.extras.store

    def test_the_next_watch_looks_it_up_without_judging_it_again_and_the_request_is_made(self):
        estate = endpoints()
        estate.failures["activity"] = 500
        watch(estate, self.extras, self.clock)
        self.assertEqual((self.store.plans_open(), len(self.store.plans_held()), len(estate.chat_calls())), ([], 1, 2), "held, and judged once")
        del estate.failures["activity"]
        self.clock.advance(days=1)
        summary, events, _ = watch(estate, self.extras, self.clock)
        (case,) = self.store.cases_recent()
        (plan,) = self.store.plans_open()
        self.assertEqual((case.owner["lookedUp"], plan.title, self.store.plans_held(), len(estate.chat_calls())), (True, "Look at the private endpoint pe0 in group rg-app", [], 2), "not judged again")
        self.assertEqual([(e["family"], e["caseKey"]) for e in events if e["type"] == "plan.created"], [("advise", case.case_id)])
        self.assertIn("who changed the resource was looked up again for 1 held finding: 1 found, 1 request made", [e["note"] for e in events if e["type"] == "run.note"])

    def test_a_lookup_that_fails_again_changes_nothing_and_is_tried_at_the_next_watch_too(self):
        estate = endpoints()
        estate.failures["activity"] = 500
        watch(estate, self.extras, self.clock)
        self.clock.advance(days=1)
        _, events, _ = watch(estate, self.extras, self.clock)
        (case,) = self.store.cases_recent()
        self.assertEqual((case.owner["lookedUp"], self.store.plans_open(), len(self.store.plans_held())), (False, [], 1))
        self.assertIn("who changed the resource was looked up again for 1 held finding: 0 found, 0 requests made", [e["note"] for e in events if e["type"] == "run.note"])

    def test_a_held_request_whose_lookup_is_done_and_that_nobody_is_asked_about_is_released_and_not_left_as_unchecked(self):
        estate = endpoints()
        estate.failures["activity"] = 500
        watch(estate, self.extras, self.clock)
        (case,) = self.store.cases_recent()
        (held,) = self.store.plans_held()
        self.assertEqual(brief.held_of(held), "unchecked")
        self.store.plan_put(make_advice(plan_id="panswered", case_id="kanswered", resource_id=case.resource_id, resource_name="pe0", state="declined", created_at=stamp(self.clock())))
        del estate.failures["activity"]
        self.clock.advance(days=1)
        watch(estate, self.extras, self.clock)
        self.assertEqual((self.store.case_get(case.case_id).owner["lookedUp"], self.store.plans_open(), self.store.plans_held()), (True, [], []), "somebody answered lately: nobody is asked again")

    def test_a_held_request_whose_lookup_is_done_while_no_place_is_free_waits_for_one_and_says_so(self):
        estate = endpoints()
        estate.failures["activity"] = 500
        watch(estate, self.extras, self.clock)
        (case,) = self.store.cases_recent()
        self.store.case_put(replace(case, status="needs_human"))
        for n in range(ADVICE_OPEN_HARD):
            self.store.plan_put(make_advice(plan_id=f"pfull{n:03d}", case_id=f"kfull{n:03d}", resource_id=f"{RG}/rg-x/providers/Microsoft.Network/privateEndpoints/full-{n}", resource_name=f"full-{n}",
                                            created_at=stamp(self.clock())))
        del estate.failures["activity"]
        self.clock.advance(days=1)
        watch(estate, self.extras, self.clock)
        (held,) = self.store.plans_held()
        self.assertEqual((self.store.case_get(case.case_id).owner["lookedUp"], brief.held_of(held)), (True, "waiting"))

    def test_no_more_than_ten_held_findings_are_looked_up_in_one_watch_and_the_dearest_go_first(self):
        for n in range(12):
            self.store.case_put(held_endpoint(n, cost_usd_30d=float(n + 1)))
        estate = FakeEstate()
        _, events, _ = watch(estate, self.extras, self.clock)
        reads = [c for c in estate.calls if "eventtypes" in c["path"].lower()]
        self.assertEqual(len(reads), run.FINISH_LOOKUPS)
        looked = sorted(c.case_id for c in self.store.cases_recent() if c.owner.get("lookedUp"))
        self.assertEqual(looked, [f"kheld{n:03d}" for n in range(2, 12)], "the two cheapest wait for the next Watch")
        self.assertIn("who changed the resource was looked up again for 10 held findings: 10 found, 10 requests made", [e["note"] for e in events if e["type"] == "run.note"])

    def test_a_case_that_was_looked_up_already_or_that_asks_for_no_deletion_is_not_looked_up_again(self):
        self.store.case_put(held_endpoint(1, owner={"lookedUp": True}))
        self.store.case_put(held_endpoint(2, recommendation="investigate", status="needs_human"))
        estate = FakeEstate()
        _, events, _ = watch(estate, self.extras, self.clock)
        self.assertEqual([c for c in estate.calls if "eventtypes" in c["path"].lower()], [])
        self.assertEqual([e for e in events if e["type"] == "run.note" and "looked up again" in e["note"]], [])


class TheRhythmOfAnAutomationIsKeptForTheRequestsThatWereMadeBeforeIt(unittest.TestCase):
    """An open request that carries the warning of an automation and whose case has no `automatedEvery` gets it at the next Watch, from the Activity Log, with no new judgment (cases/run.py _finish_rhythms)."""
    GUID = "aaaaaaaa-1111-4222-8333-444444444444"

    def setUp(self):
        self.clock = Moving()
        self.extras = loop_for(self.clock)
        self.store = self.extras.store

    def estate(self, runs: int = 6) -> FakeEstate:
        """An estate whose Activity Log shows an application that writes every two hours, the newest two hours ago, each run a write and a write of the tags in one request."""
        estate = FakeEstate()
        for run_number in range(runs):
            when = (NOW - dt.timedelta(hours=2 + 2 * run_number)).strftime("%Y-%m-%dT%H:%M:%S.0000000Z")
            estate.activity += [{"operationName": {"value": operation}, "status": {"value": "Succeeded"}, "eventTimestamp": when, "caller": self.GUID, "correlationId": f"run-{run_number}"}
                                for operation in ("Microsoft.Network/privateEndpoints/write", "Microsoft.Resources/tags/write")]
        return estate

    def request(self, n: int, owner=None, automated: bool = True, **more):
        """An open request of advice about a private endpoint, made before the rhythm was kept."""
        owner = {"lookedUp": True, "automatedAt": stamp(NOW - dt.timedelta(hours=2))} if owner is None else owner
        case = held_endpoint(n, status="needs_human", recommendation="investigate", owner=owner, plan_id=f"popen{n:03d}", **more)
        self.store.case_put(case)
        self.store.plan_put(make_advice(plan_id=f"popen{n:03d}", case_id=case.case_id, resource_id=case.resource_id, resource_name=case.resource_name, resource_group="rg-app",
                                        saving_usd_month=case.saving_usd_month or 0.0, created_at=stamp(NOW),
                                        preconditions={"family": "advise", "caseStatus": "needs_human", **({"automated": stamp(NOW - dt.timedelta(hours=2))} if automated else {})}))
        return case

    def reads(self, estate) -> list:
        return [call for call in estate.calls if "eventtypes" in call["path"].lower()]

    def test_it_gets_the_rhythm_without_a_new_judgment_and_is_read_once(self):
        case = self.request(1)
        estate = self.estate()
        _, events, _ = watch(estate, self.extras, self.clock)
        self.assertEqual(self.store.case_get(case.case_id).owner["automatedEvery"], 120)
        self.assertEqual(len(estate.chat_calls()), 0, "no model was asked: nothing is judged again")
        self.assertIn("how often something that runs by itself writes to the resource was read again for 1 open request", [e["note"] for e in events if e["type"] == "run.note"])
        (plan,) = self.store.plans_open()
        self.assertEqual(plan.plan_id, case.plan_id, "the request stands as it was made")
        heads_up = brief.build_brief(self.store.case_get(case.case_id), plan, now=NOW).heads_up
        self.assertIn("It repeats about every 2 hours.", heads_up)
        self.assertIn("A change by hand would be undone.", heads_up)
        before = len(self.reads(estate))
        self.clock.advance(days=1)
        watch(estate, self.extras, self.clock)
        self.assertEqual(len(self.reads(estate)), before, "the field is kept, so the case is not read again")

    def test_a_single_write_keeps_no_rhythm_and_the_field_says_so(self):
        case = self.request(1)
        watch(self.estate(runs=1), self.extras, self.clock)
        self.assertEqual(self.store.case_get(case.case_id).owner["automatedEvery"], 0)

    def test_a_request_without_the_warning_or_with_the_rhythm_already_or_with_no_lookup_is_not_read(self):
        self.request(1, automated=False)
        self.request(2, owner={"lookedUp": True, "automatedAt": stamp(NOW), "automatedEvery": 0})
        self.request(3, owner={})
        estate = self.estate()
        _, events, _ = watch(estate, self.extras, self.clock)
        self.assertEqual(self.reads(estate), [])
        self.assertEqual([e for e in events if e["type"] == "run.note" and "read again" in e["note"]], [])

    def test_a_read_that_fails_keeps_nothing_and_is_tried_at_the_next_watch(self):
        case = self.request(1)
        estate = self.estate()
        estate.failures["activity"] = 500
        watch(estate, self.extras, self.clock)
        self.assertNotIn("automatedEvery", self.store.case_get(case.case_id).owner)
        del estate.failures["activity"]
        self.clock.advance(days=1)
        watch(estate, self.extras, self.clock)
        self.assertEqual(self.store.case_get(case.case_id).owner["automatedEvery"], 120)

    def test_no_more_than_ten_are_read_in_one_watch_and_the_dearest_go_first(self):
        for n in range(12):
            self.request(n, saving_usd_month=float(n + 1))
        estate = self.estate()
        watch(estate, self.extras, self.clock)
        kept = sorted(case.case_id for case in self.store.cases_recent() if "automatedEvery" in case.owner)
        self.assertEqual(kept, [f"kheld{n:03d}" for n in range(2, 12)], "the two cheapest wait for the next Watch")


if __name__ == "__main__":
    unittest.main()

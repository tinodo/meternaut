"""Who changed a resource is looked up by the Watch itself, for every finding that asks to delete it and that a person is to be asked about, and again at each Watch for a finding that is held back
for want of it (cases/run.py _owner_for, _finish_lookups). A finding about a kind of resource that others share asks for a look and never for a deletion (cases/brief.py proposal_of).
A fake of Azure (tests/support.py) answers; everything in it is invented.
"""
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


if __name__ == "__main__":
    unittest.main()

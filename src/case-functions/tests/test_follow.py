"""What becomes of a request that a person answered "worth acting on": the Watch looks again whether the resource is still in Azure (cases/follow.py), the plan keeps what it saw, and the page says it.

Everything is invented: the ids and names are those of test_escalation, whose fake of Resource Graph is used here (`Azure`: the ids that are in Azure, and what a read does).
"""
import datetime as dt
import unittest
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

import support  # noqa: F401  (puts the app on the path)
from cases import brief as brief_mod, follow, http, run as run_mod
from cases.approvals import ApprovalSettings, Approvals
from cases.memory_store import MemoryStore, stamp
from cases.models import FOLLOWED, DecisionRecord

from test_escalation import SUB, Azure, Clock, GONE_DISK, LOWER, START, advice
from test_letters import make_case

NOTES = {"there": "still in Azure", "gone": "gone from Azure now"}


def answered(plan_id="p1", at=START, **changes):
    """Advice that a person answered "worth acting on": its plan is consumed, and its case says so."""
    return advice(plan_id, "c" + plan_id[1:], state="consumed", **changes), at


class World:
    """The records of a Watch's step: a store with the plans that were answered, a Resource Graph that holds the ids that are in Azure, and what the Watch gives the step."""

    def __init__(self, *ids):
        self.clock = Clock()
        self.store = MemoryStore(self.clock)
        self.notes: list[str] = []
        self.arm = Azure(resources=[(i, "microsoft.compute/disks") for i in ids])
        self.approvals = Approvals(self.store, ApprovalSettings(change_scopes=()), self.clock)
        self.full = SimpleNamespace(sources_failed=0, context=SimpleNamespace(recent=set(), managed_groups=set()))

    def add(self, plan_id="p1", resource_id=LOWER, at=START, answer="approve", **changes):
        self.store.case_put(make_case(case_id="c" + plan_id[1:], status="acknowledged", plan_id=plan_id, resource_name=f"disk-{plan_id}"))
        plan = advice(plan_id, "c" + plan_id[1:], state="consumed", resource_id=resource_id, **changes)
        self.store.plan_put(plan)
        self.store.decision_put(DecisionRecord(plan_id, "aaaaaaaa-1111-4222-8333-444444444444", "Maya", answer, stamp(at), plan.code))
        return plan

    def services(self, arm=None):
        return SimpleNamespace(arm=arm or self.arm, clock=self.clock, redact=str, extras=SimpleNamespace(store=self.store, approvals=self.approvals))

    def watch(self, collected=None, arm=None):
        run_mod._follow(self.services(arm), SimpleNamespace(collected={SUB: self.full} if collected is None else collected), self.notes.append)
        return self.notes

    def followed(self, plan_id="p1"):
        return (self.store.plan_get(plan_id).preconditions or {}).get(FOLLOWED)


class TheStateOfWhatBecameOfIt(unittest.TestCase):
    def test_a_look_keeps_the_state_and_the_day_it_was_first_seen_and_a_resource_that_is_gone_and_there_again_is_back(self):
        look = follow.after
        first = look(None, "there", "2026-12-01")
        self.assertEqual(first, {"state": "there", "since": "2026-12-01", "checked": "2026-12-01"})
        self.assertIsNone(look(first, "there", "2026-12-01"), "the same state, looked at on the same day: nothing to write")
        later = look(first, "there", "2026-12-02")
        self.assertEqual(later, {"state": "there", "since": "2026-12-01", "checked": "2026-12-02"})
        gone = look(later, "gone", "2026-12-03")
        self.assertEqual(gone, {"state": "gone", "since": "2026-12-03", "checked": "2026-12-03"})
        self.assertEqual(look(gone, "gone", "2026-12-05"), {"state": "gone", "since": "2026-12-03", "checked": "2026-12-05"}, "gone keeps the day that it was first seen gone")
        back = look(gone, "there", "2026-12-06")
        self.assertEqual(back, {"state": "back", "since": "2026-12-06", "goneOn": "2026-12-03", "checked": "2026-12-06"})
        self.assertEqual(look(back, "there", "2026-12-07"), {"state": "back", "since": "2026-12-06", "goneOn": "2026-12-03", "checked": "2026-12-07"})
        self.assertEqual(look(back, "gone", "2026-12-08"), {"state": "gone", "since": "2026-12-08", "checked": "2026-12-08"}, "it can go again")

    def test_a_record_that_is_not_valid_shows_nothing(self):
        good = {"state": "gone", "since": "2026-12-03", "checked": "2026-12-04"}
        for label, found in (("good", good), ("no state", {"since": "2026-12-03"}), ("another state", {**good, "state": "deleted"}), ("no day", {"state": "gone"}), ("a day that is not a day", {**good, "since": "yesterday"}),
                             ("back without the day it was gone", {"state": "back", "since": "2026-12-06"}), ("not a record", "gone"), ("a list", ["gone"])):
            with self.subTest(label):
                plan = advice(state="consumed", preconditions={"family": "advise", FOLLOWED: found})
                self.assertEqual(follow.kept(plan), good if label == "good" else None)
        self.assertIsNone(follow.kept(None))


class TheRequestsThatAreFollowed(unittest.TestCase):
    def test_only_advice_that_was_answered_worth_acting_on_lately_is_followed_and_the_ones_not_looked_at_come_first(self):
        world, now = World(), START + dt.timedelta(days=10)
        world.add("p1")
        world.add("p2", preconditions={"family": "advise", FOLLOWED: {"state": "there", "since": "2026-11-02", "checked": "2026-11-09"}})
        world.add("p3", preconditions={"family": "advise", FOLLOWED: {"state": "there", "since": "2026-11-02", "checked": "2026-11-05"}})
        world.add("p4", answer="decline")  # not worth it
        world.add("p5", at=START - dt.timedelta(days=follow.FOLLOW_DAYS + 1))  # answered too long ago
        world.store.plan_put(replace(advice("p6", "c6"), state="open"))  # still waiting
        world.store.plan_put(replace(advice("p7", "c7"), state="declined"))
        world.store.plan_put(replace(world.store.plan_get("p4"), state="consumed"))
        chosen = follow.due(world.store.plans_recent(50), world.store.decisions_of_plan, now)
        self.assertEqual([plan.plan_id for plan in chosen], ["p1", "p3", "p2"], "never looked at first, then the one looked at longest ago; a decline, an old answer and an open request are not followed")

    def test_at_most_fifty_are_followed_in_one_watch(self):
        world = World()
        for number in range(1, 61):
            world.add(f"p{number}", resource_id=f"{LOWER}{number}")
        self.assertEqual(len(follow.due(world.store.plans_recent(100), world.store.decisions_of_plan, START + dt.timedelta(days=1))), follow.FOLLOW_MAX)


class WhenTheWatchLooksAgain(unittest.TestCase):
    def test_it_sees_the_resource_there_then_gone_then_back_and_the_notes_say_only_what_changed_with_no_name_or_id(self):
        world = World(LOWER)
        world.add()
        self.assertEqual(world.watch(), [], "the first look sees it there: nothing to say")
        self.assertEqual(world.followed(), {"state": "there", "since": "2026-11-02", "checked": "2026-11-02"})
        world.clock.advance(days=2)
        del world.arm.resources[LOWER]
        self.assertEqual(world.watch(), ['1 request that a person answered "worth acting on" is gone from Azure now'])
        self.assertEqual(world.followed(), {"state": "gone", "since": "2026-11-04", "checked": "2026-11-04"})
        world.clock.advance(days=1)
        world.arm.resources[LOWER] = "microsoft.compute/disks"
        world.notes.clear()
        self.assertEqual(world.watch(), ['1 request that a person answered "worth acting on" is back in Azure: the resource was made again'])
        self.assertEqual(world.followed(), {"state": "back", "since": "2026-11-05", "goneOn": "2026-11-04", "checked": "2026-11-05"})
        world.notes.clear()
        world.clock.advance(hours=3)
        self.assertEqual((world.watch(), world.followed()["checked"]), ([], "2026-11-05"), "the same day, the same state: nothing said, nothing written")

    def test_it_changes_nothing_but_the_record_of_what_was_seen_and_the_plan_keeps_its_code_and_the_case_its_answer(self):
        world = World()
        before = world.add()
        world.watch()
        after = world.store.plan_get("p1")
        self.assertEqual((after.state, after.code, after.family, after.resource_id, world.store.case_get("c1").status), ("consumed", before.code, "advise", before.resource_id, "acknowledged"))
        self.assertEqual(follow.kept(after), {"state": "gone", "since": "2026-11-02", "checked": "2026-11-02"})
        self.assertEqual(world.store.plans_open(), [], "no request is made, opened or taken back")

    def test_a_subscription_that_was_not_read_in_full_or_a_read_that_fails_judges_nothing_and_a_failure_never_stops_the_watch(self):
        world = World()
        world.add()
        partial = SimpleNamespace(sources_failed=1, context=SimpleNamespace(recent=set(), managed_groups=set()))
        self.assertEqual(world.watch({SUB: partial}), ['1 request that a person answered "worth acting on": whether the resource is still there was not checked (the subscription was not read in full)'])
        self.assertIsNone(world.followed())
        world.notes.clear()
        throttled = Azure(fail=http.HttpError(429, "slow down", retry_after=20))
        self.assertEqual(world.watch(arm=throttled), ['1 request that a person answered "worth acting on": whether the resource is still there was not checked (the read failed or the service asked to wait)'])
        self.assertIsNone(world.followed())
        world.notes.clear()
        broken = SimpleNamespace(arm=world.arm, clock=world.clock, redact=str, extras=SimpleNamespace(store=None, approvals=None))
        run_mod._follow(broken, SimpleNamespace(collected={SUB: world.full}), world.notes.append)
        self.assertEqual(len(world.notes), 1)
        self.assertTrue(world.notes[0].startswith('what became of the requests that were answered "worth acting on" could not be read'))

    def test_a_request_of_a_group_is_gone_only_when_every_resource_of_it_is(self):
        group = [f"{LOWER}{n}" for n in range(3)]
        for left, state in ((group[1:], "there"), ([], "gone")):
            with self.subTest(left=len(left)):
                world = World(*left)
                world.store.case_put(make_case(case_id="c1", status="acknowledged", plan_id="p1", facts={"group": {"count": 3, "members": ["a", "b", "c"], "resourceIds": group}}))
                world.store.plan_put(advice("p1", "c1", state="consumed", resource_id=group[0]))
                world.store.decision_put(DecisionRecord("p1", "aaaaaaaa-1111-4222-8333-444444444444", "Maya", "approve", stamp(START), world.store.plan_get("p1").code))
                world.watch()
                self.assertEqual(world.followed()["state"], state)

    def test_a_request_that_is_answered_is_followed_without_taking_back_or_moving_an_open_one(self):
        world = World(LOWER)
        world.add()
        world.store.case_put(make_case(case_id="c2", status="needs_human", plan_id="p2", resource_name="disk-p2"))
        world.store.plan_put(advice("p2", "c2", resource_id=GONE_DISK))
        world.watch()
        self.assertEqual((world.store.plan_get("p2").state, world.store.case_get("c2").status), ("open", "needs_human"), "an open request is the business of the step that takes back what is gone")
        self.assertEqual(Counter(plan.state for plan in world.store.plans_recent(10)), Counter(consumed=1, open=1))


class WhatThePageSays(unittest.TestCase):
    def outcome(self, seen):
        plan = advice(state="consumed", preconditions={"family": "advise", **({FOLLOWED: seen} if seen else {})})
        decisions = [DecisionRecord("p1", "aaaaaaaa-1111-4222-8333-444444444444", "Maya", "approve", stamp(START), plan.code)]
        return brief_mod.build_brief(make_case(status="acknowledged", plan_id="p1"), plan, None, decisions, now=START + dt.timedelta(days=9)).outcome

    def test_before_anything_was_seen_it_says_what_it_always_said(self):
        found = self.outcome(None)
        self.assertEqual((found.state, found.title, found.lines, found.result), ("answered", "Worth acting on", ("Maya said this is worth acting on.", "Nothing was changed in Azure."), "Worth acting on"))

    def test_while_the_resource_is_there_it_says_when_it_looked_and_that_it_looks_again(self):
        found = self.outcome({"state": "there", "since": "2026-11-02", "checked": "2026-11-09"})
        self.assertEqual((found.title, found.result), ("Worth acting on", "Worth acting on"))
        self.assertEqual(found.lines[2], "On 9 November 2026, Meternaut found the resource still in Azure. It looks again at every run, and says here when it is gone.")

    def test_once_it_is_gone_it_says_so_that_meternaut_changed_nothing_and_that_the_bill_shows_the_saving_later(self):
        found = self.outcome({"state": "gone", "since": "2026-11-04", "checked": "2026-11-09"})
        self.assertEqual((found.state, found.title, found.result), ("answered", "Worth acting on: gone from Azure", "Gone from Azure"))
        self.assertEqual(found.lines, ("Maya said this is worth acting on.", "Meternaut changed nothing.", "Azure no longer lists the resource. Meternaut saw that on 4 November 2026.",
                                       "What it saves shows on the bill after a few days."))

    def test_when_it_is_back_it_says_something_made_it_again_and_where_to_change_that(self):
        found = self.outcome({"state": "back", "since": "2026-11-06", "goneOn": "2026-11-04", "checked": "2026-11-09"})
        self.assertEqual((found.title, found.result), ("Worth acting on: it is back", "Back in Azure"))
        self.assertIn("The resource was gone on 4 November 2026, and Azure lists it again since 6 November 2026: something made it again.", found.lines)
        self.assertEqual(found.lines[-1], "If an automation manages it, change it where it is defined.")


if __name__ == "__main__":
    unittest.main()

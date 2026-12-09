"""What became of the requests that a pattern led to (cases/playbook.py outcomes, cases/learning.py sync; docs/proposals/34-playbook.md, part 3): counted from the lessons, so that counting again counts the
same. Every kind, property and metric in this file is invented."""
import datetime as dt
import unittest

from support import APP_ROOT  # noqa: F401  (puts the app on the path)

import test_learning as tl
from cases import learning, playbook as pb
from cases.memory_store import MemoryStore, stamp
from cases.models import PatternRecord

NOW = tl.NOW
STAMP = "2026-11-10T12:00:00Z"
KIND = tl.DISKS
IDLE = {"on": "metric", "name": "Requests", "stat": "total", "days": 30, "op": "le", "value": 0}
PID = pb.pattern_id(KIND, "delete", (IDLE,))
OTHER = "0123456789ab"


def pattern(**changes) -> PatternRecord:
    base = dict(pattern_id=PID, kind=KIND, basis="no-usage", proposal="delete", when=(IDLE,), proposed_at=STAMP, updated_at=STAMP, proposed_run="run1", status="active", activated_at=STAMP, requests=3)
    base.update(changes)
    return PatternRecord(**base)


def lesson(**changes):
    return tl.lesson(pattern=PID, **changes)


class WhichPatternALessonIsFor(unittest.TestCase):
    def test_a_lesson_names_the_pattern_that_the_case_of_its_request_was_kept_as(self):
        named = learning.lesson_of(tl.plan(), tl.case(learned={"skeptic": "agree", "pattern": PID}), [tl.decision("approve")], None, NOW)
        self.assertEqual(named.pattern, PID)
        for bad in (None, "", "ABCDEF012345", "not a pattern", 5, ["x"], "0123456789abc"):
            kept = learning.lesson_of(tl.plan(), tl.case(learned={"skeptic": "agree", "pattern": bad}), [tl.decision("approve")], None, NOW)
            self.assertEqual(kept.pattern, "", repr(bad))
        self.assertEqual(learning.lesson_of(tl.plan(), tl.case(), [tl.decision("approve")], None, NOW).pattern, "")
        self.assertEqual(pb.pattern_of(None), "")


class CountingFromTheLessons(unittest.TestCase):
    def test_approvals_declines_by_their_reason_undone_changes_and_the_saving_that_the_bill_showed_are_counted_and_a_lesson_that_a_later_answer_contradicts_is_not(self):
        lessons = [lesson(answer="approve", result="verified", predicted_usd_month=10.0, measured_usd_month=7.5), lesson(answer="approve", boomerang=True),
                   lesson(answer="decline", reason="still-needed"), lesson(answer="decline", reason="policy"), lesson(answer="decline"), lesson(answer="ask"),
                   lesson(answer="decline", reason="handled", superseded=True), tl.lesson(answer="approve", pattern=OTHER)]
        counted = pb.outcomes(pattern(), lessons, STAMP)
        self.assertEqual((counted.approved, counted.declined, counted.undone), (2, {"still-needed": 1, "policy": 1, "none": 1}, 1))
        self.assertEqual((counted.measured, counted.predicted_usd_month, counted.measured_usd_month, counted.confirmed), (1, 10.0, 7.5, ("read-back",)))
        self.assertEqual(pb.wrong(counted), 1, "a decline as not our policy says nothing about the finding")

    def test_counting_again_counts_the_same_and_leaves_the_record_as_it_is(self):
        lessons = [lesson(answer="approve", result="verified", predicted_usd_month=10.0, measured_usd_month=7.5), lesson(answer="decline", reason="still-needed")]
        counted = pb.outcomes(pattern(), lessons, STAMP)
        self.assertIs(pb.outcomes(counted, lessons, "2026-11-11T12:00:00Z"), counted)
        self.assertEqual(pb.outcomes(counted, lessons + [lesson(answer="approve")], "2026-11-11T12:00:00Z").approved, 2, "a lesson that came later is counted once")

    def test_a_pattern_that_no_lesson_names_keeps_what_it_had(self):
        kept = pattern(approved=4, declined={"handled": 1})
        self.assertIs(pb.outcomes(kept, [tl.lesson(answer="approve", pattern=OTHER), tl.lesson(answer="approve")], STAMP), kept)

    def test_a_saving_that_is_nil_or_not_read_is_no_confirmation(self):
        for measured, result in ((0.0, "verified"), (None, "verified"), (5.0, "ran")):
            counted = pb.outcomes(pattern(), [lesson(answer="approve", result=result, measured_usd_month=measured)], STAMP)
            self.assertEqual(counted.confirmed, (), (measured, result))


class ThePlantedResourceThatItFits(unittest.TestCase):
    def test_a_planted_resource_of_its_kind_that_the_pattern_fits_confirms_it_once(self):
        met = pb.replayed(pattern(status="proposed", requests=0), 10, 3, STAMP, fixture_seen=2, fixture_hits=1)
        self.assertEqual(met.confirmed, ("fixture",))
        again = pb.replayed(met, 12, 4, "2026-11-11T12:00:00Z", fixture_seen=3, fixture_hits=2)
        self.assertEqual(again.confirmed, ("fixture",))
        self.assertEqual(pb.replayed(pattern(status="proposed", requests=0), 10, 3, STAMP, fixture_seen=2, fixture_hits=0).confirmed, (), "it met planted waste and fitted none of it")
        self.assertEqual(pb.replayed(pattern(status="proposed", requests=0), 10, 3, STAMP).confirmed, (), "it met none")


class TheSweepForPatterns(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore(clock=lambda: NOW)
        self.store.case_put(tl.case(learned={"skeptic": "agree", "pattern": PID}))

    def put(self, plan_record, *decisions, act=None):
        self.store.plan_put(plan_record)
        for item in decisions:
            self.store.decision_put(item)
        if act is not None:
            self.store.action_put(act)

    def test_the_sweep_counts_what_became_of_the_requests_of_a_pattern_from_the_plans_that_ended_and_a_second_sweep_changes_nothing(self):
        self.store.pattern_put(pattern(requests=2))
        self.put(tl.plan("p1", "consumed", family="delete-disk", preconditions={"tag": "meternaut-planted"}), tl.decision("approve"), act=tl.action("verified"))
        self.put(tl.plan("p2", "declined"), tl.decision("decline", plan_id="p2", reason="still-needed"))
        self.assertEqual(learning.sync(self.store, NOW), 3, "two lessons and one pattern")
        (counted,) = self.store.patterns_all()
        self.assertEqual((counted.approved, counted.declined, counted.measured, counted.measured_usd_month, counted.confirmed, counted.status), (1, {"still-needed": 1}, 1, 42.5, ("read-back",), "active"))
        self.assertEqual(learning.sync(self.store, NOW + dt.timedelta(minutes=5)), 0)

    def test_a_pattern_in_use_whose_changes_were_undone_goes_back_to_the_owner_with_the_reason(self):
        self.store.pattern_put(pattern(requests=2))
        for n in (1, 2):
            self.store.lesson_put(lesson(answer="approve", result="ran", boomerang=True, lesson_id=f"l{n}"))
        self.assertEqual(learning.sync(self.store, NOW), 1)
        (back,) = self.store.patterns_all()
        self.assertEqual((back.status, back.flag, back.undone), ("shadow", "undone", 2))
        self.assertEqual(learning.sync(self.store, NOW + dt.timedelta(minutes=5)), 0)

    def test_a_pattern_that_nobody_used_for_ninety_days_is_stopped_and_one_in_use_is_not(self):
        old = "2026-08-01T12:00:00Z"
        self.store.pattern_put(pattern(pattern_id="aaaaaaaaaaaa", status="shadow", requests=0, updated_at=old, proposed_at=old))
        self.store.pattern_put(pattern(pattern_id="bbbbbbbbbbbb", status="active", requests=0, updated_at=old, proposed_at=old))
        learning.sync(self.store, NOW)
        got = {p.pattern_id: p for p in self.store.patterns_all()}
        self.assertEqual((got["aaaaaaaaaaaa"].status, got["aaaaaaaaaaaa"].retired_by, got["bbbbbbbbbbbb"].status), ("retired", "expired", "active"))

    def test_the_sweep_puts_in_use_a_pattern_that_code_checked_and_leaves_the_others_as_they_are(self):
        checked = dict(status="shadow", requests=0, activated_at="", activated_by="", replays=1, replayed=10, hits=3)
        for ident, changes in (("aaaaaaaaaaaa", {}), ("bbbbbbbbbbbb", {"replayed": 98, "hits": 98}), ("cccccccccccc", {"replays": 0}), ("dddddddddddd", {"flag": "wrong", "activated_at": STAMP}),
                               ("eeeeeeeeeeee", {"status": "retired", "retired_by": "owner", "retired_at": STAMP})):
            self.store.pattern_put(pattern(pattern_id=ident, **{**checked, **changes}))
        self.assertEqual(learning.sync(self.store, NOW), 2)
        got = {p.pattern_id: p for p in self.store.patterns_all()}
        self.assertEqual({key: p.status for key, p in got.items()}, {"aaaaaaaaaaaa": "active", "bbbbbbbbbbbb": "active", "cccccccccccc": "shadow", "dddddddddddd": "shadow", "eeeeeeeeeeee": "retired"},
                         "checked: in use, and so is one that fits all 98. Not checked: off. Sent back: off. Stopped: stopped")
        self.assertEqual((got["aaaaaaaaaaaa"].activated_by, got["aaaaaaaaaaaa"].activated_at), (pb.BY_DEFAULT, stamp(NOW)))
        self.assertEqual(learning.sync(self.store, NOW + dt.timedelta(minutes=5)), 0)

    def test_a_pattern_that_led_to_no_request_is_not_looked_up_in_the_lessons(self):
        class Counting(MemoryStore):
            reads = 0

            def lessons_of(self, resource_type, limit=500):
                Counting.reads += 1
                return super().lessons_of(resource_type, limit)

        store = Counting(clock=lambda: NOW)
        store.pattern_put(pattern(requests=0))
        learning.sync(store, NOW)
        self.assertEqual(Counting.reads, 0)


if __name__ == "__main__":
    unittest.main()

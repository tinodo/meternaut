"""Coverage: each run looks at resources that the earlier runs did not (cases/toolbox.py, cases/activity.py, cases/beats.py, cases/investigate.py, docs/proposals/25-beats.md).

The record of a run keeps the hashes of the resources whose picture the toolbox read, the seeds that code reads for a beat put what no run of the last LOOKED_DAYS days looked at first, the last beat
names the kinds that no run touched first, and the beat is told how many of its resources were looked at. Every kind and resource in this file is invented."""
import datetime as dt
import hashlib
import json
import re
import unittest
from unittest import mock

import support  # noqa: F401  (puts the app on the path)
import test_beats as tbeats
import test_investigate as ti
from test_toolbox import SUB, ask, row, toolbox
from test_toolbox_depth import profiled
from test_toolbox_meters import WIDGET, widgets

from cases import activity, beats, dossier
from cases import toolbox as tb
from cases.detectors import Context
from cases.memory_store import MemoryStore, stamp
from cases.models import KEPT_INVESTIGATIONS, InvestigationRecord, StoreError

FIRST_DAY = dt.datetime(2026, 11, 4, 12, 0, 0, tzinfo=dt.timezone.utc)


def digest(resource_id: str) -> str:
    """The recipe of the record, written out again: the first 12 hex characters of the SHA-256 of the lower-cased resource id."""
    return hashlib.sha256(resource_id.lower().encode()).hexdigest()[:12]


def current(**fields) -> InvestigationRecord:
    """A record of the version of the evidence that is current: what earlier runs looked at counts only for those (activity.EVIDENCE)."""
    return InvestigationRecord(**{"evidence": activity.EVIDENCE, **fields})


def named(box, answer) -> list[str]:
    return [box.handles[row[0]].name for row in answer["rows"]]


class TheListingThatCodeMakesForASeed(unittest.TestCase):
    """`list_resources` with the order cost, while `rotate` is on (code's own read for a beat): what no run looked at lately first, each group by cost and then by key."""

    def box(self, looked=(), count=12, estate=None):
        estate = estate or widgets(count)
        box = toolbox(estate)
        box.window = frozenset(digest(estate.id_of(f"w{n}")) for n in looked)
        return estate, box

    def listing(self, box, rotate, **more):
        box.rotate = rotate
        try:
            return ask(box, "list_resources", type=WIDGET, limit=12, **more)
        finally:
            box.rotate = False

    def test_the_resources_that_no_run_looked_at_come_first_and_each_group_is_in_the_order_of_its_cost(self):
        _, box = self.box(looked=(1, 2, 3, 4, 5, 9))
        self.assertEqual(named(box, self.listing(box, True)), ["w6", "w7", "w8", "w10", "w11", "w12", "w1", "w2", "w3", "w4", "w5", "w9"])

    def test_a_tie_in_the_cost_goes_by_the_key_in_each_group(self):
        estate = widgets(4)
        estate.rows.reverse()  # the rows come in the reverse order of their keys, so that the order of the listing cannot be the order in which they were read
        estate.cost_rows = [(SUB, 10.0, found["id"].lower(), "Example Service") for found in estate.rows]
        _, box = self.box(looked=(1, 3), estate=estate)
        self.assertEqual(named(box, self.listing(box, True)), ["w2", "w4", "w1", "w3"])

    def test_without_a_memory_the_order_is_the_one_that_it_always_was_with_the_switch_on_or_off(self):
        for rotate in (True, False):
            _, box = self.box()
            self.assertEqual(named(box, self.listing(box, rotate)), [f"w{n}" for n in range(1, 13)])

    def test_when_every_resource_of_a_kind_was_looked_at_the_order_is_the_dearest_first_and_nothing_is_left_out(self):
        _, box = self.box(looked=range(1, 13))
        answer = self.listing(box, True)
        self.assertEqual((named(box, answer), answer["total"]), ([f"w{n}" for n in range(1, 13)], 12))

    def test_the_listing_of_the_investigator_keeps_meaning_the_dearest_first_whatever_the_memory_holds(self):
        _, remembering = self.box(looked=(1, 2, 3, 4, 5))
        _, forgetting = self.box()
        asked = dict(type=WIDGET, order_by="cost", limit=5, offset=None)
        self.assertEqual(remembering.call("list_resources", asked), forgetting.call("list_resources", asked), "the answer is the same text, handles and all")
        self.assertEqual(named(remembering, self.listing(remembering, False, offset=None, order_by="cost")), [f"w{n}" for n in range(1, 13)])
        self.assertFalse(remembering.rotate, "the switch is off unless code turns it on for one read")

    def test_the_order_by_count_is_not_touched_by_the_switch(self):
        _, box = self.box(looked=(1, 2, 3))
        self.assertEqual(named(box, self.listing(box, True, order_by="count")), [f"w{n}" for n in range(1, 13)])

    def test_the_toolbox_starts_with_no_memory_and_the_switch_off(self):
        box = toolbox(widgets(2))
        self.assertEqual((box.window, box.rotate, box.backfill, box.looked_at()), (frozenset(), False, {}, frozenset()))

    def test_while_the_dearest_five_of_a_kind_are_taken_as_looked_at_code_lists_the_next_ones_first_and_the_investigator_is_not_told(self):
        _, box = self.box()
        box.backfill = {WIDGET: beats.SEED_RESOURCES}
        self.assertEqual(named(box, self.listing(box, True)), [f"w{n}" for n in range(6, 13)] + [f"w{n}" for n in range(1, 6)], "each group is in the order of its cost, and nothing is left out")
        self.assertEqual(named(box, self.listing(box, False)), [f"w{n}" for n in range(1, 13)], "the listing of the Investigator is the dearest first, as it was")

    def test_a_kind_that_the_backfill_does_not_name_is_listed_in_the_old_order_beside_one_that_it_names(self):
        estate, box = self.box()
        estate.rows += [row("fabrikam.store/vaults", f"v{n}") for n in range(1, 8)]
        estate.cost_rows += [(SUB, 50.0 - n, estate.id_of(f"v{n}").lower(), "Example Service") for n in range(1, 8)]
        box.backfill = {WIDGET: beats.SEED_RESOURCES}
        box.rotate = True
        vaults = ask(box, "list_resources", type="fabrikam.store/vaults", limit=12)
        box.rotate = False
        self.assertEqual(named(box, vaults), [f"v{n}" for n in range(1, 8)], "no record touched this kind, so none of its resources is taken as looked at")
        self.assertEqual(named(box, self.listing(box, True))[:5], ["w6", "w7", "w8", "w9", "w10"], "and the kind that it names is still listed from the next one")

    def test_a_kind_with_no_more_resources_than_the_backfill_counts_is_listed_whole_in_the_old_order(self):
        _, box = self.box(count=4)
        box.backfill = {WIDGET: beats.SEED_RESOURCES}
        self.assertEqual(named(box, self.listing(box, True)), ["w1", "w2", "w3", "w4"])


class WhatTheToolboxKeepsOfWhatItLookedAt(unittest.TestCase):
    def opened(self, count=4):
        estate = profiled(count)
        box = toolbox(estate)
        ask(box, "list_resources", type=WIDGET)
        return estate, box

    def test_a_picture_that_was_read_is_kept_as_the_hash_of_the_lower_case_id_and_nothing_else(self):
        estate, box = self.opened()
        ask(box, "profile", handles=["r1", "r3"])
        wanted = {digest(estate.id_of("w1")), digest(estate.id_of("w3"))}
        self.assertEqual(box.looked_at(), wanted)
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{12}", word) for word in box.looked_at()))
        self.assertEqual(tb.seen_hash(estate.id_of("w1").lower()), digest(estate.id_of("w1")))

    def test_a_resource_that_was_only_listed_or_described_was_not_looked_at(self):
        _, box = self.opened()
        ask(box, "describe", handle="r2")
        self.assertEqual(box.looked_at(), frozenset())

    def test_a_resource_that_another_tool_wrote_a_read_for_was_not_looked_at_either(self):
        estate, box = self.opened()
        estate.ages[estate.id_of("w1").lower()] = {"sd": {"createdAt": "2025-01-02T10:00:00Z", "createdByType": "User", "lastModifiedAt": "2025-02-01T00:00:00Z", "lastModifiedByType": "User"}}
        ask(box, "changes", handles=["r1"])
        ask(box, "neighbors", handles=["r1"])
        self.assertEqual(box.log[-2]["read"], {"r1": "d"}, "the tool for the age of a resource says that it read something of it, as the tool for a picture does")
        self.assertEqual(box.looked_at(), frozenset(), "and it is no picture")

    def test_a_picture_that_could_read_nothing_is_no_look_and_one_that_read_a_part_is(self):
        _, late = self.opened()
        late.budget_seconds = 0.0
        ask(late, "profile", handles=["r1"])
        self.assertEqual(late.looked_at(), frozenset(), "every part of it was unread")
        estate, box = self.opened()
        with mock.patch.object(dossier, "complete", return_value=False):
            ask(box, "profile", handles=["r2"])
        self.assertEqual((box._pictures, box.looked_at()), ({}, {digest(estate.id_of("w2"))}), "the picture is not kept as whole, and the resource was looked at all the same")

    def test_a_repeat_of_a_picture_that_is_kept_is_the_same_look(self):
        _, box = self.opened()
        ask(box, "profile", handles=["r1"])
        ask(box, "profile", handles=["r1"])
        self.assertEqual(len(box.looked_at()), 1)

    def test_the_resources_of_these_types_that_the_runs_of_the_last_days_looked_at_are_counted_and_not_what_this_run_looked_at(self):
        estate, box = self.opened()
        box.window = frozenset({digest(estate.id_of("w1")), digest(estate.id_of("w2")), digest("/subscriptions/x/gone")})
        ask(box, "profile", handles=["r2", "r4"])
        self.assertEqual((box.seen_in([WIDGET]), box.seen_in(["contoso.other/kind"]), box.seen_in([])), (2, 0, 0), "w1 and w2 from the window; w4 was looked at by this run, which the beat is not told of")

    def test_while_the_dearest_of_a_kind_are_taken_as_looked_at_the_beat_is_told_so_for_that_kind_up_to_the_count_and_never_more_than_the_kind_has_and_for_no_other(self):
        estate, box = self.opened(12)
        estate.rows += [row("fabrikam.store/vaults", f"v{n}") for n in (1, 2, 3)]
        estate.cost_rows += [(SUB, 20.0 - n, estate.id_of(f"v{n}").lower(), "Example Service") for n in (1, 2, 3)]
        ask(box, "list_resources", type="fabrikam.store/vaults")
        box.backfill = dict.fromkeys((WIDGET, "fabrikam.store/vaults", "contoso.other/kind"), beats.SEED_RESOURCES)
        self.assertEqual((box.seen_in([WIDGET]), box.seen_in(["fabrikam.store/vaults"]), box.seen_in([WIDGET, "fabrikam.store/vaults"]), box.seen_in(["contoso.other/kind"])), (5, 3, 8, 0),
                         "five of the twelve and the three that there are, and none of a kind that no read has listed")
        box.backfill = {WIDGET: beats.SEED_RESOURCES}
        self.assertEqual((box.seen_in([WIDGET]), box.seen_in(["fabrikam.store/vaults"])), (5, 0), "a kind that no record touched has none taken as looked at")
        box.backfill = {}
        self.assertEqual(box.seen_in([WIDGET, "fabrikam.store/vaults"]), 0)

    def test_a_resource_that_a_hash_holds_and_that_is_among_the_dearest_taken_as_looked_at_counts_once_and_the_dearest_are_by_cost_and_not_by_the_order_of_the_read(self):
        estate = profiled(12)
        estate.rows.reverse()
        box = toolbox(estate)
        ask(box, "list_resources", type=WIDGET)
        box.backfill = {WIDGET: beats.SEED_RESOURCES}
        box.window = frozenset(digest(estate.id_of(f"w{n}")) for n in (3, 8, 9))
        self.assertEqual(box.seen_in([WIDGET]), 7, "w1 to w5 are assumed, w8 and w9 are in a hash, and w3 is both")

    def test_a_tie_in_the_cost_among_the_dearest_goes_by_the_key_as_the_listing_has_it(self):
        estate = widgets(8)
        estate.rows.reverse()
        estate.cost_rows = [(SUB, 10.0, found["id"].lower(), "Example Service") for found in estate.rows]
        box = toolbox(estate)
        ask(box, "list_resources", type=WIDGET)
        box.backfill = {WIDGET: beats.SEED_RESOURCES}
        box.window = frozenset(digest(estate.id_of(f"w{n}")) for n in (1, 2))
        self.assertEqual(box.seen_in([WIDGET]), 5, "w1 to w5 are the dearest by key, and the two of the window are among them")


class TheKindsOfTheLastBeat(unittest.TestCase):
    KINDS = [f"contoso.thing{n:02d}/kind" for n in range(20)]  # the dearest first
    COSTS = {kind: 100.0 - n for n, kind in enumerate(KINDS)}

    def test_the_kinds_that_no_run_touched_come_first_and_then_the_dearest_and_the_rest_is_still_counted(self):
        (only,) = beats.plan(self.COSTS, 0.0, 1, frozenset(self.KINDS[:5] + self.KINDS[7:8]))
        self.assertEqual(only.kinds, tuple(self.KINDS[5:7] + self.KINDS[8:14]))
        self.assertEqual(only.rest, 20 - beats.CATCH_ALL_KINDS, "the others are counted as they were: eight are named")

    def test_with_nothing_touched_or_everything_touched_the_kinds_are_the_dearest_eight_as_they_were(self):
        (plain,) = beats.plan(self.COSTS, 0.0, 1)
        self.assertEqual(plain.kinds, tuple(self.KINDS[:8]))
        for touched in (frozenset(), frozenset(self.KINDS), frozenset({"contoso.elsewhere/kind"})):
            self.assertEqual(beats.plan(self.COSTS, 0.0, 1, touched), [plain])

    def test_only_the_last_beat_is_moved_by_what_was_touched(self):
        estate = tbeats.ESTATE
        touched = frozenset(estate)
        self.assertEqual(beats.plan(estate, tbeats.UNOWNED, 8, touched)[:5], beats.plan(estate, tbeats.UNOWNED, 8)[:5])
        last = beats.plan({**estate, "litware.c/z": 1.0, "litware.d/w": 0.5}, tbeats.UNOWNED, 8, frozenset(estate))[-1]
        self.assertEqual(last.kinds[:2], ("litware.c/z", "litware.d/w"), "the kinds that no run touched, though they are the cheapest")

    def test_no_kind_of_resource_is_written_in_the_module_for_this(self):
        source = (support.APP_ROOT / "cases" / "beats.py").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"""["'][a-z0-9]+\.[a-z0-9]+/[a-z0-9]+["']""", source), [])


class TheInputOfABeat(unittest.TestCase):
    BEAT = beats.Beat(2, ("contoso.compute/rigs",), False, 0, 3)

    def test_it_says_in_one_typed_field_how_many_of_its_resources_were_looked_at_in_how_many_days(self):
        body = json.loads(beats.beat_input(self.BEAT, 8, beats.Seed({"contoso.compute/rigs": 12}, ["r1"], None, seen=5), []))
        self.assertEqual(body["lookedAt"], {"days": activity.LOOKED_DAYS, "resources": 5})
        self.assertEqual((activity.LOOKED_DAYS, type(body["lookedAt"]["resources"]), type(body["lookedAt"]["days"])), (21, int, int))

    def test_with_none_looked_at_or_no_seed_the_input_is_the_one_that_it_always_was(self):
        seeded = beats.Seed({"contoso.compute/rigs": 12}, ["r1"], [{"profiles": [{"handle": "r1"}]}])
        self.assertNotIn("lookedAt", beats.beat_input(self.BEAT, 8, seeded, []))
        self.assertEqual(beats.beat_input(self.BEAT, 8, seeded, []), beats.beat_input(self.BEAT, 8, beats.Seed(seeded.counts, seeded.handles, seeded.pictures, seen=0), []))
        self.assertEqual(beats.beat_input(beats.Beat(), 30, None, []), '{"budget":{"toolCalls":30}}')

    def test_the_field_fits_in_the_room_that_the_input_keeps_for_the_beat_and_its_counts(self):
        kinds = tuple(f"contoso.catchall/{n}{'k' * 41}" for n in range(beats.CATCH_ALL_KINDS))
        text = beats.beat_input(beats.Beat(8, kinds, True, 40, 8), 8, beats.Seed({kind: 120 for kind in kinds[:beats.SEED_RESOURCES]}, seen=9999), [])
        self.assertLessEqual(len(text), 1000)


class TheNoteOfARun(unittest.TestCase):
    def test_it_reads_right_at_none_one_and_many(self):
        words = activity.looked_note
        self.assertEqual(words(0, 0, 52), "This run looked at no resources. In 21 days the runs looked at 52 resources.")
        self.assertEqual(words(0, 0, 1), "This run looked at no resources. In 21 days the runs looked at 1 resource.")
        self.assertEqual(words(1, 1, 1), "This run looked at 1 resource, for the first time in 21 days.")
        self.assertEqual(words(1, 0, 5), "This run looked at 1 resource, not for the first time in 21 days. In 21 days the runs looked at 5 resources.")
        self.assertEqual(words(19, 14, 52), "This run looked at 19 resources, 14 of them for the first time in 21 days. In 21 days the runs looked at 52 resources.")
        self.assertEqual(words(2, 1, 9), "This run looked at 2 resources, 1 of them for the first time in 21 days. In 21 days the runs looked at 9 resources.")
        self.assertEqual(words(19, 19, 19), "This run looked at 19 resources, all of them for the first time in 21 days.")
        self.assertEqual(words(19, 0, 30), "This run looked at 19 resources, none of them for the first time in 21 days. In 21 days the runs looked at 30 resources.")
        self.assertEqual(words(1234, 1000, 5678), "This run looked at 1,234 resources, 1,000 of them for the first time in 21 days. In 21 days the runs looked at 5,678 resources.", "thousands are written with a separator")

    def test_every_sentence_is_whole_and_short_with_no_id_and_no_stray_space(self):
        for numbers in ((0, 0, 52), (1, 1, 1), (1, 0, 5), (19, 14, 52), (19, 19, 19), (19, 0, 30), (2, 1, 3), (0, 0, 0, True), (1, 1, 1, True), (5, 5, 5, True)):
            text = activity.looked_note(*numbers)
            for sentence in re.split(r"(?<=\.) ", text):
                self.assertRegex(sentence, r"^[A-Z][^.]*\.$", numbers)
                self.assertLessEqual(len(sentence.split()), 25, numbers)
            self.assertNotRegex(text, r"\s{2}| \.|\.\.|,,|, \.")

    def test_when_some_of_the_earlier_runs_were_not_recorded_by_resource_the_note_says_so_once_and_claims_no_first_time(self):
        words = activity.looked_note
        said = "Some of the earlier runs were not recorded by resource, so the dearest resources of the kinds that they looked at were counted as seen."
        self.assertEqual(words(5, 5, 5, True), f"This run looked at 5 resources. {said}")
        self.assertEqual(words(1, 1, 1, True), f"This run looked at 1 resource. {said}")
        self.assertEqual(words(0, 0, 0, True), f"This run looked at no resources. {said}")
        self.assertNotIn("first time", words(5, 5, 5, True), "a resource that no hash and no assumption covers is the only one that is new, and the note does not count them")


class WhatTheEarlierRunsLookedAt(unittest.TestCase):
    NOW = FIRST_DAY + dt.timedelta(days=30)

    def record(self, n, days_ago, **more):
        return current(run_id=f"run{n:03d}", at=stamp(self.NOW - dt.timedelta(days=days_ago)), **more)

    def store(self, *records):
        store = MemoryStore()
        for record in records:
            store.investigation_put(record)
        return store

    def test_the_hashes_and_the_kinds_of_the_runs_of_the_last_days_and_no_others(self):
        store = self.store(self.record(1, 22, profiled=("aaaaaaaaaaaa",), kinds=(["contoso.a/x", "l"],)), self.record(2, 20, profiled=("bbbbbbbbbbbb", "cccccccccccc"), kinds=(["contoso.b/y", "lm"],)),
                           self.record(3, 1, profiled=("cccccccccccc", "dddddddddddd"), kinds=(["contoso.c/z", "d"], ["contoso.b/y", "d"])))
        self.assertEqual(activity.earlier(store, self.NOW), ({"bbbbbbbbbbbb", "cccccccccccc", "dddddddddddd"}, {"contoso.b/y", "contoso.c/z"}, frozenset()), "a run of 22 days ago is outside the window of 21")

    def test_a_run_of_exactly_the_window_is_inside_it_and_one_second_older_is_not(self):
        edge = self.NOW - dt.timedelta(days=activity.LOOKED_DAYS)
        store = self.store(current(run_id="a", at=stamp(edge), profiled=("aaaaaaaaaaaa",)), current(run_id="b", at=stamp(edge - dt.timedelta(seconds=1)), profiled=("bbbbbbbbbbbb",)))
        self.assertEqual(activity.earlier(store, self.NOW)[0], {"aaaaaaaaaaaa"})

    def test_a_store_that_cannot_be_read_or_that_holds_nothing_remembers_nothing(self):
        class Down(MemoryStore):
            def investigations_recent(self, limit=KEPT_INVESTIGATIONS):
                raise StoreError("the table service is down")

        self.assertIsNone(activity.earlier(Down(), self.NOW), "None says that the memory could not be read: an empty memory is another thing")
        self.assertEqual(activity.earlier(MemoryStore(), self.NOW), (frozenset(), frozenset(), frozenset()))

    def test_the_kinds_that_the_records_without_a_hash_touched_are_the_ones_that_have_the_dearest_taken_as_looked_at_and_a_record_that_touched_no_kind_assumes_nothing(self):
        before = self.record(1, 3, kinds=(["contoso.a/x", "l"],))  # no `profiled`: from before the hashes, or of a run that read no picture, and the two cannot be told apart
        hashed = self.record(2, 1, profiled=("aaaaaaaaaaaa",), kinds=(["contoso.b/y", "lmd"],))
        failed = self.record(3, 1)  # no hash and no kind: a run that failed early
        self.assertEqual(activity.earlier(self.store(before), self.NOW), (frozenset(), {"contoso.a/x"}, {"contoso.a/x"}), "a record in the window and no hash in any")
        self.assertEqual(activity.earlier(self.store(before, hashed), self.NOW), ({"aaaaaaaaaaaa"}, {"contoso.a/x", "contoso.b/y"}, {"contoso.a/x"}), "a record with a hash does not end it, and its own kinds are not assumed")
        self.assertEqual(activity.earlier(self.store(failed, hashed), self.NOW)[2], frozenset(), "a record that touched no kind assumes nothing")
        self.assertEqual(activity.earlier(self.store(hashed), self.NOW)[2], frozenset(), "every record holds a hash: the real memory alone")
        self.assertEqual(activity.earlier(self.store(self.record(4, 22, kinds=(["contoso.a/x", "l"],)), hashed), self.NOW)[2], frozenset(), "the last record without a hash is older than the window")
        self.assertEqual(activity.earlier(self.store(), self.NOW)[2], frozenset(), "and with no record at all the first run has seen nothing")

    def test_the_store_keeps_the_runs_of_the_window_at_the_default_pace_of_the_timer_and_the_window_is_the_one_of_the_proposal(self):
        self.assertEqual((activity.LOOKED_DAYS, KEPT_INVESTIGATIONS), (21, 20))
        from cases import config
        self.assertGreaterEqual(KEPT_INVESTIGATIONS * config.DEFAULT_INVESTIGATE_EVERY_DAYS, activity.LOOKED_DAYS, "twenty runs, a week apart, are 140 days: the window is in the records")

    def test_the_hashes_that_the_beats_for_the_places_acted_on_in_the_last_days_and_no_others(self):
        store = self.store(self.record(1, 22, acted=("aaaaaaaaaaaa",)), self.record(2, 20, acted=("bbbbbbbbbbbb", "cccccccccccc")),
                           self.record(3, 1, acted=("cccccccccccc", "dddddddddddd"), profiled=("eeeeeeeeeeee",)))
        self.assertEqual(activity.acted_earlier(store, self.NOW), {"bbbbbbbbbbbb", "cccccccccccc", "dddddddddddd"}, "a run of 22 days ago is outside the window, and a picture that was read in passing is no look at a place")
        edge = self.NOW - dt.timedelta(days=activity.LOOKED_DAYS)
        store = self.store(current(run_id="a", at=stamp(edge), acted=("aaaaaaaaaaaa",)), current(run_id="b", at=stamp(edge - dt.timedelta(seconds=1)), acted=("bbbbbbbbbbbb",)))
        self.assertEqual(activity.acted_earlier(store, self.NOW), {"aaaaaaaaaaaa"}, "the window is the one of the memory of the pictures")

    def test_a_record_from_before_the_field_a_store_that_holds_nothing_and_one_that_cannot_be_read_remember_no_place_acted_on(self):
        class Down(MemoryStore):
            def investigations_recent(self, limit=KEPT_INVESTIGATIONS):
                raise StoreError("the table service is down")

        self.assertEqual(activity.acted_earlier(self.store(self.record(1, 1, profiled=("aaaaaaaaaaaa",), kinds=(["contoso.a/x", "l"],))), self.NOW), frozenset(),
                         "a run from before the field looked at no place that anyone can tell: every resource in those places is one that no run acted on")
        self.assertEqual(activity.acted_earlier(MemoryStore(), self.NOW), frozenset())
        self.assertEqual(activity.acted_earlier(Down(), self.NOW), frozenset(), "a memory that cannot be read changes the order of the first beats and nothing else")

    def test_a_record_of_another_version_of_the_evidence_counts_for_nothing_so_that_what_was_shown_less_is_looked_at_again(self):
        old, newer = self.record(1, 2, evidence=0, profiled=("aaaaaaaaaaaa",), acted=("aaaaaaaaaaaa",), kinds=(["contoso.a/x", "lmd"],)), self.record(2, 2, evidence=activity.EVIDENCE + 1, profiled=("bbbbbbbbbbbb",), acted=("bbbbbbbbbbbb",))
        kept = self.record(3, 1, profiled=("cccccccccccc",), acted=("cccccccccccc",), kinds=(["contoso.c/z", "d"],))
        self.assertEqual(activity.earlier(self.store(old, newer), self.NOW), (frozenset(), frozenset(), frozenset()), "the runs of a version of the evidence other than this one looked at nothing that this one shows")
        self.assertEqual(activity.acted_earlier(self.store(old, newer), self.NOW), frozenset())
        self.assertEqual(activity.earlier(self.store(old, newer, kept), self.NOW), ({"cccccccccccc"}, {"contoso.c/z"}, frozenset()), "and the runs of this one count beside them")
        self.assertEqual(activity.acted_earlier(self.store(old, newer, kept), self.NOW), {"cccccccccccc"})
        self.assertEqual(InvestigationRecord(run_id="a", at=stamp(self.NOW)).evidence, 0, "a record from before has the version 0, which is no version that a run has")
        self.assertGreater(activity.EVIDENCE, 0)


class WhatTheRecordKeepsOfWhatWasLookedAt(unittest.TestCase):
    def made(self, box, **more):
        s = type("S", (), {})()
        s.settings, s.history, s.harness = ti.make_settings(), type("H", (), {"run_id": "r" * 32})(), None
        out = ti.investigate.Investigation(ran=True, toolbox=box, **more)
        return activity.record_of(s, out, {}, trigger="timer", at="2026-11-04T12:00:00Z", seconds=10)

    def test_the_record_holds_the_sorted_hashes_of_the_pictures_that_the_beats_for_the_places_read_and_no_more_than_it_has_room_for(self):
        self.assertEqual(self.made(None, acted={"b" * 12, "a" * 12}).acted, ("a" * 12, "b" * 12))
        self.assertEqual(self.made(None).evidence, activity.EVIDENCE, "and the version of the evidence that the run showed, which decides whether the next run counts them")
        self.assertEqual(self.made(None).acted, (), "a run whose beats went to no place that a change may be made in has none")
        record = self.made(None, acted={f"{n:012x}" for n in range(activity.MAX_ACTED + 20)})
        self.assertEqual(len(record.acted), activity.MAX_ACTED)
        self.assertLess(len(record.to_json()), 30000 // 4)

    def test_the_record_holds_the_sorted_hashes_of_the_pictures_and_no_id_and_no_name(self):
        estate = profiled(3)
        box = toolbox(estate)
        ask(box, "list_resources", type=WIDGET)
        ask(box, "profile", handles=["r3", "r1"])
        record = self.made(box)
        self.assertEqual(record.profiled, tuple(sorted(digest(estate.id_of(name)) for name in ("w1", "w3"))))
        text = record.to_json()
        for found in estate.rows:
            self.assertNotIn(found["id"].lower(), text.lower())
            self.assertNotIn(found["name"], text)
        self.assertNotIn("/subscriptions/", text)
        self.assertEqual(InvestigationRecord.from_json(text), record)

    def test_a_record_that_has_no_toolbox_or_one_that_looked_at_nothing_holds_none(self):
        self.assertEqual(self.made(None).profiled, ())
        self.assertEqual(self.made(toolbox(widgets(2))).profiled, ())

    def test_a_record_keeps_at_most_as_many_hashes_as_it_has_room_for(self):
        class Many:
            handles, log = {}, []

            @staticmethod
            def looked_at():
                return frozenset(f"{n:012x}" for n in range(activity.MAX_PROFILED + 50))

        record = self.made(Many())
        self.assertEqual(len(record.profiled), activity.MAX_PROFILED)
        self.assertLess(len(record.to_json()), 30000 // 4, "a record with all of them is far below a row of the store")

    def test_a_record_from_before_the_field_reads_as_nothing_looked_at(self):
        old = InvestigationRecord.from_json(json.dumps({"run_id": "r", "at": "2026-11-05T05:30:00Z", "known": 3}))
        self.assertEqual((old.profiled, old.acted, old.known), ((), (), 3))


def costs_of(estate, count=12):
    return {estate.id_of(f"w{n}").lower(): 100.0 - n for n in range(1, count + 1)}


class ARunInTheLastDaysOfARun(unittest.TestCase):
    """The same estate of 12 resources of one kind, run again and again against one store: the seeds move on, and nothing that a person reads or the store keeps has an id."""

    def setUp(self):
        self.clock = ti.Moving()
        self.store = MemoryStore(clock=self.clock)

    VAULT = "fabrikam.store/vaults"

    def go(self, number, *, days=1, calls=(), script=None, store=None, error=None, vaults=0):
        """One run on the estate of 12 resources of one kind, and with `vaults`, one more kind of another provider (a beat of its own, after the first), the cheaper of the two."""
        self.clock.advance(days=days)
        estate = profiled(12)
        costs = costs_of(estate)
        if vaults:
            estate.rows += [row(self.VAULT, f"v{n}") for n in range(1, vaults + 1)]
            estate.cost_rows += [(SUB, 50.0 - n, estate.id_of(f"v{n}").lower(), "Example Service") for n in range(1, vaults + 1)]
            estate.definitions[self.VAULT] = estate.definitions[WIDGET]
            costs.update({estate.id_of(f"v{n}").lower(): 50.0 - n for n in range(1, vaults + 1)})
        box = toolbox(estate)
        self.spied = []
        real = box.call

        def spy(name, arguments):
            text = real(name, arguments)
            self.spied.append((name, arguments, text, box.rotate))
            return text

        box.call = spy
        found = [{"error": error}] if error else [script or tbeats.script(calls=calls)] + ([tbeats.script()] if vaults else [])
        h = ti.Harness(tbeats.BeatFoundry(found), box, ti.make_settings(investigate_beats=3, investigate_max_seconds=1080, investigate_beat_calls=8, investigate_beat_seconds=100), clock=self.clock,
                       extras=ti.loop_for(self.clock, store or self.store))
        h.s.history.run_id = f"{number:032d}"
        h.contexts = {SUB: Context(locks=[], recent=set(), managed_groups=set(), costs=costs, currency="USD")}
        h.notes.append("a note of the Watch from before the investigation")
        h.go()
        return h, estate, box

    @staticmethod
    def seeded(h, box, beat=0):
        body = json.loads(h.foundry.investigator_runs()[beat]["input"])
        return [box.handles[p["handle"]].name for answer in body.get("pictures", []) for p in answer["profiles"]], body

    def test_three_runs_in_a_row_seed_the_dearest_five_then_the_next_five_then_the_last_two_and_the_dearest_again(self):
        first, _, box = self.go(1)
        self.assertEqual(self.seeded(first, box)[0], ["w1", "w2", "w3", "w4", "w5"])
        second, _, box = self.go(2)
        self.assertEqual(self.seeded(second, box)[0], ["w6", "w7", "w8", "w9", "w10"])
        third, _, box = self.go(3)
        self.assertEqual(self.seeded(third, box)[0], ["w11", "w12", "w1", "w2", "w3"])

    def test_the_beat_is_told_how_many_of_its_resources_were_looked_at_only_when_some_were(self):
        told = []
        for number in (1, 2, 3):
            h, _, box = self.go(number)
            told.append(self.seeded(h, box)[1].get("lookedAt"))
        self.assertEqual(told, [None, {"days": 21, "resources": 5}, {"days": 21, "resources": 10}])

    def test_the_records_hold_the_hashes_of_what_each_run_looked_at_and_the_note_and_the_history_say_it_in_counts(self):
        notes, finished = [], []
        for number in (1, 2, 3):
            h, estate, box = self.go(number)
            notes.append([n for n in h.notes if n.startswith("This run looked at")])
            finished.append({key: h.of("investigation.finished")[0].get(key) for key in ("profiled", "firstTime", "inWindow")})
            self.assertEqual(h.notes[0], notes[-1][0], "the first of the notes of the run: a run keeps its first twenty, and this is the one that says what it looked at")
        self.assertEqual(notes, [["This run looked at 5 resources, all of them for the first time in 21 days."],
                                 ["This run looked at 5 resources, all of them for the first time in 21 days. In 21 days the runs looked at 10 resources."],
                                 ["This run looked at 5 resources, 2 of them for the first time in 21 days. In 21 days the runs looked at 12 resources."]])
        self.assertEqual(finished, [{"profiled": 5, "firstTime": 5, "inWindow": 5}, {"profiled": 5, "firstTime": 5, "inWindow": 10}, {"profiled": 5, "firstTime": 2, "inWindow": 12}])
        oldest, middle, newest = reversed(self.store.investigations_recent())
        self.assertEqual(oldest.profiled, tuple(sorted(digest(estate.id_of(f"w{n}")) for n in range(1, 6))))
        self.assertEqual(middle.profiled, tuple(sorted(digest(estate.id_of(f"w{n}")) for n in range(6, 11))))
        self.assertEqual(len(newest.profiled), 5)

    def test_a_window_that_has_expired_brings_the_resources_back(self):
        self.go(1)
        later, _, box = self.go(2, days=22)
        self.assertEqual(self.seeded(later, box)[0], ["w1", "w2", "w3", "w4", "w5"], "the first run is 22 days old and no longer counts")
        self.assertNotIn("lookedAt", self.seeded(later, box)[1])
        self.assertEqual([n for n in later.notes if n.startswith("This run")], ["This run looked at 5 resources, all of them for the first time in 21 days."])

    def test_a_kind_that_was_all_looked_at_still_gives_a_seed_and_the_beat_is_not_empty(self):
        everything = tuple(sorted(digest(f"{estate_id}") for estate_id in costs_of(profiled(12))))
        self.store.investigation_put(current(run_id="a" * 32, at=stamp(self.clock() - dt.timedelta(days=1)), profiled=everything))
        h, _, box = self.go(2)
        names, body = self.seeded(h, box)
        self.assertEqual(names, ["w1", "w2", "w3", "w4", "w5"], "the dearest first, as when nothing was looked at")
        self.assertEqual((body["lookedAt"], [e["end"] for e in h.of("investigation.beat")]), ({"days": 21, "resources": 12}, ["answered"]))

    def test_the_listing_of_the_investigator_is_the_dearest_first_while_the_listing_of_code_is_not(self):
        self.go(1)
        ask_all = {"type": WIDGET, "order_by": "cost", "limit": 12, "offset": None}
        h, _, box = self.go(2, script=tbeats.script(calls=(("list_resources", ask_all),)))
        code, agent = [(name, text, rotating) for name, _, text, rotating in self.spied if name == "list_resources"]
        self.assertEqual((code[2], agent[2]), (True, False), "only the read that code makes for the seed asks for what was not looked at first")
        self.assertEqual(named(box, json.loads(agent[1])), [f"w{n}" for n in range(1, 13)])
        self.assertEqual(named(box, json.loads(code[1]))[:5], ["w6", "w7", "w8", "w9", "w10"])
        self.assertFalse(box.rotate)

    def test_what_the_investigator_profiles_itself_is_looked_at_too(self):
        ask_all = {"type": WIDGET, "order_by": "cost", "limit": 12, "offset": None}
        calls = (("list_resources", ask_all), ("profile", {"handles": ["r11"], "days": None, "grain": None}))  # the seed showed r1 to r5, so the listing shows w6 to w12 as r6 to r12
        h, estate, box = self.go(1, script=tbeats.script(calls=calls))
        (kept,) = self.store.investigations_recent()
        self.assertEqual((len(kept.profiled), digest(estate.id_of("w11")) in kept.profiled), (6, True), "the five of the seed and the one that the Investigator asked for")
        self.assertEqual(h.of("investigation.finished")[0]["profiled"], 6)
        later, _, box = self.go(2)
        self.assertEqual(self.seeded(later, box)[0], ["w6", "w7", "w8", "w9", "w10"], "w11 is not one of them: it was looked at")
        third, _, box = self.go(3)
        self.assertEqual(self.seeded(third, box)[0], ["w12", "w1", "w2", "w3", "w4"], "w11 is looked at, so w12 is the only one that no run saw")

    def test_a_run_that_ends_early_keeps_what_it_looked_at_and_the_next_one_moves_on(self):
        h, estate, box = self.go(1, error=ti.FoundryError("the project is busy"))
        (kept,) = self.store.investigations_recent()
        self.assertEqual((kept.end, len(kept.profiled)), ("failed", 5))
        second, _, box = self.go(2)
        self.assertEqual(self.seeded(second, box)[0], ["w6", "w7", "w8", "w9", "w10"])
        self.assertEqual([n for n in h.notes if n.startswith("This run")], ["This run looked at 5 resources, all of them for the first time in 21 days."])

    def test_a_store_that_cannot_be_read_gives_the_order_that_it_always_was_and_the_run_says_so_and_claims_nothing_of_what_is_new(self):
        class Down(MemoryStore):
            def investigations_recent(self, limit=KEPT_INVESTIGATIONS):
                raise StoreError("the table service is down")

        h, _, box = self.go(1, store=Down(clock=self.clock))
        self.assertEqual(self.seeded(h, box)[0], ["w1", "w2", "w3", "w4", "w5"])
        (finished,) = h.of("investigation.finished")
        self.assertTrue(finished["ok"])
        self.assertIn("The earlier investigations could not be read, so this run took the dearest resources first.", h.notes)
        self.assertIn("The earlier investigations could not be read, so this run took the dearest resources first.", [e.get("note") for e in h.of("run.note")], "the History has it too")
        self.assertEqual([n for n in h.notes if n.startswith("This run looked at")], [], "no claim of what is new against a memory that was not read")
        self.assertEqual({key: finished.get(key) for key in ("profiled", "firstTime", "inWindow")}, {"profiled": 5, "firstTime": None, "inWindow": None}, "what the run looked at is a fact, what is new is not")

    def test_a_memory_that_was_read_and_is_empty_says_nothing_of_a_failure(self):
        h, _, _ = self.go(1)
        self.assertFalse([n for n in h.notes if "could not be read" in n])
        self.assertEqual(h.of("investigation.finished")[0].get("firstTime"), 5)

    def legacy(self, days_ago=2, run_id="old", kinds=((WIDGET, "lmd"),)):
        """A record as the runs before the hashes wrote it: it has no `profiled`, and the kinds that the run touched."""
        self.store.investigation_put(InvestigationRecord.from_json(json.dumps({"run_id": run_id, "at": stamp(self.clock() - dt.timedelta(days=days_ago)), "end": "answered", "known": 3, "evidence": activity.EVIDENCE,
                                                                               "kinds": [list(kind) for kind in kinds]})))

    def test_the_first_run_after_records_from_before_the_hashes_takes_the_dearest_five_of_the_kinds_that_they_touched_as_seen_and_seeds_the_next_five(self):
        self.legacy()
        h, estate, box = self.go(1)
        names, body = self.seeded(h, box)
        self.assertEqual(names, ["w6", "w7", "w8", "w9", "w10"], "rotation starts at once")
        self.assertEqual(body["lookedAt"], {"days": 21, "resources": beats.SEED_RESOURCES}, "it says five: the dearest five of the kind that the old record touched, and the beat has that kind, were counted as looked at")
        (kept,) = [record for record in self.store.investigations_recent() if record.run_id == f"{1:032d}"]
        self.assertEqual(kept.profiled, tuple(sorted(digest(estate.id_of(f"w{n}")) for n in range(6, 11))), "the record holds what this run read and no hash of what was only assumed")
        said = ["This run looked at 5 resources. Some of the earlier runs were not recorded by resource, so the dearest resources of the kinds that they looked at were counted as seen."]
        self.assertEqual([n for n in h.notes if n.startswith("This run")], said)
        self.assertEqual(h.notes[0], said[0])
        finished = h.of("investigation.finished")[0]
        self.assertEqual({key: finished.get(key) for key in ("profiled", "firstTime", "inWindow")}, {"profiled": 5, "firstTime": None, "inWindow": None}, "no count of what is new: it would rest on the assumption")

    def test_with_no_record_at_all_the_first_run_is_in_the_old_order_and_what_it_looked_at_is_new(self):
        h, _, box = self.go(1)
        names, body = self.seeded(h, box)
        self.assertEqual((names, body.get("lookedAt"), box.backfill), (["w1", "w2", "w3", "w4", "w5"], None, {}))
        self.assertEqual([n for n in h.notes if n.startswith("This run")], ["This run looked at 5 resources, all of them for the first time in 21 days."], "no earlier run: the claim is true")

    def test_a_kind_that_no_record_touched_has_nothing_taken_as_looked_at_and_the_beat_of_it_is_told_of_none(self):
        self.legacy()  # it touched the widgets and nothing else
        h, _, box = self.go(1, vaults=6)
        (first, first_body), (second, second_body) = self.seeded(h, box, 0), self.seeded(h, box, 1)
        self.assertEqual((first_body["beat"]["focus"], second_body["beat"]["focus"]), ([WIDGET], [self.VAULT]))
        self.assertEqual((first, first_body["lookedAt"]), (["w6", "w7", "w8", "w9", "w10"], {"days": 21, "resources": 5}))
        self.assertEqual((second, second_body.get("lookedAt")), (["v1", "v2", "v3", "v4", "v5"], None), "the dearest five of a kind that nobody looked at, and nothing is said of looking")
        self.assertEqual(box.backfill, {WIDGET: beats.SEED_RESOURCES})

    def test_a_record_with_hashes_beside_one_from_before_both_apply_and_the_beat_is_told_of_the_assumed_and_the_real_together_and_none_twice(self):
        self.legacy()
        estate = profiled(12)
        self.store.investigation_put(current(run_id="b" * 32, at=stamp(self.clock() - dt.timedelta(days=1)), profiled=tuple(sorted(digest(estate.id_of(f"w{n}")) for n in (4, 6, 7)))))
        h, _, box = self.go(1)
        names, body = self.seeded(h, box)
        self.assertEqual((names, body["lookedAt"], box.backfill), (["w8", "w9", "w10", "w11", "w12"], {"days": 21, "resources": 7}, {WIDGET: beats.SEED_RESOURCES}), "w1 to w5 are assumed and w6 and w7 are in a hash (w4 is both): seven, and the five that nobody saw")
        self.assertEqual([n for n in h.notes if n.startswith("This run")], ["This run looked at 5 resources. Some of the earlier runs were not recorded by resource, so the dearest resources of the kinds that they looked at were counted as seen."])

    def test_a_record_that_touched_no_kind_assumes_nothing_beside_real_hashes_and_the_seeds_are_the_dearest_that_nobody_saw(self):
        self.legacy(kinds=())  # a run that failed early: no hash and no kind
        estate = profiled(12)
        self.store.investigation_put(current(run_id="b" * 32, at=stamp(self.clock() - dt.timedelta(days=1)), kinds=([WIDGET, "lmd"],), profiled=tuple(sorted(digest(estate.id_of(f"w{n}")) for n in range(6, 11)))))
        h, _, box = self.go(1)
        names, body = self.seeded(h, box)
        self.assertEqual((names, body["lookedAt"], box.backfill), (["w1", "w2", "w3", "w4", "w5"], {"days": 21, "resources": 5}, {}), "w1 to w5 are not in a hash, and nothing says that an older run looked at them")
        self.assertEqual([n for n in h.notes if n.startswith("This run")], ["This run looked at 5 resources, all of them for the first time in 21 days. In 21 days the runs looked at 10 resources."])

    def test_a_record_from_before_the_hashes_that_is_older_than_the_window_assumes_nothing(self):
        self.legacy(days_ago=22)
        h, _, box = self.go(1)
        names, body = self.seeded(h, box)
        self.assertEqual((names, body.get("lookedAt"), box.backfill), (["w1", "w2", "w3", "w4", "w5"], None, {}))

    def test_the_assumption_lasts_while_a_record_without_hashes_is_in_the_window_and_the_hashes_of_the_runs_after_it_count_on_top_of_it(self):
        self.legacy()
        first, _, box = self.go(1)
        self.assertEqual(self.seeded(first, box)[0], ["w6", "w7", "w8", "w9", "w10"])
        second, _, box = self.go(2)
        names, body = self.seeded(second, box)
        self.assertEqual((names, box.backfill), (["w11", "w12", "w1", "w2", "w3"], {WIDGET: beats.SEED_RESOURCES}), "the five that were assumed and the five of the first run were looked at: the two that nobody saw come first, and not w1 to w5 again")
        self.assertEqual(body["lookedAt"], {"days": 21, "resources": 10})
        self.assertEqual([n for n in second.notes if n.startswith("This run")], ["This run looked at 5 resources. Some of the earlier runs were not recorded by resource, so the dearest resources of the kinds that they looked at were counted as seen."])
        finished = second.of("investigation.finished")[0]
        self.assertEqual({key: finished.get(key) for key in ("profiled", "firstTime", "inWindow")}, {"profiled": 5, "firstTime": None, "inWindow": None}, "no count of what is new while some of what is seen is assumed")
        third, _, box = self.go(3)
        names, body = self.seeded(third, box)
        self.assertEqual((names, body["lookedAt"], [e["end"] for e in third.of("investigation.beat")]), (["w1", "w2", "w3", "w4", "w5"], {"days": 21, "resources": 12}, ["answered"]), "all twelve are looked at: the dearest first, and the beat is not empty")

    def test_the_assumption_ends_when_the_last_record_without_hashes_leaves_the_window_and_the_real_hashes_rule_alone(self):
        self.legacy()
        self.go(1)
        later, _, box = self.go(2, days=19)  # the record from before is 22 days old now, and the run before it 19
        names, body = self.seeded(later, box)
        self.assertEqual((names, body["lookedAt"], box.backfill), (["w1", "w2", "w3", "w4", "w5"], {"days": 21, "resources": 5}, {}), "only the five of the first run are seen")
        self.assertEqual([n for n in later.notes if n.startswith("This run")], ["This run looked at 5 resources, all of them for the first time in 21 days. In 21 days the runs looked at 10 resources."])

    def test_the_listing_of_the_investigator_is_the_dearest_first_while_the_dearest_five_are_assumed_to_be_looked_at(self):
        self.legacy()
        ask_all = {"type": WIDGET, "order_by": "cost", "limit": 12, "offset": None}
        h, _, box = self.go(1, script=tbeats.script(calls=(("list_resources", ask_all),)))
        code, agent = [(name, text, rotating) for name, _, text, rotating in self.spied if name == "list_resources"]
        self.assertEqual((code[2], agent[2]), (True, False))
        self.assertEqual(named(box, json.loads(agent[1])), [f"w{n}" for n in range(1, 13)])
        self.assertEqual(named(box, json.loads(code[1]))[:5], ["w6", "w7", "w8", "w9", "w10"])

    def test_no_resource_id_or_name_is_in_the_record_the_events_or_the_notes(self):
        for number in (1, 2):
            h, estate, _ = self.go(number)
        text = "\n".join([self.store.investigations_recent()[0].to_json(), json.dumps(h.events), "\n".join(h.notes), "\n".join(h.messages)]).lower()
        for found in estate.rows:
            self.assertNotIn(found["id"].lower(), text)
            self.assertNotRegex(text, rf"\b{found['name']}\b")
        self.assertNotIn("/subscriptions/", text)
        self.assertNotIn(SUB, text)
        self.assertNotRegex(json.dumps([h.of("investigation.finished")]), r"/subscriptions|widgets/w")

    def test_a_run_with_no_picture_and_no_memory_says_nothing_of_it_and_its_history_line_is_the_one_that_it_always_was(self):
        empty = ti.Harness(tbeats.BeatFoundry([tbeats.script()]), tbeats.SeedToolbox({}), ti.make_settings(), with_store=True)
        empty.go()
        self.assertEqual([n for n in empty.notes if n.startswith("This run")], [])
        self.assertTrue(empty.of("investigation.finished") and not {"profiled", "firstTime", "inWindow"} & set(empty.of("investigation.finished")[0]))

    def test_a_run_that_looked_at_nothing_in_a_window_that_holds_some_says_so(self):
        self.store.investigation_put(current(run_id="a" * 32, at=stamp(self.clock() - dt.timedelta(days=2)), profiled=("aaaaaaaaaaaa", "bbbbbbbbbbbb")))
        quiet = ti.Harness(tbeats.BeatFoundry([tbeats.script()]), tbeats.SeedToolbox({}), ti.make_settings(), extras=ti.loop_for(self.clock, self.store), clock=self.clock)
        quiet.go()
        self.assertEqual([n for n in quiet.notes if n.startswith("This run")], ["This run looked at no resources. In 21 days the runs looked at 2 resources."])
        self.assertEqual({key: quiet.of("investigation.finished")[0].get(key) for key in ("profiled", "firstTime", "inWindow")}, {"profiled": 0, "firstTime": 0, "inWindow": 2})


class WhatALaterBeatOfTheSameRunSeeds(unittest.TestCase):
    """The seeds of a beat start from what neither the earlier runs nor this run looked at (the term of the run in the order of the listing is intended): a resource whose picture the Investigator of
    the first beat asked for is not seeded again by a later beat, also in a first run with an empty memory. The first beat of such a run is in the order that it always was."""

    VAULT = "fabrikam.store/vaults"

    def test_a_second_beat_does_not_seed_what_the_first_beat_profiled_and_the_first_beat_of_a_first_run_is_in_the_old_order(self):
        estate = profiled(6)
        estate.rows += [row(self.VAULT, f"v{n}") for n in range(1, 7)]
        estate.cost_rows += [(SUB, 50.0 - n, estate.id_of(f"v{n}").lower(), "Example Service") for n in range(1, 7)]
        estate.definitions[self.VAULT] = estate.definitions[WIDGET]
        box = toolbox(estate)
        listing = ("list_resources", {"type": self.VAULT, "order_by": "cost", "limit": 12, "offset": None})
        pictured = ("profile", {"handles": ["r6"], "days": None, "grain": None})  # the seed of the first beat showed r1 to r5, so the vaults that it lists are r6 to r11, the dearest first
        h = ti.Harness(tbeats.BeatFoundry([tbeats.script(calls=(listing, pictured)), tbeats.script()]), box,
                       ti.make_settings(investigate_beats=3, investigate_max_seconds=1080, investigate_beat_calls=8, investigate_beat_seconds=100), with_store=True)
        h.contexts = {SUB: Context(locks=[], recent=set(), managed_groups=set(), costs={line[2]: line[1] for line in estate.cost_rows}, currency="USD")}
        h.go()
        first, second = [json.loads(run["input"]) for run in h.foundry.investigator_runs()]
        names = lambda body: [box.handles[p["handle"]].name for answer in body["pictures"] for p in answer["profiles"]]  # noqa: E731
        self.assertEqual((first["beat"]["focus"], second["beat"]["focus"]), ([WIDGET], [self.VAULT]))
        self.assertEqual(names(first), ["w1", "w2", "w3", "w4", "w5"], "the first beat of a first run: the dearest five")
        self.assertIn(digest(estate.id_of("v1")), box.looked_at(), "the Investigator of the first beat read the picture of the dearest vault")
        self.assertEqual(names(second), ["v2", "v3", "v4", "v5", "v6"], "and the second beat leaves it for the last")


class TheLastBeatOfARunNamesTheKindsThatNoRunTouched(unittest.TestCase):
    def test_a_run_plans_its_last_beat_from_the_kinds_that_the_records_of_the_window_say_were_touched(self):
        clock = ti.Moving()
        kinds = {f"contoso.thing{n:02d}/kind": 100.0 - n for n in range(20)}
        found, costs = tbeats.pooled(kinds, per_kind=1)
        touched = list(kinds)[:3]
        store = MemoryStore(clock=clock)
        store.investigation_put(current(run_id="a" * 32, at=stamp(clock() - dt.timedelta(days=2)), kinds=tuple([kind, "l"] for kind in touched)))
        h = ti.Harness(tbeats.BeatFoundry([tbeats.script(), tbeats.script()]), tbeats.SeedToolbox(found), ti.make_settings(investigate_beats=2, investigate_max_seconds=1080, investigate_beat_calls=8,
                                                                                                                         investigate_beat_seconds=100), clock=clock, extras=ti.loop_for(clock, store))
        h.contexts = {SUB: Context(locks=[], recent=set(), managed_groups=set(), costs=costs, currency="USD")}
        h.go()
        inputs = [json.loads(run["input"]) for run in h.foundry.investigator_runs()]
        self.assertEqual(inputs[0]["beat"]["focus"], list(kinds)[:1], "the dearest kind has a beat of its own, whatever was touched")
        self.assertEqual(inputs[1]["beat"]["focus"], list(kinds)[3:11], "the dearest kinds that no run touched, and not the two of the others that were")
        self.assertEqual(inputs[1]["beat"]["moreKinds"], 19 - 8, "the kinds that it does not name are counted as before")


if __name__ == "__main__":
    unittest.main()

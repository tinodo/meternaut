"""The replay of the patterns (cases/replay.py) over what a toolbox holds, and the account that the toolbox gives of what it holds (Toolbox.held).

A pattern is counted on the resources of its kind that a run listed and that have every value its conditions compare; a resource whose value is not known is left out of both counts, and the
planted resources are counted apart (docs/proposals/34-playbook.md). Every name is invented (AGENTS.md rule 17).
"""
import unittest

from cases import playbook, replay
from cases.models import PatternRecord

import test_investigate as ti
from test_toolbox import DISK, ask, standard, toolbox

KIND = "contoso.compute/rigs"
OTHER = "fabrikam.store/vaults"
NOW = "2026-12-07T10:00:00Z"
TAG = "meternaut-planted"
STOPPED = {"on": "property", "name": "state", "op": "eq", "value": "Stopped"}
IDLE = {"on": "metric", "name": "Requests", "stat": "total", "days": 30, "op": "le", "value": 0}
BUSY_DAYS = {"on": "metric", "name": "Requests", "stat": "daysWithData", "days": 30, "op": "ge", "value": 30}


def stated(*conditions, kind=KIND, **more) -> PatternRecord:
    when = playbook.parse_conditions(list(conditions))
    return PatternRecord(pattern_id=playbook.pattern_id(kind, "delete", when), kind=kind, basis="no-usage", proposal="delete", when=when, **more)


def rig(number, state="Stopped", kind=KIND, **tags):
    """A resource of a kind as the toolbox shows it to code: the resource, its typed properties and its handle."""
    return ti.resource(number, resource_type=kind, tags=tags), ({"state": state} if state is not None else {}), f"r{number}"


def measured(total, days=30, days_with_data=30) -> dict:
    return {"metrics": {"Requests": {"total": total, "days": days, "days_with_data": days_with_data}}}


class Holding:
    """What the replay asks of a toolbox: `held(kind)` gives the resources of a kind that a read listed, each with its typed properties and its handle, and `evidence` the measurements of the resources that
    were measured."""

    def __init__(self, rows=None, evidence=None):
        self.rows, self.evidence = rows or {}, evidence or {}

    def held(self, kind):
        return list(self.rows.get(kind, []))


def run(box, patterns, *, load=None, limit=12, loads=3, tag=TAG):
    return replay.run(box, patterns, NOW, tag, load, limit, loads)


class WhatAReplayCounts(unittest.TestCase):
    def test_a_pattern_is_counted_on_the_resources_of_its_kind_that_have_every_value_that_it_compares(self):
        box = Holding({KIND: [rig(1), rig(2), rig(3, "Running"), rig(4, None)], OTHER: [rig(5, kind=OTHER)]})
        (counted,) = run(box, [stated(STOPPED)])
        self.assertEqual((counted.replayed, counted.hits, counted.replays, counted.status, counted.last_replay_at), (3, 2, 1, "shadow", NOW), "the fourth has no state: it is neither a hit nor a miss")

    def test_the_counts_are_those_of_the_latest_replay_and_are_never_added_up(self):
        (first,) = run(Holding({KIND: [rig(1), rig(2), rig(3, "Running")]}), [stated(STOPPED)])
        (second,) = run(Holding({KIND: [rig(1), rig(2)]}), [first])
        self.assertEqual((first.replayed, first.hits, second.replayed, second.hits, second.replays), (3, 2, 2, 2, 2))

    def test_a_measurement_is_read_only_over_exactly_the_window_that_the_condition_names(self):
        rows = [rig(n, None) for n in (1, 2, 3, 4)]
        box = Holding({KIND: rows}, {"r1": measured(0), "r2": measured(5), "r3": measured(0, days=7, days_with_data=7)})
        (counted,) = run(box, [stated(IDLE)])
        self.assertEqual((counted.replayed, counted.hits), (2, 1), "r3 was measured over 7 days and r4 not at all: neither is a resource that fails")

    def test_each_statistic_of_a_measurement_is_read_under_the_key_that_the_toolbox_records_it_under(self):
        box = Holding({KIND: [rig(1, None), rig(2, None)]}, {"r1": measured(40, days_with_data=30), "r2": measured(40, days_with_data=12)})
        (counted,) = run(box, [stated(BUSY_DAYS)])
        self.assertEqual((counted.replayed, counted.hits), (2, 1))

    def test_a_property_and_a_measurement_are_both_needed_and_a_resource_that_fails_one_fails_the_pattern(self):
        box = Holding({KIND: [rig(1), rig(2, "Running"), rig(3)]}, {"r1": measured(0), "r2": measured(0), "r3": measured(9)})
        (counted,) = run(box, [stated(STOPPED, IDLE)])
        self.assertEqual((counted.replayed, counted.hits), (3, 1))

    def test_a_resource_with_no_handle_has_no_measurement_and_a_pattern_of_a_measurement_does_not_count_it(self):
        box = Holding({KIND: [(rig(1)[0], {}, ""), rig(2, None)]}, {"r2": measured(0)})
        (counted,) = run(box, [stated(IDLE)])
        self.assertEqual((counted.replayed, counted.hits), (1, 1))

    def test_a_pattern_that_no_resource_can_be_counted_for_is_left_as_it_is(self):
        self.assertEqual(run(Holding({KIND: [rig(1, None), rig(2, None)]}), [stated(STOPPED)]), [])
        self.assertEqual(run(Holding({OTHER: [rig(1, kind=OTHER)]}), [stated(STOPPED)]), [])


class WhatThePlantedResourcesAre(unittest.TestCase):
    def test_the_resources_that_carry_the_planted_tag_are_counted_apart_whatever_the_case_of_its_key(self):
        box = Holding({KIND: [rig(1, **{"Meternaut-Planted": "x"}), rig(2, "Running", **{TAG: ""}), rig(3), rig(4, owner="maya")]})
        (counted,) = run(box, [stated(STOPPED)])
        self.assertEqual((counted.replayed, counted.hits, counted.fixture_seen, counted.fixture_hits), (4, 3, 2, 1))

    def test_no_tag_set_counts_no_resource_as_planted(self):
        (counted,) = run(Holding({KIND: [rig(1, **{TAG: "x"})]}), [stated(STOPPED)], tag="")
        self.assertEqual((counted.replayed, counted.fixture_seen), (1, 0))

    def test_what_an_earlier_replay_met_of_them_is_not_taken_away_by_a_run_that_held_none(self):
        (first,) = run(Holding({KIND: [rig(1, **{TAG: "x"}), rig(2, **{TAG: "x"})]}), [stated(STOPPED)])
        (second,) = run(Holding({KIND: [rig(3)]}), [first])
        self.assertEqual((first.fixture_seen, second.fixture_seen, second.fixture_hits, second.replayed), (2, 2, 2, 1))


class WhichPatternsAreReplayed(unittest.TestCase):
    def test_a_kind_that_the_run_did_not_list_is_listed_for_a_pattern_and_for_no_more_kinds_than_are_allowed(self):
        kinds = [f"contoso.compute/k{n}" for n in range(4)]
        box, loaded = Holding(), []

        def load(kind):
            loaded.append(kind)
            box.rows[kind] = [rig(1, kind=kind)]

        changed = run(box, [stated(STOPPED, kind=kind) for kind in kinds], load=load, loads=3)
        self.assertEqual((len(loaded), len(changed)), (3, 3), "the fourth kind is left for a later run")
        self.assertEqual(sorted(p.kind for p in changed), sorted(loaded))

    def test_a_listing_that_fails_leaves_its_pattern_as_it_was_and_the_others_are_replayed(self):
        box = Holding({KIND: [rig(1)]})

        def load(kind):
            raise RuntimeError("the read failed")

        changed = run(box, [stated(STOPPED, kind=OTHER), stated(STOPPED)], load=load)
        self.assertEqual([p.kind for p in changed], [KIND])

    def test_no_listing_is_asked_for_when_the_caller_gives_none(self):
        self.assertEqual(run(Holding(), [stated(STOPPED)], load=None), [])

    def test_the_kinds_that_the_run_holds_come_first_then_the_pattern_that_was_replayed_longest_ago_and_the_limit_holds(self):
        old, new, here = stated(STOPPED, kind="a.old/x", last_replay_at="2026-11-01T09:00:00Z"), stated(STOPPED, kind="b.new/x", last_replay_at="2026-12-01T09:00:00Z"), stated(STOPPED)
        box, loaded = Holding({KIND: [rig(1)]}), []

        def load(kind):
            loaded.append(kind)
            box.rows[kind] = [rig(1, kind=kind)]

        self.assertEqual([p.pattern_id for p in run(box, [new, old, here], limit=1)], [here.pattern_id])
        self.assertEqual([p.pattern_id for p in run(box, [new, old, here], limit=2, load=load)], [here.pattern_id, old.pattern_id])
        self.assertEqual(loaded, ["a.old/x"])

    def test_a_pattern_whose_stored_conditions_are_not_valid_is_skipped_and_never_stops_the_replay(self):
        edited = (PatternRecord(pattern_id="edited00001", kind=KIND, when=({"on": "property"},)),
                  PatternRecord(pattern_id="edited00002", kind=KIND, when=("not a condition",)),
                  PatternRecord(pattern_id="edited00003", kind=KIND, when=({"on": "property", "name": "state", "op": "nearly", "value": "Stopped"},)))
        changed = run(Holding({KIND: [rig(1)]}), [*edited, stated(STOPPED)])
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0].when, playbook.parse_conditions([STOPPED]))


class WhatTheToolboxHolds(unittest.TestCase):
    def test_it_holds_nothing_of_a_type_that_no_read_listed(self):
        self.assertEqual(toolbox(standard()).held(DISK), [])

    def test_it_holds_every_resource_of_a_type_that_a_read_listed_with_its_typed_properties_and_gives_a_handle_only_to_the_ones_that_an_answer_showed(self):
        estate = standard()
        box = toolbox(estate)
        listed = ask(box, "list_resources", type=DISK, limit=1)
        reads = len(estate.calls)
        rows = box.held(DISK)
        self.assertEqual(len(estate.calls), reads, "it reads nothing")
        self.assertEqual({resource.name: handle for resource, _, handle in rows}, {"disk-a": listed["rows"][0][0], "disk-b": "", "disk-c": ""})
        by_name = {resource.name: (properties, resource.tags) for resource, properties, _ in rows}
        self.assertEqual((by_name["disk-a"][0]["diskState"], by_name["disk-a"][0]["diskSizeGB"], by_name["disk-a"][1]), ("Unattached", 128, {"owner": "maya"}), "a number stays a number")
        self.assertEqual(by_name["disk-b"][0], {"diskState": "Attached", "diskSizeGB": 64})

    def test_every_resource_has_its_handle_once_a_listing_showed_them_all_and_a_replay_can_then_count_the_listed_resources(self):
        box = toolbox(standard())
        listed = ask(box, "list_resources", type=DISK)
        rows = box.held(DISK)
        self.assertEqual(sorted(handle for _, _, handle in rows), sorted(row[0] for row in listed["rows"]))
        unattached = stated({"on": "property", "name": "diskState", "op": "eq", "value": "Unattached"}, kind=DISK)
        (counted,) = replay.run(box, [unattached], NOW, TAG, None, 12, 3)
        self.assertEqual((counted.replayed, counted.hits), (3, 2))


if __name__ == "__main__":
    unittest.main()

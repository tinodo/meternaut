"""The replay of the patterns (cases/replay.py) over what a toolbox holds, and the account that the toolbox gives of what it holds (Toolbox.held).

A pattern is counted on the resources of its kind that a run listed and that have every value its conditions compare; a resource whose value is not known is left out of both counts, and the
planted resources are counted apart (docs/proposals/34-playbook.md). Every name is invented (AGENTS.md rule 17).
"""
import unittest

from cases import activity, playbook, replay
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


def tagged(resource) -> bool:
    """A planted rule for the tests of the replay: the tag, whatever the case of its key. The rule of the app is held by the investigation's own tests (WhatAReplayOfARunNeeds)."""
    return any(str(key).lower() == TAG for key in resource.tags)


def run(box, patterns, *, load=None, limit=12, loads=3, planted=None):
    return replay.run(box, patterns, NOW, planted, load, limit, loads)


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

    def test_a_pattern_that_no_resource_can_be_counted_for_keeps_its_counts_and_has_the_day_of_the_attempt(self):
        for box in (Holding({KIND: [rig(1, None), rig(2, None)]}), Holding({OTHER: [rig(1, kind=OTHER)]})):
            (attempted,) = run(box, [stated(STOPPED, replayed=7, hits=6, replays=2, status="shadow")])
            self.assertEqual((attempted.replayed, attempted.hits, attempted.replays, attempted.status, attempted.last_replay_at), (7, 6, 2, "shadow", NOW))


class WhatAnAdvisorItemConfirms(unittest.TestCase):
    @staticmethod
    def item(**more) -> dict:
        """An Advisor item as the toolbox records it for a resource that an answer showed."""
        return {"savingUsdMonth": 12.0, "annualSavings": 144.0, "currency": "USD", "impact": "Medium", "typeId": "abc", "term": None, "lookback": None, "reservedType": None, "sku": None, **more}

    def test_a_cost_item_of_advisor_for_a_resource_that_fits_the_pattern_confirms_it(self):
        box = Holding({KIND: [rig(1), rig(2)]}, {"r1": {"advisor": [self.item()]}})
        (counted,) = run(box, [stated(STOPPED)])
        self.assertEqual((counted.confirmed, counted.confirmed_at), (("advisor",), NOW))

    def test_an_item_for_a_resource_that_does_not_fit_and_an_item_that_buys_a_commitment_confirm_nothing(self):
        box = Holding({KIND: [rig(1, "Running"), rig(2), rig(3)]}, {"r1": {"advisor": [self.item()]}, "r2": {"advisor": [self.item(term="P1Y"), self.item(reservedType="VirtualMachines")]}, "r3": {"advisor": []}})
        (counted,) = run(box, [stated(STOPPED)])
        self.assertEqual((counted.confirmed, counted.confirmed_at), ((), ""))
        self.assertFalse(replay.advised(None) or replay.advised({"advisor": "text"}) or replay.advised({"advisor": ["not an item"]}), "a record that is not an item of Advisor is none")

    def test_the_confirmation_stays_when_a_later_run_shows_no_item_and_is_kept_once(self):
        (first,) = run(Holding({KIND: [rig(1)]}, {"r1": {"advisor": [self.item()]}}), [stated(STOPPED)])
        (second,) = run(Holding({KIND: [rig(1)]}, {"r1": {"advisor": [self.item()]}}), [first])
        (third,) = run(Holding({KIND: [rig(1)]}), [second])
        self.assertEqual((first.confirmed, second.confirmed, third.confirmed), (("advisor",),) * 3)


class WhatThePlantedResourcesAre(unittest.TestCase):
    def test_the_resources_that_the_rule_says_are_planted_are_counted_apart(self):
        box = Holding({KIND: [rig(1, **{"Meternaut-Planted": "x"}), rig(2, "Running", **{TAG: ""}), rig(3), rig(4, owner="maya")]})
        (counted,) = run(box, [stated(STOPPED)], planted=tagged)
        self.assertEqual((counted.replayed, counted.hits, counted.fixture_seen, counted.fixture_hits), (4, 3, 2, 1))

    def test_with_no_rule_no_resource_is_planted(self):
        (counted,) = run(Holding({KIND: [rig(1, **{TAG: "x"})]}), [stated(STOPPED)])
        self.assertEqual((counted.replayed, counted.fixture_seen), (1, 0))

    def test_what_an_earlier_replay_met_of_them_is_not_taken_away_by_a_run_that_held_none(self):
        (first,) = run(Holding({KIND: [rig(1, **{TAG: "x"}), rig(2, **{TAG: "x"})]}), [stated(STOPPED)], planted=tagged)
        (second,) = run(Holding({KIND: [rig(3)]}), [first], planted=tagged)
        self.assertEqual((first.fixture_seen, second.fixture_seen, second.fixture_hits, second.replayed), (2, 2, 2, 1))


class WhichPatternsAreReplayed(unittest.TestCase):
    def test_a_kind_that_the_run_did_not_list_is_read_for_a_pattern_and_for_no_more_kinds_than_are_allowed(self):
        kinds = [f"contoso.compute/k{n}" for n in range(4)]
        box, loaded = Holding(), []

        def load(kind):
            loaded.append(kind)
            box.rows[kind] = [rig(1, kind=kind)]

        changed = run(box, [stated(STOPPED, kind=kind) for kind in kinds], load=load, loads=3)
        self.assertEqual((len(loaded), len(changed), sorted(p.kind for p in changed if p.replays)), (3, 4, sorted(loaded)), "the fourth kind has the attempt only, and is read in a later run")

    def test_a_kind_is_read_once_whatever_the_number_of_its_patterns_and_the_reads_are_counted_for_kinds(self):
        empty = "gone.kind/x"
        patterns = [stated({**STOPPED, "value": f"v{n}"}, kind=empty) for n in range(4)] + [stated(STOPPED)]
        box, loaded = Holding(), []

        def load(kind):
            loaded.append(kind)
            if kind == KIND:
                box.rows[KIND] = [rig(1)]

        changed = run(box, patterns, load=load, loads=2)
        self.assertEqual(sorted(loaded), sorted([empty, KIND]), "four patterns of a kind with nothing in it take one read, and the kind that has resources is read")
        self.assertEqual(sorted(p.kind for p in changed if p.replays), [KIND])

    def test_a_pattern_of_measurements_alone_is_given_no_read_of_its_kind_because_a_read_for_the_replay_shows_no_measurement(self):
        loaded = []
        (attempted,) = run(Holding(), [stated(IDLE)], load=loaded.append)
        self.assertEqual((loaded, attempted.replays, attempted.last_replay_at), ([], 0, NOW))
        (mixed,) = run(Holding(), [stated(IDLE, STOPPED)], load=loaded.append)
        self.assertEqual((loaded, mixed.replays), ([KIND], 0), "a property may be known for a resource that no tool showed, so a pattern with one is given the read")

    def test_a_read_that_fails_leaves_its_pattern_with_the_attempt_and_the_others_are_replayed(self):
        box = Holding({KIND: [rig(1)]})

        def load(kind):
            raise RuntimeError("the read failed")

        changed = {p.kind: p for p in run(box, [stated(STOPPED, kind=OTHER), stated(STOPPED)], load=load)}
        self.assertEqual((changed[KIND].replays, changed[OTHER].replays, changed[OTHER].last_replay_at), (1, 0, NOW))

    def test_no_kind_is_read_when_the_caller_gives_no_reader_or_allows_none(self):
        asked = []
        for load, loads in ((None, 3), (asked.append, 0)):
            changed = run(Holding(), [stated(STOPPED)], load=load, loads=loads)
            self.assertEqual([(p.replays, p.last_replay_at) for p in changed], [(0, NOW)])
        self.assertEqual(asked, [])

    def test_a_pattern_that_cannot_be_counted_does_not_keep_the_ones_that_can_out_because_every_pattern_is_tried_in_turn(self):
        patterns = [stated({**IDLE, "value": n}) for n in range(5)] + [stated(STOPPED)]
        box, tried = Holding({KIND: [rig(1), rig(2)]}), set()
        for turn in range(3):
            changed = {p.pattern_id: p for p in replay.run(box, patterns, f"2026-12-0{turn + 1}T10:00:00Z", None, None, 2, 3)}
            patterns = [changed.get(p.pattern_id, p) for p in patterns]
            tried |= set(changed)
        self.assertEqual(tried, {p.pattern_id for p in patterns}, "six patterns, two to a turn: all of them were tried in three turns")
        self.assertEqual([p.when[0]["name"] for p in patterns if p.replays], ["state"], "the one that a resource could be counted for was counted, and none of the others")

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
        (counted,) = replay.run(box, [unattached], NOW, None, None, 12, 3)
        self.assertEqual((counted.replayed, counted.hits), (3, 2))

    def test_a_type_that_no_read_listed_is_read_by_one_query_and_is_no_call_of_a_tool_no_handle_and_no_look_at_the_type(self):
        estate = standard()
        box = toolbox(estate)
        self.assertTrue(box.hold(DISK))
        self.assertEqual((estate.graph_names().count("type-resources"), box.log, box.extra_calls, box.handles), (1, [], 0, {}))
        rows = box.held(DISK)
        self.assertEqual(sorted(resource.name for resource, _, _ in rows), ["disk-a", "disk-b", "disk-c"])
        self.assertEqual({handle for _, _, handle in rows}, {""}, "no answer showed a resource, so none has a handle")
        self.assertEqual(activity.touched(box, {DISK}), {}, "the record of the run does not say that a type was looked at that only a replay read")
        reads = len(estate.calls)
        self.assertTrue(box.hold(DISK))
        self.assertEqual(len(estate.calls), reads, "a type that is held is not read again")
        listed = ask(box, "list_resources", type=DISK)
        self.assertEqual(sorted(handle for _, _, handle in box.held(DISK)), sorted(row[0] for row in listed["rows"]), "a later listing of the agent gives the resources their handles")
        self.assertEqual(estate.graph_names().count("type-resources"), 1)

    def test_a_text_that_is_no_type_is_not_asked_for_and_a_read_that_fails_leaves_the_type_as_it_was(self):
        estate = standard()
        box = toolbox(estate)
        for text in ("not a type", "microsoft.compute/disks' | take 1 //", "", None, 5):
            self.assertFalse(box.hold(text), text)
        self.assertEqual(estate.calls, [], "nothing was read for them")
        estate.failures["graph:type-resources"] = 403
        self.assertFalse(box.hold(DISK))
        self.assertEqual(box.held(DISK), [])


if __name__ == "__main__":
    unittest.main()

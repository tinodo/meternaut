"""What an investigation does with the Playbook (docs/proposals/34-playbook.md, part 2): the rule that the Investigator states with a finding and that code checks against what the tools showed, the pattern
that is kept from it, what a run records of the resources that it assessed, what the second review says that it is missing, and what a beat is told of what earlier runs concluded.

The fakes are those of test_investigate.py and test_beats.py. Every name is invented (AGENTS.md rule 17).
"""
import datetime as dt
import json
import unittest
from dataclasses import asdict
from types import SimpleNamespace
from unittest import mock

from support import NOW, SUBSCRIPTION

import test_beats as tbe
import test_investigate as ti
from cases import agents, investigate, playbook, replay, roles
from cases.detectors import Context
from cases.memory_store import stamp
from cases.models import MISSING_EVIDENCE, OBSERVATION_FATES, PatternRecord, StoreError
from cases.toolbox import seen_hash, type_word

KIND = "microsoft.example/things"
IDLE = {"on": "metric", "name": "MetricA", "stat": "total", "days": 30, "op": "le", "value": 0}
STOPPED = {"on": "property", "name": "state", "op": "eq", "value": "Stopped"}
RUN = "r" * 32  # the id of the run that the harness makes


def stated(kind=KIND, status="shadow", conditions=(IDLE,), **more) -> PatternRecord:
    when = playbook.parse_conditions(list(conditions))
    return PatternRecord(pattern_id=playbook.pattern_id(kind, "delete", when), kind=kind, basis="no-usage", proposal="delete", when=when, status=status, **more)


class HeldToolbox(ti.FakeToolbox):
    """A FakeToolbox that says to code what the real one says of the resources that a run listed (Toolbox.held): every resource of a kind with its typed properties, which are those of its evidence, and
    its handle. `hold` reads nothing, as it has no estate to read."""

    def held(self, kind):
        return [(r, dict(self.evidence.get(r.handle, {}).get("properties", {})), r.handle) for r in self.handles.values() if r.resource_type == kind]

    def hold(self, kind):
        return False


def harness(*findings, toolbox=None, skeptic=None, extras=None, **settings) -> ti.Harness:
    foundry = ti.FakeFoundry(ti.answer(*findings), skeptic)
    return ti.Harness(foundry, toolbox or HeldToolbox(), ti.make_settings(**settings), with_store=extras is None, extras=extras)


def checked(rule, handles=("r1", "r2"), resources=None, evidence=None):
    """The rule of a finding after code checked it against what the tools showed, as the investigation does right after it verified the finding."""
    box = ti.FakeToolbox(resources, evidence)
    found, _, _ = investigate.parse_finding(1, ti.finding(handles=handles, rule=rule))
    found.handles = list(handles)
    investigate._rule_fits(found, box)
    return found


class WhatTheInvestigatorStates(unittest.TestCase):
    def test_a_rule_is_read_with_its_finding_and_one_that_cannot_be_read_is_dropped_with_a_word_and_never_the_finding(self):
        found, _, _ = investigate.parse_finding(1, ti.finding(rule=[IDLE]))
        self.assertEqual((found.rule, found.rule_note), (playbook.parse_conditions([IDLE]), ""))
        too_many = [{**IDLE, "value": n} for n in range(playbook.MAX_CONDITIONS + 1)]
        for bad in ("a text", too_many, [{"on": "magic"}], [{**IDLE, "days": 31}], [{**IDLE, "op": "about"}]):
            found, _, _ = investigate.parse_finding(1, ti.finding(rule=bad))
            self.assertEqual((found.rule, found.reason), (None, None), bad)
            self.assertIn("valid conditions, so it was dropped", found.rule_note, bad)
        for none in ([], None, "", {}):
            found, _, _ = investigate.parse_finding(1, ti.finding(rule=none))
            self.assertEqual((found.rule, found.rule_note, found.reason), (None, "", None), f"{none!r}: the form shows rule, so a rule that is left empty is no rule and no fault")
        found, _, _ = investigate.parse_finding(1, ti.finding())
        self.assertEqual((found.rule, found.rule_note), (None, ""))

    def test_the_second_review_says_what_it_is_missing_in_words_of_the_list_when_it_is_not_sure_or_disagrees_and_in_no_other_case(self):
        def verdict(word, **more):
            return json.dumps({"verdicts": [{"index": 0, "verdict": word, "objections": ["It may be in use."], "summary": "Not settled.", **more}]})

        for word in ("unsure", "disagree"):
            (answer,) = investigate.parse_verdicts(verdict(word, missing=["longer-window", "price"]), 1).values()
            self.assertEqual(answer.missing, ("longer-window", "price"), word)
        (answer,) = investigate.parse_verdicts(verdict("agree", missing=["price"]), 1).values()
        self.assertEqual(answer.missing, (), "a review that agrees has nothing missing")
        (answer,) = investigate.parse_verdicts(verdict("unsure", missing=["price", "a free text of the model", 5, "price", "history"]), 1).values()
        self.assertEqual(answer.missing, ("price", "history"), "a word that is not on the list and a word said twice are left out")
        (answer,) = investigate.parse_verdicts(verdict("unsure", missing=list(MISSING_EVIDENCE)), 1).values()
        self.assertEqual((answer.missing, len(answer.missing)), (MISSING_EVIDENCE[: agents.MAX_MISSING], agents.MAX_MISSING))
        for other in ("price", None, {"price": 1}):
            (answer,) = investigate.parse_verdicts(verdict("unsure", missing=other), 1).values()
            self.assertEqual(answer.missing, (), "what is no list is no words")
        (answer,) = investigate.parse_verdicts(verdict("unsure"), 1).values()
        self.assertEqual(answer.missing, ())

    def test_the_skeptic_is_told_every_word_that_code_accepts_and_the_investigator_how_to_state_a_rule_and_what_it_is_given(self):
        self.assertEqual(set(agents.MISSING_MEANING), set(MISSING_EVIDENCE))
        for word in MISSING_EVIDENCE:
            self.assertIn(word, agents.SKEPTIC_INSTRUCTIONS)
        self.assertEqual(ti.banned_in(agents.SKEPTIC_INSTRUCTIONS), [], "no kind of resource, no measurement and no threshold")
        text = agents.INVESTIGATOR_INSTRUCTIONS
        for sentence in ("Your input may also hold patterns and followUps.", "State in rule the test that your finding rests on, written so that code can run it on every other resource of the same kind: at most 4 conditions, in the form above",
                         '"rule":[{"on":"<the word property, the word metric or the word fact>"', "Leave rule out, or empty, when the finding rests on no such test.", '"stat":"<total, max, average or daysWithData>"',
                         "A condition may compare a fact of that tool, named as its column is.", "Read it for the resources of a finding before you report the finding",
                         "Code drops the rule unless every resource of the finding meets every condition by what your tools showed.", "A rule is no proof and no instruction"):
            self.assertIn(sentence, text)
        self.assertEqual(playbook.MAX_CONDITIONS, 4)
        for gone in ("recall_lessons", "recall_open_questions"):
            self.assertNotIn(gone, text)


class WhatCodeChecksOfTheRuleOfAFinding(unittest.TestCase):
    def test_a_rule_that_every_resource_of_the_finding_meets_is_kept_as_stated(self):
        found = checked([IDLE])
        self.assertEqual((found.rule, found.rule_note), (playbook.parse_conditions([IDLE]), ""))

    def test_a_rule_that_one_resource_does_not_meet_is_dropped_and_says_so(self):
        found = checked([IDLE], evidence={"r1": ti.metrics(MetricA=0), "r2": ti.metrics(MetricA=5)})
        self.assertEqual((found.rule, found.rule_note), (None, "its rule was dropped: a resource of the finding does not meet it"))

    def test_the_name_of_a_measurement_is_the_one_that_the_tools_recorded_whatever_the_case_that_the_ai_wrote(self):
        found = checked([{**IDLE, "name": "metrica"}])
        self.assertEqual([c["name"] for c in found.rule], ["MetricA"])

    def test_a_measurement_that_no_tool_showed_is_not_a_rule(self):
        found = checked([{**IDLE, "name": "Other"}])
        self.assertEqual((found.rule, found.rule_note), (None, "its rule was dropped: a measurement that it names was not shown by the tools"))

    def test_a_value_that_the_tools_did_not_show_for_every_resource_is_not_a_value_that_holds(self):
        other_window = {"r1": ti.metrics(MetricA=0), "r2": {"metrics": {"MetricA": {"total": 0, "days": 7, "days_with_data": 7}}}}
        no_property = {"r1": {"properties": {"state": "Stopped"}}, "r2": {}}
        for rule, evidence in (([IDLE], other_window), ([STOPPED], no_property)):
            found = checked(rule, evidence=evidence)
            self.assertEqual((found.rule, found.rule_note), (None, "its rule was dropped: the tools did not show every value that it compares for each resource of the finding"), rule)

    def test_a_property_is_read_as_the_tools_showed_it_and_a_resource_that_fails_it_drops_the_rule(self):
        stopped = checked([STOPPED], evidence={"r1": {"properties": {"state": "Stopped"}}, "r2": {"properties": {"state": "stopped"}}})
        self.assertEqual(stopped.rule, playbook.parse_conditions([STOPPED]), "a word is compared whatever its case")
        running = checked([STOPPED], evidence={"r1": {"properties": {"state": "Stopped"}}, "r2": {"properties": {"state": "Running"}}})
        self.assertEqual((running.rule, running.rule_note), (None, "its rule was dropped: a resource of the finding does not meet it"))

    def test_the_resources_of_a_finding_that_are_of_two_kinds_have_no_rule(self):
        resources = [ti.resource(1), ti.resource(2, resource_type="microsoft.example/gadgets")]
        found = checked([IDLE], resources=resources, evidence={"r1": ti.metrics(MetricA=0), "r2": ti.metrics(MetricA=0)})
        self.assertEqual((found.rule, found.rule_note), (None, "its rule was dropped: its resources are not of one kind"))

    def test_a_finding_with_no_rule_is_left_as_it_is(self):
        found = checked(None)
        self.assertEqual((found.rule, found.rule_note), (None, ""))


class WhatARunKeeps(unittest.TestCase):
    def test_a_rule_that_held_for_every_resource_of_a_finding_the_second_ai_did_not_disagree_with_is_kept_as_a_pattern_and_replayed_over_its_kind_at_the_end_of_the_run(self):
        h = harness(ti.finding(rule=[IDLE]))
        h.go()
        (pattern,) = h.store.patterns_all()
        self.assertEqual((pattern.kind, pattern.basis, pattern.proposal, pattern.when, pattern.source, pattern.proposed_run, pattern.refound),
                         (KIND, "no-usage", "delete", playbook.parse_conditions([IDLE]), "ai", RUN, 0))
        self.assertEqual((pattern.status, pattern.replayed, pattern.hits, pattern.replays, pattern.last_replay_at), ("shadow", 5, 5, 1, stamp(NOW)), "checked on the five resources of the kind that the run held")
        self.assertEqual({case.learned.get("pattern") for case in h.store.cases_recent()}, {pattern.pattern_id}, "what becomes of the request is counted for the pattern")
        self.assertIn("finding 1: its rule is a new pattern of its kind", h.notes)
        self.assertIn("the playbook kept 1 pattern, replayed 1 and recorded 2 resources that this run assessed", h.notes)

    def test_the_same_rule_stated_in_a_later_run_is_the_same_pattern_and_is_counted(self):
        first = harness(ti.finding(handles=["r1", "r2"], rule=[IDLE]))
        first.go()
        second = harness(ti.finding(handles=["r3", "r4"], rule=[IDLE]), extras=first.extras)
        second.go()
        (pattern,) = second.store.patterns_all()
        self.assertEqual((pattern.refound, pattern.replays), (1, 2))
        self.assertIn("finding 1: its rule is a known pattern of its kind", second.notes)

    def test_a_rule_that_a_resource_of_its_finding_does_not_meet_is_no_pattern_and_the_note_says_why(self):
        evidence = {"r1": ti.metrics(MetricA=0), "r2": ti.metrics(MetricA=3)}
        finding = ti.finding(basis="low-usage", proposal="investigate", evidence=[ti.entry("r1", "MetricA", 0), ti.entry("r2", "MetricA", 3)], rule=[IDLE])
        h = harness(finding, toolbox=HeldToolbox(None, evidence))
        h.go()
        self.assertEqual(h.store.patterns_all(), [])
        self.assertIn("finding 1: its rule was dropped: a resource of the finding does not meet it", h.notes)
        self.assertEqual({"pattern" in case.learned for case in h.store.cases_recent()}, {False})

    def test_no_pattern_is_kept_from_a_finding_that_the_second_ai_disagreed_with_and_one_it_was_not_sure_of_is(self):
        for verdict, kept in (("disagree", 0), ("unsure", 1), ("agree", 1)):
            with self.subTest(verdict):
                h = harness(ti.finding(rule=[IDLE]), skeptic=ti.verdicts((verdict, ("It may be in use.",) if verdict != "agree" else (), "Judged.")))
                h.go()
                self.assertEqual(len(h.store.patterns_all()), kept)

    def test_a_run_keeps_three_patterns_at_most_and_says_so_for_the_others(self):
        findings = [ti.finding(handles=[f"r{n}"], rule=[{**IDLE, "value": n}]) for n in range(1, 5)]
        h = harness(*findings)
        h.go()
        self.assertEqual(len(h.store.patterns_all()), playbook.MAX_PROPOSED)
        self.assertIn(f"finding 4: its rule was not kept, because a run keeps {playbook.MAX_PROPOSED} patterns at most", h.notes)

    def test_a_kind_that_has_six_patterns_that_are_not_stopped_keeps_no_more_and_a_stopped_one_takes_no_place(self):
        h = harness(ti.finding(rule=[{**IDLE, "value": 99}]))
        for n in range(playbook.MAX_PER_KIND):
            h.store.pattern_put(stated(conditions=[{**IDLE, "value": 100 + n}], status="retired" if n == 0 else "shadow"))
        h.go()
        self.assertEqual(len(h.store.patterns_all()), playbook.MAX_PER_KIND + 1, "five that run and a stopped one leave room for one")
        h = harness(ti.finding(rule=[{**IDLE, "value": 99}]))
        for n in range(playbook.MAX_PER_KIND):
            h.store.pattern_put(stated(conditions=[{**IDLE, "value": 100 + n}]))
        h.go()
        self.assertEqual(len(h.store.patterns_all()), playbook.MAX_PER_KIND)
        self.assertIn(f"finding 1: its rule was not kept, because its kind has {playbook.MAX_PER_KIND} patterns that are not stopped", h.notes)

    def test_a_store_that_cannot_be_read_keeps_no_pattern_and_the_run_goes_on_and_says_so(self):
        h = harness(ti.finding(rule=[IDLE]))
        with mock.patch.object(h.store, "patterns_all", side_effect=StoreError("the table is down")):
            result = h.go()
        self.assertEqual((result.state, result.cases), ("ran", 2))
        self.assertTrue(any(note.startswith("what earlier runs concluded could not be read, so this run starts without it") for note in h.notes), h.notes)
        self.assertTrue(any(note.startswith("the patterns could not be read, so the rules of the findings were not kept") for note in h.notes), h.notes)

    def test_a_fault_of_the_playbook_costs_the_run_nothing_that_it_found_and_a_note_says_where(self):
        for where, target, words in (("the rules", (playbook, "propose"), "the playbook stopped while keeping the rules of the findings (RuntimeError: boom)"),
                                     ("the replay", (replay, "run"), "the playbook stopped while replaying the patterns (RuntimeError: boom)"),
                                     ("the record", (playbook, "observe"), "the playbook stopped while recording what the run concluded (RuntimeError: boom)")):
            with self.subTest(where):
                h = harness(ti.finding(rule=[IDLE]))
                h.store.pattern_put(stated())  # so that a replay has a pattern to replay
                with mock.patch.object(*target, side_effect=RuntimeError("boom")):
                    result = h.go()
                self.assertEqual((result.state, result.cases), ("ran", 2))
                self.assertIn(words, h.notes)
                self.assertTrue(h.of("investigation.finished")[0]["ok"])


class WhatARunRecordsOfWhatItAssessed(unittest.TestCase):
    def requested(self):
        change, meters = ti.priced("r1", "r2", usd=40.0)
        finding = ti.finding(basis="low-usage", proposal="change", change=change, rule=[IDLE])
        return harness(finding, toolbox=HeldToolbox([ti.resource(n, cost_usd_30d=40.0) for n in (1, 2)], meters=meters))

    def test_each_resource_of_a_finding_is_a_record_with_what_the_second_ai_said_and_what_became_of_it_and_never_its_name_or_id(self):
        h = self.requested()
        h.go()
        records = {record.obs_id: record for record in h.store.observations_recent(100)}
        self.assertEqual(set(records), {f"{seen_hash(r.resource_id.lower())}-i" for r in h.toolbox.handles.values()})
        for record in records.values():
            self.assertEqual((record.kind, record.source, record.basis, record.proposal, record.verdict, record.fate, record.times, record.cost_usd_30d, record.run_id),
                             (KIND, "i", "low-usage", "change", "agree", "request", 1, 40.0, RUN))
        text = json.dumps([asdict(record) for record in records.values()])
        for hidden in ("thing-1", "thing-2", "rg-app", SUBSCRIPTION):
            self.assertNotIn(hidden, text)

    def test_a_request_that_was_made_is_counted_for_the_pattern_that_the_finding_stated(self):
        h = self.requested()
        h.go()
        (pattern,) = h.store.patterns_all()
        self.assertEqual((pattern.requests, pattern.approved), (2, 0))

    def test_a_second_review_that_was_not_sure_and_said_what_it_missed_leaves_a_follow_up_for_the_next_run(self):
        unsure = json.dumps({"verdicts": [{"index": 0, "verdict": "unsure", "objections": ["The window is short."], "summary": "Not settled.", "missing": ["longer-window", "price"]}]})
        h = harness(ti.finding(basis="low-usage", proposal="change"), skeptic=unsure)  # no saving is priced, so nobody is asked: a person has to judge it, and what was missing is what to read first
        h.go()
        records = h.store.observations_recent(100)
        self.assertEqual({(r.verdict, r.missing, r.fate) for r in records}, {("unsure", ("longer-window", "price"), "person")})
        self.assertEqual(len(playbook.followups(records, stamp(NOW))), 2)
        self.assertEqual(playbook.followup_kinds(playbook.followups(records, stamp(NOW))), [KIND])

    def test_a_resource_whose_picture_was_read_and_that_no_finding_names_is_looked_at_with_nothing_found(self):
        box = HeldToolbox()
        box.log.append({"name": "profile", "arguments": {}, "ok": True, "chars": 2, "read": {"r3": "m", "r4": "md", "r99": "m", "r1": "m"}})
        h = harness(ti.finding(handles=["r1", "r2"]), toolbox=box)
        h.go()
        records = {record.obs_id: record for record in h.store.observations_recent(100)}
        by_handle = {handle: records[f"{seen_hash(box.handles[handle].resource_id.lower())}-i"] for handle in ("r1", "r2", "r3", "r4")}
        self.assertEqual(len(records), 4, "r5 was not looked at, and r99 is no resource that a tool showed")
        self.assertEqual([(by_handle[handle].verdict, by_handle[handle].fate) for handle in ("r3", "r4")], [("", "none")] * 2)
        self.assertEqual([(by_handle[handle].verdict, by_handle[handle].proposal) for handle in ("r1", "r2")], [("agree", "delete")] * 2, "a resource of a finding keeps what the finding said")
        self.assertIn("the playbook kept 0 patterns, replayed 0 and recorded 4 resources that this run assessed", h.notes)

    def test_a_store_that_fails_while_the_run_is_recorded_stops_the_recording_with_a_note_and_not_the_run(self):
        h = harness(ti.finding())
        with mock.patch.object(h.store, "observation_put", side_effect=StoreError("the table is down")):
            result = h.go()
        self.assertEqual((result.state, result.cases), ("ran", 2))
        self.assertIn("what the run concluded could not be kept after 0 resources (the table is down)", h.notes)

    def test_a_run_with_no_store_assesses_without_recording_anything(self):
        h = ti.Harness(ti.FakeFoundry(ti.answer(ti.finding(rule=[IDLE]))), HeldToolbox(), ti.make_settings())
        result = h.go()
        self.assertEqual((result.state, result.cases), ("ran", 2), "the cases are counted, and nothing is kept without a store")
        self.assertFalse([note for note in h.notes if "playbook" in note])

    def concluded_before(self, h, handle, **more):
        """What an earlier run concluded about a resource of the toolbox of `h`, put in its store; the record is returned."""
        resource = h.toolbox.handles[handle]
        values = dict(resource_hash=seen_hash(resource.resource_id.lower()), kind=type_word(resource.resource_type), source="i", at="2026-10-01T10:00:00Z", run_id="earlier", basis="no-usage",
                      proposal="delete", confidence=0.8, verdict="unsure", missing=("price",), fate="person")
        values.update(more)
        record = playbook.observe(None, **values)
        h.store.observation_put(record)
        return record

    def observed(self, h, findings=(), profiled=()):
        """What `_observe` writes for these findings and for resources whose picture a call of the log says that it read."""
        if profiled:
            h.toolbox.log.append({"name": "profile", "arguments": {}, "ok": True, "chars": 2, "read": {handle: "m" for handle in profiled}})
        notes: list[str] = []
        return investigate._observe(h.s, list(findings), h.toolbox, notes.append), notes

    def finding_of(self, h, *items, verdict="agree", missing=()):
        """A finding of the toolbox of `h` whose resources are the handles of `items`: (handle, fate) with a case opened for it when the fate is a word, none when it is None."""
        lead = SimpleNamespace(cost_usd_30d=12.0)
        built = [investigate.Item(handle, lead, {}, shown=True, fate=fate) for handle, fate in items if fate is not None]
        return investigate.Finding(1, basis="low-usage", proposal="change", confidence=0.8, handles=[handle for handle, _ in items], items=built,
                                   verdict=roles.SkepticAnswer(verdict, (), "s", missing))

    def test_what_became_of_a_case_is_told_in_a_word_of_the_closed_list_and_a_finding_that_cannot_say_what_to_look_at_is_no_find(self):
        for fate, word in (("", "none"), ("request", "request"), ("managed", "request"), ("person", "person"), ("dropped", "dropped"), ("nothing", "dropped"), ("unchecked", "held"), ("impact", "held")):
            self.assertEqual(investigate._fate_word(fate), word, fate)
        self.assertLessEqual({investigate._fate_word(fate) for fate in ("", "request", "managed", "person", "dropped", "nothing", "unchecked", "impact")}, set(OBSERVATION_FATES))

    def test_a_resource_that_led_to_something_keeps_that_record_when_a_later_run_meets_it_again_and_reaches_no_conclusion(self):
        h = harness()
        before = self.concluded_before(h, "r1")
        written, _ = self.observed(h, [self.finding_of(h, ("r1", None))])
        self.assertEqual((written, h.store.observation_get(before.obs_id)), (0, before), "a finding that cites it again and has no case for it, because it was judged lately, replaces nothing")
        written, _ = self.observed(h, profiled=["r1"])
        self.assertEqual((written, h.store.observation_get(before.obs_id)), (0, before), "a picture of it that no finding follows replaces nothing either")

    def test_a_case_that_was_opened_again_replaces_what_an_earlier_run_concluded(self):
        h = harness()
        before = self.concluded_before(h, "r1")
        written, _ = self.observed(h, [self.finding_of(h, ("r1", "dropped"))])
        kept = h.store.observation_get(before.obs_id)
        self.assertEqual((written, kept.fate, kept.verdict, kept.missing, kept.times), (1, "dropped", "agree", (), 2))

    def test_what_an_earlier_run_found_nothing_in_is_updated_by_a_run_that_meets_it_again(self):
        h = harness()
        before = self.concluded_before(h, "r1", fate="none", verdict="", missing=())
        written, _ = self.observed(h, profiled=["r1"])
        kept = h.store.observation_get(before.obs_id)
        self.assertEqual((written, kept.times, kept.at), (1, 2, stamp(NOW)))

    def test_a_resource_that_no_record_has_is_recorded_as_dropped_or_guarded_when_its_finding_has_no_case_for_it(self):
        h = harness()
        for handle, guarded, fate in (("r1", 0, "dropped"), ("r2", 1, "guarded")):
            finding = self.finding_of(h, (handle, None))
            finding.guarded = guarded
            self.observed(h, [finding])
            record = h.store.observation_get(f"{seen_hash(h.toolbox.handles[handle].resource_id.lower())}-i")
            self.assertEqual((record.fate, record.verdict), (fate, ""), "the second review judged what a case was made for: a resource with none has no verdict")

    def test_at_most_as_many_resources_are_recorded_as_the_cap_says_and_the_dearest_are_kept(self):
        h = harness()
        with mock.patch.object(investigate, "MAX_OBSERVED", 2):
            written, _ = self.observed(h, profiled=["r1", "r3", "r4", "r5", "r2"])
        kept = {o.obs_id for o in h.store.observations_recent(100)}
        self.assertEqual((written, kept), (2, {f"{seen_hash(h.toolbox.handles[handle].resource_id.lower())}-i" for handle in ("r5", "r4")}), "r5 costs 50 and r4 costs 40")


class WhatAReplayOfARunNeeds(unittest.TestCase):
    def test_nothing_is_replayed_with_less_time_left_than_a_replay_needs_and_the_day_that_a_beat_was_given_the_pattern_is_kept_all_the_same(self):
        h = harness(ti.finding())
        pattern = stated()
        h.store.pattern_put(pattern)
        notes: list[str] = []
        self.assertEqual(investigate._replay(h.s, h.toolbox, notes.append, lambda kind: None, investigate.REPLAY_SECONDS - 1, (pattern.pattern_id, "not-a-pattern")), 0)
        kept = h.store.pattern_get(pattern.pattern_id)
        self.assertEqual((kept.replays, kept.used_at, notes), (0, stamp(NOW), []))
        self.assertEqual(investigate._replay(h.s, h.toolbox, notes.append, lambda kind: None, investigate.REPLAY_SECONDS, ()), 1)
        self.assertEqual(h.store.pattern_get(pattern.pattern_id).replays, 1)

    def test_a_pattern_that_was_stopped_is_not_replayed(self):
        h = harness(ti.finding())
        h.store.pattern_put(stated(status="retired"))
        self.assertEqual(investigate._replay(h.s, h.toolbox, lambda text: None, lambda kind: None, 600.0, ()), 0)

    def test_a_pattern_that_no_resource_could_be_counted_for_has_the_day_of_the_attempt_and_is_not_counted(self):
        h = harness(ti.finding())
        pattern = stated(conditions=[{**IDLE, "name": "Unmeasured"}], replayed=7, hits=6)
        h.store.pattern_put(pattern)
        self.assertEqual(investigate._replay(h.s, h.toolbox, lambda text: None, lambda kind: None, 600.0, ()), 0)
        kept = h.store.pattern_get(pattern.pattern_id)
        self.assertEqual((kept.replayed, kept.hits, kept.replays, kept.last_replay_at, kept.status), (7, 6, 0, stamp(NOW), "shadow"))

    def test_the_planted_resources_are_found_by_the_rule_of_the_app_and_not_by_the_tag_alone(self):
        disks = "microsoft.compute/disks"
        tag = {"meternaut-planted": "1"}

        def disk(number, name, **changes):
            return ti.resource(number, **{"resource_type": disks, "name": name, "resource_group": ti.GROUP, "tags": tag, **changes})

        resources = [disk(1, "planted-disk-a1"),  # planted: in a group of the app, with the tag, named as the planting names it
                     disk(2, "planted-disk-a2", tags={"Meternaut-Planted": "  "}),  # the tag has no value
                     disk(3, "a-disk"),  # the tag, but not named as the planting names a disk
                     disk(4, "planted-disk-a4", tags={}),  # the name, but no tag
                     disk(5, "planted-disk-a5", resource_group="rg-elsewhere")]  # outside the groups of the app
        evidence = {f"r{n}": {"properties": {"diskState": "Unattached"}} for n in range(1, 6)}
        h = harness(toolbox=HeldToolbox(resources, evidence))
        pattern = stated(disks, conditions=[{"on": "property", "name": "diskState", "op": "eq", "value": "Unattached"}])
        h.store.pattern_put(pattern)
        h.go()
        kept = h.store.pattern_get(pattern.pattern_id)
        self.assertEqual((kept.replayed, kept.hits, kept.fixture_seen, kept.fixture_hits), (5, 5, 1, 1))

    def test_a_replay_that_cannot_be_kept_says_so_and_counts_nothing(self):
        h = harness(ti.finding())
        h.store.pattern_put(stated())
        notes: list[str] = []
        with mock.patch.object(h.store, "pattern_put", side_effect=StoreError("the table is down")):
            self.assertEqual(investigate._replay(h.s, h.toolbox, notes.append, lambda kind: None, 600.0, ()), 0)
        self.assertEqual(notes, ["the replay of the patterns could not be kept (the table is down)"])

    def test_a_kind_that_no_beat_listed_is_read_by_the_replay_through_the_toolbox_and_no_call_of_a_tool_is_made_for_it(self):
        asked = []
        box = HeldToolbox([ti.resource(1)])
        box.hold = lambda kind: asked.append(kind) or True
        investigate._loaded(box)(KIND)
        self.assertEqual((asked, box.log), ([KIND], []))


class HeldSeedToolbox(tbe.SeedToolbox):
    """The toolbox of the beats of test_beats.py, with what the real one says to code about the resources that it listed."""

    def held(self, kind):
        return [(r, {}, r.handle) for r in self.by_kind.get(kind, [])]

    def hold(self, kind):
        return False


def rig(beats_, **settings) -> ti.Harness:
    found, costs = tbe.pooled()
    values = dict(investigate_beats=3, investigate_max_seconds=1080, investigate_beat_calls=8, investigate_beat_seconds=100)
    values.update(settings)
    h = ti.Harness(tbe.BeatFoundry(beats_), HeldSeedToolbox(found), ti.make_settings(**values), with_store=True)
    h.contexts = {SUBSCRIPTION: Context(locks=[], recent=set(), managed_groups=set(), costs=costs, currency="USD")}
    return h


def inputs_of(h) -> list[dict]:
    return [json.loads(run["input"]) for run in h.foundry.investigator_runs()]


def concluded(resource, **more):
    """What an earlier run concluded about a resource of the beats, as the record that it left."""
    values = dict(resource_hash=seen_hash(resource.resource_id.lower()), kind=type_word(resource.resource_type), source="i", at=stamp(NOW - dt.timedelta(days=3)), run_id="earlier",
                  basis="no-usage", proposal="delete", confidence=0.8, verdict="unsure", missing=("longer-window", "price"), fate="person")
    values.update(more)
    return playbook.observe(None, **values)


RIGS, VAULTS, LINKS = tbe.KINDS


class WhatABeatIsToldOfWhatEarlierRunsConcluded(unittest.TestCase):
    def test_a_beat_is_given_the_patterns_of_its_kinds_that_are_checked_or_in_use_and_no_others_and_the_day_that_they_were_given_is_kept(self):
        h = rig([tbe.script(), tbe.script(), tbe.script()])
        checked_one, proposed, in_use = stated(RIGS, "shadow", replayed=4, hits=3), stated(VAULTS, "proposed"), stated(LINKS, "active", confirmed=("fixture",))
        for pattern in (checked_one, proposed, in_use):
            h.store.pattern_put(pattern)
        h.go()
        given = [body.get("patterns") for body in inputs_of(h)]
        self.assertEqual(given, [[playbook.known(checked_one)], None, [playbook.known(in_use)]], "a pattern that was only proposed is not given, and a beat of another kind is given none")
        self.assertEqual([entry["state"] for body in inputs_of(h) for entry in body.get("patterns", [])], ["checked", "in use"])
        self.assertEqual(given[0][0]["fitted"], {"of": 4, "fit": 3})
        kept = {pattern.pattern_id: pattern for pattern in h.store.patterns_all()}
        self.assertEqual([kept[p.pattern_id].used_at for p in (checked_one, proposed, in_use)], [stamp(NOW), "", stamp(NOW)])
        self.assertEqual([(kept[p.pattern_id].status, kept[p.pattern_id].replays) for p in (checked_one, proposed, in_use)], [("shadow", 1), ("shadow", 1), ("active", 1)],
                         "every pattern was replayed over its kind at the end, and one that was only proposed is now checked on the estate")

    def test_a_pattern_whose_stored_conditions_were_edited_is_given_to_no_beat_and_stops_nothing(self):
        h = rig([tbe.script(), tbe.script(), tbe.script()])
        h.store.pattern_put(PatternRecord(pattern_id="edited00001", kind=RIGS, when=({"on": "property"},), status="shadow"))
        result = h.go()
        self.assertEqual(result.state, "ran")
        self.assertNotIn("patterns", inputs_of(h)[0])

    def test_one_session_for_the_whole_estate_is_given_no_patterns_and_no_follow_ups(self):
        h = rig([tbe.script()], investigate_beats=1)
        h.store.pattern_put(stated(RIGS))
        h.store.observation_put(concluded(h.toolbox.handles["r1"]))
        h.go()
        (body,) = inputs_of(h)
        self.assertEqual(list(body), ["budget"])

    def test_a_resource_that_the_second_review_was_not_sure_of_is_read_first_named_to_the_investigator_with_what_was_missing_and_its_kind_has_the_first_beat(self):
        h = rig([tbe.script(), tbe.script(), tbe.script()])
        h.store.observation_put(concluded(h.toolbox.handles["r4"]))
        h.go()
        bodies = inputs_of(h)
        self.assertEqual([body["beat"]["focus"] for body in bodies], [[VAULTS], [RIGS], [LINKS]], "after the follow-up the others keep the order of their cost")
        self.assertEqual(bodies[0]["followUps"], [{"handle": "r4", "missing": ["longer-window", "price"]}])
        self.assertEqual([[part["handle"] for answer in bodies[0]["pictures"] for part in answer["profiles"]]], [["r4", "r3"]], "the resource that was not settled is the first that is read")
        self.assertTrue(all("followUps" not in body for body in bodies[1:]))
        self.assertEqual([body["beat"]["of"] for body in bodies], [3, 3, 3])

    def test_what_is_not_a_follow_up_leaves_the_beats_as_they_were(self):
        plain = rig([tbe.script(), tbe.script(), tbe.script()])
        plain.go()
        for name, change in (("it agreed", dict(verdict="agree", missing=())), ("nothing was missing", dict(missing=())), ("a request was made", dict(fate="request")),
                             ("it was guarded", dict(fate="guarded")), ("it was too long ago", dict(at=stamp(NOW - dt.timedelta(days=22)))),
                             ("it is a pattern's own record", dict(source="a" * 12))):
            with self.subTest(name):
                h = rig([tbe.script(), tbe.script(), tbe.script()])
                h.store.observation_put(concluded(h.toolbox.handles["r4"], **change))
                h.go()
                self.assertEqual(inputs_of(h), inputs_of(plain))

    def test_the_kinds_are_read_in_the_order_of_what_a_read_is_expected_to_be_worth_when_earlier_runs_assessed_resources_of_them(self):
        h = rig([tbe.script(), tbe.script(), tbe.script()])
        for number in range(20):
            h.store.observation_put(playbook.observe(None, resource_hash=f"{number:012x}", kind=RIGS, source="i", at=stamp(NOW - dt.timedelta(days=5)), run_id="earlier", fate="none"))
        for number in range(10):
            h.store.observation_put(playbook.observe(None, resource_hash=f"{number + 100:012x}", kind=LINKS, source="i", at=stamp(NOW - dt.timedelta(days=5)), run_id="earlier", fate="request"))
        h.go()
        self.assertEqual([body["beat"]["focus"] for body in inputs_of(h)], [[LINKS], [VAULTS], [RIGS]], "links 1,200 x 11/12, vaults 2,000 x 1/2 (no record), rigs 3,000 x 1/22")

    def test_what_was_assessed_long_ago_counts_for_nothing(self):
        h = rig([tbe.script(), tbe.script(), tbe.script()])
        for number in range(20):
            h.store.observation_put(playbook.observe(None, resource_hash=f"{number:012x}", kind=RIGS, source="i", at=stamp(NOW - dt.timedelta(days=playbook.RATE_DAYS + 5)), run_id="old", fate="none"))
        h.go()
        self.assertEqual([body["beat"]["focus"] for body in inputs_of(h)], [[RIGS], [VAULTS], [LINKS]])

    def test_a_store_that_cannot_be_read_gives_the_run_the_estate_as_it_was_and_a_note(self):
        h = rig([tbe.script(), tbe.script(), tbe.script()])
        with mock.patch.object(h.store, "observations_recent", side_effect=StoreError("the table is down")):
            result = h.go()
        self.assertEqual(result.state, "ran")
        self.assertEqual([body["beat"]["focus"] for body in inputs_of(h)], [[RIGS], [VAULTS], [LINKS]])
        self.assertTrue(any(note.startswith("what earlier runs concluded could not be read, so this run starts without it") for note in h.notes), h.notes)


if __name__ == "__main__":
    unittest.main()

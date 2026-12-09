"""What code does with the patterns that are in use (cases/patternrun.py, docs/proposals/34-playbook.md): the pattern is applied over what the run measured, what meets it is a finding that no AI judged,
and every check that a finding has is applied to it. Every kind, name and number in this file is invented."""
import json
import unittest
from dataclasses import replace
from unittest import mock

import support  # noqa: F401  (puts the app on the path)
import test_investigate as ti
from test_playbook_run import IDLE, KIND, HeldToolbox, harness, stated

from cases import agents, brief as brief_mod, investigate, learning, letters, patternrun, playbook
from cases.memory_store import stamp
from cases.models import GROUP_FACT, PolicyRecord, StoreError
from cases.people import Person
from support import NOW
from test_letters import make_case
from test_web_support import Console


def active(**more):
    return stated(status="active", **more)


def measured(count: int, **by_number):
    """A toolbox that holds `count` resources of the kind, each with a measured zero of MetricA over 30 days; `by_number` replaces the evidence of one (`r3=...`)."""
    evidence = {f"r{n}": ti.metrics(MetricA=0) for n in range(1, count + 1)}
    evidence.update(by_number)
    return HeldToolbox([ti.resource(n) for n in range(1, count + 1)], evidence)


class WhichPatternsRun(unittest.TestCase):
    def test_only_a_pattern_that_is_in_use_and_whose_conditions_are_valid_is_applied(self):
        in_use = active()
        others = [stated(status=status, conditions=[{**IDLE, "value": 10 + n}]) for n, status in enumerate(("proposed", "shadow", "retired"))]
        edited = replace(active(conditions=[{**IDLE, "value": 20}]), when=({"on": "bogus"},))
        self.assertEqual(patternrun.chosen([*others, edited, in_use]), [in_use])

    def test_the_patterns_that_more_checks_confirmed_come_first_then_the_ones_that_more_resources_fitted_and_a_run_applies_the_most_that_it_may(self):
        total = patternrun.MAX_PATTERNS + 3
        patterns = [active(conditions=[{**IDLE, "value": n}], confirmed=("fixture",) if n == 3 else (), hits=n) for n in range(1, total + 1)]
        chosen = patternrun.chosen(patterns)
        self.assertEqual(len(chosen), patternrun.MAX_PATTERNS)
        self.assertEqual([p.hits for p in chosen], [3, *range(total, total - patternrun.MAX_PATTERNS + 1, -1)])


class WhatAPatternFindsOverWhatTheRunMeasured(unittest.TestCase):
    def test_every_resource_with_a_handle_and_every_value_that_meets_the_conditions_is_a_hit_the_dearest_first(self):
        found = patternrun.apply(measured(5), active())
        self.assertEqual((found.held, found.seen, found.hits, found.handles), (5, 5, 5, ("r5", "r4", "r3", "r2", "r1")))
        raw = found.raw
        self.assertEqual((raw["basis"], raw["proposal"], raw["confidence"], raw["handles"]), ("no-usage", "delete", 0, ["r5", "r4", "r3", "r2", "r1"]))
        self.assertEqual(raw["metric_evidence"][:2], [ti.entry("r5", "MetricA", 0), ti.entry("r4", "MetricA", 0)], "the totals that the tools recorded are what the finding cites")
        self.assertEqual(raw["summary"], "5 of the 5 resources of this kind that the run could check meet the pattern that is in use: the total of the metric MetricA over 30 days is at most 0.")

    def test_a_resource_whose_value_is_not_known_is_neither_a_hit_nor_a_miss_and_the_words_say_how_many_could_be_checked(self):
        box = measured(5, r3={}, r4=ti.metrics(MetricA=0) | {"metrics": {"MetricA": {"total": 0, "days": 7, "days_with_data": 7}}}, r5=ti.metrics(MetricA=3))
        found = patternrun.apply(box, active())
        self.assertEqual((found.held, found.seen, found.hits, found.handles), (5, 3, 2, ("r2", "r1")), "r3 has no measurement, r4 has one of another window, r5 shows use")
        self.assertEqual(found.raw["summary"], "2 of the 3 resources of this kind that the run could check meet the pattern that is in use: the total of the metric MetricA over 30 days is at most 0. "
                                               "The run had every value for 3 of the 5 that it held.")
        self.assertEqual(patternrun.words(active(), 1, 1, 1), "1 of the 1 resources of this kind that the run could check meets the pattern that is in use: the total of the metric MetricA over 30 days is at most 0.")

    def test_a_property_is_read_as_the_toolbox_holds_it(self):
        pattern = stated(conditions=[{"on": "property", "name": "state", "op": "eq", "value": "Stopped"}], status="active")
        box = HeldToolbox([ti.resource(n) for n in (1, 2, 3)], {"r1": {"properties": {"state": "Stopped"}}, "r2": {"properties": {"state": "Running"}}, "r3": {}})
        found = patternrun.apply(box, pattern)
        self.assertEqual((found.seen, found.hits, found.handles, found.raw["metric_evidence"]), (2, 1, ("r1",), []), "no measurement is cited for a pattern that compares only a property")

    def test_nothing_that_meets_the_pattern_is_nothing_to_say_and_so_is_a_resource_that_no_tool_showed(self):
        self.assertIsNone(patternrun.apply(measured(3, r1=ti.metrics(MetricA=2), r2=ti.metrics(MetricA=2), r3=ti.metrics(MetricA=2)), active()))
        box = measured(2)
        box.held = lambda kind: [(resource, {}, "") for resource in box.handles.values()]  # listed, never shown by an answer: no handle
        self.assertIsNone(patternrun.apply(box, active()))
        self.assertEqual(patternrun.run(measured(3), [stated(status="shadow")]), [], "a pattern that is not in use is not applied")

    def test_a_finding_lists_the_dearest_sixty_and_says_how_many_met_the_pattern(self):
        found = patternrun.apply(measured(agents.MAX_HANDLES + 5), active())
        self.assertEqual((found.hits, len(found.handles), found.handles[0]), (agents.MAX_HANDLES + 5, agents.MAX_HANDLES, f"r{agents.MAX_HANDLES + 5}"))
        self.assertTrue(found.raw["summary"].startswith(f"{agents.MAX_HANDLES + 5} of the {agents.MAX_HANDLES + 5} resources"))


class WhatHappensWhenNobodyTurnsAPatternOn(unittest.TestCase):
    def test_a_pattern_that_a_run_kept_goes_in_use_by_itself_and_the_next_run_applies_it(self):
        first = harness(ti.finding(handles=["r1", "r2"], rule=[IDLE]), toolbox=measured(2))
        first.go()
        (kept,) = first.store.patterns_all()
        self.assertEqual((kept.status, kept.activated_at, kept.replays), ("shadow", "", 1), "kept, and checked on the estate by the replay at the end of the run")
        learning.sync(first.store, NOW)  # the sweep of the timer, every 5 minutes
        (on,) = first.store.patterns_all()
        self.assertEqual((on.status, on.activated_by, on.activated_at), ("active", playbook.BY_DEFAULT, stamp(NOW)))
        second = harness(ti.finding(handles=["r1"]), toolbox=measured(5), extras=first.extras)
        second.go()
        found = sorted(case.resource_name for case in second.store.cases_recent() if case.learned.get("found") == "pattern")
        self.assertEqual(found, ["thing-3", "thing-4", "thing-5"], "the two resources that were judged lately are left out")
        self.assertEqual(second.store.pattern_get(on.pattern_id).applied, 5)

    def test_a_pattern_that_the_owner_stopped_is_not_applied_and_is_not_turned_on_again_by_a_run_that_states_it_again(self):
        first = harness(ti.finding(handles=["r1", "r2"], rule=[IDLE]), toolbox=measured(2))
        first.go()
        learning.sync(first.store, NOW)
        (on,) = first.store.patterns_all()
        first.store.pattern_put(playbook.stop(on, stamp(NOW)))
        second = harness(ti.finding(handles=["r3", "r4"], rule=[IDLE]), toolbox=measured(5), extras=first.extras)
        second.go()
        learning.sync(second.store, NOW)
        (still,) = second.store.patterns_all()
        self.assertEqual((still.status, still.retired_by, still.refound), ("retired", "owner", 1), "stated again: counted, and still stopped")
        self.assertEqual({case.learned.get("found") for case in second.store.cases_recent()}, {None})


class WhatARunDoesWithAPatternInUse(unittest.TestCase):
    def run_with(self, *findings, pattern=None, toolbox=None, **settings):
        h = harness(*findings, toolbox=toolbox or measured(5), **settings)
        self.pattern = pattern if pattern is not None else active()
        h.store.pattern_put(self.pattern)
        return h

    def cases_of(self, h):
        return {case.resource_name: case for case in h.store.cases_recent()}

    def test_what_meets_a_pattern_in_use_and_no_AI_finding_has_is_a_finding_that_the_skeptic_is_not_asked_about(self):
        h = self.run_with(ti.finding(handles=["r1", "r2"]))
        h.go()
        cases = self.cases_of(h)
        self.assertEqual(sorted(cases), [f"thing-{n}" for n in range(1, 6)])
        for name in ("thing-3", "thing-4", "thing-5"):
            case = cases[name]
            self.assertEqual((case.learned["found"], case.learned["pattern"], case.learned["skeptic"], case.models, case.status),
                             ("pattern", self.pattern.pattern_id, "none", {}, "needs_human"), name)
            self.assertEqual([step["step"] for step in case.steps], ["pattern"])
            self.assertEqual(case.steps[0]["note"], investigate.PATTERN_STEP)
        for name in ("thing-1", "thing-2"):
            self.assertNotIn("found", cases[name].learned, "the finding of the AI keeps its resources: the pattern leaves them to it")
            self.assertEqual(cases[name].learned["skeptic"], "agree")
        judged = json.loads(h.foundry.runs[-1]["input"])["findings"]
        self.assertEqual(len(judged), 1, "the Skeptic was asked about the finding of the AI only")
        self.assertEqual((h.result.kept, h.result.dropped_findings, h.result.cases), (2, 0, 5))
        self.assertIn("finding 2: 5 of the 5 resources that a pattern in use could check meet it", h.notes)

    def test_what_code_found_is_kept_for_the_pattern_with_the_day_of_the_run(self):
        h = self.run_with(ti.finding(handles=["r1", "r2"]))
        h.go()
        kept = h.store.pattern_get(self.pattern.pattern_id)
        self.assertEqual((kept.status, kept.applied, kept.applied_at, kept.used_at), ("active", 5, stamp(NOW), stamp(NOW)))
        self.assertEqual(kept.requests, sum(1 for case in h.store.cases_recent() if case.learned.get("pattern") == self.pattern.pattern_id and h.extras.approvals.has_request(case)),
                         "a request that was made for what the pattern found is counted for it")

    def test_a_pattern_that_is_not_in_use_finds_nothing(self):
        for status in ("proposed", "shadow", "retired"):
            with self.subTest(status):
                h = self.run_with(ti.finding(handles=["r1", "r2"]), pattern=stated(status=status))
                h.go()
                self.assertEqual({case.learned.get("found") for case in h.store.cases_recent()}, {None})
                self.assertEqual(h.store.pattern_get(self.pattern.pattern_id).applied_at, "")

    def test_a_pattern_that_the_owner_stopped_while_the_beats_ran_is_not_applied(self):
        h = self.run_with(ti.finding(handles=["r1", "r2"]))
        stopped = replace(self.pattern, status="retired", retired_by="owner")
        h.foundry.after_run = lambda agent: h.store.pattern_put(stopped) if agent.startswith(agents.INVESTIGATOR_NAME) else None
        h.go()
        self.assertEqual(sorted(self.cases_of(h)), ["thing-1", "thing-2"])
        kept = h.store.pattern_get(self.pattern.pattern_id)
        self.assertEqual((kept.status, kept.applied_at), ("retired", ""), "the day that the run applied nothing is not written over the owner's answer")

    def test_a_finding_that_asks_for_a_look_at_more_than_five_resources_is_one_case_and_one_question(self):
        look = replace(active(), proposal="investigate", pattern_id=playbook.pattern_id(KIND, "investigate", active().when))
        h = self.run_with(pattern=look, toolbox=measured(8))
        h.go()
        (case,) = h.store.cases_recent()
        self.assertEqual((case.learned["found"], case.facts[GROUP_FACT]["count"], case.status), ("pattern", 8, "needs_human"))
        self.assertEqual(h.result.cases, 1)

    def test_the_guards_hold_what_a_pattern_found_back_as_they_hold_back_every_finding(self):
        scope = playbook.scope_of("investigation", ti.resource(1).resource_type)
        h = self.run_with(ti.finding(handles=["r1", "r2"]))
        h.store.policy_put(PolicyRecord(playbook.policy_id(scope), scope, 1, "Olga", "2026-12-07T10:00:00Z"))
        h.go()
        self.assertEqual((h.result.guarded, h.result.cases), (5, 0))
        self.assertIn("the investigation held back 5 resources with a guard: 5 preference", h.notes)

    def test_a_store_that_cannot_be_read_applies_no_pattern_and_the_run_goes_on(self):
        h = self.run_with(ti.finding(handles=["r1", "r2"]))
        with mock.patch.object(h.store, "patterns_all", side_effect=StoreError("the table is down")):
            result = h.go()
        self.assertEqual((result.state, result.cases), ("ran", 2))
        self.assertIn("the patterns that are in use could not be read, so none was applied (the table is down)", h.notes)

    def test_a_fault_of_the_pattern_costs_the_run_nothing_that_it_found_and_a_note_says_where(self):
        h = self.run_with(ti.finding(handles=["r1", "r2"]))
        with mock.patch.object(patternrun, "run", side_effect=RuntimeError("boom")):
            result = h.go()
        self.assertEqual((result.state, result.cases), ("ran", 2))
        self.assertIn("the playbook stopped while applying the patterns that are in use (RuntimeError: boom)", h.notes)

    def test_the_record_of_the_run_says_that_code_made_the_finding_and_no_AI_judged_it(self):
        h = self.run_with(ti.finding(handles=["r1", "r2"]))
        h.go()
        record = h.store.investigations_recent(1)[0]
        (ai, code) = record.findings
        self.assertEqual((ai.get("by"), code.get("by"), code.get("verdict"), code.get("sure")), (None, "pattern", None, None))
        self.assertTrue(code["says"].startswith("5 of the 5 resources of this kind"), code["says"])


class WhatAPersonReadsOfACaseThatAPatternMade(unittest.TestCase):
    def case(self, **more):
        values = dict(detector="investigation", status="needs_human", recommendation="delete", confidence=0.0, models={}, objections=(),
                      summary="3 of the 5 resources of this kind that the run could check meet the pattern that is in use: the total of the metric MetricA over 30 days is at most 0.",
                      learned={"skeptic": "none", "found": "pattern", "pattern": "a" * 12})
        values.update(more)
        return make_case(**values)

    def test_the_brief_says_that_a_pattern_found_it_and_no_AI_looked_at_it_and_quotes_no_review(self):
        brief = brief_mod.build_brief(self.case(), None, None, (), now=NOW)
        self.assertTrue(brief.by_pattern)
        self.assertFalse(brief.by_code)
        self.assertEqual((brief.confidence.level, brief.confidence.because, brief.doubt), ("Medium", brief_mod.PATTERN_SURE, ""))
        self.assertEqual(brief_mod.why_a_person(self.case()), brief_mod.PATTERN_FOUND)
        self.assertEqual(brief.ledger[0].text, "A pattern that is in use found it. No AI looked at it in this run.")
        self.assertNotIn("Concluded", [row.label for row in brief.ledger], "no first review recommended anything")

    def test_a_finding_of_the_investigation_that_no_pattern_made_is_read_as_it_always_was(self):
        brief = brief_mod.build_brief(self.case(learned={"skeptic": "agree"}, models={"investigator": "m1", "skeptic": "m2"}, objections=("It may be in use.",)), None, None, (), now=NOW)
        self.assertEqual((brief.by_pattern, brief.confidence.level), (False, "Low"))

    def test_the_page_of_the_request_names_the_pattern_and_the_conditions_and_quotes_no_review_and_the_weekly_letter_says_that_no_ai_looked_at_it(self):
        h = harness(ti.finding(handles=["r1", "r2"]), toolbox=measured(5))
        h.store.pattern_put(active())
        h.go()
        case = next(c for c in h.store.cases_recent() if c.learned.get("found") == "pattern")
        plan = next(p for p in h.store.plans_open() if p.case_id == case.case_id)
        text = Console(store=h.store).get(f"/ok/{plan.plan_id}").content.replace("&#x27;", "'")
        for said in ("A pattern that is in use found it. No AI looked at it in this run.", "5 of the 5 resources of this kind that the run could check meet the pattern that is in use: "
                     "the total of the metric MetricA over 30 days is at most 0.", "The typed facts that Meternaut recorded", brief_mod.PATTERN_SURE):
            self.assertIn(said, text)
        for not_said in ("The reviews, in full", "First review", "Second review", "There was no second review", "Models:", "The typed facts that the reviews saw"):
            self.assertNotIn(not_said, text)
        letter = letters.digest_letter(Person(ti.OID, "Tino", ("owner", "approver"), "tino@example.com"), "https://meternaut.example", NOW, [(plan, case)])
        self.assertIn("No AI looked at it.", letter.text)


if __name__ == "__main__":
    unittest.main()

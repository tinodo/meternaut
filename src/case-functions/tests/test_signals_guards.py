"""What the investigation does with a signal (cases/investigate.py, cases/brief.py, cases/families/setting.py, docs/proposals/36-usage-evidence.md): which sources can show use, which can back a claim of no
use, and where a signal travels: the evidence, the checks, the rows of the second AI and the facts of a case. Every kind of resource, meter and number in it is INVENTED."""
import json
import unittest
from types import SimpleNamespace

import support  # noqa: F401  (it puts the app on the path)
from cases import brief, investigate, signals
from cases.families import setting
from test_investigate import FakeFoundry, FakeToolbox, Harness, answer, built, entry, finding, metrics, resource, verified


def signal(total, source, kind=None, word=None, days=30, totals=None, **more):
    """The record that the toolbox keeps for a signal: the keys of a metric, and the keys that a signal adds."""
    record = {"total": total, "totals": [total] if totals is None else totals, "days": 30, "days_with_data": days, "source": source, **more}
    record.update({key: value for key, value in (("kind", kind), ("word", word)) if value is not None})
    return record


def evidence_of(platform=None, **signals_by_name):
    """The evidence of one resource: platform metrics of the resource (name -> total) and signals (name -> record)."""
    return {"metrics": {**metrics(**(platform or {}))["metrics"], **signals_by_name}}


FLAT_CHARGE = signal(2880, signals.BILL, signals.UNKNOWN, signals.FLAT)
QUERIES = signal(210, signals.BILL, signals.VOLUME, signals.NONZERO)
ROWS = signal(550, signals.LOGS, None, signals.NONZERO)
FIRED = signal(3, signals.ALERTS, None, signals.NONZERO, days=0)
NOT_FIRED = signal(0, signals.ALERTS, None, signals.ABSENT, days=0)
PARENT_SERIES = signal(17131, signals.PARENT, None, signals.NONZERO)
PARENT_ZERO = signal(0, signals.PARENT, None, signals.SILENT, days=26)


class WhichSourcesShowUseAndWhichBackAClaimOfNoUse(unittest.TestCase):
    def test_only_a_platform_metric_of_the_resource_or_of_its_parent_can_back_a_claim_of_no_use(self):
        for record, backs in ((signal(0, signals.PARENT, days=26), True), (signal(0, signals.BILL, signals.VOLUME, days=30), False), (signal(0, signals.LOGS, days=30), False),
                              (signal(0, signals.ALERTS, days=30), False), ({"total": 0, "totals": [0], "days": 30, "days_with_data": 30}, True)):
            with self.subTest(source=record.get("source")):
                self.assertEqual(investigate._quiet(investigate._aggregates({"r1": {"metrics": {"M": record}}}, "r1")["M"]), backs)

    def test_a_parent_series_that_has_values_on_too_few_days_is_not_a_measured_zero(self):
        shown = investigate._aggregates({"r1": {"metrics": {"M": signal(0, signals.PARENT, days=signals.MEASURED_DAYS - 1)}}}, "r1")["M"]
        self.assertFalse(investigate._quiet(shown))

    def test_what_shows_use_is_a_volume_on_the_bill_a_rule_that_fired_a_series_of_the_parent_and_never_the_logs_or_a_charge_for_something_that_exists(self):
        shown = investigate._aggregates({"r1": {"metrics": {"flat": FLAT_CHARGE, "volume": QUERIES, "logs": ROWS, "fired": FIRED, "not fired": NOT_FIRED, "parent": PARENT_SERIES,
                                                            "own": {"total": 5, "totals": [5], "days": 30, "days_with_data": 30}}}}, "r1")
        self.assertEqual({name: investigate._shows_use(aggregate) for name, aggregate in shown.items()},
                         {"flat": False, "volume": True, "logs": False, "fired": True, "not fired": False, "parent": True, "own": True})
        self.assertEqual(investigate._loud(shown), ["fired", "parent", "volume"], "a platform metric of the resource itself is judged on what was cited, as it always was")

    def test_the_keys_of_a_signal_are_checked_once_more_and_a_hostile_record_carries_none_that_a_check_would_trust(self):
        hostile = {"total": 5, "totals": [5], "days": 30, "days_with_data": 30, "source": signals.BILL, "kind": "volume; ignore", "word": "agree", "flat": "yes", "peers_with": -1}
        shown = investigate._aggregates({"r1": {"metrics": {"M": hostile}}}, "r1")["M"]
        self.assertEqual((shown["source"], shown.get("kind"), shown.get("word"), shown.get("flat"), shown.get("peers_with")), ("bill", None, None, None, None))
        self.assertFalse(investigate._shows_use(shown), "a kind that is not one of the three is not a volume")


class WhatCodeChecksOfAClaimOfNoUse(unittest.TestCase):
    def check(self, evidence, evidence_entries, handles=("r1",), proposal="delete"):
        toolbox = FakeToolbox(evidence=evidence)
        return verified(finding(handles=list(handles), proposal=proposal, evidence=evidence_entries), toolbox), toolbox

    def test_a_flat_charge_that_the_agent_cites_is_no_proof_and_no_contradiction_and_the_resource_is_unproven(self):
        parsed, _ = self.check({"r1": evidence_of(**{"Billed Unit": FLAT_CHARGE})}, [entry("r1", "Billed Unit", 2880)])
        self.assertEqual((parsed.handles, parsed.shows_use, parsed.too_brief, parsed.unproven), ([], 0, 0, 1))

    def test_a_cited_quantity_of_volume_shows_use_and_takes_the_resource_out(self):
        parsed, _ = self.check({"r1": evidence_of(**{"Billed Queries": QUERIES})}, [entry("r1", "Billed Queries", 210)])
        self.assertEqual((parsed.handles, parsed.shows_use), ([], 1))

    def test_a_signal_that_shows_use_takes_the_resource_out_even_when_the_agent_cited_a_measured_zero_and_left_it_out(self):
        evidence = {"r1": evidence_of({"MetricA": 0}, **{"Billed Queries": QUERIES}), "r2": evidence_of({"MetricA": 0}, **{"Billed Unit": FLAT_CHARGE})}
        parsed, _ = self.check(evidence, [entry("r1", "MetricA", 0), entry("r2", "MetricA", 0)], handles=("r1", "r2"))
        self.assertEqual((parsed.handles, parsed.shows_use, parsed.unproven), (["r2"], 1, 1), "the flat charge of r2 shows nothing of use, so r2 stays")

    def test_a_series_of_the_parent_that_shows_use_takes_the_resource_out_and_a_measured_zero_of_it_proves_no_use(self):
        parsed, _ = self.check({"r1": evidence_of(**{"Requests by Id": PARENT_SERIES}), "r2": evidence_of(**{"Requests by Id": PARENT_ZERO})},
                               [entry("r1", "Requests by Id", 17131), entry("r2", "Requests by Id", 0)], handles=("r1", "r2"))
        self.assertEqual((parsed.handles, parsed.cited), (["r2"], {"r2": {"Requests by Id": 0}}))

    def test_rows_of_the_logs_and_an_alert_that_did_not_fire_never_take_a_resource_out_and_never_back_the_claim(self):
        parsed, _ = self.check({"r1": evidence_of({"MetricA": 0}, **{"Logged Table": ROWS, "Alerts fired": NOT_FIRED})}, [entry("r1", "MetricA", 0)])
        self.assertEqual((parsed.handles, parsed.shows_use), (["r1"], 0))
        only, _ = self.check({"r1": evidence_of(**{"Logged Table": ROWS, "Alerts fired": NOT_FIRED})}, [entry("r1", "Logged Table", 550), entry("r1", "Alerts fired", 0)])
        self.assertEqual(only.handles, [], "an absence is no zero")

    def test_an_alert_that_fired_takes_the_resource_out_whether_or_not_it_was_cited(self):
        parsed, _ = self.check({"r1": evidence_of({"MetricA": 0}, **{"Alerts fired": FIRED})}, [entry("r1", "MetricA", 0)])
        self.assertEqual((parsed.handles, parsed.shows_use), ([], 1))

    def test_a_finding_of_another_basis_keeps_its_resources_whatever_the_signals_say(self):
        toolbox = FakeToolbox(evidence={"r1": evidence_of({"MetricA": 5}, **{"Billed Queries": QUERIES})})
        parsed = verified(finding(handles=["r1"], basis="low-usage", evidence=[entry("r1", "MetricA", 5)]), toolbox)
        self.assertEqual(parsed.handles, ["r1"], "the rule is about a claim of no use")

    def test_a_deletion_is_asked_about_when_a_signal_that_shows_use_was_recorded_and_not_cited(self):
        evidence = {"r1": evidence_of({"MetricA": 0}), "r2": evidence_of({"MetricA": 0})}
        toolbox = FakeToolbox(evidence=evidence)
        parsed = verified(finding(handles=["r1", "r2"], evidence=[entry("r1", "MetricA", 0), entry("r2", "MetricA", 0)]), toolbox)
        investigate._hold_delete(parsed, toolbox)
        self.assertEqual(parsed.proposal, "delete", "two measured zeros prove a deletion")
        toolbox.evidence["r2"]["metrics"]["Alerts fired"] = FIRED
        investigate._hold_delete(parsed, toolbox)
        self.assertEqual((parsed.proposal, parsed.asked), ("investigate", "delete"))

    def test_a_charge_that_shows_nothing_of_use_does_not_hold_a_deletion_that_a_measured_zero_proves(self):
        toolbox = FakeToolbox(evidence={"r1": evidence_of({"MetricA": 0}, **{"Billed Unit": FLAT_CHARGE, "Logged Table": ROWS})})
        parsed = verified(finding(handles=["r1"], evidence=[entry("r1", "MetricA", 0)]), toolbox)
        investigate._hold_delete(parsed, toolbox)
        self.assertEqual(parsed.proposal, "delete")


class WhatAFindingDoesAfterTheSignalsAreRead(unittest.TestCase):
    """The reads of the signals for the findings that are left (investigate._read_signals) record what they read as evidence, and the guards run again."""

    class Toolbox(FakeToolbox):
        def __init__(self, found, **kept):
            super().__init__(**kept)
            self.found, self.reads = found, []

        def hold_signals(self, handles):
            self.reads.append(list(handles))
            for handle in handles:
                self.evidence.setdefault(handle, {}).setdefault("metrics", {}).update(self.found.get(handle, {}))
            return len([handle for handle in handles if handle in self.found]), ["the logs of a type could not be read"]

    def investigated(self, found, **options):
        toolbox = self.Toolbox(found)
        h = Harness(FakeFoundry(answer(finding(handles=["r1", "r2"], evidence=[entry("r1", "MetricA", 0), entry("r2", "MetricA", 0)]))), toolbox)
        h.go(**options)
        return h, toolbox

    def test_a_resource_for_which_a_signal_shows_use_is_not_asked_about_and_the_others_are(self):
        h, toolbox = self.investigated({"r1": {"Billed Queries": QUERIES}})
        self.assertEqual(toolbox.reads, [["r1", "r2"]])
        seen = json.loads(h.foundry.inputs()[1])
        self.assertEqual([row["handle"] for row in seen["findings"][0]["evidence"]], ["r2"], "r1 left the finding before the second AI was asked")
        self.assertTrue(any(note.startswith("signals: ") for note in h.notes), "what was not read is said in a note")

    def test_a_finding_whose_every_resource_has_a_signal_that_shows_use_is_dropped_with_its_reason(self):
        h, _ = self.investigated({"r1": {"Billed Queries": QUERIES}, "r2": {"Alerts fired": FIRED}})
        self.assertEqual(len(h.foundry.inputs()), 1, "no second AI is asked about a finding that nothing is left of")
        self.assertTrue(any("without a cited measurement" in note or "no resource" in note for note in h.notes + h.messages), (h.notes, h.messages))

    def test_the_signals_are_read_for_the_resources_of_the_findings_that_are_left_and_no_more_than_a_run_reads(self):
        resources_count = investigate.SIGNAL_RESOURCES + 4
        toolbox = self.Toolbox({}, resources=[resource(n) for n in range(1, resources_count + 1)], evidence={f"r{n}": metrics(MetricA=0) for n in range(1, resources_count + 1)})
        handles = [f"r{n}" for n in range(1, resources_count + 1)]
        h = Harness(FakeFoundry(answer(finding(handles=handles, evidence=[entry(handle, "MetricA", 0) for handle in handles]))), toolbox)
        h.go()
        self.assertEqual(sum(len(read) for read in toolbox.reads), investigate.SIGNAL_RESOURCES)
        self.assertTrue(all(len(read) <= investigate.MAX_SIGNALED for read in toolbox.reads))
        self.assertTrue(any("4 more resources" in note for note in h.notes), h.notes)

    def test_a_toolbox_that_has_no_signals_costs_the_run_nothing(self):
        h = Harness(FakeFoundry(answer(finding())), FakeToolbox())
        h.go()
        self.assertTrue(h.result.ran)


class WhatABeatIsGivenOfTheSignals(unittest.TestCase):
    """The signals of the resources of a beat's pictures are read by code and are in the first input of the beat (investigate.py, beats.py)."""

    def rig(self, answer_of):
        from test_beats import BeatFoundry, KINDS, SeedToolbox, pooled, script, one
        from test_investigate import make_settings
        from cases.detectors import Context
        from test_investigate import SUBSCRIPTION

        class Signals(SeedToolbox):
            budget_seconds = 60.0

            def __init__(self, by_kind):
                super().__init__(by_kind)
                self.signal_reads, self.budgets = [], []

            def signals_for(self, handles):
                self.signal_reads.append(list(handles))
                self.budgets.append(self.budget_seconds)
                return answer_of(handles)

        found, costs = pooled()
        h = Harness(BeatFoundry([script(one("r1")), script(one("r3")), script(one("r5"))]), Signals(found),
                    make_settings(investigate_beats=3, investigate_max_seconds=1080, investigate_beat_calls=8, investigate_beat_seconds=100), with_store=True)
        h.contexts = {SUBSCRIPTION: Context(locks=[], recent=set(), managed_groups=set(), costs=costs, currency="USD")}
        return h, KINDS

    def test_every_beat_is_given_the_signals_of_its_pictures_read_in_a_time_of_its_own_and_the_history_says_that_code_made_the_read(self):
        h, _ = self.rig(lambda handles: {"windows": {}, "tables": [{"type": "kind", "cols": list(signals.COLUMNS), "rows": [[handle, "Billed Unit", "bill"] for handle in handles]}], "resources": []})
        h.go()
        inputs = [json.loads(run["input"]) for run in h.foundry.investigator_runs()]
        self.assertEqual([[row[0] for row in i["signals"]["tables"][0]["rows"]] for i in inputs], [["r1", "r2"], ["r3", "r4"], ["r5", "r6"]])
        self.assertEqual(h.toolbox.budgets, [investigate.beats.SEED_PICTURE_SECONDS] * 3, "a read that code makes for a beat has the time of a picture")
        self.assertEqual(h.toolbox.budget_seconds, 60.0, "and the toolbox has its own time again after it")
        lines = [e for e in h.of("investigation.call") if e["tool"] == "signals"]
        self.assertEqual([(e["beat"], e["by"], e["handles"], e["ok"]) for e in lines], [(n, "code", 2, True) for n in (1, 2, 3)])
        self.assertEqual(h.toolbox.log and [e["name"] for e in h.toolbox.log if e["name"] == "signals"], [], "it is no call of the tools: the log and the allowance of calls are as they were")

    def test_a_read_that_gives_nothing_leaves_the_input_as_it_was_and_is_counted_as_a_read_that_did_not_work(self):
        h, _ = self.rig(lambda handles: None)
        h.go()
        inputs = [json.loads(run["input"]) for run in h.foundry.investigator_runs()]
        self.assertTrue(all("signals" not in i for i in inputs))
        self.assertTrue(any("could not be read in full" in note for note in h.notes), h.notes)
        self.assertTrue(all(e["ok"] is False for e in h.of("investigation.call") if e["tool"] == "signals"))

    def test_a_read_that_raises_costs_the_beat_nothing(self):
        def raising(handles):
            raise RuntimeError("a fault of the read")
        h, _ = self.rig(raising)
        result = h.go()
        self.assertEqual(result.state, "ran")
        self.assertEqual(h.toolbox.budget_seconds, 60.0)


class WhatARuleMayNameAndWhatItCarries(unittest.TestCase):
    def rule(self, *conditions):
        from cases import playbook
        return playbook.parse_conditions(list(conditions))

    def metric(self, name, op, value, stat="total", days=30):
        return {"on": "metric", "name": name, "stat": stat, "days": days, "op": op, "value": value}

    def test_a_rule_that_compares_a_signal_of_the_bill_the_logs_or_the_alert_history_is_dropped_and_one_that_compares_a_platform_metric_is_kept(self):
        for name, record, kept in (("Billed Queries", QUERIES, False), ("Logged Table", ROWS, False), ("Alerts fired", FIRED, False), ("Requests by Id", PARENT_SERIES, True)):
            with self.subTest(name=name):
                toolbox = FakeToolbox(evidence={"r1": evidence_of({"MetricA": 0}, **{name: record})})
                parsed = verified(finding(handles=["r1"], basis="low-usage", evidence=[entry("r1", "MetricA", 0)]), toolbox)
                parsed.rule = self.rule(self.metric(name, "ge", 0, "total"))
                investigate._rule_fits(parsed, toolbox)
                self.assertEqual(parsed.rule is not None, kept, parsed.rule_note)

    def test_a_condition_that_a_measured_zero_passes_carries_the_days_with_values_that_a_measured_zero_needs(self):
        from cases import playbook
        zero = self.metric("MetricA", "le", 0)
        self.assertEqual(playbook.guarded([zero]), (zero, self.metric("MetricA", "ge", signals.MEASURED_DAYS, "daysWithData")))
        for passes_nothing_of_the_kind in (self.metric("MetricA", "gt", 0), self.metric("MetricA", "ge", 5, "daysWithData"), {"on": "property", "name": "state", "op": "eq", "value": "x"}):
            self.assertEqual(playbook.guarded([passes_nothing_of_the_kind]), (passes_nothing_of_the_kind,))
        asked = self.metric("MetricA", "ge", 25, "daysWithData")
        self.assertEqual(playbook.guarded([zero, asked]), (zero, asked), "a condition of as many days is not added again")
        self.assertEqual((playbook.MEASURED_DAYS, signals.MEASURED_DAYS), (brief.MEASURED_DAYS, brief.MEASURED_DAYS))

    def test_a_zero_over_two_days_of_values_does_not_meet_a_rule_that_depends_on_a_zero_and_a_zero_over_enough_days_does(self):
        from cases import playbook
        from cases.replay import value_of
        zero = self.metric("MetricA", "le", 0)
        for days, expected in ((2, False), (signals.MEASURED_DAYS - 1, False), (signals.MEASURED_DAYS, True), (30, True)):
            metrics_of = {"MetricA": {"total": 0, "max": 0, "average": 0, "days": 30, "days_with_data": days}}
            self.assertEqual(playbook.fits(playbook.guarded([zero]), lambda condition: value_of(condition, {}, metrics_of)), expected, days)
        self.assertIsNone(value_of(self.metric("Billed Queries", "ge", 0), {}, {"Billed Queries": {"total": 5, "days": 30, "days_with_data": 30, "source": "bill"}}),
                          "a signal of the bill is no value for a rule, whatever stored pattern names it")

    def test_a_pattern_that_compares_a_series_of_a_parent_has_it_read_for_the_resources_of_its_kind_and_one_that_does_not_has_nothing_read(self):
        from cases import playbook, replay
        reads = []
        toolbox = SimpleNamespace(held=lambda kind: [(SimpleNamespace(cost_usd_30d=1.0), {}, "r1")], evidence={"r1": {"metrics": {}}})
        for name, read in (("Requests by Id", True), ("Plain Metric", False)):
            reads.clear()
            with self.subTest(name=name):
                patterns = [SimpleNamespace(kind="kind/x", pattern_id="p", last_replay_at="", conditions=[self.metric(name, "ge", 0)])]
                original, playbook.valid = playbook.valid, lambda pattern: tuple(pattern.conditions)  # the stored record is not what is checked: the read is
                try:
                    try:
                        replay.run(toolbox, patterns, "2026-12-10T00:00:00Z", None, None, 5, 3, None, lambda kind: reads.append(kind))
                    except Exception:  # noqa: BLE001 (the counts need a record of the store, which this fake is not)
                        pass
                finally:
                    playbook.valid = original
                self.assertEqual(reads, ["kind/x"] if read else [])

    def test_the_toolbox_reads_the_series_of_the_resources_of_a_type_that_have_none_and_reads_nothing_again(self):
        from test_signals_tool import CHILD, TheMetricsOfTheParent, opened
        estate = TheMetricsOfTheParent().parts("p1", "p2", series={"ports/p1": TheMetricsOfTheParent.daily(30)})
        box = opened(estate, CHILD)
        self.assertEqual(box.hold_series(CHILD), 1, "p1 has a series and p2 has none")
        before = len(estate.requests())
        self.assertEqual(box.hold_series(CHILD), 1)
        self.assertEqual(len(estate.requests()), before, "what was read is not read again")
        self.assertEqual(box.hold_series("not a type"), 0)


class WhatTheSecondAIAndACaseHoldOfASignal(unittest.TestCase):
    def rows_of(self, evidence, level=investigate.DETAIL[0], cited=None):
        toolbox = FakeToolbox(evidence={"r1": evidence})
        return investigate._row(built(toolbox, ["r1"], cited=cited)[0].items[0], toolbox, level[0], level[1], level[2], level[3])["metrics"]

    def test_a_signal_says_where_it_came_from_what_its_unit_measures_its_word_and_its_peers_and_a_platform_metric_says_none_of_it(self):
        rows = self.rows_of(evidence_of({"MetricA": 3}, **{"Billed Queries": {**QUERIES, "peers_with": 25, "peers_of": 96, "start": "2026-11-07", "end": "2026-12-06", "flat": True}}))
        by_name = {row["metric"]: row for row in rows}
        self.assertEqual({key: value for key, value in by_name["Billed Queries"].items() if key not in ("total", "totals", "max", "average", "days", "daysWithData", "unit")},
                         {"metric": "Billed Queries", "cited": False, "source": "bill", "kind": "volume", "word": "nonzero", "flat": True, "peersWith": 25, "peersOf": 96,
                          "window": ["2026-11-07", "2026-12-06"]})
        self.assertEqual(sorted(by_name["MetricA"]), ["cited", "days", "daysWithData", "metric", "total"])
        self.assertNotIn("source", by_name["MetricA"])

    def test_the_window_is_given_with_the_richest_rows_only_and_the_source_and_the_word_with_all_of_them(self):
        record = {**QUERIES, "start": "2026-11-07", "end": "2026-12-06"}
        for level, window in ((investigate.DETAIL[0], True), (investigate.DETAIL[2], False), (investigate.DETAIL[-1], False)):
            row = self.rows_of(evidence_of(**{"Billed Queries": record}), level)[0]
            self.assertEqual(("window" in row, row["source"], row["word"]), (window, "bill", "nonzero"), level[1])

    def test_the_rows_come_in_this_order_what_shows_use_then_the_cited_then_a_measured_zero_or_an_absence_then_the_rest(self):
        evidence = evidence_of({"MetricA": 0, "MetricB": 0}, **{"Billed Unit": FLAT_CHARGE, "Billed Queries": QUERIES, "Alerts fired": NOT_FIRED, "Logged Table": ROWS})
        evidence["metrics"]["MetricB"]["days_with_data"] = 3
        names = [row["metric"] for row in self.rows_of(evidence, cited={"Logged Table": 550})]
        self.assertEqual(names, ["Billed Queries", "Logged Table", "Alerts fired", "MetricA", "Billed Unit", "MetricB"])

    def test_the_facts_of_a_case_keep_the_source_of_each_kept_signal_and_the_names_of_what_showed_use_at_most_three_from_everything_recorded(self):
        recorded = investigate._aggregates({"r1": {"metrics": {"A fired": FIRED, "B series": PARENT_SERIES, "C volume": QUERIES, "D volume": {**QUERIES, "total": 9, "totals": [9]},
                                                              "Billed Unit": FLAT_CHARGE, "MetricA": {"total": 0, "totals": [0], "days": 30, "days_with_data": 30}}}}, "r1")
        facts = investigate._facts(investigate.Finding(1, basis="low-usage", proposal="investigate"), {"Billed Unit": 2880, "MetricA": 0}, 10.0, recorded, 2)
        self.assertEqual(facts["metricSources"], {"Billed Unit": {"source": "bill", "kind": "unknown", "word": "flat"}})
        self.assertEqual(facts["showsUse"], ["A fired", "B series", "C volume"], "three names, from what was recorded and not from what was kept")
        plain = investigate._facts(investigate.Finding(1, basis="low-usage", proposal="investigate"), {"MetricA": 0}, 10.0, {"MetricA": recorded["MetricA"]}, 1)
        self.assertNotIn("metricSources", plain)
        self.assertNotIn("showsUse", plain)

    def test_a_case_that_holds_a_signal_that_shows_use_is_not_a_measured_zero_and_one_that_rests_on_a_bill_is_not_either(self):
        zero = {"metrics": {"MetricA": 0}, "metricDaysWithData": {"MetricA": 30}}
        self.assertTrue(brief.measured_zero(zero))
        self.assertFalse(brief.measured_zero({**zero, "showsUse": ["Billed Queries"]}))
        self.assertFalse(brief.measured_zero({**zero, "metricSources": {"MetricA": {"source": "bill"}}}), "a zero of the bill is no measured zero")
        self.assertTrue(brief.measured_zero({**zero, "metricSources": {"MetricA": {"source": "parent-metric"}}}))

    def test_the_page_says_where_a_signal_was_read_from_and_never_calls_a_bill_azure_monitor(self):
        facts = {"metrics": {"Billed Queries": 210, "MetricA": 0}, "metricDays": {"Billed Queries": 30, "MetricA": 30}, "metricDaysWithData": {"Billed Queries": 30, "MetricA": 30},
                 "metricSources": {"Billed Queries": {"source": "bill", "kind": "volume", "word": "nonzero"}}}
        rows = {row.label: row.source for row in brief._metric_facts(SimpleNamespace(facts=facts))}
        self.assertEqual(rows["Billed Queries"].split(",")[0], brief.SOURCE_LABELS["bill"])
        self.assertEqual(rows["MetricA"].split(",")[0], brief.MONITOR)
        self.assertEqual(set(brief.SOURCE_LABELS), set(signals.SOURCES), "every source has a name that a person reads")

    def test_a_change_of_a_setting_reads_again_only_the_measurements_that_azure_monitor_can_give_by_name(self):
        facts = {"metrics": {"Billed Queries": 210, "MetricA": 4}, "metricDays": {"Billed Queries": 30, "MetricA": 30}, "metricDaysWithData": {"Billed Queries": 30, "MetricA": 30},
                 "metricSources": {"Billed Queries": {"source": "bill"}}}
        self.assertEqual([item["name"] for item in setting.cited(facts)], ["MetricA"])
        self.assertFalse(setting.rests_on_signals_only(facts))
        self.assertTrue(setting.rests_on_signals_only({**facts, "metrics": {"Billed Queries": 210}}))
        self.assertFalse(setting.rests_on_signals_only({"metrics": {"MetricA": 4}}))
        self.assertFalse(setting.rests_on_signals_only({}))


if __name__ == "__main__":
    unittest.main()

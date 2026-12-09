"""The facts of what is around a resource (cases/surroundings.py facts_for, docs/proposals/35-research-per-finding.md part 4): the typed numbers, flags and words that the tool `surroundings` shows the
agents, that a pattern may compare and that the second review is shown. A fact that was not read is left out and is never zero or false. Every name, id and number is INVENTED: a fake of Azure answers.
"""
import json
import unittest
from unittest import mock

import support  # noqa: F401  (it puts the app on the path)
from support import NOW, SUBSCRIPTION
from test_investigate import FakeToolbox, built, metrics, resource
from test_surroundings import A, ALL, B, C, D, E, OWN, Azure, investigate_zones, written
from test_surroundings import research as research_zones
from test_surroundings_any import AGENT, AGENTS, MACHINE, MACHINES, RULE, RULES, Anything, by_an_application
from test_surroundings_any import research as research_any

from cases import impact, investigate, patternrun, playbook, replay, surroundings
from cases import toolbox as tb
from cases.models import PatternRecord

FACTS_OF_THE_AGENT = {"state": "referenced", "route": "look", "ageDays": 30, "createdBy": "person", "changedDays": 10, "changedBy": "application", "ownerTag": True, "managedByResource": False,
                      "referredBy": 2, "parts": 3, "policyAssignments": 0, "policyAboveSubscription": False, "policyUnenforced": 0, "applicationWrites": 0}
REFERRED = [{"type": "microsoft.network/networkinterfaces", "n": 2, "part": False}, {"type": "microsoft.app/agents/skills", "n": 3, "part": True}]
POLICY_FACTS = {"policyAssignments", "policyAboveSubscription", "policyUnenforced"}


def agent_azure(*more: str) -> Anything:
    azure = Anything(AGENT, *more)
    azure.refs[AGENT.lower()] = list(REFERRED)
    return azure


class TheFactsOfAResourceOfAnyKind(unittest.TestCase):
    def test_a_resource_has_the_facts_that_were_read_as_numbers_flags_and_words(self):
        result, _ = research_any(agent_azure(), AGENTS, [AGENT])
        self.assertEqual(result.facts_for(AGENT), FACTS_OF_THE_AGENT)
        self.assertEqual(result.facts_for(AGENT.upper()), FACTS_OF_THE_AGENT, "a resource id has any case")
        self.assertIsNone(result.facts_for(AGENT + "-other"), "a resource that was not researched has no facts")
        self.assertTrue(all(isinstance(value, (bool, int)) or (isinstance(value, str) and len(value) <= 32) for value in result.facts_for(AGENT).values()))
        self.assertLessEqual(set(result.facts_for(AGENT)), set(surroundings.ANY_FACTS))

    def test_the_facts_hold_no_text_of_the_estate(self):
        azure = agent_azure()
        azure.rows[AGENT.lower()]["tags"] = {"owner": "TEXT-OF-THE-ESTATE", "costcenter": "TEXT-OF-THE-ESTATE"}
        facts = research_any(azure, AGENTS, [AGENT])[0].facts_for(AGENT)
        self.assertNotIn("TEXT-OF-THE-ESTATE", json.dumps(facts))
        self.assertTrue(facts["ownerTag"], "that a tag names an owner is a flag, and the tag is not in it")

    def test_a_policy_assignment_and_a_write_of_an_application_are_counted_and_make_the_route_where_defined(self):
        azure = agent_azure(RULE)
        azure.assignments = [{"scope": "/providers/Microsoft.Management/managementGroups/mg-landing", "enforcement": "DoNotEnforce", "parameters": json.dumps({"one": {"value": AGENT}})}]
        azure.events = [by_an_application(written(RULE, "aaaaaaaa-1111-4222-8333-444444444444", days_ago=2))]
        result, _ = research_any(azure, AGENTS, [AGENT, RULE])
        named, applied = result.facts_for(AGENT), result.facts_for(RULE)
        self.assertEqual((named["route"], named["policyAssignments"], named["policyAboveSubscription"], named["policyUnenforced"], named["applicationWrites"]), ("where-defined", 1, True, 1, 0))
        self.assertEqual((applied["route"], applied["policyAssignments"], applied["applicationWrites"]), ("where-defined", 0, 1))

    def test_a_resource_that_the_log_shows_no_creation_and_no_write_of_in_its_window_is_older_than_the_log_and_unwritten_in_it(self):
        azure = Anything(AGENT)
        azure.rows[AGENT.lower()]["sd"] = None
        facts = research_any(azure, AGENTS, [AGENT])[0].facts_for(AGENT)
        self.assertEqual((facts["olderThanLog"], facts["notWrittenInLog"]), (True, True))
        self.assertNotIn("ageDays", facts)
        self.assertNotIn("changedDays", facts)
        self.assertNotIn("createdBy", facts, "no source says who made it: it is not recorded, and a fact says nothing then")
        azure.activity_events = lambda *args, **options: ([], False)
        partial = research_any(azure, AGENTS, [AGENT])[0].facts_for(AGENT)
        self.assertEqual({name for name in ("olderThanLog", "notWrittenInLog", "ageDays", "changedDays") if name in partial}, set(), "a log that was read in part shows no resource to be older than it")

    def test_a_read_that_failed_leaves_its_facts_out_and_they_are_neither_zero_nor_false(self):
        for read, gone, kept in (("refs", {"referredBy", "parts"}, {"ageDays", "policyAssignments", "applicationWrites", "route"}),
                                 ("policy-named", POLICY_FACTS | {"route"}, {"referredBy", "applicationWrites", "ageDays"}),
                                 ("policy-seen", POLICY_FACTS | {"route"}, {"referredBy", "applicationWrites"}),
                                 ("log", {"applicationWrites", "route"}, {"referredBy", "policyAssignments", "ageDays"}),
                                 ("ages", {"ageDays", "createdBy", "changedDays", "ownerTag", "managedByResource", "referredBy", "parts"}, {"policyAssignments", "applicationWrites", "route"})):
            with self.subTest(read=read):
                azure = agent_azure()
                azure.fail[read] = 500
                facts = research_any(azure, AGENTS, [AGENT])[0].facts_for(AGENT)
                self.assertEqual(set(FACTS_OF_THE_AGENT) - set(facts) - {"state"} - ({"changedBy"} if read == "ages" else set()) - ({"createdBy", "changedBy", "changedDays"} if read == "log" else set()),
                                 gone - {"state"} if read != "ages" else gone - {"changedBy"}, read)
                self.assertTrue(kept <= set(facts), (read, kept - set(facts)))

    def test_no_assignment_above_the_subscriptions_is_no_read_of_the_policy_that_a_count_of_none_may_rest_on(self):
        azure = agent_azure()
        azure.above = 0
        facts = research_any(azure, AGENTS, [AGENT])[0].facts_for(AGENT)
        self.assertTrue(POLICY_FACTS.isdisjoint(facts), "the assignments that name most resources are above the subscriptions, and this access does not see any")
        self.assertNotIn("route", facts, "nothing names it that this access sees, which is not the same as nothing naming it")
        azure.events = [by_an_application(written(AGENT, "aaaaaaaa-1111-4222-8333-444444444444", days_ago=2))]
        self.assertEqual(research_any(azure, AGENTS, [AGENT])[0].facts_for(AGENT)["route"], "where-defined", "that an application wrote it is true whatever else was not read")

    def test_a_resource_that_resource_graph_did_not_return_has_a_state_and_no_fact_of_its_own(self):
        azure = Anything()
        facts = research_any(azure, AGENTS, [AGENT])[0].facts_for(AGENT)
        self.assertEqual((facts["state"], facts.get("referredBy"), facts.get("ageDays"), facts.get("ownerTag")), ("unknown", None, None, None))

    def test_the_references_are_not_searched_once_the_time_is_up_and_what_was_left_is_unknown_and_said(self):
        azure = agent_azure(RULE)
        reader = impact.Reader(azure, [SUBSCRIPTION], NOW, own=[OWN])
        ctx = surroundings.Context(reader, own=[OWN], stop=lambda: True)
        result = surroundings.analyse(ctx, AGENTS, [AGENT, RULE], any_kind=True)
        self.assertNotIn("refs", azure.read, "no reference was searched")
        self.assertEqual((result.facts_for(AGENT)["state"], "referredBy" in result.facts_for(AGENT)), ("unknown", False))
        self.assertIn("what refers to 2 resources (no time was left)", result.digest([AGENT, RULE])["unchecked"])


class TheFactsOfAZone(unittest.TestCase):
    def test_a_zone_has_its_counts_of_networks_and_records_by_who_made_them(self):
        result, _, _ = research_zones()
        self.assertEqual(result.facts_for(E), {"state": "live", "route": "look", "linkedNetworks": 1, "records": 2, "recordsByEndpoints": 0, "recordsByEndpointsThatExist": 0,
                                               "recordsByEndpointsNotFound": 0, "recordsByOthers": 2, "recordsOnHeldAddresses": 1, "policyAssignments": 0, "policyAboveSubscription": False,
                                               "policyUnenforced": 0, "applicationWrites": 0})
        self.assertEqual((result.facts_for(C)["recordsByEndpointsThatExist"], result.facts_for(D)["recordsByEndpointsNotFound"], result.facts_for(D)["state"]), (1, 1, "unmatched"))
        self.assertEqual((result.facts_for(A)["records"], result.facts_for(B)["linkedNetworks"]), (0, 0), "a count of none that was read is a zero")
        self.assertLessEqual(set(result.facts_for(E)), set(surroundings.ZONE_FACTS))

    def test_a_zone_that_resource_graph_did_not_return_has_no_count_of_networks_or_records(self):
        facts = research_zones()[0].facts_for(ALL[-1])
        self.assertEqual((facts["state"], {"linkedNetworks", "records", "recordsByEndpoints", "recordsByOthers"} & set(facts)), ("unknown", set()))

    def test_a_read_of_the_records_that_failed_leaves_the_counts_of_records_out_for_the_zones_that_have_any(self):
        azure = Azure()
        azure.fail["records"] = 403
        result, _, _ = research_zones(azure)
        self.assertNotIn("recordsByEndpoints", result.facts_for(C))
        self.assertEqual(result.facts_for(C)["records"], 1, "the count of its record sets was read, and is a fact")
        self.assertEqual(result.facts_for(A)["recordsByEndpoints"], 0, "a zone that holds only its start of authority has no records to read: none made by an endpoint is true")

    def test_the_policy_and_the_writes_are_facts_when_read_and_not_when_the_read_failed_or_was_cut_short(self):
        azure = Azure()
        azure.events = [by_an_application(written(C, "aaaaaaaa-1111-4222-8333-444444444444"))]
        facts = research_zones(azure)[0].facts_for(C)
        self.assertEqual((facts["applicationWrites"], facts["route"]), (1, "where-defined"))
        for read in ("policy", "log"):
            broken = Azure()
            broken.fail["policy"] = 500 if read == "policy" else 0
            broken.log_fails = read == "log"
            if read == "log":
                broken.fail.pop("policy")
            lost = research_zones(broken)[0].facts_for(C)
            self.assertEqual((POLICY_FACTS.isdisjoint(lost), "applicationWrites" in lost), (read == "policy", read != "log"), read)
        partial = Azure()
        partial.activity_events = lambda *args, **options: ([], False)
        self.assertNotIn("applicationWrites", research_zones(partial)[0].facts_for(C))

    def test_the_queries_are_a_fact_only_when_they_were_read_and_the_tool_reads_none(self):
        azure = Azure()
        azure.points = {A.lower(): [mock.Mock(total=5, maximum=5, average=5)] * 30, B.lower(): [mock.Mock(total=0, maximum=0, average=0)] * 30}
        result, _, _ = research_zones(azure)
        self.assertEqual((result.facts_for(A)["queryUse"], result.facts_for(B)["queryUse"], "queryUse" in result.facts_for(C)), ("some", "zero", False))
        silent = Azure()
        silent.points = azure.points
        ctx = surroundings.Context(impact.Reader(silent, [SUBSCRIPTION], NOW, own=[OWN]), own=[OWN], metrics=False)
        result = surroundings.analyse(ctx, surroundings.ZONES, ALL)
        self.assertEqual(silent.metric_reads, 0)
        self.assertNotIn("queryUse", result.facts_for(A))
        self.assertFalse([line for line in result.digest(ALL)["unchecked"] if "queries" in line], "it does not say that queries were not read, as it did not mean to")


def box_of(azure, *held) -> tb.Toolbox:
    """A toolbox that has listed these resources, (id, type, cost) each, with the handles r1, r2 ... : the tool reads what is around them."""
    box = tb.Toolbox(azure, (SUBSCRIPTION,), NOW, [])
    box.own = frozenset({OWN})
    for number, (resource_id, kind, cost) in enumerate(held, 1):
        found = tb.Resource(f"r{number}", resource_id, kind, resource_id.rsplit("/", 1)[-1], "rg-ai", SUBSCRIPTION, "westeurope", {"owner": "TEXT-OF-THE-ESTATE"}, "", cost)
        entry = tb._Entry(found, SUBSCRIPTION, None, None, None, [], 0.0)
        box._entries[entry.key] = entry
        box._by_handle[found.handle] = entry
        box._by_type.setdefault((SUBSCRIPTION, kind), []).append(entry.key)
    return box


def ask(box, **arguments) -> dict:
    return json.loads(box.call("surroundings", arguments))


class TheToolThatShowsWhatIsAround(unittest.TestCase):
    def test_it_shows_one_table_for_each_type_and_keeps_the_facts_as_evidence_of_the_handle(self):
        azure = agent_azure(RULE)
        box = box_of(azure, (AGENT, AGENTS, 316.8), (RULE, RULES, 2.83))
        raw = box.call("surroundings", {"handles": ["r1", "r2"]})
        answer = json.loads(raw)
        first, second = answer["tables"]
        self.assertEqual((first["type"], first["cols"][:3], first["rows"][0][:3]), (AGENTS, ["handle", "state", "route"], ["r1", "referenced", "look"]))
        self.assertEqual(dict(zip(first["cols"][1:], first["rows"][0][1:])), FACTS_OF_THE_AGENT)
        self.assertEqual((second["type"], second["rows"][0][0], second["rows"][0][second["cols"].index("state")]), (RULES, "r2", "unreferenced"))
        self.assertEqual(box.evidence["r1"]["facts"], FACTS_OF_THE_AGENT)
        self.assertEqual(box.log[-1]["read"], {"r1": "d", "r2": "d"}, "the picture of a resource that the answer held data of")
        self.assertNotIn("unread", answer)
        self.assertNotIn("TEXT-OF-THE-ESTATE", raw)
        self.assertNotIn("agent-one", raw, "no name")
        self.assertTrue(answer["unchecked"] and all(isinstance(text, str) and len(text) <= 160 for text in answer["unchecked"]))

    def test_a_fact_that_was_not_read_is_no_column_and_the_answer_says_what_was_not_read(self):
        azure = agent_azure()
        azure.fail["refs"] = 500
        answer = ask(box_of(azure, (AGENT, AGENTS, 1.0)), handles=["r1"])
        (table,) = answer["tables"]
        self.assertEqual(table["rows"][0][table["cols"].index("state")], "unknown")
        self.assertTrue({"referredBy", "parts"}.isdisjoint(table["cols"]))
        self.assertTrue(any("what refers to the resources" in text for text in answer["unchecked"]), answer["unchecked"])

    def test_the_reads_stop_when_the_time_of_a_call_is_used_up_and_the_answer_says_so(self):
        azure = agent_azure()
        box = box_of(azure, (AGENT, AGENTS, 1.0))
        box.budget_seconds = -1.0
        answer = ask(box, handles=["r1"])
        self.assertNotIn("refs", azure.read)
        self.assertIn("what refers to 1 resource (no time was left)", answer["unchecked"])

    def test_the_log_of_a_resource_group_is_read_once_for_the_calls_of_a_run(self):
        azure = agent_azure(RULE)
        box = box_of(azure, (AGENT, AGENTS, 1.0), (RULE, RULES, 1.0))
        ask(box, handles=["r1"])
        ask(box, handles=["r2"])
        self.assertEqual(azure.log_reads, 1)

    def test_the_arguments_are_checked_as_those_of_every_tool(self):
        box = box_of(agent_azure(), (AGENT, AGENTS, 1.0))
        self.assertEqual(box.call("surroundings", {"handles": ["r9"]}), '{"error":"unknown-handle"}')
        for arguments in ({}, {"handles": []}, {"handles": [f"r{n}" for n in range(1, tb.MAX_SURROUNDED + 2)]}, {"handles": ["r1"], "days": 3}, {"handles": "r1"}):
            self.assertEqual(box.call("surroundings", arguments), '{"error":"bad-arguments"}', arguments)

    def test_a_fault_of_the_reads_is_a_word_and_never_a_raise(self):
        azure = agent_azure()
        azure.graph_many = mock.Mock(side_effect=RuntimeError("a fault"))
        answer = ask(box_of(azure, (AGENT, AGENTS, 1.0)), handles=["r1"])
        self.assertEqual((answer["tables"], answer["unread"]), ([], ["r1"]))

    def test_a_zone_is_shown_with_its_own_counts_and_the_tool_reads_no_metric_for_it(self):
        azure = Azure()
        azure.points = {A.lower(): [mock.Mock(total=5, maximum=5, average=5)] * 30}
        box = box_of(azure, (C, surroundings.ZONES, 3.0), (A, surroundings.ZONES, 3.0))
        (table,) = ask(box, handles=["r1", "r2"])["tables"]
        self.assertEqual(table["cols"], ["handle", *[name for name in surroundings.ZONE_FACTS if name != "queryUse"]])
        self.assertEqual(dict(zip(table["cols"], table["rows"][0]))["recordsByEndpointsThatExist"], 1)
        self.assertEqual(azure.metric_reads, 0, "other tools measure: this one reads what is around the zone")

    def test_the_facts_are_among_the_properties_that_code_holds_of_a_resource_and_only_once_read(self):
        azure = agent_azure()
        box = box_of(azure, (AGENT, AGENTS, 1.0))
        self.assertEqual(box.held(AGENTS)[0][1], {})
        ask(box, handles=["r1"])
        (_, properties, handle), = box.held(AGENTS)
        self.assertEqual(handle, "r1")
        self.assertEqual({name: value for name, value in properties.items() if name.startswith(playbook.FACT_PREFIX)}, {playbook.FACT_PREFIX + name: value for name, value in FACTS_OF_THE_AGENT.items()})


class WhatCodeReadsForAPatternThatComparesAFact(unittest.TestCase):
    def test_the_facts_of_a_kind_are_read_once_in_one_read_for_the_resources_that_have_none_yet(self):
        azure = agent_azure(RULE)
        box = box_of(azure, (AGENT, AGENTS, 316.8), (RULE, RULES, 2.83))
        self.assertEqual(box.hold_facts(AGENTS), 1)
        self.assertEqual(box.hold_facts(AGENTS), 1)
        self.assertEqual(azure.read.count("ages"), 1, "nothing is read twice")
        (_, properties, _), = box.held(AGENTS)
        self.assertEqual(properties["fact:referredBy"], 2)
        self.assertEqual(box.log, [], "it is no call of a tool: the log and the allowance of calls are as they were")
        self.assertEqual(box.evidence["r1"]["facts"]["referredBy"], 2)
        self.assertEqual(box.held(RULES)[0][1], {}, "the other kind was not read")

    def test_the_resources_that_a_tool_showed_come_first_then_the_dearest_and_at_most_the_limit(self):
        azure = Anything(AGENT, RULE, MACHINE)
        box = box_of(azure, (AGENT, MACHINES, 5.0), (RULE, MACHINES, 50.0), (MACHINE, MACHINES, 500.0))
        box._by_handle["r3"].resource.handle = ""  # listed and never shown by an answer: no handle
        with mock.patch.object(tb, "FACT_LOADS", 2):
            self.assertEqual(box.hold_facts(MACHINES), 2)
        read = {resource.resource_id for resource, properties, _ in box.held(MACHINES) if "fact:state" in properties}
        self.assertEqual(read, {AGENT, RULE}, "the two that have a handle, and not the dearest of all, which has none")

    def test_a_type_that_has_a_module_of_its_own_is_read_for_all_its_resources_up_to_the_limit_of_a_digest(self):
        azure = Azure()
        box = box_of(azure, *[(zone_id, surroundings.ZONES, 3.0) for zone_id in (A, B, C, D, E)])
        with mock.patch.object(tb, "FACT_LOADS", 2):
            self.assertEqual(box.hold_facts(surroundings.ZONES), 5)
        self.assertEqual(azure.read.count("zones"), 1, "one read for the type")

    def test_a_fault_of_the_reads_leaves_the_resources_without_facts_and_raises_nothing(self):
        azure = agent_azure()
        azure.graph_many = mock.Mock(side_effect=RuntimeError("a fault"))
        box = box_of(azure, (AGENT, AGENTS, 1.0))
        self.assertEqual(box.hold_facts(AGENTS), 0)
        self.assertEqual(box.hold_facts("not a type"), 0)


FACT = {"on": "fact", "name": "referredBy", "op": "eq", "value": 0}
OLD = {"on": "fact", "name": "ageDays", "op": "ge", "value": 30}
UNWRITTEN = {"on": "fact", "name": "notWrittenInLog", "op": "eq", "value": True}


class TheConditionOnAFact(unittest.TestCase):
    def test_a_fact_is_named_as_its_column_is_and_compared_with_a_number_a_flag_or_a_word(self):
        self.assertEqual(playbook.parse_conditions([FACT, UNWRITTEN, {"on": "fact", "name": "route", "op": "ne", "value": "where-defined"}]),
                         tuple(sorted([FACT, UNWRITTEN, {"on": "fact", "name": "route", "op": "ne", "value": "where-defined"}], key=lambda c: json.dumps(c, sort_keys=True))))
        for bad in ({**FACT, "name": "referred.by"}, {**FACT, "name": "fact:referredBy"}, {**FACT, "name": "1x"}, {**FACT, "name": ""}, {**FACT, "name": "x" * 42}, {**FACT, "value": "a text"},
                    {**FACT, "op": "gt", "value": "word"}, {**FACT, "op": "lt", "value": True}, {**FACT, "value": None}, {**FACT, "on": "facts"}):
            self.assertIsNone(playbook.parse_conditions([bad]), bad)
        self.assertEqual(playbook.parse_conditions([{**FACT, "stat": "total", "days": 7}]), (FACT,), "a statistic and a window are those of a metric: a fact has none")

    def test_the_words_of_a_condition_on_a_fact_say_that_it_is_one(self):
        self.assertEqual(playbook.conditions_text(playbook.parse_conditions([FACT, UNWRITTEN])), "the fact notWrittenInLog equals yes; the fact referredBy equals 0")

    def test_the_value_of_a_fact_is_the_one_that_the_toolbox_holds_under_the_prefix_and_no_property_of_that_name_stands_for_it(self):
        self.assertEqual(replay.value_of(FACT, {"fact:referredBy": 0}, {}), 0)
        self.assertIsNone(replay.value_of(FACT, {"referredBy": 5}, {}))
        self.assertIsNone(replay.value_of(FACT, {}, {"referredBy": {"total": 1, "days": 30}}))

    def test_what_the_tools_showed_for_a_rule_of_the_investigator_is_the_fact_of_the_handle_and_none_when_there_is_none(self):
        evidence = {"r1": {"facts": {"referredBy": 0, "notWrittenInLog": True}}, "r2": {"facts": {"referredBy": 2}}, "r3": {}}
        self.assertEqual([investigate._stated(evidence, handle, FACT) for handle in ("r1", "r2", "r3")], [0, 2, None])
        self.assertEqual(playbook.fits(playbook.parse_conditions([FACT, UNWRITTEN]), lambda condition: investigate._stated(evidence, "r2", condition)), False)
        self.assertIsNone(playbook.fits(playbook.parse_conditions([FACT, UNWRITTEN]), lambda condition: investigate._stated(evidence, "r3", condition)), "a fact that no tool showed is not a value that fails")

    def test_a_rule_that_compares_a_fact_is_kept_only_when_every_resource_of_the_finding_meets_it_by_what_the_tools_showed(self):
        evidence = {"r1": {"facts": {"referredBy": 0}}, "r2": {"facts": {"referredBy": 0}}}
        toolbox = FakeToolbox([resource(1), resource(2)], evidence)
        found = investigate.Finding(number=1, basis="other", proposal="investigate", rule=playbook.parse_conditions([FACT]), handles=["r1", "r2"])
        investigate._rule_fits(found, toolbox)
        self.assertEqual((found.rule, found.rule_note), (playbook.parse_conditions([FACT]), ""))
        evidence["r2"]["facts"]["referredBy"] = 1
        found = investigate.Finding(number=1, basis="other", proposal="investigate", rule=playbook.parse_conditions([FACT]), handles=["r1", "r2"])
        investigate._rule_fits(found, toolbox)
        self.assertEqual((found.rule, found.rule_note), (None, "its rule was dropped: a resource of the finding does not meet it"))
        del evidence["r2"]["facts"]
        found = investigate.Finding(number=1, basis="other", proposal="investigate", rule=playbook.parse_conditions([FACT]), handles=["r1", "r2"])
        investigate._rule_fits(found, toolbox)
        self.assertEqual((found.rule, found.rule_note), (None, "its rule was dropped: the tools did not show every value that it compares for each resource of the finding"))


KIND = "microsoft.example/things"


def pattern(*conditions, status="active") -> PatternRecord:
    when = playbook.parse_conditions(list(conditions))
    return PatternRecord(pattern_id=playbook.pattern_id(KIND, "investigate", when), kind=KIND, basis="other", proposal="investigate", when=when, status=status)


class Holding:
    """What the replay and the application of patterns ask of a toolbox: `held(kind)` gives the resources of a kind with their typed properties (and the facts under the prefix) and their handles, and
    `hold_facts(kind)` reads the facts of the resources that have none."""

    def __init__(self, facts: dict[str, dict], loaded: bool = False, handles: bool = True):
        self.numbers, self.facts, self.loaded, self.handles, self.evidence, self.reads = list(facts), facts, loaded, handles, {}, []

    def held(self, kind):
        if kind != KIND:
            return []
        return [(resource(n), {playbook.FACT_PREFIX + name: value for name, value in (self.facts[n] if self.loaded else {}).items()}, f"r{n}" if self.handles else "") for n in self.numbers]

    def hold_facts(self, kind):
        self.reads.append(kind)
        self.loaded = True
        return len(self.numbers)


class WhatAPatternOnAFactFindsAndWhatItIsCountedOn(unittest.TestCase):
    def test_a_replay_reads_the_facts_of_a_kind_once_and_counts_the_resources_that_have_them(self):
        box = Holding({1: {"referredBy": 0}, 2: {"referredBy": 0}, 3: {"referredBy": 4}, 4: {}})
        counted = replay.run(box, [pattern(FACT), pattern(FACT, UNWRITTEN)], "2026-12-09T10:00:00Z", None, None, 12, 3, box.hold_facts)
        self.assertEqual(box.reads, [KIND], "once for the kind, and not for each pattern")
        by_conditions = {len(p.when): p for p in counted}
        self.assertEqual((by_conditions[1].replayed, by_conditions[1].hits), (3, 2), "the fourth has no fact: it is neither a hit nor a miss")
        self.assertEqual((by_conditions[2].replayed, by_conditions[2].hits), (1, 0), "no resource has the flag that the second pattern also compares: only the one that fails the first condition is known not to fit")

    def test_a_replay_with_no_reader_of_facts_counts_no_resource_for_a_pattern_on_a_fact(self):
        box = Holding({1: {"referredBy": 0}})
        (counted,) = replay.run(box, [pattern(FACT)], "2026-12-09T10:00:00Z", None, None, 12, 3)
        self.assertEqual((counted.replayed, counted.hits, counted.replays), (0, 0, 0))
        self.assertEqual(box.reads, [])

    def test_a_pattern_that_compares_no_fact_reads_none(self):
        box = Holding({1: {"referredBy": 0}})
        replay.run(box, [pattern({"on": "property", "name": "state", "op": "eq", "value": "Stopped"})], "2026-12-09T10:00:00Z", None, None, 12, 3, box.hold_facts)
        self.assertEqual(box.reads, [])

    def test_the_kinds_that_a_replay_reads_the_facts_of_are_at_most_the_limit_and_a_read_that_fails_is_not_a_failure_of_the_replay(self):
        class Failing(Holding):
            def hold_facts(self, kind):
                raise RuntimeError("a fault")

        box = Failing({1: {"referredBy": 0}})
        (counted,) = replay.run(box, [pattern(FACT)], "2026-12-09T10:00:00Z", None, None, 12, 3, box.hold_facts)
        self.assertEqual((counted.replayed, counted.replays), (0, 0))

    def test_a_pattern_in_use_that_compares_a_fact_finds_the_resources_that_meet_it_and_that_a_tool_showed(self):
        box = Holding({1: {"referredBy": 0}, 2: {"referredBy": 3}, 3: {"referredBy": 0}})
        (found,) = patternrun.run(box, [pattern(FACT)], box.hold_facts)
        self.assertEqual((found.held, found.seen, found.hits), (3, 3, 2))
        self.assertEqual(sorted(found.handles), ["r1", "r3"])
        self.assertEqual(found.raw["metric_evidence"], [], "no measurement is cited for a pattern that compares only a fact")
        self.assertIn("the fact referredBy equals 0", found.raw["summary"])
        self.assertEqual(box.reads, [KIND])

    def test_a_pattern_in_use_finds_nothing_for_a_fact_that_was_not_read_and_reads_only_for_a_pattern_that_compares_a_fact(self):
        box = Holding({1: {"referredBy": 0}})
        self.assertEqual(patternrun.run(box, [pattern(FACT)]), [], "no reader of facts: none was read, and none is counted")
        measured = Holding({1: {}})
        patternrun.run(measured, [pattern({"on": "metric", "name": "MetricA", "stat": "total", "days": 30, "op": "le", "value": 0})], measured.hold_facts)
        self.assertEqual(measured.reads, [])

    def test_a_run_reads_the_facts_of_no_more_than_the_limit_of_kinds_and_a_failed_read_stops_nothing(self):
        kinds = [f"microsoft.example/kind{n}" for n in range(patternrun.FACT_KINDS + 2)]
        read = []

        def reader(kind):
            read.append(kind)
            raise RuntimeError("a fault")

        patterns = [PatternRecord(pattern_id=playbook.pattern_id(kind, "investigate", playbook.parse_conditions([FACT])), kind=kind, basis="other", proposal="investigate",
                                  when=playbook.parse_conditions([FACT]), status="active") for kind in kinds]
        self.assertEqual(patternrun.run(Holding({}), patterns, reader), [])
        self.assertEqual((len(read), set(read) <= set(kinds)), (patternrun.FACT_KINDS, True))


class WhatTheSkepticIsShown(unittest.TestCase):
    def row(self, evidence):
        toolbox = FakeToolbox([resource(1)], {"r1": {**metrics(MetricA=0), **evidence}})
        return investigate._row(built(toolbox, ["r1"])[0].items[0], toolbox, investigate.SKEPTIC_METRICS, investigate.FULL, True, True)

    def test_the_row_of_a_resource_carries_the_facts_that_were_read_for_it_and_only_typed_ones(self):
        row = self.row({"facts": {"referredBy": 0, "notWrittenInLog": True, "route": "look", "createdBy": "person", "bad name": 1, "text": "a text with spaces", "negative": -1, "nested": {"a": 1}}})
        self.assertEqual(row["facts"], {"createdBy": "person", "notWrittenInLog": True, "referredBy": 0, "route": "look"})

    def test_a_row_of_a_resource_that_no_fact_was_read_for_has_none(self):
        self.assertNotIn("facts", self.row({}))
        self.assertNotIn("facts", self.row({"facts": {}}))
        self.assertNotIn("facts", self.row({"facts": "not facts"}))

    def test_the_facts_are_in_the_text_that_the_skeptic_gets_at_every_level_of_detail(self):
        toolbox = FakeToolbox([resource(1)], {"r1": {**metrics(MetricA=0), "facts": {"referredBy": 0}}})
        for level in investigate.DETAIL:
            text = investigate._skeptic_text(built(toolbox, ["r1"]), toolbox, level)
            self.assertEqual(json.loads(text)["findings"][0]["evidence"][0]["facts"], {"referredBy": 0}, level)

    def test_the_second_review_is_shown_the_facts_that_code_read_for_the_zones_of_a_finding_and_none_for_a_kind_that_nothing_read(self):
        h, _ = investigate_zones()
        (finding,) = json.loads(h.foundry.inputs()[1])["findings"]
        rows = {row["handle"]: row for row in finding["evidence"]}
        self.assertEqual(sorted(rows), [f"r{n}" for n in range(1, 8)])
        self.assertEqual((rows["r3"]["facts"]["state"], rows["r3"]["facts"]["recordsByEndpointsThatExist"], rows["r4"]["facts"]["recordsByEndpointsNotFound"]), ("live", 1, 1))
        self.assertEqual(rows["r7"]["facts"]["state"], "unknown", "a zone that Resource Graph did not return is unknown, with the facts that were read for it and none that were not")
        self.assertNotIn("recordsByOthers", rows["r7"]["facts"])
        h, _ = investigate_zones(kind="microsoft.example/things")
        (finding,) = json.loads(h.foundry.inputs()[1])["findings"]
        self.assertFalse([row for row in finding["evidence"] if "facts" in row], "no tool and no read showed a fact for these resources")


if __name__ == "__main__":
    unittest.main()

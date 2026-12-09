"""What is around the resources of a finding (cases/surroundings.py, docs/proposals/35-research-per-finding.md): the digest that code makes of the zones of a finding with reads only, what each state and
each route rests on, what a case keeps of it and what a page says of it. A read that fails is never "none". Every name, id and number is INVENTED: a fake of Azure answers (AGENTS.md rules 17, 24 and 29).
"""
import datetime as dt
import json
import re
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import support  # noqa: F401  (it puts the app on the path)
from support import NOW, RG, SUBSCRIPTION
from test_investigate import FakeArm, FakeFoundry, FakeToolbox, Harness, Moving, answer, entry, finding, loop_for, metrics, resource
from test_web_support import Console

from cases import brief, impact, run, surroundings
from cases.approvals import build_advice
from cases.arm import MetricPoint
from cases.decide import NO_MEASUREMENT
from cases.http import HttpError
from cases.models import GROUP_FACT, STAKE
from cases.redact import Redactor

KIND = surroundings.ZONES
OWN = "99999999-8888-7777-6666-555555555555"
AUTOMATION = "aaaaaaaa-1111-4222-8333-444444444444"
GUID_UP, GUID_GONE = "11111111-aaaa-4bbb-8ccc-222222222222", "33333333-aaaa-4bbb-8ccc-444444444444"
ABOVE = "/providers/Microsoft.Management/managementGroups/mg-landing"
LEVEL = "AtScopeAboveAndBelow"


def zone(name: str, group: str = "rg-dns") -> str:
    return f"{RG}/{group}/providers/Microsoft.Network/privateDnsZones/{name}.example.net"


A, B, C, D, E, F, G = (zone(name) for name in "abcdefg")
ALL = [A, B, C, D, E, F, G]


def made_by(guid: str, name: str = "pe-one") -> str:
    return f"created by private endpoint {name} with resource guid {guid}"


def a_record(zone_id: str, *addresses: str, creator: str = "") -> dict:
    return {"zone": zone_id.lower(), "rtype": "microsoft.network/privatednszones/a", "creator": creator, "records": [{"ipv4Address": address} for address in addresses]}


def days(total, count: int = 30) -> list:
    return [MetricPoint(f"2026-10-{day:02d}T00:00:00Z", total, total, total) for day in range(1, count + 1)]


def written(zone_id: str, caller: str, days_ago: int = 3) -> dict:
    when = (NOW - dt.timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S.0000000Z")
    return {"operationName": {"value": "Microsoft.Network/privateDnsZones/write"}, "status": {"value": "Succeeded"}, "eventTimestamp": when, "caller": caller, "resourceId": zone_id}


class Azure(FakeArm):
    """A fake of everything that the research of zones reads: Resource Graph (the zones, their records, the private endpoints, the holders of addresses, the policy assignments), Azure Monitor and the
    Activity Log. By default: A is linked and holds only its start of authority, B is linked to nothing, C holds a record that an endpoint that exists made, D one that an endpoint that is not there made,
    E two records that no endpoint made (one address is held by a network interface), F a record of a kind that has no address, and G is not returned. No policy names any of them, nobody wrote them, and
    no query was counted. `fail` maps the name of a read (zones, records, endpoints, addresses, policy, queries, log) to the status that it answers with."""

    def __init__(self):
        super().__init__()
        self.zones = {A.lower(): (1, 1), B.lower(): (1, 0), C.lower(): (2, 1), D.lower(): (2, 2), E.lower(): (3, 1), F.lower(): (2, 1)}
        self.records = {C.lower(): [a_record(C, "10.0.0.1", creator=made_by(GUID_UP))], D.lower(): [a_record(D, "10.0.0.2", creator=made_by(GUID_GONE))],
                        E.lower(): [a_record(E, "10.0.0.4"), a_record(E, "10.0.0.9")],
                        F.lower(): [{"zone": F.lower(), "rtype": "microsoft.network/privatednszones/cname", "creator": "", "records": [{"cname": "elsewhere.example.net"}]}]}
        self.endpoints, self.nics, self.balancers = {GUID_UP}, {"10.0.0.4"}, set()
        self.assignments: list[dict] = []
        self.above = 5
        self.points: dict[str, list] = {}
        self.fail: dict[str, int] = {}
        self.read: list[str] = []
        self.options: dict[str, dict] = {}
        self.metric_reads = 0

    def graph_many(self, subscriptions, query, **options):
        what = re.match(r"// meternaut:research-([\w-]+)", query).group(1)
        self.read.append(what)
        self.options[what] = options
        if what in self.fail:
            raise HttpError(self.fail[what], f"POST management.azure.com: {self.fail[what]} not now")
        quoted = {text.lower() for text in re.findall(r"'([^']+)'", query)}
        if what == "zones":
            return [{"id": zone_id, "recordSets": sets, "links": links} for zone_id, (sets, links) in self.zones.items() if zone_id in quoted]
        if what == "records":
            return [row for zone_id in quoted for row in self.records.get(zone_id, [])]
        if what == "endpoints":
            return [{"guid": guid} for guid in self.endpoints]
        if what in ("nics", "balancers"):
            return [{"address": address} for address in (self.nics if what == "nics" else self.balancers) if address in quoted]
        if what == "policy":
            return list(self.assignments)
        return [{"total": self.above + 3, "aboveSubscription": self.above}]

    def metrics(self, resource_id, metric, start, end):
        self.metric_reads += 1
        if "queries" in self.fail:
            raise HttpError(self.fail["queries"], f"GET management.azure.com: {self.fail['queries']} not now")
        return "Count", self.points.get(resource_id.lower(), [])


def research(azure=None, ids=ALL, stop=None, **limits):
    azure = azure or Azure()
    reader = impact.Reader(azure, [SUBSCRIPTION], NOW, own=[OWN], **limits)
    ctx = surroundings.Context(reader, own=[OWN], stop=stop)
    return surroundings.analyse(ctx, KIND, ids), azure, ctx


def member(result, zone_id: str) -> dict:
    return result.members[surroundings.member_key(zone_id)]


def states_of(result, ids=ALL) -> dict:
    return {zone_id.rsplit("/", 1)[-1].split(".")[0]: member(result, zone_id)["s"] for zone_id in ids}


class TheStateOfAZone(unittest.TestCase):
    def test_each_state_follows_the_facts_that_were_read(self):
        result, azure, _ = research()
        self.assertEqual(states_of(result), {"a": "empty", "b": "unlinked", "c": "live", "d": "unmatched", "e": "live", "f": "unmatched", "g": "unknown"})
        digest = result.digest(ALL)
        self.assertEqual(digest["states"], {"live": 2, "empty": 1, "unmatched": 2, "unlinked": 1, "unknown": 1})
        self.assertEqual(digest["lines"][0], "Of the 7: 2 are in use by a record or by queries, 1 holds no record, 2 hold records that match nothing that was read, 1 is linked to no network, 1 could not be read.")
        self.assertEqual((member(result, C)["g"], member(result, D)["o"], member(result, E)["h"], member(result, E)["a"]), (1, 1, 1, 2), "an endpoint that exists, one that is not there, and the addresses that something holds")

    def test_the_rows_say_what_was_read_and_where_in_the_words_of_code(self):
        digest = research()[0].digest(ALL)
        rows = {name: (value, source) for name, value, source in digest["rows"]}
        self.assertEqual(rows["Linked to a network"], ("5 of 6. 1 is linked to none.", "Azure Resource Graph"))
        self.assertEqual(rows["Record sets"], ("2 hold none besides the start-of-authority record. 4 hold 5 in all.", "Azure Resource Graph"))
        self.assertEqual(rows["Records made by a private endpoint"], ("1 of 2 by an endpoint that exists. 1 by one that is not in what was read.", "Azure Resource Graph"))
        self.assertEqual(rows["Records made by none"], ("1 of 2 point at an address that a network interface or a load balancer holds.", "Azure Resource Graph"))
        self.assertEqual(rows["Named by a policy assignment"], ("None of 7.", "Azure Resource Graph"))
        self.assertEqual(rows["Queries, last 30 days"], ("No data for 7.", "Azure Monitor"))
        self.assertEqual(rows["Written by an application, last 90 days"], ("None found", "Activity Log"))
        self.assertIn("private endpoints in subscriptions that this access does not read", digest["unchecked"])
        self.assertIn("1 zone that Resource Graph did not return", digest["unchecked"])

    def test_queries_follow_the_rule_of_the_impact_check_a_count_shows_use_and_only_a_long_run_of_nil_shows_none(self):
        azure = Azure()
        azure.points = {A.lower(): days(5), B.lower(): days(0), D.lower(): days(0, 5)}
        result, _, _ = research(azure)
        self.assertEqual(states_of(result)["a"], "live", "a count shows use of a zone that holds no record")
        self.assertEqual((member(result, B)["s"], member(result, B).get("q")), ("unlinked", "zero"), "nil on every one of 30 days: none counted, which says nothing of the links")
        self.assertEqual((member(result, D)["s"], member(result, D).get("q")), ("unmatched", None), "nil on 5 days is no measurement")
        self.assertEqual(dict((name, value) for name, value, _ in result.digest(ALL)["rows"])["Queries, last 30 days"], "Counted for 1. None counted on at least 20 days for 1. No data for 5.")

    def test_a_read_that_failed_makes_the_zones_that_it_matters_for_unknown_and_is_said(self):
        for read, status, unknown, said in (("zones", 500, set("abcdefg"), "the zones themselves (the read failed)"),
                                            ("records", 403, set("cdefg"), "their records (not visible with this access)"),
                                            ("endpoints", 500, set("cdg"), "the private endpoints (the read failed)"),
                                            ("nics", 500, set("eg"), "the addresses of their records (the read failed)"),
                                            ("policy", 500, set("g"), "the policy assignments (the read failed)"),
                                            ("queries", 500, set("g"), "the queries that were counted (the read failed)")):
            with self.subTest(read=read):
                azure = Azure()
                azure.fail[read] = status
                result, _, _ = research(azure)
                digest = result.digest(ALL)
                self.assertEqual({name for name, state in states_of(result).items() if state == "unknown"}, unknown)
                self.assertIn(said, digest["unchecked"])
                self.assertFalse(digest["complete"])

    def test_the_budget_of_reads_is_used_up_and_what_was_not_read_is_unknown(self):
        result, azure, ctx = research(max_reads=2)
        self.assertEqual(ctx.reader.reads, 2)
        self.assertEqual(azure.metric_reads, 0, "no read of a metric when the budget is gone")
        self.assertFalse(result.digest(ALL)["complete"])
        self.assertIn("unknown", result.digest(ALL)["states"])

    def test_no_time_left_means_no_read_of_the_queries_and_the_digest_says_how_many(self):
        result, azure, _ = research(stop=lambda: True)
        self.assertEqual(azure.metric_reads, 0)
        self.assertIn("the queries of 6 zones", result.digest(ALL)["unchecked"], "G was not returned, so it has no queries to ask for")

    def test_the_endpoints_and_the_policy_coverage_are_read_once_for_all_the_digests_of_a_context(self):
        azure = Azure()
        reader = impact.Reader(azure, [SUBSCRIPTION], NOW, own=[OWN])
        ctx = surroundings.Context(reader, own=[OWN])
        surroundings.analyse(ctx, KIND, ALL)
        surroundings.analyse(ctx, KIND, [C, D])
        self.assertEqual((azure.read.count("endpoints"), azure.read.count("policy-seen")), (1, 1))


class TheRoute(unittest.TestCase):
    def assigned(self, azure):
        azure.assignments = [{"scope": ABOVE, "enforcement": "Default", "parameters": json.dumps({"one": {"value": C}, "two": {"value": E}})},
                             {"scope": f"/subscriptions/{SUBSCRIPTION}", "enforcement": "DoNotEnforce", "parameters": json.dumps({"x": {"value": B}})}]
        azure.events = [written(A, AUTOMATION), written(D, "maya@example.invalid"), written(F, OWN)]

    def test_the_route_is_where_defined_when_a_policy_names_the_zone_or_an_application_wrote_it_and_look_otherwise(self):
        azure = Azure()
        self.assigned(azure)
        result, _, _ = research(azure)
        routes = {name: member(result, zone_id)["r"] for name, zone_id in zip("abcdefg", ALL)}
        self.assertEqual(routes, {"a": "where-defined", "b": "where-defined", "c": "where-defined", "d": "look", "e": "where-defined", "f": "look", "g": "look"},
                         "A: an application wrote it. B and C and E: an assignment names it. D: a person wrote it. F: Meternaut's own identity wrote it")
        digest = result.digest(ALL)
        self.assertEqual(digest["routes"], {"where-defined": 4, "look": 3})
        self.assertEqual(digest["lines"][1], "4 of 7 are named by a policy assignment or written by an application. 3 are named by none.")
        rows = {name: value for name, value, _ in digest["rows"]}
        self.assertEqual(rows["Named by a policy assignment"], "3 of 7, 2 of them by an assignment above the subscription. 1 of the assignments is not enforced.")
        self.assertEqual(rows["Written by an application, last 90 days"], "1 of 7")

    def test_the_policy_is_asked_for_what_is_assigned_above_the_subscriptions_too_and_the_coverage_is_said(self):
        azure = Azure()
        azure.above = 0
        result, _, _ = research(azure)
        self.assertEqual((azure.options["policy"], azure.options["policy-seen"]), ({"authorization_scope": LEVEL}, {"authorization_scope": LEVEL}))
        self.assertIn("policy assignments above the subscriptions (none was returned)", result.digest(ALL)["unchecked"])
        self.assertTrue({"policy exemptions", "what each policy does"} <= set(result.digest(ALL)["unchecked"]), "what this version does not read of a policy is said every time")

    def test_a_zone_whose_name_only_begins_like_the_one_that_a_policy_names_is_not_named(self):
        azure = Azure()
        azure.assignments = [{"scope": ABOVE, "enforcement": "Default", "parameters": json.dumps({"one": {"value": C + ".old"}})}]
        result, _, _ = research(azure)
        self.assertNotIn("n", member(result, C), "the id that the policy holds is another zone's")
        azure.assignments = [{"scope": ABOVE, "enforcement": "Default", "parameters": json.dumps({"one": {"value": C}})},
                             {"scope": ABOVE, "enforcement": "Default", "parameters": json.dumps({"list": [C.upper()]})}]
        self.assertEqual(member(research(azure)[0], C)["n"], 2, "the whole id is found in any case, and counted for each assignment that holds it")


class TheDigest(unittest.TestCase):
    def test_it_says_when_it_was_read_and_holds_the_facts_of_a_few_zones_and_the_counts_of_many(self):
        result, _, _ = research()
        digest = result.digest(ALL)
        self.assertEqual((digest["v"], digest["readAt"], digest["kind"], digest["count"]), (brief.SURROUNDINGS_VERSION, "2026-11-04T12:00:00Z", KIND, 7))
        self.assertEqual(len(digest["members"]), 7)
        names = [zone(f"zone-{n:03d}-{'x' * 60}") for n in range(60)]
        azure = Azure()
        azure.zones = {name.lower(): (1, 1) for name in names}
        big = research(azure, names)[0].digest(names)
        text = json.dumps(big, separators=(",", ":"))
        self.assertEqual((big["states"], big["members"]), ({"empty": 60}, {}), "a group keeps its counts and no list: a record of the store holds 30,000 characters")
        self.assertLess(len(text), 4000)
        self.assertFalse(any(name.split("/")[-1].lower() in text.lower() for name in names), "no name of the estate is in a digest")
        self.assertEqual(research(azure, names[:3])[0].digest(names[:3])["members"].keys(), {surroundings.member_key(name) for name in names[:3]})

    def test_a_digest_of_a_group_that_stands_for_more_resources_than_it_covers_says_so(self):
        result, _, _ = research()
        digest = result.digest(ALL, total=10)
        self.assertEqual(digest["count"], 10)
        self.assertIn("3 resources beyond the first 7", digest["unchecked"])

    def test_a_digest_of_one_zone_comes_from_the_same_read_and_counts_only_that_zone(self):
        result, azure, _ = research()
        reads = len(azure.read)
        one = result.digest([C])
        self.assertEqual((one["count"], one["states"], one["routes"], len(azure.read)), (1, {"live": 1}, {"look": 1}, reads))
        self.assertEqual(dict((name, value) for name, value, _ in one["rows"])["Records made by a private endpoint"], "1 of 1 by an endpoint that exists.")

    def test_a_fault_of_the_module_is_a_digest_that_says_that_nothing_was_read_and_other_kinds_have_no_module(self):
        azure = Azure()
        azure.graph_many = lambda *args, **options: (_ for _ in ()).throw(ValueError("broken"))
        result, _, ctx = research(azure)
        digest = result.digest(ALL)
        self.assertEqual((digest["states"], digest["complete"]), ({"unknown": 7}, False))
        self.assertEqual((digest["lines"], digest["rows"]), (["Of the 7: 7 could not be read."], []), "nothing is said of what names or writes a zone that was not read, and no row says 0 of 0")
        self.assertIsNone(surroundings.analyse(ctx, "microsoft.compute/disks", ALL))
        self.assertEqual([surroundings.has_module(kind) for kind in ("Microsoft.Network/privateDnsZones", KIND, "microsoft.compute/disks", "", None)], [True, True, False, False, False])
        self.assertIsNone(surroundings.digest_of({"surroundings": {"v": 0, "members": {}}}))

    def test_the_module_only_reads_with_the_reads_that_the_app_may_make(self):
        source = Path(surroundings.__file__).read_text(encoding="utf-8")
        self.assertEqual(set(re.findall(r"arm\.(\w+)\(", source)), {"metrics", "activity_events"}, "the only calls of the module to Azure besides the queries of the reader")
        self.assertEqual(re.findall(r"\b(?:put|post|patch|delete|request|urlopen)\(", source, re.I), [], "no write and no call of its own")
        for query in (surroundings.ZONES_Q, surroundings.RECORDS_Q, surroundings.ENDPOINTS_Q, surroundings.NICS_Q, surroundings.BALANCERS_Q, surroundings.POLICY_Q, surroundings.POLICY_SEEN_Q):
            self.assertTrue(query.startswith("// meternaut:research-"), "each query says that it is this app's own")
            self.assertRegex(query, r"\n(?:resources|dnsresources|policyresources)\n", "and reads one table of Resource Graph")


def investigate_zones(count: int = 7, *, azure=None, kind: str = KIND, clock=None, measured: bool = True):
    """One investigation of a finding that asks for a look at `count` zones and has no saving priced (the case of 7 December), with the fake of Azure for the reads of the run. `measured` False is the case
    of that day: the finding cites no measurement of the use of the zones."""
    zones = (ALL * 20)[:count] if count <= len(ALL) else [zone(f"z{n:03d}") for n in range(count)]
    resources = [resource(n + 1, resource_type=kind, resource_id=zone_id, name=zone_id.rsplit("/", 1)[-1], resource_group="rg-dns", cost_usd_30d=3.0) for n, zone_id in enumerate(zones)]
    handles = [r.handle for r in resources]
    raw = finding(handles=handles, basis="other", proposal="investigate", confidence=0.4, summary="These are used a little.", evidence=[entry(handle, "Traffic", 40) for handle in handles] if measured else [],
                  change=None)
    clock = clock or Moving()
    h = Harness(FakeFoundry(answer(raw)), FakeToolbox(resources, {r.handle: metrics(Traffic=40) for r in resources}), clock=clock, extras=loop_for(clock))
    azure = azure or Azure()
    h.arm = h.s.arm = azure
    h.go()
    return h, azure


class TheCaseKeepsTheDigest(unittest.TestCase):
    def test_a_finding_about_zones_keeps_what_was_read_in_the_facts_of_its_case_and_drops_nothing(self):
        h, azure = investigate_zones()
        (case,) = h.store.cases_recent()
        found = case.facts["surroundings"]
        self.assertEqual((found["count"], found["states"]), (7, {"live": 2, "empty": 1, "unmatched": 2, "unlinked": 1, "unknown": 1}))
        self.assertIn(GROUP_FACT, case.facts, "seven zones are one case")
        self.assertEqual((case.status, h.result.cases, h.result.dropped), ("needs_human", 1, 0), "the digest drops nothing")
        self.assertLess(len(case.to_json()), 30000, "a case must fit the property of the store")
        notes = [note for note in h.notes if note.startswith("finding 1: what is around its 7 resources of one kind was read")]
        self.assertEqual(len(notes), 1)
        self.assertIn("2 live, 1 empty, 2 unmatched, 1 unlinked, 1 unknown", notes[0])

    def test_the_finding_of_7_december_with_no_saving_and_no_measurement_is_asked_about_as_a_flag_with_what_it_costs(self):
        h, _ = investigate_zones(measured=False)
        (case,) = h.store.cases_recent()
        self.assertEqual((case.status, case.saving_usd_month, case.objections[:1]), ("needs_human", None, (NO_MEASUREMENT,)), "no saving, and nothing measured")
        self.assertTrue(brief.is_flag(case))
        (plan,) = h.store.plans_open()
        self.assertEqual((case.plan_id, plan.family, plan.saving_usd_month, plan.waiting_costs_usd_day, plan.preconditions[STAKE]), (plan.plan_id, "advise", None, None, 21.0),
                         "what it costs in 30 days orders the flags, and nothing says that it saves")
        self.assertNotIn("costAtAsk", plan.preconditions, "the cost is not the baseline that the bill is held against")
        self.assertEqual(h.result.not_asked, {})
        text = Console(store=h.store).get(f"/ok/{plan.plan_id}").main.text()
        self.assertIn("together cost $21.00 a month, about $252 a year. No saving has been worked out.", text)
        self.assertIn("Surroundings Read 4 November. Of the 7: 2 are in use by a record or by queries", text)
        self.assertNotRegex(text, r"Could save|Saves ")

    def test_a_kind_without_a_module_is_read_for_nothing_and_a_fault_of_the_reads_costs_the_run_nothing(self):
        h, azure = investigate_zones(kind="microsoft.example/things")
        self.assertEqual(azure.read, [])
        (case,) = h.store.cases_recent()
        self.assertNotIn("surroundings", case.facts)
        azure = Azure()
        azure.graph_many = lambda *args, **options: (_ for _ in ()).throw(ValueError("broken"))
        h, _ = investigate_zones(azure=azure)
        (case,) = h.store.cases_recent()
        self.assertEqual((h.result.cases, case.facts["surroundings"]["states"]), (1, {"unknown": 7}))

    def test_the_watch_gives_an_open_case_that_holds_no_digest_its_digest_once_a_week(self):
        h, azure = investigate_zones()
        (case,) = h.store.cases_recent()
        h.store.case_update(case.case_id, lambda kept: replace(kept, facts={key: value for key, value in kept.facts.items() if key != "surroundings"}))
        said: list[str] = []

        def watch(arm):
            s = SimpleNamespace(extras=h.extras, clock=h.clock, arm=arm, settings=h.settings, redact=Redactor(), monotonic=h.s.monotonic)
            run._check_surroundings(s, said.append)
            return h.store.case_get(case.case_id)

        fresh = Azure()
        kept = watch(fresh)
        self.assertEqual(kept.facts["surroundings"]["states"], {"live": 2, "empty": 1, "unmatched": 2, "unlinked": 1, "unknown": 1})
        self.assertEqual(kept.facts["surroundings"]["count"], 7, "the digest of a group is made for the ids that the case keeps")
        self.assertTrue(any(line.startswith("what is around the 7 resources of an open case was read") for line in said), said)
        again = Azure()
        watch(again)
        self.assertEqual(again.read, [], "a digest that is younger than a week is kept")
        h.clock.advance(days=run.SURROUNDINGS_AGE_DAYS + 1)
        later = Azure()
        watch(later)
        self.assertIn("zones", later.read)

    def test_the_page_of_a_request_shows_the_digest_in_the_words_of_code_and_no_name(self):
        h, _ = investigate_zones()
        (case,) = h.store.cases_recent()
        plan = build_advice(case, h.extras.approvers(), h.clock(), h.extras.approvals.settings)
        h.store.plan_put(plan)
        h.store.case_put(replace(case, plan_id=plan.plan_id))
        b = brief.build_brief(h.store.case_get(case.case_id), plan, None, (), now=h.clock())
        self.assertEqual(b.surroundings.rows[0], ("Linked to a network", "5 of 6. 1 is linked to none.", "Azure Resource Graph"))
        self.assertTrue(b.surroundings.read.startswith("Read "))
        self.assertTrue(b.surroundings.unchecked.startswith("Not read: "))
        text = Console(store=h.store).get(f"/ok/{plan.plan_id}").content
        for said in ("Surroundings Read 4 November. Of the 7: 2 are in use by a record or by queries", "What was read Fact Value Source Linked to a network 5 of 6. 1 is linked to none.", "Not read: policy exemptions"):
            self.assertIn(said, text)
        self.assertNotIn("surroundings", text, "the raw digest is not listed among the typed facts")


if __name__ == "__main__":
    unittest.main()

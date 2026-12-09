"""What is around the resources of any kind (cases/surroundings.py `_any`, docs/proposals/35-research-per-finding.md): the generic read that the Watch makes for every open case whose kind has no module of its
own. What each resource has (its age, who made it and last wrote it as a kind of identity, what refers to it, which policy assignment names it, whether an application wrote it, whether a tag names an
owner), what a digest of it says, and the findings of 7 December that no priced saving let through, taken from the finding to an open request. Every name, id and number is INVENTED: a fake of Azure answers.
"""
import json
import re
import unittest
from collections import Counter
from dataclasses import replace
from unittest import mock

import support  # noqa: F401  (it puts the app on the path)
from support import NOW, RG, SUBSCRIPTION
from test_investigate import FakeArm, Harness, Moving, loop_for
from test_surroundings import ABOVE, AUTOMATION, OWN, written
from test_web_support import Console, make_advice_case

from cases import brief, impact, run, surroundings
from cases.approvals import UNPRICED, why_not_ask
from cases.decide import NO_MEASUREMENT
from cases.http import HttpError
from cases.memory_store import stamp
from cases.models import STAKE

AGENTS, RESOLVER, RULES, MACHINES = "microsoft.app/agents", "microsoft.network/dnsresolvers/inboundendpoints", "microsoft.insights/scheduledqueryrules", "microsoft.compute/virtualmachines"
LEVEL = "AtScopeAboveAndBelow"


def rid(kind: str, name: str, group: str = "rg-ai") -> str:
    provider, _, rest = kind.partition("/")
    return f"{RG}/{group}/providers/{provider}/{rest}/{name}"


AGENT, ENDPOINT, RULE, MACHINE = rid(AGENTS, "agent-one"), rid(RESOLVER, "dns-in-one"), rid(RULES, "rule-a"), rid(MACHINES, "vm-one", "rg-apps")
MADE = {"createdAt": "2026-10-05T12:00:00Z", "createdByType": "User", "lastModifiedAt": "2026-10-25T12:00:00Z", "lastModifiedByType": "Application"}


def by_an_application(event: dict) -> dict:
    """An event of the Activity Log that carries the claim that an application made it (ownership.identity_kind)."""
    return {**event, "claims": {"http://schemas.microsoft.com/identity/claims/idtyp": "app"}}


class Anything(FakeArm):
    """A fake of everything that the generic read asks: Resource Graph (what it holds of each resource, what refers to each, the policy assignments that name them) and the Activity Log (`events`). By default
    each resource is made on 5 October by a person and last written on 25 October by an application, carries an owner tag and a tag of another kind, is managed by nothing and is referred to by nothing.
    `fail` maps the name of a read (ages, refs, policy-named, policy-seen, log) to the status that it answers with."""

    def __init__(self, *resource_ids: str):
        super().__init__()
        self.rows = {resource_id.lower(): {"sd": dict(MADE), "tags": {"owner": "somebody", "env": "prod"}, "managed": False, "made": None} for resource_id in resource_ids}
        self.refs: dict[str, list[dict]] = {}
        self.assignments: list[dict] = []
        self.above = 5
        self.fail: dict[str, int] = {}
        self.read: list[str] = []
        self.options: dict[str, dict] = {}

    def graph_many(self, subscriptions, query, **options):
        what = re.match(r"// meternaut:research-([\w-]+)", query).group(1)
        self.read.append(what)
        self.options[what] = options
        if what in self.fail:
            raise HttpError(self.fail[what], f"POST management.azure.com: {self.fail[what]} not now")
        quoted = {text.lower() for text in re.findall(r"'([^']+)'", query)}
        if what == "ages":
            return [{"id": resource_id, **row} for resource_id, row in self.rows.items() if resource_id in quoted]
        if what == "refs":
            return list(self.refs.get(min(quoted, key=len), []))  # the query names the id, and the id with a slash after it for its parts: the id is the shorter
        if what == "policy-named":
            return list(self.assignments)
        return [{"total": self.above + 3, "aboveSubscription": self.above}]

    def activity_events(self, subscription, since, until, *, resource_id=None, group=None, max_pages=3):
        if "log" in self.fail:
            raise HttpError(self.fail["log"], f"GET management.azure.com: {self.fail['log']} not now")
        return super().activity_events(subscription, since, until, resource_id=resource_id, group=group, max_pages=max_pages)


def research(azure, kind: str, ids):
    reader = impact.Reader(azure, [SUBSCRIPTION], NOW, own=[OWN])
    ctx = surroundings.Context(reader, own=[OWN])
    return surroundings.analyse(ctx, kind, ids, any_kind=True), ctx


def rows_of(digest: dict) -> dict:
    return {name: (value, source) for name, value, source in digest["rows"]}


class WhatIsReadOfAResourceOfAnyKind(unittest.TestCase):
    def test_one_resource_says_how_old_it_is_who_made_it_and_last_wrote_it_what_refers_to_it_and_what_names_it(self):
        azure = Anything(AGENT)
        azure.refs[AGENT.lower()] = [{"type": "microsoft.network/networkinterfaces", "n": 2, "part": False}, {"type": "microsoft.app/agents/skills", "n": 3, "part": True}]
        result, _ = research(azure, AGENTS, [AGENT])
        digest = result.digest([AGENT])
        self.assertEqual((digest["kind"], digest["count"], digest["states"], digest["routes"]), (AGENTS, 1, {"referenced": 1}, {"look": 1}))
        rows = rows_of(digest)
        both = "Azure Resource Graph and the Activity Log"
        self.assertEqual((rows["Age"], rows["Made by"], rows["Last written"]), (("30 days", both), ("A person.", both), ("10 days ago, by an application.", both)))
        self.assertEqual(rows["Referred to by"], ("2 resources (2 microsoft.network/networkinterfaces).", "Azure Resource Graph"))
        self.assertEqual(rows["Parts that Resource Graph lists under it"], ("3.", "Azure Resource Graph"))
        self.assertEqual(rows["Named by a policy assignment"][0], "No.")
        self.assertEqual(rows["Written by an application, last 90 days"], ("None found.", "Activity Log"))
        self.assertEqual(rows["Tags that name an owner"][0], "Yes.")
        self.assertNotIn("Managed by another resource", rows)
        self.assertEqual(digest["lines"], ["Another resource refers to it.", "No policy assignment names it, and no application wrote it in the last 90 days."])
        self.assertEqual(sorted(azure.read), ["ages", "policy-named", "policy-seen", "refs"], "four queries of Resource Graph for one resource")
        self.assertEqual(azure.log_reads, 1, "and the Activity Log of its resource group once")

    def test_a_resource_that_nothing_refers_to_and_that_an_application_wrote_is_where_defined(self):
        azure = Anything(RULE)
        azure.events = [by_an_application(written(RULE, AUTOMATION, days_ago=2))]
        digest = research(azure, RULES, [RULE])[0].digest([RULE])
        self.assertEqual((digest["states"], digest["routes"]), ({"unreferenced": 1}, {"where-defined": 1}))
        rows = rows_of(digest)
        self.assertEqual((rows["Referred to by"][0], rows["Written by an application, last 90 days"][0], rows["Last written"][0]), ("No resource that was read.", "Yes.", "2 days ago, by an application."))
        self.assertEqual(digest["lines"], ["No resource that was read refers to it.", "A policy assignment names it or an application wrote it in the last 90 days."])

    def test_a_policy_assignment_that_names_the_resource_makes_it_where_defined_and_one_that_only_looks_like_it_does_not(self):
        azure = Anything(AGENT, ENDPOINT)
        azure.assignments = [{"scope": ABOVE, "enforcement": "DoNotEnforce", "parameters": json.dumps({"one": {"value": AGENT}})},
                             {"scope": ABOVE, "enforcement": "Default", "parameters": json.dumps({"one": {"value": ENDPOINT + "-old"}})}]
        result, _ = research(azure, AGENTS, [AGENT, ENDPOINT])
        digest = result.digest([AGENT, ENDPOINT])
        self.assertEqual(digest["routes"], {"where-defined": 1, "look": 1})
        self.assertEqual(rows_of(digest)["Named by a policy assignment"][0], "1 of 2, by an assignment above the subscription. 1 of the assignments is not enforced.")
        self.assertEqual(azure.options["policy-named"], {"authorization_scope": LEVEL}, "the assignments above the subscriptions too")
        self.assertEqual(rows_of(result.digest([AGENT]))["Named by a policy assignment"][0], "Yes, by an assignment above the subscription, which is not enforced.")

    def test_a_resource_that_was_made_and_written_today_says_so_and_does_not_say_0_days(self):
        azure = Anything(RULE)
        azure.rows[RULE.lower()]["sd"] = {"createdAt": "2026-11-04T08:00:00Z", "createdByType": "Application", "lastModifiedAt": "2026-11-04T08:00:00Z", "lastModifiedByType": "Application"}
        rows = rows_of(research(azure, RULES, [RULE])[0].digest([RULE]))
        self.assertEqual((rows["Age"][0], rows["Last written"][0]), ("Less than a day", "Today, by an application."))
        other = Anything(RULE, AGENT)
        other.rows[RULE.lower()]["sd"] = azure.rows[RULE.lower()]["sd"]
        self.assertEqual(rows_of(research(other, RULES, [RULE, AGENT])[0].digest([RULE, AGENT]))["Age"][0], "youngest less than a day, oldest 30 days.")

    def test_a_tag_that_names_no_owner_a_resource_that_another_manages_and_one_that_is_older_than_the_log_are_said_and_no_text_of_the_estate_is_kept(self):
        azure = Anything(AGENT)
        azure.rows[AGENT.lower()] = {"sd": None, "tags": {"costcenter": "TEXT-OF-THE-ESTATE", "env": "prod"}, "managed": True, "made": None}
        digest = research(azure, AGENTS, [AGENT])[0].digest([AGENT])
        rows = rows_of(digest)
        self.assertEqual((rows["Tags that name an owner"][0], rows["Managed by another resource"][0], rows["Age"][0], rows["Made by"][0], rows["Last written"][0]),
                         ("No.", "Yes.", "More than 90 days.", "Not recorded.", "Not in the last 90 days."), "a log that was read to its end and shows nothing in 90 days says that it is older")
        text = json.dumps(digest)
        self.assertNotIn("TEXT-OF-THE-ESTATE", text)
        self.assertNotIn("agent-one", text.lower(), "no name of the estate is in a digest")


class WhatAGroupOfAnyKindSays(unittest.TestCase):
    def test_a_group_counts_what_it_has_and_says_how_many_resources_resource_graph_did_not_return(self):
        second, third = rid(AGENTS, "agent-two"), rid(AGENTS, "agent-gone")
        azure = Anything(AGENT, second)
        azure.refs[AGENT.lower()] = [{"type": "microsoft.web/sites", "n": 1, "part": False}]
        azure.rows[second.lower()]["sd"] = {**MADE, "createdAt": "2026-08-05T12:00:00Z", "createdByType": "Application"}
        azure.events = [written(second, AUTOMATION)]
        digest = research(azure, AGENTS, [AGENT, second, third])[0].digest([AGENT, second, third])
        self.assertEqual((digest["count"], digest["states"], digest["routes"]), (3, {"referenced": 1, "unreferenced": 1, "unknown": 1}, {"where-defined": 1, "look": 2}))
        rows = rows_of(digest)
        self.assertEqual(rows["Age"][0], "youngest 30 days, oldest 91 days.")
        self.assertEqual(rows["Made by"][0], "1 by a person, 1 by an application.")
        self.assertEqual(rows["Referred to by"][0], "1 of 2. 1 by none that was read.")
        self.assertEqual(rows["Written by an application, last 90 days"][0], "1 of 3")
        self.assertIn("1 resource that Resource Graph did not return", digest["unchecked"])
        self.assertEqual(digest["lines"], ["Of the 3: 1 is referred to by another resource, 1 is referred to by no resource that was read, 1 could not be read.",
                                           "1 of 3 is named by a policy assignment or written by an application. 2 are named by none."])

    def test_what_refers_to_the_resources_is_searched_for_the_first_ones_only_and_the_rest_is_said(self):
        cap = surroundings.MAX_REF_READS
        ids = [rid(AGENTS, f"agent-{n:02d}") for n in range(cap + 6)]
        azure = Anything(*ids)
        digest = research(azure, AGENTS, ids)[0].digest(ids)
        self.assertEqual((azure.read.count("refs"), digest["states"]), (cap, {"unreferenced": cap, "unknown": 6}))
        self.assertIn(f"what refers to 6 resources (the first {cap} were searched)", digest["unchecked"])
        self.assertEqual((digest["members"], digest["routes"]), ({}, {"look": cap + 6}), "a group of this size keeps its counts and no list")
        self.assertLess(len(json.dumps(digest)), 5000)


class WhatIsNeverSaidForWhatWasNotRead(unittest.TestCase):
    def test_a_search_that_failed_leaves_the_resource_unknown_and_never_unreferenced(self):
        azure = Anything(AGENT)
        azure.fail["refs"] = 503
        digest = research(azure, AGENTS, [AGENT])[0].digest([AGENT])
        self.assertEqual(digest["states"], {"unknown": 1})
        self.assertIn("what refers to the resources (the read failed)", digest["unchecked"])
        self.assertEqual((rows_of(digest)["Referred to by"][0], rows_of(digest)["Age"][0]), ("Not read.", "30 days"), "what was read is shown, and what was not is not none")
        self.assertEqual(digest["lines"][0], "What refers to it could not be read.")
        self.assertFalse(brief.read_around({"surroundings": digest}), "a digest in which every resource is unknown is no read of what is around them")

    def test_resource_graph_that_does_not_return_the_resource_leaves_no_row_and_no_claim_about_it(self):
        azure = Anything()
        digest = research(azure, AGENTS, [AGENT])[0].digest([AGENT])
        self.assertEqual((digest["states"], digest["rows"]), ({"unknown": 1}, []))
        self.assertEqual(digest["lines"][0], "What refers to it could not be read.")
        self.assertIn("1 resource that Resource Graph did not return", digest["unchecked"])
        self.assertEqual(azure.read.count("refs"), 0, "nothing is searched for a resource that was not returned")

    def test_a_log_that_could_not_be_read_is_said_and_the_age_that_resource_graph_holds_is_still_read(self):
        azure = Anything(AGENT)
        azure.fail["log"] = 403
        digest = research(azure, AGENTS, [AGENT])[0].digest([AGENT])
        self.assertIn("the Activity Log (not visible with this access)", digest["unchecked"])
        self.assertEqual((rows_of(digest)["Made by"][0], rows_of(digest)["Age"][0]), ("A person.", "30 days"))

    def test_a_fault_of_the_generic_read_is_a_digest_that_says_that_nothing_was_read(self):
        azure = Anything(AGENT)
        azure.graph_many = lambda *args, **options: (_ for _ in ()).throw(ValueError("broken"))
        result, ctx = research(azure, AGENTS, [AGENT])
        digest = result.digest([AGENT])
        self.assertEqual((digest["states"], digest["rows"], digest["complete"], digest["lines"]), ({"unknown": 1}, [], False, ["What refers to it could not be read."]))
        self.assertIsNone(surroundings.analyse(ctx, AGENTS, [AGENT]), "without any_kind a kind with no module is not read")
        self.assertIsNone(surroundings.analyse(ctx, "", [AGENT], any_kind=True))

    def test_the_kinds_that_are_read(self):
        self.assertEqual([surroundings.reads(kind) for kind in ("microsoft.network/privatednszones", AGENTS, "Microsoft.Compute/Disks", "", None, 5)], [True, True, True, False, False, False])
        self.assertFalse(surroundings.reads("microsoft.network/privateendpoints"), "the findings about a private endpoint are asked about on the digest of its own check and by the older detectors")

    def test_the_generic_queries_are_the_apps_own_reads_of_one_table(self):
        for query in (surroundings.AGES_Q, surroundings.REFS_Q, surroundings.POLICY_NAMED_Q):
            self.assertTrue(query.startswith("// meternaut:research-"))
            self.assertRegex(query, r"\n(?:resources|policyresources)\n")


class TheFindingsOfSeventhDecemberThatNoSavingLetThrough(unittest.TestCase):
    """The single resources among the 7 December findings that no priced saving let through: the agents resource ($316.80), the inbound endpoint of the DNS resolver ($178.84) and a scheduled query rule
    ($2.83), and a virtual machine that states a saving. The Watch reads what is around them, the flags among them first, and then asks about the flags."""

    def setUp(self):
        self.clock = Moving()
        self.h = Harness(extras=loop_for(self.clock), clock=self.clock)
        self.azure = self.h.s.arm = Anything(AGENT, ENDPOINT, RULE, MACHINE)
        self.cases = {"agent": self.case("agent", AGENT, AGENTS, 316.80), "endpoint": self.case("endpoint", ENDPOINT, RESOLVER, 178.84), "rule": self.case("rule", RULE, RULES, 2.83),
                      "machine": self.case("machine", MACHINE, MACHINES, 500.0, saving_usd_month=30.0)}
        for case in self.cases.values():
            self.h.store.case_put(case)

    @staticmethod
    def case(name: str, resource_id: str, kind: str, cost: float, **changes):
        base = dict(case_id=f"seven-{name}", resource_id=resource_id, resource_name=name, resource_type=kind, resource_group=resource_id.split("/")[4], recommendation="investigate", confidence=0.45,
                    saving_usd_month=None, cost_usd_30d=cost, objections=(NO_MEASUREMENT, "No measurements show whether it is used."), facts={"basis": "other"}, plan_id=None,
                    updated_at=stamp(NOW), first_seen_at=stamp(NOW))
        base.update(changes)
        return make_advice_case(**base)

    def watch(self, checks: int = 2) -> list[str]:
        said: list[str] = []
        with mock.patch.object(run, "SURROUNDINGS_CHECKS", checks):
            run._check_surroundings(self.h.s, said.append)
            run._ask_flags(self.h.s, said.append)
        return said

    def digest_of(self, name: str):
        return self.h.store.case_get(self.cases[name].case_id).facts.get("surroundings")

    def read(self) -> list[str]:
        return [name for name in self.cases if self.digest_of(name) is not None]

    def stakes(self) -> list[float]:
        return sorted(plan.preconditions.get(STAKE) for plan in self.h.store.plans_open())

    def test_nothing_is_asked_before_what_is_around_them_was_read(self):
        for name in ("agent", "endpoint", "rule"):
            self.assertEqual(why_not_ask(self.cases[name]), UNPRICED)
            self.assertTrue(brief.would_flag(self.cases[name]) and not brief.is_flag(self.cases[name]))
        self.assertFalse(brief.would_flag(self.cases["machine"]), "a finding with a priced saving is no flag")

    def test_the_watch_reads_the_flags_first_the_dearest_first_and_asks_about_them_with_what_each_costs(self):
        said = self.watch(checks=2)
        self.assertEqual(self.read(), ["agent", "endpoint"], "two reads in this Watch: the dearest flags, before the finding that states a saving")
        self.assertEqual(self.stakes(), [178.84, 316.80])
        self.assertTrue(all(plan.saving_usd_month is None and plan.family == "advise" for plan in self.h.store.plans_open()))
        self.assertEqual(len([line for line in said if line.startswith("what is around the 1 resource of an open case was read (1 unreferenced; 0 named")]), 2, said)
        self.assertEqual(said[-1], "2 findings that ask for a look at a cost, with no request open: 2 requests made")
        self.assertFalse(any(name in line.lower() for line in said for name in ("agent-one", "rule-a", "dns-in-one")), "no name of the estate is in a note")

    def test_the_next_watch_reads_the_rest_asks_about_the_third_flag_and_keeps_what_was_read_for_a_week(self):
        self.watch(checks=2)
        before = Counter(self.azure.read)
        self.watch(checks=2)
        self.assertEqual(self.read(), ["agent", "endpoint", "rule", "machine"])
        self.assertEqual(Counter(self.azure.read) - before, Counter({"ages": 2, "refs": 2, "policy-named": 2, "policy-seen": 1}), "the rule and the machine, and the policy coverage once for the step")
        self.assertEqual(self.stakes(), [2.83, 178.84, 316.80], "the machine states a saving: the investigation asks about it, and this step does not")
        again = len(self.azure.read)
        self.watch(checks=2)
        self.assertEqual(len(self.azure.read), again, "nothing is read again within the week")

    def test_the_page_of_a_flag_says_what_it_costs_and_what_was_read_in_the_words_of_code(self):
        self.watch(checks=2)
        (agent,) = [plan for plan in self.h.store.plans_open() if plan.preconditions.get(STAKE) == 316.80]
        text = Console(store=self.h.store).get(f"/ok/{agent.plan_id}").main.text()
        self.assertIn("It costs $317 a month, about $3,802 a year. No saving has been worked out.", text)
        self.assertIn("Surroundings", text)
        self.assertIn("No resource that was read refers to it.", text)
        self.assertIn("Made by A person.", text)
        self.assertNotRegex(text, r"Could save|Saves ")

    def test_a_digest_in_which_nothing_could_be_read_is_read_again_after_a_day_and_a_good_one_after_a_week(self):
        self.azure.fail["ages"] = 503
        self.watch(checks=4)
        self.assertEqual([self.digest_of(name)["states"] for name in ("agent", "endpoint", "rule")], [{"unknown": 1}] * 3)
        self.assertEqual(self.h.store.plans_open(), [], "nothing was read around them, so they are no flags")
        self.azure.fail.clear()
        read = len(self.azure.read)
        self.watch(checks=4)
        self.assertEqual(len(self.azure.read), read, "the same day is too soon to read a digest that read nothing again")
        self.clock.advance(hours=25)
        self.watch(checks=4)
        self.assertEqual([self.digest_of(name)["states"] for name in ("agent", "endpoint", "rule")], [{"unreferenced": 1}] * 3)
        self.assertEqual(self.stakes(), [178.84, 316.80], "two requests in a Watch")
        self.clock.advance(days=3)
        read = len(self.azure.read)
        self.watch(checks=4)
        self.assertEqual(len(self.azure.read), read, "three days is not a week")
        self.clock.advance(days=5)
        self.watch(checks=4)
        self.assertGreater(len(self.azure.read), read, "eight days is")

    def test_no_case_is_started_after_the_seconds_of_the_step_are_used_up(self):
        original = self.azure.graph_many

        def slow(subscriptions, query, **options):
            self.h.ticker.jump(run.SURROUNDINGS_SECONDS)
            return original(subscriptions, query, **options)

        self.azure.graph_many = slow
        run._check_surroundings(self.h.s, [].append)
        self.assertEqual(self.read(), ["agent"], "the first case took the seconds: no other is started")

    def test_the_check_of_a_private_endpoint_is_no_digest_of_what_is_around_it_and_its_findings_are_asked_about_as_before(self):
        case = replace(self.cases["rule"], facts={"basis": "other", "impact": {"verdict": "check"}})
        self.assertFalse(brief.is_flag(case))
        self.assertEqual(why_not_ask(case), UNPRICED)


if __name__ == "__main__":
    unittest.main()

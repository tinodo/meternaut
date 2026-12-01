"""A finding that asks for a look at many resources is one case and one question to a person (cases/investigate.py), and its brief says so (cases/brief.py): the headline, the rows,
the page, the letters and the card. Every name, id and number in it is INVENTED.

The first classes run the real investigation with a fake Foundry and a fake toolbox (the harness of test_investigate) and read what it keeps. The others work on the case that it keeps.
"""
import dataclasses
import json
import re
import unittest
from unittest import mock

import support  # noqa: F401  (it puts the app on the path)
from support import SUBSCRIPTION
from test_cost_series import FIRST, LAST, FakeCosts, read as read_costs
from test_investigate import OID, SAFE, FakeFoundry, FakeToolbox, Harness, Moving, answer, entry, finding, key_of, loop_for, meter_line, metrics, resource, unasked, verdicts
from test_letters import BASE, CONTACTS, MOST_WORDS, PERSON, word_count
from test_web_support import NOW as WEB_NOW, SUB, TINO, Console, make_advice_case, page_of, walk_blocks

from cases import approvals, brief, cards, investigate, learning, letters, proposals
from cases.approvals import UNMEASURED, UNPRICED, why_not_ask
from cases.decide import NO_MEASUREMENT
from cases.memory_store import stamp
from cases.models import ADVISE, GROUP_FACT, CaseRecord, NoteRecord, Principal, StoreError

TYPE = "microsoft.network/privateendpoints"
HOSTILE_NAME = "<script>alert(1)</script>\n[click](https://evil.example/x) \u202eevil " + "n" * 200
HEADLINE = "Look at 60 private endpoints in 14 groups, starting with pe-60"


def absent() -> dict:
    """What the real toolbox records for a measurement that has no data in the window: a total that is not there."""
    return {"metrics": {"Traffic": {"total": None, "days": 30, "days_with_data": 0, "totals": [None]}}}


def measured() -> dict:
    """What the real toolbox records for a measurement that has a value on every day of the window."""
    return metrics(Traffic=40)


def endpoints(count: int, cost=float, **changes) -> list:
    """`count` resources of one type in 14 resource groups, the higher number the dearer: 60 of them cost 1,830 US dollars together."""
    return [resource(n, resource_type=TYPE, name=f"pe-{n:02d}", resource_group=f"rg-{n % 14:02d}", cost_usd_30d=cost(n), **changes) for n in range(1, count + 1)]


def disks(numbers) -> tuple[list, dict]:
    """Resources that a deletion may be asked for (a kind that others do not share) with a measured zero each: the resources and the evidence of the tools for them."""
    found = [resource(n, resource_type="microsoft.compute/disks", name=f"disk-{n:02d}", resource_group=f"rg-{n % 14:02d}", cost_usd_30d=100.0) for n in numbers]
    return found, {r.handle: metrics(Traffic=0) for r in found}


def priced(handles) -> dict:
    """A change that removes the bill line of each of these resources, which is what makes a finding worth a request: `watch` gives each resource a meter that costs what the resource costs, so
    that code prices the change from the bill. A finding with `change=None` has no saving, and a person is not asked about it."""
    return {"action": "remove", "effects": [{"handle": handle, "meters": [f"m{handle[1:]}"], "remains": {"form": "none"}} for handle in handles], "how": "Remove them."}


def raw_of(count: int, unmeasured: bool = False, **changes) -> dict:
    """One finding of the Investigator that asks for a look at `count` resources, each with a cited measurement that the tools confirm (`measured`; `unmeasured` cites none), and states the change that
    code prices (`priced`): a request needs both."""
    values = dict(handles=[f"r{n}" for n in range(1, count + 1)], basis="other", proposal="investigate", confidence=0.4, summary="These resources are used a little.")
    values.update(changes)
    values.setdefault("evidence", [] if unmeasured else [entry(handle, "Traffic", 40) for handle in values["handles"]])
    values.setdefault("change", priced(values["handles"]))
    return finding(**values)


def quiet_raw(handles, **changes) -> dict:
    """A finding that asks to delete resources of which the tools measured nothing used any: each has a cited measured zero."""
    return finding(handles=list(handles), basis="no-usage", proposal="delete", confidence=0.9, evidence=[entry(handle, "Traffic", 0) for handle in handles], **changes)


def watch(raw, resources, *, clock=None, extras=None, skeptic=None, evidence=None, contexts=None, meters=None) -> Harness:
    """One Watch over a fake estate. The clock and the loop (the store) are the ones to pass again for a second Watch."""
    clock = clock or Moving()
    if meters is None:
        meters = {f"m{r.handle[1:]}": meter_line(r.handle, r.cost_usd_30d) for r in resources if r.cost_usd_30d}
    toolbox = FakeToolbox(resources, evidence if evidence is not None else {r.handle: measured() for r in resources}, meters=meters)
    h = Harness(FakeFoundry(answer(*(raw if isinstance(raw, list) else [raw])), skeptic), toolbox, clock=clock, extras=extras if extras is not None else loop_for(clock))
    if contexts is not None:
        h.contexts = contexts
    h.go()
    return h


def only_case(h: Harness):
    (case,) = h.store.cases_recent()
    return case


def mark(extras, resource_, *, expires_at="2099-01-01T00:00:00Z") -> None:
    """A person's do-not-touch mark on one resource."""
    extras.store.note_put(NoteRecord(note_id=f"n-{resource_.handle}", oid=OID, kind="do_not_touch", text="keep", scope_resource_id=resource_.resource_id, expires_at=expires_at))


def ids_of(resources) -> set:
    """The short ids that the case of a group keeps for its resources."""
    return {key_of(item)[1:] for item in resources}


class WhenAFindingToInvestigateCoversManyResources(unittest.TestCase):
    def test_sixty_resources_are_one_case_and_one_request_when_code_priced_a_saving_for_them(self):
        h = watch(raw_of(60), endpoints(60))
        case = only_case(h)
        (plan,) = h.store.plans_open()
        self.assertEqual((h.result.cases, h.result.needs_human, h.result.proposed), (1, 1, 0))
        self.assertEqual((case.case_id, case.resource_name, case.status, case.recommendation, case.saving_usd_month, case.cost_usd_30d),
                         (key_of(endpoints(60)[-1]), "pe-60", "needs_human", "investigate", 1830.0, 1830.0), "the case of the dearest, with what all of them cost, and the saving of all of them")
        self.assertEqual((plan.family, plan.case_id, case.plan_id, plan.saving_usd_month), (ADVISE, case.case_id, plan.plan_id, 1830.0))
        self.assertIsNone(why_not_ask(case))
        self.assertEqual(plan.title, HEADLINE)

    def test_the_same_finding_is_a_request_however_little_it_costs_when_a_saving_was_priced_and_none_whatever_it_costs_when_not(self):
        for cost in (0.5, 4.99, 20.0, 500.0):
            for label, change, asked in (("priced", {}, True), ("not priced", {"change": None}, False)):
                with self.subTest(cost=cost, label=label):
                    h = watch(raw_of(10, confidence=0.8, **change), endpoints(10, cost=lambda n: cost))
                    case = only_case(h)
                    self.assertEqual(case.cost_usd_30d, round(10 * cost, 2))
                    self.assertEqual((why_not_ask(case) is None, h.store.plans_open() != [], case.plan_id is not None), (asked, asked, asked))
                    self.assertEqual(learning.OpenQuestions(h.store, h.clock()).is_open(case), not asked, "a case with no request is an open question that the Investigator gets again")

    def test_the_case_keeps_what_the_group_is_as_typed_facts(self):
        case = only_case(watch(raw_of(60), endpoints(60)))
        together = case.facts[GROUP_FACT]
        self.assertEqual({key: together[key] for key in ("count", "costUsd30d", "type", "groups")}, {"count": 60, "costUsd30d": 1830.0, "type": TYPE, "groups": 14})
        self.assertEqual(together["names"], [f"pe-{n}" for n in range(59, 47, -1)], "the twelve dearest of the others, the dearest first")
        self.assertEqual(case.facts["costUsd30d"], 1830.0, "the facts of the case say what the case costs")
        self.assertEqual((case.facts["basis"], case.facts["proposal"], case.facts["finding"]), ("other", "investigate", 1))
        json.dumps(case.facts)

    def test_the_case_keeps_the_short_ids_of_the_resources_that_it_stands_for_and_how_many_the_cap_and_the_marks_left_out(self):
        case = only_case(watch(raw_of(60), endpoints(60)))
        together = case.facts[GROUP_FACT]
        self.assertEqual(together["members"], sorted(ids_of(endpoints(60))))
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{12}", member) for member in together["members"]))
        self.assertIn(case.case_id[1:], together["members"], "the resource that the case belongs to is one of them")
        self.assertEqual((together["capped"], together["silenced"]), (0, 0))
        json.dumps(case.facts)

    def test_the_case_keeps_the_resource_ids_of_the_group_in_lower_case_to_read_the_daily_cost_of_the_group(self):
        resources = endpoints(60)
        together = only_case(watch(raw_of(60), resources)).facts[GROUP_FACT]
        self.assertEqual(together["resourceIds"], sorted(item.resource_id.lower() for item in resources))
        self.assertEqual(len(together["resourceIds"]), together["count"])
        self.assertNotEqual(together["resourceIds"], sorted(item.resource_id for item in resources), "the ids that Resource Graph gives have capitals")

    def test_a_group_of_more_than_the_limit_keeps_that_many_ids_and_no_more(self):
        items = [investigate.Item(f"r{n}", investigate._lead(resource(n), {}, 1.0, None), {}) for n in range(1, 206)]
        together = investigate._together(items)
        self.assertEqual((together["count"], len(together["resourceIds"]), investigate.MAX_GROUP_IDS), (205, 200, 200))

    def test_the_daily_cost_of_the_group_is_the_sum_of_the_resources_that_its_case_kept_the_ids_of(self):
        resources = endpoints(60)
        h = watch(raw_of(60), resources)
        case = only_case(h)
        costs = FakeCosts({item.resource_id.lower(): {LAST: n / 10, FIRST: 1.0} for n, item in enumerate(resources, 1)})
        self.assertEqual(read_costs(h.store, costs), [])
        got = h.store.case_get(case.case_id)
        self.assertEqual((got.cost_series[0], got.cost_series[29], got.cost_series_end), (60.0, 183.0, "2026-11-03"))
        self.assertEqual(costs.asked(), [(SUBSCRIPTION, 50), (SUBSCRIPTION, 10)])

    def test_the_history_has_one_line_for_the_case_with_the_size_of_the_group_and_no_other_line_has_that_field(self):
        raw = [raw_of(8, handles=[f"r{n}" for n in range(1, 9)]), raw_of(3, handles=[f"r{n}" for n in range(9, 12)], proposal="delete")]
        h = watch(raw, endpoints(11))
        results = h.of("case.result")
        self.assertEqual([(r["resourceName"], r.get("groupSize"), r["costUsd30d"]) for r in results],
                         [("pe-08", 8, 36.0), ("pe-11", None, 11.0), ("pe-10", None, 10.0), ("pe-09", None, 9.0)])
        self.assertEqual(len({r["caseId"] for r in results}), 4)
        self.assertEqual((h.result.cases, len(h.store.cases_recent())), (4, 4))
        first, second = h.of("investigation.finding")
        self.assertEqual((first["handles"], second["handles"]), (8, 3))

    def test_five_resources_are_five_cases_and_six_are_one(self):
        self.assertEqual(investigate.GROUP_MIN, 5)
        five = watch(raw_of(5), endpoints(5, cost=lambda n: 100.0))
        self.assertEqual((five.result.cases, len(five.store.cases_recent()), len(five.store.plans_open())), (5, 5, 5))
        self.assertTrue(all(GROUP_FACT not in c.facts for c in five.store.cases_recent()))
        self.assertTrue(all(r.get("groupSize") is None for r in five.of("case.result")))
        six = watch(raw_of(6), endpoints(6, cost=lambda n: 100.0))
        self.assertEqual((six.result.cases, len(six.store.cases_recent()), len(six.store.plans_open())), (1, 1, 1))
        self.assertEqual(only_case(six).facts[GROUP_FACT]["count"], 6)

    def test_a_delete_and_a_change_are_never_one_case(self):
        for proposal in ("delete", "change"):
            with self.subTest(proposal=proposal):
                resources, evidence = disks(range(1, 9))
                raw = quiet_raw([f"r{n}" for n in range(1, 9)]) if proposal == "delete" else raw_of(8, proposal=proposal)
                h = watch(raw, resources if proposal == "delete" else endpoints(8), evidence=evidence if proposal == "delete" else None)
                cases = h.store.cases_recent()
                self.assertEqual((h.result.cases, len(cases)), (8, 8))
                self.assertTrue(all(GROUP_FACT not in c.facts for c in cases))
                self.assertTrue(all(r.get("groupSize") is None for r in h.of("case.result")))

    def test_a_delete_that_no_measured_zero_backs_is_a_look_and_is_one_case_like_any_other_look(self):
        h = watch(raw_of(8, proposal="delete"), endpoints(8, cost=lambda n: 100.0))
        case = only_case(h)
        self.assertEqual((h.result.cases, case.recommendation, case.facts[GROUP_FACT]["count"], case.facts["asked"]), (1, "investigate", 8, "delete"))

    def test_a_finding_with_the_basis_of_a_measurement_is_one_case_too_when_it_asks_for_a_look(self):
        evidence = {f"r{n}": metrics(Traffic=0) for n in range(1, 9)}
        raw = raw_of(8, basis="low-usage", evidence=[entry(f"r{n}", "Traffic", 0) for n in range(1, 9)])
        h = watch(raw, endpoints(8), evidence=evidence)
        case = only_case(h)
        self.assertEqual((case.facts[GROUP_FACT]["count"], case.status, case.objections, h.result.unmeasured), (8, "needs_human", (), 0))

    def test_the_resources_that_a_guard_holds_are_not_part_of_the_group_and_five_that_are_left_are_five_cases(self):
        guarded = [resource(n, resource_type=TYPE, name=f"pe-{n:02d}", resource_group="rg-00", cost_usd_30d=float(n), **({"tags": {"keep": "yes"}} if n > 7 else {})) for n in range(1, 11)]
        h = watch(raw_of(10), guarded)
        case = only_case(h)
        self.assertEqual((case.facts[GROUP_FACT]["count"], case.facts[GROUP_FACT]["names"], case.cost_usd_30d), (7, [f"pe-0{n}" for n in range(6, 0, -1)], 28.0))
        (line,) = h.of("investigation.finding")
        self.assertEqual((line["handles"], line["guarded"], h.result.guarded), (7, 3, 3))
        five_left = watch(raw_of(8), [resource(n, resource_type=TYPE, name=f"pe-{n:02d}", cost_usd_30d=float(n), **({"tags": {"keep": "yes"}} if n > 5 else {})) for n in range(1, 9)])
        self.assertEqual((five_left.result.cases, len(five_left.store.cases_recent())), (5, 5))

    def test_the_dearest_resource_is_the_one_that_the_case_belongs_to_and_the_first_one_when_the_cost_is_the_same(self):
        equal = watch(raw_of(8), endpoints(8, cost=lambda n: 10.0))
        self.assertEqual(only_case(equal).resource_name, "pe-01", "the first handle of the finding")
        reversed_ = watch(raw_of(8, handles=[f"r{n}" for n in range(8, 0, -1)]), endpoints(8, cost=lambda n: 10.0))
        self.assertEqual(only_case(reversed_).resource_name, "pe-08")
        one_dearer = watch(raw_of(8), endpoints(8, cost=lambda n: 99.0 if n == 3 else 10.0))
        case = only_case(one_dearer)
        self.assertEqual((case.resource_name, case.case_id, case.cost_usd_30d), ("pe-03", key_of(resource(3)), 169.0))
        self.assertEqual(case.facts[GROUP_FACT]["names"][:2], ["pe-01", "pe-02"], "the others in the order of their cost, the first handle first")

    def test_the_cost_is_the_sum_of_the_known_costs_and_none_when_no_cost_line_was_read(self):
        no_costs = dataclasses.replace(SAFE, costs=None, currency=None)
        some = watch(raw_of(8), endpoints(8, cost=lambda n: 5.0 if n <= 2 else None), contexts={SUB: no_costs} | {support.SUBSCRIPTION: no_costs})
        case = only_case(some)
        self.assertEqual((case.cost_usd_30d, case.facts[GROUP_FACT]["costUsd30d"], case.resource_name), (10.0, 10.0, "pe-01"))
        none = watch(raw_of(8), endpoints(8, cost=lambda n: None), contexts={support.SUBSCRIPTION: no_costs})
        case = only_case(none)
        self.assertEqual((case.cost_usd_30d, case.facts[GROUP_FACT]["costUsd30d"], case.facts["costUsd30d"], none.store.plans_open()), (None, None, None, []))

    def test_the_status_comes_from_decide_with_the_verdict_of_the_finding_as_for_any_resource(self):
        for label, raw, skeptic, objections in (("it agrees", raw_of(8, unmeasured=True, confidence=0.99), None, (NO_MEASUREMENT,)),
                                                ("it disagrees", raw_of(8, unmeasured=True), verdicts(("disagree", ("It may be needed.",), "No.")), (NO_MEASUREMENT, "It may be needed.")),
                                                ("it is unsure", raw_of(8, unmeasured=True), verdicts(("unsure", (), "The window is short.")), (NO_MEASUREMENT, "The window is short."))):
            with self.subTest(label):
                h = watch(raw, endpoints(8), skeptic=skeptic)
                case = only_case(h)
                self.assertEqual((case.status, case.recommendation, case.objections, case.saving_usd_month), ("needs_human", "investigate", objections, 36.0), "the saving is what code priced for the eight")
                self.assertEqual((h.result.cases, h.result.proposed), (1, 0))
        no_verdict = watch(raw_of(8), endpoints(8), skeptic=json.dumps({"verdicts": []}))
        self.assertEqual(only_case(no_verdict).steps[-1]["ok"], False, "the finding got no verdict, and the case says so as every case does")

    def test_the_resources_that_nothing_measured_are_counted_one_by_one_and_the_case_is_backed_as_its_own_resource_is(self):
        resources = endpoints(60)
        evidence = {r.handle: (metrics(Traffic=0) if r.handle == "r60" else absent()) for r in resources}
        h = watch(raw_of(60, evidence=[entry("r60", "Traffic", 0)]), resources, evidence=evidence)
        case = only_case(h)
        self.assertEqual((h.result.unmeasured, case.objections), (59, ()))
        (line,) = h.of("investigation.finding")
        self.assertEqual((line["handles"], line["unmeasured"]), (60, 59))
        every = watch(raw_of(60, unmeasured=True), endpoints(60))
        self.assertEqual((every.result.unmeasured, only_case(every).objections), (60, (NO_MEASUREMENT,)))
        self.assertIn("60 resources of the findings have no measurement that backs the finding, so a person has to judge them", every.notes)

    def test_the_cap_of_cases_counts_the_resources_and_not_the_cases(self):
        raw = [raw_of(40), raw_of(30, handles=[f"r{n}" for n in range(41, 71)])]
        h = watch(raw, endpoints(70))
        first, second = h.of("investigation.finding")
        self.assertEqual((first["handles"], first["capped"], second["handles"], second["capped"]), (40, 0, 20, 10))
        by_name = {r["resourceName"]: r for r in h.of("case.result")}
        self.assertEqual((sorted(by_name), by_name["pe-40"]["groupSize"], by_name["pe-70"]["groupSize"], h.result.cases), (["pe-40", "pe-70"], 40, 20, 2),
                         "the two groups take the sixty places, and the second one has the twenty that are left")
        self.assertIn("10 resources of the findings are not listed as cases: a run opens at most 60", h.notes)
        cases = {c.resource_name: c for c in h.store.cases_recent()}
        self.assertEqual((cases["pe-40"].facts[GROUP_FACT]["capped"], cases["pe-70"].facts[GROUP_FACT]["capped"]), (0, 10), "the second group says how many of its finding the cap left out")
        resources_41_70, evidence_41_70 = disks(range(41, 71))
        raw = [raw_of(40), quiet_raw([f"r{n}" for n in range(41, 71)])]
        h = watch(raw, endpoints(40) + resources_41_70, evidence={**{f"r{n}": absent() for n in range(1, 41)}, **evidence_41_70})
        first, second = h.of("investigation.finding")
        self.assertEqual((first["handles"], first["capped"], second["handles"], second["capped"], h.result.cases), (40, 0, 20, 10, 21), "the group takes forty of the sixty places")
        sixty = watch(raw_of(60), endpoints(70))
        self.assertEqual(only_case(sixty).facts[GROUP_FACT]["count"], 60)

    def test_the_skeptic_is_shown_every_resource_of_the_group_as_before(self):
        h = watch(raw_of(60), endpoints(60))
        (seen,) = json.loads(h.foundry.inputs()[1])["findings"]
        self.assertEqual((seen["resources"], seen["evidenceShown"], seen["costUsd30d"]), (60, 60, 1830.0))

    def test_a_group_that_states_a_change_for_each_of_its_resources_is_priced_as_the_sum_of_them_and_not_as_the_first_of_them(self):
        resources = endpoints(7, cost=lambda n: 100.0)
        meters = {f"m{n}": meter_line(f"r{n}", 50.0) for n in range(1, 8)}
        change = {"action": "remove", "effects": [{"handle": f"r{n}", "meters": [f"m{n}"], "remains": {"form": "none"}} for n in range(1, 8)], "how": "Remove them."}
        h = watch(raw_of(7, change=change), resources, meters=meters)
        case = only_case(h)
        price = case.facts["change"]["price"]
        self.assertEqual((case.facts[GROUP_FACT]["count"], price["resources"], price["members"], price["lowUsd"], case.saving_usd_month), (7, 7, 7, 350.0, 350.0))
        b = brief.build_brief(case, None, now=WEB_NOW)
        self.assertEqual((b.saving.monthly, b.saving.level, b.group.count), (350.0, "Expected", 7))
        self.assertIn("7 resources", b.saving.basis)
        self.assertEqual(b.headline, "Look at 7 private endpoints in 7 groups, starting with pe-01")
        self.assertEqual(h.of("investigation.finding")[0]["savingUsdMonth"], 350.0)

    def test_a_group_whose_resources_are_only_partly_named_is_priced_for_those_and_says_how_many(self):
        resources = endpoints(7, cost=lambda n: 100.0)
        meters = {f"m{n}": meter_line(f"r{n}", 50.0) for n in range(1, 4)}
        change = {"action": "remove", "effects": [{"handle": f"r{n}", "meters": [f"m{n}"], "remains": {"form": "none"}} for n in range(1, 4)]}
        case = only_case(watch(raw_of(7, change=change), resources, meters=meters))
        self.assertEqual((case.facts["change"]["price"]["resources"], case.facts["change"]["price"]["members"], case.saving_usd_month), (3, 7, 150.0))
        self.assertIn("3 of the 7 resources", brief.build_brief(case, None, now=WEB_NOW).saving.basis)


class WhenTheRuleOfTheSavingMeetsAGroup(unittest.TestCase):
    """A request is made for a finding of the investigation only when code priced a saving for it, and a group is judged by the saving of the group, as its page shows it."""

    def watch_priced_for(self, named: int = 7):
        """Seven resources, and a finding that states a change for the first `named` of them, each of which has a bill line of 50 dollars."""
        meters = {f"m{n}": meter_line(f"r{n}", 50.0) for n in range(1, named + 1)}
        return watch(raw_of(7, change=priced([f"r{n}" for n in range(1, named + 1)])), endpoints(7, cost=lambda n: 100.0), meters=meters)

    def test_a_group_with_a_priced_total_is_asked_about_as_one_request_that_states_the_total_even_when_only_some_of_its_resources_are_priced(self):
        for named, total in ((7, 350.0), (3, 150.0)):
            with self.subTest(priced=named):
                h = self.watch_priced_for(named)
                case = only_case(h)
                (plan,) = h.store.plans_open()
                self.assertEqual((case.facts[GROUP_FACT]["count"], case.saving_usd_month, plan.saving_usd_month, case.plan_id, plan.case_id), (7, total, total, plan.plan_id, case.case_id))
                self.assertIsNone(why_not_ask(case))
                self.assertFalse([note for note in h.notes if "no saving was priced" in note])

    def test_a_group_that_nothing_priced_is_no_request_however_much_it_costs_and_the_end_note_counts_it(self):
        h = watch(raw_of(60, change=None), endpoints(60))
        case = only_case(h)
        self.assertEqual((case.cost_usd_30d, case.saving_usd_month, case.status, case.facts[GROUP_FACT]["count"]), (1830.0, None, "needs_human", 60))
        self.assertEqual((why_not_ask(case), h.store.plans_open(), case.plan_id), (UNPRICED, [], None))
        self.assertTrue(learning.OpenQuestions(h.store, h.clock()).is_open(case), "the Investigator is given it again by recall_open_questions")
        self.assertEqual(unasked(h), ["no request was made for 1 case because no saving was priced from the bill"])


    def test_a_group_that_nothing_measured_is_no_request_however_much_it_saves_and_the_end_note_counts_it(self):
        h = watch(raw_of(60, unmeasured=True), endpoints(60))
        case = only_case(h)
        self.assertEqual((case.saving_usd_month, case.facts[GROUP_FACT]["count"], case.objections), (1830.0, 60, (NO_MEASUREMENT,)))
        self.assertEqual((why_not_ask(case), h.store.plans_open(), case.plan_id), (UNMEASURED, [], None))
        self.assertTrue(learning.OpenQuestions(h.store, h.clock()).is_open(case), "the Investigator is given it again by recall_open_questions")
        self.assertEqual(unasked(h), ["no request was made for 1 case because nothing was measured of its use"])

    def test_a_group_is_judged_by_the_fields_of_its_case_which_are_those_of_the_resource_that_it_belongs_to(self):
        resources = endpoints(60)
        evidence = {r.handle: (metrics(Traffic=0) if r.handle == "r60" else absent()) for r in resources}
        h = watch(raw_of(60, evidence=[entry("r60", "Traffic", 0)]), resources, evidence=evidence)
        case = only_case(h)
        self.assertEqual((h.result.unmeasured, case.objections, why_not_ask(case), len(h.store.plans_open())), (59, (), None, 1))


class WhenTheSameFindingComesAgain(unittest.TestCase):
    """The case belongs to one resource, so a Watch that finds the group again has to find that case and not make another case and another request."""

    def principal(self):
        return Principal(OID, "Tino", ("owner", "approver", "ops"))

    def answer(self, extras, plan, decision):
        nonce = extras.store.nonce_new(OID, plan.plan_id)
        return extras.approvals.decide(self.principal(), plan.plan_id, decision, plan.code, nonce)

    def test_a_group_that_was_judged_lately_with_the_same_evidence_adds_nothing_while_its_request_is_open(self):
        clock = Moving()
        first = watch(raw_of(60, confidence=0.8), endpoints(60), clock=clock)
        extras = first.extras
        before = {c.case_id: c for c in extras.store.cases_recent()}
        plans = extras.store.plans_open()
        self.assertEqual((len(before), len(plans)), (1, 1))
        clock.advance(days=1)
        second = watch(raw_of(60, confidence=0.8), endpoints(60), clock=clock, extras=extras)
        (line,) = second.of("investigation.finding")
        self.assertEqual((second.result.cases, second.result.kept, line["judgedLately"], line["kept"], line["handles"]), (0, 0, 60, False, 0))
        self.assertEqual(line["reason"], "no resource of it is left: 60 judged lately")
        self.assertEqual(len(second.foundry.runs), 1, "no finding is left, so the Skeptic is not asked")
        self.assertEqual({c.case_id: c for c in extras.store.cases_recent()}, before, "the case is not touched")
        self.assertEqual(extras.store.plans_open(), plans, "and no second request is made")

    def test_a_group_whose_first_ai_was_not_sure_is_taken_up_again_at_once_and_is_still_one_case_with_one_request(self):
        clock = Moving()
        first = watch(raw_of(60), endpoints(60), clock=clock)
        extras = first.extras
        (plan,) = extras.store.plans_open()
        clock.advance(days=1)
        second = watch(raw_of(60), endpoints(60), clock=clock, extras=extras)
        case = only_case(second)
        self.assertEqual((second.result.cases, case.runs_seen, case.plan_id, extras.store.plans_open()), (1, 2, plan.plan_id, [plan]))

    def test_the_costs_that_moved_do_not_make_another_resource_the_one_that_the_case_belongs_to(self):
        clock = Moving()
        first = watch(raw_of(60), endpoints(60), clock=clock)
        extras = first.extras
        (case,) = extras.store.cases_recent()
        (plan,) = extras.store.plans_open()
        clock.advance(days=1)
        second = watch(raw_of(60), endpoints(60, cost=lambda n: 1000.0 - n), clock=clock, extras=extras)
        again = only_case(second)
        self.assertEqual((again.case_id, again.resource_name, again.runs_seen, again.plan_id, extras.store.plans_open()), (case.case_id, "pe-60", 2, plan.plan_id, [plan]))
        self.assertEqual((again.cost_usd_30d, again.facts[GROUP_FACT]["names"][0]), (58170.0, "pe-01"), "the figures are the new ones")
        fresh = watch(raw_of(60), endpoints(60, cost=lambda n: 1000.0 - n))
        self.assertEqual(only_case(fresh).resource_name, "pe-01", "without an earlier case the dearest is the one")

    def test_a_group_that_a_person_answered_is_left_alone_for_the_days_of_the_recheck_and_is_not_asked_again_for_thirty(self):
        clock = Moving()
        first = watch(raw_of(60, confidence=0.8), endpoints(60), clock=clock)
        extras = first.extras
        (plan,) = extras.store.plans_open()
        self.assertTrue(self.answer(extras, plan, "decline").ok)
        (case,) = extras.store.cases_recent()
        self.assertEqual((case.status, extras.store.plan_get(plan.plan_id).state), ("declined", "declined"), "the answer is the answer of the case of the group, as for one resource")
        clock.advance(days=2)
        second = watch(raw_of(60, confidence=0.8), endpoints(60), clock=clock, extras=extras)
        self.assertEqual(second.result.cases, 0)
        clock.advance(days=6)
        third = watch(raw_of(60, confidence=0.8), endpoints(60), clock=clock, extras=extras)
        self.assertEqual((third.result.cases, only_case(third).runs_seen), (1, 2), "after the days of the recheck the group is judged again")
        self.assertEqual(extras.store.plans_open(), [], "a finding that a person answered is not put to them again for thirty days")

    def test_a_request_that_nobody_answered_stays_the_one_request_for_the_case_when_the_case_is_judged_again(self):
        clock = Moving()
        first = watch(raw_of(60, confidence=0.8), endpoints(60), clock=clock)
        extras = first.extras
        (plan,) = extras.store.plans_open()
        clock.advance(hours=73)
        self.assertEqual(watch(raw_of(60, confidence=0.8), endpoints(60), clock=clock, extras=extras).result.cases, 0)
        self.assertEqual(extras.store.plans_open(), [plan], "no clock closed it")
        clock.advance(days=8)
        third = watch(raw_of(60, confidence=0.8), endpoints(60), clock=clock, extras=extras)
        case = only_case(third)
        (again,) = extras.store.plans_open()
        self.assertEqual((third.result.cases, again.case_id, again.plan_id == plan.plan_id), (1, case.case_id, True), "the request that waits is the request: it is not made again")

    def test_a_finding_that_names_the_group_without_the_resource_that_its_case_belongs_to_is_covered_by_the_case_all_the_same(self):
        clock = Moving()
        first = watch(raw_of(60, confidence=0.8), endpoints(60), clock=clock)
        extras = first.extras
        (case,) = extras.store.cases_recent()
        (plan,) = extras.store.plans_open()
        clock.advance(days=1)
        second = watch(raw_of(59, confidence=0.8), endpoints(60), clock=clock, extras=extras)
        (line,) = second.of("investigation.finding")
        self.assertEqual((second.result.cases, line["judgedLately"], line["handles"]), (0, 59, 0), "the first resource of the group is not in the finding, and the group stands for it")
        self.assertEqual((extras.store.cases_recent(), extras.store.plans_open()), ([case], [plan]), "no second case and no second request, as when the first resource is there")

    def test_a_group_that_a_person_declined_is_not_put_to_them_again_by_a_finding_that_names_it_without_its_first_resource(self):
        clock = Moving()
        first = watch(raw_of(60, confidence=0.8), endpoints(60), clock=clock)
        extras = first.extras
        (plan,) = extras.store.plans_open()
        self.assertTrue(self.answer(extras, plan, "decline").ok)
        clock.advance(days=1)
        second = watch(raw_of(59, confidence=0.8), endpoints(60), clock=clock, extras=extras)
        self.assertEqual((second.result.cases, len(extras.store.cases_recent()), extras.store.plans_open()), (0, 1, []))

    def test_a_group_that_a_finding_names_in_part_without_its_first_resource_is_asked_about_only_for_the_rest(self):
        clock = Moving()
        first = watch(raw_of(60, confidence=0.8), endpoints(60, cost=lambda n: 500.0 if n > 60 else float(n)), clock=clock)
        extras = first.extras
        (old,) = extras.store.cases_recent()
        clock.advance(days=1)
        resources = endpoints(70, cost=lambda n: 500.0 if n > 60 else float(n))
        second = watch(raw_of(20, handles=[f"r{n}" for n in range(51, 60)] + [f"r{n}" for n in range(61, 71)] + ["r1"], confidence=0.8), resources, clock=clock, extras=extras)
        new = next(case for case in extras.store.cases_recent() if case.case_id != old.case_id)
        self.assertEqual((second.result.cases, new.facts[GROUP_FACT]["count"], set(new.facts[GROUP_FACT]["members"])), (1, 10, ids_of(resources[60:70])), "the ten that the group does not stand for")

    def test_a_case_that_a_run_saved_a_few_minutes_after_its_start_is_taken_up_again_by_the_run_that_starts_a_week_later(self):
        for label, minutes, again in (("two minutes before the slack of an hour ends", 58, 0), ("exactly when the slack ends", 60, 1), ("a run of the timer, eight minutes before the week", 52 + 60, 1)):
            with self.subTest(label):
                clock = Moving()
                first = watch(raw_of(60, confidence=0.8), endpoints(60), clock=clock)
                extras = first.extras
                clock.advance(days=6, hours=22, minutes=minutes)
                third = watch(raw_of(60, confidence=0.8), endpoints(60), clock=clock, extras=extras)
                self.assertEqual(third.result.cases, again)

    def test_a_group_whose_first_resource_is_named_is_judged_again_when_a_measurement_changed(self):
        clock = Moving()
        resources = endpoints(8, cost=lambda n: 100.0)
        zero = lambda: raw_of(8, basis="low-usage", confidence=0.8, evidence=[entry(f"r{n}", "Traffic", 0) for n in range(1, 9)])
        first = watch(zero(), resources, clock=clock, evidence={f"r{n}": metrics(Traffic=0) for n in range(1, 9)})
        extras = first.extras
        clock.advance(days=1)
        same = watch(zero(), resources, clock=clock, extras=extras, evidence={f"r{n}": metrics(Traffic=0) for n in range(1, 9)})
        self.assertEqual(same.result.cases, 0, "the same measurement: nothing is asked again")
        moved = watch(raw_of(8, basis="low-usage", confidence=0.8, evidence=[entry(f"r{n}", "Traffic", 5) for n in range(1, 9)]), resources, clock=clock, extras=extras,
                      evidence={f"r{n}": metrics(Traffic=5) for n in range(1, 9)})
        self.assertEqual((moved.result.cases, only_case(moved).facts[GROUP_FACT]["count"]), (1, 8), "a measurement that changed: the group is judged again as a whole")

    def test_members_whose_requests_were_closed_go_back_into_their_group_when_the_group_is_judged_again(self):
        clock = Moving()
        resources = endpoints(8, cost=lambda n: 100.0 + n)
        first = watch(raw_of(8, basis="low-usage", confidence=0.8, evidence=[entry(f"r{n}", "Traffic", 0) for n in range(1, 9)]), resources, clock=clock,
                      evidence={f"r{n}": metrics(Traffic=0) for n in range(1, 9)})
        extras = first.extras
        for member in resources[:-1]:
            extras.store.case_put(CaseRecord(case_id=key_of(member), resource_id=member.resource_id, resource_name=member.name, resource_type=member.resource_type,
                                             resource_group=member.resource_group, subscription_id=member.subscription_id, detector="investigation", run_id="r0", status="expired",
                                             recommendation="investigate", confidence=0.4, summary="Closed for the request of the group.", updated_at=stamp(clock()),
                                             first_seen_at=stamp(clock())))
        clock.advance(days=1)
        moved = watch(raw_of(8, basis="low-usage", confidence=0.8, evidence=[entry(f"r{n}", "Traffic", 5) for n in range(1, 9)]), resources, clock=clock, extras=extras,
                      evidence={f"r{n}": metrics(Traffic=5) for n in range(1, 9)})
        (group,) = [case for case in extras.store.cases_recent() if GROUP_FACT in case.facts]
        self.assertEqual((moved.result.cases, group.facts[GROUP_FACT]["count"], group.runs_seen), (1, 8, 2), "all eight are the group again, and not the first one alone")

    def test_a_group_that_is_not_judged_lately_does_not_take_back_the_members_whose_requests_were_closed_lately(self):
        clock = Moving()
        resources = endpoints(8, cost=lambda n: 100.0 + n)
        first = watch(raw_of(8, basis="low-usage", confidence=0.8, evidence=[entry(f"r{n}", "Traffic", 0) for n in range(1, 9)]), resources, clock=clock,
                      evidence={f"r{n}": metrics(Traffic=0) for n in range(1, 9)})
        extras = first.extras
        clock.advance(days=20)
        for member in resources[:-1]:
            extras.store.case_put(CaseRecord(case_id=key_of(member), resource_id=member.resource_id, resource_name=member.name, resource_type=member.resource_type,
                                             resource_group=member.resource_group, subscription_id=member.subscription_id, detector="investigation", run_id="r0", status="expired",
                                             recommendation="investigate", confidence=0.4, summary="Closed lately.", updated_at=stamp(clock()), first_seen_at=stamp(clock())))
        again = watch(raw_of(8, basis="low-usage", confidence=0.8, evidence=[entry(f"r{n}", "Traffic", 0) for n in range(1, 9)]), resources, clock=clock, extras=extras,
                      evidence={f"r{n}": metrics(Traffic=0) for n in range(1, 9)})
        (line,) = again.of("investigation.finding")
        self.assertEqual((line["judgedLately"], line["handles"]), (7, 1), "the seven were closed lately and stay as they are, and the first one, whose group is old, is judged again")

    def test_members_whose_requests_were_closed_go_back_into_a_group_that_the_first_ai_was_not_sure_about_whatever_the_evidence(self):
        clock = Moving()
        resources = endpoints(8, cost=lambda n: 100.0 + n)
        unsure = lambda: raw_of(8, basis="low-usage", confidence=0.4, evidence=[entry(f"r{n}", "Traffic", 0) for n in range(1, 9)])
        first = watch(unsure(), resources, clock=clock, evidence={f"r{n}": metrics(Traffic=0) for n in range(1, 9)})
        extras = first.extras
        for member in resources[:-1]:
            extras.store.case_put(CaseRecord(case_id=key_of(member), resource_id=member.resource_id, resource_name=member.name, resource_type=member.resource_type,
                                             resource_group=member.resource_group, subscription_id=member.subscription_id, detector="investigation", run_id="r0", status="expired",
                                             recommendation="investigate", confidence=0.4, summary="Closed lately.", updated_at=stamp(clock()), first_seen_at=stamp(clock())))
        clock.advance(days=1)
        again = watch(unsure(), resources, clock=clock, extras=extras, evidence={f"r{n}": metrics(Traffic=0) for n in range(1, 9)})
        (line,) = again.of("investigation.finding")
        self.assertEqual((line["judgedLately"], line["handles"]), (0, 8), "a group that is an open question is still a group that stands for its members: the eight are looked at as one, and not the lead alone")

    def test_the_resources_that_older_runs_made_a_case_of_one_by_one_stay_as_they_were(self):
        clock = Moving()
        first = watch(raw_of(5, confidence=0.8), endpoints(5, cost=lambda n: 100.0), clock=clock)
        extras = first.extras
        before = {c.case_id: c for c in extras.store.cases_recent()}
        self.assertEqual(len(before), 5)
        clock.advance(days=1)
        second = watch(raw_of(8, confidence=0.8), endpoints(8, cost=lambda n: 100.0), clock=clock, extras=extras)
        self.assertEqual((second.result.cases, len(extras.store.cases_recent())), (3, 8), "the five that were judged lately are not taken up again, and three are new")


class WhenAnotherFindingNamesTheFirstResourceOfAGroup(unittest.TestCase):
    """The case of a group belongs to its first resource. A later finding that names that resource is covered by the case only when most of its resources are ones that the case stands for;
    otherwise the resources that it does not stand for are asked about, as a group of their own or as cases of their own."""

    def first_watch(self):
        clock = Moving()
        first = watch(raw_of(60, confidence=0.8), endpoints(60), clock=clock)
        (case,) = first.store.cases_recent()
        (plan,) = first.store.plans_open()
        clock.advance(days=1)
        return clock, first.extras, case, plan

    @staticmethod
    def later(clock, extras, numbers, resources):
        return watch(raw_of(len(numbers), handles=[f"r{n}" for n in numbers], confidence=0.8), resources, clock=clock, extras=extras)

    def test_six_new_resources_that_a_later_finding_names_with_the_first_one_are_not_dropped_and_are_a_group_of_their_own(self):
        clock, extras, old_case, old_plan = self.first_watch()
        resources = endpoints(66, cost=lambda n: 500.0 if n > 60 else float(n))
        second = self.later(clock, extras, [60, 61, 62, 63, 64, 65, 66], resources)
        (line,) = second.of("investigation.finding")
        self.assertEqual((second.result.cases, line["judgedLately"], line["handles"], line["kept"]), (1, 1, 6, True), "only the first resource of the old group is judged lately")
        cases = {c.case_id: c for c in extras.store.cases_recent()}
        self.assertEqual(len(cases), 2)
        new = cases[key_of(resources[60])]
        self.assertEqual((new.resource_name, new.status, new.cost_usd_30d, new.facts[GROUP_FACT]["count"]), ("pe-61", "needs_human", 3000.0, 6), "the first of the new ones, which cost the same")
        self.assertEqual(set(new.facts[GROUP_FACT]["members"]), ids_of(resources[60:66]))
        self.assertEqual(cases[old_case.case_id], old_case, "the case of the old group is not touched")
        plans = extras.store.plans_open()
        self.assertEqual(sorted(plan.case_id for plan in plans), sorted([old_case.case_id, new.case_id]), "a request is made for the new group, next to the old one")
        self.assertIn(old_plan, plans)

    def test_the_dearest_of_the_new_resources_is_the_first_of_the_new_group_even_when_the_old_first_one_is_dearer(self):
        clock, extras, old_case, _ = self.first_watch()
        resources = endpoints(66, cost=lambda n: 5.0 * n if n > 60 else 1000.0 if n == 60 else float(n))
        second = self.later(clock, extras, [60, 61, 62, 63, 64, 65, 66], resources)
        new = next(c for c in extras.store.cases_recent() if c.case_id != old_case.case_id)
        self.assertEqual((new.resource_name, new.facts[GROUP_FACT]["count"], second.result.cases), ("pe-66", 6, 1))

    def test_a_finding_that_is_a_part_of_the_group_adds_nothing_and_neither_does_one_that_is_mostly_the_group(self):
        clock, extras, old_case, old_plan = self.first_watch()
        resources = endpoints(66, cost=lambda n: 500.0 if n > 60 else float(n))
        for label, numbers in (("a part of it", range(31, 61)), ("all of it", range(1, 61)), ("all of it and five that are new", range(1, 66))):
            with self.subTest(label):
                second = self.later(clock, extras, list(numbers), resources)
                self.assertEqual((second.result.cases, extras.store.cases_recent(), extras.store.plans_open()), (0, [old_case], [old_plan]))

    def test_a_group_stands_for_a_finding_when_it_stands_for_eighty_percent_of_it_and_not_for_less(self):
        self.assertEqual(investigate.COVER_PERCENT, 80)
        resources = endpoints(70, cost=lambda n: 500.0 if n > 60 else float(n))
        for stored, covered in ((40, True), (39, False)):
            with self.subTest(stored=stored):
                clock, extras, old_case, _ = self.first_watch()
                second = self.later(clock, extras, list(range(61 - stored, 61)) + list(range(61, 71)), resources)
                self.assertEqual(second.result.cases, 0 if covered else 1, f"{stored} of {stored + 10}")
                if not covered:
                    new = next(c for c in extras.store.cases_recent() if c.case_id != old_case.case_id)
                    self.assertEqual(set(new.facts[GROUP_FACT]["members"]), ids_of(resources[60:70]), "the ten that the group does not stand for")

    def test_a_finding_that_the_group_stands_for_in_part_is_asked_about_only_for_the_rest(self):
        clock, extras, old_case, _ = self.first_watch()
        resources = endpoints(90)
        second = self.later(clock, extras, list(range(31, 91)), resources)
        (line,) = second.of("investigation.finding")
        new = next(c for c in extras.store.cases_recent() if c.case_id != old_case.case_id)
        self.assertEqual((new.resource_name, new.facts[GROUP_FACT]["count"], new.cost_usd_30d), ("pe-90", 30, float(sum(range(61, 91)))))
        self.assertTrue(set(new.facts[GROUP_FACT]["members"]).isdisjoint(ids_of(resources[:60])), "nothing of the old group is asked about again")
        self.assertEqual((line["judgedLately"], line["handles"]), (30, 30), "the first resource of the old group and the twenty-nine that it stands for")

    def test_a_finding_with_few_resources_that_the_group_stands_for_in_part_is_cases_for_the_rest(self):
        clock, extras, old_case, _ = self.first_watch()
        resources = endpoints(64, cost=lambda n: 500.0 if n > 60 else float(n))
        second = self.later(clock, extras, [60, 61, 62, 63, 64], resources)
        self.assertEqual((second.result.cases, len(extras.store.cases_recent()), len(extras.store.plans_open())), (4, 5, 5), "the four new ones are cases of their own, as for any finding of four")

    def test_an_old_group_case_that_keeps_no_ids_stands_for_its_first_resource_only(self):
        case = make_advice_case(case_id="kabcdef012345", facts={GROUP_FACT: {"count": 9, "names": []}})
        self.assertEqual(investigate._members_of(case), {"abcdef012345"})
        for bad in ("text", [5, None, "not an id", "ABCDEF012345", "abcdef01234"], {"a": 1}):
            with self.subTest(members=bad):
                found = make_advice_case(case_id="kabcdef012345", facts={GROUP_FACT: {"count": 9, "members": bad}})
                self.assertEqual(investigate._members_of(found), {"abcdef012345"})
        self.assertEqual(investigate._members_of(make_advice_case(case_id="kabcdef012345", facts=None)), {"abcdef012345"})
        self.assertFalse(investigate._alike(set(), {"a"}))
        self.assertTrue(investigate._alike({"a", "b", "c", "d", "e"}, {"a", "b", "c", "d"}))
        self.assertFalse(investigate._alike({"a", "b", "c", "d", "e"}, {"a", "b", "c"}))


class WhenAPersonMarkedAResourceDoNotTouch(unittest.TestCase):
    """A do-not-touch mark holds for every resource of a group, as it does for a resource of its own: the resource is not asked about, and the group is not silenced by it."""

    def setUp(self):
        self.clock = Moving()
        self.extras = loop_for(self.clock)

    def watch(self, raw, resources, **options):
        return watch(raw, resources, clock=self.clock, extras=self.extras, **options)

    def test_a_member_that_a_person_marked_is_left_out_of_the_group_and_the_case_says_how_many(self):
        resources = endpoints(10, cost=lambda n: 100.0)
        mark(self.extras, resources[6])
        mark(self.extras, resources[7])
        h = self.watch(raw_of(10), resources)
        case = only_case(h)
        together = case.facts[GROUP_FACT]
        self.assertEqual((together["count"], together["silenced"], together["capped"], case.cost_usd_30d), (8, 2, 0, 800.0))
        self.assertEqual(set(together["members"]), ids_of(resources) - ids_of(resources[6:8]))
        self.assertNotIn("pe-07", together["names"])
        self.assertNotIn("pe-08", together["names"])
        self.assertIn("finding 1: its 8 resources are one case and one question to a person, which belong to the dearest of them; 2 more that a person marked do-not-touch are left out", h.notes)
        self.assertEqual([r.get("groupSize") for r in h.of("case.result")], [8])
        self.assertEqual(len(self.extras.store.plans_open()), 1)

    def test_a_mark_on_the_first_resource_does_not_silence_the_group_and_another_resource_is_the_first(self):
        resources = endpoints(10, cost=lambda n: 10.0 * n)
        mark(self.extras, resources[9])
        h = self.watch(raw_of(10), resources)
        case = only_case(h)
        self.assertEqual((case.resource_name, case.facts[GROUP_FACT]["count"], case.facts[GROUP_FACT]["silenced"], case.cost_usd_30d), ("pe-09", 9, 1, 450.0))
        (plan,) = self.extras.store.plans_open()
        self.assertEqual((plan.case_id, plan.resource_id.lower(), case.plan_id), (case.case_id, resources[8].resource_id.lower(), plan.plan_id), "a request is made, for the resource that is not marked")
        self.assertIn("1 more that a person marked do-not-touch is left out", " ".join(h.notes))

    def test_marks_on_all_but_a_few_leave_cases_as_for_any_finding_of_a_few(self):
        resources = endpoints(8, cost=lambda n: 100.0)
        for number in (5, 6, 7):
            mark(self.extras, resources[number])
        h = self.watch(raw_of(8), resources)
        cases = h.store.cases_recent()
        self.assertEqual((h.result.cases, len(cases), len(self.extras.store.plans_open())), (8, 8, 5), "eight cases, as ever; the three that are marked get no request")
        self.assertTrue(all(GROUP_FACT not in case.facts for case in cases))
        marked = {key_of(resources[n]) for n in (5, 6, 7)}
        self.assertEqual({case.case_id for case in cases if case.plan_id is None}, marked)

    def test_six_that_nobody_marked_are_a_group_of_six_and_the_marks_are_counted(self):
        resources = endpoints(8, cost=lambda n: 100.0)
        mark(self.extras, resources[0])
        mark(self.extras, resources[1])
        case = only_case(self.watch(raw_of(8), resources))
        self.assertEqual((case.facts[GROUP_FACT]["count"], case.facts[GROUP_FACT]["silenced"]), (6, 2))

    def test_a_mark_that_ran_out_is_no_mark(self):
        resources = endpoints(10, cost=lambda n: 100.0)
        mark(self.extras, resources[3], expires_at="2020-01-01T00:00:00Z")
        together = only_case(self.watch(raw_of(10), resources)).facts[GROUP_FACT]
        self.assertEqual((together["count"], together["silenced"]), (10, 0))

    def test_a_mark_on_the_first_resource_of_a_group_that_was_judged_lately_changes_nothing_until_the_recheck_and_then_another_resource_is_the_first(self):
        resources = endpoints(10, cost=lambda n: 10.0 * n)
        self.watch(raw_of(10, confidence=0.8), resources)
        (old,) = self.extras.store.cases_recent()
        mark(self.extras, resources[9])
        self.clock.advance(days=1)
        self.assertEqual(self.watch(raw_of(10, confidence=0.8), resources).result.cases, 0, "the group was judged lately and a request waits: nothing is asked again")
        self.clock.advance(hours=73)
        self.assertEqual(self.watch(raw_of(10, confidence=0.8), resources).result.cases, 0, "the case is left alone for the days of the recheck, as any case is")
        self.clock.advance(days=8)
        third = self.watch(raw_of(10, confidence=0.8), resources)
        self.assertEqual(third.result.cases, 1)
        new = next(case for case in self.extras.store.cases_recent() if case.case_id != old.case_id)
        self.assertEqual((new.resource_name, new.facts[GROUP_FACT]["count"], new.facts[GROUP_FACT]["silenced"]), ("pe-09", 9, 1))
        self.assertEqual(len(self.extras.approvals.supersede()), 1, "the Watch takes the old group's request back: the fresher request of the same finding stands for it")
        (plan,) = self.extras.store.plans_open()
        self.assertEqual(plan.case_id, new.case_id, "the request of the old group was taken back: one request for the finding waits")
        self.assertEqual(self.extras.store.case_get(old.case_id).status, "expired")

    def test_marks_that_cannot_be_read_stop_the_investigation_before_the_agents_run_and_nothing_is_spent_or_opened(self):
        with mock.patch.object(self.extras.store, "do_not_touch", side_effect=StoreError("down")):
            h = self.watch(raw_of(10), endpoints(10, cost=lambda n: 100.0))
        result = h.result
        self.assertEqual((result.ran, result.off, result.held, result.cases, result.tokens), (False, False, False, 0, 0), "it did not run, and it was meant to")
        self.assertEqual(result.note, "the marks of people, who asked that a resource is left alone, could not be read")
        self.assertEqual((h.foundry.runs, h.foundry.specs, h.store.cases_recent(), h.store.plans_open()), ([], [], [], []), "no agent was made or asked, and no case or request was opened")
        again = self.watch(raw_of(10), endpoints(10, cost=lambda n: 100.0))
        self.assertEqual((again.result.ran, only_case(again).facts[GROUP_FACT]["count"]), (True, 10), "the next run, with the marks readable, is the investigation as it always was")

    def test_a_finding_that_asks_for_a_delete_is_not_changed_by_the_marks(self):
        resources, evidence = disks(range(1, 9))
        mark(self.extras, resources[7])
        h = self.watch(quiet_raw([f"r{n}" for n in range(1, 9)]), resources, evidence=evidence)
        cases = h.store.cases_recent()
        self.assertEqual((h.result.cases, len(cases)), (8, 8))
        self.assertTrue(all(GROUP_FACT not in case.facts for case in cases))


class WhenTheCapCutAGroup(unittest.TestCase):
    """Two findings of forty and thirty resources: the limit of a run is sixty cases, so the second group has twenty of its thirty, and says so."""

    def setUp(self):
        self.h = watch([raw_of(40), raw_of(30, handles=[f"r{n}" for n in range(41, 71)])], endpoints(70))
        self.cases = {case.resource_name: case for case in self.h.store.cases_recent()}
        self.case = self.cases["pe-70"]
        self.plan = next(plan for plan in self.h.store.plans_open() if plan.case_id == self.case.case_id)
        self.b = brief.build_brief(self.case, self.plan, now=WEB_NOW, may_answer=True)

    def test_the_first_group_is_whole_and_says_nothing_of_the_cap(self):
        whole = brief.build_brief(self.cases["pe-40"], None, now=WEB_NOW)
        self.assertEqual(whole.facts[0].value, "40 private endpoints in 14 resource groups")
        self.assertEqual(brief.group_of(self.cases["pe-40"]).capped, 0)

    def test_the_second_group_says_in_its_first_row_how_many_more_the_limit_of_one_run_left_out(self):
        self.assertEqual(self.case.facts[GROUP_FACT]["capped"], 10)
        self.assertEqual((self.b.facts[0].label, self.b.facts[0].value), ("Covers", "20 private endpoints in 14 resource groups, and 10 more that the limit of one run left out"))
        self.assertEqual(self.b.group.capped, 10)
        self.assertEqual(self.b.headline, "Look at 20 private endpoints in 14 groups, starting with pe-70", "the headline says how many the case stands for")

    def test_the_page_and_the_card_have_the_row_and_the_letter_has_it_and_keeps_to_its_words(self):
        _, text = page_of(self.case, self.plan)
        self.assertIn("20 private endpoints in 14 resource groups, and 10 more that the limit of one run left out", text)
        self.assertIn("Examples", text)
        card = json.dumps(cards.decision_card(self.b, cards.CardContext(page_url=f"https://meternaut.example/ok/{self.plan.plan_id}")))
        self.assertIn("and 10 more that the limit of one run left out", card)
        letter = letters.approval_letter(self.plan, self.case, PERSON, BASE, WEB_NOW, CONTACTS)
        self.assertIn("Left out: 10 more private endpoints, because of the limit of one run", letter.text)
        self.assertNotIn("Covers", letter.text, "the title says how many, and the row of what the limit of a run left out is all that a letter adds")
        self.assertNotIn("Together they cost", letter.text)
        self.assertNotIn("Examples", letter.text, "the words of a letter went to the row that says what the case leaves out")
        self.assertLessEqual(word_count(letter), MOST_WORDS["approval"])
        weekly = letters.digest_letter(PERSON, BASE, WEB_NOW, [(self.plan, self.case)], CONTACTS)
        self.assertLessEqual(word_count(weekly), MOST_WORDS["digest"])

    def test_a_number_that_is_not_one_is_not_shown(self):
        good = {"count": 20, "type": TYPE, "groups": 14, "names": ["a"], "costUsd30d": 1.0}
        for bad in (0, -1, True, "5", 1.5, 10 ** 9, None, [1]):
            with self.subTest(capped=bad):
                self.assertEqual(brief.group_of(group_case({**good, "capped": bad})).capped, 0)
                self.assertNotIn("left out", brief.facts_of(group_case({**good, "capped": bad}))[0].value)
        self.assertEqual(brief.facts_of(group_case({**good, "capped": 7}))[0].value, "20 private endpoints in 14 resource groups, and 7 more that the limit of one run left out")


class TheBriefOfAGroup(unittest.TestCase):
    def setUp(self):
        self.h = watch(raw_of(60), endpoints(60))
        self.case = only_case(self.h)
        (self.plan,) = self.h.store.plans_open()
        self.b = brief.build_brief(self.case, self.plan, now=WEB_NOW, may_answer=True)

    def test_the_headline_says_how_many_of_what_in_how_many_groups_and_names_the_first(self):
        self.assertEqual(self.b.headline, HEADLINE)
        self.assertEqual((self.plan.title, brief.plan_headline(self.plan)), (HEADLINE, HEADLINE))
        self.assertEqual(brief.build_brief(self.case, None, now=WEB_NOW).headline, HEADLINE, "the case without a request says the same")
        self.assertEqual((self.b.group.count, self.b.group.groups, self.b.kind), (60, 14, "advice"))

    def test_the_rows_say_what_it_covers_what_it_costs_together_the_bill_lines_it_would_shrink_and_give_examples_and_the_cost_row_of_one_resource_is_not_there(self):
        self.assertEqual([(f.label, f.value, f.source) for f in self.b.facts[:4]],
                         [("Covers", "60 private endpoints in 14 resource groups", "Azure Resource Graph"),
                          ("Together they cost", "$1,830 in the last 30 days", "Azure cost lines"),
                          ("Charges it would shrink", "60 charges, $1,830 a month", "Azure cost lines"),
                          ("Examples", "pe-60, pe-59, pe-58, pe-57, pe-56, pe-55 and 54 more", "Azure Resource Graph")])
        self.assertNotIn("Cost, last 30 days", [f.label for f in self.b.facts])
        self.assertLessEqual(len(self.b.facts), brief.MAX_FACTS)

    def test_the_answers_are_those_of_a_request_about_one_resource_and_the_figure_is_the_sum_of_the_resources_that_code_priced(self):
        one = watch(raw_of(1), endpoints(1, cost=lambda n: 100.0))
        single = brief.build_brief(only_case(one), one.store.plans_open()[0], now=WEB_NOW, may_answer=True)
        self.assertEqual((self.b.answers, self.b.change, self.b.who_acts, self.b.undo, self.b.risk.level), (single.answers, single.change, single.who_acts, single.undo, single.risk.level))
        text = single.risk.text
        self.assertTrue(text.startswith("The ") and "Other resources can depend" not in self.b.risk.text, "what could go wrong says what was measured: no sentence that the kind of resource alone would make")
        self.assertEqual(self.b.risk.text, "For the first of them, t" + text[1:].replace("does not show what depends on it", "does not show what depends on them", 1),
                         "the measurement that a case keeps is that of the first resource, and the risk says so")
        self.assertEqual((self.b.saving.monthly, self.b.saving.level, self.b.saving.waiting_per_day), (1830.0, "Expected", 61.0))
        self.assertIn("60 resources", self.b.saving.basis)
        self.assertEqual(self.b.options, ())
        self.assertEqual(single.group, None)

    def test_the_resource_that_the_case_belongs_to_is_whose_it_is_and_what_the_portal_shows(self):
        self.assertEqual((self.b.where.name, self.b.where.kind, self.b.where.group), ("pe-60", "Private endpoint", "rg-04"))
        self.assertEqual(self.b.case_id, key_of(resource(60)))

    def test_every_kind_of_resource_with_words_has_its_plural_and_a_group_is_said_in_them(self):
        for rtype, (_, noun) in brief.TYPE_WORDS.items():
            with self.subTest(type=rtype):
                plural = brief._plural(noun)
                self.assertNotEqual(plural, noun)
                self.assertTrue(plural.startswith(noun[:-1]), (noun, plural))
                self.assertEqual(brief.group_headline(brief.Group(7, 12.5, rtype, 3, ("b", "c")), "a", "Look at"), f"Look at 7 {plural} in 3 groups, starting with a")
        for noun, plural in (("private endpoint", "private endpoints"), ("public IP address", "public IP addresses"), ("Redis cache", "Redis caches"), ("app", "apps"),
                             ("resource", "resources"), ("gateway", "gateways"), ("policy", "policies"), ("box", "boxes")):
            self.assertEqual(brief._plural(noun), plural)

    def test_one_group_one_kind_that_is_not_known_and_a_name_that_is_missing_are_said_in_plain_words(self):
        for digest, headline, covers in (({"count": 6, "type": "other", "groups": 1, "names": [], "costUsd30d": 12.0}, "Look at 6 resources in 1 group, starting with pe-60", "6 resources in 1 resource group"),
                                         ({"count": 6, "type": TYPE, "names": [], "costUsd30d": 12.0}, "Look at 6 private endpoints, starting with pe-60", "6 private endpoints"),
                                         ({"count": 1200, "type": TYPE, "groups": 40, "names": ["a"], "costUsd30d": 12.0}, "Look at 1,200 private endpoints in 40 groups, starting with pe-60",
                                          "1,200 private endpoints in 40 resource groups")):
            with self.subTest(digest=digest):
                case = group_case(digest)
                self.assertEqual(brief.build_brief(case, None, now=WEB_NOW).headline, headline)
                self.assertEqual(brief.facts_of(case)[0].value, covers)
        nameless = group_case({"count": 6, "type": TYPE, "groups": 2}, resource_name="")
        self.assertEqual(brief.build_brief(nameless, None, now=WEB_NOW).headline, "Look at 6 private endpoints in 2 groups")
        self.assertEqual([f.label for f in brief.facts_of(nameless)][:2], ["Covers", "Together they cost"], "no name, no row of examples")

    def test_the_examples_are_the_first_resource_and_the_next_five_and_what_is_left_is_counted(self):
        names = [f"n{n}" for n in range(12)]
        many = brief.facts_of(group_case({"count": 60, "type": TYPE, "groups": 2, "names": names, "costUsd30d": 1.0}))[2]
        self.assertEqual(many.value, "pe-60, n0, n1, n2, n3, n4 and 54 more")
        six = brief.facts_of(group_case({"count": 6, "type": TYPE, "groups": 2, "names": names[:5], "costUsd30d": 1.0}))[2]
        self.assertEqual(six.value, "pe-60, n0, n1, n2, n3, n4", "all of them: nothing is left to count")
        short = brief.facts_of(group_case({"count": 9, "type": TYPE, "groups": 2, "names": names[:2], "costUsd30d": 1.0}))[2]
        self.assertEqual(short.value, "pe-60, n0, n1 and 6 more")

    def test_a_digest_that_is_not_as_it_should_be_shows_less_and_never_something_else(self):
        plain_headline = "Look at the private endpoint pe-60 in group rg-60"
        good = {"count": 60, "type": TYPE, "groups": 14, "names": ["a"], "costUsd30d": 1.0}
        for label, found in (("text", "text"), ("a list", [1]), ("an empty digest", {}), ("no count", {k: v for k, v in good.items() if k != "count"}), ("a count of one", {**good, "count": 1}),
                             ("a count that is a flag", {**good, "count": True}), ("a count that is text", {**good, "count": "60"}), ("a count that is not a number", {**good, "count": float("nan")}),
                             ("a count that is not believed", {**good, "count": 10 ** 9})):
            with self.subTest(label):
                case = group_case(found)
                self.assertIsNone(brief.group_of(case))
                self.assertEqual(brief.build_brief(case, None, now=WEB_NOW).headline, plain_headline)
                self.assertEqual(brief.facts_of(case)[0].label, "Cost, last 30 days")
        self.assertIsNone(brief.group_of(None))
        self.assertIsNone(brief.group_of(make_advice_case(facts=None)))
        for bad_cost in (-5.0, float("nan"), float("inf"), "12", True, None):
            with self.subTest(cost=bad_cost):
                found = group_case({**good, "costUsd30d": bad_cost}, cost_usd_30d=None)
                self.assertIsNone(brief.group_of(found).cost)
                self.assertEqual([f.label for f in brief.facts_of(found)][:2], ["Covers", "Examples"], "no cost row without a cost")
        fallback = group_case({**good, "costUsd30d": "12"}, cost_usd_30d=7.5)
        self.assertEqual(brief.facts_of(fallback)[1].value, "$7.50 in the last 30 days", "the cost of the case when the digest holds none")
        for bad_groups in (0, -1, True, "14", 61, 2.5):
            with self.subTest(groups=bad_groups):
                self.assertEqual(brief.group_of(group_case({**good, "groups": bad_groups})).groups, 0)
        for bad_type in (5, "", None, ["x"]):
            with self.subTest(type=bad_type):
                self.assertEqual(brief.group_of(group_case({**good, "type": bad_type})).kind, "other")
        found = brief.group_of(group_case({**good, "names": [5, None, "", "b", HOSTILE_NAME] + [f"x{n}" for n in range(30)]}))
        self.assertEqual(found.names[0], "b")
        self.assertLessEqual(len(found.names), brief.MAX_GROUP_NAMES)
        self.assertTrue(all(len(name) <= brief.MAX_EXAMPLE and "\n" not in name for name in found.names))
        self.assertEqual(brief.group_of(group_case({**good, "names": "text"})).names, ())

    def test_it_is_a_pure_function_of_the_records(self):
        case = self.case
        before = case.to_json()
        brief.build_brief(case, self.plan, now=WEB_NOW)
        self.assertEqual(case.to_json(), before)


def group_case(digest, **changes):
    """The case of a group as the store keeps it, with the digest that a test gives it."""
    values = dict(resource_type=TYPE, resource_name="pe-60", resource_group="rg-60", recommendation="investigate", saving_usd_month=None, cost_usd_30d=1830.0,
                  facts={"basis": "other", "proposal": "investigate", "metrics": {}, GROUP_FACT: digest})
    values.update(changes)
    return make_advice_case(**values)


class WhatAPersonSees(unittest.TestCase):
    def setUp(self):
        self.h = watch(raw_of(60), endpoints(60))
        self.case = only_case(self.h)
        (self.plan,) = self.h.store.plans_open()
        self.reply, self.text = page_of(self.case, self.plan)

    def test_the_page_has_the_title_the_figure_of_the_saving_the_rows_and_the_one_form(self):
        self.assertEqual(self.reply.status, 200)
        self.assertEqual(self.reply.headings(1), ["Look at 60 private endpoints in 14 resource groups"])
        self.assertEqual(self.reply.main.find("p", class_="say save").text(), "Meternaut worked out that this could save about $21,960 a year ($1,830 a month).")
        self.assertIn("Covers 60 private endpoints in 14 resource groups Azure Resource Graph Together they cost $1,830 in the last 30 days Azure cost lines "
                      "Charges it would shrink 60 charges, $1,830 a month Azure cost lines "
                      "Examples pe-60, pe-59, pe-58, pe-57, pe-56, pe-55 and 54 more Azure Resource Graph", self.text)
        self.assertTrue(self.reply.form(has_button="Worth acting on: show me what to do").has_button("Not worth it: close this request"))
        self.assertEqual(self.reply.problems, [])

    def test_the_line_under_the_title_and_the_owner_say_it_of_the_many_and_not_of_one(self):
        self.assertEqual(self.reply.main.find("p", class_="meta").text(), "They were found today.", "no kind or place of its own comes before it")
        self.assertIn("Nobody is named as the owner in the tags of the first resource.", self.text)
        self.assertEqual(brief.owner_of(dataclasses.replace(self.case, owner={}), None, brief.group_of(self.case)).text, "Meternaut has not looked up who owns these 60 resources yet.")
        self.assertNotIn("who owns this resource", self.text)
        single = watch(raw_of(1), endpoints(1, cost=lambda n: 100.0))
        case = only_case(single)
        self.assertEqual(brief.owner_of(dataclasses.replace(case, owner={})).text, "Meternaut has not looked up who owns this resource yet.")
        self.assertIn("Nobody is named as the owner in its tags.", page_of(case, single.store.plans_open()[0])[1])

    def test_nothing_else_on_the_page_changes_the_sections_are_those_of_any_request_about_one_resource(self):
        one = watch(raw_of(1), endpoints(1, cost=lambda n: 100.0))
        single, _ = page_of(only_case(one), one.store.plans_open()[0])
        self.assertEqual(self.reply.headings(2), single.headings(2))
        self.assertEqual(self.reply.headings(3), single.headings(3))
        self.assertEqual([button for _, _, button in self.reply.form(has_button="Worth acting on: show me what to do").buttons], [button for _, _, button in single.form(has_button="Worth acting on: show me what to do").buttons])

    def test_the_details_do_not_say_that_an_ai_saw_the_group_that_code_made(self):
        facts = {row["Fact"] for row in self.reply.table("facts").rows}
        self.assertEqual(facts, {"basis", "citedMetrics", "costUsd30d", "finding", "metricDays", "metricDaysWithData", "metrics", "proposal"} - {proposals.KEY})
        self.assertIn(GROUP_FACT, self.case.facts)

    def test_the_start_page_lists_the_one_decision_with_the_headline_of_the_group(self):
        plan = dataclasses.replace(self.plan, approvers=(TINO,))
        console = Console()
        console.store.case_put(self.case)
        console.store.plan_put(plan)
        text = console.get("/").main.text()
        self.assertIn("1 decision waits for you.", text)
        self.assertIn("Look at 60 private endpoints in 14 resource groups", text)
        self.assertIn("$21,960 a year", text)
        self.assertIn("$1,830 a month", text)
        self.assertIn("Review all 60", text)
        self.assertNotIn("No figure", text)

    def test_the_weekly_letter_has_the_title_and_the_saving_a_year_with_no_total_and_stays_within_its_words(self):
        letter = letters.digest_letter(PERSON, BASE, WEB_NOW, [(self.plan, self.case)], CONTACTS)
        self.assertEqual(letter.subject, "[Meternaut] 1 decision waits for you")
        self.assertIn("- Look at 60 private endpoints in 14 resource groups. It could save about $21,960 a year.\n", letter.text)
        self.assertNotIn("starting with", letter.text, "the title of the page, not the headline")
        self.assertLessEqual(word_count(letter), MOST_WORDS["digest"])
        self.assertEqual(letter.html.count('href="'), 1)
        self.assertTrue(letter.text.isascii())
        many = [(dataclasses.replace(self.plan, plan_id=f"plan-{n}", case_id=f"case-{n}"), dataclasses.replace(self.case, case_id=f"case-{n}")) for n in range(3)]
        three = letters.digest_letter(PERSON, BASE, WEB_NOW, many, CONTACTS)
        self.assertEqual(sum(1 for line in three.text.splitlines() if line.startswith("- ")), 3)
        self.assertNotIn("$65,880", three.text, "no total: a total belongs to the Decisions page")
        self.assertLessEqual(word_count(three), MOST_WORDS["digest"])

    def test_the_decision_letter_has_the_title_the_figure_and_what_an_answer_does_and_stays_within_the_words_of_a_letter(self):
        letter = letters.approval_letter(self.plan, self.case, PERSON, BASE, WEB_NOW, CONTACTS)
        self.assertIn("If you answer: Meternaut changes nothing in Azure. Your answer is recorded with your name. If you act, you do it yourself in Azure with your own rights.", letter.text)
        for repeated in ("Covers", "Together they cost", "Charges it would shrink", "Whose is it"):
            self.assertNotIn(repeated, letter.text, "the title counts the resources and their groups, the figure says what they cost or save, and nobody is named as the owner of the first of them")
        self.assertEqual(letter.text.splitlines()[0], "Look at 60 private endpoints in 14 resource groups", "the title of the page: it counts the resources and their groups")
        self.assertIn("Meternaut worked out that this could save about $21,960 a year ($1,830 a month).", letter.text)
        self.assertNotIn("No figure", letter.text)
        self.assertNotIn("resource group rg", letter.text, "a request for many resources has no place of its own: the title counts the groups")
        self.assertLessEqual(word_count(letter), MOST_WORDS["approval"])
        self.assertTrue(letter.text.isascii())
        for gone in ("?", "!", "\u2013", "\u2014"):
            self.assertNotIn(gone, letter.text.lower())
        self.assertNotRegex(letter.text.lower(), r"(?<!could be )saved", "nothing is called saved before Cost Management measured it")

    def test_the_card_has_the_title_the_figure_and_the_first_three_rows(self):
        b = brief.build_brief(self.case, self.plan, now=WEB_NOW, may_answer=True)
        card = cards.decision_card(b, cards.CardContext(page_url=f"https://meternaut.example/ok/{self.plan.plan_id}"))
        text = json.dumps(card)
        found = {block["id"]: block["text"] for block in walk_blocks(card)}
        self.assertEqual(found["headline"], "Look at 60 private endpoints in 14 resource groups")
        self.assertNotIn("place", found, "a request for many resources has no place of its own")
        self.assertEqual(found["value"], "Meternaut worked out that this could save about $21,960 a year \\($1,830 a month\\).")
        for row in ("Traffic", "40 in 30 days", "Covers", "60 private endpoints in 14 resource groups", "Together they cost", "$1,830 in the last 30 days"):
            self.assertIn(row, text)
        self.assertNotIn("No figure", text)

    def test_the_history_and_the_start_page_know_a_request_that_was_answered_by_the_same_headline(self):
        self.assertEqual(brief.plan_headline(dataclasses.replace(self.plan, state="declined")), HEADLINE)


class WhatAHostileEstateCanDo(unittest.TestCase):
    def setUp(self):
        resources = endpoints(60)
        resources[59] = dataclasses.replace(resources[59], name=HOSTILE_NAME)
        resources[58] = dataclasses.replace(resources[58], name=HOSTILE_NAME + " second")
        self.h = watch(raw_of(60), resources)
        self.case = only_case(self.h)
        (self.plan,) = self.h.store.plans_open()

    def test_the_names_are_cut_and_cleaned_in_the_case_and_in_the_history(self):
        together = self.case.facts[GROUP_FACT]
        self.assertLessEqual(len(self.case.resource_name), 120)
        self.assertLessEqual(len(together["names"][0]), 60)
        for text in (self.case.resource_name, *together["names"], self.plan.title):
            self.assertNotIn("\n", text)
        self.assertNotIn("https://", json.dumps(self.case.facts) + self.case.resource_name)
        for event in self.h.events:
            if event["type"] == "case.result":
                self.assertNotIn("\n", event["resourceName"])
                self.assertNotIn("https://", json.dumps(event))

    def test_the_brief_says_one_line_and_cuts_the_names(self):
        b = brief.build_brief(self.case, self.plan, now=WEB_NOW)
        self.assertNotIn("\n", b.headline)
        self.assertLessEqual(len(b.headline), 200)
        self.assertTrue(b.headline.startswith("Look at 60 private endpoints in 14 groups, starting with <script>alert(1)</script>"))
        self.assertNotIn("](", b.headline)
        for fact in b.facts:
            self.assertNotIn("\n", fact.value)
            self.assertLessEqual(len(fact.value), 400)
        self.assertLessEqual(len(b.facts[2].value), 400)

    def test_the_page_escapes_them_and_the_letters_and_the_card_do_too(self):
        reply, _ = page_of(self.case, self.plan)
        self.assertNotIn("<script>", reply.text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", reply.text)
        self.assertEqual(reply.root.find_all("script"), [])
        self.assertEqual(reply.problems, [])
        self.assertFalse([link for link in reply.links() if "evil.example" in link])
        digest = letters.digest_letter(PERSON, BASE, WEB_NOW, [(self.plan, self.case)], CONTACTS)
        self.assertNotIn("<script>", digest.html)
        self.assertNotIn("script", digest.text, "the title of a request for many resources counts them and names none: the names are in the rows of the decision letter")
        approval = letters.approval_letter(self.plan, self.case, PERSON, BASE, WEB_NOW, CONTACTS)
        self.assertNotIn("<script>", approval.html)
        self.assertNotIn("<script>", approval.text)
        for letter in (digest, approval):
            self.assertLessEqual(max(len(line) for line in letter.text.splitlines() if not line.startswith("Review and decide:")), 500)
        b = brief.build_brief(self.case, self.plan, now=WEB_NOW, may_answer=True)
        card = cards.decision_card(b, cards.CardContext(page_url=f"https://meternaut.example/ok/{self.plan.plan_id}"))
        self.assertNotIn("<script>", json.dumps(card))

    def test_a_type_that_is_not_a_type_of_azure_is_other_and_the_group_is_called_resources(self):
        resources = [dataclasses.replace(r, resource_type="<script>alert(1)</script> x/y") for r in endpoints(8)]
        case = only_case(watch(raw_of(8), resources))
        self.assertEqual(case.facts[GROUP_FACT]["type"], "other")
        self.assertEqual(brief.build_brief(case, None, now=WEB_NOW).headline, "Look at 8 resources in 8 groups, starting with pe-08")
        mixed = endpoints(8)
        mixed[0] = dataclasses.replace(mixed[0], resource_type="microsoft.network/publicipaddresses")
        self.assertEqual(only_case(watch(raw_of(8), mixed)).facts[GROUP_FACT]["type"], "other", "resources of different types are resources")
        hostile = group_case({"count": 8, "type": "<script>alert(1)</script>\n" * 50, "groups": 2, "names": [], "costUsd30d": 1.0})
        self.assertEqual(brief.build_brief(hostile, None, now=WEB_NOW).headline, "Look at 8 resources in 2 groups, starting with pe-60")


class TheWordsOfTheCode(unittest.TestCase):
    def test_the_new_constants_are_the_ones_that_the_brief_reads(self):
        self.assertEqual((investigate.GROUP_MIN, investigate.MAX_GROUP_NAMES, brief.MAX_GROUP_NAMES, GROUP_FACT), (5, 12, 12, "group"))
        self.assertEqual(investigate.MAX_CASES, 60)

    def test_a_request_is_asked_for_a_group_under_the_same_places_as_for_one_resource(self):
        self.assertEqual(approvals.ADVICE_OPEN_MAX, 30)


if __name__ == "__main__":
    unittest.main()

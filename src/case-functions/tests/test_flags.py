"""A flag: a finding that asks for a look at what it costs, that no saving was priced for and that code read the surroundings of (cases/brief.py is_flag, docs/proposals/35-research-per-finding.md).

It is asked about although nothing was priced or measured, in places of its own, and the request says what the finding costs and never that it saves. Every name, id and number is invented.
"""
import unittest
from dataclasses import replace
from types import SimpleNamespace

import support  # noqa: F401  (it puts the app on the path)
from test_advise import NAMED, SETTINGS, Clock
from test_cards import by_id, ctx_for, texts
from test_surroundings import investigate_zones
from test_web_support import NOW, SUB, VM, Console, make_advice_case

from cases import brief, cards, playbook, run
from cases.approvals import ASKED_UNDER, FLAG_PROMOTE_NEW, NO_FIGURE, UNCONFIRMED, UNMEASURED, UNPRICED, Approvals, places_full, why_not_ask
from cases.decide import NO_MEASUREMENT
from cases.memory_store import MemoryStore, stamp
from cases.models import ADVICE_OPEN_HARD, ADVICE_OPEN_MAX, FLAG_OPEN_HARD, FLAG_OPEN_MAX, STAKE, PatternRecord

ZONES = "microsoft.network/privatednszones"
DIGEST = {"v": 1, "readAt": stamp(NOW), "kind": ZONES, "count": 3, "complete": False, "states": {"empty": 3}, "routes": {"look": 3}, "lines": ["Of the 3: none is in use by a record or by queries."],
          "rows": [["Linked to a network", "3 of 3", "Azure Resource Graph"]], "unchecked": ["policy exemptions"], "reads": 4}


def zone(n: int) -> str:
    return f"/subscriptions/{SUB}/resourceGroups/rg-dns/providers/Microsoft.Network/privateDnsZones/zone-{n}.example.net"


def flag(n: int = 1, cost: float = 5.31, **changes):
    """The finding of 7 December: private DNS zones that cost money, no saving priced, nothing measured of their use, and what code read around them."""
    base = dict(case_id=f"flag{n}", resource_id=zone(n), resource_name=f"zone-{n}.example.net", resource_type=ZONES, resource_group="rg-dns", recommendation="investigate", confidence=0.4,
                saving_usd_month=None, cost_usd_30d=cost, objections=(NO_MEASUREMENT, "QueryVolume has no data for any zone."), facts={"basis": "other", "surroundings": dict(DIGEST)},
                plan_id=None, updated_at=stamp(NOW), first_seen_at=stamp(NOW))
    base.update(changes)
    return make_advice_case(**base)


def priced(n: int, saving: float):
    """A finding with a saving that code priced and a measurement behind it: a request of the older kind, which has its own places."""
    return make_advice_case(case_id=f"priced{n}", resource_id=f"{VM}-{n}", resource_name=f"vm-{n}", saving_usd_month=saving, cost_usd_30d=saving * 2, plan_id=None, updated_at=stamp(NOW),
                            first_seen_at=stamp(NOW))


class Base(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.store = MemoryStore(clock=self.clock)
        self.approvals = Approvals(self.store, SETTINGS, self.clock)

    def ask(self, case):
        self.store.case_put(case)
        return self.approvals.advise(case, NAMED)


class WhatMakesAFlag(Base):
    def test_a_finding_that_asks_for_a_look_has_no_saving_and_has_a_digest_is_asked_about_although_nothing_was_measured(self):
        case = flag()
        self.assertEqual((brief.is_flag(case), why_not_ask(case), NO_MEASUREMENT in case.objections), (True, None, True))

    def test_a_finding_that_lacks_any_of_the_three_is_judged_by_the_rules_it_always_was(self):
        digest = {key: value for key, value in flag().facts.items() if key != "surroundings"}
        for label, case, reason in (("no digest", flag(facts=digest), UNPRICED),
                                    ("a digest of another version", flag(facts={"basis": "other", "surroundings": {**DIGEST, "v": 0}}), UNPRICED),
                                    ("it asks for a change", flag(recommendation="change"), UNPRICED),
                                    ("a saving was priced and nothing was measured", flag(saving_usd_month=9.0), UNMEASURED)):
            with self.subTest(label):
                self.assertEqual((brief.is_flag(case), why_not_ask(case)), (False, reason))
        self.assertEqual(why_not_ask(flag(detector="advisor-cost")), NO_FIGURE, "a recommendation of Azure Advisor is judged as it was")
        self.assertIsNone(why_not_ask(priced(1, 20.0)))
        self.assertNotEqual(why_not_ask(flag(saving_usd_month=9.0, objections=(NO_MEASUREMENT,))), UNCONFIRMED)

    def test_a_delete_that_a_shared_kind_asks_for_is_a_look_too(self):
        self.assertTrue(brief.is_flag(flag(recommendation="delete")), "a private DNS zone is shared, so nobody is asked to delete it: the finding asks for a look")


class WhatTheRequestOfAFlagSays(Base):
    def test_it_keeps_what_the_finding_costs_apart_from_a_saving_and_from_the_baseline_of_the_bill(self):
        plan = self.ask(flag())
        self.assertEqual((plan.family, plan.saving_usd_month, plan.waiting_costs_usd_day, plan.preconditions[STAKE], plan.preconditions[ASKED_UNDER]), ("advise", None, None, 5.31, 2))
        self.assertNotIn("costAtAsk", plan.preconditions)
        self.assertIn("No saving was priced.", plan.evidence_level)
        self.assertNotIn("Not measured yet: the saving", plan.evidence_level)

    def test_a_request_that_stated_a_saving_has_no_stake(self):
        self.assertNotIn(STAKE, self.ask(priced(1, 20.0)).preconditions)

    def test_the_page_says_that_it_costs_and_that_no_saving_has_been_worked_out_and_shows_what_was_read(self):
        plan = self.ask(flag())
        text = Console(store=self.store).get(f"/ok/{plan.plan_id}").main.text()
        self.assertIn("It costs $5.31 a month, about $64 a year. No saving has been worked out.", text)
        self.assertIn("Surroundings", text)
        self.assertNotRegex(text, r"Could save|Saves |Waiting costs")

    def test_the_card_says_the_same_and_passes_the_check_of_cards(self):
        plan = self.ask(flag())
        b = brief.build_brief(self.store.case_get("flag1"), plan, None, [], now=self.clock(), may_answer=True)
        card = cards.decision_card(b, ctx_for(b))
        from cases import cardcheck

        self.assertEqual(cardcheck.check(card), [])
        tile = {name: by_id(card)[name]["text"].replace("\\", "") for name in ("value", "price-basis")}
        self.assertEqual(tile, {"value": "It costs $5.31 a month, about $64 a year.", "price-basis": "No saving has been worked out."})
        self.assertNotRegex(" ".join(texts(card)), r"could save|saves")


class WhenAFlagLosesWhatMadeItOne(Base):
    def test_an_open_flag_is_not_taken_back_and_one_whose_digest_is_gone_is(self):
        plan = self.ask(flag())
        self.assertEqual(self.approvals.hold_back_empty(), [])
        self.assertEqual(self.store.plan_get(plan.plan_id).state, "open")
        bare = flag(facts={"basis": "other"})
        self.store.case_put(bare)
        (taken,) = self.approvals.hold_back_empty()
        self.assertEqual((taken[0].state, taken[0].preconditions["takenBack"]), ("expired", "rules"))


class TheFlagsHaveTheirOwnPlaces(Base):
    def open_flags(self, count: int, first: float = 100.0):
        for n in range(1, count + 1):
            self.assertIsNotNone(self.ask(flag(n, first + n)), n)
        return self.store.plans_open()

    def test_up_to_the_first_cap_every_flag_is_asked_about_and_from_it_on_only_one_that_costs_more_than_the_least(self):
        plans = self.open_flags(FLAG_OPEN_MAX)
        self.assertEqual(len(plans), FLAG_OPEN_MAX)
        self.assertTrue(places_full(flag(50, 90.0), plans), "it costs less than the least of those open")
        self.assertTrue(places_full(flag(51, plans and 101.0), plans), "and so does one that costs what the least costs")
        self.assertFalse(places_full(flag(52, 500.0), plans))
        self.assertIsNone(self.ask(flag(50, 90.0)))

    def test_no_flag_is_asked_about_beyond_the_hard_cap_whatever_it_costs(self):
        plans = self.open_flags(FLAG_OPEN_HARD)
        self.assertEqual(len(plans), FLAG_OPEN_HARD, "each of those cost more than the least of the ones before it")
        self.assertTrue(places_full(flag(60, 100000.0), plans))
        self.assertIsNone(self.ask(flag(60, 100000.0)))

    def test_flags_and_priced_requests_do_not_take_each_others_places(self):
        for n in range(1, ADVICE_OPEN_HARD - 7):
            self.assertIsNotNone(self.ask(priced(n, 100.0 + n)))
        plans = self.open_flags(FLAG_OPEN_HARD)
        self.assertEqual(len(plans), ADVICE_OPEN_HARD - 7 - 1 + FLAG_OPEN_HARD)
        self.assertFalse(places_full(priced(900, 1000.0), plans), "eight flags would make 45 requests: they are not counted with the others")
        only = [plan for plan in plans if STAKE not in plan.preconditions]
        self.assertFalse(places_full(flag(61, 1000.0), only), "and the priced requests, which are over the first cap, are not counted with the flags")
        self.assertGreaterEqual(len(only), ADVICE_OPEN_MAX)

    def test_a_flag_beyond_its_places_waits_as_a_held_request_that_says_why_and_a_watch_turns_one_into_a_request(self):
        plans = self.open_flags(FLAG_OPEN_HARD)
        for n, cost in ((20, 200.0), (21, 300.0), (22, 400.0)):
            self.store.case_put(flag(n, cost))
        self.approvals.settle(NAMED)
        held = self.store.plans_held()
        self.assertEqual(sorted(brief.held_of(plan) for plan in held), ["waiting"] * 3)
        said = brief.hold_of(held[0], self.store.case_get(held[0].case_id), self.clock())
        self.assertIn(f"{FLAG_OPEN_MAX} requests that ask for a look at a cost are open already", said.why)
        self.assertNotIn("reviews did not settle", said.why)
        for plan in plans[:3]:
            self.store.plan_put(replace(plan, state="withdrawn"))
        self.approvals.settle(NAMED)
        self.assertEqual([case.case_id for _, case in self.approvals.promoted], ["flag22"], f"the dearest, and at most {FLAG_PROMOTE_NEW} flag to a Watch")
        self.approvals.settle(NAMED)
        self.assertEqual([case.case_id for _, case in self.approvals.promoted], ["flag21"])
        self.assertEqual(sorted(brief.held_of(plan) for plan in self.store.plans_held()), ["waiting"], "the third waits for the next Watch or a free place")


class WhenTheWatchAsksAboutFlags(unittest.TestCase):
    def test_a_flag_that_has_no_request_gets_one_with_no_model_and_only_once(self):
        h, _ = investigate_zones(measured=False)
        (plan,) = h.store.plans_open()
        self.assertEqual(plan.preconditions[STAKE], 21.0, "the investigation asked at once: a digest and no saving")
        h.store.plan_put(replace(plan, state="expired"))
        said: list[str] = []
        run._ask_flags(h.s, said.append)
        (again,) = h.store.plans_open()
        self.assertNotEqual(again.plan_id, plan.plan_id)
        self.assertEqual((again.family, again.saving_usd_month, again.preconditions[STAKE]), ("advise", None, 21.0))
        self.assertEqual(said, ["1 finding that asks for a look at a cost, with no request open: 1 request made"])
        said.clear()
        run._ask_flags(h.s, said.append)
        self.assertEqual((len(h.store.plans_open()), said), (1, []), "a flag that has a request is not asked about again, and nothing is said")

    def test_a_watch_makes_at_most_two_requests_and_leaves_the_rest_for_the_next_one(self):
        h, _ = investigate_zones(measured=False)
        for n in range(2, 5):
            h.store.case_put(replace(h.store.cases_recent()[0], case_id=f"flag{n}", resource_id=zone(n), resource_name=f"zone-{n}.example.net", plan_id=None, cost_usd_30d=float(n)))
        for plan in h.store.plans_open():
            h.store.plan_put(replace(plan, state="expired"))
        said: list[str] = []
        run._ask_flags(h.s, said.append)
        self.assertEqual((len(h.store.plans_open()), run.FLAG_ASKS), (2, 2))
        self.assertEqual(said, ["4 findings that ask for a look at a cost, with no request open: 2 requests made"])
        run._ask_flags(h.s, said.append)
        self.assertEqual(len(h.store.plans_open()), 4)

    def test_a_store_that_cannot_be_read_is_said_and_costs_the_run_nothing(self):
        h, _ = investigate_zones(measured=False)

        def broken(*args, **kwargs):
            from cases.models import StoreError

            raise StoreError("the store is down")

        h.store.cases_recent = broken
        said: list[str] = []
        run._ask_flags(SimpleNamespace(extras=h.extras, history=h.s.history, redact=h.s.redact), said.append)
        self.assertEqual(said, ["the findings that ask for a look at a cost could not be asked about (the store is down)"])


class WhatAPatternOfFlagsCounts(unittest.TestCase):
    """Advice that a person called worth acting on is no change: it has no saving to show, so a pattern whose requests were all advice is not sent back for showing none."""

    def pattern(self, **changes) -> PatternRecord:
        base = dict(pattern_id="0123456789ab", kind=ZONES, proposal="investigate", status="active", activated_at="2026-06-01T00:00:00Z", requests=5)
        base.update(changes)
        return PatternRecord(**base)

    def test_an_approval_of_advice_is_an_approval_and_no_change(self):
        counted = playbook.answered(playbook.answered(self.pattern(), "approve", change=False), "approve")
        self.assertEqual((counted.approved, counted.changed), (2, 1))

    def test_a_pattern_whose_approvals_were_advice_is_not_sent_back_for_showing_no_saving_and_one_whose_changes_showed_none_is(self):
        later = "2027-01-01T00:00:00Z"
        advice = playbook.answered(playbook.answered(self.pattern(), "approve", change=False), "approve", change=False)
        self.assertIsNone(playbook.review(advice, later))
        changes = playbook.answered(playbook.answered(self.pattern(), "approve"), "approve")
        self.assertEqual(playbook.review(changes, later).flag, "no-saving")
        self.assertIsNone(playbook.review(playbook.measured(changes, 1.0, 1.0), later))

    def test_the_counts_come_from_the_lessons_by_the_family_of_their_request(self):
        from test_outcomes import lesson, pattern as base

        lessons = [lesson(answer="approve", family="advise"), lesson(answer="approve", family="advise"), lesson(answer="approve", family="delete-disk", result="ran")]
        counted = playbook.outcomes(base(), lessons, "2026-11-10T12:00:00Z")
        self.assertEqual((counted.approved, counted.changed), (3, 1))


if __name__ == "__main__":
    unittest.main()

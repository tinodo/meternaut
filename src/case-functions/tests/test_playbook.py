"""The Playbook (cases/playbook.py, docs/proposals/34-playbook.md): how a pattern that an AI stated is read, kept, checked, confirmed, used and stopped, and what the scoreboard counts. Every kind, property and
metric in this file is invented."""
import unittest
from types import SimpleNamespace

from support import APP_ROOT  # noqa: F401  (puts the app on the path)

from cases import playbook as pb
from cases.models import ObservationRecord, PatternRecord

KIND = "contoso.compute/rigs"
NOW = "2026-12-07T10:00:00Z"
LATER = "2027-03-20T10:00:00Z"  # 103 days after NOW
FAR = "2027-06-10T10:00:00Z"  # 185 days after NOW
IDLE = {"on": "metric", "name": "Requests", "stat": "total", "days": 30, "op": "le", "value": 0}
OFF = {"on": "property", "name": "state", "op": "eq", "value": "Stopped"}
SMALL = {"on": "property", "name": "sku.capacity", "op": "lt", "value": 3}


def pattern(**changes):
    base = dict(pattern_id=pb.pattern_id(KIND, "delete", (IDLE,)), kind=KIND, basis="no-usage", proposal="delete", when=(IDLE,), proposed_at=NOW, updated_at=NOW, proposed_run="run1")
    base.update(changes)
    return PatternRecord(**base)


class WhatTheAiMayState(unittest.TestCase):
    def test_a_property_and_a_metric_are_kept_as_stated_with_a_whole_number_staying_whole(self):
        found = pb.parse_conditions([{"on": "metric", "name": "Requests", "stat": "total", "op": "le", "value": 0.0}, {"on": "property", "name": "sku.capacity", "op": "lt", "value": 3.0}])
        self.assertEqual(found, ({"on": "metric", "name": "Requests", "stat": "total", "days": 30, "op": "le", "value": 0}, {"on": "property", "name": "sku.capacity", "op": "lt", "value": 3}))

    def test_a_pattern_is_kept_whole_or_not_at_all(self):
        bad = [None, [], "x", [IDLE] * 0, [{**IDLE, "op": "near"}], [{**IDLE, "stat": "median"}], [{**IDLE, "days": 31}], [{**IDLE, "days": True}], [{**IDLE, "value": "0"}], [{**IDLE, "value": float("nan")}],
               [{**IDLE, "name": "a;drop"}], [{**OFF, "op": "lt"}], [{**OFF, "value": "two words"}], [{**OFF, "name": "9starts"}], [{"on": "cost", "name": "x", "op": "eq", "value": 1}],
               [IDLE, {**IDLE, "days": 7}, OFF, SMALL, {**SMALL, "value": 4}], [IDLE, "not an object"]]
        for raw in bad:
            with self.subTest(raw=raw):
                self.assertIsNone(pb.parse_conditions(raw))

    def test_the_same_conditions_in_another_order_and_the_same_number_written_another_way_are_one_pattern(self):
        one = pb.parse_conditions([IDLE, SMALL])
        two = pb.parse_conditions([{**SMALL, "value": 3.0}, IDLE, IDLE])
        self.assertEqual(one, two)
        self.assertEqual(pb.pattern_id(KIND, "delete", one), pb.pattern_id(KIND, "delete", two))
        self.assertNotEqual(pb.pattern_id(KIND, "delete", one), pb.pattern_id(KIND, "change", one))
        self.assertNotEqual(pb.pattern_id(KIND, "delete", one), pb.pattern_id("contoso.compute/racks", "delete", one))

    def test_the_conditions_read_in_words(self):
        self.assertEqual(pb.conditions_text(pb.parse_conditions([OFF, IDLE])), "the total of the metric Requests over 30 days is at most 0; the property state equals Stopped")
        self.assertEqual(pb.conditions_text(pb.parse_conditions([{**OFF, "name": "managed", "value": False}])), "the property managed equals no")

    def test_a_condition_that_cannot_be_read_is_said_so_and_the_others_are_still_read(self):
        odd = [{"on": "metric"}, {}, "x", None, {"on": "property", "name": "x", "op": ["lt"], "value": 1}, {"on": "property", "name": "x", "op": "lt", "value": [1]}, {"on": "cost", "name": "x", "op": "lt", "value": 1}]
        self.assertEqual(pb.conditions_text(odd + [OFF]), "; ".join(["a condition that cannot be read"] * 7 + ["the property state equals Stopped"]))
        self.assertEqual(pb.conditions_text([]), "no condition")


class WhatAValueDoesToACondition(unittest.TestCase):
    def test_a_number_a_flag_and_a_word_are_compared_as_what_they_are(self):
        self.assertTrue(pb.holds(IDLE, 0))
        self.assertFalse(pb.holds(IDLE, 4))
        self.assertTrue(pb.holds(OFF, "stopped"), "a word is compared without its case")
        self.assertTrue(pb.holds({"on": "property", "name": "managed", "op": "eq", "value": False}, False))
        self.assertTrue(pb.holds({"on": "property", "name": "x", "op": "ne", "value": "a"}, "b"))

    def test_a_value_that_is_not_known_is_never_a_value_that_fails(self):
        self.assertIsNone(pb.holds(IDLE, None))
        self.assertIsNone(pb.holds(IDLE, "many"), "a text is not a number")
        self.assertIsNone(pb.holds(OFF, True), "a flag is not a word")
        self.assertIsNone(pb.holds({"on": "property", "name": "managed", "op": "eq", "value": False}, "no"))
        self.assertIsNone(pb.holds(SMALL, True))

    def test_a_resource_fits_when_every_condition_holds_and_fails_as_soon_as_one_is_known_to_fail(self):
        values = {"Requests": 0, "state": "Stopped", "sku.capacity": 5}
        look = lambda c: values.get(c["name"])  # noqa: E731
        self.assertTrue(pb.fits([IDLE, OFF], look))
        self.assertFalse(pb.fits([IDLE, SMALL], look))
        self.assertFalse(pb.fits([SMALL, {"on": "property", "name": "unseen", "op": "eq", "value": 1}], look), "one that fails decides, whatever else is not known")
        self.assertIsNone(pb.fits([IDLE, {"on": "property", "name": "unseen", "op": "eq", "value": 1}], look), "nothing fails and something is not known")


class WhatARunKeeps(unittest.TestCase):
    def test_a_pattern_that_is_stated_again_is_counted_and_a_new_one_is_proposed(self):
        made, new = pb.propose({}, KIND, "no-usage", "delete", (IDLE,), "run1", NOW)
        self.assertTrue(new)
        self.assertEqual((made.status, made.source, made.proposed_run, made.pattern_id), ("proposed", "ai", "run1", pb.pattern_id(KIND, "delete", (IDLE,))))
        again, new = pb.propose({made.pattern_id: made}, KIND, "no-usage", "delete", (IDLE,), "run2", LATER)
        self.assertFalse(new)
        self.assertEqual((again.refound, again.proposed_run, again.updated_at), (1, "run1", LATER))

    def test_a_stopped_pattern_stays_stopped_when_it_is_stated_again(self):
        stopped = pb.stop(pattern(), NOW)
        again, _ = pb.propose({stopped.pattern_id: stopped}, KIND, "no-usage", "delete", (IDLE,), "run2", LATER)
        self.assertEqual(again.status, "retired")

    def test_a_kind_has_room_for_a_few_patterns_and_a_stopped_one_does_not_take_a_place(self):
        known = {}
        for n in range(pb.MAX_PER_KIND):
            made, _ = pb.propose(known, KIND, "other", "investigate", ({**SMALL, "value": n},), "r", NOW)
            known[made.pattern_id] = made
        self.assertIsNone(pb.propose(known, KIND, "other", "investigate", ({**SMALL, "value": 99},), "r", NOW))
        first = next(iter(known.values()))
        known[first.pattern_id] = pb.stop(first, NOW)
        self.assertIsNotNone(pb.propose(known, KIND, "other", "investigate", ({**SMALL, "value": 99},), "r", NOW))

    def test_a_text_that_is_not_a_kind_is_refused(self):
        for text in ("", "rigs", "Contoso.Compute/Rigs", "a/b/../c"):
            self.assertIsNone(pb.propose({}, text, "other", "investigate", (IDLE,), "r", NOW))


class WhatBecomesOfAPattern(unittest.TestCase):
    def test_a_replay_makes_a_proposed_pattern_checked_on_the_estate_and_its_counts_are_those_of_the_latest_replay(self):
        shadow = pb.replayed(pattern(), seen=10, hits=3, now=LATER, fixture_seen=2, fixture_hits=2)
        self.assertEqual((shadow.status, shadow.replayed, shadow.hits, shadow.replays, shadow.fixture_seen, shadow.fixture_hits), ("shadow", 10, 3, 1, 2, 2))
        again = pb.replayed(shadow, seen=5, hits=0, now=LATER)
        self.assertEqual((again.replayed, again.hits, again.replays), (5, 0, 2), "the same resource is never counted twice: the latest replay replaces the counts")
        self.assertEqual((again.fixture_seen, again.fixture_hits), (2, 2), "a replay that met no planted resource takes nothing from what an earlier one met")
        more = pb.replayed(again, seen=9, hits=4, now=LATER, fixture_seen=3, fixture_hits=1)
        self.assertEqual((more.fixture_seen, more.fixture_hits), (3, 1), "the replay that met the most planted resources decides")
        self.assertEqual(pb.replayed(pattern(status="active"), 1, 1, NOW).status, "active", "a pattern in use stays in use")

    def test_an_attempt_that_counted_nothing_keeps_the_counts_and_the_status_and_stamps_the_day(self):
        counted = pb.replayed(pattern(), seen=10, hits=3, now=NOW, fixture_seen=2, fixture_hits=2)
        tried = pb.attempted(counted, LATER)
        self.assertEqual((tried.replayed, tried.hits, tried.replays, tried.status, tried.fixture_seen, tried.updated_at, tried.last_replay_at), (10, 3, 1, "shadow", 2, counted.updated_at, LATER))
        self.assertEqual(pb.attempted(pattern(), LATER).status, "proposed", "a pattern that no resource was counted for is not checked on the estate")

    def test_a_confirmation_counts_once_and_only_of_the_kinds_that_there_are(self):
        done = pb.confirmed_by(pb.confirmed_by(pattern(), "advisor", NOW), "advisor", LATER)
        self.assertEqual((done.confirmed, done.confirmed_at), (("advisor",), NOW))
        self.assertEqual(pb.confirmed_by(done, "a person said so", NOW), done)
        self.assertEqual(pb.confirmed_by(done, "fixture", LATER).confirmed, ("advisor", "fixture"))

    def test_only_the_owner_makes_it_run_and_it_may_be_stopped_and_used_again(self):
        active = pb.activate(pattern(status="shadow", flag="wrong"), "Olga", NOW)
        self.assertEqual((active.status, active.activated_by, active.activated_at, active.flag), ("active", "Olga", NOW, ""))
        self.assertIsNone(pb.activate(active, "Olga", LATER))
        stopped = pb.stop(active, LATER)
        self.assertEqual((stopped.status, stopped.retired_by, stopped.retired_at), ("retired", "owner", LATER))
        self.assertIsNone(pb.stop(stopped, LATER))
        again = pb.activate(stopped, "Olga", LATER)
        self.assertEqual((again.status, again.retired_at), ("active", ""))

    def test_a_pattern_that_nobody_used_expires_and_one_in_use_does_not(self):
        self.assertIsNone(pb.expired(pattern(), "2027-03-06T10:00:00Z"), "89 days")
        gone = pb.expired(pattern(), "2027-03-07T10:00:00Z")
        self.assertEqual((gone.status, gone.retired_by), ("retired", "expired"))
        self.assertIsNone(pb.expired(pattern(status="active"), LATER))
        self.assertIsNone(pb.expired(pb.stop(pattern(), NOW), LATER))

    def test_what_became_of_the_requests_is_counted_and_a_preference_counts_against_nothing(self):
        p = pb.request_made(pb.request_made(pattern(status="active")))
        p = pb.answered(pb.answered(pb.answered(p, "approve"), "decline", "still-needed"), "decline", "policy")
        p = pb.measured(pb.measured(p, 10.0, 7.5), None, 2.0)
        p = pb.undone(p)
        self.assertEqual((p.requests, p.approved, p.declined, p.measured, p.predicted_usd_month, p.measured_usd_month, p.undone), (2, 1, {"still-needed": 1, "policy": 1}, 2, 10.0, 9.5, 1))
        self.assertEqual(pb.wrong(p), 1, "a decline as not our policy says nothing about the finding")
        self.assertEqual(pb.answered(p, "ask"), p)

    def test_a_pattern_in_use_goes_back_to_the_owner_when_it_goes_wrong(self):
        base = pattern(status="active", activated_at=NOW)
        undone = pb.review(pb.undone(pb.undone(base)), LATER)
        self.assertEqual((undone.status, undone.flag), ("shadow", "undone"))
        wrong = pb.review(pb.answered(pb.answered(pb.answered(base, "decline", "figure-wrong"), "decline", "still-needed"), "decline", "still-needed"), LATER)
        self.assertEqual(wrong.flag, "wrong")
        approved = pb.answered(pb.answered(pb.answered(pb.answered(base, "decline", "figure-wrong"), "decline", "still-needed"), "decline", "still-needed"), "approve")
        self.assertIsNone(pb.review(approved, LATER), "a change that was approved says that it was not all wrong")
        quiet = pb.answered(pb.answered(base, "approve"), "approve")
        self.assertIsNone(pb.review(quiet, LATER), "103 days is not 180")
        self.assertEqual(pb.review(quiet, FAR).flag, "no-saving")
        self.assertIsNone(pb.review(pb.measured(quiet, 1.0, 1.0), FAR))
        self.assertIsNone(pb.review(pattern(status="shadow"), LATER), "only a pattern in use goes back")

    def test_a_pattern_counts_as_learned_when_an_ai_stated_it_the_owner_used_it_and_it_did_not_fail_the_bar(self):
        active = pattern(status="active")
        self.assertTrue(pb.learned(active))
        self.assertIsNone(pb.passed(active), "it met no planted resource")
        self.assertTrue(pb.learned(pattern(status="active", fixture_seen=5, fixture_hits=4)))
        self.assertFalse(pb.learned(pattern(status="active", fixture_seen=5, fixture_hits=3)))
        self.assertFalse(pb.learned(pattern(status="shadow")))
        self.assertFalse(pb.learned(pattern(status="active", source="given")))
        self.assertEqual(pb.BAR_FIXTURE_RECALL, 0.8, "the bar was written before any pattern was measured")


def observation(resource_hash, verdict="", missing=(), fate="none", at=NOW, source="i", **more):
    return pb.observe(None, resource_hash=resource_hash, kind=KIND, source=source, at=at, run_id="run1", verdict=verdict, missing=missing, fate=fate, **more)


def checked(**changes):
    """A pattern that code replayed over the estate: it fits 3 of the 10 resources that it was checked on."""
    base = dict(status="shadow", replays=1, replayed=10, hits=3)
    base.update(changes)
    return pattern(**base)


class WhatGoesInUseByItself(unittest.TestCase):
    def test_a_pattern_that_code_checked_on_the_estate_goes_in_use_by_itself_and_says_so(self):
        on = pb.started(checked(), LATER)
        self.assertEqual((on.status, on.activated_by, on.activated_at, on.updated_at, on.flag), ("active", pb.BY_DEFAULT, LATER, LATER, ""))
        self.assertTrue(pb.learned(on))

    def test_the_first_replay_of_a_proposed_pattern_is_all_that_it_needs(self):
        first = pb.replayed(pattern(), seen=10, hits=3, now=NOW)
        self.assertEqual((first.status, pb.started(first, LATER).status), ("shadow", "active"))

    def test_it_does_not_for_a_pattern_that_is_in_use_stopped_sent_back_in_use_before_or_not_checked(self):
        for label, record in (("in use", checked(status="active")), ("stopped by the owner", pb.stop(checked(), NOW)), ("sent back by code", checked(flag="undone", activated_at=NOW)), ("flagged", checked(flag="undone")),
                              ("in use before", checked(activated_at=NOW)), ("not checked", pattern())):
            with self.subTest(label):
                self.assertIsNone(pb.started(record, LATER))

    def test_a_pattern_that_fits_every_one_of_six_or_more_resources_it_was_checked_on_goes_in_use_all_the_same_and_its_counts_say_that_it_does_not_tell_them_apart(self):
        for seen, hits, broad in ((6, 6, True), (98, 98, True), (6, 5, False), (98, 97, False), (5, 5, False), (1, 1, False)):
            with self.subTest(seen=seen, hits=hits):
                record = checked(replayed=seen, hits=hits)
                self.assertEqual((pb.broad(record), pb.started(record, LATER) is not None), (broad, True))

    def test_a_pattern_that_the_owner_stopped_stays_stopped_when_the_ai_states_it_again(self):
        first, _ = pb.propose({}, KIND, "no-usage", "delete", (IDLE,), "run1", NOW)
        stopped = pb.stop(pb.started(pb.replayed(first, 10, 3, NOW), NOW), LATER)
        again, _ = pb.propose({stopped.pattern_id: stopped}, KIND, "no-usage", "delete", (IDLE,), "run2", LATER)
        self.assertEqual((again.status, again.refound, pb.started(again, LATER)), ("retired", 1, None))


class WhatARunConcluded(unittest.TestCase):
    def test_an_observation_replaces_the_earlier_one_for_the_same_resource_and_source_and_counts_the_runs(self):
        first = observation("a" * 12, "unsure", ("price", "history"), "person", confidence=0.456)
        again = pb.observe(first, resource_hash="a" * 12, kind=KIND, source="i", at=LATER, run_id="run2", verdict="agree", fate="request")
        self.assertEqual((first.obs_id, first.times, first.confidence, first.missing), ("a" * 12 + "-i", 1, 0.46, ("price", "history")))
        self.assertEqual((again.obs_id, again.times, again.first_at, again.at, again.missing), (first.obs_id, 2, NOW, LATER, ()))

    def test_only_the_words_of_the_lists_are_kept(self):
        o = observation("b" * 12, "perhaps", ("price", "a hunch", "price"), "somewhere")
        self.assertEqual((o.verdict, o.missing, o.fate), ("", ("price",), "none"))

    def test_the_second_review_not_being_sure_and_naming_what_is_missing_is_a_follow_up_for_twenty_one_days_while_nobody_decided(self):
        records = [observation("a" * 12, "unsure", ("price",), "person", at="2026-12-01T10:00:00Z"), observation("b" * 12, "unsure", ("price",), "request"), observation("c" * 12, "unsure", (), "person"),
                   observation("d" * 12, "agree", ("price",), "person"), observation("e" * 12, "unsure", ("history",), "held", at="2026-11-01T10:00:00Z")]
        self.assertEqual([o.obs_id for o in pb.followups(records, NOW)], ["a" * 12 + "-i"])

    def test_the_scoreboard_counts_the_records_and_claims_nothing(self):
        patterns = [pattern(status="active"), pattern(pattern_id="2" * 12, status="active", fixture_seen=4, fixture_hits=1, confirmed=("fixture",)), pattern(pattern_id="3" * 12, status="shadow", confirmed=("advisor",)),
                    pattern(pattern_id="4" * 12, status="proposed"), pattern(pattern_id="5" * 12, status="retired", confirmed=("advisor",))]
        runs = [SimpleNamespace(tokens=300_000), SimpleNamespace(tokens=100_000), SimpleNamespace(tokens=0)]
        seen = [observation("a" * 12, "unsure", ("price",), "person"), observation("b" * 12, "agree", (), "request"), observation("c" * 12, "", (), "none"), observation("d" * 12, source="1" * 12)]
        board = pb.scoreboard(patterns, seen, runs, 6, (4, 1), NOW)
        self.assertEqual((board.learned, board.in_use, board.waiting, board.stopped, board.confirmed, board.given), (1, 2, 2, 1, 2, 6))
        self.assertEqual((board.advisor_items, board.advisor_found, board.assessed, board.followups), (4, 1, 3, 1))
        self.assertEqual(dict(board.verdicts), {"agree": 1, "unsure": 1, "disagree": 0, "none": 1})
        self.assertEqual((board.runs, board.tokens, board.usd_per_run), (2, 400_000, 1.0))
        empty = pb.scoreboard([], [], [], 6, (0, 0), NOW)
        self.assertEqual((empty.learned, empty.runs, empty.usd_per_run), (0, 0, None))


class WhatTheOwnerPrefers(unittest.TestCase):
    def test_a_preference_is_counted_by_its_scope_and_keeps_the_answers_that_it_rests_on(self):
        first = pb.policy_for([], "advisor-cost", "Olga", NOW)
        second = pb.policy_for([first], "advisor-cost", "Olga", LATER)
        self.assertEqual((first.count, second.count, second.policy_id, second.at), (1, 2, first.policy_id, LATER))
        self.assertNotEqual(pb.policy_id("advisor-cost"), pb.policy_id("investigation"))


class WhatARunIsTold(unittest.TestCase):
    def test_a_pattern_is_given_to_a_beat_as_typed_values_with_what_checked_it(self):
        p = pattern(status="active", replayed=12, hits=3, confirmed=("fixture", "advisor"))
        self.assertEqual(pb.known(p), {"kind": KIND, "basis": "no-usage", "proposal": "delete", "when": [dict(IDLE)], "state": "in use", "fitted": {"of": 12, "fit": 3},
                                       "confirmedBy": ["fixture", "advisor"]})
        self.assertEqual(pb.known(pattern(status="shadow"))["state"], "checked")
        self.assertNotIn("confirmedBy", pb.known(pattern()))

    def test_a_beat_is_given_the_patterns_of_its_kinds_that_are_checked_or_in_use_the_best_first_and_three_at_most_for_a_kind(self):
        other = "contoso.compute/racks"
        patterns = [pattern(pattern_id="1" * 12, status="proposed"), pattern(pattern_id="2" * 12, status="shadow", hits=9), pattern(pattern_id="3" * 12, status="active", hits=1),
                    pattern(pattern_id="4" * 12, status="shadow", confirmed=("advisor",), hits=2), pattern(pattern_id="5" * 12, status="shadow", hits=5),
                    pattern(pattern_id="6" * 12, status="retired"), pattern(pattern_id="7" * 12, status="active", kind=other)]
        self.assertEqual([p.pattern_id[0] for p in pb.chosen_for(patterns, [KIND])], ["3", "4", "2"], "in use first, then the ones that more confirm and that more resources fit")
        self.assertEqual([p.pattern_id[0] for p in pb.chosen_for(patterns, [other, KIND, other])], ["7", "3", "4", "2"])
        self.assertEqual(pb.chosen_for(patterns, ["contoso.compute/none"]), [])
        self.assertEqual(len(pb.known_for(patterns, [KIND])), 3)

    def test_how_often_a_kind_had_something_to_find_counts_investigations_only_and_only_the_last_days(self):
        seen = [observation("a" * 12, fate="request"), observation("b" * 12, fate="person"), observation("c" * 12, fate="none"), observation("d" * 12, fate="dropped"),
                observation("e" * 12, fate="held"), observation("f" * 12, fate="request", source="1" * 12), observation("0" * 12, fate="request", at="2026-01-01T10:00:00Z")]
        self.assertEqual(pb.rates(seen, "2026-12-01T00:00:00Z"), {KIND: (3, 5)})
        self.assertEqual(pb.rates([], NOW), {})

    def test_what_a_read_of_a_kind_is_worth_is_its_cost_times_how_often_something_was_found_and_a_kind_with_no_record_has_the_rate_of_a_coin(self):
        for seen in (None, (0, 0), (1, 2)):
            self.assertEqual(pb.worth(100.0, seen), 50.0, seen)
        self.assertAlmostEqual(pb.worth(100.0, (0, 10)), 100 / 12)
        self.assertAlmostEqual(pb.worth(100.0, (9, 10)), 100 * 10 / 12)

    def test_the_follow_ups_are_the_kinds_with_the_most_and_the_words_of_each_resource(self):
        follow = [observation("a" * 12, "unsure", ("price",), "person"), observation("b" * 12, "unsure", ("history", "price"), "person"),
                  pb.observe(None, resource_hash="c" * 12, kind="contoso.compute/racks", source="i", at=NOW, run_id="r", verdict="unsure", missing=("price",), fate="held")]
        self.assertEqual(pb.followup_kinds(follow), [KIND, "contoso.compute/racks"])
        self.assertEqual(pb.followup_words(follow), {"a" * 12: ("price",), "b" * 12: ("history", "price"), "c" * 12: ("price",)})
        broken = ObservationRecord(obs_id="not-a-hash-i", kind=KIND, source="i", at=NOW, verdict="unsure", missing=("price",), fate="person")
        self.assertEqual(pb.followup_words([broken]), {})


if __name__ == "__main__":
    unittest.main()

"""The page "What Meternaut has learned" (cases/web/learned.py, docs/proposals/34-playbook.md): the scoreboard, the patterns with what code made of them, the buttons that only the owner has and the
preferences. Every kind, property and name in this file is invented."""
import unittest

from support import APP_ROOT  # noqa: F401  (puts the app on the path)
from test_web_support import MAYA, NOW, OPS, OWNER, STRANGER, SUB, TINO, VM, XSS, XSS_ESCAPED, Console, FailingStore, at, make_case, snapshot

from cases import playbook as pb
from cases.memory_store import MemoryStore
from cases.models import ADVISOR, InvestigationRecord, ObservationRecord, PatternRecord, PolicyRecord

KIND = "contoso.compute/rigs"
IDLE = {"on": "metric", "name": "Requests", "stat": "total", "days": 30, "op": "le", "value": 0}
SMALL = {"on": "property", "name": "sku.capacity", "op": "lt", "value": 3}
SHADOW, ACTIVE, POLICY = "a" * 12, "b" * 12, "c" * 12
PATH = "/ops/learned"
OTHER_VM = VM.replace("oversized-vm-1", "oversized-vm-2")
THIRD_VM = VM.replace("oversized-vm-1", "oversized-vm-3")


def pattern(ident=SHADOW, **more):
    base = dict(pattern_id=ident, kind=KIND, basis="no-usage", proposal="delete", when=pb.parse_conditions([IDLE, SMALL]), status="shadow", proposed_at=at(days=-5), updated_at=at(days=-1),
                replayed=12, hits=3, fixture_seen=2, fixture_hits=2, confirmed=("fixture",))
    base.update(more)
    return PatternRecord(**base)


def active(ident=ACTIVE, **more):
    return pattern(ident, **{"status": "active", "activated_by": "Olga", "activated_at": at(days=-3), "updated_at": at(days=-2), **more})


def tiles(reply):
    return {li.find("p", class_="k").text(): (li.find("p", class_="v").text(), li.find("p", class_="n").text()) for li in reply.main.find_all("li") if "kpi" in li.classes()}


def form_of(reply, action, ident):
    return next(f for f in reply.forms() if f.action.endswith(action) and ident in (f.fields.get("pattern"), f.fields.get("policy")))


class WhatThePageShows(unittest.TestCase):
    def setUp(self):
        self.console = Console()

    def test_with_nothing_learned_it_says_so_and_still_lists_what_the_app_was_given(self):
        reply = self.console.get(PATH, oid=OPS)
        self.assertEqual((reply.status, reply.headings(1), reply.problems), (200, ["What Meternaut has learned"], []))
        self.assertIn("No pattern is recorded.", reply.content)
        self.assertIn("No preference is recorded.", reply.content)
        self.assertEqual([r["Check"] for r in reply.table("given").rows], ["orphan-private-endpoint", "orphan-managed-disk", "orphan-public-ip", "load-balancer-without-backends",
                                                                         "empty-app-service-plan", "stopped-vm"])
        self.assertIn("Checks that a person wrote. The scoreboard counts none of them as learned.", reply.content)
        self.assertEqual(reply.forms(), [], "a person with the role ops reads and decides nothing")
        self.assertEqual(tiles(reply), {"Learned patterns": ("0", "0 in use, 0 not in use, 0 stopped. 0 confirmed by an independent check."),
                                        "Advisor items that Meternaut's own checks found": ("0 of 0", "Items about one resource. A purchase is about a subscription and is not counted."),
                                        "What the second review said": ("0 resources", "none yet. 0 not sure and said what was missing."),
                                        "What an investigation costs": ("no run", "No investigation is recorded.")})

    def test_what_advisor_names_that_meternaut_did_not_find_is_listed_by_kind_with_the_most_missed_first(self):
        store = self.console.store
        plan = f"/subscriptions/{SUB}/resourceGroups/rg-one/providers/Microsoft.Web/serverfarms/plan-1"
        for case in (make_case(case_id="adv1", resource_id=VM, resource_type="microsoft.compute/virtualmachines", detector=ADVISOR, saving_usd_month=10.0, cost_usd_30d=10.0),
                     make_case(case_id="own1", resource_id=VM, resource_type="microsoft.compute/virtualmachines", detector="investigation"),
                     make_case(case_id="adv2", resource_id=OTHER_VM, resource_type="microsoft.compute/virtualmachines", detector=ADVISOR, saving_usd_month=20.0, cost_usd_30d=20.0),
                     make_case(case_id="adv5", resource_id=OTHER_VM, resource_type="microsoft.compute/virtualmachines", detector=ADVISOR, saving_usd_month=20.0, cost_usd_30d=20.0),
                     make_case(case_id="adv6", resource_id=plan, resource_type="microsoft.web/serverfarms", detector=ADVISOR, saving_usd_month=15.0, cost_usd_30d=15.0),
                     make_case(case_id="adv3", resource_id=f"/subscriptions/{SUB}", resource_type="microsoft.subscriptions/subscriptions", detector=ADVISOR)):
            store.case_put(case)
        rows = self.console.get(PATH, oid=OPS).table("advisor-gap").rows
        self.assertEqual([(r["Advisor names"], r["Meternaut found it too"], r["Meternaut did not"], r["Advisor's estimate for those that Meternaut did not"]) for r in rows],
                         [("2", "1", "1", "about $240 a year"), ("1", "0", "1", "about $180 a year")])
        self.assertIn("microsoft.compute/virtualmachines", rows[0]["Kind of resource"])
        self.assertIn("microsoft.web/serverfarms", rows[1]["Kind of resource"])

    def test_with_no_item_of_advisor_the_page_says_so(self):
        reply = self.console.get(PATH, oid=OPS)
        self.assertIn("Advisor names no resource with a cost recommendation that Meternaut has read.", reply.content)
        self.assertFalse(reply.has_table("advisor-gap"))

    def test_the_scoreboard_counts_the_records_and_nothing_else(self):
        store = self.console.store
        store.pattern_put(active())
        store.pattern_put(pattern())
        store.pattern_put(pattern("d" * 12, status="retired", retired_by="owner", confirmed=()))
        for case in (make_case(case_id="adv1", resource_id=VM, detector=ADVISOR), make_case(case_id="own1", resource_id=VM.upper(), detector="investigation"),
                     make_case(case_id="adv2", resource_id=OTHER_VM, detector=ADVISOR), make_case(case_id="old1", resource_id=OTHER_VM, detector="orphan-managed-disk"),
                     make_case(case_id="adv3", resource_id=f"/subscriptions/{SUB}", detector=ADVISOR), make_case(case_id="adv4", resource_id=THIRD_VM, detector=ADVISOR)):
            store.case_put(case)
        store.observation_put(pb.observe(None, resource_hash="e" * 12, kind=KIND, source="i", at=at(hours=-2), run_id="r1", verdict="unsure", missing=("price",), fate="person"))
        store.observation_put(pb.observe(None, resource_hash="f" * 12, kind=KIND, source="i", at=at(hours=-2), run_id="r1", verdict="agree", fate="request"))
        store.investigation_put(InvestigationRecord(run_id="r1", at=at(days=-1), tokens=400_000))
        store.investigation_put(InvestigationRecord(run_id="r0", at=at(days=-2), tokens=0))
        reply = self.console.get(PATH, oid=OPS)
        self.assertEqual(tiles(reply), {"Learned patterns": ("1", "1 in use, 1 not in use, 1 stopped. 2 confirmed by an independent check."),
                                        "Advisor items that Meternaut's own checks found": ("2 of 3", "Items about one resource. A purchase is about a subscription and is not counted."),
                                        "What the second review said": ("2 resources", "agree 1, unsure 1. 1 not sure and said what was missing."),
                                        "What an investigation costs": ("about $2.00", "Estimated from the tokens of 1 investigation at $5 for a million.")})
        self.assertEqual([r["Findings made"] for r in reply.table("given").rows], ["0", "1", "0", "0", "0", "0"], "an Advisor item and an investigation are not checks that the app was given")

    def test_every_pattern_is_shown_with_its_conditions_what_code_made_of_it_and_what_became_of_its_requests(self):
        self.console.store.pattern_put(pattern(requests=3, approved=1, declined={"still-needed": 1, "policy": 1}, undone=1, measured=1, predicted_usd_month=10.0, measured_usd_month=7.5, used_at=at(hours=-5)))
        reply = self.console.get(PATH, oid=OPS)
        (row,) = reply.table("patterns").rows
        self.assertIn("contoso.compute/rigs", row["Pattern"])
        self.assertIn("When the total of the metric Requests over 30 days is at most 0; the property sku.capacity is below 3. Delete the resource.", row["Pattern"])
        self.assertTrue(row["State"].startswith("Checked on the estate. Stated by an AI. Stated "), row["State"])
        self.assertEqual(row["On the estate"], "Fits 3 of the 12 resources that it was checked on. Fits 2 of 2 planted. Confirmed by a planted resource.")
        self.assertEqual(row["Requests and savings"], "3 made, 1 approved, declined: not our policy 1, still needed 1, 1 undone. Cost Management showed $7.50 a month for 1 change, against $10.00 predicted.")
        self.assertNotIn("Not used yet", row["Last used"])
        self.assertEqual(row["Decide"], "", "a person with the role ops reads and decides nothing")

    def test_what_code_found_with_a_pattern_in_use_is_shown_with_the_day_of_the_run(self):
        self.console.store.pattern_put(active(applied=3, applied_at=at(hours=-4), used_at=at(hours=-4)))
        self.console.store.pattern_put(active("e" * 12, applied=1, applied_at=at(hours=-4), used_at=at(hours=-4)))
        used = [r["Last used"] for r in self.console.get(PATH, oid=OPS).table("patterns").rows]
        self.assertEqual(sorted(v.split("Code applied it and found ")[1] for v in used), ["1 resource.", "3 resources."])

    def test_a_pattern_that_went_in_use_by_itself_says_so_and_one_that_the_owner_turned_on_says_who(self):
        self.console.store.pattern_put(active("a" * 12, activated_by=pb.BY_DEFAULT))
        self.console.store.pattern_put(active("b" * 12, activated_by="Olga"))
        reply = self.console.get(PATH, oid=OPS)
        self.assertEqual(sorted(r["State"].split(" Stated ")[0] for r in reply.table("patterns").rows), ["In use, on by default.", "In use, turned on by Olga."])
        self.assertTrue(all("In use since " in r["State"] for r in reply.table("patterns").rows))

    def test_a_pattern_that_fits_every_resource_it_was_checked_on_says_that_it_does_not_tell_them_apart_and_the_others_do_not(self):
        self.console.store.pattern_put(pattern("c" * 12, replayed=98, hits=98, fixture_seen=0, fixture_hits=0, confirmed=(), updated_at=at(hours=-1)))
        self.console.store.pattern_put(pattern("d" * 12, updated_at=at(hours=-2)))
        first, second = self.console.get(PATH, oid=OPS).table("patterns").rows
        self.assertIn("Fits 98 of the 98 resources that it was checked on. It fits every one, so it does not tell one from another.", first["On the estate"])
        self.assertNotIn("does not tell one from another", second["On the estate"])

    def test_the_words_of_the_page_say_what_goes_in_use_by_itself_and_what_stop_and_delete_do(self):
        content = self.console.get(PATH, oid=OPS).content
        self.assertIn("A pattern goes in use by itself once code has checked it on the estate, and you can stop it.", content)
        self.assertIn("A pattern that code sent back to you does not go in use by itself: you can use it.", content)
        self.assertIn("A pattern that fits every one of the resources that it was checked on does not tell one from another: its counts say so, and you decide what that is worth.", content)
        self.assertIn("Stop keeps a pattern stopped: an AI that states it again does not turn it on. Delete removes it: an AI that states it again makes a new pattern, which goes in use by itself.", content)

    def test_a_pattern_that_nothing_was_made_of_says_what_is_not_there_yet(self):
        self.console.store.pattern_put(pattern(status="proposed", replayed=0, hits=0, fixture_seen=0, fixture_hits=0, confirmed=()))
        (row,) = self.console.get(PATH, oid=OPS).table("patterns").rows
        self.assertEqual((row["On the estate"], row["Requests and savings"], row["Last used"]),
                         ("Not checked on the estate yet. Not confirmed by an independent check.", "No request. No saving measured.", "Not used yet"))

    def test_the_state_says_who_stopped_a_pattern_and_why_a_pattern_was_sent_back(self):
        self.console.store.pattern_put(pattern("1" * 12, status="retired", retired_by="owner", updated_at=at(hours=-1)))
        self.console.store.pattern_put(pattern("2" * 12, status="retired", retired_by="expired", updated_at=at(hours=-2)))
        self.console.store.pattern_put(pattern("3" * 12, status="shadow", flag="undone", updated_at=at(hours=-3)))
        states = [r["State"].split(" Stated ")[0] for r in self.console.get(PATH, oid=OPS).table("patterns").rows]
        self.assertEqual(states, ["Stopped by you.", "Stopped after it expired.", "Checked on the estate. Sent back to you: a change that it led to was undone."])

    def test_a_preference_is_shown_with_the_words_of_its_scope(self):
        self.console.store.policy_put(PolicyRecord(policy_id=POLICY, scope="advisor-cost", count=2, by="Olga", at=at(days=-1)))
        self.console.store.policy_put(PolicyRecord(policy_id="d" * 12, scope="microsoft.compute/disks", count=1, by="Olga", at=at(days=-3)))
        rows = self.console.get(PATH, oid=OPS).table("policies").rows
        self.assertEqual([(r["About"], r["Answers"]) for r in rows], [("A cost recommendation of Azure Advisor", "2"), ("microsoft.compute/disks", "1")])


class WhoMayDecide(unittest.TestCase):
    def setUp(self):
        self.console = Console()
        self.console.store.pattern_put(pattern())
        self.console.store.pattern_put(active())
        self.console.store.policy_put(PolicyRecord(policy_id=POLICY, scope="advisor-cost", count=2, by="Olga", at=at(days=-1)))

    def test_the_page_is_for_ops_and_owner_and_only_the_owner_has_buttons(self):
        for who, status in ((TINO, 200), (OPS, 200), (OWNER, 200), (MAYA, 403), (STRANGER, 403)):
            with self.subTest(who=who):
                self.assertEqual(self.console.get(PATH, oid=who).status, status)
        self.assertEqual(self.console.get(PATH, oid=OPS).forms(), [])
        reply = self.console.get(PATH, oid=OWNER)
        self.assertEqual([(f.action.rsplit("/", 1)[1], f.fields["pattern"][0] if "pattern" in f.fields else "policy") for f in reply.forms()],
                         [("use", "a"), ("delete", "a"), ("stop", "b"), ("delete", "b"), ("forget", "policy")])
        self.assertEqual(len({f.fields["nonce"] for f in reply.forms()}), 1, "one token for the page, so that a page makes one record of a token")

    def test_a_button_says_what_it_does_and_the_one_that_deletes_is_the_red_one(self):
        reply = self.console.get(PATH, oid=OWNER)
        labels = {b.text(): b.classes() for b in reply.root.find_all("button")}
        self.assertEqual(labels, {"Use this pattern": ["primary"], "Stop using this pattern": ["secondary"], "Delete this pattern": ["destroy"], "Delete this preference": ["destroy"]})

    def test_the_pages_forms_are_refused_to_everybody_but_the_owner_and_a_refusal_does_not_use_up_the_token(self):
        token = self.console.store.nonce_new(OWNER, "learned")
        for path, fields in (("/use", {"pattern": SHADOW}), ("/stop", {"pattern": ACTIVE}), ("/delete", {"pattern": SHADOW}), ("/forget", {"policy": POLICY})):
            for who in (OPS, MAYA, STRANGER):
                with self.subTest(path=path, who=who):
                    before = snapshot(self.console.store)
                    self.assertEqual(self.console.post(PATH + path, {"nonce": token, **fields}, oid=who).status, 403)
                    self.assertEqual(snapshot(self.console.store), before)
        self.assertTrue(self.console.store.nonce_use(token, OWNER, "learned"), "the refusals did not use up the token")
        self.assertEqual(self.console.post(PATH, {}, oid=OWNER).status, 405)
        self.assertEqual(self.console.get(PATH + "/use", oid=OWNER).status, 405)


class WhatTheButtonsDo(unittest.TestCase):
    def setUp(self):
        self.console = Console()
        self.console.store.pattern_put(pattern())
        self.console.store.pattern_put(active())
        self.console.store.policy_put(PolicyRecord(policy_id=POLICY, scope="advisor-cost", count=2, by="Olga", at=at(days=-1)))

    def page(self, who=OWNER):
        return self.console.get(PATH, oid=who)

    def test_use_makes_a_pattern_run_as_code_with_the_name_of_the_owner_and_the_form_is_used_once(self):
        form = form_of(self.page(), "/use", SHADOW)
        reply = self.console.submit(form, "Use this pattern", oid=OWNER)
        self.assertEqual(reply.status, 200)
        self.assertIn("Pattern in use", reply.content)
        self.assertIn("Olga said that this pattern may run as code.", reply.content)
        kept = self.console.store.pattern_get(SHADOW)
        self.assertEqual((kept.status, kept.activated_by, kept.activated_at, kept.flag), ("active", "Olga", at(), ""))
        self.assertTrue(reply.has_button("Stop using this pattern"))
        self.assertEqual(self.console.submit(form, "Use this pattern", oid=OWNER).status, 403, "a form is used once")

    def test_use_on_a_pattern_that_is_in_use_already_changes_nothing(self):
        form = form_of(self.page(), "/use", SHADOW)
        self.console.store.pattern_put(active(SHADOW))
        before = self.console.store.pattern_get(SHADOW)
        reply = self.console.submit(form, "Use this pattern", oid=OWNER)
        self.assertEqual(reply.status, 200)
        self.assertIn("Already in use", reply.content)
        self.assertEqual(self.console.store.pattern_get(SHADOW), before)

    def test_stop_keeps_the_pattern_and_what_was_counted_for_it_and_it_may_be_used_again(self):
        reply = self.console.submit(form_of(self.page(), "/stop", ACTIVE), "Stop using this pattern", oid=OWNER)
        self.assertIn("Pattern stopped", reply.content)
        self.assertIn("Olga stopped this pattern.", reply.content)
        kept = self.console.store.pattern_get(ACTIVE)
        self.assertEqual((kept.status, kept.retired_by, kept.retired_at, kept.hits), ("retired", "owner", at(), 3))
        again = self.console.submit(form_of(self.page(), "/use", ACTIVE), "Use this pattern", oid=OWNER)
        self.assertIn("Pattern in use", again.content)
        self.assertEqual(self.console.store.pattern_get(ACTIVE).status, "active")

    def test_stop_on_a_pattern_that_is_stopped_already_changes_nothing(self):
        form = form_of(self.page(), "/stop", ACTIVE)
        self.console.store.pattern_put(pb.stop(active(), at(hours=-1)))
        before = self.console.store.pattern_get(ACTIVE)
        self.assertIn("Already stopped", self.console.submit(form, "Stop using this pattern", oid=OWNER).content)
        self.assertEqual(self.console.store.pattern_get(ACTIVE), before)

    def test_delete_removes_the_pattern_for_good_and_leaves_the_others(self):
        reply = self.console.submit(form_of(self.page(), "/delete", SHADOW), "Delete this pattern", oid=OWNER)
        self.assertIn("Pattern deleted", reply.content)
        self.assertIsNone(self.console.store.pattern_get(SHADOW))
        self.assertEqual([p.pattern_id for p in self.console.store.patterns_all()], [ACTIVE])
        self.assertEqual(len(reply.table("patterns").rows), 1)

    def test_forget_removes_a_preference_and_leaves_what_it_rests_on(self):
        reply = self.console.submit(form_of(self.page(), "/forget", POLICY), "Delete this preference", oid=OWNER)
        self.assertIn("Preference deleted", reply.content)
        self.assertEqual(self.console.store.policies_all(), [])
        self.assertIn("No preference is recorded.", reply.content)

    def test_a_form_without_a_token_with_the_token_of_another_form_or_with_a_wrong_id_is_refused(self):
        before = snapshot(self.console.store)
        other = self.console.store.nonce_new(OWNER, "pause")
        for fields in ({"pattern": SHADOW}, {"nonce": "not-a-token", "pattern": SHADOW}, {"nonce": other, "pattern": SHADOW}):
            with self.subTest(fields=fields):
                reply = self.console.post(PATH + "/delete", fields, oid=OWNER)
                self.assertEqual(reply.status, 403)
        stranger_token = self.console.store.nonce_new(TINO, "learned")
        self.assertEqual(self.console.post(PATH + "/delete", {"nonce": stranger_token, "pattern": SHADOW}, oid=OWNER).status, 403, "a token is for the person who was shown the page")
        self.assertEqual(snapshot(self.console.store), before)

    def test_an_id_that_is_not_an_id_is_refused_and_an_id_that_is_not_there_is_not_found(self):
        for bad in ("", "../x", "A" * 12, "a" * 11, "a" * 13, XSS):
            with self.subTest(bad=bad):
                reply = self.console.post(PATH + "/use", {"nonce": self.console.store.nonce_new(OWNER, "learned"), "pattern": bad}, oid=OWNER)
                self.assertEqual(reply.status, 400)
        for path in ("/use", "/stop"):
            reply = self.console.post(PATH + path, {"nonce": self.console.store.nonce_new(OWNER, "learned"), "pattern": "9" * 12}, oid=OWNER)
            self.assertEqual((reply.status, reply.headings(1)), (404, ["The pattern was not found"]))
        self.assertEqual(self.console.post(PATH + "/forget", {"nonce": self.console.store.nonce_new(OWNER, "learned"), "policy": "x"}, oid=OWNER).status, 400)

    def test_a_store_that_cannot_be_written_or_read_is_said_plainly(self):
        for fail, path, fields, status, title in ((("pattern_put",), "/use", {"pattern": SHADOW}, 503, "The pattern was not changed"),
                                                  (("pattern_put",), "/stop", {"pattern": ACTIVE}, 503, "The pattern was not changed"),
                                                  (("pattern_delete",), "/delete", {"pattern": SHADOW}, 503, "The pattern was not deleted"),
                                                  (("policy_delete",), "/forget", {"policy": POLICY}, 503, "The preference was not deleted"),
                                                  (("pattern_get",), "/use", {"pattern": SHADOW}, 503, "The pattern cannot be read")):
            with self.subTest(fail=fail, path=path):
                console = Console(store=FailingStore(fail=fail, clock=lambda: NOW))
                MemoryStore.pattern_put(console.store, pattern())  # past the failing calls: the pattern is there, and the store fails when the page asks for it
                MemoryStore.pattern_put(console.store, active())
                console.store.policy_put(PolicyRecord(policy_id=POLICY, scope="advisor-cost", count=1))
                reply = console.post(PATH + path, {"nonce": console.store.nonce_new(OWNER, "learned"), **fields}, oid=OWNER)
                self.assertEqual((reply.status, reply.headings(1)), (status, [title]))

    def test_a_page_whose_records_cannot_be_read_says_so_and_still_shows_the_rest(self):
        console = Console(store=FailingStore(fail={"patterns_all", "policies_all"}, clock=lambda: NOW))
        reply = console.get(PATH, oid=OWNER)
        self.assertEqual(reply.status, 200)
        self.assertIn("The patterns cannot be read now.", reply.content)
        self.assertIn("The preferences cannot be read now.", reply.content)
        self.assertEqual(len(reply.table("given").rows), 6)
        self.assertEqual(reply.forms(), [])


class WhatItShowsOfTheEstate(unittest.TestCase):
    def test_no_text_of_a_record_is_taken_for_markup_and_no_name_of_an_estate_is_on_the_page(self):
        console = Console()
        hostile = pattern(kind=XSS, basis=XSS, proposal=XSS, when=({"on": "property", "name": XSS, "op": "eq", "value": XSS}, {"on": "metric"}, {}, {"on": "property", "name": "x", "op": ["lt"], "value": 1}),
                          status=XSS, flag=XSS, confirmed=(XSS,), activated_by=XSS, retired_by=XSS, declined={XSS: 1}, proposed_at=XSS, used_at=XSS, source=XSS)
        console.store.pattern_put(hostile)
        console.store.pattern_put(active(kind=XSS))
        console.store.policy_put(PolicyRecord(policy_id=POLICY, scope=XSS, count=1, by=XSS, at=XSS))
        console.store.case_put(make_case(case_id="adv1", resource_id=VM, resource_name=XSS, resource_type=XSS, detector=ADVISOR))
        reply = console.get(PATH, oid=OWNER)
        self.assertEqual(reply.status, 200)
        text = reply.text
        self.assertNotIn(XSS, text)
        self.assertIn(XSS_ESCAPED, text, "the text of a record is shown, as text")
        self.assertEqual([node.tag for node in reply.root.walk() if node.tag in ("script", "img")], [], "and no record makes an element")
        for estate in (SUB, "oversized-vm", "team-apps-rg", "planted-disk"):
            self.assertNotIn(estate, text, estate)
        self.assertEqual(reply.problems, [])


if __name__ == "__main__":
    unittest.main()

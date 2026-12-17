import datetime as dt
import json
import logging
import unittest
import unittest.mock

from cases import http, loop_config, notify, people as people_mod, store as store_module
from cases.memory_store import MemoryStore, stamp
from cases.models import MailRecord, SettingsRecord, StoreError, SwitchRecord
from cases.store import TableStore, table_calls

from test_letters import make_action, make_case, make_plan, make_run
from test_store import ACCOUNT, FakeTables

TINO = "aaaaaaaa-1111-4222-8333-444444444444"
OPS = "22222222-3333-4444-5555-666666666666"
NO_MAIL = "33333333-4444-5555-6666-777777777777"
STRANGER = "44444444-5555-6666-7777-888888888888"
SENDER = "meternaut-ai@example.com"
TUESDAY = dt.datetime(2026, 11, 3, 10, 0, 0, tzinfo=dt.timezone.utc)
ENV = {
    "STORE_ACCOUNT_NAME": "stexample", "CHANGE_SCOPES": "bbbbbbbb-2222-4333-9444-555555555555/rg-meternaut",
    "CONSOLE_HOST": "func.example.net", "MAIL_SENDER": SENDER,
    "CONSOLE_PEOPLE": json.dumps([
        {"oid": TINO, "name": "Tino", "roles": ["owner", "approver", "ops"], "mail": "tino@example.com"},
        {"oid": OPS, "name": "Ops", "roles": ["ops"], "mail": "ops@example.com"},
        {"oid": NO_MAIL, "name": "Nomail", "roles": ["approver"]},
    ]),
}


def plan(**changes):
    return make_plan(**{"approvers": (TINO,), **changes})


class Clock:
    def __init__(self, now=TUESDAY):
        self.now = now

    def __call__(self):
        return self.now


class Graph:
    """Graph's sendMail: it remembers what it was given and answers 202."""

    def __init__(self):
        self.sent = []

    def __call__(self, method, url, headers, data, timeout):
        self.sent.append((url, json.loads(data.decode("utf-8"))["message"]))
        return 202, {}, b""

    def to(self):
        return [m["toRecipients"][0]["emailAddress"]["address"] for _, m in self.sent]

    def subjects(self):
        return [m["subject"] for _, m in self.sent]


class Fixture:
    def __init__(self, store=None, transport=None):
        self.clock, self.graph = Clock(), Graph()
        self.store = store or MemoryStore(self.clock)
        self.people = people_mod.load(ENV)
        settings = loop_config.load(ENV)
        self.on_plan, self.on_action, self.on_run = notify.hooks(
            ENV, settings, self.store, self.people, lambda resource: "tok", lambda text: text, transport=transport or self.graph, sleep=lambda s: None,
            monotonic=lambda: 0.0, clock=self.clock)

    def records(self, oid=TINO):
        return [(m.kind, m.status, m.plan_id) for m in sorted(self.store.mails, key=lambda m: m.mail_id) if m.oid == oid]


class AboutAPlan(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()

    def test_the_first_plan_brings_the_first_contact_and_the_approval_and_the_next_only_the_approval(self):
        self.f.on_plan(plan(), make_case())
        self.assertEqual(sorted(k for k, _, _ in self.f.records()), ["approval", "first_contact"])
        self.f.on_plan(plan(plan_id="p2", case_id="c2"), make_case(case_id="c2"))
        self.assertEqual(sorted((k, p) for k, _, p in self.f.records()), [("approval", "p1a2b3c4d5"), ("approval", "p2"), ("first_contact", None)])
        self.assertEqual(self.f.graph.to(), ["tino@example.com"] * 3)

    def test_the_same_plan_is_never_written_about_twice(self):
        self.f.on_plan(plan(), make_case())
        self.f.on_plan(plan(), make_case())
        self.assertEqual(len(self.f.graph.sent), 2)

    def test_only_an_approver_of_the_plan_who_is_listed_and_has_an_address_is_written_to(self):
        self.f.on_plan(plan(approvers=(TINO, NO_MAIL, STRANGER)), make_case())
        self.assertEqual(self.f.graph.to(), ["tino@example.com", "tino@example.com"])
        self.assertEqual(self.f.records(NO_MAIL), [])
        self.assertEqual(self.f.records(STRANGER), [])

    def test_a_person_who_is_not_an_approver_of_the_plan_gets_nothing_even_when_listed(self):
        self.f.on_plan(plan(approvers=(OPS,)), make_case())
        self.assertEqual(self.f.graph.to(), ["ops@example.com", "ops@example.com"])
        self.assertEqual(self.f.records(TINO), [])

    def test_a_plan_that_only_asks_whether_a_finding_is_worth_acting_on_gets_no_letter_of_its_own(self):
        self.f.on_plan(plan(plan_id="adv1", family="advise", approval_class="R1"), make_case(status="needs_human"))
        self.assertEqual(self.f.graph.sent, [])
        self.assertEqual(self.f.records(), [])

    def test_the_first_contact_links_to_the_first_request_and_names_the_one_person_who_answers_for_meternaut(self):
        self.f.on_plan(plan(), make_case())
        first = next(m for _, m in self.f.graph.sent if m["subject"].endswith("will write to you"))
        self.assertIn('href="https://func.example.net/ok/p1a2b3c4d5"', first["body"]["content"])
        self.assertIn("Ops (ops@example.com) answers for Meternaut.", first["body"]["content"])
        self.assertNotIn("Talk to a person", first["body"]["content"])
        self.assertNotIn("mailto:", first["body"]["content"])
        self.assertIn("You decide on a web page.", first["body"]["content"], "the first letter goes before a request that may be advice or a change: what it says is true of both")
        self.assertNotIn("I never change anything on my own.", first["body"]["content"])
        self.assertNotIn("I change nothing myself", first["body"]["content"])

    def test_the_subject_holds_no_resource_name_and_the_link_is_the_console(self):
        made = plan()
        self.f.on_plan(made, make_case())
        for subject in self.f.graph.subjects():
            self.assertTrue(subject.startswith("[Meternaut]"))
            self.assertNotIn(made.resource_name, subject)
        approval = next(m for _, m in self.f.graph.sent if "ok/" in m["body"]["content"])
        self.assertIn(f"https://func.example.net/ok/{made.plan_id}", approval["body"]["content"])

    def test_a_pulled_messages_switch_holds_every_letter_and_the_record_says_so(self):
        self.f.store.switch_put(SwitchRecord(name="messages", paused=True, by=TINO, at="2026-11-03T09:00:00Z"))
        self.f.on_plan(plan(), make_case())
        self.assertEqual(self.f.graph.sent, [])
        self.assertEqual({s for _, s, _ in self.f.records()}, {"held"})

    def test_a_held_letter_is_offered_again_after_the_wait_and_not_before(self):
        self.f.store.switch_put(SwitchRecord(name="messages", paused=True, by=TINO, at="2026-11-03T09:00:00Z"))
        made = plan()
        self.f.on_plan(made, make_case())
        self.f.store.switch_put(SwitchRecord(name="messages", paused=False))
        self.f.on_plan(made, make_case())
        self.assertEqual(len(self.f.graph.sent), 0, "the last try was a moment ago")
        self.f.clock.now += dt.timedelta(minutes=notify.RETRY_MINUTES)
        self.f.on_plan(made, make_case())
        self.assertEqual(sorted(k for k in (m.kind for m in self.f.store.mails if m.status == "sent")), ["approval", "first_contact"])
        self.assertEqual(len(self.f.graph.sent), 2)
        self.f.clock.now += dt.timedelta(hours=1)
        self.f.on_plan(made, make_case())
        self.assertEqual(len(self.f.graph.sent), 2, "what was sent is never sent again")

    def test_a_letter_that_keeps_failing_is_given_up_after_the_tries_and_each_try_leaves_a_record(self):
        def refuse(method, url, headers, data, timeout):
            return 403, {}, b'{"error":{"code":"ErrorAccessDenied","message":"no"}}'

        f = Fixture(transport=refuse)
        made = plan()
        for _ in range(notify.MAX_TRIES + 5):
            f.on_plan(made, make_case())
            f.clock.now += dt.timedelta(minutes=notify.RETRY_MINUTES)
        tries = [m for m in f.store.mails if m.kind == "approval"]
        self.assertEqual((len(tries), {m.status for m in tries}), (notify.MAX_TRIES, {"failed"}))
        self.assertEqual(len([m for m in f.store.mails if m.kind == "first_contact"]), notify.MAX_TRIES)

    def test_a_letter_that_failed_goes_out_when_the_sender_works_and_then_never_again(self):
        answers = [(403, {}, b'{"error":{"code":"ErrorAccessDenied","message":"no"}}')] * 2

        def flaky(method, url, headers, data, timeout):
            return answers.pop(0) if answers else (202, {}, b"")

        f = Fixture(transport=flaky)
        made = plan()
        f.on_plan(made, make_case())
        self.assertEqual({m.status for m in f.store.mails}, {"failed"})
        f.clock.now += dt.timedelta(minutes=notify.RETRY_MINUTES)
        f.on_plan(made, make_case())
        self.assertEqual({(m.kind, m.status) for m in f.store.mails if m.status == "sent"}, {("first_contact", "sent"), ("approval", "sent")})
        before = len(f.store.mails)
        f.clock.now += dt.timedelta(days=1)
        f.on_plan(made, make_case())
        self.assertEqual(len(f.store.mails), before)


class AboutAChange(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.plan, self.case = plan(), make_case(status="done")

    def test_a_change_that_ran_is_told_once_as_a_notice_and_the_check_once_as_verified(self):
        self.f.on_action(make_action(state="done"), self.plan, self.case)
        self.f.on_action(make_action(state="done"), self.plan, self.case)
        self.assertEqual([k for k, _, _ in self.f.records()], ["notice"])
        self.f.on_action(make_action(state="verified"), self.plan, self.case)
        self.f.on_action(make_action(state="verified"), self.plan, self.case)
        self.assertEqual(sorted(k for k, _, _ in self.f.records()), ["notice", "verified"])
        self.assertEqual(len(self.f.graph.sent), 2)

    def test_a_change_that_failed_is_told_too(self):
        self.f.on_action(make_action(state="failed", result="The resource has a lock."), self.plan, self.case)
        self.assertEqual([k for k, _, _ in self.f.records()], ["notice"])
        self.assertIn("did not run", self.f.graph.subjects()[0])

    def test_a_record_that_is_missing_sends_nothing(self):
        self.f.on_action(make_action(), None, self.case)
        self.f.on_action(make_action(), self.plan, None)
        self.assertEqual(self.f.graph.sent, [])

    def test_the_letters_about_a_change_are_never_held_by_the_weekly_budget(self):
        self.f.store.settings_put(SettingsRecord(oid=TINO, weekly_budget=0))
        self.f.on_action(make_action(state="done"), self.plan, self.case)
        self.f.on_action(make_action(state="verified"), self.plan, self.case)
        self.assertEqual(self.f.graph.to(), ["tino@example.com", "tino@example.com"])

    def unknown(self, hours: float):
        """An action whose result became unknown `hours` before now."""
        return make_action(state="unknown", finished_at=stamp(self.f.clock.now - dt.timedelta(hours=hours)), result="Azure accepted the change and has not shown its end.", verification={})

    def test_a_result_that_is_not_known_is_told_only_when_it_has_stayed_so_and_then_once(self):
        self.f.on_action(self.unknown(notify.UNKNOWN_HOURS - 0.1), self.plan, self.case)
        self.assertEqual((self.f.graph.sent, self.f.store.mails), ([], []), "most results are known within minutes: nothing is said yet, and nothing is written")
        self.f.on_action(self.unknown(notify.UNKNOWN_HOURS), self.plan, self.case)
        self.assertEqual(self.f.records(), [("unsure", "sent", self.plan.plan_id)])
        self.assertEqual(self.f.graph.subjects(), ["[Meternaut] The result of a change to Azure is not known"])
        self.assertIn("its result is not known", self.f.graph.sent[0][1]["body"]["content"])
        self.f.on_action(self.unknown(notify.UNKNOWN_HOURS + 1), self.plan, self.case)
        self.assertEqual(len(self.f.graph.sent), 1, "one letter for one result that is not known")

    def test_the_result_is_still_told_when_it_is_known_later_because_the_letter_before_was_of_its_own_kind(self):
        self.f.on_action(self.unknown(3), self.plan, self.case)
        self.f.on_action(make_action(state="done"), self.plan, self.case)
        self.assertEqual(sorted(k for k, _, _ in self.f.records()), ["notice", "unsure"])
        self.assertEqual(self.f.graph.subjects(), ["[Meternaut] The result of a change to Azure is not known", "[Meternaut] A change to Azure has run"])

    def test_the_letter_about_a_result_that_is_not_known_is_never_held_by_the_weekly_budget_and_goes_to_approvers_only(self):
        self.f.store.settings_put(SettingsRecord(oid=TINO, weekly_budget=0))
        self.f.on_action(self.unknown(3), plan(approvers=(TINO, STRANGER, NO_MAIL)), self.case)
        self.assertEqual(self.f.graph.to(), ["tino@example.com"])
        self.assertEqual((self.f.records(STRANGER), self.f.records(NO_MAIL)), ([], []))


class AboutTheWeeklyDesk(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.f.store.case_put(make_case(status="proposed"))
        self.f.store.plan_put(plan(expires_at="2026-12-01T09:30:00Z"))  # one request waits for the owner

    def digests(self, oid=TINO):
        return [r for r in self.f.records(oid) if r[0] == "digest"]

    def test_the_desk_goes_to_the_approver_or_owner_with_an_address_on_the_desk_day_only(self):
        self.f.on_run(make_run())
        self.assertEqual(len(self.digests()), 1)
        self.assertEqual(self.f.records(OPS), [], "a person who is neither an approver nor an owner gets no desk")
        self.assertEqual(self.f.records(NO_MAIL), [])

    def test_not_on_another_day(self):
        self.f.clock.now = TUESDAY + dt.timedelta(days=2)
        self.f.on_run(make_run())
        self.assertEqual(self.f.graph.sent, [])

    def test_only_once_in_a_week_and_again_the_week_after(self):
        self.f.on_run(make_run())
        self.f.on_run(make_run())
        self.assertEqual(len(self.digests()), 1)
        self.f.clock.now = TUESDAY + dt.timedelta(days=7)
        self.f.on_run(make_run())
        self.assertEqual(len(self.digests()), 2)

    def test_a_person_chooses_the_day(self):
        self.f.store.settings_put(SettingsRecord(oid=TINO, desk_day=4))
        self.f.on_run(make_run())
        self.assertEqual(self.digests(), [])
        self.f.clock.now = TUESDAY + dt.timedelta(days=2)
        self.f.on_run(make_run())
        self.assertEqual(len(self.digests()), 1)

    def test_the_desk_says_what_waits_with_one_link_and_names_no_resource_in_its_subject(self):
        self.f.on_run(make_run())
        (subject,) = self.f.graph.subjects()
        self.assertEqual(subject, "[Meternaut] 1 decision waits for you")
        (_, message) = self.f.graph.sent[0]
        self.assertIn("https://func.example.net/ok/p1a2b3c4d5", message["body"]["content"])
        self.assertEqual(message["body"]["content"].count("https://"), 1)

    def test_nothing_is_written_when_nothing_waits_for_the_person(self):
        quiet = Fixture()
        quiet.on_run(make_run())
        self.assertEqual(quiet.graph.sent, [])
        self.assertEqual(quiet.records(), [], "no record either: the desk was not due, it had nothing to say")

    def test_a_request_that_waits_for_somebody_else_is_not_in_the_desk_of_this_person(self):
        other = Fixture()
        other.store.case_put(make_case(status="proposed"))
        other.store.plan_put(plan(approvers=(OPS,), expires_at="2026-12-01T09:30:00Z"))
        other.on_run(make_run())
        self.assertEqual(other.graph.sent, [])

    def test_a_request_that_is_answered_does_not_wait_and_an_old_end_time_closes_nothing(self):
        closed = Fixture()
        closed.store.case_put(make_case(status="proposed"))
        closed.store.plan_put(plan(state="declined"))
        closed.on_run(make_run())
        self.assertEqual(closed.graph.sent, [])
        old = Fixture()
        old.store.case_put(make_case(status="proposed"))
        old.store.plan_put(plan(expires_at="2026-11-03T09:00:00Z"))
        old.on_run(make_run())
        self.assertEqual(len(old.graph.sent), 1, "an open request waits however old it is")

    def test_a_request_that_only_asks_whether_it_is_worth_acting_on_has_no_letter_of_its_own_and_is_in_the_desk(self):
        advice = plan(plan_id="adv1", case_id="c2", family="advise", approval_class="R1", resource_name="disk-two", expires_at="2026-12-01T09:30:00Z")
        self.f.store.case_put(make_case(case_id="c2", status="needs_human", resource_name="disk-two"))
        self.f.store.plan_put(advice)
        self.f.on_plan(advice, make_case(case_id="c2", status="needs_human", resource_name="disk-two"))
        self.assertEqual(self.f.graph.sent, [], "advice is not urgent: no letter, and no first contact either")
        self.f.on_run(make_run())
        (subject,) = self.f.graph.subjects()
        self.assertEqual(subject, "[Meternaut] 2 decisions wait for you")
        self.assertIn("disk-two", self.f.graph.sent[0][1]["body"]["content"])


class WhenARecordHoldsMoreThanAThousandRows(unittest.TestCase):
    """The 16th of December: a count that read the oldest thousand rows of a person's record never saw the rows that were written last, so what was sent was sent again, every minute."""

    def table_fixture(self, kind="alert"):
        service = FakeTables()  # it answers as the table service does: the first rows in the order of their keys
        client = http.Client(table_calls(ACCOUNT), str, transport=service.transport, sleep=lambda s: None, monotonic=lambda: 0.0)
        f = Fixture(store=TableStore(client, lambda resource: "tok", ACCOUNT, clock=lambda: TUESDAY))
        for n in range(1100):  # earlier records of the person, whose keys come before the ones that are written now
            f.store.mail_put(MailRecord(f"j{n:05d}", TINO, kind, "[Meternaut] x", stamp(TUESDAY - dt.timedelta(days=2) + dt.timedelta(seconds=n)), "held", f"old{n}", "old"))
        return f

    def test_a_letter_that_was_sent_is_not_sent_again_and_other_rows_do_not_make_the_record_too_long_to_read(self):
        f = self.table_fixture()
        with unittest.mock.patch.object(store_module, "MAIL_PAGES", 1):  # a cap of a thousand rows: the rows of another kind are no part of what a letter is about
            for _ in range(10):
                f.on_plan(plan(), make_case())
        self.assertEqual(len(f.graph.sent), 2, "the first contact and the approval, once")

    def test_a_record_that_cannot_be_read_whole_holds_the_letter_and_writes_nothing(self):
        f = self.table_fixture("approval")
        with unittest.mock.patch.object(store_module, "MAIL_PAGES", 1):  # a cap of a thousand rows: the real one is ten thousand
            with self.assertLogs("meternaut.notify", level=logging.ERROR):
                f.on_plan(plan(), make_case())
        self.assertEqual([subject.endswith("will write to you") for subject in f.graph.subjects()], [True], "the introduction has a record of its own that can be read; the approval has not")
        self.assertEqual(len(f.store.mails_since(TINO, "2000-01-01T00:00:00Z", ("approval",))), 1100, "and nothing was written about it")

    def test_a_person_whose_record_cannot_be_read_does_not_stop_the_letters_of_the_others(self):
        class OneBroken(MemoryStore):
            def mails_since(self, oid, since, kinds=()):
                if oid == TINO:
                    raise StoreError("longer than the app reads")
                return super().mails_since(oid, since, kinds)
        f = Fixture(store=OneBroken(Clock()))
        with self.assertLogs("meternaut.notify", level=logging.ERROR):
            f.on_plan(plan(approvers=(TINO, OPS)), make_case())
        self.assertEqual(sorted(set(f.graph.to())), ["ops@example.com"])
        self.assertEqual(len(f.graph.sent), 2)
        done = make_action(state="done", finished_at="2026-11-03T09:00:00Z")
        before = len(f.graph.sent)
        with self.assertLogs("meternaut.notify", level=logging.ERROR):
            f.on_action(done, plan(approvers=(TINO, OPS)), make_case())
        self.assertEqual(sorted(set(f.graph.to()[before:])), ["ops@example.com"], "the same for the letter about a change")


class WhenSomethingFails(unittest.TestCase):
    class Broken(MemoryStore):
        def mails_since(self, oid, since, kinds=()):
            raise RuntimeError("the store cannot be read")

    def test_no_hook_raises_and_the_failure_is_logged(self):
        f = Fixture(store=self.Broken(Clock()))
        with self.assertLogs("meternaut.notify", level=logging.ERROR) as logged:
            f.on_plan(plan(), make_case())
            f.on_action(make_action(), plan(), make_case())
            f.on_run(make_run())
        self.assertEqual(len(logged.output), 3)
        self.assertEqual(f.graph.sent, [])

    def test_a_refusal_by_graph_is_recorded_as_failed_and_the_loop_goes_on(self):
        f = Fixture()

        def refuse(method, url, headers, data, timeout):
            return 403, {}, b'{"error":{"code":"ErrorAccessDenied","message":"no"}}'

        f2 = Fixture.__new__(Fixture)
        f2.clock, f2.graph = f.clock, refuse
        f2.store = MemoryStore(f.clock)
        f2.people = f.people
        f2.on_plan, f2.on_action, f2.on_run = notify.hooks(ENV, loop_config.load(ENV), f2.store, f2.people, lambda resource: "tok", lambda text: text, transport=refuse,
                                                           sleep=lambda s: None, monotonic=lambda: 0.0, clock=f.clock)
        f2.on_plan(plan(), make_case())
        self.assertEqual({s for _, s, _ in f2.records()}, {"failed"})


if __name__ == "__main__":
    unittest.main()

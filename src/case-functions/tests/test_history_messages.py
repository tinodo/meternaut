import unittest

from test_store import ACCOUNT, FakeTables
from test_web_pages import spans
from test_web_support import MAYA, NOW, TINO, Console, FailingStore, at

from cases import offers
from cases.http import Client
from cases.mail import BUDGET_FREE_KINDS, ESCALATION_KINDS
from cases.models import MailRecord
from cases.store import TableStore, table_calls
from cases.web import history


def mail(number: int, kind: str, when: str, status: str = "sent", oid: str = TINO) -> MailRecord:
    return MailRecord(mail_id=f"m{number:05d}", oid=oid, kind=kind, subject="[Meternaut] x", sent_at=when, status=status)


class TheMessagesSentToAPerson(unittest.TestCase):
    """The History says, for each day, how many messages were sent to the person and of which kinds, so that a message that repeats shows there at once."""

    def setUp(self):
        self.console = Console()

    def put(self, *records: MailRecord) -> None:
        for record in records:
            self.console.store.mail_put(record)

    def feed(self, oid: str = TINO):
        reply = self.console.get("/history", oid=oid)
        lists = [[tuple((spans(li) + ["", ""])[:3]) for li in ul.find_all("li")] for ul in reply.main.find_all("ul", class_="recent")]
        return reply, dict(zip(reply.headings(2), lists))

    def test_a_day_has_one_line_that_counts_its_messages_by_kind_the_most_first(self):
        self.put(mail(1, "escalation-weekly", at(days=-1, hours=-3)), mail(2, "escalation-weekly", at(days=-1, hours=-2)), mail(3, "advice-card", at(days=-1, hours=-1)),
                 mail(4, "approval", at(days=-2)))
        _, feed = self.feed()
        self.assertEqual(feed["Wednesday 4 November"], [("Message", "3 messages sent to you", "2 weekly letters, 1 card about a finding.")])
        self.assertEqual(feed["Tuesday 3 November"], [("Message", "1 message sent to you", "1 letter about a request.")])

    def test_only_a_message_that_was_sent_is_counted_and_a_card_that_closes_or_is_posted_is_none(self):
        self.put(mail(1, "approval", at(hours=-5), "held"), mail(2, "approval", at(hours=-4), "failed"), mail(3, "approval", at(hours=-3), "refused"),
                 mail(4, offers.CLOSED, at(hours=-2)), mail(5, offers.POSTED, at(hours=-1), "posted"))
        reply, feed = self.feed()
        self.assertEqual(reply.status, 200)
        self.assertNotRegex(reply.main.text(), r"\d+ messages? sent to you")
        self.assertEqual(feed, {})
        self.put(mail(6, "approval", at(minutes=-30)))
        reply, feed = self.feed()
        self.assertEqual(reply.status, 200)
        self.assertEqual(feed["Thursday 5 November"], [("Message", "1 message sent to you", "1 letter about a request.")])

    def test_a_person_reads_the_messages_that_were_sent_to_them_and_nobody_elses(self):
        self.put(mail(1, "digest", at(hours=-3)), mail(2, "digest", at(hours=-2), oid=MAYA), mail(3, "digest", at(hours=-1), oid=MAYA))
        self.assertEqual(self.feed(TINO)[1]["Thursday 5 November"], [("Message", "1 message sent to you", "1 letter that lists decisions.")])
        self.assertEqual(self.feed(MAYA)[1]["Thursday 5 November"], [("Message", "2 messages sent to you", "2 letters that list decisions.")])

    def test_a_message_that_repeats_shows_as_its_count_on_the_day(self):
        self.put(*[mail(n, "escalation-weekly", at(hours=-2, seconds=n)) for n in range(108)])
        _, feed = self.feed()
        self.assertEqual(feed["Thursday 5 November"], [("Message", "108 messages sent to you", "108 weekly letters.")])

    def test_only_the_last_30_days_are_read(self):
        self.put(mail(1, "approval", at(days=-31)), mail(2, "approval", at(days=-29)))
        _, feed = self.feed()
        self.assertEqual(feed, {"Wednesday 7 October": [("Message", "1 message sent to you", "1 letter about a request.")]})

    def test_messages_that_cannot_be_read_are_said_and_the_rest_of_the_history_stays(self):
        console = Console(store=FailingStore(fail={"mails_since"}, clock=lambda: NOW))
        console.seed()
        reply = console.get("/history")
        self.assertEqual(reply.status, 200)
        self.assertIn("Part of the history cannot be read", reply.content)
        self.assertNotRegex(reply.content, r"\d+ messages? sent to you")
        self.assertIn(("Search", "1 new finding", ""), [tuple((spans(li) + ["", ""])[:3]) for li in reply.main.find_all("li")])

    def test_every_kind_that_meternaut_sends_has_its_words_and_a_card_that_closes_has_none(self):
        sends = {*BUDGET_FREE_KINDS, *ESCALATION_KINDS, *(kind for kind in offers.CARD_KINDS if kind != offers.CLOSED)}
        self.assertEqual(sends - set(history.MESSAGES), set())
        self.assertEqual({offers.CLOSED, offers.POSTED} & set(history.MESSAGES), set())
        for singular, plural in history.MESSAGES.values():
            self.assertNotEqual(singular, plural)


class TheMessagesReadThroughTheTableService(unittest.TestCase):
    """The History reads the messages through the table store. The fake of the service refuses a filter of more than 15 comparisons, as the real one does: the first read of the History named all 14 kinds, was
    16 comparisons with the person and the time, and the real service would have answered 400 and the page would have said that part of the History cannot be read."""

    def test_the_history_says_the_messages_that_the_service_gave_and_no_notice_that_part_of_it_cannot_be_read(self):
        service = FakeTables()
        client = Client(table_calls(ACCOUNT), lambda text: text, transport=service.transport, sleep=lambda s: None, monotonic=lambda: 0.0)
        store = TableStore(client, lambda resource: "token-value", ACCOUNT, clock=lambda: NOW)
        console = Console(store=store)
        for record in (mail(1, "escalation-weekly", at(hours=-3)), mail(2, "advice-card", at(hours=-2)), mail(3, "advice-card", at(hours=-1), "held"), mail(4, offers.CLOSED, at(minutes=-30))):
            store.mail_put(record)
        reply = console.get("/history")
        self.assertEqual(reply.status, 200)
        self.assertNotIn("Part of the history cannot be read", reply.content)
        lines = [tuple((spans(li) + ["", ""])[:3]) for li in reply.main.find_all("li")]
        self.assertIn(("Message", "2 messages sent to you", "1 card about a finding, 1 weekly letter."), lines)


if __name__ == "__main__":
    unittest.main()

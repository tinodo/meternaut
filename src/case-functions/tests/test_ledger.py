"""What the AI checked and learned (cases/ledger.py): the story of a finding in plain rows, in the order that it happened, which the brief holds (`Brief.ledger`) and the Details of the page show.

Everything is invented: the records are those of test_escalation and test_letters.
"""
import datetime as dt
import unittest
from dataclasses import replace

import support  # noqa: F401  (puts the app on the path)
from cases import brief as brief_mod
from cases.brief import ADVISOR_KEY
from cases.memory_store import stamp
from cases.models import FOLLOWED, REOFFERED, DecisionRecord

from test_escalation import START, advice
from test_letters import make_action, make_case

OID = "aaaaaaaa-1111-4222-8333-444444444444"
DOUBT = "A disconnected connection does not show that the endpoint is no longer needed."


def ledger_of(case, plan=None, decisions=(), action=None):
    return brief_mod.build_brief(case, plan, action, decisions, now=START + dt.timedelta(days=9)).ledger


def answered_case(**changes):
    values = dict(case_id="c1", detector="investigation", status="acknowledged", plan_id="p1", recommendation="investigate", confidence=0.4, runs_seen=2, first_seen_at=stamp(START),
                  objections=(DOUBT,), learned={"past": {"n": 4, "approved": 3, "enough": True, "ratio": 0.75, "boomerangs": 0}})
    values.update(changes)
    return make_case(**values)


def answered_plan(**preconditions):
    return advice("p1", "c1", state="consumed", preconditions={"family": "advise", **preconditions})


class TheRowsOfTheLedger(unittest.TestCase):
    def test_an_answered_request_reads_in_the_order_that_things_happened_and_only_the_doubt_is_a_models_text(self):
        case, plan = answered_case(), answered_plan(**{FOLLOWED: {"state": "there", "since": "2026-11-02", "checked": "2026-11-09"}, REOFFERED: "p2"})
        decisions = [DecisionRecord("p1", OID, "Maya", "approve", stamp(START + dt.timedelta(days=1)), plan.code, note="PRIVATE-NOTE")]
        found = ledger_of(case, plan, decisions)
        self.assertEqual([row.label for row in found], ["Found", "Read", "Concluded", "Objection of the second review", "Asked", "Answered", "What followed", "What followed", "Recorded"])
        by_label = {row.label: row for row in found}
        self.assertEqual(by_label["Found"].text, "The investigation found it while it looked over the estate. It has been found in 2 searches.")
        self.assertEqual((by_label["Found"].when, by_label["Answered"].text), (stamp(START), "Maya said that it is worth acting on."))
        self.assertEqual([row.label for row in found if row.ai], ["Objection of the second review"])
        self.assertEqual(by_label["Objection of the second review"].text, DOUBT)
        self.assertTrue(by_label["Concluded"].text.startswith("The first review recommended to look closer."), by_label["Concluded"].text)
        followed = [row.text for row in found if row.label == "What followed"]
        self.assertEqual(followed[0], "On 9 November 2026, the resource was still in Azure.")
        self.assertEqual(followed[1], "A request to approve the change was made.")
        self.assertIn("No independent comparison of a later decision has been made, so no change in what Meternaut decides is shown.", by_label["Recorded"].text)
        self.assertNotIn("learn", by_label["Recorded"].text.lower(), "the page says nothing of learning in its lines: the claim is not proved")
        self.assertNotIn("PRIVATE-NOTE", " ".join(row.text for row in found), "a person's note is theirs alone: the ledger is for everyone who reads the request")

    def test_a_step_that_did_not_happen_has_no_row(self):
        case = answered_case(objections=(), learned={}, runs_seen=1)
        asked = advice("p1", "c1", state="open")
        self.assertEqual([row.label for row in ledger_of(case, asked)], ["Found", "Read", "Concluded", "Asked"], "nobody answered, so there is no answer, nothing that followed and nothing recorded")
        self.assertEqual(ledger_of(None), ())
        self.assertEqual([row.label for row in ledger_of(case)], ["Found", "Read", "Concluded"], "no request was made")

    def test_a_request_that_azure_advisor_made_says_that_no_ai_looked_at_it(self):
        case = make_case(detector="advisor-cost", models={}, recommendation="delete", status="proposed", first_seen_at=stamp(START),
                         facts={ADVISOR_KEY: {"n": 1, "usd": 120.0, "rows": [["Reservation", "1 year", "$120"]]}})
        found = ledger_of(case, advice("p1", "c1", state="open"))
        self.assertEqual(found[0].text, "Azure Advisor listed it. No AI looked at it.")
        self.assertEqual([row.label for row in found if row.label in ("Concluded", "Objection of the second review")], [])

    def test_the_words_of_an_answer_to_a_change_and_the_reason_of_a_no_are_said(self):
        case = make_case(status="verified", plan_id="p1", first_seen_at=stamp(START))
        change = advice("p1", "c1", state="consumed", family="delete-disk", preconditions={"family": "delete-disk", "resourceType": "microsoft.compute/disks"})
        done = [DecisionRecord("p1", OID, "Maya", "approve", stamp(START + dt.timedelta(days=1)), change.code)]
        said = ledger_of(case, change, done, make_action())
        self.assertIn("Maya said yes, make the change.", [row.text for row in said if row.label == "Answered"])
        self.assertTrue([row for row in said if row.label == "What followed"], "what became of the change is said, in the words of the brief")
        refused = replace(change, state="declined")
        no = [DecisionRecord("p1", OID, "Maya", "decline", stamp(START + dt.timedelta(days=1)), change.code, reason="handled")]
        declined = ledger_of(case, refused, no)
        self.assertIn("Maya said no, do not make it. The reason: it is already handled.", [row.text for row in declined if row.label == "Answered"])
        self.assertEqual([row.label for row in declined if row.label == "What followed"], [], "the answer says it: a no is not repeated")

    def test_the_answers_are_in_the_order_they_were_given(self):
        case, plan = answered_case(), answered_plan()
        late = DecisionRecord("p1", OID, "Maya", "later", stamp(START + dt.timedelta(days=3)), plan.code)
        early = DecisionRecord("p1", OID, "Maya", "ask", stamp(START + dt.timedelta(days=1)), plan.code, note="who owns it?")
        found = ledger_of(case, plan, [late, early])
        self.assertEqual([row.text for row in found if row.label == "Answered"], ["Maya said something about it.", "Maya said that they will decide later."])


if __name__ == "__main__":
    unittest.main()

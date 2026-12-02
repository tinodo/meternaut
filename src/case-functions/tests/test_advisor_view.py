"""Whether Azure Advisor's list names the resource of a finding that Meternaut made itself (cases/advisor.py view_of and compare), and where that is said: a row of the ledger of a request and the
table "Compared with Azure Advisor" of the savings page.

No test calls Azure. The estate is the invented one of test_advisor_parity. The claim is small: a list names the resource or it does not. A resource that Advisor names is not the same change,
a list that was not read says nothing, and none of it says that Meternaut is better than Advisor.
"""
import unittest

import support  # noqa: F401  (puts the app on the path)
from support import SUBSCRIPTION, disk_row
from test_advisor_parity import DISKS, Watched, estate, rec, the_list
from test_ledger import answered_case, answered_plan, ledger_of
from test_run_loop import GROUP, PLANTED
from test_web_savings import PATH, finding
from test_web_support import SUB, Console, make_case

from cases import advisor
from cases.detectors import ADVISOR
from cases.models import GROUP_FACT

OWN = "orphan-managed-disk"
DAY = "2026-12-02"


def disk(name: str, group: str = "rg-app") -> str:
    return f"/subscriptions/{SUB}/resourceGroups/{group}/providers/Microsoft.Compute/disks/{name}"


class TheViewOfOneFinding(unittest.TestCase):
    def test_a_resource_that_advisors_list_names_is_named_and_one_that_it_does_not_is_none(self):
        case = make_case(resource_id=disk("d1"))
        self.assertEqual(advisor.view_of(case, {disk("d1").lower()}), "named")
        self.assertEqual(advisor.view_of(case, {disk("d2").lower()}), "none")
        self.assertEqual(advisor.view_of(case, set()), "none")

    def test_the_case_of_the_id_does_not_matter_and_a_part_of_an_id_is_not_the_id(self):
        self.assertEqual(advisor.view_of(make_case(resource_id=disk("D1")), {disk("d1").lower()}), "named")
        self.assertEqual(advisor.view_of(make_case(resource_id=disk("d1")), {disk("d1-copy").lower(), disk("d").lower(), f"/subscriptions/{SUB}".lower()}), "none")

    def test_a_finding_about_no_one_resource_cannot_be_compared(self):
        for about in (f"/subscriptions/{SUB}", f"/subscriptions/{SUB}/resourceGroups/rg-app", ""):
            with self.subTest(about=about):
                self.assertEqual(advisor.view_of(make_case(resource_id=about), {about.lower()}), "")

    def test_a_finding_about_several_resources_is_named_when_any_of_them_is_and_none_only_when_the_case_holds_them_all(self):
        ids = [disk(f"d{n}").lower() for n in range(3)]
        whole = make_case(resource_id=ids[0], facts={GROUP_FACT: {"count": 3, "resourceIds": ids}})
        cut = make_case(resource_id=ids[0], facts={GROUP_FACT: {"count": 5, "resourceIds": ids}})
        self.assertEqual((advisor.view_of(whole, {ids[2]}), advisor.view_of(whole, set())), ("named", "none"))
        self.assertEqual((advisor.view_of(cut, {ids[2]}), advisor.view_of(cut, set())), ("named", ""), "of five, the case holds three ids: that none of the three is named does not say that none of the five is")
        self.assertEqual(advisor.view_of(make_case(facts={GROUP_FACT: {"count": 2}}), set()), "", "a group that holds no ids says nothing")


def planted_estate(named: bool):
    """The invented estate with the disk that Meternaut planted itself, which its own check finds. Advisor's list names the disk, or not."""
    lists, _ = the_list()
    tenant = estate(lists)
    row = disk_row("planted-disk-1", GROUP, tags=PLANTED, timeCreated="2026-01-02T10:00:00+00:00")
    if named:
        lists[SUBSCRIPTION][-3] = rec(DISKS, SUBSCRIPTION, 0, annual=18.42, resource=row["id"])
    tenant.graph[OWN] = [row]
    return tenant


def own_case(watched: Watched):
    (case,) = [found for found in watched.store.cases_recent() if found.detector == OWN]
    return case


class TheWatchSetsTheView(unittest.TestCase):
    def test_a_finding_on_a_resource_that_the_list_names_is_named_and_the_day_is_the_day_of_the_watch(self):
        watched = Watched(planted_estate(named=True)).run()
        self.assertEqual(own_case(watched).advisor_view, {"state": "named", "on": watched.clock().strftime("%Y-%m-%d")})

    def test_a_finding_on_a_resource_that_the_list_does_not_name_is_none(self):
        watched = Watched(planted_estate(named=False)).run()
        self.assertEqual(own_case(watched).advisor_view, {"state": "none", "on": watched.clock().strftime("%Y-%m-%d")})

    def test_advisors_own_cases_are_not_compared_with_advisor(self):
        watched = Watched(planted_estate(named=False)).run()
        mine = watched.cases(ADVISOR)
        self.assertTrue(mine)
        self.assertEqual([case.advisor_view for case in mine], [{}] * len(mine))

    def test_the_finding_keeps_its_status_its_time_and_its_words_and_nobody_is_asked_again(self):
        watched = Watched(planted_estate(named=False)).run()
        before = own_case(watched)
        plans = len(watched.store.plans_open())
        watched.clock.advance(days=1)
        watched.run()
        after = own_case(watched)
        self.assertEqual((after.status, after.updated_at, after.runs_seen, after.summary), (before.status, before.updated_at, before.runs_seen, before.summary))
        self.assertEqual(len(watched.store.plans_open()), plans)
        self.assertEqual(after.advisor_view, before.advisor_view, "a list that says the same is not written again, with a day that moves: a case that nobody judged again does not change from one Watch to the next")

    def test_a_list_that_was_not_read_says_nothing_and_never_none(self):
        tenant = planted_estate(named=False)
        watched = Watched(tenant).run()
        first = own_case(watched).advisor_view
        self.assertEqual(first["state"], "none")
        tenant.advisor_of[SUBSCRIPTION] = [rec(DISKS, SUBSCRIPTION, 9, annual=18.42, resource=own_case(watched).resource_id)]  # now the list names it, but this Watch cannot read the list
        tenant.broken = {("advisor", SUBSCRIPTION.lower()): 403}
        watched.clock.advance(days=1)
        watched.run()
        self.assertEqual(own_case(watched).advisor_view, first, "it keeps what the Watch that read the list saw, with the day of that Watch")
        tenant.broken = {}
        watched.clock.advance(days=1)
        watched.run()
        self.assertEqual(own_case(watched).advisor_view, {"state": "named", "on": watched.clock().strftime("%Y-%m-%d")}, "the next Watch that reads it says what it says, with its own day")


class TheLedgerSaysIt(unittest.TestCase):
    def view(self, **view):
        case = answered_case(advisor_view=view)
        return [(row.label, row.text) for row in ledger_of(case, answered_plan()) if row.label == "Compared with Azure Advisor"]

    def test_a_list_that_names_nothing_about_the_resource_says_so_with_its_day(self):
        self.assertEqual(self.view(state="none", on=DAY), [("Compared with Azure Advisor", "On 2 December 2026, Azure Advisor's list named nothing about this resource, and no later reading says otherwise.")])

    def test_a_list_that_names_the_resource_says_that_it_is_not_the_same_change_until_somebody_compares_them(self):
        (row,) = self.view(state="named", on=DAY)
        self.assertEqual(row[1], "On 2 December 2026, Azure Advisor's list also named this resource, and no later reading says otherwise. That does not mean that it suggests the same change: nobody has compared the two.")

    def test_a_finding_that_was_not_compared_has_no_row_and_a_row_is_made_of_nothing_but_a_word_and_a_day_that_code_wrote(self):
        self.assertEqual(self.view(), [])
        self.assertEqual(self.view(state="better", on=DAY), [])
        self.assertEqual(self.view(state="none", on="yesterday"), [])
        self.assertEqual([row.label for row in ledger_of(answered_case(), answered_plan())][:4], ["Found", "Read", "Concluded", "Objection of the second review"])

    def test_the_row_comes_after_what_the_ai_concluded(self):
        labels = [row.label for row in ledger_of(answered_case(advisor_view={"state": "none", "on": DAY}), answered_plan())]
        self.assertEqual(labels[:5], ["Found", "Read", "Concluded", "Compared with Azure Advisor", "Objection of the second review"])


def own(status: str, name: str, monthly: float, **more):
    return finding(status, case_id=f"c-{name}", detector=OWN, resource_id=disk(name), resource_name=name, saving_usd_month=monthly, cost_usd_30d=monthly, **more)


class TheSavingsPageSetsThemAgainstTheList(unittest.TestCase):
    def setUp(self):
        console = Console()
        for case in (own("proposed", "nothing-in-the-list", 20.0, advisor_view={"state": "none", "on": DAY}),
                     own("approved", "in-the-list", 10.0, advisor_view={"state": "named", "on": DAY}),
                     own("needs_human", "not-compared", 5.0),
                     finding("needs_human", case_id="c-advisors-own", resource_id=disk("advisors-own")),
                     own("declined", "said-no", 99.0, advisor_view={"state": "none", "on": DAY})):
            console.store.case_put(case)
        self.reply = console.get(PATH)

    def test_the_findings_of_its_own_are_counted_by_what_the_list_said_and_what_each_could_save(self):
        table = self.reply.table("advisor")
        self.assertEqual(table.headers, ["Meternaut's own findings", "Findings", "Saving a year"])
        expected = [("Advisor's list names nothing about the resource", "1", "Could save about $240 a year"), ("Advisor's list also names the resource", "1", "Could save about $120 a year"),
                    ("Not compared", "1", "Could save about $60 a year")]
        self.assertEqual(len(table.rows), len(expected))
        for row, (name, count, saving) in zip(table.rows, expected):
            with self.subTest(name=name):
                self.assertTrue(row["Meternaut's own findings"].startswith(name), row["Meternaut's own findings"])
                self.assertEqual((row["Findings"], row["Saving a year"]), (count, saving))

    def test_advisors_own_recommendations_and_what_is_not_added_up_are_not_counted(self):
        self.assertEqual(sum(int(row["Findings"]) for row in self.reply.table("advisor").rows), 3, "one of Advisor's own and one that a person declined are not in it")

    def test_it_says_what_the_list_does_not_show_and_not_that_meternaut_is_better(self):
        content = self.reply.content
        self.assertIn("Compared with Azure Advisor", self.reply.headings(2))
        self.assertIn("Azure Advisor is Microsoft's own list of savings.", content)
        self.assertIn("A finding that Advisor's list does not show is not a better finding: that needs the two compared change by change.", content)
        self.assertIn("That is not always the same change: nobody has compared the two.", content)

    def test_the_page_has_none_of_it_when_no_finding_of_its_own_is_counted(self):
        console = Console()
        console.store.case_put(finding("needs_human", case_id="c-advisors-own", resource_id=disk("advisors-own")))
        reply = console.get(PATH)
        self.assertNotIn("Compared with Azure Advisor", reply.content)
        self.assertEqual(reply.status, 200)


if __name__ == "__main__":
    unittest.main()

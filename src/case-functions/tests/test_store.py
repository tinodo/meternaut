import datetime as dt
import functools
import json
import re
import unittest
import unittest.mock
from dataclasses import replace
from urllib.parse import parse_qs, quote, unquote, urlsplit

from support import APP_ROOT  # noqa: F401  (puts the app on the path)

from cases import store as store_module
from cases.http import Client
from cases.memory_store import MemoryStore, stamp
from cases.models import (ActionRecord, CaseRecord, CheckRecord, DecisionRecord, MailRecord, NoteRecord, PlanRecord, RunRecord, SettingsRecord, StoreError, SwitchRecord)
from cases.store import MAX_DATA, MAX_NONCE_DATA, RESOURCE, UPDATE_TRIES, TableStore, table_calls

ACCOUNT = "stexample"
OID = "aaaaaaaa-1111-4222-8333-444444444444"
OTHER = "11111111-2222-3333-4444-555555555555"
T0 = dt.datetime(2026, 11, 5, 9, 0, 0, tzinfo=dt.timezone.utc)


class Clock:
    def __init__(self, start=T0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += dt.timedelta(**kwargs)


@functools.lru_cache(maxsize=None)
def tokens(text: str):
    return tuple(re.findall(r"\(|\)|'(?:[^']|'')*'|[A-Za-z0-9_.-]+", text))  # the same filter is evaluated for every row of a table: it is split once


def evaluate(text: str, row: dict) -> bool:
    """The part of OData's $filter that the store uses: eq ne ge le gt lt, and, or, parentheses, string literals."""
    items = tokens(text)
    position = 0

    def peek():
        return items[position] if position < len(items) else None

    def take():
        nonlocal position
        position += 1
        return items[position - 1]

    def comparison():
        if peek() == "(":
            take()
            value = disjunction()
            assert take() == ")"
            return value
        name, op, literal = take(), take(), take()
        assert literal.startswith("'"), literal
        wanted = literal[1:-1].replace("''", "'")
        have = row.get(name)
        have = "" if have is None else str(have)
        return {"eq": have == wanted, "ne": have != wanted, "ge": have >= wanted, "le": have <= wanted, "gt": have > wanted, "lt": have < wanted}[op]

    def conjunction():
        value = comparison()
        while peek() == "and":
            take()
            value = comparison() and value
        return value

    def disjunction():
        value = conjunction()
        while peek() == "or":
            take()
            value = conjunction() or value
        return value

    result = disjunction()
    assert position == len(items), f"filter not understood: {text}"
    return result


class FakeTables:
    """What the REST API of Azure Tables does for the calls that the store makes."""

    def __init__(self):
        self.tables: dict[str, dict[tuple[str, str], tuple[dict, int]]] = {}
        self.calls: list[tuple[str, str]] = []
        self.headers: list[dict] = []
        self.counter = 0
        self.empty_pages = 0  # how many listings answer with an empty page and a continuation before they answer with rows

    def transport(self, method, url, headers, data, timeout):
        self.calls.append((method, url))
        self.headers.append(dict(headers))
        parts = urlsplit(url)
        path = unquote(parts.path)
        query = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        body = json.loads(data.decode()) if data else None
        if method == "POST" and path == "/Tables":
            if body["TableName"] in self.tables:
                return 409, {}, b'{"odata.error":{"code":"TableAlreadyExists"}}'
            self.tables[body["TableName"]] = {}
            return 204, {}, b""
        entity = re.fullmatch(r"/(\w+)\(PartitionKey='([^']+)',RowKey='([^']+)'\)", path)
        listing = re.fullmatch(r"/(\w+)\(\)", path)
        if method == "POST" and re.fullmatch(r"/\w+", path):
            table = self.tables.get(path[1:])
            if table is None:
                return 404, {}, b'{"odata.error":{"code":"TableNotFound"}}'
            key = (body["PartitionKey"], body["RowKey"])
            if key in table:
                return 409, {}, b'{"odata.error":{"code":"EntityAlreadyExists"}}'
            self.counter += 1
            table[key] = (body, self.counter)
            return 204, {}, b""
        if entity:
            name, pk, rk = entity.groups()
            table = self.tables.get(name)
            if table is None:
                return 404, {}, b'{"odata.error":{"code":"TableNotFound"}}'
            current = table.get((pk, rk))
            if method == "GET":
                if current is None:
                    return 404, {}, b'{"odata.error":{"code":"ResourceNotFound"}}'
                return 200, {"etag": f'W/"{current[1]}"'}, json.dumps(current[0]).encode()
            match = headers.get("If-Match")
            if method == "PUT":
                if match and match != "*" and (current is None or match != f'W/"{current[1]}"'):
                    return (404 if current is None else 412), {}, b""
                if match == "*" and current is None:
                    return 404, {}, b""
                self.counter += 1
                table[(pk, rk)] = (body, self.counter)
                return 204, {}, b""
            if method == "DELETE":
                if current is None:
                    return 404, {}, b""
                if match and match != "*" and match != f'W/"{current[1]}"':
                    return 412, {}, b""
                del table[(pk, rk)]
                return 204, {}, b""
        if method == "GET" and listing:
            table = self.tables.get(listing.group(1))
            if table is None:
                return 404, {}, b'{"odata.error":{"code":"TableNotFound"}}'
            rows = [(key, row) for key, (row, _) in sorted(table.items())]
            if "NextPartitionKey" in query:  # the continuation that the service gave: the rows from that key on, in key order
                rows = [(key, row) for key, row in rows if key >= (query["NextPartitionKey"], query.get("NextRowKey", ""))]
            if "$filter" in query:
                if len(re.findall(r"\b(?:eq|ne|ge|le|gt|lt)\b", re.sub(r"'(?:[^']|'')*'", "", query["$filter"]))) > 15:  # what the service answers to a longer filter
                    return 400, {}, b'{"odata.error":{"code":"InvalidInput","message":{"value":"No more than 15 discrete comparisons are permitted within a $filter string."}}}'
                rows = [(key, row) for key, row in rows if evaluate(query["$filter"], row)]
            if self.empty_pages and rows:  # the service may answer a page with no row and a continuation, when the scan of it ran out of time: the read goes on from the key that it gives
                self.empty_pages -= 1
                return 200, {"x-ms-continuation-nextpartitionkey": rows[0][0][0], "x-ms-continuation-nextrowkey": rows[0][0][1]}, json.dumps({"value": []}).encode()
            top = min(int(query.get("$top", "1000")), 1000)  # a page is 1,000 rows at most, whatever is asked
            page, rest = rows[:top], rows[top:]
            continuation = {"x-ms-continuation-nextpartitionkey": rest[0][0][0], "x-ms-continuation-nextrowkey": rest[0][0][1]} if rest else {}
            return 200, continuation, json.dumps({"value": [row for _, row in page]}).encode()
        return 400, {}, b"{}"


def case(case_id="k1", status="proposed", updated="2026-11-05T08:00:00Z", **extra):
    base = dict(case_id=case_id, resource_id=f"/subscriptions/s/resourceGroups/g/providers/Microsoft.Compute/disks/{case_id}", resource_name=case_id,
                resource_type="microsoft.compute/disks", resource_group="g", subscription_id="s", detector="orphan-managed-disk", run_id="r1", status=status,
                updated_at=updated, first_seen_at=updated)
    base.update(extra)
    return CaseRecord(**base)


def plan(plan_id="p1", state="open", created="2026-11-05T08:00:00Z"):
    return PlanRecord(plan_id=plan_id, case_id="k1", family="delete-disk", resource_id="/r", resource_name="n", resource_group="g", subscription_id="s", code="ABCD1234",
                      title="Delete a disk", what_changes="w", saving_usd_month=1.5, waiting_costs_usd_day=0.05, could_go_wrong="x", undo="none", evidence_level="e",
                      approvers=(OID,), created_at=created, expires_at="2026-11-08T08:00:00Z", state=state)


class StoreContract:
    """What every store must do, whatever it keeps the records in."""

    def make(self):
        raise NotImplementedError

    def setUp(self):
        self.clock = Clock()
        self.store = self.make()

    def test_the_latest_drift_check_is_one_row_that_a_later_check_replaces_and_a_claim_is_written_over_the_check_that_the_caller_saw_and_over_no_other(self):
        self.assertIsNone(self.store.check_latest())
        first = CheckRecord(started_at="2026-11-05T05:10:00Z", trigger="timer", finished_at="2026-11-05T05:10:30Z", tripped=True,
                            results=({"control": "A-LOCK", "layer": "L2", "state": "FAIL", "detail": "x"},))
        second, third = (CheckRecord(started_at=f"2026-11-05T0{n}:00:00Z", trigger="console", by="Tino") for n in (9, 8))
        self.assertFalse(self.store.check_claim(second, "2026-11-05T05:10:00Z"), "there is no check, and the caller saw one")
        self.assertTrue(self.store.check_claim(first, ""))
        self.assertEqual(self.store.check_latest(), first)
        self.assertFalse(self.store.check_claim(second, ""), "somebody claimed since the caller looked")
        self.assertTrue(self.store.check_claim(second, first.started_at))
        self.assertFalse(self.store.check_claim(third, first.started_at))
        self.store.check_put(third)
        self.assertEqual(self.store.check_latest(), third)

    def test_runs_come_newest_first_and_a_later_put_of_the_same_run_replaces_it(self):
        self.store.run_put(RunRecord(run_id="a", trigger="timer", started_at="2026-11-04T05:30:00Z"))
        self.store.run_put(RunRecord(run_id="b", trigger="control", started_at="2026-11-05T05:30:00Z"))
        self.store.run_put(RunRecord(run_id="b", trigger="control", started_at="2026-11-05T05:30:00Z", finished_at="2026-11-05T05:31:00Z", leads=4, cases=3))
        runs = self.store.runs_recent(10)
        self.assertEqual([r.run_id for r in runs], ["b", "a"])
        self.assertEqual((runs[0].leads, runs[0].cases), (4, 3))
        self.assertEqual(len(self.store.runs_recent(1)), 1)

    def test_a_case_is_kept_by_its_id_and_listed_newest_first_and_by_status(self):
        self.store.case_put(case("k1", "proposed", "2026-11-05T08:00:00Z"))
        self.store.case_put(case("k2", "dropped", "2026-11-05T09:00:00Z", summary="s", objections=("a", "b"), guards=("locked",), models={"detective": "m"}, steps=({"step": "x", "ok": True},)))
        self.store.case_put(case("k1", "awaiting_ok", "2026-11-05T10:00:00Z"))
        self.assertEqual([c.case_id for c in self.store.cases_recent()], ["k1", "k2"])
        self.assertEqual([c.case_id for c in self.store.cases_recent(status="dropped")], ["k2"])
        got = self.store.case_get("k2")
        self.assertEqual((got.objections, got.guards, got.models, got.steps), (("a", "b"), ("locked",), {"detective": "m"}, ({"step": "x", "ok": True},)))
        self.assertIsNone(self.store.case_get("missing"))
        self.assertEqual(len(self.store.cases_recent(limit=1)), 1)

    def test_a_case_is_updated_from_what_is_stored_and_the_answer_says_whether_it_was_written(self):
        self.store.case_put(case("k1", "proposed", "2026-11-05T08:00:00Z", summary="first"))
        self.assertTrue(self.store.case_update("k1", lambda kept: replace(kept, cost_series=[1.0] * 30, cost_series_end="2026-11-04")))
        got = self.store.case_get("k1")
        self.assertEqual((got.cost_series, got.cost_series_end, got.status, got.summary), ([1.0] * 30, "2026-11-04", "proposed", "first"), "the rest of the case is as it was")
        self.assertFalse(self.store.case_update("k1", lambda kept: None), "nothing to change: nothing written")
        self.assertEqual(self.store.case_get("k1"), got)
        self.assertFalse(self.store.case_update("missing", lambda kept: replace(kept, status="done")), "a case that is gone is not made again")
        self.assertIsNone(self.store.case_get("missing"))

    def test_every_open_held_and_recent_plan_is_read_however_many_there_are_and_no_list_is_said_to_be_cut(self):
        for n in range(2500):
            self.store.plan_put(plan(f"p{n:04d}"))  # open, in key order: the table service answers the first thousand of them in a page
        for n in range(1200):
            self.store.plan_put(plan(f"h{n:04d}", state="held"))
        self.assertEqual([len(self.store.plans_open()), len(self.store.plans_held()), len(self.store.plans_recent(5000))], [2500, 1200, 2500])
        self.assertEqual(self.store.truncated, {})

    def test_the_index_of_who_a_step_was_delivered_to_is_a_row_for_each_person_and_request_and_one_person_never_sees_the_rows_of_another(self):
        self.assertEqual(self.store.told_get(OID), {})
        self.store.told_put(OID, "p1", "2026-11-05T08:00:00Z")
        self.store.told_put(OID, "p2", "2026-11-05T09:00:00Z")
        self.store.told_put(OID, "p1", "2026-11-06T08:00:00Z")  # a later delivery for the same request is the same row
        self.store.told_put(OTHER, "p1", "2026-11-07T08:00:00Z")
        self.assertEqual(self.store.told_get(OID), {"p1": "2026-11-06T08:00:00Z", "p2": "2026-11-05T09:00:00Z"})
        self.store.told_delete(OID, "p1")
        self.store.told_delete(OID, "p1")  # gone already: nothing happens
        self.assertEqual((self.store.told_get(OID), self.store.told_get(OTHER)), ({"p2": "2026-11-05T09:00:00Z"}, {"p1": "2026-11-07T08:00:00Z"}))

    def test_the_plan_lists_that_are_read_once_in_a_block_are_kept_right_by_the_writes_and_are_the_lists_that_a_fresh_read_gives(self):
        for number, state in enumerate(("open", "approved", "declined", "held", "expired")):
            self.store.plan_put(plan(f"p{number}", state, f"2026-11-05T0{number}:00:00Z"))
        lists = lambda: ([p.plan_id for p in self.store.plans_open()], [p.plan_id for p in self.store.plans_held()], [p.plan_id for p in self.store.plans_recent(10)],
                         [p.plan_id for p in self.store.plans_expired()])
        fresh = lists()
        with self.store.reading():
            self.assertEqual(lists(), fresh)
            self.store.plan_put(plan("p5", "open", "2026-11-05T09:00:00Z"))  # a new request
            self.store.plan_put(plan("p0", "declined", "2026-11-05T00:00:00Z"))  # an answer
            self.store.plan_put(plan("p3", "open", "2026-11-05T03:00:00Z"))  # a held finding that was asked about as any other
            inside = lists()
        self.assertEqual(inside, lists(), "what a block keeps is what a fresh read gives after the same writes")
        self.assertEqual(inside[0], ["p5", "p3", "p1"])

    def test_plans_open_holds_the_open_and_approved_ones(self):
        self.store.plan_put(plan("p1", "open", "2026-11-05T08:00:00Z"))
        self.store.plan_put(plan("p2", "approved", "2026-11-05T09:00:00Z"))
        self.store.plan_put(plan("p3", "consumed", "2026-11-05T10:00:00Z"))
        self.assertEqual([p.plan_id for p in self.store.plans_open()], ["p2", "p1"])
        self.assertEqual([p.plan_id for p in self.store.plans_recent(2)], ["p3", "p2"])
        self.store.plan_put(plan("p1", "declined", "2026-11-05T08:00:00Z"))
        self.assertEqual([p.plan_id for p in self.store.plans_open()], ["p2"])
        self.assertEqual(self.store.plan_get("p1").state, "declined")
        self.assertIsNone(self.store.plan_get("nope"))

    def test_one_decision_for_each_approver_and_plan_and_a_question_is_not_one(self):
        question = DecisionRecord(plan_id="p1", approver_oid=OID, approver_name="A", decision="ask", at="2026-11-05T08:55:00Z", plan_code="ABCD1234", note="why")
        first = DecisionRecord(plan_id="p1", approver_oid=OID, approver_name="A", decision="approve", at="2026-11-05T09:00:00Z", plan_code="ABCD1234")
        again = DecisionRecord(plan_id="p1", approver_oid=OID, approver_name="A", decision="decline", at="2026-11-05T09:05:00Z", plan_code="ABCD1234")
        other = DecisionRecord(plan_id="p1", approver_oid=OTHER, approver_name="B", decision="decline", at="2026-11-05T09:06:00Z", plan_code="ABCD1234")
        self.assertTrue(self.store.decision_put(question))
        self.assertTrue(self.store.decision_put(first))
        self.assertFalse(self.store.decision_put(again))
        self.assertTrue(self.store.decision_put(other))
        self.assertEqual([d.decision for d in self.store.decisions_of_plan("p1")], ["approve", "decline"])
        self.assertEqual([d.approver_oid for d in self.store.decisions_by(OID)], [OID])
        self.assertEqual(self.store.decisions_by(OID)[0].decision, "approve")

    def test_a_confirmation_is_replaced_by_a_new_one_a_decline_or_not_mine_and_never_by_an_approval_or_a_question(self):
        def decision(kind, minute):
            return DecisionRecord(plan_id="p1", approver_oid=OID, approver_name="A", decision=kind, at=f"2026-11-05T09:{minute:02d}:00Z", plan_code="ABCD1234", plan_digest="d" * 64)
        self.assertTrue(self.store.decision_put(decision("confirm", 0)))
        for kind in ("approve", "ask", "later"):
            self.assertFalse(self.store.decision_put(decision(kind, 5)), f"{kind} would take the place of the confirmation of the person who is the first of two")
        self.assertEqual([d.decision for d in self.store.decisions_of_plan("p1")], ["confirm"])
        self.assertTrue(self.store.decision_put(decision("confirm", 10)), "a confirmation of the plan as it is now takes the place of the one of the plan as it was")
        self.assertTrue(self.store.decision_put(decision("not_mine", 15)))
        self.assertFalse(self.store.decision_put(decision("confirm", 20)), "a final answer stays")
        self.store.decision_put(replace(decision("confirm", 0), plan_id="p2"))
        self.assertTrue(self.store.decision_put(replace(decision("decline", 5), plan_id="p2")))
        self.assertEqual([(d.decision, d.at) for d in self.store.decisions_of_plan("p2")], [("decline", "2026-11-05T09:05:00Z")])

    def test_the_rule_of_two_people_is_off_until_it_is_saved_and_is_kept_with_who_saved_it_and_when(self):
        from cases.models import TwoPeopleRule
        self.assertEqual(self.store.rule_get(), TwoPeopleRule())
        self.assertFalse(self.store.rule_get().on)
        rule = TwoPeopleRule(min_usd_month=250.5, families=("delete-disk", "stop-vm"), by="Tino", at="2026-11-05T09:00:00Z")
        self.store.rule_put(rule)
        self.assertEqual(self.store.rule_get(), rule)
        self.assertTrue(self.store.rule_get().on)
        self.store.rule_put(TwoPeopleRule(by="Tino", at="2026-11-05T10:00:00Z"))
        self.assertEqual((self.store.rule_get().on, self.store.rule_get().by), (False, "Tino"))
        self.assertEqual(self.store.settings_get(OID), SettingsRecord(oid=OID), "no person's settings changed")
        self.assertEqual(self.store.settings_get("rule-two-people"), SettingsRecord(oid="rule-two-people"), "the rule is not the settings of a person")

    def test_a_later_is_replaced_by_the_next_answer_and_a_decline_keeps_its_reason(self):
        later = DecisionRecord(plan_id="p1", approver_oid=OID, approver_name="A", decision="later", at="2026-11-05T08:55:00Z", plan_code="ABCD1234")
        decline = DecisionRecord(plan_id="p1", approver_oid=OID, approver_name="A", decision="decline", at="2026-11-05T09:00:00Z", plan_code="ABCD1234", reason="handled")
        approve = replace(decline, decision="approve", reason="", at="2026-11-05T09:05:00Z")
        self.assertTrue(self.store.decision_put(later))
        self.assertTrue(self.store.decision_put(decline), "a later is replaced by the next answer of the same person")
        self.assertFalse(self.store.decision_put(approve), "and a final answer is not")
        (kept,) = self.store.decisions_of_plan("p1")
        self.assertEqual((kept.decision, kept.reason, kept.at), ("decline", "handled", "2026-11-05T09:00:00Z"))

    def test_a_case_keeps_the_owner_lines_that_were_looked_up_and_the_status_acknowledged(self):
        owner = {"tagOwner": "Team Apps", "createdBy": "someone@example.com", "createdAt": "2026-09-30T08:00:00Z", "lookedUp": True}
        self.store.case_put(case("k7", "acknowledged", owner=owner))
        self.store.case_put(case("k8", "proposed"))
        got = self.store.case_get("k7")
        self.assertEqual((got.status, got.owner), ("acknowledged", owner))
        self.assertEqual(self.store.case_get("k8").owner, {}, "a case that nobody looked up has no owner lines")
        self.assertEqual([c.case_id for c in self.store.cases_recent(status="acknowledged")], ["k7"])

    def test_a_case_keeps_its_daily_cost_and_the_day_it_ends_on_and_a_case_without_them_has_none(self):
        series = [round(0.25 * n, 2) for n in range(30)]
        self.store.case_put(case("k9", "awaiting_ok", cost_series=series, cost_series_end="2026-11-03"))
        self.store.case_put(case("k10", "awaiting_ok"))
        got = self.store.case_get("k9")
        self.assertEqual((got.cost_series, got.cost_series_end), (series, "2026-11-03"))
        self.assertEqual((self.store.case_get("k10").cost_series, self.store.case_get("k10").cost_series_end), (None, None))

    def test_a_case_keeps_its_daily_use_with_its_gaps_the_day_it_ends_on_and_its_kind_and_a_case_without_them_has_none(self):
        series = [None, 0.0, 1.5] * 9 + [None, 2.5, 123456789012.3456]
        self.store.case_put(case("k11", "awaiting_ok", use_series=series, use_series_end="2026-11-03", use_kind="vm-cpu"))
        self.store.case_put(case("k12", "awaiting_ok"))
        got = self.store.case_get("k11")
        self.assertEqual((got.use_series, got.use_series_end, got.use_kind), (series, "2026-11-03", "vm-cpu"))
        self.assertEqual([i for i, value in enumerate(got.use_series) if value is None][:3], [0, 3, 6], "a gap stays a gap and never becomes a zero")
        self.assertEqual(got.use_series[1], 0.0)
        bare = self.store.case_get("k12")
        self.assertEqual((bare.use_series, bare.use_series_end, bare.use_kind), (None, None, None))

    def test_an_advise_plan_is_kept_and_listed_like_any_other_plan(self):
        advice = replace(plan("p5"), family="advise", approval_class="R1", preconditions={"family": "advise", "caseStatus": "needs_human"})
        self.store.plan_put(advice)
        self.assertEqual(self.store.plan_get("p5"), advice)
        self.assertEqual([p.plan_id for p in self.store.plans_open()], ["p5"])

    def test_an_action_per_plan(self):
        self.assertIsNone(self.store.action_get("p1"))
        self.store.action_put(ActionRecord(plan_id="p1", case_id="k1", family="delete-disk", resource_id="/r", state="queued", queued_at="2026-11-05T09:00:00Z"))
        self.store.action_put(ActionRecord(plan_id="p1", case_id="k1", family="delete-disk", resource_id="/r", state="done", queued_at="2026-11-05T09:00:00Z",
                                           verification={"gone": True}))
        self.assertEqual(self.store.action_get("p1").state, "done")
        self.assertEqual(self.store.action_get("p1").verification, {"gone": True})
        self.assertEqual([a.plan_id for a in self.store.actions_recent()], ["p1"])

    def test_the_action_of_a_plan_is_claimed_once_and_released_only_while_it_has_not_started(self):
        queued = ActionRecord(plan_id="p9", case_id="k1", family="delete-disk", resource_id="/r", state="queued", queued_at="2026-11-05T09:00:00Z")
        rival = ActionRecord(plan_id="p9", case_id="k1", family="delete-disk", resource_id="/r", state="queued", queued_at="2026-11-05T09:00:01Z", correlation_id="rival")
        self.assertTrue(self.store.action_claim(queued))
        self.assertFalse(self.store.action_claim(rival), "the second claim of the same plan loses")
        self.assertEqual(self.store.action_get("p9"), queued, "and changes nothing")
        self.store.action_release("p9")
        self.assertIsNone(self.store.action_get("p9"))
        self.assertTrue(self.store.action_claim(rival), "a released claim can be made again")
        self.store.action_put(ActionRecord(plan_id="p9", case_id="k1", family="delete-disk", resource_id="/r", state="running", queued_at="2026-11-05T09:00:01Z",
                                           started_at="2026-11-05T09:00:05Z"))
        self.store.action_release("p9")
        self.assertEqual(self.store.action_get("p9").state, "running", "an action that has started is never released")
        self.store.action_release("nothing-here")
        self.assertFalse(self.store.action_claim(queued))

    def test_a_withdrawn_action_is_taken_over_by_the_next_claim_and_no_other_action_is(self):
        def action(state, correlation, **more):
            return ActionRecord(plan_id="p8", case_id="k1", family="delete-disk", resource_id="/r", state=state, queued_at="2026-11-05T09:00:00Z", correlation_id=correlation, **more)

        withdrawn = action("withdrawn", "first", started_at="2026-11-05T09:00:05Z", finished_at="2026-11-05T09:00:06Z", result="a check refused the change")
        second, third = action("queued", "second"), action("queued", "third")
        self.store.action_put(withdrawn)
        self.assertTrue(self.store.action_claim(second), "the change was refused before anything was written: the next approval may claim the action again")
        self.assertEqual(self.store.action_get("p8"), second)
        self.assertFalse(self.store.action_claim(third), "a claim that is not withdrawn is the claim of an approval that is going on")
        self.assertEqual(self.store.action_get("p8"), second)
        for state in ("running", "done", "failed", "unknown", "verified"):
            self.store.action_put(action(state, state))
            self.assertFalse(self.store.action_claim(third), state)
            self.assertEqual(self.store.action_get("p8").state, state)

    def test_the_approval_of_a_person_can_be_released_and_nothing_else_of_what_people_said_is(self):
        def decision(kind, who, minute):
            return DecisionRecord(plan_id="p7", approver_oid=who, approver_name="A", decision=kind, at=f"2026-11-05T09:{minute:02d}:00Z", plan_code="ABCD1234", plan_digest="d" * 64)

        self.store.decision_put(decision("confirm", OTHER, 0))
        self.store.decision_put(decision("approve", OID, 5))
        self.store.decision_release("p7", OTHER)
        self.assertEqual([(d.approver_oid, d.decision) for d in self.store.decisions_of_plan("p7")], [(OTHER, "confirm"), (OID, "approve")], "a confirmation is not an approval, and stays")
        self.store.decision_release("p7", OID)
        self.assertEqual([(d.approver_oid, d.decision) for d in self.store.decisions_of_plan("p7")], [(OTHER, "confirm")], "only the approval of this person went")
        self.assertTrue(self.store.decision_put(decision("approve", OID, 10)), "the person can approve once more, as if the first approval had not been given")
        self.store.decision_release("p7", "nobody-at-all")
        self.store.decision_release("no-plan", OID)
        self.assertEqual(len(self.store.decisions_of_plan("p7")), 2)

    def test_switches_start_released_and_keep_what_was_set(self):
        self.assertEqual([s.paused for s in self.store.switches()], [False, False, False, False])
        self.store.switch_put(SwitchRecord(name="changes", paused=True, by=OID, at="2026-11-05T09:00:00Z", reason="drill"))
        self.assertTrue(self.store.switch_get("changes").paused)
        self.assertFalse(self.store.switch_get("all").paused)
        with self.assertRaises((StoreError, ValueError)):
            self.store.switch_get("nothing")

    def test_settings_default_save_and_delete(self):
        self.assertEqual(self.store.settings_get(OID), SettingsRecord(oid=OID))
        changed = SettingsRecord(oid=OID, channel="desk", weekly_budget=1, working_days=(1, 3), mutes=("digest",), paused_until="2026-12-01")
        self.store.settings_put(changed)
        self.assertEqual(self.store.settings_get(OID), changed)
        self.store.settings_delete(OID)
        self.assertEqual(self.store.settings_get(OID), SettingsRecord(oid=OID))

    def test_notes_and_the_do_not_touch_marks_that_have_not_expired(self):
        rid = "/subscriptions/s/resourceGroups/G/providers/Microsoft.Compute/disks/d"
        live = NoteRecord(note_id="n1", oid=OID, kind="do_not_touch", text="keep", scope_resource_id=rid, created_at="2026-11-05T08:00:00Z", expires_at="2026-12-05T08:00:00Z")
        old = NoteRecord(note_id="n2", oid=OID, kind="do_not_touch", text="old", scope_resource_id="/x", created_at="2026-10-01T08:00:00Z", expires_at="2026-11-01T08:00:00Z")
        plain = NoteRecord(note_id="n3", oid=OID, kind="note", text="hi", scope_resource_id="/y", created_at="2026-11-05T07:00:00Z", expires_at="2026-12-05T08:00:00Z")
        for note in (live, old, plain):
            self.store.note_put(note)
        self.assertEqual([n.note_id for n in self.store.notes_of(OID)], ["n1", "n3", "n2"])
        self.assertEqual(self.store.notes_of(OTHER), [])
        self.assertEqual(self.store.do_not_touch(), {rid.lower()})
        self.store.note_delete(OID, "n1")
        self.assertEqual(self.store.do_not_touch(), set())

    def test_a_one_time_token_works_once_for_its_person_and_purpose_and_expires(self):
        token = self.store.nonce_new(OID, "plan-1", 60)
        self.assertFalse(self.store.nonce_use(token, OTHER, "plan-1"))
        self.assertFalse(self.store.nonce_use(token, OID, "plan-2"))
        self.assertTrue(self.store.nonce_use(token, OID, "plan-1"))
        self.assertFalse(self.store.nonce_use(token, OID, "plan-1"))
        late = self.store.nonce_new(OID, "plan-1", 60)
        self.clock.advance(seconds=61)
        self.assertFalse(self.store.nonce_use(late, OID, "plan-1"))
        self.assertFalse(self.store.nonce_use("not-a-token", OID, "plan-1"))
        self.assertFalse(self.store.nonce_use("", OID, "plan-1"))

    def test_a_one_time_token_can_hold_data_that_is_given_back_once_to_the_same_person_and_purpose(self):
        data = json.dumps({"verifier": "v" * 43, "nonce": "n" * 22})
        token = self.store.nonce_new(OID, "signin:p1", 600, data)
        self.assertIsNone(self.store.nonce_take(token, OTHER, "signin:p1"), "another person gets nothing, and the token stays for the right one")
        self.assertIsNone(self.store.nonce_take(token, OID, "signin:p2"))
        self.assertEqual(self.store.nonce_take(token, OID, "signin:p1"), data)
        self.assertIsNone(self.store.nonce_take(token, OID, "signin:p1"), "it is given back once")

    def test_a_token_without_data_gives_back_an_empty_text_and_not_nothing(self):
        token = self.store.nonce_new(OID, "plan-1", 60)
        self.assertEqual(self.store.nonce_take(token, OID, "plan-1"), "")

    def test_an_expired_token_gives_back_nothing_and_is_gone(self):
        token = self.store.nonce_new(OID, "p", 60, "a-verifier")
        self.clock.advance(seconds=61)
        self.assertIsNone(self.store.nonce_take(token, OID, "p"))
        self.assertIsNone(self.store.nonce_take(token, OID, "p"))
        self.assertFalse(self.store.nonce_use(token, OID, "p"))

    def test_a_token_that_is_used_with_nonce_use_takes_its_data_with_it(self):
        token = self.store.nonce_new(OID, "p", 60, "a-verifier")
        self.assertTrue(self.store.nonce_use(token, OID, "p"))
        self.assertIsNone(self.store.nonce_take(token, OID, "p"))

    def test_a_token_can_be_looked_at_without_being_used_up_and_only_by_its_person_for_its_purpose_before_it_expires(self):
        data = json.dumps({"a": "approve", "c": "7F3K92QD", "s": 1})
        token = self.store.nonce_new(OID, "plan-1", 60, data)
        self.assertIsNone(self.store.nonce_peek(token, OTHER, "plan-1"), "another person sees nothing")
        self.assertIsNone(self.store.nonce_peek(token, OID, "plan-2"), "nor does another purpose")
        for _ in range(3):
            self.assertEqual(self.store.nonce_peek(token, OID, "plan-1"), data, "looking at it is as often as anybody likes and uses nothing up")
        self.assertEqual(self.store.nonce_take(token, OID, "plan-1"), data, "the token is still there for the one use")
        self.assertIsNone(self.store.nonce_peek(token, OID, "plan-1"), "and gone after it")
        late = self.store.nonce_new(OID, "plan-1", 60, data)
        self.clock.advance(seconds=61)
        self.assertIsNone(self.store.nonce_peek(late, OID, "plan-1"), "an expired token shows nothing")
        for odd in ("not-a-token", "", "x" * 24):
            self.assertIsNone(self.store.nonce_peek(odd, OID, "plan-1"))

    def test_looking_at_a_token_writes_nothing_and_a_token_without_data_shows_an_empty_text(self):
        token = self.store.nonce_new(OID, "plan-1", 60)
        self.assertEqual(self.store.nonce_peek(token, OID, "plan-1"), "")
        self.assertTrue(self.store.nonce_use(token, OID, "plan-1"))
        self.assertIsNone(self.store.nonce_peek(token, OID, "plan-1"))

    def test_mails_since_counts_the_messages_of_one_person(self):
        for index, when in enumerate(("2026-11-03T09:00:00Z", "2026-11-05T09:00:00Z", "2026-11-05T10:00:00Z")):
            self.store.mail_put(MailRecord(mail_id=f"m{index}", oid=OID, kind="digest", subject="s", sent_at=when, status="sent"))
        self.store.mail_put(MailRecord(mail_id="x", oid=OTHER, kind="digest", subject="s", sent_at="2026-11-05T09:30:00Z", status="sent"))
        self.assertEqual([m.mail_id for m in self.store.mails_since(OID, "2026-11-05T00:00:00Z")], ["m1", "m2"])
        self.assertEqual(len(self.store.mails_since(OID, "2026-11-01T00:00:00Z")), 3)

    def test_mails_since_can_ask_for_some_kinds_only(self):
        for index, kind in enumerate(("digest", "approval", "notice", "approval")):
            self.store.mail_put(MailRecord(mail_id=f"k{index}", oid=OID, kind=kind, subject="s", sent_at=f"2026-11-05T09:0{index}:00Z", status="sent"))
        self.assertEqual([m.mail_id for m in self.store.mails_since(OID, "2026-11-05T00:00:00Z", ("approval",))], ["k1", "k3"])
        self.assertEqual([m.mail_id for m in self.store.mails_since(OID, "2026-11-05T00:00:00Z", ("notice", "digest"))], ["k0", "k2"])
        self.assertEqual(len(self.store.mails_since(OID, "2026-11-05T00:00:00Z")), 4, "no kinds asked: every kind")

    def test_a_name_is_kept_once_and_can_be_asked_for(self):
        self.assertFalse(self.store.once_has("weekly-x-1"))
        self.assertTrue(self.store.once_put("weekly-x-1"))
        self.assertFalse(self.store.once_put("weekly-x-1"), "the second call finds it kept")
        self.assertTrue(self.store.once_has("weekly-x-1"))
        self.assertFalse(self.store.once_has("weekly-x-2"))


class MemoryStoreMeetsTheContract(StoreContract, unittest.TestCase):
    def make(self):
        return MemoryStore(clock=self.clock)


class TableStoreMeetsTheContract(StoreContract, unittest.TestCase):
    def make(self):
        self.service = FakeTables()
        self.minted = []

        def token(resource):
            self.minted.append(resource)
            return "token-value"

        client = Client(table_calls(ACCOUNT), lambda text: text, transport=self.service.transport, sleep=lambda s: None, monotonic=lambda: 0.0)
        return TableStore(client, token, ACCOUNT, clock=self.clock)


class TableStoreOnItsOwn(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.service = FakeTables()
        self.minted = []
        client = Client(table_calls(ACCOUNT), lambda text: text, transport=self.service.transport, sleep=lambda s: None, monotonic=lambda: 0.0)
        self.store = TableStore(client, lambda r: (self.minted.append(r), "token-value")[1], ACCOUNT, clock=self.clock)

    def test_the_service_gives_a_page_of_a_thousand_rows_and_the_store_follows_its_continuation_to_the_cap_and_says_when_it_cut(self):
        for n in range(2500):
            self.store.plan_put(plan(f"p{n:04d}"))
        self.service.calls.clear()
        self.assertEqual(len(self.store.plans_open()), 2500)
        self.assertEqual(len([call for call in self.service.calls if "mnplans()" in call[1]]), 3, "three pages of a thousand rows at most, joined by the continuation of the service")
        with unittest.mock.patch.object(store_module, "MAX_PAGES", 2):  # the cap is 2,000 rows: the real one is 10,000
            self.assertEqual((len(self.store.plans_open()), self.store.truncated), (2000, {"open": 2000}))
            self.assertEqual(len(self.store.plans_held()), 0)
        self.assertEqual(len(self.store.plans_open()), 2500)
        self.assertEqual(self.store.truncated, {}, "a list that is whole again is not said to be cut")

    def test_a_read_of_more_than_twelve_kinds_is_refused_and_the_service_refuses_a_filter_of_more_than_15_comparisons(self):
        """The service takes at most 15 discrete comparisons in a filter (the person and the time are two of them in a read of messages): a read of 14 kinds, which was sent once, is answered 400 by the service."""
        self.store.mail_put(MailRecord(mail_id="a1", oid=OID, kind="approval", subject="s", sent_at="2026-11-05T08:30:00Z", status="sent"))
        since = "2000-01-01T00:00:00Z"
        self.assertEqual(len(self.store.mails_since(OID, since, tuple(f"kind{n}" for n in range(12)))), 0, "12 kinds are 14 comparisons: the service takes them")
        with self.assertRaises(ValueError):
            self.store.mails_since(OID, since, tuple(f"kind{n}" for n in range(13)))
        url = f"https://{ACCOUNT}.table.core.windows.net/mnmail()?$filter="
        for count, status in ((15, 200), (16, 400)):
            with self.subTest(comparisons=count):
                flt = " and ".join(f"kind eq 'k{n}'" for n in range(count))
                self.assertEqual(self.service.transport("GET", url + quote(flt), {}, None, 10)[0], status)
        quoted = " and ".join(f"kind eq 'a eq b ne c ge d le e gt f lt g'" for _ in range(2))
        self.assertEqual(self.service.transport("GET", url + quote(quoted), {}, None, 10)[0], 200, "words inside a literal are no comparison")

    def test_a_record_of_messages_that_the_service_could_not_give_whole_raises_and_the_kind_finds_the_newest_row(self):
        for n in range(1100):  # a thousand rows is what the service gives at once: the oldest, in the order of their keys
            self.store.mail_put(MailRecord(mail_id=f"j{n:04d}", oid=OID, kind="advice-card", subject="s", sent_at="2026-11-05T08:00:00Z", status="held"))
        self.store.mail_put(MailRecord(mail_id="a1", oid=OID, kind="approval", subject="s", sent_at="2026-11-05T08:30:00Z", status="sent"))
        self.assertEqual(len(self.store.mails_since(OID, "2000-01-01T00:00:00Z")), 1101, "all of the rows, a thousand at a time")
        with unittest.mock.patch.object(store_module, "MAIL_PAGES", 1):  # the cap is a thousand rows: the real one is thirty pages
            with self.assertRaises(StoreError):
                self.store.mails_since(OID, "2000-01-01T00:00:00Z")
            self.assertEqual(self.store.truncated, {}, "a read that failed is not a list that was cut")
            self.assertEqual([m.mail_id for m in self.store.mails_since(OID, "2000-01-01T00:00:00Z", ("approval",))], ["a1"], "the newest row is found by its kind, not by luck")
        with unittest.mock.patch.object(store_module, "MAIL_PAGES", 2):
            self.assertEqual(len(self.store.mails_since(OID, "2000-01-01T00:00:00Z")), 1101, "two pages are enough for 1,101 rows")

    def test_the_service_may_scan_a_long_record_and_keep_little_and_the_read_follows_its_calls_up_to_the_cap_of_mail(self):
        for n in range(5):
            self.store.mail_put(MailRecord(mail_id=f"j{n}", oid=OID, kind="approval", subject="s", sent_at="2026-11-05T08:00:00Z", status="sent"))
        self.service.empty_pages = 12  # twelve calls that scan and keep nothing, which is what a filter over a long record costs
        self.assertEqual(len(self.store.mails_since(OID, "2000-01-01T00:00:00Z", ("approval",))), 5, "more calls than the ten that a list of plans may take")
        self.service.empty_pages = 12
        with unittest.mock.patch.object(store_module, "MAIL_PAGES", 12), self.assertRaises(StoreError):
            self.store.mails_since(OID, "2000-01-01T00:00:00Z", ("approval",))

    def mails_and_count_reads(self, memo: bool, count: int = 30):
        """A store over the fake service, with `count` records of advice cards for OID, and the number of the reads of the table of messages that it makes for the calls that a test makes next."""
        client = Client(table_calls(ACCOUNT), lambda text: text, transport=self.service.transport, sleep=lambda s: None, monotonic=lambda: 0.0)
        store = TableStore(client, lambda r: "token-value", ACCOUNT, clock=self.clock, memo_mails=memo)
        for n in range(count):
            store.mail_put(MailRecord(mail_id=f"j{n:04d}", oid=OID, kind="advice-card", subject="s", sent_at="2026-11-05T08:00:00Z", status="held"))
        self.service.calls.clear()
        return store, lambda: len([call for call in self.service.calls if "mnmail()" in call[1]])

    def test_a_store_that_keeps_its_reads_of_a_record_reads_it_once_for_the_same_question_and_again_after_a_record_is_written_for_that_person(self):
        store, reads = self.mails_and_count_reads(memo=True)
        for _ in range(5):
            self.assertEqual(len(store.mails_since(OID, "2000-01-01T00:00:00Z", ("advice-card",))), 30)
        self.assertEqual(reads(), 1, "the same question five times is one read")
        store.mails_since(OID, "2000-01-01T00:00:00Z", ("approval",))
        store.mails_since(OID, "2026-11-05T00:00:00Z", ("advice-card",))
        self.assertEqual(reads(), 3, "another kind and another start are other questions")
        store.mail_put(MailRecord(mail_id="other", oid=OTHER, kind="advice-card", subject="s", sent_at="2026-11-05T09:00:00Z", status="sent"))
        store.mails_since(OID, "2000-01-01T00:00:00Z", ("advice-card",))
        self.assertEqual(reads(), 3, "a record for somebody else changes nothing of this person's")
        store.mail_put(MailRecord(mail_id="mine", oid=OID, kind="advice-card", subject="s", sent_at="2026-11-05T09:00:00Z", status="sent"))
        self.assertEqual([m.mail_id for m in store.mails_since(OID, "2000-01-01T00:00:00Z", ("advice-card",))][-1], "mine", "the record that was just written is in the answer")
        self.assertEqual(reads(), 4)

    def test_the_answer_of_a_store_that_keeps_its_reads_is_a_copy_and_a_read_that_failed_fails_again_without_asking_the_service(self):
        store, reads = self.mails_and_count_reads(memo=True)
        store.mails_since(OID, "2000-01-01T00:00:00Z").clear()
        self.assertEqual(len(store.mails_since(OID, "2000-01-01T00:00:00Z")), 30, "what a caller does to its list is not kept")
        with unittest.mock.patch.object(store_module, "MAIL_PAGES", 1), unittest.mock.patch.object(store_module, "PAGE", 10):
            reads_before = reads()
            for _ in range(3):
                with self.assertRaises(StoreError):
                    store.mails_since(OID, "2000-01-01T00:00:00Z", ("advice-card",))
            self.assertEqual(reads() - reads_before, 1, "a read that failed is not tried again in the same minute")

    def test_a_store_that_does_not_keep_its_reads_asks_the_service_each_time(self):
        store, reads = self.mails_and_count_reads(memo=False)
        for _ in range(3):
            store.mails_since(OID, "2000-01-01T00:00:00Z")
        self.assertEqual(reads(), 3)

    def test_the_index_of_a_person_is_one_small_query_whatever_the_number_of_its_rows(self):
        for n in range(40):
            self.store.told_put(OID, f"p{n:03d}", "2026-11-05T08:00:00Z")
        self.service.calls.clear()
        self.assertEqual(len(self.store.told_get(OID)), 40)
        self.assertEqual([method for method, _ in self.service.calls], ["GET"])

    def test_a_page_that_is_empty_and_carries_a_continuation_does_not_end_the_read(self):
        for n in range(5):
            self.store.plan_put(plan(f"p{n}"))
        self.service.empty_pages = 2  # the real service can answer so, and the rows come on the next page
        self.assertEqual(sorted(p.plan_id for p in self.store.plans_open()), [f"p{n}" for n in range(5)])
        self.assertEqual((self.service.empty_pages, self.store.truncated), (0, {}))

    def test_a_block_that_reads_the_plan_lists_once_asks_the_service_once_for_all_the_reads_in_it(self):
        for n in range(2500):
            self.store.plan_put(plan(f"p{n:04d}", "declined"))
        self.service.calls.clear()
        with self.store.reading():
            for _ in range(11):
                self.store.plans_open()
                self.store.plans_recent(200)
            self.store.plan_put(plan("p9999"))
            self.assertEqual([p.plan_id for p in self.store.plans_open()], ["p9999"])
        listing = [call for call in self.service.calls if call[0] == "GET" and "mnplans()" in call[1]]
        self.assertEqual(len(listing), 4, "the open list in one page and the recent list in three of a thousand rows, once")
        self.service.calls.clear()
        for _ in range(11):
            self.store.plans_open()
            self.store.plans_recent(200)
        self.assertEqual(len([call for call in self.service.calls if "mnplans()" in call[1]]), 11 * 4, "outside a block every read asks")

    def test_the_cursor_of_the_ladder_is_one_row_that_a_later_put_replaces(self):
        self.assertEqual(self.store.cursor_get(), "")
        self.store.cursor_put("2026-11-05T08:00:00Z/p1")
        self.store.cursor_put("2026-11-05T09:00:00Z/p2")
        self.assertEqual(self.store.cursor_get(), "2026-11-05T09:00:00Z/p2")

    def test_every_call_goes_to_the_accounts_table_service_with_a_token_for_storage_and_nothing_else(self):
        self.store.case_put(case("k1"))
        self.store.case_get("k1")
        self.store.cases_recent()
        self.assertTrue(all(url.startswith(f"https://{ACCOUNT}.table.core.windows.net/") for _, url in self.service.calls))
        self.assertEqual(set(self.minted), {RESOURCE})
        for headers in self.service.headers:
            self.assertEqual(headers["Authorization"], "Bearer token-value")
            self.assertEqual(sorted(k for k in headers if k.lower() in ("authorization", "x-ms-version", "x-ms-date")), ["Authorization", "x-ms-date", "x-ms-version"])
            self.assertFalse(any(k.lower() in ("sharedkey", "x-ms-signature") for k in headers))

    def test_a_table_is_made_once_and_only_when_it_is_first_written(self):
        self.store.case_put(case("k1"))
        self.store.case_put(case("k2"))
        creations = [c for c in self.service.calls if c[1].endswith("/Tables")]
        self.assertEqual(len(creations), 1)
        self.assertEqual(list(self.service.tables), ["mncases"])

    def test_an_update_writes_with_the_etag_of_what_it_read_and_a_change_made_in_between_is_not_written_over(self):
        self.store.case_put(case("k1", "awaiting_ok"))
        seen = []

        def change(kept):
            seen.append(kept.status)
            if len(seen) == 1:  # another step answers the request between the read and the write of this one
                self.store.case_put(replace(kept, status="running"))
            return replace(kept, cost_series=[2.0] * 30, cost_series_end="2026-11-04")

        self.assertTrue(self.store.case_update("k1", change))
        self.assertEqual(seen, ["awaiting_ok", "running"], "the second try is made on the case that the other step wrote")
        got = self.store.case_get("k1")
        self.assertEqual((got.status, got.cost_series, got.cost_series_end), ("running", [2.0] * 30, "2026-11-04"), "what the other step wrote is kept, and so is what this one added")
        writes = [h for (method, _), h in zip(self.service.calls, self.service.headers) if method == "PUT"]
        self.assertEqual([bool(h.get("If-Match")) and h["If-Match"] != "*" for h in writes][-2:], [True, True], "both writes of the update name the version that they were made from")

    def test_a_claim_of_a_check_is_written_over_the_version_that_it_read_and_never_over_one_that_another_person_wrote_in_between(self):
        first = CheckRecord(started_at="2026-11-05T05:10:00Z", trigger="timer", finished_at="2026-11-05T05:10:30Z")
        self.store.check_put(first)
        real_get = self.store._get

        def raced(table, pk, rk):
            found = real_get(table, pk, rk)
            self.store.check_put(CheckRecord(started_at="2026-11-05T09:00:01Z", trigger="console", by="Otto"))  # another person claims after this read
            return found

        self.store._get = raced
        self.assertFalse(self.store.check_claim(CheckRecord(started_at="2026-11-05T09:00:00Z", trigger="console", by="Tino"), first.started_at))
        self.store._get = real_get
        self.assertEqual(self.store.check_latest().by, "Otto")
        writes = [h for (method, url), h in zip(self.service.calls, self.service.headers) if method == "PUT" and "mnchecks" in url]
        self.assertTrue(writes[-1].get("If-Match") not in (None, "*"), "the claim named the version that it read")

    def test_a_withdrawn_action_is_taken_over_with_the_etag_that_was_read_and_the_other_of_two_approvers_who_claim_at_the_same_moment_loses(self):
        def action(state, correlation, **more):
            return ActionRecord(plan_id="p8", case_id="k1", family="delete-disk", resource_id="/r", state=state, queued_at="2026-11-05T09:00:00Z", correlation_id=correlation, **more)

        self.store.action_put(action("withdrawn", "first", finished_at="2026-11-05T09:00:06Z", result="a check refused the change"))
        real_get = self.store._get

        def raced(table, pk, rk):
            found = real_get(table, pk, rk)
            if table == "mnactions":
                self.store.action_put(action("queued", "rival"))  # the other approver's claim lands between the read and the write of this one
            return found

        self.store._get = raced
        self.assertFalse(self.store.action_claim(action("queued", "mine")), "the version that was read is not the version that is stored")
        self.store._get = real_get
        self.assertEqual(self.store.action_get("p8").correlation_id, "rival")
        self.store.action_put(action("withdrawn", "again"))
        self.assertTrue(self.store.action_claim(action("queued", "mine")))
        writes = [h for (method, url), h in zip(self.service.calls, self.service.headers) if method == "PUT" and "mnactions" in url]
        self.assertTrue(writes[-1].get("If-Match") not in (None, "*"), "the take-over named the version that it read")

    def test_a_first_claim_is_an_insert_and_the_second_of_two_people_who_ask_at_the_same_moment_loses(self):
        real_get = self.store._get

        def raced(table, pk, rk):
            found = real_get(table, pk, rk)
            self.store.check_put(CheckRecord(started_at="2026-11-05T09:00:01Z", trigger="console", by="Otto"))
            return found

        self.store._get = raced
        self.assertFalse(self.store.check_claim(CheckRecord(started_at="2026-11-05T09:00:00Z", trigger="console", by="Tino"), ""))
        self.store._get = real_get
        self.assertEqual(self.store.check_latest().by, "Otto")

    def test_an_update_gives_up_when_the_case_keeps_changing_and_writes_nothing_of_its_own(self):
        self.store.case_put(case("k1", "awaiting_ok"))
        tries = []

        def change(kept):
            tries.append(kept.status)
            self.store.case_put(replace(kept, status=f"s{len(tries)}"))
            return replace(kept, cost_series=[3.0] * 30)

        with self.assertRaises(StoreError) as caught:
            self.store.case_update("k1", change)
        self.assertEqual(caught.exception.status, 412)
        self.assertEqual(len(tries), UPDATE_TRIES)
        self.assertIsNone(self.store.case_get("k1").cost_series)

    def test_an_update_of_a_case_that_was_deleted_in_between_writes_nothing_and_says_so(self):
        self.store.case_put(case("k1"))

        def change(kept):
            del self.service.tables["mncases"][("c", "k1")]
            return replace(kept, cost_series=[1.0] * 30)

        self.assertFalse(self.store.case_update("k1", change))
        self.assertIsNone(self.store.case_get("k1"))

    def test_an_update_never_writes_without_the_version_that_it_read(self):
        self.store.case_put(case("k1"))
        original = self.service.transport

        def without_etag(method, url, headers, data, timeout):
            status, answer_headers, body = original(method, url, headers, data, timeout)
            return status, {k: v for k, v in answer_headers.items() if k != "etag"}, body

        client = Client(table_calls(ACCOUNT), lambda text: text, transport=without_etag, sleep=lambda s: None, monotonic=lambda: 0.0)
        store = TableStore(client, lambda r: "token-value", ACCOUNT, clock=self.clock)
        with self.assertRaises(StoreError):
            store.case_update("k1", lambda kept: replace(kept, cost_series=[1.0] * 30))
        self.assertIsNone(self.store.case_get("k1").cost_series)

    def test_a_read_never_makes_a_table_and_a_table_that_is_not_there_has_no_rows(self):
        self.assertEqual(self.store.cases_recent(), [])
        self.assertEqual(self.store.runs_recent(), [])
        self.assertEqual(self.store.plans_open(), [])
        self.assertIsNone(self.store.case_get("k1"))
        self.assertIsNone(self.store.plan_get("p1"))
        self.assertEqual(self.store.mails_since(OID, "2000-01-01T00:00:00Z"), [])
        self.assertFalse(self.store.nonce_use("x" * 24, OID, "p"))
        self.assertEqual({m for m, _ in self.service.calls}, {"GET"}, "only reads were made")
        self.assertEqual(self.service.tables, {})

    def test_the_methods_are_the_ones_on_the_list_and_a_call_to_another_table_is_refused(self):
        self.store.case_put(case("k1"))
        self.store.nonce_use("x" * 24, OID, "p")
        self.assertTrue({m for m, _ in self.service.calls} <= {"GET", "POST", "PUT", "DELETE"})
        client = self.store.client
        with self.assertRaises(Exception):
            client.request("PUT", f"https://{ACCOUNT}.table.core.windows.net/other(PartitionKey='a',RowKey='b')", body={})
        with self.assertRaises(Exception):
            client.request("DELETE", f"https://{ACCOUNT}.table.core.windows.net/Tables('mncases')")
        with self.assertRaises(Exception):
            client.request("GET", "https://example.com/mncases()")

    def test_a_key_with_a_character_that_a_key_may_not_have_is_refused_before_a_call(self):
        before = len(self.service.calls)
        with self.assertRaises(StoreError):
            self.store.case_get("a/b")
        with self.assertRaises(StoreError):
            self.store.case_get("a'b")
        self.assertEqual(len(self.service.calls), before)

    def test_a_record_that_is_too_large_is_refused(self):
        with self.assertRaises(StoreError):
            self.store.case_put(case("k1", summary="x" * (MAX_DATA + 1)))

    def test_an_error_of_the_service_is_a_store_error_with_its_status(self):
        def failing(method, url, headers, data, timeout):
            return 403, {}, b'{"odata.error":{"code":"AuthorizationPermissionMismatch"}}'

        client = Client(table_calls(ACCOUNT), lambda text: text, transport=failing, sleep=lambda s: None, monotonic=lambda: 0.0)
        store = TableStore(client, lambda r: "t", ACCOUNT, clock=self.clock)
        with self.assertRaises(StoreError) as caught:
            store.switch_get("all")
        self.assertEqual(caught.exception.status, 403)
        self.assertNotIn("token", str(caught.exception).lower())

    def test_expired_one_time_tokens_are_purged(self):
        old = self.store.nonce_new(OID, "a", 10)
        fresh = self.store.nonce_new(OID, "a", 3600)
        self.clock.advance(seconds=120)
        self.assertEqual(self.store.nonces_purge(), 1)
        self.assertFalse(self.store.nonce_use(old, OID, "a"))
        self.assertTrue(self.store.nonce_use(fresh, OID, "a"))

    def test_the_token_is_stored_only_as_a_digest(self):
        token = self.store.nonce_new(OID, "a", 60)
        for table in self.service.tables.values():
            for (_, key), (row, _) in table.items():
                self.assertNotIn(token, json.dumps(row))
                self.assertNotEqual(key, token)

    def test_the_data_of_a_token_is_in_the_row_and_never_in_a_key_or_a_web_address(self):
        token = self.store.nonce_new(OID, "a", 60, "the-verifier-text")
        self.assertFalse(any("the-verifier-text" in url or token in url for _, url in self.service.calls), "only the digest of the token is in an address")
        rows = [row for table in self.service.tables.values() for (_, key), (row, _) in table.items()]
        self.assertEqual([row.get("payload") for row in rows], ["the-verifier-text"])
        self.assertEqual(self.store.nonce_take(token, OID, "a"), "the-verifier-text")

    def test_data_that_is_too_large_for_a_token_is_refused_before_any_call(self):
        before = len(self.service.calls)
        with self.assertRaises(StoreError):
            self.store.nonce_new(OID, "a", 60, "x" * (MAX_NONCE_DATA + 1))
        self.assertEqual(len(self.service.calls), before)
        self.store.nonce_new(OID, "a", 60, "x" * MAX_NONCE_DATA)

    def test_a_name_that_is_not_a_storage_account_is_refused(self):
        for name in ("", "UPPER", "has-dash", "x" * 25, "ab"):
            with self.assertRaises(StoreError):
                TableStore(self.store.client, lambda r: "t", name)


if __name__ == "__main__":
    unittest.main()

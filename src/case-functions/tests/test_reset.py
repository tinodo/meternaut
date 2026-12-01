"""The reset: what it clears, what it keeps, how it copies before it deletes, and when it refuses (cases/reset.py). A fake of the Table service (tests/test_store.py) holds a store that an owner might have
after weeks of Watches. Everything in it is invented.
"""
import copy
import datetime as dt
import unittest
from dataclasses import replace
from unittest import mock

from support import APP_ROOT, ENV, NOW, LogCapture, fixed_clock, identity_fetch  # noqa: F401  (APP_ROOT puts the app on the path)
from test_control import FakeMessage
from test_store import ACCOUNT, OID, FakeTables, case, plan

from cases import control, reset
from cases.http import Client, Refused
from cases.loop_config import STORE_ACCOUNT_NAME
from cases.memory_store import stamp
from cases.models import ActionRecord, DecisionRecord, EscalationRecord, InvestigationRecord, RunRecord, SwitchRecord
from cases.redact import Redactor
from cases.store import TableStore, table_calls

REQUEST = "c" * 32
DAY = NOW.strftime("%Y%m%d")
AT = "2026-11-03T08:00:00Z"
ENVIRONMENT = {**{key: ENV[key] for key in ("AZURE_CLIENT_ID", "IDENTITY_ENDPOINT", "IDENTITY_HEADER")}, STORE_ACCOUNT_NAME: ACCOUNT}


def client_of(service, calls):
    return Client(calls, Redactor(), transport=service.transport, sleep=lambda seconds: None, monotonic=lambda: 0.0)


def world():
    """A store with twenty-odd requests, cases, runs and ladder rows of every kind, and what the reset has to leave alone."""
    service = FakeTables()
    store = TableStore(client_of(service, table_calls(ACCOUNT)), lambda resource: "token", ACCOUNT, clock=fixed_clock)
    states = {"pOpen": "open", "pHeld": "held", "pExpired": "expired", "pAsked": "expired", "pDeclined": "declined", "pConsumed": "consumed", "pApproved": "approved",
              "pActed": "open", "pWithdrawn": "withdrawn"}
    for plan_id, state in states.items():
        store.plan_put(replace(plan(plan_id, state, AT), case_id="k" + plan_id[1:]))
        store.case_put(case("k" + plan_id[1:], status="needs_human", plan_id=plan_id))
    store.case_put(case("kLoose1"))
    store.case_put(case("kLoose2", status="dropped"))
    store.decision_put(DecisionRecord(plan_id="pAsked", approver_oid=OID, approver_name="Tino", decision="ask", at=AT, plan_code="ABCD1234"))
    store.decision_put(DecisionRecord(plan_id="pDeclined", approver_oid=OID, approver_name="Tino", decision="decline", at=AT, plan_code="ABCD1234"))
    for plan_id, state in (("pApproved", "running"), ("pActed", "withdrawn")):
        store.action_put(ActionRecord(plan_id=plan_id, case_id="k" + plan_id[1:], family="delete-disk", resource_id="/r", state=state, queued_at=AT))
    for n in range(3):
        store.run_put(RunRecord(run_id=f"r{n}", trigger="timer", started_at=f"2026-11-0{n + 1}T05:30:00Z", finished_at=f"2026-11-0{n + 1}T05:34:00Z", investigated=n == 0))
    for n in range(2):
        store.investigation_put(InvestigationRecord(run_id=f"r{n}", at=f"2026-11-0{n + 1}T05:30:00Z"))
    store.escalation_claim(EscalationRecord(plan_id="pOpen", kind="step", number=1, at=AT))
    store.escalation_claim(EscalationRecord(plan_id="pOpen", kind="snooze", number=1, at=AT))
    store.escalation_claim(EscalationRecord(plan_id="pDeclined", kind="step", number=1, at=AT))
    store.told_put(OID, "pOpen", AT)
    store.told_put(OID, "pDeclined", AT)
    store.cursor_put("pDeclined")
    store.switch_put(SwitchRecord(name="investigation", paused=False))
    service.calls.clear()
    return service, store


def tables_of(service):
    return copy.deepcopy(service.tables)


def job(service, name, clock=fixed_clock, **more):
    with LogCapture() as capture:
        reset.run_reset(name, REQUEST, ENVIRONMENT, clock=clock, transport=service.transport, fetch=identity_fetch, sleep=lambda seconds: None, **more)
    return [event for event in capture.events() if event["type"].startswith("reset.")]


def keys(service, table):
    return sorted(service.tables.get(table, {}))


class WhatTheReasonChoosesToClear(unittest.TestCase):
    def test_a_request_goes_when_nobody_answered_it_and_the_case_goes_with_it_unless_a_request_that_stays_stands_on_it(self):
        service, store = world()
        read = {table: store._query(table, "", 10000) for table in reset.READ}
        chosen = reset.select(read)
        cleared = {table: sorted(row["RowKey"] for row in rows) for table, rows in chosen.clear.items()}
        self.assertEqual(cleared["mnplans"], ["pExpired", "pHeld", "pOpen"])
        self.assertEqual(cleared["mncases"], ["kExpired", "kHeld", "kLoose1", "kLoose2", "kOpen"])
        self.assertEqual(cleared["mnruns"], sorted(row["RowKey"] for row in read["mnruns"]), "the whole record of the runs")
        self.assertEqual(len(cleared["mninvestigations"]), 2)
        self.assertEqual(sorted((row["PartitionKey"], row["RowKey"]) for row in chosen.clear["mnescalations"]),
                         [("pOpen", "s0001"), ("pOpen", "z0001"), (f"told-{OID}", "pOpen")], "the ladder of the requests that go, and nobody else's, and not the cursor")

    def test_an_answer_or_a_change_keeps_its_request_and_its_case_whatever_the_state_of_the_request(self):
        service, store = world()
        chosen = reset.select({table: store._query(table, "", 10000) for table in reset.READ})
        gone = {row["RowKey"] for rows in chosen.clear.values() for row in rows}
        for plan_id in ("pAsked", "pDeclined", "pConsumed", "pApproved", "pActed", "pWithdrawn"):
            self.assertNotIn(plan_id, gone, plan_id)
            self.assertNotIn("k" + plan_id[1:], gone, plan_id)
        self.assertEqual((chosen.kept("mnplans"), chosen.kept("mncases"), chosen.kept("mnescalations")), (6, 6, 3))

    def test_a_request_that_cannot_be_read_is_never_cleared_and_stops_the_clearing(self):
        service, store = world()
        service.tables["mnplans"][("p", "pBroken")] = ({"PartitionKey": "p", "RowKey": "pBroken", "state": "open", "data": "{not json"}, 99)
        before = tables_of(service)
        events = job(service, reset.JOB_CLEAR)
        self.assertEqual(events[-1]["state"], "unreadable-rows")
        self.assertEqual(tables_of(service), before, "nothing was copied and nothing was deleted")


class ACount(unittest.TestCase):
    def test_it_says_what_would_go_and_what_would_stay_and_changes_nothing(self):
        service, store = world()
        before = tables_of(service)
        events = job(service, reset.JOB_COUNT)
        self.assertEqual(tables_of(service), before)
        self.assertEqual([call[0] for call in service.calls if call[0] != "GET"], [], "it only reads")
        self.assertEqual([event["type"] for event in events], ["reset.started", *["reset.table"] * 5, "reset.finished"])
        tables = {event["table"]: (event["rows"], event["cleared"], event["kept"]) for event in events if event["type"] == "reset.table"}
        self.assertEqual(tables, {"mnescalations": (6, 3, 3), "mnplans": (9, 3, 6), "mncases": (11, 5, 6), "mninvestigations": (2, 2, 0), "mnruns": (3, 3, 0)})
        end = events[-1]
        self.assertEqual((end["state"], end["mode"], end["cleared"], end["plansCleared"], end["plansKept"], end["casesCleared"], end["casesKept"]), ("counted", "count", 16, 3, 6, 5, 6))

    def test_it_says_nothing_of_a_name_or_a_resource(self):
        service, store = world()
        text = " ".join(str(event) for event in job(service, reset.JOB_COUNT))
        for word in ("pOpen", "kOpen", "/subscriptions", "disk", OID):
            self.assertNotIn(word, text)


class AClearing(unittest.TestCase):
    def test_it_copies_each_row_that_goes_to_a_table_of_the_day_deletes_it_and_leaves_the_rest(self):
        service, store = world()
        before = tables_of(service)
        events = job(service, reset.JOB_CLEAR)
        end = events[-1]
        self.assertEqual((end["state"], end["mode"], end["cleared"], end["deleted"], end["remaining"]), ("cleared", "clear", 16, 16, 0))
        for table, left in (("mnplans", ["pAsked", "pActed", "pApproved", "pConsumed", "pDeclined", "pWithdrawn"]), ("mnruns", []), ("mninvestigations", [])):
            self.assertEqual(sorted(rk for _, rk in keys(service, table)), sorted(left), table)
        self.assertEqual(sorted(rk for _, rk in keys(service, "mncases")), sorted("k" + p[1:] for p in ("pAsked", "pActed", "pApproved", "pConsumed", "pDeclined", "pWithdrawn")))
        self.assertEqual(keys(service, "mnescalations"), [("cursor", "ladder"), ("pDeclined", "s0001"), (f"told-{OID}", "pDeclined")], "the cursor of the ladder and the ladder of a kept request")
        for table in ("mndecisions", "mnactions", "mnswitches"):
            self.assertEqual(service.tables[table], before[table], f"{table} is not touched")
        for table, rows in (("mnplans", ["pExpired", "pHeld", "pOpen"]), ("mncases", ["kExpired", "kHeld", "kLoose1", "kLoose2", "kOpen"])):
            copied = service.tables[f"{table}bak{DAY}"]
            self.assertEqual(sorted(rk for _, rk in copied), rows, "a copy of every row that went")
            for (pk, rk), (row, _) in copied.items():
                original = before[table][(pk, rk)][0]
                self.assertEqual({k: v for k, v in row.items() if k != "Timestamp"}, {k: v for k, v in original.items() if k != "Timestamp"}, "as it was")
        self.assertEqual(len(service.tables[f"mnruns{'bak'}{DAY}"]), 3)

    def test_it_writes_nowhere_but_the_tables_of_the_day_and_deletes_only_from_the_tables_that_it_clears(self):
        service, store = world()
        job(service, reset.JOB_CLEAR)
        posts = {url.split("/")[3].split("(")[0] for method, url in service.calls if method == "POST"}
        deletes = {url.split("/")[3].split("(")[0] for method, url in service.calls if method == "DELETE"}
        self.assertEqual({name for name in posts if name != "Tables"}, {f"{table}bak{DAY}" for table in reset.CLEARED})
        self.assertEqual(deletes, set(reset.CLEARED))
        self.assertEqual({method for method, _ in service.calls}, {"GET", "POST", "DELETE"})

    def test_a_request_that_a_person_answers_after_the_copy_is_kept_with_its_case_and_its_ladder(self):
        service, store = world()
        original = reset.ResetStore.archive

        def answered_meanwhile(self, table, rows):
            found = original(self, table, rows)
            if table == "mnruns":  # the last table to be copied: everything is copied, and nothing is deleted yet
                store.decision_put(DecisionRecord(plan_id="pOpen", approver_oid=OID, approver_name="Tino", decision="decline", at=AT, plan_code="ABCD1234"))
            return found

        with mock.patch.object(reset.ResetStore, "archive", answered_meanwhile):
            events = job(service, reset.JOB_CLEAR)
        self.assertEqual((events[-1]["state"], events[-1]["deleted"], events[-1]["remaining"]), ("cleared", 11, 0), "pHeld and pExpired, four cases, two investigations and three runs")
        self.assertIn(("p", "pOpen"), service.tables["mnplans"], "the answer was given, so the request stays")
        self.assertIn(("c", "kOpen"), service.tables["mncases"], "with its case")
        self.assertIn(("pOpen", "s0001"), service.tables["mnescalations"], "and its ladder")
        self.assertEqual(sorted(rk for _, rk in service.tables["mnplans"]), ["pActed", "pApproved", "pAsked", "pConsumed", "pDeclined", "pOpen", "pWithdrawn"])

    def test_a_second_clearing_finds_nothing_to_clear_and_changes_nothing_more(self):
        service, store = world()
        job(service, reset.JOB_CLEAR)
        after = tables_of(service)
        events = job(service, reset.JOB_CLEAR)
        self.assertEqual((events[-1]["state"], events[-1]["cleared"], events[-1]["deleted"]), ("cleared", 0, 0))
        self.assertEqual(tables_of(service), after)

    def test_a_clearing_that_was_cut_off_is_finished_by_the_next_and_the_copies_of_the_day_are_not_written_twice(self):
        service, store = world()
        copies = {"count": 0}
        original = service.transport

        def cut_off(method, url, headers, data, timeout):
            if method == "DELETE":
                copies["count"] += 1
                if copies["count"] > 4:
                    return 503, {}, b'{"odata.error":{"code":"ServerBusy"}}'
            return original(method, url, headers, data, timeout)

        service.transport = cut_off
        events = job(service, reset.JOB_CLEAR)
        self.assertEqual(events[-1]["state"], "partial")
        service.transport = original
        events = job(service, reset.JOB_CLEAR)
        self.assertEqual((events[-1]["state"], events[-1]["remaining"]), ("cleared", 0))
        self.assertEqual(len(service.tables[f"mnplans{'bak'}{DAY}"]), 3, "each row is in the copy once")

    def test_it_refuses_while_a_watch_that_began_lately_has_not_ended(self):
        service, store = world()
        store.run_put(RunRecord(run_id="live", trigger="timer", started_at=stamp(NOW - dt.timedelta(minutes=10)), finished_at=None))
        before = tables_of(service)
        events = job(service, reset.JOB_CLEAR)
        self.assertEqual((events[-1]["state"], tables_of(service)), ("watch-running", before))

    def test_a_watch_that_never_ended_hours_ago_does_not_stop_it(self):
        service, store = world()
        store.run_put(RunRecord(run_id="dead", trigger="timer", started_at=stamp(NOW - dt.timedelta(hours=5)), finished_at=None))
        self.assertEqual(job(service, reset.JOB_CLEAR)[-1]["state"], "cleared")

    def test_it_refuses_while_the_switch_all_is_pulled_or_cannot_be_read(self):
        service, store = world()
        store.switch_put(SwitchRecord(name="all", paused=True, by="Tino", at=AT))
        before = tables_of(service)
        self.assertEqual((job(service, reset.JOB_CLEAR)[-1]["state"], tables_of(service)), ("paused", before))
        service2, _ = world()
        original = service2.transport
        service2.transport = lambda method, url, *rest: (500, {}, b"{}") if "mnswitches" in url else original(method, url, *rest)
        self.assertEqual(job(service2, reset.JOB_CLEAR)[-1]["state"], "paused", "a switch that cannot be read counts as pulled")

    def test_it_deletes_nothing_when_a_copy_cannot_be_read_back_in_full(self):
        service, store = world()
        original = service.transport

        def forgetting(method, url, headers, data, timeout):
            status, answer, body = original(method, url, headers, data, timeout)
            if method == "POST" and "bak" in url and "/Tables" not in url:
                service.tables[url.rsplit("/", 1)[1]].popitem()  # the service said yes, and the row is not there
            return status, answer, body

        service.transport = forgetting
        before = {table: rows for table, rows in tables_of(service).items()}
        events = job(service, reset.JOB_CLEAR)
        self.assertEqual(events[-1]["state"], "archive-incomplete")
        for table in reset.CLEARED:
            self.assertEqual(service.tables[table], before[table], f"nothing was deleted from {table}")

    def test_a_store_that_cannot_be_read_ends_the_job_and_says_so(self):
        service, store = world()
        service.transport = lambda *args: (403, {}, b'{"odata.error":{"code":"AuthorizationPermissionMismatch"}}')
        events = job(service, reset.JOB_CLEAR)
        self.assertEqual((events[-1]["state"], events[-1]["mode"]), ("store-unavailable", "clear"))


class TheCallsThatItMayMake(unittest.TestCase):
    def test_nothing_else_is_allowed(self):
        client = client_of(FakeTables(), reset.store_calls(ACCOUNT, DAY))
        host = f"https://{ACCOUNT}.table.core.windows.net"
        for method, path in (("GET", "mnplans()"), ("GET", f"mnplansbak{DAY}()"), ("POST", "Tables"), ("POST", f"mncasesbak{DAY}"), ("DELETE", "mnplans(PartitionKey='p',RowKey='x')"),
                             ("GET", "mnswitches(PartitionKey='w',RowKey='all')")):
            client.check(method, f"{host}/{path}")
        for method, path in (("POST", "mnplans"), ("POST", "mnplansbak20200101"), ("DELETE", "mndecisions(PartitionKey='p',RowKey='x')"), ("DELETE", "mnactions(PartitionKey='a',RowKey='x')"),
                             ("DELETE", "mnshadowbilling(PartitionKey='p',RowKey='x')"), ("PUT", "mnplans(PartitionKey='p',RowKey='x')"), ("GET", "mnnotes()"), ("GET", "mnlessons()"),
                             ("GET", "mnswitches(PartitionKey='w',RowKey='changes')")):
            with self.assertRaises(Refused, msg=f"{method} {path}"):
                client.check(method, f"{host}/{path}")
        with self.assertRaises(Refused):
            client.check("DELETE", "https://other.table.core.windows.net/mnplans(PartitionKey='p',RowKey='x')")

    def test_the_store_of_the_reset_creates_no_table_but_the_archives_of_the_day(self):
        service = FakeTables()
        store = reset.ResetStore(client_of(service, reset.store_calls(ACCOUNT, DAY)), lambda resource: "t", ACCOUNT, day=DAY, clock=fixed_clock)
        with self.assertRaises(Exception) as caught:
            store._ensure("mnplans")
        self.assertIn("only write its own archive", str(caught.exception))
        store._ensure(f"mnplansbak{DAY}")
        self.assertIn(f"mnplansbak{DAY}", service.tables)


class TheMessage(unittest.TestCase):
    def handle(self, body, count=None):
        started = []
        with LogCapture() as capture:
            ok = control.handle_message(FakeMessage(body, NOW - dt.timedelta(seconds=5), count), fixed_clock, reset=lambda name, request, **more: started.append((name, request)))
        return ok, started, capture.events()

    def test_a_message_of_the_job_and_a_request_id_starts_it(self):
        for name in (reset.JOB_COUNT, reset.JOB_CLEAR):
            self.assertEqual(self.handle({"job": name, "requestId": REQUEST})[:2], (True, [(name, REQUEST)]))

    def test_a_message_that_carries_anything_else_is_refused(self):
        for extra in ({"table": "mnplans"}, {"billingRequestId": REQUEST}, {"all": True}):
            ok, started, events = self.handle({"job": reset.JOB_CLEAR, "requestId": REQUEST, **extra})
            self.assertEqual((ok, started, events[0]["reason"]), (False, [], "the reset takes only a job and a request id"))

    def test_a_message_that_the_queue_hands_over_again_is_refused_and_a_stale_one_too(self):
        ok, started, events = self.handle({"job": reset.JOB_CLEAR, "requestId": REQUEST}, count=2)
        self.assertEqual((ok, started, "delivered 2 times" in events[0]["reason"]), (False, [], True))
        started = []
        with LogCapture() as capture:
            ok = control.handle_message(FakeMessage({"job": reset.JOB_CLEAR, "requestId": REQUEST}, NOW - dt.timedelta(seconds=901)), fixed_clock, reset=lambda *a, **k: started.append(a))
        self.assertEqual((ok, started, capture.events()[0]["reason"]), (False, [], "stale control message"))


if __name__ == "__main__":
    unittest.main()

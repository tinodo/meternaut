import datetime as dt
import json
import unittest
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

from support import ENV, NOW, SUBSCRIPTION, TOKEN, LogCapture, fixed_clock
from cases import bill_evidence as bill, control, shadow
from cases.arm import Arm, cost_query_url
from cases.http import COST_QUERY_CALL, Client, Refused
from cases.models import SwitchRecord
from test_control import FakeMessage

OTHER = "aa111111-2222-3333-4444-555555555555"
METER = "bb111111-2222-3333-4444-555555555555"
RESOURCE = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/example/providers/Microsoft.Example/things/one"
ACCOUNT = "shadowteststorage"
REQUEST = "b" * 32
START = dt.date(2026, 10, 1)
END = dt.date(2026, 10, 31)


def answer(names, lines, next_link=None):
    return 200, {}, json.dumps({"properties": {"columns": [{"name": name} for name in names], "rows": lines, "nextLink": next_link}}).encode()


def group_names(body):
    return tuple(entry["name"] for entry in body["dataset"].get("grouping", []))


def read(grain, *responses):
    calls = []
    responses = iter(responses)

    def transport(method, url, headers, data, timeout, limit):
        calls.append((method, url, json.loads(data)))
        return next(responses)

    arm = Arm(Client((COST_QUERY_CALL,), str, transport=transport), lambda resource: TOKEN)
    return bill.read(arm, SUBSCRIPTION, START, END, "ActualCost", grain), calls


class ReadingBill(unittest.TestCase):
    def test_quantity_is_observed_only_with_its_unit_and_no_rate_is_invented(self):
        rows = [[1.5, "USD", METER, "1 Hour", 3], [2, "USD", METER, "1 GB", None], [3, "USD", METER, None, 6]]
        result, calls = read(bill.METER_UNIT, answer(["Cost", "Currency", "ResourceGuid", "UnitOfMeasure", "UsageQuantity"], rows))
        self.assertEqual(result.state, "read")
        self.assertEqual([(line.dimensions[1], line.quantity) for line in result.lines], [(None, None), ("1 GB", None), ("1 Hour", Decimal(3))])
        self.assertEqual(group_names(calls[0][2]), ("ResourceGuid", "UnitOfMeasure"))
        self.assertEqual(calls[0][2]["dataset"]["aggregation"]["totalQuantity"]["name"], "UsageQuantity")

    def test_ambiguous_cells_and_incomplete_schema_never_become_a_successful_read(self):
        names = ["ResourceId", "ResourceGuid", "Cost", "Currency"]
        rows = [[RESOURCE, METER, 4, "USD"], [RESOURCE, METER, 3, "USD"]]
        ambiguous, _ = read(bill.RESOURCE_METER, answer(names, rows))
        self.assertEqual((ambiguous.state, ambiguous.reason), ("partial", "duplicate-billing-cell"))
        for reply, reason in ((answer(["ResourceId", "Cost", "Currency"], [[RESOURCE, 4, "USD"]]), "missing-grain"),
                              (answer(names, [[RESOURCE, METER, 4, None]]), "missing-currency"),
                              (answer(names, [[RESOURCE, METER, True, "USD"]]), "invalid-number"),
                              ((200, {}, b'{"properties":{"columns":[]}}'), "missing-rows-or-columns")):
            with self.subTest(reason=reason):
                result, _ = read(bill.RESOURCE_METER, reply)
                self.assertEqual((result.state, result.reason, result.lines), ("invalid", reason, ()))

    def test_provider_rejection_and_no_content_are_not_zero(self):
        for status, expected in ((400, "rejected"), (403, "denied"), (204, "unavailable"), (501, "not-offered")):
            with self.subTest(status=status):
                result, _ = read(bill.TOTAL, (status, {}, b""))
                self.assertEqual(result.state, expected)
                self.assertEqual(bill.compare(result, bill.Read(bill.RESOURCE_METER, "read")).state, "not-compared")
        version_error = (400, {}, b'{"error":{"code":"InvalidApiVersionParameter","message":"private reason"}}')
        rejected, _ = read(bill.TOTAL, version_error)
        self.assertEqual((rejected.state, rejected.provider_code), ("rejected", "InvalidApiVersionParameter"))
        self.assertNotIn("private reason", repr(rejected))
        total, _ = read(bill.TOTAL, answer(["Cost", "Currency"], []))
        detail, _ = read(bill.RESOURCE_METER, answer(["Cost", "Currency", "ResourceId", "ResourceGuid"], []))
        self.assertEqual(bill.compare(total, detail).state, "observed-zero")

    def test_bad_rows_do_not_erase_readable_rows_or_prove_reconciliation(self):
        total, _ = read(bill.TOTAL, answer(["Cost", "Currency"], [[10, "USD"]]))
        names = ["ResourceId", "ResourceGuid", "Cost", "Currency"]
        rows = [[RESOURCE, METER, 6, "USD"], [RESOURCE, METER, 0, None], [None, None, 4, "USD"]]
        detail, _ = read(bill.RESOURCE_METER, answer(names, rows))
        self.assertEqual((detail.state, detail.reason, [line.cost for line in detail.lines]), ("partial", "missing-currency", [Decimal(6), Decimal(4)]))
        self.assertEqual(bill.compare(total, detail).state, "not-compared")

    def test_matching_unallocated_cost_does_not_prove_the_requested_grain(self):
        total, _ = read(bill.TOTAL, answer(["Cost", "Currency"], [[10, "USD"]]))
        detail, _ = read(bill.RESOURCE_METER, answer(["Cost", "Currency", "ResourceId", "ResourceGuid"], [[10, "USD", None, None]]))
        comparison = bill.compare(total, detail)
        self.assertEqual((comparison.state, comparison.residual), ("unresolved-grain", {"USD": Decimal(0)}))

    def test_only_a_continuation_of_the_same_query_is_read(self):
        next_link = cost_query_url(SUBSCRIPTION) + "&$skiptoken=second"
        page = ["Cost", "Currency", "ResourceId", "ResourceGuid"]
        rows = [[10, "USD", RESOURCE, METER]]
        # A refused later page keeps the observed rows but cannot reconcile them.
        partial, calls = read(bill.RESOURCE_METER, answer(page, rows, next_link), (403, {}, b""))
        self.assertEqual([url for _, url, _ in calls], [cost_query_url(SUBSCRIPTION), next_link])
        self.assertEqual((partial.state, partial.reason, len(partial.lines)), ("partial", "billing-access-denied", 1))
        for link in (next_link.replace(SUBSCRIPTION, OTHER), next_link.replace("/query?", "/exports?"), next_link.replace("management.azure.com", "example.com"), cost_query_url(SUBSCRIPTION)):
            with self.subTest(link=link):
                result, calls = read(bill.RESOURCE_METER, answer(page, rows, link))
                self.assertEqual(len(calls), 1)
                self.assertEqual((result.state, result.reason), ("partial", "invalid-continuation"))
        bad_cursor, _ = read(bill.RESOURCE_METER, answer(page, rows, 42))
        self.assertEqual((bad_cursor.state, bad_cursor.reason, len(bad_cursor.lines)), ("partial", "invalid-continuation", 1))

    def test_a_late_successful_response_is_not_billing_evidence(self):
        elapsed = 239.8

        def late(*args):
            nonlocal elapsed
            elapsed = 240.3
            return answer(["Cost", "Currency"], [[10, "USD"]])

        client = Client((COST_QUERY_CALL,), str, transport=late, monotonic=lambda: elapsed)
        client.deadline = 240
        readback = bill.read(Arm(client, lambda _: TOKEN), SUBSCRIPTION, START, END, "ActualCost", bill.TOTAL)
        self.assertEqual((readback.state, readback.reason, readback.lines), ("unavailable", "read-deadline", ()))

    def test_reconciliation_preserves_credits_residual_and_independent_currencies(self):
        total, _ = read(bill.TOTAL, answer(["Cost", "Currency"], [[10, "USD"], [8, "EUR"]]))
        names = ["ResourceId", "ResourceGuid", "Cost", "Currency"]
        detail, _ = read(bill.RESOURCE_METER, answer(names, [[RESOURCE, METER, 11.95, "USD"], [None, None, -2, "USD"], [RESOURCE, METER, 8, "EUR"]]))
        result = bill.compare(total, detail)
        self.assertEqual((result.state, result.residual), ("reconciled", {"EUR": Decimal(0), "USD": Decimal("0.05")}))
        offset, _ = read(bill.RESOURCE_METER, answer(names, [[RESOURCE, METER, 9, "USD"], [RESOURCE, METER, 9, "EUR"]]))
        self.assertEqual(bill.compare(total, offset).state, "unreconciled")
        missing, _ = read(bill.RESOURCE_METER, answer(names, [[RESOURCE, METER, 18, "USD"]]))
        self.assertEqual(bill.compare(total, missing).state, "unreconciled")


class StoppedWorker(BaseException):
    pass


class Services:
    def __init__(self):
        self.entities = {}
        self.calls = []
        self.audiences = set()
        self.interrupt = False
        self.hide_finish = False
        self.paused = False
        self.unsupported = False
        self.revision = 0
        self.estate: int | None = None
        self.zero_only = False

    def token(self, url, headers, timeout):
        self.audiences.add(parse_qs(urlsplit(url).query)["resource"][0])
        return 200, json.dumps({"access_token": TOKEN, "expires_on": "2000000000"}).encode()

    def __call__(self, method, url, headers, data, timeout, *limits):
        path = urlsplit(url).path
        body = json.loads(data) if data else None
        self.calls.append((method, urlsplit(url).netloc, path, body))
        if headers["Authorization"] != "Bearer " + TOKEN:
            raise AssertionError("not using the managed identity")
        if urlsplit(url).netloc == f"{ACCOUNT}.table.core.windows.net":
            if (method, path) == ("POST", "/Tables"):
                if body != {"TableName": shadow.TABLE}:
                    raise AssertionError("not the shadow table")
                return 204, {}, b""
            if (method, path) == ("POST", "/" + shadow.TABLE):
                key = body["PartitionKey"], body["RowKey"]
                if key in self.entities:
                    return 409, {}, b""
                self.entities[key] = body
                return 204, {}, b""
            if (method, path) == ("GET", "/mnswitches(PartitionKey='w',RowKey='all')"):
                if self.paused:
                    return 200, {}, json.dumps({"data": SwitchRecord(name="all", paused=True).to_json()}).encode()
                return 404, {}, b""
            if method == "GET" and path.startswith("/" + shadow.TABLE) and path.endswith("RowKey='finished')"):
                request = path.split("'")[1]
                row = self.entities.get((request, "finished"))
                return (404, {}, b"") if self.hide_finish or row is None else (200, {}, json.dumps(row).encode())
        if (method, path) == ("GET", "/subscriptions") and self.estate is not None:
            if self.estate == 403:
                return 403, {}, b""
            items = [{"subscriptionId": subscription, "state": state} for subscription, state in ((SUBSCRIPTION, "Enabled"), (OTHER, "Enabled"), (METER, "Disabled"))]
            return 200, {}, json.dumps({"value": items}).encode()
        if method == "POST" and path == urlsplit(cost_query_url(OTHER)).path and self.estate == 200:
            return 403, {}, b""
        if method == "POST" and path == urlsplit(cost_query_url(SUBSCRIPTION)).path:
            if self.interrupt:
                raise StoppedWorker()
            grain = group_names(body)
            total = (10 if body["type"] == "ActualCost" else 7) + self.revision
            common = ["Cost", "Currency"]
            if self.zero_only:
                quantity = ["UsageQuantity"] if grain == bill.METER_UNIT.dimensions else []
                return answer(common + list(grain) + quantity, [[0, "USD", *([None] * (len(grain) + len(quantity)))]])
            if not grain:
                return answer(common, [[total, "USD"]])
            if grain == bill.RESOURCE_METER.dimensions:
                if self.unsupported:
                    return 400, {}, b'{"error":{"code":"BadRequest","message":"an estate-specific refusal"}}'
                return answer(common + list(grain), [[total + 2, "USD", RESOURCE, METER], [-2, "USD", None, None]])
            if grain == bill.METER_UNIT.dimensions:
                return answer(common + list(grain) + ["UsageQuantity"], [[total, "USD", METER, "1 Hour", None]])
        raise AssertionError(f"unpermitted outbound call: {method} {url}")

    def deploy(self, request=REQUEST, *, checkpoint_only=False):
        with LogCapture() as logs:
            settings = {**ENV, "STORE_ACCOUNT_NAME": ACCOUNT, "SCOPE_ALL_SUBSCRIPTIONS": "on" if self.estate is not None else "off"}
            shadow.run_shadow(request, settings, checkpoint_only=checkpoint_only, clock=fixed_clock, transport=self, fetch=self.token, sleep=lambda _: None)
            return logs.events()

    def record(self, name, request=REQUEST):
        return json.loads(self.entities[request, name]["data"])["evidence"]


class ShadowRun(unittest.TestCase):
    def test_slow_billing_reads_finish_past_the_previous_four_minute_cutoff(self):
        services = Services()
        elapsed = 0.0

        def transport(method, url, headers, data, timeout, *limits):
            nonlocal elapsed
            if urlsplit(url).netloc == "management.azure.com":
                elapsed += 50
            return services(method, url, headers, data, timeout, *limits)

        with LogCapture() as logs:
            shadow.run_shadow(REQUEST, {**ENV, "STORE_ACCOUNT_NAME": ACCOUNT}, clock=fixed_clock, monotonic=lambda: elapsed,
                              transport=transport, fetch=services.token, sleep=lambda _: None)
            result = logs.events()[-1]
        self.assertGreater(elapsed, 4 * 60)
        self.assertEqual((result["ok"], result["read"], result["matched"], result["gaps"]), (True, 1, 4, 0))

    def test_written_receipts_read_back_without_a_model_or_any_live_mutation(self):
        services = Services()
        events = services.deploy()
        finish = events[-1]
        self.assertEqual((finish["type"], finish["ok"], finish["matched"], finish["gaps"]), ("shadow.finished", True, 4, 0))
        self.assertEqual(services.audiences, {"https://management.azure.com", "https://storage.azure.com/"})
        self.assertEqual((services.record("started")["first"], services.record("started")["last"]), (START.isoformat(), END.isoformat()))
        for basis, cost in (("ActualCost", "10"), ("AmortizedCost", "7")):
            total_key = f"{SUBSCRIPTION}-{basis}-total-0001"
            detail_key = f"{SUBSCRIPTION}-{basis}-resource-meter"
            self.assertEqual(services.record(total_key)["items"][0]["cost"], cost)
            self.assertEqual(services.record(detail_key)["reconciliation"], "reconciled")
            self.assertIn({"cost": "-2", "currency": "USD", "dimensions": [None, None], "quantity": None}, services.record(detail_key + "-0001")["items"])
        self.assertNotIn(SUBSCRIPTION, json.dumps(events))
        persisted = services.record("finished")
        self.assertTrue(persisted["ok"])
        self.assertIn(("GET", f"{ACCOUNT}.table.core.windows.net", f"/{shadow.TABLE}(PartitionKey='{REQUEST}',RowKey='finished')", None), services.calls)

    def test_a_restatement_is_a_new_snapshot_not_a_change_to_the_first_receipt(self):
        services = Services()
        services.deploy()
        key = f"{SUBSCRIPTION}-ActualCost-resource-meter"
        before = services.record(key)
        services.revision = 1
        later = "c" * 32
        services.deploy(later)
        self.assertEqual(services.record(key), before)
        self.assertNotEqual(services.record(key, later)["digest"], before["digest"])

    def test_grouping_rejection_keeps_the_total_and_does_not_read_marginals_to_fill_it(self):
        services = Services()
        services.unsupported = True
        result = services.deploy()[-1]
        self.assertFalse(result["ok"])
        self.assertEqual((result["matched"], result["gaps"]), (2, 2))
        detail = services.record(f"{SUBSCRIPTION}-ActualCost-resource-meter")
        self.assertEqual((detail["state"], detail["reason"], detail["reconciliation"]), ("rejected", "query-rejected", "not-compared"))
        self.assertNotIn("an estate-specific refusal", json.dumps(result))
        self.assertEqual([group_names(body) for _, host, _, body in services.calls if host == "management.azure.com"], [(), bill.RESOURCE_METER.dimensions, bill.METER_UNIT.dimensions] * 2)

    def test_denied_billing_is_kept_for_a_visible_scope_and_does_not_count_as_zero(self):
        services = Services()
        services.estate = 200
        result = services.deploy()[-1]
        self.assertEqual((result["ok"], result["subscriptions"], result["matched"], result["gaps"]), (False, 2, 4, 4))
        total = services.record(f"{OTHER}-ActualCost-total")
        self.assertEqual((total["state"], total["reason"], total["lines"]), ("denied", "billing-access-denied", 0))
        self.assertNotIn(METER, str([path for _, host, path, _ in services.calls if host == "management.azure.com"]))

    def test_scope_fallback_is_not_proof_of_the_estate_even_if_the_bill_reconciles(self):
        services = Services()
        services.estate = 403
        result = services.deploy()[-1]
        self.assertEqual((result["ok"], result["matched"], result["reason"]), (False, 4, "scope-incomplete"))
        self.assertEqual((services.record("scope")["complete"], services.record("scope")["source"]), (False, "setting-fallback"))

    def test_zero_only_rows_are_kept_but_cannot_prove_billing_grain(self):
        services = Services()
        services.zero_only = True
        result = services.deploy()[-1]
        self.assertEqual((result["ok"], result["reason"], result["matched"], result["empty"]), (False, "no-billed-lines", 0, 4))
        receipt = services.record(f"{SUBSCRIPTION}-ActualCost-resource-meter")
        self.assertEqual((receipt["lines"], receipt["unresolvedRows"], receipt["reconciliation"]), (1, 1, "observed-zero"))

    def test_restart_cannot_resume_or_duplicate_a_checkpoint(self):
        services = Services()
        services.interrupt = True
        with self.assertRaises(StoppedWorker):
            services.deploy()
        self.assertIn((REQUEST, "started"), services.entities)
        self.assertNotIn((REQUEST, "finished"), services.entities)
        calls_before = sum(host == "management.azure.com" for _, host, _, _ in services.calls)
        services.interrupt = False
        events = services.deploy()
        self.assertEqual([event["type"] for event in events], ["shadow.skipped"])
        self.assertEqual(sum(host == "management.azure.com" for _, host, _, _ in services.calls), calls_before)

    def test_a_finished_checkpoint_can_be_replayed_without_starting_any_reads_again(self):
        services = Services()
        services.deploy()
        services.calls.clear()
        result = services.deploy(checkpoint_only=True)
        self.assertEqual([(event["type"], event["ok"], event["matched"]) for event in result], [("shadow.finished", True, 4)])
        self.assertEqual(services.calls, [("GET", f"{ACCOUNT}.table.core.windows.net", f"/{shadow.TABLE}(PartitionKey='{REQUEST}',RowKey='finished')", None)])

    def test_an_incomplete_or_corrupt_checkpoint_never_restarts_or_passes(self):
        services = Services()
        self.assertEqual(services.deploy(checkpoint_only=True)[-1]["type"], "shadow.skipped")
        services.deploy()
        services.entities[REQUEST, "finished"]["data"] = '{"evidence":{"ok":true,"subscriptions":12}}'
        services.calls.clear()
        last = services.deploy(checkpoint_only=True)[-1]
        self.assertEqual((last["ok"], last["reason"]), (False, "checkpoint-unavailable"))
        self.assertEqual(len(services.calls), 1)

    def test_pause_and_missing_readback_are_never_passes(self):
        services = Services()
        services.paused = True
        event = services.deploy()[-1]
        self.assertEqual((event["ok"], event["reason"]), (False, "paused-or-switch-unreadable"))
        self.assertFalse(services.entities)
        self.assertEqual(len(services.calls), 1)
        services.paused, services.hide_finish = False, True
        event = services.deploy()[-1]
        self.assertEqual((event["ok"], event["reason"]), (False, "checkpoint-unavailable"))

    def test_shadow_transport_cannot_send_or_modify_a_live_table_or_resource(self):
        sent = []
        store = Client(shadow.store_calls(ACCOUNT), str, transport=lambda *args: sent.append(args))
        arm = Client((COST_QUERY_CALL,), str, transport=lambda *args: sent.append(args))
        for client, method, url in ((store, "POST", f"https://{ACCOUNT}.table.core.windows.net/mncases"),
                                    (store, "POST", f"https://{ACCOUNT}.queue.core.windows.net/teams-cards/messages"),
                                    (store, "POST", "https://graph.microsoft.com/v1.0/users/person/sendMail"),
                                    (arm, "PUT", "https://management.azure.com" + RESOURCE),
                                    (arm, "POST", "https://example.ai.gateway.azure.com/default/models/openai/v1/chat/completions")):
            with self.subTest(method=method, url=url), self.assertRaises(Refused):
                client.request(method, url)
        self.assertFalse(sent)

    def test_control_dispatch_never_falls_through_to_live_jobs_even_on_redelivery(self):
        def unexpected(*args, **kwargs):
            self.fail("a live job started")

        calls = []
        options = dict(run=unexpected, study=unexpected, ready=unexpected, teams=unexpected,
                       shadow=lambda value, checkpoint_only, **_: calls.append((value, checkpoint_only)))
        payload = {"job": shadow.JOB, "requestId": REQUEST}
        with LogCapture():
            self.assertTrue(control.handle_message(FakeMessage(payload, NOW, 1), fixed_clock, **options))
            self.assertTrue(control.handle_message(FakeMessage(payload, NOW - dt.timedelta(days=1), 2), fixed_clock, **options))
            self.assertFalse(control.handle_message(FakeMessage({**payload, "scope": OTHER}, NOW, 1), fixed_clock, **options))
        self.assertEqual(calls, [(REQUEST, False), (REQUEST, True)])

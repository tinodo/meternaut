"""The reads of the signals (cases/arm.py, docs/proposals/36-usage-evidence.md): what each asks of Azure (path, body, header), what it refuses to ask and what it does with an answer that is incomplete.
Every id in it is INVENTED.
"""
import datetime as dt
import json
import unittest

from support import SUBSCRIPTION, TOKEN
from cases import arm as arm_module
from cases.arm import Arm, Truncated
from cases.http import Client, HttpError, Refused, allowed_calls
from cases.redact import Redactor
from cases.signals import LOG_OPERATIONS, LOG_TABLES, BillLine
from test_arm import arm_with
from test_http import Script, ok

GROUP = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/rg-demo"
SEARCH = f"{GROUP}/providers/Microsoft.Search/searchServices/search-demo"
START = dt.datetime(2026, 11, 10, tzinfo=dt.timezone.utc)
END = dt.datetime(2026, 12, 10, tzinfo=dt.timezone.utc)
FIRST, LAST = dt.date(2026, 11, 7), dt.date(2026, 12, 6)
COLUMNS = [{"name": "UsageDate"}, {"name": "MeterCategory"}, {"name": "MeterSubCategory"}, {"name": "Meter"}, {"name": "UnitOfMeasure"}, {"name": "PublisherType"}, {"name": "PreTaxCost"},
           {"name": "UsageQuantity"}, {"name": "Currency"}]


def only(script):
    ((method, url, headers, data, timeout),) = script.calls
    return method, url, headers, (json.loads(data) if data else None), timeout


def page(rows, columns=COLUMNS, **more):
    return ok({"properties": {"columns": columns, "rows": rows, **more}})


class TheLinesOfTheBill(unittest.TestCase):
    def test_a_resource_is_read_by_day_meter_unit_and_publisher_over_the_lines_of_usage_with_the_id_in_lower_case(self):
        arm, script = arm_with(page([[20261107, "Foundry Tools", "Azure Agent Unit", "SRE Agent Unit", "1", "Microsoft", 3.5, 96.0, "USD"]]))
        lines = arm.signal_lines(SUBSCRIPTION, FIRST, LAST, SEARCH)
        self.assertEqual(lines, [BillLine(dt.date(2026, 11, 7), "Foundry Tools", "Azure Agent Unit", "SRE Agent Unit", "1", "Microsoft", 96.0, 3.5)])
        method, url, headers, body, _ = only(script)
        self.assertEqual((method, headers.get("ClientType")), ("POST", "Meternaut"))
        dataset = body["dataset"]
        self.assertEqual(dataset["granularity"], "Daily")
        self.assertEqual([g["name"] for g in dataset["grouping"]], ["MeterCategory", "MeterSubCategory", "Meter", "UnitOfMeasure", "PublisherType"])
        self.assertEqual(dataset["filter"], {"and": [{"dimensions": {"name": "ResourceId", "operator": "In", "values": [SEARCH.lower()]}},
                                                     {"dimensions": {"name": "ChargeType", "operator": "In", "values": ["Usage"]}}]})
        self.assertEqual(set(dataset["aggregation"]), {"totalCost", "totalQuantity"})
        self.assertEqual(body["timePeriod"], {"from": "2026-11-07T00:00:00Z", "to": "2026-12-06T23:59:59Z"})

    def test_a_quantity_that_the_answer_leaves_empty_is_unknown_and_never_nothing(self):
        arm, _ = arm_with(page([[20261107, "C", "S", "M", "1", "Microsoft", 1.0, None, "USD"]]))
        (line,) = arm.signal_lines(SUBSCRIPTION, FIRST, LAST, SEARCH)
        self.assertIsNone(line.quantity)

    def test_the_older_reads_still_read_an_empty_quantity_as_nothing(self):
        columns = [{"name": "UsageDate"}, {"name": "MeterCategory"}, {"name": "MeterSubCategory"}, {"name": "Meter"}, {"name": "PricingModel"}, {"name": "ChargeType"}, {"name": "UnitOfMeasure"},
                   {"name": "Cost"}, {"name": "UsageQuantity"}, {"name": "Currency"}]
        arm, _ = arm_with(page([[20261107, "C", "S", "M", "OnDemand", "Usage", "1", 1.0, None, "USD"]], columns))
        ((_, _, _, quantity, _),) = arm.meter_days(SUBSCRIPTION, FIRST, LAST, ("ResourceId", (SEARCH,)))
        self.assertEqual(quantity, 0.0)

    def test_a_day_that_is_not_a_day_and_a_quantity_that_is_not_a_number_are_errors(self):
        for row in ([["someday", "C", "S", "M", "1", "Microsoft", 1.0, 1.0, "USD"]], [[20261107, "C", "S", "M", "1", "Microsoft", 1.0, float("inf"), "USD"]],
                    [[20261107, "C", "S", "M", "1", "Microsoft", 1.0, "many", "USD"]]):
            arm, _ = arm_with(page(row))
            with self.assertRaises(HttpError, msg=str(row)[:60]):
                arm.signal_lines(SUBSCRIPTION, FIRST, LAST, SEARCH)

    def test_the_meters_of_a_type_are_read_by_resource_without_days_and_each_pair_is_a_line_that_exists(self):
        columns = [{"name": "ResourceId"}, {"name": "MeterCategory"}, {"name": "MeterSubCategory"}, {"name": "Meter"}, {"name": "UnitOfMeasure"}, {"name": "PublisherType"}, {"name": "Cost"},
                   {"name": "UsageQuantity"}]
        arm, script = arm_with(page([[SEARCH.upper(), "Azure DNS", "Azure DNS", "Private Queries", "1M", "Microsoft", 0.0, 0.0], ["/subscriptions/x/other", "Azure DNS", "Azure DNS", "Private Zone", "1", "Microsoft",
                                                                                                                       0.1, None]], columns))
        pairs = arm.signal_totals(SUBSCRIPTION, FIRST, LAST, "Microsoft.Network/privateDnsZones")
        self.assertEqual(pairs, [(SEARCH.lower(), ("Azure DNS", "Azure DNS", "Private Queries", "1M", "Microsoft")), ("/subscriptions/x/other", ("Azure DNS", "Azure DNS", "Private Zone", "1", "Microsoft"))])
        body = only(script)[3]
        self.assertEqual(body["dataset"]["granularity"], "None")
        self.assertEqual([g["name"] for g in body["dataset"]["grouping"]], ["ResourceId", "MeterCategory", "MeterSubCategory", "Meter", "UnitOfMeasure", "PublisherType"])
        self.assertEqual(body["dataset"]["filter"]["and"][0], {"dimensions": {"name": "ResourceType", "operator": "In", "values": ["microsoft.network/privatednszones"]}})


class TheAlertHistory(unittest.TestCase):
    def test_the_alerts_of_the_window_are_counted_for_each_rule_by_one_query_with_two_dates_in_it_and_a_rule_that_did_not_fire_is_not_there(self):
        arm, script = arm_with(ok({"data": [{"rule": "/subscriptions/x/rules/A", "fired": 3}, {"rule": "/SUBSCRIPTIONS/x/rules/a", "fired": 2}, {"rule": "", "fired": 9}, {"rule": "b", "fired": True}],
                                   "$skipToken": None, "resultTruncated": "false"}))
        counts = arm.alert_counts([SUBSCRIPTION], dt.date(2026, 11, 10), dt.date(2026, 12, 9))
        self.assertEqual(counts, {"/subscriptions/x/rules/a": 5})
        ((method, url, _, body, _),) = [(c[0], c[1], c[2], json.loads(c[3]), c[4]) for c in script.calls]
        self.assertEqual(method, "POST")
        self.assertIn("alertsmanagementresources", body["query"])
        self.assertIn("datetime(2026-11-10)", body["query"])
        self.assertIn("datetime(2026-12-10)", body["query"], "the end is the day after the window, so that the last day is whole")
        self.assertTrue(body["query"].startswith("// meternaut:signals-alerts"))
        self.assertEqual(body["subscriptions"], [SUBSCRIPTION])

    def test_a_result_that_the_platform_cut_short_and_gave_no_page_of_is_an_error_and_never_a_count_that_leaves_rules_out(self):
        arm, _ = arm_with(ok({"data": [{"rule": "a", "fired": 1}], "resultTruncated": "true"}))
        with self.assertRaises(Truncated):
            arm.alert_counts([SUBSCRIPTION], dt.date(2026, 11, 10), dt.date(2026, 12, 9))

    def test_a_truncated_result_is_an_error_only_for_a_read_that_asks_for_a_complete_one(self):
        arm, _ = arm_with(ok({"data": [{"id": "a"}], "resultTruncated": "true"}))
        self.assertEqual(arm.graph(SUBSCRIPTION, "resources | take 1"), [{"id": "a"}], "the reads that were there before keep what they were")
        arm, _ = arm_with(ok({"data": [{"id": "a"}], "resultTruncated": "true"}))
        with self.assertRaises(Truncated):
            arm.graph(SUBSCRIPTION, "resources | take 1", complete=True)

    def test_a_result_that_has_a_next_page_is_followed_before_it_is_judged(self):
        arm, script = arm_with(ok({"data": [{"rule": "a", "fired": 1}], "$skipToken": "next", "resultTruncated": "true"}), ok({"data": [{"rule": "b", "fired": 2}], "resultTruncated": "false"}))
        self.assertEqual(arm.alert_counts([SUBSCRIPTION], dt.date(2026, 11, 10), dt.date(2026, 12, 9)), {"a": 1, "b": 2})
        self.assertEqual(len(script.calls), 2)


class TheLogsOfAResource(unittest.TestCase):
    ANSWER = {"tables": [{"name": "PrimaryResult", "columns": [{"name": "Type"}, {"name": "day"}, {"name": "n"}], "rows": [["AzureDiagnostics", "2026-11-10T00:00:00Z", 18]]}],
              "permissions": {"resources": [{"resourceId": SEARCH}], "workspaces": [{"resourceId": "/w", "allowTables": ["AzureDiagnostics"]}]}}

    def test_a_query_by_resource_is_one_post_to_the_address_of_the_resource_with_the_header_that_lists_the_permissions(self):
        asked = []
        script = Script(ok(self.ANSWER))
        arm = Arm(Client(allowed_calls(), Redactor(), transport=script, sleep=lambda s: None, jitter=lambda: 0.5), lambda resource: asked.append(resource) or TOKEN)
        rows, permissions = arm.resource_logs(SEARCH, LOG_TABLES, START, END, timeout=30)
        self.assertEqual(rows, [{"Type": "AzureDiagnostics", "day": "2026-11-10T00:00:00Z", "n": 18}])
        self.assertEqual(permissions["workspaces"], [{"resourceId": "/w", "allowTables": ["AzureDiagnostics"]}])
        method, url, headers, body, timeout = only(script)
        self.assertEqual((method, url), ("POST", f"https://api.loganalytics.azure.com/v1{SEARCH}/query"))
        self.assertEqual(headers.get("Prefer"), "include-permissions=true")
        self.assertEqual(body, {"query": LOG_TABLES, "timespan": "2026-11-10T00:00:00Z/2026-12-10T00:00:00Z"})
        self.assertEqual((asked, timeout), (["https://api.loganalytics.io"], 30))

    def test_an_answer_with_no_list_of_permissions_gives_an_empty_one(self):
        arm, _ = arm_with(ok({key: value for key, value in self.ANSWER.items() if key != "permissions"}))
        self.assertEqual(arm.resource_logs(SEARCH, LOG_TABLES, START, END)[1], {})

    def test_only_the_id_of_one_resource_and_a_query_of_a_length_are_sent(self):
        arm, script = arm_with(ok(self.ANSWER))
        for resource, query in (("DefaultWorkspace", "x"), (GROUP, "x"), (f"/subscriptions/{SUBSCRIPTION}", "x"), (SEARCH, ""), (SEARCH, "x" * 8001), (SEARCH + "/../x", "x")):
            with self.assertRaises(HttpError, msg=(resource, query[:10])):
                arm.resource_logs(resource, query, START, END)
        self.assertEqual(script.calls, [])

    def test_a_partial_answer_is_an_error_and_so_is_one_that_is_not_a_table(self):
        for answer in (dict(self.ANSWER, error={"code": "PartialError", "message": "x"}), {}, {"tables": []}, []):
            arm, _ = arm_with(ok(answer))
            with self.assertRaises(HttpError, msg=str(answer)[:60]):
                arm.resource_logs(SEARCH, LOG_TABLES, START, END)

    def test_the_address_of_the_workspaces_and_the_other_addresses_that_the_list_does_not_have_are_refused(self):
        arm, script = arm_with(ok(self.ANSWER))
        for url in (f"https://api.loganalytics.io/v1{SEARCH}/query", f"https://api.loganalytics.azure.com/v1{SEARCH}/metadata", f"https://api.loganalytics.azure.com/v1{SEARCH}/query/../x",
                    "https://api.loganalytics.azure.com/v1/query", f"https://api.loganalytics.azure.com.evil.example/v1{SEARCH}/query"):
            with self.assertRaises(Refused, msg=url):
                arm.client.request("POST", url, body={})
        self.assertEqual(script.calls, [])

    def test_the_two_texts_that_code_makes_carry_the_marker_and_name_no_text_of_the_estate(self):
        for text in (LOG_TABLES, LOG_OPERATIONS):
            self.assertTrue(text.startswith("// meternaut:"))
            self.assertLess(len(text), 400)
        self.assertIn("top 8 by n", LOG_OPERATIONS)
        self.assertNotIn("{", LOG_TABLES + LOG_OPERATIONS)


class TheCategories(unittest.TestCase):
    def test_the_categories_of_a_resource_are_one_get_of_its_list_in_the_version_of_the_settings(self):
        arm, script = arm_with(ok({"value": [{"name": "OperationLogs", "properties": {"categoryType": "Logs"}}, "x"]}))
        self.assertEqual([item["name"] for item in arm.diagnostic_categories(SEARCH)], ["OperationLogs"])
        method, url, _, data, _ = script.calls[0]
        self.assertEqual((method, data), ("GET", None))
        self.assertEqual(url, f"https://management.azure.com{SEARCH}/providers/Microsoft.Insights/diagnosticSettingsCategories?api-version={arm_module.DIAGNOSTIC_API}")

    def test_only_the_id_of_one_resource_is_read(self):
        arm, script = arm_with(ok({"value": []}))
        for resource in ("DefaultWorkspace", GROUP, SEARCH + "/../x"):
            with self.assertRaises(HttpError, msg=resource):
                arm.diagnostic_categories(resource)
        self.assertEqual(script.calls, [])


if __name__ == "__main__":
    unittest.main()

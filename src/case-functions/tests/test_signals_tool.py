"""The tool `signals` and the reads behind it (cases/toolbox.py, cases/signals.py, docs/proposals/36-usage-evidence.md), against a fake estate that answers at the level of the transport: every call also
passes the real client and its list of calls. Every kind of resource, meter, table and number in it is INVENTED."""
import json
import re
import threading
import time
import unittest
from urllib.parse import parse_qs, urlsplit

import support  # noqa: F401  (it puts the app on the path)
from cases import signals
from cases import toolbox as tb
from test_toolbox import HOSTILE, MARKERS, NOW, SUB, Clock, ask, definition, row, toolbox
from test_toolbox_meters import BillingEstate, at, grains

PARENT, CHILD = "contoso.example/gadgets", "contoso.example/gadgets/ports"
RULE = "microsoft.insights/scheduledqueryrules"
WORKSPACE = "/subscriptions/00000000-0000-0000-0000-0000000000aa/resourcegroups/rg-logs/providers/microsoft.operationalinsights/workspaces/ws"
UNIT_ROW = ("Example Agents", "Agent Unit", "Agent Unit", "1", "Microsoft")
QUERIES_ROW = ("Example DNS", "Example DNS", "Queries 1M", "1M", "Microsoft")
BILL_DAYS = tuple(range(2, 32))  # the days of October 2026 that the window of the bill holds when the day is 2026-11-04
DIMENSION = "EndpointId"


def child_of(parent_id, name, **changes):
    return row(CHILD, name, id=f"{parent_id}/ports/{name}", **changes)


class SignalEstate(BillingEstate):
    """The estate of test_toolbox_meters with what the signals read: the lines of the bill by day (`lines`: resource id, day of October 2026, the five words of a meter, cost, quantity), the diagnostic
    settings and categories of a resource, the answers of the Logs query API (`logs`), the alert history (`alerts`) and the metrics of a parent split by a dimension (`splits`)."""

    def __init__(self):
        super().__init__()
        self.lines, self.settings, self.categories, self.logs, self.alerts = [], {}, {}, {}, []
        self.alerts_truncated, self.bill_status, self.pause_logs = False, None, 0.0
        self.logs_active = self.logs_busiest = 0

    def calls_to(self, word):
        return [c for c in self.calls if word in c["url"].lower()]

    def _noted(self, method, url, parts, body, headers):
        with self.lock:
            self.calls.append({"method": method, "url": url, "path": parts.path, "query": parse_qs(parts.query), "body": body, "headers": dict(headers)})

    def __call__(self, method, url, headers, data, timeout):
        parts = urlsplit(url)
        lower = parts.path.lower()
        body = json.loads(data.decode("utf-8")) if data else None
        if "/providers/microsoft.costmanagement/query" in lower and "PublisherType" in json.dumps(body):
            self._noted(method, url, parts, body, headers)
            return self._signal_bill(body)
        for word, source in (("/providers/microsoft.insights/diagnosticsettingscategories", self.categories), ("/providers/microsoft.insights/diagnosticsettings", self.settings)):
            if lower.endswith(word):
                self._noted(method, url, parts, body, headers)
                found = source.get(lower[:-len(word)], [])
                return self._json({"value": found}) if isinstance(found, list) else self._refused(found)
        if parts.netloc.lower() == "api.loganalytics.azure.com":
            self._noted(method, url, parts, body, headers)
            return self._resource_logs(lower[len("/v1"):-len("/query")], body["query"])
        if lower.endswith("/providers/microsoft.insights/metrics") and "$filter" in parse_qs(parts.query):
            self._noted(method, url, parts, body, headers)
            status, heads, content = self._read(lower[:-len("/providers/microsoft.insights/metrics")], parse_qs(parts.query))
            dimension = parse_qs(parts.query)["$filter"][0].split(" ")[0]
            return status, heads, content.replace(b'"Dim"', json.dumps(dimension).encode("utf-8"))
        return super().__call__(method, url, headers, data, timeout)

    def _graph(self, body):
        name = re.match(r"// meternaut:(\S+)", body["query"]).group(1)
        if name == "signals-alerts":
            return self._json({"count": len(self.alerts), "data": self.alerts, "resultTruncated": "true" if self.alerts_truncated else "false"})
        if name == "ages":
            return self._json({"count": 0, "data": []})
        return super()._graph(body)

    def _signal_bill(self, body):
        if self.bill_status:
            return self._refused(self.bill_status)
        dataset = body["dataset"]
        conditions = {c["dimensions"]["name"]: {v.lower() for v in c["dimensions"]["values"]} for c in dataset["filter"]["and"]}
        daily = dataset["granularity"] == "Daily"
        columns = [{"name": "PreTaxCost"}, {"name": "UsageQuantity"}, *([{"name": "UsageDate"}] if daily else []), *({"name": g["name"]} for g in dataset["grouping"] if g["name"] != "UsageDate"),
                   {"name": "Currency"}]
        rows = []
        for resource, day, meter, cost, quantity in self.lines:
            if "ResourceId" in conditions and resource.lower() not in conditions["ResourceId"]:
                continue
            if "ResourceType" in conditions and tb.type_of_id(resource) not in conditions["ResourceType"]:
                continue
            rows.append([cost, quantity, *([20261000 + day] if daily else []), *([resource.lower()] if not daily else []), *meter, "USD"])
        return self._json({"properties": {"columns": columns, "rows": rows}})

    def _resource_logs(self, resource, query):
        with self.lock:
            self.logs_active += 1
            self.logs_busiest = max(self.logs_busiest, self.logs_active)
        try:
            if self.pause_logs:
                time.sleep(self.pause_logs)
            found = self.logs.get(resource, [])
            if isinstance(found, int):
                return self._refused(found)
            tables, operations = found if found else ([], [])
            if "signals-operations" in query:
                columns, rows = [{"name": "operation"}, {"name": "n"}], operations
            else:
                columns, rows = [{"name": "Type"}, {"name": "day"}, {"name": "n"}], tables
            return self._json({"tables": [{"name": "PrimaryResult", "columns": columns, "rows": rows}], "permissions": {"workspaces": [{"resourceId": WORKSPACE}]}})
        finally:
            with self.lock:
                self.logs_active -= 1

    def send_logs(self, resource_id, tables, operations=(), categories=("OperationLogs",)):
        """The resource sends its logs to the workspace, and the workspace holds these rows for it."""
        key = resource_id.lower()
        self.categories[key] = [{"name": name, "properties": {"categoryType": "Logs"}} for name in categories]
        self.settings[key] = [{"name": "s", "properties": {"workspaceId": WORKSPACE, "logs": [{"category": name, "enabled": True} for name in categories]}}]
        self.logs[key] = ([[table, f"2026-10-{day:02d}T00:00:00Z", count] for table, day, count in tables], [list(item) for item in operations])

    def bill_each_day(self, resource_id, meter, quantity, days=BILL_DAYS, cost=0.1):
        self.lines += [(resource_id, day, meter, cost, quantity) for day in days]


def gadgets(count=1):
    estate = SignalEstate()
    estate.rows = [row(PARENT, f"g{n}") for n in range(1, count + 1)]
    estate.cost_rows = [(SUB, 10.0, item["id"].lower(), "Example Service") for item in estate.rows]
    estate.no_metrics = {PARENT}
    return estate


def opened(estate, kind=PARENT):
    box = toolbox(estate)
    ask(box, "list_resources", type=kind)
    return box


def rows_of(answer, handle="r1"):
    """The rows of a resource in an answer of the tool, by the name of the signal, with the cells under the names of the columns."""
    return {item[1]: dict(zip(signals.COLUMNS, item)) for table in answer["tables"] for item in table["rows"] if item[0] == handle}


def record_of(answer, handle="r1"):
    return next(item for item in answer["resources"] if item["handle"] == handle)


class TheBill(unittest.TestCase):
    def test_a_resource_gets_a_row_for_each_meter_with_its_source_kind_and_word_and_the_answer_says_which_days_it_covers(self):
        estate = gadgets()
        estate.bill_each_day(estate.id_of("g1"), UNIT_ROW, 96.0)
        answer = ask(opened(estate), "signals", handles=["r1"])
        found = rows_of(answer)["Billed Agent Unit"]
        self.assertEqual((found["source"], found["kind"], found["unit"], found["total"], found["min"], found["max"], found["observed"], found["word"], found["flat"]),
                         ("bill", "unknown", "1", 2880, 96, 96, 30, "flat", True))
        self.assertEqual(answer["windows"], {"bill": ["2026-10-02", "2026-10-31"], "other": ["2026-10-05", "2026-11-03"]})
        self.assertEqual(answer["tables"][0]["cols"], list(signals.COLUMNS))
        self.assertEqual(answer["tables"][0]["type"], PARENT)

    def test_the_signal_is_kept_as_a_measurement_with_where_it_came_from_so_that_a_claim_can_cite_it_and_code_can_confirm_it(self):
        estate = gadgets()
        estate.bill_each_day(estate.id_of("g1"), QUERIES_ROW, 7.0)
        box = opened(estate)
        ask(box, "signals", handles=["r1"])
        kept = box.evidence["r1"]["metrics"]["Billed Queries 1M"]
        self.assertEqual((kept["total"], kept["days_with_data"], kept["days"], kept["unit"], kept["totals"]), (210, 30, 30, "1M", [210]))
        self.assertEqual((kept["source"], kept["kind"], kept["word"], kept["start"], kept["end"]), ("bill", "volume", "flat", "2026-10-02", "2026-10-31"))
        self.assertTrue(signals.shows_use(kept["source"], kept["kind"], [kept["total"]]), "a quantity of volume shows use")

    def test_a_charge_that_repeats_for_a_unit_that_says_nothing_shows_no_use_to_a_check_and_is_read_once_in_a_run(self):
        estate = gadgets()
        estate.bill_each_day(estate.id_of("g1"), UNIT_ROW, 96.0)
        box = opened(estate)
        ask(box, "signals", handles=["r1"])
        kept = box.evidence["r1"]["metrics"]["Billed Agent Unit"]
        self.assertFalse(signals.shows_use(kept["source"], kept["kind"], [kept["total"]]))
        before = len(estate.calls_to("costmanagement"))
        ask(box, "signals", handles=["r1"])
        self.assertEqual(len(estate.calls_to("costmanagement")), before, "a read is made once in a run")

    def test_a_meter_that_the_peers_have_and_the_resource_lacks_is_absent_with_the_count_of_peers_and_never_a_zero(self):
        estate = gadgets(3)
        for name in ("g2", "g3"):
            estate.bill_each_day(estate.id_of(name), QUERIES_ROW, 5.0)
        estate.bill_each_day(estate.id_of("g1"), UNIT_ROW, 1.0)
        for name in ("g2", "g3"):
            estate.bill_each_day(estate.id_of(name), UNIT_ROW, 1.0)
        answer = ask(opened(estate), "signals", handles=["r1"])
        absent = rows_of(answer)["Billed Queries 1M"]
        self.assertEqual((absent["word"], absent["total"], absent["peers_with"], absent["peers_of"], absent["kind"]), ("absent", None, 2, 3, "volume"))
        self.assertEqual(rows_of(answer)["Billed Agent Unit"]["peers_with"], 3)
        self.assertEqual(record_of(answer)["peers"], "read")

    def test_a_type_that_has_one_resource_has_no_peers_and_says_nothing_about_them(self):
        estate = gadgets(1)
        estate.bill_each_day(estate.id_of("g1"), UNIT_ROW, 3.0)
        answer = ask(opened(estate), "signals", handles=["r1"])
        found = rows_of(answer)["Billed Agent Unit"]
        self.assertEqual((found.get("peers_with"), found.get("peers_of")), (None, None))
        self.assertNotIn("peers", record_of(answer))
        asked = [c for c in estate.calls_to("costmanagement") if "PublisherType" in json.dumps(c["body"])]
        self.assertEqual(len(asked), 1, "the bill of the resource only: no read of the type")

    def test_a_refusal_and_a_failure_of_the_bill_are_words_and_never_a_row_of_zero(self):
        for status, word in ((403, tb.NOT_VISIBLE), (500, "unavailable")):
            estate = gadgets()
            estate.bill_status = status
            box = opened(estate)
            answer = ask(box, "signals", handles=["r1"])
            self.assertEqual(record_of(answer)["bill"], word, status)
            self.assertEqual(rows_of(answer), {}, "no row says nothing of what was not read")
            self.assertNotIn("metrics", box.evidence["r1"])

    def test_the_name_of_a_meter_reaches_the_agent_only_from_the_platform_and_in_a_plain_alphabet(self):
        estate = gadgets()
        estate.bill_each_day(estate.id_of("g1"), ("Example", "Example", HOSTILE, "1M", "Microsoft"), 1.0)
        estate.bill_each_day(estate.id_of("g1"), ("Example", "Example", "Seller Offer", "1M", "Marketplace"), 1.0)
        answer = ask(opened(estate), "signals", handles=["r1"])
        self.assertEqual(sorted(rows_of(answer)), ["Billed other", "Billed other 2"])
        text = json.dumps(answer)
        for marker in (*MARKERS, "Seller Offer", "g1"):
            self.assertNotIn(marker, text)

    def test_a_line_with_no_quantity_is_unread_and_not_a_zero(self):
        estate = gadgets()
        estate.lines += [(estate.id_of("g1"), day, UNIT_ROW, 0.1, None) for day in BILL_DAYS]
        found = rows_of(ask(opened(estate), "signals", handles=["r1"]))["Billed Agent Unit"]
        self.assertEqual((found["word"], found["total"]), ("unread", None))


class TheLogs(unittest.TestCase):
    def test_a_resource_that_offers_no_category_of_logs_is_no_logs_and_no_query_is_made(self):
        estate = gadgets()
        estate.bill_each_day(estate.id_of("g1"), UNIT_ROW, 1.0)
        answer = ask(opened(estate), "signals", handles=["r1"])
        self.assertEqual((record_of(answer)["logs"], record_of(answer)["log_categories"], record_of(answer)["log_categories_on"]), ("no-logs", 0, 0))
        self.assertEqual(estate.calls_to("api.loganalytics"), [])

    def test_rows_of_the_logs_are_named_by_table_and_operation_with_the_rows_that_the_list_covers_and_they_never_show_use(self):
        estate = gadgets()
        box = opened(estate)
        estate.send_logs(estate.id_of("g1"), [("AzureDiagnostics", day, 18) for day in range(10, 20)], [("List.Items", 100), ("List.Other", 80)])
        answer = ask(box, "signals", handles=["r1"])
        record = record_of(answer)
        self.assertEqual((record["logs"], record["log_categories"], record["log_categories_on"], record["table_rows"], record["listed_rows"]), ("rows", 1, 1, 180, 180))
        found = rows_of(answer)
        self.assertEqual((found["Logged AzureDiagnostics"]["total"], found["Logged AzureDiagnostics"]["observed"], found["Logged AzureDiagnostics"]["source"]), (180, 10, "logs"))
        self.assertEqual(found["Logged AzureDiagnostics List.Items"]["total"], 100)
        for signal in box.evidence["r1"]["metrics"].values():
            self.assertFalse(signals.shows_use(signal["source"], signal.get("kind"), [signal["total"]]), "rows of logs never show use in code")
        self.assertEqual(len(estate.calls_to("api.loganalytics")), 2)

    def test_the_copy_of_the_activity_log_is_no_log_of_the_resource_and_a_workspace_with_no_row_is_none_found(self):
        estate = gadgets()
        box = opened(estate)
        estate.send_logs(estate.id_of("g1"), [("AzureActivity", 12, 170)])
        answer = ask(box, "signals", handles=["r1"])
        self.assertEqual((record_of(answer)["logs"], rows_of(answer)), ("none-found", {}))

    def test_a_refusal_of_the_query_is_not_visible_and_a_failure_is_unread_and_neither_is_a_zero(self):
        for status, word in ((403, "not-visible"), (500, "unread")):
            estate = gadgets()
            box = opened(estate)
            estate.send_logs(estate.id_of("g1"), [("AzureDiagnostics", 12, 1)])
            estate.logs[estate.id_of("g1").lower()] = status
            answer = ask(box, "signals", handles=["r1"])
            self.assertEqual((record_of(answer)["logs"], rows_of(answer)), (word, {}), status)

    def test_a_resource_of_a_type_that_takes_no_diagnostic_setting_is_no_logs(self):
        estate = gadgets()
        box = opened(estate)
        estate.settings[estate.id_of("g1").lower()] = 404
        estate.categories[estate.id_of("g1").lower()] = 400
        self.assertEqual(record_of(ask(box, "signals", handles=["r1"]))["logs"], "no-logs")

    def test_at_most_four_reads_of_the_logs_run_at_the_same_time(self):
        estate = gadgets(8)
        box = opened(estate)
        estate.pause_logs = 0.05
        for item in estate.rows:
            estate.send_logs(item["id"], [("AzureDiagnostics", 12, 1)])
        ask(box, "signals", handles=[f"r{n}" for n in range(1, 9)])
        self.assertTrue(1 < estate.logs_busiest <= tb.LOG_SLOTS, estate.logs_busiest)


class TheAlertHistory(unittest.TestCase):
    def rules(self, *fired):
        estate = SignalEstate()
        estate.rows = [row(RULE, f"rule{n}") for n in range(1, len(fired) + 1)]
        estate.cost_rows = [(SUB, 1.0, item["id"].lower(), "Example Service") for item in estate.rows]
        estate.no_metrics = {RULE}
        estate.alerts = [{"rule": estate.id_of(f"rule{n}").lower(), "fired": count} for n, count in enumerate(fired, 1) if count]
        return estate

    def test_a_rule_that_fired_shows_use_and_one_that_did_not_is_absent_with_no_observed_day(self):
        estate = self.rules(3, 0)
        box = opened(estate, RULE)
        answer = ask(box, "signals", handles=["r1", "r2"])
        self.assertEqual([(rows_of(answer, h)["Alerts fired"]["word"], rows_of(answer, h)["Alerts fired"]["total"], rows_of(answer, h)["Alerts fired"]["observed"]) for h in ("r1", "r2")],
                         [("nonzero", 3, 0), ("absent", 0, 0)])
        first, second = (box.evidence[h]["metrics"]["Alerts fired"] for h in ("r1", "r2"))
        self.assertTrue(signals.shows_use(first["source"], first.get("kind"), [first["total"]]))
        self.assertFalse(signals.shows_use(second["source"], second.get("kind"), [second["total"]]))
        self.assertFalse(signals.backs_no_use(second["source"]), "a rule that did not fire is no measured zero")
        self.assertEqual(len([c for c in estate.calls if "signals-alerts" in json.dumps(c["body"])]), 1, "one read of the history for all the rules")

    def test_a_history_that_the_platform_cut_short_is_unread_and_not_a_count_that_leaves_rules_out(self):
        estate = self.rules(3, 0)
        estate.alerts_truncated = True
        answer = ask(opened(estate, RULE), "signals", handles=["r1", "r2"])
        self.assertEqual([rows_of(answer, h)["Alerts fired"]["word"] for h in ("r1", "r2")], ["unread", "unread"])


class TheMetricsOfTheParent(unittest.TestCase):
    def parts(self, *names, series=None):
        estate = SignalEstate()
        estate.rows = [row(PARENT, "g1")]
        parent_id = estate.id_of("g1")
        estate.rows += [child_of(parent_id, name) for name in names]
        estate.cost_rows = [(SUB, 5.0, item["id"].lower(), "Example Service") for item in estate.rows]
        estate.no_metrics = {CHILD}
        estate.definitions[PARENT] = [definition("Requests", "Count", "Total", dimensions=[{"value": DIMENSION}], metricAvailabilities=grains("P1D", "PT1H", "PT5M")),
                                      definition("Fine Requests", "Count", "Total", dimensions=[{"value": "EndpointArmResourceId"}], metricAvailabilities=grains("PT1M")),
                                      definition("Sizes", "Bytes", "Total", dimensions=[{"value": "Direction"}], metricAvailabilities=grains("P1D"))]
        for name, values in (series or {}).items():
            estate.splits.setdefault((parent_id.lower(), "Requests"), {})[name] = values
        return estate

    @staticmethod
    def daily(total, days=range(5, 31)):
        return [at(f"2026-10-{day:02d}T00:00:00Z", total=total) for day in days]

    def test_a_series_of_the_parent_that_is_named_for_the_resource_by_its_type_and_name_is_its_signal_and_shows_use(self):
        estate = self.parts("p1", "p2", series={"ports/p1": self.daily(30), "ports/p2": self.daily(0), "ports/other": self.daily(9), "p1": self.daily(5), "12345": self.daily(7)})
        box = opened(estate, CHILD)
        answer = ask(box, "signals", handles=["r1", "r2"])
        self.assertEqual({h: record_of(answer, h).get("parent") for h in ("r1", "r2")}, {"r1": "read", "r2": "read"})
        first, second = rows_of(answer, "r1")["Requests by EndpointId"], rows_of(answer, "r2")["Requests by EndpointId"]
        self.assertEqual((first["source"], first["word"], first["total"], first["observed"]), ("parent-metric", "nonzero", 780, 26))
        self.assertEqual((second["word"], second["total"], second["observed"]), ("silent", 0, 26))
        kept = box.evidence["r1"]["metrics"]["Requests by EndpointId"]
        self.assertTrue(signals.shows_use(kept["source"], kept.get("kind"), [kept["total"]]))
        zero = box.evidence["r2"]["metrics"]["Requests by EndpointId"]
        self.assertTrue(signals.backs_no_use(zero["source"]), "a measured zero of a platform metric of the parent backs a claim of no use")

    def test_a_resource_that_no_series_names_has_no_signal_and_the_value_that_is_only_a_name_or_a_number_names_none(self):
        estate = self.parts("p1", "p3", series={"ports/p1": self.daily(30), "p3": self.daily(8), "12345": self.daily(2)})
        answer = ask(opened(estate, CHILD), "signals", handles=["r2"])
        self.assertEqual((rows_of(answer, "r2"), record_of(answer, "r2")["parent"]), ({}, "none-found"))

    def test_a_metric_that_needs_more_than_one_request_is_not_read_and_the_answer_says_so(self):
        estate = self.parts("p1", series={"ports/p1": self.daily(30)})
        answer = ask(opened(estate, CHILD), "signals", handles=["r1"])
        asked = {call["query"]["metricnames"][0] for call in estate.requests()}
        self.assertEqual(asked, {"Requests"}, "the metric whose finest grain is a minute is left out, and a dimension that names no part is not split")
        self.assertTrue(any("were not made" in text for text in answer["unchecked"]), answer["unchecked"])

    def test_a_type_that_offers_platform_metrics_of_its_own_is_not_read_through_its_parent(self):
        estate = self.parts("p1", series={"ports/p1": self.daily(30)})
        estate.no_metrics = set()
        estate.definitions[CHILD] = [definition("Own Metric")]
        answer = ask(opened(estate, CHILD), "signals", handles=["r1"])
        self.assertEqual(estate.requests(), [])
        self.assertNotIn("parent", record_of(answer, "r1"))
        self.assertEqual(record_of(answer, "r1")["metrics_offered"], 1)

    def test_a_read_of_the_parent_that_fails_leaves_no_zero_and_is_not_called_none_found(self):
        estate = self.parts("p1", series={"ports/p1": self.daily(30)})
        estate.refuse = {"Requests"}
        answer = ask(opened(estate, CHILD), "signals", handles=["r1"])
        self.assertEqual((rows_of(answer, "r1"), record_of(answer, "r1")["parent"]), ({}, "unavailable"))
        self.assertTrue(any("were not made" in text for text in answer["unchecked"]))

    def test_a_parent_that_has_no_metric_split_by_a_dimension_that_may_name_a_part_says_so(self):
        estate = self.parts("p1")
        estate.definitions[PARENT] = [definition("Sizes", "Bytes", "Total", dimensions=[{"value": "Direction"}], metricAvailabilities=grains("P1D"))]
        answer = ask(opened(estate, CHILD), "signals", handles=["r1"])
        self.assertEqual((record_of(answer, "r1")["parent"], estate.requests()), ("no-dimension", []))


class TheCall(unittest.TestCase):
    def test_a_call_that_has_no_time_left_reads_nothing_and_says_that_the_resource_was_not_read(self):
        estate = gadgets()
        estate.bill_each_day(estate.id_of("g1"), UNIT_ROW, 5.0)
        box = opened(estate)
        box.budget_seconds = 0.0
        answer = ask(box, "signals", handles=["r1"])
        self.assertEqual((answer["unread"], answer["tables"], answer["resources"]), (["r1"], [], []))
        self.assertNotIn("metrics", box.evidence["r1"])
        box.budget_seconds = 60.0
        self.assertEqual(rows_of(ask(box, "signals", handles=["r1"]))["Billed Agent Unit"]["word"], "flat", "a later call goes on from where this one stopped")

    def test_a_part_of_another_resource_has_no_signal_of_its_own(self):
        estate = gadgets()
        box = opened(estate)
        box._by_handle["r1"].part_of = "somewhere"
        answer = ask(box, "signals", handles=["r1"])
        self.assertEqual((answer["unread"], answer["tables"]), (["r1"], []))
        self.assertTrue(any("part" in text for text in answer["unchecked"]))

    def test_a_handle_that_no_answer_showed_and_too_many_handles_are_refused_with_words(self):
        box = opened(gadgets())
        self.assertEqual(ask(box, "signals", handles=["r9"]), {"error": "unknown-handle"})
        self.assertEqual(ask(box, "signals", handles=[f"r{n}" for n in range(1, 14)]), {"error": "bad-arguments"})

    def test_the_answer_of_twelve_resources_fits_under_the_cap_and_names_what_it_left_out(self):
        estate = gadgets(12)
        for item in estate.rows:
            for n in range(6):
                estate.bill_each_day(item["id"], (f"Example {n}", f"Part {n}", f"Meter Number {n} of a long name for the table", "1M", "Microsoft"), 1234567.891 + n)
        box = opened(estate)
        text = box.call("signals", {"handles": [f"r{n}" for n in range(1, 13)]})
        self.assertLessEqual(len(text), tb.MEASURE_RESULT_CHARS)
        self.assertEqual(tb.result_cap("signals"), tb.MEASURE_RESULT_CHARS)
        answer = json.loads(text)
        self.assertEqual(len(answer["resources"]), 12)
        self.assertTrue(all(len(table["rows"]) <= 72 for table in answer["tables"]))

    def test_only_the_signals_that_the_answer_showed_are_kept_as_evidence(self):
        estate = gadgets(12)
        for item in estate.rows:
            for n in range(6):
                estate.bill_each_day(item["id"], (f"Example {n}", f"Part {n}", f"Meter Number {n} of a long name for the table", "1M", "Microsoft"), 1234567.891 + n)
        box = opened(estate)
        answer = json.loads(box.call("signals", {"handles": [f"r{n}" for n in range(1, 13)]}))
        shown = sum(len(table["rows"]) for table in answer["tables"])
        self.assertEqual(sum(len(box.evidence[h].get("metrics", {})) for h in box.evidence), shown)

    def test_a_signal_never_replaces_a_platform_metric_of_the_same_name(self):
        estate = gadgets()
        box = opened(estate)
        box.evidence["r1"]["metrics"] = {"Billed Agent Unit": {"total": 1, "max": 1, "average": 1, "days_with_data": 1, "days": 30, "unit": "Count", "totals": [1]}}
        box._record_signal("r1", signals.Signal("Billed Agent Unit", signals.BILL, signals.FLAT, 5, observed=3))
        self.assertEqual(box.evidence["r1"]["metrics"]["Billed Agent Unit"]["total"], 1)
        self.assertNotIn("source", box.evidence["r1"]["metrics"]["Billed Agent Unit"])

    def test_code_can_read_the_signals_without_a_call_of_the_tool(self):
        estate = gadgets()
        estate.bill_each_day(estate.id_of("g1"), QUERIES_ROW, 4.0)
        box = opened(estate)
        calls, log = box._calls, len(box.log)
        self.assertEqual(box.hold_signals(["r1", "r77"]), (1, []))
        self.assertEqual((box._calls, len(box.log)), (calls, log))
        self.assertEqual(box.evidence["r1"]["metrics"]["Billed Queries 1M"]["total"], 120)

    def test_the_description_defines_the_words_and_names_no_kind_of_resource(self):
        text = tb.TOOLS["signals"].description.lower()
        for word in ("nonzero", "flat", "silent", "short", "absent", "unread", "volume", "capacity", "unknown", "peers_with"):
            self.assertIn(word, text)
        self.assertIn(str(signals.MEASURED_DAYS), text)


if __name__ == "__main__":
    unittest.main()

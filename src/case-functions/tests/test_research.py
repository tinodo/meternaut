import datetime as dt
import json
import re
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from support import ENV, FOUNDRY_ENDPOINT, NOW, SUBSCRIPTION, LogCapture, fixed_clock
from cases import agents, config, control, research, shadow, shadow_agenda as agenda
from cases.foundry import AgentRun, FoundryError, Salvageable, definition_of
from cases.http import Client, Refused, foundry_calls
from cases.store import RESEARCH, table_calls
from cases.toolbox import SPECS
from cases.web import activity
from test_billing_shadow import ACCOUNT, METER, OTHER, REQUEST as SNAPSHOT_ID, RESOURCE, Services, answer, group_names
from test_control import FakeMessage
from test_web_support import Console, MAYA, OPS

REQUEST = "e" * 32
LABEL = "Example Processing Hours"
STATE = "widgets.properties.connectionState.status"
PERIOD = {"first": "2026-10-01", "last": "2026-10-31"}
RESEARCH_ENV = {**ENV, "STORE_ACCOUNT_NAME": ACCOUNT, "INVESTIGATE": "true", "FOUNDRY_MODEL_INVESTIGATOR": "aigateway/gpt-5.5"}


class TableAndPolicy:
    def __init__(self):
        source = Services()
        if not source.deploy()[-1]["ok"]:
            raise AssertionError("the billing fixture did not finish")
        self.identity = source.token
        self.billing = source.entities
        self.saved = {}
        self.calls = []
        self.meter_answer = answer(["ResourceGuid", "Meter", "Currency", "Cost"], [[METER, LABEL, "USD", 12]])

    def __call__(self, method, url, headers, body, timeout, *limits):
        path = urlsplit(url).path
        value = json.loads(body) if body else None
        self.calls.append((method, path))
        if (method, path) == ("POST", f"/subscriptions/{SUBSCRIPTION}/providers/Microsoft.CostManagement/query"):
            expected = {"and": [{"dimensions": {"name": name, "operator": "In", "values": [item]}}
                                for name, item in (("ResourceGuid", METER), ("ResourceId", RESOURCE.lower()))]}
            if (value["dataset"].get("filter") != expected or group_names(value) != ("ResourceGuid", "Meter") or value["type"] != "ActualCost"
                    or value["timePeriod"] != {"from": PERIOD["first"] + "T00:00:00Z", "to": PERIOD["last"] + "T23:59:59Z"}):
                raise AssertionError("meter lookup is not bound to the selected billing cell")
            return self.meter_answer
        if method == "POST" and path.endswith("/Microsoft.ResourceGraph/resources"):
            if value["subscriptions"] != [SUBSCRIPTION] or RESOURCE.lower() not in value["query"] or "policyinsights/policystates" not in value["query"]:
                raise AssertionError("policy read is not scoped to the billed resource")
            return 200, {}, b'{"data":[{"state":"Compliant","evaluations":2}]}'
        if (method, path) == ("POST", "/Tables") and value == {"TableName": RESEARCH}:
            return 204, {}, b""
        if (method, path) == ("POST", f"/{RESEARCH}"):
            key = value["PartitionKey"], value["RowKey"]
            if key in self.saved:
                return 409, {}, b""
            self.saved[key] = value
            return 204, {}, b""
        match = re.fullmatch(r"/(\w+)\(PartitionKey='([^']+)',RowKey='([^']+)'\)", path)
        if method == "GET" and match:
            table, partition, key = match.groups()
            if table == "mnswitches":
                return 404, {}, b""
            records = self.billing if table == shadow.TABLE else self.saved
            row = records.get((partition, key))
            return (200, {}, json.dumps(row).encode()) if row else (404, {}, b"")
        raise AssertionError(f"unexpected research call: {method} {path}")

    def record(self, key):
        return shadow.Checkpoint.from_json(self.saved[REQUEST, key]["data"]).evidence

    def run(self, env=RESEARCH_ENV, *, now=NOW, checkpoint_only=False):
        with LogCapture() as logs:
            research.run_research(REQUEST, SNAPSHOT_ID, env, clock=lambda: now, transport=self, fetch=self.identity, sleep=lambda _: None, checkpoint_only=checkpoint_only)
            return logs.events()


class SavedTools:
    specs = SPECS

    def __init__(self, arm, scopes, now, notes):
        if scopes != (SUBSCRIPTION,):
            raise AssertionError("unexpected tool scope")
        self.handles, self.evidence, self.log = {}, {}, []

    def select(self, resources):
        if resources != (RESOURCE.lower(),):
            raise AssertionError("inventory was not filtered to exact billed resources")
        self.handles = {"r1": SimpleNamespace(resource_id=RESOURCE, resource_type="microsoft.example/things", name="one")}
        self.evidence = {"r1": {"type": "things"}}
        return {"r1": "microsoft.example/things"}

    def call(self, name, args):
        self.log.append({"name": name, "arguments": args, "ok": True})
        if name == "metric_summary" and args.get("handles") == ["r1"]:
            self.evidence["r1"]["metrics"] = {"Operations": {"total": 42, "days": 30, "days_with_data": 30, "unit": "Count"}}
        elif name == "describe":
            self.evidence["r1"]["properties"] = {STATE: "Disconnected", "capacity": 2, "sizes": ["Small", "Large"], "shared": False}
        return "{}"


class ExistingAgent:
    def __init__(self, endpoint, client, token, redact):
        if endpoint != FOUNDRY_ENDPOINT:
            raise AssertionError("unexpected project")
        self.client = client

    def read_agent(self, name):
        spec = agents.investigator(config.load(RESEARCH_ENV), SPECS)
        return {"version": "11", "definition": definition_of(spec)} if name == spec.name else None

    def run(self, reference, prompt, handler, *, stop, max_calls, max_seconds, max_tokens, max_output_tokens, salvage=None):
        if reference != "meternaut-investigator:11" or (max_calls, max_tokens, max_output_tokens) != (research.MAX_CALLS, research.MAX_TOKENS, research.MAX_OUTPUT_TOKENS):
            raise AssertionError("the job did not use a bounded, pinned agent")
        if SUBSCRIPTION in prompt or RESOURCE in prompt or METER in prompt or '"r2"' in prompt:
            raise AssertionError("the prompt contains information outside this question")
        typed = json.loads(prompt)
        if (set(typed) != {"budget", "beat", "inquiry"} or set(typed["inquiry"]) != {"question", "charge", "startingPoints", "policy"}
                or typed["budget"] != {"toolCalls": research.MAX_CALLS} or typed["beat"] != {"number": 1, "of": 1, "focus": ["microsoft.example/things"]}
                or typed["inquiry"]["startingPoints"] != {"r1": "microsoft.example/things"} or typed["inquiry"]["question"] not in agenda.QUESTIONS.values()
                or typed["inquiry"]["charge"] != {"meter": LABEL, "period": PERIOD, "currency": "USD", "billed": "12", "resources": 1}):
            raise AssertionError("the question was not passed as typed evidence, or the input holds more than the question")
        result = AgentRun(text="{}", input_tokens=100, output_tokens=20)
        if stop(result) is not None:
            raise AssertionError("the approved fixture was held")
        if json.loads(handler("advisor_items", {"offset": None})).get("error") != "not-available-in-this-inquiry":
            raise AssertionError("the comparison with Advisor must stay out of the inquiry")
        handler("describe", {"handle": "r1"})
        handler("metric_summary", {"handles": ["r1"], "metric": "Operations", "metrics": None, "days": 30, "grain": None})
        result.calls = [{"name": "describe"}, {"name": "metric_summary"}]
        result.text = json.dumps({"examined": ["usage of the billed resources"], "findings": [
            {"handles": ["r1"], "basis": "other", "proposal": "investigate", "confidence": 0.6,
             "summary": "Check when the workload needs this charge.", "metric_evidence": [{"handle": "r1", "metric": "Operations", "total": n}]}
            for n in (42, 900)]})
        return result


class OneShadowInquiry(unittest.TestCase):
    def test_a_budget_that_is_reached_asks_for_the_answer_instead_of_losing_what_was_read(self):
        class AtLimit(ExistingAgent):
            def run(self, reference, prompt, handler, *, stop, salvage=None, **limits):
                handler("metric_summary", {"handles": ["r1"], "metric": "Operations", "metrics": None, "days": 30, "grain": None})
                reason = stop(AgentRun(text="", input_tokens=20_000, responses=research.MAX_RESPONSES))
                if not isinstance(reason, Salvageable) or salvage is None or salvage() <= 0:
                    raise AssertionError("the harness did not ask for the answer at its limit")
                return AgentRun(text=json.dumps({"examined": ["what it read"], "findings": []}), input_tokens=30_000, output_tokens=900,
                                responses=research.MAX_RESPONSES + 1, salvaged=True, calls=[{"name": "metric_summary"}])

        api = TableAndPolicy()
        with patch.object(research, "QuestionTools", SavedTools), patch.object(research, "Foundry", AtLimit):
            event = api.run()[-1]
        self.assertEqual((event["state"], event["hypotheses"], event["tokens"]), ("investigated", 0, 30_900))
        stored = api.record("result")
        self.assertTrue(stored["forcedAnswer"])
        self.assertEqual(stored["examined"], ["what it read"])

    def test_an_answer_that_was_asked_for_at_the_limit_may_end_over_the_target_by_one_step_but_no_more(self):
        class Forced(ExistingAgent):
            used = 0

            def run(self, reference, prompt, handler, *, stop, salvage=None, **limits):
                handler("describe", {"handle": "r1"})
                return AgentRun(text=json.dumps({"examined": ["what it read"], "findings": []}), input_tokens=self.used, output_tokens=0, responses=research.MAX_RESPONSES + 1,
                                salvaged=True, calls=[{"name": "describe"}])

        for used, state in ((research.MAX_TOKENS + research.RESERVE_TOKENS, "investigated"), (research.MAX_TOKENS + research.RESERVE_TOKENS + 1, "agent-budget")):
            with self.subTest(used=used):
                agent = type("Agent", (Forced,), {"used": used})
                api = TableAndPolicy()
                with patch.object(research, "QuestionTools", SavedTools), patch.object(research, "Foundry", agent):
                    self.assertEqual(api.run()[-1]["state"], state)

    def test_a_failure_of_the_service_keeps_its_words_and_what_was_read_before_it(self):
        class Fails(ExistingAgent):
            def run(self, reference, prompt, handler, *, stop, **limits):
                handler("describe", {"handle": "r1"})
                result = AgentRun(text="", input_tokens=9_000, responses=2)
                error = FoundryError("Foundry function output failed: HTTP 500; server_error: the service could not take the output")
                error.partial = result
                raise error

        api = TableAndPolicy()
        with patch.object(research, "QuestionTools", SavedTools), patch.object(research, "Foundry", Fails):
            event = api.run()[-1]
        stored = api.record("result")
        self.assertEqual((event["state"], event["tokens"], event["observations"]), ("agent-failed", 9_000, 1))
        self.assertEqual(stored["failure"], "Foundry function output failed: HTTP 500; server_error: the service could not take the output")
        self.assertEqual([item["tool"] for item in stored["reads"]], ["describe"])
        self.assertEqual(stored["sample"][0]["facts"][STATE], "Disconnected")

    def test_resources_that_cost_the_same_are_sampled_in_an_order_that_the_request_decides(self):
        charged = {f"/subscriptions/s/resourcegroups/g/providers/p/t/{name}": Decimal(1) for name in "abcdefgh"}
        charged["/subscriptions/s/resourcegroups/g/providers/p/t/dear"] = Decimal(5)
        picks = {salt: agenda.spread(charged, 3, salt) for salt in ("one", "two", "three", "four")}
        self.assertTrue(all(pick[0].endswith("/dear") and len(pick) == 3 for pick in picks.values()))
        self.assertEqual(picks["one"], agenda.spread(charged, 3, "one"))
        self.assertGreater(len({pick[1:] for pick in picks.values()}), 1)

    def test_ideas_are_held_with_what_code_confirmed_and_dropped_with_a_reason(self):
        toolbox = SavedTools(None, (SUBSCRIPTION,), NOW, [])
        toolbox.select((RESOURCE.lower(),))
        toolbox.evidence["r1"]["metrics"] = {"Operations": {"total": 42, "days": 30, "days_with_data": 30}}

        def idea(handles, evidence, summary, basis="low-usage"):
            return {"handles": handles, "basis": basis, "proposal": "investigate", "confidence": 0.5, "summary": summary, "metric_evidence": evidence}
        cite = [{"handle": "r1", "metric": "Operations", "total": 42}]
        answer_text = json.dumps({"examined": ["one", 7, "two"], "findings": [
            idea([], cite, "no handle"), idea(["r9"], cite, "unknown handle"), idea(["r1"], [], "no citation"),
            idea(["r1"], [{"handle": "r1", "metric": "Operations", "total": 41}], "wrong number"), idea(["r1"], cite, "proved"),
            idea(["r1"], [], "idle", "no-usage")]})
        held, dropped, examined = research._hypotheses(answer_text, toolbox, str)
        self.assertEqual([(item["hypothesis"], item["confirmed"]) for item in held], [("no citation", False), ("proved", True)])
        self.assertEqual(held[1]["measurements"], cite)
        self.assertEqual(held[1]["about"], [{"type": "microsoft.example/things", "name": "one"}])
        self.assertTrue(all(item["status"] == "needs-independent-review" for item in held))
        self.assertEqual([(item["why"], item["summary"]) for item in dropped],
                         [("malformed", ""), ("unknown-handle", "unknown handle"), ("citation-mismatch", "wrong number"), ("no-usage-unconfirmed", "idle")])
        self.assertEqual(examined, ["one", "two"])

    def test_every_tool_but_the_comparison_with_advisor_reaches_the_toolbox(self):
        toolbox = SavedTools(None, (SUBSCRIPTION,), NOW, [])
        toolbox.select((RESOURCE.lower(),))
        self.assertEqual(json.loads(research._toolbox_read(toolbox, "advisor_items", {})), {"error": "not-available-in-this-inquiry"})
        self.assertEqual(toolbox.log, [])
        for spec in SPECS:
            if spec.name not in research.WITHHELD:
                research._toolbox_read(toolbox, spec.name, {})
        self.assertEqual({call["name"] for call in toolbox.log}, {spec.name for spec in SPECS} - research.WITHHELD)

    def test_what_the_tools_showed_is_kept_as_typed_facts_and_a_record_that_is_too_long_loses_detail_first(self):
        toolbox = SavedTools(None, (SUBSCRIPTION,), NOW, [])
        toolbox.select((RESOURCE.lower(),))
        toolbox.handles["r2"] = SimpleNamespace(resource_id=RESOURCE + "2", resource_type="microsoft.example/others", name="two")
        toolbox.evidence["r2"] = {"properties": {"count": 7}, "type": "others"}
        toolbox.call("describe", {"handle": "r1"})
        toolbox.call("metric_summary", {"handles": ["r1"], "metric": "Operations"})
        sample = research._sample(toolbox, {"r1": "microsoft.example/things"}, ["r2"])
        self.assertEqual([(entry["name"], entry["origin"], entry["cited"]) for entry in sample], [("one", "billed", False), ("two", "found", True)])
        self.assertEqual(sample[0]["facts"], {STATE: "Disconnected", "capacity": 2, "sizes": ["Small", "Large"], "shared": False})
        self.assertEqual(sample[0]["measurements"], [{"metric": "Operations", "total": 42, "unit": "Count", "days": 30, "daysWithData": 30}])
        self.assertEqual(research._reads(toolbox, 0, str)[0], {"tool": "describe", "answered": True, "asked": "handle=r1"})
        self.assertEqual(research._reads(toolbox, 1, str, {1: 83.4})[0], {"tool": "metric_summary", "answered": True, "asked": "handles=r1 metric=Operations", "seconds": 83.4})

        def long(cited):
            return {"state": "investigated", "sample": [{"name": f"r{n}", "cited": cited(n), "facts": {f"key{k}" + "k" * 80: "v" * 60 for k in range(40)}, "measurements": [{"metric": "m"}]}
                                                      for n in range(8)], "reads": [{"tool": "describe"}]}
        kept = research._within_limit(long(lambda n: n == 0))
        self.assertTrue(kept["trimmed"])
        self.assertEqual([bool(entry.get("facts")) for entry in kept["sample"]], [True] + [False] * 7)
        kept = research._within_limit(long(lambda n: True))
        self.assertNotIn("facts", json.dumps(kept))
        self.assertEqual((len(kept["sample"]), kept["sample"][0]["measurements"], kept["reads"]), (8, [{"metric": "m"}], [{"tool": "describe"}]))
        self.assertNotIn("trimmed", research._within_limit({"state": "investigated", "sample": sample}))

    def test_consumes_the_saved_bill_and_holds_only_a_hypothesis_with_verifiable_evidence(self):
        api = TableAndPolicy()
        with patch.object(research, "QuestionTools", SavedTools), patch.object(research, "Foundry", ExistingAgent):
            event = api.run()[-1]
        self.assertEqual((event["type"], event["state"], event["questions"], event["resources"], event["observations"], event["hypotheses"]),
                         ("research.finished", "investigated", 1, 1, 2, 1))
        stored = api.record("result")
        self.assertEqual(stored["policy"]["transition"], "unknown")
        self.assertEqual(stored["meterLabel"], {"name": LABEL, "source": shadow.SOURCE, "state": "read"})
        self.assertEqual(stored["notes"][0]["measurements"], [{"handle": "r1", "metric": "Operations", "total": 42}])
        self.assertEqual((stored["notes"][0]["confirmed"], stored["notes"][0]["about"]), (True, [{"type": "microsoft.example/things", "name": "one"}]))
        self.assertEqual(stored["sample"], [{"type": "microsoft.example/things", "name": "one", "origin": "billed", "cited": True,
                                             "facts": {STATE: "Disconnected", "capacity": 2, "sizes": ["Small", "Large"], "shared": False},
                                             "measurements": [{"metric": "Operations", "total": 42, "unit": "Count", "days": 30, "daysWithData": 30}]}])
        self.assertEqual([{key: value for key, value in item.items() if key != "seconds"} for item in stored["reads"]],
                         [{"tool": "describe", "answered": True, "asked": "handle=r1"},
                          {"tool": "metric_summary", "answered": True, "asked": "handles=r1 metric=Operations days=30"}])
        self.assertTrue(all(isinstance(item["seconds"], float) and item["seconds"] >= 0 for item in stored["reads"]))
        self.assertEqual(stored["examined"], ["usage of the billed resources"])
        self.assertEqual([(item["why"], item["summary"]) for item in stored["dropped"]], [("citation-mismatch", "Check when the workload needs this charge.")])
        self.assertEqual((stored["tokens"], event["tokens"]), (120, 120))
        self.assertEqual((stored["decisionReady"], stored["advisor"]), (False, "not-compared"))
        self.assertNotIn(SUBSCRIPTION, json.dumps(event))
        self.assertNotIn(LABEL, json.dumps(event))

    def test_denied_ambiguous_or_mismatched_label_records_a_gap_without_calling_the_model(self):
        names = ["ResourceGuid", "Meter", "Currency", "Cost"]
        for reply, reason in (((403, {}, b'{"error":{"code":"AuthorizationFailed"}}'), "denied"),
                              (answer(names, [[OTHER, LABEL, "USD", 12]]), "label-unresolved"),
                              (answer(names, [[METER, LABEL, "USD", 8], [METER, "Other charge", "USD", 4]]), "label-unresolved")):
            with self.subTest(reason=reason):
                api = TableAndPolicy()
                api.meter_answer = reply
                with patch.object(research, "QuestionTools", SavedTools), patch.object(research, "Foundry") as foundry:
                    self.assertEqual(api.run()[-1]["state"], "meter-unresolved")
                foundry.assert_not_called()
                self.assertEqual(api.record("result")["meterLabel"], {"source": shadow.SOURCE, "state": reason})

    def test_next_model_response_is_refused_when_the_reserved_step_does_not_fit(self):
        near = research.MAX_TOKENS - 10_000

        class AtBudget(ExistingAgent):
            def run(self, reference, prompt, handler, *, stop, **limits):
                result = AgentRun(text="", input_tokens=near, responses=1)
                reason = stop(result)
                if reason is None:
                    raise AssertionError("the harness allowed a call without headroom")
                error = FoundryError("Foundry run stopped by the harness: " + reason)
                error.partial = result
                raise error

        api = TableAndPolicy()
        with patch.object(research, "QuestionTools", SavedTools), patch.object(research, "Foundry", AtBudget):
            self.assertEqual(api.run()[-1]["state"], "agent-budget")
        self.assertEqual(api.record("result")["tokens"], near)

    def test_stale_and_out_of_scope_billing_cannot_start_an_agent(self):
        for env, now, state in ((RESEARCH_ENV, NOW + dt.timedelta(days=8), "snapshot-stale"),
                                ({**RESEARCH_ENV, "SCOPE_SUBSCRIPTIONS": OTHER}, NOW, "invalid-snapshot")):
            with self.subTest(state=state):
                api = TableAndPolicy()
                with patch.object(research, "_explore") as explore:
                    self.assertEqual(api.run(env, now=now)[-1]["state"], state)
                explore.assert_not_called()
                self.assertFalse(any(method == "POST" and "ResourceGraph" in url for method, url in api.calls))

    def test_redelivery_only_reads_the_saved_result(self):
        api = TableAndPolicy()
        api.run(now=NOW + dt.timedelta(days=8))
        api.calls.clear()
        self.assertEqual(api.run(checkpoint_only=True)[-1]["state"], "snapshot-stale")
        self.assertEqual(api.calls, [("GET", f"/{RESEARCH}(PartitionKey='{REQUEST}',RowKey='result')")])

    def test_outbound_clients_have_no_capability_to_create_an_agent_or_publish_a_case(self):
        actor = Client(foundry_calls(FOUNDRY_ENDPOINT, definitions=False), str)
        store = Client(research.store_calls(ACCOUNT, SNAPSHOT_ID, REQUEST), str)
        console = Client(table_calls(ACCOUNT), str)
        arm = Client(research.ARM_READS, str)
        actor.check("POST", FOUNDRY_ENDPOINT + "/openai/v1/responses")
        for client, method, url in ((actor, "POST", FOUNDRY_ENDPOINT + "/agents"),
                                    (actor, "POST", FOUNDRY_ENDPOINT + "/agents/meternaut-investigator/versions"),
                                    (store, "POST", f"https://{ACCOUNT}.table.core.windows.net/mncases"),
                                    (store, "POST", f"https://{ACCOUNT}.table.core.windows.net/{shadow.TABLE}"),
                                    (console, "POST", f"https://{ACCOUNT}.table.core.windows.net/{RESEARCH}"),
                                    (arm, "GET", f"https://management.azure.com/subscriptions/{SUBSCRIPTION}/providers/Microsoft.Advisor/recommendations"),
                                    (arm, "PUT", "https://management.azure.com" + RESOURCE)):
            with self.subTest(method=method, url=url), self.assertRaises(Refused):
                client.check(method, url)

    def test_control_does_not_dispatch_other_jobs_or_accept_a_scope(self):
        called = []
        handle = lambda request, billing, **options: called.append((request, billing, options["checkpoint_only"]))
        payload = {"job": research.JOB, "requestId": REQUEST, "billingRequestId": SNAPSHOT_ID}
        with LogCapture() as logs:
            self.assertTrue(control.handle_message(FakeMessage(payload, NOW, 1), fixed_clock, research=handle))
            self.assertFalse(control.handle_message(FakeMessage({**payload, "scope": SUBSCRIPTION}, NOW, 1), fixed_clock, research=handle))
            self.assertTrue(control.handle_message(FakeMessage(payload, NOW - dt.timedelta(days=1), 2), fixed_clock, research=handle))
            (refusal,) = logs.events()
        self.assertEqual(called, [(REQUEST, SNAPSHOT_ID, False), (REQUEST, SNAPSHOT_ID, True)])
        self.assertEqual((refusal["type"], refusal["requestId"]), ("run.failed", REQUEST))
        self.assertNotIn(SNAPSHOT_ID, json.dumps(refusal))


class ResearchLedgerPage(unittest.TestCase):
    def test_ledger_requires_ops_and_escapes_held_model_text(self):
        console = Console()
        saved = ({"period": PERIOD, "selected": [{"question": "What drives this charge?", "why": "It ranked high.", "billedCost": "3456.789", "currency": "USD", "resourceCount": 48,
                                                  "cellCount": 52}]},
                 {"state": "investigated", "meterLabel": {"name": LABEL}, "policy": {"transition": "unknown"},
                  "notes": [{"hypothesis": "<b>Unverified</b>", "about": [{"type": "microsoft.example/things", "name": "thing-one"}], "confirmed": True},
                            {"hypothesis": "Needs a person", "confirmed": False}],
                  "reads": [{"tool": "describe", "answered": True, "asked": "handle=r1", "seconds": 83.4}, {"tool": "neighbors", "answered": True, "asked": "handle=r1 direction=refers_to"},
                            {"tool": "data_volume", "answered": False, "asked": ""}, {"tool": "<tool>", "answered": True}],
                  "failure": "Foundry function output failed: HTTP 500; <b>server_error</b>",
                  "sample": [{"type": "microsoft.example/things", "name": "thing-one", "origin": "billed", "cited": True,
                              "facts": {STATE: "Disconnected", "capacity": 2, "ratio": 0.5, "shared": False, "sizes": ["Small", "Large"]},
                              "measurements": [{"metric": "BytesIn", "total": 1234567, "unit": "Bytes", "days": 30, "daysWithData": 28},
                                               {"metric": "Ratio", "total": 0.5, "unit": "", "days": 30, "daysWithData": 30}]},
                             {"type": "microsoft.example/things", "name": "thing-two", "origin": "found", "facts": {}, "measurements": []}],
                  "examined": ["<i>usage</i> of the resources"], "trimmed": True,
                  "dropped": [{"why": "citation-mismatch", "proposal": "investigate", "summary": "<script>idea</script>"},
                              {"why": "no-usage-unconfirmed", "proposal": "delete", "summary": "idle"}], "tokens": 51234, "forcedAnswer": True})
        with patch.object(console.store, "research_get", return_value=saved):
            forbidden = console.get("/ops/research/" + REQUEST, oid=MAYA)
            page = console.get("/ops/research/" + REQUEST, oid=OPS)
        self.assertEqual((forbidden.status, page.status), (403, 200))
        self.assertIn("What drives this charge?", page.content)
        self.assertIn("Billed in the period: 3,456.79 USD for this meter, on 48 resources and 52 billing lines.", page.content)
        self.assertIn("Meter name from Cost Management: " + LABEL, page.content)
        for shown in ("thing-one (microsoft.example/things)", "BytesIn", "1,234,567", "28 of 30", "0.50", "No measurement was read", "51,234 model tokens",
                      "The numbers it cited did not match what the tools returned.", "was asked to write its answer from what it had already read",
                      "Resource settings", "handle=r1 direction=refers_to", "What a resource refers to and what refers to it", "Not answered", "Disconnected", "Billed for this charge, named in an idea",
                      "Found by the AI", "No setting was shown", "Small, Large", "no", "Code confirmed every measurement", "a person has to judge it", "About: thing-one (microsoft.example/things)",
                      "no measurement that code could confirm backs that claim", "Some detail of what the tools showed was left out", "83.4", "What stopped the AI, in the words of the service",
                      "Foundry function output failed: HTTP 500"):
            self.assertIn(shown, page.content)
        self.assertIn(STATE, page.content)
        self.assertIn("&lt;b&gt;server_error&lt;/b&gt;", page.text)
        self.assertIn("&lt;b&gt;Unverified&lt;/b&gt;", page.text)
        self.assertIn("&lt;i&gt;usage&lt;/i&gt; of the resources", page.text)
        self.assertIn("&lt;script&gt;idea&lt;/script&gt;", page.text)
        self.assertIn("&lt;tool&gt;", page.text)
        self.assertNotIn("<script>idea", page.text)
        self.assertIn("No change is ready", page.content)

    def test_every_tool_has_words_on_the_ledger(self):
        self.assertEqual({spec.name for spec in SPECS} - set(activity.RESEARCH_READS), set())

    def test_a_record_from_before_the_figures_were_kept_still_shows(self):
        console = Console()
        saved = ({"period": PERIOD, "selected": [{"question": "What drives this charge?", "why": "It ranked high."}]}, {"state": "investigated", "reads": []})
        with patch.object(console.store, "research_get", return_value=saved):
            page = console.get("/ops/research/" + REQUEST, oid=OPS)
        self.assertEqual(page.status, 200)
        self.assertNotIn("Billed in the period", page.content)
        self.assertIn("No change is ready", page.content)

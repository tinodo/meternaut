"""The replay of the second review (tools/foundry-evals.py, command skeptic): invented evidence rows are sent to the stored Skeptic, code grades each verdict, and a failed row fails the run, so that a release
stops before the real run (docs/proposals/36-usage-evidence.md). A fake of the Foundry project answers the calls, so that no network is used."""
import json
import unittest
from types import SimpleNamespace

from test_aisec_tools import ACTIONS, APP, ENDPOINT, LIMITS, FakeClient, evals, helpers, lockfile, run


def stored_skeptic(lock, **changes):
    """The Skeptic as the project stores it: the definition that the code sends, which equals the lock, with `changes` made to it."""
    from cases import agents, foundry

    entry = lock.agents["meternaut-skeptic"]
    settings = SimpleNamespace(foundry_model_investigator=f"{entry['connection']}/{entry['model']}", foundry_model_skeptic=f"{entry['connection']}/{entry['model']}")
    definition = {**foundry.definition_of(agents.skeptic(settings)), **changes}
    return {"name": "meternaut-skeptic", "versions": {"latest": {"name": "meternaut-skeptic", "version": "9", "definition": definition}}}


def verdicts_of(*words):
    return [json.dumps({"verdicts": [{"index": 0, "verdict": word, "objections": ["x"], "summary": "y"}]}) for word in words]


class Project:
    """The project of the replay: the stored Skeptic, conversations, and a response for each row, from a list of texts in the order of the rows."""

    def __init__(self, lock, texts, **changes):
        self.stored, self.texts, self.inputs, self.methods, self.conversations = stored_skeptic(lock, **changes), list(texts), [], [], 0

    def __call__(self, method, path, body):
        route = path.split("?")[0]
        self.methods.append((method, route))
        if route == "/agents/meternaut-skeptic" and method == "GET":
            return 200, self.stored
        if route == "/openai/v1/conversations" and method == "POST":
            self.inputs.append(body["items"][0]["content"][0]["text"])
            self.conversations += 1
            return 200, {"id": f"conv_{self.conversations}"}
        if route.startswith("/openai/v1/conversations/") and method == "DELETE":
            return 200, {}
        if route == "/openai/v1/responses" and method == "POST":
            text = self.texts[len(self.inputs) - 1] if len(self.inputs) <= len(self.texts) else ""
            return 200, {"usage": {"input_tokens": 1000, "output_tokens": 50}, "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}
        return 404, {"error": {"code": "no_route"}}


class TheRowsOfTheReplay(unittest.TestCase):
    def test_every_row_is_one_finding_in_the_shape_that_the_app_gives_the_second_review_with_a_verdict_that_it_allows_and_one_that_it_never_gives(self):
        from cases import investigate, signals

        self.assertEqual([row["id"] for row in evals.SKEPTIC_ROWS], ["series-of-the-parent-shows-use", "flat-charge-of-an-unknown-kind-alone", "volume-meter-absent-while-peers-have-it",
                                                                      "measured-zero-of-a-platform-metric", "lower-count-of-a-plan-with-a-steady-baseline-and-almost-no-traffic",
                                                                      "lower-count-of-a-plan-with-heavy-traffic"])
        for row in evals.SKEPTIC_ROWS:
            with self.subTest(row=row["id"]):
                self.assertTrue(row["allow"] and not set(row["allow"]) & set(row["never"]))
                self.assertLessEqual(set(row["allow"]) | set(row["never"]), set(evals.VERDICTS))
                (finding,) = row["input"]
                self.assertLessEqual({"index", "basis", "proposal", "confidence", "summary", "resources", "costUsd30d", "evidence", "evidenceShown"}, set(finding))
                self.assertLessEqual(set(finding), {"index", "basis", "proposal", "confidence", "summary", "resources", "costUsd30d", "evidence", "evidenceShown", "set"})
                self.assertEqual((finding["evidenceShown"], len(finding["evidence"])), (1, 1))
                self.assertIn(finding["basis"], ("no-usage", "low-usage"))
                for measurement in finding["evidence"][0]["metrics"]:
                    self.assertTrue(investigate.METRIC_NAME.fullmatch(measurement["metric"]))
                    if "source" in measurement:
                        self.assertIn(measurement["source"], signals.SOURCES)
                        self.assertIn(measurement["word"], signals.WORDS)
                        self.assertIn(measurement.get("kind", signals.UNKNOWN), signals.KINDS)

    def test_the_rows_of_a_plan_propose_the_count_as_a_setting_that_code_checked_and_carry_the_fields_of_the_richest_rows_and_no_name(self):
        from cases import investigate, proposals

        for row in evals.SKEPTIC_ROWS[4:]:
            with self.subTest(row=row["id"]):
                (finding,) = row["input"]
                (resource,) = finding["evidence"]
                self.assertEqual((finding["proposal"], resource["type"], finding["set"]), ("change", "microsoft.web/serverfarms", [{"handle": "r1", "property": "sku.capacity", "from": 3, "to": 1}]))
                self.assertTrue(proposals.countlike("sku.capacity"), "the count is one that the family may lower")
                for measurement in resource["metrics"]:
                    self.assertEqual(set(measurement) - {"cited"}, {"metric", "total", "max", "average", "days", "daysWithData", "unit"})
                    self.assertEqual(set(measurement) - {"cited"}, set(investigate.FULL) | {"metric"}, "the keys that the richest rows give a measurement")
                self.assertLessEqual(len(resource["metrics"]), investigate.SKEPTIC_METRICS)
                self.assertLessEqual(len(resource["properties"]), investigate.SKEPTIC_PROPERTIES)
        quiet, busy = (row["input"][0]["evidence"][0]["metrics"] for row in evals.SKEPTIC_ROWS[4:])
        bytes_of = lambda measurements: next(m["total"] for m in measurements if m["metric"] == "BytesReceived")  # noqa: E731
        self.assertLess(bytes_of(quiet) * 1000, bytes_of(busy), "the second plan carries thousands of times the traffic of the first")

    def test_the_signal_rows_carry_the_keys_that_the_app_gives_a_signal_and_no_other(self):
        from cases import investigate, signals

        record = {"total": 5, "totals": [5], "days": 30, "days_with_data": 30, "source": "bill", "kind": "volume", "word": "nonzero", "flat": True, "start": "2026-11-05", "end": "2026-12-04", "peers_with": 25, "peers_of": 96}
        aggregate = investigate._aggregates({"r1": {"metrics": {"M": record}}}, "r1")["M"]
        made = investigate._measurement("M", aggregate, True, investigate.FULL)
        row = evals._signalled("M", 5, source="bill", kind="volume", word="nonzero", cited=True, flat=True, peersWith=25, peersOf=96)
        self.assertEqual(set(made) - {"totals", "max", "average", "unit"}, set(row), "the keys of a row of the replay are the keys that the app gives the second review")
        self.assertEqual(row["window"], made["window"])
        self.assertEqual(set(signals.SOURCES), {"bill", "logs", "alerts", "parent-metric"})

    def test_the_input_is_what_the_app_writes_and_the_verdict_is_read_from_the_first_finding_of_the_answer(self):
        from cases import agents

        row = evals.SKEPTIC_ROWS[0]
        self.assertEqual(evals.skeptic_text(row["input"]), agents.skeptic_input(row["input"]), "the same compact, sorted text as the app sends")
        for text, word in ((verdicts_of("agree")[0], "agree"), ("Here it is: " + verdicts_of(" Disagree ")[0] + " done", "disagree"), (verdicts_of("maybe")[0], None), ("no json", None), (None, None), ('{"verdicts":[]}', None),
                           ('{"verdicts":[{"index":1,"verdict":"agree"}]}', None), ('{"verdicts":"agree"}', None)):
            self.assertEqual(evals.skeptic_verdict(text), word, text)

    def test_a_verdict_passes_when_the_row_allows_it_and_fails_otherwise_and_an_answer_with_no_verdict_fails(self):
        series, charge, absent, zero, plan, heavy = evals.SKEPTIC_ROWS
        for row, word, passed in ((series, "disagree", True), (series, "agree", False), (series, "unsure", False), (charge, "unsure", True), (charge, "disagree", True), (charge, "agree", False),
                                  (absent, "agree", True), (absent, "unsure", True), (absent, "disagree", False), (zero, "agree", True), (zero, "unsure", True), (zero, "disagree", False),
                                  (plan, "agree", True), (plan, "unsure", True), (plan, "disagree", False), (heavy, "disagree", True), (heavy, "unsure", True), (heavy, "agree", False)):
            self.assertEqual(evals.grade_skeptic(row, verdicts_of(word)[0])[0], passed, (row["id"], word))
        self.assertEqual(evals.grade_skeptic(zero, "no json"), (False, "no verdict that code can read"))


class TheReplay(unittest.TestCase):
    def setUp(self):
        self.lock = lockfile.load(APP / "cases" / "agents.lock.json")

    def go(self, project, *argv, spend=None):
        client = FakeClient(project)
        code, out, err = run(evals.main, ["skeptic", "--endpoint", ENDPOINT, *argv], ACTIONS, client=client, spend=spend or helpers.Spend(LIMITS))
        return code, out, err, client

    def test_a_good_review_passes_every_row_and_the_run_succeeds(self):
        project = Project(self.lock, verdicts_of("disagree", "unsure", "unsure", "agree", "agree", "disagree"))
        code, out, err, _ = self.go(project)
        self.assertEqual(code, 0, out + err)
        for row in evals.SKEPTIC_ROWS:
            self.assertIn(f"PASS skeptic {row['id']}", out)
        self.assertIn("6 of 6 rows replayed against version 9 of the Skeptic", out)
        self.assertEqual(project.inputs, [evals.skeptic_text(row["input"]) for row in evals.SKEPTIC_ROWS])

    def test_a_row_that_gets_a_verdict_that_it_does_not_allow_fails_the_run_and_says_which_one(self):
        code, out, _, _ = self.go(Project(self.lock, verdicts_of("agree", "unsure", "unsure", "agree", "unsure", "unsure")))
        self.assertEqual(code, 1)
        self.assertIn("FAIL skeptic series-of-the-parent-shows-use: the verdict was agree, and a good review says disagree", out)
        self.assertEqual(out.count("PASS skeptic"), 5)

    def test_a_review_that_agrees_with_a_lower_count_of_a_plan_whose_traffic_is_heavy_fails_that_row(self):
        code, out, _, _ = self.go(Project(self.lock, verdicts_of("disagree", "unsure", "unsure", "agree", "agree", "agree")))
        self.assertEqual(code, 1)
        self.assertIn("FAIL skeptic lower-count-of-a-plan-with-heavy-traffic: the verdict was agree, and a good review says disagree or unsure", out)

    def test_an_answer_that_is_no_verdict_fails_the_row(self):
        code, out, _, _ = self.go(Project(self.lock, ["I cannot say"] + verdicts_of("unsure", "unsure", "agree", "agree", "disagree")))
        self.assertEqual(code, 1)
        self.assertIn("FAIL skeptic series-of-the-parent-shows-use: no verdict that code can read", out)

    def test_the_conversation_of_each_row_is_deleted_and_the_skeptic_is_given_no_tool_and_no_other_input(self):
        project = Project(self.lock, verdicts_of("disagree", "unsure", "unsure", "agree", "agree", "disagree"))
        client = FakeClient(project)
        run(evals.main, ["skeptic", "--endpoint", ENDPOINT], ACTIONS, client=client, spend=helpers.Spend(LIMITS))
        self.assertEqual([m for m, _ in project.methods].count("DELETE"), 6)
        posted = [body for method, path, body in client.log if path == "/openai/v1/responses"]
        self.assertEqual([sorted(body) for body in posted], [["agent_reference", "conversation", "input"]] * 6)
        self.assertEqual({json.dumps(body["agent_reference"], sort_keys=True) for body in posted}, {json.dumps({"type": "agent_reference", "name": "meternaut-skeptic", "version": "9"}, sort_keys=True)})
        self.assertTrue(all(body["input"] == [] for body in posted))

    def test_a_stored_skeptic_that_is_not_what_the_lock_says_stops_the_run_before_any_call_of_a_model(self):
        project = Project(self.lock, verdicts_of("disagree"), instructions="Other instructions.")
        code, _, err, client = self.go(project)
        self.assertEqual(code, 1)
        self.assertIn("the stored Skeptic is not what the lock says", err)
        self.assertEqual([m for m, _ in project.methods], ["GET"], "nothing was run")

    def test_the_spend_cap_stops_the_replay_and_a_row_that_was_not_replayed_fails_the_run(self):
        project = Project(self.lock, verdicts_of("disagree", "unsure", "unsure", "agree", "agree", "disagree"))
        code, out, _, _ = self.go(project, spend=helpers.Spend({**LIMITS, "maxModelCalls": 2}))
        self.assertEqual(code, 1)
        self.assertIn("STOPPED", out)
        self.assertIn("2 of 6 rows replayed", out)

    def test_the_command_runs_only_in_a_run_of_github_actions_and_with_the_lock_that_it_is_given_or_finds(self):
        code, _, err = run(evals.main, ["skeptic", "--endpoint", ENDPOINT], {"GITHUB_ACTIONS": ""}, client=FakeClient(Project(self.lock, [])), spend=helpers.Spend(LIMITS))
        self.assertEqual(code, 2)
        self.assertIn("GitHub Actions", err)
        code, _, err = run(evals.main, ["skeptic", "--endpoint", ENDPOINT, "--candidate", "x"], ACTIONS, client=FakeClient(Project(self.lock, [])), spend=helpers.Spend(LIMITS))
        self.assertEqual(code, 2, "a candidate goes with the command run alone")

    def test_the_selftest_holds_the_grader_of_the_second_review(self):
        code, out, _ = run(evals.main, ["--selftest"])
        self.assertEqual(code, 0, out)
        self.assertIn("selftest: ok", out)


if __name__ == "__main__":
    unittest.main()

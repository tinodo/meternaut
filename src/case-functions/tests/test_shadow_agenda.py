import importlib.util
import io
import json
import tempfile
import unittest
from collections import defaultdict
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from support import NOW, REPO_ROOT, SUBSCRIPTION
from cases import bill_evidence as bill, shadow, shadow_agenda as agenda
from cases.memory_store import stamp
from test_billing_shadow import METER, OTHER, REQUEST, START, END, Services


def meter(n):
    return f"00000000-0000-0000-0000-{n:012d}"


def paid(sub, key, amount, *, unit="USD", index=1):
    resource = None if index is None else f"/subscriptions/{sub}/resourcegroups/example/providers/microsoft.example/things/{index}"
    return bill.Line((resource, key), unit, Decimal(amount), None)


class Fixture:
    def __init__(self, resources):
        self.entities = {}
        self.append(REQUEST, "started", {"version": 1, "source": shadow.SOURCE, "first": START.isoformat(), "last": END.isoformat(), "at": stamp(NOW)})
        count = len(resources)
        parts, digest = shadow._parts(self, REQUEST, "scope", sorted(resources))
        self.append(REQUEST, "scope", {"source": "estate", "complete": True, "parts": parts, "digest": digest, "subscriptions": count})
        for sub, lines in resources.items():
            totals = defaultdict(Decimal)
            for line in lines:
                totals[line.currency] += line.cost
            total = bill.Read(bill.TOTAL, "read", tuple(bill.Line((), code, value, None) for code, value in totals.items()))
            detail = bill.Read(bill.RESOURCE_METER, "read", tuple(lines))
            shadow._receipt(self, REQUEST, sub, "ActualCost", total)
            shadow._receipt(self, REQUEST, sub, "ActualCost", detail, bill.compare(total, detail))
        self.append(REQUEST, "finished", {"ok": True, "reason": "", "subscriptions": count, "read": count, "matched": count * 4, "empty": 0, "gaps": 0})

    def append(self, partition, key, record):
        self.entities[partition, key] = {"PartitionKey": partition, "RowKey": key, "data": shadow.Checkpoint(record).to_json()}

    def get(self, key):
        record = self.entities.get((REQUEST, key))
        return shadow.Checkpoint.from_json(record["data"]).evidence if record else None


def example():
    return Fixture({
        SUBSCRIPTION: [paid(SUBSCRIPTION, meter(10), 300), paid(SUBSCRIPTION, meter(12), 50), paid(SUBSCRIPTION, meter(12), 60, index=2),
                       paid(SUBSCRIPTION, meter(12), -4, index=3), paid(SUBSCRIPTION, meter(2), 18), paid(SUBSCRIPTION, meter(3), 21),
                       paid(SUBSCRIPTION, None, 19, index=None)],
        OTHER: [paid(OTHER, meter(1), 2000000, unit="EUR")],
    })


class ShadowAgenda(unittest.TestCase):
    def test_consumes_the_exact_completed_checkpoint_written_by_the_live_job(self):
        services = Services()
        self.assertTrue(services.deploy()[-1]["ok"])
        asked = []

        def replay(key):
            asked.append(key)
            saved = services.entities.get((REQUEST, key))
            return shadow.Checkpoint.from_json(saved["data"]).evidence if saved else None

        result = agenda.prepare(REQUEST, replay)
        selected, = result["selected"]
        self.assertEqual((result["scopeCount"], result["actualCostCells"], result["unallocatedCells"]), (1, 2, 1))
        self.assertEqual((selected["meter"], selected["billedCost"], selected["state"]), (METER, "12", "not-investigated"))
        self.assertFalse(any("AmortizedCost" in key or "meter-unit" in key for key in asked))
        self.assertEqual(selected["billingReceipts"], [{"scope": SUBSCRIPTION, "digest": replay(f"{SUBSCRIPTION}-ActualCost-resource-meter")["digest"]}])

    def test_budget_reserves_questions_for_distributed_cost_and_missing_attribution(self):
        fixture = example()
        result = agenda.prepare(REQUEST, fixture.get, limit=4)
        material, dispersed, missing, exploration = result["selected"]
        self.assertEqual((material["lane"], material["currency"]), ("material", "EUR"))
        self.assertEqual((dispersed["lane"], dispersed["currency"], dispersed["resourceCount"], dispersed["billedCost"]), ("dispersed", "USD", 2, "106"))
        self.assertEqual((missing["lane"], missing["unattributed"], missing["resourceCount"]), ("attribution", True, 0))
        self.assertEqual((exploration["lane"], exploration["billedCost"]), ("exploration", "18"))
        self.assertEqual(len({q["id"] for q in result["selected"]}), 4)
        self.assertEqual(result["deferredByCurrency"], {"USD": 2})
        self.assertTrue(result["otherQuestions"])
        self.assertEqual(agenda.prepare(REQUEST, fixture.get, limit=4), result)

    def test_rotation_gives_a_currency_and_an_exploration_lane_a_turn_even_with_one_slot(self):
        fixture = example()
        usd, = agenda.prepare(REQUEST, fixture.get, limit=1, rotation=4)["selected"]
        exploring, = agenda.prepare(REQUEST, fixture.get, limit=1, rotation=3)["selected"]
        self.assertEqual((usd["lane"], usd["currency"], usd["meter"]), ("material", "USD", meter(10)))
        self.assertEqual(exploring["lane"], "exploration")

    def test_a_run_can_leave_a_kind_of_question_out_and_still_fills_its_slot(self):
        fixture = example()
        kinds = ("material", "dispersed", "exploration")
        picked = {agenda.prepare(REQUEST, fixture.get, limit=1, rotation=rotation, lanes=kinds)["selected"][0]["lane"] for rotation in range(9)}
        self.assertEqual(picked, set(kinds))
        for lanes in ((), ("attribution", "nonsense")):
            with self.subTest(lanes=lanes), self.assertRaisesRegex(agenda.AgendaError, "known kinds of question"):
                agenda.prepare(REQUEST, fixture.get, lanes=lanes)

    def test_rejects_an_incomplete_live_pass_without_reading_billed_cells(self):
        fixture = example()
        terminal = fixture.get("finished")
        terminal.update(ok=False, reason="read-deadline", read=1, matched=4)
        asked = []

        def replay(key):
            asked.append(key)
            return terminal if key == "finished" else fixture.get(key)

        with self.assertRaisesRegex(agenda.AgendaError, "did not pass"):
            agenda.prepare(REQUEST, replay)
        self.assertEqual(asked, ["finished"])

    def test_rejects_altered_or_inconsistent_costs_even_when_the_finish_receipt_claims_success(self):
        fixture = example()
        key = f"{SUBSCRIPTION}-ActualCost-total-0001"
        part = fixture.get(key)
        part["items"][0]["cost"] = "9000"
        fixture.append(REQUEST, key, part)
        with self.assertRaisesRegex(agenda.AgendaError, "digest"):
            agenda.prepare(REQUEST, fixture.get)
        changed = bill.Read(bill.TOTAL, "read", (bill.Line((), "USD", Decimal("9000"), None),))
        shadow._receipt(fixture, REQUEST, SUBSCRIPTION, "ActualCost", changed)
        with self.assertRaisesRegex(agenda.AgendaError, "do not reconcile"):
            agenda.prepare(REQUEST, fixture.get)


class OfflineLedger(unittest.TestCase):
    def test_writes_private_evidence_and_refuses_overwrites_or_tracked_destinations(self):
        spec = importlib.util.spec_from_file_location("shadow_agenda_cli", REPO_ROOT / "tools" / "shadow-agenda.py")
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        fixture = example()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            private = root / "local" / "records"
            private.mkdir(parents=True)
            source, out = private / "capture.json", private / "ledger.json"
            source.write_text(json.dumps({"request": REQUEST, "entities": list(fixture.entities.values())}), encoding="utf-8")
            directory_args = ["--snapshot", str(source), "--limit", "3"]
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch.object(cli, "ROOT", root), redirect_stdout(stdout), redirect_stderr(stderr):
                self.assertEqual(cli.main(directory_args + ["--out", str(out)]), 0)
                previous = out.read_bytes()
                self.assertEqual(cli.main(directory_args + ["--out", str(out)]), 1)
                self.assertEqual(cli.main(directory_args + ["--out", str(root / "ledger.json")]), 1)
            self.assertEqual(out.read_bytes(), previous)
            self.assertEqual(len(json.loads(previous)["selected"]), 3)
            self.assertIn("already exists", stderr.getvalue())
            self.assertNotIn(SUBSCRIPTION, stdout.getvalue() + stderr.getvalue())
            self.assertFalse((root / "ledger.json").exists())

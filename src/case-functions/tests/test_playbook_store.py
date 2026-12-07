"""The three tables of the Playbook (patterns, preferences, observations): both stores keep them the same way, and the Table store keeps them in tables of their own."""
import json
import unittest

from support import APP_ROOT  # noqa: F401  (puts the app on the path)
from test_store import ACCOUNT, Clock, FakeTables

from cases.http import Client
from cases.memory_store import MemoryStore
from cases.models import ObservationRecord, PatternRecord, PolicyRecord
from cases.store import OBSERVATIONS, PATTERNS, POLICIES, TABLES, TableStore, table_calls

KIND = "contoso.compute/rigs"
WHEN = ({"on": "metric", "name": "Requests", "stat": "total", "days": 30, "op": "le", "value": 0}, {"on": "property", "name": "sku.capacity", "op": "lt", "value": 3})


def pattern(pattern_id="a" * 12, updated="2026-12-07T10:00:00Z", **extra):
    base = dict(pattern_id=pattern_id, kind=KIND, basis="no-usage", proposal="delete", when=WHEN, updated_at=updated, proposed_at=updated, confirmed=("advisor", "fixture"), declined={"policy": 2})
    base.update(extra)
    return PatternRecord(**base)


def observation(obs_id="a" * 12 + "-i", at="2026-12-07T10:00:00Z", **extra):
    base = dict(obs_id=obs_id, kind=KIND, source="i", at=at, verdict="unsure", missing=("price", "history"), fate="person", times=2)
    base.update(extra)
    return ObservationRecord(**base)


class PlaybookStoreContract:
    def make(self):
        raise NotImplementedError

    def setUp(self):
        self.clock = Clock()
        self.store = self.make()

    def test_a_pattern_is_kept_by_its_id_with_its_conditions_and_counts_and_a_later_put_replaces_it(self):
        self.store.pattern_put(pattern())
        self.store.pattern_put(pattern(status="active", activated_by="Olga", hits=4, replayed=10))
        (kept,) = self.store.patterns_all()
        self.assertEqual((kept.status, kept.activated_by, kept.hits, kept.replayed), ("active", "Olga", 4, 10))
        self.assertEqual(kept.when, WHEN, "the conditions come back as the tuple of dicts that they were")
        self.assertEqual((kept.confirmed, kept.declined), (("advisor", "fixture"), {"policy": 2}))
        self.assertEqual(self.store.pattern_get("a" * 12).status, "active")
        self.assertIsNone(self.store.pattern_get("f" * 12))

    def test_the_patterns_come_newest_changed_first_and_a_pattern_can_be_deleted(self):
        self.store.pattern_put(pattern("1" * 12, "2026-12-01T10:00:00Z"))
        self.store.pattern_put(pattern("2" * 12, "2026-12-05T10:00:00Z"))
        self.store.pattern_put(pattern("3" * 12, "2026-12-03T10:00:00Z"))
        self.assertEqual([p.pattern_id[0] for p in self.store.patterns_all()], ["2", "3", "1"])
        self.assertEqual(len(self.store.patterns_all(2)), 2)
        self.store.pattern_delete("3" * 12)
        self.store.pattern_delete("9" * 12)
        self.assertEqual([p.pattern_id[0] for p in self.store.patterns_all()], ["2", "1"])

    def test_a_preference_is_kept_by_its_id_and_deleted_by_it(self):
        self.store.policy_put(PolicyRecord(policy_id="p" * 12, scope="advisor-cost", count=1, by="Olga", at="2026-12-01T10:00:00Z"))
        self.store.policy_put(PolicyRecord(policy_id="p" * 12, scope="advisor-cost", count=2, by="Olga", at="2026-12-02T10:00:00Z"))
        self.store.policy_put(PolicyRecord(policy_id="q" * 12, scope="other", count=1, at="2026-12-03T10:00:00Z"))
        self.assertEqual([(p.scope, p.count) for p in self.store.policies_all()], [("other", 1), ("advisor-cost", 2)])
        self.store.policy_delete("p" * 12)
        self.assertEqual([p.scope for p in self.store.policies_all()], ["other"])

    def test_an_observation_replaces_the_one_of_the_same_resource_and_source_and_the_newest_come_first(self):
        self.store.observation_put(observation(at="2026-12-01T10:00:00Z"))
        self.store.observation_put(observation(at="2026-12-06T10:00:00Z", verdict="agree", missing=()))
        self.store.observation_put(observation("b" * 12 + "-i", at="2026-12-04T10:00:00Z"))
        self.assertEqual([(o.obs_id[0], o.verdict, o.missing) for o in self.store.observations_recent()], [("a", "agree", ()), ("b", "unsure", ("price", "history"))])
        self.assertEqual(len(self.store.observations_recent(1)), 1)
        self.assertEqual(self.store.observation_get("b" * 12 + "-i").times, 2)
        self.assertIsNone(self.store.observation_get("c" * 12 + "-i"))

    def test_observations_can_be_read_since_a_time_and_the_ones_before_it_are_left_out(self):
        self.store.observation_put(observation("a" * 12 + "-i", at="2026-09-01T10:00:00Z"))
        self.store.observation_put(observation("b" * 12 + "-i", at="2026-11-02T10:00:00Z"))
        self.store.observation_put(observation("c" * 12 + "-i", at="2026-12-04T10:00:00Z"))
        self.assertEqual([o.obs_id[0] for o in self.store.observations_recent(100, "2026-11-02T10:00:00Z")], ["c", "b"], "a record of exactly that time is in")
        self.assertEqual([o.obs_id[0] for o in self.store.observations_recent(100, "2026-12-05T00:00:00Z")], [])
        self.assertEqual(len(self.store.observations_recent(100)), 3, "with no time the whole table is read")

    def test_the_records_hold_typed_values_and_nothing_of_a_person_or_an_estate(self):
        forbidden = {"name", "note", "text", "summary", "resource_id", "resource_name", "approver", "approver_name", "email"}
        for record in (PatternRecord, PolicyRecord, ObservationRecord):
            self.assertFalse(forbidden & set(record.__dataclass_fields__), record.__name__)

    def test_a_record_that_was_written_before_a_field_existed_still_reads(self):
        self.assertEqual(PatternRecord.from_json(json.dumps({"pattern_id": "a" * 12, "kind": KIND})).status, "proposed")
        self.assertEqual(ObservationRecord.from_json(json.dumps({"obs_id": "x", "kind": KIND, "source": "i", "at": "t", "unknown": 1})).fate, "none")


class MemoryStoreKeepsThePlaybook(PlaybookStoreContract, unittest.TestCase):
    def make(self):
        return MemoryStore(clock=self.clock)


class TableStoreKeepsThePlaybook(PlaybookStoreContract, unittest.TestCase):
    def make(self):
        self.service = FakeTables()
        client = Client(table_calls(ACCOUNT), lambda text: text, transport=self.service.transport, sleep=lambda s: None, monotonic=lambda: 0.0)
        return TableStore(client, lambda resource: "token-value", ACCOUNT, clock=self.clock)

    def test_each_kind_has_a_table_of_its_own_made_when_it_is_first_written_and_on_the_list_of_the_store(self):
        self.assertEqual(self.store.patterns_all(), [])
        self.assertEqual(self.store.policies_all(), [])
        self.assertEqual(self.store.observations_recent(), [])
        self.assertEqual(self.service.tables, {}, "a read never makes a table")
        self.store.pattern_put(pattern())
        self.store.policy_put(PolicyRecord(policy_id="p" * 12, scope="x"))
        self.store.observation_put(observation())
        self.assertEqual(sorted(self.service.tables), sorted([PATTERNS, POLICIES, OBSERVATIONS]))
        self.assertEqual((PATTERNS, POLICIES, OBSERVATIONS), ("mnpatterns", "mnpolicy", "mnobservations"))
        self.assertTrue({PATTERNS, POLICIES, OBSERVATIONS} <= set(TABLES))
        self.assertTrue(all(url.startswith(f"https://{ACCOUNT}.table.core.windows.net/") for _, url in self.service.calls))


if __name__ == "__main__":
    unittest.main()

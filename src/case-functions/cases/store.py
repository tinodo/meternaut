"""The store: Azure Table Storage through its REST API, with the app's managed identity (no key, no connection string, no library).

One table for each kind of record. A record is kept as its JSON text in the property `data`, next to the few scalars that a query filters on.
The calls that the store makes are on its own list (`table_calls`), separate from the Watch's list of reads: a call to any other table, or any
other service, is refused before it leaves the app.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import re
import secrets
from email.utils import format_datetime
from typing import Callable, Sequence
from urllib.parse import quote

from .http import Client, HttpError, Refused
from .memory_store import parse, stamp, utc_now
from .models import (ActionRecord, CapabilityRecord, CaseRecord, CheckRecord, ClaimRecord, DecisionRecord, EscalationRecord, InvestigationRecord, KEPT_INVESTIGATIONS, LessonRecord, MailRecord, NoteRecord,
                     ObservationRecord, PatternRecord, PlanRecord, PolicyRecord, PriceBookRecord, Record, RunRecord, SettingsRecord, StoreError, SwitchRecord, SWITCH_NAMES, TIME_FORMAT, TwoPeopleRule, can_replace)

RESOURCE = "https://storage.azure.com/"
VERSION = "2020-12-06"
MAX_DATA = 30000
MAX_NONCE_DATA = 4000
MAX_PAGES = 10
MAIL_PAGES = 30  # the calls that a read of one person's record of messages may make: the service gives a page for about a thousand rows that it scans, whatever the filter keeps, and the record of the owner is several thousand rows long
MAX_KINDS = 12  # the kinds that a read of messages may name: a filter of the table service takes at most 15 comparisons, and the person and the time are two of them
PAGE = 1000
UPDATE_TRIES = 4  # how often a case is read again when another step changed it between the read and the write (store.case_update)

RUNS, CASES, PLANS, DECISIONS, ACTIONS, SWITCHES, SETTINGS, NOTES, NONCES, MAILS = (
    "mnruns", "mncases", "mnplans", "mndecisions", "mnactions", "mnswitches", "mnsettings", "mnnotes", "mnnonces", "mnmail")
# What the system learns (docs/proposals/15-learning.md): the lessons of closed requests, the claims of the documentation and what the identity could see in each run.
LESSONS, CLAIMS, PROFILES = "mnlessons", "mnclaims", "mnprofiles"
# The Playbook (docs/proposals/34-playbook.md): the patterns that the AI found, what the owner prefers, and what each run concluded about each resource.
PATTERNS, POLICIES, OBSERVATIONS = "mnpatterns", "mnpolicy", "mnobservations"
# The latest drift check of the app (cases/drift.py): one row.
CHECKS = "mnchecks"
# What each investigation looked at (cases/activity.py): one row each, the newest KEPT_INVESTIGATIONS.
INVESTIGATIONS = "mninvestigations"
RESEARCH = "mnshadowresearch"
# The ladder of every request that waits (cases/escalation.py): a row for each step and each put-off, in the partition of its plan. And the index of who a step was delivered to: a row for each person and
# request, in the partition TOLD + the object id of the person (Store.told_get).
ESCALATIONS = "mnescalations"
TOLD = "told-"
# The names that a message was claimed by (Store.once_put): a row for each name, in the partition ONCE of the same table. A name is kept once and never changed.
ONCE = "once"
# What a complete read of the public price list gave (cases/prices.py): one row for each service, region and product, kept by the Table store only (the tests of the investigation use the memory store, which has no book).
PRICEBOOK = "mnpricebook"
# The lists of plans that the ladder, the pages, the letters and the Watch depend on: the filter that reads each, and the states that belong to it. Inside `reading()` each is read once.
PLAN_LISTS = {"open": ("(state eq 'open' or state eq 'approved')", lambda state: state in ("open", "approved")), "held": ("state eq 'held'", lambda state: state == "held"),
              "recent": ("state ne 'held'", lambda state: state != "held"), "expired": ("state eq 'expired'", lambda state: state == "expired")}
TABLES = (RUNS, CASES, PLANS, DECISIONS, ACTIONS, SWITCHES, SETTINGS, NOTES, NONCES, MAILS, LESSONS, CLAIMS, PROFILES, PATTERNS, POLICIES, OBSERVATIONS, CHECKS, INVESTIGATIONS, ESCALATIONS, PRICEBOOK)

KEY = r"[A-Za-z0-9_.-]{1,120}"
VALUE = re.compile(r"^[A-Za-z0-9_.@:-]{0,200}$")
# The rule of when a change needs two people is one row of the settings table, in a partition of its own (a person's settings are in the partition "s"): no object id can reach it
# (cases/twopeople.py).
RULE_KEY = "rule-two-people"


def table_calls(account: str) -> tuple[tuple[str, "re.Pattern[str]"], ...]:
    """(method, address without its query) of every call that the store makes. Only this account's table service, only the app's own tables."""
    host = re.escape(f"https://{account}.table.core.windows.net")
    names = "|".join(TABLES)
    entity = rf"/(?:{names})\(PartitionKey='{KEY}',RowKey='{KEY}'\)"
    return (
        ("POST", re.compile(host + "/Tables", re.I)),
        ("POST", re.compile(host + rf"/(?:{names})", re.I)),
        ("GET", re.compile(host + rf"/(?:{names})\(\)", re.I)),
        ("GET", re.compile(host + entity, re.I)),
        ("GET", re.compile(host + rf"/{RESEARCH}\(PartitionKey='[a-f0-9]{{32}}',RowKey='(?:agenda|result)'\)", re.I)),
        ("PUT", re.compile(host + entity, re.I)),
        ("DELETE", re.compile(host + entity, re.I)),
    )


def compact(text: str) -> str:
    """A time as a key that sorts: 20261105T103000Z."""
    return re.sub(r"[-:]", "", text)


def reverse_key(moment: dt.datetime) -> str:
    """A key that sorts the newest first."""
    return f"{9_999_999_999 - int(moment.timestamp()):010d}"


def _text(value: object) -> str:
    return "" if value is None else str(value)


def type_key(resource_type: str) -> str:
    """A resource type as a value that a key or a filter may hold: the slashes of microsoft.compute/disks become underscores (microsoft.compute_disks)."""
    return resource_type.replace("/", "_")


def _escalation_key(record: EscalationRecord) -> str:
    return f"{ {'step': 's', 'snooze': 'z', 'pass': 'p', 'added': 'a'}[record.kind] }{record.number:04d}"


class TableStore:
    def __init__(self, client: Client, token: Callable[[str], str], account: str, *, clock: Callable[[], dt.datetime] = utc_now, memo_mails: bool = False) -> None:
        if not re.fullmatch(r"[a-z0-9]{3,24}", account):
            raise StoreError("the storage account name is not a storage account name")
        self.client, self.token, self.account, self.clock = client, token, account, clock
        self.base = f"https://{account}.table.core.windows.net"
        self._ready: set[str] = set()
        self.truncated: dict[str, int] = {}  # the lists that the last read cut at the cap (_query): the Watch says so in the History and the start page says so
        self._kept: dict[str, dict[str, PlanRecord]] | None = None  # the lists of plans that `reading()` holds
        # With `memo_mails` a read of the record of messages (`mails_since`) is kept for the life of this store, and dropped for a person when a record is written for them: the timer builds a store for each minute,
        # and the many checks of one minute ask the same few questions of a record of several thousand rows, a page of the service at a time. A store that lives longer (the web pages) does not keep them.
        self._mail_reads: dict[tuple[str, str, tuple[str, ...]], list[MailRecord] | StoreError] | None = {} if memo_mails else None

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(RESOURCE)}", "x-ms-version": VERSION, "x-ms-date": format_datetime(self.clock(), usegmt=True),
                "Accept": "application/json;odata=nometadata", "DataServiceVersion": "3.0", **(extra or {})}

    def _call(self, method: str, url: str, *, body: object = None, headers: dict[str, str] | None = None, timeout: float = 30):
        try:
            return self.client.request(method, url, headers=self._headers(headers), body=body, timeout=timeout)
        except (HttpError, Refused) as error:
            raise StoreError(str(error), getattr(error, "status", 0)) from error

    @staticmethod
    def _status(error: StoreError) -> int:
        return error.status

    def _ensure(self, table: str) -> None:
        if table in self._ready:
            return
        try:
            self._call("POST", f"{self.base}/Tables", body={"TableName": table}, headers={"Prefer": "return-no-content"})
        except StoreError as error:
            if self._status(error) != 409:
                raise
        self._ready.add(table)

    @staticmethod
    def _check(value: str) -> str:
        if not re.fullmatch(KEY, value):
            raise StoreError("a key of the store has characters that a key may not have")
        return value

    def _address(self, table: str, pk: str, rk: str) -> str:
        return f"{self.base}/{table}(PartitionKey='{self._check(pk)}',RowKey='{self._check(rk)}')"

    def _entity(self, pk: str, rk: str, record: Record | None, **scalars: object) -> dict:
        entity: dict = {"PartitionKey": self._check(pk), "RowKey": self._check(rk), **{k: v for k, v in scalars.items() if v is not None}}
        if record is not None:
            data = record.to_json()
            if len(data) > MAX_DATA:
                raise StoreError("a record is larger than a table property may be")
            entity["data"] = data
        return entity

    def _upsert(self, table: str, pk: str, rk: str, record: Record | None, **scalars: object) -> None:
        entity, address = self._entity(pk, rk, record, **scalars), self._address(table, pk, rk)
        self._ensure(table)
        self._call("PUT", address, body=entity, headers={"Prefer": "return-no-content"})

    def _insert(self, table: str, pk: str, rk: str, record: Record | None, **scalars: object) -> bool:
        """False when the entity exists already."""
        entity = self._entity(pk, rk, record, **scalars)
        self._ensure(table)
        try:
            self._call("POST", f"{self.base}/{table}", body=entity, headers={"Prefer": "return-no-content"})
        except StoreError as error:
            if self._status(error) == 409:
                return False
            raise
        return True

    def _get(self, table: str, pk: str, rk: str) -> tuple[dict | None, str]:
        address = self._address(table, pk, rk)
        try:
            response = self._call("GET", address)
        except StoreError as error:
            if self._status(error) == 404:
                return None, ""
            raise
        body = response.json()
        return (body if isinstance(body, dict) else None), response.headers.get("etag", "")

    def _delete(self, table: str, pk: str, rk: str, etag: str = "*") -> bool:
        try:
            self._call("DELETE", self._address(table, pk, rk), headers={"If-Match": etag or "*"})
        except StoreError as error:
            if self._status(error) in (404, 412):
                return False
            raise
        return True

    def _query(self, table: str, filter_text: str = "", limit: int = PAGE, cut: str = "", pages: int = MAX_PAGES) -> list[dict]:
        """The rows of a table, in key order, following the continuation of the service up to `limit` rows (and `pages` calls). A table that is not there yet has no rows: a read never makes one (only the
        first write does). With `cut` the read says in `self.truncated[cut]` how many rows it kept when the service still had more, and clears it when it had not: a list that nothing may silently lose."""
        rows: list[dict] = []
        next_keys: dict[str, str] = {}
        more = False
        for _ in range(pages):
            parts = [f"$top={min(limit - len(rows), PAGE)}"]
            if filter_text:
                parts.append("$filter=" + quote(filter_text, safe=""))
            parts += [f"{name}={quote(value, safe='')}" for name, value in next_keys.items()]
            try:
                response = self._call("GET", f"{self.base}/{table}()?" + "&".join(parts), timeout=60)
            except StoreError as error:
                if self._status(error) == 404:
                    break
                raise
            body = response.json()
            if not isinstance(body, dict) or not isinstance(body.get("value"), list):
                raise StoreError("the table service gave an answer that the app does not understand")
            rows += [row for row in body["value"] if isinstance(row, dict)]
            partition = response.headers.get("x-ms-continuation-nextpartitionkey")
            if len(rows) >= limit or not partition:
                more = bool(partition)
                break
            next_keys = {"NextPartitionKey": partition}
            if response.headers.get("x-ms-continuation-nextrowkey"):
                next_keys["NextRowKey"] = response.headers["x-ms-continuation-nextrowkey"]
        else:
            more = True
        if cut and more:
            self.truncated[cut] = len(rows[:limit])
        elif cut:
            self.truncated.pop(cut, None)
        return rows[:limit]

    @staticmethod
    def _records(rows: list[dict], kind: type[Record]) -> list:
        found = []
        for row in rows:
            try:
                found.append(kind.from_json(row["data"]))
            except (KeyError, ValueError, TypeError) as error:
                raise StoreError(f"a stored {kind.__name__} cannot be read") from error
        return found

    def research_get(self, request: str) -> tuple[dict | None, dict | None]:
        from .shadow import Checkpoint

        values = []
        for key in ("agenda", "result"):
            row, _ = self._get(RESEARCH, request, key)
            value = self._records([row], Checkpoint)[0].evidence if row is not None else None
            if row is not None and not isinstance(value, dict):
                raise StoreError("the research ledger row is not an object")
            values.append(value)
        return values[0], values[1]

    @staticmethod
    def _quoted(value: str) -> str:
        if not VALUE.fullmatch(value):
            raise StoreError("a value in a query has characters that it may not have")
        return value

    def runs_recent(self, limit: int = 20) -> list[RunRecord]:
        return self._records(self._query(RUNS, "PartitionKey eq 'r'", limit), RunRecord)

    def run_put(self, run: RunRecord) -> None:
        self._upsert(RUNS, "r", f"{reverse_key(parse(run.started_at))}_{run.run_id}", run)

    def cases_recent(self, limit: int = 100, status: str | None = None) -> list[CaseRecord]:
        flt = "PartitionKey eq 'c'" + (f" and status eq '{self._quoted(status)}'" if status else "")
        cases = self._records(self._query(CASES, flt, PAGE), CaseRecord)
        return sorted(cases, key=lambda c: (c.updated_at, c.case_id), reverse=True)[:limit]

    def case_get(self, case_id: str) -> CaseRecord | None:
        row, _ = self._get(CASES, "c", case_id)
        return None if row is None else self._records([row], CaseRecord)[0]

    def case_put(self, case: CaseRecord) -> None:
        self._upsert(CASES, "c", case.case_id, case, status=case.status, updatedAt=case.updated_at)

    def case_update(self, case_id: str, change: Callable[[CaseRecord], CaseRecord | None]) -> bool:
        """A write that does not overwrite a change that was made after the read: the service is given the ETag of what was read (Update Entity, `If-Match`), and answers 412 when the case has
        changed since. The case is read again then, `change` is given the newer record, and its result is written the same way, a few times before it gives up."""
        address = self._address(CASES, "c", case_id)
        for _ in range(UPDATE_TRIES):
            row, etag = self._get(CASES, "c", case_id)
            if row is None:
                return False
            changed = change(self._records([row], CaseRecord)[0])
            if changed is None:
                return False
            if not etag:
                raise StoreError("the service gave no ETag for the case, so that nothing can be written over a change that it did not see")
            entity = self._entity("c", case_id, changed, status=changed.status, updatedAt=changed.updated_at)
            try:
                self._call("PUT", address, body=entity, headers={"Prefer": "return-no-content", "If-Match": etag})
            except StoreError as error:
                if self._status(error) == 412:
                    continue
                if self._status(error) == 404:
                    return False
                raise
            return True
        raise StoreError("the case was changed by another step every time that it was read", 412)

    def plans_open(self) -> list[PlanRecord]:
        return self._plans("open")

    def plans_held(self) -> list[PlanRecord]:
        return self._plans("held")

    def plans_recent(self, limit: int = 50) -> list[PlanRecord]:
        return self._plans("recent")[:limit]

    def plans_expired(self) -> list[PlanRecord]:
        return self._plans("expired")

    def _plans(self, name: str) -> list[PlanRecord]:
        """One list of plans, newest first, read up to the cap (PAGE * MAX_PAGES rows, and `truncated[name]` says when it was cut). Inside `reading()` it is read once and kept by `plan_put`."""
        if self._kept is None or name not in self._kept:
            rows = self._query(PLANS, f"PartitionKey eq 'p' and {PLAN_LISTS[name][0]}", PAGE * MAX_PAGES, name)
            found = {plan.plan_id: plan for plan in self._records(rows, PlanRecord)}
            if self._kept is None:
                return sorted(found.values(), key=lambda p: (p.created_at, p.plan_id), reverse=True)
            self._kept[name] = found
        return sorted(self._kept[name].values(), key=lambda p: (p.created_at, p.plan_id), reverse=True)

    @contextlib.contextmanager
    def reading(self):
        """The Watch asks the lists of plans for each case, and each ask is many reads of a table that only grows: inside this block each list is read once, and the writes of this store keep it right."""
        self._kept = {}
        try:
            yield
        finally:
            self._kept = None

    def plan_get(self, plan_id: str) -> PlanRecord | None:
        row, _ = self._get(PLANS, "p", plan_id)
        return None if row is None else self._records([row], PlanRecord)[0]

    def plan_put(self, plan: PlanRecord) -> None:
        self._upsert(PLANS, "p", plan.plan_id, plan, state=plan.state)
        for name, kept in (self._kept or {}).items():  # a list that this block holds stays what a fresh read would give
            kept.pop(plan.plan_id, None)
            if PLAN_LISTS[name][1](plan.state):
                kept[plan.plan_id] = plan

    def decisions_of_plan(self, plan_id: str) -> list[DecisionRecord]:
        rows = self._query(DECISIONS, f"PartitionKey eq '{self._quoted(plan_id)}'", 50)
        return sorted(self._records(rows, DecisionRecord), key=lambda d: (d.at, d.approver_oid))

    def decisions_by(self, oid: str, limit: int = 100) -> list[DecisionRecord]:
        rows = self._query(DECISIONS, f"approverOid eq '{self._quoted(oid)}'", PAGE)
        return sorted(self._records(rows, DecisionRecord), key=lambda d: (d.at, d.plan_id), reverse=True)[:limit]

    def decision_put(self, decision: DecisionRecord) -> bool:
        row, _ = self._get(DECISIONS, decision.plan_id, decision.approver_oid)
        if row is not None and not can_replace(self._records([row], DecisionRecord)[0].decision, decision.decision):
            return False
        if row is None:
            return self._insert(DECISIONS, decision.plan_id, decision.approver_oid, decision, approverOid=decision.approver_oid)
        self._upsert(DECISIONS, decision.plan_id, decision.approver_oid, decision, approverOid=decision.approver_oid)
        return True

    def decision_release(self, plan_id: str, oid: str) -> None:
        row, etag = self._get(DECISIONS, plan_id, oid)
        if row is not None and self._records([row], DecisionRecord)[0].decision == "approve":
            self._delete(DECISIONS, plan_id, oid, etag)

    def action_get(self, plan_id: str) -> ActionRecord | None:
        row, _ = self._get(ACTIONS, "a", plan_id)
        return None if row is None else self._records([row], ActionRecord)[0]

    def action_put(self, action: ActionRecord) -> None:
        self._upsert(ACTIONS, "a", action.plan_id, action, state=action.state)

    def action_claim(self, action: ActionRecord) -> bool:
        if self._insert(ACTIONS, "a", action.plan_id, action, state=action.state):
            return True
        row, etag = self._get(ACTIONS, "a", action.plan_id)
        if row is None or not etag or self._records([row], ActionRecord)[0].state != "withdrawn":
            return False
        # A withdrawn action (a change that a check refused before anything was written) is replaced, and only when nobody has changed it since it was read (If-Match): of two approvers who
        # claim at the same moment, one writes over the ETag that was read and the other gets the answer 412.
        entity = self._entity("a", action.plan_id, action, state=action.state)
        try:
            self._call("PUT", self._address(ACTIONS, "a", action.plan_id), body=entity, headers={"Prefer": "return-no-content", "If-Match": etag})
        except StoreError as error:
            if self._status(error) in (404, 412):
                return False
            raise
        return True

    def action_release(self, plan_id: str) -> None:
        row, etag = self._get(ACTIONS, "a", plan_id)
        if row is None:
            return
        action = self._records([row], ActionRecord)[0]
        if action.state == "queued" and not action.started_at:
            self._delete(ACTIONS, "a", plan_id, etag)

    def actions_recent(self, limit: int = 50) -> list[ActionRecord]:
        actions = self._records(self._query(ACTIONS, "PartitionKey eq 'a'", PAGE), ActionRecord)
        return sorted(actions, key=lambda a: (a.queued_at, a.plan_id), reverse=True)[:limit]

    def switch_get(self, name: str) -> SwitchRecord:
        if name not in SWITCH_NAMES:
            raise StoreError(f"{name} is not a switch")
        row, _ = self._get(SWITCHES, "w", name)
        return SwitchRecord(name=name) if row is None else self._records([row], SwitchRecord)[0]

    def switch_put(self, switch: SwitchRecord) -> None:
        if switch.name not in SWITCH_NAMES:
            raise StoreError(f"{switch.name} is not a switch")
        self._upsert(SWITCHES, "w", switch.name, switch)

    def switches(self) -> list[SwitchRecord]:
        return [self.switch_get(name) for name in SWITCH_NAMES]

    def settings_get(self, oid: str) -> SettingsRecord:
        row, _ = self._get(SETTINGS, "s", oid)
        return SettingsRecord(oid=oid) if row is None else self._records([row], SettingsRecord)[0]

    def settings_put(self, settings: SettingsRecord) -> None:
        self._upsert(SETTINGS, "s", settings.oid, settings)

    def settings_delete(self, oid: str) -> None:
        self._delete(SETTINGS, "s", oid)

    def rule_get(self) -> TwoPeopleRule:
        row, _ = self._get(SETTINGS, "r", RULE_KEY)
        return TwoPeopleRule() if row is None else self._records([row], TwoPeopleRule)[0]

    def rule_put(self, rule: TwoPeopleRule) -> None:
        self._upsert(SETTINGS, "r", RULE_KEY, rule)

    def notes_of(self, oid: str) -> list[NoteRecord]:
        rows = self._query(NOTES, f"PartitionKey eq '{self._quoted(oid)}'", 200)
        return sorted(self._records(rows, NoteRecord), key=lambda n: (n.created_at, n.note_id), reverse=True)

    def note_put(self, note: NoteRecord) -> None:
        self._upsert(NOTES, note.oid, note.note_id, note, kind=note.kind)

    def note_delete(self, oid: str, note_id: str) -> None:
        self._delete(NOTES, oid, note_id)

    def do_not_touch(self) -> set[str]:
        now = stamp(self.clock())
        notes = self._records(self._query(NOTES, "kind eq 'do_not_touch'", PAGE), NoteRecord)
        return {n.scope_resource_id.lower() for n in notes if n.scope_resource_id and (not n.expires_at or n.expires_at > now)}

    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()[:48]

    def nonce_new(self, oid: str, purpose: str, ttl_seconds: int = 3600, data: str = "") -> str:
        if len(data) > MAX_NONCE_DATA:
            raise StoreError("the data of a one-time token is larger than it may be")
        token = secrets.token_urlsafe(24)
        expires = stamp(self.clock() + dt.timedelta(seconds=ttl_seconds))
        self._upsert(NONCES, "n", self._digest(token), None, oid=self._quoted(oid), purpose=self._quoted(purpose), expires=expires, payload=data or None)
        return token

    def nonce_peek(self, token: str, oid: str, purpose: str) -> str | None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", token or ""):
            return None
        row, _ = self._get(NONCES, "n", self._digest(token))
        if row is None or row.get("oid") != oid or row.get("purpose") != purpose:
            return None
        return _text(row.get("payload")) if _text(row.get("expires")) > stamp(self.clock()) else None

    def nonce_take(self, token: str, oid: str, purpose: str) -> str | None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", token or ""):
            return None
        key = self._digest(token)
        row, etag = self._get(NONCES, "n", key)
        if row is None or row.get("oid") != oid or row.get("purpose") != purpose:
            return None
        if not self._delete(NONCES, "n", key, etag):
            return None
        return _text(row.get("payload")) if _text(row.get("expires")) > stamp(self.clock()) else None

    def nonce_use(self, token: str, oid: str, purpose: str) -> bool:
        return self.nonce_take(token, oid, purpose) is not None

    def nonces_purge(self) -> int:
        """Removes the one-time tokens that have expired. Returns how many."""
        now = stamp(self.clock())
        removed = 0
        for row in self._query(NONCES, "PartitionKey eq 'n'", PAGE):
            if _text(row.get("expires")) <= now and self._delete(NONCES, "n", _text(row.get("RowKey"))):
                removed += 1
        return removed

    def mail_put(self, mail: MailRecord) -> None:
        self._upsert(MAILS, mail.oid, f"{compact(mail.sent_at)}_{mail.mail_id}", mail, kind=mail.kind)
        if self._mail_reads:
            for key in [key for key in self._mail_reads if key[0] == mail.oid]:
                del self._mail_reads[key]  # what was read of this person's record is not the record any more

    def mails_since(self, oid: str, since: str, kinds: Sequence[str] = ()) -> list[MailRecord]:
        """The records of the messages to one person from `since` on, of the given kinds only when any are given (the service filters on the scalar `kind`, which every row has had since the first). A read
        that the service could not finish within MAIL_PAGES calls raises StoreError: the oldest rows are never taken for the whole record, because a check that decides whether to send would not see the
        newest ones. A store made with `memo_mails` answers a question that it was asked already from what it read, and raises again for a read that failed, until a record of this person is written."""
        key = (oid, since, tuple(kinds))
        if self._mail_reads is not None and key in self._mail_reads:
            kept = self._mail_reads[key]
            if isinstance(kept, StoreError):
                raise StoreError(str(kept), kept.status)
            return list(kept)
        try:
            found = self._read_mails(oid, since, kinds)
        except StoreError as error:
            if self._mail_reads is not None:
                self._mail_reads[key] = error
            raise
        if self._mail_reads is not None:
            self._mail_reads[key] = found
        return list(found)

    def _read_mails(self, oid: str, since: str, kinds: Sequence[str]) -> list[MailRecord]:
        if len(kinds) > MAX_KINDS:
            raise ValueError(f"a read of messages names {len(kinds)} kinds, and a filter of the table service takes at most 15 comparisons")
        flt = f"PartitionKey eq '{self._quoted(oid)}' and RowKey ge '{self._quoted(compact(since))}'"
        if kinds:
            flt += " and (" + " or ".join(f"kind eq '{self._quoted(kind)}'" for kind in kinds) + ")"
        rows = self._query(MAILS, flt, PAGE * MAIL_PAGES, "mails", MAIL_PAGES)
        if self.truncated.pop("mails", None) is not None:
            raise StoreError("the record of the messages to this person is longer than the app reads at once")
        return sorted(self._records(rows, MailRecord), key=lambda m: (m.sent_at, m.mail_id))

    def once_put(self, name: str) -> bool:
        return self._insert(ESCALATIONS, ONCE, name, None, at=stamp(self.clock()))

    def once_has(self, name: str) -> bool:
        return self._get(ESCALATIONS, ONCE, name)[0] is not None

    def escalation_claim(self, record: EscalationRecord) -> bool:
        return self._insert(ESCALATIONS, record.plan_id, _escalation_key(record), record)

    def escalation_put(self, record: EscalationRecord) -> None:
        self._upsert(ESCALATIONS, record.plan_id, _escalation_key(record), record)

    def escalations_of(self, plan_id: str) -> list[EscalationRecord]:
        found = self._records(self._query(ESCALATIONS, f"PartitionKey eq '{self._quoted(plan_id)}'", PAGE), EscalationRecord)
        return sorted(found, key=lambda r: (r.kind, r.number))

    def cursor_get(self) -> str:
        row, _ = self._get(ESCALATIONS, "cursor", "ladder")
        return str((row or {}).get("key") or "")

    def cursor_put(self, key: str) -> None:
        self._upsert(ESCALATIONS, "cursor", "ladder", None, key=key)

    def told_get(self, oid: str) -> dict[str, str]:
        rows = self._query(ESCALATIONS, f"PartitionKey eq '{self._quoted(TOLD + oid.lower())}'", PAGE * MAX_PAGES, "told")
        return {str(row["RowKey"]): str(row.get("at") or "") for row in rows}

    def told_put(self, oid: str, plan_id: str, at: str) -> None:
        self._upsert(ESCALATIONS, TOLD + oid.lower(), plan_id, None, at=at)

    def told_delete(self, oid: str, plan_id: str) -> None:
        self._delete(ESCALATIONS, TOLD + oid.lower(), plan_id)

    def lesson_put(self, lesson: LessonRecord) -> None:
        self._upsert(LESSONS, "l", lesson.lesson_id, lesson, rtype=self._quoted(type_key(lesson.resource_type)), family=self._quoted(lesson.family), updatedAt=lesson.updated_at)

    def lessons_of(self, resource_type: str, limit: int = 500) -> list[LessonRecord]:
        flt = f"PartitionKey eq 'l' and rtype eq '{self._quoted(type_key(resource_type))}'"
        found = self._records(self._query(LESSONS, flt, PAGE), LessonRecord)
        return sorted(found, key=lambda lesson: (lesson.closed_at, lesson.lesson_id), reverse=True)[:limit]

    def lessons_recent(self, limit: int = 300) -> list[LessonRecord]:
        found = self._records(self._query(LESSONS, "PartitionKey eq 'l'", PAGE), LessonRecord)
        return sorted(found, key=lambda lesson: (lesson.updated_at, lesson.lesson_id), reverse=True)[:limit]

    def claim_put(self, claim: ClaimRecord) -> None:
        self._upsert(CLAIMS, "k", claim.claim_id, claim, rtype=self._quoted(type_key(claim.resource_type)), state=self._quoted(claim.state))

    def claims_of(self, resource_type: str) -> list[ClaimRecord]:
        flt = f"PartitionKey eq 'k' and rtype eq '{self._quoted(type_key(resource_type))}'"
        return sorted(self._records(self._query(CLAIMS, flt, PAGE), ClaimRecord), key=lambda c: (c.read_at, c.claim_id), reverse=True)

    def claims_recent(self, limit: int = 500) -> list[ClaimRecord]:
        found = self._records(self._query(CLAIMS, "PartitionKey eq 'k'", PAGE), ClaimRecord)
        return sorted(found, key=lambda c: (c.read_at, c.claim_id), reverse=True)[:limit]

    def pattern_put(self, pattern: PatternRecord) -> None:
        self._upsert(PATTERNS, "p", pattern.pattern_id, pattern, rtype=self._quoted(type_key(pattern.kind)), status=self._quoted(pattern.status))

    def pattern_get(self, pattern_id: str) -> PatternRecord | None:
        row, _ = self._get(PATTERNS, "p", pattern_id)
        return None if row is None else self._records([row], PatternRecord)[0]

    def patterns_all(self, limit: int = 500) -> list[PatternRecord]:
        found = self._records(self._query(PATTERNS, "PartitionKey eq 'p'", PAGE), PatternRecord)
        return sorted(found, key=lambda p: (p.updated_at, p.pattern_id), reverse=True)[:limit]

    def pattern_delete(self, pattern_id: str) -> None:
        self._delete(PATTERNS, "p", pattern_id)

    def policy_put(self, policy: PolicyRecord) -> None:
        self._upsert(POLICIES, "o", policy.policy_id, policy)

    def policies_all(self) -> list[PolicyRecord]:
        return sorted(self._records(self._query(POLICIES, "PartitionKey eq 'o'", PAGE), PolicyRecord), key=lambda p: (p.at, p.policy_id), reverse=True)

    def policy_delete(self, policy_id: str) -> None:
        self._delete(POLICIES, "o", policy_id)

    def observation_put(self, record: ObservationRecord) -> None:
        self._upsert(OBSERVATIONS, "o", record.obs_id, record, rtype=self._quoted(type_key(record.kind)), at=record.at)

    def observation_get(self, obs_id: str) -> ObservationRecord | None:
        row, _ = self._get(OBSERVATIONS, "o", obs_id)
        return None if row is None else self._records([row], ObservationRecord)[0]

    def observations_recent(self, limit: int = 3000, since: str = "") -> list[ObservationRecord]:
        """The newest observations, at most `limit`, and with `since` only those of that time or later, which the service filters itself: the rows come in the order of their keys, so a read of the first
        `limit` rows of the whole table would hold an arbitrary part of it once it is larger."""
        flt = "PartitionKey eq 'o'" + (f" and at ge '{self._quoted(since)}'" if since else "")
        found = self._records(self._query(OBSERVATIONS, flt, min(max(limit, 1), PAGE * MAX_PAGES)), ObservationRecord)
        return sorted(found, key=lambda o: (o.at, o.obs_id), reverse=True)[:limit]

    def profile_put(self, profile: CapabilityRecord) -> None:
        self._upsert(PROFILES, "p", f"{reverse_key(parse(profile.at))}_{profile.run_id}", profile)

    def profile_latest(self) -> CapabilityRecord | None:
        rows = self._query(PROFILES, "PartitionKey eq 'p'", 1)
        return self._records(rows, CapabilityRecord)[0] if rows else None

    @staticmethod
    def _book_key(service: str, region: str, product: str) -> str:
        """The row of a read of the price list: the words of a platform name hold spaces and marks that a key may not, so the row is the hash of the three words, and the record holds them."""
        return hashlib.sha256(f"{service}|{region}|{product}".encode("utf-8")).hexdigest()[:32]

    def book_put(self, record: PriceBookRecord) -> None:
        self._upsert(PRICEBOOK, "b", self._book_key(record.service, record.region, record.product), record)

    def book_get(self, service: str, region: str, product: str) -> PriceBookRecord | None:
        row, _ = self._get(PRICEBOOK, "b", self._book_key(service, region, product))
        return None if row is None else self._records([row], PriceBookRecord)[0]

    def investigation_put(self, record: InvestigationRecord) -> None:
        self._upsert(INVESTIGATIONS, "i", f"{reverse_key(parse(record.at))}_{record.run_id}", record)
        for row in self._query(INVESTIGATIONS, "PartitionKey eq 'i'", PAGE)[KEPT_INVESTIGATIONS:]:  # the keys sort the newest first
            self._delete(INVESTIGATIONS, "i", _text(row.get("RowKey")))

    def investigations_recent(self, limit: int = KEPT_INVESTIGATIONS) -> list[InvestigationRecord]:
        found = self._records(self._query(INVESTIGATIONS, "PartitionKey eq 'i'", limit), InvestigationRecord)
        return sorted(found, key=lambda r: (r.at, r.run_id), reverse=True)

    def check_latest(self) -> CheckRecord | None:
        row, _ = self._get(CHECKS, "d", "latest")
        return None if row is None else self._records([row], CheckRecord)[0]

    def check_put(self, check: CheckRecord) -> None:
        self._upsert(CHECKS, "d", "latest", check)

    def check_claim(self, check: CheckRecord, after: str) -> bool:
        """The write is made only over the check that the caller saw: a row that is not there is made with Insert Entity (409 when another caller made it first), and a row that is there is
        replaced with the ETag that was read (`If-Match`, 412 when another caller replaced it)."""
        row, etag = self._get(CHECKS, "d", "latest")
        if (self._records([row], CheckRecord)[0].started_at if row is not None else "") != after:
            return False
        if row is None:
            return self._insert(CHECKS, "d", "latest", check)
        if not etag:
            raise StoreError("the service gave no ETag for the check, so that nothing can be written over a check that it did not see")
        try:
            self._call("PUT", self._address(CHECKS, "d", "latest"), body=self._entity("d", "latest", check), headers={"Prefer": "return-no-content", "If-Match": etag})
        except StoreError as error:
            if self._status(error) in (404, 412):
                return False
            raise
        return True

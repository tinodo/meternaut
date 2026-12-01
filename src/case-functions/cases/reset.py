"""The reset: one clean start for what Meternaut shows and keeps, asked for by the owner through the deployment workflow and never started by the clock.

It clears the record of the runs, what each investigation looked at, every request that nobody answered (open, held, or taken back by Meternaut) and every case that no kept request stands on, with the
rows of the ladder of the requests that go. It keeps what a person said (every request that was answered or acted on, with its case, its answers and its change), the marks of what is not to be touched,
the settings and the switches, what the system learned (the lessons, the claims, the profile, the price book), the e-mails that were sent, the drift check, and the two private ledgers of the billing
check and the research.

Nothing is deleted before it is copied: each row that goes is first written as it is to a table of the day (`<table>bak<yyyymmdd>`), the copy is read back, and only a complete copy lets the deletion
start. Then the choice is made again on what the tables hold, and only a row that both choices clear is deleted: a request that a person answered meanwhile stays, with its case and its ladder. The job
`reset-count` does the same reading and writes nothing. Both say counts only in the History: no name of a resource, no text of a finding. The messages carry a job and a request id and
nothing else (cases/control.py), so nothing in them chooses a table or a row, and a message that is delivered again is refused: a reset that was begun is never begun again by the host.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Mapping

from . import switches
from .events import History
from .http import Client, Transport, default_transport
from .identity import Identity, IdentityError
from .loop_config import STORE_ACCOUNT_NAME
from .memory_store import parse, utc_now
from .models import PlanRecord, RunRecord, StoreError
from .redact import Redactor
from .store import ACTIONS, CASES, DECISIONS, ESCALATIONS, INVESTIGATIONS, KEY, MAX_PAGES, PAGE, PLANS, RUNS, SWITCHES, TOLD, TableStore

JOB_COUNT = "reset-count"
JOB_CLEAR = "reset-clear"
JOBS = (JOB_COUNT, JOB_CLEAR)
ID = re.compile(r"[a-f0-9]{32}")
READ = (RUNS, CASES, PLANS, DECISIONS, ACTIONS, INVESTIGATIONS, ESCALATIONS)  # every table that the choice of the rows depends on
CLEARED = (ESCALATIONS, PLANS, CASES, INVESTIGATIONS, RUNS)  # the tables that rows go from, in the order in which they go: no request is left without its case, and the runs go last
KEPT_STATES = ("approved", "consumed", "declined", "withdrawn", "failed")  # a request in one of these states was answered or acted on by a person (cases/models.py PLAN_STATES)
RUNNING_FOR = dt.timedelta(hours=1)  # a Watch that began less than this long ago and has no end may still be writing
MAX_ROWS = PAGE * MAX_PAGES
COUNT_SECONDS = 90.0
CLEAR_SECONDS = 270.0


def archive(table: str, day: str) -> str:
    """The table that keeps the rows of a table that the reset cleared on a day (yyyymmdd)."""
    return f"{table}bak{day}"


def store_calls(account: str, day: str) -> tuple[tuple[str, re.Pattern[str]], ...]:
    """The calls that the reset may make, and no others: it lists the tables that it reads and the day's tables of the archive, writes only to the day's tables of the archive, and deletes
    one row at a time from the tables that it clears."""
    host = re.escape(f"https://{account}.table.core.windows.net")
    archives = "|".join(archive(table, day) for table in CLEARED)
    return (
        ("POST", re.compile(host + "/Tables", re.I)),
        ("POST", re.compile(host + rf"/(?:{archives})", re.I)),
        ("GET", re.compile(host + rf"/(?:{'|'.join(READ)}|{archives})\(\)", re.I)),
        ("GET", re.compile(host + rf"/{SWITCHES}\(PartitionKey='w',RowKey='all'\)", re.I)),
        ("DELETE", re.compile(host + rf"/(?:{'|'.join(CLEARED)})\(PartitionKey='{KEY}',RowKey='{KEY}'\)", re.I)),
    )


class ResetStore(TableStore):
    def __init__(self, *args, day: str, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.day = day

    def _ensure(self, table: str) -> None:
        if table not in {archive(name, self.day) for name in CLEARED}:
            raise StoreError("the reset can only write its own archive")
        super()._ensure(table)

    def rows(self, table: str) -> list[dict]:
        """Every row of a table, or a StoreError when there are more than the store reads in one go: a choice made on part of a table is no choice."""
        found = self._query(table, "", MAX_ROWS, table)
        if table in self.truncated:
            raise StoreError("a table has more rows than the reset reads")
        return found

    def archive(self, table: str, rows: list[dict]) -> int:
        """Writes the rows to the table of the day as they are (the time of a row is the service's own) and reads that table back: how many of the rows are in it. A row that is there already (an
        earlier try on the same day) is there, whatever the service says to writing it again."""
        name = archive(table, self.day)
        self._ensure(name)
        for row in rows:
            entity = {key: value for key, value in row.items() if key != "Timestamp" and not key.startswith("odata.")}
            try:
                self._call("POST", f"{self.base}/{name}", body=entity, headers={"Prefer": "return-no-content"})
            except StoreError as error:
                if self._status(error) != 409:
                    raise
        there = {(row.get("PartitionKey"), row.get("RowKey")) for row in self._query(name, "", MAX_ROWS)}
        return sum(1 for row in rows if (row["PartitionKey"], row["RowKey"]) in there)

    def remove(self, table: str, row: dict) -> None:
        self._delete(table, row["PartitionKey"], row["RowKey"])  # a row that is gone already is what was wanted


@dataclass
class Selection:
    rows: dict[str, int] = field(default_factory=dict)  # the rows that each table has
    clear: dict[str, list[dict]] = field(default_factory=dict)  # the rows that go, by table, as they were read
    unreadable: int = 0  # the requests that could not be read: the reset does not clear what it cannot tell apart

    def cleared(self, table: str) -> int:
        return len(self.clear.get(table, ()))

    def kept(self, table: str) -> int:
        return self.rows.get(table, 0) - self.cleared(table)


def _addressable(row: dict) -> bool:
    return all(isinstance(row.get(name), str) and re.fullmatch(KEY, row[name]) for name in ("PartitionKey", "RowKey"))


def select(read: Mapping[str, list[dict]]) -> Selection:
    """The rows that the reset clears, from the rows of the tables that it reads. A request goes when no person touched it: it is open, held or taken back, and it has no answer and no change. A
    case goes when no request that stays stands on it. The rows of the ladder go with their request, the record of the runs and what each investigation looked at go whole, and nothing else goes."""
    chosen = Selection(rows={table: len(rows) for table, rows in read.items()})
    decided = {row.get("PartitionKey") for row in read.get(DECISIONS, ())}
    acted = {row.get("RowKey") for row in read.get(ACTIONS, ()) if row.get("PartitionKey") == "a"}
    going: dict[str, list[dict]] = {table: [] for table in CLEARED}
    gone: set[str] = set()  # the requests that go
    standing: set[str] = set()  # the cases that a request which stays stands on
    for row in read.get(PLANS, ()):
        try:
            plan = PlanRecord.from_json(row["data"])
        except (KeyError, ValueError, TypeError, RecursionError):
            chosen.unreadable += 1
            continue
        if plan.state in KEPT_STATES or row.get("RowKey") in decided or row.get("RowKey") in acted or not _addressable(row):
            standing.add(plan.case_id)
        else:
            gone.add(row["RowKey"])
            going[PLANS].append(row)
    going[CASES] = [row for row in read.get(CASES, ()) if row.get("PartitionKey") == "c" and _addressable(row) and row["RowKey"] not in standing]
    for row in read.get(ESCALATIONS, ()):
        partition = row.get("PartitionKey")
        if _addressable(row) and (partition in gone or (isinstance(partition, str) and partition.startswith(TOLD) and row.get("RowKey") in gone)):
            going[ESCALATIONS].append(row)
    going[INVESTIGATIONS] = [row for row in read.get(INVESTIGATIONS, ()) if row.get("PartitionKey") == "i" and _addressable(row)]
    going[RUNS] = [row for row in read.get(RUNS, ()) if row.get("PartitionKey") == "r" and _addressable(row)]
    chosen.clear = going
    return chosen


def _watch_running(rows: list[dict], now: dt.datetime) -> bool:
    """Whether a Watch began lately and has not ended: it may still be writing the records that the reset would clear."""
    for row in rows:
        try:
            run = RunRecord.from_json(row["data"])
            if run.finished_at is None and now - parse(run.started_at) < RUNNING_FOR:
                return True
        except (KeyError, ValueError, TypeError, RecursionError):
            continue
    return False


def _totals(chosen: Selection) -> dict:
    return {"rows": sum(chosen.rows.values()), "cleared": sum(chosen.cleared(table) for table in CLEARED), "plansCleared": chosen.cleared(PLANS), "plansKept": chosen.kept(PLANS),
            "casesCleared": chosen.cleared(CASES), "casesKept": chosen.kept(CASES)}


def _remaining(st: ResetStore, going: Mapping[str, list[dict]]) -> int:
    """How many of the rows that were to go are still in their tables."""
    left = 0
    for table in CLEARED:
        wanted = {(row["PartitionKey"], row["RowKey"]) for row in going[table]}
        if wanted:
            left += sum(1 for row in st.rows(table) if (row.get("PartitionKey"), row.get("RowKey")) in wanted)
    return left


def reset(st: ResetStore, clearing: bool, clock: Callable[[], dt.datetime], history: History) -> dict:
    """The whole job on a store. Returns how it ended: a state and the counts."""
    read = {table: st.rows(table) for table in READ}
    chosen = select(read)
    totals = _totals(chosen)

    def said(archived: Mapping[str, int] | None = None, deleted: Mapping[str, int] | None = None) -> None:
        for table in CLEARED:
            more = {} if archived is None or deleted is None else {"archived": archived.get(table, 0), "deleted": deleted.get(table, 0)}
            history.emit("reset.table", table=table, rows=chosen.rows.get(table, 0), cleared=chosen.cleared(table), kept=chosen.kept(table), **more)

    if not clearing:
        said()
        return {"state": "counted", **totals}
    if chosen.unreadable:
        return {"state": "unreadable-rows", **totals}
    if switches.pulled(st, "all"):
        return {"state": "paused", **totals}
    if _watch_running(read[RUNS], clock()):
        return {"state": "watch-running", **totals}
    archived = {table: st.archive(table, rows) for table, rows in chosen.clear.items() if rows}
    if any(archived[table] != len(chosen.clear[table]) for table in archived):
        said(archived, Counter())
        return {"state": "archive-incomplete", **totals}
    # The choice is made again on what the tables hold now, and only the rows that both choices clear are deleted: a person who answered a request since the first read keeps it, with its case and its
    # ladder, and a row that a Watch wrote since is not in the copy and is never touched.
    again = select({table: st.rows(table) for table in READ})
    if again.unreadable:
        said(archived, Counter())
        return {"state": "unreadable-rows", **totals}
    still = {table: {(row["PartitionKey"], row["RowKey"]) for row in rows} for table, rows in again.clear.items()}
    going = {table: [row for row in rows if (row["PartitionKey"], row["RowKey"]) in still[table]] for table, rows in chosen.clear.items()}
    deleted: Counter[str] = Counter()
    try:
        for table in CLEARED:
            for row in going[table]:
                st.remove(table, row)
                deleted[table] += 1
        left = _remaining(st, going)
    except StoreError:
        said(archived, deleted)
        return {"state": "partial", **totals, "deleted": sum(deleted.values())}
    said(archived, deleted)
    return {"state": "cleared" if not left else "partial", **totals, "deleted": sum(deleted.values()), "remaining": left}


def run_reset(job: str, request: str, env: Mapping[str, str] | None = None, *, clock: Callable[[], dt.datetime] = utc_now, monotonic: Callable[[], float] = time.monotonic,
              sleep: Callable[[float], None] = time.sleep, transport: Transport = default_transport, fetch=None) -> None:
    """One count or one clearing, with the History saying how it ended. It never raises for the store: the end says `store-unavailable`."""
    if job not in JOBS or not ID.fullmatch(request):
        raise ValueError("the reset needs a known job and a valid request id")
    env = os.environ if env is None else env
    mode = "clear" if job == JOB_CLEAR else "count"
    redact = Redactor()
    history = History(request, request, clock, redact)
    history.emit("reset.started", mode=mode)
    try:
        account = (env.get(STORE_ACCOUNT_NAME) or "").strip()
        identity = Identity(env, sleep=sleep, **({"fetch": fetch} if fetch else {}))
        day = clock().strftime("%Y%m%d")
        client = Client(store_calls(account, day), redact, transport=transport, sleep=sleep, monotonic=monotonic)
        client.deadline = monotonic() + (CLEAR_SECONDS if mode == "clear" else COUNT_SECONDS)
        st = ResetStore(client, lambda resource: identity.token(resource, within=client.remaining()), account, day=day, clock=clock)
        end = reset(st, mode == "clear", clock, history)
    except (StoreError, IdentityError):
        end = {"state": "store-unavailable"}
    history.emit("reset.finished", mode=mode, **end)

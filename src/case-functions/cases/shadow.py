"""A manual billing evidence check. The only writes are append-only checkpoints in its own table."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping

from . import bill_evidence as bill
from . import config, scope, switches
from .arm import COST_API, Arm
from .events import History
from .http import COST_QUERY_CALL, SUBSCRIPTIONS_CALL, Client, Transport, default_transport
from .identity import Identity, IdentityError
from .loop_config import STORE_ACCOUNT_NAME
from .memory_store import stamp, utc_now
from .models import Record, StoreError
from .redact import Redactor
from .store import KEY, SWITCHES, TableStore

JOB = "billing-shadow"
TABLE = "mnshadowbilling"
READ_SECONDS = 20 * 60.0
CHECKPOINT_SECONDS = 30.0
PART_SIZE = 24_000
SOURCE = f"Cost Management Query {COST_API}"
RESULT_COUNTS = ("subscriptions", "read", "matched", "empty", "gaps")
RESULT_REASONS = ("", "scope-incomplete", "read-deadline", "paused-or-switch-unreadable", "billing-gaps", "no-billed-lines")


def store_calls(account: str) -> tuple[tuple[str, re.Pattern[str]], ...]:
    host = re.escape(f"https://{account}.table.core.windows.net")
    return (
        ("POST", re.compile(host + "/Tables", re.I)),
        ("POST", re.compile(host + f"/{TABLE}", re.I)),
        ("GET", re.compile(host + rf"/{TABLE}\(PartitionKey='{KEY}',RowKey='finished'\)", re.I)),
        ("GET", re.compile(host + rf"/{SWITCHES}\(PartitionKey='w',RowKey='all'\)", re.I)),
    )


@dataclass(frozen=True)
class Checkpoint(Record):
    evidence: dict


def checked_finish(result: object) -> dict:
    if (not isinstance(result, dict) or result.keys() != {"ok", "reason", *RESULT_COUNTS} or type(result["ok"]) is not bool
            or result["reason"] not in RESULT_REASONS or any(type(result[name]) is not int or result[name] < 0 for name in RESULT_COUNTS)):
        raise StoreError("the shadow checkpoint has invalid fields")
    if (result["read"] > result["subscriptions"] or sum(result[name] for name in ("matched", "empty", "gaps")) != result["read"] * len(bill.BASES) * len(bill.DETAILS)
            or result["ok"] != (not result["reason"] and result["read"] == result["subscriptions"] and result["gaps"] == 0 and result["matched"] > 0)):
        raise StoreError("the shadow checkpoint has inconsistent coverage")
    return result


class ShadowStore(TableStore):
    def _ensure(self, table: str) -> None:
        if table != TABLE:
            raise StoreError("shadow cannot create or write a live table")
        super()._ensure(table)

    def start(self, request: str, evidence: dict) -> bool:
        return self._insert(TABLE, request, "started", Checkpoint(evidence))

    def append(self, request: str, key: str, evidence: dict) -> None:
        if not self._insert(TABLE, request, key, Checkpoint(evidence)):
            raise StoreError("a shadow checkpoint already exists")

    def finish(self, request: str, evidence: dict) -> None:
        self._insert(TABLE, request, "finished", Checkpoint(evidence))
        if self.finished(request) != evidence:
            raise StoreError("the final shadow checkpoint did not read back")

    def finished(self, request: str) -> dict | None:
        row, _ = self._get(TABLE, request, "finished")
        if row is None:
            return None
        try:
            result = Checkpoint.from_json(row["data"]).evidence
        except (KeyError, TypeError, ValueError, RecursionError):
            raise StoreError("the shadow checkpoint is unreadable") from None
        return checked_finish(result)


def receipt_bytes(item: object) -> bytes:
    return json.dumps(item, separators=(",", ":"), sort_keys=True, ensure_ascii=True).encode("ascii") + b"\n"


def _parts(store: ShadowStore, request: str, key: str, items: Iterable[object]) -> tuple[int, str]:
    digest = hashlib.sha256()
    parts, size, batch = 0, 0, []
    for item in items:
        encoded = receipt_bytes(item)
        digest.update(encoded)
        if size + len(encoded) > PART_SIZE and batch:
            parts += 1
            store.append(request, f"{key}-{parts:04d}", {"items": batch})
            size, batch = 0, []
        batch.append(item)
        size += len(encoded)
    if batch:
        parts += 1
        store.append(request, f"{key}-{parts:04d}", {"items": batch})
    return parts, digest.hexdigest()


def _receipt(store: ShadowStore, request: str, subscription: str, basis: bill.Basis, read: bill.Read, comparison: bill.Comparison | None = None) -> None:
    key = f"{subscription}-{basis}-{read.grain.name}"
    parts, digest = _parts(store, request, key, (
        {"dimensions": line.dimensions, "currency": line.currency, "cost": str(line.cost),
         "quantity": None if line.quantity is None else str(line.quantity)} for line in read.lines
    ))
    receipt = {"source": SOURCE, "subscription": subscription, "basis": basis, "dimensions": read.grain.dimensions, "quantityRequested": read.grain.quantity,
               "state": read.state, "reason": read.reason, "providerCode": read.provider_code, "lines": len(read.lines), "parts": parts, "digest": digest,
               "unresolvedRows": sum(None in line.dimensions for line in read.lines)}
    if read.grain.quantity:
        receipt["missingQuantityRows"] = sum(line.quantity is None for line in read.lines)
    if comparison is not None:
        receipt.update(reconciliation=comparison.state, residual={code: str(amount) for code, amount in comparison.residual.items()})
    store.append(request, key, receipt)


def _read_scope(arm: Arm, store: ShadowStore, request: str, subscription: str, first: dt.date, last: dt.date) -> tuple[int, int, int]:
    matched, zero, gaps = 0, 0, 0
    for basis in bill.BASES:
        total = bill.read(arm, subscription, first, last, basis, bill.TOTAL)
        _receipt(store, request, subscription, basis, total)
        for grain in bill.DETAILS:
            detail = (bill.read(arm, subscription, first, last, basis, grain) if total.state == "read"
                      else bill.Read(grain, "not-read", reason="no-comparable-total"))
            comparison = bill.compare(total, detail)
            _receipt(store, request, subscription, basis, detail, comparison)
            matched += comparison.state == "reconciled"
            zero += comparison.state == "observed-zero"
            gaps += comparison.state not in ("reconciled", "observed-zero")
    return matched, zero, gaps


def _readback(store: ShadowStore, request: str, history: History) -> None:
    result = store.finished(request)
    if result is None:
        history.emit("shadow.skipped", reason="no-finish-checkpoint")
    else:
        history.emit("shadow.finished", **result)


def run_shadow(request: str, env: Mapping[str, str] | None = None, *, checkpoint_only: bool = False, clock: Callable[[], dt.datetime] = utc_now,
               monotonic: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
               transport: Transport = default_transport, fetch=None) -> None:
    if not re.fullmatch(r"[a-f0-9]{32}", request):
        raise ValueError("the shadow check needs a valid request id")
    env = os.environ if env is None else env
    redact = Redactor()
    history = History(request, request, clock, redact)
    now = clock()
    last = now.astimezone(dt.timezone.utc).date().replace(day=1) - dt.timedelta(days=1)
    first = last.replace(day=1)
    deadline = monotonic() + READ_SECONDS
    try:
        account = (env.get(STORE_ACCOUNT_NAME) or "").strip()
        identity = Identity(env, sleep=sleep, **({"fetch": fetch} if fetch else {}))
        store_client = Client(store_calls(account), redact, transport=transport, sleep=sleep, monotonic=monotonic)
        store_client.deadline = monotonic() + CHECKPOINT_SECONDS if checkpoint_only else deadline + CHECKPOINT_SECONDS
        store = ShadowStore(store_client, lambda resource: identity.token(resource, within=store_client.remaining()), account, clock=clock)
        if checkpoint_only:
            _readback(store, request, history)
            return
        settings = config.load(env)
        if switches.pulled(store, "all"):
            history.emit("shadow.finished", ok=False, reason="paused-or-switch-unreadable")
            return
        if not store.start(request, {"version": 1, "source": SOURCE, "at": stamp(now), "first": first.isoformat(), "last": last.isoformat(),
                                     "reconciliationTolerance": str(bill.TOLERANCE), "readSeconds": READ_SECONDS}):
            _readback(store, request, history)
            return
        history.emit("shadow.started", month=first.isoformat()[:7])
        arm_client = Client((SUBSCRIPTIONS_CALL, COST_QUERY_CALL), redact, transport=transport, sleep=sleep, monotonic=monotonic)
        arm_client.deadline = deadline
        arm = Arm(arm_client, lambda resource: identity.token(resource, within=arm_client.remaining()))
        selected = scope.resolve(arm, settings, redact=redact)
        parts, digest = _parts(store, request, "scope", selected.subscriptions)
        store.append(request, "scope", {"source": selected.source, "complete": not selected.notes, "parts": parts,
                                        "digest": digest, "subscriptions": len(selected.subscriptions)})
        read, matched, zero, gaps = 0, 0, 0, 0
        reason = "scope-incomplete" if selected.notes else ""
        for subscription in selected.subscriptions:
            if monotonic() >= deadline:
                reason = "read-deadline"
                break
            if read and switches.pulled(store, "all"):
                reason = "paused-or-switch-unreadable"
                break
            a, b, c = _read_scope(arm, store, request, subscription, first, last)
            read, matched, zero, gaps = read + 1, matched + a, zero + b, gaps + c
        finished = {"ok": not reason and gaps == 0 and matched > 0, "reason": reason or ("billing-gaps" if gaps else "no-billed-lines" if not matched else ""),
                    "subscriptions": len(selected.subscriptions), "read": read, "matched": matched, "empty": zero, "gaps": gaps}
        store.finish(request, finished)
        history.emit("shadow.finished", **finished)
    except config.ConfigError:
        history.emit("shadow.finished", ok=False, reason="configuration-unavailable")
    except scope.ScopeError:
        history.emit("shadow.finished", ok=False, reason="scope-unavailable")
    except (StoreError, IdentityError):
        history.emit("shadow.finished", ok=False, reason="checkpoint-unavailable")

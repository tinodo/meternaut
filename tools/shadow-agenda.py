"""Replay the shadow agenda offline from an authorized capture in local/records.

A capture contains a request id and the Table entities of its billing checkpoint:
{"request": "...", "entities": [{"PartitionKey": "...", "RowKey": "...", "data": "..."}]}.
The output is private and never replaces an existing record. No Azure or model is called.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "case-functions"))

from cases.shadow import Checkpoint
from cases.shadow_agenda import LANES, AgendaError, prepare
from cases.store import KEY, MAX_DATA

MAX_SNAPSHOT_BYTES = 16 * 1024 * 1024


def _private(path: Path) -> Path:
    directory = ROOT / "local" / "records"
    resolved = path.resolve()
    if directory.resolve() != directory or resolved == directory or not resolved.is_relative_to(directory):
        raise AgendaError("the capture and output must be files under local/records")
    return resolved


def _capture(path: Path) -> tuple[str, dict[str, dict]]:
    with path.open("rb") as source:
        raw = source.read(MAX_SNAPSHOT_BYTES + 1)
    if len(raw) > MAX_SNAPSHOT_BYTES:
        raise AgendaError("the offline billing capture is larger than the replay limit")
    document = json.loads(raw)
    if not isinstance(document, dict) or set(document) != {"request", "entities"}:
        raise AgendaError("the file is not a billing checkpoint capture")
    request, rows = document["request"], document["entities"]
    if not isinstance(request, str) or not re.fullmatch(r"[a-f0-9]{32}", request) or not isinstance(rows, list):
        raise AgendaError("the billing capture has no valid request id or row list")
    evidence = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("PartitionKey") != request:
            raise AgendaError("the capture contains a row from outside its request")
        key, data = row.get("RowKey"), row.get("data")
        if not isinstance(key, str) or not re.fullmatch(KEY, key) or key in evidence or not isinstance(data, str) or len(data) > MAX_DATA:
            raise AgendaError("the capture contains a malformed or duplicate checkpoint row")
        try:
            record = Checkpoint.from_json(data).evidence
        except (ValueError, KeyError, TypeError, RecursionError):
            raise AgendaError("the capture contains an unreadable checkpoint") from None
        if not isinstance(record, dict):
            raise AgendaError("the capture contains an unreadable checkpoint")
        evidence[key] = record
    return request, evidence


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=len(LANES), help="maximum number of questions")
    parser.add_argument("--rotation", type=int, default=0, help="frozen starting slot for the replay")
    args = parser.parse_args(argv)
    try:
        source, target = _private(args.snapshot), _private(args.out)
        request, evidence = _capture(source)
        ledger = prepare(request, evidence.get, limit=args.limit, rotation=args.rotation)
        text = json.dumps(ledger, ensure_ascii=True, indent=2, sort_keys=True) + "\n"
        with target.open("x", encoding="utf-8") as output:
            output.write(text)
    except AgendaError as error:
        print(f"Cannot prepare the agenda: {error}.", file=sys.stderr)
        return 1
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        print("Cannot prepare the agenda: the billing capture is not valid JSON.", file=sys.stderr)
        return 1
    except FileExistsError:
        print("Cannot write the ledger: the output already exists.", file=sys.stderr)
        return 1
    except OSError:
        print("Cannot read the capture or write the ledger in local/records.", file=sys.stderr)
        return 1
    print(f"Selected {len(ledger['selected'])} questions from {ledger['actualCostCells']} actual-cost cells across {ledger['scopeCount']} scopes. "
          f"Cells without attribution: {ledger['unallocatedCells']}. No investigation or recommendation was run.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

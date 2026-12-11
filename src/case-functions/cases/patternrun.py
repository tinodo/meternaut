"""Applies the patterns that are in use (docs/proposals/34-playbook.md, part 3b): code checks each of them over what an investigation measured, and what meets one is a finding that no AI judged.

A pattern that is in use is one that an AI stated, code checked on the estate and the owner has not stopped: it goes in use by itself (`playbook.started`), and the owner may put a stopped one in use again. Here it
runs. The resources of its kind that the run holds and that a tool showed
(they have a handle) are checked against its conditions with the values that the tools recorded in the run, the values that the replay counts (cases/replay.py). A resource that meets every condition is a hit. One
whose value for a condition is not known is no hit and is not counted as a miss. The hits of one pattern are one finding, written in the form in which the Investigator writes its findings, so that the checks of
code, the guards, the pricing and the places of the cap of cases are the ones that every finding gets (cases/investigate.py). No AI is asked and nothing is read: the pattern runs on what the beats measured, and
on the facts that code read for it (cases/surroundings.py) when it compares one: those are the only reads, with reads only, and a resource that has none is left out of both counts.
Nothing here writes: it returns the findings and their counts. (The module that makes the changes that people approved is cases/runner.py; this is not it.)
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Iterable

from . import playbook, signals
from .agents import MAX_HANDLES
from .models import PatternRecord
from .replay import value_of

MAX_PATTERNS = 30  # the patterns that one run applies: the ones that more independent checks confirmed first, then the ones that more resources fitted. They go in use by themselves, so they add up (3 a run, 6 a kind at most)
FACT_KINDS = 2  # the kinds of resources that a run reads the facts of for the patterns in use that compare one: a read is a few dozen queries of Resource Graph and the Activity Log
SUMMARY_CHARS = 600  # the sentence of a finding that code wrote (a case keeps this many)


@dataclass(frozen=True)
class Applied:
    """What one pattern found in one run: how many resources of its kind the run held and had every value for, how many meet every condition, the handles of those (the dearest first, MAX_HANDLES at most)
    and the finding in the form of an answer of the Investigator."""

    pattern: PatternRecord
    held: int
    seen: int
    hits: int
    handles: tuple[str, ...]
    raw: dict


def _number(value: object) -> float | int | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def chosen(patterns: Iterable[PatternRecord]) -> list[PatternRecord]:
    """The patterns that a run applies: those that are in use and whose stored conditions are valid (a record that was edited is not run), MAX_PATTERNS at most."""
    active = [pattern for pattern in patterns if pattern.status == "active" and playbook.valid(pattern) is not None]
    return sorted(active, key=lambda pattern: (-len(pattern.confirmed), -pattern.hits, pattern.pattern_id))[:MAX_PATTERNS]


def words(pattern: PatternRecord, hits: int, seen: int, held: int) -> str:
    """The sentence of the finding, in the words of code: how many resources meet the pattern that is in use, and its conditions."""
    text = (f"{hits} of the {seen} resources of this kind that the run could check {'meets' if hits == 1 else 'meet'} the pattern that is in use: "
            f"{playbook.conditions_text(playbook.valid(pattern) or ())}.")
    return text + (f" The run had every value for {seen} of the {held} that it held." if held > seen else "")


def apply(toolbox: object, pattern: PatternRecord) -> Applied | None:
    """The pattern checked over the resources of its kind that the run holds: None when none of them has a handle and every value and meets it (nothing to say), else what it found. The conditions are read as
    the replay reads them: a property as the toolbox holds it, a measurement as the tools recorded it over exactly the window of the condition."""
    conditions = playbook.valid(pattern)
    if conditions is None:
        return None
    guarded = playbook.guarded(conditions)
    rows = [(resource, properties, handle) for resource, properties, handle in toolbox.held(pattern.kind) if handle]  # type: ignore[attr-defined]
    seen = 0
    hits: list[tuple[float, str, dict]] = []
    for resource, properties, handle in rows:
        found = (toolbox.evidence.get(handle) or {}).get("metrics", {})  # type: ignore[attr-defined]
        metrics = found if isinstance(found, dict) else {}
        fit = playbook.fits(guarded, lambda condition: value_of(condition, properties, metrics))
        if fit is None:
            continue
        seen += 1
        if fit:
            hits.append((float(_number(getattr(resource, "cost_usd_30d", None)) or 0.0), handle, metrics))
    if not hits:
        return None
    hits.sort(key=lambda row: (-row[0], row[1]))
    kept = hits[:MAX_HANDLES]
    names = list(dict.fromkeys(condition["name"] for condition in conditions if condition["on"] == "metric"))
    cited = [{"handle": handle, "metric": name, "total": total} for _, handle, metrics in kept for name in names
             if isinstance(metrics.get(name), dict) and (total := _number(metrics[name].get("total"))) is not None]
    raw = {"basis": pattern.basis, "proposal": pattern.proposal, "confidence": 0, "summary": words(pattern, len(hits), seen, len(rows)), "handles": [handle for _, handle, _ in kept],
           "metric_evidence": cited}
    return Applied(pattern, len(rows), seen, len(hits), tuple(handle for _, handle, _ in kept), raw)


def run(toolbox: object, patterns: Iterable[PatternRecord], facts: Callable[[str], object] | None = None, series: Callable[[str], object] | None = None) -> list[Applied]:
    """What the patterns that are in use found over what the run holds, one entry for each pattern that found something, in the order of `chosen`. `facts` reads the facts (cases/surroundings.py) of the
    resources of a kind that a pattern compares one of, once for each kind and for at most FACT_KINDS kinds: a read that fails leaves those resources without a fact, and they are not counted. `series` reads, in
    the same way, the signals (cases/signals.py) of the resources of a kind that a pattern compares a series of a parent's metrics of."""
    ready = chosen(patterns)
    if facts is not None:
        for kind in list(dict.fromkeys(pattern.kind for pattern in ready if any(condition["on"] == "fact" for condition in playbook.valid(pattern) or ())))[:FACT_KINDS]:
            try:
                facts(kind)
            except Exception:  # noqa: BLE001 (a read for the patterns never stops the run)
                pass
    if series is not None:
        for kind in list(dict.fromkeys(pattern.kind for pattern in ready if any(condition["on"] == "metric" and signals.is_series_name(condition["name"]) for condition in playbook.valid(pattern) or ())))[:FACT_KINDS]:
            try:
                series(kind)
            except Exception:  # noqa: BLE001 (the same)
                pass
    found = (apply(toolbox, pattern) for pattern in ready)
    return [applied for applied in found if applied is not None]

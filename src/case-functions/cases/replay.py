"""Replays the patterns over what a run holds (docs/proposals/34-playbook.md): for each pattern that is not stopped, the resources of its kind that the toolbox of the run has listed, and how many of them fit it.

Nothing here reads Azure by itself. The caller reads a kind first, with one query of Resource Graph through the toolbox, when no beat listed it (`load`), and the measurements are the ones that the tools recorded in the run. A resource whose value for
a condition is not known is left out of both counts: it is not a resource that fails, so a pattern with a measurement in it is counted on the resources that the run measured, and says how many that was. The planted
resources of the kind (`planted`: the rule of the app for the waste that Meternaut planted) are counted apart: planted waste has a known answer, which is what a pattern is held to. It writes nothing: it returns the records, changed.
"""
from __future__ import annotations

from typing import Callable, Mapping

from . import playbook, signals
from .models import PatternRecord

_KEYS = {"total": "total", "max": "max", "average": "average", "daysWithData": "days_with_data"}  # a statistic of a condition -> the key that the toolbox records it under


def value_of(condition: Mapping, properties: Mapping, metrics: Mapping) -> object:
    """The value that a condition compares for one resource, as the toolbox holds it: a typed property under its key path, a fact that was read for it under its name (with the prefix
    playbook.FACT_PREFIX, which the toolbox puts on the facts that it keeps among the properties), or one number of a measurement that the tools recorded over exactly the window of the condition. None
    when it is not known."""
    if condition["on"] == "property":
        return properties.get(condition["name"])
    if condition["on"] == "fact":
        return properties.get(playbook.FACT_PREFIX + condition["name"])
    found = metrics.get(condition["name"])
    if isinstance(found, dict) and found.get("source") in signals.RULE_BLOCKED:
        return None  # a signal of the bill, the logs or the alert history is evidence for a reader and never what a rule compares
    return found.get(_KEYS[condition["stat"]]) if isinstance(found, dict) and found.get("days") == condition["days"] else None


def _order(toolbox: object, patterns: list[PatternRecord]) -> list[PatternRecord]:
    """The patterns to replay: those whose kind the run already holds first, then the ones that were replayed longest ago (never first)."""
    held = {pattern.kind: bool(toolbox.held(pattern.kind)) for pattern in patterns}  # type: ignore[attr-defined]
    return sorted(patterns, key=lambda p: (not held[p.kind], p.last_replay_at, p.pattern_id))


def advised(evidence: object) -> bool:
    """Whether a tool showed an Azure Advisor cost item for the resource in this run that is no purchase of a commitment (no term and no reserved type): the recommendation is about the resource itself, to
    remove it or to make it smaller, and Azure made it without any AI of this app. A commitment is about what the subscription buys and says nothing of whether the resource is waste."""
    items = evidence.get("advisor") if isinstance(evidence, Mapping) else None
    return isinstance(items, list) and any(isinstance(item, Mapping) and not item.get("term") and not item.get("reservedType") for item in items)


def run(toolbox: object, patterns: list[PatternRecord], now: str, planted: Callable[[object], bool] | None, load: Callable[[str], None] | None, limit: int, loads: int,
        facts: Callable[[str], object] | None = None, series: Callable[[str], object] | None = None) -> list[PatternRecord]:
    """The patterns of `patterns` (at most `limit`) that were tried, as they are after a replay over the resources that the toolbox holds of their kinds. One that some resource could be counted for has the counts of
    this replay (`playbook.replayed`); one that none could be counted for keeps its counts and has the day of the attempt (`playbook.attempted`), so that it does not go first in every run and keep the others out.
    `planted` says of a resource whether it is planted waste. `load` reads a kind that is not held, once for each kind and for at most `loads` kinds, and only for a pattern that compares a property or a fact: a
    measurement is known only for a resource that a tool showed, and what a read for the replay shows has no handle. `facts` reads the facts of the resources of a kind (cases/surroundings.py) for a pattern that
    compares one, once for each kind and for at most `loads` kinds: a resource that has none is left out of both counts. `series` does the same for a pattern that compares a series of the metrics of a parent
    (cases/signals.py): it reads the signals of the resources of the kind that a tool showed and that have none. A condition on a zero is held to the days that a measured zero needs (`playbook.guarded`). A pattern whose
    stored conditions are not valid is left out."""
    changed: list[PatternRecord] = []
    tried: set[str] = set()
    known: set[str] = set()
    reached: set[str] = set()
    for pattern in _order(toolbox, [p for p in patterns if playbook.valid(p) is not None])[:limit]:
        conditions = playbook.valid(pattern) or ()
        rows = toolbox.held(pattern.kind)  # type: ignore[attr-defined]
        if not rows and load is not None and pattern.kind not in tried and len(tried) < loads and any(condition["on"] in ("property", "fact") for condition in conditions):
            tried.add(pattern.kind)
            try:
                load(pattern.kind)
            except Exception:  # noqa: BLE001 (a read that fails leaves the pattern with the attempt only: a replay never fails a run)
                pass
            rows = toolbox.held(pattern.kind)  # type: ignore[attr-defined]
        if rows and facts is not None and pattern.kind not in known and len(known) < loads and any(condition["on"] == "fact" for condition in conditions):
            known.add(pattern.kind)
            try:
                facts(pattern.kind)
            except Exception:  # noqa: BLE001 (the same: no fact leaves the pattern with the attempt only)
                pass
            rows = toolbox.held(pattern.kind)  # type: ignore[attr-defined]
        if rows and series is not None and pattern.kind not in reached and len(reached) < loads and any(condition["on"] == "metric" and signals.is_series_name(condition["name"]) for condition in conditions):
            reached.add(pattern.kind)
            try:
                series(pattern.kind)
            except Exception:  # noqa: BLE001 (the same: a resource with no series is left out of both counts)
                pass
            rows = toolbox.held(pattern.kind)  # type: ignore[attr-defined]
        guarded = playbook.guarded(conditions)
        seen = fits = planted_seen = planted_fits = advised_fits = 0
        for resource, properties, handle in rows:
            evidence = (toolbox.evidence.get(handle) or {}) if handle else {}  # type: ignore[attr-defined]
            metrics = evidence.get("metrics", {})
            held = playbook.fits(guarded, lambda condition: value_of(condition, properties, metrics if isinstance(metrics, dict) else {}))
            if held is None:
                continue
            seen += 1
            fits += held
            advised_fits += bool(held and advised(evidence))
            if planted is not None and planted(resource):
                planted_seen += 1
                planted_fits += held
        if seen:
            changed.append(playbook.replayed(pattern, seen, fits, now, fixture_seen=planted_seen, fixture_hits=planted_fits, advisor_hits=advised_fits))
        else:
            changed.append(playbook.attempted(pattern, now))
    return changed

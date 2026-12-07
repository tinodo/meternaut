"""Replays the patterns over what a run holds (docs/proposals/34-playbook.md): for each pattern that is not stopped, the resources of its kind that the toolbox of the run has listed, and how many of them fit it.

Nothing here reads Azure by itself. The caller lists a kind first, with the listing tool, when no beat did (`load`), and the measurements are the ones that the tools recorded in the run. A resource whose value for
a condition is not known is left out of both counts: it is not a resource that fails, so a pattern with a measurement in it is counted on the resources that the run measured, and says how many that was. The planted
resources of the kind (the ones that carry the planted tag) are counted apart: planted waste has a known answer, which is what a pattern is held to. It writes nothing: it returns the records, changed.
"""
from __future__ import annotations

from typing import Callable, Mapping

from . import playbook
from .models import PatternRecord

_KEYS = {"total": "total", "max": "max", "average": "average", "daysWithData": "days_with_data"}  # a statistic of a condition -> the key that the toolbox records it under


def _value(condition: Mapping, properties: Mapping, metrics: Mapping) -> object:
    """The value that a condition compares for one resource, as the toolbox holds it: a typed property under its key path, or one number of a measurement that the tools recorded over exactly the window of the
    condition. None when it is not known."""
    if condition["on"] == "property":
        return properties.get(condition["name"])
    found = metrics.get(condition["name"])
    return found.get(_KEYS[condition["stat"]]) if isinstance(found, dict) and found.get("days") == condition["days"] else None


def _order(toolbox: object, patterns: list[PatternRecord]) -> list[PatternRecord]:
    """The patterns to replay: those whose kind the run already holds first, then the ones that were replayed longest ago (never first)."""
    held = {pattern.kind: bool(toolbox.held(pattern.kind)) for pattern in patterns}  # type: ignore[attr-defined]
    return sorted(patterns, key=lambda p: (not held[p.kind], p.last_replay_at, p.pattern_id))


def run(toolbox: object, patterns: list[PatternRecord], now: str, planted_tag: str, load: Callable[[str], None] | None, limit: int, loads: int) -> list[PatternRecord]:
    """The patterns of `patterns` (at most `limit`) as they are after a replay over the resources that the toolbox holds of their kinds: the counts of the latest replay (`playbook.replayed`). `load` lists a
    kind that is not held, for at most `loads` kinds; a pattern whose kind has no resource with every value that its conditions compare is left as it is, and so is one whose stored conditions are not valid."""
    tag = planted_tag.strip().lower()
    changed: list[PatternRecord] = []
    listed = 0
    for pattern in _order(toolbox, [p for p in patterns if playbook.valid(p) is not None])[:limit]:
        conditions = playbook.valid(pattern) or ()
        rows = toolbox.held(pattern.kind)  # type: ignore[attr-defined]
        if not rows and load is not None and listed < loads:
            listed += 1
            try:
                load(pattern.kind)
            except Exception:  # noqa: BLE001 (a listing that fails leaves the pattern as it was: a replay never fails a run)
                continue
            rows = toolbox.held(pattern.kind)  # type: ignore[attr-defined]
        seen = fits = planted_seen = planted_fits = 0
        for resource, properties, handle in rows:
            metrics = (toolbox.evidence.get(handle) or {}).get("metrics", {}) if handle else {}  # type: ignore[attr-defined]
            held = playbook.fits(conditions, lambda condition: _value(condition, properties, metrics if isinstance(metrics, dict) else {}))
            if held is None:
                continue
            seen += 1
            fits += held
            if tag and tag in {str(key).lower() for key in (getattr(resource, "tags", None) or {})}:
                planted_seen += 1
                planted_fits += held
        if seen:
            changed.append(playbook.replayed(pattern, seen, fits, now, fixture_seen=planted_seen, fixture_hits=planted_fits))
    return changed

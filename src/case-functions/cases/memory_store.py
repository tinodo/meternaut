"""A store that keeps everything in memory: what the tests of the pages, the approval loop and the change use, and the contract that the Table store has to meet."""
from __future__ import annotations

import contextlib
import datetime as dt
import secrets
from typing import Callable, Sequence

from .models import (ActionRecord, CapabilityRecord, CaseRecord, CheckRecord, ClaimRecord, DecisionRecord, EscalationRecord, InvestigationRecord, KEPT_INVESTIGATIONS, LessonRecord, MailRecord, NoteRecord,
                     ObservationRecord, PatternRecord, PlanRecord, PolicyRecord, RunRecord, SettingsRecord, SwitchRecord, SWITCH_NAMES, TIME_FORMAT, TwoPeopleRule, can_replace)


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def stamp(moment: dt.datetime) -> str:
    return moment.astimezone(dt.timezone.utc).strftime(TIME_FORMAT)


def parse(text: str) -> dt.datetime:
    return dt.datetime.strptime(text, TIME_FORMAT).replace(tzinfo=dt.timezone.utc)


class MemoryStore:
    def __init__(self, clock: Callable[[], dt.datetime] = utc_now) -> None:
        self.clock = clock
        self.runs: dict[str, RunRecord] = {}
        self.cases: dict[str, CaseRecord] = {}
        self.plans: dict[str, PlanRecord] = {}
        self.decisions: dict[tuple[str, str], DecisionRecord] = {}
        self.actions: dict[str, ActionRecord] = {}
        self.switch_records: dict[str, SwitchRecord] = {}
        self.settings: dict[str, SettingsRecord] = {}
        self.rule = TwoPeopleRule()
        self.notes: dict[tuple[str, str], NoteRecord] = {}
        self.nonces: dict[str, tuple[str, str, dt.datetime, str]] = {}
        self.mails: list[MailRecord] = []
        self.lessons: dict[str, LessonRecord] = {}
        self.claims: dict[str, ClaimRecord] = {}
        self.patterns: dict[str, PatternRecord] = {}
        self.policies: dict[str, PolicyRecord] = {}
        self.observations: dict[str, ObservationRecord] = {}
        self.profiles: list[CapabilityRecord] = []
        self.investigations: dict[str, InvestigationRecord] = {}
        self.escalations: dict[tuple[str, str, int], EscalationRecord] = {}
        self.once: set[str] = set()
        self.cursor = ""
        self.told: dict[str, dict[str, str]] = {}
        self.truncated: dict[str, int] = {}  # a list that the store cut at its cap (store.TableStore): this one never does
        self.check: CheckRecord | None = None

    def runs_recent(self, limit: int = 20) -> list[RunRecord]:
        return sorted(self.runs.values(), key=lambda r: (r.started_at, r.run_id), reverse=True)[:limit]

    def run_put(self, run: RunRecord) -> None:
        self.runs[run.run_id] = run

    def cases_recent(self, limit: int = 100, status: str | None = None) -> list[CaseRecord]:
        items = [c for c in self.cases.values() if status is None or c.status == status]
        return sorted(items, key=lambda c: (c.updated_at, c.case_id), reverse=True)[:limit]

    def case_get(self, case_id: str) -> CaseRecord | None:
        return self.cases.get(case_id)

    def case_put(self, case: CaseRecord) -> None:
        self.cases[case.case_id] = case

    def case_update(self, case_id: str, change: Callable[[CaseRecord], CaseRecord | None]) -> bool:
        case = self.cases.get(case_id)
        changed = None if case is None else change(case)
        if changed is None:
            return False
        self.case_put(changed)
        return True

    def plans_open(self) -> list[PlanRecord]:
        return sorted((p for p in self.plans.values() if p.state in ("open", "approved")), key=lambda p: (p.created_at, p.plan_id), reverse=True)

    def plans_held(self) -> list[PlanRecord]:
        return sorted((p for p in self.plans.values() if p.state == "held"), key=lambda p: (p.created_at, p.plan_id), reverse=True)

    def plans_recent(self, limit: int = 50) -> list[PlanRecord]:
        return sorted((p for p in self.plans.values() if p.state != "held"), key=lambda p: (p.created_at, p.plan_id), reverse=True)[:limit]

    def plans_expired(self) -> list[PlanRecord]:
        return sorted((p for p in self.plans.values() if p.state == "expired"), key=lambda p: (p.created_at, p.plan_id), reverse=True)

    def plan_get(self, plan_id: str) -> PlanRecord | None:
        return self.plans.get(plan_id)

    def plan_put(self, plan: PlanRecord) -> None:
        self.plans[plan.plan_id] = plan

    def decisions_of_plan(self, plan_id: str) -> list[DecisionRecord]:
        return sorted((d for (p, _), d in self.decisions.items() if p == plan_id), key=lambda d: (d.at, d.approver_oid))

    def decisions_by(self, oid: str, limit: int = 100) -> list[DecisionRecord]:
        return sorted((d for d in self.decisions.values() if d.approver_oid == oid), key=lambda d: (d.at, d.plan_id), reverse=True)[:limit]

    def decision_put(self, decision: DecisionRecord) -> bool:
        key = (decision.plan_id, decision.approver_oid)
        existing = self.decisions.get(key)
        if existing is not None and not can_replace(existing.decision, decision.decision):
            return False
        self.decisions[key] = decision
        return True

    def decision_release(self, plan_id: str, oid: str) -> None:
        found = self.decisions.get((plan_id, oid))
        if found is not None and found.decision == "approve":
            del self.decisions[(plan_id, oid)]

    def action_get(self, plan_id: str) -> ActionRecord | None:
        return self.actions.get(plan_id)

    def action_put(self, action: ActionRecord) -> None:
        self.actions[action.plan_id] = action

    def action_claim(self, action: ActionRecord) -> bool:
        existing = self.actions.get(action.plan_id)
        if existing is not None and existing.state != "withdrawn":
            return False
        self.actions[action.plan_id] = action
        return True

    def action_release(self, plan_id: str) -> None:
        action = self.actions.get(plan_id)
        if action is not None and action.state == "queued" and not action.started_at:
            del self.actions[plan_id]

    def actions_recent(self, limit: int = 50) -> list[ActionRecord]:
        return sorted(self.actions.values(), key=lambda a: (a.queued_at, a.plan_id), reverse=True)[:limit]

    def switch_get(self, name: str) -> SwitchRecord:
        if name not in SWITCH_NAMES:
            raise ValueError(f"{name} is not a switch")
        return self.switch_records.get(name, SwitchRecord(name=name))

    def switch_put(self, switch: SwitchRecord) -> None:
        if switch.name not in SWITCH_NAMES:
            raise ValueError(f"{switch.name} is not a switch")
        self.switch_records[switch.name] = switch

    def switches(self) -> list[SwitchRecord]:
        return [self.switch_get(name) for name in SWITCH_NAMES]

    def settings_get(self, oid: str) -> SettingsRecord:
        return self.settings.get(oid, SettingsRecord(oid=oid))

    def settings_put(self, settings: SettingsRecord) -> None:
        self.settings[settings.oid] = settings

    def settings_delete(self, oid: str) -> None:
        self.settings.pop(oid, None)

    def rule_get(self) -> TwoPeopleRule:
        return self.rule

    def rule_put(self, rule: TwoPeopleRule) -> None:
        self.rule = rule

    def notes_of(self, oid: str) -> list[NoteRecord]:
        return sorted((n for (o, _), n in self.notes.items() if o == oid), key=lambda n: (n.created_at, n.note_id), reverse=True)

    def note_put(self, note: NoteRecord) -> None:
        self.notes[(note.oid, note.note_id)] = note

    def note_delete(self, oid: str, note_id: str) -> None:
        self.notes.pop((oid, note_id), None)

    def do_not_touch(self) -> set[str]:
        now = stamp(self.clock())
        return {n.scope_resource_id.lower() for n in self.notes.values()
                if n.kind == "do_not_touch" and n.scope_resource_id and (not n.expires_at or n.expires_at > now)}

    def nonce_new(self, oid: str, purpose: str, ttl_seconds: int = 3600, data: str = "") -> str:
        token = secrets.token_urlsafe(24)
        self.nonces[token] = (oid, purpose, self.clock() + dt.timedelta(seconds=ttl_seconds), data)
        return token

    def nonce_peek(self, token: str, oid: str, purpose: str) -> str | None:
        entry = self.nonces.get(token)
        if entry is None:
            return None
        owner, wanted, expires, data = entry
        return data if owner == oid and wanted == purpose and expires > self.clock() else None

    def nonce_take(self, token: str, oid: str, purpose: str) -> str | None:
        entry = self.nonces.get(token)
        if entry is None:
            return None
        owner, wanted, expires, data = entry
        if owner != oid or wanted != purpose:
            return None
        del self.nonces[token]
        return data if expires > self.clock() else None

    def nonce_use(self, token: str, oid: str, purpose: str) -> bool:
        return self.nonce_take(token, oid, purpose) is not None

    def mail_put(self, mail: MailRecord) -> None:
        self.mails.append(mail)

    def mails_since(self, oid: str, since: str, kinds: Sequence[str] = ()) -> list[MailRecord]:
        return sorted((m for m in self.mails if m.oid == oid and m.sent_at >= since and (not kinds or m.kind in kinds)), key=lambda m: (m.sent_at, m.mail_id))

    def once_put(self, name: str) -> bool:
        if name in self.once:
            return False
        self.once.add(name)
        return True

    def once_has(self, name: str) -> bool:
        return name in self.once

    def escalation_claim(self, record: EscalationRecord) -> bool:
        key = (record.plan_id, record.kind, record.number)
        if key in self.escalations:
            return False
        self.escalations[key] = record
        return True

    def escalation_put(self, record: EscalationRecord) -> None:
        self.escalations[(record.plan_id, record.kind, record.number)] = record

    def escalations_of(self, plan_id: str) -> list[EscalationRecord]:
        return sorted((r for r in self.escalations.values() if r.plan_id == plan_id), key=lambda r: (r.kind, r.number))

    def cursor_get(self) -> str:
        return self.cursor

    def cursor_put(self, key: str) -> None:
        self.cursor = key

    def told_get(self, oid: str) -> dict[str, str]:
        return dict(self.told.get(oid.lower(), {}))

    def told_put(self, oid: str, plan_id: str, at: str) -> None:
        self.told.setdefault(oid.lower(), {})[plan_id] = at

    def told_delete(self, oid: str, plan_id: str) -> None:
        self.told.get(oid.lower(), {}).pop(plan_id, None)

    @contextlib.contextmanager
    def reading(self):
        yield  # reads here cost nothing, so there is nothing to keep



    def lesson_put(self, lesson: LessonRecord) -> None:
        self.lessons[lesson.lesson_id] = lesson

    def lessons_of(self, resource_type: str, limit: int = 500) -> list[LessonRecord]:
        found = [lesson for lesson in self.lessons.values() if lesson.resource_type == resource_type]
        return sorted(found, key=lambda lesson: (lesson.closed_at, lesson.lesson_id), reverse=True)[:limit]

    def lessons_recent(self, limit: int = 300) -> list[LessonRecord]:
        return sorted(self.lessons.values(), key=lambda lesson: (lesson.updated_at, lesson.lesson_id), reverse=True)[:limit]

    def claim_put(self, claim: ClaimRecord) -> None:
        self.claims[claim.claim_id] = claim

    def claims_of(self, resource_type: str) -> list[ClaimRecord]:
        return sorted((c for c in self.claims.values() if c.resource_type == resource_type), key=lambda c: (c.read_at, c.claim_id), reverse=True)

    def claims_recent(self, limit: int = 500) -> list[ClaimRecord]:
        return sorted(self.claims.values(), key=lambda c: (c.read_at, c.claim_id), reverse=True)[:limit]

    def pattern_put(self, pattern: PatternRecord) -> None:
        self.patterns[pattern.pattern_id] = pattern

    def pattern_get(self, pattern_id: str) -> PatternRecord | None:
        return self.patterns.get(pattern_id)

    def patterns_all(self, limit: int = 500) -> list[PatternRecord]:
        return sorted(self.patterns.values(), key=lambda p: (p.updated_at, p.pattern_id), reverse=True)[:limit]

    def pattern_delete(self, pattern_id: str) -> None:
        self.patterns.pop(pattern_id, None)

    def policy_put(self, policy: PolicyRecord) -> None:
        self.policies[policy.policy_id] = policy

    def policies_all(self) -> list[PolicyRecord]:
        return sorted(self.policies.values(), key=lambda p: (p.at, p.policy_id), reverse=True)

    def policy_delete(self, policy_id: str) -> None:
        self.policies.pop(policy_id, None)

    def observation_put(self, record: ObservationRecord) -> None:
        self.observations[record.obs_id] = record

    def observation_get(self, obs_id: str) -> ObservationRecord | None:
        return self.observations.get(obs_id)

    def observations_recent(self, limit: int = 3000, since: str = "") -> list[ObservationRecord]:
        return sorted((o for o in self.observations.values() if o.at >= since), key=lambda o: (o.at, o.obs_id), reverse=True)[:limit]

    def profile_put(self, profile: CapabilityRecord) -> None:
        self.profiles.append(profile)

    def profile_latest(self) -> CapabilityRecord | None:
        return max(self.profiles, key=lambda p: (p.at, p.run_id), default=None)

    def investigation_put(self, record: InvestigationRecord) -> None:
        self.investigations[record.run_id] = record
        for old in self.investigations_recent(len(self.investigations))[KEPT_INVESTIGATIONS:]:
            del self.investigations[old.run_id]

    def investigations_recent(self, limit: int = KEPT_INVESTIGATIONS) -> list[InvestigationRecord]:
        return sorted(self.investigations.values(), key=lambda r: (r.at, r.run_id), reverse=True)[:limit]

    def research_get(self, request: str) -> tuple[dict | None, dict | None]:
        return None, None

    def check_latest(self) -> CheckRecord | None:
        return self.check

    def check_put(self, check: CheckRecord) -> None:
        self.check = check

    def check_claim(self, check: CheckRecord, after: str) -> bool:
        if (self.check.started_at if self.check is not None else "") != after:
            return False
        self.check = check
        return True

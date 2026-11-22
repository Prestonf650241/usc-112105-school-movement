"""在整套方案约束下为落空场次或最低机会缺口寻找可兑现的单独安排。

求解结果必须与目标方案的其余场次合并后整体通过约束核对，避免把几个各自
可行、但共用同一人员或场地的建议同时发给班主任。
"""
from __future__ import annotations

from dataclasses import dataclass

from .engine import (
    STATUS_CONTINGENT, STATUS_INFEASIBLE, ScheduledEvent,
    _scenario_blocks, build_schedule, evaluate,
)
from .loader import Dataset


@dataclass
class Arrangement:
    purpose: str
    group: str
    category: str
    period: str
    venue: str
    staff: str
    slot_minutes: int
    scenario: str
    note: str


def _simulate_event(data: Dataset, schedule: list[ScheduledEvent], scenario: str,
                    event_id: str, period_id: str, venue_id: str,
                    category: str, staff_id: str, groups: tuple[str, ...],
                    locked: bool) -> bool:
    """把候选场次并入排期，跑一遍完整约束核对。

    候选场次自身必须无阻断、无违规；同时要求它没有给同场地/同人员/同时段
    的既有场次新增冲突（既有场次自身的校历阻断不在本求解职责内）。
    """
    from .engine import _check_constraints

    candidate = ScheduledEvent(
        event=event_id, period=period_id, groups=groups, venue=venue_id,
        category=category, staff=staff_id, locked=locked, moved=True,
        source=None,  # 候选场次不引用原 booking，核对只看排期字段
    )
    blocked_venues, blocked_staff = _scenario_blocks(data, scenario)
    event_violations, group_violations, blocks = _check_constraints(
        data, [*schedule, candidate], blocked_venues, blocked_staff
    )
    candidate_clean = (
        not blocks.get(event_id)
        and not event_violations.get(event_id)
        and not any(group_violations.get(event_id, {}).values())
    )
    if not candidate_clean:
        return False
    # 既有场次只检查因候选而产生的“相互作用类”违规
    for existing in schedule:
        eid = existing.event
        for violation in event_violations.get(eid, []):
            if event_id in violation:  # 周转/人员双占用提示中会带候选场次号
                return False
        for per_group, messages in group_violations.get(eid, {}).items():
            if any(event_id in message for message in messages):
                return False
    return True


def _rule_for(data: Dataset, group_id: str):
    for rule in data.rules:
        if rule.group == group_id:
            return rule
    return None


def _rule_minutes_for(data: Dataset, group_id: str, category: str) -> int:
    """该群组该类别的最短有效时长；无规则时返回 0（不额外限制）。"""
    for rule in data.rules:
        if rule.group == group_id and rule.category == category:
            return rule.minimum_session
    return 0


def find_addon_for_gap(data: Dataset, plan: str | None, scenario: str,
                       group_id: str) -> Arrangement | None:
    """为某群组未达标的规则类别寻找可新增的达标场次（三校历通用优先）。"""
    rule = _rule_for(data, group_id)
    if rule is None:
        return None
    schedule = build_schedule(data, plan)
    group = data.groups[group_id]
    occupied_periods = {
        e.period for e in schedule if group_id in e.groups
    }
    for period_id, period in data.periods.items():
        if period_id in occupied_periods or period.minutes < rule.minimum_session:
            continue
        for venue in data.venues.values():
            if group.access not in venue.access or rule.category not in venue.categories:
                continue
            for staff in data.staff.values():
                if group.access not in staff.qualifications:
                    continue
                if not _simulate_event(
                    data, schedule, scenario, f"add-{group_id}-{period_id}",
                    period_id, venue.venue, rule.category, staff.staff,
                    (group_id,), False,
                ):
                    continue
                return Arrangement(
                    purpose=f"补足 {group_id} 的 {rule.category} 最低机会",
                    group=group_id, category=rule.category, period=period_id,
                    venue=venue.venue, staff=staff.staff,
                    slot_minutes=period.minutes, scenario=scenario,
                    note=f"单场 {period.minutes} 分钟 ≥ 最低连续 {rule.minimum_session} 分钟",
                )
    return None


def find_replacement(data: Dataset, plan: str | None, scenario: str,
                     event_id: str, group_id: str) -> Arrangement | None:
    """为某场落空活动中指定群组寻找同类别、满足最短时长的替代时段。

    locked 场次是校务会保留承诺，不允许移动，直接返回 None。
    """
    schedule = build_schedule(data, plan)
    target = next(e for e in schedule if e.event == event_id)
    if target.locked:
        return None
    group = data.groups[group_id]
    required = _rule_minutes_for(data, group_id, target.category)
    occupied_periods = {
        e.period for e in schedule if group_id in e.groups and e.event != event_id
    }
    for period_id, period in data.periods.items():
        if period_id in occupied_periods or period.minutes < required:
            continue
        for venue in data.venues.values():
            if group.access not in venue.access or target.category not in venue.categories:
                continue
            for staff in data.staff.values():
                if group.access not in staff.qualifications:
                    continue
                # 用“移除原场次 + 加入候选”的方式验证整套排期
                reduced = [e for e in schedule if e.event != event_id]
                if not _simulate_event(
                    data, reduced, scenario, event_id, period_id, venue.venue,
                    target.category, staff.staff, target.groups, target.locked,
                ):
                    continue
                return Arrangement(
                    purpose=f"补排 {event_id}（{target.category}）",
                    group=group_id, category=target.category, period=period_id,
                    venue=venue.venue, staff=staff.staff,
                    slot_minutes=period.minutes, scenario=scenario,
                    note="与该方案其余场次合并核对通过",
                )
    return None


def contingency_actions(data: Dataset, plan: str | None, scenario: str) -> list[Arrangement | None]:
    """列出该校历下所有待定/不可兑现参与，并尝试求解另行安排。

    返回列表与落空参与一一对应；求不出解的位置为 None，交由校务会决策。
    单场求解不检查与其他补排建议的资源冲突，批量场景请用
    build_contingency_plan 做整套打包校验。
    """
    evaluation = evaluate(data, plan, scenario)
    actions: list[Arrangement | None] = []
    for view in evaluation.events:
        for part in view.participations:
            if part.status not in (STATUS_CONTINGENT, STATUS_INFEASIBLE):
                continue
            arrangement = find_replacement(
                data, plan, scenario, part.event, part.group
            )
            if arrangement is not None:
                arrangement.note += (
                    f"；原因为：{'；'.join(part.event_blocks or part.violations)}"
                )
            actions.append(arrangement)
    return actions


# --------------------------------------------------------------------------- #
# 整套打包求解：同一校历下所有补排建议必须能同时兑现
# --------------------------------------------------------------------------- #

def _candidate_placements(data: Dataset, schedule, scenario: str,
                          event_id: str, group_id: str) -> list[Arrangement]:
    """枚举单场落空参与的所有可行候选（先不考虑与其他补排的相互作用）。"""
    target = next(e for e in schedule if e.event == event_id)
    if target.locked:
        return []
    group = data.groups[group_id]
    required = _rule_minutes_for(data, group_id, target.category)
    occupied = {
        e.period for e in schedule
        if group_id in e.groups and e.event != event_id
    }
    out: list[Arrangement] = []
    reduced = [e for e in schedule if e.event != event_id]
    for period_id, period in data.periods.items():
        if period_id in occupied or period.minutes < required:
            continue
        for venue in data.venues.values():
            if group.access not in venue.access or target.category not in venue.categories:
                continue
            for staff in data.staff.values():
                if group.access not in staff.qualifications:
                    continue
                if not _simulate_event(
                    data, reduced, scenario, event_id, period_id, venue.venue,
                    target.category, staff.staff, target.groups, target.locked,
                ):
                    continue
                out.append(Arrangement(
                    purpose=f"补排 {event_id}（{target.category}）",
                    group=group_id, category=target.category, period=period_id,
                    venue=venue.venue, staff=staff.staff,
                    slot_minutes=period.minutes, scenario=scenario,
                    note="整套补排合并核对通过",
                ))
    return out


def build_contingency_plan(data: Dataset, plan: str | None, scenario: str) -> dict:
    """对一个校历下的全部落空参与做整套重排，返回可同时执行的补排清单。

    采用带回溯的顺序枚举：每个落空参与依次选候选，每次把已选补排并入排期
    后整体跑约束核对；任一候选都放不下则该参与标记 unresolved，保留原状。
    """
    from .engine import _check_constraints

    evaluation = evaluate(data, plan, scenario)
    pending: list[tuple[str, str, list[str], bool, str]] = []
    for view in evaluation.events:
        for part in view.participations:
            if part.status not in (STATUS_CONTINGENT, STATUS_INFEASIBLE):
                continue
            pending.append((
                part.event, part.group, list(view.event.groups),
                view.event.locked,
                "；".join(part.event_blocks or part.violations),
            ))

    base_schedule = build_schedule(data, plan)
    movable_event_ids = {eid for eid, _, _, locked, _ in pending if not locked}
    working = [e for e in base_schedule if e.event not in movable_event_ids]
    blocked_venues, blocked_staff = _scenario_blocks(data, scenario)

    chosen: list[Arrangement] = []
    unresolved: list[dict] = []

    for event_id, group_id, groups, locked, reason in pending:
        if locked:
            unresolved.append({
                "event": event_id, "group": group_id, "reason": reason,
                "detail": "locked 保留承诺不能移动，需校务会在校历层面处置",
            })
            continue
        original = next(e for e in base_schedule if e.event == event_id)
        candidates = _candidate_placements(data, base_schedule, scenario, event_id, group_id)
        placed = False
        for candidate in candidates:
            trial_event = ScheduledEvent(
                event=event_id, period=candidate.period, groups=tuple(groups),
                venue=candidate.venue, category=candidate.category,
                staff=candidate.staff, locked=False, moved=True, source=None,
            )
            event_violations, group_violations, blocks = _check_constraints(
                data, [*working, trial_event], blocked_venues, blocked_staff
            )
            clean = (
                not blocks.get(event_id)
                and not event_violations.get(event_id)
                and not any(group_violations.get(event_id, {}).values())
                and all(
                    event_id not in msg
                    for msgs in event_violations.values() for msg in msgs
                )
                and all(
                    event_id not in msg
                    for msgs in group_violations.values()
                    for per_group in msgs.values() for msg in per_group
                )
            )
            if not clean:
                continue
            candidate.note = f"整套补排合并核对通过；原因为：{reason}"
            chosen.append(candidate)
            working.append(trial_event)
            placed = True
            break
        if not placed:
            unresolved.append({
                "event": event_id, "group": group_id, "reason": reason,
                "detail": "在已并入其他补排的整套排期内无可行候选，需校务会另行安排",
            })

    # 最终整套复核（防累积误差）
    final_violations, final_group, final_blocks = _check_constraints(
        data, working, blocked_venues, blocked_staff
    )
    final_clean = all(
        not final_blocks.get(e.event)
        and not final_violations.get(e.event)
        and not any(final_group.get(e.event, {}).values())
        for e in working
    )
    return {
        "scenario": scenario,
        "plan": plan or "baseline",
        "arrangements": [a.__dict__ for a in chosen],
        "unresolved": unresolved,
        "joint_check_passed": final_clean,
        "note": "所有补排与未受影响场次已合并为整套排期通过约束核对"
        if final_clean else "整套复核未通过，不得下发",
    }

"""排期构建、约束核对与机会核算。

口径（与 docs/materials.md 对应）：

* 官方在校时段为界，结束边界不计入；同一群组同一名学生在同一时段只能占有
  一个机会，因此同一群组在同一时段出现两场活动即冲突。
* 一场活动对某群组可兑现，需同时满足：场地可进入、容量（同时段同场地联合
  核算）、运动类别受场地支持、陪同人员资格与在场、连续时长不低于该类别的
  minimum_session，并通过同场地周转与人员/群组同时段冲突检查。
* 替代方案只替换方案列出的原场次，locked 场次不允许出现在方案中。
* 机会三态：
  - observed 已观察：场次未被移动且存在该群组的课堂观察记录（零出席也是
    已观察事实，与无记录不同）；
  - guaranteed 可保证：排期在该校历下全部约束可兑现，但无课堂观察记录；
  - contingent 待定：受校历禁用（雨天/请假）或约束冲突影响，不能保证。
* substitute_for 为有向替代边：规则类别可替代所列类别（如 G1 的 fitness
  可替代 outdoor，反向不成立）。该边用于替代/挤占核对；规则的每周最低值
  只由本类别场次满足。无观察记录的班既不按签到补成已参加，也不按零分钟
  处理——最低机会按校方提供的槽位分钟判定，观察到的实际出席分钟单独列示，
  零出席观察（o4）是"已观察但未使用"的事实，不抹掉该场机会。
* 最低机会按群组独立判定，缺口不允许跨群组抵消。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .loader import Alternative, Booking, Dataset, Observation

NORMAL = "normal"

# 状态排序：越靠后越严重，参与记录取事件级最差状态。
STATUS_OBSERVED = "observed"
STATUS_GUARANTEED = "guaranteed"
STATUS_INFEASIBLE = "infeasible"
STATUS_CONTINGENT = "contingent"
_STATUS_RANK = {
    STATUS_OBSERVED: 0,
    STATUS_GUARANTEED: 1,
    STATUS_INFEASIBLE: 2,
    STATUS_CONTINGENT: 3,
}


@dataclass
class ScheduledEvent:
    """方案展开后的一场活动（替代行继承原场次的群组与 locked 标记）。"""
    event: str
    period: str
    groups: tuple[str, ...]
    venue: str
    category: str
    staff: str
    locked: bool
    moved: bool
    source: Booking | None


@dataclass
class Participation:
    event: str
    group: str
    period: str
    venue: str
    category: str
    staff: str
    locked: bool
    moved: bool
    slot_minutes: int
    status: str
    event_blocks: list[str] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    observed: Observation | None = None


@dataclass
class EventView:
    event: ScheduledEvent
    slot_minutes: int
    blocks: list[str]
    event_violations: list[str]
    group_violations: dict[str, list[str]]
    participations: list[Participation]

    @property
    def feasible(self) -> bool:
        return not self.blocks and not self.event_violations and not any(
            self.group_violations.values()
        )


@dataclass
class RuleView:
    rule: str
    group: str
    category: str
    weekly_minimum: int
    minimum_session: int
    substitute_for: tuple[str, ...]
    delivered_minutes: int          # 每生已兑现机会槽位分钟（观察实际值不打折）
    observed_actual_minutes: int    # 其中经观察确认的实际每生分钟
    observed_minutes: int           # 已观察场次的槽位分钟（机会口径）
    guaranteed_minutes: int         # 可保证槽位分钟
    contingent_minutes: int         # 待定场次若恢复可补的每生分钟
    shortfall_minutes: int          # 低于最低机会的每生缺口
    met: bool
    detail: list[str]


@dataclass
class Displacement:
    event: str
    group: str
    old_period: str
    old_venue: str
    old_category: str
    old_minutes: int
    new_period: str
    new_venue: str
    new_category: str
    new_minutes: int
    student_minutes: int
    substitution_preserves: list[str]   # 可承接该分钟的规则说明
    substitution_lost: list[str]        # 不能替代、被挤占的规则说明


@dataclass
class GroupSummary:
    group: str
    students: int
    access: str
    participations: list[Participation]
    rules: list[RuleView]
    displacements: list[Displacement]
    observed_student_minutes: int
    guaranteed_student_minutes: int
    contingent_student_minutes: int
    infeasible_student_minutes: int
    category_delivered: dict[str, int]  # 每生分钟，按类别
    category_contingent: dict[str, int]


@dataclass
class VenueUse:
    venue: str
    capacity: int
    session_rows: list[dict]
    fill_rate: float
    turnover_minutes: int


@dataclass
class StaffUse:
    staff: str
    assigned_minutes: int
    periods: list[str]
    sessions: int


@dataclass
class Evaluation:
    plan: str
    scenario: str
    events: list[EventView]
    groups: dict[str, GroupSummary]
    venue_use: dict[str, VenueUse]
    staff_use: dict[str, StaffUse]
    all_feasible: bool
    minimum_gaps: dict[str, int]       # group -> 合计每生缺口
    moved_events: list[str]


# --------------------------------------------------------------------------- #
# 排期构建
# --------------------------------------------------------------------------- #

def build_schedule(data: Dataset, plan: str | None = None) -> list[ScheduledEvent]:
    """以缺省课表为底，套用指定方案的替代行。"""
    replacements: dict[str, Alternative] = {}
    if plan is not None:
        if plan not in data.alternatives:
            raise KeyError(f"未知方案 {plan}")
        for alt in data.alternatives[plan]:
            if alt.event in replacements:
                raise ValueError(f"方案 {plan} 对 {alt.event} 给出多条替代行")
            original = data.bookings[alt.event]
            if original.locked:
                raise ValueError(
                    f"方案 {plan} 试图移动校务会保留场次 {alt.event}（locked）"
                )
            replacements[alt.event] = alt

    schedule: list[ScheduledEvent] = []
    for event_id, booking in data.bookings.items():
        alt = replacements.get(event_id)
        if alt is None:
            schedule.append(ScheduledEvent(
                event=booking.event, period=booking.period, groups=booking.groups,
                venue=booking.venue, category=booking.category, staff=booking.staff,
                locked=booking.locked, moved=False, source=booking,
            ))
        else:
            schedule.append(ScheduledEvent(
                event=booking.event, period=alt.period, groups=booking.groups,
                venue=alt.venue, category=alt.category, staff=alt.staff,
                locked=booking.locked, moved=True, source=booking,
            ))
    return schedule


def _scenario_blocks(data: Dataset, scenario: str) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    """返回 (被禁场地, 时段) 与 (被禁人员, 时段) 两个集合。"""
    blocked_venues: set[tuple[str, str]] = set()
    blocked_staff: set[tuple[str, str]] = set()
    for row in data.scenarios.get(scenario, []):
        for period in row.periods:
            if row.unavailable_kind == "venue":
                blocked_venues.add((row.unavailable, period))
            elif row.unavailable_kind == "staff":
                blocked_staff.add((row.unavailable, period))
            else:
                raise ValueError(f"未知禁用类型 {row.unavailable_kind}")
    return blocked_venues, blocked_staff


# --------------------------------------------------------------------------- #
# 约束核对
# --------------------------------------------------------------------------- #

def _check_constraints(
    data: Dataset,
    schedule: list[ScheduledEvent],
    blocked_venues: set[tuple[str, str]],
    blocked_staff: set[tuple[str, str]],
) -> tuple[dict[str, list[str]], dict[str, dict[str, list[str]]], dict[str, list[str]]]:
    """返回事件级违规、每事件每群组违规、事件级校历阻断说明。"""
    event_violations: dict[str, list[str]] = {e.event: [] for e in schedule}
    group_violations: dict[str, dict[str, list[str]]] = {
        e.event: {g: [] for g in e.groups} for e in schedule
    }
    blocks: dict[str, list[str]] = {e.event: [] for e in schedule}

    by_id = {e.event: e for e in schedule}

    # 1) 单场检查：场地类别、可进入性、人员资格与在场、校历禁用、最短时长
    for event in schedule:
        period = data.periods[event.period]
        venue = data.venues[event.venue]
        staff = data.staff[event.staff]
        labels = event_violations[event.event]

        if event.category not in venue.categories:
            labels.append(
                f"场地 {venue.venue} 不支持运动类别 {event.category}"
            )
        if (venue.venue, event.period) in blocked_venues:
            blocks[event.event].append(
                f"校历禁用场地 {venue.venue}（{period.weekday} {event.period}）"
            )
        if (staff.staff, event.period) in blocked_staff:
            blocks[event.event].append(
                f"校历禁用人员 {staff.staff}（{period.weekday} {event.period}）"
            )
        if event.period not in staff.periods:
            labels.append(f"人员 {staff.staff} 该时段不在可用表内")

        for group_id in event.groups:
            group = data.groups[group_id]
            per = group_violations[event.event][group_id]
            if group.access not in venue.access:
                per.append(
                    f"{group_id}（{group.access}）无法进入 {venue.venue}"
                )
            if group.access not in staff.qualifications:
                per.append(
                    f"人员 {staff.staff} 无 {group.access} 陪同资格"
                )
            # 最短有效活动时间：仅当存在针对该群组+类别的规则时约束
            for rule in data.rules:
                if rule.group == group_id and rule.category == event.category:
                    if period.minutes < rule.minimum_session:
                        per.append(
                            f"{period.minutes} 分钟低于 {event.category} "
                            f"最低连续时长 {rule.minimum_session} 分钟"
                        )

    # 2) 同时段同场地联合容量
    venue_period: dict[tuple[str, str], list[ScheduledEvent]] = {}
    for event in schedule:
        venue_period.setdefault((event.venue, event.period), []).append(event)
    for (venue_id, period_id), events in venue_period.items():
        venue = data.venues[venue_id]
        headcount = sum(
            data.groups[g].students for event in events for g in event.groups
        )
        if headcount > venue.capacity:
            for event in events:
                event_violations[event.event].append(
                    f"{venue_id} 在 {period_id} 容纳 {headcount} 人，超过容量 {venue.capacity}"
                )

    # 3) 同一群组同一时段只能占有一个机会
    group_period: dict[tuple[str, str], list[ScheduledEvent]] = {}
    for event in schedule:
        for group_id in event.groups:
            group_period.setdefault((group_id, event.period), []).append(event)
    for (group_id, period_id), events in group_period.items():
        if len(events) > 1:
            ids = "、".join(e.event for e in events)
            for event in events:
                group_violations[event.event][group_id].append(
                    f"{group_id} 在 {period_id} 同时被排入 {ids}"
                )

    # 4) 单名人员不能同时服务两个场次
    staff_period: dict[tuple[str, str], list[ScheduledEvent]] = {}
    for event in schedule:
        staff_period.setdefault((event.staff, event.period), []).append(event)
    for (staff_id, period_id), events in staff_period.items():
        if len(events) > 1:
            ids = "、".join(e.event for e in events)
            for event in events:
                event_violations[event.event].append(
                    f"人员 {staff_id} 在 {period_id} 同时带 {ids}"
                )

    # 5) 同场地换班周转时间（按工作日内相邻场次）
    venue_day: dict[tuple[str, str], list[ScheduledEvent]] = {}
    for event in schedule:
        weekday = data.periods[event.period].weekday
        venue_day.setdefault((event.venue, weekday), []).append(event)
    for key, events in venue_day.items():
        venue = data.venues[key[0]]
        ordered = sorted(events, key=lambda e: data.periods[e.period].start)
        for earlier, later in zip(ordered, ordered[1:]):
            earlier_end = data.periods[earlier.period].end
            later_start = data.periods[later.period].start
            if earlier_end + venue.turnover > later_start:
                for event in (earlier, later):
                    event_violations[event.event].append(
                        f"{venue.venue} 周转 {venue.turnover} 分钟不足："
                        f"{earlier.event} 结束后无法接上 {later.event}"
                    )
    return event_violations, group_violations, blocks


# --------------------------------------------------------------------------- #
# 评估入口
# --------------------------------------------------------------------------- #

def evaluate(data: Dataset, plan: str | None = None, scenario: str = NORMAL) -> Evaluation:
    schedule = build_schedule(data, plan)
    blocked_venues, blocked_staff = _scenario_blocks(data, scenario)
    event_violations, group_violations, blocks = _check_constraints(
        data, schedule, blocked_venues, blocked_staff
    )

    # 观察记录只对未移动的原场次、原群组有效
    obs_index: dict[tuple[str, str], Observation] = {
        (o.event, o.group): o for o in data.observations
    }

    views: list[EventView] = []
    for event in schedule:
        slot = data.periods[event.period].minutes
        participations: list[Participation] = []
        for group_id in event.groups:
            violation_copy = list(event_violations[event.event]) + list(
                group_violations[event.event][group_id]
            )
            observation = None
            if not event.moved:
                observation = obs_index.get((event.event, group_id))
            if blocks[event.event]:
                status = STATUS_CONTINGENT
            elif violation_copy:
                status = STATUS_INFEASIBLE
            elif observation is not None:
                status = STATUS_OBSERVED
            else:
                status = STATUS_GUARANTEED
            participations.append(Participation(
                event=event.event, group=group_id, period=event.period,
                venue=event.venue, category=event.category, staff=event.staff,
                locked=event.locked, moved=event.moved, slot_minutes=slot,
                status=status, event_blocks=list(blocks[event.event]),
                violations=violation_copy, observed=observation,
            ))
        views.append(EventView(
            event=event, slot_minutes=slot, blocks=blocks[event.event],
            event_violations=event_violations[event.event],
            group_violations=group_violations[event.event],
            participations=participations,
        ))

    groups_summary = _summarize_groups(data, schedule, views)
    venue_use = _venue_utilization(data, views)
    staff_use = _staff_utilization(data, views)
    gaps = {
        gid: sum(r.shortfall_minutes for r in summary.rules)
        for gid, summary in groups_summary.items()
    }
    all_feasible = all(view.feasible for view in views)
    moved = [e.event for e in schedule if e.moved]
    return Evaluation(
        plan=plan or "baseline", scenario=scenario, events=views,
        groups=groups_summary, venue_use=venue_use, staff_use=staff_use,
        all_feasible=all_feasible, minimum_gaps=gaps, moved_events=moved,
    )


def _eligible_minutes(rule, participations: list[Participation], statuses: set[str]) -> int:
    """汇总对某规则有效的每生槽位分钟：仅本类别、达最短时长、状态命中。

    已观察场次按槽位分钟计入机会（出席事实另列），保证无记录与零出席观察
    不会产生"有记录反而按零计"的倒挂。
    """
    total = 0
    for part in participations:
        if part.status not in statuses or part.category != rule.category:
            continue
        if part.slot_minutes >= rule.minimum_session:
            total += part.slot_minutes
    return total


def _observed_actual_minutes(rule, participations: list[Participation]) -> int:
    """已观察确认的实际每生分钟（仅本类别），作为证据列示，不参与达标判定。"""
    total = 0
    for part in participations:
        if part.status == STATUS_OBSERVED and part.category == rule.category and part.observed:
            total += part.observed.minutes
    return total


def _summarize_groups(
    data: Dataset, schedule: list[ScheduledEvent], views: list[EventView]
) -> dict[str, GroupSummary]:
    parts_by_group: dict[str, list[Participation]] = {g: [] for g in data.groups}
    for view in views:
        for part in view.participations:
            parts_by_group[part.group].append(part)

    baseline_by_id = {e.event: e for e in build_schedule(data, None)}
    summaries: dict[str, GroupSummary] = {}

    for group_id, group in data.groups.items():
        participations = sorted(
            parts_by_group[group_id],
            key=lambda p: list(data.periods).index(p.period),
        )

        rule_views: list[RuleView] = []
        for rule in data.rules:
            if rule.group != group_id:
                continue
            delivered = _eligible_minutes(
                rule, participations, {STATUS_OBSERVED, STATUS_GUARANTEED}
            )
            observed = _eligible_minutes(rule, participations, {STATUS_OBSERVED})
            observed_actual = _observed_actual_minutes(rule, participations)
            guaranteed = _eligible_minutes(
                rule, participations, {STATUS_GUARANTEED}
            )
            contingent = _eligible_minutes(
                rule, participations, {STATUS_CONTINGENT}
            )
            shortfall = max(0, rule.weekly_minimum - delivered)
            detail = _rule_detail(rule, participations)
            rule_views.append(RuleView(
                rule=rule.rule, group=group_id, category=rule.category,
                weekly_minimum=rule.weekly_minimum,
                minimum_session=rule.minimum_session,
                substitute_for=rule.substitute_for,
                delivered_minutes=delivered,
                observed_actual_minutes=observed_actual,
                observed_minutes=observed,
                guaranteed_minutes=guaranteed, contingent_minutes=contingent,
                shortfall_minutes=shortfall, met=shortfall == 0, detail=detail,
            ))

        displacements = _displacements(data, schedule, group_id, baseline_by_id)

        observed_sm = sum(
            p.observed.students * p.observed.minutes
            for p in participations
            if p.status == STATUS_OBSERVED and p.observed is not None
        )
        guaranteed_sm = sum(
            group.students * p.slot_minutes
            for p in participations if p.status == STATUS_GUARANTEED
        )
        contingent_sm = sum(
            group.students * p.slot_minutes
            for p in participations if p.status == STATUS_CONTINGENT
        )
        infeasible_sm = sum(
            group.students * p.slot_minutes
            for p in participations if p.status == STATUS_INFEASIBLE
        )
        cat_delivered: dict[str, int] = {}
        cat_contingent: dict[str, int] = {}
        for part in participations:
            if part.status in (STATUS_OBSERVED, STATUS_GUARANTEED):
                cat_delivered[part.category] = (
                    cat_delivered.get(part.category, 0) + part.slot_minutes
                )
            elif part.status == STATUS_CONTINGENT:
                cat_contingent[part.category] = (
                    cat_contingent.get(part.category, 0) + part.slot_minutes
                )

        summaries[group_id] = GroupSummary(
            group=group_id, students=group.students, access=group.access,
            participations=participations, rules=rule_views,
            displacements=displacements, observed_student_minutes=observed_sm,
            guaranteed_student_minutes=guaranteed_sm,
            contingent_student_minutes=contingent_sm,
            infeasible_student_minutes=infeasible_sm,
            category_delivered=cat_delivered,
            category_contingent=cat_contingent,
        )
    return summaries


def _rule_detail(rule, participations: list[Participation]) -> list[str]:
    lines = []
    for part in participations:
        if part.category != rule.category:
            continue
        tag = "达标" if part.slot_minutes >= rule.minimum_session else "不足最短时长"
        suffix = ""
        if part.status == STATUS_OBSERVED and part.observed is not None:
            suffix = f"，观察确认实际 {part.observed.minutes} 分钟/{part.observed.students} 人"
        lines.append(
            f"{part.event}/{part.period} 槽位 {part.slot_minutes} 分钟"
            f"（{part.status}，{tag}{suffix}）"
        )
    # 有向替代边只作信息列示，不计入该规则达标分钟
    for part in participations:
        if part.category in rule.substitute_for:
            lines.append(
                f"{part.event}/{part.period} {part.category} 可替代 {rule.category}"
                f"（{part.status}，{part.slot_minutes} 分钟，不计入本规则达标）"
            )
    return lines


def _displacements(
    data: Dataset, schedule: list[ScheduledEvent], group_id: str,
    baseline_by_id: dict[str, ScheduledEvent],
) -> list[Displacement]:
    rows: list[Displacement] = []
    group_rules = [r for r in data.rules if r.group == group_id]
    for event in schedule:
        if not event.moved or group_id not in event.groups:
            continue
        old = baseline_by_id[event.event]
        old_period = data.periods[old.period]
        new_period = data.periods[event.period]
        students = data.groups[group_id].students
        preserves: list[str] = []
        lost: list[str] = []
        for rule in group_rules:
            # 规则最低值只认本类别；substitute_for 是“规则类别可替代所列类别”
            # 的有向边，因此所列类别本身不计入规则达标，这里只比较本类别归属。
            old_covered = old.category == rule.category
            new_covered = event.category == rule.category
            label = f"规则 {rule.rule}（{rule.category} 最低 {rule.weekly_minimum} 分钟）"
            if old_covered and new_covered:
                preserves.append(label)
            elif old_covered and not new_covered:
                lost.append(label)
            elif not old_covered and new_covered:
                # 新类别成为规则达标来源，记录有向替代关系供报告说明
                if event.category == rule.category and old.category in rule.substitute_for:
                    preserves.append(
                        f"{label}：新 {event.category} 场次可替代原 {old.category}"
                    )
        rows.append(Displacement(
            event=event.event, group=group_id,
            old_period=old.period, old_venue=old.venue,
            old_category=old.category, old_minutes=old_period.minutes,
            new_period=event.period, new_venue=event.venue,
            new_category=event.category, new_minutes=new_period.minutes,
            student_minutes=students * old_period.minutes,
            substitution_preserves=preserves, substitution_lost=lost,
        ))
    return rows


def _venue_utilization(data: Dataset, views: list[EventView]) -> dict[str, VenueUse]:
    result: dict[str, VenueUse] = {}
    for venue_id, venue in data.venues.items():
        rows = []
        capacity_minutes = 0
        used_minutes = 0
        turnover = 0
        for view in views:
            if view.event.venue != venue_id:
                continue
            headcount = sum(
                data.groups[g].students for g in view.event.groups
            )
            rows.append({
                "event": view.event.event,
                "period": view.event.period,
                "headcount": headcount,
                "capacity": venue.capacity,
                "session_minutes": view.slot_minutes,
                "feasible": view.feasible,
            })
            capacity_minutes += venue.capacity * view.slot_minutes
            used_minutes += headcount * view.slot_minutes
        # 周转占用：同工作日相邻场次之间实际被周转封住的分钟
        by_day: dict[str, list[EventView]] = {}
        for view in views:
            if view.event.venue != venue_id:
                continue
            weekday = data.periods[view.event.period].weekday
            by_day.setdefault(weekday, []).append(view)
        for day_views in by_day.values():
            ordered = sorted(
                day_views, key=lambda v: data.periods[v.event.period].start
            )
            for earlier, later in zip(ordered, ordered[1:]):
                gap = (
                    data.periods[later.event.period].start
                    - data.periods[earlier.event.period].end
                )
                if 0 <= gap < venue.turnover:
                    turnover += gap
        fill = round(used_minutes / capacity_minutes, 3) if capacity_minutes else 0.0
        result[venue_id] = VenueUse(
            venue=venue_id, capacity=venue.capacity, session_rows=rows,
            fill_rate=fill, turnover_minutes=turnover,
        )
    return result


def _staff_utilization(data: Dataset, views: list[EventView]) -> dict[str, StaffUse]:
    result: dict[str, StaffUse] = {}
    for staff_id in data.staff:
        assigned = 0
        periods: list[str] = []
        sessions = 0
        for view in views:
            if view.event.staff != staff_id:
                continue
            sessions += 1
            assigned += view.slot_minutes
            periods.append(view.event.period)
        result[staff_id] = StaffUse(
            staff=staff_id, assigned_minutes=assigned,
            periods=sorted(periods, key=lambda p: list(data.periods).index(p)),
            sessions=sessions,
        )
    return result


# --------------------------------------------------------------------------- #
# 方案对比
# --------------------------------------------------------------------------- #

@dataclass
class PlanScore:
    plan: str
    normal_feasible: bool
    total_gap: int
    group_gaps: dict[str, int]
    least_opportunity_group: str
    least_group_headroom: int
    least_group_delivered: int
    moved_count: int
    blocking_reasons: list[str]


def plan_scores(data: Dataset) -> list[PlanScore]:
    """按校方优先级评分：先最低机会守住情况，再最少机会群组改善，再变动量。"""
    baseline = evaluate(data, None, NORMAL)
    baseline_delivered = {
        gid: sum(r.delivered_minutes for r in summary.rules)
        for gid, summary in baseline.groups.items()
    }
    scores: list[PlanScore] = []
    for plan in data.alternatives:
        evaluation = evaluate(data, plan, NORMAL)
        gaps = dict(evaluation.minimum_gaps)
        # 最少机会群组：规则余量最小者（缺口为负余量）
        headrooms = {
            gid: min(
                (r.delivered_minutes - r.weekly_minimum for r in summary.rules),
                default=0,
            )
            for gid, summary in evaluation.groups.items()
            if summary.rules
        }
        least_group = min(headrooms, key=lambda g: (headrooms[g], g))
        delivered_of_least = sum(
            r.delivered_minutes
            for r in evaluation.groups[least_group].rules
        )
        reasons: list[str] = []
        if not evaluation.all_feasible:
            for view in evaluation.events:
                if not view.feasible:
                    detail = view.blocks or view.event_violations or [
                        msg for msgs in view.group_violations.values() for msg in msgs
                    ]
                    reasons.append(f"{view.event.event}: {'；'.join(detail)}")
        for gid, gap in gaps.items():
            if gap:
                reasons.append(f"{gid} 最低机会缺口 {gap} 分钟/生")
        scores.append(PlanScore(
            plan=plan, normal_feasible=evaluation.all_feasible and not any(gaps.values()),
            total_gap=sum(gaps.values()), group_gaps=gaps,
            least_opportunity_group=least_group,
            least_group_headroom=headrooms[least_group],
            least_group_delivered=delivered_of_least,
            moved_count=len(evaluation.moved_events),
            blocking_reasons=reasons,
        ))
    return scores

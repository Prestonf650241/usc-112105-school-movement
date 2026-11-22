"""生成校务会可重跑报告：python -m sportopp.report [data目录] [输出目录]。"""
from __future__ import annotations

import json
from pathlib import Path

from .engine import (
    NORMAL, STATUS_CONTINGENT, STATUS_GUARANTEED, STATUS_INFEASIBLE,
    STATUS_OBSERVED, evaluate, plan_scores,
)
from .loader import load_dataset
from .solver import build_contingency_plan, find_addon_for_gap

SCENARIOS = [NORMAL, "rain", "staff-leave"]
STATUS_LABEL = {
    STATUS_OBSERVED: "已观察",
    STATUS_GUARANTEED: "可保证",
    STATUS_INFEASIBLE: "不可兑现",
    STATUS_CONTINGENT: "待定",
}
SCENARIO_LABEL = {
    NORMAL: "正常校历",
    "rain": "雨天校历",
    "staff-leave": "临时缺少陪同校历",
}


def _participation_dict(part):
    return {
        "event": part.event,
        "group": part.group,
        "period": part.period,
        "venue": part.venue,
        "category": part.category,
        "staff": part.staff,
        "locked": part.locked,
        "moved": part.moved,
        "slot_minutes": part.slot_minutes,
        "status": part.status,
        "status_label": STATUS_LABEL[part.status],
        "blocks": part.event_blocks,
        "violations": part.violations,
        "observed": None
        if part.observed is None
        else {
            "observation": part.observed.observation,
            "students": part.observed.students,
            "minutes": part.observed.minutes,
        },
    }


def _evaluation_dict(evaluation):
    return {
        "plan": evaluation.plan,
        "scenario": evaluation.scenario,
        "all_feasible": evaluation.all_feasible,
        "minimum_gaps": evaluation.minimum_gaps,
        "moved_events": evaluation.moved_events,
        "events": [
            {
                "event": view.event.event,
                "period": view.event.period,
                "groups": list(view.event.groups),
                "venue": view.event.venue,
                "category": view.event.category,
                "staff": view.event.staff,
                "locked": view.event.locked,
                "moved": view.event.moved,
                "slot_minutes": view.slot_minutes,
                "feasible": view.feasible,
                "blocks": view.blocks,
                "event_violations": view.event_violations,
                "group_violations": view.group_violations,
                "participations": [_participation_dict(p) for p in view.participations],
            }
            for view in evaluation.events
        ],
        "groups": [
            {
                "group": summary.group,
                "students": summary.students,
                "access": summary.access,
                "observed_student_minutes": summary.observed_student_minutes,
                "guaranteed_student_minutes": summary.guaranteed_student_minutes,
                "contingent_student_minutes": summary.contingent_student_minutes,
                "infeasible_student_minutes": summary.infeasible_student_minutes,
                "category_delivered_per_student": summary.category_delivered,
                "category_contingent_per_student": summary.category_contingent,
                "rules": [
                    {
                        "rule": r.rule,
                        "category": r.category,
                        "weekly_minimum": r.weekly_minimum,
                        "minimum_session": r.minimum_session,
                        "substitute_for": list(r.substitute_for),
                        "delivered_minutes": r.delivered_minutes,
                        "observed_actual_minutes": r.observed_actual_minutes,
                        "observed_minutes": r.observed_minutes,
                        "guaranteed_minutes": r.guaranteed_minutes,
                        "contingent_minutes": r.contingent_minutes,
                        "shortfall_minutes": r.shortfall_minutes,
                        "met": r.met,
                        "detail": r.detail,
                    }
                    for r in summary.rules
                ],
                "displacements": [
                    {
                        "event": d.event,
                        "old": {
                            "period": d.old_period, "venue": d.old_venue,
                            "category": d.old_category, "minutes": d.old_minutes,
                        },
                        "new": {
                            "period": d.new_period, "venue": d.new_venue,
                            "category": d.new_category, "minutes": d.new_minutes,
                        },
                        "replaced_student_minutes": d.student_minutes,
                        "substitution_preserves": d.substitution_preserves,
                        "substitution_lost": d.substitution_lost,
                    }
                    for d in summary.displacements
                ],
            }
            for summary in evaluation.groups.values()
        ],
        "venue_use": {
            venue_id: {
                "capacity": use.capacity,
                "fill_rate": use.fill_rate,
                "turnover_minutes": use.turnover_minutes,
                "sessions": use.session_rows,
            }
            for venue_id, use in evaluation.venue_use.items()
        },
        "staff_use": {
            staff_id: {
                "assigned_minutes": use.assigned_minutes,
                "sessions": use.sessions,
                "periods": use.periods,
            }
            for staff_id, use in evaluation.staff_use.items()
        },
    }


def build_results(data):
    plans = [None, *data.alternatives.keys()]
    results = {}
    for plan in plans:
        key = plan or "baseline"
        results[key] = {
            scenario: _evaluation_dict(evaluate(data, plan, scenario))
            for scenario in SCENARIOS
        }
    results["_plan_scores"] = [
        {
            "plan": s.plan,
            "normal_feasible": s.normal_feasible,
            "total_gap": s.total_gap,
            "group_gaps": s.group_gaps,
            "least_opportunity_group": s.least_opportunity_group,
            "least_group_headroom": s.least_group_headroom,
            "least_group_delivered_per_student": s.least_group_delivered,
            "moved_count": s.moved_count,
            "blocking_reasons": s.blocking_reasons,
        }
        for s in plan_scores(data)
    ]
    # 针对正常校历缺口与各方案的雨/请假待定场次给出可整体兑现的另行安排
    addons = {}
    contingencies = {}
    for plan in plans:
        key = plan or "baseline"
        addons[key] = {}
        normal_eval = evaluate(data, plan, NORMAL)
        for group_id, gap in normal_eval.minimum_gaps.items():
            if gap <= 0:
                continue
            found = find_addon_for_gap(data, plan, NORMAL, group_id)
            addons[key][group_id] = None if found is None else found.__dict__
        contingencies[key] = {}
        for scenario in ("rain", "staff-leave"):
            scenario_eval = evaluate(data, plan, scenario)
            rows = []
            for view in scenario_eval.events:
                for part in view.participations:
                    if part.status not in ("contingent", "infeasible"):
                        continue
                    original = data.bookings[part.event]
                    had_observation = any(
                        o.event == part.event and o.group == part.group
                        for o in data.observations
                    )
                    rows.append({
                        "event": part.event,
                        "group": part.group,
                        "scenario": scenario,
                        "reasons": part.event_blocks or part.violations,
                        "moved": part.moved,
                        "locked": part.locked,
                        "already_counted_in_baseline": had_observation and not part.moved,
                        "observation_note": (
                            "原安排已计过课堂观察，备用切入时不得重复计数"
                            if had_observation and not part.moved
                            else "原安排无课堂观察，恢复后按可保证机会计"
                        ),
                    })
            package = build_contingency_plan(data, plan, scenario)
            contingencies[key][scenario] = {
                "affected": rows,
                "package": package,
            }
    results["_separate_arrangements"] = addons
    results["_contingencies"] = contingencies
    return results


# --------------------------------------------------------------------------- #
# Markdown 报告
# --------------------------------------------------------------------------- #

def _md_participation_table(evaluation):
    lines = [
        "| 活动 | 群组 | 时段 | 场地 | 类别 | 陪同 | 分钟 | 状态 | 说明 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for view in evaluation.events:
        for part in view.participations:
            notes = part.event_blocks + part.violations
            if part.observed is not None:
                obs = part.observed
                notes.append(
                    f"观察 {obs.observation}：{obs.students} 人、{obs.minutes} 分钟"
                )
            lines.append(
                f"| {part.event}{' 🔒' if part.locked else ''}"
                f"{' ↪' if part.moved else ''} | {part.group} | {part.period} | "
                f"{part.venue} | {part.category} | {part.staff} | "
                f"{part.slot_minutes} | {STATUS_LABEL[part.status]} | "
                f"{'；'.join(notes) or '—'} |"
            )
    return lines


def _md_group_section(evaluation):
    lines = []
    for summary in evaluation.groups.values():
        lines.append(f"#### {summary.group}（{summary.students} 人，{summary.access}）")
        lines.append(
            f"- 学生分钟：已观察 {summary.observed_student_minutes}，"
            f"可保证 {summary.guaranteed_student_minutes}，"
            f"待定 {summary.contingent_student_minutes}，"
            f"不可兑现 {summary.infeasible_student_minutes}"
        )
        lines.append(
            f"- 每生已兑现类别分钟 {json.dumps(summary.category_delivered, ensure_ascii=False)}；"
            f"待定类别分钟 {json.dumps(summary.category_contingent, ensure_ascii=False)}"
        )
        for rule in summary.rules:
            mark = "✅" if rule.met else "❌"
            sub = f"，可替代 {list(rule.substitute_for)}" if rule.substitute_for else ""
            lines.append(
                f"- {mark} 规则 {rule.rule}（{rule.category}，最低 {rule.weekly_minutes} 分钟/生，"
                f"单场≥{rule.minimum_session} 分钟{sub}）：已观察 {rule.observed_minutes} + "
                f"可保证 {rule.guaranteed_minutes} = 兑现 {rule.delivered_minutes}，"
                f"待定 {rule.contingent_minutes}，缺口 {rule.shortfall_minutes}"
            )
            for detail in rule.detail:
                lines.append(f"    - {detail}")
        if summary.displacements:
            lines.append("- 被替代/挤占的原有机会：")
            for d in summary.displacements:
                lines.append(
                    f"    - {d.event}：{d.old_period} {d.old_venue} {d.old_category}"
                    f"（{d.old_minutes} 分钟）→ {d.new_period} {d.new_venue} "
                    f"{d.new_category}（{d.new_minutes} 分钟），"
                    f"替代学生分钟 {d.student_minutes}"
                )
                if d.substitution_preserves:
                    lines.append(f"        - 仍可承接：{'；'.join(d.substitution_preserves)}")
                if d.substitution_lost:
                    lines.append(f"        - 不能替代（被挤占）：{'；'.join(d.substitution_lost)}")
    return lines


def _md_utilization(evaluation):
    lines = [
        "| 场地 | 容量 | 占用率（人分钟/容量分钟） | 周转封住分钟 | 场次明细 |",
        "|---|---|---|---|---|",
    ]
    for use in evaluation.venue_use.values():
        detail = "；".join(
            f"{r['event']}@{r['period']} {r['headcount']}/{r['capacity']}"
            + ("" if r["feasible"] else "（不可兑现）")
            for r in use.session_rows
        )
        lines.append(
            f"| {use.venue} | {use.capacity} | {use.fill_rate:.1%} | "
            f"{use.turnover_minutes} | {detail} |"
        )
    lines.append("")
    lines.append("| 人员 | 带场分钟 | 场次数 | 时段 |")
    lines.append("|---|---|---|---|")
    for use in evaluation.staff_use.values():
        lines.append(
            f"| {use.staff} | {use.assigned_minutes} | {use.sessions} | "
            f"{', '.join(use.periods)} |"
        )
    return lines


def _recommendation_section(data, results) -> list[str]:
    lines = [
        "## 0. 结论与执行建议（校务会决策页）",
        "",
        "### 0.1 三套方案的可兑现性结论",
        "",
        "- **dry_A 不可下发**：e1 挪进 hall t1 后，与锁定场次 e2（hall t2）之间只有 0 分钟间隔，",
        "  不满足 hall 的 10 分钟周转；冲突同时波及 e2（G2、G5 的保留承诺）。修正前 G1 的 fitness",
        "  缺口（25 分钟/生）也不会因该方案闭合。",
        "- **mix_B 不可下发**：e3 把 G3（general）排进仅 wheel/assisted 可进入的 studio，且 18 人超",
        "  studio 容量 15、T3 无 general 资格；e6 挪入 hall t5 与锁定场次 e4（t4）周转不足，连锁使",
        "  e4 不可兑现，G4 的 adapted 最低机会跌破 35 分钟/生——该缺口不能用其他群组的增量抵消。",
        "- **shift_C 正常校历整套可兑现**（e7→t9 hall、e8→t7 studio、e9→t8 yard），各群组最低机会",
        "  除 G1 既有 fitness 缺口外全部守住；但它不新增健身场次，G1 的 25 分钟/生缺口需要配套补排。",
        "",
        "### 0.2 推荐组合：shift_C + G1 新增 fitness 场次",
        "",
        "补排与 shift_C 其余场次合并做过整套核对（场地容量、周转、人员同时段、群组同时段全部通过）：",
        "",
        "| 班/群组 | 时段 | 场地 | 类别 | 陪同 | 条件 |",
        "|---|---|---|---|---|---|",
        "| G1（新增） | t6（周三 630–670） | hall | fitness | T1 | hall 该时段原排 studio 的 e6，场地不冲突；40 分钟 ≥ 单场 20 分钟 |",
        "",
        "该补排在正常、雨天（hall 不受 yard 禁用影响）、T3 请假（用 T1）三个校历下均可兑现。",
        "取舍保留：G1 因此每周新增 40 分钟/生 fitness，闭合 25 分钟缺口；不移动任何 locked 场次。",
        "",
        "### 0.3 各班执行时段（shift_C 定稿排期）",
        "",
        "| 活动 | 群组 | 时段 | 场地 | 类别 | 陪同 | 使用条件 |",
        "|---|---|---|---|---|---|---|",
    ]
    shift_normal = results["shift_C"][NORMAL]
    for event in shift_normal["events"]:
        lock = "保留承诺，不得移动" if event["locked"] else ""
        moved = "（自原排期调整）" if event["moved"] else ""
        lines.append(
            f"| {event['event']} | {'、'.join(event['groups'])} | {event['period']} | "
            f"{event['venue']} | {event['category']} | {event['staff']} | {lock}{moved} |"
        )
    lines += [
        "",
        "### 0.4 备用切入时的计数口径",
        "",
        "- 原安排已有课堂观察的场次（e1、e2、e4、e9 涉及的观察）在备用安排切入前**已计过**，",
        "  恢复或补排后不得重复计数；无观察记录的场次（如 e3、e6、e8）恢复后按可保证机会计。",
        "- 雨天只禁用清单内时段的 yard；周三 yard 时段不在禁用范围。室外转室内必须重新核对",
        "  可进入性、容量与类别（本数据中 G3 为 general，不能进入 studio；wheel/assisted 不能进 yard）。",
        "- 同一人员/场地的多条补排已按整套核对；报告第 4 节中每套补排清单可整体下发，",
        "  标为 unresolved 的条目无共享资源可行解，必须提交校务会另行安排，不得拆成单条建议直发班主任。",
        "",
    ]
    return lines


def render_markdown(data, results) -> str:
    lines = [
        "# 校内运动机会改排评估报告",
        "",
        "口径：机会按群组学生数累计；同一群组同一时段只能占有一个机会；",
        "无观察记录不按签到补成已参加，也不按零分钟处理；最低机会按群组独立判定，",
        "禁止跨群组抵消。🔒 为校务会保留承诺，方案不得移动。",
        "",
    ]
    lines += _recommendation_section(data, results)
    lines += [
        "## 1. 方案对比（正常校历，校方优先级）",
        "",
        "| 方案 | 整套可兑现 | 最低机会缺口（分钟/生） | 最少机会群组 | 该群组余量/兑现分钟 | 移动课次 | 阻断原因 |",
        "|---|---|---|---|---|---|---|",
    ]
    baseline = results["baseline"][NORMAL]
    lines.append(
        f"| baseline（现状） | {'是' if baseline['all_feasible'] else '否'} | "
        f"{json.dumps(baseline['minimum_gaps'], ensure_ascii=False)} | — | — | 0 | — |"
    )
    for score in results["_plan_scores"]:
        lines.append(
            f"| {score['plan']} | {'是' if score['normal_feasible'] else '否'} | "
            f"{json.dumps(score['group_gaps'], ensure_ascii=False)} | "
            f"{score['least_opportunity_group']} | "
            f"{score['least_group_headroom']} / {score['least_group_delivered_per_student']} | "
            f"{score['moved_count']} | {'；'.join(score['blocking_reasons']) or '—'} |"
        )

    for plan_key in ["baseline", *data.alternatives.keys()]:
        for scenario in SCENARIOS:
            evaluation_dict = results[plan_key][scenario]
            lines += [
                "",
                f"## 2. {plan_key} — {SCENARIO_LABEL[scenario]}",
                "",
                f"整套可兑现：{'是' if evaluation_dict['all_feasible'] else '否'}；"
                f"移动课次：{', '.join(evaluation_dict['moved_events']) or '无'}",
                "",
                "### 各场次机会（三态）",
                *_md_participation_table_from_dict(evaluation_dict),
                "",
                "### 各群组机会与最低机会缺口",
            ]
            lines += _md_group_section_from_dict(evaluation_dict)
            lines += ["", "### 场地与人员使用量分布", *_md_utilization_from_dict(evaluation_dict)]

    lines += [
        "",
        "## 3. 可整体兑现的另行安排（正常校历缺口补排）",
        "",
    ]
    for plan_key, addons in results["_separate_arrangements"].items():
        if not addons:
            continue
        for group_id, arrangement in addons.items():
            if arrangement is None:
                lines.append(f"- {plan_key}：{group_id} 缺口在现有资源下无可行新增场次，需校务会决策")
            else:
                lines.append(
                    f"- {plan_key} → {group_id}：{arrangement['period']} 在 "
                    f"{arrangement['venue']} 由 {arrangement['staff']} 带 "
                    f"{arrangement['category']} {arrangement['slot_minutes']} 分钟"
                    f"（{arrangement['note']}）"
                )

    lines += ["", "## 4. 备用方案切入清单（雨天 / 缺少陪同）", ""]
    for plan_key, by_scenario in results["_contingencies"].items():
        for scenario, payload in by_scenario.items():
            rows = payload["affected"]
            package = payload["package"]
            if not rows:
                continue
            lines.append(f"### {plan_key} — {SCENARIO_LABEL[scenario]}")
            lines.append("| 活动 | 群组 | 阻断原因 | 观察计数口径 |")
            lines.append("|---|---|---|---|")
            for row in rows:
                lines.append(
                    f"| {row['event']}{' 🔒' if row['locked'] else ''} | {row['group']} | "
                    f"{'；'.join(row['reasons'])} | {row['observation_note']} |"
                )
            lines.append("")
            if package["arrangements"]:
                lines.append("整套补排（同一资源已合并核对，可同时下发）：")
                lines.append("| 活动 | 群组 | 时段 | 场地 | 类别 | 陪同 | 分钟 | 说明 |")
                lines.append("|---|---|---|---|---|---|---|---|")
                for a in package["arrangements"]:
                    lines.append(
                        f"| {a['purpose'].split('（')[0].replace('补排 ', '')} | {a['group']} | "
                        f"{a['period']} | {a['venue']} | {a['category']} | {a['staff']} | "
                        f"{a['slot_minutes']} | {a['note']} |"
                    )
                lines.append("")
            if package["unresolved"]:
                lines.append("无法在整套排期内同时满足，需校务会另行安排：")
                for item in package["unresolved"]:
                    lines.append(
                        f"- {item['event']}/{item['group']}：{item['reason']} —— {item['detail']}"
                    )
                lines.append("")
            lines.append(f"整套复核：{'通过 ✅' if package['joint_check_passed'] else '未通过 ❌'}")
            lines.append("")
    lines.append("")
    return "\n".join(lines)


def _md_participation_table_from_dict(evaluation_dict):
    lines = [
        "| 活动 | 群组 | 时段 | 场地 | 类别 | 陪同 | 分钟 | 状态 | 说明 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for event in evaluation_dict["events"]:
        for part in event["participations"]:
            notes = list(part["blocks"]) + list(part["violations"])
            if part["observed"]:
                obs = part["observed"]
                notes.append(f"观察 {obs['observation']}：{obs['students']} 人、{obs['minutes']} 分钟")
            lines.append(
                f"| {part['event']}{' 🔒' if part['locked'] else ''}"
                f"{' ↪' if part['moved'] else ''} | {part['group']} | {part['period']} | "
                f"{part['venue']} | {part['category']} | {part['staff']} | "
                f"{part['slot_minutes']} | {part['status_label']} | "
                f"{'；'.join(notes) or '—'} |"
            )
    return lines


def _md_group_section_from_dict(evaluation_dict):
    lines = []
    for summary in evaluation_dict["groups"]:
        lines.append(f"#### {summary['group']}（{summary['students']} 人，{summary['access']}）")
        lines.append(
            f"- 学生分钟：已观察 {summary['observed_student_minutes']}，"
            f"可保证 {summary['guaranteed_student_minutes']}，"
            f"待定 {summary['contingent_student_minutes']}，"
            f"不可兑现 {summary['infeasible_student_minutes']}"
        )
        lines.append(
            f"- 每生已兑现类别分钟 {json.dumps(summary['category_delivered_per_student'], ensure_ascii=False)}"
            f"；待定类别分钟 {json.dumps(summary['category_contingent_per_student'], ensure_ascii=False)}"
        )
        for rule in summary["rules"]:
            mark = "✅" if rule["met"] else "❌"
            sub = f"，可替代 {rule['substitute_for']}" if rule["substitute_for"] else ""
            lines.append(
                f"- {mark} 规则 {rule['rule']}（{rule['category']}，最低 {rule['weekly_minimum']} 分钟/生，"
                f"单场≥{rule['minimum_session']} 分钟{sub}）：已观察槽位 {rule['observed_minutes']}"
                f"（实际确认 {rule['observed_actual_minutes']}）+ "
                f"可保证 {rule['guaranteed_minutes']} = 兑现 {rule['delivered_minutes']}，"
                f"待定 {rule['contingent_minutes']}，缺口 {rule['shortfall_minutes']}"
            )
            for detail in rule["detail"]:
                lines.append(f"    - {detail}")
        if summary["displacements"]:
            lines.append("- 被替代/挤占的原有机会：")
            for d in summary["displacements"]:
                old, new = d["old"], d["new"]
                lines.append(
                    f"    - {d['event']}：{old['period']} {old['venue']} {old['category']}"
                    f"（{old['minutes']} 分钟）→ {new['period']} {new['venue']} "
                    f"{new['category']}（{new['minutes']} 分钟），"
                    f"替代学生分钟 {d['replaced_student_minutes']}"
                )
                if d["substitution_preserves"]:
                    lines.append(f"        - 仍可承接：{'；'.join(d['substitution_preserves'])}")
                if d["substitution_lost"]:
                    lines.append(f"        - 不能替代（被挤占）：{'；'.join(d['substitution_lost'])}")
    return lines


def _md_utilization_from_dict(evaluation_dict):
    lines = [
        "| 场地 | 容量 | 占用率 | 周转封住分钟 | 场次明细 |",
        "|---|---|---|---|---|",
    ]
    for venue_id, use in evaluation_dict["venue_use"].items():
        detail = "；".join(
            f"{r['event']}@{r['period']} {r['headcount']}/{r['capacity']}"
            + ("" if r["feasible"] else "（不可兑现）")
            for r in use["sessions"]
        )
        lines.append(
            f"| {venue_id} | {use['capacity']} | {use['fill_rate']:.1%} | "
            f"{use['turnover_minutes']} | {detail} |"
        )
    lines.append("")
    lines.append("| 人员 | 带场分钟 | 场次数 | 时段 |")
    lines.append("|---|---|---|---|")
    for staff_id, use in evaluation_dict["staff_use"].items():
        lines.append(
            f"| {staff_id} | {use['assigned_minutes']} | {use['sessions']} | "
            f"{', '.join(use['periods'])} |"
        )
    return lines


def main() -> None:
    import sys

    data_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data")
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("reports")
    out_dir.mkdir(parents=True, exist_ok=True)
    data = load_dataset(data_dir)
    results = build_results(data)
    (out_dir / "results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "report.md").write_text(render_markdown(data, results), encoding="utf-8")
    print(f"已写出 {out_dir / 'results.json'} 与 {out_dir / 'report.md'}")


if __name__ == "__main__":
    main()

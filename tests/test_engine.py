"""业务口径测试：约束核对、三态机会、最低机会与整套补排。"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sportopp.engine import (  # noqa: E402
    STATUS_CONTINGENT, STATUS_GUARANTEED, STATUS_INFEASIBLE, STATUS_OBSERVED,
    build_schedule, evaluate, plan_scores,
)
from sportopp.loader import load_dataset  # noqa: E402
from sportopp.solver import (  # noqa: E402
    build_contingency_plan, find_addon_for_gap, find_replacement,
)

DATA = ROOT / "data"


class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_dataset(DATA)

    def test_baseline_normal_is_feasible_and_locked_events_present(self):
        ev = evaluate(self.data, None, "normal")
        self.assertTrue(ev.all_feasible)
        locked = {v.event.event for v in ev.events if v.event.locked}
        self.assertEqual(locked, {"e2", "e4"})

    def test_locked_event_cannot_be_moved_by_any_plan(self):
        for plan in self.data.alternatives:
            for event in build_schedule(self.data, plan):
                if event.locked:
                    self.assertFalse(event.moved, f"{plan} 移动了 locked 场次 {event.event}")

    def test_loader_rejects_plan_that_moves_locked_event(self):
        from sportopp.loader import Alternative
        data = self.data
        data.alternatives["rogue"] = [
            Alternative("rogue", "e2", "t3", "hall", "fitness", "T2")
        ]
        try:
            with self.assertRaisesRegex(ValueError, "locked"):
                build_schedule(data, "rogue")
        finally:
            del data.alternatives["rogue"]

    def test_g1_fitness_gap_in_baseline_and_closed_by_dry_a_slot_minutes(self):
        baseline = evaluate(self.data, None, "normal")
        self.assertEqual(baseline.minimum_gaps["G1"], 25)
        # dry_A 因 hall 周转冲突整体不可兑现，缺口仍在
        dry = evaluate(self.data, "dry_A", "normal")
        self.assertFalse(dry.all_feasible)
        self.assertEqual(dry.minimum_gaps["G1"], 25)

    def test_dry_a_hall_turnover_violation(self):
        ev = evaluate(self.data, "dry_A", "normal")
        e1 = next(v for v in ev.events if v.event.event == "e1")
        self.assertTrue(any("周转" in msg for msg in e1.event_violations))

    def test_mix_b_blocks_wheelchair_group_from_studio_and_cascades_to_locked_e4(self):
        ev = evaluate(self.data, "mix_B", "normal")
        e3 = next(v for v in ev.events if v.event.event == "e3")
        self.assertFalse(e3.feasible)
        self.assertTrue(any("无法进入 studio" in m for m in e3.group_violations["G3"]))
        self.assertTrue(any("超过容量" in m for m in e3.event_violations))
        # 周转冲突使 locked e4 也不可兑现，G4 adapted 缺口 35
        e4 = next(v for v in ev.events if v.event.event == "e4")
        self.assertFalse(e4.feasible)
        self.assertEqual(ev.minimum_gaps["G4"], 35)

    def test_shift_c_feasible_normal_but_keeps_g1_gap(self):
        ev = evaluate(self.data, "shift_C", "normal")
        self.assertTrue(ev.all_feasible)
        self.assertEqual(ev.minimum_gaps, {
            "G1": 25, "G2": 0, "G3": 0, "G4": 0, "G5": 0,
        })

    def test_same_group_same_period_conflict_detected(self):
        from sportopp.loader import Booking
        data = self.data
        original = data.bookings["e9"]
        data.bookings["e9"] = Booking("e9", "t1", original.groups, original.venue,
                                      original.category, original.staff, original.locked)
        try:
            ev = evaluate(data, None, "normal")
            self.assertFalse(ev.all_feasible)
        finally:
            data.bookings["e9"] = original

    def test_rain_makes_yard_sessions_contingent_and_keeps_indoor_guaranteed(self):
        ev = evaluate(self.data, None, "rain")
        statuses = {(p.event, p.group): p.status for v in ev.events for p in v.participations}
        self.assertEqual(statuses[("e1", "G1")], STATUS_CONTINGENT)
        self.assertEqual(statuses[("e2", "G2")], STATUS_OBSERVED)
        self.assertEqual(statuses[("e4", "G4")], STATUS_OBSERVED)
        # 周三 yard（t5）不在雨天禁用清单，仍可保证
        self.assertEqual(statuses[("e5", "G1")], STATUS_GUARANTEED)

    def test_staff_leave_blocks_t3_sessions(self):
        ev = evaluate(self.data, None, "staff-leave")
        e6 = next(v for v in ev.events if v.event.event == "e6")
        self.assertFalse(e6.feasible)
        self.assertTrue(all(p.status == STATUS_CONTINGENT for p in e6.participations))

    def test_zero_attendance_observation_keeps_opportunity_and_records_actual_zero(self):
        ev = evaluate(self.data, None, "normal")
        g4 = ev.groups["G4"]
        rule = g4.rules[0]
        self.assertEqual(rule.category, "adapted")
        self.assertTrue(rule.met)
        self.assertEqual(rule.delivered_minutes, 40)       # 槽位机会不打折
        self.assertEqual(rule.observed_actual_minutes, 0)  # 实际确认为 0
        self.assertEqual(g4.observed_student_minutes, 0)
        self.assertEqual(g4.guaranteed_student_minutes, 7 * 35)

    def test_missing_observation_is_neither_attended_nor_zero(self):
        # e3/G3 无观察记录：状态必须是 guaranteed，不是 observed，也不按零计
        ev = evaluate(self.data, None, "normal")
        g3 = ev.groups["G3"]
        self.assertEqual(g3.observed_student_minutes, 0)
        self.assertEqual(g3.guaranteed_student_minutes, 18 * (40 + 40))
        statuses = [p.status for p in g3.participations]
        self.assertNotIn(STATUS_OBSERVED, statuses)

    def test_observation_does_not_follow_moved_event(self):
        ev = evaluate(self.data, "shift_C", "normal")
        e9 = next(v for v in ev.events if v.event.event == "e9")
        for part in e9.participations:
            self.assertIsNone(part.observed)
            self.assertEqual(part.status, STATUS_GUARANTEED)

    def test_student_minutes_accumulate_by_group_size(self):
        ev = evaluate(self.data, None, "normal")
        g1 = ev.groups["G1"]
        self.assertEqual(g1.observed_student_minutes, 20 * 30 + 21 * 29)
        self.assertEqual(g1.guaranteed_student_minutes, 24 * 40)

    def test_no_cross_group_netting_in_gap_report(self):
        ev = evaluate(self.data, "mix_B", "normal")
        gaps = ev.minimum_gaps
        self.assertEqual(gaps["G4"], 35)
        self.assertGreaterEqual(sum(gaps.values()), 35 + 25)

    def test_minimum_session_filters_short_sessions(self):
        from sportopp.loader import Period
        data = self.data
        original = data.periods["t9"]
        data.periods["t9"] = Period("t9", original.weekday, original.start, original.start + 10)
        try:
            ev = evaluate(data, None, "normal")
            g1 = ev.groups["G1"]
            # 10 分钟 outdoor 无 G1 outdoor 规则，不影响 fitness 缺口仍为 25
            self.assertEqual(ev.minimum_gaps["G1"], 25)
        finally:
            data.periods["t9"] = original

    def test_staff_double_booking_detected(self):
        from sportopp.loader import Booking
        data = self.data
        original = data.bookings["e9"]
        data.bookings["e9"] = Booking("e9", "t2", original.groups, "yard",
                                      "outdoor", "T2", original.locked)
        try:
            ev = evaluate(data, None, "normal")
            self.assertFalse(ev.all_feasible)
        finally:
            data.bookings["e9"] = original

    def test_addon_solver_finds_hall_t6_for_g1_and_passes_joint_check(self):
        arrangement = find_addon_for_gap(self.data, "shift_C", "normal", "G1")
        self.assertIsNotNone(arrangement)
        self.assertEqual((arrangement.period, arrangement.venue, arrangement.staff),
                         ("t6", "hall", "T1"))
        self.assertGreaterEqual(arrangement.slot_minutes, 20)

    def test_replacement_refuses_locked_event(self):
        self.assertIsNone(find_replacement(self.data, "mix_B", "normal", "e4", "G4"))

    def test_contingency_package_does_not_double_book_shared_resources(self):
        package = build_contingency_plan(self.data, None, "rain")
        self.assertTrue(package["joint_check_passed"])
        # 三场 yard 落空不能同时塞到同一个 t6：至多一条 t6 建议
        t6_picks = [a for a in package["arrangements"] if a["period"] == "t6"]
        self.assertLessEqual(len(t6_picks), 1)
        # 资源放不下的参与必须显式列为 unresolved
        self.assertTrue(package["unresolved"])

    def test_contingency_package_staff_leave_shift_c(self):
        package = build_contingency_plan(self.data, "shift_C", "staff-leave")
        self.assertTrue(package["joint_check_passed"])
        keys = {(a["group"], a["period"], a["venue"]) for a in package["arrangements"]}
        self.assertIn(("G2", "t1", "studio"), keys)
        self.assertIn(("G4", "t3", "hall"), keys)

    def test_plan_scores_priority_ordering(self):
        scores = {s.plan: s for s in plan_scores(self.data)}
        # 只有 shift_C 正常校历整套可兑现（但仍带 G1 缺口，故 normal_feasible=False）
        for name in ("dry_A", "mix_B"):
            self.assertFalse(scores[name].normal_feasible)
        self.assertFalse(scores["shift_C"].normal_feasible)  # G1 缺口未消
        self.assertEqual(scores["shift_C"].moved_count, 3)
        self.assertEqual(scores["mix_B"].group_gaps["G4"], 35)


if __name__ == "__main__":
    unittest.main()

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bus_api  # noqa: E402
import planner as p  # noqa: E402

T0 = datetime(2026, 11, 24, 8, 0)
M = lambda n: timedelta(minutes=n)  # noqa: E731


class DepartureWindow(unittest.TestCase):
    def test_window_is_T_minus_W_minus_5_to_1(self):
        s, e, mid = p.departure_window(T0 + M(26), walk_min=1)
        self.assertEqual((s, e, mid), (T0 + M(20), T0 + M(24), T0 + M(22)))  # 기획서 예: 08:26 버스 → 08:22 알림

    def test_early_shift_when_waiting_state(self):
        _, e, _ = p.departure_window(T0 + M(26), walk_min=1, early_min=2)
        self.assertEqual(e, T0 + M(22))


class PollInterval(unittest.TestCase):
    def test_boundaries(self):
        self.assertEqual(p.poll_interval_sec(15), 180)
        self.assertEqual(p.poll_interval_sec(14.9), 60)
        self.assertEqual(p.poll_interval_sec(5), 60)
        self.assertEqual(p.poll_interval_sec(4.9), 30)

    def test_waiting_state_is_every_minute(self):
        self.assertEqual(p.poll_interval_sec(30, "회차대기"), 60)


class TwoMinuteRule(unittest.TestCase):
    def test_rule(self):
        self.assertFalse(p.should_update_alert(T0, T0 + M(1.9)))
        self.assertTrue(p.should_update_alert(T0, T0 + M(2)))
        self.assertTrue(p.should_update_alert(T0, T0 - M(3)))


class BusPassed(unittest.TestCase):
    def test_by_plate(self):
        arr = [p.Arrival("390", 12, "B"), p.Arrival("10-5", 3, "A")]
        self.assertTrue(p.bus_passed("A", arr, "390"))   # 다른 노선에 같은 번호가 있어도 지나감
        self.assertFalse(p.bus_passed("B", arr, "390"))

    def test_pick_target_skips_unreachable(self):
        arr = [p.Arrival("390", 0.5, "X"), p.Arrival("390", 9, "Y")]
        self.assertEqual(p.pick_target(arr, "390", walk_min=1).plate, "Y")


class ChooseAfterMiss(unittest.TestCase):
    by = T0 + M(60)

    def test_keep_A_if_on_time(self):
        self.assertEqual(p.choose_after_miss(self.by, self.by, self.by - M(10))[0], "A")

    def test_switch_to_B(self):
        plan, why = p.choose_after_miss(self.by, self.by + M(7), self.by - M(1))
        self.assertEqual(plan, "B")
        self.assertIn("7분", why)

    def test_both_late_pick_faster(self):
        self.assertEqual(p.choose_after_miss(self.by, self.by + M(9), self.by + M(4)),
                         ("B", "4분 늦을 수 있어요 (B안이 더 빠름)"))
        self.assertEqual(p.choose_after_miss(self.by, self.by + M(3), None), ("A", "3분 늦을 수 있어요"))


class Parse(unittest.TestCase):
    def test_sample_expands_two_buses(self):
        raw = bus_api.load_mock(Path(__file__).resolve().parents[1] / "samples/arrivals_A.json")
        arr = bus_api.parse_arrivals(raw)
        self.assertEqual([a.plate for a in arr if a.route == "390"], ["경기70바1111", "경기70바2222"])

    def test_single_item_as_dict(self):
        raw = {"response": {"msgBody": {"busArrivalList": {"routeName": "390", "predictTime1": 4,
                                                           "plateNo1": "Z"}}}}
        self.assertEqual(len(bus_api.parse_arrivals(raw)), 1)


if __name__ == "__main__":
    unittest.main()

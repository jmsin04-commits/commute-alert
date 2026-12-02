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
    """TAGO에는 차량 번호가 없어 '기억한 도착 시각 근처의 차가 사라졌나'로 판단."""
    eta = T0 + M(10)

    def test_gone_after_eta(self):
        self.assertTrue(p.bus_passed(self.eta, [], "999", now=T0 + M(11)))

    def test_still_listed_is_not_passed(self):
        late = [p.Arrival("999", 1, "R")]  # 2분 늦게 오는 중
        self.assertFalse(p.bus_passed(self.eta, late, "999", now=T0 + M(11)))

    def test_next_bus_or_other_route_does_not_count(self):
        arr = [p.Arrival("999", 100, "R"), p.Arrival("112", 0.5, "S")]
        self.assertTrue(p.bus_passed(self.eta, arr, "999", now=T0 + M(11)))

    def test_no_decision_before_eta(self):
        self.assertFalse(p.bus_passed(self.eta, [], "999", now=T0 + M(5)))  # 신호 끊김 오판 방지

    def test_pick_target_skips_unreachable(self):
        arr = [p.Arrival("999", 0.5, "X"), p.Arrival("999", 9, "Y")]
        self.assertEqual(p.pick_target(arr, "999", walk_min=1).plate, "Y")

    def test_pick_target_multi_route(self):
        arr = [p.Arrival("120", 25, "A"), p.Arrival("112", 18, "B"), p.Arrival("152", 5, "C")]
        self.assertEqual(p.pick_target(arr, ["112", "120"], walk_min=16).route, "112")


class Timetable(unittest.TestCase):
    times = ["17:27", "18:47", "20:30"]

    def test_next_after_miss(self):
        t = p.next_from_timetable(datetime(2026, 11, 27, 18, 51), self.times, offset_min=2)
        self.assertEqual(t, datetime(2026, 11, 27, 20, 32))

    def test_none_after_last(self):
        self.assertIsNone(p.next_from_timetable(datetime(2026, 11, 27, 21, 0), self.times))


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


class StaleEta(unittest.TestCase):
    """11-25 19:37·19:40 둘 다 159번 26.4분 [실행] → 흐른 3분을 빼서 23.4분으로."""

    def test_same_value_is_dead_reckoned(self):
        _, _, seen = p.corrected_eta(26.4, T0, None)
        eta, stale, _ = p.corrected_eta(26.4, T0 + M(3), seen)
        self.assertAlmostEqual(eta, 23.4)
        self.assertAlmostEqual(stale, 3)

    def test_new_value_resets(self):
        _, _, seen = p.corrected_eta(26.4, T0, None)
        eta, stale, seen2 = p.corrected_eta(20.1, T0 + M(6), seen)
        self.assertEqual((eta, stale, seen2.since), (20.1, 0.0, T0 + M(6)))

    def test_long_freeze_marks_stale(self):
        mem = {}
        p.correct_arrivals([p.Arrival("159", 26.4, "")], T0, mem)
        out = p.correct_arrivals([p.Arrival("159", 26.4, "")], T0 + M(5), mem)
        self.assertEqual(out[0].status, "STALE")
        self.assertEqual(p.poll_interval_sec(out[0].eta_min, out[0].status), 60)


class StationLookup(unittest.TestCase):
    def test_fallback_rule_when_api_fails(self):
        import urllib.request
        orig = urllib.request.urlopen
        urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(OSError("offline"))
        try:
            self.assertEqual(bus_api.node_id_from_no("43076", "k"), "CHB272043076")  # 11-25 실제 ID와 같음
        finally:
            urllib.request.urlopen = orig


class Fusion(unittest.TestCase):
    """시간표 + 실시간 섞기. 11-25 159번: 시간표 20:02, TAGO 19:35에 20:06 예측, 실제 20:01."""
    now = datetime(2026, 11, 25, 19, 35)

    def test_far_prefers_earlier_when_disagree(self):
        out = p.fuse_with_timetable([p.Arrival("159", 33, "")], self.now, "159", ["20:02"])
        self.assertAlmostEqual(out[0].eta_min, 27)  # 5분 넘게 다르면 이른 쪽(시간표)

    def test_far_weighted_when_close(self):
        out = p.fuse_with_timetable([p.Arrival("159", 30, "")], self.now, "159", ["20:02"])
        self.assertAlmostEqual(out[0].eta_min, 0.3 * 30 + 0.7 * 27)

    def test_near_trusts_realtime(self):
        out = p.fuse_with_timetable([p.Arrival("159", 3, "")], datetime(2026, 11, 25, 19, 58), "159", ["20:02"])
        self.assertAlmostEqual(out[0].eta_min, 3)

    def test_schedule_only_when_not_in_realtime(self):
        out = p.fuse_with_timetable([], datetime(2026, 11, 27, 18, 30), "999", ["18:47", "20:30"], offset_min=2)
        self.assertEqual([(a.status, a.eta_min) for a in out], [("SCHEDULE", 19)])


class Bias(unittest.TestCase):
    def test_default_bias_only_far(self):
        out = p.apply_bias([p.Arrival("154", 15.3, ""), p.Arrival("154", 4, "")])
        self.assertEqual([round(a.eta_min, 1) for a in out], [10.3, 4.0])

    def test_learned_bias_per_route(self):
        out = p.apply_bias([p.Arrival("159", 8, "")], {"159": [[5, 10, 1.5]]})
        self.assertAlmostEqual(out[0].eta_min, 6.5)

    def test_early_bias_never_delays(self):
        out = p.apply_bias([p.Arrival("154", 20, "")], {"154": [[15, 30, -4.3]]})
        self.assertEqual(out[0].eta_min, 20)

    def test_schedule_untouched(self):
        self.assertEqual(p.apply_bias([p.Arrival("999", 20, "", "SCHEDULE")])[0].eta_min, 20)


class Schedule(unittest.TestCase):
    """요일 반복: 2026-12-01은 화요일."""
    def test_today_before_window(self):
        st, en = p.next_session(datetime(2026, 12, 1, 15, 0), ["mon", "tue"], "19:11")
        self.assertEqual((st, en), (datetime(2026, 12, 1, 18, 11), datetime(2026, 12, 1, 19, 41)))

    def test_inside_window_is_current(self):
        st, _ = p.next_session(datetime(2026, 12, 1, 18, 30), ["tue"], "19:11")
        self.assertEqual(st, datetime(2026, 12, 1, 18, 11))

    def test_skips_to_next_allowed_day(self):
        st, _ = p.next_session(datetime(2026, 12, 4, 20, 0), ["mon", "tue", "wed", "thu", "fri"], "19:11")  # 금 저녁 → 월
        self.assertEqual(st, datetime(2026, 12, 7, 18, 11))


class Parse(unittest.TestCase):
    def test_bad_shape_raises(self):
        with self.assertRaises(bus_api.BadResponse):
            bus_api.parse_arrivals({"response": "SERVICE ERROR"})

    """TAGO items 모양 3가지 — 11-25 실제 응답 [실행]."""
    S = Path(__file__).resolve().parents[1] / "samples"

    def test_real_list(self):
        arr = bus_api.parse_arrivals(bus_api.load_mock(self.S / "real_43072_1905.json"))
        self.assertEqual([(a.route, round(a.eta_min, 2)) for a in arr],
                         [("120", 10.93), ("152", 21.35), ("112", 3.58)])  # arrtime은 초

    def test_real_empty_string(self):
        self.assertEqual(bus_api.parse_arrivals(bus_api.load_mock(self.S / "real_empty.json")), [])

    def test_single_item_as_dict(self):
        raw = {"response": {"body": {"items": {"item": {"routeno": 999, "arrtime": 120}}}}}
        self.assertEqual(bus_api.parse_arrivals(raw)[0].route, "999")


class TestChooseStation(unittest.TestCase):
    C = [{"nodeid": "A", "nodeno": "1", "nodenm": "한국교통대체육관"},
         {"nodeid": "B", "nodeno": "2", "nodenm": "농협"},
         {"nodeid": "C", "nodeno": "3", "nodenm": "농협"}]

    def test_exact_unique(self):
        self.assertEqual(bus_api.choose_station(self.C, "한국교통대 체육관")["nodeid"], "A")

    def test_partial_unique(self):
        self.assertEqual(bus_api.choose_station(self.C, "체육관")["nodeid"], "A")

    def test_same_name_both_sides_is_ambiguous(self):
        self.assertIsNone(bus_api.choose_station(self.C, "농협"))

    def test_none(self):
        self.assertIsNone(bus_api.choose_station(self.C, "충주역"))


class TestSetupPage(unittest.TestCase):
    def setUp(self):
        import setup_page
        self.sp = setup_page
        self.cur = {}
        plan = {"use": True, "station_name": "한국교통대(체육관)", "station_no": "43076", "routes": "999",
                "walk": "5", "ride": "11", "after": "", "timetable": "18:47, 08:42"}
        self.form = {"name": "", "days": ["mon", "fri"], "arrive_by": "19:11", "train_at": "",
                     "alert_mode": "sound", "A": plan, "B": dict(plan, routes="112, 159")}

    def test_roundtrip_keeps_plan(self):
        cfg = self.sp.build_config(self.form, self.cur)
        a = cfg["schedules"][0]["plans"]["A"]
        self.assertEqual((a["station_no"], a["route_name"], a["timetable_weekday"], a["after_bus_min"]),
                         ("43076", "999", ["08:42", "18:47"], 0))
        self.assertEqual(cfg["schedules"][0]["plans"]["B"]["route_name"], ["112", "159"])
        self.assertEqual(self.sp.form_values(cfg)["A"]["routes"], "999")

    def test_bad_time_rejected(self):
        self.form["arrive_by"] = "7시"
        with self.assertRaises(ValueError):
            self.sp.build_config(self.form, self.cur)

    def test_new_station_drops_old_timetable(self):
        saved = self.sp.build_config(self.form, self.cur)
        self.form["A"] = dict(self.form["A"], station_no="43071", timetable="")
        a = self.sp.build_config(self.form, saved)["schedules"][0]["plans"]["A"]
        self.assertNotIn("timetable_weekday", a)
        self.assertNotIn("timetable_offset_min", a)

    def test_b_off(self):
        self.form["B"]["use"] = False
        self.assertNotIn("B", self.sp.build_config(self.form, self.cur)["schedules"][0]["plans"])

    def test_empty_start(self):
        v = self.sp.form_values({})
        self.assertEqual((v["arrive_by"], v["days"], v["A"]["use"]), ("", [], False))


class TestWebState(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        import webstate
        self.ws, d = webstate, Path(tempfile.mkdtemp())
        self.old = (webstate.STATE, webstate.COMMANDS)
        webstate.STATE, webstate.COMMANDS = d / "state.json", d / "commands.json"

    def tearDown(self):
        self.ws.STATE, self.ws.COMMANDS = self.old

    def test_update_keeps_messages(self):
        self.ws.add_message("🔔 지금 출발하세요", buttons=True)
        self.ws.update(phase="go")
        s = self.ws.read_state()
        self.assertEqual((s["phase"], s["buttons"], len(s["messages"])), ("go", True, 1))

    def test_command_taken_once(self):
        self.ws.push_command("missed")
        self.assertEqual(self.ws.take_command(), "missed")
        self.assertIsNone(self.ws.take_command())

    def test_bad_command(self):
        with self.assertRaises(ValueError):
            self.ws.push_command("rm")


class TestDestinationText(unittest.TestCase):
    def test_dest_and_b_stop_from_config(self):
        import main
        import planner as pl
        from datetime import datetime, timedelta
        now = datetime(2026, 12, 2, 8, 0)
        a = {"label": "A안 · 정문", "route_name": "100", "walk_to_stop_min": 3, "ride_min": 10, "after_bus_min": 2,
             "transfer_margin_min": 1, "rest_min": 0, "dest": "시청", "timetable_weekday": ["08:30"]}
        b = {"label": "B안 · 후문", "station_name": "후문", "route_name": "200", "walk_to_stop_min": 5, "ride_min": 8,
             "after_bus_min": 2, "transfer_margin_min": 1, "rest_min": 0, "dest": "시청"}
        arr_b = [pl.Arrival("200", 12, "")]
        msg = main.miss_message(now, now + timedelta(hours=1), a, b, [], arr_b, now)
        self.assertIn("→ 시청", msg)
        self.assertIn("(후문,", msg)
        self.assertNotIn("충주역", msg)
        self.assertNotIn("농협", msg)


class TestCaptureReader(unittest.TestCase):
    """2026-12-01 카카오맵 캡처 3장을 OCR 줄 모양으로 옮긴 것 (OCR 자체는 PC에서 실행)."""

    def test_detail_screen(self):
        import capture_reader as cr
        lines = ["29분", "오후 8:09 - 8:38 · 1,650원", "16분 6분 6분", "충북 충주시 대소원면 검단리 123", "도보 1km (16분)",
                 "한국교통대(농협.건너편) 43072", "급행 급행1(시티자이맞은편-우... 9분 7초 조정밀", "급행 급행1, 급행2",
                 "버스가 자주 오지 않아요.", "급행1,급행2 방면을 확인하세요. 안내시작"]
        r = cr.parse_lines(lines)
        self.assertEqual((r["station_name"], r["station_no"], r["routes"]), ("한국교통대(농협.건너편)", "43072", ["급행1", "급행2"]))
        self.assertEqual((r["walk"], r["ride"], r["after"]), (16, 6, 6))
        self.assertNotIn("destination", r)

    def test_list_screen_first_route_only(self):
        import capture_reader as cr
        lines = ["전체 9 버스 9 지하철 0 버스+지하철 0", "오후 7:54 출발 추천순", "빠른 도착", "29분", "오후 7:59 - 8:28 · 1,650원",
                 "16분 6분 6분", "한국교통대(농협.건너편) 43072", "일반 159(수월2-차고지(끝)) 4분 56초",
                 "일반 141(안락2(종점)-차고지(끝))(주덕-차... 25분 외 45대", "충주역", "안내시작",
                 "21분", "긴 대기 포함 · 오후 8:27 - 8:48 · 1,650원", "5분 9분 6분", "한국교통대(체육관) 43076"]
        r = cr.parse_lines(lines)
        self.assertEqual((r["station_no"], r["routes"], r["destination"]), ("43072", ["159", "141"], "충주역"))
        self.assertEqual((r["walk"], r["ride"], r["after"]), (16, 6, 6))

    def test_cut_top_card(self):
        import capture_reader as cr
        lines = ["급행 급행1(시티자이맞은편-우미린)(코아루퍼스트... 9분 8초", "급행 급행1 외 4대", "충주역", "안내시작", "35분",
                 "오전 8:33 ~ , 긴 대기 포함 · 1,650원", "16분 12분 6분", "교통대(철도뒷길시내방향) 64450", "일반 103", "충주역", "안내시작"]
        r = cr.parse_lines(lines)
        self.assertEqual((r["station_no"], r["routes"], r["ride"], r["destination"]), ("64450", ["103"], 12, "충주역"))


class TestWalkOnly(unittest.TestCase):
    def test_walk_departure(self):
        from datetime import datetime
        import planner as pl
        prep, leave = pl.walk_departure(datetime(2026, 12, 2, 9, 0), 12, 3)
        self.assertEqual((prep.strftime("%H:%M"), leave.strftime("%H:%M")), ("08:35", "08:45"))

    def test_setup_walk_plan(self):
        import setup_page
        form = {"name": "등교", "destination": "공학관", "days": ["mon"], "arrive_by": "09:00", "train_at": "",
                "alert_mode": "sound", "A": {"use": True, "mode": "walk", "walk": "12"}, "B": {"use": False}}
        cfg = setup_page.build_config(form, {})
        a = cfg["schedules"][0]["plans"]["A"]
        self.assertEqual((a["walk_only"], a["walk_to_stop_min"], a["label"]), (True, 12, "A안 · 도보"))
        self.assertNotIn("station_no", a)
        self.assertEqual(setup_page.form_values(cfg)["A"]["mode"], "walk")


if __name__ == "__main__":
    unittest.main()

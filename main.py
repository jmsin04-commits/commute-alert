"""통학 출발 알림 데모 — 실행 진입점.

  python3 main.py --mock --once     # 키 없이: 가짜 응답으로 알림 흐름을 한 번 화면에 찍기
  python3 main.py                   # 실제: 환경변수 GG_BUS_KEY, TG_BOT_TOKEN, TG_CHAT_ID 필요
"""
import argparse
import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

import bus_api
import planner
from telegram_bot import Bot

HERE = Path(__file__).parent


def load_config() -> dict:
    """config.json이 없으면 예시 파일. 왜: 처음 받은 사람도 바로 --mock을 돌릴 수 있게."""
    p = HERE / "config.json"
    if not p.exists():
        p = HERE / "config.example.json"
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def hhmm(t: datetime) -> str:
    """알림 문구용 시:분. 왜: 초까지 보이면 폰 알림 한 줄이 길어진다."""
    return t.strftime("%H:%M")


def at_today(now: datetime, hm: str) -> datetime:
    """'09:00' → 오늘 09:00. 왜: 일정은 시각만 저장하고 날짜는 실행일 기준."""
    h, m = map(int, hm.split(":"))
    return now.replace(hour=h, minute=m, second=0, microsecond=0)


def departure_text(plan: dict, bus, bus_eta: datetime, notify_at: datetime, arrive_at: datetime) -> str:
    """기획서 화면 구성 1줄(지금 할 행동) + 근거 2줄."""
    return (f"🔔 {hhmm(notify_at)} 지금 출발하세요\n"
            f"{plan['label']} · {bus.route}번 {hhmm(bus_eta)} 도착 예정\n"
            f"목적지 {hhmm(arrive_at)} 도착 예상")


def run_mock_once():
    """가짜 응답 두 개(출발 전 / 버스 지나간 뒤)로 전체 판단을 한 번 보여 준다.

    왜 시각을 고정?  매번 같은 결과가 나와야 발표 리허설·테스트에 쓸 수 있다.
    """
    cfg = load_config()
    sch = cfg["schedules"][0]
    plan_a = sch["plans"]["A"]
    bot = Bot("", "", dry_run=True)
    now = datetime(2026, 11, 24, 8, 5)
    arrive_by = at_today(now, sch["arrive_by"])

    # 1) 출발 알림
    arrivals = bus_api.parse_arrivals(bus_api.load_mock(HERE / "samples/arrivals_A.json"))
    target = planner.pick_target(arrivals, plan_a["route_name"], plan_a["walk_to_stop_min"])
    bus_eta = now + timedelta(minutes=target.eta_min)
    early = 1.5 if target.status in planner.WAITING_STATES else 0
    _, _, notify_at = planner.departure_window(bus_eta, plan_a["walk_to_stop_min"], early)
    arrive_at = planner.arrival_at_destination(bus_eta, plan_a)
    print(f"다음 조회까지 {planner.poll_interval_sec(target.eta_min, target.status)}초")
    bot.send(departure_text(plan_a, target, bus_eta, notify_at, arrive_at), buttons=True)

    # 2) 8분 뒤: 그 차량이 목록에서 사라짐 + 무응답 → 놓침 추정 안내
    now2 = now + timedelta(minutes=8)
    arrivals2 = bus_api.parse_arrivals(bus_api.load_mock(HERE / "samples/arrivals_A_passed.json"))
    if planner.bus_passed(target.plate, arrivals2, plan_a["route_name"]):
        nxt = planner.pick_target(arrivals2, plan_a["route_name"], plan_a["walk_to_stop_min"])
        a_next = planner.arrival_at_destination(now2 + timedelta(minutes=nxt.eta_min), plan_a)
        choice, why = planner.choose_after_miss(arrive_by, a_next, None)  # B안 미등록
        bot.send(f"혹시 놓치셨나요? 다음 {nxt.route}번 {hhmm(now2 + timedelta(minutes=nxt.eta_min))}"
                 f" → {choice}안: {why}")
    print("mock 1회 완료")


def run_live():
    """실제 루프(첫 버전): A안만, 출발 알림 → 지나감·버튼 처리.

    왜 단순하게?  데모 범위(기획서)는 A안 실시간 + 놓침 재계산까지. B안은 경로가 정해지면 붙인다.
    """
    key, token, chat = (os.environ.get(k, "") for k in ("GG_BUS_KEY", "TG_BOT_TOKEN", "TG_CHAT_ID"))
    if not (key and token and chat):
        raise SystemExit("환경변수 GG_BUS_KEY, TG_BOT_TOKEN, TG_CHAT_ID를 먼저 설정하세요 (README 3절)")
    sch = load_config()["schedules"][0]
    plan_a = sch["plans"]["A"]
    bot = Bot(token, chat)
    arrive_by = at_today(datetime.now(), sch["arrive_by"])
    target, msg_id, last_eta, offset = None, None, None, 0
    while True:
        now = datetime.now()
        arrivals = bus_api.parse_arrivals(bus_api.fetch_raw(plan_a["station_id"], key))
        if target and planner.bus_passed(target.plate, arrivals, plan_a["route_name"]):
            choice, offset = bot.poll_button(offset)
            if choice != "boarded":
                nxt = planner.pick_target(arrivals, plan_a["route_name"], plan_a["walk_to_stop_min"])
                if nxt:
                    eta = now + timedelta(minutes=nxt.eta_min)
                    _, why = planner.choose_after_miss(
                        arrive_by, planner.arrival_at_destination(eta, plan_a), None)
                    bot.send(f"혹시 놓치셨나요? 다음 {nxt.route}번 {hhmm(eta)} · {why}")
            return
        cand = planner.pick_target(arrivals, plan_a["route_name"], plan_a["walk_to_stop_min"])
        if cand:
            eta = now + timedelta(minutes=cand.eta_min)
            early = 1.5 if cand.status in planner.WAITING_STATES else 0
            _, _, notify_at = planner.departure_window(eta, plan_a["walk_to_stop_min"], early)
            text = departure_text(plan_a, cand, eta, notify_at, planner.arrival_at_destination(eta, plan_a))
            if msg_id is None and now >= notify_at:
                target, msg_id, last_eta = cand, bot.send(text, buttons=True), eta
            elif msg_id is not None and planner.should_update_alert(last_eta, eta):
                bot.edit(msg_id, text)
                last_eta = eta
            choice, offset = bot.poll_button(offset)
            if choice == "boarded":
                return
            if choice == "missed":
                target = planner.Arrival(cand.route, 0, "__missed__")  # 다음 회차에 바로 재계산
            time.sleep(planner.poll_interval_sec(cand.eta_min, cand.status))
        else:
            time.sleep(60)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true", help="가짜 응답 + 화면 출력만")
    ap.add_argument("--once", action="store_true", help="한 번만 실행")
    a = ap.parse_args()
    run_mock_once() if a.mock else run_live()

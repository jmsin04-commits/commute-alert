"""통학 출발 알림 데모 — 실행 진입점 (충주: 교통대 → 충주역, 19:21 KTX).

  python3 main.py --mock --once     # 키 없이: 가짜 응답으로 알림 흐름을 한 번 화면에 찍기
  python3 main.py                   # 실제: 환경변수 TAGO_KEY, TG_BOT_TOKEN, TG_CHAT_ID 필요
"""
import argparse
import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

import bus_api
import planner
import webstate
from telegram_bot import Bot

HERE = Path(__file__).parent


def load_config() -> dict:
    """config.json이 없으면 예시 파일. 왜: 처음 받은 사람도 바로 --mock을 돌릴 수 있게.

    일정의 도착지 이름(destination)을 각 안에 붙여 둔다 → 알림 문구가 "충주역"에 고정되지 않게.
    """
    p = HERE / "config.json"
    if not p.exists():
        p = HERE / "config.example.json"
    with open(p, encoding="utf-8") as f:
        cfg = json.load(f)
    for sch in cfg.get("schedules", []):
        for plan in sch.get("plans", {}).values():
            plan.setdefault("dest", sch.get("destination") or "도착지")
    return cfg


def hhmm(t: datetime) -> str:
    """알림 문구용 시:분. 왜: 초까지 보이면 폰 알림 한 줄이 길어진다."""
    return t.strftime("%H:%M")


def at_today(now: datetime, hm: str) -> datetime:
    """'19:11' → 오늘 19:11. 왜: 일정은 시각만 저장하고 날짜는 실행일 기준."""
    h, m = map(int, hm.split(":"))
    return now.replace(hour=h, minute=m, second=0, microsecond=0)


def load_model() -> dict:
    """analyze.py가 기록으로 만든 보정값(logs/model.json): 노선별 편향 + 정류장별 학습 시간표. 없으면 빈 값."""
    try:
        with open(HERE / "logs/model.json", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def refine(arrivals: list, plan: dict, now: datetime, memory: dict, model: dict) -> list:
    """한 정류장 응답을 다듬는다: 멈춘 예측 보정 → 노선별 편향 빼기 → 시간표 있는 노선은 시간표와 섞기.

    시간표 출처: 설정의 공식 시간표(999번) > 기록으로 학습한 정류장 시간표(어느 노선이든).
    """
    arrivals = planner.correct_arrivals(arrivals, now, memory)
    arrivals = planner.apply_bias(arrivals, model.get("bias"))
    routes = [plan["route_name"]] if isinstance(plan["route_name"], str) else plan["route_name"]
    learned = model.get("timetable", {}).get(str(plan.get("station_no")), {})
    for r in routes:
        if plan.get("timetable_weekday") and isinstance(plan["route_name"], str):
            times, off = plan["timetable_weekday"], plan.get("timetable_offset_min", 0)
        else:
            times, off = learned.get(r), 0
        if times:
            arrivals = planner.fuse_with_timetable(arrivals, now, r, times, off)
    return arrivals


def train_of(now: datetime, sch: dict):
    """일정의 기차 출발 시각(있으면). 왜: 도착 목표(10분 전)보다 늦어도 기차는 탈 수 있는지 따로 말해 주려고."""
    return at_today(now, sch["train_at"]) if sch.get("train_at") else None


def departure_text(plan: dict, bus, bus_eta: datetime, notify_at: datetime, arrive_at: datetime) -> str:
    """기획서 화면 구성 1줄(지금 할 행동) + 근거 2줄."""
    return (f"🔔 {hhmm(notify_at)} 지금 출발하세요\n"
            f"{plan['label']} · {bus.route}번 {hhmm(bus_eta)} 도착 예정\n"
            f"{plan.get('dest', '도착지')} {hhmm(arrive_at)} 도착 예상")


def next_a(now: datetime, plan_a: dict, arrivals_a: list, missed_eta: datetime):
    """놓친 뒤 A안 다음 차의 정류장 도착 시각: 실시간에 있으면 실시간, 없으면 시간표.

    왜 missed_eta 이후로 찾나?  [놓쳤어요]를 버스 도착 전에 누르면 시간표상 '다음 차'가 놓친 그 차다.
    """
    nxt = planner.pick_target(arrivals_a, plan_a["route_name"], plan_a["walk_to_stop_min"])
    if nxt:
        return now + timedelta(minutes=nxt.eta_min), "실시간"
    t = planner.next_from_timetable(max(now, missed_eta + timedelta(minutes=1)), plan_a.get("timetable_weekday", []), plan_a.get("timetable_offset_min", 0))
    return t, "시간표"


def miss_message(now: datetime, arrive_by: datetime, plan_a: dict, plan_b: dict,
                 arrivals_a: list, arrivals_b: list, missed_eta: datetime, train_at=None) -> str:
    """'혹시 놓치셨나요?' 안내 한 덩어리: A 다음 차 + B안 비교 + 판단 (기획서 'A안·B안 규칙')."""
    a_eta, src = next_a(now, plan_a, arrivals_a, missed_eta)
    a_arr = planner.arrival_at_destination(a_eta, plan_a) if a_eta else None
    b = planner.pick_target(arrivals_b, plan_b["route_name"], plan_b["walk_to_stop_min"]) if plan_b else None
    b_eta = now + timedelta(minutes=b.eta_min) if b else None
    b_arr = planner.arrival_at_destination(b_eta, plan_b) if b else None

    lines = ["혹시 놓치셨나요?"]
    dest = plan_a.get("dest", "도착지")
    lines.append(f"다음 {plan_a['route_name']}번 {hhmm(a_eta)} ({src}) → {dest} {hhmm(a_arr)}" if a_eta
                 else f"오늘 {plan_a['route_name']}번은 더 없어요")
    if b:
        leave = b_eta - timedelta(minutes=plan_b["walk_to_stop_min"] + 1)
        b_stop = plan_b.get("station_name") or plan_b["label"].split("·")[-1].strip()
        lines.append(f"B안 {b.route}번 {hhmm(b_eta)} ({b_stop}, {hhmm(leave)}까지 출발) → {dest} {hhmm(b_arr)}")
    if a_arr is None and b_arr is None:
        lines.append("탈 수 있는 버스가 없어요 · 택시를 고려하세요")
        return "\n".join(lines)
    choice, why = planner.choose_after_miss(arrive_by, a_arr or b_arr, b_arr if a_arr else None)
    lines.append(f"→ {choice}안: {why}")
    best = min(t for t in (a_arr, b_arr) if t)
    if train_at and best > train_at:
        lines.append(f"{hhmm(train_at)} 기차를 놓칠 수 있어요 · 택시를 고려하세요")
    elif best > arrive_by:
        lines.append("기차 시간이 빠듯해요 · 서두르세요")
    return "\n".join(lines)


def run_mock_once():
    """가짜 응답(18:35 출발 전 / 18:51 지나간 뒤)으로 전체 판단을 한 번 보여 준다.

    왜 시각을 고정?  매번 같은 결과가 나와야 발표 리허설·테스트에 쓸 수 있다.
    """
    sch = load_config()["schedules"][0]
    plan_a, plan_b = sch["plans"]["A"], sch["plans"]["B"]
    bot = Bot("", "", dry_run=True)
    now = datetime(2026, 11, 27, 18, 35)  # 금요일
    arrive_by = at_today(now, sch["arrive_by"])

    # 1) 출발 알림
    arrivals = bus_api.parse_arrivals(bus_api.load_mock(HERE / "samples/mock_A_1835.json"))
    target = planner.pick_target(arrivals, plan_a["route_name"], plan_a["walk_to_stop_min"])
    bus_eta = now + timedelta(minutes=target.eta_min)
    _, _, notify_at = planner.departure_window(bus_eta, plan_a["walk_to_stop_min"])
    arrive_at = planner.arrival_at_destination(bus_eta, plan_a)
    print(f"다음 조회까지 {planner.poll_interval_sec(target.eta_min, target.status)}초")
    bot.send(departure_text(plan_a, target, bus_eta, notify_at, arrive_at), buttons=True)

    # 2) 18:51: 999번이 목록에서 사라짐 + 무응답 → 놓침 추정 안내
    now2 = datetime(2026, 11, 27, 18, 51)
    arrivals2 = bus_api.parse_arrivals(bus_api.load_mock(HERE / "samples/mock_A_1851_passed.json"))
    if planner.bus_passed(bus_eta, arrivals2, plan_a["route_name"], now2):
        arrivals_b = bus_api.parse_arrivals(bus_api.load_mock(HERE / "samples/mock_B_1851.json"))
        bot.send(miss_message(now2, arrive_by, plan_a, plan_b, arrivals2, arrivals_b, bus_eta,
                              train_of(now, sch)))
    print("mock 1회 완료")


def run_live(args_now: bool = False):
    """실제 루프(첫 버전): A안 출발 알림 → 지나감·버튼 처리 → 놓치면 B안 비교.

    왜 B안은 놓친 뒤에만 조회?  기획서 규칙: 평소에는 API 호출을 늘리지 않는다.
    """
    key, token, chat = (os.environ.get(k, "") for k in ("TAGO_KEY", "TG_BOT_TOKEN", "TG_CHAT_ID"))
    use_tg = bool(token and chat)  # 텔레그램이 없으면 사이트(web.py)로만 알린다
    sch = load_config()["schedules"][0]
    plan_a, plan_b = sch["plans"]["A"], sch["plans"].get("B")
    if not key and not plan_a.get("walk_only"):  # 도보만이면 버스 조회가 없으니 키가 없어도 된다
        raise SystemExit("환경변수 TAGO_KEY를 먼저 설정하세요 (README 3절)")
    for plan in (plan_a, plan_b):  # 정류장 번호나 이름만 있으면 ID를 알아서 찾는다
        if plan and not plan.get("node_id") and not plan.get("walk_only"):
            bus_api.resolve_plan(plan, key)
            if plan.get("node_id"):
                print(f"{plan['label']}: 정류장 {plan.get('station_name') or ''} {plan['station_no']} → {plan['node_id']}", flush=True)
    bot = Bot(token, chat, dry_run=not use_tg)
    print(f"텔레그램 봇 확인: @{bot.check()}" if use_tg else "텔레그램 없음 → 사이트(http://localhost:8765)로만 알림", flush=True)
    tg_send, tg_edit = bot.send, bot.edit

    def send(text, buttons=False, silent=None):
        """텔레그램 + 사이트에 같은 알림. 버튼 달린 알림이면 사이트 버튼도 켠다."""
        webstate.add_message(text, buttons)
        if buttons:
            webstate.update(alert=text)
        return tg_send(text, buttons, silent)

    def edit(message_id, text, buttons=True):
        webstate.update(alert=text)
        return tg_edit(message_id, text, buttons)
    bot.send, bot.edit = send, edit
    bot.silent = sch.get("alert_mode") == "silent"
    print(f"알림 방식: {'무음' if bot.silent else '소리(폰 설정대로)'}", flush=True)

    def fetch(plan):
        """조회 1회. 실패하면 None. 왜: 공공 API는 가끔 응답이 늦거나 끊긴다 → 루프가 죽지 않고 다시 시도."""
        try:
            return bus_api.parse_arrivals(bus_api.fetch_raw(plan["node_id"], key, timeout=10))
        except (OSError, ValueError) as e:  # 시간 초과·연결 끊김·HTTP 오류·JSON 깨짐·이상한 모양
            print(f"[{hhmm(datetime.now())}] 조회 실패, 30초 뒤 다시: {type(e).__name__}", flush=True)
            if isinstance(e, bus_api.BadResponse):  # 무슨 오류였는지 나중에 보려고 원문 저장
                (HERE / "logs").mkdir(exist_ok=True)
                with open(HERE / "logs/bad_responses.txt", "a", encoding="utf-8") as f:
                    f.write(f"{datetime.now().isoformat(timespec='seconds')} {e}\n")
            return None
    offset = 0

    def walk_session(arrive_by, sess_end):
        """버스 없이 걸어서만 가는 길: 10분 전 준비 → 출발 시각에 "지금 출발하세요". 반환 "walked" 또는 "ended"."""
        walk = plan_a.get("walk_to_stop_min", 10)
        prep_at, leave = planner.walk_departure(arrive_by, walk, plan_a.get("margin_min", 3))
        dest = plan_a.get("dest", "도착지")
        common = dict(route=None, bus_eta=None, arrivals=[], notify_at=hhmm(leave), arrive_at=hhmm(leave + timedelta(minutes=walk)))
        prepared = False
        while True:
            now = datetime.now()
            if now > sess_end:
                return "ended"
            if now >= leave:
                bot.send(f"🚶 {hhmm(now)} 지금 출발하세요\n걸어서 {walk:g}분 → {dest} {hhmm(now + timedelta(minutes=walk))} 도착 예상"
                         f" (목표 {hhmm(arrive_by)})")
                webstate.update(phase="go", headline="🚶 지금 출발하세요", buttons=False, **common)
                print(f"[{hhmm(now)}] 도보 출발 알림 → 오늘 일정 끝", flush=True)
                return "walked"
            if not prepared and now >= prep_at:
                bot.send(f"⏰ {hhmm(leave)}쯤 출발이에요 · 슬슬 준비하세요\n걸어서 {walk:g}분 → {dest}")
                prepared = True
            webstate.update(phase="prepare" if prepared else "watching", buttons=False, **common,
                            headline=f"⏰ {hhmm(leave)}쯤 출발 · 슬슬 준비하세요" if prepared else f"{hhmm(leave)}쯤 출발 예정 (도보)")
            nxt = leave if prepared else min(prep_at, leave)
            time.sleep(max(1, min(30, (nxt - now).total_seconds())))

    def run_session(sess_end):
        """하루치 조회 한 번: 준비 알림 → 출발 알림 → 지나감·버튼 처리 → 놓치면 B안. sess_end가 지나면 접는다.

        반환: "boarded"(탔음) · "missed"(놓침 안내를 보냄) · "ended"(조회 시간 끝).
        """
        nonlocal offset
        arrive_by = at_today(datetime.now(), sch["arrive_by"])
        webstate.update(phase="watching", headline="조회 시작", buttons=False, alert=None, plan=plan_a["label"],
                        schedule=sch.get("name", ""), arrive_by=sch["arrive_by"], train_at=sch.get("train_at"),
                        next_session=None)
        if plan_a.get("walk_only"):
            return walk_session(arrive_by, sess_end)
        prepared = False  # 10분 전 "슬슬 준비" 알림은 한 번만
        target_eta, msg_id = None, None
        memory, memory_b = {}, {}  # 예측값이 멈춰 있는지 기억 (planner.correct_arrivals), A·B 정류장 따로
        model = load_model()
        print(f"보정값: 노선 {len(model.get('bias', {}))}개 편향, "
              f"정류장 {len(model.get('timetable', {}))}곳 학습 시간표" if model else "보정값 없음 → 기본 편향만", flush=True)
        warned_jump = False  # 예측 급변 경고는 한 번만

        def on_miss(now, arrivals_a, missed_eta):
            webstate.update(phase="missed", headline="놓친 것 같아요 · 아래 대안을 확인하세요", buttons=False)
            arrivals_b = refine(fetch(plan_b) or [], plan_b, now, memory_b, model) if plan_b and plan_b.get("node_id") else []
            bot.send(miss_message(now, arrive_by, plan_a, plan_b, arrivals_a, arrivals_b, missed_eta,
                                  train_of(now, sch)))

        def wait(sec):
            """sec초 기다리며, 알림을 보낸 뒤라면 그동안 버튼을 계속 확인(롱폴링). 반환: 눌린 값 또는 None.

            왜: 조회 간격(최대 3분) 동안 버튼을 안 보면 [놓쳤어요]에 몇 분 뒤에야 반응한다.
            """
            nonlocal offset
            end = time.time() + sec
            while (left := end - time.time()) > 0:
                if msg_id is None:
                    time.sleep(left)
                    return None
                web = webstate.take_command()  # 사이트에서 누른 버튼
                if web:
                    return web
                if bot.dry_run:  # 텔레그램 없음 → 사이트 버튼만 2초마다 확인
                    time.sleep(min(2, left))
                    continue
                try:  # 왜 5초?  사이트 버튼도 몇 초 안에 반응하게
                    choice, offset = bot.poll_button(offset, timeout=int(min(5, max(1, left))))
                except OSError:  # 텔레그램 응답 지연 → 잠깐 쉬고 계속
                    time.sleep(min(5, left))
                    continue
                if choice:
                    return choice
            return None

        def handle(choice, now, missed_eta):
            """버튼 처리. 반환: 끝낼 때 "boarded"/"missed", 아니면 None."""
            if choice == "boarded":
                print(f"[{hhmm(now)}] [탔어요] → 종료", flush=True)
                webstate.update(phase="boarded", headline="탑승 확인 · 잘 다녀오세요", buttons=False)
                return "boarded"
            if choice == "missed":
                print(f"[{hhmm(now)}] [놓쳤어요] → 재계산 안내", flush=True)
                on_miss(now, [], missed_eta)  # 그 차는 놓쳤으니 A안 다음 차는 시간표로
                return "missed"
            return None

        while True:
            now = datetime.now()
            if now > sess_end:
                print(f"[{hhmm(now)}] 오늘 조회 시간이 끝났어요 → 다음 일정까지 대기", flush=True)
                webstate.update(buttons=False)
                return "ended"
            arrivals = fetch(plan_a)
            if arrivals is None:
                if r := handle(wait(30), datetime.now(), target_eta):
                    return r
                continue
            arrivals = refine(arrivals, plan_a, now, memory, model)
            if target_eta and planner.bus_passed(target_eta, arrivals, plan_a["route_name"], now):
                choice, offset = bot.poll_button(offset)
                choice = webstate.take_command() or choice
                if choice != "boarded":
                    on_miss(now, arrivals, target_eta)
                    return "missed"
                webstate.update(phase="boarded", headline="탑승 확인 · 잘 다녀오세요", buttons=False)
                return "boarded"
            cand = planner.pick_target(arrivals, plan_a["route_name"], plan_a["walk_to_stop_min"])
            seen = ", ".join(f"{x.route}번 {x.eta_min:.1f}분" + {"STALE": "(멈춤)", "SCHEDULE": "(시간표)"}.get(x.status, "")
                             for x in arrivals) or "도착 예정 없음"
            webstate.update(arrivals=[{"route": x.route, "eta": hhmm(now + timedelta(minutes=x.eta_min)),
                                        "min": round(x.eta_min, 1), "status": x.status} for x in sorted(arrivals, key=lambda x: x.eta_min)],
                            checked=hhmm(now))
            if not cand and msg_id is None:
                webstate.update(phase="watching", headline=f"{plan_a['route_name']}번 기다리는 중 · 아직 도착 예정 없음",
                                bus_eta=None, notify_at=None, arrive_at=None)
            print(f"[{hhmm(now)}] {plan_a['label']} · 목표 {plan_a['route_name']}번 "
                  f"{f'{cand.eta_min:.1f}분 뒤' if cand else '없음'} | 정류장 전체: {seen}", flush=True)
            jumped = None if msg_id else planner.pick_target(
                [x for x in arrivals if 0 < x.eta_min <= plan_a["walk_to_stop_min"] and x.status != "SCHEDULE"], plan_a["route_name"], 0)
            if jumped and not warned_jump:
                # 왜: 예측이 멈춰 있다 한꺼번에 당겨지면(11-25 154번 15.3분 → 2.2분 [실행]) 알림 시각을 건너뛴다.
                #     아무 말 없이 놓치게 두지 말고, 이번 차가 어렵다는 것과 대안을 바로 알린다.
                warned_jump = True
                j_eta = now + timedelta(minutes=jumped.eta_min)
                bot.send(f"⚠ 예측이 갑자기 당겨졌어요: {jumped.route}번 {hhmm(j_eta)} 도착 "
                         f"(걸어서 {plan_a['walk_to_stop_min']}분이라 이번 차는 어려워요)\n"
                         + miss_message(now, arrive_by, plan_a, plan_b, [],
                                        refine(fetch(plan_b) or [], plan_b, now, memory_b, model) if plan_b else [],
                                        j_eta, train_of(now, sch)).replace("혹시 놓치셨나요?\n", ""))
            if not cand:  # 회차지 대기 중이면 응답에 없다 → 1분마다 다시 본다
                if r := handle(wait(60), datetime.now(), target_eta):
                    return r
                continue
            eta = now + timedelta(minutes=cand.eta_min)
            early = 1.5 if cand.status in planner.WAITING_STATES else 0  # 예측이 불안하면 일찍
            _, _, notify_at = planner.departure_window(eta, plan_a["walk_to_stop_min"], early)
            # 왜 max?  조회 간격 때문에 알림 시각이 지나서 보내게 되면, 지난 시각이 아니라 보내는 시각을 적는다
            text = departure_text(plan_a, cand, eta, max(now, notify_at), planner.arrival_at_destination(eta, plan_a))
            if not prepared and msg_id is None and notify_at - timedelta(minutes=10) <= now < notify_at:
                # 기획의 2단계 알림: 10분 전 "슬슬 준비" (버튼 없음)
                prepared = True
                bot.send(f"⏰ {hhmm(notify_at)}쯤 출발이에요 · 슬슬 준비하세요\n"
                         f"{plan_a['label']} · {cand.route}번 {hhmm(eta)} 도착 예정")
            if msg_id is None and now >= notify_at:
                target_eta, msg_id = eta, bot.send(text, buttons=True)
            elif msg_id is not None and planner.should_update_alert(target_eta, eta):
                bot.edit(msg_id, text)
                target_eta = eta
            go = msg_id is not None
            webstate.update(phase="go" if go else ("prepare" if prepared else "watching"),
                            headline="🔔 지금 출발하세요" if go else
                            (f"⏰ {hhmm(notify_at)}쯤 출발 · 슬슬 준비하세요" if prepared else f"{hhmm(notify_at)}쯤 출발 예정"),
                            route=cand.route, bus_eta=hhmm(eta), notify_at=hhmm(max(now, notify_at) if go else notify_at),
                            arrive_at=hhmm(planner.arrival_at_destination(eta, plan_a)), buttons=go)
            if r := handle(wait(planner.poll_interval_sec(cand.eta_min, cand.status)), datetime.now(), target_eta or eta):
                return r

    if args_now:
        run_session(datetime.now() + timedelta(hours=3))
        return
    while True:  # 요일 반복: 다음 조회 구간까지 기다렸다가 하루치 실행
        nxt = planner.next_session(datetime.now(), sch.get("days", []), sch["arrive_by"],
                                   sch.get("watch_from_min", 60), sch.get("grace_min", 30))
        if not nxt:
            raise SystemExit("설정의 days에 맞는 요일이 없어요")
        start_t, end_t = nxt
        if datetime.now() < start_t:
            print(f"다음 조회: {start_t:%m-%d(%a) %H:%M} ~ {end_t:%H:%M} (도착 목표 {sch['arrive_by']}) · 기다리는 중", flush=True)
            day = "월화수목금토일"[start_t.weekday()]
            webstate.update(phase="idle", headline=f"다음 조회 {start_t:%m-%d}({day}) {start_t:%H:%M}부터",
                            next_session=f"{start_t:%m-%d}({day}) {start_t:%H:%M}~{end_t:%H:%M}", buttons=False,
                            plan=plan_a["label"], schedule=sch.get("name", ""), arrive_by=sch["arrive_by"])
            while datetime.now() < start_t:
                time.sleep(min(300, max(1, (start_t - datetime.now()).total_seconds())))
        outcome = run_session(end_t)
        if outcome in ("boarded", "missed", "walked"):
            # 왜: 탔거나 놓침 안내를 이미 보냈는데 조회 구간이 남았다고 다시 시작하면,
            #     같은 날 다음 버스로 "지금 출발하세요"가 또 온다(12-01 점검에서 발견). 오늘은 여기서 끝.
            print(f"[{hhmm(datetime.now())}] 오늘 일정 끝({dict(boarded='탑승', missed='놓침 안내', walked='도보 출발').get(outcome)}) → {hhmm(end_t)} 이후 다음 일정", flush=True)
            while datetime.now() < end_t:
                time.sleep(min(300, max(1, (end_t - datetime.now()).total_seconds())))
        time.sleep(60)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true", help="가짜 응답 + 화면 출력만")
    ap.add_argument("--once", action="store_true", help="한 번만 실행")
    ap.add_argument("--now", action="store_true", help="요일·시각과 상관없이 지금 바로 한 번 조회 (시험용)")
    a = ap.parse_args()
    run_mock_once() if a.mock else run_live(a.now)

"""출발 시각·조회 간격·놓침 판단·A/B안 판단 — 순수 함수만 모은 곳.

왜 순수 함수로만?  API·텔레그램 없이 단위 테스트로 규칙(기획서 '실시간 조회 규칙')을 바로 확인하려고.
시각은 datetime, 길이는 분(float)으로 통일한다.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

# 예측을 믿기 어려운 상태. TAGO 응답에는 상태 필드가 없고, 회차지 대기 차는 응답에 아예 안 나온다 [실행].
# → 그 구간은 시간표(next_from_timetable)로 계획. 상태 값이 생기면 여기에 추가.
WAITING_STATES = {"WAIT", "회차대기", "출발대기", "STALE"}
STALE_LIMIT_MIN = 5  # 같은 예측이 이만큼 이상 그대로면 'STALE'(예측 불안정)


@dataclass
class Arrival:
    """정류장 도착 예정 버스 1대. API 응답 모양과 무관하게 이 형태로 바꿔 쓴다."""
    route: str
    eta_min: float
    plate: str              # 차량 번호. TAGO에는 없어서 노선 ID로 대신 채운다
    status: str = "RUN"
    stops_left: int = 0     # 남은 정류장 수 (TAGO arrprevstationcnt)


@dataclass
class Seen:
    """어떤 버스의 예측값을 처음 본 시각. 같은 값이 반복되는 동안 유지한다."""
    raw_min: float
    since: datetime


def corrected_eta(raw_min: float, now: datetime, seen, eps: float = 0.05):
    """같은 예측이 연속으로 오면 흐른 시간만큼 빼서 쓴다 (예측 → 보정, 상태 추정의 기본 구조).

    반환: (보정된 남은 분, 값이 멈춰 있던 분, 갱신된 Seen)
    왜: BIS가 정류장 통과 때만 다시 계산하면 그 사이엔 숫자가 멈춰 있다 (11-25 19:37·19:40 둘 다 26.4분 [실행]).
        그대로 믿으면 알림이 늦어진다 → 실제로는 시간이 흐른 만큼 버스가 가까워졌다고 본다.
    """
    if seen is not None and abs(raw_min - seen.raw_min) <= eps:
        stale = (now - seen.since).total_seconds() / 60
        return max(0.0, raw_min - stale), stale, seen
    return raw_min, 0.0, Seen(raw_min, now)  # 새 측정 → 그대로 믿고 기준 시각 갱신


def correct_arrivals(arrivals: list, now: datetime, memory: dict) -> list:
    """응답 전체에 corrected_eta 적용. memory는 (노선, 같은 노선 안 순번) → Seen, 호출 사이에 유지.

    값이 STALE_LIMIT_MIN 이상 멈춰 있으면 status='STALE' → 1분마다 조회, 알림 1.5분 앞당김.
    """
    out, rank, new_mem = [], {}, {}
    for a in sorted(arrivals, key=lambda x: (x.route, x.eta_min)):
        k = (a.route, rank.setdefault(a.route, 0))
        rank[a.route] += 1
        eta, stale, new_mem[k] = corrected_eta(a.eta_min, now, memory.get(k))
        out.append(Arrival(a.route, eta, a.plate, "STALE" if stale >= STALE_LIMIT_MIN else a.status, a.stops_left))
    memory.clear()
    memory.update(new_mem)
    return out


def departure_window(bus_eta: datetime, walk_min: float, early_min: float = 0):
    """집에서 나갈 수 있는 구간 [T−W−5, T−W−1]과 알림 시각(가운데).

    왜: 정류장 대기를 1~5분으로 묶는 게 서비스의 약속. 예측이 불안정하면 early_min만큼 당긴다.
    """
    start = bus_eta - timedelta(minutes=walk_min + 5 + early_min)
    end = bus_eta - timedelta(minutes=walk_min + 1 + early_min)
    return start, end, start + (end - start) / 2


def poll_interval_sec(eta_min: float, status: str = "RUN") -> int:
    """다음 조회까지 기다릴 초.

    왜: 멀리 있을 땐 결과가 오래 유효하니 드물게, 가까울수록 자주 → 호출량(등교 1회 약 25~35회)을 아낀다.
    """
    if status in WAITING_STATES:
        return 60
    if eta_min >= 15:
        return 180
    if eta_min >= 5:
        return 60
    return 30


def should_update_alert(prev_eta: datetime, new_eta: datetime, threshold_min: float = 2) -> bool:
    """도착 예정이 2분 이상 바뀔 때만 알림을 고친다.

    왜: 1분 단위로 흔들리는 예측마다 알림이 바뀌면 사용자가 알림을 무시하게 된다.
    """
    return abs((new_eta - prev_eta).total_seconds()) >= threshold_min * 60


def bus_passed(target_eta: datetime, arrivals: list, route: str, now: datetime,
               tol_min: float = 3) -> bool:
    """알림 때 기억한 도착 예정 시각 근처의 해당 노선 버스가 목록에서 사라지면 '지나감'.

    왜 시각으로?  TAGO에는 차량 번호가 없다. 같은 노선이라도 다음 차는 도착 예정이 크게 다르니
    '기억한 시각 ±tol_min 안에 오는 차가 아직 있나'로 같은 버스인지 가린다.
    왜 도착 1분 전까지는 False?  정류장 직전에서 신호가 잠깐 끊겨 목록에서 빠지는 오판을 줄이려고.
    """
    if now < target_eta - timedelta(minutes=1):
        return False
    for a in arrivals:
        if a.route == route and abs((now + timedelta(minutes=a.eta_min) - target_eta).total_seconds()) <= tol_min * 60:
            return False
    return True


def next_from_timetable(after: datetime, times: list, offset_min: float = 0):
    """시간표('HH:MM' 목록)에서 after 이후 첫 차의 이 정류장 도착 시각. 없으면 None.

    왜: 999번처럼 회차지에서 출발 전인 차는 실시간 응답에 없다 → 그동안은 시간표로 계획한다.
    offset_min: 시간표 기준 정류장(교통대 회차지 출발)에서 실제 탑승 정류장까지 걸리는 분.
    """
    for hm in times:
        h, m = map(int, hm.split(":"))
        t = after.replace(hour=h, minute=m, second=0, microsecond=0) + timedelta(minutes=offset_min)
        if t > after:
            return t
    return None


# TAGO가 늦게 예측하는 정도(분). 11-25 실측: 남은 15분 이상일 때 5~10분 늦게 [실행] → 기록이 없을 때의 기본값.
DEFAULT_BIAS = [(15, 999, 5.0)]


def apply_bias(arrivals: list, bias: dict = None) -> list:
    """노선·남은 시간 구간별로 TAGO의 평균 편향을 뺀다 (기록으로 학습, analyze.py → logs/model.json).

    bias: {노선: [[구간 시작, 끝, 평균 오차(+는 늦게 예측)], …]}. 그 노선 기록이 없으면 DEFAULT_BIAS.
    왜: 시간표가 없는 노선도 '평소 얼마나 틀리는지'로 보정한다. 시간표 차(SCHEDULE)는 손대지 않는다.
    """
    out = []
    for a in arrivals:
        if a.status == "SCHEDULE":
            out.append(a)
            continue
        rows = (bias or {}).get(a.route) or DEFAULT_BIAS
        # 늦게 예측(+)한 만큼만 뺀다. 왜: 일찍 예측(−)은 조금 더 기다릴 뿐이지만, 그걸 '고쳐서' 늦추면 놓친다.
        #     11-30 기록: 154번 15~30분 구간 −4.3분(일찍), 11-25엔 +10분(늦게) — 방향이 날마다 달랐다 [실행]
        b = max(0.0, next((m for lo, hi, m in rows if lo <= a.eta_min < hi), 0.0))
        out.append(Arrival(a.route, max(0.0, a.eta_min - b), a.plate, a.status, a.stops_left))
    return out


def realtime_weight(eta_min: float) -> float:
    """실시간을 얼마나 믿을지. 왜: 11-25 실측에서 TAGO는 멀리선 5~10분 틀리고 가까우면 정확했다 [실행]."""
    if eta_min >= 15:
        return 0.3
    if eta_min >= 5:
        return 0.7
    return 1.0


def fuse_with_timetable(arrivals: list, now: datetime, route: str, times: list, offset_min: float = 0,
                        horizon_min: float = 40, match_min: float = 10) -> list:
    """시간표(예측 모델)와 실시간(측정)을 섞는다 — 센서 융합의 가장 단순한 형태.

    - 시간표 차와 실시간 차가 match_min 안이면 같은 차로 보고 가중 평균.
      둘이 5분 넘게 다르면 이른 쪽(놓치는 것보다 기다리는 게 낫다).
    - 실시간에 없는 시간표 차(999번은 회차지 출발 전엔 응답에 없음 [실행])는 status='SCHEDULE'로 추가.
    """
    out = [a for a in arrivals if a.route != route]
    rts = sorted((a for a in arrivals if a.route == route), key=lambda a: a.eta_min)
    used = set()
    t = now
    while times and (t := next_from_timetable(t, times, offset_min)) and (t - now).total_seconds() <= horizon_min * 60:
        tt = (t - now).total_seconds() / 60
        near = [i for i, a in enumerate(rts) if i not in used and abs(a.eta_min - tt) <= match_min]
        if near:
            i = min(near, key=lambda i: abs(rts[i].eta_min - tt))
            used.add(i)
            rt = rts[i].eta_min
            w = realtime_weight(rt)
            eta = min(rt, tt) if abs(rt - tt) > 5 and w < 1 else w * rt + (1 - w) * tt
            out.append(Arrival(route, eta, rts[i].plate, rts[i].status, rts[i].stops_left))
        else:
            out.append(Arrival(route, tt, "", "SCHEDULE"))
    out += [a for i, a in enumerate(rts) if i not in used]
    return out


def pick_target(arrivals: list, route, walk_min: float):
    """걸어가서 탈 수 있는(도착 예정 > 도보 시간) 해당 노선의 가장 빠른 버스.

    route: 노선 번호 하나('999') 또는 여러 개(['112', '159']) — B안은 여러 노선 중 먼저 오는 차.
    왜: 이미 걸어가도 못 타는 버스를 목표로 잡으면 '지금 출발'이 거짓 알림이 된다.
    """
    routes = {route} if isinstance(route, str) else set(route)
    cands = sorted((a for a in arrivals if a.route in routes and a.eta_min > walk_min),
                   key=lambda a: a.eta_min)
    return cands[0] if cands else None


def arrival_at_destination(bus_eta: datetime, plan: dict) -> datetime:
    """버스 도착 시각 → 목적지 도착 예상 시각.

    왜: '제때 도착하나'를 A·B안 같은 기준으로 비교하려면 끝까지 더해야 한다.
    """
    rest = plan["ride_min"] + plan["after_bus_min"] + plan["transfer_margin_min"] + plan["rest_min"]
    return bus_eta + timedelta(minutes=rest)


def choose_after_miss(arrive_by: datetime, a_next_arrival: datetime, b_arrival):
    """A안 첫 버스를 놓쳤을 때 판단 (기획서 'A안·B안 규칙' 1~3).

    반환: (안 이름, 이유 한 줄). b_arrival이 None이면 B안 미등록.
    왜: 선호안(A)을 존중하되, A로는 늦고 B로 제때 갈 수 있을 때만 바꾼다.
    """
    if a_next_arrival <= arrive_by:
        return "A", "A안 다음 버스로도 제시간 도착"
    if b_arrival is not None and b_arrival <= arrive_by:
        late = _late_min(a_next_arrival, arrive_by)
        return "B", f"A안은 {late}분 늦어서 B안으로 바꿨어요"
    if b_arrival is None or a_next_arrival <= b_arrival:
        return "A", f"{_late_min(a_next_arrival, arrive_by)}분 늦을 수 있어요"
    return "B", f"{_late_min(b_arrival, arrive_by)}분 늦을 수 있어요 (B안이 더 빠름)"


def _late_min(t: datetime, arrive_by: datetime) -> int:
    """늦는 분(올림). 왜: '1분 미만 늦음'을 0분이라 말하지 않으려고."""
    sec = (t - arrive_by).total_seconds()
    return max(0, int(-(-sec // 60)))


DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def session_window(day: datetime, arrive_by_hm: str, watch_from_min: float = 60, grace_min: float = 30):
    """그날의 조회 구간 (시작, 끝). 왜: 도착 목표 시각 주변만 조회해야 API 호출과 노트북 전원을 아낀다.

    시작 = 도착 목표 − watch_from_min, 끝 = 도착 목표 + grace_min (그때까지 판단이 안 끝나면 접는다).
    """
    h, m = map(int, arrive_by_hm.split(":"))
    target = day.replace(hour=h, minute=m, second=0, microsecond=0)
    return target - timedelta(minutes=watch_from_min), target + timedelta(minutes=grace_min)


def next_session(now: datetime, days: list, arrive_by_hm: str, watch_from_min: float = 60, grace_min: float = 30):
    """지금 이후(지금 진행 중인 것 포함) 첫 조회 구간. days: ['mon', …]. 비어 있으면 매일.

    왜: 한 번 등록한 통학은 요일마다 알아서 켜져야 한다 (기획 '반복 일정은 매주 자동').
    """
    allowed = {d.lower()[:3] for d in days} if days else set(DAY_KEYS)
    for add in range(8):
        day = now + timedelta(days=add)
        if DAY_KEYS[day.weekday()] not in allowed:
            continue
        start, end = session_window(day, arrive_by_hm, watch_from_min, grace_min)
        if end > now:
            return start, end
    return None


def walk_departure(arrive_by: datetime, walk_min: float, margin_min: float = 3, prep_min: float = 10):
    """버스 없이 걸어서만 가는 길: (준비 알림 시각, 출발 시각).

    출발 = 도착 목표 − 도보 − 여유. 왜 여유?  신호·엘리베이터 같은 작은 지연에도 늦지 않게.
    """
    leave = arrive_by - timedelta(minutes=walk_min + margin_min)
    return leave - timedelta(minutes=prep_min), leave

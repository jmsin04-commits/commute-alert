"""출발 시각·조회 간격·놓침 판단·A/B안 판단 — 순수 함수만 모은 곳.

왜 순수 함수로만?  API·텔레그램 없이 단위 테스트로 규칙(기획서 '실시간 조회 규칙')을 바로 확인하려고.
시각은 datetime, 길이는 분(float)으로 통일한다.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

WAITING_STATES = {"WAIT", "회차대기", "출발대기"}  # 예측을 믿기 어려운 상태. 실제 API 값은 확인 필요


@dataclass
class Arrival:
    """정류장 도착 예정 버스 1대. API 응답 모양과 무관하게 이 형태로 바꿔 쓴다."""
    route: str
    eta_min: float
    plate: str
    status: str = "RUN"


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


def bus_passed(target_plate: str, arrivals: list, route: str) -> bool:
    """알림 때 기억한 차량이 해당 노선 도착 예정 목록에서 사라지면 '지나감'.

    왜: 도착 시간만 보면 다음 차와 헷갈린다. 차량 번호로 같은 버스를 추적한다.
    """
    plates = {a.plate for a in arrivals if a.route == route and a.plate}
    return target_plate not in plates


def pick_target(arrivals: list, route: str, walk_min: float):
    """걸어가서 탈 수 있는(도착 예정 > 도보 시간) 해당 노선의 가장 빠른 버스.

    왜: 이미 걸어가도 못 타는 버스를 목표로 잡으면 '지금 출발'이 거짓 알림이 된다.
    """
    cands = sorted((a for a in arrivals if a.route == route and a.eta_min > walk_min),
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

"""경기도 버스 도착 정보 조회 + 응답 파싱.

⚠ 오퍼레이션 주소·필드 이름은 아직 공식 문서로 확인하지 못했다 (README '확인 필요' 1~3).
   API 키를 받으면 실제 응답 1개를 samples/에 저장하고 parse_arrivals()만 맞추면 된다.
"""
import json
import urllib.parse
import urllib.request

from planner import Arrival

# TODO 확인 필요: 공공데이터포털 '경기도_버스도착정보 조회' 상세 페이지의 요청 주소
BASE_URL = "https://apis.data.go.kr/6410000/busarrivalservice/v2/getBusArrivalListv2"


def fetch_raw(station_id: str, service_key: str, timeout: float = 5) -> dict:
    """정류소 하나의 도착 예정 목록 원본(JSON).

    왜 표준 라이브러리만?  WSL에 패키지 설치 없이 바로 돌리려고.
    """
    q = urllib.parse.urlencode({"serviceKey": service_key, "stationId": station_id, "format": "json"})
    with urllib.request.urlopen(f"{BASE_URL}?{q}", timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def load_mock(path: str) -> dict:
    """samples/의 가짜 응답. 왜: 키 없이도 전체 흐름을 시험하려고."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def parse_arrivals(raw: dict) -> list:
    """원본 → Arrival 목록. 버스 2대분(1·2번째 도착 예정)을 펼친다.

    왜 펼치나: 놓침 판단은 '다음 차'까지 차량 번호로 봐야 해서.
    필드 이름(predictTime1, plateNo1, flag)은 TODO 확인 필요.
    """
    body = raw.get("response", {}).get("msgBody", {}) or {}
    items = body.get("busArrivalList", []) or []
    if isinstance(items, dict):  # 1건이면 리스트가 아니라 객체로 오는 API가 많다 (확인 필요)
        items = [items]
    out = []
    for it in items:
        route = str(it.get("routeName", ""))
        status = str(it.get("flag", "RUN"))
        for i in (1, 2):
            eta = it.get(f"predictTime{i}")
            if eta in (None, ""):
                continue
            out.append(Arrival(route=route, eta_min=float(eta),
                               plate=str(it.get(f"plateNo{i}", "")), status=status))
    return out

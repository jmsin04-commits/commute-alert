"""국토교통부 TAGO 버스도착정보 조회 + 응답 파싱 (충주, cityCode 33020).

2026-11-25 실제 응답으로 확인 [실행]:
- 오퍼레이션: 정류소별 도착예정정보 목록 (getSttnAcctoArvlPrearngeInfoList)
- 필드: arrtime(초), arrprevstationcnt, routeid, routeno(숫자), nodeid, vehicletp
- 차량 번호·운행 상태 필드는 없음 → 놓침 판단은 '도착 예정이 사라졌는지'로 (planner.bus_passed)
- items 모양 3가지: 여러 건 → {"item": [...]}, 1건 → {"item": {...}}, 0건 → ""
"""
import json
import urllib.parse
import urllib.request

from planner import Arrival

BASE_URL = "https://apis.data.go.kr/1613000/ArvlInfoInqireService/getSttnAcctoArvlPrearngeInfoList"
CITY_CODE = "33020"  # 충주 (getCtyCodeList로 확인)


def fetch_raw(node_id: str, service_key: str, city_code: str = CITY_CODE, timeout: float = 5) -> dict:
    """정류소 하나의 도착 예정 목록 원본(JSON).

    왜 '특정노선' 오퍼레이션 대신 목록?  999번은 노선 ID가 2개(터미널행 378 / 차고지행 379)라
    한 번에 받아서 노선 번호로 거르는 편이 호출이 적다.
    왜 표준 라이브러리만?  WSL에 패키지 설치 없이 바로 돌리려고.
    """
    q = urllib.parse.urlencode({"serviceKey": service_key, "cityCode": city_code, "nodeId": node_id,
                                "_type": "json", "numOfRows": 50})
    with urllib.request.urlopen(f"{BASE_URL}?{q}", timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


STATION_URL = "https://apis.data.go.kr/1613000/BusSttnInfoInqireService/getSttnNoList"


def node_id_from_no(station_no: str, service_key: str, city_code: str = CITY_CODE) -> str:
    """카카오맵에 보이는 정류장 번호(예: 43076) → TAGO 정류소 ID(예: CHB272043076).

    왜: 사용자가 CHB272… 같은 내부 ID를 몰라도 되게. 정류소정보 API(getSttnNoList)로 찾고,
    API가 실패하면 충주 규칙(CHB272 + 0 + 번호, 11-25 확인 [실행])으로 대신한다.
    """
    try:
        q = urllib.parse.urlencode({"serviceKey": service_key, "cityCode": city_code,
                                    "nodeNo": station_no, "_type": "json"})
        with urllib.request.urlopen(f"{STATION_URL}?{q}", timeout=10) as r:
            for it in _items(json.loads(r.read().decode("utf-8"))):
                if str(it.get("nodeno")) == str(station_no):
                    return str(it["nodeid"])
    except (OSError, ValueError, KeyError):
        pass
    return f"CHB272{int(station_no):06d}"


def load_mock(path) -> dict:
    """samples/의 응답 파일. 왜: 키 없이도 전체 흐름을 시험하려고."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class BadResponse(ValueError):
    """예상과 다른 모양의 응답 (11-25 20:18 실제 발생 [실행]: response/body 자리에 문자열)."""


def _items(raw: dict) -> list:
    """items의 3가지 모양(목록 / 객체 1개 / 빈 문자열)을 항상 목록으로. 모양이 다르면 BadResponse."""
    resp = raw.get("response") if isinstance(raw, dict) else None
    body = resp.get("body") if isinstance(resp, dict) else None
    if not isinstance(body, dict):
        raise BadResponse(json.dumps(raw, ensure_ascii=False)[:500])
    items = body.get("items") or {}
    items = items.get("item", []) if isinstance(items, dict) else []
    return [items] if isinstance(items, dict) else list(items)


def parse_arrivals(raw: dict) -> list:
    """원본 → Arrival 목록 (버스 1대 = 1건)."""
    out = []
    for it in _items(raw):
        sec = it.get("arrtime")
        if sec in (None, ""):
            continue
        out.append(Arrival(route=str(it.get("routeno", "")), eta_min=float(sec) / 60,
                           plate=str(it.get("routeid", "")),  # 차량 번호가 없어 노선 ID를 대신 기록
                           stops_left=int(it.get("arrprevstationcnt") or 0)))
    return out


def _norm(s: str) -> str:
    return "".join(str(s).split())


def find_stations(name: str, service_key: str, city_code: str = CITY_CODE) -> list:
    """정류장 이름(일부만 써도 됨) → 후보 목록 [{"nodeid", "nodeno", "nodenm"}].

    왜: 카카오맵 캡처에는 정류장 이름만 보인다. 번호를 몰라도 이름으로 설정하게.
    정류소정보 API(getSttnNoList)의 nodeNm 검색을 쓴다.
    """
    q = urllib.parse.urlencode({"serviceKey": service_key, "cityCode": city_code, "nodeNm": name,
                                "_type": "json", "numOfRows": 100})
    with urllib.request.urlopen(f"{STATION_URL}?{q}", timeout=10) as r:
        raw = json.loads(r.read().decode("utf-8"))
    return [{"nodeid": str(it.get("nodeid", "")), "nodeno": str(it.get("nodeno", "")),
             "nodenm": str(it.get("nodenm", ""))} for it in _items(raw)]


def choose_station(cands: list, name: str):
    """후보 중 하나로 확정되면 그 후보, 아니면 None.

    이름이 정확히 같은 후보가 1개면 그것. 같은 이름이 2개 이상이면(길 건너편 정류장) 고를 수 없다 → None.
    정확히 같은 게 없고 이름이 들어간 후보가 1개뿐이면 그것.
    """
    exact = [c for c in cands if _norm(c["nodenm"]) == _norm(name)]
    if len(exact) == 1:
        return exact[0]
    if not exact:
        part = [c for c in cands if _norm(name) in _norm(c["nodenm"])]
        if len(part) == 1:
            return part[0]
    return None


def resolve_plan(plan: dict, service_key: str) -> None:
    """설정의 정류장(번호 또는 이름)을 TAGO 정류소 ID로. plan에 station_no·node_id를 채운다.

    이름이 여러 정류장과 맞으면 후보를 보여 주고 멈춘다 → 설정에 station_no를 적어 고르게.
    """
    if not plan or plan.get("node_id"):
        return
    if not plan.get("station_no") and plan.get("station_name"):
        cands = find_stations(plan["station_name"], service_key)
        pick = choose_station(cands, plan["station_name"])
        if not pick:
            lines = "\n".join(f"  {c['nodeno']}  {c['nodenm']}" for c in cands) or "  (검색 결과 없음)"
            raise SystemExit(f"'{plan['station_name']}' 정류장을 하나로 정할 수 없어요. 후보:\n{lines}\n"
                             "config.json의 이 안에 \"station_no\": \"번호\"를 적어 고르세요 (카카오맵 정류장 화면의 번호).")
        plan["station_no"], plan["node_id"] = pick["nodeno"], pick["nodeid"]
        return
    if plan.get("station_no"):
        plan["node_id"] = node_id_from_no(plan["station_no"], service_key)


if __name__ == "__main__":  # python3 bus_api.py 체육관  → 이름으로 정류장 번호 찾기
    import os
    import sys
    key = os.environ.get("TAGO_KEY") or sys.exit("환경변수 TAGO_KEY를 먼저 설정하세요")
    word = " ".join(sys.argv[1:]) or sys.exit("사용법: python3 bus_api.py 정류장이름")
    for c in find_stations(word, key):
        print(c["nodeno"], c["nodenm"], c["nodeid"])

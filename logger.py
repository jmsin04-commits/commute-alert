"""자동 기록기 — 정류장 도착 예측을 1분마다 CSV로 쌓는다 (운행 시간에만).

  python3 logger.py                 # config의 A·B안 정류장, 06:30~22:30만 조회
  python3 analyze.py                # 쌓인 기록 → 실제 통과 시각·TAGO 오차 요약

왜: 손으로 적지 않아도 '예측 vs 실제'가 쌓여서 정류장 시간표와 오차 보정의 재료가 된다.
호출량: 정류장 2곳 × 1분 × 16시간 ≈ 하루 1,920회 (한도 10,000).
"""
import csv
import os
import time
from datetime import datetime
from pathlib import Path

import bus_api
from main import load_config

HERE = Path(__file__).parent
ACTIVE = ("06:30", "22:30")  # 첫차 전·막차 뒤 새벽엔 버스가 없으니 조회 안 함


def active(now: datetime) -> bool:
    return ACTIVE[0] <= now.strftime("%H:%M") < ACTIVE[1]


def main():
    key = os.environ.get("TAGO_KEY") or exit("환경변수 TAGO_KEY를 먼저 설정하세요")
    plans = load_config()["schedules"][0]["plans"].values()
    stops = {}
    for p in plans:
        bus_api.resolve_plan(p, key)  # 번호 또는 이름 → 정류소 ID
        if p.get("node_id"):
            stops[p["station_no"]] = p["node_id"]
    print("기록할 정류장:", stops, flush=True)
    (HERE / "logs").mkdir(exist_ok=True)
    while True:
        now = datetime.now()
        if not active(now):
            time.sleep(300)
            continue
        path = HERE / f"logs/arrivals-{now:%Y%m%d}.csv"
        new = not path.exists()
        rows = 0
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "station_no", "route", "route_id", "eta_min", "stops_left"])
            for no, node in stops.items():
                try:
                    for a in bus_api.parse_arrivals(bus_api.fetch_raw(node, key, timeout=10)):
                        w.writerow([now.isoformat(timespec="seconds"), no, a.route, a.plate,
                                    f"{a.eta_min:.2f}", a.stops_left])
                        rows += 1
                except (OSError, ValueError) as e:
                    print(f"[{now:%H:%M}] {no} 조회 실패: {type(e).__name__}", flush=True)
                    if isinstance(e, bus_api.BadResponse):  # 무슨 응답이었는지 남겨 둔다
                        with open(HERE / "logs/bad_responses.txt", "a", encoding="utf-8") as bf:
                            bf.write(f"{now.isoformat(timespec='seconds')} {no} {e}\n")
        print(f"[{now:%H:%M}] {rows}건 기록", flush=True)
        time.sleep(max(1, 60 - (datetime.now() - now).total_seconds()))


if __name__ == "__main__":
    main()

"""logger.py가 쌓은 기록 → 실제 통과 시각(= 우리 정류장 시간표)과 TAGO 예측 오차 요약.

  python3 analyze.py               # logs/arrivals-*.csv 전부
  python3 analyze.py 20261130      # 그 날짜만

통과 판정: 3분 이내로 오던 차가 다음 조회에서 사라지면, 그 사이에 통과한 것으로 본다(마지막 예측 시각 사용).
오차 = (예측 도착 시각 − 실제 통과 시각). +면 TAGO가 늦게 예측(=믿으면 놓칠 위험), −면 일찍 예측.
"""
import csv
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).parent
BUCKETS = [(0, 5), (5, 10), (10, 15), (15, 30), (30, 99)]  # 통과까지 남은 실제 분


def load(day: str = ""):
    by_key = defaultdict(lambda: defaultdict(list))  # (정류장, 노선) → 조회 시각 → [남은 분]
    polls = defaultdict(set)                          # 정류장 → 조회 시각들
    for path in sorted((HERE / "logs").glob(f"arrivals-{day}*.csv")):
        with open(path, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                t = datetime.fromisoformat(r["time"])
                polls[r["station_no"]].add(t)
                by_key[(r["station_no"], r["route"])][t].append(float(r["eta_min"]))
    return by_key, polls


def passages(series: dict, poll_times: list):
    """조회 시각 순서대로 보며 '가까이 오던 차가 사라진' 순간을 통과로 기록."""
    out = []
    for prev, cur in zip(poll_times, poll_times[1:]):
        if (cur - prev).total_seconds() > 300:  # 기록이 끊긴 구간은 판단 안 함
            continue
        near = [e for e in series.get(prev, []) if e <= 3]
        if near and not any(e <= min(near) + 1.5 for e in series.get(cur, [])):
            out.append(prev + timedelta(minutes=min(near)))
    return out


def main(day: str = ""):
    by_key, polls = load(day)
    if not by_key:
        exit("logs/에 기록이 없어요. 먼저 python3 logger.py를 돌리세요.")
    err = defaultdict(list)  # (노선, 구간) → 오차들
    print("## 실제 통과 시각 (정류장 시간표 후보)")
    for (stop, route), series in sorted(by_key.items()):
        pts = sorted(polls[stop])
        ps = passages(series, pts)
        if ps:
            print(f"- {stop} {route}번: " + ", ".join(p.strftime("%H:%M") for p in ps))
        for p in ps:  # 이 통과에 해당하는 이전 예측들(예측 도착이 ±12분 안)과 비교
            for t in pts:
                if t >= p or (p - t).total_seconds() > 40 * 60:
                    continue
                cands = [t + timedelta(minutes=e) for e in series.get(t, [])]
                cands = [c for c in cands if abs((c - p).total_seconds()) <= 12 * 60]
                if cands:
                    c = min(cands, key=lambda c: abs((c - p).total_seconds()))
                    left = (p - t).total_seconds() / 60
                    b = next(b for b in BUCKETS if b[0] <= left < b[1])
                    err[(route, b)].append((c - p).total_seconds() / 60)
    # main.py가 쓰는 보정값 저장: 노선별 구간 평균 편향(2건 이상) + 정류장별 통과 시각(= 학습 시간표)
    model = {"bias": defaultdict(list), "timetable": defaultdict(dict), "made": datetime.now().isoformat(timespec="seconds")}
    for (route, b), es in sorted(err.items()):
        if len(es) >= 2:
            model["bias"][route].append([b[0], b[1], round(sum(es) / len(es), 2)])
    for (stop, route), series in by_key.items():
        ps = passages(series, sorted(polls[stop]))
        if ps:
            model["timetable"][stop][route] = sorted({p.strftime("%H:%M") for p in ps})
    with open(HERE / "logs/model.json", "w", encoding="utf-8") as f:
        json.dump(model, f, ensure_ascii=False, indent=1)
    print("\n(logs/model.json 저장 → main.py가 다음 실행부터 사용)")
    print("\n## TAGO 예측 오차 (분, +는 늦게 예측)")
    print("| 노선 | 통과까지 | 건수 | 평균 | 평균 절대 |\n|---|---|---|---|---|")
    for (route, b), es in sorted(err.items()):
        print(f"| {route} | {b[0]}~{b[1]}분 | {len(es)} | {sum(es)/len(es):+.1f} | "
              f"{sum(abs(e) for e in es)/len(es):.1f} |")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")

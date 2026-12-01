"""기록으로 되돌려 시험: 같은 버스를 'TAGO 예측 그대로' vs '우리 보정'으로 보고 나갔다면 어땠을까.

  python3 backtest.py            # 도보 5분 기준
  python3 backtest.py 8          # 도보 8분 기준

방법 (logger.py 기록 + analyze.py의 실제 통과 시각):
- 버스 한 대마다, 통과 45분 전부터 1분 간격 기록을 시간 순서대로 본다(그때 알 수 있던 정보만 쓴다).
- 그 시점의 예측으로 출발 알림 시각(main.py와 같은 규칙: 정류장 대기 1~5분 구간의 가운데)이 되면 그때 나간다.
- 정류장 도착이 실제 통과보다 늦으면 '놓침', 아니면 '대기 = 통과 − 정류장 도착'.
- 우리 보정 = 멈춘 예측 보정 + 늦게 예측한 만큼만 빼기. 편향은 '다른 날' 기록으로 배운 값을 쓴다
  (같은 날 기록으로 배워서 같은 날을 시험하면 답을 미리 보는 셈이라서). 다른 날이 없으면 기본값.
한계: 실제 앱보다 조회가 촘촘하다(1분). 어느 예측이 이 버스인지는 통과 시각에 가장 가까운 것으로 고른다.
시간표 섞기는 빠져 있다(학습 시간표가 같은 기록에서 나오므로).
"""
import sys
from collections import defaultdict
from datetime import timedelta

import analyze
import planner

LOOKBACK_MIN = 45


def errors_by_route(by_key, polls, days):
    """주어진 날짜들의 기록만으로 노선·구간별 평균 오차(+는 늦게 예측) → planner.apply_bias 형식."""
    err = defaultdict(list)
    for (stop, route), series in by_key.items():
        pts = sorted(polls[stop])
        for p in analyze.passages(series, pts):
            if p.strftime("%Y%m%d") not in days:
                continue
            for t in pts:
                if t >= p or (p - t).total_seconds() > LOOKBACK_MIN * 60:
                    continue
                cands = [t + timedelta(minutes=e) for e in series.get(t, [])]
                cands = [c for c in cands if abs((c - p).total_seconds()) <= 12 * 60]
                if cands:
                    c = min(cands, key=lambda c: abs((c - p).total_seconds()))
                    left = (p - t).total_seconds() / 60
                    b = next(b for b in analyze.BUCKETS if b[0] <= left < b[1])
                    err[(route, b)].append((c - p).total_seconds() / 60)
    bias = defaultdict(list)
    for (route, b), es in err.items():
        if len(es) >= 2:
            bias[route].append([b[0], b[1], sum(es) / len(es)])
    return dict(bias)


def simulate(series, pts, p, route, walk, ours, bias):
    """버스 한 대: 반환 ('놓침'|'대기', 분) 또는 ('알림 없음', None)."""
    memory = {}
    for t in pts:
        if t >= p:
            break
        if (p - t).total_seconds() > LOOKBACK_MIN * 60:
            continue
        arr = [planner.Arrival(route, e, "") for e in series.get(t, [])]
        if ours:
            arr = planner.apply_bias(planner.correct_arrivals(arr, t, memory), bias)
        near = [a for a in arr if abs((t + timedelta(minutes=a.eta_min) - p).total_seconds()) <= 12 * 60]
        if not near:
            continue
        a = min(near, key=lambda a: abs((t + timedelta(minutes=a.eta_min) - p).total_seconds()))
        early = 1.5 if ours and a.status in planner.WAITING_STATES else 0
        _, _, notify = planner.departure_window(t + timedelta(minutes=a.eta_min), walk, early)
        if t >= notify:
            at_stop = t + timedelta(minutes=walk)
            gap = (p - at_stop).total_seconds() / 60
            return ("놓침", -gap) if gap < 0 else ("대기", gap)
    return ("알림 없음", None)


def summarize(name, results):
    n = len(results)
    if not n:
        print(f"| {name} | 0 | - | - | - | - |")
        return
    miss = sum(1 for r, _ in results if r != "대기")
    waits = [m for r, m in results if r == "대기"]
    ok = sum(1 for w in waits if w <= 5)
    tight = sum(1 for w in waits if w < 1)  # 1분도 안 남기고 도착 = 실제로는 놓칠 수 있음
    avg = sum(waits) / len(waits) if waits else 0
    print(f"| {name} | {n} | {miss} ({miss / n:.0%}) | {tight} | {avg:.1f}분 | {ok} ({ok / n:.0%}) |")


def main(walk: float = 5):
    by_key, polls = analyze.load("")
    if not by_key:
        exit("logs/에 기록이 없어요. 먼저 python3 logger.py를 돌리세요.")
    days = sorted({t.strftime("%Y%m%d") for ts in polls.values() for t in ts})
    raw, ours, detail = [], [], []
    for (stop, route), series in sorted(by_key.items()):
        pts = sorted(polls[stop])
        for p in analyze.passages(series, pts):
            day = p.strftime("%Y%m%d")
            others = [d for d in days if d != day]
            bias = errors_by_route(by_key, polls, set(others)) if others else None
            r1 = simulate(series, pts, p, route, walk, False, None)
            r2 = simulate(series, pts, p, route, walk, True, bias)
            raw.append(r1)
            ours.append(r2)
            detail.append((p, stop, route, r1, r2))
    print(f"## 되돌려 시험 (도보 {walk:g}분, 기록 {', '.join(days)}, 버스 {len(raw)}대)\n")
    print("| 방식 | 버스 | 놓침 | 아슬아슬(1분 미만) | 탄 버스의 평균 대기 | 대기 5분 이하 |\n|---|---|---|---|---|---|")
    summarize("TAGO 예측 그대로", raw)
    summarize("우리 보정", ours)
    print("\n## 버스별\n\n| 통과 | 노선 | TAGO 그대로 | 우리 보정 |\n|---|---|---|---|")
    fmt = lambda r: f"{r[0]} {r[1]:.1f}분" if r[1] is not None else r[0]  # noqa: E731
    for p, stop, route, r1, r2 in sorted(detail):
        print(f"| {p:%m-%d %H:%M} | {route} | {fmt(r1)} | {fmt(r2)} |")


if __name__ == "__main__":
    main(float(sys.argv[1]) if len(sys.argv) > 1 else 5)

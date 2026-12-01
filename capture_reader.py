"""카카오맵 대중교통 경로 캡처 → 정류장·버스 번호·도보/탑승 시간 (처음 기획의 '캡처 한 장으로 등록').

  python capture_reader.py 캡처.jpg      # 읽은 값을 보여 줌
  (설정 페이지의 [캡처로 채우기]도 이 파일을 쓴다)

OCR은 내 게임 번역기(game_translator.py)의 run_ocr을 가져왔다: EasyOCR, 작은 글씨 확대, 확신 낮은 조각 버림,
같은 줄끼리 묶기. 바뀐 점: 언어 ko+en, 한 줄 안의 조각은 띄어 쓴다(태그 '급행'과 '급행1'이 붙지 않게).
필요: pip install easyocr (처음 실행 때 한국어 모델을 내려받음). 키·인터넷 API 불필요.

글자 → 값 고르기(parse_lines)는 OCR 없이도 시험된다 (tests).
"""
import json
import re
import sys

OCR_MIN_CONFIDENCE = 0.15
ROUTE_TAGS = ("일반", "급행", "좌석", "마을", "간선", "지선", "직행", "광역")


def run_ocr(img, reader=None) -> list:
    """이미지(numpy 배열) → 줄 목록 (위→아래, 한 줄 안은 왼→오). game_translator.run_ocr에서 가져옴."""
    import numpy as np
    if reader is None:
        import easyocr
        reader = easyocr.Reader(["ko", "en"], gpu=False, verbose=False)
    h = img.shape[0]
    scale = 2.0 if h < 450 else 1.5 if h < 700 else 1.0
    if scale > 1.0:
        import cv2
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    results = reader.readtext(np.ascontiguousarray(img), detail=1, paragraph=False, text_threshold=0.6, low_text=0.3)
    boxes = []
    for box, txt, conf in results:
        txt = txt.strip()
        if not txt or conf < OCR_MIN_CONFIDENCE:
            continue
        ys, xs = [p[1] for p in box], [p[0] for p in box]
        boxes.append((min(ys), max(ys) - min(ys), min(xs), txt))
    if not boxes:
        return []
    boxes.sort(key=lambda b: b[0])
    lines, cur = [], [boxes[0]]
    for b in boxes[1:]:
        if abs(b[0] - cur[0][0]) < max(cur[0][1], b[1]) * 0.6:
            cur.append(b)
        else:
            lines.append(cur)
            cur = [b]
    lines.append(cur)
    return [" ".join(t for *_, t in sorted(line, key=lambda b: b[2])) for line in lines]


def read_image_bytes(data: bytes) -> list:
    import cv2
    import numpy as np
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("이미지를 열 수 없어요 (jpg·png만)")
    return run_ocr(img[:, :, ::-1])


def _strip_parens(s: str) -> str:
    """괄호 안(행선지 설명)을 지운다: '159(수월2-차고지(끝))' → '159'. 닫히지 않은 괄호는 끝까지."""
    out, depth = [], 0
    for ch in s:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


STOP_RE = re.compile(r"^(?P<name>[^\d\s][^\n]*?[)\w])\s+(?P<no>\d{5})$")
ROUTE_RE = re.compile(r"(?<![\d가-힣])(급행\s?\d+|\d{2,4})(?![\d분초대원])")
MINS_RE = re.compile(r"(\d+)\s*분")


def parse_lines(lines: list) -> dict:
    """OCR 줄 → {"station_name", "station_no", "routes", "walk", "ride", "after", "destination"}. 못 찾은 값은 빠진다.

    규칙(카카오맵 경로 화면 2종, 2026-12-01 캡처로 맞춤):
    - 정류장: '이름 5자리번호' 줄 (예: 한국교통대(농협.건너편) 43072) → 첫 번째 경로만 본다
    - 버스: 그 아래 '일반·급행…' 줄들의 번호(괄호 안 행선지, '4분', '외 45대'는 제외), '안내시작'·다음 정류장 전까지
    - 시간: 'N분 N분 N분'만 있는 막대 줄 = 도보·탑승·내린 뒤 도보. 없으면 '도보 … (16분)'
    - 도착지: 버스 줄 다음, 숫자 없는 첫 줄 (예: 충주역)
    """
    lines = [re.sub(r"\s+", " ", l).strip() for l in lines if l and l.strip()]
    out = {}
    start = next((i for i, l in enumerate(lines) if STOP_RE.match(l)), None)
    bar = None
    for l in lines[:start] if start is not None else lines:  # 정류장보다 위의 막대 = 이 경로의 시간
        toks = l.split()
        if 2 <= len(toks) <= 3 and all(re.fullmatch(r"\d+분", t) for t in toks):
            bar = [int(t[:-1]) for t in toks]
    if bar:
        out["walk"], out["ride"] = bar[0], bar[1]
        if len(bar) == 3:
            out["after"] = bar[2]
    walk = next((MINS_RE.search(l) for l in lines if l.startswith("도보") and MINS_RE.search(l)), None)
    if walk and "walk" not in out:
        out["walk"] = int(walk.group(1))
    if start is None:
        return out
    m = STOP_RE.match(lines[start])
    out["station_name"], out["station_no"] = m.group("name").strip(), m.group("no")
    routes = []
    for l in lines[start + 1:]:
        if "안내시작" in l or STOP_RE.match(l):
            break
        body = l
        for tag in ROUTE_TAGS:  # 앞의 종류 태그('급행', '일반') 떼기 → '급행 급행1'의 첫 '급행'은 번호가 아니다
            if body.startswith(tag + " "):
                body = body[len(tag) + 1:]
                break
        else:
            if routes and not re.search(r"\d", l) and len(l) <= 20 and not l.endswith((".", "요")):
                out.setdefault("destination", l)  # 안내 문구('버스가 자주 오지 않아요.')는 도착지가 아니다
                continue
            if not routes:
                continue
        for r in ROUTE_RE.findall(_strip_parens(body).replace("외", " 외 ")):
            r = r.replace(" ", "")
            if r not in routes:
                routes.append(r)
    if routes:
        out["routes"] = routes
    return out


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("사용법: python capture_reader.py 캡처.jpg")
    with open(sys.argv[1], "rb") as f:
        lines = read_image_bytes(f.read())
    print("OCR 줄:", *lines, sep="\n  ")
    print(json.dumps(parse_lines(lines), ensure_ascii=False, indent=1))

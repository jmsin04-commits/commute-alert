# 통학 출발 알림 — 데모 코드 초안

> 창업 프로젝트(수업용) 데모 · 2026-11-23 초안 · 파이썬 표준 라이브러리만 사용 · 기획서: 프로젝트 문서 `창업프로젝트/통학출발알림_기획서.md`

## 📌 한눈에 보기
| | |
|---|---|
| **한 줄** | 390번 실시간 도착에 맞춰 "지금 출발하세요"를 텔레그램으로 보내고, 버스가 지나가면 놓침을 추정해 다음 버스를 안내 |
| **지금 되는 것** | 규칙 함수 전부 + 단위 테스트 12개 통과 + 가짜 응답으로 알림 흐름 재현 (`--mock --once`) [실행] |
| **아직 안 되는 것** | 실제 API 호출 확인(키 없음), B안 경로, 카카오맵 캡처 → AI 경로 등록 |
| **가장 먼저 할 일** | 3절대로 키 발급 → 4절 "확인 필요" 1\~3 해결 |
| **어디서** | 💻 WSL 터미널 |

## 1. 구조
> **핵심:** 판단은 `planner.py`(순수 함수), 바깥과 통신은 `bus_api.py`·`telegram_bot.py`로 나눴다 → 규칙은 키 없이 테스트된다.

| 파일 | 하는 일 |
|---|---|
| `planner.py` | 출발 구간 [T−W−5, T−W−1]·알림 시각, 조회 간격(3분/1분/30초), 2분 규칙, 차량 번호로 지나감 판단, 놓친 뒤 A/B 판단 |
| `bus_api.py` | 경기도 버스 도착 조회, 응답 → `Arrival(노선, 남은 분, 차량 번호, 상태)` |
| `telegram_bot.py` | 알림 보내기·고치기, [탔어요]/[놓쳤어요] 버튼, 버튼 확인(롱폴링). `dry_run`이면 화면 출력만 |
| `main.py` | `--mock --once` 시연 / 실제 루프 |
| `config.example.json` | 일정(도착 목표 09:00, 평일)과 A·B안. 복사해서 `config.json`으로 |
| `samples/` | 가짜 응답 2개 (출발 전, 버스 지나간 뒤) |
| `tests/test_planner.py` | 출발 구간·조회 간격 경계값·2분 규칙·지나감·A/B 판단 3경우·응답 파싱 |

## 2. 바로 돌려 보기 (키 없이)
```bash
cd startup/commute-alert
python3 -m unittest discover -s tests     # 12개 OK
python3 main.py --mock --once             # 08:08 출발 알림 → 08:13 "혹시 놓치셨나요?"
```

## 3. 실제로 돌리기
1. **버스 API 키**: 공공데이터포털(data.go.kr)에서 "경기도 버스도착정보" 검색 → 활용신청 → 일반 인증키(Decoding)
2. **텔레그램 봇**: 텔레그램에서 @BotFather → `/newbot` → 토큰. 봇에게 아무 말이나 보낸 뒤 `https://api.telegram.org/bot<토큰>/getUpdates`에서 `chat.id`
3. 키는 저장소에 넣지 않는다(`.gitignore`에 `config.json`, `.env`):
```bash
export GG_BUS_KEY='...' TG_BOT_TOKEN='...' TG_CHAT_ID='...'
cp config.example.json config.json   # station_id 채우기 (4절 2번)
python3 main.py
```

## 4. 확인 필요 (지어내지 않고 비워 둔 곳)
1. `bus_api.py` 요청 주소(`BASE_URL`) — 공식 상세 페이지에서 확인 못 함
2. 정류장 번호 29812(모바일 5자리)와 API의 정류소 ID가 다른지 → 다르면 정류소 조회 API로 ID 찾아 `config.json`에
3. 응답 필드 이름(`predictTime1/2`, `plateNo1/2`, `flag`, `routeName`)과 1건일 때 객체로 오는지 → 실제 응답 하나를 `samples/real.json`으로 저장하고 `parse_arrivals()`만 맞추기
4. "회차대기·출발대기"가 응답에서 어떤 값으로 오는지 → `planner.WAITING_STATES`
5. `rest_min`(미금 → 판교 신분당선 + 개찰) 4분은 임시값
6. 호출량: 개발계정 하루 한도 안에 드는지(등교 1회 약 25\~35회 예상) [해석]

## 5. 다음 단계 (기획서 데모 범위 순서)
- [ ] 4절 1\~3 해결 → 실제 1회 등교로 시험, 화면 녹화
- [ ] B안 경로 정하기(390번이 아닌 버스로 시작) → `config.json` B 칸 + `choose_after_miss`에 B 도착 시각 연결
- [ ] 10분 전 "슬슬 준비" 알림
- [ ] 카카오맵 캡처 → AI 경로 읽기(데모 필수 AI 요소)
- [ ] 통학 기록 1\~2주 (카카오맵 추천 vs 앱 알림 대기 시간)

<details><summary>검수 · 메모</summary>

- 2026-11-23: unittest 12/12, `main.py --mock --once` 실행 확인 [실행]. 실제 API·텔레그램 호출은 하지 않음
- 실제 루프(`run_live`)는 A안만, 키 없이 시험 불가 → 첫 실행 때 로그 보며 고칠 것 [해석]
</details>

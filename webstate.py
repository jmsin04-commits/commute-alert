"""사이트와 실행 루프(main.py)가 주고받는 상태.

- main.py → state.json: 지금 상태(목표 버스·출발 시각·정류장 도착 목록)와 최근 알림
- 사이트 → commands.json: 사이트에서 누른 [탔어요]/[놓쳤어요]

왜 파일?  사이트와 루프를 따로 켜도(터미널 2개), 한 번에 켜도(web.py) 똑같이 동작하게.
쓸 때는 임시 파일에 쓰고 바꿔치기 → 읽는 쪽이 반쯤 쓴 파일을 보지 않는다.
"""
import json
import threading
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent
STATE = HERE / "state.json"
COMMANDS = HERE / "commands.json"
MAX_MESSAGES = 20
_lock = threading.Lock()


def _write(path: Path, obj) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def read_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def update(**fields) -> None:
    """상태 일부만 바꾼다 (나머지·알림 기록은 유지)."""
    with _lock:
        s = read_state()
        s.update(fields)
        s["updated"] = datetime.now().isoformat(timespec="seconds")
        _write(STATE, s)


def add_message(text: str, buttons: bool = False) -> None:
    """텔레그램으로 보낸 것과 같은 알림을 사이트에도 남긴다. buttons=True면 사이트 버튼을 켠다."""
    with _lock:
        s = read_state()
        msgs = s.get("messages", [])
        msgs.append({"t": datetime.now().strftime("%H:%M"), "text": text})
        s["messages"] = msgs[-MAX_MESSAGES:]
        if buttons:
            s["buttons"] = True
        s["updated"] = datetime.now().isoformat(timespec="seconds")
        _write(STATE, s)


def push_command(choice: str) -> None:
    if choice not in ("boarded", "missed"):
        raise ValueError(choice)
    with _lock:
        _write(COMMANDS, {"choice": choice, "at": datetime.now().isoformat(timespec="seconds")})


def take_command():
    """사이트에서 눌린 버튼(있으면 꺼내고 지움). 없으면 None."""
    with _lock:
        try:
            c = json.loads(COMMANDS.read_text(encoding="utf-8")).get("choice")
        except (OSError, ValueError):
            return None
        COMMANDS.unlink(missing_ok=True)
        return c

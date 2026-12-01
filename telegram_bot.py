"""텔레그램 봇 API 얇은 포장 (urllib만 사용).

왜 텔레그램?  앱을 안 만들어도 버튼 달린 푸시 알림이 바로 되는 가장 싼 데모 방법이라서.
"""
import json
import urllib.request

API = "https://api.telegram.org/bot{token}/{method}"
BUTTONS = {"inline_keyboard": [[{"text": "탔어요", "callback_data": "boarded"},
                                {"text": "놓쳤어요", "callback_data": "missed"}]]}


class Bot:
    def __init__(self, token: str, chat_id: str, dry_run: bool = False):
        """dry_run이면 보내지 않고 화면에만 찍는다. 왜: --mock 시험 때 실제 메시지가 가지 않게."""
        self.token, self.chat_id, self.dry_run = token, chat_id, dry_run
        self._next_id = 1

    def _call(self, method: str, payload: dict) -> dict:
        """POST 한 번. 왜 JSON body?  reply_markup 같은 중첩 값을 그대로 보낼 수 있어서."""
        if self.dry_run:
            print(f"[dry-run] {method}: {payload.get('text', payload)}")
            mid = self._next_id
            self._next_id += 1
            return {"ok": True, "result": {"message_id": mid}}
        req = urllib.request.Request(API.format(token=self.token, method=method),
                                     data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=35) as r:
            return json.loads(r.read().decode("utf-8"))

    def check(self) -> str:
        """토큰 확인(getMe). 틀리면 SystemExit. 왜: 틀린 토큰은 첫 알림 순간에야 404로 죽는다 (11-30 실제 발생)."""
        if self.dry_run:
            return "dry-run"
        try:
            return self._call("getMe", {})["result"].get("username", "")
        except OSError as e:
            raise SystemExit(f"텔레그램 봇 토큰이 맞지 않아요({getattr(e, 'code', e)}). "
                             f"BotFather의 토큰을 TG_BOT_TOKEN에 다시 넣으세요 (보통 46자, 지금 {len(self.token)}자)")

    silent = False  # True면 무음 알림 (일정의 alert_mode = "silent")

    def send(self, text: str, buttons: bool = False, silent: bool = None) -> int:
        """새 알림. 반환 = message_id (나중에 수정할 때 필요).

        silent: 텔레그램 무음 알림(disable_notification). 소리·진동 자체는 폰의 텔레그램 알림 설정을 따른다.
        """
        p = {"chat_id": self.chat_id, "text": text}
        if self.silent if silent is None else silent:
            p["disable_notification"] = True
        if buttons:
            p["reply_markup"] = BUTTONS
        return self._call("sendMessage", p)["result"]["message_id"]

    def edit(self, message_id: int, text: str, buttons: bool = True):
        """같은 알림을 고친다. 왜: 2분 이상 바뀔 때마다 새 알림을 쌓지 않으려고."""
        p = {"chat_id": self.chat_id, "message_id": message_id, "text": text}
        if buttons:
            p["reply_markup"] = BUTTONS
        self._call("editMessageText", p)

    def poll_button(self, offset: int = 0, timeout: int = 0):
        """버튼 누름 확인(롱폴링). 반환 (눌린 값 또는 None, 다음 offset).

        왜 웹훅 대신 롱폴링?  데모는 노트북에서 돌리므로 공개 주소가 없다.
        """
        if self.dry_run:
            return None, offset
        res = self._call("getUpdates", {"offset": offset, "timeout": timeout,
                                        "allowed_updates": ["callback_query"]})
        choice = None
        for u in res.get("result", []):
            offset = u["update_id"] + 1
            cq = u.get("callback_query")
            if cq:
                choice = cq.get("data")
                toast = {"boarded": "좋아요, 잘 다녀오세요!", "missed": "확인했어요 · 다음 버스를 계산할게요"}
                try:  # 누른 지 오래된 버튼은 답하면 400 → 무시. 왜: 답장 실패로 놓침 안내까지 멈추면 안 된다
                    self._call("answerCallbackQuery", {"callback_query_id": cq["id"],
                                                       "text": toast.get(choice, "")})
                except OSError:  # urllib의 HTTPError·URLError 모두 OSError
                    pass
        return choice, offset

"""설정 페이지: 한 페이지에서 경로를 적으면 config.json에 저장된다.

  source ~/.commute_env      # 정류장 이름 검색에 TAGO_KEY가 필요
  python3 setup_page.py      # → 브라우저에서 http://localhost:8765

왜 웹 페이지?  config.json을 직접 고치면 따옴표·쉼표 하나로 깨진다. 칸만 채우면 되게.
왜 표준 라이브러리 http.server?  패키지 설치 없이 WSL에서 바로. 내 PC(127.0.0.1)에서만 열린다.
저장하면 main.py·logger.py가 다음 실행부터 이 설정을 쓴다.
"""
import json
import os
import re
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import bus_api

HERE = Path(__file__).parent
CONFIG = HERE / "config.json"
PORT = 8765
DAYS = [("mon", "월"), ("tue", "화"), ("wed", "수"), ("thu", "목"), ("fri", "금"), ("sat", "토"), ("sun", "일")]


def load_current() -> dict:
    """이 페이지로 저장한 config.json만 불러온다. 없으면 빈 칸으로 시작(데모 예시 값은 채우지 않음)."""
    if not CONFIG.exists():
        return {}
    try:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return cfg if cfg.get("_saved_by") == "setup_page" else {}


def _hm(s: str, field: str, required: bool = True) -> str:
    s = (s or "").strip()
    if not s and not required:
        return ""
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", s):
        raise ValueError(f"{field}: 19:11처럼 시:분으로 적어 주세요")
    return s


def _num(v, field: str) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{field}: 숫자로 적어 주세요")
    if not 0 <= x <= 180:
        raise ValueError(f"{field}: 0~180분 사이로 적어 주세요")
    return int(x) if x == int(x) else x


def build_plan(form: dict, old: dict, name: str) -> dict:
    """폼의 한 안(A/B) → config의 plan. 폼에 없는 기존 값(시간표 보정 등)은 그대로 둔다."""
    if form.get("mode") == "walk":  # 걸어서만: 정류장·버스 없음 → 도착 목표에서 도보 시간을 거꾸로 계산
        return {"label": f"{name} · 도보", "walk_only": True,
                "walk_to_stop_min": _num(form.get("walk"), f"{name} 도보 시간"), "margin_min": 3}
    if not form.get("station_no"):
        raise ValueError(f"{name}: 정류장을 검색해서 하나 골라 주세요")
    routes = [r.strip() for r in re.split(r"[,\s]+", form.get("routes", "")) if r.strip()]
    if not routes:
        raise ValueError(f"{name}: 버스 번호를 적어 주세요 (여러 개면 쉼표로)")
    plan = {k: v for k, v in (old or {}).items() if k not in ("node_id",)}
    if str(plan.get("station_no")) != str(form["station_no"]):  # 정류장이 바뀌면 그 정류장용 시간표는 버린다
        for k in ("timetable_weekday", "timetable_offset_min", "_timetable", "_timetable_offset_min"):
            plan.pop(k, None)
    plan.update({
        "label": f"{name} · {form.get('station_name') or form['station_no']}",
        "station_name": form.get("station_name", ""),
        "station_no": str(form["station_no"]),
        "route_name": routes[0] if len(routes) == 1 else routes,
        "walk_to_stop_min": _num(form.get("walk"), f"{name} 도보 시간"),
        "ride_min": _num(form.get("ride"), f"{name} 버스 탑승 시간"),
        "after_bus_min": _num(form.get("after") or 0, f"{name} 내린 뒤 도보 시간"),
    })
    plan.setdefault("transfer_margin_min", 1)
    plan.setdefault("rest_min", 0)
    times = [t for t in re.split(r"[,\s]+", form.get("timetable", "")) if t]
    if times:
        plan["timetable_weekday"] = sorted(_hm(t, f"{name} 시간표") for t in times)
        plan.setdefault("timetable_offset_min", 0)
    else:
        plan.pop("timetable_weekday", None)
    return plan


def build_config(form: dict, current: dict) -> dict:
    """폼 전체 → 새 config. 검증에 실패하면 ValueError(사용자에게 보여 줄 문장)."""
    old = (current.get("schedules") or [{}])[0]
    days = [d for d, _ in DAYS if d in form.get("days", [])]
    if not days:
        raise ValueError("요일을 하나 이상 골라 주세요")
    sch = {k: v for k, v in old.items() if k != "plans"}
    sch.update({
        "name": form.get("name") or "내 통학",
        "destination": (form.get("destination") or "").strip() or "도착지",
        "days": days,
        "arrive_by": _hm(form.get("arrive_by"), "도착 목표 시각"),
        "alert_mode": "silent" if form.get("alert_mode") == "silent" else "sound",
    })
    train = _hm(form.get("train_at"), "기차 시각", required=False)
    if train:
        sch["train_at"] = train
    else:
        sch.pop("train_at", None)
    plans = {"A": build_plan(form["A"], old.get("plans", {}).get("A"), "A안")}
    if form.get("B", {}).get("use"):
        plans["B"] = build_plan(form["B"], old.get("plans", {}).get("B"), "B안")
    sch["plans"] = plans
    out = {k: v for k, v in current.items() if k != "schedules"}
    out["_saved_by"] = "setup_page"
    out["schedules"] = [sch] + (current.get("schedules") or [])[1:]
    return out


def form_values(current: dict) -> dict:
    """지금 설정 → 폼 초기값."""
    sch = (current.get("schedules") or [{}])[0]

    def plan(p):
        if not p:
            return {"use": False}
        if p.get("walk_only"):
            return {"use": True, "mode": "walk", "walk": p.get("walk_to_stop_min", ""), "station_no": "",
                    "routes": "", "ride": "", "after": "", "timetable": ""}
        r = p.get("route_name", "")
        return {"use": True, "station_name": p.get("station_name", ""), "station_no": str(p.get("station_no", "")),
                "routes": ", ".join(r) if isinstance(r, list) else str(r),
                "walk": p.get("walk_to_stop_min", ""), "ride": p.get("ride_min", ""),
                "after": p.get("after_bus_min", ""), "timetable": ", ".join(p.get("timetable_weekday", []))}
    return {"name": sch.get("name", ""), "destination": sch.get("destination", ""), "days": sch.get("days", []), "arrive_by": sch.get("arrive_by", ""),
            "train_at": sch.get("train_at", ""), "alert_mode": sch.get("alert_mode", "sound"),
            "A": plan(sch.get("plans", {}).get("A")), "B": plan(sch.get("plans", {}).get("B"))}


PAGE = """<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>통학 출발 알림 · 설정</title><style>
:root{--bg:#16181d;--fg:#e6e6e6;--sub:#9aa0a6;--line:#33363d;--box:#1f2228;--accent:#5b8def;--ok:#1d3b2a;--err:#4a2323}
body{font:15px/1.5 system-ui,sans-serif;max-width:640px;margin:24px auto;padding:0 16px;color:var(--fg);background:var(--bg)}
h1{font-size:22px}h2{font-size:17px;margin:28px 0 8px;border-top:1px solid var(--line);padding-top:16px}
label{display:block;margin:10px 0 4px;font-weight:600}small{color:var(--sub);font-weight:400}code{color:var(--sub)}
input,select,textarea{font:inherit;padding:6px 8px;border:1px solid var(--line);border-radius:6px;width:100%;box-sizing:border-box;background:var(--box);color:var(--fg);color-scheme:dark}
.row{display:flex;gap:8px}.row>*{flex:1}.days label{display:inline-block;font-weight:400;margin-right:10px}
.days input{width:auto}button{font:inherit;padding:8px 14px;border-radius:6px;border:1px solid var(--accent);background:var(--accent);color:#fff;cursor:pointer}
button.sub{background:transparent;color:var(--accent)}#msg{margin:16px 0;padding:10px;border-radius:6px;display:none}
.ok{background:var(--ok);display:block!important}.err{background:var(--err);display:block!important}
</style></head><body>
<p><a href="/" style="color:var(--accent);text-decoration:none">← 지금 상태</a></p>
<h1>통학 출발 알림 · 설정</h1>
<p>칸을 채우고 <b>저장</b>을 누르면 <code>config.json</code>에 반영돼요. 터미널에서 <code>python3 web.py</code>를 다시 켜면 적용돼요.</p>
<h2>일정</h2>
<div class="row"><div><label>이름</label><input id="name" placeholder="예: 하교 → 충주역"></div>
<div><label>도착지 이름 <small>알림 문구에 쓰임</small></label><input id="destination" placeholder="예: 충주역"></div></div>
<label>요일</label><div class="days" id="days">__DAYS__</div>
<div class="row"><div><label>도착 목표 시각</label><input id="arrive_by" placeholder="예: 19:11"></div>
<div><label>기차 시각 <small>(없으면 비움)</small></label><input id="train_at" placeholder="예: 19:21"></div></div>
<label>알림 방식</label><select id="alert_mode"><option value="sound">보통 (폰 설정대로 소리·진동)</option><option value="silent">무음</option></select>
__PLAN_A__
__PLAN_B__
<div id="msg"></div>
<p><button onclick="save()">저장</button></p>
<script>
const init = __INIT__;
const $ = id => document.getElementById(id);
function fill(){
  $('name').value = init.name; $('destination').value = init.destination || ''; $('arrive_by').value = init.arrive_by; $('train_at').value = init.train_at;
  $('alert_mode').value = init.alert_mode;
  document.querySelectorAll('#days input').forEach(c => c.checked = init.days.includes(c.value));
  $('A_mode').value = init.A.mode || 'bus'; toggleMode();
  for (const k of ['A','B']) { const p = init[k];
    if (k === 'B') { $('B_use').checked = !!p.use; toggleB(); }
    if (!p.use) continue;
    if (p.mode === 'walk') { $(k+'_walk').value = p.walk; continue; }
    $(k+'_name').value = p.station_name || ''; $(k+'_routes').value = p.routes; $(k+'_walk').value = p.walk;
    $(k+'_ride').value = p.ride; $(k+'_after').value = p.after; $(k+'_timetable').value = p.timetable;
    const s = $(k+'_pick'); s.innerHTML = '';
    const o = document.createElement('option'); o.value = p.station_no;
    o.textContent = (p.station_name ? p.station_name + ' · ' : '') + p.station_no + ' (지금 설정)'; s.appendChild(o);
  }
}
function toggleMode(){
  const walk = $('A_mode').value === 'walk';
  $('A_bus').style.display = walk ? 'none' : '';
  document.querySelectorAll('#A_box .busonly').forEach(e => e.style.display = walk ? 'none' : '');
  $('A_walklabel').textContent = walk ? '도착지까지 도보(분)' : '정류장까지 도보(분)';
}
function toggleB(){ $('B_box').style.display = $('B_use').checked ? '' : 'none'; }
async function search(k){
  const q = $(k+'_name').value.trim(); const s = $(k+'_pick');
  if (!q) { show('정류장 이름을 적어 주세요', false); return; }
  s.innerHTML = '<option value="">검색 중…</option>';
  const r = await (await fetch('/search?q=' + encodeURIComponent(q))).json();
  s.innerHTML = '';
  if (r.error) { show(r.error, false); s.innerHTML = '<option value="">(검색 실패)</option>'; return; }
  if (!r.items.length) { s.innerHTML = '<option value="">결과 없음 · 다른 이름으로</option>'; return; }
  for (const c of r.items) { const o = document.createElement('option'); o.value = c.nodeno;
    o.dataset.name = c.nodenm; o.textContent = c.nodenm + ' · ' + c.nodeno; s.appendChild(o); }
  show(r.items.length > 1 ? '후보가 ' + r.items.length + '곳이에요. 카카오맵의 정류장 번호와 같은 곳을 골라 주세요 (건너편 주의)' : '정류장을 찾았어요', true);
}
function plan(k){ const s = $(k+'_pick'); const o = s.options[s.selectedIndex];
  return { use: k === 'A' || $('B_use').checked, mode: k === 'A' ? $('A_mode').value : 'bus', station_no: s.value,
    station_name: o && o.dataset.name ? o.dataset.name : (init[k].station_name || $(k+'_name').value.trim()),
    routes: $(k+'_routes').value, walk: $(k+'_walk').value, ride: $(k+'_ride').value,
    after: $(k+'_after').value, timetable: $(k+'_timetable').value }; }
async function fromCapture(k){
  const f = $(k+'_cap').files[0]; if (!f) { show('캡처 파일을 먼저 고르세요', false); return; }
  show('캡처 읽는 중… (처음엔 OCR 모델을 불러와 1분쯤 걸려요)', true);
  const r = await (await fetch('/capture', {method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: f})).json();
  if (!r.ok) { show(r.error, false); return; }
  const v = r.values, got = [];
  if (v.routes) { $(k+'_routes').value = v.routes.join(', '); got.push('버스 ' + v.routes.join(', ')); }
  if (v.walk != null) { $(k+'_walk').value = v.walk; got.push('도보 ' + v.walk + '분'); }
  if (v.ride != null) { $(k+'_ride').value = v.ride; got.push('탑승 ' + v.ride + '분'); }
  if (v.after != null) { $(k+'_after').value = v.after; got.push('내린 뒤 ' + v.after + '분'); }
  if (v.destination && !$('destination').value) $('destination').value = v.destination;
  if (v.station_name) { $(k+'_name').value = v.station_name; await search(k);
    const o = [...$(k+'_pick').options].find(o => o.value === v.station_no); if (o) $(k+'_pick').value = o.value; }
  show(got.length || v.station_name ? '캡처에서 읽었어요: ' + [v.station_name && (v.station_name + ' ' + (v.station_no || '')), ...got].filter(Boolean).join(' · ') + ' · 맞는지 확인하세요'
                                     : '캡처에서 경로를 찾지 못했어요. 경로 상세 화면을 캡처해 주세요', !!(got.length || v.station_name));
}
function show(t, ok){ const m = $('msg'); m.textContent = t; m.className = ok ? 'ok' : 'err'; }
async function save(){
  const body = { name: $('name').value, destination: $('destination').value, arrive_by: $('arrive_by').value, train_at: $('train_at').value,
    alert_mode: $('alert_mode').value, days: [...document.querySelectorAll('#days input:checked')].map(c => c.value),
    A: plan('A'), B: plan('B') };
  const r = await (await fetch('/save', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})).json();
  show(r.ok ? '저장했어요 → ' + r.path + ' · python3 web.py를 다시 켜면 적용돼요' : r.error, r.ok);
}
fill();
</script></body></html>"""

PLAN = """<h2>__T__</h2>__USE__<div id="__K___box">__MODE__<div id="__K___bus">
<label>카카오맵 캡처로 채우기 <small>대중교통 경로 화면 캡처 한 장 → 정류장·버스·시간 자동 입력 (확인 후 고치세요)</small></label>
<div class="row"><input type="file" id="__K___cap" accept="image/*"><button class="sub" style="flex:0 0 auto" onclick="fromCapture('__K__')">캡처 읽기</button></div>
<label>정류장 이름 <small>카카오맵에 보이는 이름 (일부만 써도 됨)</small></label>
<div class="row"><input id="__K___name" placeholder="예: 한국교통대(체육관)"><button class="sub" style="flex:0 0 auto" onclick="search('__K__')">검색</button></div>
<label>정류장 고르기</label><select id="__K___pick"><option value="">먼저 검색하세요</option></select>
<label>버스 번호 <small>여러 개면 쉼표로 (예: 112, 159, 급행1)</small></label><input id="__K___routes" placeholder="예: 999">
</div><div class="row"><div><label id="__K___walklabel">정류장까지 도보(분)</label><input id="__K___walk" type="number" min="0" placeholder="5"></div>
<div class="busonly"><label>버스 탑승(분)</label><input id="__K___ride" type="number" min="0" placeholder="11"></div>
<div class="busonly"><label>내린 뒤 도보(분)</label><input id="__K___after" type="number" min="0" placeholder="0"></div></div><div class="busonly">
<label>시간표 <small>(선택 · 실시간이 안 나오는 노선이면 정류장 출발 시각을 쉼표로)</small></label>
<textarea id="__K___timetable" rows="2" placeholder="예: 08:42, 09:05, 09:28"></textarea></div></div>"""


def page(current: dict) -> bytes:
    days = "".join(f'<label><input type="checkbox" value="{k}"> {v}</label>' for k, v in DAYS)
    mode = ('<label>이동 방법</label><select id="A_mode" onchange="toggleMode()"><option value="bus">버스 타고 가기</option>'
            '<option value="walk">걸어서만 가기 (버스 없음)</option></select>')
    a = PLAN.replace("__T__", "A안 (평소 타는 길)").replace("__USE__", "").replace("__MODE__", mode).replace("__K__", "A")
    b = PLAN.replace("__T__", "B안 (놓쳤을 때 대안)").replace(
        "__USE__", '<label style="font-weight:400"><input type="checkbox" id="B_use" style="width:auto" onchange="toggleB()"> B안 사용</label>'
    ).replace("__MODE__", "").replace("__K__", "B")
    init = json.dumps(form_values(current), ensure_ascii=False).replace("</", "<\\/")
    html = PAGE.replace("__DAYS__", days).replace("__PLAN_A__", a).replace("__PLAN_B__", b).replace("__INIT__", init)
    return html.encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body: bytes, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/":
            return self._send(200, page(load_current()), "text/html; charset=utf-8")
        if u.path == "/search":
            q = urllib.parse.parse_qs(u.query).get("q", [""])[0].strip()
            key = os.environ.get("TAGO_KEY")
            if not key:
                return self._json({"error": "TAGO_KEY가 없어요. 터미널에서 source ~/.commute_env 후 다시 켜 주세요"})
            try:
                return self._json({"items": bus_api.find_stations(q, key)})
            except (OSError, ValueError) as e:
                return self._json({"error": f"정류장 검색 실패: {e}"})
        self._send(404, b"{}")

    def do_POST(self):
        if self.path == "/capture":
            return self._capture()
        if self.path != "/save":
            return self._send(404, b"{}")
        try:
            n = int(self.headers.get("Content-Length", 0))
            form = json.loads(self.rfile.read(n).decode("utf-8"))
            cfg = build_config(form, load_current())
        except (ValueError, KeyError, TypeError) as e:
            return self._json({"ok": False, "error": str(e)})
        tmp = CONFIG.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(CONFIG)  # 쓰다 끊겨도 기존 config.json이 깨지지 않게
        print("config.json 저장:", cfg["schedules"][0]["name"], flush=True)
        self._json({"ok": True, "path": CONFIG.name})

    def _capture(self):
        """카카오맵 캡처 → 설정 칸 값 (capture_reader: 게임 번역기의 EasyOCR 코드)."""
        n = int(self.headers.get("Content-Length", 0))
        if not 0 < n <= 15 * 1024 * 1024:
            return self._json({"ok": False, "error": "캡처 파일이 비었거나 너무 커요 (15MB까지)"})
        data = self.rfile.read(n)
        try:
            import capture_reader
            lines = capture_reader.read_image_bytes(data)
        except ImportError:
            return self._json({"ok": False, "error": "이 파이썬에 easyocr가 없어요: pip install easyocr 후 다시 켜 주세요"})
        except ValueError as e:
            return self._json({"ok": False, "error": str(e)})
        print("캡처 OCR:", " | ".join(lines), flush=True)
        return self._json({"ok": True, "values": capture_reader.parse_lines(lines), "lines": lines})

    def log_message(self, *a):
        pass


if __name__ == "__main__":  # 예전 이름으로 켜도 같은 사이트(web.py)가 열린다
    import web
    web.serve()

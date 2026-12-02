"""사이트 형식: 브라우저에서 지금 상태를 보고, 버튼을 누르고, 설정을 바꾼다.

  source ~/.commute_env
  python3 web.py             # → http://localhost:8765  (실행 루프도 함께 켜짐)
  python3 web.py --no-run    # 사이트만 (main.py를 다른 터미널에서 따로 켤 때)

화면
- /        지금 상태: 지금 할 일 한 줄, 출발 시각·버스 도착·목적지 도착, [탔어요]/[놓쳤어요], 정류장 도착 목록, 최근 알림
- /setup   설정 페이지 (setup_page.py)

왜 텔레그램과 같이?  텔레그램 토큰(TG_BOT_TOKEN·TG_CHAT_ID)이 있으면 둘 다로, 없으면 사이트로만 알린다.
버튼은 어느 쪽에서 눌러도 같다. 내 PC(127.0.0.1)에서만 열린다.
"""
import argparse
import json
import os
import threading
import traceback
from datetime import datetime
from http.server import ThreadingHTTPServer

import setup_page
import webstate

LOOP = {"state": "off", "error": ""}  # off | running | no_key | no_config | stopped

DASH = """<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>통학 출발 알림</title><style>
:root{--bg:#16181d;--fg:#e6e6e6;--sub:#9aa0a6;--line:#33363d;--box:#1f2228;--accent:#5b8def;--go:#2f9e5b;--warn:#d9a23a;--bad:#d9534f}
*{box-sizing:border-box}body{font:15px/1.5 system-ui,sans-serif;max-width:640px;margin:0 auto;padding:16px;color:var(--fg);background:var(--bg)}
header{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}header b{font-size:18px}
a{color:var(--accent);text-decoration:none}.sub{color:var(--sub);font-size:13px}
.head{margin:12px 0;padding:22px 18px;border-radius:14px;background:var(--box);border:1px solid var(--line)}
.head h1{margin:0;font-size:26px;line-height:1.3}.head.go{border-color:var(--go);background:#183324}
.head.prepare{border-color:var(--warn)}.head.missed{border-color:var(--bad);background:#3a1f1f}
.tiles{display:flex;gap:8px;margin:12px 0}.tile{flex:1;padding:12px;border-radius:10px;background:var(--box);border:1px solid var(--line)}
.tile .v{font-size:24px;font-weight:700}.tile .k{color:var(--sub);font-size:12px}
.btns{display:flex;gap:8px;margin:12px 0}.btns button{flex:1;font:inherit;font-size:17px;padding:14px;border-radius:10px;border:0;color:#fff;cursor:pointer}
#boarded{background:var(--go)}#missed{background:var(--bad)}button:disabled{opacity:.3;cursor:default}
h2{font-size:15px;margin:22px 0 6px;color:var(--sub)}table{width:100%;border-collapse:collapse}
td{padding:6px 4px;border-bottom:1px solid var(--line)}td.r{text-align:right;color:var(--sub)}
.msg{white-space:pre-wrap;padding:10px 12px;margin:6px 0;border-radius:10px;background:var(--box);border:1px solid var(--line)}
.msg .t{color:var(--sub);font-size:12px;display:block}.note{padding:10px 12px;border-radius:10px;background:#3a2f17;margin:10px 0;display:none}
</style></head><body>
<header><b>통학 출발 알림</b><a href="/setup">설정</a></header>
<div class="sub" id="sched"></div>
<div class="note" id="note"></div>
<div class="head" id="headbox"><h1 id="head">불러오는 중…</h1><div class="sub" id="plan"></div></div>
<div class="tiles">
<div class="tile"><div class="k">출발 시각</div><div class="v" id="notify">–</div></div>
<div class="tile"><div class="k" id="buslabel">버스 도착</div><div class="v" id="bus">–</div></div>
<div class="tile"><div class="k">목적지 도착</div><div class="v" id="arrive">–</div></div></div>
<div class="btns"><button id="boarded" disabled onclick="press('boarded')">탔어요</button><button id="missed" disabled onclick="press('missed')">놓쳤어요</button></div>
<h2>정류장 도착 예정 <span class="sub" id="checked"></span></h2><table id="arr"></table>
<h2>최근 알림</h2><div id="msgs"></div>
<script>
const $ = id => document.getElementById(id);
const tag = {STALE: '멈춤 보정', SCHEDULE: '시간표'};
const loopNote = {no_key: '버스 조회가 꺼져 있어요: 터미널에서 source ~/.commute_env 후 python3 web.py를 다시 켜 주세요.',
  no_config: '아직 설정이 없어요. 오른쪽 위 [설정]에서 경로를 저장한 뒤 python3 web.py를 다시 켜 주세요.',
  stopped: '실행 루프가 멈췄어요: '};
function row(cells){ const tr = document.createElement('tr');
  cells.forEach((c, i) => { const td = document.createElement('td'); td.textContent = c; if (i) td.className = 'r'; tr.appendChild(td); }); return tr; }
async function refresh(){
  let s; try { s = await (await fetch('/state')).json(); } catch (e) { $('head').textContent = '사이트 서버에 연결할 수 없어요'; return; }
  const n = $('note'); const msg = loopNote[s.loop] ? loopNote[s.loop] + (s.loop === 'stopped' ? s.loop_error : '') : '';
  let stale = '';
  if (s.updated && s.loop === 'running' && s.phase && s.phase !== 'idle' && Date.now() - Date.parse(s.updated) > 6 * 60000) stale = '5분 넘게 갱신이 없어요 · 터미널을 확인하세요';
  n.textContent = msg || stale; n.style.display = (msg || stale) ? 'block' : 'none';
  $('sched').textContent = [s.schedule, s.arrive_by && ('도착 목표 ' + s.arrive_by), s.train_at && ('기차 ' + s.train_at)].filter(Boolean).join(' · ');
  $('head').textContent = s.headline || (s.loop === 'running' ? '시작하는 중…' : '대기 중');
  $('plan').textContent = [s.plan, s.next_session && ('다음 조회 ' + s.next_session)].filter(Boolean).join(' · ');
  $('headbox').className = 'head ' + (s.phase || '');
  $('notify').textContent = s.notify_at || '–'; $('bus').textContent = s.bus_eta || '–';
  $('buslabel').textContent = s.route ? s.route + '번 도착' : '버스 도착'; $('arrive').textContent = s.arrive_at || '–';
  $('boarded').disabled = $('missed').disabled = !s.buttons;
  $('checked').textContent = s.checked ? '· ' + s.checked + ' 조회' : '';
  const t = $('arr'); t.innerHTML = '';
  (s.arrivals || []).forEach(a => t.appendChild(row([a.route + '번', a.eta + ' (' + a.min + '분)', tag[a.status] || '실시간'])));
  if (!(s.arrivals || []).length) t.appendChild(row(['도착 예정 없음', '', '']));
  const m = $('msgs'); m.innerHTML = '';
  (s.messages || []).slice().reverse().forEach(x => { const d = document.createElement('div'); d.className = 'msg';
    const tm = document.createElement('span'); tm.className = 't'; tm.textContent = x.t; d.appendChild(tm);
    d.appendChild(document.createTextNode(x.text)); m.appendChild(d); });
  if (!(s.messages || []).length) m.textContent = '아직 보낸 알림이 없어요';
}
async function press(c){
  $('boarded').disabled = $('missed').disabled = true;
  const r = await (await fetch('/button', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({choice: c})})).json();
  $('head').textContent = r.ok ? (c === 'boarded' ? '확인했어요 · 잘 다녀오세요' : '확인했어요 · 다음 버스를 계산할게요') : r.error;
}
refresh(); setInterval(refresh, 3000);
</script></body></html>"""


class Handler(setup_page.Handler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            return self._send(200, DASH.encode("utf-8"), "text/html; charset=utf-8")
        if path == "/state":
            s = webstate.read_state()
            s.update(loop=LOOP["state"], loop_error=LOOP["error"])
            return self._json(s)
        if path == "/setup":
            return self._send(200, setup_page.page(setup_page.load_current()), "text/html; charset=utf-8")
        return super().do_GET()

    def do_POST(self):
        if self.path == "/button":
            try:
                n = int(self.headers.get("Content-Length", 0))
                webstate.push_command(json.loads(self.rfile.read(n).decode("utf-8")).get("choice"))
            except (ValueError, TypeError) as e:
                return self._json({"ok": False, "error": f"버튼 처리 실패: {e}"})
            return self._json({"ok": True})
        return super().do_POST()


def start_loop():
    """실행 루프(main.run_live)를 뒤에서 돌린다. 설정·키가 없으면 켜지 않고 이유를 사이트에 보여 준다."""
    cfg = setup_page.load_current()
    if not cfg:  # 설정 페이지로 저장한 설정이 있어야 (데모 예시 값으로 돌지 않게)
        LOOP["state"] = "no_config"
        return
    walk_only = cfg["schedules"][0]["plans"]["A"].get("walk_only")
    if not os.environ.get("TAGO_KEY") and not walk_only:  # 도보만이면 버스 조회가 없어 키 불필요
        LOOP["state"] = "no_key"
        return
    import main

    def run():
        LOOP["state"] = "running"
        try:
            main.run_live()
        except SystemExit as e:
            LOOP.update(state="stopped", error=str(e))
        except Exception as e:  # 루프가 죽어도 사이트는 살아서 이유를 보여 준다
            traceback.print_exc()
            LOOP.update(state="stopped", error=f"{type(e).__name__}: {e}")
    threading.Thread(target=run, daemon=True).start()


def serve(run_loop: bool = True):
    webstate.update(phase=None, headline=None, buttons=False, alert=None)  # 지난번에 켜 둔 버튼·상태는 지운다
    if run_loop:
        start_loop()
    else:
        LOOP["state"] = "running"  # 루프는 다른 터미널의 main.py
    print(f"사이트: http://localhost:{setup_page.PORT}  (설정은 /setup, 끄려면 Ctrl+C)", flush=True)
    if LOOP["state"] == "no_key":
        print("※ TAGO_KEY가 없어 버스 조회가 꺼져 있어요. source ~/.commute_env 후 다시 켜세요", flush=True)
    if LOOP["state"] == "no_config":
        print("※ 아직 설정이 없어요. 사이트의 [설정]에서 저장한 뒤 다시 켜세요", flush=True)
    try:
        ThreadingHTTPServer(("127.0.0.1", setup_page.PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        print(f"\n[{datetime.now():%H:%M}] 사이트를 껐어요", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-run", action="store_true", help="사이트만 켜기 (main.py는 따로)")
    serve(not ap.parse_args().no_run)

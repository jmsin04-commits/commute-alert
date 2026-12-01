"""GitHub Pages 시연 페이지(docs/index.html) 만들기: python3 make_demo.py

web.py의 '지금 상태' 화면을 그대로 쓰고, 서버 대신 2026-11-30 실제 실행 기록을 재생한다.
왜?  GitHub Pages는 파일만 보여 줄 수 있어 버스 조회·키 보관을 못 한다 → 링크만으로 흐름을 보여 주는 시연용.
알림 문구와 시각은 11-30 18:41·18:49에 실제로 받은 텔레그램 메시지 그대로다.
"""
from pathlib import Path

import web

HERE = Path(__file__).parent

SHIM = """<div id="demobar" style="position:sticky;top:0;z-index:9;margin:-16px -16px 12px;padding:10px 16px;background:#24324d;font-size:13px;display:flex;gap:8px;align-items:center;flex-wrap:wrap">
<b>시연 모드</b><span>2026-11-30 실제 실행 기록 재생 · 실제 조회는 하지 않음</span>
<span style="margin-left:auto">시각 <b id="clock">18:30</b></span>
<button onclick="demo.reset()" style="font:inherit;padding:4px 10px;border-radius:6px;border:1px solid #5b8def;background:none;color:#e6e6e6">처음부터</button>
<button onclick="demo.next()" style="font:inherit;padding:4px 10px;border-radius:6px;border:0;background:#5b8def;color:#fff">다음 ▶</button></div>
<script>
// 서버 대신: '/state'·'/button' 요청을 이 페이지 안에서 답한다
const demo = (() => {
  const base = {schedule: '하교 → 충주역 (19:21 KTX)', arrive_by: '19:11', train_at: '19:21', plan: 'A안 · 체육관', loop: 'running', messages: []};
  const steps = [
    {t: '18:30', phase: 'watching', headline: '18:41쯤 출발 예정', route: '999', bus_eta: '18:49', notify_at: '18:41', arrive_at: '19:07', buttons: false},
    {t: '18:31', phase: 'prepare', headline: '⏰ 18:41쯤 출발 · 슬슬 준비하세요', msg: '⏰ 18:41쯤 출발이에요 · 슬슬 준비하세요\\nA안 · 체육관 · 999번 18:49 도착 예정'},
    {t: '18:41', phase: 'go', headline: '🔔 지금 출발하세요', buttons: true, msg: '🔔 18:41 지금 출발하세요\\nA안 · 체육관 · 999번 18:49 도착 예정\\n충주역 19:07 도착 예상'},
    {t: '18:49', phase: 'missed', headline: '놓친 것 같아요 · 아래 대안을 확인하세요', buttons: false, bus_eta: '20:32', notify_at: '–', arrive_at: '20:50',
     msg: '혹시 놓치셨나요?\\n다음 999번 20:32 (시간표) → 충주역 20:50\\n19:21 기차를 놓칠 수 있어요 · 택시를 고려하세요'},
  ];
  let i = 0, s = {}, timer = null;
  const mins = (a, b) => { const [h1, m1] = a.split(':').map(Number), [h2, m2] = b.split(':').map(Number); return (h2 * 60 + m2) - (h1 * 60 + m1); };
  function apply(k){
    const st = steps[k]; const {msg, t, ...rest} = st; Object.assign(s, rest, {checked: t});
    if (msg) s.messages = s.messages.concat([{t, text: msg}]);
    const left = mins(t, '18:49');
    s.arrivals = left > 0 ? [{route: '999', eta: '18:49', min: left, status: 'SCHEDULE'}] : [{route: '999', eta: '20:32', min: mins(t, '20:32'), status: 'SCHEDULE'}];
    document.getElementById('clock').textContent = t;
  }
  function schedule(){ clearTimeout(timer); if (i < steps.length - 1) timer = setTimeout(next, 5000); }
  function next(){ if (i < steps.length - 1 && s.phase !== 'boarded') { i += 1; apply(i); } schedule(); refresh(); }
  function reset(){ i = 0; s = JSON.parse(JSON.stringify(base)); apply(0); schedule(); refresh(); }
  function press(c){
    clearTimeout(timer);
    if (c === 'boarded') { Object.assign(s, {phase: 'boarded', headline: '탑승 확인 · 잘 다녀오세요', buttons: false}); }
    else { i = steps.length - 1; apply(i); s.messages[s.messages.length - 1].text = s.messages[s.messages.length - 1].text.replace('혹시 놓치셨나요?', '[놓쳤어요]를 눌렀어요 → 다시 계산'); }
    setTimeout(refresh, 300);
  }
  s = JSON.parse(JSON.stringify(base)); apply(0);
  return {next, reset, press, state: () => s, start: schedule};
})();
const realFetch = window.fetch;
window.fetch = async (url, opt) => {
  const json = o => ({json: async () => o});
  if (url === '/state') return json(demo.state());
  if (url === '/button') { demo.press(JSON.parse(opt.body).choice); return json({ok: true}); }
  return realFetch(url, opt);
};
</script>"""


def build() -> str:
    html = web.DASH
    html = html.replace('<a href="/setup">설정</a>',
                        '<a href="https://github.com/jmsin04-commits/commute-alert">코드 보기</a>')
    html = html.replace("<header>", SHIM + "\n<header>", 1)
    html = html.replace("refresh(); setInterval(refresh, 3000);", "refresh(); setInterval(refresh, 1000); demo.start();")
    return html


if __name__ == "__main__":
    out = HERE / "docs/index.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(build(), encoding="utf-8")
    print("만듦:", out)

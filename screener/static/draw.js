/* 스크리너 목록(report_template.html)과 큰 차트(chart.html)가 같이 쓰는 그리기·동기화 코드. window.DR 로 쓴다.
   선 모양: k = t 추세선 · h 수평선 · c 채널(d: 폭) · f 피보나치 · r 사각형 · w 화살표 · n 메모(s: 글)
     a,b:{t: 그날 0시(UTC, 초), p: 가격} (h는 p만) · x 오른쪽 연장 · q 색 0~4 · w 굵기(px)
     r:{t,c} 그린 때의 확정 종가(주식분할 보정용) · i id · u 고친 시각(ms)
   저장: 종목별 localStorage "screener-draw:<티커>". 형식을 바꿀 때는 옛 형식도 읽게 한다 */
window.DR = (() => {
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
const KO = {'Information Technology':'정보기술','Financials':'금융','Health Care':'헬스케어','Consumer Discretionary':'임의소비재','Consumer Staples':'필수소비재','Industrials':'산업재','Energy':'에너지','Materials':'소재','Utilities':'유틸리티','Real Estate':'부동산','Communication Services':'커뮤니케이션','반도체':'반도체','태양광':'태양광','-':'기타'};
const SHORT = {'매수2국면(힛트선 지지)': '매수2·힛트', '매수4국면 반등': '매수4 반등', '매수4국면 급락': '급락', '매수3국면 연속': '매수3 연속', '속임형 하락 후 반등': '속임형', '2060데드 단기매수': '데드매수', '기준선 돌파': '기준선 돌파', '기준선 상승각 탄생': '기준선↗', '기준선 하락각 전환': '기준선↘', '볼린저200 상한 돌파': 'BB상한', '볼린저200 하한 이탈': 'BB하한', '상한밴드 다지기': '다지기', '다지기 후 분출': '분출', '2060 갭회전 상승': '갭회전↑', '2060 갭회전 하락': '갭회전↓'};
const pop = document.createElement('dialog'); pop.id = 'syncpop'; pop.className = 'pop'; pop.setAttribute('aria-labelledby', 'syncpop-h'); document.body.appendChild(pop);

const PRE = 'screener-draw:', DRAWS = new Map(), subs = new Set();
const newId = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
const rawOf = t => { try { return localStorage.getItem(PRE + t); } catch (_) { return undefined; } };
/* 다른 탭·창이 고쳤으면(저장된 글자가 달라졌으면) 다시 읽는다 */
const loadDraws = t => {
  const raw = rawOf(t), h = DRAWS.get(t); if (h && h.raw === raw) return h.a;
  let a = []; try { a = JSON.parse(raw || '[]'); } catch (_) {} if (!Array.isArray(a)) a = [];
  DRAWS.set(t, {raw, a});
  if (a.some(s => s && !s.i)) { for (const s of a) if (s && !s.i) { s.i = newId(); s.u = 1; } saveDraws(t); }  // 동기화 전에 그은 선
  return a;
};
const saveDraws = t => {
  const h = DRAWS.get(t); if (!h) return true; let ok = true;
  try { if (h.a.length) localStorage.setItem(PRE + t, JSON.stringify(h.a)); else localStorage.removeItem(PRE + t); } catch (_) { ok = false; }
  h.raw = rawOf(t); return ok;
};
const redraw = t => { for (const f of subs) f(t); };
addEventListener('storage', e => { if (e.key && e.key.startsWith(PRE)) redraw(e.key.slice(PRE.length)); });
const tickers = () => { const o = []; try { for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (k.startsWith(PRE)) o.push(k.slice(PRE.length)); } } catch (_) {} return o.sort(); };

/* ── 기기 간 동기화 (선택) ──
   사용자가 연결한 GitHub 계정의 비밀 Gist 하나(screener-draw.json)에 모든 종목의 선을 모은다.
   {v:1, d:{티커:[선…]}, x:{지운 선 id: 지운 시각}}. 선마다 i(id)·u(고친 시각, ms)가 있어 최근 것이 이기고, 지운 기록이 더 새로우면 지운다.
   토큰은 이 브라우저의 localStorage에만 두고 api.github.com 말고는 보내지 않는다 */
const SK = 'screener-sync', XK = 'screener-gone', GF = 'screener-draw.json';
const lsGet = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch (_) { return d; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); return true; } catch (_) { return false; } };
const okPt = o => o && Number.isFinite(o.t) && Number.isFinite(o.p);
/* 모르는 모양(k)은 버리지 않고 그대로 둔다: 옛 페이지가 새 모양을 지우지 않게 */
const okDraw = s => !!s && typeof s === 'object' && !!s.i && typeof s.k === 'string' && (s.k === 'h' ? Number.isFinite(s.p) : s.k === 'n' ? okPt(s.a) && typeof s.s === 'string' : 'tcfrw'.includes(s.k) ? okPt(s.a) && okPt(s.b) && (s.k !== 'c' || Number.isFinite(s.d)) : true);
const bury = arr => { const x = lsGet(XK, {}); for (const s of arr) if (s.i) x[s.i] = Math.max(Date.now(), (s.u || 0) + 1); lsSet(XK, x); };
let paused = false, syncState = {msg: '', bad: false}, syncing = null, again = false, syncTimer = 0;
const gh = async (path, opt = {}) => {
  const r = await fetch('https://api.github.com' + path, {cache: 'no-store', ...opt, headers: {Accept: 'application/vnd.github+json', Authorization: 'Bearer ' + (lsGet(SK, {}).token || '')}});
  if (!r.ok) { const e = new Error('HTTP ' + r.status); e.status = r.status; throw e; }
  return r.json();
};
const findGist = async () => {
  let hit = null;
  for (let p = 1; p <= 10; p++) { const l = await gh('/gists?per_page=100&page=' + p); for (const g of l) if (g.files[GF] && (!hit || g.created_at < hit.created_at)) hit = g; if (l.length < 100) break; }
  return hit && hit.id;
};
const parseGist = g => {
  const f = g.files && g.files[GF]; if (!f) return {d: {}, x: {}};
  if (f.truncated) throw new Error('저장 파일이 너무 큽니다');
  let j; try { j = JSON.parse(f.content); } catch (_) { throw new Error('저장 파일을 읽을 수 없습니다'); }
  return {d: j.d || {}, x: j.x || {}};
};
/* 양쪽을 합쳐 이 기기에 반영하고, 합친 결과를 돌려준다. 쓰고 있는 선 객체는 그대로 두고 값만 바꾼다 */
const mergeDraws = R => {
  const x = lsGet(XK, {}), old = Date.now() - 400 * 864e5;
  for (const [i, u] of Object.entries(R.x)) x[i] = Math.max(x[i] || 0, u);
  for (const i in x) if (x[i] < old) delete x[i];
  lsSet(XK, x);
  const keys = new Set(Object.keys(R.d)), out = {};
  try { for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (k.startsWith('screener-draw:')) keys.add(k.slice(14)); } } catch (_) {}
  for (const [k, v] of DRAWS) if (v.a.length) keys.add(k);
  for (const t of [...keys].sort()) {
    const L = loadDraws(t), before = JSON.stringify(L), by = new Map(L.map(s => [s.i, s]));
    for (const s of (Array.isArray(R.d[t]) ? R.d[t] : []).filter(okDraw)) { const m = by.get(s.i); if (!m) { L.push(s); by.set(s.i, s); } else if ((s.u || 0) > (m.u || 0)) Object.assign(m, s); }
    for (let i = L.length - 1; i >= 0; i--) if ((x[L[i].i] || 0) >= (L[i].u || 0)) L.splice(i, 1);
    L.sort((a, b) => a.i < b.i ? -1 : a.i > b.i ? 1 : 0);
    if (JSON.stringify(L) !== before) { saveDraws(t); redraw(t); }
    if (L.length) out[t] = L;
  }
  return {v: 1, d: out, x};
};
const canon = o => JSON.stringify(o, (k, v) => v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.keys(v).sort().map(q => [q, v[q]])) : v);
const setSync = (msg, bad = false) => { syncState = {msg, bad}; paintSync(); };
async function syncOnce() {
  const tok = lsGet(SK, {}).token, same = () => lsGet(SK, {}).token === tok;  // 도중에 연결을 끊으면 멈춘다
  let id = lsGet(SK, {}).gid, g = null;
  if (id) { try { g = await gh('/gists/' + id); } catch (e) { if (e.status !== 404) throw e; id = null; } }
  if (!id) { id = await findGist(); if (id) g = await gh('/gists/' + id); }
  if (!same()) return;
  const R = g ? parseGist(g) : {d: {}, x: {}}, M = mergeDraws(R), body = f => JSON.stringify({...f, files: {[GF]: {content: JSON.stringify(M)}}});
  if (!g) id = (await gh('/gists', {method: 'POST', body: body({description: '스크리너 차트에 그은 선 (자동 저장)', public: false})})).id;
  else if (canon({v: 1, d: R.d, x: R.x}) !== canon(M)) await gh('/gists/' + id, {method: 'PATCH', body: body({})});
  if (same()) lsSet(SK, {token: tok, gid: id});
}
function sync() {
  if (paused || !lsGet(SK, {}).token) return Promise.resolve(false);
  if (syncing) { again = true; return syncing; }
  clearTimeout(syncTimer);
  syncing = syncOnce().then(() => { if (lsGet(SK, {}).token) { const d = new Date(); setSync(`맞춤 완료 ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`); } return true; }, e => {
    setSync(e.status === 401 ? '토큰이 맞지 않거나 만료됐습니다. 새 토큰을 넣어 주세요.' : e.status === 403 || e.status === 404 ? '토큰에 Gists 쓰기 권한이 없거나 잠시 제한됐습니다.' : e.status || e instanceof TypeError ? '지금은 연결되지 않습니다. 선은 이 기기에 남아 있고, 연결되면 다시 맞춥니다.' : e.message, true); return false;
  }).finally(() => { syncing = null; if (again) { again = false; syncSoon(); } });
  return syncing;
}
const syncSoon = () => { if (!lsGet(SK, {}).token) return; clearTimeout(syncTimer); syncTimer = setTimeout(sync, 1500); };
/* 열 때, 화면으로 돌아올 때, 보고 있는 동안 1분마다 맞춘다. 화면을 떠날 때 아직 안 올린 것이 있으면 바로 올린다 */
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') sync(); else if (syncTimer) sync(); });
setInterval(() => { if (document.visibilityState === 'visible') sync(); }, 60000);

const TOKEN_URL = 'https://github.com/settings/personal-access-tokens/new?name=screener-draw&description=' + encodeURIComponent('스크리너 차트 선 동기화') + '&expires_in=none&gists=write';
function paintSync() {
  const on = !!lsGet(SK, {}).token;
  for (const b of document.querySelectorAll('.sbtn')) { b.textContent = on ? (syncState.bad ? '동기화 !' : '동기화 ✓') : '동기화'; }
  const m = pop.querySelector('.smsg'); if (m) { m.textContent = syncState.msg; m.classList.toggle('buy', syncState.bad); }
}
function openSync() {
  const d = pop, on = !!lsGet(SK, {}).token;
  d.innerHTML = `<h3 id="syncpop-h">기기 간 동기화</h3>` + (on
    ? `<p>이 기기는 연결돼 있습니다. 다른 기기에서도 같은 토큰을 넣으면 선이 함께 보입니다.</p><p class="smsg num" aria-live="polite"></p><div class="btns"><button data-s="off">연결 끊기</button><button data-s="now">지금 맞추기</button><button class="main" data-s="x">닫기</button></div>`
    : `<p>그은 선을 내 GitHub의 비밀 Gist에 저장해 기기끼리 맞춥니다. 기기마다 한 번만 하면 됩니다.</p>
      <ol><li><a href="${esc(TOKEN_URL)}" target="_blank" rel="noopener">GitHub에서 토큰 만들기</a><br>권한은 Gists 쓰기 하나만 필요합니다. 맨 아래 Generate token을 누르고 복사하세요.</li><li>복사한 토큰을 아래에 붙여 넣으세요. 다른 기기에도 같은 토큰을 씁니다.</li></ol>
      <form><input type="password" autocomplete="off" autocapitalize="off" spellcheck="false" aria-label="GitHub 토큰" placeholder="github_pat_…"><p class="smsg" aria-live="polite"></p><div class="btns"><button type="button" data-s="x">닫기</button><button class="main">연결</button></div></form>
      <p class="fine">토큰은 이 브라우저에만 보관되고 GitHub에만 보냅니다. 비밀번호처럼 다루고 채팅에는 붙이지 마세요.</p>`);
  if (!on) syncState = {msg: '', bad: false};
  paintSync(); if (!d.open) d.showModal();
}
pop.addEventListener('submit', async e => {
  e.preventDefault(); const v = e.target.querySelector('input').value.trim(); if (!v) return;
  if (!/^(github_pat_|ghp_)\w+$/.test(v)) { setSync('github_pat_ 로 시작하는 토큰을 넣어 주세요.', true); return; }
  if (!lsSet(SK, {token: v})) { setSync('이 브라우저에는 저장할 수 없습니다.', true); return; }
  setSync('연결하는 중…');
  if (await sync()) openSync(); else { try { localStorage.removeItem(SK); } catch (_) {} paintSync(); }
});
pop.addEventListener('click', e => {
  const a = e.target.closest('[data-s]')?.dataset.s; if (!a) return;
  if (a === 'x') pop.close();
  if (a === 'now') { setSync('맞추는 중…'); sync(); }
  if (a === 'off') { try { localStorage.removeItem(SK); } catch (_) {} clearTimeout(syncTimer); openSync(); }
});
document.addEventListener('click', e => { if (e.target.closest('.sbtn')) openSync(); });


/* 고친 선에 시각을 찍는다. 지웠다 되살린 선도 지운 기록보다 새로워야 한다 */
const stamp = s => { s.u = Math.max(Date.now(), (s.u || 0) + 1, (lsGet(XK, {})[s.i] || 0) + 1); return s; };
/* 주식분할 보정: 그린 때 종가와 같은 날 종가가 15% 넘게 다르면 그 비율만큼 (작은 배당 조정은 그대로) */
const fixSplit = (t, D1) => {
  const close = new Map(D1.map(x => [x.t, x.c])); let hit = false;
  for (const s of loadDraws(t)) {
    const c = s.r && close.get(s.r.t); if (!c || !s.r.c) continue; const q = c / s.r.c; if (Math.abs(q - 1) < .15) continue;
    for (const o of [s, s.a, s.b]) if (o && o.p != null) o.p *= q; if (s.d != null) s.d *= q; s.r.c = c; stamp(s); hit = true;
  }
  if (hit) { saveDraws(t); syncSoon(); }
};

/* 트레이딩뷰 주소: 야후식 티커를 트레이딩뷰식으로 바꾼다 */
const TV_IDX = {'^GSPC': 'SP:SPX', '^IXIC': 'NASDAQ:IXIC', '^RUT': 'TVC:RUT'};
const TV_EX = {KS: 'KRX', KQ: 'KRX', T: 'TSE', TW: 'TWSE', TWO: 'TPEX', HK: 'HKEX', SS: 'SSE', SZ: 'SZSE', TO: 'TSX', V: 'TSXV', L: 'LSE', DE: 'XETR', PA: 'EURONEXT', AS: 'EURONEXT', BR: 'EURONEXT', SW: 'SIX', MI: 'MIL', AX: 'ASX', ST: 'OMXSTO', CO: 'OMXCOP', HE: 'OMXHEX', OL: 'OSL', MC: 'BME'};
const tvSym = t => {
  if (TV_IDX[t]) return TV_IDX[t];
  const m = /^(.+)\.([A-Z]+)$/.exec(t);
  if (m && TV_EX[m[2]]) return TV_EX[m[2]] + ':' + (m[2] === 'HK' ? m[1].replace(/^0+/, '') : m[1].replace('-', m[2] === 'ST' || m[2] === 'CO' ? '_' : '.'));
  return t.replace('-', '.');
};
const tvUrl = t => 'https://kr.tradingview.com/chart/?symbol=' + encodeURIComponent(tvSym(t));


/* ── 화면에 그리기. o: {chart, series, bars(), step(), list(), colors:{bg,d0..d4}, fmt, extra(), sel()} ── */
const FIB = [0, .236, .382, .5, .618, .786, 1];
const alpha = (c, a) => c.replace(/^rgb\((.+)\)$/, `rgba($1,${a})`);
function view(o) {
  const ts = o.chart.timeScale(), box = new Map(), C = o.colors, extra = o.extra || (() => null), selOf = o.sel || (() => null);
  /* 주봉·월봉에서는 그 날짜가 든 봉에 붙이고, 마지막 봉 뒤(미래)는 평균 간격으로 잇는다 */
  const toLog = u => { const B = o.bars(), n = B.length; if (u > (B[n - 1].e ?? B[n - 1].t)) return n - 1 + (u - B[n - 1].t) / o.step(); if (u < B[0].t) return (u - B[0].t) / o.step(); let a = 0, b = n - 1; while (a < b) { const m = a + b + 1 >> 1; if (B[m].t <= u) a = m; else b = m - 1; } return a; };
  const X = u => { const l = toLog(u), f = Math.floor(l), x = ts.logicalToCoordinate(f); return x == null ? null : x + (l - f) * ts.options().barSpacing; };
  const Y = p => o.series.priceToCoordinate(p), P = y => o.series.coordinateToPrice(y);
  const at = (x, y, snap) => {
    const B = o.bars(), n = B.length, i = Math.round(ts.coordinateToLogical(x) ?? n - 1); let p = P(y); if (p == null) return null; p = Math.max(p, B[n - 1].c * .001);
    if (i >= n) return {t: Math.round((B[n - 1].t + (i - n + 1) * o.step()) / 86400) * 86400, p};
    const b = B[Math.max(0, i)]; if (snap) { let m = 13; for (const v of [b.h, b.l]) { const d = Math.abs(Y(v) - y); if (d < m) { m = d; p = v; } } }  // 고가·저가 근처면 딱 붙인다
    return {t: b.t, p};
  };
const xy = q => [X(q.t), Y(q.p)];
/* 그림마다 화면 위 선분들: 그리기와 눌러 찾기에 같이 쓴다 */
const segs = (s, W) => {
  if (s.k === 'h') { const y = Y(s.p); return y == null ? [] : [[0, y, W, y]]; }
  if (s.k === 'n') return [];
  const [x1, y1] = xy(s.a), [x2, y2] = xy(s.b); if ([x1, y1, x2, y2].some(v => v == null)) return [];
  if (s.k === 'r') return [[x1, y1, x2, y1], [x2, y1, x2, y2], [x2, y2, x1, y2], [x1, y2, x1, y1]];
  if (s.k === 'f') { const l = Math.min(x1, x2), r = Math.max(x1, x2, l + 60); return FIB.map(f => { const y = Y(s.b.p + (s.a.p - s.b.p) * f); return [l, y, r, y]; }); }
  let e = [x1, y1, x2, y2]; if (s.x && x1 !== x2) { const [a, b, c, d] = x1 < x2 ? e : [x2, y2, x1, y1], r = Math.max(W, c); e = [a, b, r, d + (r - c) * (d - b) / (c - a)]; }
  if (s.k !== 'c') return [e];
  const k = Y(s.a.p + s.d) - y1; return [e, [e[0], e[1] + k, e[2], e[3] + k]];
};
const knobs = s => s.k === 'h' || s.k === 'n' ? [] : [['a', ...xy(s.a)], ['b', ...xy(s.b)], ...(s.k === 'c' ? [['d', (X(s.a.t) + X(s.b.t)) / 2, (Y(s.a.p + s.d) + Y(s.b.p + s.d)) / 2]] : [])];
function paint(c, W) {
  const tmp = extra(), sel = selOf(); 
  c.font = '700 13px Archivo, "Noto Sans KR", sans-serif'; c.textBaseline = 'middle'; c.lineCap = c.lineJoin = 'round'; box.clear();
  for (const s of tmp ? [...o.list(), tmp] : o.list()) {
    if (!okDraw(s) || !'thcfrwn'.includes(s.k)) continue;
    const hot = s === sel || s === tmp, k = C['d' + (s.q || 0)] || C.d0, w = (s.w || 2) + (hot ? 1 : 0), g = segs(s, W); c.strokeStyle = c.fillStyle = k; c.lineWidth = w;
    if (s.k === 'n') {
      const [x, y] = xy(s.a); if (x == null || y == null || x < 0 || x > W) continue; const tw = c.measureText(s.s).width + 16, up = y > 78, bx = Math.max(2, Math.min(x - tw / 2, W - tw - 2)), by = up ? y - 40 : y + 14;
      c.lineWidth = 1.5; c.beginPath(); c.moveTo(x, y); c.lineTo(x, up ? by + 26 : by); c.stroke(); c.beginPath(); c.arc(x, y, 3.5, 0, 7); c.fill();
      c.fillStyle = C.bg; c.fillRect(bx, by, tw, 26); c.lineWidth = hot ? 3 : 1.5; c.strokeRect(bx, by, tw, 26); c.fillStyle = k; c.fillText(s.s, bx + 8, by + 14); box.set(s, [bx, by, tw, 26]); continue;
    }
    if (!g.length) continue;
    if (s.k === 'r') { c.fillStyle = alpha(k, .1); c.fillRect(g[0][0], g[0][1], g[1][0] - g[0][0], g[1][3] - g[0][1]); }
    if (s.k === 'c') { c.fillStyle = alpha(k, .1); c.beginPath(); c.moveTo(g[0][0], g[0][1]); c.lineTo(g[0][2], g[0][3]); c.lineTo(g[1][2], g[1][3]); c.lineTo(g[1][0], g[1][1]); c.fill(); }
    if (s.k === 'f') { c.fillStyle = alpha(k, .07); c.fillRect(g[0][0], Math.min(g[0][1], g[6][1]), g[0][2] - g[0][0], Math.abs(g[6][1] - g[0][1])); c.lineWidth = hot ? 2 : 1.2; }
    c.fillStyle = k; for (const [a, b, d, e] of g) { c.beginPath(); c.moveTo(a, b); c.lineTo(d, e); c.stroke(); }
    if (s.k === 'f') FIB.forEach((f, i) => { const t = `${f} · ${o.fmt(s.b.p + (s.a.p - s.b.p) * f)}`, tw = c.measureText(t).width, x = Math.min(g[i][2] + 6, W - tw - 4); c.fillText(t, x, g[i][1] - (x < g[i][2] + 6 ? 8 : 0)); });
    if (s.k === 'h') { const t = o.fmt(s.p), tw = c.measureText(t).width + 12, y = g[0][1]; c.fillRect(W - tw, y - 11, tw, 22); c.fillStyle = C.bg; c.fillText(t, W - tw + 6, y + 1); }
    if (s.k === 'w') { const [a, b, d, e] = g[0], r = Math.atan2(e - b, d - a), L = 13; c.beginPath(); c.moveTo(d - L * Math.cos(r - .5), e - L * Math.sin(r - .5)); c.lineTo(d, e); c.lineTo(d - L * Math.cos(r + .5), e - L * Math.sin(r + .5)); c.stroke(); }
    if (hot) for (const [, x, y] of knobs(s)) { c.beginPath(); c.arc(x, y, 6, 0, 7); c.fillStyle = C.bg; c.fill(); c.lineWidth = 2; c.stroke(); }
  }
}
const near = (x, y, [a, b, c, d]) => { const p = c - a, q = d - b, f = Math.max(0, Math.min(1, ((x - a) * p + (y - b) * q) / (p * p + q * q || 1))); return Math.hypot(x - a - f * p, y - b - f * q); };
const hit = (x, y, r) => {
  const sel = selOf();
  if (sel) for (const [k, a, b] of knobs(sel)) if (Math.hypot(x - a, y - b) < r + 6) return [sel, k];
  const all = o.list().filter(s => okDraw(s) && 'thcfrwn'.includes(s.k)).reverse(), W = ts.width();
  for (const s of all) if (s.k === 'n') { const b = box.get(s); if (b && x > b[0] - 5 && x < b[0] + b[2] + 5 && y > b[1] - 5 && y < b[1] + b[3] + 5) return [s, 'all']; }
  for (const s of all) if (segs(s, W).some(g => near(x, y, g) < r)) return [s, 'all'];
  for (const s of all) if (s.k === 'r') { const g = segs(s, W)[0], h = segs(s, W)[1]; if (g && x > Math.min(g[0], g[2]) && x < Math.max(g[0], g[2]) && y > Math.min(h[1], h[3]) && y < Math.max(h[1], h[3])) return [s, 'all']; }
  return null;
};

  const prim = {attached: p => { prim.update = p.requestUpdate; }, detached: () => { prim.update = () => {}; }, update: () => {}, updateAllViews() {}, paneViews: () => [{zOrder: () => 'top', renderer: () => ({draw: q => q.useMediaCoordinateSpace(({context: c, mediaSize: m}) => { c.save(); paint(c, m.width); c.restore(); })})}]};
  o.series.attachPrimitive(prim);
  return {X, Y, P, at, hit, xy, update: () => prim.update()};
}
sync();
return {KO, SHORT, list: loadDraws, save: t => { const ok = saveDraws(t); redraw(t); syncSoon(); return ok; }, tickers, onChange: f => { subs.add(f); return () => subs.delete(f); }, newId, bury, stamp, fixSplit, tvUrl, view, sync, openSync, paintSync, synced: () => !!lsGet(SK, {}).token, pause: v => { paused = v; if (!v) sync(); }};
})();

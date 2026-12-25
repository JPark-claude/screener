/* 분봉 공용 코드 (목록의 작은 차트와 큰 차트가 같이 쓴다) → window.IN
   c/i/<티커>.json 에 1분봉(최근 2거래일)·5분봉(20거래일)·60분봉(1년)이 들어 있다 (scan.py가 30분마다 받음).
   3분은 1분에서, 10·15·30분은 5분에서, 120·240분은 60분에서 묶는다. 묶음은 그날 첫 봉(장 시작)부터 센다.
   시각은 거래소 현지 시각을 UTC인 것처럼 넣은 초 (미국 종목이면 뉴욕 시각). 봉 모양: {t, e, o, h, l, c, v, ev: []}
   신호: 파일의 e[분] = [[기준 분봉 첫 시각부터 몇 분 뒤 봉인지, n의 번호]] — scan.py가 그 분봉으로 같은 국면 규칙을 계산해 넣음 */
(function () {
  'use strict';
  const MINS = [1, 3, 5, 10, 15, 30, 60, 120, 240];
  const BASE = m => (m < 5 ? 1 : m < 60 ? 5 : 60);
  const SPAN = {1: '최근 2거래일', 5: '최근 20거래일', 60: '최근 1년'};
  const cname = t => String(t).replace(/[^A-Za-z0-9.-]/g, '_') + '.json';
  const cache = new Map();

  function load(t) {
    if (!cache.has(t)) {
      cache.set(t, fetch('c/i/' + cname(t), {cache: 'no-cache'})
        .then(r => { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
        .catch(e => { cache.delete(t); throw e; }));
    }
    return cache.get(t);
  }

  function decode(e) {
    const n = e.c.length, out = new Array(n), gap = new Map(e.g || []), q = e.q;
    const r = x => Math.round(x * q * 1e6) / 1e6;  // 부동소수 찌꺼기 정리
    let t = e.t0, c = 0;
    for (let i = 0; i < n; i++) {
      if (i) t += (gap.get(i) || 1) * e.st;
      c += e.c[i];
      const o = c + e.o[i], h = c + e.h[i], l = c + e.l[i];
      out[i] = {t, e: t, o: r(o), h: r(Math.max(h, o, c)), l: r(Math.min(l, o, c)), c: r(c), v: e.v[i] * e.vq, ev: []};
    }
    return out;
  }

  function group(bars, m) {
    const out = [], span = m * 60;
    let day = null, first = 0, k = null;
    for (const x of bars) {
      const d = Math.floor(x.t / 86400);
      if (d !== day) { day = d; first = x.t; }
      const key = d * 1e5 + Math.floor((x.t - first) / span), last = out[out.length - 1];
      if (last && key === k) { last.h = Math.max(last.h, x.h); last.l = Math.min(last.l, x.l); last.c = x.c; last.v += x.v; last.e = x.t; }
      else { out.push({t: x.t, e: x.t, o: x.o, h: x.h, l: x.l, c: x.c, v: x.v, ev: []}); k = key; }
    }
    return out;
  }

  /* J: load()가 준 파일, m: 분 → 봉 배열 (없으면 빈 배열) */
  function bars(J, m) {
    const b = BASE(m), e = J && J.s && J.s[b];
    if (!e) return [];
    J._d = J._d || {};
    const key = 'm' + m;
    if (J._d[key]) return J._d[key];
    if (!J._d[b]) J._d[b] = decode(e);
    const out = m === b ? J._d[b].map(x => ({...x, ev: []})) : group(J._d[b], m);
    const at = new Map(out.map((x, i) => [x.t, i]));
    for (const [off, k] of (J.e && J.e[m]) || []) { const i = at.get(e.t0 + off * 60), n = J.n[k]; if (i != null && n && !out[i].ev.includes(n)) out[i].ev.push(n); }
    return (J._d[key] = out);
  }

  const hm = s => { const d = new Date(s * 1000); return String(d.getUTCHours()).padStart(2, '0') + ':' + String(d.getUTCMinutes()).padStart(2, '0'); };
  const note = m => `${m}분봉 · 이동평균·볼린저200도 ${m}분봉 단위 · ${SPAN[BASE(m)]} · 30분마다 갱신이라 최대 30분 늦음 · 신호도 ${m}분봉 기준으로 계산(참고용)`;

  window.IN = {MINS, BASE, SPAN, load, bars, hm, note, drop: t => cache.delete(t)};
})();

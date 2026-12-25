"""매수 신호 텔레그램 알림.

스캔이 저장한 results/latest.json 을 읽어,
  1) 새로 나온 매수 신호를 한 번씩만 보내고 (종목·신호·날짜가 같으면 다시 보내지 않음)
  2) 장 마감 뒤 하루 한 번 요약(매수 후보 상위, 강한 테마)을 보낸다.
이미 보낸 알림은 state 파일(JSON)에 남긴다. GitHub Actions에서는 홈페이지에 alerts.json 으로 올려 두고
다음 실행 때 내려받아 이어 쓴다.

환경변수
  TELEGRAM_BOT_TOKEN   @BotFather 에서 받은 봇 토큰
  TELEGRAM_CHAT_ID     받을 채팅 ID (여러 개면 쉼표로)
  ALERT_MIN_SCORE      알림을 보낼 최소 점수 (기본 5)
  ALERT_SIGNALS        알림 대상 신호 이름(쉼표, 일부만 맞아도 됨). 비우면 기본 목록
  SITE_URL             메시지에 넣을 홈페이지 주소

예)
  python -m screener.notify --data results/latest.json --state alerts.json --dry-run
  python -m screener.notify --test        # 연결 확인 메시지 한 통
"""
from __future__ import annotations

import argparse
import html
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

DEFAULT_SIGNALS = [
    "첫 세력선 돌파",
    "상한밴드 다지기",
    "다지기 후 분출",
    "매수2국면",  # 힛트선 지지 포함
    "속임형 하락 후 반등",
    "기준선 돌파",
    "기준선 상승각 탄생",
    "볼린저200 상한 돌파",
    "2060데드 단기매수",
    "매수4국면 반등",
    "매수1국면",
]
MAX_LEN = 3900  # 텔레그램 한 메시지 4096자 제한보다 조금 작게


# ---------------------------------------------------------------- 고르기
def pick_alerts(data: dict, state: dict, min_score: int, signals: list[str]) -> list[dict]:
    """새로 보낼 매수 신호. 종목(또는 테마 ETF)마다 한 항목으로 묶는다."""
    sent = state.get("sent", {})
    last = data["date"]
    out = []

    def consider(kind, t, name, sc, sigs, extra):
        if sc < min_score:
            return
        new = [s for s in sigs if s[1] == "매수" and s[2] == last and any(k in s[0] for k in signals)
               and f"{t}|{s[0]}|{s[2]}" not in sent]
        if new:
            out.append({"kind": kind, "t": t, "n": name, "sc": sc, "new": new, "all": sigs, **extra})

    for s in data.get("stocks", []):
        consider("종목", s["t"], s.get("n", ""), s["sc"], s["sig"],
                 {"p": s.get("p"), "tgt": s.get("tgt"), "sec": s.get("s"), "st": s.get("st", "")})
    for x in data.get("themes", []):
        # 테마 ETF는 점수 기준을 2점 낮춘다 (ETF는 신호가 덜 겹친다)
        if x["sc"] >= min_score - 2:
            consider("테마", x["etf"], x["name"], min_score, x["sig"], {"p": x.get("p"), "st": x.get("state", ""), "real": x["sc"]})
    out.sort(key=lambda a: (a["kind"] != "종목", -a.get("real", a["sc"])))
    return out


def mark_sent(state: dict, alerts: list[dict]) -> None:
    sent = state.setdefault("sent", {})
    for a in alerts:
        for s in a["new"]:
            sent[f"{a['t']}|{s[0]}|{s[2]}"] = s[2]


def prune(state: dict, keep_days: int = 14) -> None:
    cut = (date.today() - timedelta(days=keep_days)).isoformat()
    state["sent"] = {k: v for k, v in state.get("sent", {}).items() if v >= cut}
    state["summaries"] = [d for d in state.get("summaries", []) if d >= cut]


# ---------------------------------------------------------------- 메시지
e = lambda v: html.escape(str(v), quote=False)


def money(v) -> str:
    return "–" if v is None else f"${v:,.2f}"


def fmt_alerts(data: dict, alerts: list[dict], site: str | None) -> list[str]:
    live = data.get("session") == "장중"
    head = f"<b>매수 신호 {len(alerts)}건</b> · {data['date']} {'장중(미확정)' if live else '종가'}"
    lines = []
    for a in alerts:
        names = ", ".join(s[0] for s in a["new"])
        if a["kind"] == "종목":
            lines.append(
                f"<b>{e(a['t'])}</b> {e(a['n'][:28])} <b>{a['sc']:+d}</b>\n"
                f"  {e(names)}\n  {money(a['p'])} · 1차 목표(세력선) {money(a.get('tgt'))} · {e(a['st'].split(' /')[0])}"
            )
        else:
            lines.append(f"[테마] <b>{e(a['t'])}</b> {e(a['n'])} <b>{a['real']:+d}</b>\n  {e(names)} · {e(a['st'].split(' /')[0])}")
    tail = []
    if live:
        tail.append("장중 신호는 종가가 확정되면 사라질 수 있습니다.")
    if site:
        tail.append(f'<a href="{e(site)}">홈페이지에서 차트 보기</a>')
    return chunk(head, lines, tail)


def fmt_summary(data: dict, site: str | None, top: int = 10) -> list[str]:
    S = data.get("stocks", [])
    buys = sorted([s for s in S if s["sc"] > 0], key=lambda s: -s["sc"])[:top]
    nb, ns = sum(s["sc"] > 0 for s in S), sum(s["sc"] < 0 for s in S)
    head = f"<b>장 마감 요약</b> · {data['date']}\n매수 쪽 {nb}종목 · 매도 쪽 {ns}종목"
    idx = [f"{e(x['name'])} {x['close']:,.2f} · {e(x['state'].split(' /')[0])}" for x in data.get("indexes", [])]
    lines = ["<b>지수</b>\n" + "\n".join(idx)] if idx else []
    th = sorted(data.get("themes", []), key=lambda x: -x["sc"])
    if th:
        lines.append("<b>강한 테마</b> " + ", ".join(f"{e(x['name'])}({e(x['etf'])} {x['sc']:+d})" for x in th[:5]))
        lines.append("<b>약한 테마</b> " + ", ".join(f"{e(x['name'])}({e(x['etf'])} {x['sc']:+d})" for x in th[::-1][:5]))
    if buys:
        lines.append(f"<b>매수 후보 상위 {len(buys)}</b>\n" + "\n".join(
            f"{e(s['t'])} <b>{s['sc']:+d}</b> {e(', '.join(x[0] for x in s['sig'] if x[1] == '매수')[:60])}" for s in buys))
    tail = [f'<a href="{e(site)}">홈페이지</a>'] if site else []
    return chunk(head, lines, tail)


def chunk(head: str, lines: list[str], tail: list[str]) -> list[str]:
    msgs, cur = [], head
    for ln in lines:
        if len(cur) + len(ln) + 2 > MAX_LEN:
            msgs.append(cur)
            cur = "(이어서)"
        cur += "\n\n" + ln
    if tail:
        t = "\n\n" + "\n".join(tail)
        if len(cur) + len(t) > MAX_LEN:
            msgs.append(cur)
            cur = t.strip()
        else:
            cur += t
    msgs.append(cur)
    return msgs


# ---------------------------------------------------------------- 보내기
def send(token: str, chats: list[str], text: str) -> None:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for chat in chats:
        body = urllib.parse.urlencode(
            {"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true"}
        ).encode()
        with urllib.request.urlopen(urllib.request.Request(url, data=body), timeout=20) as r:
            res = json.load(r)
        if not res.get("ok"):
            raise RuntimeError(f"텔레그램 오류: {res}")


def rsi_alerts(data: dict, state: dict, site: str | None) -> list[str]:
    """지수 ETF RSI가 새 구간(60·70·40·30)에 들어가면 한 번 알린다. 같은 구간에 머무는 동안은 다시 안 보냄."""
    rows = data.get("rsi") or []
    first = "rsi" not in state
    last = state.setdefault("rsi", {})
    lines = []
    for r in rows:
        prev = last.get(r["t"])
        if r.get("code") and r["code"] != prev and not first:
            lines.append(f"<b>{e(r['t'])}</b> {e(r['name'])} RSI <b>{r['rsi']:.1f}</b> → <b>{e(r['label'])}</b>"
                         f"  (${r['p']:,.2f}, {r['chg']:+.2f}%)")
        last[r["t"]] = r.get("code")  # 구간을 벗어나면 None으로 돌아가, 다시 들어오면 또 알린다
    if not lines:
        return []
    live = " · 장중(미확정)" if data.get("session") == "장중" else ""
    tail = [f'<a href="{e(site)}">홈페이지</a>'] if site else []
    return chunk(f"<b>RSI 알림</b> · 일봉 RSI(14){live}", lines, tail)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="매수 신호 텔레그램 알림")
    p.add_argument("--data", default="results/latest.json")
    p.add_argument("--state", default="results/alerts.json", help="보낸 알림 기록(읽기)")
    p.add_argument("--state-out", help="기록을 쓸 경로 (기본: --state)")
    p.add_argument("--dry-run", action="store_true", help="보내지 않고 출력만")
    p.add_argument("--test", action="store_true", help="연결 확인 메시지만 보냄")
    a = p.parse_args(argv)

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chats = [c.strip() for c in os.environ.get("TELEGRAM_CHAT_ID", "").split(",") if c.strip()]
    site = os.environ.get("SITE_URL") or None
    min_score = int(os.environ.get("ALERT_MIN_SCORE") or 5)
    signals = [s.strip() for s in (os.environ.get("ALERT_SIGNALS") or "").split(",") if s.strip()] or DEFAULT_SIGNALS
    can_send = bool(token and chats) and not a.dry_run
    if not can_send and not a.dry_run:
        print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 가 없어 알림을 건너뜁니다.")

    if a.test:
        msg = "스크리너 알림이 연결됐습니다." + (f'\n<a href="{e(site)}">홈페이지</a>' if site else "")
        print(msg)
        if can_send:
            send(token, chats, msg)
        return 0

    data = json.loads(Path(a.data).read_text(encoding="utf-8"))
    sp = Path(a.state)
    try:
        state = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    except ValueError:
        state = {}
    first_run = "sent" not in state

    alerts = pick_alerts(data, state, min_score, signals)
    msgs = []
    if first_run:
        # 기록이 없으면(처음, 또는 기록을 못 받음) 쌓인 신호를 한꺼번에 보내지 않고 기록만 한다
        msgs.append(f"알림을 시작합니다. 지금 떠 있는 매수 신호 {len(alerts)}건은 기록만 하고, 다음부터 새로 나오는 신호를 보냅니다."
                    + (f'\n<a href="{e(site)}">홈페이지</a>' if site else ""))
    elif alerts:
        msgs += fmt_alerts(data, alerts, site)
    msgs += rsi_alerts(data, state, site)
    if data.get("session") == "마감" and data["date"] not in state.get("summaries", []) and not first_run:
        msgs += fmt_summary(data, site)
        state.setdefault("summaries", []).append(data["date"])
    elif first_run:
        state.setdefault("summaries", []).append(data["date"])

    for m in msgs:
        print(m, "\n" + "-" * 40)
        if can_send:
            send(token, chats, m)
    if can_send or a.dry_run or not (token and chats):
        # 보내지 못하는 설정이어도 기록은 남겨, 나중에 켰을 때 쌓인 알림이 몰려오지 않게 한다
        mark_sent(state, alerts)
    prune(state)
    out = Path(a.state_out or a.state)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(state, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"새 신호 {len(alerts)}건 · 메시지 {len(msgs)}통 {'보냄' if can_send else '(보내지 않음)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

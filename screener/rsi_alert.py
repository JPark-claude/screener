"""지수 ETF 일봉 RSI 구간 알림 (VOO·QQQ·SOXX·IWM).

RSI 70 이상 과매수 부분 익절 · 60 이상 과매수 주의 · 40 이하 과매도 관찰 · 30 이하 과매도 분할매수
"""
from __future__ import annotations

import pandas as pd

from .indicators import rsi

RSI_ETFS = {"VOO": "S&P 500", "QQQ": "나스닥 100", "SOXX": "반도체", "IWM": "러셀 2000"}
RSI_N = 14

# (코드, 문구, 조건) - 위에서부터 먼저 맞는 것
LEVELS = [
    ("ob2", "과매수 부분 익절", lambda r: r >= 70),
    ("ob1", "과매수 주의", lambda r: r >= 60),
    ("os2", "과매도 분할매수", lambda r: r <= 30),
    ("os1", "과매도 관찰", lambda r: r <= 40),
]


def level(r) -> tuple[str | None, str | None]:
    if r is None or r != r:
        return None, None
    for code, label, test in LEVELS:
        if test(r):
            return code, label
    return None, None


def rsi_rows(prices: dict) -> list[dict]:
    """ETF마다 오늘 RSI, 어제 RSI, 구간, 최근 60일 RSI."""
    rows = []
    for t, name in RSI_ETFS.items():
        df = prices.get(t)
        if df is None or len(df) < RSI_N + 2:
            continue
        r = rsi(df["Close"], RSI_N)
        now, prev = float(r.iloc[-1]), float(r.iloc[-2])
        code, label = level(now)
        pcode, _ = level(prev)
        c = df["Close"]
        rows.append({
            "t": t, "name": name,
            "rsi": round(now, 1), "prev": round(prev, 1),
            "code": code, "label": label,
            "new": code is not None and code != pcode,  # 오늘 이 구간에 새로 들어옴
            "p": round(float(c.iloc[-1]), 2), "chg": round((float(c.iloc[-1]) / float(c.iloc[-2]) - 1) * 100, 2),
            "date": df.index[-1].strftime("%Y-%m-%d"),
            "h": [None if v != v else round(float(v), 1) for v in r.tail(60)],
        })
    return rows

"""이동평균선과 볼린저200밴드.

책의 이평선 명칭
  5일 생명선 · 14일 힛트선 · 20일 세력선 · 60일 수급선
  120일 경기선 · 240일 기준선 · 480일 성장선
볼린저200밴드: 200일 이평 ±2σ 상·하한선, 중심선은 240일 기준선(2권).
"""
from __future__ import annotations

import pandas as pd

MA_NAMES = {
    5: "생명선",
    14: "힛트선",
    20: "세력선",
    60: "수급선",
    120: "경기선",
    240: "기준선",
    480: "성장선",
}


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """OHLCV(Open, High, Low, Close, Volume) 데이터에 지표 열을 추가한다."""
    out = df.copy()
    c = out["Close"]
    for n in MA_NAMES:
        out[f"ma{n}"] = c.rolling(n, min_periods=n).mean()
    out["ma200"] = c.rolling(200, min_periods=200).mean()
    sd200 = c.rolling(200, min_periods=200).std(ddof=0)
    out["bb_upper"] = out["ma200"] + 2 * sd200
    out["bb_lower"] = out["ma200"] - 2 * sd200
    out["bb_width"] = (out["bb_upper"] - out["bb_lower"]) / out["ma240"]
    out["vol_ma20"] = out["Volume"].rolling(20, min_periods=1).mean()
    return out


def slope(s: pd.Series, n: int = 5) -> pd.Series:
    """n봉 전 대비 변화율(%). 이평선의 '상승각/하락각' 판단에 쓴다."""
    return (s / s.shift(n) - 1) * 100


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """RSI (Wilder 방식, 기본 14일)."""
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
    rs = up / dn
    return 100 - 100 / (1 + rs)

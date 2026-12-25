"""스캔 결과를 한 장짜리 HTML 페이지로 만든다 (데이터가 페이지 안에 들어 있어 파일만 열면 된다)."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pandas as pd

from .signals import KIND, NOTES, Config, bar_history

CHART_DAYS = 360  # 지수 미니 차트에 넣는 종가 수


def chart_name(ticker: str) -> str:
    """차트 파일 이름 (페이지의 JS와 같은 규칙)."""
    return re.sub(r"[^A-Za-z0-9.-]", "_", ticker) + ".json"


def chart_payload(df: pd.DataFrame, history=()) -> dict:
    """종목 하나의 일봉 전체 + 과거 신호. 크기를 줄이려고 날짜는 전날과의 차이(일)로 넣는다."""
    when = [(df.index[i], n) for i, n in history if i < len(df)]
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    # 1970-01-01부터 며칠째인지 (pandas 버전마다 날짜 내부 단위(ns·s 등)가 달라 asi8을 쓰지 않는다)
    days = [int(x) for x in (df.index.tz_localize(None).normalize() - pd.Timestamp("1970-01-01")).days] if df.index.tz is not None else [int(x) for x in (df.index.normalize() - pd.Timestamp("1970-01-01")).days]
    dd = [days[0]] + [b - a for a, b in zip(days, days[1:])] if days else []
    pos = {k: j for j, k in enumerate(df.index)}
    history = [(pos[k], n) for k, n in when if k in pos]
    return {
        "d": dd,
        "o": [_r(x) for x in df["Open"]],
        "h": [_r(x) for x in df["High"]],
        "l": [_r(x) for x in df["Low"]],
        "c": [_r(x) for x in df["Close"]],
        "v": [int(float(f"{x:.3g}")) if x == x else 0 for x in df["Volume"]],
        "e": [[i, n] for i, n in history],
    }


# 분봉: 1분봉(최근 2거래일)·5분봉(20거래일)·60분봉(1년)만 받아 두고, 3분은 1분에서, 10·15·30분은 5분에서,
# 120·240분은 60분에서 페이지가 묶는다. 시각은 거래소 현지 시각을 UTC인 것처럼 넣는다(차트 눈금이 현지 시각으로 보이게)
INTRADAY_KEEP = {1: 2, 5: 20, 60: None}  # 간격(분): 남길 거래일 수 (None = 받은 것 전부)
INTRADAY_MINS = [1, 3, 5, 10, 15, 30, 60, 120, 240]
INTRADAY_BASE = lambda m: 1 if m < 5 else 5 if m < 60 else 60


def group_minutes(df: pd.DataFrame, m: int) -> pd.DataFrame:
    """분봉을 m분봉으로 묶는다. 그날 첫 봉(장 시작)부터 m분씩 (static/intraday.js 의 group과 같은 규칙)"""
    t = df.index
    day = t.normalize()
    first = pd.Series(t, index=t).groupby(day).transform("min").to_numpy()
    key = day.asi8 // 1 + ((t - first) // pd.Timedelta(minutes=m)).to_numpy()  # 같은 날 안에서만 비교하므로 단위 무관
    g = df.groupby(key, sort=False)
    out = pd.DataFrame({"Open": g["Open"].first(), "High": g["High"].max(), "Low": g["Low"].min(),
                        "Close": g["Close"].last(), "Volume": g["Volume"].sum()})
    out.index = pd.DatetimeIndex(pd.Series(t, index=t).groupby(key, sort=False).first().to_numpy())
    return out


def intraday_payload(frames: dict, signals: bool = True) -> dict | None:
    """{간격(분): 분봉 df(현지 시각, tz 없음)} → {"s": {간격: …}}. 파일을 줄이려고 정수로 넣는다.
    t0: 첫 봉 시각(초), st: 간격(초), g: [[i, 칸 수]] 바로 앞 봉과 1칸이 아닌 곳(밤·주말), q: 가격 단위,
    c: 종가(첫 값은 q 단위 정수, 다음부터 앞 봉과의 차이), o·h·l: 종가와의 차이(q 단위), vq: 거래량 단위, v: 거래량÷vq."""
    out, base = {}, {}
    for m, df in frames.items():
        if df is None or df.empty:
            continue
        df = df.dropna(subset=["Open", "High", "Low", "Close"])
        keep = INTRADAY_KEEP.get(m)
        if keep:
            days = df.index.normalize().unique()[-keep:]
            df = df[df.index.normalize().isin(days)]
        if df.empty or df["Close"].max() <= 0:
            continue
        base[m] = df
        sec = ((df.index - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1)).astype("int64").tolist()
        st = m * 60
        gaps = [int((b - a) // st) for a, b in zip(sec, sec[1:])]
        q = 10.0 ** (math.floor(math.log10(float(df["Close"].max()))) - 4)  # 유효숫자 5자리
        iq = lambda col: [int(round(float(x) / q)) for x in df[col]]
        c, o, h, l = iq("Close"), iq("Open"), iq("High"), iq("Low")
        vol = df["Volume"].fillna(0).astype(float)
        med = float(vol[vol > 0].median()) if (vol > 0).any() else 1.0
        vq = 10 ** max(0, math.floor(math.log10(med)) - 1) if med >= 1 else 1  # 보통 봉이 두세 자리 수가 되게
        out[str(m)] = {
            "t0": sec[0], "st": st, "g": [[k + 1, d] for k, d in enumerate(gaps) if d != 1],
            "q": float(f"{q:g}"), "c": [c[0]] + [b - a for a, b in zip(c, c[1:])],
            "o": [a - b for a, b in zip(o, c)], "h": [a - b for a, b in zip(h, c)], "l": [a - b for a, b in zip(l, c)],
            "vq": vq, "v": [int(round(x / vq)) for x in vol],
        }
    if not out:
        return None
    # 분봉마다 같은 국면 규칙으로 계산한 과거 신호: e[분] = [[그 봉 시각 - 기준 분봉 첫 시각(분), 이름 번호]]
    names, ev = [], {}
    for m in INTRADAY_MINS if signals else []:
        b = INTRADAY_BASE(m)
        if b not in base:
            continue
        df = base[b] if m == b else group_minutes(base[b], m)
        t0 = pd.Timestamp(out[str(b)]["t0"], unit="s")
        rows = []
        for i, n in bar_history(df):
            if n not in names:
                names.append(n)
            rows.append([int((df.index[i] - t0) // pd.Timedelta(minutes=1)), names.index(n)])
        if rows:
            ev[str(m)] = rows
    res = {"s": out}
    if ev:
        res["n"], res["e"] = names, ev
    return res


def write_intraday(frames: dict, folder: Path) -> int:
    """{티커: {간격: df}} 를 folder/<티커>.json 으로 쓴다 (c/i/)."""
    folder.mkdir(parents=True, exist_ok=True)
    for f in folder.glob("*.json"):  # 지난 실행의 파일 정리
        f.unlink()
    # 분봉 9가지마다 신호를 계산하느라 종목당 0.2~0.3초 걸려서 CPU 수만큼 나눠 돌린다
    from concurrent.futures import ProcessPoolExecutor
    import os
    items = list(frames.items())
    n = 0
    workers = max(1, min(8, os.cpu_count() or 1))
    if workers > 1 and len(items) > 20:
        with ProcessPoolExecutor(workers) as ex:
            results = ex.map(_intraday_job, items, chunksize=8)
            for t, p in results:
                n += _write_intraday_one(folder, t, p)
    else:
        for it in items:
            n += _write_intraday_one(folder, *_intraday_job(it))
    return n


def _intraday_job(item):
    t, fr = item
    try:
        return t, intraday_payload(fr)
    except Exception as e:  # 한 종목 문제로 전체가 멈추지 않게
        print(f"  분봉 {t} 건너뜀: {e}")
        return t, None


def _write_intraday_one(folder: Path, t: str, p) -> int:
    if not p:
        return 0
    (folder / chart_name(t)).write_text(json.dumps(_clean(p), separators=(",", ":"), allow_nan=False), encoding="utf-8")
    return 1


def chart_list(charts: dict, data: dict) -> dict:
    """큰 차트의 종목 목록 (c/list.json). 신호 종목을 점수 순서대로 먼저, 그다음 지수·섹터·테마·구성종목."""
    names = {x["t"]: x["n"] for x in data["stocks"]}
    for t, n in (
        [(x["sym"], x["name"]) for x in data["indexes"]]
        + [(x["etf"], x["name"]) for x in data["themes"]]
        + [(x["etf"], x["sector"]) for x in data["sectors"]]
        + [(h["t"], h.get("n")) for x in data["themes"] for h in x["h"] if h.get("t")]
    ):
        names.setdefault(t, n)
    items = []
    for t in [*[t for t in names if t in charts], *[t for t in charts if t not in names]]:
        c = charts[t][0]["Close"].dropna()
        if len(c):
            chg = round((float(c.iloc[-1]) / float(c.iloc[-2]) - 1) * 100, 2) if len(c) > 1 and c.iloc[-2] else None
            items.append([t, names.get(t) or "", _r(c.iloc[-1]), chg])
    return {
        "date": data["date"], "generated": data["generated"], "session": data["session"],
        "kinds": {x["name"]: x["kind"] for x in data["legend"]}, "items": items,
    }


def write_charts(charts: dict, folder: Path) -> int:
    """{티커: (df, history)} 를 folder/<티커>.json 으로 쓴다."""
    folder.mkdir(parents=True, exist_ok=True)
    for t, (df, hist) in charts.items():
        (folder / chart_name(t)).write_text(
            json.dumps(_clean(chart_payload(df, hist)), separators=(",", ":"), allow_nan=False), encoding="utf-8"
        )
    return len(charts)


def _r(x):
    """유효숫자 5자리로 줄여 페이지 크기를 줄인다."""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    if x == 0:
        return 0
    d = 5 - int(math.floor(math.log10(abs(x)))) - 1
    return round(float(x), max(d, 0))


def closes_on(df: pd.DataFrame, cal: pd.DatetimeIndex) -> list:
    s = df["Close"].reindex(cal).ffill()
    return [_r(v) for v in s.tolist()]


def sig_list(sigs) -> list:
    return [[s.name, s.kind, s.date.strftime("%Y-%m-%d")] for s in sigs]


def legend(cfg: Config) -> list:
    return [{"name": n, "kind": KIND[n], "w": cfg.weights.get(n, 0), "note": NOTES.get(n, "")} for n in KIND]


def _clean(o):
    """NaN·inf·numpy 숫자를 JSON에 맞게 바꾼다."""
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if hasattr(o, "item"):  # numpy 스칼라
        o = o.item()
    if isinstance(o, float) and not math.isfinite(o):
        return None
    return o


def write_json(data: dict, path: Path) -> Path:
    path.write_text(json.dumps(_clean(data), ensure_ascii=False, allow_nan=False), encoding="utf-8")
    return path


def write_html(data: dict, path: Path) -> Path:
    tpl = (Path(__file__).parent / "report_template.html").read_text(encoding="utf-8")
    js = json.dumps(_clean(data), ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("</", "<\\/")
    path.write_text(tpl.replace("__DATA__", js), encoding="utf-8")
    return path


STATIC = Path(__file__).with_name("static")


def copy_static(folder: Path) -> None:
    """차트 라이브러리와 큰 차트 화면(chart.html)을 결과 폴더에 복사한다."""
    for f in [*STATIC.glob("*.js"), *STATIC.glob("*.html")]:
        (folder / f.name).write_bytes(f.read_bytes())

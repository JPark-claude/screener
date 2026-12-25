"""스캔 결과를 한 장짜리 HTML 페이지로 만든다 (데이터가 페이지 안에 들어 있어 파일만 열면 된다)."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pandas as pd

from .signals import KIND, NOTES, Config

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

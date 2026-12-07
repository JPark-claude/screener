"""스캔 결과를 한 장짜리 HTML 페이지로 만든다 (데이터가 페이지 안에 들어 있어 파일만 열면 된다)."""
from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

from .signals import KIND, NOTES, Config

CHART_DAYS = 360  # 페이지에 넣는 종가 수 (240일선을 120일간 그리기 위해)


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

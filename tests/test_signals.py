import numpy as np
import pandas as pd

from screener.signals import Config, analyze, compute_events
from screener.indicators import add_indicators


def make_df(closes, vol=1000):
    closes = np.asarray(closes, dtype=float)
    idx = pd.bdate_range("2020-01-01", periods=len(closes))
    opens = np.r_[closes[0], closes[:-1]]
    return pd.DataFrame(
        {
            "Open": opens,
            "High": np.maximum(opens, closes) * 1.005,
            "Low": np.minimum(opens, closes) * 0.995,
            "Close": closes,
            "Volume": vol,
        },
        index=idx,
    )


def wave(n, start, drift, amp=0.0, period=30, seed=0):
    t = np.arange(n)
    rng = np.random.default_rng(seed)
    return start * np.exp(drift * t) * (1 + amp * np.sin(2 * np.pi * t / period)) * (1 + rng.normal(0, 0.002, n))


def test_indicators_columns():
    d = add_indicators(make_df(wave(500, 100, 0.001)))
    for c in ["ma5", "ma14", "ma20", "ma60", "ma120", "ma240", "ma480", "bb_upper", "bb_lower"]:
        assert c in d
    assert d["bb_upper"].iloc[-1] > d["ma200"].iloc[-1] > d["bb_lower"].iloc[-1]


def test_gap_rotation_up_and_down():
    up = compute_events(make_df(wave(400, 100, 0.004)))
    assert up["2060 갭회전 상승"].iloc[-1]
    dn = compute_events(make_df(wave(400, 100, -0.004)))
    assert dn["2060 갭회전 하락"].iloc[-1]
    assert not dn["2060 갭회전 상승"].any()


def test_buy1_after_decline():
    closes = np.r_[wave(200, 100, -0.003), wave(40, wave(200, 100, -0.003)[-1], 0.01)]
    ev = compute_events(make_df(closes))
    assert ev["매수1국면"].iloc[200:].any()


def test_buy2_in_gentle_uptrend():
    # 완만한 출렁임: 생명선이 세력선에 붙었다가 데드 없이 반등 → 매수2국면
    ev = compute_events(make_df(wave(400, 100, 0.003, amp=0.015, period=25)))
    assert ev["매수2국면"].any()
    assert not ev["매수3국면"].any()


def test_buy3_repeated_in_choppy_uptrend():
    # 큰 출렁임: 세력선 이탈이 매수2국면 없이 반복 → 매수3국면 연속 경고
    ev = compute_events(make_df(wave(400, 100, 0.003, amp=0.03, period=25)))
    assert ev["매수3국면"].any()
    assert ev["매수3국면 연속"].any()


def test_baseline_breakout():
    down = wave(300, 100, -0.002)
    closes = np.r_[down, wave(200, down[-1], 0.004)]
    ev = compute_events(make_df(closes))
    assert ev["기준선 돌파"].iloc[300:].any()
    assert ev["기준선 상승각 탄생"].iloc[300:].any()


def test_2060_dead_short_buy():
    up = wave(200, 100, 0.002)
    drop = up[-1] * np.exp(-0.012 * np.arange(1, 30))
    closes = list(np.r_[up, drop])
    ev = compute_events(make_df(closes))
    dead_i = np.where(
        (add_indicators(make_df(closes))["ma20"] < add_indicators(make_df(closes))["ma60"]).values
    )[0][0]
    # 데드 발생일 직후 생명선을 올라타는 양봉
    closes = closes[: dead_i + 1] + [closes[dead_i] * 1.06]
    ev = compute_events(make_df(closes))
    assert ev["2060데드 단기매수"].iloc[-1]


def test_analyze_output():
    r = analyze(make_df(wave(500, 100, 0.003, amp=0.03)))
    assert {"date", "close", "state", "signals", "score"} <= r.keys()
    assert r["state"].startswith("강세")


def test_scan_csv_end_to_end(tmp_path):
    from screener.scan import main

    for code, drift in [("AAA", 0.003), ("BBB", -0.003), ("^GSPC", 0.001), ("XLK", 0.002)]:
        df = make_df(wave(600, 100, drift, amp=0.03, seed=len(code)), vol=10**6)
        df.index.name = "Date"
        df.to_csv(tmp_path / f"{code}.csv")
    main(["--csv-dir", str(tmp_path), "--out", str(tmp_path / "out"), "--lookback", "250"])
    out = pd.read_csv(next((tmp_path / "out").glob("screen_*.csv")))
    assert set(out["티커"]) == {"AAA", "BBB"}
    html = next((tmp_path / "out").glob("screen_*.html")).read_text(encoding="utf-8")
    assert "__DATA__" not in html and "AAA" in html and "NaN" not in html
    # 목록에 있는 모든 종목에 차트 파일(전체 기간 일봉 + 과거 신호)이 있어야 한다
    import json
    out_dir = tmp_path / "out"
    assert (out_dir / "lightweight-charts.js").exists()
    for t in out["티커"]:
        c = json.loads((out_dir / "c" / f"{t}.json").read_text(encoding="utf-8"))
        assert len(c["c"]) == len(c["d"]) == len(c["o"]) == len(c["v"]) > 240
        assert all(0 <= i < len(c["c"]) for i, _ in c["e"])
        assert c["d"][0] > 10_000 and all(x >= 1 for x in c["d"][1:])  # 날짜가 1970년으로 뭉치지 않게


def test_chart_dates_any_datetime_unit():
    """pandas 3은 날짜를 초 단위로 담기도 한다. 어느 단위든 같은 날짜가 나와야 한다."""
    from screener import report

    df = make_df(wave(30, 100, 0.001), vol=10**6)
    want = report.chart_payload(df)["d"]
    for unit in ("s", "ms", "us", "ns"):
        d2 = df.copy()
        d2.index = d2.index.as_unit(unit)
        assert report.chart_payload(d2)["d"] == want
    assert want[0] == (df.index[0] - pd.Timestamp("1970-01-01")).days


def test_us_listings_common_stock_only(monkeypatch):
    import screener.scan as scan

    def boom(ex):
        raise RuntimeError("offline")

    monkeypatch.setattr(scan, "_fetch_exchange", boom)  # 내장 목록으로 대체되는지 확인
    lst = scan.load_us_listings(scan.EXCHANGES)
    assert len(lst) > 3000
    assert not lst["Symbol"].str.contains(r"[\^/ ]").any()
    assert not lst["Name"].str.contains("Warrant|Preferred|Notes due", case=False).any()
    assert {"AAPL", "JPM", "COST"} <= set(lst["Symbol"])
    assert lst.set_index("Symbol").at["COST", "Sector"] == "Consumer Staples"


def test_attach_holdings(monkeypatch):
    import types
    import screener.scan as scan

    up, flat = make_df(wave(400, 100, 0.003)), make_df(np.ones(400))
    monkeypatch.setattr(scan, "fetch_holdings", lambda syms: {"XYZ": [("AAA", "A Co", 0.6), ("CCO.TO", "C Co", 0.3), ("CASH", "Money Mkt", 0.1)]})
    monkeypatch.setattr(scan, "fetch_prices", lambda syms, *a, **k: {s: (flat if s == "CASH" else up) for s in syms if s != "NONE"})
    rows = [{"etf": "XYZ"}]
    scan.attach_holdings(rows, {"AAA": up}, scan.Config(), types.SimpleNamespace(years=2))
    h = {x["t"]: x for x in rows[0]["holdings"]}
    assert h["AAA"]["us"] and not h["CCO.TO"]["us"]
    assert "sc" not in h["CASH"]  # 현금성 자산은 점수 없음
    assert rows[0]["hscore"] is not None


def test_band_base_genians_case():
    """저자가 오픈챗에서 든 지니언스(263860) 사례: 26.11.04 다지기 완성, 11.12 분출."""
    from pathlib import Path

    df = pd.read_csv(Path(__file__).parent / "data" / "genians_263860.csv", parse_dates=["Date"], index_col="Date")
    ev = compute_events(df)
    base = [str(d.date()) for d in ev.index[ev["상한밴드 다지기"]]]
    burst = [str(d.date()) for d in ev.index[ev["다지기 후 분출"]]]
    assert base == ["2026-11-04"]
    assert burst == ["2026-11-12"]


def test_semis_follow_soxx_and_solar_split():
    from screener.scan import refine_sectors

    sym = pd.Series(["NVDA", "FSLR", "ASML", "IPGP", "ZZSOL", "AAPL"])
    name = pd.Series(["NVIDIA", "First Solar Inc.", "ASML Holding", "IPG Photonics", "Acme Solar Power Corp", "Apple"])
    sec = pd.Series(["반도체", "반도체", "Technology", "반도체", "Information Technology", "Information Technology"])
    assert refine_sectors(sym, name, sec).tolist() == ["반도체", "태양광", "반도체", "Information Technology", "태양광", "Information Technology"]


def test_first_20ma_breakout():
    """한 달 넘게 세력선 아래 → 잠깐 걸친 실패 돌파는 무시 → 첫 확실한 돌파만."""
    from screener.signals import compute_events

    up = list(np.linspace(100, 130, 80))
    down = list(np.linspace(130, 100, 40))  # 세력선 아래로 눌림
    poke = [104, 104.5, 104.8, 100, 99]  # 3일 걸쳤다가 다시 밀림 (실패)
    flat = list(np.linspace(99, 97, 15))
    jump = [97.5, 108, 110, 111, 112]  # 한방에 쳐올림
    closes = up + down + poke + flat + jump
    ev = compute_events(make_df(np.array(closes), vol=10**6))
    hits = list(np.flatnonzero(ev["첫 세력선 돌파"].to_numpy()))
    jump_day = len(up) + len(down) + len(poke) + len(flat) + 1
    assert jump_day in hits
    assert all(h < len(up) or h >= len(up) + len(down) for h in hits)  # 하락 중에는 없음


def test_first_20ma_breakout_margin():
    """기본은 세력선 위 양봉이면 돌파(S&P 500 2026-12-17, +0.12%). first20_margin을 주면 그만큼 넘어야 돌파."""
    from screener.signals import Config, compute_events

    closes = list(np.linspace(100, 130, 80)) + list(np.linspace(130, 100, 45))
    df = make_df(np.array(closes + [100.0]), vol=10**6)
    s19 = df["Close"].iloc[-20:-1].sum()  # 오늘 종가도 20일선에 들어가므로, 바뀐 20일선 기준으로 gap%가 되게 푼다
    for gap, margin, want in ((0.1, 0.0, True), (0.1, 1.0, False), (1.5, 1.0, True)):
        d2 = df.copy()
        g = 1 + gap / 100
        c = g * s19 / (20 - g)
        d2.iloc[-1, d2.columns.get_loc("Close")] = c
        d2.iloc[-1, d2.columns.get_loc("Open")] = c * 0.98
        d2.iloc[-1, d2.columns.get_loc("High")] = c * 1.01
        d2.iloc[-1, d2.columns.get_loc("Low")] = c * 0.97
        assert bool(compute_events(d2, Config(first20_margin=margin))["첫 세력선 돌파"].iloc[-1]) is want, (gap, margin)

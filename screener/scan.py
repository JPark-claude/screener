"""미국 증시 스크리너 실행기.

예)
  python -m screener.scan                          # S&P 500 전 종목
  python -m screener.scan --universe NASDAQ100
  python -m screener.scan --codes AAPL NVDA MSFT   # 특정 종목만
  python -m screener.scan --only 매수2국면 갭회전    # 이름에 해당 문자열이 든 신호만
  python -m screener.scan --csv-dir ./data         # CSV(Date,Open,High,Low,Close,Volume)로 오프라인 실행

책의 원칙대로 지수 → 업종(섹터 ETF) → 종목 순서로 보여준다.
"""
from __future__ import annotations

import argparse
import io
import sys
from datetime import date
from pathlib import Path

import pandas as pd

from .signals import BUY, SELL, WARN, INFO, Config, analyze

INDEXES = {"^GSPC": "S&P 500", "^IXIC": "나스닥 종합", "^RUT": "러셀 2000"}
SECTOR_ETFS = {
    "XLK": "Information Technology",
    "SMH": "반도체",
    "XLC": "Communication Services",
    "XLY": "Consumer Discretionary",
    "XLF": "Financials",
    "XLV": "Health Care",
    "XLI": "Industrials",
    "XLE": "Energy",
    "XLB": "Materials",
    "XLP": "Consumer Staples",
    "XLU": "Utilities",
    "XLRE": "Real Estate",
}
COLS = ["Open", "High", "Low", "Close", "Volume"]
DATA_DIR = Path(__file__).parent / "data"
SP500_URL = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
NDX_URL = "https://en.wikipedia.org/wiki/Nasdaq-100"
UA = {"User-Agent": "Mozilla/5.0 (screener)"}


# ---------------------------------------------------------------- 종목 목록
def load_sp500() -> pd.DataFrame:
    try:
        import requests

        txt = requests.get(SP500_URL, headers=UA, timeout=20).text
        d = pd.read_csv(io.StringIO(txt))[["Symbol", "Security", "GICS Sector"]]
        d.columns = ["Symbol", "Name", "Sector"]
        if len(d) > 400:
            return d
    except Exception:
        pass
    print("  (S&P 500 목록을 받지 못해 내장된 목록을 씁니다)", file=sys.stderr)
    return pd.read_csv(DATA_DIR / "sp500.csv")


def load_nasdaq100() -> pd.DataFrame:
    import requests

    html = requests.get(NDX_URL, headers=UA, timeout=20).text
    for t in pd.read_html(io.StringIO(html)):
        cols = {str(c) for c in t.columns}
        sym = "Ticker" if "Ticker" in cols else "Symbol" if "Symbol" in cols else None
        if sym and len(t) >= 90:
            name = "Company" if "Company" in cols else sym
            sector = next((c for c in t.columns if "Sector" in str(c)), None)
            return pd.DataFrame(
                {
                    "Symbol": t[sym],
                    "Name": t[name],
                    "Sector": t[sector] if sector is not None else "-",
                }
            )
    raise RuntimeError("나스닥 100 목록 표를 찾지 못했습니다")


def universe(args) -> pd.DataFrame:
    if args.codes:
        uni = pd.DataFrame({"Symbol": [c.upper() for c in args.codes]})
        sp = pd.read_csv(DATA_DIR / "sp500.csv")
        return uni.merge(sp, on="Symbol", how="left").fillna({"Name": uni["Symbol"], "Sector": "-"})
    if args.csv_dir:
        skip = set(INDEXES) | set(SECTOR_ETFS)
        syms = sorted(p.stem for p in Path(args.csv_dir).glob("*.csv") if p.stem not in skip)
        return pd.DataFrame({"Symbol": syms, "Name": syms, "Sector": "-"})
    frames = []
    if "SP500" in args.universe:
        frames.append(load_sp500())
    if "NASDAQ100" in args.universe:
        frames.append(load_nasdaq100())
    return pd.concat(frames).drop_duplicates("Symbol").reset_index(drop=True)


# ---------------------------------------------------------------- 시세
def yahoo_symbol(sym: str) -> str:
    return sym.replace(".", "-")  # BRK.B → BRK-B


def _clean(df: pd.DataFrame | None) -> pd.DataFrame | None:
    if df is None or df.empty:
        return None
    df = df[COLS].dropna()
    return df if len(df) >= 60 else None


def fetch_prices(symbols: list[str], years: float, csv_dir: str | None) -> dict[str, pd.DataFrame]:
    """여러 종목 시세를 한 번에 받는다. 결과 키는 원래 심볼."""
    out: dict[str, pd.DataFrame] = {}
    if csv_dir:
        for s in symbols:
            f = Path(csv_dir) / f"{s}.csv"
            if f.exists():
                df = _clean(pd.read_csv(f, parse_dates=["Date"], index_col="Date"))
                if df is not None:
                    out[s] = df
        return out
    try:
        import yfinance as yf
    except ImportError:
        sys.exit("yfinance 가 필요합니다: pip install -r requirements.txt")
    ymap = {yahoo_symbol(s): s for s in symbols}
    tickers = list(ymap)
    for i in range(0, len(tickers), 100):
        chunk = tickers[i : i + 100]
        raw = yf.download(
            chunk,
            period=f"{int(years * 12)}mo",
            auto_adjust=True,
            group_by="ticker",
            threads=True,
            progress=False,
        )
        for t in chunk:
            try:
                df = raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw
            except KeyError:
                continue
            df = _clean(df)
            if df is not None:
                out[ymap[t]] = df
    return out


# ---------------------------------------------------------------- 출력
def fmt_signals(sigs, kinds=None) -> str:
    return ", ".join(f"{s.name}({s.date:%m/%d})" for s in sigs if kinds is None or s.kind in kinds)


def _summary_line(label: str, r: dict) -> str:
    line = f"  {label:<28} {r['close']:>10,.2f}  {r['state']}"
    if r["signals"]:
        line += f"\n  {'':<28} 신호: {fmt_signals(r['signals'])}"
    return line


def run(args) -> pd.DataFrame:
    cfg = Config(lookback=args.lookback)

    print("=" * 78)
    print("■ 1. 지수 먼저 (추세는 모든 것에 우선한다)")
    idx = fetch_prices(list(INDEXES), args.years, args.csv_dir)
    for sym, name in INDEXES.items():
        if sym in idx:
            print(_summary_line(f"{name} ({sym})", analyze(idx[sym], cfg)))

    sector_score: dict[str, int] = {}
    if not args.no_sectors:
        print("\n■ 2. 업종 (섹터 ETF) - 강한 순")
        etf = fetch_prices(list(SECTOR_ETFS), args.years, args.csv_dir)
        rows = []
        for sym, sec in SECTOR_ETFS.items():
            if sym in etf:
                r = analyze(etf[sym], cfg)
                rows.append((r["score"], sym, sec, r))
                sector_score[sec] = r["score"]
        for score, sym, sec, r in sorted(rows, key=lambda x: -x[0]):
            print(_summary_line(f"{sym} {sec} [{score:+d}]", r))

    uni = universe(args)
    print(f"\n■ 3. 종목 스캔: {len(uni)}종목 시세 받는 중... (최근 {cfg.lookback}거래일 신호)")
    prices = fetch_prices(uni["Symbol"].tolist(), args.years, args.csv_dir)
    meta = uni.set_index("Symbol")

    rows = []
    for sym, df in prices.items():
        last = df.iloc[-1]
        dollar_vol = (df["Close"] * df["Volume"]).tail(20).mean() / 1e6
        if last["Close"] < args.min_price or dollar_vol < args.min_dollar_vol:
            continue
        r = analyze(df, cfg)
        sec = meta.at[sym, "Sector"] if sym in meta.index else "-"
        rows.append(
            {
                "티커": sym,
                "종목": meta.at[sym, "Name"] if sym in meta.index else sym,
                "섹터": sec,
                "종가": round(r["close"], 2),
                "점수": r["score"],
                "섹터점수": sector_score.get(sec),
                "위치": r["state"],
                "매수신호": fmt_signals(r["signals"], {BUY}),
                "매도·주의": fmt_signals(r["signals"], {SELL, WARN}),
                "참고": fmt_signals(r["signals"], {INFO}),
                "세력선(1차목표)": round(r["target_ma20"], 2) if r["target_ma20"] else None,
                "볼린저200상단": round(r["bb_upper"], 2) if r["bb_upper"] else None,
                "거래대금($M)": round(dollar_vol, 1),
                "_names": [s.name for s in r["signals"]],
            }
        )
    res = pd.DataFrame(rows)
    if res.empty:
        print("결과 없음")
        return res
    if args.only:
        keep = res["_names"].apply(lambda ns: any(k in n for k in args.only for n in ns))
        res = res[keep]
    else:
        res = res[res["_names"].str.len() > 0]
    res = res.sort_values(["점수", "섹터점수"], ascending=False).drop(columns="_names")

    pd.set_option("display.unicode.east_asian_width", True)
    pd.set_option("display.width", 250)
    pd.set_option("display.max_colwidth", 60)
    show = ["티커", "종목", "종가", "점수", "섹터", "위치", "매수신호", "매도·주의", "참고"]
    print("\n▲ 매수 후보 (점수 높은 순)")
    print(res[res["점수"] > 0][show].head(args.show).to_string(index=False))
    print("\n▼ 매도·회피 (점수 낮은 순)")
    print(res[res["점수"] < 0].sort_values("점수")[show].head(args.show).to_string(index=False))

    if len(res) and res["섹터"].nunique() > 1:
        print("\n■ 섹터별 신호 분포 (주도 업종 찾기)")
        g = res.assign(
            매수=res["점수"] > 0,
            매도=res["점수"] < 0,
        ).groupby("섹터").agg(종목수=("티커", "size"), 매수=("매수", "sum"), 매도=("매도", "sum"), 평균점수=("점수", "mean"))
        print(g.sort_values("평균점수", ascending=False).round(2).to_string())

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    f = out / f"screen_{date.today():%Y%m%d}.csv"
    res.to_csv(f, index=False, encoding="utf-8-sig")
    print(f"\n전체 결과 저장: {f}")
    return res


def main(argv=None):
    p = argparse.ArgumentParser(description="돈의 흐름 국면 스크리너 (미국 증시)")
    p.add_argument("--universe", nargs="+", default=["SP500"], choices=["SP500", "NASDAQ100"])
    p.add_argument("--codes", nargs="+", help="티커 직접 지정 (예: AAPL NVDA)")
    p.add_argument("--only", nargs="+", help="신호 이름에 이 문자열이 든 종목만 (예: 매수2국면 갭회전 기준선)")
    p.add_argument("--lookback", type=int, default=3, help="최근 N거래일 신호")
    p.add_argument("--years", type=float, default=3, help="불러올 기간(년). 240·480일선 때문에 2년 이상 권장")
    p.add_argument("--min-price", type=float, default=5.0, help="최소 주가($)")
    p.add_argument("--min-dollar-vol", type=float, default=10.0, help="최소 20일 평균 거래대금($M)")
    p.add_argument("--no-sectors", action="store_true", help="섹터 ETF 분석 생략")
    p.add_argument("--csv-dir", help="CSV 폴더로 오프라인 실행")
    p.add_argument("--show", type=int, default=30)
    p.add_argument("--out", default="results")
    run(p.parse_args(argv))


if __name__ == "__main__":
    main()

"""미국 증시 스크리너 실행기.

예)
  python -m screener.scan                          # 미국 상장 전 종목(NASDAQ·NYSE·AMEX 보통주)
  python -m screener.scan --universe SP500         # S&P 500만
  python -m screener.scan --universe NASDAQ NYSE   # 거래소 지정
  python -m screener.scan --codes AAPL NVDA MSFT   # 특정 종목만
  python -m screener.scan --only 매수2국면 갭회전    # 이름에 해당 문자열이 든 신호만
  python -m screener.scan --csv-dir ./data         # CSV(Date,Open,High,Low,Close,Volume)로 오프라인 실행

책의 원칙대로 지수 → 업종(섹터 ETF) → 종목 순서로 보여준다.
"""
from __future__ import annotations

import argparse
import io
import sys
import time
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

import pandas as pd

from . import report
from .rsi_alert import RSI_ETFS, rsi_rows
from .signals import BUY, SELL, WARN, INFO, Config, analyze

INDEXES = {"^GSPC": "S&P 500", "^IXIC": "나스닥 종합", "^RUT": "러셀 2000"}
SECTOR_ETFS = {
    "XLK": "Information Technology",
    "SOXX": "반도체",
    "TAN": "태양광",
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
EXCHANGES = ["NASDAQ", "NYSE", "AMEX"]
LISTING_URL = "https://raw.githubusercontent.com/rreichel3/US-Stock-Symbols/main/{0}/{0}_full_tickers.json"
NASDAQ_API = "https://api.nasdaq.com/api/screener/stocks?tableonly=true&download=true&exchange={0}"
# 나스닥 분류 → GICS 섹터 이름 (섹터 ETF와 짝짓기 위해)
SECTOR_ALIAS = {
    "Technology": "Information Technology",
    "Finance": "Financials",
    "Basic Materials": "Materials",
    "Telecommunications": "Communication Services",
    "Miscellaneous": "-",
    "": "-",
}
# 보통주가 아닌 것: 워런트·유닛·권리·우선주·채권·펀드
NON_COMMON = (
    r"Warrant|\bRights?\b|\bUnits?\b|Preferred|\bNotes?\b|Debenture|Subordinated"
    r"|\bFund\b|\bFunds\b|\bETF\b|Exchange Traded|Interest in"
)


# ---------------------------------------------------------------- 테마 ETF
def load_themes(path: str | None = None) -> pd.DataFrame:
    """세부 섹터·테마 ETF 목록 (그룹, 티커, 이름). 기본은 screener/data/theme_etfs.csv."""
    return pd.read_csv(path or DATA_DIR / "theme_etfs.csv", dtype=str).dropna()


def ret_pct(df: pd.DataFrame, n: int) -> float | None:
    c = df["Close"]
    return round((c.iloc[-1] / c.iloc[-n - 1] - 1) * 100, 1) if len(c) > n else None


def scan_themes(args, cfg) -> list[dict]:
    th = load_themes(args.theme_file)
    px = fetch_prices(th["티커"].tolist(), args.years, args.csv_dir)
    rows = []
    for _, t in th.iterrows():
        df = px.get(t["티커"])
        if df is None:
            continue
        r = analyze(df, cfg)
        rows.append({"group": t["그룹"], "etf": t["티커"], "name": t["이름"], "r": r, "df": df,
                     "r20": ret_pct(df, 20), "r60": ret_pct(df, 60)})
    return rows


def fetch_holdings(symbols: list[str]) -> dict[str, list]:
    """ETF 상위 10개 구성종목 [(티커, 이름, 비중)] (Yahoo). 실패하거나 없는 ETF는 빈 목록."""
    try:
        import yfinance as yf
    except ImportError:
        return {}
    from concurrent.futures import ThreadPoolExecutor

    def one(sym):
        try:
            h = yf.Ticker(yahoo_symbol(sym)).funds_data.top_holdings
            return sym, [(str(i), str(r.get("Name", i)), float(r.get("Holding Percent", 0))) for i, r in h.iterrows()]
        except Exception:
            return sym, []

    with ThreadPoolExecutor(max_workers=8) as ex:
        got = dict(ex.map(one, symbols))
    # Yahoo가 가끔 일시적으로 거절한다(Invalid Crumb 등). 빈 것만 천천히 한 번 더
    for sym in [s for s, v in got.items() if not v]:
        time.sleep(0.5)
        got[sym] = one(sym)[1]
    return got


def attach_holdings(theme_rows: list[dict], prices: dict, cfg, args) -> None:
    """테마 ETF마다 구성종목의 국면 분석 결과를 붙인다. 스캔하지 않은 종목(해외 상장 등)은 따로 받는다."""
    hold = fetch_holdings([x["etf"] for x in theme_rows])
    syms = {h[0] for v in hold.values() for h in v}
    need = sorted(s for s in syms if s not in prices)
    extra = fetch_prices(need, args.years, None, yahoo_format=True) if need else {}
    # Yahoo 보유종목의 한국 코드가 .KQ로 오는데 실제로는 .KS인 경우가 있다
    retry = {s: s[:-3] + ".KS" for s in need if s.endswith(".KQ") and s not in extra}
    if retry:
        got = fetch_prices(list(retry.values()), args.years, None, yahoo_format=True)
        for a, b in retry.items():
            if b in got:
                extra[a] = got[b]
    cache: dict[str, dict] = {}
    for x in theme_rows:
        out = []
        for sym, name, w in hold.get(x["etf"], []):
            df = prices.get(sym, extra.get(sym))
            if df is not None and df["Close"].tail(60).nunique() <= 3:
                df = None  # 머니마켓 등 현금성 자산 (가격이 거의 안 움직임)
            if df is None:  # 현금성 자산·받지 못한 종목은 이름과 비중만
                out.append({"t": sym, "n": name, "w": round(w * 100, 1)})
                continue
            shown = retry.get(sym, sym) if sym in retry else sym
            if sym not in cache:
                r = analyze(df, cfg)
                charts = getattr(args, "_charts", None)
                if charts is not None and shown not in charts:
                    charts[shown] = (df, r["history"])
                cache[sym] = {"sc": int(r["score"]), "st": r["state"], "sig": report.sig_list(r["signals"]),
                              "p": report._r(r["close"]), "r20": ret_pct(df, 20)}
            us = "." not in sym and not sym[:1].isdigit()  # 미국 상장(달러) 여부
            out.append({"t": shown, "n": name, "w": round(w * 100, 1), "us": us, **cache[sym]})
        x["holdings"] = out
        scored = [h for h in out if "sc" in h and h["w"] > 0]
        tw = sum(h["w"] for h in scored)
        x["hscore"] = round(sum(h["sc"] * h["w"] for h in scored) / tw, 1) if tw else None


# ---------------------------------------------------------------- 종목 목록
def _fetch_exchange(ex: str) -> pd.DataFrame:
    """거래소 전체 상장 목록(나스닥 스크리너 데이터). GitHub 사본 → 나스닥 API 순으로 시도."""
    import requests

    try:
        rows = requests.get(LISTING_URL.format(ex.lower()), headers=UA, timeout=30).json()
        if len(rows) > 100:
            return pd.DataFrame(rows)
    except Exception:
        pass
    hdr = {**UA, "Accept": "application/json"}
    js = requests.get(NASDAQ_API.format(ex.lower()), headers=hdr, timeout=30).json()
    return pd.DataFrame(js["data"]["rows"])


SEMI, SOLAR = "반도체", "태양광"
# 반도체는 SOXX(NYSE 반도체 지수) 구성에 맞춘다: 칩 설계·제조·장비·소재. 태양광은 따로 묶는다.
SOLAR_TICKERS = {"FSLR", "ENPH", "SEDG", "NXT", "ARRY", "SHLS", "CSIQ", "JKS", "DQ", "SPWR", "TYGO", "FTCI",
                 "ASTI", "TE", "MAXN", "RUN", "NOVA", "SOL", "ZEUS", "SNSC"}
SOLAR_NAME = r"\bsolar|sunpower|sunrun|daqo|jinko"
SEMI_EXTRA = {"ASML", "ENTG", "ONTO", "MKSI", "CAMT", "NVMI", "ACMR", "AEHR", "COHU", "VECO", "ACLS",
              "ASYS", "PI", "VSH", "CEVA", "PDFS"}  # 다른 업종으로 분류된 반도체 장비·소재·IP
NOT_SEMI = {"OSIS", "VIAV", "IPGP", "LASR", "LPTH", "SPCB", "SSM"}  # 나스닥 분류상 반도체지만 실제로는 장비·레이저 등


def refine_sectors(sym: pd.Series, name: pd.Series, sector: pd.Series) -> pd.Series:
    """반도체를 SOXX 기준으로 다듬고 태양광을 떼어 낸다."""
    sym = sym.astype(str)
    solar = sym.isin(SOLAR_TICKERS) | (
        sector.isin([SEMI, "Information Technology", "Utilities", "Industrials"])
        & name.fillna("").str.contains(SOLAR_NAME, case=False, regex=True)
    )
    out = sector.where(~sym.isin(SEMI_EXTRA), SEMI)
    out = out.where(~(sym.isin(NOT_SEMI) & (out == SEMI)), "Information Technology")
    return out.where(~solar, SOLAR)


TV_SCAN = "https://scanner.tradingview.com/america/scan"
TV_SEMI_INDUSTRIES = ["Semiconductors", "Electronic Production Equipment"]  # 트레이딩뷰 업종: 반도체, 반도체·전자 생산장비


def tv_semis() -> pd.DataFrame:
    """트레이딩뷰 스크리너의 미국 시장(NASDAQ·NYSE·AMEX·OTC) 반도체·생산장비 종목.
    컬럼: Symbol, Name, Exchange, Industry, Price, DollarVol($M). 받지 못하면 빈 표."""
    import requests

    body = {
        "columns": ["name", "description", "exchange", "close", "volume", "industry", "subtype"],
        "filter": [
            {"left": "industry", "operation": "in_range", "right": TV_SEMI_INDUSTRIES},
            {"left": "type", "operation": "in_range", "right": ["stock", "dr"]},
        ],
        "options": {"lang": "en"},
        "markets": ["america"],
        "range": [0, 3000],
    }
    try:
        js = requests.post(TV_SCAN, json=body, headers=UA, timeout=30).json()
        rows = [dict(zip(body["columns"], x["d"])) for x in js.get("data", [])]
    except Exception as e:
        print(f"  (트레이딩뷰 반도체 목록을 받지 못했습니다: {e})", file=sys.stderr)
        return pd.DataFrame(columns=["Symbol", "Name", "Exchange", "Industry", "Price", "DollarVol"])
    d = pd.DataFrame(rows)
    if d.empty:
        return pd.DataFrame(columns=["Symbol", "Name", "Exchange", "Industry", "Price", "DollarVol"])
    d = d[~d["name"].astype(str).str.contains(r"[\^/ ]", regex=True) & (d["subtype"].fillna("") != "preferred")]
    # 같은 회사의 OTC 원주(F)·ADR(Y)이 겹치면 거래대금이 큰 하나만 (예: ASML과 ASMLF, KXIAY와 KXHCF)
    key = d["description"].astype(str).str.lower().str.replace(r"[^a-z0-9 ]", "", regex=True).str.split().str[:2].str.join(" ")
    d = d.assign(_k=key, _dv=pd.to_numeric(d["close"], errors="coerce") * pd.to_numeric(d["volume"], errors="coerce"))
    d = d.sort_values("_dv", ascending=False).drop_duplicates("_k")
    price = pd.to_numeric(d["close"], errors="coerce")
    return pd.DataFrame({
        "Symbol": d["name"].astype(str), "Name": d["description"].astype(str).str[:40], "Exchange": d["exchange"],
        "Industry": d["industry"], "Price": price, "DollarVol": price * pd.to_numeric(d["volume"], errors="coerce") / 1e6,
    }).drop_duplicates("Symbol")


def gics_sectors() -> pd.Series:
    """S&P 500 종목의 업종 (반도체 하위업종은 정보기술에서 떼어 '반도체'로)."""
    sp = pd.read_csv(DATA_DIR / "sp500.csv")
    semi = sp.get("SubIndustry", pd.Series("", index=sp.index)).fillna("").str.contains("Semiconductor")
    return sp.assign(Sector=sp["Sector"].where(~semi, SEMI)).set_index("Symbol")["Sector"]


def load_us_listings(exchanges: list[str]) -> pd.DataFrame:
    """미국 상장 보통주 전체. 컬럼: Symbol, Name, Sector, Exchange, Price, DollarVol($M), MarketCap($M)."""
    frames = []
    for ex in exchanges:
        try:
            d = _fetch_exchange(ex).assign(Exchange=ex)
        except Exception as e:
            print(f"  ({ex} 목록을 받지 못해 내장 목록을 씁니다: {e})", file=sys.stderr)
            d = pd.read_csv(DATA_DIR / "us_listings.csv", keep_default_na=False)
            d = d[d["exchange"] == ex].rename(columns={"exchange": "Exchange"})
        frames.append(d)
    d = pd.concat(frames, ignore_index=True)
    d = d[~d["symbol"].str.contains(r"[\^/ ]", regex=True, na=True)]
    d = d[~d["name"].str.contains(NON_COMMON, regex=True, case=False, na=False)]
    num = lambda c: pd.to_numeric(d.get(c, pd.Series(index=d.index, dtype=str)).astype(str).str.replace(r"[$,]", "", regex=True), errors="coerce")
    price, vol, mcap = num("lastsale"), num("volume"), num("marketCap")
    sector = d["sector"].fillna("").map(lambda x: SECTOR_ALIAS.get(x, x))
    industry = d.get("industry", pd.Series("", index=d.index)).fillna("").astype(str).str.strip()
    sector = sector.where(industry != "Semiconductors", SEMI)  # 나스닥 분류의 반도체 업종
    out = pd.DataFrame(
        {
            "Symbol": d["symbol"].str.strip(),
            "Name": d["name"].str.replace(r"\s+(Common Stock|Common Shares|Class [A-C] (Common|Ordinary) (Stock|Shares)|Ordinary Shares).*$", "", regex=True).str.strip(),
            "Sector": sector,
            "Exchange": d["Exchange"],
            "Price": price,
            "DollarVol": price * vol / 1e6,
            "MarketCap": mcap / 1e6,
        }
    ).drop_duplicates("Symbol")
    # S&P 500 종목은 GICS 섹터로 덮어쓴다 (나스닥 분류와 다른 경우가 있음, 예: COST)
    out["Sector"] = out["Symbol"].map(gics_sectors()).fillna(out["Sector"])
    out["Sector"] = refine_sectors(out["Symbol"], out["Name"], out["Sector"])
    return out


def load_sp500() -> pd.DataFrame:
    try:
        import requests

        txt = requests.get(SP500_URL, headers=UA, timeout=20).text
        d = pd.read_csv(io.StringIO(txt))[["Symbol", "Security", "GICS Sector", "GICS Sub-Industry"]]
        d.columns = ["Symbol", "Name", "Sector", "SubIndustry"]
        if len(d) > 400:
            semi = d["SubIndustry"].fillna("").str.contains("Semiconductor")
            d = d.assign(Sector=d["Sector"].where(~semi, SEMI))
            return d.assign(Sector=refine_sectors(d["Symbol"], d["Name"], d["Sector"]))[["Symbol", "Name", "Sector"]]
    except Exception:
        pass
    print("  (S&P 500 목록을 받지 못해 내장된 목록을 씁니다)", file=sys.stderr)
    sp = pd.read_csv(DATA_DIR / "sp500.csv")
    sp = sp.assign(Sector=sp["Symbol"].map(gics_sectors()))
    return sp.assign(Sector=refine_sectors(sp["Symbol"], sp["Name"], sp["Sector"]))[["Symbol", "Name", "Sector"]]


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
        sp = sp.assign(Sector=sp["Symbol"].map(gics_sectors()))
        sp = sp.assign(Sector=refine_sectors(sp["Symbol"], sp["Name"], sp["Sector"]))[["Symbol", "Name", "Sector"]]
        return uni.merge(sp, on="Symbol", how="left").fillna({"Name": uni["Symbol"], "Sector": "-"})
    if args.csv_dir:
        skip = set(INDEXES) | set(SECTOR_ETFS) | set(load_themes(args.theme_file)["티커"])
        syms = sorted(p.stem for p in Path(args.csv_dir).glob("*.csv") if p.stem not in skip)
        return pd.DataFrame({"Symbol": syms, "Name": syms, "Sector": "-"})
    frames = []
    exs = EXCHANGES if "ALL" in args.universe else [u for u in args.universe if u in EXCHANGES]
    if exs:
        lst = load_us_listings(exs)
        n0 = len(lst)
        # 목록의 최근 가격·거래대금·시총으로 1차 거름 (시세를 받을 종목 수를 줄인다).
        # 거래대금은 하루치라 기준의 1/3로 느슨하게 거르고, 정확한 20일 평균은 시세로 다시 거른다.
        keep = (lst["Price"].fillna(0) >= args.min_price) & (lst["DollarVol"].fillna(0) >= args.min_dollar_vol / 3)
        if args.min_mcap:
            keep &= lst["MarketCap"].fillna(0) >= args.min_mcap
        # 반도체는 트레이딩뷰 업종(반도체·생산장비, OTC 포함)까지 넓혀 잡고, 1차 거름에서 빠진 작은 종목도 따로 받는다
        # ('반도체' 전 종목 보기용, 주가 $1·하루 거래대금 $0.05M 이상). 태양광(TAN 기준)과 NOT_SEMI 는 반도체로 바꾸지 않는다
        tv = tv_semis()
        if len(tv):
            solar = tv["Symbol"].isin(SOLAR_TICKERS) | tv["Name"].str.contains(SOLAR_NAME, case=False, regex=True)
            tv = tv[~solar & ~tv["Symbol"].isin(NOT_SEMI)]
            to_semi = lst["Symbol"].isin(tv["Symbol"]) & ~lst["Sector"].isin([SOLAR])
            changed = lst[to_semi & (lst["Sector"] != SEMI)]["Symbol"].tolist()
            lst.loc[to_semi, "Sector"] = SEMI
            if changed:
                print(f"  트레이딩뷰 기준으로 반도체에 넣은 종목 {len(changed)}개: {', '.join(changed[:60])}")
            print(f"  트레이딩뷰 반도체·생산장비 {len(tv):,}종목 (거래소: {tv['Exchange'].value_counts().to_dict()})")
        small = lambda d: (d["Price"].fillna(0) >= 1) & (d["DollarVol"].fillna(0) >= 0.05)
        pool = lst[(lst["Sector"] == SEMI) & ~keep & small(lst)][["Symbol", "Name", "Sector"]]
        if len(tv):
            more = tv[~tv["Symbol"].isin(lst["Symbol"]) & small(tv)]
            pool = pd.concat([pool, more[["Symbol", "Name"]].assign(Sector=SEMI)]).drop_duplicates("Symbol")
            if len(more):
                print(f"  상장 목록에 없던 반도체 {len(more)}종목 추가 (OTC 등): {', '.join(more['Symbol'].head(40))}")
        args._semi_pool = pool
        lst = lst[keep]
        args._listed = n0
        print(f"  상장 보통주 {n0:,}종목 중 가격·거래대금·시총 조건 통과 {len(lst):,}종목")
        frames.append(lst[["Symbol", "Name", "Sector"]])
    if "SP500" in args.universe:
        frames.append(load_sp500())
    if "NASDAQ100" in args.universe:
        ndx = load_nasdaq100()
        ndx["Sector"] = ndx["Sector"].map(lambda x: SECTOR_ALIAS.get(x, x))
        frames.append(ndx)
    return pd.concat(frames).drop_duplicates("Symbol").reset_index(drop=True)


# ---------------------------------------------------------------- 시세
def yahoo_symbol(sym: str) -> str:
    return sym.replace(".", "-")  # BRK.B → BRK-B


# 분봉 시각을 맞출 거래소 시간대 (야후 접미사). 없으면 미국 동부
EX_TZ = {"KS": "Asia/Seoul", "KQ": "Asia/Seoul", "T": "Asia/Tokyo", "HK": "Asia/Hong_Kong", "TW": "Asia/Taipei", "TWO": "Asia/Taipei",
         "SS": "Asia/Shanghai", "SZ": "Asia/Shanghai", "TO": "America/Toronto", "V": "America/Toronto", "L": "Europe/London",
         "DE": "Europe/Berlin", "PA": "Europe/Paris", "AS": "Europe/Amsterdam", "BR": "Europe/Brussels", "SW": "Europe/Zurich",
         "MI": "Europe/Rome", "AX": "Australia/Sydney", "ST": "Europe/Stockholm", "CO": "Europe/Copenhagen", "HE": "Europe/Helsinki",
         "OL": "Europe/Oslo", "MC": "Europe/Madrid", "TA": "Asia/Jerusalem"}


def intraday_symbol(t: str) -> tuple[str, str]:
    """차트 티커 → (야후 심볼, 시간대). 7203.T·005930.KS 같은 해외 코드는 그대로, BRK.B 같은 미국 종목은 BRK-B"""
    head, _, suf = t.rpartition(".")
    if head and (suf in EX_TZ or head.isdigit()):
        return t, EX_TZ.get(suf, "America/New_York")
    return yahoo_symbol(t), "America/New_York"


def fetch_intraday(tickers: list[str], batch: int = 100) -> dict[str, dict]:
    """분봉(1·5·60분, 정규장만)을 묶음으로 받는다. {티커: {1: df, 5: df, 60: df}}. 시각은 거래소 현지 시각(tz 없음)."""
    try:
        import yfinance as yf
    except ImportError:
        return {}
    sym = {t: intraday_symbol(t) for t in tickers}
    out: dict[str, dict] = {}
    for m, per in [(1, "5d"), (5, "1mo"), (60, "1y")]:
        ys = sorted({v[0] for v in sym.values()})
        got = {}
        for i in range(0, len(ys), batch):
            part = ys[i : i + batch]
            try:
                raw = yf.download(part, period=per, interval=f"{m}m", progress=False, group_by="ticker",
                                  threads=True, auto_adjust=True, prepost=False)
            except Exception:
                continue
            for y in part:
                try:
                    df = raw[y] if isinstance(raw.columns, pd.MultiIndex) else raw
                except KeyError:
                    continue
                df = df[COLS].dropna(subset=["Close"])
                if len(df):
                    got[y] = df
        for t, (y, tz) in sym.items():
            df = got.get(y)
            if df is None:
                continue
            idx = df.index
            idx = idx.tz_convert(tz).tz_localize(None) if idx.tz is not None else idx
            out.setdefault(t, {})[m] = df.set_axis(idx)
    return out


def _clean(df: pd.DataFrame | None) -> pd.DataFrame | None:
    if df is None or df.empty:
        return None
    df = df[COLS].dropna()
    return df if len(df) >= 60 else None


def fetch_prices(symbols: list[str], years: float, csv_dir: str | None, yahoo_format: bool = False) -> dict[str, pd.DataFrame]:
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
    ymap = {(s if yahoo_format else yahoo_symbol(s)): s for s in symbols}

    def grab(tickers: list[str]) -> None:
        step = 200
        for i in range(0, len(tickers), step):
            chunk = tickers[i : i + step]
            if len(tickers) > step:
                print(f"    시세 받는 중 {i + len(chunk):,}/{len(tickers):,}", file=sys.stderr)
            try:
                raw = yf.download(
                    chunk,
                    period=f"{int(years * 12)}mo",
                    auto_adjust=True,
                    group_by="ticker",
                    threads=True,
                    progress=False,
                )
            except Exception as e:
                print(f"    [실패] {e}", file=sys.stderr)
                continue
            for t in chunk:
                try:
                    df = raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw
                except KeyError:
                    continue
                df = _clean(df)
                if df is not None:
                    out[ymap[t]] = df

    grab(list(ymap))
    missing = [t for t, s in ymap.items() if s not in out]
    if out and 0 < len(missing) <= len(ymap) // 2 and len(missing) > 20:
        grab(missing)  # 일시적인 실패가 많으면 한 번 더
    return out


def market_session(last_bar: pd.Timestamp) -> str:
    """마지막 봉이 오늘 장중의 미확정 봉인지 알려준다 (뉴욕 시간 기준)."""
    ny = datetime.now(ZoneInfo("America/New_York"))
    if last_bar.date() == ny.date() and ny.weekday() < 5 and (9, 30) <= (ny.hour, ny.minute) < (16, 0):
        return "장중"
    return "마감"


# ---------------------------------------------------------------- 출력
def fmt_signals(sigs, kinds=None) -> str:
    return ", ".join(f"{s.name}({s.date:%m/%d})" for s in sigs if kinds is None or s.kind in kinds)


def _summary_line(label: str, r: dict) -> str:
    line = f"  {label:<28} {r['close']:>10,.2f}  {r['state']}"
    if r["signals"]:
        line += f"\n  {'':<28} 신호: {fmt_signals(r['signals'])}"
    return line


# 광통신(광트랜시버·광부품·레이저·광섬유·광 네트워크·SiPh) 종목. 반도체 분류와 겹치는 종목도 있다.
OPTICAL = ["COHR", "LITE", "FN", "CIEN", "AAOI", "POET", "LWLG", "GLW", "ANET", "CRDO", "ALAB", "MRVL", "AVGO",
           "AXTI", "IPGP", "VIAV", "MTSI", "SMTC", "TSEM", "LASR", "LPTH", "EMKR", "CLFD", "ADTN", "NOK", "CSCO", "SIVE"]
WATCH_FILE = Path(__file__).parent / "data" / "watchlist.json"
MARKET_DESK_TICKERS = "https://jpark-claude.github.io/tickers.json"


def load_watchlist(args) -> list[str]:
    """관심종목 티커 목록. 사이트의 관심종목(screener/data/watchlist.json)과 마켓 데스크 관심 종목(tickers.json)을 합친다.
    이 종목들은 신호가 없거나 거래대금 기준에 못 미쳐도 차트·신호를 만든다."""
    out: list[str] = []
    try:
        import json
        out += [str(t) for t in json.loads(WATCH_FILE.read_text(encoding="utf-8"))]
    except (OSError, ValueError):
        pass
    if not args.csv_dir:
        try:
            import requests
            js = requests.get(MARKET_DESK_TICKERS, headers=UA, timeout=15).json()
            out += [str(x.get("t", "")) for x in js if isinstance(x, dict)]
        except Exception as e:  # 마켓 데스크 목록을 못 받아도 스캔은 계속
            print(f"  마켓 데스크 관심 종목을 받지 못함: {e}")
    seen, tickers = set(), []
    for t in out:
        t = t.strip().upper()
        if t and ":" not in t and t not in seen and len(t) <= 10:  # 미국 상장만 (TSE:5802 같은 해외 코드는 뺀다)
            seen.add(t)
            tickers.append(t)
    return tickers


def run(args) -> pd.DataFrame:
    cfg = Config(lookback=args.lookback)

    print("=" * 78)
    print("■ 1. 지수 먼저 (추세는 모든 것에 우선한다)")
    idx = fetch_prices(list(INDEXES), args.years, args.csv_dir)
    idx_res = {}
    charts = args._charts = {}  # 페이지 차트용 {티커: (일봉, 과거 신호)}
    for sym, name in INDEXES.items():
        if sym in idx:
            idx_res[sym] = analyze(idx[sym], cfg)
            charts[sym] = (idx[sym], idx_res[sym]["history"])
            print(_summary_line(f"{name} ({sym})", idx_res[sym]))

    # 지수 ETF RSI 구간 (홈페이지 팝업·텔레그램 알림)
    rsi_px = fetch_prices(list(RSI_ETFS), args.years, args.csv_dir)
    args._rsi = rsi_rows(rsi_px)
    if args._rsi:
        print("  RSI(14): " + " · ".join(f"{r['t']} {r['rsi']:.1f}" + (f" [{r['label']}]" if r["label"] else "") for r in args._rsi))

    sector_score: dict[str, int] = {}
    etf_rows = []
    if not args.no_sectors:
        print("\n■ 2. 업종 (섹터 ETF) - 강한 순")
        etf = fetch_prices(list(SECTOR_ETFS), args.years, args.csv_dir)
        rows = []
        for sym, sec in SECTOR_ETFS.items():
            if sym in etf:
                r = analyze(etf[sym], cfg)
                charts[sym] = (etf[sym], r["history"])
                rows.append((r["score"], sym, sec, r))
                sector_score[sec] = r["score"]
        etf_rows = rows
        for score, sym, sec, r in sorted(rows, key=lambda x: -x[0]):
            print(_summary_line(f"{sym} {sec} [{score:+d}]", r))

    theme_rows = []
    if not args.no_themes:
        print("\n■ 2-2. 세부 섹터·테마 ETF - 강한 순 / 약한 순")
        theme_rows = scan_themes(args, cfg)
        for x in theme_rows:
            charts[x["etf"]] = (x["df"], x["r"]["history"])
        ordered = sorted(theme_rows, key=lambda x: -x["r"]["score"])
        for label, part in (("강한 테마", ordered[:8]), ("약한 테마", ordered[::-1][:8])):
            print(f"  [{label}]")
            for x in part:
                print(_summary_line(f"{x['etf']} {x['name']} [{x['r']['score']:+d}]", x["r"]))

    print("\n■ 3. 종목 목록 준비")
    uni = universe(args)
    print(f"\n■ 3. 종목 스캔: {len(uni):,}종목 (최근 {cfg.lookback}거래일 신호)")
    prices = fetch_prices(uni["Symbol"].tolist(), args.years, args.csv_dir)
    watch = load_watchlist(args)
    if len(uni) and len(prices) < len(uni) * args.min_coverage:
        # 시세를 대부분 못 받았으면 실패로 끝낸다 (자동 갱신이 망가진 페이지를 올리지 않도록)
        sys.exit(f"시세를 받은 종목이 너무 적습니다: {len(prices):,}/{len(uni):,}")
    if len(prices) < len(uni):
        print(f"  시세를 받은 종목 {len(prices):,} / {len(uni):,} (상장 1년 미만·거래정지 등은 빠짐)")
    pool = getattr(args, "_semi_pool", None)
    if pool is not None and len(pool):
        pool = pool[~pool["Symbol"].isin(uni["Symbol"])]
        meta = pd.concat([uni[["Symbol", "Name", "Sector"]], pool]).drop_duplicates("Symbol").set_index("Symbol")
    else:
        pool, meta = None, uni.set_index("Symbol")
    wset = set(watch)
    extra = pool["Symbol"].tolist() if pool is not None else []
    missing = [t for t in dict.fromkeys(watch + OPTICAL + extra) if t not in prices]
    wprices = fetch_prices(missing, args.years, args.csv_dir) if missing else {}
    if watch:
        print(f"  관심종목 {len(watch)}개 (스캔 목록 밖에서 {len(wprices)}개 추가로 받음)")
    args._watch = []  # 관심종목은 신호·거래대금 기준과 상관없이 담는다
    anal = {}  # 분석 결과 재사용 {티커: (결과, 거래대금)}

    rows = []
    for sym, df in list(prices.items()) + list(wprices.items()):
        last = df.iloc[-1]
        dollar_vol = (df["Close"] * df["Volume"]).tail(20).mean() / 1e6
        is_watch = sym in wset
        if sym in wprices or last["Close"] < args.min_price or dollar_vol < args.min_dollar_vol:
            if not is_watch:
                continue
            r = analyze(df, cfg)
            anal[sym] = (r, dollar_vol)
            sec = meta.at[sym, "Sector"] if sym in meta.index else "-"
            args._watch.append(_watch_entry(sym, meta, sec, r, dollar_vol))
            charts[sym] = (df, r["history"])
            continue
        r = analyze(df, cfg)
        anal[sym] = (r, dollar_vol)
        if is_watch:
            sec0 = meta.at[sym, "Sector"] if sym in meta.index else "-"
            args._watch.append(_watch_entry(sym, meta, sec0, r, dollar_vol))
            charts[sym] = (df, r["history"])
        sec = meta.at[sym, "Sector"] if sym in meta.index else "-"
        rows.append(
            {
                "티커": sym,
                "종목": str(meta.at[sym, "Name"] if sym in meta.index else sym)[:32],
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
                "_sigs": r["signals"],
                "_hist": r["history"],
            }
        )
    # 반도체(SOXX 기준)·광통신 전 종목: 신호·거래대금 기준과 상관없이 차트와 상태를 만든다 (주가 $1 미만·거래 거의 없는 종목만 뺀다)
    opt = set(OPTICAL)
    args._semis = []
    for sym, df in list(prices.items()) + list(wprices.items()):
        sec = meta.at[sym, "Sector"] if sym in meta.index else "-"
        if sec != SEMI and sym not in opt:
            continue
        if sym in anal:
            r, dv = anal[sym]
        else:
            dv = (df["Close"] * df["Volume"]).tail(20).mean() / 1e6
            if df["Close"].iloc[-1] < 1 or dv < 0.2:
                continue
            r = analyze(df, cfg)
        e = _watch_entry(sym, meta, sec, r, dv)
        e["g"] = ([SEMI] if sec == SEMI else []) + (["광통신"] if sym in opt else [])
        e["r20"] = ret_pct(df, 20)
        args._semis.append(e)
        charts.setdefault(sym, (df, r["history"]))
    print(f"  반도체·광통신 {len(args._semis)}종목 (반도체 {sum(SEMI in e['g'] for e in args._semis)} · 광통신 {sum('광통신' in e['g'] for e in args._semis)})")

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
    sigs = res.pop("_sigs")
    for t, h in zip(res["티커"], res.pop("_hist")):
        charts[t] = (prices[t], h)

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
    # 섹터 ETF(업종 보드)와 테마 ETF의 구성종목을 한 번에 받는다
    args._sec_hold = {sym: {"etf": sym} for _, sym, _, _ in etf_rows}
    if (theme_rows or etf_rows) and not args.no_holdings and not args.csv_dir:
        print("\n■ 섹터·테마 ETF 구성종목 분석")
        attach_holdings(list(theme_rows) + list(args._sec_hold.values()), prices, cfg, args)
        for x in sorted([x for x in theme_rows if x.get("hscore") is not None], key=lambda x: -x["hscore"])[:5]:
            top = ", ".join(f"{h['t']}({h['sc']:+d})" for h in x.get("holdings", []) if "sc" in h)[:90]
            print(f"  {x['etf']:5} {x['name']:<12} 구성종목 가중점수 {x['hscore']:+.1f}  {top}")
    if not args.no_html:
        h = write_report(args, cfg, res, sigs, prices, idx, idx_res, etf_rows, len(uni), theme_rows)
        print(f"웹페이지 저장: {h}  (브라우저로 열어 보세요)")
    return res


def _watch_entry(sym, meta, sec, r, dollar_vol) -> dict:
    """관심종목 한 줄 (페이지의 stocks 항목과 같은 모양)."""
    return {
        "t": sym,
        "n": str(meta.at[sym, "Name"] if sym in meta.index else sym)[:32],
        "s": sec,
        "p": round(float(r["close"]), 2),
        "sc": int(r["score"]),
        "ss": None,
        "st": r["state"],
        "sig": report.sig_list(r["signals"]),
        "tgt": round(float(r["target_ma20"]), 2) if r["target_ma20"] else None,
        "bbu": round(float(r["bb_upper"]), 2) if r["bb_upper"] else None,
        "dv": round(float(dollar_vol), 1),
    }


def write_report(args, cfg, res, sigs, prices, idx, idx_res, etf_rows, n_uni, theme_rows=()) -> Path:
    """결과를 HTML로 저장한다. 종목별 일봉 차트는 c/<티커>.json 으로 따로 써서, 열 때만 불러온다."""
    base = idx.get("^GSPC")
    if base is None:
        base = max(list(prices.values()) + list(idx.values()), key=len)
    cal = base.index[-report.CHART_DAYS :]
    stocks = []
    for (_, row), sg in zip(res.iterrows(), sigs):
        t = row["티커"]
        d = {
            "t": t,
            "n": row["종목"],
            "s": row["섹터"],
            "p": row["종가"],
            "sc": int(row["점수"]),
            "ss": None if pd.isna(row["섹터점수"]) else int(row["섹터점수"]),
            "st": row["위치"],
            "sig": report.sig_list(sg),
            "tgt": row["세력선(1차목표)"],
            "bbu": row["볼린저200상단"],
            "dv": row["거래대금($M)"],
        }
        stocks.append(d)
    listed = getattr(args, "_listed", None)
    note = (
        f"미국 상장 보통주 {listed:,}종목 중 주가 ${args.min_price:g} 이상, 거래대금 ${args.min_dollar_vol:g}M 이상인 "
        f"{n_uni:,}종목을 보고, 신호가 나온 {len(res):,}종목을 담았습니다."
        if listed
        else f"{n_uni:,}종목을 보고, 신호가 나온 {len(res):,}종목을 담았습니다."
    )
    data = {
        "date": base.index[-1].strftime("%Y-%m-%d"),
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "session": market_session(base.index[-1]) if not args.csv_dir else "마감",
        "lookback": cfg.lookback,
        "cal": [d.strftime("%Y-%m-%d") for d in cal],
        "universe": {"listed": listed, "scanned": n_uni, "with_signals": len(res), "note": note},
        "indexes": [
            {
                "sym": sym,
                "name": INDEXES[sym],
                "close": r["close"],
                "state": r["state"],
                "sc": int(r["score"]),
                "sig": report.sig_list(r["signals"]),
                "c": report.closes_on(idx[sym], cal),
            }
            for sym, r in idx_res.items()
        ],
        "sectors": [
            {"etf": sym, "sector": sec, "sc": int(score), "state": r["state"], "sig": report.sig_list(r["signals"]),
             "h": getattr(args, "_sec_hold", {}).get(sym, {}).get("holdings", []),
             "hs": getattr(args, "_sec_hold", {}).get(sym, {}).get("hscore")}
            for score, sym, sec, r in etf_rows
        ],
        "themes": [
            {
                "group": x["group"], "etf": x["etf"], "name": x["name"], "sc": int(x["r"]["score"]),
                "state": x["r"]["state"], "sig": report.sig_list(x["r"]["signals"]),
                "p": x["r"]["close"], "r20": x["r20"], "r60": x["r60"], "n": len(x["df"]),
                "h": x.get("holdings", []),
                "hs": x.get("hscore"),
            }
            for x in theme_rows
        ],
        "stocks": stocks,
        "watch": getattr(args, "_watch", []),
        "semis": getattr(args, "_semis", []),
        "legend": report.legend(cfg),
        "rsi": getattr(args, "_rsi", []),
    }
    # 열어 둔 페이지가 몇 분마다 확인하는 작은 RSI 파일
    report.write_json({k: data[k] for k in ("date", "generated", "session", "rsi")}, Path(args.out) / "rsi.json")
    charts = getattr(args, "_charts", {})
    cdir = Path(args.out) / "c"
    if cdir.is_dir():  # 지난 실행의 차트 파일 정리 (이 폴더는 스캐너가 만든 것)
        for f in cdir.glob("*.json"):
            f.unlink()
    n = report.write_charts(charts, cdir)
    if not args.csv_dir and not getattr(args, "no_intraday", False):
        t0 = time.time()
        ni = report.write_intraday(fetch_intraday(list(charts)), cdir / "i")
        print(f"분봉 파일 {ni:,}개 저장: {cdir / 'i'} ({time.time() - t0:.0f}초)")
    report.write_json(report.chart_list(charts, data), cdir / "list.json")
    print(f"차트 파일 {n:,}개 저장: {cdir}")
    out = Path(args.out) / f"screen_{date.today():%Y%m%d}.html"
    report.copy_static(Path(args.out))
    report.write_json(data, Path(args.out) / "latest.json")  # 텔레그램 알림 등에서 읽는다
    return report.write_html(data, out)


def main(argv=None):
    p = argparse.ArgumentParser(description="돈의 흐름 국면 스크리너 (미국 증시)")
    p.add_argument(
        "--universe",
        nargs="+",
        default=["ALL"],
        choices=["ALL", *EXCHANGES, "SP500", "NASDAQ100"],
        help="ALL=NASDAQ·NYSE·AMEX 상장 보통주 전체(기본)",
    )
    p.add_argument("--codes", nargs="+", help="티커 직접 지정 (예: AAPL NVDA)")
    p.add_argument("--only", nargs="+", help="신호 이름에 이 문자열이 든 종목만 (예: 매수2국면 갭회전 기준선)")
    p.add_argument("--lookback", type=int, default=3, help="최근 N거래일 신호")
    p.add_argument("--years", type=float, default=5, help="불러올 기간(년). 차트에서 볼 수 있는 과거 기간이기도 함")
    p.add_argument("--min-price", type=float, default=5.0, help="최소 주가($). 0이면 제한 없음")
    p.add_argument("--min-dollar-vol", type=float, default=10.0, help="최소 20일 평균 거래대금($M). 0이면 제한 없음")
    p.add_argument("--min-mcap", type=float, default=0, help="최소 시가총액($M). 0이면 제한 없음")
    p.add_argument("--no-sectors", action="store_true", help="섹터 ETF 분석 생략")
    p.add_argument("--no-themes", action="store_true", help="세부 섹터·테마 ETF 분석 생략")
    p.add_argument("--no-holdings", action="store_true", help="테마 ETF 구성종목 분석 생략")
    p.add_argument("--theme-file", help="테마 ETF 목록 CSV (그룹,티커,이름). 기본: screener/data/theme_etfs.csv")
    p.add_argument("--csv-dir", help="CSV 폴더로 오프라인 실행")
    p.add_argument("--min-coverage", type=float, default=0.5, help="시세를 받은 비율이 이보다 낮으면 실패로 끝냄")
    p.add_argument("--no-intraday", action="store_true", help="분봉(1~240분) 차트 데이터를 받지 않음")
    p.add_argument("--no-html", action="store_true", help="웹페이지(HTML) 만들지 않기")
    p.add_argument("--show", type=int, default=30)
    p.add_argument("--out", default="results")
    run(p.parse_args(argv))


if __name__ == "__main__":
    main()

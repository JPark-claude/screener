"""스크리너 실행기.

예)
  python -m screener.scan                          # 코스피·코스닥 시총 상위 각 200종목
  python -m screener.scan --market KOSPI --top 300
  python -m screener.scan --codes 005930 000660    # 특정 종목만
  python -m screener.scan --only 매수2국면 2060      # 이름에 해당 문자열이 든 신호만
  python -m screener.scan --csv-dir ./data         # 내려받은 CSV(Date,Open,High,Low,Close,Volume)로 실행

책의 원칙대로 '지수 먼저'를 보여주고, 그 다음 종목을 점수순으로 보여준다.
"""
from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from .signals import BUY, SELL, Config, analyze

INDEXES = {"KOSPI": "KS11", "KOSDAQ": "KQ11"}
COLS = ["Open", "High", "Low", "Close", "Volume"]


def _fdr():
    try:
        import FinanceDataReader as fdr
    except ImportError:
        sys.exit("FinanceDataReader 가 필요합니다: pip install -r requirements.txt")
    return fdr


def load_prices(code: str, start: str, csv_dir: Path | None = None) -> pd.DataFrame | None:
    try:
        if csv_dir:
            f = csv_dir / f"{code}.csv"
            if not f.exists():
                return None
            df = pd.read_csv(f, parse_dates=["Date"], index_col="Date")
        else:
            df = _fdr().DataReader(code, start)
        df = df[COLS].dropna()
        df = df[df["Volume"] > 0] if code not in INDEXES.values() else df
        return df if len(df) >= 60 else None
    except Exception as e:  # 네트워크 오류 등은 건너뛴다
        print(f"  [건너뜀] {code}: {e}", file=sys.stderr)
        return None


def universe(markets: list[str], top: int, csv_dir: Path | None) -> pd.DataFrame:
    if csv_dir:
        codes = sorted(p.stem for p in csv_dir.glob("*.csv") if p.stem not in INDEXES.values())
        return pd.DataFrame({"Code": codes, "Name": codes, "Market": "CSV"})
    fdr = _fdr()
    frames = []
    for m in markets:
        lst = fdr.StockListing(m)
        code_col = "Code" if "Code" in lst else "Symbol"
        lst = lst.rename(columns={code_col: "Code"})
        if "Marcap" in lst:
            lst = lst.sort_values("Marcap", ascending=False)
        # 우선주·스팩 등 제외
        lst = lst[~lst["Name"].str.contains("스팩|우$|우B$|우C$|리츠", regex=True, na=False)]
        lst = lst.head(top).assign(Market=m)
        frames.append(lst[["Code", "Name", "Market"]])
    return pd.concat(frames, ignore_index=True)


def fmt_signals(sigs, kinds=None) -> str:
    return ", ".join(f"{s.name}({s.date:%m/%d})" for s in sigs if kinds is None or s.kind in kinds)


def run(args) -> pd.DataFrame:
    cfg = Config(lookback=args.lookback)
    start = (date.today() - timedelta(days=int(args.years * 365))).isoformat()
    csv_dir = Path(args.csv_dir) if args.csv_dir else None

    print("=" * 70)
    print("■ 지수 먼저 (추세는 모든 것에 우선한다)")
    for m in args.market:
        idx = load_prices(INDEXES[m], start, csv_dir)
        if idx is None:
            print(f"  {m}: 데이터 없음")
            continue
        r = analyze(idx, cfg)
        print(f"  {m} {r['close']:,.2f}  {r['state']}")
        if r["signals"]:
            print(f"     신호: {fmt_signals(r['signals'])}")

    if args.codes:
        uni = pd.DataFrame({"Code": args.codes, "Name": args.codes, "Market": "-"})
        if not csv_dir:
            try:
                names = pd.concat([_fdr().StockListing(m) for m in ("KOSPI", "KOSDAQ")])
                names = names.rename(columns={"Symbol": "Code"}).set_index("Code")["Name"]
                uni["Name"] = uni["Code"].map(names).fillna(uni["Code"])
            except Exception:
                pass
    else:
        uni = universe(args.market, args.top, csv_dir)
    print(f"\n■ 종목 스캔: {len(uni)}종목 (최근 {cfg.lookback}거래일 신호)")

    def work(row):
        df = load_prices(row.Code, start, csv_dir)
        if df is None:
            return None
        r = analyze(df, cfg)
        return {
            "코드": row.Code,
            "종목": row.Name,
            "시장": row.Market,
            "종가": round(r["close"], 2),
            "점수": r["score"],
            "위치": r["state"],
            "매수신호": fmt_signals(r["signals"], {BUY}),
            "매도·주의": fmt_signals(r["signals"], {SELL, "주의"}),
            "참고": fmt_signals(r["signals"], {"참고"}),
            "세력선(1차목표)": round(r["target_ma20"], 2) if r["target_ma20"] else None,
            "볼린저200상단": round(r["bb_upper"], 2) if r["bb_upper"] else None,
            "_names": [s.name for s in r["signals"]],
        }

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        rows = [x for x in ex.map(work, uni.itertuples(index=False)) if x]
    res = pd.DataFrame(rows)
    if res.empty:
        print("결과 없음")
        return res
    if args.only:
        keep = res["_names"].apply(lambda ns: any(k in n for k in args.only for n in ns))
        res = res[keep]
    else:
        res = res[res["_names"].str.len() > 0]
    res = res.sort_values("점수", ascending=False).drop(columns="_names")

    pd.set_option("display.unicode.east_asian_width", True)
    pd.set_option("display.width", 250)
    pd.set_option("display.max_colwidth", 60)
    show = ["코드", "종목", "종가", "점수", "위치", "매수신호", "매도·주의", "참고"]
    print("\n▲ 매수 후보 (점수 높은 순)")
    print(res[res["점수"] > 0][show].head(args.show).to_string(index=False))
    print("\n▼ 매도·회피 (점수 낮은 순)")
    print(res[res["점수"] < 0].sort_values("점수")[show].head(args.show).to_string(index=False))

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    f = out / f"screen_{date.today():%Y%m%d}.csv"
    res.to_csv(f, index=False, encoding="utf-8-sig")
    print(f"\n전체 결과 저장: {f}")
    return res


def main(argv=None):
    p = argparse.ArgumentParser(description="돈의 흐름 국면 스크리너")
    p.add_argument("--market", nargs="+", default=["KOSPI", "KOSDAQ"], choices=list(INDEXES))
    p.add_argument("--top", type=int, default=200, help="시장별 시총 상위 N종목")
    p.add_argument("--codes", nargs="+", help="종목코드 직접 지정")
    p.add_argument("--only", nargs="+", help="신호 이름에 이 문자열이 든 종목만 (예: 매수2국면 2060 기준선)")
    p.add_argument("--lookback", type=int, default=3, help="최근 N거래일 신호")
    p.add_argument("--years", type=float, default=3, help="불러올 기간(년). 240·480일선 때문에 2년 이상 권장")
    p.add_argument("--csv-dir", help="CSV 폴더로 오프라인 실행")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--show", type=int, default=30)
    p.add_argument("--out", default="results")
    run(p.parse_args(argv))


if __name__ == "__main__":
    main()

"""책의 매수·매도 국면을 일봉 데이터에서 찾아내는 규칙.

책은 차트 모양으로 설명하므로, 여기서는 그 설명을 숫자 조건으로 옮겼다.
기준값(기울기 허용폭, 이격 등)은 Config 에서 조정할 수 있다.

매수국면 (1권)
  매수1  하락·횡보하는 세력선(20)을 생명선(5)이 처음 상향 돌파
  매수2  상승하는 세력선 위에서 생명선이 데드 직전에 반등해 갭을 만들며 재상승
         (14일 힛트선에서 지지되면 업종 내 최상위 강세로 본다)
  매수3  상승하는 세력선을 생명선이 하향 이탈 (2회 이상 연속이면 위험)
  매수4  악재로 세력선 급이탈·세력선 하락전환 후, 생명선이 세력선을 재돌파하는 반등
매도국면 (2권)
  매도1  생명선이 세력선을 하향 이탈하며 세력선 상승각이 처음 훼손
  매도2  20-60 데드 후 하락하는 세력선으로 되돌림 반등했지만 돌파 실패
  매도3  세력선-기준선(240) 데드, 기준선 되돌림 실패 → 중장기 하락
  매도4  하락추세 중 단기 급등이 하락하는 수급선(60)에 닿을 때 → 매도 구간
기타
  2060 갭회전   세력선과 수급선이 갭을 유지하며 나란히 상승(하락)
  속임형 하락   2060 갭회전 중 수급선 부근까지 흔든 뒤 세력선 회복 → 매수2국면 자리
  2060데드 매수 데드 전후 3거래일, 생명선을 올라타는 첫 양봉 → 1차 목표 세력선
  기준선        240일선 돌파(턴어라운드 확인), 기준선 상승각 탄생 / 하락각 전환
  볼린저200     상한밴드 돌파 = 상위각추월 시작, 하한밴드 이탈 = 하위각추월 시작
  상한밴드 다지기 (저자 오픈챗 사례: 지니언스 26.09~11월)
                2060 갭회전 중에 볼린저200 상한밴드를 세 번 이상 시험한다. 첫 헤딩은 무너지고,
                두 번째·세 번째는 돌파 후 밴드 위에서 지지하며, 그동안 거래량은 소멸한다.
                준비가 끝난 자리이고, 뉴스가 나오며 거래량이 터지는 날이 '다지기 후 분출'.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .indicators import add_indicators, slope

BUY, SELL, WARN, INFO = "매수", "매도", "주의", "참고"


@dataclass
class Config:
    lookback: int = 3  # 최근 몇 봉 안에 발생한 신호를 '현재 신호'로 볼지
    slope_n: int = 5  # 기울기 계산 봉수
    up_tol: float = 0.3  # 세력선 상승각 판단: 5봉 변화율(%) 이 이보다 크면 상승
    flat_tol: float = 0.3  # 이 이하면 횡보·하락
    near_gap: float = 2.0  # 매수2: 생명선-세력선 이격(%)이 이보다 좁아졌다가 반등
    hit_touch: float = 1.0  # 힛트선 지지: 저가가 14일선 +1% 이내
    crash_disparity: float = -7.0  # 매수4: 종가/세력선 이격(%)이 이보다 낮으면 급락
    gap_days: int = 20  # 2060 갭회전 판단 기간
    gap_min: float = 1.5  # 20-60 갭 최소(%)
    gap_max: float = 15.0  # 20-60 갭 최대(%)
    gap_cv: float = 0.35  # 갭 변동계수 상한(나란히 움직임)
    dead_window: int = 3  # 2060데드 전후 거래일
    first20_days: int = 30  # 첫 세력선 돌파: 지난 30봉 동안
    first20_below: int = 20  #   세력선 아래에서 마감한 날이 20일 이상이고
    first20_hold: int = 5  #   세력선 위에서 5일 연속 버틴 적이 없을 때 처음 올라선 날
    first20_margin: float = 0.0  #   종가가 세력선보다 이만큼(%) 위인 양봉이어야 돌파 (0 = 세력선 위 양봉이면 돌파)
    base_window: int = 90  # 상한밴드 다지기: 시험 횟수를 세는 기간(봉)
    base_tests: int = 3  # 상한밴드 시험(헤딩·돌파) 최소 횟수
    base_breaks: int = 2  # 그중 돌파 후 지지한 횟수
    base_hold: int = 5  # '지지'로 볼 최소 봉수 (종가가 상한선 -3% 위)
    base_dry: float = 0.6  # 지지 구간 평균 거래량 / 돌파 직후 최대 거래량 상한 (소멸)
    burst_vol: float = 2.0  # 분출: 거래량이 20일 평균의 몇 배 이상
    base_break_vol: float = 2.0  # 다지기: 돌파 직후 3봉 최대 거래량이 20일 평균의 몇 배 이상(메이저 유입)
    base_need_fail: bool = True  # 다지기: 무너진 시험(첫 헤딩 실패 등)이 한 번은 있어야 함
    vol_mult: float = 1.5  # 거래량 증가 기준(20일 평균 대비)
    weights: dict = field(
        default_factory=lambda: {
            "매수1국면": 1,
            "매수2국면": 3,
            "매수2국면(힛트선 지지)": 4,
            "매수4국면 반등": 1,
            "2060 갭회전 상승": 3,
            "속임형 하락 후 반등": 3,
            "2060데드 단기매수": 2,
            "기준선 돌파": 2,
            "기준선 상승각 탄생": 2,
            "볼린저200 상한 돌파": 2,
            "첫 세력선 돌파": 3,
            "상한밴드 다지기": 2,  # 미국 2년 백테스트에서 뚜렷한 우위가 없어 가중치는 보통으로
            "다지기 후 분출": 2,
            "거래량 증가": 1,
            "매수3국면": -1,
            "매수3국면 연속": -3,
            "매수4국면 급락": -2,
            "매도1국면": -2,
            "매도2국면": -3,
            "매도3국면": -4,
            "매도4국면": -3,
            "2060 갭회전 하락": -4,
            "2060데드 임박": -2,
            "기준선 하락각 전환": -3,
            "볼린저200 하한 이탈": -3,
        }
    )


@dataclass
class Signal:
    name: str
    kind: str
    date: pd.Timestamp
    note: str = ""


def _cross_up(a: pd.Series, b: pd.Series) -> pd.Series:
    return (a > b) & (a.shift(1) <= b.shift(1))


def _cross_down(a: pd.Series, b: pd.Series) -> pd.Series:
    return (a < b) & (a.shift(1) >= b.shift(1))


def _recent(mask: pd.Series, n: int) -> pd.Timestamp | None:
    """최근 n봉 안에서 mask 가 True 인 마지막 날짜."""
    tail = mask.iloc[-n:].fillna(False).astype(bool)
    if tail.any():
        return tail[tail].index[-1]
    return None


def _gap_rotation(gap: pd.Series, s20: pd.Series, s60: pd.Series, cfg: Config, up: bool) -> pd.Series:
    """2060 갭회전: gap_days 동안 20·60선이 같은 방향, 일정한 갭으로 나란히 진행."""
    sign = 1 if up else -1
    g = gap * sign
    d = cfg.gap_days
    same_dir = ((s20 * sign > 0) & (s60 * sign > 0)).rolling(d).sum() == d
    in_band = ((g >= cfg.gap_min) & (g <= cfg.gap_max)).rolling(d).sum() == d
    cv = g.rolling(d).std() / g.rolling(d).mean()
    return same_dir & in_band & (cv <= cfg.gap_cv)


def band_base(d: pd.DataFrame, cfg: Config) -> tuple[pd.Series, pd.Series]:
    """상한밴드 다지기 / 다지기 후 분출.

    종가가 상한선 이상이면 '밴드 위', 상한선 -3% 아래로 내려오면 '밴드 아래'로 본다(오락가락 방지).
    밴드 아래에서 고가만 상한선 -1%까지 닿으면 '헤딩', 종가가 상한선을 넘으면 '돌파'.
    """
    c, o, h, v = (d[k].to_numpy(float) for k in ("Close", "Open", "High", "Volume"))
    up = d["bb_upper"].to_numpy(float)
    m20, m60 = d["ma20"].to_numpy(float), d["ma60"].to_numpy(float)
    s20 = slope(d["ma20"], cfg.slope_n).to_numpy(float)
    s60 = slope(d["ma60"], cfg.slope_n).to_numpy(float)
    vma = d["vol_ma20"].to_numpy(float)
    n = len(c)
    base = np.zeros(n, bool)
    burst = np.zeros(n, bool)
    above = False
    tests: list[dict] = []  # {"i": 시작, "kind": "head"|"break", "end": 끝난 봉(돌파가 무너진 봉), "last": 마지막 헤딩 봉}
    last_base = -10**9
    for i in range(n):
        if np.isnan(up[i]):
            continue
        if not above:
            if c[i] >= up[i]:
                above = True
                tests.append({"i": i, "kind": "break", "end": None})
            elif h[i] >= up[i] * 0.99:
                if tests and tests[-1]["kind"] == "head" and i - tests[-1]["last"] <= 3:
                    tests[-1]["last"] = i
                else:
                    tests.append({"i": i, "kind": "head", "last": i})
        elif c[i] < up[i] * 0.97:
            above = False
            tests[-1]["end"] = i

        recent = [t for t in tests if i - t["i"] <= cfg.base_window]
        held = []
        for t in recent:
            if t["kind"] != "break":
                continue
            stop = t["end"] if t["end"] is not None else i + 1
            if stop - t["i"] >= cfg.base_hold:
                hv = v[t["i"] + 3 : stop]
                bv = v[t["i"] : t["i"] + 3].max()
                strong = bv >= cfg.base_break_vol * vma[t["i"] - 1] if t["i"] > 0 else False
                held.append(strong and len(hv) > 0 and hv.mean() <= cfg.base_dry * bv)
        failed = any(t["kind"] == "head" or (t["end"] is not None and t["end"] - t["i"] < cfg.base_hold) for t in recent)
        trend = m20[i] > m60[i] and s20[i] > 0 and s60[i] > 0
        cur = tests[-1] if tests else None
        ok = (
            trend
            and above
            and len(recent) >= cfg.base_tests
            and len(held) >= cfg.base_breaks
            and all(held[-cfg.base_breaks :])  # 최근 돌파들이 모두 거래량 소멸 속에 지지
            and (failed or not cfg.base_need_fail)
            and cur is not None
            and cur["kind"] == "break"
            and i + 1 - cur["i"] >= cfg.base_hold
        )
        if ok and not base[i - 1]:
            base[i] = True
            last_base = i
        elif ok:
            base[i] = True  # 상태 유지 (이벤트는 아래에서 첫날만 남긴다)
        # 분출: 다지기 완성 후 30봉 안에 20일 최고 종가를 넘는 장대 양봉 + 거래량 폭발
        if 0 < i - last_base <= 30 and i >= 21:
            if c[i] > o[i] and c[i] > c[i - 20 : i].max() and v[i] >= cfg.burst_vol * vma[i - 1]:
                burst[i] = True
    idx = d.index
    b = pd.Series(base, idx)
    first = b & ~b.shift(1, fill_value=False)
    bu = pd.Series(burst, idx)
    return first, bu & ~bu.shift(1, fill_value=False).rolling(10, min_periods=1).max().astype(bool)


def compute_events(df: pd.DataFrame, cfg: Config | None = None) -> pd.DataFrame:
    """봉마다 각 국면 이벤트 발생 여부(bool)를 계산한다."""
    cfg = cfg or Config()
    d = add_indicators(df) if "ma5" not in df else df.copy()
    c, o, h, lo = d["Close"], d["Open"], d["High"], d["Low"]
    m5, m14, m20, m60, m240 = d["ma5"], d["ma14"], d["ma20"], d["ma60"], d["ma240"]
    s20 = slope(m20, cfg.slope_n)
    s60 = slope(m60, cfg.slope_n)
    s240 = slope(m240, 20)
    gap5 = (m5 / m20 - 1) * 100
    gap2060 = (m20 / m60 - 1) * 100
    disp20 = (c / m20 - 1) * 100

    ev = pd.DataFrame(index=d.index)
    up5 = _cross_up(m5, m20)
    dn5 = _cross_down(m5, m20)
    m20_up = s20 > cfg.up_tol
    m20_flatdown = s20 <= cfg.flat_tol

    # 매수4: 급락(세력선 급이탈 + 세력선 하락전환) → 재돌파
    crash = (disp20 < cfg.crash_disparity) & (s20.shift(10) > cfg.up_tol)
    recent_crash = crash.rolling(30, min_periods=1).max().astype(bool)
    ev["매수4국면 급락"] = crash & ~crash.shift(1, fill_value=False)
    ev["매수4국면 반등"] = up5 & recent_crash

    ev["매수1국면"] = up5 & m20_flatdown & ~recent_crash

    # 매수2: 세력선 상승 중, 생명선이 세력선에 붙었다가(데드 없이) 다시 고개를 듦
    no_dead = (m5 > m20).rolling(5).sum() == 5
    turn_up = (m5 > m5.shift(1)) & (m5.shift(1) <= m5.shift(2))
    near = gap5.shift(1) < cfg.near_gap
    ev["매수2국면"] = m20_up & no_dead & turn_up & near
    hit = (lo.rolling(3).min() <= m14 * (1 + cfg.hit_touch / 100)) & (c > m14) & (m14 > m20)
    ev["매수2국면(힛트선 지지)"] = ev["매수2국면"] & hit

    ev["매수3국면"] = dn5 & m20_up
    # 매수3국면 연속: 마지막 매수2국면 이후 매수3국면 2회 이상
    # (매수3 뒤 생명선이 세력선을 다시 넘는 것만으로는 회귀로 보지 않는다)
    grp = (ev["매수2국면"] | ~m20_up).cumsum()
    b3_count = ev["매수3국면"].astype(int).groupby(grp).cumsum()
    ev["매수3국면 연속"] = ev["매수3국면"] & (b3_count >= 2)

    # 매도1: 생명선 세력선 하향 이탈 + 세력선 상승각 첫 훼손
    ev["매도1국면"] = (
        dn5.rolling(10, min_periods=1).max().astype(bool)
        & (s20 <= 0)
        & (s20.shift(1) > 0)
        & (s20.shift(15) > cfg.up_tol)
    )

    # 매도2: 20-60 데드 이후, 하락하는 세력선으로의 되돌림 반등 실패
    dc2060 = _cross_down(m20, m60)
    after_dead = dc2060.rolling(60, min_periods=1).max().astype(bool) & (m20 < m60)
    touched20 = h.shift(1).rolling(5).max() >= m20.shift(1) * 0.99
    ev["매도2국면"] = after_dead & (s20 < 0) & touched20 & (c < m20) & (c < o) & (c.shift(1) >= c)

    # 매도3: 세력선-기준선 데드 상태에서 기준선 되돌림 실패
    below240 = (m20 < m240) & (c < m240)
    touched240 = h.shift(1).rolling(10).max() >= m240.shift(1) * 0.99
    ev["매도3국면"] = below240 & touched240 & _cross_down(c, m240 * 0.99).rolling(3, min_periods=1).max().astype(bool) | (
        _cross_down(m20, m240) & (c < m240)
    )

    # 매도4: 하락추세 중 단기급등이 하락하는 수급선에 닿음
    downtrend = (s60 < 0) & (m60 < m240) & (c < m240)
    rally = (h / lo.rolling(20).min() - 1) * 100 >= 10
    ev["매도4국면"] = downtrend & rally & (h >= m60) & ~(h.shift(1) >= m60.shift(1))

    ev["2060 갭회전 상승"] = _gap_rotation(gap2060, s20, s60, cfg, up=True)
    ev["2060 갭회전 하락"] = _gap_rotation(gap2060, s20, s60, cfg, up=False)

    # 속임형 하락: 갭회전 상승 이후 수급선 부근까지 흔든 뒤 세력선 회복
    was_rot = ev["2060 갭회전 상승"].shift(5).rolling(40, min_periods=1).max().astype(bool)
    shake = lo.rolling(10).min() <= m60 * 1.02
    ev["속임형 하락 후 반등"] = was_rot & shake & (m20 > m60) & _cross_up(c, m20)

    # 2060데드 단기매수: 데드 전후 3거래일, 생명선을 올라타는 첫 양봉
    dead_near = dc2060.rolling(cfg.dead_window + 1, min_periods=1).max().astype(bool)
    ev["2060데드 단기매수"] = dead_near & (c > o) & _cross_up(c, m5)

    # 데드 임박: 20-60 갭이 좁아지며 곧 데드 → 진입 금지('데드 직전에 더 빠진다')
    converge = (gap2060 > 0) & (gap2060 < 1.0) & (gap2060 < gap2060.shift(3)) & (s20 < 0)
    ev["2060데드 임박"] = converge

    ev["기준선 돌파"] = _cross_up(c, m240)
    # 첫 세력선 돌파: 오랫동안(기본 30봉) 세력선 아래에 눌려 있다가 처음으로 종가가 세력선 위로.
    # '돌파 후 반드시 지지 테스트로 간다' → 이후 세력선 지지 확인이 관건
    # 잠깐 걸쳤다가 다시 밀린 돌파(지지 실패)는 없던 것으로 본다: 세력선 위에서 5일 연속 버틴 적이 없을 때만
    above20 = c > m20
    run20 = above20.astype(int).groupby((~above20).cumsum()).cumsum()  # 세력선 위 연속 일수
    n = cfg.first20_days
    held = (run20 >= cfg.first20_hold).shift(1).rolling(n, min_periods=n).max() == 1
    mostly_below = above20.shift(1).rolling(n, min_periods=n).sum() <= n - cfg.first20_below
    # 세력선 위로 올라선 첫날, 양봉이어야 한다. first20_margin(%)을 올리면 그만큼 확실히 넘은 날만 (기본 0)
    clear = c >= m20 * (1 + cfg.first20_margin / 100)
    first_clear = clear & (clear.astype(int).groupby((~above20).cumsum()).cumsum() == 1)  # 이번에 세력선 위로 올라선 뒤 처음 1% 넘은 날
    first20 = first_clear & (c > o) & ~held & mostly_below
    # 며칠 사이로 걸쳤다 밀렸다를 반복하면 첫 번째만 (직전 10봉 안에 이미 나왔으면 생략)
    ev["첫 세력선 돌파"] = first20 & ~(first20.shift(1).rolling(10, min_periods=1).max() == 1)
    ev["기준선 상승각 탄생"] = (s240 > 0) & (s240.shift(1) <= 0)
    ev["기준선 하락각 전환"] = (s240 < 0) & (s240.shift(1) >= 0)
    ev["볼린저200 상한 돌파"] = _cross_up(c, d["bb_upper"])
    ev["볼린저200 하한 이탈"] = _cross_down(c, d["bb_lower"])
    ev["상한밴드 다지기"], ev["다지기 후 분출"] = band_base(d, cfg)

    any_entry = ev[["매수1국면", "매수2국면", "매수4국면 반등", "기준선 돌파", "2060데드 단기매수"]].any(axis=1)
    ev["거래량 증가"] = any_entry & (d["Volume"] >= d["vol_ma20"].shift(1) * cfg.vol_mult)
    return ev.fillna(False).astype(bool)


KIND = {
    "첫 세력선 돌파": BUY,
    "상한밴드 다지기": BUY,
    "다지기 후 분출": BUY,
    "매수1국면": BUY,
    "매수2국면": BUY,
    "매수2국면(힛트선 지지)": BUY,
    "매수4국면 반등": BUY,
    "속임형 하락 후 반등": BUY,
    "2060데드 단기매수": BUY,
    "기준선 돌파": BUY,
    "기준선 상승각 탄생": BUY,
    "볼린저200 상한 돌파": BUY,
    "거래량 증가": INFO,
    "2060 갭회전 상승": INFO,
    "매수3국면": WARN,
    "매수3국면 연속": WARN,
    "매수4국면 급락": WARN,
    "2060데드 임박": WARN,
    "매도1국면": SELL,
    "매도2국면": SELL,
    "매도3국면": SELL,
    "매도4국면": SELL,
    "2060 갭회전 하락": SELL,
    "기준선 하락각 전환": SELL,
    "볼린저200 하한 이탈": SELL,
}

NOTES = {
    "상한밴드 다지기": "2060 갭회전 중 볼린저200 상한을 3번 시험, 돌파 후 지지 2번, 거래량 소멸 → 준비 완료",
    "다지기 후 분출": "다지기 완성 뒤 거래량 2배 이상 장대양봉으로 20일 고점 돌파 → 게임 시작",
    "매수1국면": "새 시세의 시작. 확신 전 구간이라 관망·확인 위주",
    "매수2국면": "본격 상승각. 전고점 돌파 확률이 높은 강세 지속형",
    "매수2국면(힛트선 지지)": "세력선보다 위 14일선에서 지지 → 업종 내 최상위 강세",
    "매수4국면 반등": "급락 후 세력선 재돌파. 빠르지만 쌍봉·분산 위험이 큰 자리",
    "속임형 하락 후 반등": "2060 갭회전의 마지막 흔들기 이후 세력선 회복",
    "2060데드 단기매수": "데드 직전 급락 후 첫 생명선 돌파 양봉. 1차 목표 세력선, 생명선 게임만",
    "기준선 돌파": "240일선 돌파 = 턴어라운드 확인, 메이저 침투 첫 신호",
    "첫 세력선 돌파": "한 달 넘게 세력선 아래에 눌려 있다가 처음으로 세력선 위에서 양봉 마감(잠깐 걸쳤다 밀린 실패 돌파 뒤의 재돌파 포함). 돌파 후 반드시 지지 테스트가 온다",
    "기준선 상승각 탄생": "기준선 하락 마감, 중기 상승 주기 시작",
    "볼린저200 상한 돌파": "상위각추월 시작. 첫 돌파는 지지 테스트가 따른다",
    "거래량 증가": "진입 신호와 함께 거래량 1.5배 이상",
    "2060 갭회전 상승": "세력선·수급선이 갭을 유지하며 나란히 상승(중기 상승)",
    "매수3국면": "메이저 첫 이익실현. 매수2국면 회귀 확인 필요",
    "매수3국면 연속": "매수2국면 없이 매수3국면 2회 이상 → 시세 9부 능선",
    "매수4국면 급락": "악재성 세력선 급이탈. 쌍봉으로 끝나기 쉬움",
    "2060데드 임박": "데드 직전에 더 빠진다. 진입 금지, 데드까지 기다림",
    "매도1국면": "세력선 상승각 첫 훼손",
    "매도2국면": "20-60 데드 후 세력선 되돌림 실패 → 본격 하락 시작",
    "매도3국면": "기준선 이탈·되돌림 실패 → 중장기 하락, 소외주",
    "매도4국면": "하락추세 중 수급선 헤딩. 단기 급등은 매도 구간",
    "2060 갭회전 하락": "세력선·수급선 나란히 하락 → 무조건 투자 철수",
    "기준선 하락각 전환": "기준선 하락각 = 시세의 종말 신호",
    "볼린저200 하한 이탈": "하위각추월 시작",
}


def trend_state(d: pd.DataFrame) -> str:
    """현재 위치를 기준선(240)과 세력선(20) 기준으로 요약."""
    last = d.iloc[-1]
    if pd.isna(last.get("ma240")):
        if pd.isna(last.get("ma60")):
            return "데이터 부족(60일 미만)"
        arr = "↑" if last["ma20"] > last["ma60"] else "↓"
        return f"신규(240일 미만) / 20-60 {arr}"
    s240 = slope(d["ma240"], 20).iloc[-1]
    above = last["Close"] > last["ma240"]
    if above and s240 > 0:
        state = "강세(기준선 위·상승각)"
    elif above:
        state = "회복(기준선 위·기준선 횡보/하락)"
    elif s240 > 0:
        state = "조정(기준선 아래·기준선 상승)"
    else:
        state = "약세(기준선 아래·하락각)"
    arr = "↑" if last["ma20"] > last["ma60"] else "↓"
    return f"{state} / 20-60 {arr}"


# 차트에 과거 신호로 찍는 것 (상태성 신호·거래량은 제외)
HISTORY_SIGNALS = {n for n, k in KIND.items() if k in (BUY, SELL, WARN)} - {"2060데드 임박"} | {"2060 갭회전 상승"}


def event_history(ev: pd.DataFrame) -> list[tuple[int, str]]:
    """차트 표시용 과거 신호: 신호가 '새로 켜진 봉'만 (연속된 봉은 첫 봉만). [(봉 번호, 신호 이름)]"""
    keep = [c for c in ev.columns if c in HISTORY_SIGNALS]
    on = ev[keep] & ~ev[keep].shift(1, fill_value=False)
    history = []
    for i in np.flatnonzero(on.to_numpy().any(axis=1)):
        names = [c for c, v in zip(keep, on.iloc[i].to_numpy()) if v]
        if "매수2국면(힛트선 지지)" in names and "매수2국면" in names:
            names.remove("매수2국면")
        if "매수3국면 연속" in names and "매수3국면" in names:
            names.remove("매수3국면")
        history += [(int(i), n) for n in names]
    return history


def bar_history(df: pd.DataFrame, cfg: Config | None = None) -> list[tuple[int, str]]:
    """봉 데이터(분봉 등)에 같은 국면 규칙을 적용한 과거 신호. 봉이 60개 미만이면 빈 목록"""
    if len(df) < 60:
        return []
    return event_history(compute_events(add_indicators(df), cfg or Config()))


def analyze(df: pd.DataFrame, cfg: Config | None = None) -> dict:
    """한 종목을 분석해 최근 신호, 점수, 상태를 돌려준다."""
    cfg = cfg or Config()
    d = add_indicators(df)
    ev = compute_events(d, cfg)
    sigs: list[Signal] = []
    for name in ev.columns:
        # 2060 갭회전·데드 임박은 '상태'이므로 오늘 값만 본다
        n = 1 if name in ("2060 갭회전 상승", "2060 갭회전 하락", "2060데드 임박") else cfg.lookback
        dt = _recent(ev[name], n)
        if dt is not None:
            sigs.append(Signal(name, KIND[name], dt, NOTES.get(name, "")))
    # 힛트선 지지가 있으면 일반 매수2국면은 중복이므로 뺀다
    names = {s.name for s in sigs}
    if "매수2국면(힛트선 지지)" in names:
        sigs = [s for s in sigs if s.name != "매수2국면"]
    if "매수3국면 연속" in names:
        sigs = [s for s in sigs if s.name != "매수3국면"]
    score = sum(cfg.weights.get(s.name, 0) for s in sigs)
    last = d.iloc[-1]
    history = event_history(ev)
    return {
        "date": d.index[-1],
        "close": float(last["Close"]),
        "state": trend_state(d),
        "signals": sigs,
        "score": score,
        "target_ma20": float(last["ma20"]) if not np.isnan(last["ma20"]) else None,
        "bb_upper": float(last["bb_upper"]) if not np.isnan(last["bb_upper"]) else None,
        "bb_lower": float(last["bb_lower"]) if not np.isnan(last["bb_lower"]) else None,
        "history": history,
    }

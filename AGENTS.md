# AGENTS.md — 돈의 흐름 국면 스크리너 인수인계

이 파일은 어떤 AI 코딩 도구(Claude Code, Codex, Gemini CLI, Cursor 등)로 작업하든 먼저 읽는 안내서입니다.
사용법·신호 표·설정 방법의 자세한 설명은 `README.md`에 있으니 함께 읽으세요.

## 프로젝트 한 줄 요약

전자책 『시장이 알려주는 돈의 흐름에 올라타라』 1·2권의 이평선 국면 규칙을 코드로 옮긴 **미국 주식 일봉 스크리너**.
GitHub Actions가 장중 30분마다 스캔해 GitHub Pages(https://jpark-claude.github.io/screener/)를 갱신하고,
새 매수 신호를 텔레그램으로 보낸다.

- 사용자: 한국 개인 투자자(반도체·AI 인프라·광통신 중심). 한국어로 소통하고 주로 휴대폰으로 본다.
- 처음 만든 도구: Claude Code (2026년 11~12월).

## 중요: 기본 브랜치

- 기본 브랜치는 `main`이 아니라 **`claude/quirky-cray-cgdtsg`** 다. 작업도 이 브랜치에서 한다.
- `pages.yml`의 `push` 트리거도 이 브랜치 이름에 묶여 있다. 브랜치 이름을 바꾸면 워크플로도 같이 고쳐야 한다.

## 구조

```
screener/
  scan.py              진입점. 종목 목록 → 시세(yfinance) → 신호 → 리포트. CLI 옵션은 main() 참고
  signals.py           국면 신호 규칙. 기준값·점수는 Config 데이터클래스에 모여 있음
  indicators.py        이동평균(5·14·20·60·120·240), 볼린저200, 기울기
  report.py            결과 JSON·차트 JSON(c/<티커>.json)·HTML 생성
  report_template.html 결과 웹페이지 템플릿 (지수 → 업종 보드 → 테마 ETF → 종목 목록, 필터·검색·차트)
  notify.py            텔레그램 알림 (새 매수 신호 + 장 마감 뒤 요약), 중복 방지 기록 alerts.json
  rsi_alert.py         지수 ETF(VOO·QQQ·SOXX·IWM) 일봉 RSI(14) 구간: 70 과매수 부분 익절 · 60 과매수 주의 ·
                       40 과매도 관찰 · 30 과매도 분할매수 (문구는 사용자 지정). 페이지 팝업·rsi.json·텔레그램에 쓰임
  static/lightweight-charts.js  차트 라이브러리 (페이지와 함께 배포)
  static/chart.html    큰 차트 화면 (그리기·보조지표·종목 목록·메모). c/list.json(종목 목록)과 c/<티커>.json을 읽음
  static/draw.js       그리기·저장·동기화 공용 코드
  static/intraday.js   분봉 공용 코드(window.IN). c/i/<티커>.json(1분 2거래일·5분 20거래일·60분 1년, 정수 압축)을 읽어
                       3·10·15·30·120·240분으로 묶는다. 시각은 거래소 현지 시각을 UTC처럼 넣은 초. 파일은 scan.py fetch_intraday·report.write_intraday
  data/us_listings.csv 상장 목록 비상용 내장본
  data/sp500.csv       S&P 500 목록(GICS 섹터)
  data/theme_etfs.csv  세부 섹터·테마 ETF 99개 (그룹,티커,이름) — 여기서 더하거나 뺌. 페이지 '그룹별' 보기는 그룹마다 5개(TMAX)만 보이고 '더 보기'로 펼친다
  data/watchlist.json  관심종목 티커 목록. 페이지의 '4. 관심종목'에서 GitHub 토큰(md-gh-token, 마켓 데스크에서 연결)으로 저장된다.
                       scan.py load_watchlist()가 이 파일과 마켓 데스크 tickers.json을 합쳐, 신호·거래대금 기준과 상관없이
                       차트(c/<티커>.json)와 latest.json 의 "watch" 항목을 만든다
tests/
  test_signals.py      신호 회귀 테스트 (tests/data/genians_263860.csv: 지니언스 '상한밴드 다지기' 사례)
  test_notify.py       알림 선택·중복 방지 테스트
.github/workflows/pages.yml  예약 스캔 → 텔레그램 → Pages 배포
```

- 결과물은 `results/`(로컬), 배포용은 `site/`에 만들어지며 둘 다 `.gitignore`. 결과를 커밋하지 않는다.

## 실행과 검증

```bash
pip install -r requirements.txt
python -m pytest -q                       # 코드를 고치면 반드시 통과 확인
python -m screener.scan --codes AAPL NVDA # 빠른 확인 (인터넷 필요)
python -m screener.scan --csv-dir ./data  # 오프라인 (CSV: Date,Open,High,Low,Close,Volume)
python -m http.server -d results          # 결과 페이지 확인: http://localhost:8000/screen_YYYYMMDD.html
python -m screener.notify --data results/latest.json --state results/alerts.json --dry-run
```

## 자동화 (저장소 안에 있으므로 어떤 도구로 작업해도 그대로 돈다)

- `pages.yml`: 평일 13:00~20:30 UTC 30분마다 + 21:00, 21:40 UTC. 수동 실행(Run workflow) 가능.
  `screener/**`, `pages.yml`, `requirements.txt`를 기본 브랜치에 push 하면 다시 빌드된다.
- 시세를 절반 이상 못 받으면(`--min-coverage 0.5`) 실패로 끝나고 이전 페이지가 남는다.
- 비밀값(Settings → Secrets): `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
  선택 변수(Variables): `ALERT_MIN_SCORE`(기본 5), `ALERT_SIGNALS`.
  **토큰·채팅 ID를 코드나 문서에 절대 적지 않는다.** 이 저장소는 공개 저장소다.
- 알림 기록은 배포된 사이트의 `alerts.json`을 다음 실행이 내려받아 이어 쓴다.
- 열어 둔 페이지는 2분마다 사이트의 `rsi.json`(작은 파일)을 확인해 새 RSI 구간이면 팝업을 띄운다.
  브라우저는 Yahoo 시세를 직접 받을 수 없어서(CORS) RSI는 Actions가 계산해 올린 값이다.

## 지금까지 정한 규칙과 사용자 선호

- 책 원칙 "추세는 모든 것에 우선한다": 화면 순서는 **지수 → 업종 → 종목**을 지킨다.
- 신호 조건은 책의 차트 판단을 숫자로 옮긴 근사치다. 규칙을 바꿀 때는 `README.md`의 신호 표도 같이 고친다.
- 점수는 줄 세우기용일 뿐이다. '다지기 후 분출'은 백테스트에서 방향 우위가 확인되지 않아 +2로 둔 것(README 참고).
- 반도체 분류는 SOXX 기준(장비·소재 포함), 태양광은 TAN 기준으로 따로. 목록은 `scan.py`의
  `SOLAR_TICKERS`·`SEMI_EXTRA`·`NOT_SEMI`.
- 화면과 메시지는 한국어, 휴대폰에서 읽기 쉽게(짧은 줄, 핵심 먼저).
- 투자 권유 표현은 넣지 않는다.

## 관심종목 (2026-12-27 추가)

- 페이지 '4. 관심종목': ★(종목 목록 각 행)이나 티커 입력으로 담고, 행을 누르면 차트, 체크한 종목만 '한 화면에 보기'(1·2·3열)로 나란히 본다.
- 목록은 브라우저 localStorage `screener-watch`(선택 `screener-watch-sel`, 열 수 `screener-w-cols`). 처음 여는 기기는 서버 목록(D.watch)으로 채운다.
- '한 화면 보기'(관심종목·반도체 공용 `makeGrid`)는 차트마다의 봉 종류·기간·신호 버튼(.cbar·.dbar)을 숨기고, 위 공통 버튼 줄(`wireGctl`)이 모든 차트의 숨은 버튼을 대신 눌러 함께 바꾼다.
- 토큰이 있으면 4초 모아서 `screener/data/watchlist.json`(기본 브랜치)에 PUT → push 트리거로 다시 스캔되어 신호 없는 종목도 차트가 생긴다.
  토큰에 이 저장소 Contents 쓰기 권한이 없으면 페이지에 안내만 하고 이 브라우저에만 남는다.
- 관심종목 칸에서 토큰을 바로 연결·해제·'지금 저장'할 수 있다(키는 마켓 데스크와 같은 `md-gh-token`). 아이폰 홈 화면 앱과 사파리, 기기마다 저장 공간이 따로라 각각 연결해야 한다.

## 반도체·광통신 전 종목 (2026-12-27 추가)

- 따로 칸을 두지 않고 '3. 종목'에 합쳤다. 섹터 선택의 '반도체'(광통신 포함, 하나로 묶음)를 고르면(보기가 '전체'로 바뀜) 신호·거래대금 기준과 상관없이
  반도체(섹터 '반도체', SOXX 기준)와 `scan.py`의 `OPTICAL` 목록 종목이 모두 나온다(주가 $1 미만·20일 거래대금 $0.2M 미만만 뺀다).
  반도체는 상장 목록 1차 거름($5·거래대금)에서 빠진 작은 종목도 `args._semi_pool`로 따로 받는다(주가 $1·하루 거래대금 $0.05M 이상).
  상장 목록(NASDAQ·NYSE·AMEX)에 없는 종목은 트레이딩뷰 스크리너(`tv_semis`, 업종 Semiconductors·Electronic Production Equipment, OTC 포함)에서 더한다(예: IFNNY·RNECY·KXIAY).
  트레이딩뷰 업종으로 기존 종목의 섹터를 바꾸지는 않는다(EMS·연료전지·라이다 등이 섞여 있음). 빠진 진짜 반도체는 `SEMI_EXTRA`에 넣는다.
- 데이터는 latest.json 의 `semis`(g: ['반도체','광통신'], r20). 페이지는 `L = stocks + semis`(중복 제외)로 목록을 만들고, 업종 보드·머리말 숫자는 stocks만 쓴다.
- '3. 종목'의 '보이는 종목 한 화면에 보기'는 지금 필터 결과 위에서 10종목까지(`SG = makeGrid('s')`). 광통신 종목을 더하거나 빼려면 `OPTICAL`을 고친다.

## 작업할 때 주의

- 차트 그리기: 큰 차트 화면은 `static/chart.html`, 저장·동기화·선 그리기 코드는 `static/draw.js`(`window.DR`)이고 목록의 작은 차트도 같이 쓴다
  (작은 차트는 보기만). 목록 페이지가 chart.html을 iframe으로 꽉 채워 띄운다. 작은 차트는 lightweight-charts v4, 큰 차트는 v5(`lightweight-charts5.js`).
- 사용자의 선은 브라우저 localStorage의 `screener-draw:<티커>`(동기화를 켰으면 Gist에도)에 있으므로, 이 키나 모양 형식(draw.js 맨 위 설명)을
  바꾸면 이미 그어 둔 선이 사라진다. 바꿀 때는 옛 형식도 읽게 한다. 동기화는 사용자의 비밀 Gist를 쓴다.
  토큰은 사용자가 페이지에 직접 넣어 브라우저에만 두며, 코드·문서·로그에 남기지 않는다.
- `screener/data/watchlist.json`은 사용자가 페이지에서 저장하는 파일이다. 시험하느라 바꿨다면 커밋 전에 반드시 원래대로 되돌리고(`git checkout -- screener/data/watchlist.json`), push 전 `git pull --rebase` 뒤에도 사용자의 최신 목록이 남아 있는지 확인한다.
- 신호 로직(`signals.py`)을 고치면 `tests/test_signals.py`가 깨지지 않는지 확인하고, 필요하면 사례 테스트를 추가한다.
- 장중에는 Yahoo의 미확정 오늘 봉이 들어간다(페이지에 '장중' 표시). 종가 확정 전 신호는 바뀔 수 있다.
- GitHub 예약 실행은 몇 분~수십 분 늦을 수 있다. 지연은 버그가 아니다.
- 마켓 데스크(https://jpark-claude.github.io, 저장소 `JPark-claude/JPark-claude.github.io`)는 별개 저장소다.
  거기에도 `AGENTS.md`가 있다. 마켓 데스크의 '스크리너' 탭이 이 페이지를 iframe으로 띄우고, 홈의 RSI 칸이 `rsi.json`을 읽는다.
  그래서 `rsi.json`의 형식(`date, generated, session, rsi[{t,name,rsi,code,label,p,chg,date}]`)을 바꾸면 마켓 데스크도 같이 고친다.
  iframe 안에서는 이 페이지의 RSI 자동 팝업을 끈다(마켓 데스크가 띄움).

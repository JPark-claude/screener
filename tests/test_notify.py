import json
from datetime import date, timedelta

from screener import notify

# 기록은 14일이 지나면 지워지므로 날짜는 오늘 기준으로 만든다
TODAY = date.today().isoformat()
OLD_DAY = (date.today() - timedelta(days=2)).isoformat()


def data(session="마감"):
    return {
        "date": TODAY,
        "session": session,
        "indexes": [{"name": "S&P 500", "close": 7000.0, "state": "강세(기준선 위·상승각) / 20-60 ↑"}],
        "stocks": [
            {"t": "AAA", "n": "A Co", "sc": 9, "p": 10.0, "tgt": 9.5, "s": "Health Care", "st": "강세 / 20-60 ↑",
             "sig": [["매수2국면(힛트선 지지)", "매수", TODAY], ["2060 갭회전 상승", "참고", TODAY]]},
            {"t": "OLD", "n": "Old", "sc": 9, "p": 1.0, "st": "강세", "sig": [["매수2국면", "매수", OLD_DAY]]},
            {"t": "LOW", "n": "Low", "sc": 2, "p": 1.0, "st": "강세", "sig": [["매수1국면", "매수", TODAY]]},
        ],
        "themes": [{"etf": "BUG", "name": "사이버보안", "sc": 3, "p": 50.0, "state": "강세",
                    "sig": [["볼린저200 상한 돌파", "매수", TODAY]]}],
    }


def test_pick_only_new_today_and_above_score():
    a = notify.pick_alerts(data(), {"sent": {}}, 5, notify.DEFAULT_SIGNALS)
    assert [x["t"] for x in a] == ["AAA", "BUG"]  # OLD는 오늘 신호가 아니고 LOW는 점수 미달
    st = {"sent": {}}
    notify.mark_sent(st, a)
    assert notify.pick_alerts(data(), st, 5, notify.DEFAULT_SIGNALS) == []  # 같은 신호는 다시 안 보냄


def test_first_run_records_without_flood(tmp_path, capsys):
    d, s = tmp_path / "latest.json", tmp_path / "alerts.json"
    d.write_text(json.dumps(data(), ensure_ascii=False), encoding="utf-8")
    notify.main(["--data", str(d), "--state", str(s), "--dry-run"])
    out = capsys.readouterr().out
    assert "알림을 시작합니다" in out and "AAA" not in out
    st = json.loads(s.read_text(encoding="utf-8"))
    assert f"AAA|매수2국면(힛트선 지지)|{TODAY}" in st["sent"]
    # 두 번째 실행: 새 신호 없음, 요약은 이미 기록돼 있어 다시 안 보냄
    notify.main(["--data", str(d), "--state", str(s), "--dry-run"])
    assert "메시지 0통" in capsys.readouterr().out


def test_messages_fit_telegram_limit():
    big = data()
    big["stocks"] = [dict(big["stocks"][0], t=f"T{i}") for i in range(300)]
    msgs = notify.fmt_alerts(big, notify.pick_alerts(big, {"sent": {}}, 5, notify.DEFAULT_SIGNALS), "https://x")
    assert len(msgs) > 1 and all(len(m) <= 4096 for m in msgs)


def test_rsi_alert_once_per_zone():
    st = {}
    row = lambda r, code, label: {"t": "QQQ", "name": "나스닥 100", "rsi": r, "code": code, "label": label, "p": 600.0, "chg": 1.0}
    assert notify.rsi_alerts({"rsi": [row(72, "ob2", "과매수 부분 익절")]}, st, None) == []  # 처음은 기록만
    assert notify.rsi_alerts({"rsi": [row(73, "ob2", "과매수 부분 익절")]}, st, None) == []  # 같은 구간
    assert notify.rsi_alerts({"rsi": [row(55, None, None)]}, st, None) == []  # 구간 밖
    m = notify.rsi_alerts({"rsi": [row(38, "os1", "과매도 관찰")]}, st, None)
    assert len(m) == 1 and "과매도 관찰" in m[0] and "QQQ" in m[0]


def test_chart_list_orders_signals_first_and_skips_missing():
    import pandas as pd

    from screener import report

    df = pd.DataFrame({"Close": [100.0, 110.0]})
    data = {
        "date": "2026-12-24", "generated": "x", "session": "마감", "legend": [{"name": "매수1국면", "kind": "매수"}],
        "stocks": [{"t": "BBB", "n": "비"}, {"t": "AAA", "n": "에이"}], "indexes": [{"sym": "^GSPC", "name": "S&P 500"}],
        "themes": [{"etf": "SOXX", "name": "반도체", "h": [{"t": "없음", "n": "차트 없음"}]}], "sectors": [],
    }
    out = report.chart_list({"^GSPC": (df, ()), "SOXX": (df, ()), "AAA": (df, ()), "BBB": (df, ())}, data)
    assert [x[0] for x in out["items"]] == ["BBB", "AAA", "^GSPC", "SOXX"]
    assert out["items"][0] == ["BBB", "비", 110.0, 10.0]

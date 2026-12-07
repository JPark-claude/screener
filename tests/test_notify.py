import json

from screener import notify


def data(session="마감"):
    return {
        "date": "2026-12-04",
        "session": session,
        "indexes": [{"name": "S&P 500", "close": 7000.0, "state": "강세(기준선 위·상승각) / 20-60 ↑"}],
        "stocks": [
            {"t": "AAA", "n": "A Co", "sc": 9, "p": 10.0, "tgt": 9.5, "s": "Health Care", "st": "강세 / 20-60 ↑",
             "sig": [["매수2국면(힛트선 지지)", "매수", "2026-12-04"], ["2060 갭회전 상승", "참고", "2026-12-04"]]},
            {"t": "OLD", "n": "Old", "sc": 9, "p": 1.0, "st": "강세", "sig": [["매수2국면", "매수", "2026-12-02"]]},
            {"t": "LOW", "n": "Low", "sc": 2, "p": 1.0, "st": "강세", "sig": [["매수1국면", "매수", "2026-12-04"]]},
        ],
        "themes": [{"etf": "BUG", "name": "사이버보안", "sc": 3, "p": 50.0, "state": "강세",
                    "sig": [["볼린저200 상한 돌파", "매수", "2026-12-04"]]}],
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
    assert "AAA|매수2국면(힛트선 지지)|2026-12-04" in st["sent"]
    # 두 번째 실행: 새 신호 없음, 요약은 이미 기록돼 있어 다시 안 보냄
    notify.main(["--data", str(d), "--state", str(s), "--dry-run"])
    assert "메시지 0통" in capsys.readouterr().out


def test_messages_fit_telegram_limit():
    big = data()
    big["stocks"] = [dict(big["stocks"][0], t=f"T{i}") for i in range(300)]
    msgs = notify.fmt_alerts(big, notify.pick_alerts(big, {"sent": {}}, 5, notify.DEFAULT_SIGNALS), "https://x")
    assert len(msgs) > 1 and all(len(m) <= 4096 for m in msgs)

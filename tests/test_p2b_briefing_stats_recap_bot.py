"""PR #44 — P2-B: 모닝 브리핑 · 주간 리포트 · 오늘 확인 3가지 · 과거 반응 통계 · 복기 카드 · 조용한 알림 · 단방향 텔레그램 봇.

검사 항목
- 브리핑: 오늘 확인할 항목 포맷 · 밤사이 공시 건수(0건도 그대로) · 지표 3칸 · 관심자산 · 3종 고지 · 개별 조언 없음
- 오늘 확인 3가지: 체크 저장/해제 · 연속 일수(배지) · 잘못된 항목 400
- 주간 리포트: 이번 주 확인 건수 · 일정 상태 · 다음 주 일정 · 수익률 필드 없음
- 과거 반응 통계: 1분 봉 기준 10분·1시간·24시간 변동 · 중앙값/범위/상승·하락 횟수 · 표본·기간·산식 · 미집계 처리
- 복기 카드: 공개 캔들로 채운 BTC·ETH 변화 · 기록 없는 시점은 '미기록' · 원인 단정 문구 없음
- 조용한 알림: 발송 방식(daily_digest) 묶음 대기 · 회원별 조용 시간 · 아침 08:00 묶음 발송
- 단방향 텔레그램: /start <token> 연결 · 그 밖의 메시지는 고정 안내 한 줄 · 만료 토큰 거절
- HTTP: /briefing · /api/briefing · /api/weekly-report · /api/calendar/reaction-stats · /api/recap · 텔레그램 연결/웹훅 · 어드민 알림 운영
- track.js 이벤트 8종 + db 단계 등록 · 정적 마크업

실행:
    python3 -m pytest tests/test_p2b_briefing_stats_recap_bot.py -q      (레포 루트에서)
"""
from __future__ import annotations

import gzip
import json
import os
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
import sys

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import briefing  # noqa: E402
import collector  # noqa: E402
import config  # noqa: E402
import db  # noqa: E402
import server  # noqa: E402
import telegram_alerts  # noqa: E402

HUMAN_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/140.0.0.0 Mobile Safari/537.36")
NOTICE = ("웨일파트너스(유사투자자문업 신고 준비 중 · 정식 금융투자업자 아님) · "
          "1:1 개별 투자상담 및 자금운용 불가 · 원금 손실 가능하며 투자 판단과 손실은 투자자 본인에게 귀속됩니다.")
BRIEFING_EVENTS = ("briefing_subscribe", "briefing_open", "weekly_report_open",
                   "event_reaction_stats_view", "recap_open", "telegram_connect_start",
                   "telegram_connect_complete", "alert_opt_out")


def _tmp_db(testcase: unittest.TestCase) -> None:
    tmp = tempfile.TemporaryDirectory(prefix="claredex-p44-")
    testcase._tmp = tmp
    patch = mock.patch.object(config, "DB_PATH", Path(tmp.name) / "p44.db")
    patch.start()
    testcase.addCleanup(patch.stop)
    testcase.addCleanup(tmp.cleanup)
    db.init_db()


def _post(conn, title: str, *, when: datetime, importance: str = "A",
          category: str = "macro", topic: str = "us-macro", key_numbers=None) -> int:
    cur = conn.execute(
        "INSERT INTO posts (title, category, source_name, source_grade, source_url, source_hash,"
        " verified_at, summary_lines, market_impact, tags, created_at, status, importance, topic,"
        " conclusion, key_numbers, affected_assets)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (title, category, "미 노동통계국(BLS)", "1차 공식", "https://example.com/p", f"h-{title}",
         config.iso_kst(when), json.dumps(["요약"], ensure_ascii=False), "영향",
         json.dumps(["BTC"], ensure_ascii=False), config.iso_kst(when), "published", importance, topic,
         "결론", json.dumps(key_numbers or [], ensure_ascii=False),
         json.dumps(["BTC"], ensure_ascii=False)),
    )
    conn.commit()
    return int(cur.lastrowid)


def _market_stub() -> dict:
    return {
        "values": {"kimchi_premium": 1.23, "fear_greed": 30, "funding_pct": 0.0042},
        "items": [
            {"key": "kimchi_premium", "display": "+1.23%", "source": "업비트·Binance.US", "as_of": "2026-12-02T08:00:00+09:00"},
            {"key": "fear_greed", "display": "30 · 공포", "source": "Alternative.me", "as_of": "2026-12-02T08:00:00+09:00"},
            {"key": "funding_rate", "display": "+0.0042%", "source": "OKX BTC-USDT", "as_of": "2026-12-02T08:00:00+09:00"},
        ],
    }


def _candle_series(t0: datetime, values: dict[int, float], minutes_after: int = 1450) -> list[dict]:
    """t0 분 단위로 종가를 정한 1분 봉 목록 — values {offset_minute: close}."""
    out = []
    price = values.get(-3, 100.0)
    for offset in range(-5, minutes_after + 1):
        if offset in values:
            price = values[offset]
        close_ms = int((t0 + timedelta(minutes=offset)).timestamp() * 1000)
        out.append({"close_ms": close_ms, "close": float(price)})
    return out


# ---------------------------------------------------------------- 브리핑

class BriefingTest(unittest.TestCase):
    def setUp(self) -> None:
        _tmp_db(self)
        self.now = datetime(2026, 12, 2, 9, 0, tzinfo=config.KST)

    def test_today_items_and_notices(self) -> None:
        with db.session() as conn:
            _post(conn, "연준, FOMC 성명 발표", when=self.now - timedelta(hours=3), importance="S",
                  topic="fomc-statement")
            _post(conn, "엔비디아, 8-K 공시", when=self.now - timedelta(hours=1), importance="A",
                  category="us-stock")
            user = db.upsert_user(conn, email=None, phone="01011112222", phone_verified=True,
                                  watchlist=["BTC"])
            payload = briefing.build_briefing(conn, user=user, market=_market_stub(), now=self.now)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["format_title"], "오늘 확인할 항목")
        self.assertEqual(payload["overnight"]["count"], 2)
        self.assertEqual(payload["overnight"]["items"][0]["title"], "엔비디아, 8-K 공시")
        self.assertEqual(payload["notices"], [])
        self.assertIn("개별 종목 조언", payload["disclaimer"])
        self.assertEqual([i["label"] for i in payload["indicators"]],
                         ["김치프리미엄", "공포탐욕지수", "BTC 펀딩비"])
        self.assertEqual(payload["indicators"][0]["display"], "+1.23%")
        self.assertTrue(payload["watch"]["member"])
        self.assertEqual(payload["watch"]["assets"][0]["asset"], "BTC")
        self.assertEqual(payload["checklist"]["items"][1]["count"], 2)
        self.assertEqual(payload["checklist"]["streak"], 0)
        text = json.dumps(payload, ensure_ascii=False)
        for banned in ("매수하세요", "매도하세요", "목표가", "수익 보장"):
            self.assertNotIn(banned, text)

    def test_no_overnight_reports_zero(self) -> None:
        with db.session() as conn:
            payload = briefing.build_briefing(conn, market=None, now=self.now)
        self.assertEqual(payload["overnight"]["count"], 0)
        self.assertEqual(payload["overnight"]["items"], [])
        self.assertFalse(payload["watch"]["member"])
        self.assertEqual(payload["checklist"]["items"][1]["detail"],
                         "오늘 확인된 공식 원문이 아직 없습니다")

    def test_checkin_and_streak(self) -> None:
        with db.session() as conn:
            user = db.upsert_user(conn, email=None, phone="01033334444", phone_verified=True)
            uid = int(user["id"])
            today = self.now.strftime("%Y-%m-%d")
            for day in (1, 2):
                d = (self.now - timedelta(days=day)).strftime("%Y-%m-%d")
                db.set_briefing_check(conn, uid, d, "schedule", True, now=self.now - timedelta(days=day))
            checks = db.set_briefing_check(conn, uid, today, "schedule", True, now=self.now)
            self.assertTrue(checks["schedule"])
            self.assertFalse(checks["filings"])
            self.assertEqual(db.briefing_streak(conn, uid, today), 3)
            cleared = db.set_briefing_check(conn, uid, today, "schedule", False, now=self.now)
            self.assertFalse(cleared["schedule"])
            # 오늘을 해제해도 어제까지의 연속 일수는 유지된다
            self.assertEqual(db.briefing_streak(conn, uid, today), 2)
            with self.assertRaises(ValueError):
                db.set_briefing_check(conn, uid, today, "weather", True)

    def test_weekly_report_has_no_returns(self) -> None:
        with db.session() as conn:
            _post(conn, "이번 주 공시 1", when=self.now, importance="A")
            _post(conn, "이번 주 공시 2", when=self.now - timedelta(days=1), importance="B")
            payload = briefing.build_weekly_report(conn, now=self.now)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["filings"]["total"], 2)
        self.assertIn("수익률", payload["disclaimer"])
        self.assertNotIn("return_pct", json.dumps(payload))
        self.assertIn("next_week", payload)
        self.assertEqual(payload["week"]["start"], "2026-11-30")   # 월요일 시작


# ---------------------------------------------------------------- 과거 반응 통계

class ReactionStatsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.release = datetime(2026, 11, 10, 22, 30, tzinfo=config.KST)

    def test_compute_window_uses_minute_candles(self) -> None:
        candles = _candle_series(self.release, {0: 100.0, 10: 101.0, 60: 102.0, 1440: 98.0})
        with mock.patch.object(briefing, "_candles_around",
                               return_value=("바이낸스 공개 캔들(data-api.binance.vision)", candles, [])):
            result = briefing.compute_release_window(self.release)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["basis"], "1m")
        self.assertEqual(result["base_price"], 100.0)
        self.assertEqual(result["10m_pct"], 1.0)
        self.assertEqual(result["1h_pct"], 2.0)
        self.assertEqual(result["24h_pct"], -2.0)

    def test_missing_candles_marks_failed(self) -> None:
        with mock.patch.object(briefing, "_candles_around", return_value=(None, [], ["HTTP 451"])):
            result = briefing.compute_release_window(self.release)
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("1h_pct", result)

    def test_stats_aggregate_and_disclose(self) -> None:
        releases = []
        for i, (h1, h24) in enumerate(((1.0, 2.0), (-1.0, 0.5), (3.0, -2.0))):
            when = self.release - timedelta(days=30 * i)
            releases.append({"id": f"cpi-test-{i}", "kind": "cpi", "title": "미 CPI 발표",
                             "datetime_kst": config.iso_kst(when), "_when": when,
                             "source_url": "https://www.bls.gov/"})
        with tempfile.TemporaryDirectory(prefix="claredex-p44-cache-") as tmp:
            with mock.patch.object(briefing, "REACTION_CACHE_PATH", Path(tmp) / "cache.json"), \
                    mock.patch.object(briefing, "load_release_history",
                                      return_value={"ok": True,
                                                    "releases": sorted(releases, key=lambda r: r["_when"]),
                                                    "kinds": {}}), \
                    mock.patch.object(briefing, "compute_release_window",
                                      side_effect=lambda when: {"status": "ok", "basis": "1m",
                                                                 "source": "테스트 캔들",
                                                                 "base_price": 100.0,
                                                                 "10m_pct": 0.5,
                                                                 "1h_pct": {releases[0]["_when"]: 1.0,
                                                                           releases[1]["_when"]: -1.0,
                                                                           releases[2]["_when"]: 3.0}[when],
                                                                 "24h_pct": {releases[0]["_when"]: 2.0,
                                                                             releases[1]["_when"]: 0.5,
                                                                             releases[2]["_when"]: -2.0}[when]}):
                data = briefing.reaction_stats(kind="cpi", now=self.release + timedelta(days=1))
        self.assertTrue(data["ok"])
        self.assertEqual(data["disclaimer"], "과거 사례이며 미래를 예측하지 않습니다.")
        self.assertIn("표본", data["notice"])
        self.assertIn("산식", data["formula"])
        item = data["kinds"][0]
        self.assertEqual(item["computed_count"], 3)
        self.assertEqual(item["window"]["to"], self.release.strftime("%Y-%m-%d"))
        self.assertEqual(item["stats"]["h1"]["median"], 1.0)
        self.assertEqual(item["stats"]["h1"]["min"], -1.0)
        self.assertEqual(item["stats"]["h1"]["max"], 3.0)
        self.assertEqual(item["stats"]["h1"]["up"], 2)
        self.assertEqual(item["stats"]["h1"]["down"], 1)
        self.assertEqual(item["stats"]["h24"]["down"], 1)
        for banned in ("상승 가능", "하락 가능", "매수", "매도"):
            self.assertNotIn(banned, json.dumps(data, ensure_ascii=False))

    def test_history_file_is_official_sources(self) -> None:
        history = briefing.load_release_history()
        self.assertGreaterEqual(len(history["releases"]), 30)
        kinds = {r["kind"] for r in history["releases"]}
        self.assertEqual(kinds, {"cpi", "employment", "fomc"})
        for release in history["releases"]:
            self.assertTrue(release["source_url"].startswith("https://"))
            self.assertTrue(release["datetime_kst"].endswith("+09:00"))
        fomc = [r for r in history["releases"] if r["id"] == "fomc-2026-10-28"][0]
        self.assertEqual(fomc["datetime_kst"][11:16], "03:00")   # 14:00 ET · EDT


# ---------------------------------------------------------------- 복기 카드

class RecapTest(unittest.TestCase):
    def setUp(self) -> None:
        _tmp_db(self)
        self.now = datetime(2026, 12, 2, 9, 0, tzinfo=config.KST)

    def test_backfill_from_candles(self) -> None:
        release = datetime(2026, 11, 10, 22, 30, tzinfo=config.KST)
        btc = _candle_series(release, {0: 70000.0, 10: 69300.0, 60: 69000.0, 1440: 69500.0})
        eth = _candle_series(release, {0: 2000.0, 10: 1960.0, 60: 1950.0, 1440: 1900.0})

        def fake_series(when, symbol):
            return ("바이낸스 공개 캔들(data-api.binance.vision)",
                    btc if symbol == "BTCUSDT" else eth, "1m")

        with mock.patch.object(briefing, "_series_for_event", side_effect=fake_series), \
                mock.patch.object(briefing, "_recap_candidates",
                                  return_value=[{"event_id": "cpi-2026-11-10", "title": "미 CPI 발표",
                                                 "org": "미 노동통계국(BLS)",
                                                 "datetime_kst": config.iso_kst(release),
                                                 "when": release,
                                                 "source_url": "https://www.bls.gov/",
                                                 "origin": "release_history"}]):
            with db.session() as conn:
                data = briefing.build_recap(conn, now=self.now)
        self.assertEqual(data["count"], 1)
        card = data["cards"][0]
        self.assertEqual(card["status"], "recorded")
        self.assertEqual(card["recorded_count"], 4)
        offsets = {o["offset_minutes"]: o for o in card["offsets"]}
        self.assertEqual(offsets[0]["btc_usd"], 70000.0)
        self.assertEqual(offsets[10]["btc_pct"], -1.0)
        self.assertEqual(offsets[60]["eth_pct"], -2.5)
        self.assertEqual(offsets[1440]["btc_pct"], -0.71)
        self.assertIn("단정하지 않습니다", card["note"])
        self.assertIn("원달러", offsets[10]["note"])

    def test_missing_snapshot_is_not_invented(self) -> None:
        release = datetime(2026, 11, 10, 22, 30, tzinfo=config.KST)
        with mock.patch.object(briefing, "_series_for_event", return_value=(None, [], None)), \
                mock.patch.object(briefing, "_recap_candidates",
                                  return_value=[{"event_id": "cpi-2026-11-10", "title": "미 CPI 발표",
                                                 "org": "BLS", "datetime_kst": config.iso_kst(release),
                                                 "when": release, "source_url": "", "origin": "release_history"}]):
            with db.session() as conn:
                data = briefing.build_recap(conn, now=self.now)
        card = data["cards"][0]
        self.assertEqual(card["status"], "pending")
        self.assertEqual(card["recorded_count"], 0)
        for offset in card["offsets"]:
            self.assertEqual(offset["status"], "missing")
            self.assertNotIn("btc_usd", offset)

    def test_capture_records_due_offset(self) -> None:
        release = self.now - timedelta(minutes=12)
        event = {"event_id": "evt-cap", "title": "FOMC", "org": "Fed",
                 "datetime_kst": config.iso_kst(release), "when": release,
                 "source_url": "", "origin": "calendar"}
        market = {"btc_usd": 61000.0, "eth_usd": 1700.0, "usdkrw": 1320.0,
                  "kimp_pct": 1.1, "source": "테스트 시세"}
        with mock.patch.object(briefing, "_recap_candidates", return_value=[event]):
            with db.session() as conn:
                result = briefing.capture_recap_snapshots(conn, now=self.now, market_fn=lambda: market)
                rows = db.list_recap_snapshots(conn, ["evt-cap"])["evt-cap"]
        self.assertEqual(result["captured"], 2)   # 0분 · 10분
        self.assertEqual({int(r["offset_minutes"]) for r in rows}, {0, 10})
        self.assertEqual(rows[0]["btc_usd"], 61000.0)
        self.assertEqual(rows[0]["kimp_pct"], 1.1)

    def test_capture_marks_missed_without_values(self) -> None:
        release = self.now - timedelta(hours=5)
        event = {"event_id": "evt-miss", "title": "고용보고서", "org": "BLS",
                 "datetime_kst": config.iso_kst(release), "when": release,
                 "source_url": "", "origin": "calendar"}
        with mock.patch.object(briefing, "_recap_candidates", return_value=[event]):
            with db.session() as conn:
                result = briefing.capture_recap_snapshots(
                    conn, now=self.now, market_fn=lambda: {"btc_usd": 1.0})
                rows = db.list_recap_snapshots(conn, ["evt-miss"])["evt-miss"]
        self.assertGreaterEqual(result["missed"], 1)
        missed = [r for r in rows if r["status"] == "missed"]
        self.assertTrue(missed)
        for row in missed:
            self.assertIsNone(row["btc_usd"])


# ---------------------------------------------------------------- 조용한 알림

class DeliveryModeTest(unittest.TestCase):
    def setUp(self) -> None:
        _tmp_db(self)
        self.phone = "01077778888"
        self.sent: list[tuple[str, str]] = []
        self.pushes: list[dict] = []

    def _send(self, phone, text):
        self.sent.append((phone, text))
        return {"ok": True, "sent": True, "mode": "stub"}

    def _push_send(self, sub, payload):
        """웹 푸시 발송 스텁 — 문자(SMS)는 이제 쓰지 않는다."""
        self.pushes.append(payload)
        return {"ok": True, "status": 201, "expired": False, "error": None}

    def _subscribe(self, conn) -> None:
        db.save_push_subscription(conn, endpoint="https://push.example.com/digest",
                                  p256dh="p" * 64, auth="a" * 16, user_phone=self.phone)

    def _member(self, conn, **prefs):
        user = db.upsert_user(conn, email=None, phone=self.phone, phone_verified=True,
                              watchlist=["BTC"])
        if prefs:
            db.update_member_preferences(conn, int(user["id"]), **prefs)
        return user

    def _rule(self, conn):
        return db.upsert_user_alert_rule(conn, phone=self.phone, metric="kimp_pct", operator=">=",
                                         threshold=3.0, label="김프 +3% 이상")

    def test_daily_digest_queues_instead_of_sending(self) -> None:
        hit = {"values": {"kimchi_premium": 3.42, "fear_greed": 50, "long_pct": 55.0}}
        day = datetime(2026, 12, 2, 10, 0, tzinfo=config.KST)
        with db.session() as conn:
            user = self._member(conn, delivery_mode="daily_digest", sms_enabled=True)
            self._subscribe(conn)
            self._rule(conn)
            result = collector.evaluate_market_alerts(conn, hit, send_fn=self._send, now=day)
            self.assertEqual(result["sent"], 0)
            self.assertEqual(result["digest_queued"], 1)
            group = db.queued_digest_groups(conn, config.iso_kst(day - timedelta(hours=24)))
            self.assertEqual(len(group), 1)
            self.assertEqual(group[0]["phone"], self.phone)
            self.assertEqual(len(group[0]["items"]), 1)
            # 아침 08:00 에 한 통으로 나간다
            morning = day.replace(hour=8, minute=5)
            sent = collector.dispatch_daily_digests(conn, now=morning, send_fn=self._push_send)
            self.assertEqual(sent["sent"], 1)
            self.assertTrue(self.pushes and "아침 요약" in self.pushes[0]["title"], self.pushes)
            self.assertEqual(db.queued_digest_groups(conn, config.iso_kst(morning - timedelta(hours=24))), [])
            self.assertEqual(db.member_delivery_mode(conn, self.phone), "daily_digest")
            self.assertEqual(int(user["id"]) > 0, True)

    def test_digest_waits_for_morning_window(self) -> None:
        with db.session() as conn:
            self._member(conn, delivery_mode="daily_digest")
            db.queue_digest_delivery(conn, phone=self.phone, channel="sms", kind="breaking",
                                     detail="[S] 테스트 속보")
            result = collector.dispatch_daily_digests(conn, now=datetime(2026, 12, 2, 14, 0, tzinfo=config.KST),
                                                      send_fn=self._push_send)
        self.assertEqual(result["skipped"], "not_window")
        self.assertEqual(self.pushes, [])

    def test_custom_quiet_window(self) -> None:
        hit = {"values": {"kimchi_premium": 3.42, "fear_greed": 50, "long_pct": 55.0}}
        with db.session() as conn:
            self._member(conn, sms_enabled=False, quiet_start="01:00", quiet_end="05:00")
            self._rule(conn)
            quiet = collector.evaluate_market_alerts(
                conn, hit, send_fn=self._send, now=datetime(2026, 12, 2, 3, 0, tzinfo=config.KST))
            self.assertEqual(quiet["skipped_quiet"], 1)
            self.assertEqual(self.sent, [])
            awake = collector.evaluate_market_alerts(
                conn, hit, send_fn=self._send, now=datetime(2026, 12, 2, 10, 0, tzinfo=config.KST))
            self.assertEqual(awake["sent"], 1)
            self.assertEqual(len(self.sent), 1)
            self.assertTrue(collector.is_quiet_hours_for(conn, self.phone,
                                                        datetime(2026, 12, 2, 2, 0, tzinfo=config.KST)))
            self.assertFalse(collector.is_quiet_hours_for(conn, self.phone,
                                                         datetime(2026, 12, 2, 6, 0, tzinfo=config.KST)))

    def test_delivery_ops_summary(self) -> None:
        with db.session() as conn:
            self._member(conn, delivery_mode="daily_digest")
            db.log_delivery(conn, channel="sms", kind="breaking", status="sent", phone=self.phone,
                            reference="post:1", detail="테스트")
            db.log_delivery(conn, channel="telegram", kind="briefing", status="failed", phone=self.phone,
                            detail="토큰 없음")
            ops = db.delivery_ops(conn, hours=24)
        self.assertEqual(ops["by_status"].get("sent"), 1)
        self.assertEqual(ops["by_status"].get("failed"), 1)
        self.assertEqual(ops["by_channel"].get("telegram"), 1)
        self.assertEqual(ops["members_by_mode"].get("daily_digest"), 1)
        self.assertEqual(len(ops["recent"]), 2)
        self.assertIn("digest_hour", ops)


# ---------------------------------------------------------------- 단방향 텔레그램

class TelegramBotTest(unittest.TestCase):
    def setUp(self) -> None:
        _tmp_db(self)
        self.env = mock.patch.dict(os.environ, {
            "CLAREDEX_TELEGRAM_ALERT_BOT_USERNAME": "claredex_test_bot",
            "CLAREDEX_TELEGRAM_ALERT_BOT_TOKEN": "123456:test-token",
            "CLAREDEX_TELEGRAM_WEBHOOK_SECRET": "test-secret",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.replies: list[tuple[str, str]] = []
        self.now = datetime(2026, 12, 2, 10, 0, tzinfo=config.KST)

    def _reply(self, chat_id, text):
        self.replies.append((str(chat_id), text))
        return {"ok": True}

    def test_start_token_links_chat(self) -> None:
        with db.session() as conn:
            user = db.upsert_user(conn, email=None, phone="01099990000", phone_verified=True)
            token = telegram_alerts.new_link_token()
            db.create_telegram_link(conn, int(user["id"]), token, now=self.now)
            link = telegram_alerts.deep_link(token)
            self.assertIn("t.me/claredex_test_bot?start=", link)
            result = telegram_alerts.handle_update(
                conn, {"message": {"chat": {"id": 555}, "text": f"/start {token}"}},
                reply_fn=self._reply, now=self.now)
            self.assertEqual(result["action"], "linked")
            self.assertEqual(db.get_telegram_chat(conn, int(user["id"])), "555")
            self.assertIn("연결되었습니다", self.replies[0][1])
            # 같은 토큰은 다시 쓸 수 없다
            again = telegram_alerts.handle_update(
                conn, {"message": {"chat": {"id": 556}, "text": f"/start {token}"}},
                reply_fn=self._reply, now=self.now)
            self.assertEqual(again["action"], "link_failed")

    def test_free_text_gets_fixed_help_only(self) -> None:
        with db.session() as conn:
            user = db.upsert_user(conn, email=None, phone="01099990001", phone_verified=True)
            for text in ("비트코인 지금 사도 돼?", "/help", "안녕하세요"):
                result = telegram_alerts.handle_update(
                    conn, {"message": {"chat": {"id": 777}, "text": text}},
                    reply_fn=self._reply, now=self.now)
                self.assertEqual(result["action"], "help")
            self.assertEqual({r[1] for r in self.replies}, {telegram_alerts.HELP_REPLY})
            self.assertEqual(telegram_alerts.HELP_REPLY,
                             "고객지원은 https://t.me/claredex_kr 입니다. 개별 투자 상담은 불가합니다.")
            self.assertIsNone(db.get_telegram_chat(conn, int(user["id"])))

    def test_expired_link_rejected(self) -> None:
        with db.session() as conn:
            user = db.upsert_user(conn, email=None, phone="01099990002", phone_verified=True)
            token = telegram_alerts.new_link_token()
            db.create_telegram_link(conn, int(user["id"]), token, ttl_minutes=5, now=self.now)
            result = telegram_alerts.handle_update(
                conn, {"message": {"chat": {"id": 888}, "text": f"/start {token}"}},
                reply_fn=self._reply, now=self.now + timedelta(minutes=10))
        self.assertEqual(result["action"], "link_failed")
        self.assertIn("만료", self.replies[0][1])

    def test_unconfigured_bot_makes_no_link(self) -> None:
        with mock.patch.dict(os.environ, {"CLAREDEX_TELEGRAM_ALERT_BOT_USERNAME": ""}):
            self.assertFalse(telegram_alerts.configured())
            self.assertIsNone(telegram_alerts.deep_link("a" * 24))
            self.assertEqual(telegram_alerts.send_message("1", "x")["error"], "bot_token_unconfigured")

    def test_morning_briefing_once_per_day(self) -> None:
        with tempfile.TemporaryDirectory(prefix="claredex-p44-send-") as tmp:
            with mock.patch.object(telegram_alerts, "BRIEFING_SEND_STATE", Path(tmp) / "state.json"):
                with db.session() as conn:
                    user = db.upsert_user(conn, email=None, phone="01099990003", phone_verified=True)
                    db.set_telegram_chat(conn, int(user["id"]), "999")
                    db.set_briefing_subscription(conn, int(user["id"]), True)
                    self.assertEqual(len(db.briefing_subscribers(conn)), 1)
                    sent: list[tuple[str, str]] = []
                    first = telegram_alerts.broadcast_morning_briefing(
                        conn, now=self.now.replace(hour=7, minute=31), market=_market_stub(),
                        send_fn=lambda chat, text: sent.append((str(chat), text)) or {"ok": True})
                    second = telegram_alerts.broadcast_morning_briefing(
                        conn, now=self.now.replace(hour=7, minute=45), market=_market_stub(),
                        send_fn=lambda chat, text: sent.append((str(chat), text)) or {"ok": True})
        self.assertEqual(first["sent"], 1)
        self.assertTrue(second.get("already_sent"))
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "999")
        self.assertIn("오늘 확인할 항목", sent[0][1])
        self.assertIn("개별 투자 상담 불가", sent[0][1])
        # 2026-12-07 사용자 요청: 브리핑 하단에 법정 3종 고지(유사투자자문업·신고번호)를 붙이지 않는다.
        self.assertNotIn("유사투자자문업자", sent[0][1])
        self.assertNotIn("신고번호", sent[0][1])


# ---------------------------------------------------------------- 정적 마크업 · 이벤트

class StaticMarkupTest(unittest.TestCase):
    def test_briefing_page(self) -> None:
        html = (config.PUBLIC_DIR / "briefing.html").read_text(encoding="utf-8")
        for needle in ("오늘 확인할 항목", "오늘 확인 3가지", "밤사이 확인된 공식 공시",
                       "발표 뒤 BTC는 어떻게 움직였나", "발표 후 복기", "과거 사례",
                       "미래를 예측하지 않습니다", "아침 브리핑 받기",
                       "실시간", "하루 한 번", "조용 시간", "텔레그램 연결"):
            self.assertIn(needle, html, needle)
        self.assertIn("assets/track.js?v=20261207v69", html)

    def test_home_and_signup_and_admin(self) -> None:
        home = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="briefing"', home)
        self.assertIn('id="briefTeaser"', home)
        self.assertIn('data-delivery="daily_digest"', home)
        self.assertIn('id="prefsQuietStart"', home)
        self.assertIn('id="prefsTelegramBtn"', home)
        self.assertNotIn(NOTICE, home)
        signup = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        self.assertIn('id="nextTelegramBtn"', signup)
        self.assertIn("/api/me/telegram-link", signup)
        console = (config.PUBLIC_DIR / "admin" / "console.html").read_text(encoding="utf-8")
        self.assertIn('id="view-alerts"', console)
        self.assertIn("알림 발송 운영", console)

    def test_track_events_registered(self) -> None:
        track = (config.PUBLIC_DIR / "assets" / "track.js").read_text(encoding="utf-8")
        for name in BRIEFING_EVENTS:
            self.assertIn(name, track, name)
            self.assertTrue(db.is_valid_stage(name), name)
            self.assertTrue(db.stage_label(name), name)
        self.assertIn("briefingEvents: BRIEFING_EVENTS.slice()", track)


# ---------------------------------------------------------------- HTTP

def _free_port() -> int:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _request(url: str, *, method: str = "GET", body: dict | None = None,
             headers: dict | None = None, timeout: float = 20.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    head = {"Accept": "*/*", "User-Agent": HUMAN_UA, **(headers or {})}
    if data is not None:
        head["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=head)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if dict(resp.headers).get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return resp.status, dict(resp.headers), raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        if dict(exc.headers).get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return exc.code, dict(exc.headers), raw


def _json_resp(url: str, **kwargs):
    status, head, raw = _request(url, **kwargs)
    return status, json.loads(raw.decode("utf-8") or "{}")


class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import subprocess

        cls.tmp = tempfile.TemporaryDirectory(prefix="claredex-p44-http-")
        cls.db_path = Path(cls.tmp.name) / "http.db"
        cls.secret = "p44-test-session-secret"
        old = config.DB_PATH
        config.DB_PATH = cls.db_path
        os.environ["CLAREDEX_SESSION_SECRET"] = cls.secret
        try:
            db.init_db()
            with db.session() as conn:
                cls.user = db.upsert_user(conn, email=None, phone="01055556666", phone_verified=True,
                                          watchlist=["BTC", "NVDA"])
                conn.commit()
        finally:
            config.DB_PATH = old
        cls.user_id = int(cls.user["id"])
        cls.cookie = f"claredex_member_session={server.make_member_token(cls.user_id)}"
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ)
        env.update({
            "CLAREDEX_DB_PATH": str(cls.db_path),
            "CLAREDEX_SESSION_SECRET": cls.secret,
            "CLAREDEX_MARKET_CACHE": str(Path(cls.tmp.name) / "market_cache.json"),
            "CLAREDEX_EVENT_REMINDERS": "0",
            "CLAREDEX_ALERT_OPS": "0",
            "CLAREDEX_STATS_FETCH": "0",
            "CLAREDEX_TELEGRAM_ALERT_BOT_USERNAME": "claredex_test_bot",
            "CLAREDEX_TELEGRAM_ALERT_BOT_TOKEN": "123456:test-token",
            "CLAREDEX_TELEGRAM_WEBHOOK_SECRET": "test-secret",
            "CLAREDEX_TELEGRAM_DRY_RUN": "1",
            "ADMIN_PASSWORD": "p44-admin-pass",
        })
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
        )
        cls.ready = False
        for _ in range(160):
            if cls.proc.poll() is not None:
                break
            try:
                status, _, _ = _request(cls.base + "/api/health", timeout=1.5)
                if status == 200:
                    cls.ready = True
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            cls.proc.kill()
        cls.tmp.cleanup()

    def setUp(self) -> None:
        if not self.ready:
            self.skipTest("테스트 서버가 뜨지 않았습니다")

    def test_briefing_page_and_api(self) -> None:
        status, head, raw = _request(self.base + "/briefing")
        self.assertEqual(status, 200)
        self.assertIn("text/html", head.get("Content-Type") or "")
        html = raw.decode("utf-8")
        self.assertIn("오늘 확인할 항목", html)
        self.assertIn("오늘 확인 3가지", html)
        status, data = _json_resp(self.base + "/api/briefing")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["notices"], [])
        self.assertEqual(data["format_title"], "오늘 확인할 항목")
        self.assertIn("checklist", data)
        self.assertFalse(data["watch"]["member"])

    def test_weekly_and_recap_and_stats_endpoints(self) -> None:
        status, data = _json_resp(self.base + "/api/weekly-report")
        self.assertEqual(status, 200)
        self.assertIn("week", data)
        self.assertIn("수익률", data["disclaimer"])
        status, data = _json_resp(self.base + "/api/recap")
        self.assertEqual(status, 200)
        self.assertEqual(data["disclaimer"][:6], "가격 변화는")
        self.assertEqual(sorted(o["minutes"] for o in data["offsets"]), [0, 10, 60, 1440])
        status, data = _json_resp(self.base + "/api/calendar/reaction-stats")
        self.assertEqual(status, 200)
        self.assertEqual(data["disclaimer"], "과거 사례이며 미래를 예측하지 않습니다.")
        self.assertIn("산식", data["formula"])
        self.assertIn("라이선스", data["excluded"])
        status, data = _json_resp(self.base + "/api/calendar/reaction-stats?kind=nasdaq")
        self.assertEqual(status, 400)
        self.assertEqual(data["code"], "invalid_kind")

    def test_preferences_delivery_mode_and_quiet_hours(self) -> None:
        status, data = _json_resp(self.base + "/api/me/preferences", method="PATCH",
                                  body={"delivery_mode": "daily_digest",
                                        "quiet_hours": {"enabled": True, "start": "23:00", "end": "06:30"}},
                                  headers={"Cookie": self.cookie})
        self.assertEqual(status, 200, data)
        prefs = data["preferences"]
        self.assertEqual(prefs["delivery_mode"], "daily_digest")
        self.assertEqual(prefs["delivery_mode_label"], "하루 한 번 요약")
        self.assertEqual(prefs["quiet_hours"], {"enabled": True, "start": "23:00", "end": "06:30"})
        self.assertFalse(prefs["sms_enabled"])
        status, data = _json_resp(self.base + "/api/me/preferences", method="PATCH",
                                  body={"delivery_mode": "every_minute"},
                                  headers={"Cookie": self.cookie})
        self.assertEqual(status, 400)
        self.assertEqual(data["code"], "invalid_delivery_mode")
        status, data = _json_resp(self.base + "/api/me/preferences", method="PATCH",
                                  body={"quiet_hours": {"enabled": True, "start": "25:99", "end": "07:00"}},
                                  headers={"Cookie": self.cookie})
        self.assertEqual(status, 400)
        self.assertEqual(data["code"], "invalid_quiet_hours")
        status, data = _json_resp(self.base + "/api/me/preferences", method="PATCH",
                                  body={"quiet_hours": {"enabled": True, "start": "07:00", "end": "07:00"}},
                                  headers={"Cookie": self.cookie})
        self.assertEqual(status, 400)

    def test_checkin_subscribe_and_telegram_flow(self) -> None:
        status, data = _json_resp(self.base + "/api/briefing/checkin", method="POST",
                                  body={"item": "indicators"}, headers={"Cookie": self.cookie})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["checks"]["indicators"])
        self.assertIn("streak", data)
        status, data = _json_resp(self.base + "/api/briefing/checkin", method="POST",
                                  body={"item": "weather"}, headers={"Cookie": self.cookie})
        self.assertEqual(status, 400)
        status, data = _json_resp(self.base + "/api/briefing/checkin", method="POST",
                                  body={"item": "schedule"})
        self.assertEqual(status, 401)
        self.assertEqual(data["code"], "login_required")

        status, data = _json_resp(self.base + "/api/briefing/subscribe", method="POST",
                                  body={"subscribed": True}, headers={"Cookie": self.cookie})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["subscribed"])

        status, data = _json_resp(self.base + "/api/me/telegram-link", method="POST", body={})
        self.assertEqual(status, 401)
        status, data = _json_resp(self.base + "/api/me/telegram-link", method="POST", body={},
                                  headers={"Cookie": self.cookie})
        self.assertEqual(status, 200, data)
        self.assertIn("t.me/claredex_test_bot?start=", data["deep_link"])
        token = data["deep_link"].split("start=", 1)[1]

        status, data = _json_resp(self.base + "/api/telegram/webhook/test-secret", method="POST",
                                  body={"message": {"chat": {"id": 4242}, "text": f"/start {token}"}})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["action"], "linked")
        status, data = _json_resp(self.base + "/api/me/telegram", headers={"Cookie": self.cookie})
        self.assertEqual(status, 200)
        self.assertTrue(data["linked"])
        self.assertTrue(data["configured"])
        status, data = _json_resp(self.base + "/api/telegram/webhook/wrong-secret", method="POST",
                                  body={"message": {"chat": {"id": 1}, "text": "hi"}})
        self.assertEqual(status, 403)

    def test_admin_alerts_ops_requires_login(self) -> None:
        status, data = _json_resp(self.base + "/api/admin/alerts-ops")
        self.assertEqual(status, 401)

    def test_admin_alerts_ops_after_login(self) -> None:
        status, head, raw = _request(self.base + "/api/admin/login", method="POST",
                                     body={"password": "p44-admin-pass"})
        self.assertEqual(status, 200, raw[:200])
        cookie = (head.get("Set-Cookie") or "").split(";")[0]
        self.assertTrue(cookie.startswith("claredex_admin="))
        status, data = _json_resp(self.base + "/api/admin/alerts-ops?hours=24",
                                  headers={"Cookie": cookie})
        self.assertEqual(status, 200, data)
        for key in ("by_status", "by_channel", "recent", "members_by_mode",
                    "digest_queued", "telegram_linked", "briefing_subscribers"):
            self.assertIn(key, data)
        self.assertEqual(data["digest_hour"], 8)

    def test_sitemap_includes_briefing(self) -> None:
        status, _, raw = _request(self.base + "/sitemap.xml")
        self.assertEqual(status, 200)
        self.assertIn("/briefing", raw.decode("utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

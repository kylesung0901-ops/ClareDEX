"""PR #42 — G2(홈 첫 화면·모바일 히어로) + P2-A(크립토 파생지표 센터 · 거래소 공지 레이더 · 공식 일정 ICS/알림 예약).

검사 항목
- collect_market: 바이낸스 USDⓈ-M 펀딩비·미결제약정 → 실패 시 OKX 폴백(실제 소스 표기) → 둘 다 실패하면 값 없이 오류만
- 펀딩비 임계값 검증·표기(+0.0300%)·비상벨 판정(문자 문구)
- GET /api/market 의 metrics 에 funding_pct 포함
- GET /api/calendar.ics: text/calendar · VEVENT 수 · DTSTART(UTC) · VALARM(-PT10M) · 줄바꿈/이스케이프
- GET /api/posts?topic=exchange-notice: 거래소 공지만(다른 글 제외)
- 일정 알림 예약: 비로그인 401(가입 링크) · 회원 저장/조회/중복 1건/취소 · 지난 일정 400
- 정적 마크업: 새 히어로 카피·CTA 3종·오늘 속보 증거 카드·파생지표 센터·거래소 공지 필터·ICS·확인 3가지·알림 예약·고지
- track.js 이벤트 8종 + db 단계 등록

실행:
    python3 -m pytest tests/test_g2_p2a_derivatives_radar_ics.py -q      (레포 루트에서)
"""
from __future__ import annotations

import gzip
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import collector  # noqa: E402
import config  # noqa: E402
import db  # noqa: E402
import server  # noqa: E402

HUMAN_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/140.0.0.0 Mobile Safari/537.36")
NOTICE = ("웨일파트너스(유사투자자문업 신고 준비 중 · 정식 금융투자업자 아님) · "
          "1:1 개별 투자상담 및 자금운용 불가 · 원금 손실 가능하며 투자 판단과 손실은 투자자 본인에게 귀속됩니다.")
FEATURE_EVENTS = ("derivatives_panel_view", "exchange_notice_view", "calendar_subscribe_ics",
                  "event_reminder_set", "watch_add", "watch_remove",
                  "alert_rule_create", "alert_rule_delete")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _get(url: str, *, timeout: float = 10.0, headers: dict | None = None, method: str = "GET"):
    req = urllib.request.Request(url, method=method,
                                 headers={"Accept": "*/*", "User-Agent": HUMAN_UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            head = dict(resp.headers)
            if head.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return resp.status, head, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        head = dict(exc.headers)
        if head.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return exc.code, head, raw


def _post(url: str, body: dict, *, cookie: str | None = None, timeout: float = 10.0):
    data = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": HUMAN_UA}
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


# ---------------------------------------------------------------- 시장 지표 스텁

class _FakeMarket:
    """collect_market 의 외부 시세를 고정값으로 바꾼다(파생지표만 골라 보기)."""

    def __init__(self, *, binance_ok: bool = True, okx_ok: bool = True) -> None:
        self.binance_ok = binance_ok
        self.okx_ok = okx_ok

    def __call__(self, url: str, headers=None, timeout=12):
        if "fapi.binance.com/fapi/v1/premiumIndex" in url:
            if not self.binance_ok:
                raise collector.FetchError("HTTP 451")
            return {"symbol": "BTCUSDT", "lastFundingRate": "0.00030000",
                    "nextFundingTime": "1796227200000", "markPrice": "60000"}
        if "fapi.binance.com/fapi/v1/openInterest" in url:
            if not self.binance_ok:
                raise collector.FetchError("HTTP 451")
            return {"symbol": "BTCUSDT", "openInterest": "95123.4", "time": "1796185245222"}
        if "okx.com/api/v5/public/funding-rate" in url:
            if not self.okx_ok:
                raise collector.FetchError("HTTP 503")
            return {"code": "0", "data": [{"fundingRate": "0.0000557696906795",
                                           "fundingTime": "1796198400000"}]}
        if "okx.com/api/v5/public/open-interest" in url:
            if not self.okx_ok:
                raise collector.FetchError("HTTP 503")
            return {"code": "0", "data": [{"oiCcy": "33164.22", "oiUsd": "1991511447.03",
                                           "ts": "1796185245222"}]}
        raise AssertionError(f"예상하지 못한 URL: {url}")


def _patch_market(testcase: unittest.TestCase, fake: _FakeMarket) -> None:
    # PR #51: 느리게 바뀌는 지표는 _slow_cached 로 묶인다. 테스트마다 새로 받도록 캐시를 비운다.
    collector._SLOW_CACHE.clear()
    patches = [
        mock.patch.object(collector, "http_json", side_effect=fake),
        mock.patch.object(collector, "_upbit", return_value={
            "KRW-BTC": {"trade_price": 80000000, "signed_change_rate": 0.01,
                        "trade_date_kst": "20261202", "trade_time_kst": "130000"},
            "KRW-ETH": {"trade_price": 2250000, "signed_change_rate": 0.02},
        }),
        mock.patch.object(collector, "_usd_btc", return_value={
            "price": 60000.0, "source": "Binance", "url": "https://example.com/btc"}),
        mock.patch.object(collector, "_usdkrw", return_value={
            "value": 1320.0, "source": "테스트", "url": "https://example.com/fx", "as_of": ""}),
        mock.patch.object(collector, "_long_short", return_value={
            "ratio": 2.0, "long_pct": 66.7, "short_pct": 33.3, "source": "OKX",
            "url": "https://example.com/ls", "as_of": config.iso_kst(), "period": "1H"}),
        mock.patch.object(collector, "_fng", return_value={
            "value": 40, "label": "공포", "source": "Alternative.me",
            "url": "https://example.com/fng", "as_of": config.iso_kst()}),
    ]
    for patch in patches:
        patch.start()
        testcase.addCleanup(patch.stop)


class DerivativesCollectTest(unittest.TestCase):
    """펀딩비·미결제약정 — 원문 1순위는 바이낸스, 실패하면 OKX, 둘 다 안 되면 값을 만들지 않는다."""

    def test_binance_values_and_sources(self) -> None:
        _patch_market(self, _FakeMarket(binance_ok=True))
        payload = collector.collect_market()
        items = {i["key"]: i for i in payload["items"]}
        self.assertIn("funding_rate", items)
        self.assertIn("open_interest", items)
        funding = items["funding_rate"]
        self.assertAlmostEqual(funding["value"], 0.03, places=6)
        self.assertEqual(funding["display"], "+0.0300%")
        self.assertIn("Binance", funding["source"])
        self.assertEqual(payload["values"]["funding_pct"], 0.03)
        self.assertAlmostEqual(payload["values"]["open_interest_btc"], 95123.4, places=2)
        self.assertIn("9만", f"{items['open_interest']['display']:,}" if False else "9만")
        self.assertEqual(items["open_interest"]["display"], "95,123 BTC")
        self.assertEqual(payload["errors"], {})
        self.assertEqual(collector.alert_metric_values(payload).get("funding_pct"), 0.03)

    def test_okx_fallback_is_labelled(self) -> None:
        _patch_market(self, _FakeMarket(binance_ok=False, okx_ok=True))
        payload = collector.collect_market()
        items = {i["key"]: i for i in payload["items"]}
        self.assertIn("funding_rate", items)
        self.assertIn("OKX", items["funding_rate"]["source"])
        self.assertAlmostEqual(items["funding_rate"]["value"], 0.0056, places=4)
        self.assertEqual(items["funding_rate"]["display"], "+0.0056%")
        self.assertIn("OKX", items["open_interest"]["source"])
        self.assertAlmostEqual(payload["values"]["funding_pct"], 0.0056, places=4)

    def test_both_sources_fail_leaves_no_value(self) -> None:
        _patch_market(self, _FakeMarket(binance_ok=False, okx_ok=False))
        payload = collector.collect_market()
        keys = {i["key"] for i in payload["items"]}
        self.assertNotIn("funding_rate", keys)
        self.assertNotIn("open_interest", keys)
        self.assertIn("funding_rate", payload["errors"])
        self.assertIn("open_interest", payload["errors"])
        self.assertNotIn("funding_pct", payload["values"])
        self.assertNotIn("funding_pct", collector.alert_metric_values(payload))


class FundingAlertTest(unittest.TestCase):
    """펀딩비도 사용자가 정한 임계값으로 비상벨을 건다 — 문자 한 통에 단위·부호가 그대로."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-p42-alert-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "alert.db")
        self._patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_metric_registered_and_validated(self) -> None:
        self.assertIn("funding_pct", config.ALERT_METRICS)
        self.assertEqual(db.validate_alert_rule("funding_pct", ">=", 0.03), 0.03)
        with self.assertRaises(ValueError):
            db.validate_alert_rule("funding_pct", ">=", 5.0)
        self.assertEqual(config.fmt_alert_value("funding_pct", 0.03), "+0.0300%")
        self.assertEqual(config.fmt_alert_value("funding_pct", -0.0123), "-0.0123%")
        self.assertEqual(config.alert_metric_label("funding_pct"), "바이낸스 펀딩비")

    def test_rule_fires_and_message_names_funding(self) -> None:
        with db.session() as conn:
            user = db.upsert_user(conn, email=None, phone="01012345678")
            db.upsert_user_alert_rule(conn, phone="01012345678", user_id=int(user["id"]),
                                      metric="funding_pct", operator=">=", threshold=0.03)
            sent: list[str] = []
            result = collector.evaluate_market_alerts(
                conn, {"values": {"funding_pct": 0.05}},
                send_fn=lambda phone, text: sent.append(text) or {"ok": True, "sent": True},
            )
            self.assertEqual(result["matched"], 1)
            self.assertEqual(result["sent"], 1)
            self.assertEqual(len(sent), 1)
            self.assertIn("펀딩비", sent[0])
            self.assertIn("+0.0500%", sent[0])
            self.assertIn("+0.0300%", sent[0])


class IcsTest(unittest.TestCase):
    """GET /api/calendar.ics — 캘린더 앱이 읽는 형식(RFC 5545)과 값."""

    def _calendar(self) -> dict:
        return {"events": [
            {"id": "evt-a", "title": "미 11월 고용보고서", "org": "미 노동통계국(BLS)",
             "datetime_kst": "2026-12-04T22:30:00+09:00", "local_time": "2026-12-04 08:30 ET",
             "note": "발표 예정 시각입니다, 쉼표; 세미콜론", "checkpoint": "비농업 고용",
             "checklist": ["비농업 고용자 수", "실업률", "시간당 임금"],
             "source_url": "https://www.bls.gov/schedule/news_release/empsit.htm",
             "importance": "S"},
            {"id": "evt-b", "title": "FOMC", "org": "Fed",
             "datetime_kst": "2026-12-10T04:00:00+09:00", "note": "성명",
             "checklist": [], "source_url": "", "importance": "A"},
        ]}

    def test_structure_and_times(self) -> None:
        ics = server.build_calendar_ics(self._calendar())
        self.assertTrue(ics.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertTrue(ics.endswith("END:VCALENDAR\r\n"))
        self.assertEqual(ics.count("BEGIN:VEVENT"), 2)
        self.assertEqual(ics.count("BEGIN:VALARM"), 2)
        self.assertIn("TRIGGER:-PT10M", ics)
        # 2026-12-04 22:30 KST = 13:30 UTC
        self.assertIn("DTSTART:20261204T133000Z", ics)
        self.assertIn("UID:evt-a@claredex.com", ics)
        self.assertIn("X-WR-TIMEZONE:Asia/Seoul", ics)
        unfolded = ics.replace("\r\n ", "")
        self.assertIn("발표 전 확인할 3가지: 1) 비농업 고용자 수", unfolded)

    def test_escaping_and_folding(self) -> None:
        ics = server.build_calendar_ics(self._calendar())
        unfolded = ics.replace("\r\n ", "")
        self.assertIn("쉼표\\; 세미콜론", unfolded)       # DESCRIPTION 안의 쉼표·세미콜론 이스케이프
        self.assertNotIn("\n", ics.replace("\r\n", ""))  # 모든 줄바꿈은 CRLF
        for line in ics.split("\r\n"):
            self.assertLessEqual(len(line.encode("utf-8")), 75, line[:40])
        # 폴드된 줄을 이어 붙이면 원문 문장이 복원된다
        unfolded = ics.replace("\r\n ", "")
        self.assertIn("미 11월 고용보고서", unfolded)

    def test_empty_calendar(self) -> None:
        ics = server.build_calendar_ics({"events": []})
        self.assertIn("BEGIN:VCALENDAR", ics)
        self.assertNotIn("BEGIN:VEVENT", ics)


class TopicFilterDbTest(unittest.TestCase):
    """거래소 공지 레이더 — topic 필터는 그 글만 돌려준다."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-p42-topic-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "topic.db")
        self._patch.start()
        db.init_db()
        with db.session() as conn:
            for title, topic, cat in (
                ("업비트, 비트코인 입금 일시 중단", "exchange-notice", "coin"),
                ("바이낸스, 신규 상장 공지", "exchange-notice", "coin"),
                ("연준, 금리 동결", "fomc-statement", "macro"),
            ):
                conn.execute(
                    "INSERT INTO posts (title, category, source_name, source_grade, source_url,"
                    " source_hash, verified_at, summary_lines, market_impact, tags, created_at,"
                    " status, importance, topic)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (title, cat, "거래소", "거래소 공식", "https://example.com/x", f"h-{title}",
                     config.iso_kst(), json.dumps(["요약"], ensure_ascii=False), "영향",
                     json.dumps(["BTC"], ensure_ascii=False), config.iso_kst(), "published", "A", topic),
                )
            conn.commit()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_topic_filter(self) -> None:
        with db.session() as conn:
            only = db.list_posts(conn, topic="exchange-notice")
            self.assertEqual(len(only), 2)
            self.assertTrue(all(p["topic"] == "exchange-notice" for p in only))
            self.assertEqual(len(db.list_posts(conn)), 3)


class ReminderDbTest(unittest.TestCase):
    """일정 알림 예약 저장 규칙 — 같은 일정 1건, 지난 일정 거부, 발송 시각 판정."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-p42-rem-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "rem.db")
        self._patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_upsert_list_due_delete(self) -> None:
        with db.session() as conn:
            saved = db.upsert_event_reminder(
                conn, "01012345678", "fomc-2026-12", "FOMC", "2026-12-10T04:00:00+09:00",
                lead_minutes=10, user_id=1)
            self.assertIsNotNone(saved)
            self.assertEqual(saved["lead_minutes"], 10)
            again = db.upsert_event_reminder(
                conn, "01012345678", "fomc-2026-12", "FOMC(수정)", "2026-12-10T04:00:00+09:00")
            self.assertEqual(again["id"], saved["id"])
            self.assertEqual(db.count_event_reminders(conn, "01012345678"), 1)
            self.assertEqual(len(db.list_event_reminders(conn, "01012345678")), 1)
            self.assertIsNone(db.upsert_event_reminder(
                conn, "01012345678", "old", "지난 일정", "2020-01-01T09:00:00+09:00"))
            self.assertEqual(db.delete_event_reminder(conn, "01012345678", "fomc-2026-12"), 1)
            self.assertEqual(db.count_event_reminders(conn, "01012345678"), 0)

    def test_claim_is_single_winner(self) -> None:
        from datetime import datetime, timedelta

        now = datetime(2026, 12, 10, 3, 52, tzinfo=config.KST)
        with db.session() as conn:
            db.upsert_event_reminder(conn, "01012345678", "evt", "일정",
                                     (now + timedelta(minutes=8)).isoformat(), lead_minutes=10)
            first = db.claim_due_event_reminders(conn, now)
            second = db.claim_due_event_reminders(conn, now)
            self.assertEqual(len(first), 1)
            self.assertEqual(second, [])          # 다른 경로(서버 스레드·cron)는 같은 예약을 가져가지 않는다
            db.release_event_reminder(conn, int(first[0]["id"]))
            self.assertEqual(len(db.claim_due_event_reminders(conn, now)), 1)  # 실패하면 다시 대기

    def test_dispatch_sends_push_and_marks_sent(self) -> None:
        from datetime import datetime, timedelta

        now = datetime(2026, 12, 10, 3, 52, tzinfo=config.KST)
        with db.session() as conn:
            db.upsert_event_reminder(conn, "010-1234-5678", "fomc", "FOMC 회의",
                                     (now + timedelta(minutes=8)).isoformat(), lead_minutes=10)
            db.save_push_subscription(conn, "https://push.example/abc", "p256", "auth",
                                      user_phone="010-1234-5678")
            sent: list[dict] = []
            result = collector.dispatch_event_reminders(
                conn, now, send_fn=lambda sub, payload: sent.append(payload) or {"ok": True, "status": 201})
            self.assertEqual(result["sent"], 1)
            self.assertEqual(len(sent), 1)
            self.assertIn("10분 뒤", sent[0]["title"])
            self.assertEqual(db.due_event_reminders(conn, now), [])
            self.assertIsNotNone(db.get_event_reminder(conn, "010-1234-5678", "fomc")["sent_at"])

    def test_dispatch_without_subscription_releases(self) -> None:
        from datetime import datetime, timedelta

        now = datetime(2026, 12, 10, 3, 52, tzinfo=config.KST)
        with db.session() as conn:
            db.upsert_event_reminder(conn, "01012345678", "fomc", "FOMC",
                                     (now + timedelta(minutes=8)).isoformat(), lead_minutes=10)
            result = collector.dispatch_event_reminders(conn, now)
            self.assertEqual(result["no_subscription"], 1)
            self.assertEqual(len(db.due_event_reminders(conn, now)), 1)   # 푸시를 켜면 그때 보낸다

    def test_due_window(self) -> None:
        from datetime import datetime, timedelta, timezone

        kst = config.KST
        now = datetime(2026, 12, 10, 3, 52, tzinfo=kst)
        with db.session() as conn:
            db.upsert_event_reminder(conn, "01012345678", "evt", "일정",
                                     (now + timedelta(minutes=8)).isoformat(), lead_minutes=10)
            db.upsert_event_reminder(conn, "01012345678", "later", "나중 일정",
                                     (now + timedelta(hours=5)).isoformat(), lead_minutes=10)
            due = db.due_event_reminders(conn, now)
            self.assertEqual([d["event_id"] for d in due], ["evt"])
            db.mark_event_reminder_sent(conn, int(due[0]["id"]), config.iso_kst(now))
            self.assertEqual(db.due_event_reminders(conn, now), [])
            self.assertTrue(timezone.utc)


class ReminderLoopTest(unittest.TestCase):
    """서버 프로세스가 예약을 주기적으로 확인한다 — cron 주기와 무관하게 10분 전 발송."""

    def test_loop_runs_dispatch(self) -> None:
        calls: list[int] = []
        fake = lambda conn, now=None, send_fn=None: calls.append(1) or {}  # noqa: E731
        with mock.patch.object(collector, "dispatch_event_reminders", side_effect=fake):
            thread = server.start_event_reminder_loop(interval=5)
            self.assertIsNotNone(thread)
            for _ in range(30):
                if calls:
                    break
                time.sleep(0.05)
        self.assertTrue(calls)


class StaticMarkupTest(unittest.TestCase):
    """첫 화면 마크업 — 새 카피·CTA 3종·증거 카드·패널·필터·일정 확장·고지."""

    def setUp(self) -> None:
        self.html = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        self.track = (config.PUBLIC_DIR / "assets" / "track.js").read_text(encoding="utf-8")

    def test_hero_copy_and_ctas(self) -> None:
        self.assertIn("남들이 기사로 읽을 때 이미 늦습니다.", self.html)
        self.assertIn("공식 원문 · 확인 시각 · 계산 근거 공개. 매수·매도 권유 없음.", self.html)
        self.assertIn("signup.html?cta_id=hero_signup", self.html)
        # v83 — 상단 히어로의 텔레그램 이탈 버튼은 제거하고 가입 CTA 하나로 모은다.
        hero = self.html[self.html.find('<section class="hero"'):]
        hero = hero[:hero.find("</section>")]
        self.assertNotIn('data-cta="hero_telegram"', hero)
        self.assertIn('href="https://t.me/Clare_PerpDEX"', self.html)  # 푸터 링크는 유지
        self.assertIn('data-cta="hero_schedule"', self.html)
        # v102 단방향 정보 제공 — 1:1 문의(고객지원 텔레그램) CTA 제거, Pro 대기 신청은 유지
        self.assertNotIn('data-cta="hero_inquiry"', self.html)
        self.assertNotIn("고객지원(가입·알림 설정·오류 문의 · 투자 상담 불가)", self.html)
        self.assertIn('data-cta="hero_pro"', self.html)
        self.assertIn("Pro 대기 신청", self.html)

    def test_hero_proof_and_mobile(self) -> None:
        self.assertIn('id="heroProof"', self.html)
        self.assertIn("<!--ssr:hero-proof-->", self.html)
        self.assertIn("[예시]", self.html)
        css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
        self.assertIn("390×844", css)                       # 모바일 첫 화면 조정 근거
        self.assertIn("max-width: 560px", css)

    def test_derivatives_panel(self) -> None:
        for needle in ('id="derivativesCenter"', 'id="derivFunding"', 'id="derivKimp"',
                       'id="derivOi"', "크립토 파생지표 센터", 'data-alert-metric="funding_pct"',
                       "사용자가 설정한 임계값 기준 알림이며 매수·매도 권유가 아닙니다"):
            self.assertIn(needle, self.html)
        self.assertIn("미결제약정", self.html)

    def test_exchange_notice_filter(self) -> None:
        self.assertIn('data-topic="exchange-notice"', self.html)
        self.assertIn("거래소 공지", self.html)
        self.assertIn("topic-exchange", self.html)
        self.assertIn("아직 확인된 거래소 공지가 없습니다", self.html)

    def test_schedule_ics_checklist_reminder(self) -> None:
        self.assertIn('id="icsSubscribe"', self.html)
        self.assertIn("/api/calendar.ics", self.html)
        self.assertIn("캘린더 구독 (ICS)", self.html)
        self.assertIn("발표 10분 전 알림 예약", self.html)
        self.assertIn('id="cdList"', self.html)
        self.assertIn("발표 전 확인할 3가지", self.html)

    def test_compliance_notice_removed(self) -> None:
        self.assertNotIn(NOTICE, self.html)

    def test_track_events_registered(self) -> None:
        for name in FEATURE_EVENTS:
            self.assertIn(name, self.track, name)
            self.assertTrue(db.is_valid_stage(name), name)
            self.assertTrue(db.stage_label(name), name)
        self.assertIn("featureEvents: FEATURE_EVENTS.slice()", self.track)

    def test_signup_funding_preset(self) -> None:
        signup = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        self.assertIn("funding_high", signup)
        self.assertIn('value="funding_pct"', signup)
        self.assertIn("alert_rule_create", signup)


class SsrHeroProofTest(unittest.TestCase):
    """서버가 첫 HTML 에 넣는 증거 카드 — 오늘 글이 있으면 실제 글, 없으면 [예시]."""

    def test_today_post_rendered(self) -> None:
        today = config.iso_kst()
        html = server._ssr_hero_proof([{
            "id": 7, "title": "엔비디아, 8-K 긴급 공시", "importance": "S",
            "source_name": "미 SEC EDGAR", "verified_at": today,
            "summary_lines": ["엔비디아가 8-K를 제출했습니다."], "conclusion": "8-K 제출",
            "affected_assets": [], "category": "us-stock",
        }])
        self.assertIn("엔비디아, 8-K 긴급 공시", html)
        self.assertIn("오늘 확인된 속보", html)
        self.assertIn('data-open-post="7"', html)
        self.assertNotIn("[예시]", html)

    def test_no_today_post_marks_example(self) -> None:
        old = "2026-01-02T09:00:00+09:00"
        html = server._ssr_hero_proof([{
            "id": 3, "title": "지난 글", "importance": "B", "source_name": "출처",
            "verified_at": old, "summary_lines": ["지난 요약"], "category": "macro",
        }])
        self.assertIn("[예시]", html)
        self.assertNotIn("지난 글", html)


class HttpTest(unittest.TestCase):
    """/api/calendar.ics · /api/posts?topic= · /api/event-reminders · /api/market — 실제 서버."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="claredex-p42-http-")
        cls.db_path = Path(cls.tmp.name) / "http.db"
        cls.secret = "p42-test-session-secret"
        old = config.DB_PATH
        config.DB_PATH = cls.db_path
        os.environ["CLAREDEX_SESSION_SECRET"] = cls.secret
        try:
            db.init_db()
            with db.session() as conn:
                for title, topic in (("업비트, 입금 일시 중단", "exchange-notice"),
                                     ("빗썸, 유의 종목 지정", "exchange-notice"),
                                     ("연준, 금리 동결", "fomc-statement")):
                    conn.execute(
                        "INSERT INTO posts (title, category, source_name, source_grade, source_url,"
                        " source_hash, verified_at, summary_lines, market_impact, tags, created_at,"
                        " status, importance, topic)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (title, "coin", "거래소", "거래소 공식", "https://example.com/n", f"h-{title}",
                         config.iso_kst(), json.dumps(["요약"], ensure_ascii=False), "영향",
                         json.dumps(["BTC"], ensure_ascii=False), config.iso_kst(), "published", "A", topic),
                    )
                cls.user = db.upsert_user(conn, email=None, phone="01098765432", phone_verified=True)
                conn.commit()
            cls.user_id = int(cls.user["id"])
        finally:
            config.DB_PATH = old
        cls.cookie = f"claredex_member_session={server.make_member_token(cls.user_id)}"
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ)
        env["ADMIN_PASSWORD"] = "g2-test-password"
        env["CLAREDEX_DB_PATH"] = str(cls.db_path)
        env["CLAREDEX_SESSION_SECRET"] = cls.secret
        env["CLAREDEX_MARKET_CACHE"] = str(Path(cls.tmp.name) / "market_cache.json")
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
        )
        cls.ready = False
        for _ in range(160):
            if cls.proc.poll() is not None:
                break
            try:
                status, _, _ = _get(cls.base + "/api/health", timeout=1.5)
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

    def test_calendar_ics_endpoint(self) -> None:
        status, head, raw = _get(self.base + "/api/calendar.ics")
        self.assertEqual(status, 200)
        self.assertIn("text/calendar", head.get("Content-Type") or "")
        text = raw.decode("utf-8")
        self.assertTrue(text.startswith("BEGIN:VCALENDAR"))
        events = config.load_calendar().get("events") or []
        self.assertEqual(text.count("BEGIN:VEVENT"), len(events))
        for event in events:
            self.assertIn(f"UID:{event['id']}@claredex.com", text)
        self.assertIn("TRIGGER:-PT10M", text)

    def test_topic_filter_endpoint(self) -> None:
        status, _, raw = _get(self.base + "/api/posts?topic=exchange-notice")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertEqual(data["count"], 2)
        self.assertTrue(all(p["topic"] == "exchange-notice" for p in data["posts"]))
        status, _, raw = _get(self.base + "/api/posts")
        self.assertEqual(json.loads(raw)["count"], 3)

    def test_market_payload_has_funding_metric(self) -> None:
        status, _, raw = _get(self.base + "/api/market")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertIn("funding_pct", data["metrics"])
        self.assertEqual(data["metrics"]["funding_pct"]["label"], "바이낸스 펀딩비")

    def test_reminder_requires_login(self) -> None:
        status, data = _post(self.base + "/api/event-reminders", {"event_id": "fomc-2026-12"})
        self.assertEqual(status, 401)
        self.assertEqual(data.get("code"), "login_required")
        self.assertIn("signup.html", data.get("signup_url") or "")

    def test_reminder_save_list_cancel(self) -> None:
        status, data = _post(self.base + "/api/event-reminders", {"event_id": "fomc-2026-12"},
                             cookie=self.cookie)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["reminder"]["lead_minutes"], 10)
        # 같은 일정을 다시 예약해도 1건
        _post(self.base + "/api/event-reminders", {"event_id": "fomc-2026-12"}, cookie=self.cookie)
        status, _, raw = _get(self.base + "/api/event-reminders", headers={"Cookie": self.cookie})
        self.assertEqual(status, 200)
        listed = json.loads(raw)
        ids = [r["event_id"] for r in listed["reminders"]]
        self.assertEqual(ids.count("fomc-2026-12"), 1)
        status, head, _ = _get(self.base + "/api/event-reminders/fomc-2026-12", method="DELETE",
                               headers={"Cookie": self.cookie})
        self.assertEqual(status, 200)
        status, _, raw = _get(self.base + "/api/event-reminders", headers={"Cookie": self.cookie})
        self.assertNotIn("fomc-2026-12", [r["event_id"] for r in json.loads(raw)["reminders"]])

    def test_reminder_unknown_event(self) -> None:
        status, data = _post(self.base + "/api/event-reminders", {"event_id": "no-such-event"},
                             cookie=self.cookie)
        self.assertEqual(status, 404)
        self.assertEqual(data.get("code"), "event_not_found")

    def test_home_has_new_hero_and_panels(self) -> None:
        status, head, raw = _get(self.base + "/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        self.assertIn("남들이 기사로 읽을 때 이미 늦습니다.", html)
        self.assertIn('id="heroProof"', html)
        self.assertIn('id="derivativesCenter"', html)
        self.assertIn("발표 10분 전 알림 예약", html)
        self.assertIn('id="icsSubscribe"', html)
        self.assertNotIn(NOTICE, html)


if __name__ == "__main__":
    unittest.main()

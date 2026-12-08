"""방문자 · 유입경로 · 화면 추적 테스트.

- db 계층: 봇 판별 · 레퍼러/UTM 분류 · 세션 여정 진행 · 분석 페이로드
- HTTP 계층: POST /api/track (사람/봇) · GET /api/admin/analytics (인증)
- 정적 계층: 메인·가입 화면 계측 삽입, 관리자 방문자 탭

실행:
    python3 tests/test_visitor_analytics.py
    python3 -m pytest tests/test_visitor_analytics.py -q      (레포 루트에서)
"""
from __future__ import annotations

import json
import os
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

import config  # noqa: E402
import db  # noqa: E402
import server  # noqa: E402

HUMAN_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/140.0.0.0 Mobile Safari/537.36")
DESKTOP_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
              "Version/18.0 Safari/605.1.15")
GOOGLEBOT_UA = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
CLAUDEBOT_UA = "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; ClaudeBot/1.0; +claudebot@anthropic.com)"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _request(url: str, method: str = "GET", body: dict | None = None,
             user_agent: str = HUMAN_UA, timeout: float = 10.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "*/*", "User-Agent": user_agent}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, _as_json(raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        return exc.code, _as_json(raw)


def _as_json(raw: str) -> dict:
    """JSON 이면 파싱하고, HTML 같은 다른 본문은 길이만 돌려준다."""
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {"raw": raw[:200], "length": len(raw)}


class BotFilterTest(unittest.TestCase):
    """is_bot_request — UA 가 비었거나, 봇 표식이 있거나, 자동화 브라우저면 봇."""

    def test_human_browsers_are_not_bots(self) -> None:
        self.assertFalse(db.is_bot_request(HUMAN_UA))
        self.assertFalse(db.is_bot_request(DESKTOP_UA))

    def test_empty_user_agent_is_bot(self) -> None:
        self.assertTrue(db.is_bot_request(""))
        self.assertTrue(db.is_bot_request(None))
        self.assertTrue(db.is_bot_request("   "))

    def test_known_crawlers_are_bots(self) -> None:
        for ua in (
            GOOGLEBOT_UA,
            CLAUDEBOT_UA,
            "Mozilla/5.0 (compatible; Bingbot/2.0; +http://www.bing.com/bingbot.htm)",
            "GPTBot/1.0 (+https://openai.com/gptbot)",
            "python-requests/2.31.0",
            "curl/8.4.0",
            "Wget/1.21",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 HeadlessChrome/120.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 (KHTML, like Gecko) Playwright/1.44 Safari/537.36",
            "Mozilla/5.0 (compatible; UptimeRobot/2.0)",
            "facebookexternalhit/1.1",
            "Slackbot-LinkExpanding 1.0 (+https://api.slack.com/robots)",
            "TelegramBot (like TwitterBot)",
            "WhatsApp/2.23",
            "Mozilla/5.0 (compatible; Bytespider; spider-feedback@bytedance.com)",
            "Mozilla/5.0 (compatible; YandexBot/3.0)",
            "Mozilla/5.0 (compatible; Pingdom.com_bot_version_1.4)",
            "Datadog/Synthetics",
        ):
            self.assertTrue(db.is_bot_request(ua), ua)

    def test_webdriver_flag_is_bot(self) -> None:
        self.assertTrue(db.is_bot_request(HUMAN_UA, webdriver=True))
        self.assertFalse(db.is_bot_request(HUMAN_UA, webdriver=False))

    def test_prefetch_headers_are_bots(self) -> None:
        self.assertTrue(db.is_bot_request(HUMAN_UA, {"X-Moz": "prefetch"}))
        self.assertTrue(db.is_bot_request(HUMAN_UA, {"Purpose": "prefetch"}))

    def test_bot_token_needs_word_boundary(self) -> None:
        # CUBOT 같은 기기명이 'bot' 때문에 봇으로 잡히면 사람 방문이 사라진다.
        self.assertFalse(db.is_bot_request(
            "Mozilla/5.0 (Linux; Android 9; CUBOT X19) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"))


class SourceClassificationTest(unittest.TestCase):
    """레퍼러·UTM → 유입 채널."""

    def test_referrer_hosts(self) -> None:
        cases = {
            "https://l.instagram.com/?u=https%3A%2F%2Fclaredex.com": "인스타그램",
            "https://www.instagram.com/p/abc": "인스타그램",
            "https://www.threads.net/@claredex/post/1": "쓰레드",
            "https://threads.com/@claredex": "쓰레드",
            "https://t.me/Clare_PerpDEX": "텔레그램",
            "https://telegram.me/clare": "텔레그램",
            "https://m.search.naver.com/search.naver?query=김프": "네이버",
            "https://blog.naver.com/cryptobrothers": "네이버",
            "https://www.google.com/": "구글",
            "https://www.google.co.kr/search?q=클레어덱스": "구글",
        }
        for referrer, expected in cases.items():
            self.assertEqual(db.classify_source(referrer), expected, referrer)

    def test_direct_and_unknown(self) -> None:
        self.assertEqual(db.classify_source(""), "직접 접속")
        self.assertEqual(db.classify_source(None, ""), "직접 접속")
        self.assertEqual(db.classify_source("https://www.dcinside.com/"), "기타")

    def test_internal_navigation_keeps_first_touch(self) -> None:
        # 같은 사이트 안에서 넘어온 것은 새 유입이 아니다 → 직접 접속(레퍼러 없음과 같게)
        self.assertEqual(db.classify_source("https://www.claredex.com/signup.html"), "직접 접속")
        self.assertEqual(db.classify_source("https://claredex.com/"), "직접 접속")

    def test_utm_source_when_referrer_missing(self) -> None:
        self.assertEqual(db.classify_source("", "instagram"), "인스타그램")
        self.assertEqual(db.classify_source("", "threads"), "쓰레드")
        self.assertEqual(db.classify_source("", "telegram"), "텔레그램")
        self.assertEqual(db.classify_source("", "naver"), "네이버")
        self.assertEqual(db.classify_source("", "google"), "구글")
        self.assertEqual(db.classify_source("", "newsletter"), "기타")

    def test_referrer_wins_over_utm(self) -> None:
        self.assertEqual(db.classify_source("https://t.me/x", "instagram"), "텔레그램")


class SessionJourneyTest(unittest.TestCase):
    """세션 생성 · 최고 단계 · 여정 breadcrumb."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-visitors-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def _session(self, conn, session_id="sess0001", visitor_id="visitor0001"):
        return conn.execute("SELECT * FROM visitor_sessions WHERE session_id = ?", (session_id,)).fetchone()

    def test_first_event_creates_session_with_attribution(self) -> None:
        with db.session() as conn:
            db.record_visitor_event(conn, visitor_id="visitor0001", session_id="sess0001", stage="landing",
                                    path="/?utm_source=instagram", referrer="https://l.instagram.com/",
                                    utm_source="instagram", utm_campaign="reels_nov", screen_w=390)
            row = self._session(conn)
        self.assertIsNotNone(row)
        self.assertEqual(row["source_channel"], "인스타그램")
        self.assertEqual(row["referrer_host"], "l.instagram.com")
        self.assertEqual(row["utm_campaign"], "reels_nov")
        self.assertEqual(row["landing_path"], "/?utm_source=instagram")
        self.assertEqual(row["device_type"], "모바일")
        self.assertEqual(row["max_stage"], 1)
        self.assertEqual(row["max_stage_label"], "메인 도착")
        self.assertEqual(row["pageviews"], 1)
        self.assertEqual(json.loads(row["journey_json"])[0]["stage"], "landing")

    def test_stage_progression_and_no_regression(self) -> None:
        with db.session() as conn:
            for stage, title in (("landing", ""), ("feed_explore", ""), ("detail_modal", "연준 FOMC 성명"),
                                 ("signup_view", ""), ("landing", "")):
                db.record_visitor_event(conn, visitor_id="visitor0001", session_id="sess0001", stage=stage,
                                        path="/", detail_title=title, screen_w=1440)
            row = self._session(conn)
        self.assertEqual(row["max_stage"], 5)
        self.assertEqual(row["max_stage_label"], "가입 화면")
        self.assertEqual(row["device_type"], "데스크톱")
        self.assertEqual(row["last_detail_title"], "연준 FOMC 성명")
        self.assertEqual(row["pageviews"], 3)  # landing 2회 + signup_view 1회
        journey = json.loads(row["journey_json"])
        self.assertEqual([j["stage"] for j in journey],
                         ["landing", "feed_explore", "detail_modal", "signup_view", "landing"])

    def test_signup_complete_marks_member(self) -> None:
        with db.session() as conn:
            db.record_visitor_event(conn, visitor_id="visitor0001", session_id="sess0001", stage="landing")
            db.record_visitor_event(conn, visitor_id="visitor0001", session_id="sess0001", stage="signup_view")
            db.record_visitor_event(conn, visitor_id="visitor0001", session_id="sess0001", stage="signup_complete")
            row = self._session(conn)
        self.assertEqual(row["max_stage"], 6)
        self.assertEqual(row["is_member"], 1)

    def test_repeated_identical_event_is_not_duplicated_in_journey(self) -> None:
        with db.session() as conn:
            db.record_visitor_event(conn, visitor_id="visitor0001", session_id="sess0001", stage="feed_explore",
                                    path="/", when="2026-12-01T10:00:00+09:00")
            db.record_visitor_event(conn, visitor_id="visitor0001", session_id="sess0001", stage="feed_explore",
                                    path="/", when="2026-12-01T10:00:05+09:00")
            row = self._session(conn)
            events = conn.execute("SELECT COUNT(*) FROM visitor_events WHERE session_id = 'sess0001'").fetchone()[0]
        self.assertEqual(len(json.loads(row["journey_json"])), 1)
        self.assertEqual(events, 2)  # 원장에는 두 번 다 남는다(현장 기록)

    def test_invalid_input_is_rejected(self) -> None:
        with db.session() as conn:
            with self.assertRaises(ValueError):
                db.record_visitor_event(conn, visitor_id="visitor0001", session_id="sess0001", stage="checkout")
            with self.assertRaises(ValueError):
                db.record_visitor_event(conn, visitor_id="x", session_id="sess0001", stage="landing")

    def test_detail_title_is_trimmed_and_cleaned(self) -> None:
        with db.session() as conn:
            db.record_visitor_event(conn, visitor_id="visitor0001", session_id="sess0001", stage="detail_modal",
                                    detail_title="줄바꿈\n들어간\t제목" + "가" * 400)
            row = self._session(conn)
        self.assertNotIn("\n", row["last_detail_title"])
        self.assertLessEqual(len(row["last_detail_title"]), 200)


class AnalyticsPayloadTest(unittest.TestCase):
    """visitor_analytics — 요약 · 일별 · 유입 · 퍼널 · 여정."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-analytics-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()
        self.today = config.now_kst().date().isoformat()
        with db.session() as conn:
            # 인스타에서 온 사람 2명: 한 명은 상세까지, 한 명은 가입 완료
            db.record_visitor_event(conn, visitor_id="v_insta01", session_id="s_insta01", stage="landing",
                                    path="/", referrer="https://l.instagram.com/", screen_w=390,
                                    when=f"{self.today}T09:10:00+09:00")
            db.record_visitor_event(conn, visitor_id="v_insta01", session_id="s_insta01", stage="detail_modal",
                                    detail_title="FOMC 성명", when=f"{self.today}T09:12:00+09:00")
            db.record_visitor_event(conn, visitor_id="v_insta02", session_id="s_insta02", stage="landing",
                                    path="/", referrer="https://l.instagram.com/", screen_w=390,
                                    when=f"{self.today}T10:10:00+09:00")
            db.record_visitor_event(conn, visitor_id="v_insta02", session_id="s_insta02", stage="signup_view",
                                    path="/signup.html", when=f"{self.today}T10:14:00+09:00")
            db.record_visitor_event(conn, visitor_id="v_insta02", session_id="s_insta02", stage="signup_complete",
                                    when=f"{self.today}T10:15:00+09:00")
            # 구글에서 온 사람 1명: 메인만
            db.record_visitor_event(conn, visitor_id="v_google1", session_id="s_google1", stage="landing",
                                    path="/?utm_source=google&utm_campaign=brand", referrer="https://www.google.com/",
                                    utm_source="google", utm_campaign="brand", screen_w=1440,
                                    when=f"{self.today}T11:00:00+09:00")
            # 봇 차단 카운터
            db.record_bot_hit(conn, GOOGLEBOT_UA, "/", when=f"{self.today}T11:30:00+09:00")
            db.record_bot_hit(conn, GOOGLEBOT_UA, "/", when=f"{self.today}T11:31:00+09:00")

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_summary_counts_people_not_bots(self) -> None:
        with db.session() as conn:
            payload = db.visitor_analytics(conn, days=14)
        summary = payload["summary"]
        self.assertEqual(summary["visitors_today"], 3)
        self.assertEqual(summary["pageviews_today"], 4)  # landing 3 + signup_view 1
        self.assertEqual(summary["signups_today"], 1)
        self.assertEqual(summary["bots_blocked_today"], 2)
        self.assertEqual(summary["sessions_today"], 3)
        self.assertAlmostEqual(summary["signup_rate_today"], 33.3, places=1)
        self.assertEqual(summary["visitors_window"], 3)

    def test_daily_series_is_continuous_and_bots_separate(self) -> None:
        with db.session() as conn:
            payload = db.visitor_analytics(conn, days=14)
        daily = payload["daily"]
        self.assertEqual(len(daily), 14)
        self.assertEqual(daily[-1]["date"], self.today)
        self.assertEqual([d["date"] for d in daily], sorted(d["date"] for d in daily))
        today = daily[-1]
        self.assertEqual(today["visitors"], 3)
        self.assertEqual(today["pageviews"], 4)
        self.assertEqual(today["signups"], 1)
        self.assertEqual(today["bots_blocked"], 2)

    def test_sources_and_campaigns(self) -> None:
        with db.session() as conn:
            payload = db.visitor_analytics(conn, days=14)
        by_channel = {s["channel"]: s for s in payload["sources"]}
        self.assertEqual(by_channel["인스타그램"]["visitors"], 2)
        self.assertEqual(by_channel["인스타그램"]["signups"], 1)
        self.assertEqual(by_channel["구글"]["visitors"], 1)
        self.assertAlmostEqual(by_channel["인스타그램"]["conversion"], 50.0, places=1)
        self.assertEqual(payload["campaigns"][0]["name"], "brand")
        self.assertIn("l.instagram.com", [r["name"] for r in payload["referrers"]])

    def test_funnel_is_cumulative_and_never_inverts(self) -> None:
        """스크롤 없이 상세로 바로 가도 앞 단계가 0으로 찍혀 이탈률이 -100%로 뒤집히지 않는다."""
        with db.session() as conn:
            payload = db.visitor_analytics(conn, days=14)
        reached = {step["stage"]: step["reached"] for step in payload["funnel"]}
        exact = {step["stage"]: step["exact"] for step in payload["funnel"]}
        self.assertEqual([s["stage"] for s in payload["funnel"]], list(db.STAGE_ORDER))
        self.assertEqual(reached["landing"], 3)
        # 인스타 세션 2개가 상세·가입으로 바로 가서 피드를 스크롤하지 않았지만 누적 도달은 2.
        self.assertEqual(reached["feed_explore"], 2)
        self.assertEqual(exact["feed_explore"], 0)
        self.assertEqual(reached["detail_modal"], 2)
        self.assertEqual(exact["detail_modal"], 1)
        self.assertEqual(reached["signup_view"], 1)
        self.assertEqual(reached["signup_complete"], 1)
        counts = [step["reached"] for step in payload["funnel"]]
        self.assertEqual(counts, sorted(counts, reverse=True), f"퍼널이 역전되었습니다: {counts}")
        for step in payload["funnel"]:
            self.assertGreaterEqual(step["drop"], 0)
            self.assertGreaterEqual(step["drop_pct"], 0.0)
        landing = payload["funnel"][0]
        self.assertAlmostEqual(landing["of_landing_pct"], 100.0, places=1)

    def test_journeys_carry_who_where_and_how_far(self) -> None:
        with db.session() as conn:
            payload = db.visitor_analytics(conn, days=14)
        journeys = payload["journeys"]
        self.assertEqual(len(journeys), 3)
        latest = journeys[0]  # 최근 활동 순
        self.assertTrue(latest["visitor_tag"].startswith("익명"))
        self.assertEqual(latest["source_channel"], "구글")
        self.assertEqual(latest["device_type"], "데스크톱")
        self.assertEqual(latest["landing_path"], "/?utm_source=google&utm_campaign=brand")
        signup = next(j for j in journeys if j["session_id"] == "s_insta02")
        self.assertEqual(signup["max_stage_label"], "가입 완료")
        self.assertTrue(signup["is_member"])
        self.assertEqual([s["stage"] for s in signup["journey"]],
                         ["landing", "signup_view", "signup_complete"])

    def test_days_argument_is_clamped(self) -> None:
        with db.session() as conn:
            payload = db.visitor_analytics(conn, days=1000)
        self.assertEqual(payload["days"], 90)
        self.assertEqual(len(payload["daily"]), 90)

    def test_empty_database_returns_zeroes_not_errors(self) -> None:
        with tempfile.TemporaryDirectory(prefix="claredex-empty-") as tmp:
            with mock.patch.object(config, "DB_PATH", Path(tmp) / "empty.db"):
                db.init_db()
                with db.session() as conn:
                    payload = db.visitor_analytics(conn, days=7)
        self.assertEqual(payload["summary"]["visitors_today"], 0)
        self.assertEqual(payload["summary"]["signup_rate_today"], 0.0)
        self.assertEqual(len(payload["daily"]), 7)
        self.assertEqual(payload["journeys"], [])
        self.assertEqual(payload["funnel"][0]["reached"], 0)


class FunnelDiagnosticsTest(unittest.TestCase):
    """누적 퍼널 · 가입 세부 단계 · HTML 엔티티 · 자동 진단 카드(PR #34)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-diag-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "diag.db")
        self._patch.start()
        db.init_db()
        self.today = config.now_kst().date().isoformat()
        with db.session() as conn:
            # 정상 가입 4명: 메인 → 게이트/상세 → 가입 화면 → 번호 → 발송 → 완료 (인스타·텔레그램 유입)
            for i in range(4):
                sid = f"s_ok{i}"
                vid = f"v_ok{i}"
                db.record_visitor_event(conn, visitor_id=vid, session_id=sid, stage="landing",
                                        path="/?utm_source=telegram", utm_source="telegram",
                                        referrer="https://t.me/Clare_PerpDEX", screen_w=390,
                                        when=f"{self.today}T09:0{i}:00+09:00")
                if i < 2:
                    db.record_visitor_event(conn, visitor_id=vid, session_id=sid, stage="s_gate_hit",
                                            detail_title="상단 내 폰으로 받기",
                                            when=f"{self.today}T09:0{i}:05+09:00")
                db.record_visitor_event(
                    conn, visitor_id=vid, session_id=sid, stage="detail_modal",
                    detail_title="한국&middot;일본 반도체 수출 규제 완화",
                    when=f"{self.today}T09:0{i}:20+09:00")
                db.record_visitor_event(conn, visitor_id=vid, session_id=sid, stage="signup_view",
                                        path="/signup.html", when=f"{self.today}T09:0{i}:30+09:00")
                db.record_visitor_event(conn, visitor_id=vid, session_id=sid, stage="signup_phone_start",
                                        path="/signup.html", when=f"{self.today}T09:0{i}:40+09:00")
                db.record_visitor_event(conn, visitor_id=vid, session_id=sid, stage="signup_otp_sent",
                                        path="/signup.html", when=f"{self.today}T09:0{i}:45+09:00")
                db.record_visitor_event(conn, visitor_id=vid, session_id=sid, stage="signup_complete",
                                        path="/signup.html", when=f"{self.today}T09:0{i}:55+09:00")
            # 스크롤도 클릭도 없이 바로 나간 6명 (텔레그램 유입 4명 · 레퍼러 없음 2명)
            for i in range(6):
                utm_src = "telegram" if i < 4 else ""
                db.record_visitor_event(
                    conn, visitor_id=f"v_drop{i}", session_id=f"s_drop{i}", stage="landing",
                    path="/?utm_source=telegram" if utm_src else "/", utm_source=utm_src,
                    when=f"{self.today}T10:0{i}:00+09:00")
            # 체류 시간(개인정보 없음) — 한 세션에서 두 번 나뉘어 오면 합산한다
            db.record_visitor_event(conn, visitor_id="v_ok0", session_id="s_ok0", stage="dwell",
                                    dwell_ms=4200, when=f"{self.today}T09:06:00+09:00")
            db.record_visitor_event(conn, visitor_id="v_ok0", session_id="s_ok0", stage="dwell",
                                    dwell_ms=1800, when=f"{self.today}T09:07:00+09:00")
            db.record_visitor_event(conn, visitor_id="v_drop0", session_id="s_drop0", stage="dwell",
                                    dwell_ms=3000, when=f"{self.today}T10:01:00+09:00")

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def _payload(self) -> dict:
        with db.session() as conn:
            return db.visitor_analytics(conn, days=14)

    def test_funnel_is_monotonic_and_has_exact_counts(self) -> None:
        payload = self._payload()
        steps = {s["stage"]: s for s in payload["funnel"]}
        self.assertEqual(steps["landing"]["reached"], 10)
        self.assertEqual(steps["feed_explore"]["reached"], 4)
        self.assertEqual(steps["feed_explore"]["exact"], 0)  # 아무도 40% 스크롤하지 않았다
        self.assertEqual(steps["feed_explore"]["drop"], 6)
        self.assertGreater(steps["feed_explore"]["drop_pct"], 0)
        self.assertEqual(steps["signup_complete"]["reached"], 4)
        counts = [s["reached"] for s in payload["funnel"]]
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_html_entities_in_detail_title_are_decoded(self) -> None:
        payload = self._payload()
        titles = {j["last_detail_title"] for j in payload["journeys"]}
        self.assertIn("한국·일본 반도체 수출 규제 완화", titles)
        self.assertFalse(any("&middot;" in (t or "") for t in titles))
        journey_titles = [step.get("title") for j in payload["journeys"] for step in j["journey"]]
        self.assertIn("한국·일본 반도체 수출 규제 완화", journey_titles)

    def test_signup_steps_and_gate_conversion(self) -> None:
        payload = self._payload()
        steps = {s["stage"]: s for s in payload["signup_steps"]}
        self.assertEqual([s["stage"] for s in payload["signup_steps"]], list(db.SIGNUP_MICRO_ORDER))
        self.assertEqual(steps["signup_view"]["reached"], 4)
        self.assertEqual(steps["signup_phone_start"]["reached"], 4)
        self.assertEqual(steps["signup_otp_sent"]["reached"], 4)
        self.assertEqual(steps["signup_complete"]["reached"], 4)
        counts = [s["reached"] for s in payload["signup_steps"]]
        self.assertEqual(counts, sorted(counts, reverse=True))
        self.assertEqual(payload["gate"]["hits"], 2)
        self.assertEqual(payload["gate"]["to_signup"], 2)
        self.assertAlmostEqual(payload["gate"]["to_signup_pct"], 100.0, places=1)

    def test_utm_and_dwell_totals(self) -> None:
        payload = self._payload()
        self.assertEqual(payload["utm"]["tagged_sessions"], 8)
        self.assertEqual(payload["utm"]["direct_sessions"], 2)
        self.assertAlmostEqual(payload["utm"]["tagged_pct"], 80.0, places=1)
        self.assertEqual(payload["dwell"]["sessions"], 2)
        self.assertAlmostEqual(payload["dwell"]["avg_sec"], 4.5, places=1)  # (6.0 + 3.0) / 2
        ok0 = next(j for j in payload["journeys"] if j["session_id"] == "s_ok0")
        self.assertEqual(ok0["dwell_ms"], 6000)
        self.assertAlmostEqual(ok0["dwell_sec"], 6.0, places=1)

    def test_diagnostics_put_first_screen_drop_on_top(self) -> None:
        payload = self._payload()
        diags = payload["diagnostics"]
        self.assertTrue(diags)
        top = diags[0]
        self.assertEqual(top["severity"], "주의")
        self.assertIn("첫 화면", top["area"])
        self.assertIn("10세션", top["finding"] + top["metric"])
        self.assertTrue(top["action"], "보완 처방이 있어야 한다")
        for item in diags:
            self.assertEqual(set(item) >= {"severity", "area", "metric", "finding", "action"}, True)
            self.assertIn(item["severity"], ("주의", "보통", "양호"))
        self.assertEqual([d["severity"] for d in diags], sorted(
            [d["severity"] for d in diags], key=lambda s: db.DIAG_SEVERITY_ORDER[s]))

    def test_small_sample_is_reported_honestly(self) -> None:
        with tempfile.TemporaryDirectory(prefix="claredex-small-") as tmp:
            with mock.patch.object(config, "DB_PATH", Path(tmp) / "small.db"):
                db.init_db()
                with db.session() as conn:
                    db.record_visitor_event(conn, visitor_id="v_only1", session_id="s_only1",
                                            stage="landing", path="/")
                    payload = db.visitor_analytics(conn, days=7)
        self.assertEqual(len(payload["diagnostics"]), 1)
        self.assertEqual(payload["diagnostics"][0]["area"], "표본")
        self.assertEqual(payload["diagnostics"][0]["severity"], "양호")

    def test_gate_hit_does_not_advance_funnel_stage(self) -> None:
        with tempfile.TemporaryDirectory(prefix="claredex-gate-") as tmp:
            with mock.patch.object(config, "DB_PATH", Path(tmp) / "gate.db"):
                db.init_db()
                with db.session() as conn:
                    db.record_visitor_event(conn, visitor_id="v_gate1", session_id="s_gate1",
                                            stage="landing", path="/")
                    result = db.record_visitor_event(conn, visitor_id="v_gate1", session_id="s_gate1",
                                                     stage="s_gate_hit", detail_title="S등급 잠금 카드")
                    self.assertEqual(result["max_stage"], 1)
                    self.assertEqual(result["max_stage_label"], "메인 도착")
                    row = conn.execute("SELECT * FROM visitor_sessions WHERE session_id = 's_gate1'").fetchone()
                    trail = json.loads(row["journey_json"])
        self.assertEqual([s["stage"] for s in trail], ["landing", "s_gate_hit"])
        self.assertEqual(trail[-1]["short"], "게이트")


class VisitorHttpTest(unittest.TestCase):
    """임시 포트 서버에서 /api/track · /api/admin/analytics 를 확인한다."""

    @classmethod
    def setUpClass(cls) -> None:
        db.init_db()
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(os.environ, ADMIN_PASSWORD='analytics-test-password'), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(120):
            if cls.proc.poll() is not None:
                break
            try:
                status, _ = _request(cls.base + "/api/health", timeout=1.5)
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
        # 테스트가 남긴 세션은 지운다 (개발 DB 를 방문자 기록으로 오염시키지 않는다)
        try:
            with db.session() as conn:
                conn.execute("DELETE FROM visitor_events WHERE session_id LIKE 'testsess%'")
                conn.execute("DELETE FROM visitor_sessions WHERE session_id LIKE 'testsess%'")
                conn.commit()
        except Exception:  # noqa: BLE001
            pass

    def setUp(self) -> None:
        if not self.ready:
            self.skipTest("테스트 서버가 뜨지 않았습니다")
        self.today = config.now_kst().date().isoformat()

    def _bot_hits(self) -> int:
        with db.session() as conn:
            row = conn.execute("SELECT hits FROM bot_hits_daily WHERE date_kst = ?", (self.today,)).fetchone()
        return int(row[0]) if row else 0

    def test_track_records_human_event(self) -> None:
        status, data = _request(self.base + "/api/track", "POST", {
            "visitor_id": "testvisitor01", "session_id": "testsess01", "stage": "landing",
            "path": "/?utm_source=instagram", "referrer": "https://l.instagram.com/",
            "utm_source": "instagram", "utm_campaign": "reels_nov", "screen_w": 390, "webdriver": False,
        })
        self.assertEqual(status, 200)
        self.assertTrue(data.get("recorded"))
        self.assertEqual(data.get("max_stage"), 1)
        with db.session() as conn:
            row = conn.execute("SELECT * FROM visitor_sessions WHERE session_id = 'testsess01'").fetchone()
        self.assertEqual(row["source_channel"], "인스타그램")
        self.assertEqual(row["device_type"], "모바일")

    def test_track_ignores_bot_and_counts_it(self) -> None:
        before = self._bot_hits()
        status, data = _request(self.base + "/api/track", "POST", {
            "visitor_id": "testvisitor02", "session_id": "testsess02", "stage": "landing", "path": "/",
        }, user_agent=GOOGLEBOT_UA)
        self.assertEqual(status, 200)
        self.assertFalse(data.get("recorded"))
        self.assertEqual(data.get("reason"), "bot")
        self.assertEqual(self._bot_hits(), before + 1)
        with db.session() as conn:
            row = conn.execute("SELECT * FROM visitor_sessions WHERE session_id = 'testsess02'").fetchone()
        self.assertIsNone(row)

    def test_track_ignores_webdriver_flag(self) -> None:
        status, data = _request(self.base + "/api/track", "POST", {
            "visitor_id": "testvisitor03", "session_id": "testsess03", "stage": "landing", "webdriver": True,
        })
        self.assertEqual(status, 200)
        self.assertFalse(data.get("recorded"))

    def test_track_rejects_unknown_stage(self) -> None:
        status, data = _request(self.base + "/api/track", "POST", {
            "visitor_id": "testvisitor04", "session_id": "testsess04", "stage": "checkout",
        })
        self.assertEqual(status, 400)
        self.assertEqual(data.get("code"), "invalid_stage")
        self.assertIn("landing", data.get("allowed") or [])

    def test_track_rejects_broken_ids(self) -> None:
        status, data = _request(self.base + "/api/track", "POST", {
            "visitor_id": "x", "session_id": "testsess05", "stage": "landing",
        })
        self.assertEqual(status, 400)
        self.assertEqual(data.get("code"), "invalid_track")

    def test_track_accepts_gate_and_signup_detail_stages(self) -> None:
        """S등급 게이트 · 전화번호 입력 시작 · 인증번호 발송은 200 으로 받아 준다(가입 세부 이탈 측정)."""
        status, data = _request(self.base + "/api/track", "POST", {
            "visitor_id": "testvisitor05", "session_id": "testsess06", "stage": "landing", "path": "/",
        })
        self.assertEqual(status, 200)
        status, data = _request(self.base + "/api/track", "POST", {
            "visitor_id": "testvisitor05", "session_id": "testsess06", "stage": "s_gate_hit",
            "detail_title": "상단 내 폰으로 받기",
        })
        self.assertEqual(status, 200)
        self.assertTrue(data.get("recorded"))
        self.assertEqual(data.get("max_stage"), 1)  # 게이트 클릭은 퍼널 계단을 올리지 않는다
        for stage in ("signup_view", "signup_phone_start", "signup_otp_sent"):
            status, data = _request(self.base + "/api/track", "POST", {
                "visitor_id": "testvisitor05", "session_id": "testsess06", "stage": stage,
                "path": "/signup.html",
            })
            self.assertEqual(status, 200, stage)
            self.assertTrue(data.get("recorded"), stage)

    def test_track_records_dwell_ms(self) -> None:
        _request(self.base + "/api/track", "POST", {
            "visitor_id": "testvisitor06", "session_id": "testsess07", "stage": "landing", "path": "/",
        })
        status, data = _request(self.base + "/api/track", "POST", {
            "visitor_id": "testvisitor06", "session_id": "testsess07", "stage": "dwell", "dwell_ms": 7400,
            "path": "/",
        })
        self.assertEqual(status, 200)
        self.assertEqual(data.get("dwell_ms"), 7400)
        with db.session() as conn:
            row = conn.execute("SELECT dwell_ms FROM visitor_sessions WHERE session_id = 'testsess07'").fetchone()
        self.assertEqual(int(row["dwell_ms"]), 7400)

    def test_bot_page_view_increments_blocked_counter(self) -> None:
        before = self._bot_hits()
        status, _ = _request(self.base + "/", user_agent=GOOGLEBOT_UA)
        self.assertEqual(status, 200)
        self.assertGreaterEqual(self._bot_hits(), before + 1)

    def test_human_page_view_does_not_increment_blocked_counter(self) -> None:
        before = self._bot_hits()
        status, _ = _request(self.base + "/signup.html", user_agent=DESKTOP_UA)
        self.assertEqual(status, 200)
        self.assertEqual(self._bot_hits(), before)

    def test_analytics_requires_admin(self) -> None:
        status, data = _request(self.base + "/api/admin/analytics?days=14")
        self.assertEqual(status, 401)
        self.assertFalse(data.get("ok"))

    def test_health_is_never_counted_as_visitor(self) -> None:
        before = self._bot_hits()
        for _ in range(3):
            _request(self.base + "/api/health", user_agent=GOOGLEBOT_UA)
        self.assertEqual(self._bot_hits(), before)


class StaticInstrumentationTest(unittest.TestCase):
    """메인·가입·관리자 화면에 계측·표시가 실제로 들어갔는지."""

    def setUp(self) -> None:
        self.index_html = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        self.signup_html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        self.track_js = (config.PUBLIC_DIR / "assets" / "track.js").read_text(encoding="utf-8")
        self.admin_html = (config.PUBLIC_DIR / "admin" / "index.html").read_text(encoding="utf-8")
        # PR #36: 콘솔 본문은 로그인 후에만 내려가는 console.html 로 분리됐다.
        self.admin_console_html = (config.PUBLIC_DIR / "admin" / "console.html").read_text(encoding="utf-8")
        self.admin_js = (config.PUBLIC_DIR / "admin" / "app.js").read_text(encoding="utf-8")

    def test_track_script_is_loaded_on_public_pages(self) -> None:
        self.assertIn('src="assets/track.js', self.index_html)
        self.assertIn('src="assets/track.js', self.signup_html)
        self.assertIn("/api/track", self.track_js)
        self.assertIn("navigator.webdriver", self.track_js)
        self.assertIn("sendBeacon", self.track_js)

    def test_track_script_sends_every_stage(self) -> None:
        # 단계 이름은 각 화면이 보낸다 — 공개 화면과 추적기 전체에서 모두 나와야 한다.
        sent = self.track_js + self.index_html + self.signup_html
        for stage in db.STAGE_ORDER:
            self.assertIn(f'"{stage}"', sent, stage)
        # 스크롤·뷰 단계는 추적기가 직접 보낸다
        for stage in ("landing", "feed_explore", "signup_view"):
            self.assertIn(f'"{stage}"', self.track_js, stage)

    def test_index_reports_detail_and_alert_stages(self) -> None:
        self.assertIn('track("detail_modal", { title: post.title })', self.index_html)
        self.assertIn('track("alert_or_schedule"', self.index_html)
        self.assertIn("trackExplore", self.index_html)

    def test_signup_reports_view_and_complete(self) -> None:
        self.assertIn('stage("signup_complete"', self.signup_html)
        self.assertIn('stage("signup_view"', self.track_js)

    def test_admin_has_visitors_tab(self) -> None:
        self.assertIn('data-nav="visitors"', self.admin_console_html)
        self.assertIn("방문자 · 유입경로", self.admin_console_html)
        self.assertIn('id="visitorFunnel"', self.admin_console_html)
        self.assertIn('id="visitorJourneyRows"', self.admin_console_html)
        self.assertIn("admin/analytics", self.admin_js)
        self.assertIn("renderFunnel", self.admin_js)
        self.assertIn("renderJourneys", self.admin_js)

    def test_admin_gate_does_not_ship_console_markup(self) -> None:
        """로그인 전 문서에는 콘솔 본문 마크업이 없어야 한다(PR #36)."""
        self.assertIn("운영자 로그인", self.admin_html)
        for console_only in ('data-nav="visitors"', "방문자 · 유입경로", "회원 관리", "수집기 · 시스템"):
            self.assertNotIn(console_only, self.admin_html, console_only)


if __name__ == "__main__":
    unittest.main(verbosity=2)

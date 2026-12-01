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

    def test_funnel_counts_sessions_per_stage(self) -> None:
        with db.session() as conn:
            payload = db.visitor_analytics(conn, days=14)
        reached = {step["stage"]: step["reached"] for step in payload["funnel"]}
        self.assertEqual([s["stage"] for s in payload["funnel"]], list(db.STAGE_ORDER))
        self.assertEqual(reached["landing"], 3)
        self.assertEqual(reached["feed_explore"], 0)
        self.assertEqual(reached["detail_modal"], 1)
        self.assertEqual(reached["signup_view"], 1)
        self.assertEqual(reached["signup_complete"], 1)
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


class VisitorHttpTest(unittest.TestCase):
    """임시 포트 서버에서 /api/track · /api/admin/analytics 를 확인한다."""

    @classmethod
    def setUpClass(cls) -> None:
        db.init_db()
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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
        self.assertIn('data-nav="visitors"', self.admin_html)
        self.assertIn("방문자 · 유입경로", self.admin_html)
        self.assertIn('id="visitorFunnel"', self.admin_html)
        self.assertIn('id="visitorJourneyRows"', self.admin_html)
        self.assertIn("admin/analytics", self.admin_js)
        self.assertIn("renderFunnel", self.admin_js)
        self.assertIn("renderJourneys", self.admin_js)


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""P0(2026-12-05) — 가입 보안·추적·알림 API 보안·마스킹·세션 취소 회귀 테스트.

- POST /api/signup: 휴대폰 번호 + 솔라피 SMS 인증번호 확인이 **필수** (2026-12-06 복구)
  · 번호 없음 → 400 phone_required · 번호만 있고 인증 전 → 403 verification_required
  · 인증을 마친 번호 + 관심종목 → 201 · 세션 쿠키
- signup.html: 번호 입력·[번호 확인]·인증번호 6자리가 접힘 없이 펼쳐진 필수 입력,
  '번호 없이 시작'·'건너뛰어도 가입' 우회 문구·동작 없음
- GET/POST /api/alerts: 세션 전용(비로그인 401 · not_member 미노출 · phone 쿼리 무시)
- /api/admin/users·CSV: 운영자 세션에는 전화번호 전체 · 마케팅 동의/일시 · 세션 토큰 미포함
  (PR #70 — 동의받은 연락처를 어드민이 바로 보고 CSV 로 내려받아 쓴다. 비로그인은 401 그대로.)
- /api/admin/security: 활성 세션 목록 + 즉시 취소
- /api/track: P0 이벤트 이름(signup_page_view · click_cta 등) 수집 · CTA 보드 집계
- 3종 고지 · CTA n-gram 유사도(≥0.6 재생성) 단위 검사

실행:
    python3 -m pytest tests/test_p0_signup_security.py -q      (레포 루트에서)
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
os.environ.setdefault("CLAREDEX_ALLOW_PREVIEW_CODE", "1")  # 테스트: 발송 채널 미설정 시에만
import db  # noqa: E402
import naver_drafts  # noqa: E402

HUMAN_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/140.0.0.0 Mobile Safari/537.36")
ADMIN_PASSWORD = "claredex-admin-2026"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _request(url: str, method: str = "GET", body: dict | None = None, *,
             cookie: str = "", xff: str = "198.51.100.77", timeout: float = 15.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "*/*", "User-Agent": HUMAN_UA}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    if xff:
        headers["X-Forwarded-For"] = xff
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, dict(resp.headers), raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        return exc.code, dict(exc.headers), raw


def _json(raw: str) -> dict:
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {"raw": raw[:200]}


class SignupWithoutPhoneHttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        db.init_db()
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(os.environ, ADMIN_PASSWORD='claredex-admin-2026'), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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
        cls.admin_cookie = ""
        if cls.ready:
            status, headers, _ = _request(cls.base + "/api/admin/login", "POST",
                                          {"password": ADMIN_PASSWORD})
            if status == 200:
                cls.admin_cookie = (headers.get("Set-Cookie") or "").split(";")[0]

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            cls.proc.kill()
        try:
            with db.session() as conn:
                conn.execute("DELETE FROM alert_rules WHERE phone LIKE '010-7777-%'")  # 전역 규칙이 남으면 다른 검사가 흔들린다
                conn.execute("DELETE FROM users WHERE email LIKE 'p0-%@claredex.test'")
                conn.execute("DELETE FROM users WHERE phone LIKE '010-7777-%'")
                conn.execute("DELETE FROM auth_otp WHERE target LIKE 'p0-%@claredex.test'")
                conn.execute("DELETE FROM auth_otp WHERE target LIKE '010-7777-%'")
                conn.execute("DELETE FROM phone_auth_state WHERE phone LIKE '010-7777-%'")
                conn.execute("DELETE FROM visitor_events WHERE session_id LIKE 'p0test%'")
                conn.execute("DELETE FROM visitor_sessions WHERE session_id LIKE 'p0test%'")
                conn.commit()
        except Exception:  # noqa: BLE001
            pass

    def setUp(self) -> None:
        if not getattr(self, "ready", False):
            self.skipTest("서버가 떠 있지 않아 HTTP 확인을 건너뜁니다")

    def _signup(self, body: dict) -> tuple[int, dict, str]:
        status, headers, raw = _request(self.base + "/api/signup", "POST", body)
        return status, _json(raw), (headers.get("Set-Cookie") or "").split(";")[0]

    # ------------------------------------- 2026-12-06: 휴대폰 인증번호 필수 복구
    def test_signup_without_phone_is_rejected(self) -> None:
        stamp = int(time.time() * 1000)
        email = f"p0-{stamp}@claredex.test"
        status, data, cookie = self._signup({
            "email": email, "name": "번호없이가입",
            "watchlist": ["BTC", "NVDA"], "provider": "email",
        })
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "phone_required")
        self.assertIn("휴대폰", data.get("error", ""))
        self.assertEqual(cookie, "")
        with db.session() as conn:
            self.assertIsNone(db.get_user(conn, email), "번호 없는 회원이 만들어지면 안 된다")
            conn.execute("DELETE FROM users WHERE email = ?", (email,))
            conn.commit()

    def test_signup_without_phone_and_email_is_rejected(self) -> None:
        """이 기기(web) 기준 무인증 가입도 막는다."""
        name = f"기기가입{int(time.time() * 1000)}"
        status, data, cookie = self._signup({"name": name, "watchlist": ["BTC"], "provider": "web"})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "phone_required")
        self.assertEqual(cookie, "")
        with db.session() as conn:
            row = conn.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()
            self.assertIsNone(row, "번호 없는 web 회원이 만들어지면 안 된다")
            conn.execute("DELETE FROM users WHERE name = ?", (name,))
            conn.commit()

    def test_signup_with_unverified_phone_is_rejected(self) -> None:
        phone = "010-7777-1042"
        with db.session() as conn:
            conn.execute("DELETE FROM users WHERE phone = ?", (phone,))
            conn.execute("DELETE FROM auth_otp WHERE target = ?", (phone,))
            conn.execute("DELETE FROM phone_auth_state WHERE phone = ?", (phone,))
            conn.commit()
        status, data, cookie = self._signup({"phone": phone, "name": "미인증번호", "watchlist": ["ETH"]})
        self.assertEqual(status, 403, data)
        self.assertEqual(data.get("code"), "verification_required")
        self.assertIn("본인인증", data.get("error", ""))
        self.assertEqual(cookie, "")
        with db.session() as conn:
            self.assertIsNone(db.get_user_by_phone(conn, phone), "인증 전 번호로 회원이 만들어지면 안 된다")

    def test_signup_with_verified_phone_succeeds(self) -> None:
        phone = "010-7777-1043"
        with db.session() as conn:
            conn.execute("DELETE FROM users WHERE phone = ?", (phone,))
            conn.execute("DELETE FROM auth_otp WHERE target = ?", (phone,))
            conn.execute("DELETE FROM phone_auth_state WHERE phone = ?", (phone,))
            conn.commit()
        status, _, raw = _request(self.base + "/api/auth/send-sms-otp", "POST", {"phone": phone})
        self.assertEqual(status, 200, raw)
        code = _json(raw).get("preview_code")
        if not code:
            self.skipTest("실제 문자 발송 모드 — 인증번호를 알 수 없어 건너뜁니다")
        status, _, raw = _request(self.base + "/api/auth/verify-sms-otp", "POST",
                                  {"phone": phone, "code": code})
        self.assertEqual(status, 200, raw)
        status, data, cookie = self._signup({"phone": phone, "name": "인증회원", "watchlist": ["ETH"],
                                            "password": "p0-pass-1043", "marketing_agreed": True})
        self.assertEqual(status, 201, data)
        self.assertTrue(cookie.startswith("claredex_member_session="), cookie)
        user = data.get("user") or {}
        self.assertEqual(user.get("phone"), phone)
        self.assertTrue(user.get("phone_verified"))
        self.assertTrue(data.get("phone_verified"))
        self.assertNotIn("phone_optional", data)
        self.assertNotIn("sms_alert_pending", data)

    # ---------------------------------------------------------------- P0-6
    def test_alerts_api_is_session_only_and_hides_membership(self) -> None:
        for path in ("/api/alerts", "/api/alerts?phone=01000000000", "/api/alerts?phone=010-7777-1042"):
            status, _, raw = _request(self.base + path)
            body = _json(raw)
            self.assertEqual(status, 401, (path, body))
            self.assertEqual(body.get("code"), "unauthorized")
            self.assertNotIn("not_member", raw)
            self.assertNotIn("가입된 휴대폰 번호", raw)

        # POST 도 세션 없이는 같은 401 — phone 쿼리·본문으로 가입 여부를 알 수 없다.
        status, _, raw = _request(self.base + "/api/alerts", "POST",
                                  {"phone": "01000000000", "active": False})
        self.assertEqual(status, 401, raw)
        self.assertNotIn("not_member", raw)

    def test_alerts_api_with_cookie_returns_masked_phone(self) -> None:
        phone = "010-7777-2031"
        with db.session() as conn:
            conn.execute("DELETE FROM users WHERE phone = ?", (phone,))
            conn.execute("DELETE FROM alert_rules WHERE phone = ?", (phone,))
            conn.execute("DELETE FROM auth_otp WHERE target = ?", (phone,))
            conn.execute("DELETE FROM phone_auth_state WHERE phone = ?", (phone,))
            conn.commit()
        status, _, sms = _request(self.base + "/api/auth/send-sms-otp", "POST", {"phone": phone})
        sms_data = _json(sms)
        code = sms_data.get("preview_code")
        if code:
            _request(self.base + "/api/auth/verify-sms-otp", "POST", {"phone": phone, "code": code})
        status, data, cookie = self._signup({"phone": phone, "watchlist": ["BTC"],
                                            "password": "p0-pass-2031", "marketing_agreed": True})
        self.assertEqual(status, 201, data)
        self.assertTrue(cookie)

        status, _, raw = _request(self.base + "/api/alerts?phone=01000000000", cookie=cookie)
        body = _json(raw)
        self.assertEqual(status, 200, body)
        self.assertIn("****", str(body.get("phone") or ""))
        self.assertNotIn("010-7777-2031", raw)

        status, _, raw = _request(self.base + "/api/alerts", "POST", cookie=cookie,
                                  body={"phone": "01000000000",
                                        "alert_rule": {"metric": "fng", "operator": "<=", "threshold": 15}})
        saved = _json(raw)
        self.assertEqual(status, 200, saved)
        with db.session() as conn:
            row = conn.execute("SELECT phone FROM alert_rules WHERE phone = ? AND active = 1",
                               (phone,)).fetchone()
        self.assertIsNotNone(row, "쿠키 회원의 번호로만 규칙이 저장되어야 한다")
        with db.session() as conn:
            conn.execute("DELETE FROM alert_rules WHERE phone = ?", (phone,))
            conn.commit()

    def test_admin_phone_full_and_csv_includes_consent(self) -> None:
        """PR #70 — 운영자 세션은 연락처 전체 · CSV 는 마케팅 동의/일시까지 · 토큰·해시는 제외."""
        if not self.admin_cookie:
            self.skipTest("운영자 로그인 실패")
        phone = "010-7777-2031"
        email = "p0-admin@claredex.test"
        agreed_at = "2026-12-05T21:10:00+09:00"
        with db.session() as conn:
            conn.execute("DELETE FROM users WHERE email = ? OR phone = ?", (email, phone))
            conn.commit()
            db.upsert_user(conn, email=email, name="어드민확인", provider="email", watchlist=["BTC"],
                           phone=phone, email_verified=True, phone_verified=True,
                           marketing_agreed=True, marketing_agreed_at=agreed_at)
            conn.commit()

        status, _, raw = _request(self.base + "/api/admin/users?q=" + urllib.parse.quote(phone),
                                  cookie=self.admin_cookie)
        body = _json(raw)
        self.assertEqual(status, 200, body)
        items = body.get("items") or []
        self.assertTrue(items, body)
        self.assertEqual(items[0].get("phone"), phone, "운영자 회원 목록은 전체 번호를 내려야 한다")
        self.assertEqual(items[0].get("phone_masked"), db.mask_phone(phone),
                         "phone_masked 는 예전 화면 호환용으로 마스킹 사본을 함께 준다")
        self.assertFalse(body.get("phone_masked"), "응답 플래그는 '마스킹 안 함'이어야 한다")
        self.assertNotIn("claredex_member_session", raw)
        self.assertNotIn("password_hash", raw)

        status, headers, raw = _request(self.base + "/api/admin/export/members.csv?q="
                                        + urllib.parse.quote(phone), cookie=self.admin_cookie)
        self.assertEqual(status, 200, raw[:200])
        self.assertIn("text/csv", headers.get("Content-Type", ""))
        text = raw
        self.assertIn(phone, text, "CSV 에 전체 번호가 들어가야 한다")
        self.assertIn("마케팅 동의,마케팅 동의일시", text)
        self.assertIn(agreed_at, text, "동의 일시가 CSV 에 함께 내려가야 한다")
        self.assertIn("동의", text)
        self.assertNotIn("****", text)
        self.assertNotIn("claredex_member_session", text)
        self.assertNotIn("password_hash", text)

        # 보안 유지 — 비로그인은 회원 목록·CSV 모두 401, 공개 /api/alerts 도 그대로 401.
        status, _, _ = _request(self.base + "/api/admin/users?q=" + urllib.parse.quote(phone))
        self.assertEqual(status, 401)
        status, _, _ = _request(self.base + "/api/admin/export/members.csv?q="
                                + urllib.parse.quote(phone))
        self.assertEqual(status, 401)
        status, _, raw = _request(self.base + "/api/alerts?phone=" + urllib.parse.quote(phone))
        self.assertEqual(status, 401, raw)
        self.assertNotIn("not_member", raw)

        with db.session() as conn:
            conn.execute("DELETE FROM users WHERE email = ? OR phone = ?", (email, phone))
            conn.commit()

    def test_admin_sessions_list_and_revoke(self) -> None:
        if not self.admin_cookie:
            self.skipTest("운영자 로그인 실패")
        status, headers, _ = _request(self.base + "/api/admin/login", "POST",
                                      {"password": ADMIN_PASSWORD}, xff="203.0.113.90")
        self.assertEqual(status, 200)
        other_cookie = (headers.get("Set-Cookie") or "").split(";")[0]
        self.assertTrue(other_cookie)

        status, _, raw = _request(self.base + "/api/admin/security", cookie=self.admin_cookie)
        data = _json(raw)
        self.assertEqual(status, 200, data)
        sessions = data.get("sessions") or []
        self.assertGreaterEqual(len(sessions), 2, sessions)
        self.assertTrue(any(s.get("current") for s in sessions))
        target = next(s for s in sessions if not s.get("current") and s.get("ip") == "203.0.113.90")

        status, _, raw = _request(self.base + "/api/admin/sessions/revoke", "POST",
                                  {"id": target["id"]}, cookie=self.admin_cookie)
        self.assertEqual(status, 200, raw)
        self.assertTrue(_json(raw).get("revoked"))
        status, _, raw = _request(self.base + "/api/admin/session", cookie=other_cookie)
        self.assertEqual(status, 200)
        self.assertFalse(_json(raw).get("authenticated"), raw)
        status, _, _ = _request(self.base + "/api/admin/security", cookie=other_cookie)
        self.assertEqual(status, 401, "취소한 세션은 보호 API 에서 즉시 401 이어야 한다")

    # ---------------------------------------------------------------- P0-1/P0-2 추적
    def test_p0_track_events_and_cta_board(self) -> None:
        visitor = "p0testvisitor01"
        session_id = "p0testsession01"
        stages = ["signup_page_view", "signup_phone_start", "otp_sent", "watchlist_add",
                  "alert_rule_save", "telegram_link_click", "telegram_link_complete"]
        for stage in stages:
            status, _, raw = _request(self.base + "/api/track", "POST", {
                "visitor_id": visitor, "session_id": session_id, "stage": stage,
                "path": "/signup.html", "detail_title": "p0test",
            })
            self.assertEqual(status, 200, (stage, raw))
            self.assertTrue(_json(raw).get("recorded"), (stage, raw))
        status, _, raw = _request(self.base + "/api/track", "POST", {
            "visitor_id": visitor, "session_id": session_id, "stage": "click_cta",
            "cta_id": "hero_signup", "path": "/", "detail_title": "hero_signup",
        })
        self.assertEqual(status, 200, raw)
        with db.session() as conn:
            row = conn.execute("SELECT cta_id FROM visitor_events WHERE session_id = ?"
                               " AND stage = 'click_cta' ORDER BY id DESC LIMIT 1",
                               (session_id,)).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["cta_id"], "hero_signup")


class AlertSingleLogTest(unittest.TestCase):
    """P0-3: 비상벨 1회 발송에 이력은 1줄 — 예전에는 _push_alert 와 evaluate 가 각각 남겨 2줄이었다."""

    def test_one_delivery_row_per_alert(self) -> None:
        import collector
        import push_service
        from unittest import mock

        db.init_db()
        phone = "010-7777-9091"
        with db.session() as conn:
            conn.execute("DELETE FROM alert_rules WHERE phone = ?", (phone,))
            conn.execute("DELETE FROM alert_deliveries WHERE phone = ?", (phone,))
            conn.execute("DELETE FROM users WHERE phone = ?", (phone,))
            conn.commit()
            db.upsert_user(conn, email=f"p0-alert-{int(time.time())}@claredex.test", phone=phone,
                           watchlist=["BTC"], phone_verified=True)
            db.upsert_user_alert_rule(conn, phone=phone, metric="kimp_pct", operator=">=", threshold=3.0)
            with mock.patch.object(push_service, "send_alert_to_phone",
                                   return_value={"sent": 1, "total": 1, "failed": 0, "no_subscription": False}):
                result = collector.evaluate_market_alerts(conn, {"values": {"kimchi_premium": 3.5}})
            rows = conn.execute("SELECT status, channel FROM alert_deliveries WHERE phone = ?",
                                (phone,)).fetchall()
            conn.execute("DELETE FROM alert_rules WHERE phone = ?", (phone,))
            conn.execute("DELETE FROM alert_deliveries WHERE phone = ?", (phone,))
            conn.execute("DELETE FROM users WHERE phone = ?", (phone,))
            conn.commit()
        self.assertEqual(result.get("sent"), 1, result)
        self.assertEqual(len(rows), 1, [dict(r) for r in rows])
        self.assertEqual(rows[0]["status"], "sent")


class DataCleanupAndFlowTest(unittest.TestCase):
    """P0-7: 잘못 매칭된 글·같은 날 DART 중복 정리, flow 1단계 출처명."""

    def setUp(self) -> None:
        db.init_db()

    def _post(self, **kw) -> dict:
        base = {
            "title": "테스트", "category": "macro", "source_name": "미 경제분석국(BEA)",
            "source_grade": "1차 공식", "source_url": "https://example.test/x",
            "source_hash": "testhash-" + str(time.time_ns()), "verified_at": "2026-12-05T16:00:00+09:00",
            "summary_lines": ["요약"], "market_impact": "참고", "tags": [], "status": "published",
            "published_at": "2026-12-05T15:00:00+09:00", "key_numbers": [], "created_at": "2026-12-05T16:00:00+09:00",
        }
        base.update(kw)
        return base

    def test_county_gdp_post_is_pulled_from_public(self) -> None:
        with db.session() as conn:
            pid, created = db.insert_post(conn, self._post(
                title="미 경제분석국(BEA), GDP 발표",
                key_numbers=["Esmeralda County, NV 127.2% 증가", "카운티별 GDP"],
            ))
            self.assertTrue(created)
            db.cleanup_mismatched_posts(conn)
            row = conn.execute("SELECT status FROM posts WHERE id = ?", (pid,)).fetchone()
            conn.execute("DELETE FROM posts WHERE id = ?", (pid,))
            conn.commit()
        self.assertEqual(row["status"], "draft", "원문과 다른 카운티 GDP 글이 공개로 남으면 안 된다")

    def test_same_day_dart_duplicate_is_hidden(self) -> None:
        title = "서울전자통신 유상증자결정"
        with db.session() as conn:
            keep, _ = db.insert_post(conn, self._post(
                title=title, category="kr-stock", source_name="금감원 DART",
                source_url=f"https://dart.fss.or.kr/a/{time.time_ns()}",
                source_hash=f"dart-a-{time.time_ns()}", published_at="2026-12-04T16:29:00+09:00"))
            dup, created_dup = db.insert_post(conn, self._post(
                title=title, category="kr-stock", source_name="금감원 DART",
                source_url=f"https://dart.fss.or.kr/b/{time.time_ns()}",
                source_hash=f"dart-b-{time.time_ns()}", published_at="2026-12-04T16:31:00+09:00"))
            # 새 글은 insert 단계에서 이미 막힌다(같은 회사·공시명·접수일).
            self.assertFalse(created_dup)
            # 기존 DB 에 이미 쌓인 중복은 마이그레이션 정리가 숨긴다.
            cur = conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url, source_hash,"
                " verified_at, summary_lines, market_impact, tags, created_at, published_at, status)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (title, "kr-stock", "금감원 DART", "1차 공식", "https://dart.fss.or.kr/legacy",
                 f"dart-legacy-{time.time_ns()}", "2026-12-04T16:32:00+09:00", "[]", "참고", "[]",
                 "2026-12-04T16:32:00+09:00", "2026-12-04T16:32:00+09:00", "published"))
            conn.commit()
            dup = int(cur.lastrowid)
            db.cleanup_mismatched_posts(conn)
            rows = {r["id"]: r["status"] for r in conn.execute(
                "SELECT id, status FROM posts WHERE title = ?", (title,)).fetchall()}
            conn.execute("DELETE FROM posts WHERE title = ?", (title,))
            conn.commit()
        self.assertEqual(rows.get(keep), "published")
        self.assertEqual(rows.get(dup), "hidden")

    def test_flow_first_step_uses_source_name(self) -> None:
        import content
        flow = content.build_flowchart({
            "title": "SEC Charges Nasdaq for Failure to Comply With Listing Rule",
            "category": "us-stock", "source_name": "SEC EDGAR", "topic": "regulation",
            "summary_lines": ["SEC가 나스닥에 대한 제재를 발표했습니다."],
            "market_impact": "미국 거래소 규제 관련 발표입니다.",
        })
        self.assertIn("SEC EDGAR", flow["steps"][0]["text"])
        self.assertNotIn("미 연준", flow["steps"][0]["text"])
        self.assertEqual(flow["kind"], "sec")


class CtaSimilarityUnitTest(unittest.TestCase):
    def test_char_ngram_cosine_and_regeneration(self) -> None:
        a = "이런 소식, 더 빠르게 받아보세요. 텔레그램에서 가장 먼저 받아보실 수 있습니다."
        b = "이런 소식, 더 빠르게 받아보세요. 텔레그램에서 가장 먼저 받아보실 수 있습니다!"
        self.assertGreaterEqual(naver_drafts.cta_similarity(a, b), 0.9)
        self.assertLess(naver_drafts.cta_similarity(a, "금리 결정 배경은 회의록에서 확인합니다."), 0.6)

        post = {"title": "서한 단일판매·공급계약", "source_name": "금감원 DART",
                "verified_at": "2026-12-05T16:30:00+09:00", "topic": "filing"}
        fresh_tg, fresh_web = naver_drafts._fresh_cta(post, a, a)
        self.assertIn("금감원 DART", fresh_tg + fresh_web)
        self.assertLess(naver_drafts.cta_similarity(fresh_tg, a), 1.0)

    def test_legal_notices_in_config(self) -> None:
        self.assertEqual(len(config.LEGAL_NOTICES), 3)
        self.assertIn("유사투자자문업자", config.LEGAL_NOTICES[0])
        self.assertIn("개별 투자 상담", config.LEGAL_NOTICES[1])
        self.assertIn("원금 손실", config.LEGAL_NOTICES[2])


class SignupPagePhoneOtpContractTest(unittest.TestCase):
    """2026-12-06 — 가입 화면: 휴대폰 번호·인증번호는 접히지 않은 필수 단계."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")

    def test_phone_field_is_required_and_visible(self) -> None:
        self.assertIn('id="phone"', self.html)
        m = re.search(r'<input[^>]*id="phone"[^>]*>', self.html)
        self.assertIsNotNone(m)
        self.assertIn("required", m.group(0))
        self.assertNotIn("(선택)", m.group(0))
        # 접힌 아코디언(phoneOptBox details) 안에 있으면 안 된다
        self.assertNotIn('id="phoneOptBox"', self.html)

    def test_otp_flow_visible_from_start(self) -> None:
        # v79 — 첫 화면은 번호·인증번호만. 인증번호 확인 직후 비밀번호 없이 가입이 끝난다.
        # v97 — 번호 옆 안내는 한 줄(유효 시간은 발송 응답이 알려 준다).
        self.assertIn("휴대폰 인증 10초 · 받기로 한 알림만 · 언제든 해지", self.html)
        self.assertIn('id="sendSmsBtn"', self.html)
        self.assertIn('id="verifySmsBtn"', self.html)
        self.assertIn("인증번호 6자리", self.html)

    def test_no_bypass_copy_or_flow(self) -> None:
        for bad in ("지금 건너뛰어도 가입됩니다", "번호 없이 시작", "번호 없이 가입",
                    "휴대폰 번호는 선택입니다", "인증은 SMS 알림 켤 때"):
            self.assertNotIn(bad, self.html, bad)
        self.assertIn("btn.disabled = !flow.phoneVerified", self.html)
        self.assertIn("휴대폰 인증을 먼저 완료해 주세요", self.html)
        self.assertIn('provider: email ? "email" : "phone"', self.html)

    def test_kept_features(self) -> None:
        # PR #72 복귀(next) · 마케팅 동의 · 관심종목 · 푸시 · 3종 고지 유지
        for keep in ("NEXT_URL", "returnToPost", 'id="marketing"', 'id="watchGrid"',
                     "pushEnableBtn", "유사투자자문업자", "개별 투자 상담", "원금 손실"):
            self.assertIn(keep, self.html, keep)


if __name__ == "__main__":
    unittest.main(verbosity=2)

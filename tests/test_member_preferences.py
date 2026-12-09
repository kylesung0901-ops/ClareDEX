"""내 알림 설정(PR #21) 테스트 — API · DB · 야간 문자 게이트.

- db 계층: users 스키마 확장(nickname·sms_enabled·alert_threshold) · 부분 업데이트 · 기본값 보존
- server 계층: GET/PATCH /api/me/preferences (401 미로그인 · 200 조회/수정 · 입력 검증)
- collector: 야간(22:00–07:00 KST) 문자를 끈 회원에게는 보내지 않고 quiet_hours 로 남긴다

실행:
    python3 tests/test_member_preferences.py
    python3 -m pytest tests/test_member_preferences.py -q      (레포 루트에서)

HTTP 테스트는 임시 포트로 server.py 를 띄우고, 만든 회원·규칙은 끝나면 지운다.
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
os.environ.setdefault("CLAREDEX_ALLOW_PREVIEW_CODE", "1")  # 테스트: 발송 채널 미설정 시에만
import db  # noqa: E402

KST = timezone(timedelta(hours=9))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------- DB 계층
class PreferencesDbTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-prefs-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()
        with db.session() as conn:
            self.user = db.upsert_user(conn, email=None, name="기본회원", provider="phone",
                                       watchlist=["BTC"], phone="010-1111-2222", phone_verified=True)

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_new_columns_defaults(self) -> None:
        """기존 회원을 만들 때도 야간 문자는 켜진 상태(지금 동작 그대로)로 시작한다."""
        with db.session() as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        self.assertTrue({"nickname", "sms_enabled", "alert_threshold"} <= cols)
        prefs = db.member_preferences(self.user)
        self.assertEqual(prefs["watchlist"], ["BTC"])
        self.assertTrue(prefs["sms_enabled"])
        self.assertEqual(prefs["alert_threshold"], "S_only")
        self.assertIsNone(prefs["nickname"])
        self.assertEqual(prefs["alert_threshold_label"], "S등급만")

    def test_partial_update_keeps_other_fields(self) -> None:
        with db.session() as conn:
            db.update_member_preferences(conn, int(self.user["id"]), watchlist=["BTC", "NVDA"])
            after_watch = db.update_member_preferences(conn, int(self.user["id"]), sms_enabled=False)
        self.assertEqual(after_watch["watchlist"], ["BTC", "NVDA"])   # 관심종목 유지
        self.assertFalse(after_watch["sms_enabled"])
        with db.session() as conn:
            final = db.update_member_preferences(conn, int(self.user["id"]),
                                                 alert_threshold="S_and_A", nickname="밤샘러")
        self.assertFalse(final["sms_enabled"])                        # 야간 문자 설정 유지
        self.assertEqual(final["alert_threshold"], "S_and_A")
        self.assertEqual(final["nickname"], "밤샘러")

    def test_nickname_cleared_and_threshold_normalized(self) -> None:
        with db.session() as conn:
            db.update_member_preferences(conn, int(self.user["id"]), nickname="지울이름")
            cleared = db.update_member_preferences(conn, int(self.user["id"]), nickname="")
            weird = db.update_member_preferences(conn, int(self.user["id"]), alert_threshold="모든등급")
        self.assertIsNone(cleared["nickname"])
        self.assertEqual(weird["alert_threshold"], "S_only")          # 모르는 값은 기본값

    def test_sms_gate_lookup(self) -> None:
        """회원이 아니면(또는 값이 없으면) 지금처럼 수신 — 기존 발송을 막지 않는다."""
        with db.session() as conn:
            self.assertTrue(db.member_sms_enabled(conn, "010-9999-8888"))
            db.update_member_preferences(conn, int(self.user["id"]), sms_enabled=False)
            self.assertFalse(db.member_sms_enabled(conn, "010-1111-2222"))
            self.assertTrue(db.member_sms_enabled(conn, ""))


class QuietHoursTest(unittest.TestCase):
    """야간 문자를 끈 회원에게는 22:00–07:00 KST 에 문자가 나가지 않는다."""

    def setUp(self) -> None:
        import collector  # noqa: E402

        self.collector = collector
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-quiet-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()
        self.phone = "010-3333-4444"
        self.sent: list[tuple[str, str]] = []

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def _send(self, phone: str, text: str) -> dict:
        self.sent.append((phone, text))
        return {"ok": True, "sent": True, "mode": "stub", "test_mode": False}

    def _rule(self, conn):
        conn.execute("DELETE FROM alert_rules WHERE phone = ?", (self.phone,))
        conn.execute("DELETE FROM alert_logs WHERE phone = ?", (self.phone,))
        conn.commit()
        return db.upsert_user_alert_rule(conn, phone=self.phone, metric="kimp_pct", operator=">=",
                                         threshold=3.0, label="김프 +3.0% 이상")

    def test_quiet_hours_window(self) -> None:
        self.assertTrue(self.collector.is_quiet_hours(datetime(2026, 12, 1, 23, 10, tzinfo=KST)))
        self.assertTrue(self.collector.is_quiet_hours(datetime(2026, 12, 1, 3, 0, tzinfo=KST)))
        self.assertFalse(self.collector.is_quiet_hours(datetime(2026, 12, 1, 7, 0, tzinfo=KST)))
        self.assertFalse(self.collector.is_quiet_hours(datetime(2026, 12, 1, 15, 30, tzinfo=KST)))

    def test_night_alert_skipped_for_member_who_turned_it_off(self) -> None:
        hit = {"values": {"kimchi_premium": 3.42, "fear_greed": 50, "long_pct": 55.0}}
        night = datetime(2026, 12, 1, 2, 30, tzinfo=KST)
        day = datetime(2026, 12, 1, 10, 0, tzinfo=KST)
        with db.session() as conn:
            user = db.upsert_user(conn, email=None, name="야간끔", provider="phone",
                                  watchlist=["BTC"], phone=self.phone, phone_verified=True)
            db.update_member_preferences(conn, int(user["id"]), sms_enabled=False)
            rule = self._rule(conn)

            quiet = self.collector.evaluate_market_alerts(conn, hit, send_fn=self._send, now=night)
            self.assertEqual(quiet["sent"], 0)
            self.assertEqual(quiet["skipped_quiet"], 1)
            self.assertEqual(self.sent, [])
            logged = conn.execute(
                "SELECT status FROM alert_logs WHERE phone = ? ORDER BY id DESC LIMIT 1", (self.phone,)
            ).fetchone()
            self.assertEqual(logged["status"], "quiet_hours")
            still_free = conn.execute(
                "SELECT last_triggered_at FROM alert_rules WHERE id = ?", (rule["id"],)
            ).fetchone()
            self.assertIsNone(still_free["last_triggered_at"])   # 아침에 다시 판정할 수 있다

            daytime = self.collector.evaluate_market_alerts(conn, hit, send_fn=self._send, now=day)
            self.assertEqual(daytime["sent"], 1)
            self.assertEqual(len(self.sent), 1)

    def test_night_alert_still_sent_by_default(self) -> None:
        """설정을 건드리지 않은(또는 회원이 아닌) 번호는 지금처럼 야간에도 받는다."""
        hit = {"values": {"kimchi_premium": 3.42, "fear_greed": 50, "long_pct": 55.0}}
        night = datetime(2026, 12, 1, 2, 30, tzinfo=KST)
        with db.session() as conn:
            self._rule(conn)
            result = self.collector.evaluate_market_alerts(conn, hit, send_fn=self._send, now=night)
        self.assertEqual(result["sent"], 1)
        self.assertEqual(result["skipped_quiet"], 0)
        self.assertEqual(len(self.sent), 1)


# ---------------------------------------------------------------- HTTP 계층
class PreferencesApiTest(unittest.TestCase):
    """실서버(임시 포트)로 쿠키 인증 · 조회 · 수정 · 검증을 확인한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(os.environ, ADMIN_PASSWORD='prefs-test-password'), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(120):
            if cls.proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen(cls.base + "/api/health", timeout=1.5) as resp:
                    if resp.status == 200:
                        cls.ready = True
                        break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        cls.phone = "010-6666-2323"
        cls.password = "prefs-pass-2026"

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            try:
                cls.proc.kill()
            except Exception:  # noqa: BLE001
                pass
        try:
            conn = sqlite3.connect(config.DB_PATH)
            for table, col in (("users", "phone"), ("alert_rules", "phone"), ("alert_logs", "phone"),
                               ("phone_auth_state", "phone"), ("auth_otp", "target")):
                conn.execute(f"DELETE FROM {table} WHERE {col} = ?", (cls.phone,))
            conn.commit()
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    def setUp(self) -> None:
        if not getattr(self, "ready", False):
            self.skipTest("서버가 떠 있지 않아 HTTP 확인을 건너뜁니다")

    # --- 도우미 ---------------------------------------------------------
    def _client(self):
        jar = http.cookiejar.CookieJar()
        return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def _req(self, opener, path: str, method: str = "GET", body: dict | None = None,
             origin: str | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if origin:
            headers["Origin"] = origin
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with opener.open(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def _signed_in(self):
        """가입(없으면 로그인) 후 쿠키가 담긴 opener 를 돌려준다."""
        opener = self._client()
        status, sms = self._req(opener, "/api/auth/send-sms-otp", "POST", {"phone": self.phone})
        code = (sms or {}).get("preview_code")
        if code:
            self._req(opener, "/api/auth/verify-sms-otp", "POST", {"phone": self.phone, "code": code})
            status, signed = self._req(opener, "/api/signup", "POST",
                                       {"phone": self.phone, "name": "설정회원",
                                        "password": self.password, "watchlist": ["BTC", "AAPL"],
                                        "marketing_agreed": True})
            self.assertIn(status, (201, 200), signed)
            return opener
        status, logged = self._req(opener, "/api/login", "POST",
                                   {"phone": self.phone, "password": self.password})
        if status != 200:
            self.skipTest("가입·로그인을 진행할 수 없어 HTTP 확인을 건너뜁니다")
        return opener

    # --- 테스트 ---------------------------------------------------------
    def test_requires_login(self) -> None:
        anon = self._client()
        status, data = self._req(anon, "/api/me/preferences")
        self.assertEqual(status, 401)
        self.assertEqual(data.get("code"), "login_required")
        status, _ = self._req(anon, "/api/me/preferences", "PATCH", {"sms_enabled": False})
        self.assertEqual(status, 401)

    def test_read_and_update(self) -> None:
        opener = self._signed_in()
        status, data = self._req(opener, "/api/me/preferences")
        self.assertEqual(status, 200, data)
        prefs = data["preferences"]
        for key in ("watchlist", "sms_enabled", "alert_threshold", "nickname"):
            self.assertIn(key, prefs)
        self.assertIn("BTC", prefs["watchlist"])
        self.assertTrue(prefs["sms_enabled"])
        self.assertEqual(prefs["alert_threshold"], "S_only")

        status, saved = self._req(opener, "/api/me/preferences", "PATCH", {
            "watchlist": ["NVDA", "BTC", "NVDA"],   # 중복은 한 번만
            "sms_enabled": False,
            "alert_threshold": "S_and_A",
            "nickname": "테스터",
        })
        self.assertEqual(status, 200, saved)
        self.assertTrue(saved["changed"])
        after = saved["preferences"]
        self.assertEqual(after["watchlist"], ["NVDA", "BTC"])
        self.assertFalse(after["sms_enabled"])
        self.assertEqual(after["alert_threshold"], "S_and_A")
        self.assertEqual(after["alert_threshold_label"], "S+A등급")
        self.assertEqual(after["nickname"], "테스터")

        status, again = self._req(opener, "/api/me/preferences")
        self.assertEqual(status, 200)
        self.assertEqual(again["preferences"]["watchlist"], ["NVDA", "BTC"])
        self.assertFalse(again["preferences"]["sms_enabled"])
        # /api/me 헤더 정보에도 닉네임이 따라온다(헤더 표시용)
        status, me = self._req(opener, "/api/me")
        self.assertEqual(me["member_info"]["nickname"], "테스터")

    def test_validation(self) -> None:
        opener = self._signed_in()
        cases = [
            ({"alert_threshold": "all"}, "invalid_threshold"),
            ({"watchlist": ["DOGE"]}, "invalid_watchlist"),
            ({"watchlist": "BTC"}, "invalid_watchlist"),
            ({"sms_enabled": "maybe"}, "invalid_sms_enabled"),
            ({"nickname": "가" * 30}, "nickname_too_long"),
        ]
        for body, code in cases:
            status, data = self._req(opener, "/api/me/preferences", "PATCH", body)
            self.assertEqual(status, 400, f"{body} → {status} {data}")
            self.assertEqual(data.get("code"), code)
            self.assertTrue(data.get("error"))

    def test_duplicates_and_blanks_collapse(self) -> None:
        """같은 종목을 여러 번 보내거나 빈 값을 보내도 한 번만 저장한다."""
        opener = self._signed_in()
        status, data = self._req(opener, "/api/me/preferences", "PATCH",
                                 {"watchlist": ["BTC", "BTC", " ", "NVDA", "BTC"]})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["preferences"]["watchlist"], ["BTC", "NVDA"])

    def test_cross_origin_rejected(self) -> None:
        opener = self._signed_in()
        status, data = self._req(opener, "/api/me/preferences", "PATCH",
                                 {"sms_enabled": False}, origin="https://evil.example")
        self.assertEqual(status, 403)
        self.assertEqual(data.get("code"), "cross_origin")

    def test_empty_patch_is_noop(self) -> None:
        opener = self._signed_in()
        status, data = self._req(opener, "/api/me/preferences", "PATCH", {})
        self.assertEqual(status, 200)
        self.assertFalse(data["changed"])

    def test_post_alias(self) -> None:
        """PATCH 가 막힌 환경을 위해 POST 로도 같은 동작을 한다."""
        opener = self._signed_in()
        status, data = self._req(opener, "/api/me/preferences", "POST", {"sms_enabled": True})
        self.assertEqual(status, 200)
        self.assertTrue(data["changed"])
        self.assertTrue(data["preferences"]["sms_enabled"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

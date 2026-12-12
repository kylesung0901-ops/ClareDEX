"""v78 — 신규 가입·전화번호 등록 즉시 운영자 텔레그램(@kylesungplan_bot) 알림.

이 파일이 지키는 계약
  1) 알림 본문: 제목 · 휴대폰 · 마케팅 동의 · 유입 출처(utm_*, 없으면 '직접 유입') ·
     가입 시각(KST) · 어드민 링크. 같은 회원의 재로그인·설정 저장에는 오지 않는다.
  2) 연결 우선순위: 어드민 저장값 → ADMIN_ALERT_TELEGRAM_* → ADMIN_TELEGRAM_* →
     TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID. 봇 토큰과 chat id 가 둘 다 있어야 보낸다.
  3) 어드민 '보안·설정' API: 토큰은 마스킹해서만 내보내고, 저장·테스트 발송·채팅 ID 자동 찾기를
     채팅창에 토큰을 올리지 않고 할 수 있다.
  4) 외부 HTTP(api.telegram.org)는 로컬 스텁 서버로 대체한다 — 실제 텔레그램으로 나가지 않는다.

실행:
    python3 -m pytest tests/test_admin_alert_telegram.py -q      (레포 루트에서)
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tests" / "security") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests" / "security"))

import config  # noqa: E402
import server  # noqa: E402

import harness  # noqa: E402  (임시 DB·실제 서버 프로세스)

ADMIN_PASSWORD = "v78-telegram-test-password"
BOT_TOKEN = "123456789:" + "AAHdqTcvCH1vGWJxfSeofSAs0K5PAL"  # 형식만 맞춘 가짜 토큰
CHAT_ID = "123456789"
PHONE = "010-8888-7801"
OTHER_PHONE = "010-8888-7802"
TOKEN_PHONE = "010-8888-7803"
PASSWORD = "v78-signup-pass"


# ---------------------------------------------------------------- 텔레그램 스텁
class _TelegramStub:
    """api.telegram.org 대신 응답하는 로컬 스텁 — 들어온 요청을 그대로 기록한다."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.fail = False  # True 면 텔레그램처럼 401 + 사유를 돌려준다(실패 문구 확인용)
        self.updates: list[dict] = [
            {"update_id": 1, "message": {
                "message_id": 1, "text": "/start",
                "chat": {"id": int(CHAT_ID), "type": "private", "first_name": "성현"}}},
        ]
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # noqa: A003 — 테스트 출력 조용히
                pass

            def _reply(self, payload: dict) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("utf-8") if length else ""
                stub.requests.append({"method": "POST", "path": self.path,
                                      "body": json.loads(body or "{}")})
                if stub.fail:
                    self._reply({"ok": False, "error_code": 400,
                                 "description": "Bad Request: chat not found"})
                    return
                self._reply({"ok": True, "result": {"message_id": len(stub.requests)}})

            def do_GET(self):  # noqa: N802
                stub.requests.append({"method": "GET", "path": self.path, "body": None})
                self._reply({"ok": True, "result": stub.updates})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def messages(self) -> list[dict]:
        return [r for r in self.requests if r["path"].endswith("/sendMessage")]

    def wait_for_messages(self, count: int, timeout: float = 8.0) -> list[dict]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if len(self.messages()) >= count:
                return self.messages()
            time.sleep(0.05)
        return self.messages()


def _server_env(stub: _TelegramStub | None, *, with_env: bool) -> dict:
    env = {"ADMIN_PASSWORD": ADMIN_PASSWORD}
    if stub is not None:
        env["ADMIN_ALERT_TELEGRAM_API_BASE"] = stub.base
    if with_env:
        env["ADMIN_ALERT_TELEGRAM_BOT_TOKEN"] = BOT_TOKEN
        env["ADMIN_ALERT_TELEGRAM_CHAT_ID"] = CHAT_ID
    return env


def _cleanup(srv: harness.Server) -> None:
    try:
        conn = sqlite3.connect(srv.workdir / "claredex.db")
        for table, column in (("users", "phone"), ("alert_rules", "phone")):
            try:
                conn.execute(f"DELETE FROM {table} WHERE {column} LIKE '010-8888-78%'")
            except sqlite3.Error:
                pass
        conn.commit()
        conn.close()
    except Exception:  # noqa: BLE001 — 정리 실패가 검사 결과를 바꾸지 않는다
        pass


class _SignupMixin:
    """휴대폰 인증(미리보기 코드)으로 실제 가입까지 진행하는 헬퍼."""

    base: str

    def _sms_code(self, phone: str) -> str:
        status, _, raw = harness.http(self.base + "/api/auth/send-sms-otp", "POST",
                                      {"phone": phone, "purpose": "signup"})
        self.assertEqual(status, 200, raw[:200])
        code = harness.json_body(raw).get("preview_code")
        self.assertTrue(code, "미리보기 코드가 없어 가입 흐름을 확인할 수 없습니다")
        return code

    def _verify_phone(self, phone: str) -> None:
        code = self._sms_code(phone)
        status, _, raw = harness.http(self.base + "/api/auth/verify-sms-otp", "POST",
                                      {"phone": phone, "code": code})
        self.assertEqual(status, 200, raw[:200])

    def _signup(self, phone: str, *, password: str | None = PASSWORD, marketing: bool = True,
                utm: dict | None = None, name: str = "텔레그램검증") -> dict:
        body = {"phone": phone, "name": name,
                "watchlist": ["BTC"], "marketing_agreed": marketing}
        if password:
            body["password"] = password
        body.update(utm or {})
        status, _, raw = harness.http(self.base + "/api/signup", "POST", body)
        self.assertEqual(status, 201, raw[:300])
        return harness.json_body(raw)


# ---------------------------------------------------------------- 본문·판단 단위
class MessageFormatTest(unittest.TestCase):
    def test_signup_text_has_every_requested_field(self) -> None:
        text = server.admin_signup_text(
            name="홍길동", phone="010-1234-5678", email="a@b.co", assets=["BTC", "NVDA"],
            alert_summary="김프 +3.0% 이상", at="2026-12-09T01:05:00+09:00",
            marketing_agreed=True,
            attribution={"utm_source": "instagram", "utm_medium": "cpc",
                         "utm_campaign": "dec_launch", "utm_content": "reel_a"},
        )
        self.assertIn("🎉 [클레어덱스 신규 가입]", text)
        self.assertIn("휴대폰: 010-1234-5678", text)
        self.assertIn("마케팅 동의: 동의", text)
        self.assertIn("유입: instagram · cpc · dec_launch · reel_a", text)
        self.assertIn("시각: 2026-12-09 01:05 KST", text)
        self.assertIn("성함/닉네임: 홍길동", text)
        self.assertIn("관심자산: BTC, NVDA", text)
        self.assertIn("https://www.claredex.com/admin/#members", text)
        # v91 — 진단 맥락 한 줄이 더 붙는다(없으면 '· 진단: -')
        self.assertIn("· 진단: -", text)
        self.assertEqual(len(text.splitlines()), 11)

    def test_signup_text_defaults(self) -> None:
        text = server.admin_signup_text(phone="010-0000-0000")
        self.assertIn("마케팅 동의: 미동의", text)
        self.assertIn("유입: 직접 유입", text)
        self.assertIn("KST", text)
        self.assertIn("성함/닉네임: -", text)
        self.assertIn("비상벨: -", text)

    def test_phone_registration_has_its_own_title(self) -> None:
        text = server.admin_signup_text(phone="010-1234-5678", kind="phone")
        self.assertIn("📱 [클레어덱스 전화번호 등록]", text)
        self.assertNotIn("신규 가입", text)

    def test_alert_kind_only_for_new_account_or_new_phone(self) -> None:
        self.assertEqual(server.signup_alert_kind(None), "signup")
        self.assertEqual(server.signup_alert_kind({"phone": "", "email": "a@b.co"}), "phone")
        self.assertIsNone(server.signup_alert_kind({"phone": "010-1234-5678"}))
        self.assertIsNone(server.signup_alert_kind({"phone": "010-1234-5678", "id": 7}))

    def test_token_masking_never_leaks_full_value(self) -> None:
        masked = server.mask_telegram_token(BOT_TOKEN)
        self.assertNotIn(BOT_TOKEN, masked)
        self.assertNotIn(BOT_TOKEN.split(":")[1], masked)
        self.assertTrue(masked.startswith("123456789:"))
        self.assertEqual(server.mask_telegram_token(""), "")


# ---------------------------------------------------------------- 환경변수 연결
class EnvConfiguredSignupTest(_SignupMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.stub = _TelegramStub()
        cls.srv = harness.start_server(_server_env(cls.stub, with_env=True))
        cls.base = cls.srv.base

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.stop()
        _cleanup(cls.srv)
        cls.stub.stop()

    def test_01_signup_sends_exactly_one_message_with_payload(self) -> None:
        before = len(self.stub.messages())
        self._verify_phone(PHONE)
        self._signup(PHONE, marketing=True,
                     utm={"utm_source": "instagram", "utm_medium": "cpc",
                          "utm_campaign": "dec_launch", "utm_content": "reel_a"})
        sent = self.stub.wait_for_messages(before + 1)
        self.assertEqual(len(sent), before + 1, "가입 직후 텔레그램 알림이 한 통 와야 합니다")
        request = sent[-1]
        self.assertTrue(request["path"].startswith(f"/bot{BOT_TOKEN}/sendMessage"), request["path"])
        body = request["body"]
        self.assertEqual(body["chat_id"], CHAT_ID)
        text = body["text"]
        self.assertIn("클레어덱스 신규 가입", text)
        self.assertIn("010-8888-7801", text)
        self.assertIn("마케팅 동의: 동의", text)
        self.assertIn("유입: instagram · cpc · dec_launch · reel_a", text)
        self.assertIn("KST", text)
        self.assertIn("https://www.claredex.com/admin/#members", text)
        self.assertTrue(body.get("disable_web_page_preview"))

    def test_01a_signup_without_password_still_sends_one_message(self) -> None:
        """v79 — 비밀번호 입력 없이(번호 + 인증번호만) 가입해도 신규 가입 알림은 똑같이 한 통 간다."""
        before = len(self.stub.messages())
        phone = "010-8888-7804"
        self._verify_phone(phone)
        data = self._signup(phone, password=None, marketing=True)
        self.assertEqual(data.get("password_set"), False, data)
        sent = self.stub.wait_for_messages(before + 1)
        self.assertEqual(len(sent), before + 1, "비밀번호 없는 가입도 알림은 한 통")
        text = sent[-1]["body"]["text"]
        self.assertIn("클레어덱스 신규 가입", text)
        self.assertIn(phone, text)

    def test_02_relogin_and_settings_save_send_nothing(self) -> None:
        before = len(self.stub.messages())
        status, _, raw = harness.http(self.base + "/api/login", "POST",
                                      {"phone": PHONE, "password": PASSWORD})
        self.assertEqual(status, 200, raw[:200])
        status, _, raw = harness.http(self.base + "/api/signup", "POST",
                                      {"phone": PHONE, "watchlist": ["ETH", "NVDA"]})
        self.assertEqual(status, 201, raw[:200])
        time.sleep(1.0)
        self.assertEqual(len(self.stub.messages()), before,
                         "재로그인·설정 저장에는 알림을 다시 보내면 안 됩니다")

    def test_03_existing_phone_member_registration_is_not_duplicated(self) -> None:
        """이미 번호가 있는 회원이 다시 가입 요청해도(비밀번호 재설정 흐름) 알림은 없다."""
        before = len(self.stub.messages())
        status, _, raw = harness.http(self.base + "/api/signup", "POST",
                                      {"phone": PHONE, "watchlist": ["BTC"]})
        self.assertEqual(status, 201, raw[:200])
        time.sleep(0.8)
        self.assertEqual(len(self.stub.messages()), before)

    def test_04_admin_status_masks_token(self) -> None:
        status, _, cookie = self.srv.login(ADMIN_PASSWORD)
        self.assertEqual(status, 200)
        status, _, raw = harness.http(self.base + "/api/admin/telegram",
                                      headers={"Cookie": cookie})
        self.assertEqual(status, 200, raw[:200])
        payload = harness.json_body(raw)
        tg = payload["telegram"]
        self.assertTrue(tg["configured"])
        self.assertEqual(tg["source"], "env")
        self.assertEqual(tg["chat_id"], CHAT_ID)
        self.assertNotIn(BOT_TOKEN, raw.decode("utf-8"))
        self.assertIn("•", tg["bot_token_masked"])

    def test_05_test_and_discover_endpoints(self) -> None:
        status, _, cookie = self.srv.login(ADMIN_PASSWORD)
        self.assertEqual(status, 200)
        before = len(self.stub.messages())
        status, _, raw = harness.http(self.base + "/api/admin/telegram/test", "POST", {},
                                      headers={"Cookie": cookie})
        self.assertEqual(status, 200, raw[:300])
        sent = self.stub.wait_for_messages(before + 1)
        self.assertEqual(len(sent), before + 1)
        self.assertIn("테스트", sent[-1]["body"]["text"])

        status, _, raw = harness.http(self.base + "/api/admin/telegram/discover", "POST", {},
                                      headers={"Cookie": cookie})
        self.assertEqual(status, 200, raw[:300])
        chats = harness.json_body(raw)["chats"]
        self.assertEqual(chats[0]["id"], CHAT_ID)
        self.assertNotIn(BOT_TOKEN, raw.decode("utf-8"))

    def test_06_send_failure_returns_the_reason(self) -> None:
        """텔레그램이 거절하면 그 사유가 화면·API 에 그대로 남는다(조용히 실패하지 않는다)."""
        status, _, cookie = self.srv.login(ADMIN_PASSWORD)
        self.assertEqual(status, 200)
        self.stub.fail = True
        try:
            status, _, raw = harness.http(self.base + "/api/admin/telegram/test", "POST", {},
                                          headers={"Cookie": cookie})
        finally:
            self.stub.fail = False
        payload = harness.json_body(raw)
        self.assertEqual(status, 400, raw[:300])
        self.assertEqual(payload.get("code"), "send_failed")
        self.assertIn("텔레그램이 보내지 못했습니다", payload.get("error", ""))
        self.assertIn("chat not found", payload.get("error", ""))

    def test_07_admin_endpoints_require_login(self) -> None:
        for method, path in (("GET", "/api/admin/telegram"),
                             ("POST", "/api/admin/telegram"),
                             ("POST", "/api/admin/telegram/test"),
                             ("POST", "/api/admin/telegram/discover")):
            body = {} if method == "POST" else None
            status, _, _ = harness.http(self.base + path, method, body)
            self.assertEqual(status, 401, f"{method} {path}")


# ---------------------------------------------------------------- 어드민 저장값만으로 연결
class AdminSavedSettingsTest(_SignupMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.stub = _TelegramStub()
        cls.srv = harness.start_server(_server_env(cls.stub, with_env=False))
        cls.base = cls.srv.base
        status, _, cls.cookie = cls.srv.login(ADMIN_PASSWORD)
        assert status == 200, status

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.stop()
        _cleanup(cls.srv)
        cls.stub.stop()

    def _save(self, body: dict) -> tuple[int, dict, bytes]:
        status, _, raw = harness.http(self.base + "/api/admin/telegram", "POST", body,
                                      headers={"Cookie": self.cookie})
        return status, harness.json_body(raw), raw

    def test_01_off_before_connecting(self) -> None:
        status, _, raw = harness.http(self.base + "/api/admin/telegram",
                                      headers={"Cookie": self.cookie})
        self.assertEqual(status, 200)
        self.assertFalse(harness.json_body(raw)["telegram"]["configured"])
        status, _, raw = harness.http(self.base + "/api/admin/telegram/test", "POST", {},
                                      headers={"Cookie": self.cookie})
        self.assertEqual(status, 400, raw[:200])

    def test_02_invalid_values_are_rejected(self) -> None:
        status, payload, _ = self._save({"bot_token": "not-a-token", "chat_id": CHAT_ID})
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "invalid_token")
        status, payload, _ = self._save({"bot_token": BOT_TOKEN, "chat_id": "not a chat"})
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "invalid_chat_id")
        status, payload, _ = self._save({"bot_token": BOT_TOKEN, "chat_id": ""})
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "chat_required")

    def test_03_saved_settings_connect_without_env_and_send_on_signup(self) -> None:
        status, payload, raw = self._save({"bot_token": BOT_TOKEN, "chat_id": CHAT_ID})
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["telegram"]["configured"])
        self.assertEqual(payload["telegram"]["source"], "settings")
        self.assertNotIn(BOT_TOKEN, raw.decode("utf-8"))

        before = len(self.stub.messages())
        self._verify_phone(TOKEN_PHONE)
        self._signup(TOKEN_PHONE, marketing=True, name="어드민연결")
        sent = self.stub.wait_for_messages(before + 1)
        self.assertEqual(len(sent), before + 1, "어드민 저장값만으로도 가입 알림이 나가야 합니다")
        text = sent[-1]["body"]["text"]
        self.assertIn("010-8888-7803", text)
        # v81 — 마케팅(전자책·핵심 안내) 동의는 가입의 필수 조건이라 알림에는 늘 '동의'로 실린다.
        self.assertIn("마케팅 동의: 동의", text)
        self.assertIn("유입: 직접 유입", text)

        # 토큰 칸을 비우고 채팅 ID만 바꿔도 저장된 토큰을 그대로 쓴다.
        status, payload, _ = self._save({"bot_token": "", "chat_id": CHAT_ID})
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["telegram"]["configured"])
        status, _, raw = harness.http(self.base + "/api/admin/telegram", "POST",
                                      {"clear": True}, headers={"Cookie": self.cookie})
        self.assertEqual(status, 200)
        self.assertFalse(harness.json_body(raw)["telegram"]["configured"])


if __name__ == "__main__":
    unittest.main()

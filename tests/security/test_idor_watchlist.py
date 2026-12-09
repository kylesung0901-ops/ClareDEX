"""2번(IDOR) 공격 재현 — 관심종목 무단 변경·회원 정보(해시·토큰) 노출.

고치기 전: POST /api/watchlist 에 전화번호만 넣으면 세션 없이 남의 관심종목이 바뀌고
          응답에 password_hash·calendar_token·telegram_chat_id 까지 실렸다.
고친 뒤:  본인 세션 쿠키가 있어야 본인 목록만 바뀌고, 응답은 화이트리스트 필드만 담는다.

실행: python3 tests/security/test_idor_watchlist.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness  # noqa: E402

SENSITIVE = ("password_hash", "calendar_token", "telegram_chat_id", "session_token",
             "briefing_token")


class WatchlistIdorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = harness.start_server()
        cls.victim_phone = "010-9000-1111"
        cls.attacker_phone = "010-9000-2222"
        cls.victim_cookie = cls._signup(cls.victim_phone, "피해자")
        cls.attacker_cookie = cls._signup(cls.attacker_phone, "공격자")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.stop()

    @classmethod
    def _signup(cls, phone: str, name: str) -> str:
        base = cls.srv.base
        status, _, raw = harness.http(base + "/api/auth/send-sms-otp", "POST",
                                      {"phone": phone, "purpose": "signup"})
        data = harness.json_body(raw)
        code = data.get("preview_code")
        assert status == 200 and code, data
        harness.http(base + "/api/auth/verify-sms-otp", "POST", {"phone": phone, "code": code})
        status, headers, raw = harness.http(
            base + "/api/signup", "POST",
            {"phone": phone, "name": name, "password": "idor-test-pass", "watchlist": ["BTC"],
             "marketing_agreed": True})
        assert status == 201, harness.json_body(raw)
        return (headers.get("Set-Cookie") or "").split(";")[0]

    def _watchlist(self, cookie: str | None = None) -> list[str]:
        status, _, raw = harness.http(self.srv.base + "/api/me/preferences",
                                      headers={"Cookie": cookie} if cookie else None)
        return list(harness.json_body(raw).get("preferences", {}).get("watchlist") or [])

    def test_anonymous_cannot_overwrite(self) -> None:
        before = self._watchlist(self.victim_cookie)
        status, _, raw = harness.http(self.srv.base + "/api/watchlist", "POST",
                                      {"phone": self.victim_phone, "watchlist": ["ETH"]})
        self.assertEqual(status, 401, harness.json_body(raw))
        self.assertEqual(self._watchlist(self.victim_cookie), before, "남의 관심종목이 바뀌었다")

    def test_attacker_session_cannot_touch_victim(self) -> None:
        before = self._watchlist(self.victim_cookie)
        status, _, raw = harness.http(
            self.srv.base + "/api/watchlist", "POST",
            {"phone": self.victim_phone, "watchlist": ["ETH", "NVDA"]},
            headers={"Cookie": self.attacker_cookie})
        # 본인 세션 기준으로만 저장되므로 성공하더라도 피해자 목록은 그대로다.
        self.assertIn(status, (200, 401, 404))
        self.assertEqual(self._watchlist(self.victim_cookie), before)

    def test_response_never_contains_secrets(self) -> None:
        for payload, cookie in (
            ({"phone": self.victim_phone, "watchlist": ["BTC", "ETH"]}, self.victim_cookie),
            ({"watchlist": ["BTC"]}, None),
            ({}, None),
        ):
            headers = {"Cookie": cookie} if cookie else None
            _, _, raw = harness.http(self.srv.base + "/api/watchlist", "POST", payload,
                                     headers=headers)
            text = raw.decode("utf-8", "replace")
            for field in SENSITIVE:
                self.assertNotIn(field, text, f"{field} 가 응답에 노출됐다: {text[:200]}")

    def test_signup_response_is_whitelisted(self) -> None:
        phone = "010-9000-3333"
        _, _, raw = harness.http(self.srv.base + "/api/auth/send-sms-otp", "POST",
                                 {"phone": phone, "purpose": "signup"})
        code = harness.json_body(raw)["preview_code"]
        harness.http(self.srv.base + "/api/auth/verify-sms-otp", "POST", {"phone": phone, "code": code})
        status, _, raw = harness.http(self.srv.base + "/api/signup", "POST",
                                      {"phone": phone, "name": "가입자", "password": "signup-test-pass",
                                       "email": f"u{phone[-4:]}@example.com", "marketing_agreed": True})
        self.assertEqual(status, 201)
        body = harness.json_body(raw)
        self.assertIn("user", body)
        text = raw.decode("utf-8", "replace")
        for field in SENSITIVE:
            self.assertNotIn(field, text, f"가입 응답에 {field} 노출")
        self.assertEqual(body["user"].get("phone"), phone)
        self.assertEqual(body["user"].get("watchlist"), [])

    def test_phone_enumeration_is_rate_limited(self) -> None:
        codes = []
        for i in range(40):
            status, _, _ = harness.http(
                self.srv.base + f"/api/me?phone=010-8{i:03d}-0000")
            codes.append(status)
        self.assertIn(429, codes, "번호 가입 여부 무제한 조회(회원 열거)가 막히지 않는다")


if __name__ == "__main__":
    unittest.main(verbosity=2)

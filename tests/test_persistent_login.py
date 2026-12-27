"""v103 — 특정 번호 장기 로그인 유지(환경변수 허용 목록) 회귀 테스트.

이 파일이 지키는 계약
  1) `PERSISTENT_LOGIN_PHONES` 에 든 번호만 로그인·가입·비밀번호 재설정 시
     `PERSISTENT_LOGIN_TTL`(기본 10년) 토큰 + 400일 쿠키(HttpOnly · SameSite=Lax · Path=/).
  2) 일반 번호는 기존 그대로 `MEMBER_SESSION_TTL`(30일) 토큰 + 30일 쿠키 Max-Age — 동작 변화 0.
  3) 번호 정규화: 010-0000-1111 · 01000001111 · +82 10-0000-1111 은 같은 번호로 맞춰진다.
  4) 슬라이딩 갱신: 허용 번호가 24시간 넘게 지난 세션으로 `/api/auth/me`(=/api/me)를 부르면
     토큰·쿠키를 새로 내려주고, 같은 날 다시 불러도 Set-Cookie 가 쏟아지지 않는다(24시간에 1번).
     일반 번호에게는 Set-Cookie 를 내려주지 않는다.
  5) 명시적 로그아웃(POST /api/auth/logout · /api/logout)은 허용 번호라도 Max-Age=0 으로 지운다.
  6) `PERSISTENT_LOGIN_PHONES` 가 비었거나 없으면 아무에게도 적용되지 않는다.

주의: 이 저장소는 PUBLIC 이다. 테스트에는 가짜 번호(010-0000-XXXX)만 쓴다.

실행:
    python3 -m pytest tests/test_persistent_login.py -q      (레포 루트에서)
"""
from __future__ import annotations

import hashlib
import hmac
import os
import subprocess
import sys
import time
import unittest
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tests" / "security") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests" / "security"))

import config  # noqa: E402
import db  # noqa: E402
import harness  # noqa: E402
import server  # noqa: E402

SECRET = "security-test-secret-0123456789abcdef"   # harness.start_server 가 넣는 값
PASSWORD = "persistent-login-test-pw"

# 가짜 번호만 — 실제 번호 금지
ALLOW_DASH = "010-0000-1111"      # 허용 목록에 숫자만으로 적혀 있어도 매칭돼야 한다
ALLOW_INTL = "010-0000-2222"      # 허용 목록에 +82 형식으로 적혀 있어도 매칭돼야 한다
NORMAL = "010-0000-3333"          # 허용 목록 밖 — 기존 30일 그대로
ALLOWLIST_ENV = "01000001111, +82 10-0000-2222"

MEMBER_TTL = server.MEMBER_SESSION_TTL               # 30일
PERSISTENT_TTL = 3650 * 86400                        # 10년
COOKIE_MAX_AGE = 400 * 86400                         # 400일


def _token(uid: int, expires: int) -> str:
    """서버와 같은 v1 토큰 형식으로 서명한다(슬라이딩 갱신용 '오래된 토큰' 제작)."""
    payload = f"{uid}.{expires}"
    sig = hmac.new(SECRET.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:40]
    return f"v1.{payload}.{sig}"


def _cookie_token(set_cookie: str) -> str:
    return (set_cookie or "").split(";")[0].split("=", 1)[1] if "=" in (set_cookie or "") else ""


def _expires_of(token: str) -> int:
    return int(token.split(".")[2])


def _cookie_attr(set_cookie: str, name: str) -> str:
    for part in (set_cookie or "").split(";"):
        key, _, value = part.strip().partition("=")
        if key.lower() == name.lower():
            return value
    return ""


@contextmanager
def _point_db(path: Path):
    """테스트 프로세스의 db 모듈이 임시 서버와 같은 SQLite 파일을 보게 한다."""
    old = config.DB_PATH
    config.DB_PATH = path
    try:
        yield
    finally:
        config.DB_PATH = old


def _make_member(db_path: Path, phone: str) -> int:
    with _point_db(db_path):
        with db.session() as conn:
            user = db.upsert_user(conn, email=None, provider="phone", phone=phone,
                                  phone_verified=True, marketing_agreed=True)
            db.set_user_password(conn, phone, PASSWORD)
    return int(user["id"])


def _login(base: str, phone: str, password: str = PASSWORD):
    status, headers, raw = harness.http(base + "/api/login", "POST",
                                        {"phone": phone, "password": password})
    return status, harness.json_body(raw), headers.get("Set-Cookie") or ""


def _me(base: str, path: str, token: str):
    status, headers, raw = harness.http(base + path, "GET",
                                        headers={"Cookie": f"claredex_member_session={token}"})
    return status, harness.json_body(raw), headers.get("Set-Cookie") or ""


class _ServerCase(unittest.TestCase):
    extra_env: dict = {"PERSISTENT_LOGIN_PHONES": ALLOWLIST_ENV}

    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = harness.start_server(extra_env=dict(cls.extra_env), capture_output=True)
        cls.base = cls.srv.base
        cls.db_path = cls.srv.workdir / "claredex.db"
        cls.allow_id = _make_member(cls.db_path, ALLOW_DASH)
        cls.allow_intl_id = _make_member(cls.db_path, ALLOW_INTL)
        cls.normal_id = _make_member(cls.db_path, NORMAL)

    @classmethod
    def tearDownClass(cls) -> None:
        srv = getattr(cls, "srv", None)
        if srv is not None:
            srv.stop()


class PersistentLoginIssueTest(_ServerCase):
    """로그인 응답의 토큰 TTL·쿠키 Max-Age."""

    def test_allowlisted_login_gets_persistent_token_and_cookie(self) -> None:
        for phone in (ALLOW_DASH, ALLOW_INTL):
            status, data, cookie = _login(self.base, phone)
            self.assertEqual(status, 200, data)
            self.assertTrue(data.get("ok"), data)
            self.assertEqual(data["session"]["days"], 3650)
            self.assertIn("claredex_member_session=", cookie)
            self.assertEqual(_cookie_attr(cookie, "Max-Age"), str(COOKIE_MAX_AGE))
            self.assertIn("HttpOnly", cookie)
            self.assertIn("SameSite=Lax", cookie)
            self.assertEqual(_cookie_attr(cookie, "Path"), "/")
            expires = _expires_of(_cookie_token(cookie))
            self.assertAlmostEqual(expires, int(time.time()) + PERSISTENT_TTL, delta=180)

    def test_normal_login_keeps_standard_ttl_and_cookie(self) -> None:
        status, data, cookie = _login(self.base, NORMAL)
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("ok"), data)
        self.assertEqual(data["session"]["days"], 30)
        self.assertEqual(_cookie_attr(cookie, "Max-Age"), str(MEMBER_TTL))
        expires = _expires_of(_cookie_token(cookie))
        self.assertAlmostEqual(expires, int(time.time()) + MEMBER_TTL, delta=180)

    def test_phone_normalization_variants_match_identically(self) -> None:
        variants = ["010-0000-1111", "01000001111", "+82 10-0000-1111", "+821000001111"]
        digits = {config.normalize_phone_digits(v) for v in variants}
        self.assertEqual(digits, {"01000001111"})
        parsed = config.parse_persistent_login_phones(ALLOWLIST_ENV)
        self.assertEqual(parsed, frozenset({"01000001111", "01000002222"}))
        saved = config.PERSISTENT_LOGIN_PHONES
        try:
            config.PERSISTENT_LOGIN_PHONES = parsed
            for v in variants:
                self.assertTrue(server.is_persistent_login_user({"phone": v}), v)
                ttl, age = server.member_session_ttl_for({"phone": v})
                self.assertEqual((ttl, age), (PERSISTENT_TTL, COOKIE_MAX_AGE))
            self.assertFalse(server.is_persistent_login_user({"phone": NORMAL}))
            ttl, age = server.member_session_ttl_for({"phone": NORMAL})
            self.assertEqual((ttl, age), (MEMBER_TTL, MEMBER_TTL))
        finally:
            config.PERSISTENT_LOGIN_PHONES = saved


class SlidingRenewalTest(_ServerCase):
    """/api/auth/me · /api/me 에서 허용 번호만 슬라이딩 갱신."""

    def test_allowlisted_old_session_renews_on_auth_me(self) -> None:
        now = int(time.time())
        old_expires = now + PERSISTENT_TTL - 25 * 3600   # 25시간 전 발급
        status, data, cookie = _me(self.base, "/api/auth/me", _token(self.allow_id, old_expires))
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("signed_in"), data)
        self.assertEqual(data.get("session_days"), 3650)
        self.assertIn("claredex_member_session=", cookie)
        self.assertEqual(_cookie_attr(cookie, "Max-Age"), str(COOKIE_MAX_AGE))
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        renewed = _cookie_token(cookie)
        new_expires = _expires_of(renewed)
        self.assertGreater(new_expires, old_expires + 20 * 3600)
        self.assertAlmostEqual(new_expires, now + PERSISTENT_TTL, delta=180)

        # 바로 다시 불러도(24시간 안) Set-Cookie 가 또 나가지 않는다.
        status2, data2, cookie2 = _me(self.base, "/api/auth/me", renewed)
        self.assertEqual(status2, 200, data2)
        self.assertTrue(data2.get("signed_in"), data2)
        self.assertEqual(cookie2, "")

    def test_allowlisted_old_session_renews_on_api_me_alias(self) -> None:
        now = int(time.time())
        old_expires = now + PERSISTENT_TTL - 30 * 3600
        status, data, cookie = _me(self.base, "/api/me", _token(self.allow_id, old_expires))
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("signed_in"), data)
        self.assertIn("claredex_member_session=", cookie)
        self.assertEqual(_cookie_attr(cookie, "Max-Age"), str(COOKIE_MAX_AGE))

    def test_legacy_30day_token_of_allowlisted_user_upgrades(self) -> None:
        now = int(time.time())
        legacy = _token(self.allow_id, now + MEMBER_TTL - 3600)   # 기존 30일 토큰
        status, data, cookie = _me(self.base, "/api/auth/me", legacy)
        self.assertEqual(status, 200, data)
        self.assertIn("claredex_member_session=", cookie)
        self.assertEqual(_cookie_attr(cookie, "Max-Age"), str(COOKIE_MAX_AGE))
        self.assertAlmostEqual(_expires_of(_cookie_token(cookie)), now + PERSISTENT_TTL, delta=180)

    def test_normal_user_never_renews_and_keeps_30_day_token(self) -> None:
        now = int(time.time())
        # 5일 전 발급된 일반 30일 토큰 — 남은 기간이 30일의 80% 미만이어도 갱신하지 않는다.
        old = _token(self.normal_id, now + MEMBER_TTL - 5 * 86400)
        status, data, cookie = _me(self.base, "/api/auth/me", old)
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("signed_in"), data)
        self.assertEqual(data.get("session_days"), 30)
        self.assertEqual(cookie, "")

        status2, data2, cookie2 = _me(self.base, "/api/me", old)
        self.assertEqual(status2, 200, data2)
        self.assertEqual(cookie2, "")

    def test_fresh_allowlisted_token_does_not_spam_set_cookie(self) -> None:
        status, data, login_cookie = _login(self.base, ALLOW_DASH)
        self.assertEqual(status, 200, data)
        status2, data2, cookie2 = _me(self.base, "/api/auth/me", _cookie_token(login_cookie))
        self.assertEqual(status2, 200, data2)
        self.assertTrue(data2.get("signed_in"), data2)
        self.assertEqual(cookie2, "")


class LogoutAndEmptyAllowlistTest(_ServerCase):
    def test_logout_clears_cookie_even_for_allowlisted_user(self) -> None:
        now = int(time.time())
        token = _token(self.allow_id, now + PERSISTENT_TTL)
        for path in ("/api/auth/logout", "/api/logout"):
            status, headers, raw = harness.http(
                self.base + path, "POST", {},
                headers={"Cookie": f"claredex_member_session={token}"},
            )
            data = harness.json_body(raw)
            self.assertEqual(status, 200, data)
            cookie = headers.get("Set-Cookie") or ""
            self.assertTrue(cookie.startswith("claredex_member_session=;"), cookie)
            self.assertEqual(_cookie_attr(cookie, "Max-Age"), "0")
            self.assertIn("HttpOnly", cookie)


class EmptyAllowlistTest(_ServerCase):
    """PERSISTENT_LOGIN_PHONES 가 비어 있으면 아무에게도 적용되지 않는다."""

    extra_env = {"PERSISTENT_LOGIN_PHONES": ""}

    def test_empty_allowlist_disables_persistent_login_for_everyone(self) -> None:
        saved = config.PERSISTENT_LOGIN_PHONES
        try:
            config.PERSISTENT_LOGIN_PHONES = config.parse_persistent_login_phones("")
            self.assertFalse(server.is_persistent_login_user({"phone": ALLOW_DASH}))
            self.assertEqual(server.member_session_ttl_for({"phone": ALLOW_DASH}), (MEMBER_TTL, MEMBER_TTL))
        finally:
            config.PERSISTENT_LOGIN_PHONES = saved

        status, data, cookie = _login(self.base, ALLOW_DASH)
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("ok"), data)
        self.assertEqual(data["session"]["days"], 30)
        self.assertEqual(_cookie_attr(cookie, "Max-Age"), str(MEMBER_TTL))

        now = int(time.time())
        status2, data2, cookie2 = _me(self.base, "/api/auth/me",
                                      _token(self.allow_id, now + PERSISTENT_TTL - 48 * 3600))
        self.assertEqual(status2, 200, data2)
        self.assertEqual(data2.get("session_days"), 30)
        self.assertEqual(cookie2, "")


class ConfigEnvTest(unittest.TestCase):
    """환경변수 기본값 · 상한 · 빈 값."""

    def _run(self, extra: dict) -> str:
        env = {k: v for k, v in os.environ.items() if not k.startswith("PERSISTENT_LOGIN")}
        env.update(extra)
        code = (
            "import config;"
            "print(config.PERSISTENT_LOGIN_TTL, config.PERSISTENT_LOGIN_COOKIE_MAX_AGE,"
            " config.PERSISTENT_LOGIN_DAYS, len(config.PERSISTENT_LOGIN_PHONES))"
        )
        return subprocess.check_output([sys.executable, "-c", code], cwd=str(ROOT),
                                       env=env, text=True).strip()

    def test_defaults_when_unset(self) -> None:
        self.assertEqual(self._run({}), f"{PERSISTENT_TTL} {COOKIE_MAX_AGE} 3650 0")

    def test_allowlist_parsed_from_env(self) -> None:
        out = self._run({"PERSISTENT_LOGIN_PHONES": ALLOWLIST_ENV})
        self.assertTrue(out.endswith(" 2"), out)

    def test_values_are_clamped_safely(self) -> None:
        out = self._run({"PERSISTENT_LOGIN_DAYS": "999999",
                         "PERSISTENT_LOGIN_COOKIE_MAX_AGE": "9999999999"})
        self.assertEqual(out.split()[:2], [str(36500 * 86400), str(400 * 86400)])
        out2 = self._run({"PERSISTENT_LOGIN_DAYS": "not-a-number",
                          "PERSISTENT_LOGIN_COOKIE_MAX_AGE": "0"})
        self.assertEqual(out2.split()[0], str(PERSISTENT_TTL))
        self.assertEqual(out2.split()[1], "86400")   # 쿠키는 최소 하루

    def test_env_example_documents_blank_variable(self) -> None:
        text = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^PERSISTENT_LOGIN_PHONES=\s*$")
        # 실제 번호처럼 보이는 값이 예시 파일에 들어 있지 않다(빈 값만 문서화).
        line = next(l for l in text.splitlines() if l.startswith("PERSISTENT_LOGIN_PHONES="))
        self.assertEqual(line.strip(), "PERSISTENT_LOGIN_PHONES=")


if __name__ == "__main__":
    unittest.main()

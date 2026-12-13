"""v72 — 가입 비밀번호 계약의 변천(→ v79) · 로그인은 번호 + 비밀번호 전용 · 문자 인증은 가입·재설정만.

배경(2026-12-07): 사용자 지시 — "인증번호 다시 받으면 솔라피에서 돈이 계속 나가잖아.
가입할 때만 인증번호 받아서 확인하게 해주고, 그 이후 로그인은 비밀번호도 필수로 진행하게 해서
해당 비밀번호로 로그인하게 해 줘."

2026-12-09 v79 갱신: 광고 유입 이탈을 막기 위해 **가입은 번호 + 인증번호 6자리로 끝난다**(비밀번호 단계 제거).
비밀번호 없는 가입은 v79 테스트(tests/test_v79_signup_friction.py)가 맡고, 이 파일은 아래 계약을 지킨다.

이 파일이 지키는 계약
  1) POST /api/signup: 인증번호(OTP) 확인은 **필수** — 확인 없이는 403 verification_required.
     비밀번호는 보낸 경우에만 저장(길이 검증)하고, 이미 비밀번호가 있는 회원의 설정 저장은 비밀번호를 다시 받지 않는다.
  2) POST /api/login: 번호 + 비밀번호만(비밀번호 입력 없이 가입한 회원은 409 password_not_set → 재설정 안내).
  3) POST /api/auth/send-sms-otp(+ /api/auth/send-otp): purpose=signup|reset 만 문자를 보낸다.
     purpose=login 은 솔라피 발송 전에 400 password_login_required 로 막는다(문자 비용 0원).
  4) 비밀번호 분실·미설정: 문자 인증 1회 후 /api/password-reset 으로 새 비밀번호 → 그 비밀번호로 로그인.
  5) 화면: signup.html 에는 비밀번호 입력단계가 없고, 인증 직후 자동 가입 → stepSetup. index.html 로그인 모달은
     비밀번호 필수이며 OTP 로그인 경로가 없다.
  6) 에셋 버전 ?v=20261214v94.

실행:
    python3 -m pytest tests/test_v72_password_required.py -q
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
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
os.environ.setdefault("CLAREDEX_ALLOW_PREVIEW_CODE", "1")  # 테스트: 발송 채널 미설정 시에만
import db  # noqa: E402

PHONE_LIKE = "010-8888-%"
SHOT_DIR = ROOT.parent / "downloads" / "claredex-v72"
_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _prepare_ld_path() -> None:
    extra = [p for p in _LIB_CANDIDATES if Path(p).is_dir()]
    if not extra:
        return
    cur = os.environ.get("LD_LIBRARY_PATH") or ""
    os.environ["LD_LIBRARY_PATH"] = ":".join(extra + ([cur] if cur else []))


def _call(base: str, path: str, body: dict | None = None) -> tuple[int, dict, str]:
    """JSON POST/GET — 상태·본문·Set-Cookie(첫 값)를 돌려준다."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers,
                                 method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read() or b"{}"), resp.headers.get("Set-Cookie") or ""
    except urllib.error.HTTPError as exc:
        raw = exc.read() or b"{}"
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = {"raw": raw.decode("utf-8", "replace")}
        return exc.code, parsed, exc.headers.get("Set-Cookie") or ""


def _cleanup() -> None:
    try:
        with db.session() as conn:
            conn.execute("DELETE FROM users WHERE phone LIKE ?", (PHONE_LIKE,))
            conn.execute("DELETE FROM alert_rules WHERE phone LIKE ?", (PHONE_LIKE,))
            conn.execute("DELETE FROM auth_otp WHERE target LIKE ?", (PHONE_LIKE,))
            conn.execute("DELETE FROM phone_auth_state WHERE phone LIKE ?", (PHONE_LIKE,))
            conn.commit()
    except Exception:  # noqa: BLE001 — 테이블이 다른 이름이어도 검사는 계속한다
        pass


class _ServerCase(unittest.TestCase):
    """검증용 서버를 띄우고, 010-8888-* 번호의 회원·인증 기록을 정리한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, ADMIN_PASSWORD="v72-test-password", CLAREDEX_EVENT_REMINDERS="0", CLAREDEX_ALERT_OPS="0",
                   CLAREDEX_STATS_FETCH="0")
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(160):
            if cls.proc.poll() is not None:
                break
            try:
                urllib.request.urlopen(cls.base + "/api/health", timeout=1.5)
                cls.ready = True
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)

    @classmethod
    def tearDownClass(cls) -> None:
        proc = getattr(cls, "proc", None)
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                proc.kill()
        _cleanup()

    def setUp(self) -> None:
        if not getattr(self, "ready", False):
            self.skipTest("검증용 서버가 뜨지 않아 HTTP 확인을 건너뜁니다")

    # ---------------------------------------------------------- helpers
    def _send_code(self, phone: str, purpose: str = "signup") -> str:
        status, data, _ = _call(self.base, "/api/auth/send-sms-otp", {"phone": phone, "purpose": purpose})
        self.assertEqual(status, 200, data)
        code = data.get("preview_code")
        if not code:
            self.skipTest("실제 문자 발송 모드 — 인증번호를 알 수 없어 건너뜁니다")
        return code

    def _verify_phone(self, phone: str, purpose: str = "signup") -> str:
        code = self._send_code(phone, purpose)
        status, data, _ = _call(self.base, "/api/auth/verify-sms-otp", {"phone": phone, "code": code})
        self.assertEqual(status, 200, data)
        self._last_code = code
        return code


class SignupPasswordRequiredApiTest(_ServerCase):
    def test_signup_without_password_completes_v79(self) -> None:
        """v79 — 비밀번호 없이(생략·빈 문자열) 가입이 끝난다(OTP 확인은 이미 마쳤다)."""
        phone = "010-8888-1001"
        self._verify_phone(phone)
        for body in ({"phone": phone, "watchlist": ["BTC"], "marketing_agreed": True},
                     {"phone": phone, "watchlist": ["BTC"], "password": "", "marketing_agreed": True}):
            status, data, cookie = _call(self.base, "/api/signup", body)
            self.assertEqual(status, 201, (body, data))
            self.assertIn("claredex_member_session", cookie)
            self.assertEqual(data.get("password_set"), False, data)
        with db.session() as conn:
            stored = db.get_user_by_phone(conn, phone)
        self.assertIsNotNone(stored, "비밀번호 없이도 회원이 만들어져야 한다")
        self.assertFalse(db.user_has_password(stored))

    def test_signup_without_otp_is_still_rejected(self) -> None:
        status, data, _ = _call(self.base, "/api/signup",
                                {"phone": "010-8888-1009", "watchlist": ["BTC"]})
        self.assertEqual(status, 403, data)
        self.assertEqual(data.get("code"), "verification_required")
        with db.session() as conn:
            self.assertIsNone(db.get_user_by_phone(conn, "010-8888-1009"))

    def test_signup_with_short_password_is_rejected(self) -> None:
        phone = "010-8888-1002"
        self._verify_phone(phone)
        status, data, _ = _call(self.base, "/api/signup",
                                {"phone": phone, "watchlist": ["BTC"], "password": "123"})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "invalid_password", data)
        with db.session() as conn:
            self.assertIsNone(db.get_user_by_phone(conn, phone))

    def test_signup_with_password_then_login_without_sms(self) -> None:
        phone = "010-8888-1003"
        password = "v72-signup-pass"
        self._verify_phone(phone)
        status, data, cookie = _call(self.base, "/api/signup",
                                     {"phone": phone, "name": "비번필수", "password": password,
                                      "watchlist": ["BTC"], "marketing_agreed": True})
        self.assertEqual(status, 201, data)
        self.assertIn("claredex_member_session", cookie)
        with db.session() as conn:
            stored = db.get_user_by_phone(conn, phone)
            self.assertTrue(db.user_has_password(stored))
            self.assertNotIn(password, str(stored.get("password_hash")))
        status, data, cookie = _call(self.base, "/api/login", {"phone": phone, "password": password})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["member"]["name"], "비번필수")
        self.assertEqual(data["session"]["days"], 30)
        status, data, _ = _call(self.base, "/api/login", {"phone": phone, "password": "wrong-pass"})
        self.assertEqual(status, 401, data)
        self.assertEqual(data.get("code"), "bad_password")
        status, data, _ = _call(self.base, "/api/login", {"phone": phone, "password": ""})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "password_required")

    def test_member_setup_save_keeps_password_without_resending_it(self) -> None:
        """가입 완료 뒤 2단계 설정 저장(/api/signup 재호출)은 비밀번호를 다시 받지 않는다."""
        phone = "010-8888-1004"
        password = "v72-setup-pass"
        self._verify_phone(phone)
        status, data, _ = _call(self.base, "/api/signup",
                                {"phone": phone, "password": password, "watchlist": ["BTC"],
                                 "marketing_agreed": True})
        self.assertEqual(status, 201, data)
        status, data, _ = _call(self.base, "/api/signup", {"phone": phone, "watchlist": ["ETH", "NVDA"]})
        self.assertEqual(status, 201, data)
        self.assertEqual(data["user"]["watchlist"], ["ETH", "NVDA"])
        status, data, _ = _call(self.base, "/api/login", {"phone": phone, "password": password})
        self.assertEqual(status, 200, "설정 저장이 기존 비밀번호를 지우면 안 된다")


class OtpPurposeTest(_ServerCase):
    def test_login_purpose_is_blocked_before_any_sms(self) -> None:
        phone = "010-8888-2001"
        status, data, _ = _call(self.base, "/api/auth/send-sms-otp", {"phone": phone, "purpose": "login"})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "password_login_required", data)
        self.assertIn("비밀번호", data.get("error", ""))
        self.assertNotIn("preview_code", data)
        with db.session() as conn:
            row = conn.execute("SELECT id FROM auth_otp WHERE target = ?", (phone,)).fetchone()
        self.assertIsNone(row, "로그인 목적 요청으로 문자 인증번호가 발급되면 안 된다")

    def test_send_otp_alias_is_blocked_too(self) -> None:
        status, data, _ = _call(self.base, "/api/auth/send-otp",
                                {"phone": "010-8888-2002", "purpose": "login"})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "password_login_required")

    def test_signup_and_reset_purposes_are_allowed(self) -> None:
        for purpose, phone in (("signup", "010-8888-2003"), ("reset", "010-8888-2004")):
            status, data, _ = _call(self.base, "/api/auth/send-sms-otp",
                                    {"phone": phone, "purpose": purpose})
            self.assertEqual(status, 200, (purpose, data))
            self.assertEqual(data.get("purpose"), purpose)
            self.assertTrue(data.get("ok"))

    def test_unknown_purpose_is_rejected(self) -> None:
        status, data, _ = _call(self.base, "/api/auth/send-sms-otp",
                                {"phone": "010-8888-2005", "purpose": "marketing"})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "invalid_purpose")
        with db.session() as conn:
            row = conn.execute("SELECT id FROM auth_otp WHERE target = ?",
                               ("010-8888-2005",)).fetchone()
        self.assertIsNone(row)


class PasswordResetTest(_ServerCase):
    def test_legacy_member_without_password_resets_once_then_logs_in(self) -> None:
        phone = "010-8888-3001"
        with db.session() as conn:
            db.upsert_user(conn, email=None, name="구회원", provider="phone", watchlist=["BTC"],
                           phone=phone, phone_verified=True)
        status, data, _ = _call(self.base, "/api/login", {"phone": phone, "password": "anything"})
        self.assertEqual(status, 409, data)
        self.assertEqual(data.get("code"), "password_not_set")
        self.assertTrue(str(data.get("reset_url") or "").startswith("/signup"))

        # /api/password-reset 은 코드를 직접 검증한다 — 먼저 verify 하지 않는다.
        code = self._send_code(phone, purpose="reset")
        status, data, cookie = _call(self.base, "/api/password-reset",
                                     {"phone": phone, "code": code, "new_password": "reset-v72-pass"})
        self.assertEqual(status, 200, data)
        self.assertIn("claredex_member_session", cookie)
        status, data, _ = _call(self.base, "/api/login", {"phone": phone, "password": "reset-v72-pass"})
        self.assertEqual(status, 200, data)

    def test_reset_requires_sms_code(self) -> None:
        phone = "010-8888-3002"
        with db.session() as conn:
            db.upsert_user(conn, email=None, name="재설정대기", provider="phone", watchlist=["BTC"],
                           phone=phone, phone_verified=True)
            db.set_user_password(conn, phone, "old-pass-3002")
        status, data, _ = _call(self.base, "/api/password-reset",
                                {"phone": phone, "code": "000000", "new_password": "new-pass-3002"})
        self.assertIn(status, (400, 429), data)
        status, data, _ = _call(self.base, "/api/login", {"phone": phone, "password": "old-pass-3002"})
        self.assertEqual(status, 200, "잘못된 인증번호로는 비밀번호가 바뀌지 않아야 한다")


class SignupPasswordMarkupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        cls.index = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")

    def test_password_step_is_gone_from_signup(self) -> None:
        """v79 — 가입 화면에는 비밀번호 단계가 없다(번호 + 6자리 인증으로 끝)."""
        phone_at = self.html.find('id="phone"')
        setup_at = self.html.find('id="stepSetup"')
        self.assertTrue(0 < phone_at < setup_at)
        for gone in ('id="pwWrap"', 'id="password"', "showPasswordStep",
                     "로그인 비밀번호 <span class=\"req-tag\">필수</span>"):
            self.assertNotIn(gone, self.html, gone)

    def test_optional_password_copy_is_gone(self) -> None:
        for bad in ("나중에 설정 · 선택", "비워 두면 인증번호로 로그인", "비밀번호는 선택",
                    "비워 두면 이 기기에서 30일"):
            self.assertNotIn(bad, self.html, bad)

    def test_signup_completes_right_after_otp_without_password(self) -> None:
        self.assertNotIn("PASSWORD_MIN", self.html)
        self.assertNotIn('d.code === "password_required"', self.html)
        self.assertIn("await doSignup();", self.html)
        self.assertIn('purpose: "signup"', self.html)
        self.assertNotIn("password: password", self.html)

    def test_login_modal_is_password_only(self) -> None:
        self.assertIn('id="loginPassword"', self.index)
        self.assertIn('placeholder="비밀번호"', self.index)
        self.assertIn("비밀번호를 입력해 주세요.", self.index)
        # 로그인 창에는 인증번호 로그인 버튼·경로가 없다 (재설정 창만 문자 1회)
        self.assertNotIn("loginSendOtp", self.index)
        self.assertNotIn("인증번호로 로그인", self.index)
        self.assertIn('purpose: "reset"', self.index)
        login_pane = self.index[self.index.find('id="loginPane"'):self.index.find('id="resetPane"')]
        self.assertNotIn("send-sms-otp", login_pane, "로그인 창에서 문자를 보내면 안 된다")
        # 문자 발송 호출은 index.html 전체에서 비밀번호 재설정 한 곳뿐이다
        self.assertEqual(self.index.count("/api/auth/send-sms-otp"), 1)
        self.assertIn('postJSON("/api/auth/send-sms-otp", { phone, purpose: "reset" })', self.index)

    def test_assets_bumped_to_v72(self) -> None:
        for name in ("index.html", "signup.html", "briefing.html", "post.html"):
            text = (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
            self.assertNotIn("20261207v71", text, name)
        self.assertIn("style.css?v=20261214v94", self.html)
        self.assertIn("app.js?v=20261214v94", self.index)


class SignupPasswordBrowserTest(_ServerCase):
    """Playwright 실측 — 첫 화면 0스크롤 유지 · 인증 후 비밀번호 필수 · 로그인 모달 비밀번호만."""

    VIEWPORTS = {"mobile": (390, 844), "desktop": (1440, 900)}

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        if not getattr(cls, "ready", False):
            return
        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:  # noqa: BLE001
            return
        _prepare_ld_path()
        cls._pw = sync_playwright().start()
        try:
            cls.browser = cls._pw.chromium.launch()
        except Exception:  # noqa: BLE001
            cls._pw.stop()
            cls.browser = None

    @classmethod
    def tearDownClass(cls) -> None:
        for attr, closer in (("browser", "close"), ("_pw", "stop")):
            obj = getattr(cls, attr, None)
            if obj is None:
                continue
            try:
                getattr(obj, closer)()
            except Exception:  # noqa: BLE001
                pass
        super().tearDownClass()

    def setUp(self) -> None:
        super().setUp()
        if getattr(self, "browser", None) is None:
            self.skipTest("playwright chromium 실행 불가 — 브라우저 실측을 건너뜁니다")
        SHOT_DIR.mkdir(parents=True, exist_ok=True)

    def _context(self, width: int, height: int):
        return self.browser.new_context(viewport={"width": width, "height": height},
                                        is_mobile=width < 600, has_touch=width < 600)

    def test_signup_completes_with_otp_only(self) -> None:
        """v79 — 인증번호 6자리만 넣으면 비밀번호 단계 없이 stepSetup 으로 넘어간다."""
        ctx = self._context(390, 844)
        page = ctx.new_page()
        phone = "010-8888-7301"
        try:
            page.goto(self.base + "/signup.html", wait_until="load")
            self.assertEqual(page.evaluate("window.scrollY"), 0)
            self.assertEqual(page.locator("#pwWrap").count(), 0)
            # v93 — 번호 폼은 첫 화면에 없다. 건너뛰기로 연다.
            page.click("#diagSkipBtn")
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            page.fill("#phone", phone)
            page.check("#marketing")  # v81 — 전자책·핵심 안내 동의는 가입의 필수 조건
            page.click("#sendSmsBtn")
            page.wait_for_selector("#smsDelivery .code", timeout=15000)
            code = page.locator("#smsDelivery .code").inner_text().strip()
            self.assertRegex(code, r"^\d{6}$")
            page.fill("#smsCode", code)
            page.click("#verifySmsBtn")
            page.wait_for_selector("#stepSetup", state="visible", timeout=20000)
            self.assertTrue(page.locator("#stepPhone").is_hidden())
            self.assertEqual(page.locator("#password").count(), 0)
            page.evaluate("window.scrollTo(0, 0)")
            page.wait_for_timeout(3900)  # "비상벨이 켜졌습니다" 토스트가 사라진 뒤
            page.screenshot(path=str(SHOT_DIR / "05-signup-complete-mobile.png"))
        finally:
            ctx.close()
        with db.session() as conn:
            stored = db.get_user_by_phone(conn, phone)
        self.assertIsNotNone(stored)
        self.assertFalse(db.user_has_password(stored))

    def test_login_modal_needs_password_and_has_no_otp_path(self) -> None:
        for name, (w, h) in self.VIEWPORTS.items():
            with self.subTest(viewport=name):
                ctx = self._context(w, h)
                page = ctx.new_page()
                try:
                    page.goto(self.base + "/?login=1", wait_until="load")
                    page.wait_for_selector("#loginScrim", state="visible", timeout=15000)
                    page.wait_for_timeout(400)
                    self.assertTrue(page.locator("#loginPassword").is_visible())
                    self.assertIn("비밀번호", page.locator("#loginPane").inner_text())
                    # 로그인 창에는 인증번호 발송 버튼·입력란이 없다
                    self.assertEqual(page.locator("#loginPane button:has-text('인증번호')").count(), 0)
                    self.assertEqual(page.locator("#loginPane #loginPassword").count(), 1)
                    page.screenshot(path=str(SHOT_DIR / f"04-login-password-only-{name}.png"))
                finally:
                    ctx.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

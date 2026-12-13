"""v81 — 전자책·핵심 안내 수신 동의를 가입의 필수 조건으로.

배경(2026-12-09): 운영자가 "마케팅동의는 필수로 진행되게 해야돼 / 그래야 전화를 걸수가 있거든"이라
방향을 정했다. 가입 자체는 휴대폰 번호 + 인증번호 6자리로 그대로 끝나지만, 전자책 무료 발송과
핵심 안내(S등급 급변 요약·주간 정리·맞춤 소식) 수신 동의는 가입의 조건이 된다.

이 파일이 지키는 계약(v81)
  1) 가입 화면(STEP 1)의 동의 줄은 '전자책 발송 및 핵심 안내 수신 동의' + `필수` 표시다.
     체크하지 않으면 [인증번호 받기]가 문자를 보내지 않고, 가입(/api/signup)도 진행되지 않는다
     — 두 곳 모두 `requireMarketingConsent()` 로 막고 안내 문구를 띄운다.
  2) 서버 POST /api/signup 은 **새로 만드는 회원**의 marketing_agreed 가 true 가 아니면
     400 marketing_consent_required 로 거절한다(문자열 "false" 도 미동의로 해석).
     이미 있는 회원의 2단계 설정 저장(재호출)은 동의를 다시 요구하지 않고 기존 동의를 지우지 않는다.
  3) 동의하고 가입하면 users.marketing_agreed=1 · marketing_agreed_at 이 남고,
     어드민 회원 목록/CSV 에 '동의'로 즉시 보인다.
  4) '광고 전화 0건'처럼 수신 동의와 모순되는 문구는 가입 화면에 없다(수신 거부 약속으로 교체).
  5) 2단계 전자책 카드는 이중 동의 체크 없이 기존 1클릭 '전자책 받기 요청' 그대로다.
  6) 에셋 버전은 ?v=20261214v94.

실행:
    python3 -m pytest tests/test_v81_marketing_required.py -q
"""
from __future__ import annotations

import json
import os
import socket
import sqlite3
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

PHONE_LIKE = "010-8110-%"
SHOT_DIR = ROOT.parent / "downloads" / "claredex-v81"
ASSET_VERSION = "20261214v94"
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S911N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36")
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


def _call(base: str, path: str, body: dict | None = None,
          headers: dict | None = None) -> tuple[int, dict, str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Accept": "application/json", **(headers or {})}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=hdrs,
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
    except Exception:  # noqa: BLE001
        pass


def _row(phone: str) -> dict | None:
    with db.session() as conn:
        user = db.get_user_by_phone(conn, phone)
    return dict(user) if user else None


class _ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, ADMIN_PASSWORD="v81-test-password", CLAREDEX_EVENT_REMINDERS="0",
                   CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0")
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
        _cleanup()

    def _verify_phone(self, phone: str) -> None:
        status, data, _ = _call(self.base, "/api/auth/send-sms-otp",
                                {"phone": phone, "purpose": "signup"})
        self.assertEqual(status, 200, data)
        code = data.get("preview_code")
        if not code:
            self.skipTest("실제 문자 발송 모드 — 인증번호를 알 수 없어 건너뜁니다")
        status, data, _ = _call(self.base, "/api/auth/verify-sms-otp", {"phone": phone, "code": code})
        self.assertEqual(status, 200, data)


# ------------------------------------------------------------------ 1) 화면 계약
class SignupMarkupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        cls.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
        cls.index = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")

    def test_consent_row_is_required_with_soft_benefit_copy(self) -> None:
        self.assertIn("전자책 발송 및 핵심 안내 수신 동의", self.html)
        self.assertIn('<span class="consent-req">필수</span>', self.html)
        # v85 — 장황한 혜택 부연 줄은 화면에서 걷어냈다(상세는 [보기] 모달). 필수성은 ‘필수’ 표기와 가드가 지킨다.
        self.assertNotIn("consent-why", self.html)
        self.assertIn("전자책·핵심 안내를 받기 위한 필수 동의입니다", self.html)
        self.assertNotIn("마케팅 활용 동의 <span class=\"consent-opt\">선택</span>", self.html)
        self.assertIn(".consent-req {", self.css)

    def test_no_ad_call_promise_left(self) -> None:
        for text, name in ((self.html, "signup.html"), (self.index, "index.html")):
            self.assertNotIn("광고 전화", text, name)
        self.assertIn("내 종목 S등급 공시·급변동 발생 시 기사보다 먼저 알림 · 언제든 수신 해제", self.html)
        self.assertIn("받기로 하신 안내만 발송 · 앱 설치 없이 웹 푸시 · 언제든 수신 거부", self.html)

    def test_send_and_signup_are_blocked_before_consent(self) -> None:
        self.assertIn("function marketingOk()", self.html)
        self.assertIn("function requireMarketingConsent()", self.html)
        self.assertIn("#marketingErr", self.html)
        send_at = self.html.find('$("#sendSmsBtn").addEventListener')
        guard_at = self.html.find("if (!marketingOk()) { requireMarketingConsent(); return; }", send_at)
        send_call = self.html.find('apiCall("/api/auth/send-sms-otp"', send_at)
        self.assertGreater(send_at, 0)
        self.assertGreater(guard_at, send_at, "인증번호 받기 앞에 동의 가드가 있어야 한다")
        self.assertGreater(send_call, guard_at, "가드보다 문자 발송 요청이 먼저 나가면 안 된다")

        do_at = self.html.find("async function doSignup()")
        do_guard = self.html.find("if (!marketingOk()) { requireMarketingConsent(); return; }", do_at)
        do_post = self.html.find('apiCall("/api/signup"', do_at)
        self.assertGreater(do_guard, do_at, "doSignup 첫머리에 동의 가드가 있어야 한다")
        self.assertGreater(do_post, do_guard)
        self.assertIn('d.code === "marketing_consent_required"', self.html)

    def test_consent_modal_matches_the_screen(self) -> None:
        self.assertNotIn("동의는 선택 사항입니다", self.html)
        self.assertNotIn("본 동의는 <b>선택 사항</b>", self.html)
        self.assertIn("전자책·핵심 안내를 받기 위한 필수 동의입니다", self.html)
        self.assertIn("동의하지 않으시면 클레어덱스 회원 가입과 전자책 신청을 진행하실 수 없습니다", self.html)
        self.assertIn("철회하시면 광고성 정보 전송만 즉시 중단되며", self.html)
        # 야간 광고성 정보 전송 제한은 그대로 남아 있어야 한다(문구 정리와 무관한 약속)
        self.assertIn("오전 9시 이전 또는 오후 9시 이후에는 사전 동의 없이 광고성 알림을 보내지 않습니다", self.html)

    def test_ebook_card_keeps_single_click(self) -> None:
        self.assertIn('id="ebookCard"', self.html)
        self.assertIn("전자책 받기 요청", self.html)
        card = self.html[self.html.find('id="ebookCard"'):]
        card = card[:card.find("전자책 받기 요청")]
        self.assertNotIn('type="checkbox"', card, "2단계 전자책 카드에 이중 동의 체크를 두지 않는다")
        self.assertIn("수신에 동의하셨습니다 · 개정판이 나오면 가장 먼저 알려 드립니다.", self.html)

    def test_asset_version(self) -> None:
        self.assertIn(f"style.css?v={ASSET_VERSION}", self.html)
        self.assertIn(f"push.js?v={ASSET_VERSION}", self.html)
        self.assertNotIn("20261209v80", self.html)


# ------------------------------------------------------------------ 2) API 계약
class SignupConsentApiTest(_ServerCase):
    def test_new_signup_without_consent_is_rejected(self) -> None:
        phone = "010-8110-1001"
        self._verify_phone(phone)
        status, data, cookie = _call(self.base, "/api/signup", {"phone": phone, "watchlist": ["BTC"]})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "marketing_consent_required")
        self.assertIn("동의", data.get("error", ""))
        self.assertEqual(cookie, "")
        self.assertIsNone(_row(phone), "동의 없이 만든 회원이 남으면 안 된다")

    def test_string_false_is_treated_as_declined(self) -> None:
        phone = "010-8110-1002"
        self._verify_phone(phone)
        status, data, _ = _call(self.base, "/api/signup",
                                {"phone": phone, "watchlist": ["BTC"], "marketing_agreed": "false"})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "marketing_consent_required")
        status, data, _ = _call(self.base, "/api/signup",
                                {"phone": phone, "watchlist": ["BTC"], "marketing_agreed": "0"})
        self.assertEqual(status, 400, data)
        self.assertIsNone(_row(phone))

    def test_consent_then_signup_saves_flag_and_time(self) -> None:
        phone = "010-8110-1003"
        self._verify_phone(phone)
        status, data, cookie = _call(self.base, "/api/signup",
                                     {"phone": phone, "name": "동의회원", "watchlist": ["BTC"],
                                      "marketing_agreed": True})
        self.assertEqual(status, 201, data)
        self.assertIn("claredex_member_session", cookie)
        self.assertTrue((data.get("user") or {}).get("marketing_agreed"))
        row = _row(phone)
        self.assertIsNotNone(row)
        self.assertEqual(int(row["marketing_agreed"]), 1)
        self.assertTrue(row.get("marketing_agreed_at"))

    def test_setup_save_does_not_require_consent_again(self) -> None:
        """가입 뒤 2단계 설정 저장(관심자산 변경)은 동의를 다시 요구하지 않고, 동의 이력도 지우지 않는다."""
        phone = "010-8110-1004"
        self._verify_phone(phone)
        status, data, _ = _call(self.base, "/api/signup",
                                {"phone": phone, "watchlist": ["BTC"], "marketing_agreed": True})
        self.assertEqual(status, 201, data)
        status, data, _ = _call(self.base, "/api/signup", {"phone": phone, "watchlist": ["BTC", "ETH"]})
        self.assertEqual(status, 201, data)
        self.assertEqual(data["user"]["watchlist"], ["BTC", "ETH"])
        row = _row(phone)
        self.assertEqual(int(row["marketing_agreed"]), 1, "설정 저장이 동의를 지우면 안 된다")

    def test_explicit_withdrawal_still_updates_flag(self) -> None:
        """동의 후 철회(false 를 명시로 보내는 경우)는 기존 회원이므로 400 이 아니라 0 으로 반영된다."""
        phone = "010-8110-1005"
        self._verify_phone(phone)
        _call(self.base, "/api/signup", {"phone": phone, "watchlist": ["BTC"], "marketing_agreed": True})
        status, data, _ = _call(self.base, "/api/signup",
                                {"phone": phone, "watchlist": ["BTC"], "marketing_agreed": False})
        self.assertEqual(status, 201, data)
        row = _row(phone)
        self.assertEqual(int(row["marketing_agreed"]), 0)
        self.assertIsNone(row.get("marketing_agreed_at"))

    def test_other_member_cannot_be_changed(self) -> None:
        """남의 번호로 동의를 대신 켜려 해도, 그 번호의 인증을 마치지 않았으므로 403 이다."""
        victim = "010-8110-1006"
        attacker = "010-8110-1007"
        self._verify_phone(attacker)
        status, data, _ = _call(self.base, "/api/signup",
                                {"phone": victim, "watchlist": ["BTC"], "marketing_agreed": True})
        self.assertEqual(status, 403, data)
        self.assertEqual(data.get("code"), "verification_required")
        self.assertIsNone(_row(victim))

    def test_admin_lists_member_as_agreed(self) -> None:
        phone = "010-8110-1008"
        self._verify_phone(phone)
        _call(self.base, "/api/signup", {"phone": phone, "name": "동의확인", "watchlist": ["BTC"],
                                          "marketing_agreed": True})
        status, _, cookie = _call(self.base, "/api/admin/login", {"password": "v81-test-password"})
        self.assertEqual(status, 200)
        admin_cookie = cookie.split(";")[0]
        status, data, _ = _call(self.base, "/api/admin/users?q=010-8110-1008", None,
                                headers={"Cookie": admin_cookie})
        items = (data or {}).get("items") or []
        self.assertEqual(status, 200, data)
        self.assertTrue(items and bool(items[0].get("marketing_agreed")), items)
        status, _, raw = _call(self.base, "/api/admin/users?q=010-8110-1008", None,
                               headers={"Cookie": admin_cookie})
        self.assertTrue(items[0].get("marketing_agreed_at"), "동의 시각도 어드민에 보여야 한다")


# ------------------------------------------------------------------ 3) 모바일 실측
class _BrowserCase(_ServerCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        if not getattr(cls, "ready", False):
            return
        try:
            from playwright.sync_api import sync_playwright
        except Exception:  # noqa: BLE001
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

    def _mobile_page(self):
        ctx = self.browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True,
                                       has_touch=True, user_agent=ANDROID_UA)
        return ctx, ctx.new_page()

    def test_mobile_auto_checks_consent_and_completes_without_extra_clicks(self) -> None:
        """v85 — 번호가 들어오면 동의가 자동으로 켜지고, 6자리가 차면 [확인] 없이 가입까지 끝난다.

        동의를 손으로 끈 경우만 발송·가입이 막힌다(v81 가드 유지).
        """
        ctx, page = self._mobile_page()
        sms_calls: list[str] = []
        page.on("request", lambda req: sms_calls.append(req.url)
                if "/api/auth/send-sms-otp" in req.url else None)
        try:
            page.goto(self.base + "/signup.html", wait_until="domcontentloaded")
            # v93 — 번호 폼은 첫 화면에 없다. 건너뛰기로 열고 시작한다.
            page.click("#diagSkipBtn")
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            self.assertFalse(page.is_checked("#marketing"), "처음에는 체크되어 있지 않다")

            page.fill("#phone", "010-8110-2001")
            page.wait_for_timeout(150)
            self.assertTrue(page.is_checked("#marketing"),
                            "번호가 들어오는 순간 전자책·핵심 안내 동의가 자동으로 체크된다")
            page.screenshot(path=str(SHOT_DIR / "consent-autochecked-mobile.png"))

            # 손으로 끄면 그 선택을 존중한다 — 번호를 다시 고쳐도 되살리지 않고 발송을 막는다
            page.uncheck("#marketing")
            page.fill("#phone", "010-8110-2002")
            page.click("#sendSmsBtn")
            page.wait_for_timeout(400)
            self.assertEqual(sms_calls, [], "동의를 끈 채로는 문자 발송 요청이 나가면 안 된다")
            self.assertTrue(page.is_visible("#marketingErr"))
            self.assertIn("체크", page.inner_text("#marketingErr"))
            has_missing = page.evaluate("document.querySelector('#marketingConsentRow').classList.contains('is-missing')")
            self.assertTrue(has_missing, "동의 줄이 강조돼야 한다")

            page.check("#marketing")
            page.wait_for_timeout(150)
            self.assertEqual(page.inner_text("#marketingErr"), "", "체크하면 안내가 사라져야 한다")
            page.click("#sendSmsBtn")
            page.wait_for_selector("#smsDelivery .code", timeout=15000)
            code = page.inner_text("#smsDelivery .code").strip()
            page.screenshot(path=str(SHOT_DIR / "consent-checked-mobile.png"))

            # [확인]을 누르지 않는다 — 6자리가 차면 스스로 확인하고 가입까지 간다
            page.fill("#smsCode", code)
            page.wait_for_selector("#stepSetup:not([hidden])", timeout=20000)
            self.assertFalse(page.is_hidden("#stepSetup"))
            self.assertTrue(page.is_visible("#ebookDownload"), "1클릭 전자책 요청 버튼은 그대로")
            page.screenshot(path=str(SHOT_DIR / "signup-complete-mobile.png"), full_page=False)

            row = _row("010-8110-2002")
            self.assertIsNotNone(row)
            self.assertEqual(int(row["marketing_agreed"]), 1)
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()

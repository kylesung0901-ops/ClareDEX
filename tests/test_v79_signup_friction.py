"""v79 — 메타 광고 유입 이탈 제거: 가입창 설치 배너 제거 · 첫 화면 실제 속보/전자책 · 비밀번호 단계 제거.

배경(2026-12-09): 오전 메타 광고(deficiency_v2) 모바일 유입 5명이 /signup.html 에 들어왔지만
0명이 번호를 입력했다. 2명은 install.js 가 띄운 PWA 설치 배너(pwa_install_tap)를 누르고 나갔고,
나머지는 첫 화면에 실제 속보·전자책 맛보기 없이 번호·인증·비밀번호 3단계 허들을 만났다.

이 파일이 지키는 계약(v79)
  1) /signup.html 에서는 assets/install.js 가 설치 배너를 만들지 않는다(location.pathname 에 signup 포함 → 즉시 return).
     다른 화면(index·post·briefing)의 설치 배너는 그대로 동작한다.
  2) 첫 화면(번호 입력 바로 위)에 실제 최신 속보 1건(/api/posts?limit=1)과 전자책 표지+1장 맛보기가 있고,
     390x844 에서 스크롤 없이 #phone 과 #sendSmsBtn 이 보인다.
  3) 가입은 휴대폰 번호 + 인증번호 6자리로 끝난다 — 비밀번호 입력 단계(pwWrap·STEP 2)는 없다.
     인증번호 확인 직후 자동으로 /api/signup 이 호출되어 stepSetup 으로 넘어간다.
  4) 서버 POST /api/signup 은 비밀번호 없이(빈 문자열·생략) 가입을 만든다(OTP 확인은 그대로 필수).
     비밀번호를 보낸 경우에만 해시 저장 · 이미 비밀번호가 있는 회원의 설정 저장은 비밀번호를 지우지 않는다.
     /api/login · /api/password-reset 계약(번호+비밀번호, 재설정 문자 1회)은 v72 그대로다.
  5) 가입 완료 시 Meta Pixel CompleteRegistration · 마케팅 동의 · UTM 저장 · stepSetup 전환이 한 번에 일어난다.
  6) 에셋 버전은 ?v=20261214v94 (install.js 포함 — 배너 수정이 캐시에 가려지지 않게).

실행:
    python3 -m pytest tests/test_v79_signup_friction.py -q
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

PHONE_LIKE = "010-7777-%"
SHOT_DIR = ROOT.parent / "downloads" / "claredex-v79"
ASSET_VERSION = "20261214v94"
_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S911N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36")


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
    except Exception:  # noqa: BLE001
        pass


class _ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, ADMIN_PASSWORD="v79-test-password", CLAREDEX_EVENT_REMINDERS="0",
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

    def _verify_phone(self, phone: str) -> None:
        status, data, _ = _call(self.base, "/api/auth/send-sms-otp", {"phone": phone, "purpose": "signup"})
        self.assertEqual(status, 200, data)
        code = data.get("preview_code")
        if not code:
            self.skipTest("실제 문자 발송 모드 — 인증번호를 알 수 없어 건너뜁니다")
        status, data, _ = _call(self.base, "/api/auth/verify-sms-otp", {"phone": phone, "code": code})
        self.assertEqual(status, 200, data)


class SignupWithoutPasswordApiTest(_ServerCase):
    def test_signup_without_password_completes_and_saves_consent_utm(self) -> None:
        phone = "010-7777-1001"
        self._verify_phone(phone)
        status, data, cookie = _call(self.base, "/api/signup", {
            "phone": phone, "watchlist": ["BTC"], "marketing_agreed": True,
            "utm_source": "meta", "utm_medium": "cpc", "utm_campaign": "deficiency_v2",
            "utm_content": "ad_01", "referrer": "https://l.facebook.com/",
        })
        self.assertEqual(status, 201, data)
        self.assertIn("claredex_member_session", cookie)
        self.assertEqual(data.get("phone_verified"), True)
        self.assertEqual(data.get("password_set"), False, "비밀번호 입력 없이 가입 — password_set false 로 알린다")
        self.assertEqual(data["session"]["days"], 30)
        with db.session() as conn:
            row = db.get_user_by_phone(conn, phone)
        self.assertIsNotNone(row, "비밀번호 없이도 회원이 만들어져야 합니다")
        self.assertFalse(db.user_has_password(row), "보내지 않은 비밀번호가 생기면 안 됩니다")
        self.assertTrue(row.get("marketing_agreed"))
        self.assertEqual(row.get("utm_source"), "meta")
        self.assertEqual(row.get("utm_campaign"), "deficiency_v2")
        self.assertTrue(row.get("phone_verified"))

    def test_otp_is_still_required(self) -> None:
        status, data, _ = _call(self.base, "/api/signup",
                                {"phone": "010-7777-1002", "watchlist": ["BTC"]})
        self.assertEqual(status, 403, data)
        self.assertEqual(data.get("code"), "verification_required")
        with db.session() as conn:
            self.assertIsNone(db.get_user_by_phone(conn, "010-7777-1002"))

    def test_password_when_sent_is_still_hashed_and_logs_in(self) -> None:
        phone = "010-7777-1003"
        password = "v79-optional-pass"
        self._verify_phone(phone)
        status, data, _ = _call(self.base, "/api/signup",
                                {"phone": phone, "watchlist": ["BTC"], "password": password,
                                 "marketing_agreed": True})
        self.assertEqual(status, 201, data)
        self.assertEqual(data.get("password_set"), True)
        with db.session() as conn:
            row = db.get_user_by_phone(conn, phone)
        self.assertTrue(db.user_has_password(row))
        self.assertNotIn(password, str(row.get("password_hash")))
        status, data, _ = _call(self.base, "/api/login", {"phone": phone, "password": password})
        self.assertEqual(status, 200, data)

    def test_short_password_is_still_rejected(self) -> None:
        phone = "010-7777-1004"
        self._verify_phone(phone)
        status, data, _ = _call(self.base, "/api/signup",
                                {"phone": phone, "watchlist": ["BTC"], "password": "123"})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "invalid_password")
        with db.session() as conn:
            self.assertIsNone(db.get_user_by_phone(conn, phone))

    def test_setup_save_without_password_keeps_existing_hash(self) -> None:
        phone = "010-7777-1005"
        password = "v79-keep-pass"
        self._verify_phone(phone)
        status, data, _ = _call(self.base, "/api/signup",
                                {"phone": phone, "watchlist": ["BTC"], "password": password,
                                 "marketing_agreed": True})
        self.assertEqual(status, 201, data)
        status, data, _ = _call(self.base, "/api/signup", {"phone": phone, "watchlist": ["ETH", "NVDA"]})
        self.assertEqual(status, 201, data)
        self.assertEqual(data["user"]["watchlist"], ["ETH", "NVDA"])
        status, data, _ = _call(self.base, "/api/login", {"phone": phone, "password": password})
        self.assertEqual(status, 200, "설정 저장이 기존 비밀번호를 지우면 안 됩니다")

    def test_passwordless_member_is_guided_to_set_one_on_login(self) -> None:
        phone = "010-7777-1006"
        self._verify_phone(phone)
        status, data, _ = _call(self.base, "/api/signup",
                                {"phone": phone, "watchlist": ["BTC"], "marketing_agreed": True})
        self.assertEqual(status, 201, data)
        self.assertFalse(data.get("password_set"))
        status, data, _ = _call(self.base, "/api/login", {"phone": phone, "password": "anything"})
        self.assertEqual(status, 409, data)
        self.assertEqual(data.get("code"), "password_not_set")
        self.assertIn("비밀번호", data.get("error", ""))
        self.assertEqual(data.get("reset_url"), "/signup.html?mode=reset")


class SignupMarkupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        cls.install = (config.PUBLIC_DIR / "assets" / "install.js").read_text(encoding="utf-8")
        cls.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")

    def test_install_script_is_disabled_on_signup_page(self) -> None:
        self.assertIn('if (/signup/i.test(String(location.pathname || ""))) return;', self.install)
        # 즉시 return 이 배너 생성·이벤트 등록보다 앞에 있어야 한다
        guard = self.install.find('if (/signup/i.test(String(location.pathname || ""))) return;')
        self.assertLess(guard, self.install.find('window.addEventListener("beforeinstallprompt"'),
                        "배너를 잡는 이벤트 등록보다 먼저 return 해야 한다")
        self.assertLess(guard, self.install.find("function ensureBanner"))
        self.assertIn("install.js?v=20261214v94", self.html,
                      "install.js 수정이 캐시에 가려지지 않게 버전을 올린다")

    def test_no_password_step_in_signup_flow(self) -> None:
        for gone in ('id="pwWrap"', 'id="password"', "STEP 2 · 로그인 비밀번호",
                     "showPasswordStep", "PASSWORD_MIN", "password_required"):
            self.assertNotIn(gone, self.html, gone)

    def test_otp_verify_completes_signup_immediately(self) -> None:
        verify_at = self.html.find('$("#verifySmsBtn").addEventListener')
        self.assertGreater(verify_at, 0)
        verify_block = self.html[verify_at:verify_at + 2600]
        self.assertIn("await doSignup();", verify_block,
                      "인증번호 확인 직후 자동 가입(별도 비밀번호 단계 없음)")
        self.assertIn("flow.phoneVerified = true;", verify_block)
        self.assertIn("showSuccess", self.html)
        self.assertIn('$("#stepSetup").hidden = false', self.html)

    def test_first_screen_has_real_post_and_ebook_preview(self) -> None:
        phone_at = self.html.find('id="phone"')
        diag_at = self.html.find('id="sgDiagnose"')
        proof_at = self.html.find('id="sgExperience"')
        # v91 — 첫 화면의 주인공은 종목 진단, 체험 카드는 폼 아래 신뢰 근거로 내려왔다.
        self.assertTrue(0 < diag_at < phone_at, "종목 진단은 번호 입력보다 위(첫 화면)에 있다")
        self.assertTrue(phone_at < proof_at, "체험 카드는 번호 폼 뒤에 있다")
        for needle in ('id="sgLive"', 'id="sgLiveTitle"', 'id="sgLiveWhy"',
                       'id="sgLiveTime"', 'id="sgLiveGrade"',
                       '「실전 매매 바로 적용 매매법」', "1장", 'class="proof-ebook-thumb"'):
            self.assertIn(needle, self.html, needle)
        # v90 — 실제 값은 /api/signup-proof 로 받고, 없으면 예전 경로로 제목·결론만이라도 채운다.
        self.assertIn('getJSON("/api/signup-proof", "data/signup-proof.json")', self.html)
        self.assertIn('getJSON("/api/posts?limit=1", "data/posts.json")', self.html)
        self.assertIn("function loadSignupProof", self.html)
        self.assertIn("function loadLiveProof", self.html)
        # 실패해도 가짜 수치를 지어내지 않는 폴백
        self.assertIn("지금 올라오는 공식 공시·속보를 3초 결론으로 정리해 두었습니다", self.html)
        self.assertIn(".sg-exp-title", self.css)
        self.assertIn(".sg-exp-ebook", self.css)

    def test_no_password_copy_and_guide_present(self) -> None:
        # v90 — 가입 카드 깨알 안내는 한 줄로 합쳤다. 비밀번호 없이 가입한다는 사실은 그 한 줄과
        #       가입 완료 화면(setup-pw-note) 두 곳에 남긴다.
        self.assertIn("비밀번호 입력 없이 가입", self.html)
        self.assertIn("30일 유지", self.html)
        self.assertIn("비밀번호 재설정", self.html)

    def test_assets_bumped_to_v79_everywhere(self) -> None:
        for name in ("index.html", "signup.html", "briefing.html", "post.html",
                     "terms.html", "privacy.html"):
            text = (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
            self.assertNotIn("20261209v78", text, name)
            self.assertNotIn("20261204v56", text, name)
            self.assertIn(ASSET_VERSION, text, name)


class InstallBannerBrowserTest(_ServerCase):
    """실측 — 가입 화면엔 배너 0개, 다른 화면엔 그대로 뜬다(모바일 UA)."""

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

    @staticmethod
    def _fire_install_prompt(page) -> None:
        page.evaluate("""() => {
            const ev = new Event('beforeinstallprompt');
            ev.prompt = () => { window.__prompted = true; };
            ev.userChoice = Promise.resolve({ outcome: 'dismissed' });
            window.dispatchEvent(ev);
        }""")

    def test_signup_page_never_shows_install_banner(self) -> None:
        ctx, page = self._mobile_page()
        try:
            page.goto(self.base + "/signup.html", wait_until="load")
            page.wait_for_timeout(300)
            self._fire_install_prompt(page)
            page.wait_for_timeout(700)
            self.assertEqual(page.locator(".claredex-install").count(), 0,
                             "가입 화면에서는 설치 배너가 만들어지면 안 됩니다")
            self.assertEqual(page.evaluate("Boolean(window.__prompted)"), False)
            page.screenshot(path=str(SHOT_DIR / "00-signup-no-install-banner-mobile.png"))
        finally:
            ctx.close()

    def test_home_page_still_shows_install_banner(self) -> None:
        ctx, page = self._mobile_page()
        try:
            page.goto(self.base + "/", wait_until="load")
            page.wait_for_timeout(500)
            self._fire_install_prompt(page)
            page.wait_for_timeout(700)
            self.assertEqual(page.locator(".claredex-install").count(), 1,
                             "가입 화면이 아닌 곳의 설치 배너는 그대로 동작해야 합니다")
            page.screenshot(path=str(SHOT_DIR / "00-home-install-banner-mobile.png"))
        finally:
            ctx.close()


class SignupFlowBrowserTest(_ServerCase):
    """390x844 · 1440x900 실측 — 첫 화면 0스크롤 · 실제 속보 미리보기 · 비밀번호 없는 가입 완료."""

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

    def _context(self, width: int, height: int):
        return self.browser.new_context(viewport={"width": width, "height": height},
                                        is_mobile=width < 600, has_touch=width < 600,
                                        user_agent=ANDROID_UA if width < 600 else None)

    def test_first_screen_fits_phone_and_button_with_preview(self) -> None:
        for name, (w, h) in {"mobile": (390, 844), "desktop": (1440, 900)}.items():
            with self.subTest(viewport=name):
                ctx = self._context(w, h)
                page = ctx.new_page()
                try:
                    page.goto(self.base + "/signup.html", wait_until="load")
                    page.wait_for_timeout(1200)
                    self.assertEqual(page.evaluate("window.scrollY"), 0)
                    # v93 — 첫 화면은 진단 3칸. 번호 폼은 건너뛰기/진단 결과 뒤에 열린다.
                    self.assertTrue(page.locator("#sgFormCard").is_hidden(), name)
                    page.click("#diagSkipBtn")
                    page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
                    page.wait_for_timeout(700)
                    for label, box in (("휴대폰 번호", page.locator("#phone").bounding_box()),
                                       ("인증번호 받기", page.locator("#sendSmsBtn").bounding_box())):
                        self.assertIsNotNone(box, label)
                        self.assertGreaterEqual(box["y"], 0, f"{name}: {label} y<0")
                        self.assertLessEqual(box["y"] + box["height"], h,
                                             f"{name}: {label}가 첫 화면 밖으로 잘립니다")
                    # 미리보기: 로딩 문구가 실제 글 제목/폴백으로 바뀌어 있다
                    live_title = page.locator("#sgLiveTitle").inner_text().strip()
                    self.assertTrue(live_title)
                    self.assertNotIn("가져오는 중", live_title)
                    self.assertTrue(page.locator(".proof-ebook-thumb").is_visible())
                    self.assertEqual(page.locator("#pwWrap").count(), 0, "비밀번호 단계는 없어야 합니다")
                    page.screenshot(path=str(SHOT_DIR / f"01-signup-first-{name}.png"))
                finally:
                    ctx.close()

    def test_otp_alone_completes_signup(self) -> None:
        ctx = self._context(390, 844)
        page = ctx.new_page()
        phone = "010-7777-7101"
        # Meta Pixel · 퍼널 계측이 실제로 불렸는지 — 페이지 스크립트보다 먼저 fbq 를 심는다.
        page.add_init_script("""
            window.__fbq = [];
            window.fbq = function () { window.__fbq.push(Array.prototype.slice.call(arguments)); };
        """)
        try:
            page.goto(self.base + "/signup.html?utm_source=meta&utm_campaign=deficiency_v2",
                      wait_until="load")
            page.wait_for_timeout(700)
            page.click("#diagSkipBtn")  # v93 — 번호 폼은 건너뛰기 뒤에 열린다
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            page.fill("#phone", phone)
            page.check("#marketing")  # v81 — 전자책·핵심 안내 동의는 가입의 필수 조건
            page.click("#sendSmsBtn")
            page.wait_for_selector("#smsDelivery .code", timeout=15000)
            code = page.locator("#smsDelivery .code").inner_text().strip()
            self.assertRegex(code, r"^\d{6}$")
            page.fill("#smsCode", code)
            page.click("#verifySmsBtn")
            # 비밀번호 입력 없이 곧바로 가입 완료 화면
            page.wait_for_selector("#stepSetup", state="visible", timeout=20000)
            self.assertTrue(page.locator("#stepPhone").is_hidden())
            self.assertEqual(page.locator("#password").count(), 0)
            page.wait_for_timeout(900)
            events = page.evaluate("window.__fbq || []")
            names = [e[1] for e in events if isinstance(e, list) and len(e) > 1]
            self.assertIn("CompleteRegistration", names, f"Meta Pixel 이벤트: {names}")
            page.evaluate("window.scrollTo(0, 0)")
            page.wait_for_timeout(3600)  # '비상벨이 켜졌습니다' 토스트가 사라진 뒤
            page.screenshot(path=str(SHOT_DIR / "02-signup-complete-mobile.png"))
        finally:
            ctx.close()
        with db.session() as conn:
            row = db.get_user_by_phone(conn, phone)
        self.assertIsNotNone(row, "인증번호만으로 회원이 만들어져야 합니다")
        self.assertFalse(db.user_has_password(row))
        self.assertTrue(row.get("phone_verified"))
        self.assertEqual(row.get("utm_source"), "meta")


if __name__ == "__main__":
    unittest.main(verbosity=2)

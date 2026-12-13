"""v85 — 가입 화면: 수신 동의 줄을 카드 맨 아래로 · 중복 약관 줄 삭제 · 번호 입력 시 자동 체크 · 6자리 자동 확인.

배경(2026-12-09): 운영자가 가입 카드 캡처를 보내며
"전자책 발송 및 핵심 안내 수신 동의 필수 [보기] ... 이 글자가 해당 강조하는 박스는 없어도 되고
 앱 설치 없이 웹 푸시로 받으며 ... 위 글자 문구처럼 글자크기를 똑같이 해 주고 ... 이 해당 글자 바로 밑에 ...
 가입하면 이용약관과 개인정보처리방침에 동의한 것으로 봅니다. 이 문구는 삭제해줘 ...
 번호가 들어가는 순간 ... 자동으로 클릭하게 해 줘 / 그리고 인증번호 받고 바로 가입하게끔 마무리해 줘"

이 파일이 지키는 계약(v85)
  1) 동의 줄(`#marketingConsentRow`)은 가입 카드의 **맨 아래**, `앱 설치 없이 웹 푸시로…` 문구(11px) **바로 밑**에 있다.
     강조 박스(border/background) 없이, 글자 크기는 그 문구와 같다.
  2) 기존 동의 박스의 장황한 부연 줄(`consent-why`, "전자책 무료 발송 · S등급 급변 요약…")은 화면에서 사라졌다.
     상세는 `[보기]` 모달 그대로다.
  3) `가입하면 이용약관과 개인정보처리방침에 동의한 것으로 봅니다.` 줄은 삭제(푸터·모달과 중복).
     약관·방침으로 가는 길은 푸터와 동의 모달에 남아 있다.
  4) 휴대폰 번호가 들어오면(010 등 3자리부터) 동의가 자동으로 체크된다.
     사용자가 직접 해제하면 그 선택을 존중하고 다시 켜지 않는다.
  5) 인증번호 6자리가 차면 [확인]을 누르지 않아도 자동으로 확인되고, 비밀번호 단계 없이 가입까지 끝난다.
  6) 에셋 버전은 ?v=20261214v94.

실행:
    python3 -m pytest tests/test_v85_signup_ux.py -q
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
os.environ.setdefault("CLAREDEX_ALLOW_PREVIEW_CODE", "1")
import db  # noqa: E402

PHONE_LIKE = "010-8510-%"
SHOT_DIR = ROOT.parent / "downloads" / "claredex-v85"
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


# ------------------------------------------------------------------ 1) 정적 계약
class SignupMarkupV85Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        cls.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")

    def test_consent_row_sits_at_the_very_bottom_of_the_card(self) -> None:
        """v90 — 안내문을 1줄로 줄인 뒤에도 동의 줄은 1단계 카드의 마지막 요소다."""
        step = self.html[self.html.index('id="stepPhone"'):self.html.index('id="stepSetup"')]
        note_at = step.find('class="fast-note"')
        row_at = step.find('id="marketingConsentRow"')
        self.assertGreater(note_at, 0)
        self.assertGreater(row_at, note_at, "동의 줄은 안내 한 줄 바로 밑에 있어야 한다")
        # 안내 문단은 1줄뿐 — v90에서 4줄짜리 깨알 안내를 합쳤다.
        self.assertEqual(step.count('class="fast-note"'), 1)
        self.assertEqual(step.count('class="safe-line"'), 1)
        for gone in ("pw-off-note", "auth-push", "auth-fine", "auth-legal"):
            self.assertNotIn(gone, step, f"1단계 카드에 안내 줄이 남아 있습니다: {gone}")
        # 동의 줄 뒤(카드 끝)에는 오류 문구만 남는다
        row_end = step.find("</div>", step.find('id="viewConsent"'))
        tail = step[row_end:]
        self.assertIn('id="marketingErr"', tail)
        self.assertNotIn("<p", tail.replace('<p id="marketingErr" role="alert"></p>', ""))

    def test_consent_row_has_no_emphasis_box(self) -> None:
        self.assertIn('class="consent consent-line consent-plain"', self.html)
        rule = self.css[self.css.index(".consent-plain {"):]
        rule = rule[:rule.index("}")]
        self.assertIn("background: none", rule)
        self.assertIn("border: 0", rule)
        self.assertIn("padding: 0", rule)
        self.assertIn(".sg-form-dark .consent.consent-plain { background: none; border: 0; }", self.css)

    def test_consent_font_size_matches_push_line(self) -> None:
        auth = self.css[self.css.index(".auth-fine {"):]
        auth_size = re.search(r"font-size:\s*([\d.]+)px", auth[:auth.index("}")]).group(1)
        plain = self.css[self.css.index(".consent-plain label {"):]
        plain_size = re.search(r"font-size:\s*([\d.]+)px", plain[:plain.index("}")]).group(1)
        self.assertEqual(auth_size, plain_size,
                         f"푸시 안내 {auth_size}px vs 동의 줄 {plain_size}px — 같은 크기여야 한다")
        self.assertEqual(auth_size, "11")

    def test_verbose_reason_line_is_gone(self) -> None:
        self.assertNotIn("consent-why", self.html)
        self.assertNotIn("전자책 무료 발송 · S등급 급변 요약 · 맞춤 안내를 위해 필요하며", self.html)
        self.assertNotIn(".consent-why", self.css)
        # 미체크 안내도 짧게 — 카드에서 걷어낸 장황한 설명을 되살리지 않는다
        self.assertIn("전자책·핵심 안내 수신 동의(필수)에 체크해 주세요. 언제든 수신 거부하실 수 있습니다.", self.html)
        self.assertNotIn("맞춤 안내를 보내 드리는 데만 쓰고", self.html)

    def test_duplicate_terms_line_is_removed(self) -> None:
        self.assertNotIn("동의한 것으로 봅니다", self.html)
        self.assertNotIn("auth-legal", self.html)
        # 약관·방침으로 가는 길은 푸터와 동의 모달에 그대로
        self.assertIn('<a href="/terms.html">이용약관</a>', self.html)
        self.assertIn('<a href="/privacy.html">개인정보처리방침</a>', self.html)
        self.assertIn("개인정보처리방침 전문 보기", self.html)

    def test_phone_input_auto_checks_consent(self) -> None:
        self.assertIn("let consentOptOut = false;", self.html)
        self.assertIn("function autoCheckConsent()", self.html)
        self.assertIn("function maybeAutoCheckConsent()", self.html)
        self.assertIn('$("#phone").addEventListener("input", maybeAutoCheckConsent);', self.html)
        self.assertIn("if (!box || box.checked || consentOptOut) return false;", self.html,
                      "사용자가 직접 해제한 뒤에는 되살리지 않는다")
        # 인증번호 발송 직전에 한 번 더 확인한다(브라우저 자동완성 대비)
        send_at = self.html.find('$("#sendSmsBtn").addEventListener')
        self.assertGreater(self.html.find("maybeAutoCheckConsent();", send_at), send_at)
        # 가드 자체는 그대로 — 손으로 끈 사람은 여전히 막힌다
        self.assertIn("if (!marketingOk()) { requireMarketingConsent(); return; }", self.html)

    def test_six_digits_verify_automatically(self) -> None:
        self.assertIn('$("#smsCode").addEventListener("input"', self.html)
        self.assertIn("function autoVerifySmsCode()", self.html)
        self.assertIn("const only = el.value.replace(/\\D/g, \"\").slice(0, 6);", self.html)
        self.assertIn("smsAutoTimer = setTimeout(autoVerifySmsCode, 350);", self.html,
                      "6자리가 차면 잠깐 뒤 자동으로 확인한다")
        self.assertIn('$("#smsCode").addEventListener("keydown"', self.html)
        # 자동 확인도 기존 [확인] 리스너를 그대로 쓴다 → 인증 직후 바로 가입
        verify_at = self.html.find('$("#verifySmsBtn").addEventListener')
        verify_block = self.html[verify_at:verify_at + 2600]
        self.assertIn("await doSignup();", verify_block)

    def test_assets_bumped_to_v85(self) -> None:
        for name in ("index.html", "signup.html", "briefing.html", "post.html",
                     "terms.html", "privacy.html", "offline.html"):
            text = (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
            self.assertIn(ASSET_VERSION, text, name)
            self.assertNotIn("20261209v84", text, name)


# ------------------------------------------------------------------ 2) 브라우저 실측
class _ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, ADMIN_PASSWORD="v85-test-password", CLAREDEX_EVENT_REMINDERS="0",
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


class SignupBrowserV85Test(_ServerCase):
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
        if not getattr(self, "ready", False):
            self.skipTest("검증용 서버가 뜨지 않아 브라우저 실측을 건너뜁니다")
        if getattr(self, "browser", None) is None:
            self.skipTest("playwright chromium 실행 불가 — 브라우저 실측을 건너뜁니다")
        SHOT_DIR.mkdir(parents=True, exist_ok=True)

    def _context(self, width: int, height: int):
        mobile = width < 600
        return self.browser.new_context(viewport={"width": width, "height": height},
                                        is_mobile=mobile, has_touch=mobile,
                                        user_agent=ANDROID_UA if mobile else None)

    def _run_flow(self, tag: str, width: int, height: int, phone: str) -> dict:
        ctx = self._context(width, height)
        page = ctx.new_page()
        card = page.locator("#sgFormCard")
        try:
            page.goto(self.base + "/signup.html", wait_until="domcontentloaded")
            page.wait_for_timeout(300)
            # v93 — 번호 폼은 첫 화면에서 숨겨진 카드다. 건너뛰기로 열고 쓴다.
            if page.locator("#sgFormCard").is_hidden():
                page.click("#diagSkipBtn")
                page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
                page.wait_for_timeout(300)
            self.assertFalse(page.is_checked("#marketing"), "처음에는 체크되어 있지 않다")
            card.screenshot(path=str(SHOT_DIR / f"signup-{tag}-card-before.png"))

            page.fill("#phone", phone)
            page.wait_for_timeout(200)
            self.assertTrue(page.is_checked("#marketing"),
                            f"{tag}: 번호가 들어오면 동의가 자동으로 체크된다")
            metrics = page.evaluate("""() => {
                const row = document.querySelector('#marketingConsentRow');
                const label = row.querySelector('label');
                const push = document.querySelector('.fast-note');  // v90: 안내는 1줄
                const card = document.querySelector('#sgFormCard');
                const cs = getComputedStyle(row);
                const rb = row.getBoundingClientRect(), pb = push.getBoundingClientRect(),
                      cb = card.getBoundingClientRect();
                return {
                    bg: cs.backgroundColor, border: cs.borderTopWidth, shadow: cs.boxShadow,
                    labelSize: getComputedStyle(label).fontSize,
                    pushSize: getComputedStyle(push).fontSize,
                    gapBelowPush: Math.round(rb.top - pb.bottom),
                    gapToCardBottom: Math.round(cb.bottom - rb.bottom),
                    lastChild: (row.parentElement.lastElementChild || {}).id || ''
                };
            }""")
            self.assertIn(metrics["bg"], ("rgba(0, 0, 0, 0)", "transparent"), metrics)
            self.assertEqual(metrics["border"], "0px", metrics)
            self.assertEqual(metrics["shadow"], "none", metrics)
            # v90 — 강조 박스 없이, 안내 한 줄과 같은 작은 크기로 붙어 있다
            self.assertLessEqual(float(metrics["labelSize"].replace("px", "")), 12, metrics)
            self.assertGreaterEqual(metrics["gapBelowPush"], 0, metrics)
            self.assertLessEqual(metrics["gapBelowPush"], 14, f"안내 문구 바로 밑이 아니다: {metrics}")
            card.screenshot(path=str(SHOT_DIR / f"signup-{tag}-card-autocheck.png"))

            page.click("#sendSmsBtn")
            page.wait_for_selector("#smsDelivery .code", timeout=15000)
            page.wait_for_timeout(200)
            code = page.inner_text("#smsDelivery .code").strip()
            self.assertRegex(code, r"^\d{6}$")
            card.screenshot(path=str(SHOT_DIR / f"signup-{tag}-otp.png"))

            # [확인]을 누르지 않는다 — 6자리가 차면 스스로 확인하고 가입까지 간다
            page.fill("#smsCode", code)
            page.wait_for_selector("#stepSetup:not([hidden])", timeout=20000)
            self.assertTrue(page.locator("#stepPhone").is_hidden())
            self.assertTrue(page.is_visible("#ebookDownload"))
            page.wait_for_timeout(600)
            page.screenshot(path=str(SHOT_DIR / f"signup-{tag}-complete.png"))
            return metrics
        finally:
            ctx.close()

    def test_mobile_flow(self) -> None:
        metrics = self._run_flow("mobile", 390, 844, "010-8510-3001")
        row = _row("010-8510-3001")
        self.assertIsNotNone(row, "인증번호만으로 가입이 끝나야 한다")
        self.assertEqual(int(row["marketing_agreed"]), 1)
        self.assertTrue(row.get("phone_verified"))
        self.assertLessEqual(metrics["gapToCardBottom"], 24, metrics)

    def test_desktop_flow(self) -> None:
        self._run_flow("desktop", 1280, 860, "010-8510-3002")
        row = _row("010-8510-3002")
        self.assertIsNotNone(row)
        self.assertEqual(int(row["marketing_agreed"]), 1)

    def test_manual_uncheck_is_respected(self) -> None:
        ctx = self._context(390, 844)
        page = ctx.new_page()
        sms_calls: list[str] = []
        page.on("request", lambda req: sms_calls.append(req.url)
                if "/api/auth/send-sms-otp" in req.url else None)
        try:
            page.goto(self.base + "/signup.html", wait_until="domcontentloaded")
            page.click("#diagSkipBtn")  # v93 — 번호 폼 열기
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            page.fill("#phone", "010-8510-3003")
            page.wait_for_timeout(150)
            self.assertTrue(page.is_checked("#marketing"))
            page.uncheck("#marketing")
            page.fill("#phone", "010-8510-3004")
            page.wait_for_timeout(150)
            self.assertFalse(page.is_checked("#marketing"), "직접 해제한 선택을 되살리면 안 된다")
            page.click("#sendSmsBtn")
            page.wait_for_timeout(400)
            self.assertEqual(sms_calls, [], "동의를 끈 채로는 문자를 보내지 않는다")
            self.assertTrue(page.is_visible("#marketingErr"))
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()

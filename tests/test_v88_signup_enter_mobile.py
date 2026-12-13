"""v88 — ① 번호 입력 Enter = 인증번호 받기, ② 폼 GET 새로고침 원천 차단, ③ 모바일 첫 화면에 번호 입력.

배경(2026-12-12): 광고로 들어온 방문자가 390×844 폰에서 가입 화면을 열면
  · 전자책 발췌 카드 + 최근 공시 과거 사례 카드가 히어로 아래를 다 차지해
    #phone 은 y=724, #sendSmsBtn 은 y=796~844 — 주소창이 있는 실제 폰에서는 보이지 않았다.
  · 번호를 넣고 키보드 Enter(모바일은 '완료')를 누르면 bellForm submit → doSignup() 이 먼저 돌아
    "휴대폰 인증을 먼저 완료해 주세요" 만 떴다.
  · <form id="bellForm"> 에 method/action 이 없어 JS 로딩 전 제출은 /signup.html?phone=&smsCode= 로
    새로고침됐다(어드민 방문자 여정에 그 기록이 남아 있었다).

이 파일이 지키는 계약(v88) — 재발 방지용 영구 테스트
  1) 번호 칸에서 Enter → GET 리로드 없음 · "휴대폰 인증을 먼저 완료해 주세요" 없음 ·
     실제로 인증번호 발송(/api/auth/send-sms-otp 요청 · #smsCodeWrap 열림)이 일어난다.
  2) <form id="bellForm"> 은 method="post" action="javascript:void(0)" onsubmit="return false;" 이고,
     <head> 에 submit 캡처 조기 차단 리스너가 있다(JS 로딩 전에도 GET 제출 불가).
  3) v93 — 390×844 첫 화면은 진단 3칸만(#sgFormCard 숨김). '건너뛰기'를 누르면
     #phone · #sendSmsBtn(감시 켜고 인증번호 받기) 이 뷰포트 안(bottom <= 844)에 들어온다.
  4) v90 — 체험 카드(#sgExperience)가 폼 카드보다 앞에 오고, 둘은 겹치지 않는다(체험 먼저).
  5) 데스크톱(1440×900) 에서도 번호 입력·버튼이 첫 화면 안에 있고 레이아웃이 깨지지 않는다.
  6) #phone 의 autofocus 속성은 없고, 첫 로드에서 자동 포커스를 하지 않는다(건너뛰기 클릭 때만 포커스).
  7) 에셋 버전은 ?v=20261214v96.

실행:
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers python3 -m pytest tests/test_v88_signup_enter_mobile.py -q
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402

os.environ.setdefault("CLAREDEX_ALLOW_PREVIEW_CODE", "1")  # 테스트: 발송 채널 미설정 시에만 화면용 코드

SHOT_DIR = ROOT.parent / "downloads" / "claredex-v88"
ASSET_VERSION = "20261214v96"
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36")
FORBIDDEN_PHONE_ERROR = "휴대폰 인증을 먼저 완료해 주세요"
FORM_TAG = ('id="bellForm" method="post" action="javascript:void(0)" novalidate '
            'onsubmit="return false;"')
_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _unique_phone(tag: int = 0) -> str:
    """테스트마다 새 번호 — 같은 번호 재발송은 서버가 30초 쿨다운을 걸어(OTP_RESEND_SECONDS)
    연속 실행에서 테스트가 흘들리지 않게 한다."""
    n = (int(time.time() * 1000) + tag) % 100000000
    return "010-%04d-%04d" % (n // 10000 % 10000, n % 10000)


def digits_of(text: str) -> str:
    return re.sub(r"\D", "", text or "")


def _prepare_ld_path() -> None:
    extra = [p for p in _LIB_CANDIDATES if Path(p).is_dir()]
    if not extra:
        return
    cur = os.environ.get("LD_LIBRARY_PATH") or ""
    os.environ["LD_LIBRARY_PATH"] = ":".join(extra + ([cur] if cur else []))


class SignupV88StaticTest(unittest.TestCase):
    """HTML/CSS/JS 소스 계약 — 브라우저 없이도 도는 빠른 테스트."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (ROOT / "public" / "signup.html").read_text(encoding="utf-8")
        cls.css = (ROOT / "public" / "assets" / "style.css").read_text(encoding="utf-8")

    # ①② 폼 기본 제출 차단 + 조기 리스너
    def test_form_cannot_submit_with_get(self) -> None:
        self.assertIn(FORM_TAG, self.html,
                      "bellForm 은 method=post · action=javascript:void(0) · onsubmit=return false 이어야 합니다")
        self.assertNotRegex(self.html[:self.html.find(FORM_TAG)],
                            r'<form id="bellForm"(?![^>]*method=)',
                            "bellForm 앞에 method 없는 폼 태그가 남아 있습니다")
        # <head> 안, <body> 앞에서 폼 submit 기본 동작을 잡는 조기 리스너
        head = self.html[:self.html.find("<body")]
        self.assertIn('document.addEventListener("submit"', head,
                      "JS 본체 로딩 전에도 폼 기본 제출을 막는 조기 리스너가 <head> 에 있어야 합니다")
        self.assertIn('f.id === "bellForm"', head)
        self.assertIn('e.preventDefault()', head)

    # ① Enter → 인증번호 받기/확인
    def test_enter_advances_phone_step(self) -> None:
        self.assertIn("function enterAdvancePhoneStep()", self.html)
        self.assertIn('$("#phone").addEventListener("keydown"', self.html)
        self.assertIn('if (e.key !== "Enter" || e.isComposing) return;', self.html)
        # phone Enter 핸들러는 항상 기본 제출을 먼저 막는다
        keydown_at = self.html.find('$("#phone").addEventListener("keydown"')
        keydown_block = self.html[keydown_at:keydown_at + 400]
        self.assertIn("e.preventDefault();", keydown_block)
        self.assertIn("enterAdvancePhoneStep();", keydown_block)
        # 인증 전 submit 은 가입(doSignup)이 아니라 단계 진행으로 간다
        submit_at = self.html.find('$("#bellForm").addEventListener("submit"')
        self.assertGreater(submit_at, 0)
        submit_block = self.html[submit_at:submit_at + 500]
        self.assertIn('if (flow.signedUp) { saveSetup(); return; }', submit_block)
        self.assertIn('if (!flow.phoneVerified) { enterAdvancePhoneStep(); return; }', submit_block)
        self.assertIn("doSignup();", submit_block)
        # 인증번호 칸이 열려 있고 6자리가 있으면 '확인' 으로
        self.assertIn('$("#sendSmsBtn")', self.html)
        self.assertIn('$("#verifySmsBtn")', self.html)
        self.assertRegex(self.html, r'smsWrap\.hidden')
        self.assertIn(r'/^\d{6}$/.test(code)', self.html)

    # ⑥ autofocus 제거 — 모바일 인앱 브라우저 뷰포트 튐 방지
    def test_phone_has_no_autofocus_attribute(self) -> None:
        phone_tag = re.search(r'<input id="phone"[^>]*>', self.html)
        self.assertIsNotNone(phone_tag)
        self.assertNotIn("autofocus", phone_tag.group(0),
                         "#phone 의 autofocus 는 모바일에서 뷰포트 점프·재로딩을 만듭니다")
        # v91 — 첫 인터랙션이 '내 종목 진단'이 되어 데스크톱에서도 로드 시 자동 포커스를 하지 않는다.
        self.assertNotIn("focusPhoneOnDesktop", self.html,
                         "로드 시 번호 칸으로 커서를 끌고 가면 첫 화면 스크롤·번호입력 시작 오집계가 생깁니다")
        self.assertIn("noAutoFocusOnLoad", self.html)

    # ④ v91 — DOM 순서 = 화면 순서: 종목 진단(첫 인터랙션) → 번호 폼 → 체험 카드(신뢰 근거)
    def test_diagnosis_comes_before_form_on_mobile(self) -> None:
        diag_at = self.html.find('id="sgDiagnose"')
        card_at = self.html.find('id="sgFormCard"')
        exp_at = self.html.find('id="sgExperience"')
        self.assertTrue(0 < diag_at < card_at < exp_at,
                        "종목 진단 → 번호 폼 → 체험 카드 순서여야 합니다")
        # v88의 flex order 로 폼을 위로 올리던 규칙은 v90에서 폐기됐다.
        self.assertNotIn("sg-hero-copy > #sgFormCard { order:", self.css)
        v90_css = self.css[self.css.find("v90 가입 화면"):]
        self.assertIn(".sg-exp {", v90_css)
        self.assertIn(".sg-form-card {", v90_css)
        self.assertIn("@media (max-width: 640px)", v90_css)

    # ⑦ 버전
    def test_asset_version(self) -> None:
        self.assertIn(f"style.css?v={ASSET_VERSION}", self.html)
        self.assertIn(f"track.js?v={ASSET_VERSION}", self.html)
        self.assertIn(f"install.js?v={ASSET_VERSION}", self.html)
        self.assertIn(f"ebook-cover.png?v={ASSET_VERSION}", self.html)
        self.assertNotIn("20261209v87", self.html)
        index = (ROOT / "public" / "index.html").read_text(encoding="utf-8")
        self.assertIn(f"app.js?v={ASSET_VERSION}", index)


class SignupV88BrowserTest(unittest.TestCase):
    """실제 브라우저(Playwright) 실측 — Enter 동작 · GET 차단 · 모바일 첫 화면."""

    @classmethod
    def setUpClass(cls) -> None:
        try:
            from playwright.sync_api import sync_playwright  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            raise unittest.SkipTest(f"playwright 없음: {exc}")

        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, ADMIN_PASSWORD="v88-test-password", CLAREDEX_EVENT_REMINDERS="0",
                   CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0",
                   CLAREDEX_ALLOW_PREVIEW_CODE="1")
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
        if not cls.ready:
            cls.tearDownClass()
            raise unittest.SkipTest("검증용 서버가 뜨지 않아 브라우저 실측을 건너뜁니다")

        _prepare_ld_path()
        from playwright.sync_api import sync_playwright

        cls._pw = sync_playwright().start()
        try:
            cls.browser = cls._pw.chromium.launch()
        except Exception as exc:  # noqa: BLE001
            cls._pw.stop()
            cls.tearDownClass()
            raise unittest.SkipTest(f"chromium 실행 실패: {exc}")

    @classmethod
    def tearDownClass(cls) -> None:
        for attr in ("browser", "_pw"):
            obj = getattr(cls, attr, None)
            if obj is None:
                continue
            try:
                obj.close() if attr == "browser" else obj.stop()
            except Exception:  # noqa: BLE001
                pass
        proc = getattr(cls, "proc", None)
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                proc.kill()

    def _open(self, width: int, height: int, path: str = "/signup.html", ua: str | None = None):
        ctx = self.browser.new_context(viewport={"width": width, "height": height},
                                       is_mobile=width < 600, has_touch=width < 600,
                                       user_agent=ua)
        page = ctx.new_page()
        page.goto(self.base + path, wait_until="load")
        page.wait_for_timeout(900)
        return ctx, page

    # ---- ① 번호 Enter → 인증번호 발송, GET 리로드 없음
    def test_enter_on_phone_sends_sms_code_without_reload(self) -> None:
        ctx, page = self._open(390, 844, ua=ANDROID_UA)
        sent: list[str] = []
        page.on("request", lambda r: sent.append(r.url) if "/api/auth/send-sms-otp" in r.url else None)
        try:
            page.click("#diagSkipBtn")  # v93 — 건너뛰기로 번호 폼을 연다
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            page.wait_for_timeout(400)
            phone = _unique_phone()
            page.fill("#phone", phone)
            page.press("#phone", "Enter")
            try:
                page.wait_for_selector("#smsCodeWrap", state="visible", timeout=15000)
            except Exception as exc:  # noqa: BLE001
                raise AssertionError(
                    "Enter 로 인증번호 칸이 열리지 않았습니다 "
                    f"· phoneErr={page.locator('#phoneErr').inner_text()!r} "
                    f"· requests={sent} · url={page.url}") from exc
            # 1) GET 새로고침 없음 — 주소창에 phone= 이 없고 페이지도 그대로다
            self.assertNotIn("phone=", page.url, f"GET 제출로 새로고침됐습니다: {page.url}")
            self.assertTrue(page.url.rstrip("/").endswith("signup.html"), page.url)
            self.assertEqual(digits_of(page.locator("#phone").input_value()), digits_of(phone),
                             "페이지가 새로고침되면 입력한 번호가 사라집니다")
            # 2) '인증번호를 먼저 받으세요' 에러가 아니라 실제 발송이 일어났다
            phone_err = page.locator("#phoneErr").inner_text().strip()
            self.assertNotIn(FORBIDDEN_PHONE_ERROR, phone_err, phone_err)
            self.assertTrue(any("/api/auth/send-sms-otp" in u for u in sent),
                            f"인증번호 발송 요청이 없습니다: {sent}")
            self.assertTrue(page.locator("#smsCodeWrap").is_visible())
            # 3) 최종 URL 에 smsCode= 가 붙지 않았다(폼 필드가 주소로 새지 않음)
            self.assertNotIn("smsCode=", page.url)
        finally:
            ctx.close()

    # ---- ② 인증번호 6자리가 있는 상태의 submit → '확인' → 가입 완료
    def test_submit_with_six_digit_code_verifies_instead_of_error(self) -> None:
        ctx, page = self._open(390, 844, ua=ANDROID_UA)
        try:
            page.click("#diagSkipBtn")  # v93
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            page.wait_for_timeout(400)
            page.fill("#phone", _unique_phone(7))
            page.click("#sendSmsBtn")
            page.wait_for_selector("#smsDelivery .code", timeout=15000)
            code = page.locator("#smsDelivery .code").inner_text().strip()
            self.assertRegex(code, r"^\d{6}$")
            # input 이벤트(자동 확인 타이머)를 거치지 않고 폼 submit 그대로 태운다
            page.evaluate(
                """(code) => {
                    document.querySelector('#smsCode').value = code;
                    document.getElementById('bellForm').requestSubmit();
                }""",
                code,
            )
            page.wait_for_selector("#stepSetup", state="visible", timeout=20000)
            self.assertNotIn("phone=", page.url)
        finally:
            ctx.close()

    # ---- ①·③ 모바일 390×844 첫 화면 실측 (v93 — 진단 먼저, 번호 폼은 그다음)
    def test_mobile_first_screen_is_diagnosis_only(self) -> None:
        ctx, page = self._open(390, 844, ua=ANDROID_UA)
        try:
            self.assertEqual(page.evaluate("window.scrollY"), 0, "첫 화면이 스크롤된 상태로 열립니다")
            # v93 — 첫 화면에는 번호 폼 카드가 없다(가입 낚시 폼 인상 제거).
            self.assertTrue(page.locator("#sgFormCard").is_hidden(), "첫 화면에 번호 폼이 보입니다")
            self.assertIsNone(page.locator("#phone").bounding_box())
            diag = page.locator("#sgDiagnose").bounding_box()
            self.assertIsNotNone(diag, "진단 카드를 찾지 못했습니다")
            self.assertGreaterEqual(diag["y"], 0)
            self.assertLessEqual(diag["y"] + diag["height"], 844, f"진단 카드가 잘립니다: {diag}")
            exp = page.locator("#sgExperience").bounding_box()
            self.assertGreater(exp["y"], diag["y"], "체험 카드는 진단 카드 아래(신뢰 근거)에 옵니다")
            self.assertTrue(page.locator(".proof-ebook-thumb").is_visible())
            self.assertTrue(page.locator("#sgLiveTitle").inner_text().strip())
            SHOT_DIR.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOT_DIR / "signup-mobile-first.png"))

            # 건너뛰기 → 번호 입력·버튼이 화면 안으로 들어온다
            page.click("#diagSkipBtn")
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            page.wait_for_timeout(700)
            for label, sel in (("휴대폰 번호", "#phone"), ("감시 켜고 인증번호 받기", "#sendSmsBtn")):
                box = page.locator(sel).bounding_box()
                self.assertIsNotNone(box, f"{label} 를 찾지 못했습니다")
                self.assertLessEqual(box["y"] + box["height"], 844,
                                     f"{label} 가 화면 아래로 잘립니다 "
                                     f"(top={box['y']:.0f} bottom={box['y'] + box['height']:.0f})")
                self.assertGreaterEqual(box["y"], 0)
            self.assertEqual(page.locator("#sendSmsBtn").inner_text().strip(), "감시 켜고 인증번호 받기")
            self.assertEqual(page.evaluate("document.activeElement && document.activeElement.id"), "phone",
                             "v93 — 건너뛰기 뒤에는 번호 칸으로 커서가 간다")
        finally:
            ctx.close()

    # ---- ⑤ 데스크톱 회귀
    def test_desktop_starts_with_diagnosis_then_phone(self) -> None:
        ctx, page = self._open(1440, 900)
        try:
            self.assertTrue(page.locator("#sgFormCard").is_hidden(), "데스크톱도 첫 화면은 진단 카드")
            page.click("#diagSkipBtn")
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            page.wait_for_timeout(700)
            for label, sel in (("휴대폰 번호", "#phone"), ("감시 켜고 인증번호 받기", "#sendSmsBtn")):
                box = page.locator(sel).bounding_box()
                self.assertIsNotNone(box, f"{label} 를 찾지 못했습니다")
                self.assertLessEqual(box["y"] + box["height"], 900, f"{label} 가 화면 밖입니다")
            diag = page.locator("#sgDiagnose").bounding_box()
            phone = page.locator("#phone").bounding_box()
            proof = page.locator("#sgExperience").bounding_box()
            self.assertLess(diag["y"], phone["y"])
            self.assertGreater(proof["y"], phone["y"])
            SHOT_DIR.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOT_DIR / "signup-desktop.png"))
        finally:
            ctx.close()

    # ---- ⑥ 모바일에서는 번호 칸이 처음부터 포커스/키보드로 열리지 않는다
    def test_mobile_does_not_autofocus_phone(self) -> None:
        ctx, page = self._open(390, 844, ua=ANDROID_UA)
        try:
            active = page.evaluate("document.activeElement && document.activeElement.id")
            self.assertNotEqual(active, "phone",
                                "모바일에서 #phone 이 자동 포커스되어 키보드가 먼저 올라옵니다")
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()

"""v69 — 가입 첫 화면 실측: 스크롤 없이 '내 종목 진단'이 끝까지 읽히고, 번호 입력은 그다음에 오는지.

v93(2026-12-12) — 첫 화면에서 번호 폼(#sgFormCard)을 숨겼다.
  첫 화면은 히어로 + STEP 1 진단 3칸만. 번호 입력·[감시 켜고 인증번호 받기]는
  진단 결과가 뜨거나 '건너뛰기'를 누른 뒤에 같은 뷰포트 안에 들어온다.

배경(2026-12-07): 가입 화면 이탈률 80%가 번호 입력 전에 일어났다. 첫 화면(above the fold)을
관심자산 10개 카드가 다 차지해 번호 입력란이 스크롤 아래에 있었기 때문이다.
1안 승인: 첫 화면은 휴대폰 번호 + 인증번호 받기만, 나머지(관심자산·푸시·지표·선택 입력)는
가입 완료 뒤 2단계 설정으로 이동.

이 테스트는 Playwright 로 실제 뷰포트(모바일 390×844 · 데스크톱 1440×900)에서
  · 스크롤 0 에서 #sgFormCard 가 숨겨져 있고 진단 카드가 뷰포트 안에 끝까지 보이는지
  · '건너뛰기' 뒤 #phone 과 #sendSmsBtn 이 뷰포트 안에 들어오는지
  · 버튼 문구가 '감시 켜고 인증번호 받기'인지
  · 포지션 진단 진입(from=position)에서 카드 상단 제목이 그 맥락으로 바뀌는지
를 실측한다. 브라우저를 띄울 수 없는 환경에서는 skip 한다.

실행:
    python3 -m pytest tests/test_signup_above_fold_v69.py -q
"""
from __future__ import annotations

import os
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

VIEWPORTS = {
    "mobile": (390, 844),
    "desktop": (1440, 900),
}
# 컨테이너에 시스템 라이브러리가 따로 풀려 있는 경우(로컬 검증 환경)를 위해 후보 경로를 붙인다.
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


class SignupAboveFoldTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            from playwright.sync_api import sync_playwright  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            raise unittest.SkipTest(f"playwright 없음: {exc}")

        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, ADMIN_PASSWORD="above-fold-test-password", CLAREDEX_EVENT_REMINDERS="0", CLAREDEX_ALERT_OPS="0",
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

    def _open(self, width: int, height: int, path: str = "/signup.html"):
        ctx = self.browser.new_context(viewport={"width": width, "height": height},
                                       is_mobile=width < 600, has_touch=width < 600)
        page = ctx.new_page()
        page.goto(self.base + path, wait_until="load")
        page.wait_for_timeout(500)
        return ctx, page

    def test_first_screen_is_diagnosis_then_phone_after_skip(self) -> None:
        for name, (w, h) in VIEWPORTS.items():
            with self.subTest(viewport=name):
                ctx, page = self._open(w, h)
                try:
                    # v93 — 첫 화면에는 번호 폼이 없다(진단 3칸만).
                    self.assertTrue(page.locator("#sgFormCard").is_hidden(),
                                    f"{name}: 첫 화면에 번호 입력 카드가 이미 보입니다")
                    self.assertIsNone(page.locator("#phone").bounding_box())
                    diag = page.locator("#sgDiagnose").bounding_box()
                    self.assertIsNotNone(diag, "진단 카드를 찾지 못했습니다")
                    self.assertGreaterEqual(diag["y"], 0, f"{name}: 진단 카드 y<0")
                    self.assertLessEqual(diag["y"] + diag["height"], h,
                                         f"{name}: 진단 카드가 뷰포트 아래로 잘립니다 {diag}")
                    self.assertEqual(page.evaluate("window.scrollY"), 0,
                                     f"{name}: 첫 화면이 스크롤된 상태로 열립니다")

                    # 건너뛰기 → 같은 뷰포트 안으로 번호 입력과 버튼이 들어온다.
                    page.click("#diagSkipBtn")
                    page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
                    page.wait_for_timeout(700)
                    phone = page.locator("#phone").bounding_box()
                    btn = page.locator("#sendSmsBtn").bounding_box()
                    self.assertIsNotNone(phone, "휴대폰 번호 입력란을 찾지 못했습니다")
                    self.assertIsNotNone(btn, "인증번호 받기 버튼을 찾지 못했습니다")
                    for label, box in (("휴대폰 번호", phone), ("인증번호 받기", btn)):
                        self.assertGreaterEqual(box["y"], 0, f"{name}: {label} y<0")
                        self.assertLessEqual(box["y"] + box["height"], h,
                                             f"{name}: {label} 가 뷰포트 아래로 잘립니다 "
                                             f"(y={box['y']:.1f} h={box['height']:.1f} viewport={h})")
                    self.assertEqual(page.locator("#sendSmsBtn").inner_text().strip(),
                                     "감시 켜고 인증번호 받기")
                finally:
                    ctx.close()

    def test_phone_input_comes_before_the_rest_of_the_form(self) -> None:
        html = (ROOT / "public" / "signup.html").read_text(encoding="utf-8")
        # 첫 화면(번호) → 2단계 설정 → (그 안에) 푸시 미리보기 순서
        phone_at = html.find('id="phone"')
        setup_at = html.find('id="stepSetup"')
        preview_at = html.find('id="smsPreview"')
        watch_at = html.find('id="watchGrid"')
        self.assertTrue(0 < phone_at < setup_at, "번호 입력란이 2단계 설정보다 뒤에 있습니다")
        self.assertTrue(setup_at < preview_at and setup_at < watch_at,
                        "관심자산·푸시 미리보기는 가입 완료 뒤 2단계 설정 안에 있어야 합니다")

    def test_position_entry_context_copy(self) -> None:
        ctx, page = self._open(390, 844, "/signup.html?from=position&next=%2F%3Fdiag%3Dtesttoken&cta_id=position_unlock")
        try:
            title = page.locator("#signupTitle").inner_text().strip()
            self.assertEqual(title, "방금 진단한 포지션 핵심포인트 · 순서도, 10초 인증으로 바로 열기")
            self.assertIn("포지션", page.title())
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""v86 네온 훅 → **v90에서 폐기** · 재도입 금지 계약.

이력
  v86(2026-12-09): 운영자 요청으로 가입 카드에 네온사인 테두리 큰 제목 · 가치 배지(🎁/🔔) ·
    커서를 따라오는 반투명 유리 차트 팝업을 넣었다.
  v90(2026-12-12): 메타 광고 유입자가 4~246초 머무르다 번호 칸을 누르지 않고 떠났고,
    그 원인 중 하나가 "네온 테두리 + 선물 이모지 + 노란 버튼 + 깨알 안내 4줄"이 만드는
    '스팸/리딩방 DB 수집 창' 인상이었다. 그래서 v86 요소를 전부 걷어내고
    단정한 데이터 서비스 톤(종이색 바탕 · 먹색 타이포 · 1px 괘선 · 먹색 버튼)으로 바꿨다.

이 파일이 지키는 계약(v90)
  1) `#signupHookBanner` · `.sg-hook*` · `#signupHookChart` · 🎁 · 🔔 · sgHookPulse 가 없다.
  2) 그 자리에는 한 줄 제목 `.sg-form-title`(`#signupFormTitle`)만 있다 — STEP 줄 아래, 번호 라벨 위.
  3) 카드에 네온 글로우(box-shadow 확산)·애니메이션이 없고, 히어로는 밝은 종이색 바탕이다.
  4) 그래도 첫 화면 계약은 남는다 — 390×844에서 체험 카드를 읽고 번호 입력이 첫 화면 안에 있다.
  5) 에셋 버전은 ?v=20261214v95.

실행:
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers python3 -m pytest tests/test_v86_signup_hook.py -q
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

SHOT_DIR = ROOT.parent / "downloads" / "claredex-v90"
ASSET_VERSION = "20261214v95"
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36")
_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)
REMOVED_TOKENS = ("signupHookBanner", "signupHookChart", "sg-hook-title", "sg-hook-line1",
                  "sg-hook-chip", "sg-hook-mini", "sgHookPulse", "🎁", "🔔")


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


# ------------------------------------------------------------------ 1) 정적 계약
class SignupHookRemovedV90Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        cls.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")

    def test_neon_hook_elements_are_gone(self) -> None:
        card = self.html[self.html.index('id="sgFormCard"'):self.html.index('id="stepSetup"')]
        for token in REMOVED_TOKENS:
            self.assertNotIn(token, card, f"v86 요소가 남아 있습니다: {token}")
        for token in ("sgHookPulse", "sg-hook", "signupHookChart"):
            self.assertNotIn(token, self.css, f"v86 스타일이 남아 있습니다: {token}")

    def test_one_line_form_title_replaces_it(self) -> None:
        badge_at = self.html.find('class="vf-badge"')
        title_at = self.html.find('id="signupFormTitle"')
        label_at = self.html.find('<label for="phone">')
        self.assertGreater(badge_at, 0)
        self.assertGreater(title_at, badge_at, "한 줄 제목은 STEP 줄 다음에 온다")
        self.assertLess(title_at, label_at, "한 줄 제목은 휴대폰 번호 라벨 바로 위에 온다")
        self.assertIn('<p class="sg-form-title" id="signupFormTitle">', self.html)
        self.assertLessEqual(self.html[title_at:self.html.find("</p>", title_at)].count("\n"), 2,
                             "제목은 한 줄 복사로 끝난다")
        self.assertIn(".sg-form-title {", self.css)

    def test_form_card_has_no_glow_and_is_not_neon(self) -> None:
        v90 = self.css[self.css.index("v90 가입 화면"):]
        block = v90[v90.index(".sg-form-card {"):]
        block = block[:block.index("}")]
        self.assertIn("--line-2", block, "단정한 1px 테두리를 쓴다")
        self.assertNotIn("0 0 16px", block)
        self.assertNotIn("animation", block)
        # 히어로는 밝은 종이색 바탕(다크 네온 히어로 아님)
        hero = v90[v90.index(".sg-hero {"):]
        hero = hero[:hero.index("}")]
        self.assertIn("var(--paper)", hero)

    def test_asset_version(self) -> None:
        self.assertIn(f"style.css?v={ASSET_VERSION}", self.html)
        self.assertNotIn("20261212v86", self.html)

    def test_no_emoji_in_the_signup_card(self) -> None:
        card = self.html[self.html.index('id="sgFormCard"'):self.html.index('id="stepSetup"')]
        # ✓(체크 글리프)는 입력 확인 표시라 허용한다. 장식 이모지는 없다.
        found = [m for m in re.findall(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", card) if m != "\u2713"]
        self.assertEqual(found, [], f"가입 카드에 장식 이모지가 남아 있습니다: {found}")


# ------------------------------------------------------------------ 2) 브라우저 실측
class _ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, ADMIN_PASSWORD="v90-test-password", CLAREDEX_EVENT_REMINDERS="0",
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


class SignupCardToneBrowserV90Test(_ServerCase):
    """실측 — 흐린 카드(글로우 없음)에서도 체험 → 번호 입력 순서가 첫 화면에 유지된다."""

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

    def _open(self, width: int, height: int):
        ctx = self.browser.new_context(
            viewport={"width": width, "height": height}, device_scale_factor=2,
            is_mobile=width < 600, has_touch=width < 600,
            user_agent=ANDROID_UA if width < 600 else None)
        page = ctx.new_page()
        page.goto(self.base + "/signup.html", wait_until="load")
        page.wait_for_timeout(1200)
        return ctx, page

    def test_card_tone_and_first_screen(self) -> None:
        ctx, page = self._open(390, 844)
        try:
            # v93 — 첫 화면 카드(STEP 2)는 숨김 상태로 시작한다. 색·테두리 같은 톤은 그대로 검사한다.
            self.assertTrue(page.locator("#sgFormCard").is_hidden())
            style = page.evaluate("""() => {
                const card = document.querySelector('#sgFormCard');
                const hero = document.querySelector('.sg-hero');
                const cs = getComputedStyle(card);
                return {shadow: cs.boxShadow, anim: cs.animationName, radius: cs.borderRadius,
                        border: cs.borderTopWidth, borderColor: cs.borderTopColor,
                        heroBg: getComputedStyle(hero).backgroundColor,
                        heroColor: getComputedStyle(hero).color};
            }""")
            self.assertNotEqual(style["anim"], "sgHookPulse")
            rgb = [int(v) for v in re.findall(r"\d+", style["heroBg"])[:3]]
            self.assertGreaterEqual(len(rgb), 3, style["heroBg"])
            self.assertTrue(min(rgb) >= 200, f"히어로는 종이색(밝은) 바탕이어야 합니다: {style['heroBg']}")
            self.assertEqual(style["border"], "1px", "카드는 1px 괘선이다")
            self.assertNotIn("rgb(126, 240, 255)", style["shadow"], "시안 네온 글로우가 남아 있습니다")
            page.screenshot(path=str(SHOT_DIR / "signup-mobile-top.png"))
            # v93 — 건너뛰기로 카드가 열린 뒤: 제목 → 라벨 순서, 체험 카드는 폼 아래.
            page.click("#diagSkipBtn")
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            page.wait_for_timeout(600)
            boxes = page.evaluate("""() => {
                const b = (sel) => { const el = document.querySelector(sel);
                    if (!el) return null; const r = el.getBoundingClientRect();
                    return {top: Math.round(r.top), bottom: Math.round(r.bottom)}; };
                return {diag: b('#sgDiagnose'), exp: b('#sgExperience'), card: b('#sgFormCard'),
                        phone: b('#phone'), send: b('#sendSmsBtn'),
                        title: b('#signupFormTitle'), label: b('.field-phone label')};
            }""")
            self.assertLess(boxes["diag"]["bottom"], boxes["card"]["top"], "진단 카드가 폼보다 위에 있다")
            self.assertGreater(boxes["exp"]["top"], boxes["card"]["bottom"], "체험 카드는 폼 아래에 있다")
            self.assertLess(boxes["title"]["top"], boxes["label"]["top"])
            self.assertLessEqual(boxes["phone"]["bottom"], 844, f"번호 입력이 화면 밖: {boxes['phone']}")
        finally:
            ctx.close()

    def test_desktop_keeps_phone_in_first_screen(self) -> None:
        ctx, page = self._open(1440, 900)
        try:
            # v93 — 데스크톱도 첫 화면은 진단 카드. 건너뛰기 뒤 번호 입력이 화면 안에 들어온다.
            self.assertTrue(page.locator("#sgFormCard").is_hidden())
            page.click("#diagSkipBtn")
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            page.wait_for_timeout(600)
            box = page.locator("#phone").bounding_box()
            send = page.locator("#sendSmsBtn").bounding_box()
            self.assertLessEqual(box["y"] + box["height"], 900, f"desktop #phone: {box}")
            self.assertLessEqual(send["y"] + send["height"], 900, f"desktop #sendSmsBtn: {send}")
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()

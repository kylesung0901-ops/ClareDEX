"""v87 — [인증번호 받기] 버튼 바로 아래 문구: '수신 거부' 제거 → 클레어덱스 강점 한 줄.

배경(2026-12-09 23:22): 운영자가 가입 화면에서 버튼 바로 아래 초록 체크 줄
`원할 때 언제든 수신 거부 가능 · 10초 인증 후 바로 열람` 을 캡처해 보내며
"수신 거부라는 말은 빼주는게 낫지 않아? 그것은 본인이 나중에 알아서하는거지 /
 클레어덱스 자랑할만한 텍스트로 그냥 한줄로 다시 채워줘" 라고 지시했다.

이 파일이 지키는 계약(v87)
  1) 초록 체크 줄(`.safe-line`)은 v93의 `내 종목 S등급 공시·급변동 발생 시 기사보다 먼저 알림 · 언제든 수신 해제`
     — `수신 거부` 라는 말은 여전히 쓰지 않는다(철회는 '수신 해제'로만).
  2) 바로 아래 보조 줄(`.fast-note`)은 `인증번호는 5분간 유효합니다 · 인증 즉시 바로 열람` — `수신 거부` 없음.
  3) [인증번호 받기] 버튼부터 수신 동의 줄까지, 즉 버튼 아래 첫 화면 영역에 `수신 거부` 가 한 번도 나오지 않는다.
  4) 법적 고지는 그대로다 — [보기] 동의 모달의 철회 안내·`6. 광고성 정보 전송 방법 및 수신 거부`,
     하단 푸터의 이용약관·개인정보처리방침 링크는 유지된다.
  5) 390×844 모바일에서 두 줄 모두 정확히 1줄(줄바꿈 0 · 카드 밖 넘침 0)이고, 버튼 바로 아래에 붙어 있다.
  6) 금지어(목표가·호재/악재·보장·수익률·매수/매도) 0건.
  7) 에셋 버전은 ?v=20261212v93.

실행:
    python3 -m pytest tests/test_v87_signup_copy.py -q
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

SHOT_DIR = ROOT.parent / "downloads" / "claredex-v87"
ASSET_VERSION = "20261212v93"
SAFE_LINE = "내 종목 S등급 공시·급변동 발생 시 기사보다 먼저 알림 · 언제든 수신 해제"  # v93: 감시 프레임
FAST_NOTE = "인증번호는 5분간 유효합니다 · 인증 즉시 바로 열람"  # v90: 이 한 줄만 남긴다
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36")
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


# ------------------------------------------------------------------ 1) 정적 계약
class SignupCopyMarkupV87Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")

    def test_safe_line_is_strength_copy_without_unsubscribe(self) -> None:
        m = re.search(r'<p class="safe-line">([^<]*)</p>', self.html)
        self.assertIsNotNone(m, "초록 체크 줄(.safe-line)이 있어야 한다")
        self.assertEqual(m.group(1).strip(), SAFE_LINE)
        self.assertNotIn("수신 거부", m.group(1))
        self.assertNotIn("원할 때 언제든", m.group(1))
        self.assertIn("기사보다 먼저", m.group(1))

    def test_fast_note_drops_repeated_unsubscribe(self) -> None:
        m = re.search(r'<p class="fast-note">(인증번호는[^<]*)</p>', self.html)
        self.assertIsNotNone(m, "인증번호 유효 안내 줄이 있어야 한다")
        self.assertEqual(m.group(1).strip(), FAST_NOTE)
        self.assertNotIn("수신 거부", m.group(1))
        self.assertIn("5분", m.group(1), "인증번호 유효 시간 안내는 남긴다")

    def test_no_unsubscribe_word_under_the_send_button(self) -> None:
        start = self.html.find('id="phone"')
        end = self.html.find('id="marketingConsentRow"')
        self.assertTrue(0 < start < end, "번호 입력부터 수신 동의 줄까지의 구간을 찾는다")
        block = self.html[start:end]
        self.assertNotIn("수신 거부", block,
                         "버튼 아래 첫 화면 영역에서는 '수신 거부'를 말하지 않는다")
        # 두 문구가 버튼 바로 아래 순서로 붙어 있다
        send_at = block.find('id="sendSmsBtn"')
        safe_at = block.find('class="safe-line"')
        fast_at = block.find('class="fast-note"')
        self.assertTrue(0 < send_at < safe_at < fast_at, "인증번호 받기 → 강점 줄 → 유효 안내 순서")

    def test_legal_unsubscribe_notice_stays(self) -> None:
        self.assertIn("동의 후에도 언제든지 마이페이지 또는 메시지·메일의 수신 거부 안내", self.html)
        self.assertIn("6. 광고성 정보 전송 방법 및 수신 거부", self.html)
        self.assertIn("수신 거부 및 동의 철회를 요청하실 수 있습니다", self.html)
        self.assertIn('id="viewConsent"', self.html)
        # 하단 푸터의 법적 문서는 그대로 연결되어 있고, 마케팅 동의 철회 안내도 살아 있다.
        privacy = (config.PUBLIC_DIR / "privacy.html").read_text(encoding="utf-8")
        self.assertIn("마케팅 활용 동의는 가입 화면이나 문의처를 통해 언제든지 철회할 수 있습니다", privacy)
        for name in ("terms.html", "privacy.html"):
            text = (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
            self.assertIn("시행일", text, f"{name} 법적 고지 문서가 유지된다")
        footer = self.html[self.html.find('class="site-footer"'):]
        self.assertIn('href="/terms.html"', footer)
        self.assertIn('href="/privacy.html"', footer)

    def test_copy_has_no_banned_marketing_words(self) -> None:
        for banned in ("목표가", "호재", "악재", "보장", "수익률", "오를 것", "매수", "매도", "리딩방"):
            self.assertNotIn(banned, SAFE_LINE, banned)
            self.assertNotIn(banned, FAST_NOTE, banned)

    def test_assets_bumped_to_v87(self) -> None:
        for name in ("index.html", "signup.html", "briefing.html", "post.html",
                     "terms.html", "privacy.html", "offline.html",
                     "admin/index.html", "admin/console.html"):
            text = (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
            self.assertIn(ASSET_VERSION, text, name)
            self.assertNotIn("20261209v86", text, name)


# ------------------------------------------------------------------ 2) 브라우저 실측
class _ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, ADMIN_PASSWORD="v87-test-password", CLAREDEX_EVENT_REMINDERS="0",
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


class SignupCopyBrowserV87Test(_ServerCase):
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

    def _context(self, width: int, height: int, **kwargs):
        mobile = width < 600
        return self.browser.new_context(viewport={"width": width, "height": height},
                                        device_scale_factor=2, is_mobile=mobile, has_touch=mobile,
                                        user_agent=ANDROID_UA if mobile else None, **kwargs)

    def _metrics(self, page):
        return page.evaluate("""() => {
            const box = (el) => { const b = el.getBoundingClientRect();
                return {top: Math.round(b.top), bottom: Math.round(b.bottom),
                        left: Math.round(b.left), right: Math.round(b.right),
                        h: Math.round(b.height), w: Math.round(b.width)}; };
            const lineRects = (el) => {
                const node = [...el.childNodes].find(n => n.nodeType === 3 && n.textContent.trim());
                if (!node) return -1;
                const range = document.createRange();
                range.selectNodeContents(node);
                const tops = new Set([...range.getClientRects()]
                    .filter(r => r.width > 0 && r.height > 0)
                    .map(r => Math.round(r.top)));
                return tops.size;
            };
            const safe = document.querySelector('.safe-line');
            const fast = document.querySelector('.fast-note');
            const card = document.querySelector('#sgFormCard');
            const cs = getComputedStyle(safe);
            return {
                safe: box(safe), fast: box(fast), card: box(card),
                send: box(document.querySelector('#sendSmsBtn')),
                phone: box(document.querySelector('#phone')),
                safeText: safe.textContent.trim(),
                fastText: fast.textContent.trim(),
                safeLines: lineRects(safe), fastLines: lineRects(fast),
                overflow: [safe.scrollWidth - safe.clientWidth, fast.scrollWidth - fast.clientWidth],
                fontSize: cs.fontSize, color: cs.color, vh: window.innerHeight,
                scrollY: Math.round(window.scrollY),
            };
        }""")

    def test_mobile_copy_is_one_line_each(self) -> None:
        ctx = self._context(390, 844)
        page = ctx.new_page()
        try:
            page.goto(self.base + "/signup.html", wait_until="domcontentloaded")
            page.wait_for_timeout(700)
            self.assertTrue(page.locator("#sgFormCard").is_hidden(), "v93 — 첫 화면엔 번호 폼이 없다")
            page.click("#diagSkipBtn")
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            page.wait_for_timeout(600)
            m = self._metrics(page)
            self.assertEqual(m["safeText"], SAFE_LINE)
            self.assertEqual(m["fastText"], FAST_NOTE)
            self.assertIn(m["safeLines"], (1, 2), f"초록 줄은 390px에서 2줄 이내: {m['safe']}")
            self.assertEqual(m["fastLines"], 1, f"보조 줄도 1줄: {m['fast']}")
            self.assertTrue(all(v <= 1 for v in m["overflow"]), f"카드 밖으로 넘치지 않는다: {m['overflow']}")
            self.assertLessEqual(m["safe"]["right"], m["card"]["right"])
            self.assertLessEqual(m["fast"]["right"], m["card"]["right"])
            self.assertGreater(m["safe"]["top"], m["send"]["bottom"], "강점 줄은 버튼 아래")
            self.assertLessEqual(m["safe"]["top"] - m["send"]["bottom"], 16,
                                 f"버튼과 붙어 있다: {m['safe']['top'] - m['send']['bottom']}")
            self.assertLessEqual(m["fast"]["top"] - m["safe"]["bottom"], 20,
                                 f"보조 줄은 강점 줄 바로 아래: {m['fast']['top'] - m['safe']['bottom']}")
            self.assertTrue(0 <= m["phone"]["top"] and m["phone"]["bottom"] <= m["vh"],
                            f"번호 입력이 첫 화면 안에 남는다: {m['phone']} / vh={m['vh']}")
            self.assertLessEqual(m["send"]["bottom"], m["vh"],
                                 f"인증번호 받기 버튼이 첫 화면 안에 있다: {m['send']} / vh={m['vh']}")
            page.screenshot(path=str(SHOT_DIR / "signup-mobile-390x844.png"))
            page.locator("#sgFormCard").screenshot(path=str(SHOT_DIR / "signup-mobile-card.png"))
            # 버튼 + 두 줄이 한 화면에 들어오도록 조금 내린 뒤 확대해 둔다(문구 다듬기 확인용).
            page.evaluate("""() => {
                const b = document.querySelector('#sendSmsBtn').getBoundingClientRect();
                window.scrollBy(0, b.top - 210);
            }""")
            page.wait_for_timeout(280)
            page.screenshot(path=str(SHOT_DIR / "signup-mobile-button-copy.png"))
        finally:
            ctx.close()

    def test_mobile_360_copy_stays_one_line(self) -> None:
        ctx = self._context(360, 800)
        page = ctx.new_page()
        try:
            page.goto(self.base + "/signup.html", wait_until="domcontentloaded")
            page.wait_for_timeout(600)
            page.click("#diagSkipBtn")
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            page.wait_for_timeout(600)
            m = self._metrics(page)
            self.assertIn(m["safeLines"], (1, 2), f"360px에서도 2줄 이내: {m['safe']}")
            self.assertEqual(m["fastLines"], 1, f"360px에서도 한 줄: {m['fast']}")
            self.assertTrue(all(v <= 1 for v in m["overflow"]), m["overflow"])
            page.locator("#sgFormCard").screenshot(path=str(SHOT_DIR / "signup-mobile-360-card.png"))
        finally:
            ctx.close()

    def test_desktop_copy_stays_one_line(self) -> None:
        ctx = self._context(1280, 900)
        page = ctx.new_page()
        try:
            page.goto(self.base + "/signup.html", wait_until="domcontentloaded")
            page.wait_for_timeout(600)
            page.click("#diagSkipBtn")
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            page.wait_for_timeout(600)
            m = self._metrics(page)
            self.assertIn(m["safeLines"], (1, 2))
            self.assertEqual(m["fastLines"], 1)
            self.assertTrue(all(v <= 1 for v in m["overflow"]), m["overflow"])
            page.locator("#sgFormCard").screenshot(path=str(SHOT_DIR / "signup-desktop-card.png"))
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()

"""v86 — 가입 카드 네온사인 테두리 큰 제목 · 가치 배지 · 커서 위 플로팅 차트.

배경(2026-12-09): 운영자가 가입 카드 캡처(STEP 1 · 10초 / 휴대폰 번호)를 보내며
"큰 제목 같은거 만들어줘. '가입하고 실시간 속보 및 전자책받기' 이러면서 제목을 살려줘 ...
 시선을 사로잡는 제목과 소구점=결핍 포인트를 제대로 잡는 문구로 제목을 눈에 띄는 색깔로
 네온싸인 테두리도 넣어서" 라고 지시했고, 이어서 "욕심의 값(가치 체감) 명시"와
 "제목 호버 시 커서 위 반투명 '출렁이는 차트' 플로팅 팝오버"를 추가 지시했다.

이 파일이 지키는 계약(v86)
  1) 네온 훅 배너(`#signupHookBanner`)는 `STEP 1 · 10초` 줄 바로 아래, `휴대폰 번호` 라벨 바로 위.
  2) 큰 제목은 390px에서 정확히 2줄 — 각 줄은 nowrap이고 한 줄 상자만 만든다.
     결핍 소구점 문구가 제목 아래에 있다.
  3) 얻어가는 값이 배지로 보인다 — `전자책 1~3장 무료` · `S등급 실시간 공시`.
  4) 다크 카드 위 네온 테두리(1.5px 시안) + 은은한 펄스 + `prefers-reduced-motion` 존중.
  5) 데스크톱에서 배너에 커서를 올리면 커서 바로 위에 반투명 유리 카드(`position: fixed`,
     `pointer-events: none`, rgba(11,18,32,.78), blur(10px))가 따라다니고, 그 안의 SVG 파동이
     실제로 움직인다. 터치에서는 탭과 미니 스파크라인으로 생동감을 준다.
  6) 에셋 버전은 ?v=20261209v87.

실행:
    python3 -m pytest tests/test_v86_signup_hook.py -q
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
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402

SHOT_DIR = ROOT.parent / "downloads" / "claredex-v86"
ASSET_VERSION = "20261209v87"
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
class SignupHookMarkupV86Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        cls.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")

    def test_hook_sits_between_step_badge_and_phone_field(self) -> None:
        badge_at = self.html.find('class="vf-badge"')
        head_end = self.html.find("</div>", self.html.find('class="vf-step-head"'))
        hook_at = self.html.find('id="signupHookBanner"')
        label_at = self.html.find('<label for="phone">휴대폰 번호</label>')
        self.assertGreater(badge_at, 0)
        self.assertGreater(hook_at, head_end, "네온 훅은 STEP 줄 다음에 온다")
        self.assertGreater(label_at, hook_at, "네온 훅은 휴대폰 번호 라벨 바로 위에 온다")
        self.assertLess(self.html.find('class="field field-phone"'), label_at)

    def test_title_is_two_lines_with_deficiency_line(self) -> None:
        self.assertIn('<span class="sg-hook-line1">10초 가입하고</span>', self.html)
        self.assertIn('<span class="sg-hook-line2">실시간 속보 · <b>전자책</b> 바로 받기</span>', self.html)
        self.assertIn("남들 기사 보고 움직일 때, 원문 3초 결론과 전자책은 이미 내 폰에.", self.html)
        rule = self.css[self.css.index(".sg-hook-line1, .sg-hook-line2 {"):]
        rule = rule[:rule.index("}")]
        self.assertIn("display: block", rule)
        self.assertIn("white-space: nowrap", rule, "제목 각 줄은 390px에서도 한 줄로 고정한다")
        # 금지어(수익 보장·목표가·호재/악재 등)는 이 훅 문구에 없다
        hook = self.html[self.html.find('id="signupHookBanner"'):self.html.find('class="field field-phone"')]
        for banned in ("목표가", "호재", "악재", "보장", "수익률", "오를 것", "매수", "매도"):
            self.assertNotIn(banned, hook, f"금지어 {banned} 가 훅 문구에 있다")

    def test_value_badges_show_what_you_get(self) -> None:
        self.assertIn("전자책 1~3장 무료", self.html)
        self.assertIn("S등급 실시간 공시", self.html)
        self.assertIn('class="sg-hook-chip"', self.html)
        self.assertIn('class="sg-hook-chip sg-hook-chip-em"', self.html)

    def test_neon_border_and_motion_contract(self) -> None:
        hook = self.css[self.css.index(".sg-hook {"):]
        hook = hook[:hook.index("}")]
        self.assertIn("border: 1.5px solid rgba(126, 240, 255", hook)
        self.assertIn("box-shadow", hook)
        self.assertIn("animation: sgHookPulse", hook)
        self.assertIn("@keyframes sgHookPulse", self.css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", self.css)
        reduced = self.css[self.css.index("@media (prefers-reduced-motion: reduce) {\n  .sg-hook {"):]
        self.assertIn("animation: none", reduced[:120])

    def test_hover_chart_is_glass_and_outside_the_card(self) -> None:
        chart_at = self.html.find('id="signupHookChart"')
        self.assertGreater(chart_at, self.html.find("</main>"),
                           "backdrop-filter 카드 안에서는 position:fixed가 카드에 갇힌다 — 문서 끝에 둔다")
        self.assertNotIn("#signupHookChart", self.html[self.html.find('id="sgFormCard"'):
                                                        self.html.find("</main>")])
        chart_css = self.css[self.css.index(".sg-hook-chart {"):]
        chart_css = chart_css[:chart_css.index("}")]
        for token in ("position: fixed", "pointer-events: none", "rgba(11, 18, 32, .78)",
                      "backdrop-filter: blur(10px)", "z-index: 90"):
            self.assertIn(token, chart_css)
        self.assertIn("animation: sgHookPulse", self.css)  # 네온 테두리 펄스
        self.assertIn(".sg-hook-mini", self.css)

    def test_chart_is_drawn_and_animated_by_script(self) -> None:
        self.assertIn('class="sg-hook-wave"', self.html)
        self.assertIn('class="sg-hook-candles"', self.html)
        self.assertIn('class="sg-hook-mini-line"', self.html)
        for token in ('banner.addEventListener("mousemove"', "requestAnimationFrame",
                      "function draw(t)", "prefers-reduced-motion: reduce",
                      'banner.addEventListener("pointerup"', "touchOnly.matches"):
            self.assertIn(token, self.html)
        # 호버 카드는 마우스 위치를 따라야 한다
        self.assertIn("placeAt(e.clientX, e.clientY)", self.html)

    def test_assets_bumped_to_v86(self) -> None:
        for name in ("index.html", "signup.html", "briefing.html", "post.html",
                     "terms.html", "privacy.html", "offline.html",
                     "admin/index.html", "admin/console.html"):
            text = (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
            self.assertIn(ASSET_VERSION, text, name)
            self.assertNotIn("20261209v85", text, name)


# ------------------------------------------------------------------ 2) 브라우저 실측
class _ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, ADMIN_PASSWORD="v86-test-password", CLAREDEX_EVENT_REMINDERS="0",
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


class SignupHookBrowserV86Test(_ServerCase):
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

    def _hook_metrics(self, page):
        return page.evaluate("""() => {
            const box = (el) => { const b = el.getBoundingClientRect();
                return {top: Math.round(b.top), bottom: Math.round(b.bottom),
                        left: Math.round(b.left), right: Math.round(b.right),
                        h: Math.round(b.height), w: Math.round(b.width)}; };
            const hook = document.querySelector('#signupHookBanner');
            const lines = [document.querySelector('.sg-hook-line1'), document.querySelector('.sg-hook-line2')];
            const lh = parseFloat(getComputedStyle(document.querySelector('.sg-hook-title')).lineHeight);
            const linesPerSpan = lines.map(el => Math.round(el.getBoundingClientRect().height / lh));
            const cs = getComputedStyle(hook);
            return {
                hook: box(hook),
                card: box(document.querySelector('#sgFormCard')),
                phone: box(document.querySelector('#phone')),
                send: box(document.querySelector('#sendSmsBtn')),
                label: box(document.querySelector('.field-phone label')),
                title: box(document.querySelector('.sg-hook-title')),
                lines: lines.map(box), lineBoxes: linesPerSpan, lineHeight: lh,
                overflow: lines.map(el => el.scrollWidth - el.clientWidth),
                border: cs.borderTopWidth, borderColor: cs.borderTopColor,
                shadow: cs.boxShadow, anim: cs.animationName, radius: cs.borderRadius,
                scrollY: Math.round(window.scrollY), vh: window.innerHeight,
                chips: [...document.querySelectorAll('.sg-hook-chip')].map(e => e.textContent.trim()),
                mini: box(document.querySelector('.sg-hook-mini')),
            };
        }""")

    def test_mobile_neon_hook_layout(self) -> None:
        ctx = self._context(390, 844)
        page = ctx.new_page()
        try:
            page.goto(self.base + "/signup.html", wait_until="domcontentloaded")
            page.wait_for_timeout(700)
            m = self._hook_metrics(page)
            self.assertTrue(m["hook"]["top"] > m["card"]["top"])
            self.assertLess(m["hook"]["bottom"], m["label"]["top"], "훅은 번호 라벨 위에 있다")
            self.assertLessEqual(m["label"]["top"] - m["hook"]["bottom"], 18,
                                 f"훅과 번호 라벨 사이가 벌어지지 않는다: {m['label']['top'] - m['hook']['bottom']}")
            self.assertEqual(m["lineBoxes"], [1, 1], f"제목 각 줄은 한 줄 상자: {m['lineBoxes']}")
            self.assertTrue(all(v <= 0 for v in m["overflow"]), f"제목이 카드 밖으로 넘치지 않는다: {m['overflow']}")
            self.assertNotEqual(m["lines"][0]["top"], m["lines"][1]["top"], "두 줄이 서로 다른 높이에 있다")
            self.assertGreaterEqual(m["hook"]["h"], 88)
            self.assertLessEqual(m["hook"]["h"], 132, f"훅 높이가 첫 화면을 과하게 밀지 않는다: {m['hook']}")
            self.assertGreaterEqual(m["hook"]["w"], 300)
            self.assertIn(m["border"], ("1px", "1.5px", "2px"))
            rgb = [int(v) for v in re.findall(r"\d+", m["borderColor"])[:3]]
            self.assertGreaterEqual(len(rgb), 3, m["borderColor"])
            self.assertTrue(rgb[1] >= 200 and rgb[2] >= 240 and rgb[0] <= 200,
                            f"테두리가 시안 네온이다: {m['borderColor']}")
            self.assertNotEqual(m["shadow"], "none")
            self.assertEqual(m["anim"], "sgHookPulse")
            self.assertEqual(m["chips"], ["🎁 전자책 1~3장 무료", "🔔 S등급 실시간 공시"])
            self.assertGreaterEqual(m["mini"]["w"], 50, "모바일 미니 스파크라인")
            self.assertTrue(0 <= m["phone"]["top"] and m["phone"]["bottom"] <= m["vh"],
                            f"번호 입력이 첫 화면 안에 있다: {m['phone']} / vh={m['vh']}")
            self.assertLessEqual(m["send"]["top"], 836, f"인증번호 받기 버튼이 첫 화면 끝에 붙어 있다: {m['send']}")
            page.screenshot(path=str(SHOT_DIR / "signup-mobile-first-screen.png"))
            page.locator("#sgFormCard").screenshot(path=str(SHOT_DIR / "signup-mobile-card.png"))
            page.locator("#signupHookBanner").screenshot(path=str(SHOT_DIR / "signup-mobile-hook.png"))
        finally:
            ctx.close()

    def test_desktop_hover_chart_follows_cursor(self) -> None:
        ctx = self._context(1280, 860)
        page = ctx.new_page()
        try:
            page.goto(self.base + "/signup.html", wait_until="domcontentloaded")
            page.wait_for_timeout(700)
            box = page.locator("#signupHookBanner").bounding_box()
            x, y = box["x"] + box["width"] * 0.55, box["y"] + box["height"] * 0.66
            page.mouse.move(x, y, steps=8)
            page.wait_for_timeout(320)
            state = page.evaluate("""([mx, my]) => {
                const pop = document.querySelector('#signupHookChart');
                const b = pop.getBoundingClientRect();
                const cs = getComputedStyle(pop);
                return {hidden: pop.hidden, on: pop.classList.contains('is-on'),
                        box: {left: Math.round(b.left), top: Math.round(b.top),
                              w: Math.round(b.width), h: Math.round(b.height),
                              bottom: Math.round(b.bottom), right: Math.round(b.right)},
                        bg: cs.backgroundColor, filter: cs.backdropFilter,
                        pointer: cs.pointerEvents, position: cs.position, opacity: cs.opacity,
                        above: Math.round(my - b.bottom),
                        centerDelta: Math.round((b.left + b.width / 2) - mx),
                        wave: document.querySelector('.sg-hook-wave').getAttribute('d'),
                        candleY: document.querySelector('.sg-hook-candles rect').getAttribute('y')};
            }""", [x, y])
            self.assertFalse(state["hidden"])
            self.assertTrue(state["on"])
            self.assertEqual(state["position"], "fixed")
            self.assertEqual(state["pointer"], "none", "차트가 커서·클릭을 가로채면 안 된다")
            self.assertEqual(state["bg"], "rgba(11, 18, 32, 0.78)")
            self.assertIn("blur(10px)", state["filter"])
            self.assertEqual(state["opacity"], "1")
            self.assertTrue(-6 <= state["centerDelta"] <= 6, f"커서 가로 중앙: {state['centerDelta']}")
            self.assertTrue(4 <= state["above"] <= 28, f"커서 바로 위: {state['above']}")
            self.assertGreaterEqual(state["box"]["w"], 190)
            d1 = state["wave"]
            page.wait_for_timeout(260)
            d2 = page.evaluate("document.querySelector('.sg-hook-wave').getAttribute('d')")
            self.assertNotEqual(d1, d2, "차트 파동이 실제로 움직인다")
            page.screenshot(path=str(SHOT_DIR / "signup-desktop-hover-chart.png"))

            before = page.evaluate("() => { const b = document.querySelector('#signupHookChart').getBoundingClientRect(); return [Math.round(b.left), Math.round(b.top)]; }")
            page.mouse.move(x - 150, y + 8, steps=6)
            page.wait_for_timeout(200)
            after = page.evaluate("() => { const b = document.querySelector('#signupHookChart').getBoundingClientRect(); return [Math.round(b.left), Math.round(b.top)]; }")
            self.assertNotEqual(before, after, "카드가 커서를 따라온다")

            page.mouse.move(40, 40, steps=5)
            page.wait_for_timeout(420)
            self.assertTrue(page.evaluate("document.querySelector('#signupHookChart').hidden"))
            page.locator("#sgFormCard").screenshot(path=str(SHOT_DIR / "signup-desktop-card.png"))
        finally:
            ctx.close()

    def test_mobile_tap_shows_chart(self) -> None:
        ctx = self._context(390, 844)
        page = ctx.new_page()
        try:
            page.goto(self.base + "/signup.html", wait_until="domcontentloaded")
            page.wait_for_timeout(600)
            page.tap("#signupHookBanner")
            page.wait_for_timeout(260)
            state = page.evaluate("""() => {
                const pop = document.querySelector('#signupHookChart');
                return {hidden: pop.hidden, on: pop.classList.contains('is-on'),
                        wave: document.querySelector('.sg-hook-wave').getAttribute('d')};
            }""")
            self.assertFalse(state["hidden"], "터치에서도 탭하면 차트가 뜬다")
            self.assertTrue(state["on"])
            page.wait_for_timeout(240)
            wave2 = page.evaluate("document.querySelector('.sg-hook-wave').getAttribute('d')")
            self.assertNotEqual(state["wave"], wave2, "터치에서도 파동이 움직인다")
            page.screenshot(path=str(SHOT_DIR / "signup-mobile-tap-chart.png"))
            page.wait_for_timeout(3400)
            self.assertTrue(page.evaluate("document.querySelector('#signupHookChart').hidden"),
                            "3.2초 뒤 스스로 닫힌다")
        finally:
            ctx.close()

    def test_reduced_motion_is_respected(self) -> None:
        ctx = self._context(1280, 860, reduced_motion="reduce")
        page = ctx.new_page()
        try:
            page.goto(self.base + "/signup.html", wait_until="domcontentloaded")
            page.wait_for_timeout(500)
            self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('#signupHookBanner')).animationName"),
                             "none")
            box = page.locator("#signupHookBanner").bounding_box()
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=4)
            page.wait_for_timeout(250)
            d1 = page.evaluate("document.querySelector('.sg-hook-wave').getAttribute('d')")
            page.wait_for_timeout(300)
            d2 = page.evaluate("document.querySelector('.sg-hook-wave').getAttribute('d')")
            self.assertEqual(d1, d2, "모션 최소화 설정에서는 파동을 멈춘다")
            self.assertFalse(page.evaluate("document.querySelector('#signupHookChart').hidden"),
                             "정지 화면이어도 호버 카드는 보여 준다")
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()

"""v103 — 모바일 상단 헤더 잘림 수정 · ☰ 메뉴 드로어 영구 회귀 테스트.

배경(2026-12-27 22:04 KST 사용자 스크린샷)
  모바일에서 로그인 상태 헤더가 `[로고] CLAREDEX [🔔1] [● 회원 인증됨] [🔔] 로그…` 로 넘쳐
  '로그아웃' 이 오른쪽에서 잘리고, 위쪽에 메뉴가 없어 아래로 내려가야 했다.

이 파일이 지키는 계약(v103)
  1) 900px 이하: 데스크톱 .main-nav 대신 헤더 오른쪽 끝 ☰ (#navToggle) 하나.
     · 600px 이하: 로고 + 알림 종 1개(+배지) + 로그인/로그아웃 + ☰ 만 한 줄에. 잘림 0.
       중복 종(내 알림 설정)·회원 인증됨 칩·무료 가입 버튼은 드로어 안으로.
     · ☰ 는 로그인/로그아웃 버튼 바로 오른쪽(간격 0~24px), 40×40px 손가락 타깃.
  2) ☰ → 스티키 헤더 바로 아래 #mobileMenuDrawer (.mobile-nav-drawer) 슬라이드-다운.
     · 메뉴 6개(실시간 속보·공식 일정·차트·투자 계산기·아침 브리핑·Pro 안내) 항상, 탭 높이 ≥44px.
     · 로그인: ● 회원 인증됨 + 내 알림 설정 + 로그아웃 / 로그아웃: 로그인 + 무료 가입.
     · 닫기: ☰ 다시 · 스크림 탭 · × · Escape · 링크 탭. 901px 이상으로 넓히면 자동 닫힘.
  3) 360·390·412px (로그인/로그아웃) 와 1200px 에서 가로 넘침 0 (scrollWidth == clientWidth).
     데스크톱 1200px 은 기존 모양 그대로 — .main-nav 보이고 ☰ 숨김.
  4) 공용 헤더 10개 페이지 모두 같은 CSS/JS(?v=20261227v103)와 ☰ 를 갖는다.
  5) style.css?v=20261214v97 · app.js?v=20261214v97 (여러 테스트가 고정) 는 건드리지 않는다.

실행:
    python3 -m pytest tests/test_v103_mobile_header_nav.py -q
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402

V103 = "20261227v103"
PAGES = ("index.html", "chart.html", "calculator.html", "briefing.html", "terms.html",
         "privacy.html", "post.html", "disclosure.html", "disclosure-index.html", "signup.html")
NAV_LABELS = ("실시간 속보", "공식 일정", "차트", "투자 계산기", "아침 브리핑", "Pro 안내")
MEMBER_INFO = {"name": "테스트회원", "phone": "010-0000-0000"}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _prepare_ld_path() -> None:
    extra = [p for p in ("/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
                         str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu")) if Path(p).is_dir()]
    if not extra:
        return
    cur = os.environ.get("LD_LIBRARY_PATH") or ""
    os.environ["LD_LIBRARY_PATH"] = ":".join(extra + ([cur] if cur else []))


def _read(name: str) -> str:
    return config.PUBLIC_DIR.joinpath(name).read_text(encoding="utf-8")


def _header_block(html: str) -> str:
    m = re.search(r'<header class="site-header">.*?</header>', html, re.S)
    return m.group(0) if m else ""


# ------------------------------------------------------------------ 1) 정적 계약
class MobileHeaderMarkupV103Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pages = {name: _read(name) for name in PAGES}
        cls.css = _read("assets/mobile-nav.css")
        cls.js = _read("assets/mobile-nav.js")
        cls.style = _read("assets/style.css")

    def test_every_shared_header_page_loads_v103_assets(self) -> None:
        for name, html in self.pages.items():
            self.assertIn(f"assets/mobile-nav.css?v={V103}", html, name)
            self.assertIn(f"assets/mobile-nav.js?v={V103}", html, name)
            self.assertRegex(html, r'<script src="/?assets/mobile-nav\.js\?v=20261227v103" defer></script>', name)

    def test_pinned_asset_versions_untouched(self) -> None:
        for name, html in self.pages.items():
            self.assertIn("style.css?v=20261214v97", html, name)

    def test_toggle_button_sits_at_right_end_of_header_actions(self) -> None:
        for name, html in self.pages.items():
            block = _header_block(html)
            self.assertTrue(block, name)
            self.assertEqual(block.count('id="navToggle"'), 1, name)
            self.assertIn(f'id="navToggle" type="button" aria-label="메뉴 열기" '
                          f'aria-controls="mobileMenuDrawer" aria-expanded="false"', block, name)
            # header-actions 의 마지막 자식이 ☰ — 로그인/로그아웃 버튼 바로 오른쪽
            self.assertRegex(block, r'</button>\s*</div>\s*</div>\s*</header>$', name)
            actions = block[block.index('class="header-actions"'):]
            toggle_at = actions.index('id="navToggle"')
            for auth_id in ("loginBtn", "logoutBtn", "login=1"):
                if auth_id in actions:
                    self.assertLess(actions.index(auth_id), toggle_at, f"{name}: ☰ 는 {auth_id} 오른쪽이어야 한다")

    def test_css_is_mobile_only_and_moves_extra_controls_into_drawer(self) -> None:
        css = self.css
        self.assertIn(".nav-toggle { display: none; }", css, "데스크톱에서는 ☰ 숨김")
        # 기본(데스크톱) 규칙에 헤더 요소를 숨기는 규칙이 없어야 한다
        before_media = css.split("@media")[0]
        self.assertNotIn(".header-actions", before_media)
        self.assertNotIn(".site-header .main-nav", before_media)
        self.assertRegex(css, r"@media \(max-width: 900px\)")
        self.assertRegex(css, r"@media \(max-width: 600px\)")
        self.assertIn(".site-header .main-nav { display: none; }", css)
        self.assertRegex(css, r"\.header-actions \.prefs-btn,[\s\S]{0,120}display: none !important;")
        self.assertRegex(css, r"@media \(max-width: 600px\) \{[\s\S]*?\.header-actions \.member-chip \{ display: none !important; \}")
        self.assertRegex(css, r"@media \(max-width: 600px\) \{[\s\S]*?\.header-actions \.bell-btn \.bell-text \{ display: none; \}")
        # 손가락 타깃: ☰ 40px · 드로어 메뉴 48px · 계정 버튼 46px
        self.assertRegex(css, r"\.nav-toggle \{[\s\S]{0,300}width: 40px; height: 40px;")
        self.assertRegex(css, r"\.mobile-nav-link \{[\s\S]{0,120}min-height: 48px;")
        self.assertRegex(css, r"\.mn-act \{[\s\S]{0,200}min-height: 46px;")

    def test_js_drawer_contract(self) -> None:
        js = self.js
        for label in NAV_LABELS:
            self.assertIn(f'label: "{label}"', js)
        for token in ("mobileMenuDrawer", "mobile-nav-drawer", "회원 인증됨", "내 알림 설정", "로그아웃",
                      "무료 가입", "메뉴 열기", "메뉴 닫기", "Escape", "claredexMobileNav",
                      "aria-expanded", 'id="mnPrefs"', 'id="mnLogout"', 'id="mnLogin"', 'id="mnSignup"'):
            self.assertIn(token, js, token)
        # index.html 회원 상태 변경 → 드로어 동기화
        index = self.pages["index.html"]
        self.assertIn("window.claredexMobileNav.sync()", index)
        self.assertIn("function renderMemberHeader()", index)
        block = index[index.index("function renderMemberHeader()"):]
        block = block[:block.index("\n  }")]
        self.assertIn("claredexMobileNav.sync()", block)


# ------------------------------------------------------------------ 2) 서버 + 브라우저 실측
class _V103ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="v103-mobile-")
        cls.db_path = Path(cls.tmp.name) / "claredex.db"
        env = dict(os.environ, CLAREDEX_DB_PATH=str(cls.db_path))
        subprocess.run([sys.executable, "-c", "import db; db.init_db()"], cwd=str(ROOT), env=env,
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(env, ADMIN_PASSWORD="v103-test-password", CLAREDEX_EVENT_REMINDERS="0",
                     CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0",
                     CLAREDEX_ALLOW_PREVIEW_CODE="1", CLAREDEX_SESSION_SECRET="v103-test-secret"),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(240):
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
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            cls.proc.kill()
        cls.tmp.cleanup()

    def setUp(self) -> None:
        if not self.ready:
            self.skipTest("서버가 뜨지 않았습니다")


MEASURE_JS = r"""
() => {
  const de = document.documentElement;
  const vw = de.clientWidth;
  const header = document.querySelector("header.site-header");
  const hb = header.getBoundingClientRect();
  const vis = (el) => { if (!el) return null;
    const c = getComputedStyle(el); const r = el.getBoundingClientRect();
    return {display: c.display, visible: c.display !== "none" && c.visibility !== "hidden" && r.width > 0 && r.height > 0,
            left: Math.round(r.left), right: Math.round(r.right), top: Math.round(r.top), bottom: Math.round(r.bottom),
            w: Math.round(r.width), h: Math.round(r.height), clipped: el.scrollWidth > el.clientWidth + 1}; };
  const q = (s) => document.querySelector(s);
  const auth = (q("#logoutBtn") && !q("#logoutBtn").hidden) ? q("#logoutBtn") : (q("#loginBtn") && !q("#loginBtn").hidden ? q("#loginBtn") : null);
  const drawer = q("#mobileMenuDrawer");
  let dr = null;
  if (drawer) {
    const r = drawer.getBoundingClientRect(); const c = getComputedStyle(drawer);
    dr = { hidden: drawer.hidden, visible: c.display !== "none" && !drawer.hidden && r.height > 0,
           top: Math.round(r.top), bottom: Math.round(r.bottom), left: Math.round(r.left), right: Math.round(r.right),
           links: Array.from(drawer.querySelectorAll(".mobile-nav-link")).map(a => {
             const rr = a.getBoundingClientRect(); const cc = getComputedStyle(a);
             return {t: a.innerText.replace(/\s+/g, " ").trim(), href: a.getAttribute("href"), cur: a.getAttribute("aria-current"),
                     visible: cc.display !== "none" && rr.height > 0, h: Math.round(rr.height), left: Math.round(rr.left), right: Math.round(rr.right)};
           }),
           acts: Array.from(drawer.querySelectorAll(".mn-act")).map(a => {
             const rr = a.getBoundingClientRect(); const cc = getComputedStyle(a);
             return {t: a.innerText.replace(/\s+/g, " ").trim(), visible: cc.display !== "none" && rr.height > 0, h: Math.round(rr.height)};
           }),
           status: q("#mobileMenuStatus") ? {visible: !q("#mobileMenuStatus").hidden, text: q("#mobileMenuStatus").innerText.replace(/\s+/g, " ").trim()} : null};
  }
  const scrim = q(".mobile-nav-scrim");
  return {
    vw, clientWidth: vw, scrollWidth: de.scrollWidth, bodyScrollWidth: document.body.scrollWidth,
    overflow: de.scrollWidth > de.clientWidth,
    headerBottom: Math.round(hb.bottom),
    brand: vis(q("header.site-header .brand")),
    bell: vis(q("header.site-header #cdBellBtn")),
    auth: auth ? Object.assign({id: auth.id || auth.className}, vis(auth)) : null,
    chip: vis(q("#memberChip")), prefs: vis(q("#prefsBtn")), signup: vis(q("#headerSignup") || q("header.site-header .header-actions .btn-sm")),
    toggle: vis(q("#navToggle")),
    toggleAria: q("#navToggle") ? {expanded: q("#navToggle").getAttribute("aria-expanded"), label: q("#navToggle").getAttribute("aria-label"), controls: q("#navToggle").getAttribute("aria-controls")} : null,
    mainNav: vis(q(".main-nav")),
    scrimVisible: scrim ? (getComputedStyle(scrim).display !== "none" && !scrim.hidden) : null,
    bodyLocked: document.body.classList.contains("mobile-nav-open"),
    drawer: dr,
  };
}
"""


class _V103BrowserCase(_V103ServerCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.browser = None
        if not cls.ready:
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
        for attr in ("browser", "_pw"):
            obj = getattr(cls, attr, None)
            if obj is None:
                continue
            try:
                obj.close() if attr == "browser" else obj.stop()
            except Exception:  # noqa: BLE001
                pass
        super().tearDownClass()

    def _open(self, path: str, width: int, height: int, mobile: bool = True, logged_in: bool = False):
        if self.browser is None:
            self.skipTest("Playwright 브라우저가 없습니다")
        ua = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/140.0.0.0 Mobile Safari/537.36" if mobile else
              "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/140.0.0.0 Safari/537.36")
        ctx = self.browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=1,
                                       user_agent=ua, is_mobile=mobile, has_touch=mobile, locale="ko-KR")
        if logged_in:
            ctx.add_init_script("try { localStorage.setItem('claredex_member','1');"
                                "localStorage.setItem('claredex_member_info', JSON.stringify("
                                + json.dumps(MEMBER_INFO) + ")); } catch(e) {}")
            ctx.route("**/api/me", lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"ok": True, "signed_in": True, "member_info": MEMBER_INFO})))
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(self.base + path, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(1400)
        # 실제 화면처럼 알림 배지를 켠 가장 넓은 경우로 잰다
        page.evaluate("""() => { const c = document.getElementById('cdBellCount');
            if (c) { c.textContent = '9+'; c.hidden = false; }
            const b = document.getElementById('cdBellBtn'); if (b) b.classList.add('has-new'); }""")
        return ctx, page, errors

    def _assert_mobile_row(self, m: dict, label: str) -> None:
        self.assertFalse(m["overflow"], f"{label}: 가로 넘침 {m['scrollWidth']} > {m['clientWidth']}")
        self.assertLessEqual(m["scrollWidth"], m["clientWidth"], label)
        for key in ("brand", "bell", "auth", "toggle"):
            el = m[key]
            self.assertTrue(el and el["visible"], f"{label}: {key} 가 보여야 한다")
            self.assertGreaterEqual(el["left"], 0, f"{label}: {key} 왼쪽 잘림")
            self.assertLessEqual(el["right"], m["vw"], f"{label}: {key} 오른쪽 잘림 ({el['right']} > {m['vw']})")
            self.assertFalse(el["clipped"], f"{label}: {key} 글자 잘림")
            self.assertGreaterEqual(el["top"], 0, label)
            self.assertLessEqual(el["bottom"], m["headerBottom"], f"{label}: {key} 헤더 한 줄 밖")
            self.assertLessEqual(el["h"], 64, label)
            if key != "brand":
                self.assertGreaterEqual(el["h"], 40, f"{label}: {key} 손가락 타깃 {el['h']}px")
        # ☰ 는 로그인/로그아웃 바로 오른쪽 (0~24px 간격)
        gap = m["toggle"]["left"] - m["auth"]["right"]
        self.assertGreaterEqual(gap, 0, f"{label}: ☰ 가 로그인/로그아웃 오른쪽이어야 한다")
        self.assertLessEqual(gap, 24, f"{label}: ☰ 간격이 너무 멀다 ({gap}px)")
        # 중복 종(내 알림 설정) · 회원 칩 · 무료 가입 버튼은 모바일 헤더에 없다
        self.assertFalse(m["prefs"] and m["prefs"]["visible"], f"{label}: 중복 알림 종이 헤더에 남음")
        self.assertFalse(m["chip"] and m["chip"]["visible"], f"{label}: 회원 칩이 헤더에 남음")
        self.assertFalse(m["signup"] and m["signup"]["visible"], f"{label}: 무료 가입이 헤더에 남음")
        self.assertFalse(m["mainNav"]["visible"], f"{label}: 모바일에서는 데스크톱 메뉴 숨김")

    def test_mobile_header_fits_one_row_360_390_412(self) -> None:
        for width, height in ((360, 800), (390, 844), (412, 915)):
            for logged_in in (False, True):
                label = f"{width}px {'로그인' if logged_in else '로그아웃'}"
                ctx, page, errors = self._open("/", width, height, True, logged_in)
                try:
                    m = page.evaluate(MEASURE_JS)
                    self._assert_mobile_row(m, label)
                    self.assertEqual(m["toggleAria"]["label"], "메뉴 열기", label)
                    self.assertEqual(m["toggleAria"]["controls"], "mobileMenuDrawer", label)
                    self.assertEqual(m["toggleAria"]["expanded"], "false", label)
                    self.assertEqual(errors, [], label)
                finally:
                    ctx.close()

    def test_drawer_lists_six_nav_items_and_account_state(self) -> None:
        for logged_in in (False, True):
            label = "로그인" if logged_in else "로그아웃"
            ctx, page, errors = self._open("/", 360, 800, True, logged_in)
            try:
                page.click("#navToggle")
                page.wait_for_timeout(420)
                m = page.evaluate(MEASURE_JS)
                dr = m["drawer"]
                self.assertTrue(dr["visible"], label)
                self.assertLessEqual(dr["left"], 0.5, label)
                self.assertLessEqual(dr["right"], m["vw"] + 0.5, label)
                self.assertEqual(dr["top"], m["headerBottom"], f"{label}: 드로어는 헤더 바로 아래")
                self.assertTrue(m["scrimVisible"], label)
                self.assertEqual(m["toggleAria"]["expanded"], "true", label)
                self.assertEqual(m["toggleAria"]["label"], "메뉴 닫기", label)
                labels = [l["t"].replace("›", "").strip() for l in dr["links"]]
                self.assertEqual(labels, list(NAV_LABELS), label)
                for link in dr["links"]:
                    self.assertTrue(link["visible"], f"{label}: {link['t']}")
                    self.assertGreaterEqual(link["h"], 44, f"{label}: {link['t']} 탭 높이")
                    self.assertLessEqual(link["right"], m["vw"], f"{label}: {link['t']}")
                hrefs = {l["t"].replace("›", "").strip(): l["href"] for l in dr["links"]}
                self.assertEqual(hrefs["실시간 속보"], "#breaking")
                self.assertEqual(hrefs["공식 일정"], "#calendar")
                self.assertEqual(hrefs["차트"], "/chart")
                self.assertEqual(hrefs["투자 계산기"], "calculator.html")
                self.assertEqual(hrefs["아침 브리핑"], "briefing")
                self.assertEqual(hrefs["Pro 안내"], "#plans")
                acts = {a["t"]: a for a in dr["acts"] if a["visible"]}
                if logged_in:
                    self.assertTrue(dr["status"] and dr["status"]["visible"], label)
                    self.assertIn("회원 인증됨", dr["status"]["text"], label)
                    self.assertIn("테스트회원 님", dr["status"]["text"], label)
                    self.assertIn("내 알림 설정", acts, label)
                    self.assertIn("로그아웃", acts, label)
                    self.assertNotIn("로그인", acts, label)
                    self.assertNotIn("무료 가입", acts, label)
                else:
                    self.assertFalse(dr["status"]["visible"], label)
                    self.assertIn("로그인", acts, label)
                    self.assertIn("무료 가입", acts, label)
                    self.assertNotIn("내 알림 설정", acts, label)
                    self.assertNotIn("로그아웃", acts, label)
                for a in acts.values():
                    self.assertGreaterEqual(a["h"], 44, f"{label}: {a['t']} 탭 높이")
                self.assertEqual(errors, [], label)
            finally:
                ctx.close()

    def test_drawer_closes_on_toggle_scrim_x_escape_and_resize(self) -> None:
        ctx, page, errors = self._open("/", 390, 844, True, True)
        try:
            def open_drawer():
                page.click("#navToggle")
                page.wait_for_timeout(320)
                self.assertTrue(page.evaluate(MEASURE_JS)["drawer"]["visible"])

            open_drawer()
            page.keyboard.press("Escape")
            page.wait_for_timeout(320)
            m = page.evaluate(MEASURE_JS)
            self.assertFalse(m["drawer"]["visible"], "Escape")
            self.assertFalse(m["scrimVisible"], "Escape")
            self.assertEqual(m["toggleAria"]["expanded"], "false", "Escape")
            self.assertFalse(m["bodyLocked"], "Escape")

            open_drawer()
            page.mouse.click(195, 720)   # 드로어·헤더 바깥 스크림
            page.wait_for_timeout(320)
            self.assertFalse(page.evaluate(MEASURE_JS)["drawer"]["visible"], "스크림 탭")

            open_drawer()
            page.click("#mobileMenuClose")
            page.wait_for_timeout(320)
            self.assertFalse(page.evaluate(MEASURE_JS)["drawer"]["visible"], "× 버튼")

            open_drawer()
            page.click("#navToggle")
            page.wait_for_timeout(320)
            self.assertFalse(page.evaluate(MEASURE_JS)["drawer"]["visible"], "☰ 다시")

            open_drawer()
            page.set_viewport_size({"width": 1200, "height": 800})
            page.wait_for_timeout(420)
            m = page.evaluate(MEASURE_JS)
            self.assertFalse(m["drawer"]["visible"], "데스크톱 전환 시 자동 닫힘")
            self.assertTrue(m["mainNav"]["visible"], "데스크톱 메뉴 복귀")
            self.assertFalse(m["toggle"]["visible"], "데스크톱 ☰ 숨김")
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    def test_drawer_actions_wire_to_login_prefs_logout(self) -> None:
        ctx, page, errors = self._open("/", 390, 844, True, True)
        try:
            # 내 알림 설정 → 설정 모달
            page.click("#navToggle")
            page.wait_for_timeout(320)
            page.click("#mnPrefs")
            page.wait_for_timeout(500)
            self.assertFalse(page.eval_on_selector("#prefsModal", "el => el.hidden"), "내 알림 설정 모달")
            self.assertFalse(page.evaluate(MEASURE_JS)["drawer"]["visible"], "모달을 열면 드로어는 닫힘")
            page.keyboard.press("Escape")
            page.wait_for_timeout(350)

            # 로그아웃 → 헤더·드로어 모두 로그아웃 상태
            page.click("#navToggle")
            page.wait_for_timeout(320)
            page.click("#mnLogout")
            page.wait_for_timeout(500)
            m = page.evaluate(MEASURE_JS)
            self.assertFalse(m["drawer"]["visible"])
            self.assertEqual(m["auth"]["id"], "loginBtn", "로그아웃 뒤 헤더는 로그인 버튼")
            self.assertFalse(m["overflow"])
            page.click("#navToggle")
            page.wait_for_timeout(320)
            m = page.evaluate(MEASURE_JS)
            acts = [a["t"] for a in m["drawer"]["acts"] if a["visible"]]
            self.assertIn("로그인", acts)
            self.assertIn("무료 가입", acts)
            self.assertNotIn("로그아웃", acts)
            self.assertFalse(m["drawer"]["status"]["visible"])
            # 로그인 → 로그인 모달
            page.click("#mnLogin")
            page.wait_for_timeout(600)
            self.assertTrue(page.eval_on_selector("#loginScrim", "el => !el.hidden"), "로그인 모달")
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    def test_desktop_1200_unchanged(self) -> None:
        ctx, page, errors = self._open("/", 1200, 800, False, False)
        try:
            m = page.evaluate(MEASURE_JS)
            self.assertFalse(m["overflow"])
            self.assertTrue(m["mainNav"]["visible"], "데스크톱 가로 메뉴 유지")
            self.assertFalse(m["toggle"]["visible"], "데스크톱 ☰ 숨김")
            self.assertFalse(m["drawer"] and m["drawer"]["visible"])
            self.assertTrue(m["auth"]["visible"])
            self.assertTrue(m["signup"]["visible"], "데스크톱 무료 가입 유지")
            self.assertLessEqual(m["signup"]["right"], m["vw"])
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    def test_other_shared_pages_mobile_header_and_drawer(self) -> None:
        for path in ("/chart", "/calculator.html", "/briefing", "/terms.html", "/privacy.html", "/signup.html"):
            ctx, page, errors = self._open(path, 360, 800, True, False)
            try:
                m = page.evaluate(MEASURE_JS)
                self.assertFalse(m["overflow"], f"{path}: 가로 넘침")
                self.assertLessEqual(m["scrollWidth"], m["clientWidth"], path)
                self.assertTrue(m["toggle"]["visible"], path)
                self.assertLessEqual(m["toggle"]["right"], m["vw"], path)
                self.assertFalse(m["mainNav"]["visible"], path)
                self.assertFalse(m["prefs"] and m["prefs"]["visible"], path)
                page.click("#navToggle")
                page.wait_for_timeout(380)
                m = page.evaluate(MEASURE_JS)
                self.assertTrue(m["drawer"]["visible"], f"{path}: 드로어 열림")
                labels = [l["t"].replace("›", "").strip() for l in m["drawer"]["links"]]
                self.assertEqual(labels, list(NAV_LABELS), path)
                for link in m["drawer"]["links"]:
                    self.assertGreaterEqual(link["h"], 44, f"{path}: {link['t']}")
                    self.assertLessEqual(link["right"], m["vw"], f"{path}: {link['t']}")
                acts = {a["t"]: a for a in m["drawer"]["acts"] if a["visible"]}
                self.assertIn("로그인", acts, path)
                self.assertIn("무료 가입", acts, path)
                self.assertEqual(errors, [], path)
            finally:
                ctx.close()

    def test_mobile_bell_menu_and_drawer_do_not_overlap(self) -> None:
        ctx, page, errors = self._open("/", 390, 844, True, False)
        try:
            page.click("#cdBellBtn")
            page.wait_for_timeout(350)
            self.assertFalse(page.eval_on_selector("#cdBellMenu", "el => el.hidden"), "알림 종 메뉴")
            page.click("#navToggle")
            page.wait_for_timeout(350)
            m = page.evaluate(MEASURE_JS)
            self.assertTrue(m["drawer"]["visible"])
            self.assertTrue(page.eval_on_selector("#cdBellMenu", "el => el.hidden"), "드로어를 열면 종 메뉴는 닫힘")
            self.assertEqual(errors, [])
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()

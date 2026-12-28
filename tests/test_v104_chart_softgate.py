"""v104 — /chart 로그아웃 무료 체험 5회 · 설정 저장 전환 게이트 회귀 테스트.

배경(2026-12-28): 사용자가 quant-x.kr 5회 클릭 저장 모달을 벤치마크로 주고
  "1안) 5회 클릭 저장 모달 + 설정 저장 + 휴대폰 OTP 가입 (추천 · DB 100% 유지)"를 골랐다.
  · 가짜 카운트다운 타이머(무료 회원가입 마감 02:05:21)는 넣지 않는다.
  · 단방향 정보 제공 규정에 맞지 않는 문구(타점·리딩·확정·보장·고래 포지션·1:1 문의)는 넣지 않는다.
  · 휴대폰 OTP 가입(DB)은 그대로 유지 — 저장한 설정은 가입 후 /chart?restored=1 로 돌아와 복원한다.

이 파일이 지키는 계약(v104)
  1) 정적 계약 — 가짜 카운트다운 없음, 금지어 0건, 모달 문구·체크 3줄·CTA('설정 저장하고 무료 가입')·
     알약·토스트 마크업, 캐시버스터 chart.js/css ?v=20261228v104, 로그인 뒤 next 복귀.
  2) /signup.html next= 는 사이트 안 상대 경로만 허용(/chart?restored=1 통과 · //evil.com · https://evil.com 거부),
     from=chart_gate 로 오면 복귀 문구가 '저장한 차트 설정 그대로 불러오기 →'.
  3) 브라우저 실측(로컬 서버 + 픽스처 캔들):
     · 로그아웃: '무료 체험 N/5' 알약 → 1~4번째 클릭은 동작 + 카운트 증가(localStorage 유지),
       4/5 부터 호박색 is-warn, 5번째 클릭은 동작 반영 + #chartSaveGateModal 열림
       (가짜 타이머 없음 · 실제 설정 칩 · 실제 현재가 · '예시' 배지)
     · CTA href 에 next=%2Fchart%3Frestored%3D1 · from=chart_gate · 들어온 UTM 7종 유지
     · CTA 클릭 시 claredex_chart_pending_preset_v1 저장(symbol·interval·mode·altIndex·overlays·savedAt)
     · 닫기(× · Escape · 스크림) 뒤 다시 조작하면 모달만 다시 열고 그 조작은 막힌다
     · 360 · 390 · 1200px 가로 넘침 0 (모달 열림 상태 포함)
     · 로그인(/api/auth/me signed_in=true): 알약 없음 · 6번 넘게 눌러도 모달 없음
     · 로그인 + 저장된 프리셋 + /chart?restored=1: 설정 복원 + 토스트 + URL 에서 restored 제거
     · 로그인 + 미복원 프리셋 + /chart: 자동 복원 + 토스트

실행:
    python3 -m pytest tests/test_v104_chart_softgate.py -q
"""
from __future__ import annotations

import http.server
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

import config  # noqa: E402
from test_chart_analysis import _kline_rows, impulse_waypoints  # noqa: E402

V104 = "20261228v104"
SHOT_DIR = Path(os.environ.get("CLAREDEX_SHOT_DIR") or (ROOT.parent / "downloads" / "claredex-chart-softgate-v104"))
BANNED = ("타점", "리딩", "확정", "보장", "확언", "고래 포지션", "고래 추적", "수익 보장", "1:1 문의",
          "무료 회원가입 마감", "마감까지", "워뇨띠", "자동매매", "리딩방", "레퍼럴")
CHECKS = (
    "지금 켠 파동·피보나치·패턴 화면 그대로 저장",
    "주요 공시·급등락 알림 텔레그램·웹으로 수신",
    "차트·투자 계산기·아침 브리핑 전 기능 무료 열람",
)
UTM = {
    "utm_source": "meta",
    "utm_medium": "ai-draw",
    "utm_campaign": "20261228softgate",
    "utm_content": "chart_gate",
    "utm_term": "softgate",
    "utm_id": "555",
    "fbclid": "fbclid-v104-xyz",
}


def _read(name: str) -> str:
    return config.PUBLIC_DIR.joinpath(name).read_text(encoding="utf-8")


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


def _safe_next(raw: str) -> str:
    """signup.html / index.html 의 next= 안전 규칙과 같은 판정(상대 경로만)."""
    raw = (raw or "").strip()
    if not raw or len(raw) > 160:
        return ""
    if not raw.startswith("/") or raw.startswith("//"):
        return ""
    if re.search(r"[\\\x00-\x1f]", raw):
        return ""
    if raw.startswith("/signup"):
        return ""
    return raw


# ------------------------------------------------------------------ 1) 정적 계약
class SoftGateStaticContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = _read("chart.html")
        cls.js = _read("assets/chart.js")
        cls.css = _read("assets/chart.css")
        cls.signup = _read("signup.html")
        cls.index = _read("index.html")
        start = cls.html.index('id="chartSaveGateModal"')
        cls.modal_html = cls.html[start:cls.html.index('id="chartRestoreToast"')]

    def test_asset_cachebuster_v104(self) -> None:
        self.assertIn(f"/assets/chart.js?v={V104}", self.html)
        self.assertIn(f"/assets/chart.css?v={V104}", self.html)
        # 공용 style.css · mobile-nav.* 버전은 건드리지 않는다(v103 고정 계약)
        self.assertIn("style.css?v=20261214v97", self.html)
        self.assertIn("mobile-nav.css?v=20261227v103", self.html)
        self.assertIn("mobile-nav.js?v=20261227v103", self.html)

    def test_no_fake_countdown_timer(self) -> None:
        for word in ("무료 회원가입 마감", "마감까지"):
            self.assertNotIn(word, self.html, word)
            self.assertNotIn(word, self.js, word)
        # 모달 안에 02:05:21 같은 카운트다운 시계가 없어야 한다
        self.assertIsNone(re.search(r"\d{1,2}\s*:\s*\d{1,2}\s*:\s*\d{1,2}", self.modal_html))
        self.assertNotIn("마감", self.modal_html)

    def test_banned_words_zero_in_chart_files(self) -> None:
        for name, text in (("chart.html", self.html), ("chart.js", self.js), ("chart.css", self.css)):
            for word in BANNED:
                self.assertNotIn(word, text, f"{name}: {word}")

    def test_modal_markup_and_copy_contract(self) -> None:
        html = self.html
        for token in ('id="chartSaveGateModal"', 'id="chartSaveGateBackdrop"', 'id="chartGateClose"',
                      'id="chartGateChip"', 'id="chartGateAlertHead"', 'id="chartGateAlertSub"',
                      'id="chartGateCta"', 'id="chartGateLogin"', 'role="dialog"', 'aria-modal="true"',
                      'id="chartTrialPill"', 'id="chartTrialCount"', 'id="chartRestoreToast"'):
            self.assertIn(token, html, token)
        for phrase in ("●", "무료 회원", "방금 보신 설정", "무료 클릭 5번을 다 썼지만 괜찮아요.",
                       "지금 설정값대로 저장한 후", "회원가입하시겠습니까?",
                       "현재 설정값이 저장되어 휴대폰 인증 한 번으로 이어서 이용하실 수 있습니다.",
                       "ClareDEX 알림 예시", "예시", "현재가", "실시간 갱신",
                       "설정 저장하고 무료 가입", "이미 회원이라면?", "로그인",
                       "저장하신 차트 설정을 그대로 불러왔어요!"):
            self.assertIn(phrase, html, phrase)
        for line in CHECKS:
            self.assertIn(line, html, line)
        self.assertEqual(self.modal_html.count("✓"), 3, "체크 불릿 3줄")
        # 기본 CTA 링크(next=/chart?restored=1 · from=chart_gate · cta_id)와 로그인 링크
        self.assertIn('href="/signup.html?next=%2Fchart%3Frestored%3D1&amp;from=chart_gate&amp;cta_id=chart_gate_signup"', html)
        self.assertIn('href="/?login=1&amp;next=%2Fchart%3Frestored%3D1"', html)

    def test_js_gate_contract_tokens(self) -> None:
        js = self.js
        for token in ("MAX_FREE_CLICKS = 5", "claredex_chart_trial_clicks_v1",
                      "claredex_chart_pending_preset_v1", "/api/auth/me",
                      "next=%2Fchart%3Frestored%3D1", "from=chart_gate", "chart_gate_signup",
                      "chart_gate_open", "chart_gate_signup_click",
                      "gateAllow", "gateOpenModal", "gateCloseModal", "gateRestoreOnLoad",
                      "gateApplyPresetState", "gateBindModal", "gateRenderModal", "__CHART_GATE__",
                      "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term",
                      "utm_id", "fbclid",
                      "altIndex", "overlays", "savedAt", "restored"):
            self.assertIn(token, js, token)
        # 차트 조작 8곳(심볼·타임프레임·모드·지지저항·매물대·다른 셈·근거 보기·수수료 프리셋) 모두 게이트를 거친다
        self.assertEqual(js.count("if (!gateAllow()) return;"), 8, "gateAllow 호출 지점 8곳")
        # 가짜 카운트다운(setInterval 카운트다운) 없음
        self.assertNotIn("카운트다운", js)
        # 로그인 회원은 게이트를 아예 지나지 않는다
        self.assertIn("if (gate.signedIn === true) return true;", js)
        # 복원 후 주소에서 restored 를 지운다
        self.assertIn('u.searchParams.delete("restored")', js)

    def test_signup_next_safe_relative_redirect(self) -> None:
        for token in ('get("next")', "NEXT_URL", 'location.href = NEXT_URL || "./#breaking";',
                      "CHART_CONTEXT", 'FROM === "chart_gate"',
                      "저장한 차트 설정 그대로 불러오기 →", "나중에 설정하고 저장한 차트 보기 →"):
            self.assertIn(token, self.signup, token)
        self.assertIn('raw.startsWith("/") || raw.startsWith("//")', self.signup)
        self.assertEqual(_safe_next("/chart?restored=1"), "/chart?restored=1")
        self.assertEqual(_safe_next("//evil.com"), "")
        self.assertEqual(_safe_next("https://evil.com"), "")
        self.assertEqual(_safe_next("/\\evil.com"), "")
        self.assertEqual(_safe_next("/signup.html"), "")
        self.assertEqual(_safe_next(""), "")

    def test_index_login_next_redirect_contract(self) -> None:
        idx = self.index
        self.assertIn("LOGIN_NEXT_URL", idx)
        self.assertIn("if (LOGIN_NEXT_URL) location.href = LOGIN_NEXT_URL;", idx)
        self.assertIn("if (!/^\\/(?!\\/)/.test(raw)) return \"\";", idx)


# ------------------------------------------------------------------ 2) 서버 + 브라우저 실측
class _V104ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="v104-softgate-")
        cls.db_path = Path(cls.tmp.name) / "claredex.db"
        env = dict(os.environ, CLAREDEX_DB_PATH=str(cls.db_path))
        subprocess.run([sys.executable, "-c", "import db; db.init_db()"], cwd=str(ROOT), env=env,
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        triangle_wps = [(10, 102.0), (30, 118.0), (50, 104.0), (70, 116.0), (90, 106.0), (110, 114.0),
                        (130, 108.0), (150, 109.6), (159, 109.6)]
        double_wps = [(10, 110.0), (30, 100.0), (50, 108.0), (70, 100.3), (85, 106.0), (100, 104.0),
                      (119, 104.5)]
        rows_by_symbol = {
            "BTCUSDT": _kline_rows(impulse_waypoints(), total=200),
            "ETHUSDT": _kline_rows(triangle_wps, total=160),
            "SOLUSDT": _kline_rows(double_wps, total=120),
        }

        class FixtureHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path.endswith("/ticker"):
                    tick_rows = []
                    for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
                        full_t = rows_by_symbol[sym]
                        tick_rows.append({"symbol": sym, "lastPrice": str(full_t[-1][4]),
                                          "openPrice": str(full_t[0][1]), "priceChangePercent": "0.00"})
                    body = json.dumps(tick_rows).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                sym = (qs.get("symbol") or ["BTCUSDT"])[0]
                full = rows_by_symbol.get(sym) or rows_by_symbol["BTCUSDT"]
                try:
                    lim = int((qs.get("limit") or ["200"])[0])
                except ValueError:
                    lim = 200
                body = json.dumps(full[-lim:]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):  # noqa: D401
                return

        cls.fixture_port = _free_port()
        cls.fixture_server = http.server.ThreadingHTTPServer(("127.0.0.1", cls.fixture_port), FixtureHandler)
        threading.Thread(target=cls.fixture_server.serve_forever, daemon=True).start()

        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(env, ADMIN_PASSWORD="v104-test-pw", CLAREDEX_EVENT_REMINDERS="0",
                     CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0",
                     CLAREDEX_ALLOW_PREVIEW_CODE="1", CLAREDEX_SESSION_SECRET="v104-test-secret",
                     CLAREDEX_CHART_KLINE_URL=f"http://127.0.0.1:{cls.fixture_port}/klines",
                     CLAREDEX_CHART_TICKER_URL=f"http://127.0.0.1:{cls.fixture_port}/ticker",
                     CLAREDEX_CHART_KLINE_TTL="0.6", CLAREDEX_CHART_HEATMAP_TTL="0.6",
                     CLAREDEX_CHART_TICKER_TTL="0.6"),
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
            cls.proc.wait(timeout=8)
        except Exception:  # noqa: BLE001
            cls.proc.kill()
        try:
            cls.fixture_server.shutdown()
            cls.fixture_server.server_close()
        except Exception:  # noqa: BLE001
            pass
        cls.tmp.cleanup()

    def setUp(self) -> None:
        if not self.ready:
            self.skipTest("서버가 뜨지 않았습니다")


PILL_JS = r"""
() => {
  const p = document.getElementById('chartTrialPill');
  if (!p) return null;
  const c = getComputedStyle(p);
  const r = p.getBoundingClientRect();
  return {
    hidden: p.hidden, text: p.innerText.replace(/\s+/g, ' ').trim(),
    warn: p.classList.contains('is-warn'),
    display: c.display, visible: !p.hidden && c.display !== 'none' && r.width > 0 && r.height > 0,
    rect: {left: r.left, right: r.right, top: r.top, bottom: r.bottom}
  };
}
"""

MODAL_JS = r"""
() => {
  const m = document.getElementById('chartSaveGateModal');
  const bd = document.getElementById('chartSaveGateBackdrop');
  const c = getComputedStyle(m);
  const r = m.getBoundingClientRect();
  const q = (s) => { const e = document.querySelector(s); return e ? e.innerText.replace(/\s+/g, ' ').trim() : null; };
  const cta = document.getElementById('chartGateCta');
  const login = document.getElementById('chartGateLogin');
  const items = Array.from(document.querySelectorAll('.gate-checks li')).map(li => li.innerText.replace(/\s+/g, ' ').trim());
  const ev = document.getElementById('evidenceModal');
  return {
    hidden: m.hidden, visible: !m.hidden && c.display !== 'none' && r.width > 0 && r.height > 0,
    rect: {left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height},
    scrollWidth: m.scrollWidth, clientWidth: m.clientWidth,
    text: m.innerText.replace(/\s+/g, ' ').trim(),
    badge: q('.gate-badge'), savedLabel: q('.gate-savedlabel'), chip: q('#chartGateChip'),
    small: q('.gate-small'), title: q('#chartGateTitle'), sub: q('.gate-sub'),
    alertLabel: q('.gate-alert-label'), alertExample: q('.gate-alert-example'),
    alertHead: q('#chartGateAlertHead'), alertSub: q('#chartGateAlertSub'),
    checks: items,
    ctaText: cta ? cta.innerText.replace(/\s+/g, ' ').trim() : null,
    ctaHref: cta ? cta.getAttribute('href') : null,
    ctaRect: cta ? (b => ({left: b.left, right: b.right, top: b.top, bottom: b.bottom}))(cta.getBoundingClientRect()) : null,
    loginText: login ? login.innerText.replace(/\s+/g, ' ').trim() : null,
    loginHref: login ? login.getAttribute('href') : null,
    backdropVisible: bd ? !bd.hidden : false,
    bodyLocked: document.body.classList.contains('modal-open'),
    evidenceOpen: ev ? !ev.hidden : false,
    focusId: document.activeElement ? document.activeElement.id : null,
  };
}
"""

OVERFLOW_JS = r"""
() => {
  const de = document.documentElement;
  return {vw: de.clientWidth, sw: de.scrollWidth, bodySw: document.body.scrollWidth,
          overflow: de.scrollWidth > de.clientWidth + 0.5};
}
"""

STATE_JS = r"""
() => {
  const g = window.__CHART_GATE__ || {};
  const diag = window.__CHART_DIAG__ || {};
  const pressed = document.querySelector('.chart-tf[aria-pressed="true"]');
  const modePressed = document.querySelector('.chart-mode[aria-pressed="true"]');
  return {
    gate: {signedIn: g.signedIn === undefined ? null : g.signedIn, clicks: g.clicks || 0, open: !!g.open},
    quoteName: (document.getElementById('chartQuoteName') || {}).textContent || '',
    quotePrice: (document.getElementById('chartQuotePrice') || {}).textContent || '',
    mode: diag.mode || null, srShown: diag.srShown, vpShown: diag.vpShown, waveAlt: diag.waveAlt,
    tfPressed: pressed ? pressed.getAttribute('data-interval') : null,
    modePressed: modePressed ? modePressed.getAttribute('data-mode') : null,
    srPressed: (document.getElementById('toggleSr') || {}).getAttribute ? document.getElementById('toggleSr').getAttribute('aria-pressed') : null,
    vpPressed: (document.getElementById('toggleVp') || {}).getAttribute ? document.getElementById('toggleVp').getAttribute('aria-pressed') : null,
    clicks: localStorage.getItem('claredex_chart_trial_clicks_v1'),
    preset: localStorage.getItem('claredex_chart_pending_preset_v1'),
    toastHidden: document.getElementById('chartRestoreToast') ? document.getElementById('chartRestoreToast').hidden : null,
    toastShow: document.getElementById('chartRestoreToast') ? document.getElementById('chartRestoreToast').classList.contains('is-show') : null,
    toastText: document.getElementById('chartRestoreToast') ? document.getElementById('chartRestoreToast').innerText.trim() : null,
    url: location.href,
  };
}
"""


class _V104BrowserCase(_V104ServerCase):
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
    def tearDownClass(cls):
        for attr in ("browser", "_pw"):
            obj = getattr(cls, attr, None)
            if obj is None:
                continue
            try:
                obj.close() if attr == "browser" else obj.stop()
            except Exception:  # noqa: BLE001
                pass
        super().tearDownClass()

    # ------------------------------------------------------------ 공통
    def _new_context(self, width: int, height: int, mobile: bool, logged_in: bool = False,
                     init_preset: dict | None = None):
        if self.browser is None:
            self.skipTest("Playwright 브라우저가 없습니다")
        ua = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/140.0.0.0 Mobile Safari/537.36" if mobile else
              "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/140.0.0.0 Safari/537.36")
        ctx = self.browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=1,
                                       user_agent=ua, is_mobile=mobile, has_touch=mobile, locale="ko-KR")
        if logged_in:
            body = json.dumps({"ok": True, "member": True, "signed_in": True,
                               "member_info": {"name": "테스트회원", "phone": "010-0000-0000"}})
            ctx.route("**/api/auth/me", lambda route: route.fulfill(
                status=200, content_type="application/json", body=body))
        if init_preset is not None:
            # 첫 로드에만 심는다(재방문·새로고침 때 프리셋을 다시 덮어쓰지 않는다)
            ctx.add_init_script(
                "try { if (!localStorage.getItem('claredex_chart_pending_preset_v1')) {"
                " localStorage.setItem('claredex_chart_pending_preset_v1', "
                + json.dumps(json.dumps(init_preset, ensure_ascii=False)) + "); } } catch (e) {}")
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        return ctx, page, errors

    def _goto_chart(self, page, query: str = "") -> None:
        page.goto(self.base + "/chart" + query, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_function(
            "() => { const e = document.getElementById('chartQuotePrice'); return e && e.textContent.trim() !== '—'; }",
            timeout=25000)

    def _wait_pill(self, page, expected: str) -> None:
        page.wait_for_function(
            "(t) => { const p = document.getElementById('chartTrialPill');"
            " return p && !p.hidden && p.innerText.replace(/\\s+/g, ' ').trim() === t; }",
            arg=expected, timeout=8000)

    def _wait_quote_name(self, page, contains: str) -> None:
        page.wait_for_function(
            "(t) => { const e = document.getElementById('chartQuoteName');"
            " return e && e.textContent.indexOf(t) === 0; }",
            arg=contains, timeout=20000)

    def _click_and_count(self, page, selector: str, expected: str) -> None:
        page.click(selector)
        self._wait_pill(page, expected)

    def _state(self, page) -> dict:
        return page.evaluate(STATE_JS)

    # ------------------------------------------------------------ 1) 로그아웃: 5회 → 모달 → UTM → 저장
    def test_logged_out_counter_modal_utm_and_preset_save(self) -> None:
        ctx, page, errors = self._new_context(1200, 900, mobile=False)
        try:
            query = "?" + urllib.parse.urlencode(UTM)
            self._goto_chart(page, query)

            # 처음엔 알약 '무료 체험 0/5' — 서버 /api/auth/me 가 로그아웃으로 답한 뒤에만 보인다
            self._wait_pill(page, "무료 체험 0/5")
            pill = page.evaluate(PILL_JS)
            self.assertTrue(pill["visible"])
            self.assertFalse(pill["warn"])
            st = self._state(page)
            self.assertIs(st["gate"]["signedIn"], False)
            self.assertEqual(st["gate"]["clicks"], 0)
            self.assertTrue(page.locator("#chartSaveGateModal").is_hidden())
            self.assertEqual(errors, [])

            # 1번째: 타임프레임 1시간봉 — 동작 그대로 + 알약 1/5
            self._click_and_count(page, '.chart-tf[data-interval="1h"]', "무료 체험 1/5")
            self._wait_quote_name(page, "BTC · 1시간봉")
            self.assertEqual(self._state(page)["clicks"], "1")
            self.assertTrue(page.evaluate(PILL_JS)["visible"])

            # 2번째: 매물대 토글 — 실제로 꺼진다 + 알약 2/5
            self._click_and_count(page, "#toggleVp", "무료 체험 2/5")
            page.wait_for_function("() => window.__CHART_DIAG__ && window.__CHART_DIAG__.vpShown === false", timeout=3000)
            self.assertIs(self._state(page)["vpShown"], False)

            # 3번째: 모드 '파동' — 실제로 바뀐다 + 알약 3/5
            self._click_and_count(page, '.chart-mode[data-mode="wave"]', "무료 체험 3/5")
            page.wait_for_function("() => window.__CHART_DIAG__ && window.__CHART_DIAG__.mode === 'wave'", timeout=3000)
            self.assertEqual(self._state(page)["mode"], "wave")
            self.assertEqual(self._state(page)["clicks"], "3")
            self.assertTrue(page.evaluate(PILL_JS)["visible"])

            # 새로고침해도 카운트는 localStorage 에 남고, 이미 켜진 조작은 세지 않는다
            self._goto_chart(page, query)
            self._wait_pill(page, "무료 체험 3/5")
            self.assertFalse(page.evaluate(PILL_JS)["warn"])
            page.click('.chart-tf[data-interval="15m"]')   # 이미 선택된 기본 15m — genuine 클릭 아님
            page.wait_for_timeout(200)
            self._wait_pill(page, "무료 체험 3/5")

            # 4번째: 심볼 ETH — 동작 + 알약 4/5 · 이때부터 호박색 강조(is-warn)
            self._click_and_count(page, '.chart-symbol[data-symbol="ETHUSDT"]', "무료 체험 4/5")
            self._wait_quote_name(page, "ETH · 15분봉")
            pill = page.evaluate(PILL_JS)
            self.assertTrue(pill["warn"], "4/5 부터 호박색 강조")
            self.assertTrue(pill["visible"])
            SHOT_DIR.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOT_DIR / "desktop-1200-counter.png"))

            # 5번째: 타임프레임 4시간봉 — 이번 동작은 반영되고, 반영된 설정으로 저장 + 모달
            page.click('.chart-tf[data-interval="4h"]')
            page.wait_for_selector("#chartSaveGateModal", state="visible", timeout=5000)
            self._wait_pill(page, "무료 체험 5/5")
            self._wait_quote_name(page, "ETH · 4시간봉")
            page.wait_for_timeout(350)   # 모달 동적 문구가 최신 분석·현재가로 갱신될 시간

            m = page.evaluate(MODAL_JS)
            self.assertTrue(m["visible"])
            self.assertTrue(m["backdropVisible"])
            self.assertTrue(m["bodyLocked"])
            self.assertEqual(m["focusId"], "chartGateClose")
            self.assertIn("무료 회원", m["badge"])
            self.assertIn("●", m["badge"])
            self.assertEqual(m["savedLabel"], "방금 보신 설정")
            self.assertEqual(m["chip"], "ETHUSDT · 4시간봉 · 자동 파동")
            self.assertEqual(m["small"], "무료 클릭 5번을 다 썼지만 괜찮아요.")
            self.assertIn("지금 설정값대로 저장한 후", m["title"])
            self.assertIn("회원가입하시겠습니까?", m["title"])
            self.assertEqual(m["sub"], "현재 설정값이 저장되어 휴대폰 인증 한 번으로 이어서 이용하실 수 있습니다.")
            self.assertEqual(m["alertLabel"], "ClareDEX 알림 예시")
            self.assertEqual(m["alertExample"], "예시")
            self.assertRegex(m["alertHead"],
                             r"^📈 ETH (주요 (저항선|지지선)\(\$[\d,\.]+\) 부근 안내|현재가\(\$[\d,\.]+\) 변동 안내)$")
            self.assertRegex(m["alertSub"], r"^현재가 \$[\d,\.]+ · 실시간 갱신$")
            self.assertEqual(len(m["checks"]), 3)
            for got, want in zip(m["checks"], CHECKS):
                self.assertIn(want, got)
            self.assertEqual(m["ctaText"], "설정 저장하고 무료 가입")
            self.assertEqual(m["loginText"], "로그인")
            # 가짜 카운트다운 타이머 없음
            self.assertNotIn("마감", m["text"])
            self.assertIsNone(re.search(r"\d{1,2}\s*:\s*\d{1,2}\s*:\s*\d{1,2}", m["text"]))

            # UTM 7종 · next · from 이 CTA href 에 그대로
            u = urllib.parse.urlparse(m["ctaHref"])
            qs = urllib.parse.parse_qs(u.query)
            self.assertEqual(u.path, "/signup.html")
            self.assertEqual(qs["next"], ["/chart?restored=1"])
            self.assertEqual(qs["from"], ["chart_gate"])
            self.assertEqual(qs["cta_id"], ["chart_gate_signup"])
            for k, v in UTM.items():
                self.assertEqual(qs.get(k), [v], k)
            lu = urllib.parse.urlparse(m["loginHref"])
            lq = urllib.parse.parse_qs(lu.query)
            self.assertEqual(lu.path, "/")
            self.assertEqual(lq["login"], ["1"])
            self.assertEqual(lq["next"], ["/chart?restored=1"])

            # 5번째 클릭에서 저장된 설정(localStorage)
            preset = page.evaluate("() => JSON.parse(localStorage.getItem('claredex_chart_pending_preset_v1') || 'null')")
            self.assertIsNotNone(preset)
            self.assertEqual(preset["symbol"], "ETHUSDT")
            self.assertEqual(preset["interval"], "4h")
            self.assertEqual(preset["mode"], "all")
            self.assertEqual(preset["altIndex"], 0)
            self.assertEqual(preset["overlays"], {"sr": True, "vp": True})
            self.assertRegex(preset["savedAt"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")

            # 가로 넘침 0(모달 열림 상태 포함)
            ov = page.evaluate(OVERFLOW_JS)
            self.assertFalse(ov["overflow"], ov)
            self.assertGreaterEqual(m["rect"]["left"], 0)
            self.assertLessEqual(m["rect"]["right"], 1200)
            self.assertGreaterEqual(m["rect"]["top"], 0)
            self.assertLessEqual(m["rect"]["bottom"], 900)
            SHOT_DIR.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOT_DIR / "desktop-1200-gate-modal.png"))

            # ---- 닫기: Escape · × · 스크림 — 닫은 뒤 다시 조작하면 모달만 다시 열고 조작은 막힌다
            page.keyboard.press("Escape")
            page.wait_for_function("() => document.getElementById('chartSaveGateModal').hidden === true", timeout=3000)
            self.assertFalse(page.evaluate(MODAL_JS)["bodyLocked"])

            page.click('.chart-mode[data-mode="fibo"]')
            page.wait_for_selector("#chartSaveGateModal", state="visible", timeout=3000)
            page.wait_for_timeout(150)
            self.assertEqual(self._state(page)["mode"], "all", "소진 뒤에는 모드 변경이 막힌다")
            self.assertEqual(self._state(page)["modePressed"], "all")
            self.assertEqual(page.evaluate(MODAL_JS)["chip"], "ETHUSDT · 4시간봉 · 자동 파동")
            page.click("#chartGateClose")
            page.wait_for_function("() => document.getElementById('chartSaveGateModal').hidden === true", timeout=3000)

            page.click("#toggleSr")
            page.wait_for_selector("#chartSaveGateModal", state="visible", timeout=3000)
            page.wait_for_timeout(150)
            self.assertIs(self._state(page)["srShown"], True, "소진 뒤에는 토글도 막힌다")
            page.click("#chartSaveGateBackdrop", position={"x": 5, "y": 5})
            page.wait_for_function("() => document.getElementById('chartSaveGateModal').hidden === true", timeout=3000)

            page.click("#openEvidence")
            page.wait_for_selector("#chartSaveGateModal", state="visible", timeout=3000)
            page.wait_for_timeout(150)
            self.assertFalse(page.evaluate(MODAL_JS)["evidenceOpen"], "소진 뒤에는 근거 보기도 막힌다")

            # ---- CTA 클릭: 현재 설정을 다시 저장하고(프리셋을 지워 둔 뒤 클릭해 확인) 가입으로 이동한다
            page.evaluate("() => localStorage.removeItem('claredex_chart_pending_preset_v1')")
            page.evaluate("() => document.getElementById('chartGateCta').addEventListener('click', function (e) { e.preventDefault(); })")
            page.click("#chartGateCta")
            page.wait_for_timeout(250)
            preset2 = page.evaluate("() => JSON.parse(localStorage.getItem('claredex_chart_pending_preset_v1') || 'null')")
            self.assertIsNotNone(preset2, "CTA 클릭이 현재 설정을 저장한다")
            self.assertEqual(preset2["symbol"], "ETHUSDT")
            self.assertEqual(preset2["interval"], "4h")
            self.assertEqual(preset2["mode"], "all")
            self.assertEqual(preset2["overlays"], {"sr": True, "vp": True})
            self.assertIn("/chart?", page.url)
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    # ------------------------------------------------------------ 2) 모바일 360 · 390 가로 넘침 0 · 모달이 화면 안
    def _mobile_gate_flow(self, width: int, height: int, shot: str | None) -> None:
        ctx, page, errors = self._new_context(width, height, mobile=True)
        try:
            self._goto_chart(page, "")
            self._wait_pill(page, "무료 체험 0/5")
            ov = page.evaluate(OVERFLOW_JS)
            self.assertFalse(ov["overflow"], f"{width}px 초기: {ov}")
            pill = page.evaluate(PILL_JS)
            self.assertTrue(pill["visible"], f"{width}px 알약")
            self.assertLessEqual(pill["rect"]["right"], width + 0.5)
            self.assertGreaterEqual(pill["rect"]["left"], 0)

            self._click_and_count(page, '.chart-tf[data-interval="1h"]', "무료 체험 1/5")
            self._click_and_count(page, '.chart-mode[data-mode="wave"]', "무료 체험 2/5")
            self._click_and_count(page, "#toggleVp", "무료 체험 3/5")
            self._click_and_count(page, '.chart-symbol[data-symbol="ETHUSDT"]', "무료 체험 4/5")
            self._wait_quote_name(page, "ETH · 1시간봉")
            page.click('.chart-tf[data-interval="4h"]')
            page.wait_for_selector("#chartSaveGateModal", state="visible", timeout=5000)
            self._wait_quote_name(page, "ETH · 4시간봉")
            page.wait_for_timeout(300)
            self._wait_pill(page, "무료 체험 5/5")

            m = page.evaluate(MODAL_JS)
            ov = page.evaluate(OVERFLOW_JS)
            self.assertFalse(ov["overflow"], f"{width}px 모달: {ov}")
            self.assertEqual(m["chip"], "ETHUSDT · 4시간봉 · 파동")
            self.assertTrue(m["visible"])
            self.assertGreaterEqual(m["rect"]["left"], -0.5, f"{width}px 모달 왼쪽")
            self.assertLessEqual(m["rect"]["right"], width + 0.5, f"{width}px 모달 오른쪽")
            self.assertLessEqual(m["rect"]["right"] - m["rect"]["left"], width)
            self.assertGreaterEqual(m["rect"]["top"], -0.5, f"{width}px 모달 위")
            self.assertLessEqual(m["rect"]["bottom"], height + 0.5, f"{width}px 모달 아래")
            self.assertLessEqual(m["scrollWidth"], m["clientWidth"] + 1, f"{width}px 모달 가로 스크롤")
            self.assertGreaterEqual(m["ctaRect"]["left"], m["rect"]["left"] - 0.5)
            self.assertLessEqual(m["ctaRect"]["right"], m["rect"]["right"] + 0.5)
            self.assertLessEqual(m["ctaRect"]["bottom"], height + 0.5, f"{width}px CTA 가 화면 안")
            self.assertLessEqual(m["ctaRect"]["bottom"], m["rect"]["bottom"] + 0.5, f"{width}px CTA 가 모달 안")
            self.assertIsNone(re.search(r"\d{1,2}\s*:\s*\d{1,2}\s*:\s*\d{1,2}", m["text"]))
            if shot:
                SHOT_DIR.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(SHOT_DIR / shot))
            # × 로 닫힌다
            page.click("#chartGateClose")
            page.wait_for_function("() => document.getElementById('chartSaveGateModal').hidden === true", timeout=3000)
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    def test_mobile_390_gate_modal_fits_without_overflow(self) -> None:
        self._mobile_gate_flow(390, 844, "mobile-390-gate-modal.png")

    def test_mobile_360_gate_modal_fits_without_overflow(self) -> None:
        self._mobile_gate_flow(360, 800, None)

    # ------------------------------------------------------------ 3) 로그인 회원: 카운터·게이트 없음 — 무제한
    def test_logged_in_has_no_counter_no_gate_unlimited_clicks(self) -> None:
        ctx, page, errors = self._new_context(1200, 900, mobile=False, logged_in=True)
        try:
            self._goto_chart(page, "")
            page.wait_for_function("() => window.__CHART_GATE__ && window.__CHART_GATE__.signedIn === true", timeout=8000)
            page.wait_for_timeout(300)
            pill = page.evaluate(PILL_JS)
            self.assertTrue(pill["hidden"], "로그인 회원에게는 무료 체험 알약이 없다")
            self.assertFalse(pill["visible"])
            self.assertIsNone(self._state(page)["clicks"], "로그인 회원은 클릭 수를 세지 않는다")

            # 6번 넘게 눌러도 모달이 없다 — 전부 실제로 동작한다
            page.click('.chart-tf[data-interval="1h"]')
            self._wait_quote_name(page, "BTC · 1시간봉")
            page.click("#toggleVp")
            page.wait_for_timeout(150)
            self.assertIs(self._state(page)["vpShown"], False)
            page.click('.chart-mode[data-mode="wave"]')
            page.click('.chart-symbol[data-symbol="ETHUSDT"]')
            self._wait_quote_name(page, "ETH · 1시간봉")
            page.click('.chart-tf[data-interval="4h"]')
            self._wait_quote_name(page, "ETH · 4시간봉")
            page.click("#toggleSr")
            page.click('.chart-mode[data-mode="fibo"]')
            page.click('.chart-symbol[data-symbol="SOLUSDT"]')
            self._wait_quote_name(page, "SOL · 4시간봉")
            page.click('.fee-preset[data-fee-preset="maker"]')
            page.click("#openEvidence")
            page.wait_for_selector("#evidenceModal", state="visible", timeout=3000)
            page.keyboard.press("Escape")
            page.wait_for_function("() => document.getElementById('evidenceModal').hidden === true", timeout=3000)

            self.assertEqual(self._state(page)["gate"]["clicks"], 0)
            self.assertIsNone(self._state(page)["clicks"])
            self.assertTrue(page.locator("#chartSaveGateModal").is_hidden())
            self.assertTrue(page.evaluate(PILL_JS)["hidden"])
            self.assertEqual(self._state(page)["mode"], "fibo")
            self.assertEqual(self._state(page)["tfPressed"], "4h")
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    # ------------------------------------------------------------ 4) 로그인 + ?restored=1 복원 + 토스트
    def test_logged_in_restores_preset_on_restored_flag_and_shows_toast(self) -> None:
        preset = {"symbol": "SOLUSDT", "interval": "1h", "mode": "fibo", "altIndex": 0,
                  "overlays": {"sr": False, "vp": True}, "savedAt": "2026-12-28T13:00:00.000Z"}
        ctx, page, errors = self._new_context(1200, 900, mobile=False, logged_in=True, init_preset=preset)
        try:
            self._goto_chart(page, "?restored=1&utm_source=meta")
            page.wait_for_function("() => window.__CHART_GATE__ && window.__CHART_GATE__.signedIn === true", timeout=8000)
            page.wait_for_function(
                "() => { const t = document.getElementById('chartRestoreToast'); return t && !t.hidden && t.classList.contains('is-show'); }",
                timeout=8000)
            self._wait_quote_name(page, "SOL · 1시간봉")
            page.wait_for_timeout(300)

            st = self._state(page)
            self.assertEqual(st["mode"], "fibo")
            self.assertEqual(st["tfPressed"], "1h")
            self.assertEqual(st["modePressed"], "fibo")
            self.assertIs(st["srShown"], False)
            self.assertIs(st["vpShown"], True)
            self.assertEqual(st["toastText"], "저장하신 차트 설정을 그대로 불러왔어요!")
            self.assertTrue(st["toastShow"])
            self.assertFalse(st["toastHidden"])
            # restored=1 은 주소에서 지워지고, 원래 UTM 은 남는다
            self.assertNotIn("restored=1", st["url"])
            self.assertIn("utm_source=meta", st["url"])
            # 한 번 복원한 설정은 restoredAt 이 찍혀 다시 덮어쓰지 않는다
            saved = json.loads(st["preset"])
            self.assertEqual(saved["symbol"], "SOLUSDT")
            self.assertIn("restoredAt", saved)
            pill = page.evaluate(PILL_JS)
            self.assertTrue(pill["hidden"], "로그인 회원에게는 무료 체험 알약이 없다")
            ov = page.evaluate(OVERFLOW_JS)
            self.assertFalse(ov["overflow"])
            SHOT_DIR.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOT_DIR / "desktop-1200-restored-toast.png"))
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    # ------------------------------------------------------------ 5) 로그인 + 미복원 프리셋이 있으면 /chart 에서 자동 복원
    def test_logged_in_auto_restores_pending_preset_without_restored_flag(self) -> None:
        preset = {"symbol": "ETHUSDT", "interval": "4h", "mode": "all", "altIndex": 0,
                  "overlays": {"sr": False, "vp": True}, "savedAt": "2026-12-28T13:10:00.000Z"}
        ctx, page, errors = self._new_context(1200, 900, mobile=False, logged_in=True, init_preset=preset)
        try:
            self._goto_chart(page, "")
            page.wait_for_function(
                "() => { const t = document.getElementById('chartRestoreToast'); return t && !t.hidden && t.classList.contains('is-show'); }",
                timeout=8000)
            self._wait_quote_name(page, "ETH · 4시간봉")
            page.wait_for_timeout(300)
            st = self._state(page)
            self.assertEqual(st["mode"], "all")
            self.assertEqual(st["tfPressed"], "4h")
            self.assertIs(st["srShown"], False)
            self.assertIs(st["vpShown"], True)
            self.assertEqual(st["toastText"], "저장하신 차트 설정을 그대로 불러왔어요!")
            self.assertIn("restoredAt", json.loads(st["preset"]))
            self.assertEqual(errors, [])

            # 복원이 끝난 프리셋은 일반 /chart 재방문에서 다시 덮어쓰지 않는다(토스트도 다시 안 뜬다)
            page.evaluate("() => { const t = document.getElementById('chartRestoreToast'); t.hidden = true; t.classList.remove('is-show'); }")
            page.click('.chart-tf[data-interval="15m"]')
            self._wait_quote_name(page, "ETH · 15분봉")
            page.goto(self.base + "/chart", wait_until="domcontentloaded", timeout=45000)
            page.wait_for_function("() => window.__CHART_GATE__ && window.__CHART_GATE__.signedIn === true", timeout=8000)
            self._wait_quote_name(page, "BTC · 15분봉")   # 이미 복원한 프리셋이 다시 덮어쓰지 않는다 — 기본값
            page.wait_for_timeout(500)
            self.assertTrue(page.evaluate(PILL_JS)["hidden"])
            self.assertTrue(page.locator("#chartRestoreToast").is_hidden())
            kept = json.loads(self._state(page)["preset"])
            self.assertEqual(kept["symbol"], "ETHUSDT")
            self.assertEqual(kept["interval"], "4h")
            self.assertIn("restoredAt", kept)
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    # ------------------------------------------------------------ 6) altIndex(다른 셈 보기)도 복원
    def test_restores_alternate_wave_count_when_alt_index_saved(self) -> None:
        preset = {"symbol": "BTCUSDT", "interval": "15m", "mode": "all", "altIndex": 1,
                  "overlays": {"sr": True, "vp": True}, "savedAt": "2026-12-28T13:20:00.000Z"}
        ctx, page, errors = self._new_context(1200, 900, mobile=False, logged_in=True, init_preset=preset)
        try:
            self._goto_chart(page, "?restored=1")
            page.wait_for_function("() => window.__CHART_GATE__ && window.__CHART_GATE__.signedIn === true", timeout=8000)
            page.wait_for_function("() => window.__CHART_DIAG__ && window.__CHART_DIAG__.waveAlt === true", timeout=8000)
            self._wait_quote_name(page, "BTC · 15분봉")
            self.assertIs(self._state(page)["waveAlt"], True)
            self.assertEqual(self._state(page)["toastText"], "저장하신 차트 설정을 그대로 불러왔어요!")
            self.assertEqual(errors, [])
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

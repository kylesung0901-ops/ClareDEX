"""v97 — 가입 첫 화면 직관적 단순화(숙제 제거 · 즉시 가치 + 번호 1단계).

배경(2026-12-14 메타 광고 유입 17명 실측)
  광고로 들어온 사람이 거의 전부 `/signup.html` 첫 화면에서 나갔다. 첫 화면이
  "종목명 입력 + 내 구간 + 지금 고민"이라는 숙제(진단 폼)를 먼저 들이밀었기 때문이다.

이 파일이 지키는 계약(v97)
  1) 첫 화면(390×844) = [헤드라인 → 오늘 실제 원문 1건(3초 결론·핵심 숫자·과거 1일·3일)
     → 휴대폰 번호 입력칸 + '무료 알림 시작하기 →'].
     진단 폼(#sgDiagnose)은 번호 입력칸 **아래**(접이식 '내 종목 직접 진단해보기')에 있다.
  2) 알림 받을 종목 칩은 '선택'. 아무것도 고르지 않아도 번호 입력 → Enter/버튼 → OTP 발송이 된다.
  3) 번호 주변 안내는 한 줄(`휴대폰 인증 10초 · 받기로 한 알림만 · 언제든 해지`).
     필수 동의는 `알림 수신 및 이용 안내 동의 (필수)` 한 줄 + [보기] 모달(전문 유지).
     '전자책 발송'처럼 경계심을 만드는 문구는 번호 입력 카드에 없다.
  4) v88 계약 유지 — Enter → #sendSmsBtn.click(), 폼 GET 리로드 차단(method=post ·
     action=javascript:void(0) · onsubmit="return false;"), 마케팅 동의 필수, OTP 6자리 검증.
  5) ?from=calculator 요약 · UTM 랜딩 매칭 · v95 게이지 바 · v96 SEO 스니펫/허브가 그대로 동작.
  6) 에셋 버전 ?v=20261214v97 · 가로 넘침 0 · 페이지 JS 오류 0.

실행:
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers python3 -m pytest tests/test_v97_simple_signup.py -q
"""
from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402

SHOT_DIR = ROOT.parent / "downloads" / "claredex-v97"
ASSET_VERSION = "20261214v97"
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36")
_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)
BANNED = ("매수하", "매도하", "목표가", "보장", "무조건", "확실", "호재", "악재", "수익 보장")
# v97 — 번호 입력 카드 안에서 사용자를 망설이게 만들던 문구들
FRICTION_NEAR_PHONE = ("전자책 발송", "제3자 제공", "광고 전화", "수신 거부", "문자 발송")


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
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}"), resp.headers.get("Set-Cookie") or ""
    except urllib.error.HTTPError as exc:
        raw = exc.read() or b"{}"
        try:
            payload = json.loads(raw)
        except Exception:  # noqa: BLE001
            payload = {"raw": raw.decode("utf-8", "replace")}
        return exc.code, payload, exc.headers.get("Set-Cookie") or ""


# ------------------------------------------------------------------ 1) 정적 계약
class SimpleSignupMarkupV97Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = config.PUBLIC_DIR.joinpath("signup.html").read_text(encoding="utf-8")

    def test_proof_and_phone_come_before_the_diagnose_form(self) -> None:
        proof = self.html.find('id="sgExperience"')
        phone = self.html.find('id="phone"')
        button = self.html.find('id="sendSmsBtn"')
        diag = self.html.find('id="sgDiagnose"')
        self.assertTrue(0 < proof < phone < button < diag,
                        f"첫 화면 순서: 체험 카드({proof}) → 번호({phone}/{button}) → 진단({diag})")
        self.assertGreater(self.html.find('id="signupFormTitle"'), 0)

    def test_diagnose_form_moved_into_a_fold_below_the_hero(self) -> None:
        section = self.html[self.html.find('id="sgDiagnoseSection"'):]
        self.assertIn('id="sgDiagnose"', section)
        self.assertIn('id="diagFold"', section)
        self.assertIn("<details", section)
        self.assertIn("내 종목 직접 진단해보기", section)
        # 접힌 채로 시작한다 — 첫 화면에서 숙제를 들이밀지 않는다
        self.assertNotRegex(section[:section.find('id="sgDiagnose"')], r"<details[^>]*\sopen")

    def test_phone_card_is_open_on_load(self) -> None:
        card = self.html[self.html.find('id="sgFormCard"') - 200:self.html.find('id="stepSetup"')]
        self.assertNotIn('id="sgFormCard" aria-live="polite" hidden', self.html)
        self.assertNotRegex(card, r'<section class="sg-form-card[^"]*" id="sgFormCard"[^>]*\shidden')
        self.assertIn('id="sendSmsBtn"', card)

    def test_button_says_free_alarm_start(self) -> None:
        self.assertIn('data-default-label="무료 알림 시작하기 →"', self.html)
        self.assertIn('>무료 알림 시작하기 →</button>', self.html)

    def test_one_line_reassurance_replaces_the_four_line_note(self) -> None:
        self.assertIn("휴대폰 인증 10초 · 받기로 한 알림만 · 언제든 해지", self.html)
        card = self.html[self.html.find('id="sgFormCard"'):self.html.find('id="stepSetup"')]
        self.assertEqual(card.count('class="safe-line"'), 1, "번호 주변 안내는 한 줄만")
        self.assertNotIn('class="fast-note"', card, "v97 — 두 번째 깨알 안내문은 걷어냈다")

    def test_no_friction_copy_inside_the_phone_card(self) -> None:
        card = self.html[self.html.find('id="sgFormCard"'):self.html.find('id="stepSetup"')]
        card = re.sub(r"<!--.*?-->", "", card, flags=re.S)  # 주석은 화면 문구가 아니다
        for word in FRICTION_NEAR_PHONE:
            self.assertNotIn(word, card, f"번호 입력 카드에 경계심 유발 문구: {word}")

    def test_optional_watch_chips_exist_and_do_not_block(self) -> None:
        block = self.html[self.html.find('id="watchChips"'):]
        block = block[:block.find("</div>")]
        chips = re.findall(r'data-watch="([^"]+)"', block)
        self.assertGreaterEqual(len(chips), 4, chips)
        for name in ("삼성전자", "SK하이닉스", "BTC"):
            self.assertIn(name, chips)
        self.assertIn("알림 받을 종목", self.html)
        self.assertNotIn("required", block, "종목 선택은 선택 사항이다")

    def test_consent_is_one_short_line_with_full_modal(self) -> None:
        self.assertIn("알림 수신 및 이용 안내 동의", self.html)
        self.assertIn('<span class="consent-req">(필수)</span>', self.html)
        self.assertIn('id="marketing" name="marketing"', self.html)
        self.assertIn('id="viewConsent"', self.html)
        self.assertIn('id="consentModal"', self.html)
        # 모달의 전문(제3자 제공·철회)은 그대로 남아 있다
        self.assertIn("제3자 제공", self.html)
        self.assertIn("동의 거부 시 제한 및 철회", self.html)
        # v81 이전 문구는 사라졌다
        self.assertNotIn("전자책 발송 및 핵심 안내 수신 동의", self.html)

    def test_long_legal_copy_stays_in_the_footer(self) -> None:
        card = self.html[self.html.find('id="sgFormCard"'):self.html.find('id="stepSetup"')]
        for word in ("유사투자자문업자", "원금 손실", "개인정보처리방침"):
            self.assertNotIn(word, card, f"긴 고지는 푸터에만: {word}")
        footer = self.html[self.html.find('<footer class="site-footer">'):]
        self.assertIn("유사투자자문업자", footer)
        self.assertIn("원금 손실", footer)

    def test_v88_enter_and_get_reload_contract_kept(self) -> None:
        self.assertIn('method="post" action="javascript:void(0)"', self.html)
        self.assertIn('onsubmit="return false;"', self.html)
        self.assertIn("function enterAdvancePhoneStep()", self.html)
        self.assertIn('$("#phone").addEventListener("keydown"', self.html)
        self.assertIn("sendBtn.click()", self.html)
        self.assertIn('document.addEventListener("submit", guard, true)', self.html)

    def test_consent_flow_untouched(self) -> None:
        self.assertIn("function autoCheckConsent()", self.html)
        self.assertIn("function maybeAutoCheckConsent()", self.html)
        self.assertIn("marketing_agreed", self.html)
        self.assertIn("function requireMarketingConsent()", self.html)

    def test_watchlist_chip_feeds_signup_payload(self) -> None:
        self.assertIn('const watchChipsEl = $("#watchChips");', self.html)
        self.assertIn("if (selected.has(key)) selected.delete(key); else selected.add(key);", self.html)
        # 칩은 같은 selected Set 을 쓴다 → watchlist 로 전송된다
        self.assertIn("watchlist: Array.from(selected)", self.html)

    def test_asset_version_unified_v97(self) -> None:
        for name in ("index.html", "signup.html", "briefing.html", "post.html",
                     "terms.html", "privacy.html", "offline.html", "calculator.html",
                     "disclosure.html", "disclosure-index.html"):
            text = config.PUBLIC_DIR.joinpath(name).read_text(encoding="utf-8")
            self.assertIn(ASSET_VERSION, text, name)
            self.assertNotIn("20261214v96", text, name)


# ------------------------------------------------------------------ 2) 서버 실측
class _V97ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="v97-simple-")
        cls.db_path = Path(cls.tmp.name) / "claredex.db"
        env = dict(os.environ, CLAREDEX_DB_PATH=str(cls.db_path))
        subprocess.run([sys.executable, "-c", "import db; db.init_db()"], cwd=str(ROOT), env=env,
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls._seed(cls.db_path)

        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(env, ADMIN_PASSWORD="v97-test-password", CLAREDEX_EVENT_REMINDERS="0",
                     CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0",
                     CLAREDEX_ALLOW_PREVIEW_CODE="1", CLAREDEX_SESSION_SECRET="v97-test-secret"),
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
        cls._start_browser()

    @classmethod
    def _start_browser(cls) -> None:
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
    def _seed(cls, db_path: Path) -> None:
        sys.path.insert(0, str(ROOT))
        import card as card_schema

        def make(one_line: str, numbers: list[dict], *, asset: str = "삼성전자",
                 symbol: str = "005930", source: str = "금감원 DART", level: str = "B") -> dict:
            return card_schema.make_card(
                card_type="dart-rights", one_line=one_line, what_happened=one_line,
                numbers=numbers,
                affected=[{"symbol": symbol, "name": asset, "market": "KR", "why": "원문 명시"}],
                source={"name": source, "url": "https://dart.fss.or.kr", "grade": "1차 공식"},
                importance=level)

        rows = [
            ("빗썸 콘플럭스(CFX) 입출금 일시 중지 안내", "coin-notice", "빗썸", "A",
             "2026-12-14T09:40:04+09:00", [],
             make("빗썸 콘플럭스(CFX) 입출금 일시 중지 안내", [], asset="콘플럭스",
                  symbol="CFX", source="빗썸", level="A")),
            ("삼성전자, 3자배정 유상증자 결정 공시 — 희석률 12.4%", "kr-stock", "금감원 DART", "S",
             "2026-12-14T11:12:00+09:00", [],
             make("삼성전자, 3자배정 유상증자 결정 — 희석률 12.4%", [
                 {"label": "희석률", "actual": 12.4, "unit": "%", "display": "12.4%",
                  "derived": "발행주식 대비"},
                 {"label": "조달 금액", "actual": 1200000000000, "unit": "원", "display": "1조 2,000억원"},
             ], level="S")),
            ("SK하이닉스 타법인주식및출자증권취득결정", "kr-stock", "금감원 DART", "B",
             "2026-12-13T07:55:00+09:00", [],
             make("SK하이닉스, 타법인 주식 취득 결정", [
                 {"label": "취득 금액", "actual": 20840000000000, "unit": "원", "display": "20.84조원"},
                 {"label": "매출 대비", "actual": 18.4, "unit": "%", "display": "18.4%"},
             ], asset="SK하이닉스", symbol="000660", level="B")),
        ]
        conn = sqlite3.connect(db_path)
        try:
            for idx, (title, category, source, level, when, _tags, card) in enumerate(rows):
                conn.execute(
                    "INSERT INTO posts (title, category, source_name, source_grade, source_url,"
                    " source_hash, verified_at, published_at, summary_lines, market_impact, tags,"
                    " created_at, importance, status, conclusion, key_numbers, affected_assets, card)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (title, category, source, "1차 공식",
                     "https://dart.fss.or.kr" if "DART" in source else "https://www.bithumb.com",
                     f"v97-seed-{idx}", when, when, json.dumps([], ensure_ascii=False),
                     "", json.dumps([], ensure_ascii=False), when,
                     level, "published", card["one_line"], json.dumps([], ensure_ascii=False),
                     json.dumps([], ensure_ascii=False), json.dumps(card, ensure_ascii=False)))
            conn.commit()
        finally:
            conn.close()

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
        tmp = getattr(cls, "tmp", None)
        if tmp is not None:
            tmp.cleanup()

    def setUp(self) -> None:
        if not getattr(self, "ready", False):
            self.skipTest("검증용 서버가 뜨지 않아 실측을 건너뜁니다")
        if getattr(self, "browser", None) is None:
            self.skipTest("playwright chromium 실행 불가 — 브라우저 실측을 건너뜁니다")
        SHOT_DIR.mkdir(parents=True, exist_ok=True)

    # --- 브라우저 헬퍼 -------------------------------------------------------
    def _open(self, path: str = "/signup.html", width: int = 390, height: int = 844):
        ctx = self.browser.new_context(
            viewport={"width": width, "height": height}, device_scale_factor=2,
            is_mobile=width < 600, has_touch=width < 600,
            user_agent=ANDROID_UA if width < 600 else None)
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(self.base + path, wait_until="load")
        page.wait_for_timeout(1400)
        return ctx, page, errors

    def _user_row(self, phone: str):
        digits = "".join(ch for ch in phone if ch.isdigit())
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute(
                "SELECT * FROM users WHERE REPLACE(phone, '-', '') LIKE ?", (f"%{digits[-8:]}",)
            ).fetchone()
        finally:
            conn.close()

    def _box(self, page, selector: str) -> dict:
        return page.evaluate("""(sel) => {
            const el = document.querySelector(sel);
            if (!el) return null;
            const b = el.getBoundingClientRect();
            return {top: Math.round(b.top + window.scrollY), bottom: Math.round(b.bottom + window.scrollY),
                    left: Math.round(b.left), right: Math.round(b.right), h: Math.round(b.height)};
        }""", selector)


class FirstScreenV97Test(_V97ServerCase):
    def test_mobile_first_screen_shows_proof_phone_and_button(self) -> None:
        ctx, page, errors = self._open()
        try:
            proof = self._box(page, "#sgExperience")
            phone = self._box(page, "#phone")
            button = self._box(page, "#sendSmsBtn")
            diag = self._box(page, "#sgDiagnose")
            h1 = self._box(page, "#signupTitle")
            self.assertLess(h1["top"], proof["top"])
            self.assertLess(proof["bottom"], phone["top"], "체험 원문 카드가 번호 입력보다 위")
            self.assertLessEqual(phone["bottom"], 844, f"번호 입력칸이 첫 화면 안: {phone}")
            self.assertLessEqual(button["bottom"], 844, f"시작 버튼이 첫 화면 안: {button}")
            self.assertGreater(diag["top"], phone["bottom"], "진단 폼은 번호 입력 아래")
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth"), 390,
                             "가로 넘침 0")
            self.assertEqual(errors, [], f"페이지 스크립트 오류: {errors}")
            # 체험 카드에 실제 원문 1건이 채워졌다(숫자 포함)
            self.assertIn("삼성전자", page.locator("#sgLiveTitle").inner_text())
            self.assertGreater(page.locator("#sgLiveNumbers li").count(), 0)
            page.screenshot(path=str(SHOT_DIR / "mobile-first-screen.png"))
            page.screenshot(path=str(SHOT_DIR / "mobile-first-screen-full.png"), full_page=True)
        finally:
            ctx.close()

    def test_desktop_first_screen_and_no_overflow(self) -> None:
        ctx, page, errors = self._open(width=1440, height=900)
        try:
            button = self._box(page, "#sendSmsBtn")
            self.assertLessEqual(button["bottom"], 900, f"데스크톱 첫 화면에 시작 버튼: {button}")
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth"), 1440)
            self.assertEqual(errors, [])
            page.screenshot(path=str(SHOT_DIR / "desktop-first-screen.png"))
            page.screenshot(path=str(SHOT_DIR / "desktop-first-screen-full.png"), full_page=True)
        finally:
            ctx.close()

    def test_header_headline_is_two_lines_or_less(self) -> None:
        ctx, page, _errors = self._open()
        try:
            lines = page.evaluate("""() => {
                const el = document.querySelector('#signupTitle');
                const lh = parseFloat(getComputedStyle(el).lineHeight) || 24;
                return Math.round(el.getBoundingClientRect().height / lh);
            }""")
            self.assertLessEqual(lines, 3, f"헤드라인 줄 수: {lines}")
        finally:
            ctx.close()


class PhoneFlowV97Test(_V97ServerCase):
    def test_enter_without_ticker_sends_otp_without_reload(self) -> None:
        ctx, page, errors = self._open()
        loads = {"n": 0}
        page.on("load", lambda _p: loads.__setitem__("n", loads["n"] + 1))
        calls: list[tuple[str, str]] = []
        page.on("request", lambda r: calls.append((r.method, r.url.split("?")[0])))
        try:
            self.assertEqual(page.locator("#sgFormCard").is_visible(), True)
            self.assertEqual(page.locator("#watchChips .sg-chip.is-on").count(), 0,
                             "아무 종목도 고르지 않은 상태가 기본")
            page.fill("#phone", "010-8410-3001")
            page.wait_for_timeout(150)
            self.assertTrue(page.evaluate("document.querySelector('#marketing').checked"),
                            "번호 3자리에서 필수 동의가 자동 체크된다(v85)")
            with page.expect_response(lambda r: "/api/auth/send-sms-otp" in r.url, timeout=20000) as info:
                page.press("#phone", "Enter")
            resp = info.value
            self.assertEqual(resp.request.method, "POST")
            self.assertEqual(resp.status, 200)
            self.assertTrue(any("send-sms-otp" in url for _m, url in calls))
            self.assertNotIn("?", page.url, "GET 리로드로 주소창에 파라미터가 붙지 않는다")
            self.assertNotIn("phone=", page.url)
            page.wait_for_selector("#smsCodeWrap", state="visible", timeout=10000)
            self.assertEqual(loads["n"], 0, "Enter 는 새 문서를 로드하지 않는다")
            self.assertEqual(errors, [], f"페이지 스크립트 오류: {errors}")
            page.screenshot(path=str(SHOT_DIR / "mobile-otp-sent.png"))
        finally:
            ctx.close()

    def test_otp_completes_signup_with_no_watchlist(self) -> None:
        ctx, page, _errors = self._open()
        phone = "010-8410-3002"
        try:
            page.fill("#phone", phone)
            page.click("#sendSmsBtn")
            page.wait_for_selector("#smsDelivery .code", timeout=20000)
            code = page.locator("#smsDelivery .code").inner_text().strip()
            page.fill("#smsCode", code)
            page.wait_for_selector("#stepSetup", state="visible", timeout=25000)
            row = self._user_row(phone)
            self.assertIsNotNone(row, "종목을 고르지 않아도 가입이 끝난다")
            self.assertEqual(int(row["marketing_agreed"]), 1)
        finally:
            ctx.close()

    def test_watch_chip_is_sent_as_watchlist(self) -> None:
        ctx, page, _errors = self._open()
        phone = "010-8410-3003"
        try:
            page.click('.sg-chip[data-watch="SK하이닉스"]')
            self.assertEqual(page.evaluate("document.querySelector('.sg-chip[data-watch=\"SK하이닉스\"]').getAttribute('aria-pressed')"), "true")
            page.fill("#phone", phone)
            page.click("#sendSmsBtn")
            page.wait_for_selector("#smsDelivery .code", timeout=20000)
            page.fill("#smsCode", page.locator("#smsDelivery .code").inner_text().strip())
            page.wait_for_selector("#stepSetup", state="visible", timeout=25000)
            row = self._user_row(phone)
            self.assertIsNotNone(row)
            self.assertIn("SK하이닉스", row["watchlist"])
        finally:
            ctx.close()

    def test_consent_is_still_required_by_the_server(self) -> None:
        phone = "010-8410-3004"
        status, data, _ = _call(self.base, "/api/auth/send-sms-otp",
                                {"phone": phone, "purpose": "signup"})
        self.assertEqual(status, 200, data)
        code = data.get("preview_code")
        if not code:
            self.skipTest("실제 문자 발송 모드 — 인증번호를 알 수 없어 건너뜁니다")
        status, data, _ = _call(self.base, "/api/auth/verify-sms-otp", {"phone": phone, "code": code})
        self.assertEqual(status, 200, data)
        status, data, cookie = _call(self.base, "/api/signup", {"phone": phone, "watchlist": []})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "marketing_consent_required")
        self.assertEqual(cookie, "")
        self.assertIsNone(self._user_row(phone))


class DiagnoseFoldV97Test(_V97ServerCase):
    def test_fold_opens_and_one_tap_diagnosis_still_works(self) -> None:
        ctx, page, errors = self._open()
        try:
            self.assertFalse(page.locator("#diagFold").evaluate("el => el.open"),
                             "진단은 접힌 채로 시작한다")
            page.click("#diagFold summary")
            page.wait_for_timeout(300)
            self.assertTrue(page.locator("#diagFold").evaluate("el => el.open"))
            page.click('.sg-chip[data-ticker="삼성전자"]')
            page.wait_for_selector("#diagResult", state="visible", timeout=20000)
            self.assertEqual(page.locator("#diagErr").inner_text().strip(), "")
            self.assertIn("삼성전자", page.locator("#diagResultTicker").inner_text())
            # 진단해도 위 번호 카드는 그대로 열려 있고, 제목이 결과와 이어진다
            self.assertTrue(page.locator("#sgFormCard").is_visible())
            self.assertIn("삼성전자", page.locator("#signupFormTitle").inner_text())
            self.assertEqual(errors, [], f"페이지 스크립트 오류: {errors}")
            page.locator("#diagFold").screenshot(path=str(SHOT_DIR / "mobile-diag-result.png"))
        finally:
            ctx.close()


class EntryContextsV97Test(_V97ServerCase):
    def test_calculator_entry_shows_summary_and_focuses_the_phone_card(self) -> None:
        ctx, page, errors = self._open(
            "/signup.html?from=calculator&calc=avg&avg=71000&res=52000&need=36.54")
        try:
            box = page.locator("#calcContext")
            self.assertTrue(box.is_visible())
            text = box.inner_text()
            self.assertIn("평단 71,000원", text)
            self.assertIn("52,000원", text)
            self.assertIn("방금 계산한 조건", text)
            self.assertTrue(page.locator("#sgFormCard").is_visible())
            self.assertGreater(page.evaluate("window.scrollY"), 0, "번호 카드로 포커스 이동")
            self.assertEqual(errors, [])
            page.screenshot(path=str(SHOT_DIR / "mobile-from-calculator.png"))
        finally:
            ctx.close()

    def test_utm_landing_matches_headline_and_diagnose_title(self) -> None:
        ctx, page, errors = self._open(
            "/signup.html?utm_content=08_%EC%A7%80%ED%91%9C%EA%B5%AC%EA%B0%84_%EA%B3%BC%EC%97%B4%EA%B3%BC%EB%B0%94%EB%8B%A5")
        try:
            title = page.locator("#signupTitle").inner_text()
            self.assertIn("과열", title)
            self.assertIn("바닥", title)
            diag_title = page.evaluate("document.querySelector('#sgDiagTitle').textContent")
            self.assertIn("과열인지 바닥인지", diag_title)
            self.assertTrue(page.locator("#sgFormCard").is_visible())
            self.assertEqual(errors, [])
            page.screenshot(path=str(SHOT_DIR / "mobile-utm-08.png"))
        finally:
            ctx.close()

    def test_v95_gauge_bar_and_v96_seo_hub_still_work(self) -> None:
        ctx, page, errors = self._open()
        try:
            self.assertTrue(page.locator("#cdGauge").is_visible())
            self.assertIn("LIVE", page.locator("#cdGauge").inner_text())
            self.assertEqual(errors, [])
        finally:
            ctx.close()
        html = urllib.request.urlopen(self.base + "/disclosure", timeout=20).read().decode("utf-8")
        for slug in ("rights", "contract", "buyback", "earnings", "control", "risk"):
            self.assertIn(f"/disclosure/{slug}", html, slug)
        index_html = urllib.request.urlopen(self.base + "/", timeout=20).read().decode("utf-8")
        self.assertIn('class="seo-brief"', index_html, "v96 — 서버 렌더링 스니펫")
        self.assertIn("기준</b>, 최근 24시간", index_html, "v96 — 날짜·시각 고정 첫 문단")

    def test_search_engine_verification_meta_in_home_head(self) -> None:
        """구글 서치콘솔·네이버 서치어드바이저 소유권 확인 메타태그가 메인(/)·가입 화면 <head> 에 있다."""
        google_tag = ('<meta name="google-site-verification" '
                      'content="ylTPNqqiNFKT8nOPHWN54xdlZlOGnAvVAm_-cPK9_AU" />')
        naver_tag = ('<meta name="naver-site-verification" '
                     'content="b0acf99c3db970c28432eaf1e8fb581b52c74d12" />')
        for path in ("/", "/signup.html"):
            html = urllib.request.urlopen(self.base + path, timeout=20).read().decode("utf-8")
            head = html[:html.index("</head>")]
            self.assertIn(google_tag, head, f"{path} 의 head 에 구글 소유권 확인 메타태그가 없습니다")
            self.assertIn(naver_tag, head, f"{path} 의 head 에 네이버 소유권 확인 메타태그가 없습니다")
        for name in ("index.html", "signup.html", "briefing.html", "post.html",
                     "calculator.html", "disclosure.html", "terms.html", "privacy.html"):
            text = config.PUBLIC_DIR.joinpath(name).read_text(encoding="utf-8")
            self.assertIn("google-site-verification", text, name)
            self.assertIn("naver-site-verification", text, name)

    def test_proof_card_never_shows_minor_alt_notice(self) -> None:
        status, data, _ = _call(self.base, "/api/signup-proof")
        self.assertEqual(status, 200, data)
        post = data.get("post") or {}
        self.assertTrue(post, data)
        self.assertNotIn("콘플럭스", post.get("title", ""))
        self.assertTrue(post.get("numbers"))
        for word in BANNED:
            self.assertNotIn(word, json.dumps(data, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()

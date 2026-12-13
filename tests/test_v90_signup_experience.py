"""v90 — 가입 화면 「체험 먼저」 + 단정한 데이터 서비스 톤 · 재발 방지 영구 테스트.

배경(2026-12-12)
  v88 배포 뒤에도 메타 광고 유입자가 4분(246초) 읽거나 4~14초만 보고 **전화번호 입력칸을
  누르지 않고** 떠났다. 원인은 두 가지로 정리됐다.
    (1) 공짜 가치 체험 0 — 전자책 발췌·최근 공시 사례가 전부 블러(•••)인 채로 번호와 필수 동의부터 요구
    (2) 네온사인 테두리 · 선물 이모지(🎁) · 노란 버튼 · 깨알 안내 4줄 = '스팸/리딩방 DB 수집 창' 인상

v90 계약
  1) 히어로 아래·번호 입력 위에 **블러 없는 체험 카드(#sgExperience) 1건**
     · /api/signup-proof 의 DB 값 — 최신 글 제목 · 3초 결론 · 핵심 숫자 2개
     · 같은 유형 과거 사례 1건의 실제 1일·3일(발표일 종가 대비, 실제 일봉)
     · 전자책 1장 실제 문장(2줄)은 열고, 2장·3장·PDF 전체·실시간 알림만 '인증 후 바로 열람'
  2) 네온 글로우·호버 차트·🎁 배지·노란 CTA 없음 — 종이색 바탕 · 먹색 타이포 · 1px 괘선 · 먹색 버튼
  3) 폼 카드 안내문은 **1줄**(.fast-note 하나). 3종 고지와 사업자 푸터는 그대로.
  4) v93 — 390×844 첫 화면은 진단 3칸(번호 폼 카드 숨김). '건너뛰기' 뒤 번호 입력칸과
     '감시 켜고 인증번호 받기'가 화면 안에 들어온다(폼이 3~4스크롤 아래로 묻히지 않음).
     v91(2026-12-12) — 히어로 아래 첫 인터랙션이 '내 종목 10초 무료 진단'(#sgDiagnose) 으로 바뀌었고,
     이 체험 카드는 진단·번호 폼 **아래**의 신뢰 근거로 내려왔다. 카드 내용·잠금 문구 계약은 그대로다.
  5) v81/v85/v88 계약 유지 — OTP 필수 · 동의 자동 체크 + [보기] · Enter 발송 · GET 새로고침 차단 · 자동 포커스 없음.
  6) 에셋 버전 ?v=20261214v95.

실행:
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers python3 -m pytest tests/test_v90_signup_experience.py -q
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

SHOT_DIR = ROOT.parent / "downloads" / "claredex-v90"
ASSET_VERSION = "20261214v95"
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36")
_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)
SEED_HASHES = ("v90-exp-recent", "v90-exp-old")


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
class SignupExperienceMarkupV90Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        cls.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
        cls.server = (ROOT / "server.py").read_text(encoding="utf-8")
        cls.v90_css = cls.css[cls.css.index("v90 가입 화면"):]

    def setUp(self) -> None:
        # v91 — 체험 카드는 가입 폼 뒤로 내려왔다. 이 블록만 잘라 본다(다음 </section> 까지).
        start = self.html.index('id="sgExperience"')
        self.step = self.html[start:self.html.index("</section>", start)]

    def test_experience_card_sits_below_diagnosis_and_form(self) -> None:
        # v91 — 히어로 → 종목 진단(첫 인터랙션) → 번호 폼 → 체험 카드(신뢰 근거) 순서.
        lead_at = self.html.find('id="signupLead"')
        diag_at = self.html.find('id="sgDiagnose"')
        phone_at = self.html.find('id="phone"')
        exp_at = self.html.find('id="sgExperience"')
        self.assertTrue(0 < lead_at < diag_at < phone_at < exp_at,
                        "히어로 → 종목 진단 → 번호 입력 → 체험 카드 순서여야 합니다")
        for needle in ('id="sgLive"', 'id="sgLiveTitle"', 'id="sgLiveWhy"', 'id="sgLiveTime"',
                       'id="sgLiveGrade"', 'id="sgLiveNumbers"', 'id="sgCaseLine"',
                       'id="sgCaseD1"', 'id="sgCaseD3"', 'id="sgEbookPreview"', 'id="sgTrust"'):
            self.assertIn(needle, self.step, needle)

    def test_first_sample_is_not_blurred(self) -> None:
        # 블러·마스크·자물쇠 이모지 없이 실제 값이 그대로 열린다.
        for gone in ("ev-blur-line", "ev-mask", "filter: blur", "•••%"):
            self.assertNotIn(gone, self.html, f"블러 장치가 남아 있습니다: {gone}")
        self.assertIn("무료 체험", self.step)
        self.assertIn("전체 공개", self.step)
        self.assertIn("이 카드는 번호 없이 열려 있습니다", self.step)
        self.assertEqual(self.html.count('class="ev-clear'), 2, "전자책 1장 문장 2줄은 선명하게")

    def test_only_the_rest_is_locked(self) -> None:
        self.assertIn("인증 후 바로 열람", self.step)
        locked = self.step[self.step.index("sg-exp-locked"):]
        locked = locked[:locked.index("</p>")]
        for what in ("2장", "PDF", "실시간 알림"):
            self.assertIn(what, locked, f"잠금 항목에 {what} 이 적혀 있어야 합니다")

    def test_values_come_from_the_proof_api_only(self) -> None:
        self.assertIn('getJSON("/api/signup-proof", "data/signup-proof.json")', self.html)
        self.assertIn("async function loadSignupProof()", self.html)
        self.assertIn("function renderProofNumbers", self.html)
        self.assertIn("function renderProofCase", self.html)
        self.assertIn('getJSON("/api/posts?limit=1", "data/posts.json")', self.html)  # 폴백
        # 서버: 엔드포인트 + 헬퍼
        self.assertIn('if route == "/api/signup-proof":', self.server)
        self.assertIn("def signup_proof_payload(", self.server)
        self.assertIn("history_insights.build_cases", self.server)
        # HTML 에 숫자를 박아 두지 않는다(서버 값이 없으면 그 줄을 비운다)
        numbers = self.step[self.step.index('id="sgLiveNumbers"'):]
        numbers = numbers[:numbers.index("</ul>")]
        self.assertIsNone(re.search(r"\d+(?:\.\d+)?\s*%", numbers), "체험 카드 숫자는 JS 가 채운다")
        case = self.step[self.step.index('id="sgCaseLine"'):]
        case = case[:case.index("</p>")]
        self.assertIsNone(re.search(r"\d+(?:\.\d+)?%", case), "과거 사례 수치는 JS 가 채운다")

    def test_one_fine_print_line_in_the_form(self) -> None:
        phone_form = self.html[self.html.index('id="stepPhone"'):self.html.index('id="stepSetup"')]
        self.assertEqual(phone_form.count('class="fast-note"'), 1, "깨알 안내는 1줄")
        self.assertNotIn("pw-off-note", phone_form)
        self.assertNotIn("auth-push", phone_form)
        self.assertIn("인증번호는 5분간 유효합니다", phone_form)
        self.assertIn("인증 즉시 바로 열람", phone_form)
        # 비밀번호가 없다는 사실은 STEP 줄과 가입 완료 화면이 맡는다
        self.assertIn("비밀번호 없이", phone_form)
        self.assertIn("비밀번호 입력 없이 가입되었습니다", self.html)

    def test_no_event_or_reading_room_cues(self) -> None:
        card = self.html[self.html.index('id="sgFormCard"'):self.html.index('id="stepSetup"')]
        for gone in ("sg-hook", "🎁", "signupHookChart"):
            self.assertNotIn(gone, card, gone)
        form_css = self.v90_css[self.v90_css.index(".sg-form-card {"):]
        form_css = form_css[:form_css.index("}")]
        self.assertNotIn("0 0 16px", form_css, "네온 글로우가 남아 있습니다")
        # 노란 CTA 대신 먹색 단일 버튼
        self.assertIn(".btn-ink {", self.v90_css)
        self.assertIn(".sg-form-card .btn-code-main", self.v90_css)
        navy = self.v90_css[self.v90_css.index(".sg-form-card .btn-code-main,"):]
        navy = navy[:navy.index("}")]
        self.assertIn("var(--navy)", navy)
        self.assertNotIn("--gold", navy)

    def test_compliance_and_footer_untouched(self) -> None:
        for text in ("유사투자자문업자로 정식 금융투자업자가 아닙니다",
                     "개별 투자 상담과 자금 운용을 하지 않습니다",
                     "투자 원금 손실이 발생할 수 있으며",
                     "주식회사 웨일파트너스", "883-86-02824"):
            self.assertIn(text, self.html, text)

    def test_asset_version_bumped_everywhere(self) -> None:
        for name in ("index.html", "signup.html", "briefing.html", "post.html",
                     "terms.html", "privacy.html", "offline.html"):
            text = (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
            self.assertIn(ASSET_VERSION, text, name)
            self.assertNotIn("20261212v89", text, name)

    def test_v81_v85_v88_contracts_still_hold(self) -> None:
        self.assertIn('id="bellForm" method="post" action="javascript:void(0)" novalidate onsubmit="return false;"',
                      self.html)
        self.assertIn('id="marketing"', self.html)
        self.assertIn("전자책 발송 및 핵심 안내 수신 동의", self.html)
        self.assertIn('id="viewConsent"', self.html)
        self.assertIn("consent-footnote", self.html)
        self.assertIn("function autoCheckConsent()", self.html)
        self.assertIn("async function doSignup()", self.html)
        self.assertIn('id="verifySmsBtn"', self.html)
        self.assertIn("enterAdvancePhoneStep", self.html)


# ------------------------------------------------------------------ 2) 서버 · 브라우저 실측
class _ProofServerCase(unittest.TestCase):
    """임시 DB 에 실제 글 2건(최근·과거, 같은 자산)을 넣고 /api/signup-proof 와 첫 화면을 실측한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="v90-proof-")
        db_path = Path(cls.tmp.name) / "claredex.db"
        # 스키마 생성 + 시드 (config.DB_PATH 는 import 시점 값이라 서브프로세스에 환경변수로 넘긴다)
        env = dict(os.environ, CLAREDEX_DB_PATH=str(db_path))
        subprocess.run([sys.executable, "-c", "import db; db.init_db()"], cwd=str(ROOT), env=env,
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls._seed(db_path)

        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(env, ADMIN_PASSWORD="v90-proof-password", CLAREDEX_EVENT_REMINDERS="0",
                     CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0",
                     CLAREDEX_ALLOW_PREVIEW_CODE="1"),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(200):
            if cls.proc.poll() is not None:
                break
            try:
                urllib.request.urlopen(cls.base + "/api/health", timeout=1.5)
                cls.ready = True
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)

    @classmethod
    def _seed(cls, db_path: Path) -> None:
        sys.path.insert(0, str(ROOT))
        import sqlite3
        import card as card_schema

        def make(one_line: str, numbers: list[dict]) -> dict:
            return card_schema.make_card(
                card_type="sec-earnings", one_line=one_line,
                what_happened=one_line, numbers=numbers,
                affected=[{"symbol": "NVDA", "name": "NVDA", "market": "US", "why": "원문 명시"}],
                source={"name": "미 SEC EDGAR", "url": "https://www.sec.gov/edgar/",
                        "grade": "1차 공식"},
                importance="S")

        rows = [
            ("v90 체험 검증 · 엔비디아(NVDA) 8-K 분기 실적", "2026-12-12T09:20:00+09:00",
             make("엔비디아, 분기 매출 570.1억달러 · 데이터센터 512.2억달러",
                  [{"label": "분기 매출", "actual": 57010, "unit": "백만 달러",
                    "display": "570.1억달러", "derived": "전년 동기 대비 +62.5%"},
                   {"label": "데이터센터 매출", "actual": 51220, "unit": "백만 달러",
                    "display": "512.2억달러", "derived": "전체 매출의 89.8%"}])),
            ("v90 체험 검증 · 엔비디아(NVDA) 2분기 실적", "2026-08-27T09:10:00+09:00",
             make("엔비디아, 분기 매출 467.4억달러 · 데이터센터 411.0억달러",
                  [{"label": "분기 매출", "actual": 46740, "unit": "백만 달러",
                    "display": "467.4억달러"}])),
        ]
        conn = sqlite3.connect(db_path)
        try:
            for title, verified, card in rows:
                conn.execute(
                    "INSERT INTO posts (title, category, source_name, source_grade, source_url,"
                    " source_hash, verified_at, published_at, summary_lines, market_impact, tags,"
                    " created_at, importance, status, conclusion, key_numbers, affected_assets, card)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (title, "us-stock", "미 SEC EDGAR", "1차 공식", "https://www.sec.gov/edgar/",
                     f"v90-{verified[:10]}", verified, verified, json.dumps([], ensure_ascii=False),
                     "", json.dumps(["NVDA"], ensure_ascii=False), verified, "S", "published",
                     card["one_line"], json.dumps([], ensure_ascii=False),
                     json.dumps(["NVDA"], ensure_ascii=False), json.dumps(card, ensure_ascii=False)))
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
        self.env = dict(os.environ, CLAREDEX_DB_PATH=str(Path(self.tmp.name) / "claredex.db"))


class SignupProofApiV90Test(_ProofServerCase):
    """GET /api/signup-proof — 실제 DB 값만, 없는 값은 비운다."""

    def _get(self) -> dict:
        with urllib.request.urlopen(self.base + "/api/signup-proof", timeout=40) as resp:
            self.assertEqual(resp.status, 200)
            ctype = resp.headers.get("content-type") or ""
            self.assertIn("json", ctype)
            return json.loads(resp.read())

    def test_returns_real_post_numbers_and_case(self) -> None:
        data = self._get()
        self.assertTrue(data.get("ok"))
        post = data.get("post") or {}
        self.assertEqual(post.get("title"), "v90 체험 검증 · 엔비디아(NVDA) 8-K 분기 실적")
        self.assertIn("570.1억달러", post.get("conclusion") or "")
        numbers = post.get("numbers") or []
        self.assertEqual(len(numbers), 2, numbers)
        self.assertEqual(numbers[0]["label"], "분기 매출")
        self.assertEqual(numbers[0]["display"], "570.1억달러")
        self.assertEqual(numbers[1]["display"], "512.2억달러")
        self.assertTrue(post.get("url", "").startswith("/p/"))
        self.assertTrue(post.get("verified_at"))
        self.assertIn("importance", post)
        self.assertGreaterEqual(int(data.get("today") or 0), 0)
        case = data.get("case")
        if case is None:
            # 외부 일봉을 못 받는 환경에서는 줄을 비운다(지어내지 않는다) — 서버는 200 을 유지한다.
            self.skipTest("과거 시세 없음(네트워크) — 사례 줄은 화면에서 감춰진다")
        self.assertIsInstance(case.get("d1"), (int, float))
        self.assertIsInstance(case.get("d3"), (int, float))
        self.assertTrue(case.get("asset"))
        self.assertTrue(case.get("series"))


class SignupExperienceBrowserV90Test(_ProofServerCase):
    """390×844 · 1440×900 실측 — 체험을 읽고 바로 번호 입력으로 이어진다."""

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

    def setUp(self) -> None:
        super().setUp()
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
        page.wait_for_timeout(1800)  # /api/signup-proof(과거 사례 계산 포함) 대기
        return ctx, page

    def test_mobile_first_screen_is_diagnosis_only_then_phone(self) -> None:
        """v93 — 첫 화면은 진단 3칸만. 번호 입력은 건너뛰기/진단 결과 뒤에 이어진다."""
        ctx, page = self._open(390, 844)
        try:
            self.assertEqual(page.evaluate("window.scrollY"), 0)
            self.assertTrue(page.locator("#sgFormCard").is_hidden(),
                            "v93 — 첫 화면에 번호 폼 카드가 보이면 안 됩니다")
            boxes = page.evaluate("""() => {
                const b = (sel) => { const el = document.querySelector(sel);
                    if (!el) return null; const r = el.getBoundingClientRect();
                    return {top: Math.round(r.top), bottom: Math.round(r.bottom),
                            left: Math.round(r.left), right: Math.round(r.right)}; };
                return {diag: b('#sgDiagnose'), card: b('#sgFormCard'), phone: b('#phone'),
                        send: b('#sendSmsBtn'), exp: b('#sgExperience'), vh: window.innerHeight,
                        sw: document.documentElement.scrollWidth, iw: window.innerWidth};
            }""")
            # 종목 진단 3칸이 첫 화면에서 끝까지 읽힌다
            self.assertIsNotNone(boxes["diag"], "#sgDiagnose 가 없습니다")
            self.assertLessEqual(boxes["diag"]["bottom"], 844,
                                 f"진단 카드가 첫 화면 아래로 잘립니다: {boxes['diag']}")
            self.assertFalse(boxes["phone"] and boxes["phone"]["bottom"],
                             "숨긴 폼의 번호 칸이 레이아웃에 남아 있습니다")
            # 건너뛰기 → 번호 입력과 '감시 켜고 인증번호 받기'가 화면 안으로
            page.click("#diagSkipBtn")
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            page.wait_for_timeout(700)
            boxes = page.evaluate("""() => {
                const b = (sel) => { const el = document.querySelector(sel);
                    if (!el) return null; const r = el.getBoundingClientRect();
                    return {top: Math.round(r.top), bottom: Math.round(r.bottom),
                            left: Math.round(r.left), right: Math.round(r.right)}; };
                return {diag: b('#sgDiagnose'), card: b('#sgFormCard'), phone: b('#phone'),
                        send: b('#sendSmsBtn'), exp: b('#sgExperience'), vh: window.innerHeight,
                        sw: document.documentElement.scrollWidth, iw: window.innerWidth};
            }""")
            self.assertLess(boxes["diag"]["bottom"], boxes["card"]["top"], "진단 카드와 폼 카드가 겹칩니다")
            self.assertLessEqual(boxes["phone"]["bottom"], 844, f"#phone: {boxes['phone']}")
            self.assertLessEqual(boxes["send"]["bottom"], 844, f"#sendSmsBtn: {boxes['send']}")
            # 체험 카드는 폼 아래로 내려가 한 번 스크롤하면 읽힌다
            self.assertGreater(boxes["exp"]["top"], boxes["card"]["bottom"], "체험 카드는 폼 아래에 있어야 합니다")
            self.assertEqual(boxes["sw"], boxes["iw"], "가로 넘침")
            page.screenshot(path=str(SHOT_DIR / "signup-mobile-top.png"))
            # 실제 값이 블러 없이 보인다 (체험 카드)
            numbers = page.locator("#sgLiveNumbers").inner_text().strip()
            self.assertIn("570.1억달러", numbers)
            self.assertNotIn("•••", numbers)
            case = page.locator("#sgCaseLine").inner_text().strip()
            if page.locator("#sgCaseLine").is_visible():
                self.assertRegex(case, r"1일 [+-]\d+\.\d{2}%")
                self.assertRegex(case, r"3일 [+-]\d+\.\d{2}%")
            self.assertNotIn("가져오는 중", page.locator("#sgLiveTitle").inner_text())
            self.assertIn("이 카드는 번호 없이 열려 있습니다", page.locator("#sgTrust").inner_text())
            page.locator("#sgExperience").scroll_into_view_if_needed()
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOT_DIR / "signup-mobile-form.png"))
        finally:
            ctx.close()

    def test_desktop_diagnosis_sits_above_phone_in_first_screen(self) -> None:
        ctx, page = self._open(1440, 900)
        try:
            self.assertTrue(page.locator("#sgFormCard").is_hidden(), "v93 — 첫 화면은 진단 카드")
            page.click("#diagSkipBtn")
            page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
            page.wait_for_timeout(700)
            diag = page.locator("#sgDiagnose").bounding_box()
            phone = page.locator("#phone").bounding_box()
            send = page.locator("#sendSmsBtn").bounding_box()
            exp = page.locator("#sgExperience").bounding_box()
            self.assertLess(diag["y"], phone["y"], "진단 카드가 번호 입력 위에 온다")
            self.assertLessEqual(phone["y"] + phone["height"], 900, f"desktop #phone: {phone}")
            self.assertLessEqual(send["y"] + send["height"], 900, f"desktop #sendSmsBtn: {send}")
            self.assertGreater(exp["y"], phone["y"], "체험 카드는 번호 폼 아래(신뢰 근거)에 온다")
            page.screenshot(path=str(SHOT_DIR / "signup-desktop.png"))
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()

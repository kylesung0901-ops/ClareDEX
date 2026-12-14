"""v94 — 원탭 진단 · 1단계 문구 · 체험 카드 우선순위 · 번호 입력 흐름.

배경(2026-12-14 라이브 점검)
  가입 화면에서 10명 중 9명이 진단 단계에서 나갔다. 원인은 세 가지였다.
  ① `내 구간`이 기본 미선택이라 `삼성전자`만 누르고 [10초 무료 진단 시작]을 누르면
     "내 구간을 하나 골라 주세요." alert 로 막혔다.
  ② 1단계 결과가 "원문 금액 20.84조원 · 원문 금액 19.02조원"처럼 라벨을 기계적으로 반복해
     읽는 사람에게 의미가 닿지 않았다.
  ③ 무료 체험 카드가 빗썸 콘플럭스(CFX) 입출금 공지처럼 마이너 알트 공지를 먼저 보여 줬다.

이 파일이 지키는 계약(v94)
  1) 진단기 기본값 — `내 구간`=본전·보합권(flat), `지금 고민`=공시·급변 리스크(disclosure_risk).
     마크업에도 aria-pressed=true 로 미리 눌려 있고, 스크립트도 같은 값을 채운다.
  2) 인기 종목 칩 1탭 → 종목 입력 + 즉시 진단 실행(1탭). 직접 입력은 `10초 무료 진단 시작` 1클릭.
     어느 경로든 구간·고민 때문에 alert 로 막히지 않는다(비어 있으면 기본값을 채운다).
  3) /api/diagnose-preview 1단계 본문 —
     · 같은 라벨 숫자를 두 번 쓰지 않는다("원문 금액 ... · 원문 금액 ..." 금지)
     · 원문 유형(취득결정·유상증자·CB·공급계약·실적·소송·입출금 …)과 내 구간·고민에 맞춘 해석 1~2문장
     · 매수/매도·목표가·보장·호재/악재 0건, 2~4단계는 회원 세션 전에는 잠금.
  4) /api/signup-proof — 국내 대표 공시(DART)·주요 자산·높은 등급·숫자가 있는 글을 우선.
     마이너 알트 입출금 공지는 후순위.
  5) v81/v88/v85 계약 유지 — 수신 동의 필수(서버 400 marketing_consent_required),
     자동 체크, OTP 발송 → 6자리 확인 → 가입 완료. 번호 DB 수집 구조는 그대로다.
  6) 에셋 버전 ?v=20261214v97.

실행:
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers python3 -m pytest tests/test_v94_onetap_diagnose.py -q
"""
from __future__ import annotations

import json
import os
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

SHOT_DIR = ROOT.parent / "downloads" / "claredex-v94"
ASSET_VERSION = "20261214v97"
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36")
_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)
BANNED = ("매수하", "매도하", "목표가", "보장", "무조건", "확실", "호재", "악재", "수익 보장")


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
class OneTapMarkupV94Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = config.PUBLIC_DIR.joinpath("signup.html").read_text(encoding="utf-8")

    def test_band_and_concern_have_defaults_in_markup(self) -> None:
        self.assertIn('data-pnl="flat" aria-pressed="true"', self.html,
                      "v94 — 내 구간 기본값(본전·보합권)이 미리 선택돼 있어야 합니다")
        self.assertIn('data-concern="disclosure_risk" aria-pressed="true"', self.html,
                      "v94 — 지금 고민 기본값(공시·급변 리스크)")
        self.assertIn('const DIAG_DEFAULT_PNL = "flat"', self.html)
        self.assertIn('const DIAG_DEFAULT_CONCERN = "disclosure_risk"', self.html)
        self.assertIn('const diag = { pnl: DIAG_DEFAULT_PNL, concern: DIAG_DEFAULT_CONCERN', self.html)

    def test_no_blocking_alert_on_band_or_concern(self) -> None:
        self.assertNotIn('setMsg("#diagErr", "내 구간을 하나 골라 주세요.")', self.html)
        self.assertNotIn('setMsg("#diagErr", "지금 고민을 하나 골라 주세요.")', self.html)
        # 비어 있으면 기본값을 채우고 진행한다
        self.assertIn('if (!diag.pnl) selectDiag("pnl", DIAG_DEFAULT_PNL);', self.html)
        self.assertIn('if (!diag.concern) selectDiag("concern", DIAG_DEFAULT_CONCERN);', self.html)

    def test_popular_chip_runs_diagnosis_in_one_tap(self) -> None:
        self.assertIn("startDiagnosis({ fromChip: true })", self.html)
        self.assertIn("function startDiagnosis(opts)", self.html)
        block = self.html[self.html.index('id="diagTickerChips"'):]
        block = block[:block.index("</div>", block.index("</button>"))]
        for chip in ("삼성전자", "SK하이닉스", "BTC", "ETH", "엔비디아", "테슬라"):
            self.assertIn(f'data-ticker="{chip}"', block, chip)

    def test_step_two_copy_points_at_the_next_step(self) -> None:
        self.assertIn("내 종목 S등급 공시·급변, 기사보다 먼저 받기", self.html)
        self.assertIn('방금 확인한 [" + data.ticker + "] 2~4단계 리포트 + S등급 알림 받기"', self.html)
        self.assertIn("방금 확인한 2~4단계 리포트 열기", self.html)
        # v97 — 필수 동의 줄은 담백한 한 줄로 바뀌었고 구조(체크 + [보기])는 그대로다.
        self.assertIn("알림 수신 및 이용 안내 동의", self.html)
        self.assertIn('<span class="consent-req">(필수)</span>', self.html)

    def test_consent_and_otp_flow_untouched(self) -> None:
        self.assertIn('id="marketing" name="marketing"', self.html)
        self.assertIn("function autoCheckConsent()", self.html)
        self.assertIn("function enterAdvancePhoneStep()", self.html)
        self.assertIn("async function doSignup()", self.html)
        self.assertIn('data-default-label="무료 알림 시작하기 →"', self.html)
        self.assertIn("marketing_agreed", self.html)

    def test_asset_version_bumped(self) -> None:
        for name in ("index.html", "signup.html", "briefing.html", "post.html",
                     "terms.html", "privacy.html", "offline.html"):
            text = config.PUBLIC_DIR.joinpath(name).read_text(encoding="utf-8")
            self.assertIn(ASSET_VERSION, text, name)
            self.assertNotIn("20261212v93", text, name)


# ------------------------------------------------------------------ 2) 서버 실측
class _V94ServerCase(unittest.TestCase):
    """임시 DB — 마이너 알트 공지(최신) + 대표 DART 공시 + 라벨 중복 숫자 원문."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="v94-onetap-")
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
            env=dict(env, ADMIN_PASSWORD="v94-test-password", CLAREDEX_EVENT_REMINDERS="0",
                     CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0",
                     CLAREDEX_ALLOW_PREVIEW_CODE="1", CLAREDEX_SESSION_SECRET="v94-test-secret"),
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
                card_type="dart-rights", one_line=one_line,
                what_happened=one_line, numbers=numbers,
                affected=[{"symbol": symbol, "name": asset, "market": "KR", "why": "원문 명시"}],
                source={"name": source, "url": "https://dart.fss.or.kr", "grade": "1차 공식"},
                importance=level)

        rows = [
            # ① 최신 글 — 마이너 알트 입출금 공지(체험 카드에서 밀려나야 한다)
            ("빗썸 콘플럭스(CFX) 입출금 일시 중지 안내", "coin-notice", "빗썸", "A",
             "2026-12-13T09:40:04+09:00", [],
             make("빗썸 콘플럭스(CFX) 입출금 일시 중지 안내", [], asset="콘플럭스", symbol="CFX",
                  source="빗썸", level="A")),
            # ② 대표 DART 공시 — 숫자 2개(라벨이 같은 경우)
            ("SK하이닉스 타법인주식및출자증권취득결정", "kr-stock", "금감원 DART", "B",
             "2026-12-09T07:55:00+09:00", [],
             make("SK하이닉스, 타법인 주식 취득 결정", [
                 {"label": "원문 금액", "actual": 20840000000000, "unit": "원", "display": "20.84조원"},
                 {"label": "원문 금액", "actual": 19020000000000, "unit": "원", "display": "19.02조원"},
             ], asset="SK하이닉스", symbol="000660", level="B")),
            # ③ 삼성전자 유상증자 — 진단 1단계 유형 해석용
            ("삼성전자, 3자배정 유상증자 결정 공시", "kr-stock", "금감원 DART", "S",
             "2026-12-11T09:12:00+09:00", [],
             make("삼성전자, 3자배정 유상증자 결정 — 희석률 12.4%", [
                 {"label": "희석률", "actual": 12.4, "unit": "%", "display": "12.4%",
                  "derived": "발행주식 대비"},
                 {"label": "조달 금액", "actual": 1200000000000, "unit": "원", "display": "1조 2,000억원"},
             ], asset="삼성전자", symbol="005930", level="S")),
        ]
        conn = sqlite3.connect(db_path)
        try:
            for idx, (title, category, source, level, when, _tags, card) in enumerate(rows):
                conn.execute(
                    "INSERT INTO posts (title, category, source_name, source_grade, source_url,"
                    " source_hash, verified_at, published_at, summary_lines, market_impact, tags,"
                    " created_at, importance, status, conclusion, key_numbers, affected_assets, card)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (title, category, source, "1차 공식", "https://dart.fss.or.kr" if "DART" in source else "https://www.bithumb.com",
                     f"v94-seed-{idx}", when, when, json.dumps([], ensure_ascii=False),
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


class DiagnoseCopyV94ServerTest(_V94ServerCase):
    def _preview(self, ticker: str, band: str = "flat", concern: str = "disclosure_risk") -> dict:
        status, data, _ = _call(self.base, "/api/diagnose-preview",
                                {"ticker": ticker, "pnl_band": band, "concern": concern})
        self.assertEqual(status, 200, data)
        return data

    def test_checkpoint_one_does_not_repeat_labels(self) -> None:
        data = self._preview("SK하이닉스", "loss_15_plus", "disclosure_risk")
        body = data["checkpoint_1"]["body"]
        self.assertNotIn("원문 금액 20.84조원 · 원문 금액", body, body)
        self.assertLessEqual(body.count("원문 금액"), 1, f"라벨 반복: {body}")
        self.assertIn("20.84조원", body)
        self.assertIn("19.02조원", body)
        self.assertIn("같은 이름의 숫자", body)
        # 유형 해석 — 취득 결정이 무엇을 밝힌 공시인지
        self.assertIn("취득", data["checkpoint_1"]["body"])

    def test_checkpoint_one_has_natural_interpretation_per_type_and_band(self) -> None:
        data = self._preview("삼성전자", "flat", "disclosure_risk")
        body = data["checkpoint_1"]["body"]
        self.assertIn("유상증자", data["related_post"]["title"] if data["related_post"] else "")
        self.assertIn("새 주식을 발행", body, body)
        self.assertIn("희석률 12.4%", body)
        self.assertIn("본전·보합권", body, "내 구간에 맞춘 확인 각도")
        self.assertNotIn("원문 금액 0", body)
        for word in BANNED:
            self.assertNotIn(word, body, f"금지 표현: {word}")
        for word in BANNED:
            self.assertNotIn(word, data["summary_one_line"], f"금지 표현: {word}")

    def test_locked_steps_stay_locked_without_member_session(self) -> None:
        status, data, _ = _call(self.base, "/api/diagnose-preview",
                                {"ticker": "삼성전자", "pnl_band": "flat",
                                 "concern": "disclosure_risk", "include_locked": True})
        self.assertEqual(status, 200, data)
        self.assertFalse(data["unlocked"], "가입 전에는 2~4단계가 열리면 안 됩니다")
        self.assertEqual(data["locked_checkpoints_count"], 3)
        self.assertNotIn("checkpoints", data)

    def test_invalid_band_is_still_rejected_by_the_server(self) -> None:
        status, data, _ = _call(self.base, "/api/diagnose-preview",
                                {"ticker": "삼성전자", "pnl_band": "", "concern": "disclosure_risk"})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "invalid_pnl_band")


class SignupProofV94ServerTest(_V94ServerCase):
    def test_proof_card_skips_minor_altcoin_notice(self) -> None:
        status, data, _ = _call(self.base, "/api/signup-proof")
        self.assertEqual(status, 200, data)
        post = data.get("post") or {}
        self.assertTrue(post, data)
        self.assertNotIn("콘플럭스", post.get("title", ""), data)
        self.assertTrue(any(name in post.get("title", "") for name in ("SK하이닉스", "삼성전자")), data)
        self.assertTrue(post.get("numbers"), "체험 카드는 숫자가 있는 대표 공시를 보여 줍니다")


class SignupConsentV94ServerTest(_V94ServerCase):
    def _verify_phone(self, phone: str) -> None:
        status, data, _ = _call(self.base, "/api/auth/send-sms-otp",
                                {"phone": phone, "purpose": "signup"})
        self.assertEqual(status, 200, data)
        code = data.get("preview_code")
        if not code:
            self.skipTest("실제 문자 발송 모드 — 인증번호를 알 수 없어 건너뜁니다")
        status, data, _ = _call(self.base, "/api/auth/verify-sms-otp", {"phone": phone, "code": code})
        self.assertEqual(status, 200, data)

    def _row(self, phone: str):
        digits = "".join(ch for ch in phone if ch.isdigit())
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute(
                "SELECT * FROM users WHERE REPLACE(phone, '-', '') LIKE ?", (f"%{digits[-8:]}",)
            ).fetchone()
        finally:
            conn.close()

    def test_marketing_consent_is_still_required(self) -> None:
        phone = "010-8410-1001"
        self._verify_phone(phone)
        status, data, cookie = _call(self.base, "/api/signup", {"phone": phone, "watchlist": ["BTC"]})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "marketing_consent_required")
        self.assertEqual(cookie, "")
        self.assertIsNone(self._row(phone))

    def test_otp_signup_with_consent_still_completes(self) -> None:
        phone = "010-8410-1002"
        self._verify_phone(phone)
        status, data, cookie = _call(self.base, "/api/signup",
                                     {"phone": phone, "name": "v94회원", "watchlist": ["삼성전자"],
                                      "marketing_agreed": True})
        self.assertEqual(status, 201, data)
        self.assertIn("claredex_member_session", cookie)
        row = self._row(phone)
        self.assertIsNotNone(row)
        self.assertEqual(int(row["marketing_agreed"]), 1)
        self.assertTrue(row["marketing_agreed_at"])


# ------------------------------------------------------------------ 3) 모바일 실측
class OneTapMobileV94Test(_V94ServerCase):
    def setUp(self) -> None:
        super().setUp()
        if getattr(self, "browser", None) is None:
            self.skipTest("playwright chromium 실행 불가 — 브라우저 실측을 건너뜁니다")
        SHOT_DIR.mkdir(parents=True, exist_ok=True)

    def _open(self, width: int = 390, height: int = 844):
        ctx = self.browser.new_context(
            viewport={"width": width, "height": height}, device_scale_factor=2,
            is_mobile=width < 600, has_touch=width < 600,
            user_agent=ANDROID_UA if width < 600 else None)
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(self.base + "/signup.html", wait_until="load")
        page.wait_for_timeout(1500)
        # v97 — 진단 폼은 히어로 아래 접이식이다. 진단을 만지는 실측은 펼친 뒤에 한다.
        page.click("#diagFold summary")
        page.wait_for_timeout(400)
        return ctx, page, errors

    def test_one_chip_tap_opens_result_and_phone_form(self) -> None:
        ctx, page, errors = self._open()
        try:
            # 0) 첫 화면 — 구간·고민이 기본 선택된 상태(막히지 않는 시작점)
            page.screenshot(path=str(SHOT_DIR / "step1-defaults-mobile.png"))
            pressed = page.evaluate("""() => ({
                pnl: [...document.querySelectorAll('#diagPnl .sg-opt')]
                    .filter(x => x.getAttribute('aria-pressed') === 'true').map(x => x.dataset.pnl),
                concern: [...document.querySelectorAll('#diagConcern .sg-opt')]
                    .filter(x => x.getAttribute('aria-pressed') === 'true').map(x => x.dataset.concern),
            })""")
            self.assertEqual(pressed["pnl"], ["flat"], pressed)
            self.assertEqual(pressed["concern"], ["disclosure_risk"], pressed)
            page.click('.sg-chip[data-ticker="삼성전자"]')
            # 시작 버튼을 누르지 않아도 결과가 열린다(1탭)
            page.wait_for_selector("#diagResult", state="visible", timeout=20000)
            self.assertEqual(page.locator("#diagErr").inner_text().strip(), "",
                             "구간·고민 기본값으로 막히지 않아야 합니다")
            ticker_line = page.locator("#diagResultTicker").inner_text()
            self.assertIn("삼성전자", ticker_line)
            self.assertIn("본전·보합권", ticker_line, "기본 구간이 그대로 전송된다")
            self.assertIn("공시·급변 리스크", ticker_line)
            self.assertIn("새 주식을 발행", page.locator("#diagCp1Body").inner_text())
            page.wait_for_selector("#sgFormCard", state="visible", timeout=10000)
            self.assertIn("삼성전자", page.locator("#signupFormTitle").inner_text())
            self.assertEqual(page.locator("#sendSmsBtn").inner_text().strip(), "무료 알림 시작하기 →")
            self.assertEqual(errors, [], f"페이지 스크립트 오류: {errors}")
            page.evaluate("""() => {
                const card = document.querySelector('#sgFormCard').getBoundingClientRect();
                window.scrollBy(0, card.top - window.innerHeight * 0.55);
            }""")
            page.wait_for_timeout(400)
            page.screenshot(path=str(SHOT_DIR / "onetap-samsung-mobile.png"))
            page.evaluate("window.scrollTo(0, 0)")
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOT_DIR / "onetap-samsung-mobile-top.png"))
        finally:
            ctx.close()

    def test_direct_input_without_touching_band_still_runs(self) -> None:
        ctx, page, errors = self._open()
        try:
            page.fill("#diagTicker", "SK하이닉스")
            page.click("#diagStartBtn")
            page.wait_for_selector("#diagResult", state="visible", timeout=20000)
            self.assertEqual(page.locator("#diagErr").inner_text().strip(), "")
            cp1 = page.locator("#diagCp1Body").inner_text()
            self.assertIn("같은 이름의 숫자", cp1, cp1)
            self.assertLessEqual(cp1.count("원문 금액"), 1, f"라벨 반복: {cp1}")
            self.assertEqual(errors, [], f"페이지 스크립트 오류: {errors}")
            page.screenshot(path=str(SHOT_DIR / "direct-input-sk-mobile.png"))
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()

"""v91 — 「내 종목·평단가 10초 무료 진단 → 휴대폰 인증」 퍼널 영구 테스트.

계약(2026-12-12)
  1) POST /api/diagnose-preview — 실제 posts DB 의 원문만으로 4단계 확인 순서를 만든다.
     · 입력: ticker(종목/코인) · pnl_band(loss_15_plus|flat|profit_15_plus) · concern(average_down|stop_or_trim|disclosure_risk)
     · 응답: risk_label · summary_one_line · related_post(실제 제목·시각) · checkpoint_1 · locked_checkpoints_count(3)
     · 1단계만 누구나. 2~4단계(checkpoints)·과거 사례는 **회원 세션 쿠키가 있을 때만** (include_locked).
     · 빈 종목·잘못된 구간/고민은 400 + code. 관련 원문이 없으면 시장 최신 원문을 맥락으로 쓰고 허수를 만들지 않는다.
  2) 매수/매도 권유 · 목표가 · 보장 · 호재/악재 같은 단정 표현이 생성 문장에 없다(법적 안전선).
  3) 가입(/api/signup)에 diagnosis_context 를 실으면 users.diagnosis_* 에 저장되고,
     어드민 회원 목록(ADMIN_USER_FIELDS)과 텔레그램 가입 알림 문구에 [진단: 종목 · 구간 · 고민] 이 함께 나온다.
  4) 브라우저: 인기 칩 → 구간 → 고민 → '10초 무료 진단 시작' → 1차 결과 + 체크포인트 1 + 잠금 2~4 →
     바로 아래 번호 칸 → Enter 발송 → 6자리 자동 확인 → 가입 완료 화면에서 1~4단계가 실제로 열린다.
  5) v81/v85/v88/v90 계약 유지 — OTP 필수 · 동의 자동 체크 + [보기] · bellForm GET 새로고침 3중 차단 ·
     Enter → 감시 켜고 인증번호 받기 · 3종 고지 · 사업자 푸터 · ?v=20261214v97.
  6) v93 — 첫 화면은 진단 3칸만(번호 폼 #sgFormCard 숨김). 결과가 뜨거나 건너뛰기를 누르면
     카드가 열리고, 제목은 '[삼성전자] 실시간 공시·급변 감시 켜기 + 진단 리포트 열람'이 된다.

실행:
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers python3 -m pytest tests/test_v91_diagnose_funnel.py -q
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

SHOT_DIR = ROOT.parent / "downloads" / "claredex-v91"
ASSET_VERSION = "20261214v97"
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36")
_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)
SEED_TITLE = "삼성전자, 3자배정 유상증자 결정 공시"
SEED_HASHES = ("v91-diagnose-recent", "v91-diagnose-old")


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


def _http(url: str, method: str = "GET", body: dict | None = None,
          cookie: str | None = None, timeout: int = 30) -> tuple[int, dict, dict]:
    data = None
    headers: dict[str, str] = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, dict(resp.headers), json.loads(raw or b"{}")
    except urllib.error.HTTPError as exc:  # 4xx 도 본문을 확인한다
        raw = exc.read()
        return exc.code, dict(exc.headers), json.loads(raw or b"{}")


# ------------------------------------------------------------------ 1) 정적 계약
class DiagnoseMarkupV91Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        cls.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
        cls.server = (ROOT / "server.py").read_text(encoding="utf-8")
        cls.diagnose = (ROOT / "diagnose.py").read_text(encoding="utf-8")

    def test_step_one_card_sits_below_the_phone_step(self) -> None:
        """v97 — 진단은 첫 화면에서 걷어내고 번호 입력 아래 접이식으로 내렸다."""
        lead_at = self.html.find('id="signupLead"')
        phone_at = self.html.find('id="phone"')
        diag_at = self.html.find('id="sgDiagnose"')
        self.assertTrue(0 < lead_at < phone_at < diag_at,
                        "히어로 → 번호 입력 → (접이식) 종목 진단 순서여야 합니다")
        self.assertIn('id="diagFold"', self.html)
        for needle in ('id="diagTicker"', 'id="diagTickerChips"', 'id="diagPnl"', 'id="diagConcern"',
                       'id="diagStartBtn"', 'id="diagSkipBtn"'):
            self.assertIn(needle, self.html, needle)

    def test_popular_chips_are_the_six_assets(self) -> None:
        block = self.html[self.html.index('id="diagTickerChips"'):]
        block = block[:block.index("</div>", block.index("</button>"))]
        for chip in ("삼성전자", "SK하이닉스", "BTC", "ETH", "엔비디아", "테슬라"):
            self.assertIn(f'data-ticker="{chip}"', block, chip)
        self.assertEqual(block.count("sg-chip"), 6, "인기 칩은 6개")

    def test_three_bands_and_three_concerns(self) -> None:
        for key in ("loss_15_plus", "flat", "profit_15_plus"):
            self.assertIn(f'data-pnl="{key}"', self.html, key)
        for key in ("average_down", "stop_or_trim", "disclosure_risk"):
            self.assertIn(f'data-concern="{key}"', self.html, key)
        self.assertIn("-15% 이상 물림", self.html)
        self.assertIn("본전·보합권", self.html)
        self.assertIn("+15% 이상 수익", self.html)
        self.assertIn("물타기 여부", self.html)
        self.assertIn("손절·비중 축소", self.html)
        self.assertIn("공시·급변 리스크", self.html)
        self.assertIn("10초 무료 진단 시작", self.html)
        self.assertIn("번호 입력칸으로 돌아가기 ↑", self.html)

    def test_step_two_result_and_lock_structure(self) -> None:
        result = self.html[self.html.index('id="diagResult"'):]
        result = result[:result.index('id="values"')]
        for needle in ('id="diagRisk"', 'id="diagSummary"', 'id="diagRelated"',
                       'id="diagCp1Title"', 'id="diagCp1Body"', 'id="diagUnlockCta"'):
            self.assertIn(needle, result, needle)
        self.assertIn("인증 후 즉시 열람", result)
        for locked in ("<b>2</b>", "<b>3</b>", "<b>4</b>"):
            self.assertIn(locked, result, locked)
        self.assertIn("과거 유사 사례", result)
        # v93 — 전자책은 '덤'으로 맨 아래, 핵심 혜택은 실시간 감시(4)다.
        self.assertIn("실전 매매법 전자책 PDF 함께 열람", result)
        self.assertIn("실시간 감시 ON", result)

    def test_form_title_switches_to_reprot_frame(self) -> None:
        # v94 — 번호를 넣는 이유는 '방금 확인한 [종목] 2~4단계 리포트 + S등급 알림'이다.
        self.assertIn('id="signupFormTitle"', self.html)
        self.assertIn("내 종목 S등급 공시·급변, 기사보다 먼저 받기", self.html)
        # 진단 뒤 JS 가 넣는 제목 — '방금 확인한 [종목] 2~4단계 리포트 + S등급 알림 받기'
        self.assertIn('방금 확인한 [" + data.ticker + "] 2~4단계 리포트 + S등급 알림 받기"', self.html)
        self.assertIn("무료 알림 시작하기 →", self.html)
        self.assertIn("다음 급변 공시·일정", self.html)

    def test_js_tracks_and_gates_with_member_session(self) -> None:
        self.assertIn('apiCall("/api/diagnose-preview"', self.html)
        self.assertIn("include_locked: true", self.html)
        self.assertIn('stage("diagnose_start"', self.html)
        self.assertIn('stage("diagnose_result"', self.html)
        self.assertIn('stage("diagnose_unlock"', self.html)
        self.assertIn("diagnosis_context", self.html)
        # 서버: 엔드포인트 + 생성기 + 회원 세션 잠금
        self.assertIn('if route == "/api/diagnose-preview":', self.server)
        self.assertIn("def _handle_diagnose(", self.server)
        self.assertIn("def build_preview(", self.diagnose)
        self.assertIn("include_locked", self.server)
        self.assertIn("diagnosis_context", self.server)

    def test_signup_stores_context_and_notifies_admin(self) -> None:
        self.assertIn("def parse_diagnosis_context(", self.server)
        self.assertIn("db.save_user_diagnosis(", self.server)
        self.assertIn('f"· 진단: {diag_line}"', self.server)
        self.assertIn("def diagnosis_alert_line(", self.server)
        db_src = (ROOT / "db.py").read_text(encoding="utf-8")
        for column in ("diagnosis_ticker", "diagnosis_pnl_band", "diagnosis_concern",
                       "diagnosis_risk_label", "diagnosis_at"):
            self.assertIn(column, db_src, column)
        self.assertIn("def save_user_diagnosis(", db_src)
        self.assertIn("def diagnosis_by_phones(", db_src)
        # 어드민 회원 목록 응답 + CSV 에 진단 맥락
        self.assertIn('"diagnosis_ticker", "diagnosis_pnl_band", "diagnosis_concern"', self.server)
        self.assertIn('"진단 종목", "진단 구간", "진단 고민", "진단 시각"', self.server)

    def test_admin_tables_map_the_right_field_names(self) -> None:
        # 회원 행은 diagnosis_ticker 컬럼, 리드 행은 diagnosis 객체 — 둘을 헷갈리면 한 줄이 사라진다.
        admin_js = (config.PUBLIC_DIR / "admin" / "app.js").read_text(encoding="utf-8")
        self.assertIn("u.diagnosis_ticker", admin_js)
        self.assertIn("u.diagnosis_pnl_band", admin_js)
        self.assertIn("u.diagnosis_concern", admin_js)
        self.assertIn("d.ticker", admin_js, "리드 diagnosis 객체는 ticker 키를 쓴다")
        self.assertIn("diagCell(u)", admin_js)

    def test_new_track_stages_are_registered(self) -> None:
        db_src = (ROOT / "db.py").read_text(encoding="utf-8")
        for stage in ('"diagnose_start": 1', '"diagnose_result": 1', '"diagnose_unlock": 5'):
            self.assertIn(stage, db_src, stage)
        self.assertIn('"diagnose_start", "diagnose_chip_onetap", "diagnose_result", "diagnose_unlock"', db_src)

    def test_compliance_lines_and_footer_untouched(self) -> None:
        for text in ("유사투자자문업자로 정식 금융투자업자가 아닙니다",
                     "개별 투자 상담과 자금 운용을 하지 않습니다",
                     "투자 원금 손실이 발생할 수 있으며",
                     "주식회사 웨일파트너스", "883-86-02824"):
            self.assertIn(text, self.html, text)

    def test_core_contracts_still_hold(self) -> None:
        self.assertIn('id="bellForm" method="post" action="javascript:void(0)" novalidate onsubmit="return false;"',
                      self.html)
        self.assertIn('id="marketing"', self.html)
        self.assertIn("알림 수신 및 이용 안내 동의", self.html)
        self.assertIn('id="viewConsent"', self.html)
        self.assertIn("function autoCheckConsent()", self.html)
        self.assertIn("function enterAdvancePhoneStep()", self.html)
        self.assertIn("async function doSignup()", self.html)
        self.assertIn('id="verifySmsBtn"', self.html)

    def test_static_preview_has_an_honest_note(self) -> None:
        # 정적 미리보기(Vercel·Pages)에는 진단 API 가 없다 — 빨간 오류 대신 이유를 적는다.
        self.assertIn("정적 미리보기에서는 진단이 서버에서 계산되지 않습니다", self.html)
        self.assertIn("if (err && err.network) flow.previewMode = true;", self.html)

    def test_asset_version_bumped(self) -> None:
        for name in ("index.html", "signup.html", "briefing.html", "post.html",
                     "terms.html", "privacy.html", "offline.html"):
            text = (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
            self.assertIn(ASSET_VERSION, text, name)
            self.assertNotIn("20261212v92", text, name)

    def test_css_keeps_paper_and_navy_tone(self) -> None:
        block = self.css[self.css.index("v91 · 내 종목 10초 무료 진단"):]
        self.assertIn(".sg-diag", block)
        self.assertIn(".sg-diag-locked", block)
        self.assertIn(".sg-diag-unlocked", block)
        self.assertNotIn("0 0 16px", block, "네온 글로우 금지")
        self.assertIn("1px solid var(--line-2)", block, "1px 괘선 유지")


# ------------------------------------------------------------------ 2) 서버 · 브라우저 실측
class _DiagnoseServerCase(unittest.TestCase):
    """임시 DB 에 실제 글 2건(최근·과거)을 넣고 진단 API·퍼널을 실측한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="v91-diagnose-")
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
            env=dict(env, ADMIN_PASSWORD="v91-diagnose-password", CLAREDEX_EVENT_REMINDERS="0",
                     CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0",
                     CLAREDEX_ALLOW_PREVIEW_CODE="1", CLAREDEX_SESSION_SECRET="v91-test-secret"),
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
    def _seed(cls, db_path: Path) -> None:
        sys.path.insert(0, str(ROOT))
        import card as card_schema

        def make(one_line: str, numbers: list[dict]) -> dict:
            return card_schema.make_card(
                card_type="dart-rights", one_line=one_line,
                what_happened=one_line, numbers=numbers,
                affected=[{"symbol": "005930", "name": "삼성전자", "market": "KR", "why": "원문 명시"}],
                source={"name": "금감원 DART", "url": "https://dart.fss.or.kr", "grade": "1차 공식"},
                importance="S")

        rows = [
            (SEED_TITLE, "2026-12-11T09:12:00+09:00",
             make("삼성전자, 3자배정 유상증자 결정 — 희석률 12.4% · 납입일 2026-12-18",
                  [{"label": "희석률", "actual": 12.4, "unit": "%", "display": "12.4%",
                    "derived": "발행주식 대비"},
                   {"label": "조달 금액", "actual": 1200000000000, "unit": "원",
                    "display": "1조 2,000억원"}])),
            ("삼성전자, 분기 실적 공시", "2026-10-08T08:30:00+09:00",
             make("삼성전자, 3분기 영업이익 발표", [{"label": "영업이익", "actual": 9.1, "unit": "조원",
                                                "display": "9.1조원"}])),
        ]
        conn = sqlite3.connect(db_path)
        try:
            for idx, (title, verified, card) in enumerate(rows):
                conn.execute(
                    "INSERT INTO posts (title, category, source_name, source_grade, source_url,"
                    " source_hash, verified_at, published_at, summary_lines, market_impact, tags,"
                    " created_at, importance, status, conclusion, key_numbers, affected_assets, card)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (title, "kr-stock", "금감원 DART", "1차 공식", "https://dart.fss.or.kr",
                     SEED_HASHES[idx], verified, verified, json.dumps([], ensure_ascii=False),
                     "", json.dumps(["005930", "삼성전자"], ensure_ascii=False), verified,
                     "S", "published", card["one_line"], json.dumps([], ensure_ascii=False),
                     json.dumps(["005930"], ensure_ascii=False), json.dumps(card, ensure_ascii=False)))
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

    def _preview(self, body: dict, cookie: str | None = None) -> tuple[int, dict]:
        status, _, data = _http(self.base + "/api/diagnose-preview", "POST", body, cookie=cookie)
        return status, data

    def _signup_phone(self, phone: str) -> str:
        """실제 OTP 발송 → 확인 → 가입. 가입 응답의 회원 세션 쿠키를 돌려준다."""
        status, _, sent = _http(self.base + "/api/auth/send-sms-otp", "POST",
                                {"phone": phone, "purpose": "signup"})
        self.assertEqual(status, 200, sent)
        code = sent.get("preview_code")
        self.assertTrue(code, "테스트 모드 인증번호가 응답에 없습니다")
        status, _, verified = _http(self.base + "/api/auth/verify-sms-otp", "POST",
                                    {"phone": phone, "code": code})
        self.assertEqual(status, 200, verified)
        status, headers, signed = _http(self.base + "/api/signup", "POST",
                                        {"phone": phone, "watchlist": ["삼성전자"],
                                         "marketing_agreed": True,
                                         "diagnosis_context": {"ticker": "삼성전자",
                                                               "pnl_band": "loss_15_plus",
                                                               "concern": "average_down",
                                                               "risk_label": "주의 · 공시 집중"}})
        self.assertEqual(status, 201, signed)
        cookie = (headers.get("Set-Cookie") or "").split(";")[0]
        self.assertIn("claredex_member_session=", cookie)
        return cookie


class DiagnoseApiV91Test(_DiagnoseServerCase):
    def test_preview_uses_real_related_post(self) -> None:
        status, data = self._preview({"ticker": "삼성전자", "pnl_band": "loss_15_plus",
                                      "concern": "average_down"})
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("ok"))
        self.assertEqual(data["ticker"], "삼성전자")
        self.assertEqual(data["pnl_label"], "-15% 이상 물림")
        self.assertEqual(data["concern_label"], "추가 매수 여부")
        self.assertEqual(data["related_post"]["title"], SEED_TITLE)
        self.assertIn("12-11 09:12", data["related_post"]["when"])
        self.assertEqual(data["related_post"]["url"], "/p/1")
        self.assertIn("12.4%", json.dumps(data["related_post"]["numbers"], ensure_ascii=False))
        self.assertIn("삼성전자", data["summary_one_line"])
        self.assertIn(SEED_TITLE[:12], data["summary_one_line"])
        self.assertEqual(data["locked_checkpoints_count"], 3)
        self.assertFalse(data.get("unlocked"))
        self.assertNotIn("checkpoints", data, "가입 전에는 2~4단계를 내려 주지 않는다")
        self.assertTrue(data["checkpoint_1"]["body"])
        self.assertIn("12.4%", data["checkpoint_1"]["body"])

    def test_empty_ticker_is_rejected(self) -> None:
        status, data = self._preview({"ticker": "   ", "pnl_band": "flat", "concern": "stop_or_trim"})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "ticker_required")

    def test_bad_band_and_concern_are_rejected(self) -> None:
        status, data = self._preview({"ticker": "BTC", "pnl_band": "moon", "concern": "average_down"})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "invalid_pnl_band")
        self.assertIn("loss_15_plus", (data.get("allowed") or {}).get("pnl_band", []))
        status, data = self._preview({"ticker": "BTC", "pnl_band": "flat", "concern": "pray"})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "invalid_concern")

    def test_unknown_ticker_falls_back_to_market_context(self) -> None:
        status, data = self._preview({"ticker": "듣도보도못한종목", "pnl_band": "flat",
                                      "concern": "disclosure_risk"})
        self.assertEqual(status, 200, data)
        self.assertIsNone(data["related_post"])
        self.assertIsNotNone(data["market_context"], "관련 글이 없으면 시장 최신 원문을 맥락으로 쓴다")
        self.assertIn("최근 글에 없습니다", data["summary_one_line"])
        self.assertEqual(data["risk_label"], "관찰 · 관련 원문 미확인")

    def test_locked_content_requires_member_session(self) -> None:
        body = {"ticker": "삼성전자", "pnl_band": "profit_15_plus", "concern": "stop_or_trim",
                "include_locked": True}
        status, anonymous = self._preview(body)
        self.assertEqual(status, 200, anonymous)
        self.assertFalse(anonymous.get("unlocked"), "비회원에게는 잠금을 풀지 않는다")
        self.assertNotIn("checkpoints", anonymous)

        cookie = self._signup_phone("010-9191-0001")
        status, member = self._preview(body, cookie=cookie)
        self.assertEqual(status, 200, member)
        self.assertTrue(member.get("unlocked"))
        checkpoints = member.get("checkpoints") or []
        self.assertEqual([cp["n"] for cp in checkpoints], [1, 2, 3, 4])
        for cp in checkpoints:
            self.assertTrue(cp["title"] and cp["body"], cp)

    def test_generated_copy_has_no_advisory_phrases(self) -> None:
        banned = ("매수하", "매도하", "목표가", "보장", "호재", "악재", "무조건", "확실")
        for band in ("loss_15_plus", "flat", "profit_15_plus"):
            for concern in ("average_down", "stop_or_trim", "disclosure_risk"):
                status, data = self._preview({"ticker": "삼성전자", "pnl_band": band,
                                              "concern": concern, "include_locked": True})
                self.assertEqual(status, 200, data)
                texts = [data["summary_one_line"], data["checkpoint_1"]["title"],
                         data["checkpoint_1"]["body"], data["risk_label"]]
                for cp in data.get("checkpoints") or []:
                    texts.extend([cp["title"], cp["body"]])
                blob = " ".join(texts)
                for word in banned:
                    self.assertNotIn(word, blob, f"{band}/{concern}: '{word}' 가 생성 문장에 있습니다")


class SignupDiagnosisV91Test(_DiagnoseServerCase):
    def test_signup_stores_diagnosis_and_admin_shows_it(self) -> None:
        phone = "010-9191-0002"
        status, _, sent = _http(self.base + "/api/auth/send-sms-otp", "POST",
                                {"phone": phone, "purpose": "signup"})
        self.assertEqual(status, 200, sent)
        _http(self.base + "/api/auth/verify-sms-otp", "POST",
              {"phone": phone, "code": sent["preview_code"]})
        status, headers, signed = _http(self.base + "/api/signup", "POST", {
            "phone": phone, "watchlist": ["삼성전자"], "marketing_agreed": True,
            "diagnosis_context": {"ticker": "삼성전자", "pnl_band": "loss_15_plus",
                                  "concern": "average_down", "risk_label": "주의 · 공시 집중"},
        })
        self.assertEqual(status, 201, signed)

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT diagnosis_ticker, diagnosis_pnl_band, diagnosis_concern,"
                " diagnosis_risk_label, diagnosis_at FROM users WHERE phone = ?", (phone,)
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["diagnosis_ticker"], "삼성전자")
        self.assertEqual(row["diagnosis_pnl_band"], "loss_15_plus")
        self.assertEqual(row["diagnosis_concern"], "average_down")
        self.assertEqual(row["diagnosis_risk_label"], "주의 · 공시 집중")
        self.assertTrue(row["diagnosis_at"])

        # 어드민 회원 목록 API — 운영자가 전화 전에 보는 값
        status, admin_headers, _ = _http(self.base + "/api/admin/login", "POST",
                                         {"password": "v91-diagnose-password"})
        admin_cookie = (admin_headers.get("Set-Cookie") or "").split(";")[0]
        status, _, users = _http(self.base + "/api/admin/users?q=" + phone, cookie=admin_cookie)
        self.assertEqual(status, 200, users)
        item = (users.get("items") or [{}])[0]
        self.assertEqual(item.get("diagnosis_ticker"), "삼성전자")
        self.assertEqual(item.get("diagnosis_pnl_band"), "loss_15_plus")
        self.assertEqual(item.get("diagnosis_concern"), "average_down")

    def test_telegram_signup_line_includes_diagnosis(self) -> None:
        import server as server_mod
        text = server_mod.admin_signup_text(
            phone="010-9191-0003", marketing_agreed=True, assets=["삼성전자"],
            diagnosis={"ticker": "삼성전자", "pnl_band": "loss_15_plus", "concern": "average_down"},
        )
        self.assertIn("진단: [삼성전자 · -15% 이상 물림 · 추가 매수 여부]", text)
        plain = server_mod.admin_signup_text(phone="010-9191-0004", marketing_agreed=True)
        self.assertIn("· 진단: -", plain, "진단 없이 가입하면 '-' 로 남긴다(지어내지 않는다)")

    def test_invalid_context_does_not_break_signup(self) -> None:
        phone = "010-9191-0005"
        status, _, sent = _http(self.base + "/api/auth/send-sms-otp", "POST",
                                {"phone": phone, "purpose": "signup"})
        _http(self.base + "/api/auth/verify-sms-otp", "POST",
              {"phone": phone, "code": sent["preview_code"]})
        status, _, signed = _http(self.base + "/api/signup", "POST", {
            "phone": phone, "watchlist": ["BTC"], "marketing_agreed": True,
            "diagnosis_context": {"ticker": "삼성전자", "pnl_band": "??", "concern": "average_down"},
        })
        self.assertEqual(status, 201, signed)
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT diagnosis_ticker FROM users WHERE phone = ?", (phone,)).fetchone()
        self.assertIsNone(row[0], "형식이 틀린 진단 맥락은 저장하지 않는다")


class DiagnoseFunnelBrowserV91Test(_DiagnoseServerCase):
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

    def _open(self, width: int, height: int, open_fold: bool = True):
        ctx = self.browser.new_context(
            viewport={"width": width, "height": height}, device_scale_factor=2,
            is_mobile=width < 600, has_touch=width < 600,
            user_agent=ANDROID_UA if width < 600 else None)
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(self.base + "/signup.html", wait_until="load")
        page.wait_for_timeout(1600)
        if open_fold:
            # v97 — 진단 폼은 히어로 아래 접이식이다. 실측은 펼친 뒤에 한다.
            page.click("#diagFold summary")
            page.wait_for_timeout(400)
        return ctx, page, errors

    def test_mobile_first_screen_is_phone_then_fold(self) -> None:
        """v97 — 첫 화면은 번호 입력(+체험 카드). 진단은 아래 접이식에서 펼친다."""
        ctx, page, errors = self._open(390, 844, open_fold=False)
        try:
            self.assertEqual(page.evaluate("window.scrollY"), 0)
            boxes = page.evaluate("""() => {
                const b = (sel) => { const el = document.querySelector(sel);
                    if (!el) return null; const r = el.getBoundingClientRect();
                    return {top: Math.round(r.top), bottom: Math.round(r.bottom)}; };
                return {diag: b('#sgDiagnose'), card: b('#sgFormCard'), phone: b('#phone'),
                        send: b('#sendSmsBtn'), fold: b('#diagFold'), vh: window.innerHeight,
                        sw: document.documentElement.scrollWidth, iw: window.innerWidth};
            }""")
            self.assertIsNotNone(boxes["card"], "첫 화면에 번호 폼이 있어야 합니다")
            self.assertLessEqual(boxes["phone"]["bottom"], 844, f"#phone: {boxes['phone']}")
            self.assertLessEqual(boxes["send"]["bottom"], 844, f"#sendSmsBtn: {boxes['send']}")
            self.assertFalse(page.locator("#diagFold").evaluate("el => el.open"), "진단은 접힌 채로")
            self.assertEqual(boxes["sw"], boxes["iw"], "가로 넘침")
            page.click("#diagFold summary")
            page.wait_for_timeout(400)
            doc = page.evaluate("""() => {
                const t = (sel) => { const el = document.querySelector(sel);
                    if (!el) return null;
                    return Math.round(el.getBoundingClientRect().top + window.scrollY); };
                return {diag: t('#sgDiagnose'), card: t('#sgFormCard'), fold: t('#diagFold')};
            }""")
            self.assertIsNotNone(doc["diag"], "펼치면 진단 카드가 나온다")
            self.assertGreater(doc["diag"], doc["card"], "진단은 번호 카드 아래")
            self.assertGreater(doc["fold"], doc["card"], "접이식 섹션은 번호 카드 아래")
            self.assertEqual(errors, [], f"페이지 스크립트 오류: {errors}")
            page.locator("#diagFold").screenshot(path=str(SHOT_DIR / "diagnose-mobile-step1.png"))
        finally:
            ctx.close()

    def test_mobile_funnel_end_to_end(self) -> None:
        ctx, page, errors = self._open(390, 844)
        try:
            # STEP 1 — 종목 + 구간 + 고민
            # v94 — 인기 칩은 1탭으로 바로 진단하므로, 구간·고민을 먼저 고르는 흐름은 직접 입력으로 잰다.
            page.fill("#diagTicker", "삼성전자")
            self.assertEqual(page.locator("#diagTicker").input_value(), "삼성전자")
            page.click('#diagPnl .sg-opt[data-pnl="loss_15_plus"]')
            page.click('#diagConcern .sg-opt[data-concern="average_down"]')
            page.click("#diagStartBtn")
            page.wait_for_selector("#diagResult", state="visible", timeout=20000)
            # STEP 2 — 1차 요약 + 체크포인트 1 (선명) + 잠금 2~4
            self.assertIn("삼성전자", page.locator("#diagSummary").inner_text())
            self.assertIn("12.4%", page.locator("#diagCp1Body").inner_text())
            self.assertIn("인증 후 즉시 열람", page.locator(".sg-diag-locked").inner_text())
            self.assertTrue(page.locator('a#diagRelated[href^="/p/"]').is_visible())
            locked_text = page.locator(".sg-diag-locked").inner_text()
            for n in ("2", "3", "4"):
                self.assertIn(n, locked_text)
            # 번호를 넣는 이유가 결과와 이어진다 (v94 — '방금 확인한 [삼성전자] 2~4단계 리포트')
            self.assertIn("삼성전자", page.locator("#signupFormTitle").inner_text())
            self.assertIn("2~4단계 리포트", page.locator("#signupFormTitle").inner_text())
            # 번호 칸은 진단 결과 바로 아래에 이어진다
            res = page.locator("#diagResult").bounding_box()
            card = page.locator("#sgFormCard").bounding_box()
            phone = page.locator("#phone").bounding_box()
            # v97 — 진단 결과는 번호 카드 아래(접이식 안)에 있다. 번호 카드는 위에서 그대로 열려 있다.
            self.assertGreater(res["y"], card["y"], "결과 카드는 번호 카드 아래에 있습니다")
            self.assertIsNotNone(phone, "#phone 이 없습니다")
            page.screenshot(path=str(SHOT_DIR / "diagnose-mobile-step2.png"))
            page.locator("#sgFormCard").scroll_into_view_if_needed()
            page.wait_for_timeout(250)
            # 번호 입력 → Enter = 인증번호 받기 → 6자리 자동 확인 → 가입 완료
            phone_no = "010-9191-0101"
            page.fill("#phone", phone_no)
            page.press("#phone", "Enter")
            page.wait_for_selector("#smsDelivery .code", timeout=20000)
            code = page.locator("#smsDelivery .code").inner_text().strip()
            self.assertRegex(code, r"^\d{6}$")
            page.fill("#smsCode", code)
            page.wait_for_selector("#stepSetup", state="visible", timeout=25000)
            # 약속한 1~4단계가 가입 직후 실제로 열린다
            page.wait_for_selector("#diagUnlockedList li", timeout=20000)
            page.wait_for_timeout(600)
            unlocked = page.locator("#diagUnlocked").inner_text()
            self.assertIn("삼성전자", unlocked)
            for n in ("1", "2", "3", "4"):
                self.assertIn(n, unlocked)
            self.assertIn("과거 원문", unlocked)
            self.assertNotIn("불러오지 못했습니다", unlocked)
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth"),
                             page.evaluate("window.innerWidth"))
            self.assertIn("전체 열람 열림", page.locator(".sg-diag-locked").inner_text(),
                          "가입 뒤 잠금 박스가 '열림'으로 바뀌어야 합니다")
            self.assertEqual(errors, [], f"페이지 스크립트 오류: {errors}")
            page.locator("#diagUnlocked").scroll_into_view_if_needed()
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOT_DIR / "diagnose-success.png"))
        finally:
            ctx.close()

    def test_skip_link_reaches_phone_form(self) -> None:
        ctx, page, errors = self._open(390, 844)
        try:
            page.click("#diagSkipBtn")
            page.wait_for_timeout(700)
            box = page.locator("#phone").bounding_box()
            self.assertTrue(box, "#phone 이 없습니다")
            self.assertGreaterEqual(box["y"], 0)
            self.assertLessEqual(box["y"] + box["height"], 844, "건너뛰기 뒤 번호 칸이 화면에 없다")
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    def test_desktop_shows_step_one_and_phone(self) -> None:
        ctx, page, errors = self._open(1440, 900)
        try:
            diag = page.locator("#sgDiagnose").bounding_box()
            self.assertTrue(page.locator("#sgFormCard").is_visible(), "v97 — 첫 화면에 번호 폼")
            page.wait_for_timeout(300)
            phone = page.locator("#phone").bounding_box()
            self.assertGreater(diag["y"], phone["y"], "진단은 번호 입력 아래(접이식)")
            self.assertLessEqual(phone["y"] + phone["height"], 900, f"desktop #phone: {phone}")
            page.fill("#diagTicker", "삼성전자")
            page.click('#diagPnl .sg-opt[data-pnl="profit_15_plus"]')
            page.click('#diagConcern .sg-opt[data-concern="stop_or_trim"]')
            page.click("#diagStartBtn")
            page.wait_for_selector("#diagResult", state="visible", timeout=20000)
            self.assertIn("삼성전자", page.locator("#diagResultTicker").inner_text())
            self.assertEqual(errors, [])
            page.screenshot(path=str(SHOT_DIR / "diagnose-desktop.png"))
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()

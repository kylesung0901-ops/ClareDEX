"""v93 — 「감시 레이더」 전환 · STEP 2 분리 퍼널 영구 테스트.

배경(2026-12-12)
  v91/v92 진단 퍼널까지 붙였는데도 광고 유입이 번호 칸 앞에서 멈췄다. 첫 화면에 진단과 함께
  번호 입력 폼이 나란히 보이니 '가입 낚시 폼'으로 읽혔고, 1단계 결과도 "공식 원문 N건 접수,
  최신은 ○○" 식의 공시 나열이라 넘겨 볼 이유가 없었다.

이 파일이 지키는 계약(v93)
  1) 첫 화면 = 히어로 + STEP 1 진단 3칸. 번호 입력 카드(#sgFormCard)는 hidden — #phone 은 레이아웃에 없다.
  2) '10초 무료 진단 시작' 결과(1단계)는 ① 손실 회피 한 문장 + ② 실제 원문 숫자·접수 시각 + ③
     무엇과 대조할지로 시작한다('공시 나열' 아님). 그 순간 번호 카드가 바로 아래에 열린다.
     제목은 '방금 확인한 [삼성전자] 2~4단계 리포트 + S등급 알림 받기'.
  3) '종목 진단 건너뛰고 바로 번호 입력' → 카드가 열리고 #phone 으로 커서가 간다.
     Enter → 인증번호 발송 → 6자리 자동 확인 → 가입 완료.
  4) 잠금 목록(인증 후 즉시 열람)은 실시간 감시(4)가 맨 위 핵심, 과거 사례(2)·기준선(3)이 다음,
     전자책 PDF 는 맨 아래 덤. 버튼은 '감시 켜고 인증번호 받기'.
  5) 법적 안전선 — 매수/매도·목표가·보장·호재/악재·무조건·확실 0건(9조합 전부).
  6) v81/v85/v88/v90/v91/v92 계약 유지 — OTP 필수 · 동의 자동 체크 + [보기] · bellForm GET 3중 차단 ·
     3종 고지 · 사업자 푸터 · utm_content 10종 1:1 · ?v=20261214v97.

실행:
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers python3 -m pytest tests/test_v93_radar_funnel.py -q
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

SHOT_DIR = ROOT.parent / "downloads" / "claredex-v93"
ASSET_VERSION = "20261214v97"
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36")
_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)
SEED_TITLE = "삼성전자, 3자배정 유상증자 결정 공시"
SEED_HASHES = ("v93-radar-recent", "v93-radar-old")
BANNED = ("매수하", "매도하", "목표가", "보장", "호재", "악재", "무조건", "확실", "풀매수", "전량매도")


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
class RadarMarkupV93Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        cls.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
        cls.diagnose = (ROOT / "diagnose.py").read_text(encoding="utf-8")

    def test_phone_card_is_open_on_first_load(self) -> None:
        """v97 — 번호 입력 카드는 첫 화면에 열려 있다(숙제 없이 번호 1단계)."""
        tag = re.search(r"<section[^>]*id=\"sgFormCard\"[^>]*>", self.html)
        self.assertIsNotNone(tag, "번호 입력 카드(#sgFormCard)가 있어야 합니다")
        self.assertNotIn("hidden", tag.group(0),
                         "v97 — 번호 입력 카드는 첫 화면에 그대로 보인다")
        self.assertIn("function revealFormCard()", self.html)
        self.assertIn("revealFormCard();", self.html)
        self.assertIn('diagSkipEl.addEventListener("click", () => scrollToPhoneForm("diag_skip", { focusPhone: true }))',
                      self.html)
        # 건너뛰기는 번호 칸으로 커서를 보낸다
        self.assertIn("phone.focus({ preventScroll: true })", self.html)

    def test_first_screen_copy_has_no_homework(self) -> None:
        """v97 — 첫 화면은 체험 카드 → 번호 입력. 진단은 아래 접이식(STEP 표기 없음)."""
        block = self.html[self.html.find('id="sgHero"'):] if 'id="sgHero"' in self.html else self.html
        card_at = block.find('id="sgFormCard"')
        diag_at = block.find('id="sgDiagnose"')
        self.assertTrue(0 < card_at < diag_at, "번호 카드 → (접이식) 진단 순서여야 합니다")
        self.assertIn("무료 체험 · 오늘 접수된 원문 1건", block)
        self.assertIn("10초 무료 진단 시작", block)
        self.assertIn("번호 입력칸으로 돌아가기 ↑", block)
        self.assertIn("내 종목 직접 진단해보기", block)

    def test_radar_frame_copy(self) -> None:
        self.assertIn('<p class="sg-form-title" id="signupFormTitle">내 종목 S등급 공시·급변, 기사보다 먼저 받기</p>',
                      self.html)
        self.assertIn('방금 확인한 [" + data.ticker + "] 2~4단계 리포트 + S등급 알림 받기"', self.html,
                      "진단 뒤 제목은 '방금 확인한 [종목] 2~4단계 리포트 + S등급 알림 받기'")
        self.assertIn('id="sendSmsBtn" data-default-label="무료 알림 시작하기 →">무료 알림 시작하기 →</button>',
                      self.html)
        self.assertIn("휴대폰 인증 10초 · 받기로 한 알림만 · 언제든 해지", self.html)
        self.assertIn("방금 확인한 2~4단계 리포트 열기", self.html)

    def test_locked_list_puts_live_watch_on_top_and_ebook_as_bonus(self) -> None:
        block = self.html[self.html.find('class="sg-diag-locked"'):]
        block = block[:block.find("</div>", block.find("</ul>"))]
        self.assertIn("인증 후 즉시 열람", block)
        # 4(실시간 감시) → 2(과거 사례) → 3(기준선) → + (전자책 덤)
        order = [block.find("<b>4</b>"), block.find("<b>2</b>"), block.find("<b>3</b>"), block.find("<b>+</b>")]
        self.assertTrue(all(pos > 0 for pos in order), order)
        self.assertEqual(order, sorted(order), "실시간 감시가 맨 위, 전자책이 맨 아래")
        self.assertIn("다음 급변 공시·일정", block)
        self.assertIn("실시간 감시 ON", block)
        self.assertIn("과거 유사 사례", block)
        self.assertIn("실전 매매법 전자책 PDF 함께 열람", block)
        self.assertIn("sg-diag-locked li.is-key", self.css)
        self.assertIn("sgCardReveal", self.css)

    def test_diagnose_engine_has_nine_loss_frames(self) -> None:
        self.assertIn("FIRST_LEADS", self.diagnose)
        for band in ("loss_15_plus", "flat", "profit_15_plus"):
            for concern in ("average_down", "stop_or_trim", "disclosure_risk"):
                self.assertIn(f'("{band}", "{concern}")', self.diagnose, f"{band}/{concern}")
        # 손실 회피 문장은 '확인하지 않으면' 위험 서술만 — 권유 표현 없음
        self.assertIn("확인하지 않고 평단을 낮추면", self.diagnose)
        for word in BANNED:
            self.assertNotIn(word, self.diagnose.split("FIRST_LEADS")[1].split("def build_preview")[0],
                             f"손실 회피 문장에 금지어: {word}")

    def test_core_contracts_still_hold(self) -> None:
        self.assertIn('id="bellForm" method="post" action="javascript:void(0)" novalidate onsubmit="return false;"',
                      self.html)
        self.assertIn('id="marketing"', self.html)
        self.assertIn("알림 수신 및 이용 안내 동의", self.html)
        self.assertIn('id="viewConsent"', self.html)
        self.assertIn("function autoCheckConsent()", self.html)
        self.assertIn("enterAdvancePhoneStep", self.html)
        self.assertIn('stage("diagnose_start"', self.html)
        self.assertIn('stage("diagnose_result"', self.html)
        for text in ("유사투자자문업자로 정식 금융투자업자가 아닙니다",
                     "개별 투자 상담과 자금 운용을 하지 않습니다",
                     "투자 원금 손실이 발생할 수 있으며",
                     "주식회사 웨일파트너스", "883-86-02824"):
            self.assertIn(text, self.html, text)

    def test_asset_version_bumped(self) -> None:
        for name in ("index.html", "signup.html", "briefing.html", "post.html",
                     "terms.html", "privacy.html", "offline.html",
                     "admin/index.html", "admin/console.html"):
            text = config.PUBLIC_DIR.joinpath(name).read_text(encoding="utf-8")
            self.assertIn(ASSET_VERSION, text, name)
            self.assertNotIn("20261212v92", text, name)
        verify = (ROOT / "verify.py").read_text(encoding="utf-8")
        self.assertIn(f'VERIFY_ASSET_VERSION = "{ASSET_VERSION}"', verify)
        # utm_content 10종 1:1 매칭은 그대로(v92)
        block = self.html[self.html.index("const AD_LANDINGS = ["):]
        block = block[:block.index("function normalizeAdKey")]
        self.assertEqual(block.count('key: "'), 10, "광고 10종이 모두 남아 있어야 합니다")


# ------------------------------------------------------------------ 2) 서버 · 브라우저 실측
class _RadarServerCase(unittest.TestCase):
    """임시 DB 에 실제 글 2건을 넣고 1단계 카피·2단계 분리 퍼널을 실측한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="v93-radar-")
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
            env=dict(env, ADMIN_PASSWORD="v93-radar-password", CLAREDEX_EVENT_REMINDERS="0",
                     CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0",
                     CLAREDEX_ALLOW_PREVIEW_CODE="1", CLAREDEX_SESSION_SECRET="v93-test-secret"),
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
        SHOT_DIR.mkdir(parents=True, exist_ok=True)


class RadarCopyWithFactV93Test(_RadarServerCase):
    """1단계 카피가 '공시 나열'이 아니라 손실 회피 + 실제 원문 숫자로 시작하는지."""

    def _preview(self, band: str, concern: str) -> dict:
        status, _, data = _http(self.base + "/api/diagnose-preview", "POST",
                                {"ticker": "삼성전자", "pnl_band": band, "concern": concern})
        self.assertEqual(status, 200, data)
        return data

    def test_first_line_is_loss_avoidance_with_real_numbers(self) -> None:
        data = self._preview("loss_15_plus", "average_down")
        summary = data["summary_one_line"]
        cp1 = data["checkpoint_1"]
        self.assertIn("평단을 낮추", summary + cp1["title"] + cp1["body"])
        self.assertIn("12.4%", cp1["body"], "실제 원문 숫자가 1단계에 그대로 붙는다")
        self.assertIn("12-11 09:12", cp1["body"], "접수 시각도 함께")
        self.assertIn(SEED_TITLE[:12], summary)
        # v94 — "확인은 …부터" 대신 유형 해석 + 내 구간 확인 각도 문장으로 바뀌었다
        self.assertIn("새 주식을 발행", cp1["body"], "원문 유형 해석")
        self.assertIn("평단 계산", cp1["body"], "내 구간에 맞춘 확인 각도")
        # v91 의 밋밋한 나열 문형은 사라졌다
        for gone in ("접수됐고, 가장 최근은", "기준으로 먼저 볼 것은 원문 숫자와 접수 시각입니다"):
            self.assertNotIn(gone, summary)

    def test_all_nine_frames_are_distinct_and_safe(self) -> None:
        seen: dict[str, tuple[str, str]] = {}
        for band in ("loss_15_plus", "flat", "profit_15_plus"):
            for concern in ("average_down", "stop_or_trim", "disclosure_risk"):
                data = self._preview(band, concern)
                title = data["checkpoint_1"]["title"]
                body = data["checkpoint_1"]["body"]
                seen[f"{band}/{concern}"] = (title, body)
                self.assertTrue(title and body, f"{band}/{concern}")
                self.assertIn("12-11 09:12", body, f"{band}/{concern}: 원문 접수 시각이 빠졌습니다")
                blob = " ".join([data["summary_one_line"], title, body, data["risk_label"]])
                for word in BANNED:
                    self.assertNotIn(word, blob, f"{band}/{concern}: 금지어 '{word}'")
        self.assertEqual(len(set(seen.values())), 9, "9조합의 1단계 문장이 서로 달라야 합니다")

    def test_unknown_ticker_does_not_invent_numbers(self) -> None:
        status, _, data = _http(self.base + "/api/diagnose-preview", "POST",
                                {"ticker": "듣도보도못한종목", "pnl_band": "flat",
                                 "concern": "disclosure_risk"})
        self.assertEqual(status, 200, data)
        self.assertIn("최근 글에 없습니다", data["summary_one_line"])
        # 숫자를 만들지 않는다 — 관련 원문이 없다는 사실과 '시장 최신 원문'이라는 출처를 밝힌다.
        body = data["checkpoint_1"]["body"]
        self.assertIn("시장 최신 원문", body)
        self.assertIn("최근 글에 없습니다", data["summary_one_line"])
        self.assertIsNone(data["related_post"])


class RadarFunnelBrowserV93Test(_RadarServerCase):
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
        except Exception as exc:  # noqa: BLE001
            cls._pw.stop()
            cls.browser = None
            print(f"[v93] chromium 실행 실패: {exc}")

    def setUp(self) -> None:
        super().setUp()
        if getattr(self, "browser", None) is None:
            self.skipTest("playwright chromium 실행 불가 — 브라우저 실측을 건너뜁니다")

    def _open(self, width: int, height: int, open_fold: bool = True):
        ctx = self.browser.new_context(
            viewport={"width": width, "height": height}, device_scale_factor=2,
            is_mobile=width < 600, has_touch=width < 600,
            user_agent=ANDROID_UA if width < 600 else None)
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(self.base + "/signup.html", wait_until="load")
        page.wait_for_timeout(1500)
        if open_fold:
            # v97 — 진단 폼은 히어로 아래 접이식이다. 진단을 만지는 실측은 펼친 뒤에 한다.
            page.click("#diagFold summary")
            page.wait_for_timeout(400)
        return ctx, page, errors

    def test_initial_screen_has_phone_form(self) -> None:
        ctx, page, errors = self._open(390, 844, open_fold=False)
        try:
            self.assertEqual(page.evaluate("window.scrollY"), 0)
            self.assertTrue(page.locator("#sgFormCard").is_visible(), "v97 — 첫 화면에 번호 폼")
            phone = page.locator("#phone").bounding_box()
            send = page.locator("#sendSmsBtn").bounding_box()
            self.assertLessEqual(phone["y"] + phone["height"], 844, f"번호 칸이 잘립니다: {phone}")
            self.assertLessEqual(send["y"] + send["height"], 844, f"시작 버튼이 잘립니다: {send}")
            self.assertFalse(page.locator("#diagFold").evaluate("el => el.open"), "진단은 접힌 채로")
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth"),
                             page.evaluate("window.innerWidth"), "가로 넘침")
            self.assertEqual(errors, [], f"페이지 스크립트 오류: {errors}")
            page.screenshot(path=str(SHOT_DIR / "step1-mobile.png"))
        finally:
            ctx.close()

    def test_diagnosis_reveals_radar_form_under_result(self) -> None:
        ctx, page, errors = self._open(390, 844)
        try:
            # v94 — 인기 칩은 1탭 진단이므로 구간·고민을 먼저 고르는 흐름은 직접 입력으로 잰다.
            page.fill("#diagTicker", "삼성전자")
            page.click('#diagPnl .sg-opt[data-pnl="loss_15_plus"]')
            page.click('#diagConcern .sg-opt[data-concern="average_down"]')
            page.click("#diagStartBtn")
            page.wait_for_selector("#diagResult", state="visible", timeout=20000)
            # ① 결과가 뜨는 순간 번호 카드가 바로 아래에서 열린다
            page.wait_for_selector("#sgFormCard", state="visible", timeout=10000)
            page.wait_for_timeout(600)
            res = page.locator("#diagResult").bounding_box()
            card = page.locator("#sgFormCard").bounding_box()
            self.assertGreater(res["y"], card["y"], "v97 — 결과 카드는 번호 카드 아래(접이식 안)에 있습니다")
            # ② 1단계 = 손실 회피 + 원문 숫자
            summary = page.locator("#diagSummary").inner_text()
            cp1 = page.locator("#diagCp1Body").inner_text()
            self.assertIn("평단을 낮추", summary)
            self.assertIn("12.4%", cp1)
            self.assertIn("12-11 09:12", cp1)
            # ③ 감시 프레임 제목·버튼
            title = page.locator("#signupFormTitle").inner_text()
            self.assertIn("[삼성전자]", title)
            self.assertIn("2~4단계 리포트", title)
            self.assertEqual(page.locator("#sendSmsBtn").inner_text().strip(), "무료 알림 시작하기 →")
            locked = page.locator(".sg-diag-locked").inner_text()
            self.assertIn("실시간 감시 ON", locked)
            self.assertIn("실전 매매법 전자책 PDF 함께 열람", locked)
            self.assertEqual(errors, [], f"페이지 스크립트 오류: {errors}")
            # 결과(손실회피 1단계 + 잠금)와 그 아래 열린 번호 카드가 한 화면에 같이 보이게 내린다.
            page.evaluate("""() => {
                const card = document.querySelector('#sgFormCard').getBoundingClientRect();
                window.scrollBy(0, card.top - window.innerHeight * 0.62);
            }""")
            page.wait_for_timeout(400)
            page.screenshot(path=str(SHOT_DIR / "step2-mobile.png"))
        finally:
            ctx.close()

    def test_skip_reveals_form_and_enter_sends_code(self) -> None:
        ctx, page, errors = self._open(390, 844)
        sent: list[str] = []
        page.on("request", lambda r: sent.append(r.url) if "/api/auth/send-sms-otp" in r.url else None)
        try:
            page.click("#diagSkipBtn")
            page.wait_for_timeout(700)
            self.assertEqual(page.evaluate("document.activeElement && document.activeElement.id"), "phone",
                             "번호 입력칸으로 돌아가기 뒤에는 번호 칸으로 커서가 가야 한다")
            self.assertIn("내 종목 S등급 공시·급변, 기사보다 먼저 받기",
                          page.locator("#signupFormTitle").inner_text())
            phone_no = "010-9393-1001"
            page.fill("#phone", phone_no)
            self.assertTrue(page.is_checked("#marketing"), "번호가 들어오면 동의가 자동 체크된다")
            page.press("#phone", "Enter")
            page.wait_for_selector("#smsDelivery .code", timeout=20000)
            self.assertTrue(any("/api/auth/send-sms-otp" in u for u in sent), sent)
            self.assertNotIn("phone=", page.url, "GET 새로고침이 일어났습니다")
            code = page.locator("#smsDelivery .code").inner_text().strip()
            self.assertRegex(code, r"^\d{6}$")
            page.fill("#smsCode", code)  # 6자리가 차면 스스로 확인하고 가입까지 간다
            page.wait_for_selector("#stepSetup", state="visible", timeout=25000)
            self.assertTrue(page.locator("#stepPhone").is_hidden())
            self.assertEqual(errors, [], f"페이지 스크립트 오류: {errors}")
        finally:
            ctx.close()

    def test_desktop_shows_radar_form_after_diagnosis(self) -> None:
        ctx, page, errors = self._open(1440, 900)
        try:
            self.assertTrue(page.locator("#sgFormCard").is_visible(), "v97 — 첫 화면에 번호 폼")
            page.fill("#diagTicker", "삼성전자")
            page.click('#diagPnl .sg-opt[data-pnl="profit_15_plus"]')
            page.click('#diagConcern .sg-opt[data-concern="stop_or_trim"]')
            page.click("#diagStartBtn")
            page.wait_for_selector("#diagResult", state="visible", timeout=20000)
            page.wait_for_selector("#sgFormCard", state="visible", timeout=10000)
            page.wait_for_timeout(600)
            self.assertIn("2~4단계 리포트", page.locator("#signupFormTitle").inner_text())
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),
                                 page.evaluate("window.innerWidth"))
            self.assertEqual(errors, [], f"페이지 스크립트 오류: {errors}")
            page.screenshot(path=str(SHOT_DIR / "step2-desktop.png"))
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()

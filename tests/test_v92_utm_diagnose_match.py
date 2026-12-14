"""v92 — 메타 광고 utm_content별 진단기(#sgDiagnose) 첫 문장·부제·고민 프리셋 1:1 매칭.

계약(2026-12-12)
  1) 광고 10종(01~10) 각각에 #sgDiagnose 의 제목(h2)·부제(p)·기본 고민(concern) 1개가 1:1로 붙는다.
     · 08_지표구간_과열과바닥 → "내 종목, 지금 과열인지 바닥인지 10초 대조"
     · 09_급변동_원인요약     → "내 종목, 오늘 왜 흔들렸는지 원문과 10초 대조"
     · 07_유상증자_CB공시알림 → "내 종목, 유상증자·CB 공시 리스크 10초 확인"
     · 01_정보지체_원문먼저   → "기사 뜨기 전, 내 종목 원문부터 10초 대조"
     · 04_포지션진단_차트1장  → "내 구간 기준으로 지금 볼 순서 10초 정리"
  2) 프리셋은 **고민 버튼 1개만** 미리 눌린 상태다. v94 부터 내 구간은 기본값(본전·보합권)이
     미리 선택돼 있고, 사용자는 언제든 다른 구간·고민 버튼으로 바꿀 수 있다.
  3) 광고 없이 들어온 기본 접속(utm_content 없음)과 모르는 utm 값은 v94 기본값
     (구간 flat · 고민 disclosure_risk)으로 시작한다 — 구간·고민 때문에 alert 로 막히지 않는다.
  4) 진입 맥락(from=position·derivatives·post)에서는 광고 문구가 화면을 덮어쓰지 않는다(v83 계약).
  5) 주소의 utm 값은 문구 매칭에만 쓰고 화면 텍스트로 옮기지 않는다.
  6) v93 — 390×844 첫 화면은 진단 카드만(#sgFormCard 숨김). 진단 카드가 스크롤 0에 끝까지 들어오고,
     번호 입력·[감시 켜고 인증번호 받기]는 건너뛰기/진단 결과 뒤에 화면 안으로 들어온다.
  7) v91/v90/v88 계약 보존 — 진단기 3칸·API·OTP 퍼널 그대로, 에셋 버전 ?v=20261214v97.

실행:
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers python3 -m pytest tests/test_v92_utm_diagnose_match.py -q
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
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402

SHOT_DIR = ROOT.parent / "downloads" / "claredex-v92"
ASSET_VERSION = "20261214v97"
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36")
_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)
SEED_TITLE = "삼성전자, 3자배정 유상증자 결정 공시"
SEED_HASHES = ("v92-utm-recent", "v92-utm-old")

# 광고 10종 — utm_content 원문값 · 진단기 제목 · 기본 고민
EXPECTED = {
    "01_정보지체_원문먼저": {
        "title": "기사 뜨기 전, 내 종목 원문부터 10초 대조",
        "concern": "disclosure_risk",
    },
    "02_영어원문_3줄결론": {
        "title": "영어 원문 3줄 결론, 내 종목부터 10초 대조",
        "concern": "disclosure_risk",
    },
    "03_새벽발표_아침브리핑": {
        "title": "새벽 발표 놓쳤다면, 내 종목 10초 대조",
        "concern": "stop_or_trim",
    },
    "04_포지션진단_차트1장": {
        "title": "내 구간 기준으로 지금 볼 순서 10초 정리",
        "concern": "average_down",
    },
    "05_기준부재_전자책": {
        "title": "흔들릴 때 볼 원문 기준, 내 종목 10초 대조",
        "concern": "stop_or_trim",
    },
    "06_찌라시_팩트만": {
        "title": "찌라시 말고 원문 팩트로, 내 종목 10초 대조",
        "concern": "disclosure_risk",
    },
    "07_유상증자_CB공시알림": {
        "title": "내 종목, 유상증자·CB 공시 리스크 10초 확인",
        "concern": "disclosure_risk",
    },
    "08_지표구간_과열과바닥": {
        "title": "내 종목, 지금 과열인지 바닥인지 10초 대조",
        "concern": "stop_or_trim",
    },
    "09_급변동_원인요약": {
        "title": "내 종목, 오늘 왜 흔들렸는지 원문과 10초 대조",
        "concern": "disclosure_risk",
    },
    "10_체크리스트_3단계": {
        "title": "매매 전 딱 3단계, 내 종목 10초 점검",
        "concern": "average_down",
    },
}
DEFAULT_TITLE = "내 종목, 지금 무엇부터 확인할까요?"
CONCERN_KEYS = ("average_down", "stop_or_trim", "disclosure_risk")

_OPEN_JS = """() => {
  const pressed = (sel, key) => [...document.querySelectorAll(sel + ' .sg-opt')]
    .filter(x => x.getAttribute('aria-pressed') === 'true').map(x => x.dataset[key]);
  const box = (sel) => { const el = document.querySelector(sel); if (!el) return null;
    const r = el.getBoundingClientRect();
    return {top: Math.round(r.top), bottom: Math.round(r.bottom)}; };
  const card = document.querySelector('#sgDiagnose');
  return {
    title: (document.querySelector('#sgDiagTitle') || {}).textContent || '',
    sub: (document.querySelector('#sgDiagSub') || {}).textContent || '',
    subHTML: (document.querySelector('#sgDiagSub') || {}).innerHTML || '',
    concern: pressed('#diagConcern', 'concern'),
    pnl: pressed('#diagPnl', 'pnl'),
    cardText: card ? card.innerText : '',
    error: (document.querySelector('#diagErr') || {}).textContent || '',
    diag: box('#sgDiagnose'), proof: box('#sgExperience'), phone: box('#phone'), send: box('#sendSmsBtn'),
    vh: window.innerHeight,
    sw: document.documentElement.scrollWidth, iw: window.innerWidth,
    scrollY: window.scrollY,
    docTitle: document.title
  };
}"""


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
class UtmDiagnoseCopyV92Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = config.PUBLIC_DIR.joinpath("signup.html").read_text(encoding="utf-8")
        start = cls.html.index("const AD_LANDINGS = [")
        cls.ads = cls.html[start:cls.html.index("function normalizeAdKey", start)]

    def test_asset_version_bumped(self) -> None:
        for name in ("index.html", "signup.html", "briefing.html", "post.html",
                     "terms.html", "privacy.html", "offline.html"):
            text = config.PUBLIC_DIR.joinpath(name).read_text(encoding="utf-8")
            self.assertIn(ASSET_VERSION, text, name)
            self.assertNotIn("20261212v92", text, name)

    def test_every_ad_has_diag_title_sub_and_single_concern(self) -> None:
        chunks = {}
        for key in EXPECTED:
            start = self.ads.index(f'key: "{key}"')
            nxt = self.ads.find('key: "', start + 5)
            chunks[key] = self.ads[start:nxt if nxt != -1 else len(self.ads)]
        for key, want in EXPECTED.items():
            block = chunks[key]
            self.assertIn(f'diag: "{want["title"]}"', block, key)
            self.assertRegex(block, r'diagSub: "[^\"]{10,}"', key)
            self.assertIn(f'concern: "{want["concern"]}"', block, key)
            self.assertEqual(block.count("concern: "), 1, f"{key}: 고민 프리셋은 1개만")
        self.assertEqual(self.ads.count('key: "'), 10, "광고 10종이 모두 남아 있어야 합니다")

    def test_brief_examples_are_verbatim(self) -> None:
        for title in ("내 종목, 지금 과열인지 바닥인지 10초 대조",
                      "내 종목, 오늘 왜 흔들렸는지 원문과 10초 대조",
                      "내 종목, 유상증자·CB 공시 리스크 10초 확인",
                      "기사 뜨기 전, 내 종목 원문부터 10초 대조",
                      "내 구간 기준으로 지금 볼 순서 10초 정리"):
            self.assertIn(title, self.ads, title)
        self.assertIn("최근 공포탐욕·김프·원문 흐름과 견줘", self.ads, "08 부제 문구")

    def test_default_markup_has_v94_defaults(self) -> None:
        self.assertIn(DEFAULT_TITLE, self.html)
        block = self.html[self.html.index('id="sgDiagSub"'):]
        self.assertIn("종목만 누르면", block[:400])
        # v94 — 구간·고민 기본값은 마크업에도 미리 눌린 상태로 있다(첫 페인트부터 선택)
        self.assertIn('data-pnl="flat" aria-pressed="true"', self.html)
        self.assertIn('data-concern="disclosure_risk" aria-pressed="true"', self.html)
        for key in CONCERN_KEYS:
            self.assertIn(f'data-concern="{key}"', self.html, key)

    def test_preset_is_ad_only_and_skips_entry_contexts(self) -> None:
        self.assertIn("function applyAdConcernPreset()", self.html)
        fn = self.html[self.html.index("function applyAdConcernPreset()"):]
        fn = fn[:fn.index("applyAdConcernPreset();")]
        self.assertIn("if (!AD_LANDING || !AD_LANDING.concern) return;", fn,
                      "광고가 없으면 고민을 미리 고르지 않는다")
        self.assertIn("if (POSITION_CONTEXT || DERIV_CONTEXT || POST_CONTEXT) return;", fn)
        self.assertIn('selectDiag("concern", AD_LANDING.concern);', fn)
        # 프리셋은 uTM 값이 아니라 코드 안의 고정 문자열을 쓴다
        self.assertIn('diagTitle.textContent = AD_LANDING.diag;', self.html)

    def test_v91_funnel_contract_still_here(self) -> None:
        for needle in ('id="sgDiagnose"', 'id="diagTicker"', 'id="diagPnl"', 'id="diagConcern"',
                       'id="diagStartBtn"', 'id="diagSkipBtn"', 'id="diagResult"',
                       'id="diagUnlockCta"', "10초 무료 진단 시작", "번호 입력칸으로 돌아가기 ↑"):
            self.assertIn(needle, self.html, needle)
        # v94 — 구간·고민은 기본 선택 + 자동 채움. alert 로 막는 문구는 남기지 않는다.
        self.assertNotIn('setMsg("#diagErr", "내 구간을 하나 골라 주세요.")', self.html)
        self.assertNotIn('setMsg("#diagErr", "지금 고민을 하나 골라 주세요.")', self.html)
        self.assertIn('const DIAG_DEFAULT_PNL = "flat"', self.html)
        self.assertIn("/api/diagnose-preview", self.html)


# ------------------------------------------------------------------ 2) 서버 · 브라우저 실측
class _UtmDiagnoseServerCase(unittest.TestCase):
    """임시 DB 에 실제 글 2건을 넣고 광고별 진단기 화면을 실측한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="v92-utm-")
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
            env=dict(env, ADMIN_PASSWORD="v92-utm-password", CLAREDEX_EVENT_REMINDERS="0",
                     CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0",
                     CLAREDEX_ALLOW_PREVIEW_CODE="1", CLAREDEX_SESSION_SECRET="v92-test-secret"),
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
        if getattr(self, "browser", None) is None:
            self.skipTest("playwright chromium 실행 불가 — 브라우저 실측을 건너뜁니다")
        SHOT_DIR.mkdir(parents=True, exist_ok=True)

    def _open(self, query: str = "", width: int = 390, height: int = 844,
              open_fold: bool = True):
        ctx = self.browser.new_context(
            viewport={"width": width, "height": height}, device_scale_factor=2,
            is_mobile=width < 600, has_touch=width < 600,
            user_agent=ANDROID_UA if width < 600 else None)
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(self.base + "/signup.html" + query, wait_until="load")
        page.wait_for_timeout(1600)
        if open_fold:
            # v97 — 진단 폼은 히어로 아래 접이식이다. 진단을 만지는 실측은 펼친 뒤에 한다.
            page.click("#diagFold summary")
            page.wait_for_timeout(400)
        return ctx, page, errors

    @staticmethod
    def _utm(key: str) -> str:
        return "?utm_source=meta&utm_medium=paid&utm_campaign=cold&utm_content=" + urllib.parse.quote(key)


class UtmDiagnoseBrowserV92Test(_UtmDiagnoseServerCase):
    def test_08_heat_or_floor_copy_and_preset(self) -> None:
        ctx, page, errors = self._open(self._utm("08_지표구간_과열과바닥"), open_fold=False)
        try:
            data = page.evaluate(_OPEN_JS)
            want = EXPECTED["08_지표구간_과열과바닥"]
            self.assertEqual(data["title"], want["title"])
            self.assertIn("공포탐욕·김프", data["sub"])
            self.assertIn("<b>", data["subHTML"], "핵심 구절은 굵게")
            self.assertEqual(data["concern"], [want["concern"]], "고민 1개만 미리 선택")
            self.assertEqual(data["pnl"], ["flat"], "v94 — 내 구간은 기본값(본전·보합권)이 선택돼 있다")
            self.assertEqual(data["error"], "")
            self.assertEqual(errors, [], f"페이지 스크립트 오류: {errors}")
            # v97 첫 화면 밀도 — 광고 문구가 붙어도 [체험 카드 → 번호 입력 + 시작 버튼]이 화면 안에 든다.
            self.assertIsNotNone(data["proof"], "체험 카드가 없습니다")
            self.assertLessEqual(data["proof"]["bottom"], 844, data["proof"])
            self.assertIsNotNone(data["phone"], "번호 칸이 첫 화면에 있어야 합니다")
            self.assertLessEqual(data["phone"]["bottom"], 844, data["phone"])
            self.assertLessEqual(data["send"]["bottom"], 844, data["send"])
            self.assertGreater(data["diag"]["top"], 844, "진단 카드는 접힌 채(첫 화면 밖)여야 합니다")
            self.assertFalse(page.locator("#diagFold").evaluate("el => el.open"),
                             "진단 접이식은 닫힌 채로 시작한다")
            self.assertEqual(data["sw"], data["iw"], "가로 넘침")
            self.assertIn("김프", data["docTitle"])
            page.screenshot(path=str(SHOT_DIR / "utm08-mobile.png"))
        finally:
            ctx.close()

    def test_brief_examples_render_per_ad(self) -> None:
        for key in ("09_급변동_원인요약", "07_유상증자_CB공시알림", "01_정보지체_원문먼저",
                    "04_포지션진단_차트1장"):
            ctx, page, errors = self._open(self._utm(key))
            try:
                data = page.evaluate(_OPEN_JS)
                want = EXPECTED[key]
                self.assertEqual(data["title"], want["title"], key)
                self.assertTrue(data["sub"], key)
                self.assertEqual(data["concern"], [want["concern"]], key)
                self.assertEqual(data["pnl"], ["flat"], key)
                self.assertEqual(errors, [], key)
            finally:
                ctx.close()

    def test_all_ten_ads_match_and_keep_first_screen(self) -> None:
        for key, want in EXPECTED.items():
            ctx, page, errors = self._open(self._utm(key), open_fold=False)
            try:
                data = page.evaluate(_OPEN_JS)
                self.assertEqual(data["title"], want["title"], key)
                self.assertEqual(data["concern"], [want["concern"]], key)
                self.assertLessEqual(data["phone"]["bottom"], 844, f"{key}: {data['phone']}")
                self.assertLessEqual(data["send"]["bottom"], 844, f"{key}: {data['send']}")
                self.assertEqual(data["sw"], data["iw"], f"{key}: 가로 넘침")
                self.assertEqual(errors, [], f"{key}: {errors}")
            finally:
                ctx.close()

    def test_no_utm_uses_defaults_and_never_blocks(self) -> None:
        ctx, page, errors = self._open("")
        try:
            data = page.evaluate(_OPEN_JS)
            self.assertEqual(data["title"], DEFAULT_TITLE)
            self.assertEqual(data["concern"], ["disclosure_risk"], "v94 — 광고 없는 접속은 고민 기본값")
            self.assertEqual(data["pnl"], ["flat"])
            # v94 — 구간·고민이 비어 있어 alert 로 막히지 않는다. 기본값으로 바로 진단된다.
            page.fill("#diagTicker", "삼성전자")
            page.click("#diagStartBtn")
            page.wait_for_selector("#diagResult", state="visible", timeout=20000)
            self.assertEqual(page.evaluate(_OPEN_JS)["error"], "")
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    def test_unknown_utm_falls_back_to_default(self) -> None:
        ctx, page, errors = self._open(self._utm("뜬금없는광고_zzz"))
        try:
            data = page.evaluate(_OPEN_JS)
            self.assertEqual(data["title"], DEFAULT_TITLE)
            self.assertEqual(data["concern"], ["disclosure_risk"], "모르는 광고 값은 v94 기본값")
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    def test_utm_value_is_not_rendered_as_copy(self) -> None:
        ctx, page, errors = self._open(self._utm("08_지표구간_과열과바닥<b>주입</b>"))
        try:
            data = page.evaluate(_OPEN_JS)
            self.assertEqual(data["title"], EXPECTED["08_지표구간_과열과바닥"]["title"])
            self.assertNotIn("주입", data["cardText"], "주소 값은 매칭에만 쓰고 화면에 옮기지 않는다")
            self.assertNotIn("utmsource", data["subHTML"].lower())
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    def test_user_can_change_the_preset(self) -> None:
        ctx, page, errors = self._open(self._utm("08_지표구간_과열과바닥"))
        try:
            page.click('#diagConcern .sg-opt[data-concern="disclosure_risk"]')
            data = page.evaluate(_OPEN_JS)
            self.assertEqual(data["concern"], ["disclosure_risk"], "다른 고민으로 바꿀 수 있다")
            self.assertEqual(data["title"], EXPECTED["08_지표구간_과열과바닥"]["title"],
                             "고민을 바꿔도 광고 제목은 그대로")
            page.click('#diagConcern .sg-opt[data-concern="average_down"]')
            self.assertEqual(page.evaluate(_OPEN_JS)["concern"], ["average_down"])
            page.click('#diagConcern .sg-opt[data-concern="stop_or_trim"]')
            page.fill("#diagTicker", "삼성전자")
            page.click('#diagPnl .sg-opt[data-pnl="loss_15_plus"]')
            page.click("#diagStartBtn")
            page.wait_for_selector("#diagResult", state="visible", timeout=20000)
            ticker_line = page.locator("#diagResultTicker").inner_text()
            self.assertIn("삼성전자", ticker_line)
            self.assertIn("손절·비중 축소", ticker_line, "사용자가 고른 고민이 그대로 전송된다")
            self.assertIn("12.4%", page.locator("#diagCp1Body").inner_text())
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    def test_entry_context_wins_over_ad_copy(self) -> None:
        ctx, page, errors = self._open(
            "?from=position&utm_content=" + urllib.parse.quote("08_지표구간_과열과바닥"))
        try:
            data = page.evaluate(_OPEN_JS)
            self.assertEqual(data["title"], DEFAULT_TITLE, "포지션 진단 복귀는 광고 문구를 덮지 않는다")
            self.assertEqual(data["concern"], ["disclosure_risk"], "복귀 맥락은 v94 기본값 그대로")
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    def test_desktop_08_shows_matching_diagnose_copy(self) -> None:
        ctx, page, errors = self._open(self._utm("08_지표구간_과열과바닥"), 1440, 900)
        try:
            self.assertTrue(page.locator("#sgFormCard").is_visible())  # v97 — 첫 화면부터 열려 있다
            page.wait_for_timeout(700)
            data = page.evaluate(_OPEN_JS)
            self.assertEqual(data["title"], EXPECTED["08_지표구간_과열과바닥"]["title"])
            self.assertEqual(data["concern"], ["stop_or_trim"])
            self.assertLessEqual(data["send"]["bottom"], 900, f"desktop #sendSmsBtn: {data['send']}")
            self.assertEqual(errors, [])
            page.screenshot(path=str(SHOT_DIR / "utm08-desktop.png"))
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()

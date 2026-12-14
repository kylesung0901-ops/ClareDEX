"""v95 — 투자 계산기 · 상단 실시간 게이지 바 · 알림 종 영구 테스트.

배경(2026-12-14)
  sigbtc.pro 류의 '실용 계산기 + 실시간 지표 바'를 클레어덱스 톤으로 옮겼다.
  계산기 결과는 번호 DB(휴대폰 OTP 가입)로 이어지고, 게이지·알림 종은 서버가 이미
  수집한 실제 값만 보여 준다.

이 파일이 지키는 계약(v95)
  1) /calculator.html (그리고 /calculator · /calculator/ 라우트) — 탭 3종:
     · 물타기: 평단·수량·추가 매수 예정가·추가 투자금 → 새 평단가·총 투자금·본전까지 필요 수익률
     · 손익비: 진입가·목표가·손절가·투자금 → 수익·손실·손익비(R:R)·손익분기 승률 1/(1+R:R)
     · 청산가: 롱/숏·진입가·레버리지 → 예상 청산가·여유폭(100/레버리지)
  2) 결과 카드 바로 아래 CTA → /signup.html?from=calculator&calc=... 로 계산 요약이 넘어가고,
     가입 화면은 그 요약을 보여 주며 STEP 2(번호 입력) 카드를 바로 연다(마케팅 필수 동의·OTP 그대로).
  3) /api/gauge — 공포탐욕·김프·BTC 롱 비율·오늘 포착 건수 + 최근 S/A 5건.
     값은 실제 수집·DB 값뿐(없으면 null → '—'), 랜덤·임의 숫자 0건. 15~30초 폴링.
  4) index·signup·calculator 상단에 게이지 바(모바일 1줄 · 높이 60px 미만)와 알림 종.
  5) 에셋 버전 ?v=20261214v97 · v94 계약(1탭 진단·OTP 필수) 유지.

실행:
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers python3 -m pytest tests/test_v95_calculator_realtime_bar.py -q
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
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402

ASSET_VERSION = "20261214v97"
KST = timezone(timedelta(hours=9))
_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)
# 계산기·화면 문구에서 절대 쓰지 않는 말 (목표가는 계산기 입력 항목 이름이라 제외)
HYPE_WORDS = ("매수하", "매도하", "보장", "무조건", "확실", "호재", "악재", "수익 보장", "급등 기대")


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


def _call(base: str, path: str) -> tuple[int, dict]:
    req = urllib.request.Request(base + path, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b"{}")
        except Exception:  # noqa: BLE001
            return exc.code, {}


def _html(name: str) -> str:
    return config.PUBLIC_DIR.joinpath(name).read_text(encoding="utf-8")


# ------------------------------------------------------------------ 1) 정적 계약
class CalculatorMarkupV95Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.calc = _html("calculator.html")
        cls.index = _html("index.html")
        cls.signup = _html("signup.html")
        cls.gauge_js = config.PUBLIC_DIR.joinpath("assets/gauge.js").read_text(encoding="utf-8")
        cls.css = config.PUBLIC_DIR.joinpath("assets/style.css").read_text(encoding="utf-8")

    def test_three_tabs_with_panels(self) -> None:
        for tab, panel in (("avg", "panelAvg"), ("rr", "panelRr"), ("liq", "panelLiq")):
            self.assertIn(f'data-tab="{tab}"', self.calc, tab)
            self.assertIn(f'id="{panel}"', self.calc, panel)
        self.assertIn('role="tablist"', self.calc)
        self.assertIn('role="tab"', self.calc)
        self.assertIn('role="tabpanel"', self.calc)
        self.assertIn("물타기·평단가", self.calc)
        self.assertIn("손익비·목표가", self.calc)
        self.assertIn("선물 청산가", self.calc)

    def test_calculator_inputs_exist(self) -> None:
        for field in ("avgHolding", "avgQty", "avgBuyPrice", "avgAmount",
                      "rrEntry", "rrTarget", "rrStop", "rrAmount", "liqEntry", "liqLev"):
            self.assertIn(f'id="{field}"', self.calc, field)
        self.assertIn('data-side="long"', self.calc)
        self.assertIn('data-side="short"', self.calc)
        self.assertIn('type="range" min="1" max="100"', self.calc)

    def test_formulas_are_the_documented_ones(self) -> None:
        # 물타기: 총액/총수량 → 새 평단가, 추가 매수 예정가 대비 필요 수익률
        self.assertIn("amount / buyPrice", self.calc)
        self.assertIn("(newAvg - buyPrice) / buyPrice", self.calc)
        # 손익비: 보상/위험, 손익분기 승률 = 100 / (1 + 손익비)
        self.assertIn("100 / (1 + ratio)", self.calc)
        self.assertIn("amount * (reward / entry)", self.calc)
        # 청산가: 1/레버리지, 롱은 아래로·숏은 위로
        self.assertIn("entry * (1 - ratio)", self.calc)
        self.assertIn("entry * (1 + ratio)", self.calc)

    def test_cta_hands_calculation_to_signup(self) -> None:
        self.assertIn("방금 계산한 조건", self.calc)
        self.assertIn('id="calcSignupCta"', self.calc)
        self.assertIn("from", self.calc)
        self.assertIn('q.set("from", "calculator")', self.calc)
        self.assertIn('q.set("cta_id", "calculator_signup")', self.calc)
        self.assertIn("바로 알려드립니다", self.calc)
        # 문자 발송 기능이 없다 — 사용자 화면에서 '문자' 약속을 하지 않는다(v81 규칙 유지)
        main_part = self.calc[self.calc.index("<main"):self.calc.index("</main>")]
        self.assertNotIn("문자", main_part)
        # 결과 카드 바로 아래에 CTA 블록이 온다(패널 다음, 안내문 이전)
        self.assertLess(self.calc.index('id="panelLiq"'), self.calc.index('id="calcCta"'))
        self.assertLess(self.calc.index('id="calcCta"'), self.calc.index("계산 기준"))

    def test_calculator_copy_stays_legal(self) -> None:
        # 푸터의 3종 고지("수익 보장이 아닙니다")는 부정 문장이라 검사 대상에서 뺀다 — 본문 카피만 본다.
        main_part = self.calc[self.calc.index("<main"):self.calc.index("</main>")]
        lowered = main_part.replace(" ", "")
        for word in HYPE_WORDS:
            self.assertNotIn(word.replace(" ", ""), lowered, word)
        self.assertIn("투자 판단을 돕는 도구이며", self.calc)
        self.assertIn("수수료·세금·펀딩비·유지증거금은 반영하지 않습니다", self.calc)
        self.assertIn("유사투자자문업자", self.calc)
        self.assertIn("개인정보처리방침", self.calc)

    def test_nav_has_calculator_on_every_page(self) -> None:
        for name in ("index.html", "signup.html", "briefing.html", "post.html",
                     "terms.html", "privacy.html", "calculator.html"):
            text = _html(name)
            self.assertIn("투자 계산기", text, name)
            self.assertIn("calculator.html", text, name)

    def test_index_and_signup_have_gauge_bar_and_bell(self) -> None:
        for name, text in (("index.html", self.index), ("signup.html", self.signup),
                           ("calculator.html", self.calc)):
            self.assertIn('id="cdGauge"', text, name)
            self.assertIn('id="cdBellBtn"', text, name)
            self.assertIn('id="cdBellMenu"', text, name)
            self.assertIn('id="cdBellList"', text, name)
            self.assertIn("내 종목 실시간 알림 켜기", text, name)
            self.assertIn("gauge.js?v=" + ASSET_VERSION, text, name)
        # 알림 종은 공통 헤더 — 브리핑·글 페이지에도 같은 버튼이 있다(게이지 바는 index·signup·calculator)
        for name in ("briefing.html", "post.html"):
            text = _html(name)
            self.assertIn('id="cdBellBtn"', text, name)
            self.assertIn('id="cdBellMenu"', text, name)
            self.assertIn("gauge.js?v=" + ASSET_VERSION, text, name)
            self.assertIn('data-cta="bell_signup"', text, name)
        # 알림 종 CTA 는 가입 화면으로
        self.assertIn("signup.html?from=alert_bell", self.index)
        self.assertIn("새 공시 알림", self.index)

    def test_gauge_bar_stays_one_compact_line(self) -> None:
        self.assertRegex(self.css, r"\.gauge-inner\s*\{[^}]*height:\s*32px")
        self.assertRegex(self.css, r"\.gauge-inner\s*\{[^}]*overflow-x:\s*auto")
        # 모바일에서 한 줄 유지(높이 60px 미만) — 33px 실측
        self.assertIn("@media (max-width: 640px)", self.css)
        self.assertIn('id="cdGaugeStamp"', self.index)

    def test_gauge_js_only_uses_server_values(self) -> None:
        self.assertIn('var API = "/api/gauge"', self.gauge_js)
        # 가짜·랜덤 숫자 금지
        self.assertNotIn("Math.random", self.gauge_js)
        self.assertNotIn("Math.floor(Math.random", self.gauge_js)
        # 값이 없으면 '—' 로 두고 0 으로 채우지 않는다
        self.assertIn('"—"', self.gauge_js)
        # 15~30초 폴링 · 서버가 알려 준 간격을 그 범위로 자른다
        self.assertIn("clamp(payload.poll_seconds, 15, 30)", self.gauge_js)
        self.assertIn("DEFAULT_POLL_MS = 20000", self.gauge_js)
        # 첫 HTML 프리로드로 먼저 칠한다(index)
        self.assertIn("__CLAREDEX_PRELOAD__", self.gauge_js)
        # 탭이 숨겨져 있으면 요청하지 않는다
        self.assertIn("document.hidden", self.gauge_js)

    def test_asset_version_unified(self) -> None:
        for name in ("index.html", "signup.html", "briefing.html", "post.html",
                     "terms.html", "privacy.html", "calculator.html", "offline.html"):
            text = _html(name)
            self.assertIn(ASSET_VERSION, text, name)
            self.assertNotIn("20261214v94", text, name)

    def test_signup_keeps_v94_flow_and_adds_calculator_context(self) -> None:
        # v94 계약 유지
        self.assertIn('data-pnl="flat" aria-pressed="true"', self.signup)
        self.assertIn("startDiagnosis({ fromChip: true })", self.signup)
        self.assertIn('id="marketing" name="marketing"', self.signup)
        # v95 — 계산기 맥락
        self.assertIn('id="calcContext"', self.signup)
        self.assertIn('FROM !== "calculator"', self.signup)
        self.assertIn("applyCalculatorContext()", self.signup)
        self.assertIn("revealFormCard();", self.signup)
        self.assertIn("calculator.html?from=signup", self.signup)
        self.assertIn("투자 계산기 열기", self.signup)


# ------------------------------------------------------------------ 2) 서버 실측
def _seed(db_path: Path) -> int:
    """오늘(KST) 글 4건 + 지난 글 6건 — S/A/B 섞어서. 반환: 오늘 확인 건수."""
    now = datetime.now(KST).replace(microsecond=0)

    def stamp(minutes: int) -> str:
        return (now - timedelta(minutes=minutes)).isoformat()

    rows = [
        ("삼성전자, 3자배정 유상증자 결정", "kr-stock", "금감원 DART", "S", 5),
        ("미 연준, 12월 FOMC 성명서 — 기준금리 동결", "macro", "미 연준", "S", 40),
        ("SK하이닉스, 타법인 주식 취득 결정", "kr-stock", "금감원 DART", "A", 90),
        ("업비트, 앱토스 입출금 일시 중지 안내", "coin", "업비트", "A", 140),
        ("엔비디아, 분기 실적 발표", "us-stock", "SEC EDGAR", "A", 60 * 26),
        ("금융위원회, 공매도 잔고 공시 기준 개정", "disclosure", "금융위원회", "A", 60 * 30),
        ("한국은행, 생산자물가지수 발표", "macro", "한국은행", "B", 60 * 50),
        ("두산에너빌리티, 기자재 공급계약", "kr-stock", "금감원 DART", "B", 60 * 70),
    ]
    conn = sqlite3.connect(db_path)
    try:
        today = now.date().isoformat()
        today_count = 0
        for idx, (title, category, source, level, minutes) in enumerate(rows):
            when = stamp(minutes)
            if when[:10] == today:
                today_count += 1
            conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url,"
                " source_hash, verified_at, published_at, summary_lines, market_impact, tags,"
                " created_at, importance, status, conclusion, key_numbers, affected_assets, card)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (title, category, source, "1차 공식", "https://dart.fss.or.kr",
                 f"v95-test-{idx}", when, when, json.dumps(["요약"], ensure_ascii=False),
                 "", json.dumps([], ensure_ascii=False), when, level, "published",
                 "요약", json.dumps([], ensure_ascii=False),
                 json.dumps([], ensure_ascii=False), json.dumps({}, ensure_ascii=False)),
            )
        conn.commit()
        return today_count
    finally:
        conn.close()


class _V95ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="v95-calc-")
        cls.db_path = Path(cls.tmp.name) / "claredex.db"
        env = dict(os.environ, CLAREDEX_DB_PATH=str(cls.db_path))
        subprocess.run([sys.executable, "-c", "import db; db.init_db()"], cwd=str(ROOT), env=env,
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.today_count = _seed(cls.db_path)

        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(env, ADMIN_PASSWORD="v95-test-password", CLAREDEX_EVENT_REMINDERS="0",
                     CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0",
                     CLAREDEX_ALLOW_PREVIEW_CODE="1", CLAREDEX_SESSION_SECRET="v95-test-secret"),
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

    def test_gauge_endpoint_shape(self) -> None:
        status, data = _call(self.base, "/api/gauge")
        self.assertEqual(status, 200)
        self.assertTrue(data.get("ok"))
        keys = [item.get("key") for item in data.get("items") or []]
        self.assertEqual(keys, ["fng", "kimp", "long", "filings"])
        self.assertTrue(15 <= int(data.get("poll_seconds") or 0) <= 30)
        for item in data["items"]:
            self.assertIn("label", item)
            self.assertIn("display", item)
            self.assertIn("title", item)
        filings = data["items"][3]
        self.assertEqual(int(filings["value"]), self.today_count,
                         "오늘 포착 건수는 DB의 오늘 확인 건수 그대로여야 합니다")

    def test_gauge_alerts_are_sa_only_and_latest_five(self) -> None:
        status, data = _call(self.base, "/api/gauge")
        alerts = data.get("alerts") or []
        self.assertEqual(len(alerts), 5)
        self.assertTrue(all(a["grade"] in ("S", "A") for a in alerts))
        stamps = [a["at"] for a in alerts]
        self.assertEqual(stamps, sorted(stamps, reverse=True), "최신순이어야 합니다")
        for alert in alerts:
            self.assertTrue(alert["url"].startswith("/p/"))
            self.assertTrue(alert["title"])
        self.assertGreaterEqual(int(data.get("alerts_new") or 0), 4)

    def test_calculator_routes(self) -> None:
        for path in ("/calculator.html", "/calculator", "/calculator/"):
            req = urllib.request.Request(self.base + path)
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = resp.read().decode("utf-8", "replace")
                self.assertEqual(resp.status, 200, path)
                self.assertIn("투자 계산기", body, path)
                self.assertIn(ASSET_VERSION, body, path)

    def test_sitemap_lists_calculator(self) -> None:
        with urllib.request.urlopen(self.base + "/sitemap.xml", timeout=20) as resp:
            xml = resp.read().decode("utf-8", "replace")
        self.assertIn("/calculator.html", xml)

    def test_home_first_html_has_gauge_and_preload(self) -> None:
        with urllib.request.urlopen(self.base + "/", timeout=30) as resp:
            html = resp.read().decode("utf-8", "replace")
        self.assertIn('id="cdGauge"', html)
        self.assertIn('id="cdBellMenu"', html)
        match = re.search(r"window\.__CLAREDEX_PRELOAD__ = (\{.*?\});</script>", html, re.S)
        self.assertIsNotNone(match, "index 프리로드가 있어야 게이지가 네트워크 전에 칠해집니다")
        preload = json.loads(match.group(1))
        self.assertIn("stats", preload)
        self.assertIn("ticker", preload)


class GaugeItemsUnitV95Test(unittest.TestCase):
    """server.gauge_items — 값이 없으면 만들지 않고, 있으면 그 값 그대로."""

    @classmethod
    def setUpClass(cls) -> None:
        import server

        cls.server = server

    def test_missing_market_values_stay_null(self) -> None:
        items = self.server.gauge_items({"values": {}, "items": []}, {"today": {"count": 0}})
        by_key = {item["key"]: item for item in items}
        for key in ("fng", "kimp", "long"):
            self.assertIsNone(by_key[key]["value"], key)
            self.assertEqual(by_key[key]["display"], "—", key)
            self.assertIsNone(by_key[key]["pct"], key)
        self.assertEqual(by_key["filings"]["display"], "0건")

    def test_values_map_exactly(self) -> None:
        market = {"values": {"fear_greed": 7, "kimchi_premium": 1.85, "long_pct": 67.95}}
        stats = {"today": {"count": 12}, "kr_stock": {"total": 3}}
        items = {i["key"]: i for i in self.server.gauge_items(market, stats)}
        self.assertEqual(items["fng"]["value"], 7.0)
        self.assertEqual(items["fng"]["display"], "7")
        self.assertEqual(items["fng"]["band"], "극단적 공포")
        self.assertEqual(items["fng"]["tone"], "extreme-fear")
        self.assertEqual(items["kimp"]["display"], "+1.85%")
        self.assertAlmostEqual(items["kimp"]["pct"], 68.5, places=1)
        self.assertEqual(items["long"]["display"], "68.0%")
        self.assertAlmostEqual(items["long"]["short_pct"], 32.05, places=2)
        self.assertEqual(items["filings"]["display"], "12건")
        self.assertEqual(items["filings"]["band"], "공시 3")

    def test_band_boundaries(self) -> None:
        band = self.server.fng_band_key
        self.assertEqual(band(0), ("extreme-fear", "극단적 공포"))
        self.assertEqual(band(24), ("extreme-fear", "극단적 공포"))
        self.assertEqual(band(25), ("fear", "공포"))
        self.assertEqual(band(44), ("fear", "공포"))
        self.assertEqual(band(45), ("neutral", "중립"))
        self.assertEqual(band(55), ("neutral", "중립"))
        self.assertEqual(band(56), ("greed", "탐욕"))
        self.assertEqual(band(75), ("greed", "탐욕"))
        self.assertEqual(band(76), ("extreme-greed", "극단적 탐욕"))

    def test_same_input_same_output(self) -> None:
        market = {"values": {"fear_greed": 30, "kimchi_premium": -0.5, "long_pct": 40}}
        stats = {"today": {"count": 2}}
        first = self.server.gauge_items(market, stats)
        second = self.server.gauge_items(dict(market), dict(stats))
        self.assertEqual(first, second, "같은 입력이면 같은 값 — 매번 달라지는 임의 수치는 금지")


# ------------------------------------------------------------------ 3) 브라우저 실측
class _V95BrowserCase(_V95ServerCase):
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

    def _page(self, width: int, height: int, mobile: bool):
        if self.browser is None:
            self.skipTest("Playwright 브라우저가 없습니다")
        ua = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/140.0.0.0 Mobile Safari/537.36" if mobile else
              "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/140.0.0.0 Safari/537.36")
        ctx = self.browser.new_context(viewport={"width": width, "height": height},
                                       device_scale_factor=2 if mobile else 1,
                                       user_agent=ua, is_mobile=mobile, has_touch=mobile,
                                       locale="ko-KR")
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        return ctx, page, errors

    def test_calculator_math_in_browser(self) -> None:
        ctx, page, errors = self._page(1440, 900, False)
        try:
            page.goto(self.base + "/calculator.html", wait_until="domcontentloaded")
            page.wait_for_timeout(700)
            page.fill("#avgHolding", "8400")
            page.fill("#avgQty", "120")
            page.fill("#avgBuyPrice", "6900")
            page.fill("#avgAmount", "1000000")
            page.wait_for_timeout(500)
            self.assertEqual(page.inner_text("#avgNew").strip(), "7,579")
            self.assertEqual(page.inner_text("#avgTotal").strip(), "2,008,000원")
            self.assertAlmostEqual(float(page.inner_text("#avgTotalQty").replace(",", "").replace("주", "")),
                                   264.9275, places=3)
            need = float(page.inner_text("#avgNeed").replace("%", "").replace("+", ""))
            self.assertAlmostEqual(need, 9.85, places=2)
            href = page.get_attribute("#calcSignupCta", "href")
            self.assertIn("from=calculator", href)
            self.assertIn("calc=avg", href)
            self.assertIn("res=7579", href)

            page.click("#tabRr")
            page.fill("#rrEntry", "10000")
            page.fill("#rrTarget", "13000")
            page.fill("#rrStop", "9200")
            page.fill("#rrAmount", "2000000")
            page.wait_for_timeout(500)
            self.assertEqual(page.inner_text("#rrRatio").strip(), "3.75")
            self.assertEqual(page.inner_text("#rrProfit").strip(), "+600,000원")
            self.assertEqual(page.inner_text("#rrLoss").strip(), "-160,000원")
            self.assertEqual(page.inner_text("#rrWin").strip(), "21.1%")
            self.assertIn("calc=rr", page.get_attribute("#calcSignupCta", "href"))

            page.click("#tabLiq")
            page.fill("#liqEntry", "64000000")
            page.eval_on_selector("#liqLev", "el => { el.value = 10; el.dispatchEvent(new Event('input', {bubbles: true})); }")
            page.wait_for_timeout(400)
            self.assertEqual(page.inner_text("#liqPrice").strip(), "57,600,000")
            self.assertEqual(page.inner_text("#liqGap").strip(), "10.00%")
            page.click('#liqSideRow button[data-side="short"]')
            page.wait_for_timeout(300)
            self.assertEqual(page.inner_text("#liqPrice").strip(), "70,400,000")
            self.assertIn("side=short", page.get_attribute("#calcSignupCta", "href"))
            self.assertEqual(errors, [], f"자바스크립트 오류: {errors}")
        finally:
            ctx.close()

    def test_signup_from_calculator_opens_phone_card(self) -> None:
        ctx, page, errors = self._page(390, 844, True)
        try:
            page.goto(self.base + "/signup.html?from=calculator&cta_id=calculator_signup&calc=avg"
                      "&avg=8400&qty=120&price=6900&res=7439&need=7.81",
                      wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            context = page.inner_text("#calcContext")
            self.assertIn("평단 8,400원", context)
            self.assertIn("7,439원", context)
            self.assertIn("본전까지 +7.81%", context)
            self.assertFalse(page.eval_on_selector("#sgFormCard", "el => el.hidden"))
            self.assertTrue(page.eval_on_selector("#phone", "el => !!el.offsetParent"))
            self.assertIn("방금 계산한 조건 저장", page.inner_text("#signupFormTitle"))
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    def test_gauge_bar_shows_real_numbers_on_mobile(self) -> None:
        ctx, page, errors = self._page(390, 844, True)
        try:
            page.goto(self.base + "/signup.html", wait_until="domcontentloaded")
            page.wait_for_timeout(1600)
            box = page.eval_on_selector("#cdGauge", "el => el.getBoundingClientRect().height")
            self.assertLessEqual(box, 60, "모바일에서 게이지 바는 60px를 넘지 않아야 합니다")
            items = page.eval_on_selector_all("#cdGauge .gauge-item",
                                              "els => els.map(e => ({key: e.getAttribute('data-key'), text: e.innerText}))")
            self.assertEqual([i["key"] for i in items], ["fng", "kimp", "long", "filings"])
            filings = [i for i in items if i["key"] == "filings"][0]["text"]
            self.assertIn(f"{self.today_count}건", filings)
            # 가로 넘침 없음
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth"),
                             page.evaluate("document.documentElement.clientWidth"))
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    def test_bell_dropdown_lists_five_and_links_signup(self) -> None:
        ctx, page, errors = self._page(1440, 900, False)
        try:
            page.goto(self.base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1400)
            page.click("#cdBellBtn")
            page.wait_for_timeout(400)
            self.assertTrue(page.eval_on_selector("#cdBellMenu", "el => !el.hidden"))
            rows = page.eval_on_selector_all("#cdBellList .bell-row", "els => els.length")
            self.assertEqual(rows, 5)
            cta = page.get_attribute("#cdBellMenu .bell-cta", "href")
            self.assertIn("signup.html?from=alert_bell", cta)
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            self.assertTrue(page.eval_on_selector("#cdBellMenu", "el => el.hidden"))
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth"),
                             page.evaluate("document.documentElement.clientWidth"))
            self.assertEqual(errors, [])
        finally:
            ctx.close()

    def test_calculator_page_no_overflow_mobile(self) -> None:
        ctx, page, errors = self._page(390, 844, True)
        try:
            page.goto(self.base + "/calculator.html", wait_until="domcontentloaded")
            page.wait_for_timeout(1000)
            page.fill("#avgHolding", "8400")
            page.fill("#avgQty", "120")
            page.fill("#avgBuyPrice", "6900")
            page.fill("#avgAmount", "1000000")
            page.wait_for_timeout(400)
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth"),
                             page.evaluate("document.documentElement.clientWidth"))
            # 입력칸이 결과 카드 아래로 밀리지 않고 폭 안에 들어온다
            self.assertTrue(page.eval_on_selector(
                "#avgHolding", "el => el.getBoundingClientRect().right <= document.documentElement.clientWidth"))
            self.assertEqual(errors, [])
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()

"""v83 — 메타 광고 유입 DB(회원가입) 전환율을 끌어올리는 전면 전환 업그레이드.

배경(2026-12-09): 메타 광고 10종(`utm_campaign=deficiency_v2`, `utm_content={{ad.name}}`)이
집행 중인데, 광고마다 약속한 결핍과 가입 화면의 첫 문장이 달라 광고를 누른 사람이 자기 이야기가
아니라고 느끼고 나갔다. 홈(`/`)은 구경만 하다 텔레그램으로 빠지는 구멍도 있었다.

이 파일이 지키는 계약(v83)
  1) /signup.html 은 utm_content·utm_term 의 광고 10종을 1:1로 매칭해 배지·헤드라인(두 줄)·
     서브카피와 맛보기 강조를 바꾼다. 모르는 값이면 기존 포지션/공시 메시지 그대로다.
  2) 번호 입력 바로 위에 실물 증거 3종이 있다 — ① 전자책 1장 발췌(앞 2줄 선명 · 핵심 수치 3줄 블러)
     ② 최근 공시 유형의 과거 1일·3일 실제 변동폭 구조(수치 `•••%` 블러) ③ /api/stats 실측만 쓰는
     신뢰 바(오늘 N건 · 10초 휴대폰 간편 인증). 값이 없으면 숫자를 만들지 않는다.
     (v84 — 발표→게시 실측·인증 업체명은 고객 화면에서 걷어냈다.)
  3) 홈(/) 비로그인 방문자는 제목·출처·시각·3초 결론은 읽되 '확인 포인트'는 첫 낱말만 보이고
     나머지는 블러 + `10초 번호 인증으로 원문 확인 포인트 열기 →`(/signup.html?from=home_checkpoint).
     로그인 회원에게는 100% 선명하다. 상세 모달도 같은 규칙이다.
  4) 홈 히어로의 '텔레그램 실시간 속보' 이탈 버튼은 없다(CTA는 내 종목 알림 하나). 푸터 링크는 유지.
  5) 포지션 진단의 잠금 CTA 문구는 '휴대폰 인증(10초)으로 내 포지션 진단 전체 열기'이고,
     세부 핵심포인트·체크리스트는 인증 후 열린다(로그인 회원은 전체).
  6) v81(전자책·핵심 안내 수신 동의 필수) · v82(원형 로고·OG)는 그대로다. 에셋 버전은 ?v=20261212v93.

실행:
    python3 -m pytest tests/test_v83_conversion_upgrade.py -q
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
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
os.environ.setdefault("CLAREDEX_ALLOW_PREVIEW_CODE", "1")  # 테스트: 발송 채널 미설정 시에만
import db  # noqa: E402

PHONE_LIKE = "010-8330-%"
SHOT_DIR = ROOT.parent / "downloads" / "claredex-v83"
ASSET_VERSION = "20261212v93"
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S911N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36")
SEED_HASHES = ("v83-ui-gate-1", "v83-ui-gate-2")
_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)

ADS = [
    ("01_정보지체_원문먼저", "기사 뜰 때면 이미 움직인 뒤"),
    ("02_영어원문_3줄결론", "새벽에 번역기 돌리지 마세요"),
    ("03_새벽발표_아침브리핑", "잠든 사이 놓친 발표 정리"),
    ("04_포지션진단_차트1장", "추천이 아니라 위험 숫자 진단"),
    ("05_기준부재_전자책", "가입 즉시 PDF 열람"),
    ("06_찌라시_팩트만", "해석 뺀 숫자와 일정"),
    ("07_유상증자_CB공시알림", "DART 접수 순간 내 폰으로"),
    ("08_지표구간_과열과바닥", "김프·공포탐욕·펀딩비"),
    ("09_급변동_원인요약", "거래소 공지·공시 원문 요약"),
    ("10_체크리스트_3단계", "기준 체크리스트 + 전자책"),
]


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
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read() or b"{}"), resp.headers.get("Set-Cookie") or ""
    except urllib.error.HTTPError as exc:
        raw = exc.read() or b"{}"
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = {"raw": raw.decode("utf-8", "replace")}
        return exc.code, parsed, exc.headers.get("Set-Cookie") or ""


def _cleanup_users() -> None:
    try:
        with db.session() as conn:
            conn.execute("DELETE FROM users WHERE phone LIKE ?", (PHONE_LIKE,))
            conn.execute("DELETE FROM alert_rules WHERE phone LIKE ?", (PHONE_LIKE,))
            conn.execute("DELETE FROM auth_otp WHERE target LIKE ?", (PHONE_LIKE,))
            conn.execute("DELETE FROM phone_auth_state WHERE phone LIKE ?", (PHONE_LIKE,))
            conn.commit()
    except Exception:  # noqa: BLE001
        pass


def _seed_feed() -> None:
    """홈 게이트 실측용 공개 글 2건. 테스트가 만든 글만 지우고 남의 글은 건드리지 않는다."""
    now = config.iso_kst()
    rows = [
        ("v83 게이트 검증 · DART 공급계약 공시", "금감원 DART", "결정시한 2027-01-05. 확인할 것: 지정·해소 여부 결정 시점."),
        ("v83 게이트 검증 · SEC 8-K 제출", "미 SEC EDGAR", "원문 접수 즉시 확인할 항목: 계약금액과 납기."),
    ]
    with db.session() as conn:
        for idx, (title, source, impact) in enumerate(rows):
            conn.execute("DELETE FROM posts WHERE source_hash = ?", (SEED_HASHES[idx],))
            conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url, source_hash,"
                " verified_at, summary_lines, market_impact, tags, created_at, importance, status)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'published')",
                (title, "us-stock" if idx else "kr-stock", source, "1차 공식",
                 f"https://example.com/{SEED_HASHES[idx]}", SEED_HASHES[idx], now,
                 json.dumps(["요약 1", "요약 2"], ensure_ascii=False), impact,
                 json.dumps(["NVDA"], ensure_ascii=False), now, "S" if idx == 0 else "A"),
            )
        conn.commit()


def _cleanup_feed() -> None:
    try:
        with db.session() as conn:
            for h in SEED_HASHES:
                conn.execute("DELETE FROM posts WHERE source_hash = ?", (h,))
            conn.commit()
    except Exception:  # noqa: BLE001
        pass


class _ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, ADMIN_PASSWORD="v83-test-password", CLAREDEX_EVENT_REMINDERS="0",
                   CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0", CLAREDEX_ALLOW_PREVIEW_CODE="1")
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
        if cls.ready:
            _seed_feed()

    @classmethod
    def tearDownClass(cls) -> None:
        _cleanup_feed()
        proc = getattr(cls, "proc", None)
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                proc.kill()
        _cleanup_users()

    def setUp(self) -> None:
        if not getattr(self, "ready", False):
            self.skipTest("검증용 서버가 뜨지 않아 HTTP 확인을 건너뜁니다")

    def _verify_phone(self, phone: str) -> None:
        status, data, _ = _call(self.base, "/api/auth/send-sms-otp",
                                {"phone": phone, "purpose": "signup"})
        self.assertEqual(status, 200, data)
        code = data.get("preview_code")
        if not code:
            self.skipTest("실제 문자 발송 모드 — 인증번호를 알 수 없어 건너뜁니다")
        status, data, _ = _call(self.base, "/api/auth/verify-sms-otp", {"phone": phone, "code": code})
        self.assertEqual(status, 200, data)


# ------------------------------------------------------------------ 1) 화면 계약
class SignupMarkupV83Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        cls.index = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        cls.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
        cls.position = (ROOT / "position_diag.py").read_text(encoding="utf-8")

    def test_ten_ad_landings_cover_every_key_and_keyword(self) -> None:
        self.assertIn("const AD_LANDINGS = [", self.html)
        for key, hl in ADS:
            self.assertIn(key, self.html, key)
            self.assertIn(hl, self.html, key)
        for keyword in ("정보지체", "원문먼저", "영어원문", "3줄결론", "새벽발표", "아침브리핑",
                        "포지션진단", "차트1장", "기준부재", "전자책", "찌라시", "팩트만",
                        "유상증자", "CB공시", "지표구간", "과열과바닥", "급변동", "원인요약",
                        "체크리스트", "3단계"):
            self.assertIn(f'"{keyword}"', self.html, keyword)
        self.assertIn('q.get("utm_content")', self.html)
        self.assertIn('q.get("utm_term")', self.html)
        self.assertIn("applyAdLanding();", self.html)
        self.assertIn("title.classList.add(\"is-ad\")", self.html)
        self.assertIn(".sg-hero h1.is-ad", self.css)

    def test_evidence_card_sits_above_phone_with_unlocked_sample(self) -> None:
        """v90 — 블러 대신 실제 값 1건을 열어 보여 준다.

        v91 — 첫 인터랙션은 종목 진단으로 바뀌었고, 이 체험 카드는 번호 폼 **뒤**의 신뢰 근거로 내려왔다.
        """
        phone_at = self.html.find('id="phone"')
        diag_at = self.html.find('id="sgDiagnose"')
        self.assertTrue(0 < diag_at < phone_at, "종목 진단이 번호 입력보다 위에 있다")
        for needle in ('id="sgExperience"', 'id="sgEbookPreview"', 'id="sgLive"', 'id="sgTrust"'):
            at = self.html.find(needle)
            self.assertTrue(phone_at < at, f"{needle} 는 번호 폼 뒤에 있다")
        self.assertIn("「실전 매매 바로 적용 매매법」 1장", self.html)
        self.assertIn("‘희석률·납입일·전환가액’", self.html)
        # 전자책 1장 문장 2줄은 블러 없이 그대로 보인다
        self.assertEqual(self.html.count('class="ev-clear'), 2, "1장 실제 문장은 선명하게")
        # 나머지 2항목·PDF 전체·실시간 알림만 잠금
        self.assertIn("인증 후 바로 열람", self.html)
        self.assertIn('id="sgCaseD1"', self.html)
        self.assertIn('id="sgCaseD3"', self.html)
        self.assertIn('id="sgLiveNumbers"', self.html)
        self.assertIn("이 카드는 번호 없이 열려 있습니다", self.html)
        self.assertIn('id="trustToday"', self.html)
        self.assertIn('getJSON("/api/stats", "data/stats.json")', self.html)
        self.assertIn("function loadTrustBar()", self.html)
        # v84 — 발표→게시 실측과 인증 업체명은 신뢰 바에서 걷어냈다.
        self.assertNotIn("발표→게시", self.html)
        self.assertNotIn("SOLAPI", self.html)
        self.assertNotIn('fetch("/api/latency"', self.html)
        # v90 — 블러 마스크·번호 인증 후 열기 같은 '막아 둔' 장치는 첫 화면에서 사라졌다.
        self.assertNotIn("ev-blur-line", self.html)
        self.assertNotIn("ev-mask", self.html)
        self.assertNotIn("번호 인증 후 바로 열기", self.html)
        self.assertIn(".sg-exp-title", self.css)
        self.assertIn(".sg-exp-ebook", self.css)

    def test_sample_numbers_are_filled_only_from_server_values(self) -> None:
        """v90 — 체험 카드의 숫자·과거 사례는 HTML에 박지 않는다(서버 값으로만 채운다)."""
        numbers = self.html[self.html.find('id="sgLiveNumbers"'):]
        numbers = numbers[:numbers.find("</ul>")]
        self.assertIsNone(re.search(r"\d+(?:\.\d+)?\s*%", numbers), f"HTML에 지어낸 수치: {numbers!r}")
        case = self.html[self.html.find('id="sgCaseLine"'):]
        case = case[:case.find("</p>")]
        self.assertIsNone(re.search(r"\d+(?:\.\d+)?%", case), f"HTML에 지어낸 과거 사례: {case!r}")
        self.assertIn("function renderProofNumbers", self.html)
        self.assertIn("function renderProofCase", self.html)
        self.assertIn('getJSON("/api/signup-proof", "data/signup-proof.json")', self.html)

    def test_home_hero_telegram_exit_is_gone(self) -> None:
        hero = self.index[self.index.find('<section class="hero"'):]
        hero = hero[:hero.find("</section>")]
        self.assertNotIn('id="heroTelegram"', hero)
        self.assertNotIn("텔레그램 실시간 속보", hero)
        self.assertIn('id="heroSignup"', hero)
        self.assertIn("내 종목 알림 켜기", hero)
        # 푸터의 텔레그램 링크는 남겨 둔다(이탈 동선이 아니라 참고 링크).
        self.assertIn('href="https://t.me/Clare_PerpDEX"', self.index)

    def test_home_checkpoint_gate_markup(self) -> None:
        self.assertIn("function checkpointHTML(p)", self.index)
        self.assertIn("from=home_checkpoint", self.index)
        self.assertIn("10초 번호 인증으로 원문 확인 포인트 열기", self.index)
        self.assertIn("impact-gate", self.index)
        self.assertIn("impact-teaser", self.index)
        self.assertIn(".impact-line.impact-gate", self.css)
        self.assertIn("memberView() || (p && p.member)", self.index)
        self.assertIn("pre.tier", self.index)

    def test_position_gate_copy_and_full_unlock(self) -> None:
        self.assertIn("휴대폰 인증(10초)으로 내 포지션 진단 전체 열기", self.index)
        self.assertIn("휴대폰 인증(10초)으로 내 포지션 진단 전체 열기", self.position)
        self.assertIn("세부 체크리스트·순서도는 인증 후", self.position)

    def test_v81_and_v82_contracts_still_hold(self) -> None:
        self.assertIn("전자책 발송 및 핵심 안내 수신 동의", self.html)
        self.assertIn('<span class="consent-req">필수</span>', self.html)
        self.assertIn("function requireMarketingConsent()", self.html)
        self.assertNotIn("광고 전화", self.html)
        self.assertIn("/assets/logo-circle.png?v=" + ASSET_VERSION, self.html)
        self.assertIn("/assets/og-claredex.png?v=" + ASSET_VERSION, self.html)
        self.assertNotIn("20261209v82", self.html)
        for name in ("index.html", "signup.html", "briefing.html", "post.html",
                     "terms.html", "privacy.html", "offline.html"):
            text = (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
            self.assertIn(ASSET_VERSION, text, name)
            self.assertNotIn("20261209v82", text, name)


# ------------------------------------------------------------------ 2) API 계약
class SignupAttributionV83Test(_ServerCase):
    def test_utm_content_is_saved_on_signup(self) -> None:
        phone = "010-8330-1001"
        self._verify_phone(phone)
        status, data, _ = _call(self.base, "/api/signup", {
            "phone": phone, "watchlist": ["BTC"], "marketing_agreed": True,
            "utm_source": "meta", "utm_medium": "paid_social",
            "utm_campaign": "deficiency_v2", "utm_content": "07_유상증자_CB공시알림",
        })
        self.assertEqual(status, 201, data)
        with db.session() as conn:
            row = db.get_user_by_phone(conn, phone)
        self.assertIsNotNone(row)
        self.assertEqual(row["utm_content"], "07_유상증자_CB공시알림")
        self.assertEqual(row["utm_campaign"], "deficiency_v2")

    def test_marketing_consent_is_still_required(self) -> None:
        phone = "010-8330-1002"
        self._verify_phone(phone)
        status, data, _ = _call(self.base, "/api/signup", {"phone": phone, "watchlist": ["BTC"]})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("code"), "marketing_consent_required")


# ------------------------------------------------------------------ 3) 브라우저 실측
class _BrowserCase(_ServerCase):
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
        super().setUp()
        if getattr(self, "browser", None) is None:
            self.skipTest("playwright chromium 실행 불가 — 브라우저 실측을 건너뜁니다")
        SHOT_DIR.mkdir(parents=True, exist_ok=True)

    def _context(self, width: int, height: int):
        return self.browser.new_context(viewport={"width": width, "height": height},
                                        is_mobile=width < 600, has_touch=width < 600,
                                        user_agent=ANDROID_UA if width < 600 else None)

    def test_each_ad_gets_its_own_headline_without_overflow(self) -> None:
        import urllib.parse
        ctx = self._context(390, 844)
        page = ctx.new_page()
        try:
            for key, hl in ADS:
                with self.subTest(ad=key):
                    page.goto(f"{self.base}/signup.html?utm_content={urllib.parse.quote(key)}&utm_campaign=deficiency_v2",
                              wait_until="load")
                    page.wait_for_timeout(320)
                    title = page.locator("#signupTitle").inner_text()
                    self.assertIn(hl, title, title)
                    box = page.locator("#signupTitle").bounding_box()
                    self.assertLessEqual(box["height"], 92, f"{key}: 헤드라인이 3줄을 넘습니다")
                    self.assertEqual(page.evaluate("document.documentElement.scrollWidth"),
                                     page.evaluate("window.innerWidth"), f"{key}: 가로 넘침")
            page.goto(f"{self.base}/signup.html?utm_content={urllib.parse.quote('07_유상증자_CB공시알림')}",
                      wait_until="load")
            page.wait_for_timeout(600)
            page.screenshot(path=str(SHOT_DIR / "signup-utm07-mobile.png"))
        finally:
            ctx.close()

    def test_evidence_and_first_screen_fit(self) -> None:
        for name, (w, h) in {"mobile": (390, 844), "desktop": (1280, 800)}.items():
            with self.subTest(viewport=name):
                ctx = self._context(w, h)
                page = ctx.new_page()
                try:
                    page.goto(self.base + "/signup.html", wait_until="load")
                    page.wait_for_timeout(1200)
                    self.assertEqual(page.evaluate("window.scrollY"), 0)
                    # v93 — 첫 화면은 진단 카드만. 번호 폼은 건너뛰기 뒤에 열린다.
                    self.assertTrue(page.locator("#sgFormCard").is_hidden(), name)
                    diag = page.locator("#sgDiagnose").bounding_box()
                    self.assertLessEqual(diag["y"] + diag["height"], h, f"{name}: 진단 카드 첫 화면 밖")
                    page.click("#diagSkipBtn")
                    page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)
                    page.wait_for_timeout(700)
                    for label, sel in (("휴대폰 번호", "#phone"), ("인증번호 받기", "#sendSmsBtn")):
                        box = page.locator(sel).bounding_box()
                        self.assertIsNotNone(box, label)
                        self.assertLessEqual(box["y"] + box["height"], h, f"{name}: {label} 첫 화면 밖")
                    self.assertTrue(page.locator("#sgEbookPreview").is_visible())
                    # v90 — 블러·마스크 없이 실제 값 1건이 그대로 열려 있다.
                    self.assertEqual(page.locator(".ev-blur-line").count(), 0)
                    self.assertEqual(page.locator(".ev-mask").count(), 0)
                    live = page.locator("#sgLiveTitle").inner_text().strip()
                    self.assertTrue(live)
                    self.assertNotIn("가져오는 중", live)
                    trust = page.locator("#sgTrust").inner_text()
                    # v84 — 내부·업체 용어 대신 고객 말만 남는다.
                    self.assertIn("이 카드는 번호 없이 열려 있습니다", trust)
                    self.assertRegex(trust, r"오늘(?: \d+건)? 공식 원문 (?:실시간 )?포착")
                    for dev_token in ("SOLAPI", "발표→게시", "실측"):
                        self.assertNotIn(dev_token, trust)
                    self.assertIsNone(re.search(r"▶\s*$", trust))
                    self.assertEqual(page.evaluate("document.documentElement.scrollWidth"),
                                     page.evaluate("window.innerWidth"), f"{name}: 가로 넘침")
                    if name == "mobile":
                        page.screenshot(path=str(SHOT_DIR / "signup-preview-mobile.png"))
                finally:
                    ctx.close()

    def test_home_checkpoint_gate_guest_vs_member(self) -> None:
        ctx = self._context(390, 844)
        page = ctx.new_page()
        try:
            page.goto(self.base + "/", wait_until="load")
            page.wait_for_timeout(2200)
            self.assertEqual(page.locator("#heroTelegram").count(), 0)
            self.assertEqual(page.locator("#heroSignup").count(), 1)
            gates = page.locator(".impact-gate").count()
            self.assertGreater(gates, 0, "비로그인 홈에는 확인 포인트 잠금이 있어야 한다")
            unlock = page.locator(".impact-gate .impact-unlock").first
            self.assertIn("from=home_checkpoint", unlock.get_attribute("href"))
            self.assertIn("10초 번호 인증", unlock.inner_text())
            self.assertGreater(page.locator(".impact-gate .impact-teaser i").count(), 0)
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth"),
                             page.evaluate("window.innerWidth"))
            page.locator(".feed-item").first.scroll_into_view_if_needed()
            page.wait_for_timeout(400)
            page.screenshot(path=str(SHOT_DIR / "home-gate-mobile.png"))
            ctx.close()

            ctx = self._context(390, 844)
            page = ctx.new_page()
            page.add_init_script(
                "localStorage.setItem('claredex_member','1');"
                "localStorage.setItem('claredex_member_info',JSON.stringify({phone:'010-0000-0000',at:new Date().toISOString()}));")
            page.goto(self.base + "/", wait_until="load")
            page.wait_for_timeout(2200)
            self.assertEqual(page.locator(".impact-gate").count(), 0, "로그인 회원은 확인 포인트가 전부 열린다")
            self.assertGreater(page.locator(".impact-line").count(), 0)
        finally:
            ctx.close()

    def test_detail_modal_gate_and_home_hero_desktop(self) -> None:
        ctx = self._context(1280, 800)
        page = ctx.new_page()
        try:
            page.goto(self.base + "/", wait_until="load")
            page.wait_for_timeout(2200)
            page.screenshot(path=str(SHOT_DIR / "home-hero-desktop.png"))
            if page.locator(".post-title-btn").count():
                page.locator(".post-title-btn").first.click()
                page.wait_for_timeout(600)
                self.assertGreater(page.locator("#detailImpact .impact-unlock").count(), 0)
                self.assertIn("from=home_checkpoint",
                              page.locator("#detailImpact .impact-unlock").first.get_attribute("href"))
            ctx.close()

            ctx = self._context(1280, 800)
            page = ctx.new_page()
            page.add_init_script(
                "localStorage.setItem('claredex_member','1');"
                "localStorage.setItem('claredex_member_info',JSON.stringify({phone:'010-0000-0000',at:new Date().toISOString()}));")
            page.goto(self.base + "/", wait_until="load")
            page.wait_for_timeout(2200)
            if page.locator(".post-title-btn").count():
                page.locator(".post-title-btn").first.click()
                page.wait_for_timeout(600)
                self.assertEqual(page.locator("#detailImpact .impact-unlock").count(), 0,
                                 "로그인 회원 상세 모달은 확인 포인트가 전부 보인다")
        finally:
            ctx.close()


if __name__ == "__main__":
    unittest.main()

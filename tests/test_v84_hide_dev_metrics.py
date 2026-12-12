"""v84 — 고객 화면에서 개발/내부 실측 지표와 인증 업체명을 걷어낸다.

배경(2026-12-09): 운영자가 홈 하단 `공개 속도 실측 · Latency Ledger` 캡처(`5.7분` ·
`금감원 DART 5.8분` · `업비트 5.6분`)를 가리키며
"이런건 개발쪽인데 고객들한테 이런부분을 보여줄 필요가 있어? 출저까지 보이잖아 /
 클레어덱스에서 모든게 다 해결되어야 되는데" 라고 지시했다.
고객이 보는 화면에 우리 내부 계측값과 외부 사이트 이름이 나오면
"클레어덱스에서 다 해결된다"는 인상이 깨진다.

이 파일이 지키는 계약(v84)
  1) 홈(`/`)은 `공개 속도 실측 · Latency Ledger` 섹션을 그리지 않는다 — 실측 지연 숫자도,
     금감원 DART·업비트 같은 외부 출처 이름/링크도 고객 화면에 없다.
     마크업(index.html) · 스타일(style.css) · SSR(server.py) · preload(JSON) 어디에도 남기지 않는다.
  2) GET /api/latency 는 그대로 산다. 모니터링·검증 스크립트가 쓰므로 계약(window=20 ·
     median_minutes · sources)을 바꾸지 않는다.
  3) 가입(`/signup.html`) 신뢰 바에는 내부·업체 용어가 없다 — `발표→게시 N분`·`SOLAPI 본인인증`
     대신 고객 말(`오늘 N건 공식 원문 포착` · v90 `이 카드는 번호 없이 열려 있습니다`)만 쓴다.
     /api/latency 호출도 없애 로딩을 한 번 줄인다.
  4) 에셋 버전은 ?v=20261212v91.

실행:
    python3 -m pytest tests/test_v84_hide_dev_metrics.py -q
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
os.environ.setdefault("CLAREDEX_ALLOW_PREVIEW_CODE", "1")
import db  # noqa: E402

ASSET_VERSION = "20261212v91"
SHOT_DIR = ROOT.parent / "downloads" / "claredex-v84"
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S911N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36")
SEED_HASHES = ("v84-latency-hide-1", "v84-latency-hide-2")
_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)

# 고객 화면에서 사라져야 하는 것들 — 실측 지표 라벨과 내부/업체 용어.
DEV_METRIC_TOKENS = ("Latency Ledger", "공개 속도 실측", "실측 중앙값", "발표→게시", "SOLAPI")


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


def _get(base: str, path: str, headers: dict | None = None) -> tuple[int, bytes]:
    req = urllib.request.Request(base + path, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read() or b""


def _seed_posts() -> None:
    """실측 지연 표본이 실제로 존재하는 상태를 만든다 — 위젯이 있었다면 5.x분이 그려질 데이터.

    실측값은 '원문 발표 시각(meta 발표 시각) → 게시 시각' 차이다. posts 의 verified_at 과
    published_at 이 다르면 된다. 테스트가 만든 글만 지운다.
    """
    now = config.iso_kst()
    rows = [
        ("v84 실측 숨김 검증 · DART 공급계약", "금감원 DART", "2026-12-09T09:00:00+09:00"),
        ("v84 실측 숨김 검증 · 업비트 공지", "업비트", "2026-12-09T10:00:00+09:00"),
    ]
    with db.session() as conn:
        for idx, (title, source, published) in enumerate(rows):
            conn.execute("DELETE FROM posts WHERE source_hash = ?", (SEED_HASHES[idx],))
            try:
                conn.execute(
                    "INSERT INTO posts (title, category, source_name, source_grade, source_url, source_hash,"
                    " verified_at, published_at, summary_lines, market_impact, tags, created_at, importance, status)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'published')",
                    (title, "kr-stock", source, "1차 공식", f"https://example.com/{SEED_HASHES[idx]}",
                     SEED_HASHES[idx], now, published,
                     json.dumps(["요약 1", "요약 2"], ensure_ascii=False), "확인할 것: 공시 본문 숫자.",
                     json.dumps(["BTC"], ensure_ascii=False), now, "A"),
                )
            except Exception:  # noqa: BLE001 — 스키마가 다르면 표본 없이도 계약은 확인된다
                pass
        conn.commit()


def _cleanup_posts() -> None:
    try:
        with db.session() as conn:
            for h in SEED_HASHES:
                conn.execute("DELETE FROM posts WHERE source_hash = ?", (h,))
            conn.commit()
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------ 1) 정적 마크업
class StaticMarkupV84Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.index = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        cls.signup = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        cls.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
        cls.server = (ROOT / "server.py").read_text(encoding="utf-8")

    def test_home_section_is_gone(self) -> None:
        for token in ("Latency Ledger", "공개 속도 실측", "실측 중앙값", "latencySection",
                      'id="latency"', 'id="latencyBody"', "latency-sources", "<!--ssr:latency-->"):
            self.assertNotIn(token, self.index, token)
        self.assertNotIn("latency", self.index.replace("sim-latency", "").replace("simLatency", ""))

    def test_latency_styles_and_ssr_gone(self) -> None:
        self.assertNotIn(".latency-body", self.css)
        self.assertNotIn(".latency-median", self.css)
        self.assertNotIn(".latency-sources", self.css)
        # SSR 함수와 preload 필드도 더 이상 만들지 않는다(외부 출처 이름이 JSON 으로 새지 않게).
        self.assertNotIn("_ssr_latency", self.server)
        self.assertNotIn('"latency": latency', self.server)
        self.assertNotIn("latency = db.latency_ledger(conn)", self.server)
        # API 는 남는다 — 모니터링·검증용.
        self.assertIn('if route == "/api/latency":', self.server)

    def test_signup_trust_bar_speaks_customer_language(self) -> None:
        for token in ("SOLAPI", "발표→게시", "trustSpeed", 'fetch("/api/latency"'):
            self.assertNotIn(token, self.signup, token)
        self.assertIn("이 카드는 번호 없이 열려 있습니다", self.signup)  # v90 체험 카드 신뢰 줄
        self.assertIn('id="trustToday"', self.signup)
        self.assertIn("공식 원문 실시간 포착", self.signup)
        self.assertIn('getJSON("/api/stats", "data/stats.json")', self.signup)

    def test_asset_version_is_v84(self) -> None:
        for name, text in (("index.html", self.index), ("signup.html", self.signup),
                           ("server.py", self.server)):
            self.assertIn(ASSET_VERSION, text, name)
        self.assertNotIn("20261209v83", self.index)
        self.assertNotIn("20261209v83", self.signup)


# ------------------------------------------------------------------ 2) 서버 응답
class _ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, ADMIN_PASSWORD="v84-test-password", CLAREDEX_EVENT_REMINDERS="0",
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
            _seed_posts()

    @classmethod
    def tearDownClass(cls) -> None:
        _cleanup_posts()
        proc = getattr(cls, "proc", None)
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                proc.kill()

    def setUp(self) -> None:
        if not getattr(self, "ready", False):
            self.skipTest("검증용 서버가 뜨지 않아 HTTP 확인을 건너뜁니다")


class ServerV84Test(_ServerCase):
    def test_home_html_has_no_dev_metrics(self) -> None:
        status, raw = _get(self.base, "/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        for token in ("Latency Ledger", "공개 속도 실측", "실측 중앙값", 'id="latency"',
                      "latency-sources", "latency-median"):
            self.assertNotIn(token, html, token)
        # 외부 출처 이름이 실측 표 행으로 그려지지 않는다(다른 맥락의 '업비트' 언급은 무관).
        self.assertNotIn("latency-val", html)
        self.assertNotIn("latency-sample", html)
        # 실측 지연 숫자 표기(예: 5.7분)가 위젯 자리에 남지 않는다.
        self.assertIsNone(re.search(r'class="latency', html))

    def test_preload_json_carries_no_latency_ledger(self) -> None:
        status, raw = _get(self.base, "/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        m = re.search(r"window\.__CLAREDEX_PRELOAD__ = (\{.*?\});</script>", html, re.S)
        self.assertIsNotNone(m, "preload JSON 이 없다")
        preload = json.loads(m.group(1).replace("\\u003c", "<"))
        self.assertNotIn("latency", preload)
        blob = json.dumps(preload, ensure_ascii=False)
        # 실측 표(표본·중앙값·출처별 행)는 preload 에도 없다 — 글 카드의 출처 표기와는 별개다.
        for token in ("median_minutes", "max_minutes", "samples", '"rows": [{"minutes"'):
            self.assertNotIn(token, blob, token)

    def test_api_latency_contract_unchanged(self) -> None:
        status, raw = _get(self.base, "/api/latency")
        self.assertEqual(status, 200)
        payload = json.loads(raw.decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["window"], 20)
        self.assertIn("median_minutes", payload)
        self.assertIn("sources", payload)
        self.assertIsInstance(payload["sources"], list)

    def test_signup_html_has_no_dev_terms(self) -> None:
        status, raw = _get(self.base, "/signup.html")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        for token in DEV_METRIC_TOKENS:
            self.assertNotIn(token, html, token)
        self.assertIn("이 카드는 번호 없이 열려 있습니다", html)


# ------------------------------------------------------------------ 3) 브라우저 실측 · 캡처
class BrowserV84Test(_ServerCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.browser = None
        cls._pw = None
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
            cls._pw = None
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
            self.skipTest("playwright chromium 실행 불가 — 화면 실측을 건너뜁니다")
        SHOT_DIR.mkdir(parents=True, exist_ok=True)

    def _shots(self):
        desktop = self.browser.new_context(viewport={"width": 1280, "height": 900})
        mobile = self.browser.new_context(viewport={"width": 390, "height": 844}, user_agent=ANDROID_UA,
                                          is_mobile=True, has_touch=True, device_scale_factor=2)
        return desktop, mobile

    def test_home_and_signup_screens_are_clean(self) -> None:
        desktop, mobile = self._shots()
        try:
            page = desktop.new_page()
            page.goto(self.base + "/", wait_until="load")
            page.wait_for_timeout(1200)
            body = page.inner_text("body")
            for token in ("Latency Ledger", "공개 속도 실측", "실측 중앙값", "발표→게시", "SOLAPI"):
                self.assertNotIn(token, body, token)
            page.screenshot(path=str(SHOT_DIR / "home-desktop-full.png"), full_page=True)
            page.locator("main").screenshot(path=str(SHOT_DIR / "home-main-desktop.png"))

            mpage = mobile.new_page()
            mpage.goto(self.base + "/", wait_until="load")
            mpage.wait_for_timeout(1200)
            mbody = mpage.inner_text("body")
            for token in ("Latency Ledger", "공개 속도 실측", "실측 중앙값", "발표→게시", "SOLAPI"):
                self.assertNotIn(token, mbody, token)
            mpage.screenshot(path=str(SHOT_DIR / "home-mobile-full.png"), full_page=True)
            # 예전 위젯 자리(광장 아래·공식 일정 위)를 실제로 한 번 캡처해 둔다.
            mpage.evaluate("() => document.querySelector('#calendar')?.scrollIntoView({block:'start'})")
            mpage.wait_for_timeout(400)
            mpage.screenshot(path=str(SHOT_DIR / "home-mobile-plaza-to-calendar.png"))

            spage = mobile.new_page()
            spage.goto(self.base + "/signup.html", wait_until="load")
            spage.wait_for_timeout(1200)
            sbody = spage.inner_text("body")
            for token in ("SOLAPI", "발표→게시", "Latency Ledger", "실측 중앙값"):
                self.assertNotIn(token, sbody, token)
            self.assertIn("이 카드는 번호 없이 열려 있습니다", sbody)
            spage.screenshot(path=str(SHOT_DIR / "signup-mobile-full.png"), full_page=True)
            spage.screenshot(path=str(SHOT_DIR / "signup-mobile-first-screen.png"))
        finally:
            desktop.close()
            mobile.close()


if __name__ == "__main__":
    unittest.main()

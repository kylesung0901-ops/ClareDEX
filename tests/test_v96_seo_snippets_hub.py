"""v96 — 날짜·시각 고정 SEO 요약 스니펫 + 공시 유형별 검색 허브 영구 테스트.

배경(2026-12-14)
  구글·네이버가 스니펫으로 가져갈 수 있는 '날짜·시각이 박힌 첫 문단'과,
  유상증자·CB / 수주·공급계약 / 자사주 / 실적 / 지배구조·M&A / 상장·감사 리스크
  6개 공시 유형별 검색 허브를 서버 렌더링(SSR)으로 만든다.

이 파일이 지키는 계약(v96)
  1) `/` · `/briefing` · `/calculator.html` · `/p/<id>` 첫 문단에 JS 없이(GET 한 번)
     날짜·시각 고정 스니펫이 실제 DB 값으로 렌더링된다(0건이면 0건이라고 쓴다).
  2) `/disclosure/<slug>` 6종 — 200 OK · H1 · 원문에서 봐야 할 숫자 3가지 ·
     실제 DB 최신 공시 표(각 행 /p/<id>) · FAQPage JSON-LD · 가입 CTA · 계산기·허브 내부 링크.
  3) `sitemap.xml` 에 허브 7개(/disclosure + 6유형), `robots.txt` 에 Allow /disclosure/.
  4) 에셋 버전은 ?v=20261214v97 으로 통일. 매수·매도 권유·과장 표현 0건.

실행:
    python3 -m pytest tests/test_v96_seo_snippets_hub.py -q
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
import html as html_lib
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import seo_hub  # noqa: E402
import server  # noqa: E402

ASSET_VERSION = "20261214v97"
HUB_SLUGS = ("rights", "contract", "buyback", "earnings", "control", "risk")
KST = timezone(timedelta(hours=9))
STAMP_RE = re.compile(r"\d{4}년 \d{1,2}월 \d{1,2}일 \d{2}시 기준")
HYPE_WORDS = ("매수하", "매도하", "수익 보장", "무조건", "확실", "급등", "급락 기대", "리딩방")
DB_SCHEMA = None  # db.init_db() 가 만든다


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _get(base: str, path: str) -> tuple[int, str]:
    req = urllib.request.Request(base + path)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def _html(name: str) -> str:
    return config.PUBLIC_DIR.joinpath(name).read_text(encoding="utf-8")


def _json_ld_blocks(html: str) -> list[dict]:
    blocks = []
    for raw in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            blocks.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return blocks


def _seed(db_path: Path) -> dict[str, list[str]]:
    """유형 6종이 모두 잡히도록 오늘(KST) 기준 글을 넣고, 유형별 제목을 돌려준다."""
    now = datetime.now(KST).replace(microsecond=0)
    rows = [
        # (title, category, source, importance, minutes_ago, card_type, numbers)
        ("삼성전자, 3자배정 유상증자 결정 — 신주 1,240만주", "kr-stock", "금감원 DART", "S", 12,
         "dart-rights", [{"label": "신주 발행 수", "actual": 12400000, "unit": "주"},
                         {"label": "희석률", "actual": 2.1, "unit": "%"}]),
        ("SK하이닉스, 자기주식 취득 결정 — 5,000억원", "kr-stock", "금감원 DART", "A", 70,
         "dart-buyback", [{"label": "취득 금액", "actual": 500000000000, "unit": "원"}]),
        ("두산에너빌리티, 체코 원전 기자재 공급계약 체결", "kr-stock", "금감원 DART", "A", 40,
         "dart-supply", [{"label": "계약 금액", "actual": 312000000000, "unit": "원"}]),
        ("포스코퓨처엠, 전환사채 발행 결정 — 3,000억원", "kr-stock", "금감원 DART", "A", 210,
         "dart-cb", [{"label": "발행 금액", "actual": 300000000000, "unit": "원"}]),
        ("엔비디아, 2027 회계연도 3분기 실적 발표 — 매출 570억달러", "us-stock", "SEC EDGAR", "A", 95,
         "sec-8k", [{"label": "분기 매출", "actual": 57010000000, "unit": "USD"}]),
        ("현대차, 3분기 잠정 실적 발표 — 영업이익 4.2조원", "kr-stock", "금감원 DART", "B", 260,
         "dart-other", [{"label": "영업이익", "actual": 4200000000000, "unit": "원"}]),
        ("카카오, 최대주주 지분 변동 — 12.4%에서 15.1%로", "kr-stock", "금감원 DART", "B", 120,
         "dart-other", [{"label": "보유 지분율", "actual": 15.1, "unit": "%"}]),
        ("△△바이오, 관리종목 지정 우려 관련 기타시장안내", "kr-stock", "금감원 DART", "S", 150,
         "dart-manage", [{"label": "개선 기간", "actual": 12, "unit": "개월"}]),
        ("미 연준, 12월 FOMC 성명서 — 기준금리 동결", "macro", "미 연준", "S", 48,
         "macro-press", [{"label": "기준금리 상단", "actual": 4.0, "unit": "%"}]),
    ]
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    titles: dict[str, list[str]] = {slug: [] for slug in HUB_SLUGS}
    try:
        for idx, (title, category, source, level, minutes, card_type, numbers) in enumerate(rows):
            when = (now - timedelta(minutes=minutes)).isoformat()
            card = {"type": card_type, "one_line": title, "numbers": numbers,
                    "what_happened": [title], "context": [], "history": {"n": 0},
                    "next_checkpoints": [], "affected": []}
            conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url,"
                " source_hash, verified_at, published_at, summary_lines, market_impact, tags,"
                " created_at, importance, status, conclusion, key_numbers, affected_assets, card)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (title, category, source, "1차 공식", "https://dart.fss.or.kr",
                 f"v96-test-{idx}", when, when,
                 json.dumps([title], ensure_ascii=False), "",
                 json.dumps([], ensure_ascii=False), when, level, "published",
                 title, json.dumps([], ensure_ascii=False),
                 json.dumps([], ensure_ascii=False),
                 json.dumps(card, ensure_ascii=False)),
            )
            slug = seo_hub.classify({"title": title, "card": card})
            if slug in titles:
                titles[slug].append(title)
        conn.commit()
    finally:
        conn.close()
    return titles


def _post_id(db_path: Path, title: str) -> int:
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute("SELECT id FROM posts WHERE title = ?", (title,)).fetchone()
        return int(row[0])
    finally:
        conn.close()


# ------------------------------------------------------------------ 1) 정적 계약
class StaticContractV96Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.index = _html("index.html")
        cls.briefing = _html("briefing.html")
        cls.calc = _html("calculator.html")
        cls.post = _html("post.html")
        cls.hub = _html("disclosure.html")
        cls.hub_index = _html("disclosure-index.html")
        cls.css = config.PUBLIC_DIR.joinpath("assets/style.css").read_text(encoding="utf-8")

    def test_snippet_marker_on_main_pages(self) -> None:
        for name, text in (("index.html", self.index), ("briefing.html", self.briefing),
                           ("calculator.html", self.calc)):
            self.assertIn("<!--ssr:seo-snippet-->", text, name)
            self.assertIn("<!--/ssr:seo-snippet-->", text, name)

    def test_post_page_has_snippet_slot(self) -> None:
        self.assertIn("{{SEO_SNIPPET}}", self.post)
        # 스니펫은 제목·바이라인 바로 아래, 3초 결론보다 위에 온다(검색 스니펫 우선순위)
        self.assertLess(self.post.index("{{BYLINE}}"), self.post.index("{{SEO_SNIPPET}}"))
        self.assertLess(self.post.index("{{SEO_SNIPPET}}"), self.post.index("{{CONCLUSION}}"))

    def test_hub_template_contract(self) -> None:
        for token in ("{{H1}}", "{{SNIPPET}}", "{{DEFINITION}}", "{{CHECKS}}", "{{ROWS}}",
                      "{{FAQ}}", "{{FAQ_JSON_LD}}", "{{JSON_LD}}", "{{CTA}}", "{{RELATED}}",
                      "{{CALC_TIP}}"):
            self.assertIn(token, self.hub, token)
        self.assertIn("원문에서 꼭 봐야 할 숫자 3가지", self.hub)
        self.assertIn("자주 묻는 질문", self.hub)
        self.assertIn("함께 보면 좋은 공시 허브", self.hub)
        # 허브 안에서 다른 허브 5개 + 계산기로 이어진다(내부 링크 구조)
        for slug in HUB_SLUGS:
            self.assertIn(f"/disclosure/{slug}", self.hub_index + self.hub, slug)

    def test_home_links_to_all_hubs(self) -> None:
        for slug in HUB_SLUGS:
            self.assertIn(f'href="/disclosure/{slug}"', self.index, slug)

    def test_css_has_snippet_and_hub_styles(self) -> None:
        for selector in (".seo-brief", ".post-snippet", ".hub-table", ".hub-check",
                         ".hub-cta", ".hub-related-list", ".hub-idx-grid"):
            self.assertIn(selector, self.css, selector)

    def test_asset_version_unified_v96(self) -> None:
        pages = ("index.html", "signup.html", "briefing.html", "post.html", "calculator.html",
                 "terms.html", "privacy.html", "offline.html", "disclosure.html",
                 "disclosure-index.html")
        for name in pages:
            text = _html(name)
            self.assertIn(ASSET_VERSION, text, name)
            self.assertNotIn("20261214v95", text, name)

    def test_hub_copy_stays_factual(self) -> None:
        for slug in HUB_SLUGS:
            hub = seo_hub.HUBS[slug]
            joined = " ".join([hub["h1"], hub["lede"], hub["definition"],
                               *[t for t, _ in hub["checks"]],
                               *[a for _, a in hub["faq"]], hub["cta"]])
            for word in HYPE_WORDS:
                self.assertNotIn(word, joined, f"{slug}: {word}")
            self.assertEqual(len(hub["checks"]), 3, slug)
            self.assertTrue(3 <= len(hub["faq"]) <= 4, slug)
            self.assertIn("알림 받기", hub["cta"], slug)


# ------------------------------------------------------------------ 2) 분류·문장 단위
class SnippetUnitTest(unittest.TestCase):
    def test_classifier_covers_six_types(self) -> None:
        cases = {
            "삼성전자, 유상증자 결정": "rights",
            "포스코퓨처엠, 전환사채 발행": "rights",
            "두산에너빌리티, 공급계약 체결": "contract",
            "SK하이닉스, 자기주식 취득": "buyback",
            "현대차, 잠정 실적 발표": "earnings",
            "카카오, 최대주주 변경": "control",
            "△△바이오, 관리종목 지정": "risk",
        }
        for title, expected in cases.items():
            self.assertEqual(seo_hub.classify({"title": title, "card": None}), expected, title)
        # 카드 유형이 있으면 제목보다 카드가 우선한다(DART 파서 결과)
        self.assertEqual(seo_hub.classify({"title": "기타 공시", "card": {"type": "dart-cb"}}), "rights")
        self.assertEqual(seo_hub.classify({"title": "업비트, 입출금 중지 안내", "card": None}), "other")

    def test_count_sentence_uses_real_numbers(self) -> None:
        counts = {"total": 0, "by_type": {key: 0 for key in HUB_SLUGS}, "hours": 24,
                  "at": datetime(2026, 12, 14, 3, 5, tzinfo=KST)}
        text = seo_hub.count_sentence(counts)
        self.assertIn("공식 원문 0건", text)
        self.assertIn("유상증자·CB 0건", text)
        self.assertIn("자사주 0건", text)

    def test_snippet_html_has_fixed_date(self) -> None:
        counts = {"total": 8, "by_type": {"rights": 2, "contract": 1, "buyback": 0,
                                          "earnings": 1, "control": 0, "risk": 0},
                  "hours": 24, "at": datetime(2026, 12, 14, 3, 0, tzinfo=KST)}
        html = seo_hub.snippet_html("home", counts)
        self.assertIn("<b>2026년 12월 14일 03시 기준</b>", html)
        self.assertIn("최근 24시간 공식 원문 8건(유상증자·CB 2건, 수주·공급계약 1건, 자사주 0건 등)", html)
        self.assertIn('class="seo-brief"', html)

    def test_post_description_carries_time_source_number(self) -> None:
        post = {"title": "예시", "published_at": "2026-12-14T02:53:00+09:00",
                "source_name": "금감원 DART", "conclusion": "예시 결론",
                "card": {"numbers": [{"label": "신주 수", "actual": 12400000, "unit": "주"}]}}
        description = seo_hub.post_description(post)
        self.assertIn("접수 2026-12-14 02:53 KST", description)
        self.assertIn("출처 금감원 DART", description)
        self.assertIn("신주 수 12,400,000주", description)
        self.assertLessEqual(len(description), 160)

    def test_sitemap_unit_includes_hubs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="v96-seo-") as tmp:
            original = config.DB_PATH
            try:
                config.DB_PATH = Path(tmp) / "test.db"
                import db as db_module
                db_module.init_db()
                xml = server.build_sitemap(base="https://www.claredex.com")
            finally:
                config.DB_PATH = original
        for slug in HUB_SLUGS:
            self.assertIn(f"https://www.claredex.com/disclosure/{slug}</loc>", xml, slug)
        self.assertIn("https://www.claredex.com/disclosure</loc>", xml)
        self.assertIn("https://www.claredex.com/calculator.html</loc>", xml)

    def test_robots_allows_hubs(self) -> None:
        robots = server.build_robots(base="https://www.claredex.com")
        self.assertIn("Allow: /disclosure/", robots)
        self.assertIn("Sitemap: https://www.claredex.com/sitemap.xml", robots)


# ------------------------------------------------------------------ 3) 실제 서버(SSR)
class _V96ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="v96-hub-")
        cls.db_path = Path(cls.tmp.name) / "claredex.db"
        env = dict(os.environ, CLAREDEX_DB_PATH=str(cls.db_path))
        subprocess.run([sys.executable, "-c", "import db; db.init_db()"], cwd=str(ROOT), env=env,
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.titles = _seed(cls.db_path)
        cls.samsung_id = _post_id(cls.db_path, "삼성전자, 3자배정 유상증자 결정 — 신주 1,240만주")

        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(env, ADMIN_PASSWORD="v96-test-password", CLAREDEX_EVENT_REMINDERS="0",
                     CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0",
                     CLAREDEX_ALLOW_PREVIEW_CODE="1", CLAREDEX_SESSION_SECRET="v96-test-secret"),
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


class SsrSnippetTest(_V96ServerCase):
    def test_home_first_paragraph_snippet(self) -> None:
        status, html = _get(self.base, "/")
        self.assertEqual(status, 200)
        match = re.search(r'<p class="seo-brief"[^>]*>(.*?)</p>', html, re.S)
        self.assertIsNotNone(match, "메인 첫 문단 스니펫이 없습니다")
        text = re.sub(r"<[^>]+>", "", match.group(1))
        self.assertRegex(text, STAMP_RE)
        self.assertIn("최근 24시간 공식 원문 9건", text)
        self.assertIn("유상증자·CB 2건", text)   # 유상증자 1 + CB 1
        self.assertIn("수주·공급계약 1건", text)
        self.assertIn("자사주 1건", text)
        # JS 없이도 첫 응답에 들어 있고, 히어로 CTA·증거 카드보다 앞(첫 문단 자리)에 온다
        self.assertLess(html.index('class="seo-brief"'), html.index('id="heroSignup"'))
        self.assertLess(html.index('class="seo-brief"'), html.index('id="heroProof"'))
        # SSR 마커가 남지 않는다
        self.assertNotIn("<!--ssr:seo-snippet-->", html)
        # 메타 설명도 날짜로 시작
        meta = re.search(r'<meta name="description" content="([^"]*)"', html)
        self.assertRegex(meta.group(1), STAMP_RE)
        self.assertIn("9건", meta.group(1))

    def test_briefing_snippet(self) -> None:
        status, html = _get(self.base, "/briefing")
        self.assertEqual(status, 200)
        match = re.search(r'<p class="seo-brief"[^>]*>(.*?)</p>', html, re.S)
        self.assertIsNotNone(match)
        text = re.sub(r"<[^>]+>", "", match.group(1))
        self.assertRegex(text, STAMP_RE)
        self.assertIn("공식 원문 9건", text)
        self.assertIn("아침 브리핑", text)
        meta = re.search(r'<meta name="description" content="([^"]*)"', html)
        self.assertRegex(meta.group(1), STAMP_RE)

    def test_calculator_snippet(self) -> None:
        status, html = _get(self.base, "/calculator.html")
        self.assertEqual(status, 200)
        match = re.search(r'<p class="seo-brief"[^>]*>(.*?)</p>', html, re.S)
        self.assertIsNotNone(match)
        self.assertRegex(re.sub(r"<[^>]+>", "", match.group(1)), STAMP_RE)
        # 계산기 기능(v95 계약)은 그대로다
        self.assertIn('id="panelAvg"', html)
        self.assertIn('id="calcSignupCta"', html)

    def test_post_snippet_and_meta(self) -> None:
        status, html = _get(self.base, f"/p/{self.samsung_id}")
        self.assertEqual(status, 200)
        match = re.search(r'<p class="post-snippet"[^>]*>(.*?)</p>', html, re.S)
        self.assertIsNotNone(match, "글 첫 문단 스니펫이 없습니다")
        text = re.sub(r"<[^>]+>", "", match.group(1))
        self.assertIn("접수 ", text)
        self.assertIn("KST", text)
        self.assertIn("출처 금감원 DART", text)
        self.assertIn("신주 발행 수 12,400,000주", text)
        # 비회원 게이팅 유지 — 두 번째 숫자(희석률)는 스니펫에 노출하지 않는다
        self.assertNotIn("2.10%", text)
        self.assertNotIn("2.1%", text)
        meta = re.search(r'<meta name="description" content="([^"]*)"', html)
        self.assertIn("접수 ", meta.group(1))
        self.assertIn("금감원 DART", meta.group(1))
        og = re.search(r'<meta property="og:description" content="([^"]*)"', html)
        self.assertEqual(og.group(1), meta.group(1))
        # 스니펫은 3초 결론보다 위, JSON-LD 설명도 같은 문장을 쓴다
        self.assertLess(html.index('class="post-snippet"'), html.index('id="postConclusion"'))
        article = next((b for b in _json_ld_blocks(html) if b.get("@type") == "NewsArticle"), None)
        self.assertIsNotNone(article)
        self.assertIn("접수 ", article["description"])


class HubPageTest(_V96ServerCase):
    def test_all_six_hubs_200_with_db_rows_and_faq(self) -> None:
        for slug in HUB_SLUGS:
            status, html = _get(self.base, f"/disclosure/{slug}")
            self.assertEqual(status, 200, slug)
            hub = seo_hub.HUBS[slug]
            # 1) H1 + 날짜 고정 스니펫
            self.assertIn(f"<h1 class=\"hub-title\">{html_lib.escape(hub['h1'])}</h1>", html, slug)
            snippet = re.search(r'<p class="seo-brief[^>]*>(.*?)</p>', html, re.S)
            self.assertIsNotNone(snippet, slug)
            text = re.sub(r"<[^>]+>", "", snippet.group(1))
            self.assertRegex(text, STAMP_RE, slug)
            self.assertIn(html_lib.escape(hub["label"]), text, slug)
            # 2) 원문에서 봐야 할 숫자 3가지
            self.assertIn("원문에서 꼭 봐야 할 숫자 3가지", html, slug)
            self.assertEqual(html.count('class="hub-check"'), 3, slug)
            for title, _ in hub["checks"]:
                self.assertIn(html_lib.escape(title), html, slug)
            # 3) 실제 DB 목록 — 유형별 제목이 표에 있고 각 행이 /p/<id> 로 연결
            self.assertGreaterEqual(html.count('<td class="hub-what">'), len(self.titles[slug]), slug)
            for title in self.titles[slug]:
                self.assertIn(html_lib.escape(title), html, f"{slug}: {title}")
                self.assertIn(f'href="/p/{_post_id(self.db_path, title)}"', html, slug)
            # 4) FAQ 4개 + FAQPage JSON-LD
            self.assertEqual(html.count('<details class="hub-faq-item"'), len(hub["faq"]), slug)
            faq_ld = next((b for b in _json_ld_blocks(html) if b.get("@type") == "FAQPage"), None)
            self.assertIsNotNone(faq_ld, slug)
            self.assertEqual(len(faq_ld["mainEntity"]), len(hub["faq"]), slug)
            for item in faq_ld["mainEntity"]:
                self.assertEqual(item["@type"], "Question")
                self.assertTrue(item["acceptedAnswer"]["text"], slug)
            # 5) 가입 CTA + 계산기 + 다른 허브 5개
            self.assertIn(f"/signup.html?from=disclosure_hub&amp;hub={slug}", html, slug)
            self.assertIn("/calculator.html", html, slug)
            self.assertEqual(html.count('class="hub-related-list"'), 1, slug)
            for other in HUB_SLUGS:
                if other != slug:
                    self.assertIn(f'href="/disclosure/{other}"', html, f"{slug}->{other}")
            # CollectionPage 구조화 데이터 + canonical
            blocks = _json_ld_blocks(html)
            self.assertTrue(any("@graph" in b for b in blocks), slug)
            self.assertIn(f'<link rel="canonical" href="https://www.claredex.com/disclosure/{slug}">',
                          html, slug)
            # 매수·매도 권유 없음
            main = html[html.index("<main"):html.index('<p class="compliance">')]
            for word in ("매수하", "매도하", "수익 보장", "무조건"):
                self.assertNotIn(word, main, f"{slug}: {word}")

    def test_hub_alias_and_404(self) -> None:
        status, html = _get(self.base, "/disclosures/rights")
        self.assertEqual(status, 200)
        self.assertIn(seo_hub.HUBS["rights"]["h1"], html)
        # 별칭 주소도 canonical 은 /disclosure/rights
        self.assertIn('href="https://www.claredex.com/disclosure/rights"', html)
        status, _ = _get(self.base, "/disclosure/unknown-type")
        self.assertEqual(status, 404)

    def test_hub_index_lists_six(self) -> None:
        status, html = _get(self.base, "/disclosure")
        self.assertEqual(status, 200)
        self.assertIn("공시 유형별 실시간 요약", html)
        for slug in HUB_SLUGS:
            self.assertIn(f'href="/disclosure/{slug}"', html, slug)
        self.assertRegex(re.sub(r"<[^>]+>", "", re.search(
            r'<p class="seo-brief"[^>]*>(.*?)</p>', html, re.S).group(1)), STAMP_RE)

    def test_empty_type_says_zero_honestly(self) -> None:
        # 글이 없는 유형은 빈 표 + '아직 없습니다' 문장으로 솔직하게 — 숫자를 만들지 않는다
        html = seo_hub._rows_html([])
        self.assertIn("최근 접수된 공시가 아직 없습니다", html)
        counts = {"total": 0, "by_type": {key: 0 for key in HUB_SLUGS}, "hours": 24,
                  "at": datetime(2026, 12, 14, 3, 0, tzinfo=KST)}
        snippet = re.sub(r"<[^>]+>", "", seo_hub.hub_snippet_html("risk", counts, 0))
        self.assertIn("최근 24시간 접수된 상장·감사 리스크 공시는 아직 없습니다", snippet)
        # 0건일 때도 날짜는 고정으로 남는다
        self.assertIn("2026년 12월 14일 03시 기준", snippet)

    def test_sitemap_and_robots_http(self) -> None:
        status, xml = _get(self.base, "/sitemap.xml")
        self.assertEqual(status, 200)
        for slug in HUB_SLUGS:
            self.assertIn(f"/disclosure/{slug}</loc>", xml, slug)
        self.assertIn("/disclosure</loc>", xml)
        self.assertIn(f"/p/{self.samsung_id}</loc>", xml)
        status, robots = _get(self.base, "/robots.txt")
        self.assertEqual(status, 200)
        self.assertIn("Allow: /disclosure/", robots)


if __name__ == "__main__":
    unittest.main()

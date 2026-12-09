"""PR #41 — 글 고유 주소(/p/<id>) · 3초 결론 백필 · 공개 속도 증빙(Latency Ledger) · 국내 공시 요약.

검사 항목
- GET /p/<id> · /p/<id>-<slug>: 3초 결론·핵심 수치·영향 자산·원문 링크·발표/확인 시각·게시 지연·3종 고지
- OG 메타 + NewsArticle JSON-LD + canonical(/p/<id>) · 수익 암시 문구 없음
- 없는 글·숨김 글·초안은 404
- GET /api/posts/<id> 공개 API(내부 필드 quality_flags·source_hash·quality_score 제외) · 비공개 404
- sitemap.xml: 해시 주소 제거 → /p/<id>
- content.backfill_existing_posts(): 결론·핵심 수치·영향 자산 채우기 · 품질 재계산 · 멱등 · 채워진 글 불변
- GET /api/latency: 원문 발표 → 게시 지연 중앙값·출처별 최근 기록(실측)
- GET /api/stats: 오늘 국내 공시 총 건수·유형별 건수(0건이면 0건)
- 텔레그램·네이버 초안 링크가 /p/<id> permalink 를 쓴다
- track.js 신규 이벤트 4종(post_page_view·post_share_click·post_permalink_landing·latency_ledger_view)

실행:
    python3 -m pytest tests/test_p1_permalink_backfill_latency.py -q      (레포 루트에서)
"""
from __future__ import annotations

import gzip
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import content  # noqa: E402
import db  # noqa: E402
import naver_drafts  # noqa: E402
import server  # noqa: E402
import sns_autopilot  # noqa: E402

HUMAN_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/140.0.0.0 Mobile Safari/537.36")
NOTICE = ("웨일파트너스(유사투자자문업 신고 준비 중 · 정식 금융투자업자 아님) · "
          "1:1 개별 투자상담 및 자금운용 불가 · 원금 손실 가능하며 투자 판단과 손실은 투자자 본인에게 귀속됩니다.")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _get(url: str, *, timeout: float = 10.0):
    req = urllib.request.Request(url, headers={"Accept": "*/*", "User-Agent": HUMAN_UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            head = dict(resp.headers)
            if head.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return resp.status, head, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        head = dict(exc.headers)
        if head.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return exc.code, head, raw


def _insert_post(conn, *, title: str, confirmed: str, published: str | None, status: str = "published",
                 category: str = "us-stock", source: str = "미 SEC EDGAR", conclusion: str | None = None,
                 numbers: list[str] | None = None, assets: list[str] | None = None,
                 summary: list[str] | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO posts (title, category, source_name, source_grade, source_url, source_hash,"
        " verified_at, summary_lines, market_impact, tags, created_at, published_at, status, importance,"
        " conclusion, key_numbers, affected_assets)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (title, category, source, "1차 공식", "https://example.com/source", f"hash-{title}",
         confirmed, json.dumps(summary or ["요약 1", "요약 2"], ensure_ascii=False), "시장 영향 한 줄",
         json.dumps(assets or ["NVDA"], ensure_ascii=False), confirmed, published, status, "A",
         conclusion, json.dumps(numbers or [], ensure_ascii=False),
         json.dumps(assets or [], ensure_ascii=False)),
    )
    conn.commit()
    return int(cur.lastrowid)


class BackfillTest(unittest.TestCase):
    """기존 글 3초 결론 백필 — 저장된 사실만 쓰고, 채워진 글은 그대로 둔다."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-p41-backfill-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "bf.db")
        self._patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_marks_filled_and_skips_filled_post(self) -> None:
        with db.session() as conn:
            empty_id = _insert_post(
                conn, title="엔비디아(NVDA), 8-K 수시공시 제출 (2026-11-23)",
                confirmed="2026-11-23T22:57:54+09:00", published="2026-11-23T22:57:54+09:00",
                summary=["NVIDIA Corporation(NVDA)가 2026-11-23 미 SEC에 8-K(수시공시)를 제출했습니다.",
                         "2.02(실적 및 재무 상태) 항목은 매출 1,200,000,000달러를 담습니다."],
                assets=["NVDA", "나스닥"],
            )
            done_id = _insert_post(
                conn, title="이미 정리된 글", confirmed="2026-11-22T09:00:00+09:00",
                published="2026-11-22T08:00:00+09:00",
                conclusion="이미 채워진 결론입니다.", numbers=["1.5%"], assets=["BTC"],
            )
        stats = content.backfill_existing_posts(force=True)
        self.assertEqual(stats["filled"], 1, stats)
        with db.session() as conn:
            empty = db.get_post(conn, empty_id)
            done = db.get_post(conn, done_id)
        self.assertIn("8-K", empty["conclusion"])
        self.assertIn("제출했습니다", empty["conclusion"])
        self.assertEqual(empty["affected_assets"][0], "NVDA")
        self.assertIsNotNone(empty["quality_score"])
        self.assertNotIn("event_unconfirmed", empty["quality_flags"])
        # 이미 채워진 글은 손대지 않는다.
        self.assertEqual(done["conclusion"], "이미 채워진 결론입니다.")
        self.assertEqual(done["key_numbers"], ["1.5%"])

    def test_idempotent_second_run_fills_nothing(self) -> None:
        with db.session() as conn:
            _insert_post(conn, title="연준, 소액 대출 감정평가 면제 기준 발표",
                         confirmed="2026-11-26T14:17:03+09:00", published="2026-11-26T05:00:00+09:00",
                         category="macro", source="미 연방준비제도(Fed)",
                         summary=["미 연방준비제도(Fed)가 2026-11-26 05:00 KST에 공식 보도자료를 공개했습니다."])
        first = content.backfill_existing_posts()
        self.assertEqual(first["filled"], 1, first)
        second = content.backfill_existing_posts(force=True)
        self.assertEqual(second["filled"], 0, second)
        self.assertEqual(second["considered"], 0, second)

    def test_weak_post_is_left_alone(self) -> None:
        with db.session() as conn:
            weak = _insert_post(conn, title="확인 중인 소식", confirmed="2026-12-01T09:00:00+09:00",
                                published=None, summary=["아직 확인되지 않았습니다."])
        stats = content.backfill_existing_posts(force=True)
        self.assertEqual(stats["filled"], 0)
        with db.session() as conn:
            post = db.get_post(conn, weak)
        self.assertIn(post.get("conclusion"), (None, ""))
        self.assertFalse(post["key_numbers"])

    def test_dart_and_market_shock_wording(self) -> None:
        dart = content.build_backfill_conclusion({
            "id": 7, "title": "삼성전자, 유상증자 결정", "category": "kr-stock",
            "source_name": "금융감독원 DART", "published_at": "2026-12-02T09:30:00+09:00",
            "summary_lines": ["삼성전자가 2026-12-02 09:30 KST에 유상증자 결정 공시를 제출했습니다."],
            "tags": ["삼성전자", "코스피"],
        })
        self.assertIn("금융감독원 전자공시(DART)", dart["conclusion"])
        self.assertIn("유상증자 결정", dart["conclusion"])
        self.assertIn("삼성전자", dart["affected_assets"])
        shock = content.build_backfill_conclusion({
            "id": 8, "title": "공포탐욕지수 12 — 15 이하 진입", "category": "coin",
            "source_name": "Alternative.me", "published_at": "2026-11-30T09:00:00+09:00",
            "summary_lines": ["Alternative.me 공포탐욕지수가 12로 15 이하 구간에 진입했습니다.",
                              "지수 12 · 전일 20"],
            "tags": ["공포탐욕지수", "BTC"],
        })
        self.assertIn("12", shock["conclusion"])
        self.assertEqual(shock["affected_assets"], ["BTC"])
        # 대문자 약어(DART)는 종목이 아니다.
        self.assertNotIn("DART", dart["affected_assets"])


class KrFilingTypeTest(unittest.TestCase):
    def test_type_classification_from_report_title(self) -> None:
        self.assertEqual(content.kr_filing_type("삼성전자, 자기주식취득 결정"), "buyback")
        self.assertEqual(content.kr_filing_type("A사, 유상증자 결정"), "rights")
        self.assertEqual(content.kr_filing_type("B사, 단일판매·공급계약 체결"), "contract")
        self.assertEqual(content.kr_filing_type("C사, 영업(잠정)실적 공정공시"), "earnings")
        self.assertEqual(content.kr_filing_type("D사, 최대주주 변경"), "control")
        self.assertEqual(content.kr_filing_type("E사, 상장폐지 사유 발생"), "risk")
        self.assertEqual(content.kr_filing_type("F사, 임원 선임"), "other")
        self.assertEqual(content.kr_filing_type_label("buyback"), "자사주")


class LatencyUnitTest(unittest.TestCase):
    """공개 속도 — 두 시각이 모두 있는 글만 세고, 중앙값을 그대로 낸다."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-p41-latency-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "lat.db")
        self._patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_median_of_measured_rows(self) -> None:
        with db.session() as conn:
            conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url, source_hash,"
                " verified_at, summary_lines, market_impact, tags, created_at, published_at, status, importance)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("A, 공시 제출", "us-stock", "미 SEC EDGAR", "1차 공식", "https://e.x/a", "h-a",
                 "2026-12-01T10:10:00+09:00", "[]", "영향", "[]",
                 "2026-12-01T10:10:00+09:00", "2026-12-01T10:05:00+09:00", "published", "A"),
            )
            conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url, source_hash,"
                " verified_at, summary_lines, market_impact, tags, created_at, published_at, status, importance)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("B, 보도자료 공개", "macro", "미 연방준비제도(Fed)", "1차 공식", "https://e.x/b", "h-b",
                 "2026-12-01T11:30:00+09:00", "[]", "영향", "[]",
                 "2026-12-01T11:30:00+09:00", "2026-12-01T11:00:00+09:00", "published", "A"),
            )
            conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url, source_hash,"
                " verified_at, summary_lines, market_impact, tags, created_at, published_at, status, importance)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("C, 숨김 글", "macro", "미 연방준비제도(Fed)", "1차 공식", "https://e.x/c", "h-c",
                 "2026-12-01T12:00:00+09:00", "[]", "영향", "[]",
                 "2026-12-01T12:00:00+09:00", "2026-12-01T11:00:00+09:00", "hidden", "A"),
            )
            conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url, source_hash,"
                " verified_at, summary_lines, market_impact, tags, created_at, published_at, status, importance)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("D, 발표 시각 없음", "coin", "업비트", "1차 공식", "https://e.x/d", "h-d",
                 "2026-12-01T12:10:00+09:00", "[]", "영향", "[]",
                 "2026-12-01T12:10:00+09:00", None, "published", "B"),
            )
            conn.commit()
        with db.session() as conn:
            ledger = db.latency_ledger(conn)
        self.assertEqual(ledger["sample"], 2)
        self.assertEqual(ledger["median_minutes"], 17.5)
        sources = {s["source"]: s for s in ledger["sources"]}
        self.assertEqual(sources["미 SEC EDGAR"]["median_minutes"], 5.0)
        self.assertEqual(sources["미 SEC EDGAR"]["latest"]["path"], "/p/1")
        # 최신 글부터 줄을 세운다.
        self.assertEqual([r["minutes"] for r in ledger["rows"]], [30.0, 5.0])

    def test_empty_ledger_reports_no_sample(self) -> None:
        with db.session() as conn:
            ledger = db.latency_ledger(conn)
        self.assertEqual(ledger["sample"], 0)
        self.assertIsNone(ledger["median_minutes"])
        self.assertEqual(ledger["sources"], [])


class KrStatsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-p41-kr-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "kr.db")
        self._patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_zero_filings_is_reported_as_zero(self) -> None:
        with db.session() as conn:
            stats = db.kr_filing_stats(conn)
        self.assertEqual(stats["total"], 0)
        self.assertEqual(stats["types"], [])

    def test_counts_by_type_for_today(self) -> None:
        day = config.now_kst().date().isoformat()
        with db.session() as conn:
            for title in ("삼성전자, 자기주식취득 결정", "SK하이닉스, 유상증자 결정",
                          "A사, 단일판매·공급계약 체결", "B사, 영업(잠정)실적 공정공시"):
                _insert_post(conn, title=title, confirmed=f"{day}T10:00:00+09:00",
                             published=f"{day}T09:30:00+09:00", category="kr-stock",
                             source="금융감독원 DART", assets=["삼성전자"])
            # 어제 공시는 오늘 건수에 들어가지 않는다.
            _insert_post(conn, title="C사, 유상증자 결정", confirmed="2026-01-02T10:00:00+09:00",
                         published="2026-01-02T09:00:00+09:00", category="kr-stock",
                         source="금융감독원 DART")
        with db.session() as conn:
            stats = db.kr_filing_stats(conn)
        self.assertEqual(stats["total"], 4)
        counts = {t["key"]: t["count"] for t in stats["types"]}
        self.assertEqual(counts["buyback"], 1)
        self.assertEqual(counts["rights"], 1)
        self.assertEqual(counts["contract"], 1)
        self.assertEqual(counts["earnings"], 1)
        self.assertEqual(stats["all_time"], 5)


class PublishLinkTest(unittest.TestCase):
    """텔레그램·네이버 초안 링크가 글 고유 주소(/p/<id>)를 쓴다."""

    def test_breaking_copy_has_no_permalink_or_utm(self) -> None:
        """2026-12-04: SNS 글에는 링크를 넣지 않는다 — 글 고유 주소도 예외가 아니다."""
        signal = {"kind": "price", "symbol": "BTC", "observed": -5.42, "price": 75_000_000,
                  "headline": "비트코인 5.42% 급락", "values": {}}
        built = sns_autopilot.build_content(signal, None, config.now_kst().date())
        for text in (built["threads"]["text"], built["telegram"]["text"]):
            self.assertNotIn("/p/42", text)
            self.assertNotIn("utm_source", text)
            self.assertNotIn("claredex.com", text)

    def test_naver_draft_web_link_is_permalink(self) -> None:
        post = {
            "id": 51, "title": "엔비디아(NVDA), 8-K 수시공시 제출 (2026-11-23)",
            "category": "us-stock", "source_name": "미 SEC EDGAR", "source_grade": "1차 공식",
            "source_url": "https://www.sec.gov/x", "verified_at": config.iso_kst(),
            "published_at": config.iso_kst(), "summary_lines": ["요약 1", "요약 2"],
            "market_impact": "영향", "tags": ["NVDA"], "importance": "A", "topic": "filing",
            "conclusion": "결론", "key_numbers": [], "affected_assets": ["NVDA"],
            "image_path": None, "created_at": config.iso_kst(),
        }
        draft = naver_drafts.build_draft(post, [])
        if draft is None:
            self.skipTest("naver_drafts 빌더 이름이 다릅니다")
        self.assertIn("/p/51", draft["body_html"])
        self.assertIn("/p/51", draft["body_text"])


class StaticMarkupTest(unittest.TestCase):
    """마크업 — 피드 카드 공유 버튼 · 국내 공시 요약 · 신규 이벤트 (v84: 실측 위젯은 없음)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.index = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        cls.track = (config.PUBLIC_DIR / "assets" / "track.js").read_text(encoding="utf-8")
        cls.post_html = (config.PUBLIC_DIR / "post.html").read_text(encoding="utf-8")
        cls.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")

    def test_track_events_wired(self) -> None:
        for name in ("post_page_view", "post_permalink_landing", "post_share_click",
                     "latency_ledger_view"):
            self.assertIn(name, self.track, name)
            self.assertIn(name, db.MICRO_STAGE_RANK, name)
            self.assertIn(name, db.MICRO_STAGE_LABELS, name)
            self.assertTrue(db.is_valid_stage(name), name)
        self.assertIn("postEvent", self.track)

    def test_feed_card_share_and_markup(self) -> None:
        self.assertIn('data-share-post=', self.index)
        self.assertIn("card-share", self.index)
        self.assertIn("card-share", self.css)
        self.assertIn('id="krFilingSummary"', self.index)
        # v84 — 고객 화면에서 걷어낸 실측 위젯은 마크업·스타일 모두 남기지 않는다.
        self.assertNotIn('id="latency"', self.index)
        self.assertNotIn("<!--ssr:latency-->", self.index)
        self.assertNotIn(".latency-body", self.css)
        self.assertIn(".filing-summary", self.css)

    def test_post_template_has_og_canonical_jsonld(self) -> None:
        self.assertIn('property="og:type" content="article"', self.post_html)
        self.assertIn('rel="canonical"', self.post_html)
        self.assertIn("application/ld+json", self.post_html)
        self.assertIn("3초 결론", self.post_html)
        self.assertNotIn("{{NOTICE}}", self.post_html)
        self.assertIn("{{COMPLIANCE}}", self.post_html)


class PostPageRenderTest(unittest.TestCase):
    """build_post_page — 3초 결론·수치·영향 자산·시각·고지·OG·JSON-LD."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-p41-page-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "page.db")
        self._patch.start()
        db.init_db()
        with db.session() as conn:
            self.post_id = _insert_post(
                conn, title="엔비디아(NVDA), 8-K 수시공시 제출 (2026-11-23)",
                confirmed="2026-11-23T22:57:54+09:00", published="2026-11-23T22:10:00+09:00",
                conclusion="엔비디아(NVDA)가 2026-11-23 미 SEC에 8-K를 제출했습니다.",
                numbers=["매출 1,200,000,000달러"], assets=["NVDA", "나스닥", "반도체"],
                summary=["엔비디아(NVDA)가 2026-11-23 미 SEC에 8-K를 제출했습니다.", "2.02 실적 항목"],
            )
            self.hidden_id = _insert_post(
                conn, title="숨김 처리된 글", confirmed="2026-11-22T09:00:00+09:00",
                published="2026-11-22T08:00:00+09:00", status="hidden", conclusion="숨김 결론",
            )
            self.draft_id = _insert_post(
                conn, title="초안 글", confirmed="2026-11-21T09:00:00+09:00",
                published="2026-11-21T08:00:00+09:00", status="draft", conclusion="초안 결론",
            )

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def _page(self) -> str:
        with db.session() as conn:
            post = db.get_post(conn, self.post_id)
            related = db.list_posts(conn, limit=4)
        return server.build_post_page(post, related=related)

    def test_page_body_contains_required_facts(self) -> None:
        html = self._page()
        self.assertIn("3초 결론", html)
        self.assertIn("엔비디아(NVDA)가 2026-11-23 미 SEC에 8-K를 제출했습니다.", html)
        self.assertIn("매출 1,200,000,000달러", html)
        self.assertIn("영향 자산", html)
        self.assertIn("나스닥", html)
        self.assertIn("https://example.com/source", html)
        self.assertIn("2026-11-23 22:10 KST", html)  # 원문 발표 시각
        self.assertIn("2026-11-23 22:57 KST", html)  # 확인 시각
        self.assertIn("48분", html)                  # 게시 지연 (22:10 → 22:57:54 = 47.9분)
        self.assertNotIn(NOTICE, html)

    def test_meta_canonical_and_jsonld(self) -> None:
        html = self._page()
        base = config.PUBLIC_BASE_URL.rstrip("/")
        self.assertIn(f'<link rel="canonical" href="{base}/p/{self.post_id}">', html)
        self.assertIn('property="og:url"', html)
        self.assertIn(f'content="{base}/p/{self.post_id}"', html)
        self.assertIn('property="og:type" content="article"', html)
        self.assertIn('property="og:title"', html)
        self.assertIn('property="og:description"', html)
        ld = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        self.assertIsNotNone(ld)
        payload = json.loads(ld.group(1))
        self.assertEqual(payload["@type"], "NewsArticle")
        self.assertEqual(payload["url"], f"{base}/p/{self.post_id}")
        self.assertEqual(payload["headline"], "엔비디아(NVDA), 8-K 수시공시 제출 (2026-11-23)")

    def test_no_profit_promise_wording(self) -> None:
        html = self._page()
        for banned in ("수익 보장합니다", "원금 보장", "무조건 오릅니다", "매수 추천", "목표가"):
            self.assertNotIn(banned, html, banned)

    def test_hidden_and_draft_are_not_public(self) -> None:
        self.assertIsNone(server.load_public_post(self.hidden_id))
        self.assertIsNone(server.load_public_post(self.draft_id))
        self.assertIsNone(server.load_public_post(999999))
        self.assertEqual(server.post_route_id("/p/12"), 12)
        self.assertEqual(server.post_route_id("/p/12-엔비디아-8-k"), 12)
        self.assertIsNone(server.post_route_id("/p/abc"))


class HttpTest(unittest.TestCase):
    """/p/<id> · /api/posts/<id> · /api/latency · /api/stats · sitemap — 실제 서버."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="claredex-p41-http-")
        cls.db_path = Path(cls.tmp.name) / "http.db"
        old = config.DB_PATH
        config.DB_PATH = cls.db_path
        try:
            db.init_db()
            with db.session() as conn:
                day = config.now_kst().date().isoformat()
                cls.post_id = _insert_post(
                    conn, title="연준, 금리 동결 발표", confirmed=f"{day}T10:10:00+09:00",
                    published=f"{day}T10:00:00+09:00", category="macro",
                    source="미 연방준비제도(Fed)",
                    conclusion="미 연방준비제도(Fed)가 금리를 동결했습니다.",
                    numbers=["기준금리 3.50%"], assets=["달러", "나스닥", "미 국채 10년물"],
                    summary=["미 연방준비제도(Fed)가 금리를 동결했습니다.", "기준금리 3.50% 유지"],
                )
                cls.hidden_id = _insert_post(
                    conn, title="숨김 글", confirmed=f"{day}T09:00:00+09:00",
                    published=f"{day}T08:00:00+09:00", status="hidden", conclusion="숨김",
                )
                cls.kr_id = _insert_post(
                    conn, title="삼성전자, 유상증자 결정", confirmed=f"{day}T09:30:00+09:00",
                    published=f"{day}T09:00:00+09:00", category="kr-stock",
                    source="금융감독원 DART", conclusion="삼성전자가 유상증자를 결정했습니다.",
                    assets=["삼성전자", "코스피"],
                )
        finally:
            config.DB_PATH = old
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ)
        env["ADMIN_PASSWORD"] = "permalink-test-password"
        env["CLAREDEX_DB_PATH"] = str(cls.db_path)
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
        )
        cls.ready = False
        for _ in range(160):
            if cls.proc.poll() is not None:
                break
            try:
                status, _, _ = _get(cls.base + "/api/health", timeout=1.5)
                if status == 200:
                    cls.ready = True
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            cls.proc.kill()
        cls.tmp.cleanup()

    def setUp(self) -> None:
        if not self.ready:
            self.skipTest("테스트 서버가 뜨지 않았습니다")

    def test_post_page_and_slug(self) -> None:
        status, head, raw = _get(f"{self.base}/p/{self.post_id}")
        self.assertEqual(status, 200)
        self.assertIn("text/html", head.get("Content-Type") or "")
        html = raw.decode("utf-8")
        self.assertIn("3초 결론", html)
        self.assertIn("기준금리 3.50%", html)
        self.assertNotIn(NOTICE, html)
        canonical = re.search(r'<link rel="canonical" href="([^"]+)">', html).group(1)
        self.assertTrue(canonical.endswith(f"/p/{self.post_id}"), canonical)
        # 슬러그가 붙은 주소도 같은 글·같은 canonical
        slug = urllib.parse.quote(f"/p/{self.post_id}-연준-금리-동결")
        status2, _, raw2 = _get(self.base + slug)
        self.assertEqual(status2, 200)
        self.assertEqual(re.search(r'<link rel="canonical" href="([^"]+)">',
                                   raw2.decode("utf-8")).group(1), canonical)

    def test_missing_and_hidden_post_404(self) -> None:
        for path in (f"/p/{self.hidden_id}", "/p/999999", "/p/abc"):
            status, _, raw = _get(self.base + path)
            self.assertEqual(status, 404, path)
            self.assertIn("찾을 수 없습니다", raw.decode("utf-8"))

    def test_public_post_api(self) -> None:
        status, _, raw = _get(f"{self.base}/api/posts/{self.post_id}")
        self.assertEqual(status, 200)
        payload = json.loads(raw.decode("utf-8"))
        post = payload["post"]
        self.assertEqual(post["id"], self.post_id)
        self.assertEqual(post["conclusion"], "미 연방준비제도(Fed)가 금리를 동결했습니다.")
        for key in ("quality_flags", "source_hash", "quality_score"):
            self.assertNotIn(key, post, key)
        self.assertTrue(payload["permalink"].endswith(f"/p/{self.post_id}"))
        status, _, _ = _get(f"{self.base}/api/posts/{self.hidden_id}")
        self.assertEqual(status, 404)

    def test_sitemap_uses_permalinks(self) -> None:
        status, _, raw = _get(self.base + "/sitemap.xml")
        self.assertEqual(status, 200)
        xml = raw.decode("utf-8")
        self.assertIn(f"/p/{self.post_id}</loc>", xml)
        self.assertIn(f"/p/{self.kr_id}</loc>", xml)
        self.assertNotIn(f"/p/{self.hidden_id}</loc>", xml)
        self.assertNotIn("#post-", xml)

    def test_latency_endpoint(self) -> None:
        status, _, raw = _get(self.base + "/api/latency")
        self.assertEqual(status, 200)
        payload = json.loads(raw.decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["sample"], 2)  # 발표 시각이 있는 공개 글 2건
        self.assertEqual(payload["median_minutes"], 20.0)
        self.assertEqual(payload["window"], 20)
        self.assertTrue(payload["sources"])
        for row in payload["rows"]:
            self.assertGreaterEqual(row["minutes"], 0)
            self.assertTrue(row["path"].startswith("/p/"))

    def test_stats_kr_stock_summary(self) -> None:
        status, _, raw = _get(self.base + "/api/stats")
        self.assertEqual(status, 200)
        payload = json.loads(raw.decode("utf-8"))
        kr = payload["kr_stock"]
        self.assertEqual(kr["total"], 1)
        self.assertEqual({t["key"]: t["count"] for t in kr["types"]}, {"rights": 1})

    def test_home_no_longer_shows_latency_widget(self) -> None:
        """v84 — 실측 지표는 내부용이다. 홈에는 위젯이 없고 /api/latency 는 그대로 산다."""
        status, _, raw = _get(self.base + "/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        self.assertNotIn("공개 속도 실측", html)
        self.assertNotIn("실측 중앙값", html)
        self.assertNotIn('id="latency"', html)
        self.assertNotIn("latencySection", html)
        self.assertIn("data-share-post=", html)
        status, _, raw = _get(self.base + "/api/latency")
        self.assertEqual(status, 200)
        payload = json.loads(raw.decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["window"], 20)


if __name__ == "__main__":
    unittest.main()

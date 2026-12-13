"""2회차 반복 업그레이드 — 공유 카드(OG) 신선도 · 공유 유입 추적 · 가입 복귀 · 채널 전환 계측.

1) 공유 카드: '3초 결론 + 핵심 수치'를 담고, 글이 갱신되면(급변 단계·카드 백필) 다시 그려
   미리보기 숫자가 실제 글과 어긋나지 않는다.
2) 공유 링크: 독자가 공유한 링크에는 utm_source=share 가 붙고, 유입 채널이 '직접 접속'과
   섞이지 않는다('링크 공유'로 따로 센다).
3) 가입 복귀: 글에서 가입하면 next 로 그 글로 돌아온다(사이트 안 주소만 허용).
4) 채널 전환: 어드민 방문자 화면이 채널별 가입률·7일 재방문율·Pro/문의 신호를 계산한다.

실행:
    python3 -m pytest tests/test_round2_upgrade.py -q
"""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import collector
import config
import db
import server
import thumbnail

VERIFIED = "2026-12-05T22:00:00+09:00"


def _post(**extra) -> dict:
    base = dict(
        title="서울전자통신 주요사항보고서(유상증자결정)",
        category="kr-stock",
        source_name="금감원 DART",
        source_grade="1차 공식",
        source_url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261204900746",
        source_hash="hash-round2-" + str(time.time_ns()),
        verified_at=VERIFIED,
        summary_lines=[
            "서울전자통신이 2026-12-04 18:17 KST에 금융감독원 전자공시(DART)에 "
            "코스닥 「주요사항보고서(유상증자결정)」를 공시했습니다.",
            "신주 발행가액은 기준주가에서 10% 할인한 1,816원으로 정해졌습니다.",
            "영향 자산: 서울전자통신 · 국내주식 · 코스닥",
        ],
        market_impact="신주 발행으로 기존 주주 지분이 희석됩니다.",
        tags=["서울전자통신"],
        published_at=config.iso_kst(config.now_kst()),
        importance="A",
        conclusion="서울전자통신이 2026-12-04 18:17 KST에 금융감독원 전자공시(DART)에 "
                   "코스닥 「주요사항보고서(유상증자결정)」를 공시했습니다.",
        key_numbers=["증자전 발행주식총수 (주) 보통주식 (주) 13,917,769 기타주식 (주)"],
        affected_assets=["서울전자통신"],
        created_at=VERIFIED,
        status="published",
        card=None,
        image_path="/images/posts/9000.png",
    )
    base.update(extra)
    return base


class ShareCardTextTest(unittest.TestCase):
    """카드에 그릴 문장 고르기 — 접수 안내·표 껍데기는 결론·수치가 아니다."""

    def test_card_one_line_wins(self) -> None:
        post = _post(card={"one_line": "서울전자통신, 신주 8,094,713주 발행 (희석 58.16%)"})
        self.assertIn("8,094,713주", thumbnail._conclusion_line(post))

    def test_receipt_line_is_not_used_as_conclusion(self) -> None:
        post = _post()
        picked = thumbnail._conclusion_line(post)
        self.assertNotIn("공시했습니다", picked)
        self.assertIn("10%", picked)

    def test_table_header_is_not_a_number_line(self) -> None:
        post = _post()
        self.assertEqual(thumbnail._number_lines(post), [])

    def test_card_numbers_become_fact_lines(self) -> None:
        post = _post(card={
            "one_line": "서울전자통신, 신주 8,094,713주 발행",
            "numbers": [
                {"label": "신주 발행 수", "actual": 8094713, "display": "8,094,713주",
                 "unit": "주", "derived": "희석 58.16%"},
                {"label": "발행가액", "actual": 1816, "display": "1,816원", "unit": "원",
                 "derived": "기준주가 대비 -10.0%"},
                {"label": "세 번째", "actual": 1, "display": "1건", "unit": "건"},
            ],
        })
        lines = thumbnail._number_lines(post)
        self.assertEqual(len(lines), 2)
        self.assertIn("8,094,713주", lines[0])
        self.assertIn("희석 58.16%", lines[0])
        self.assertIn("1,816원", lines[1])
        # display 에 단위가 들어 있으면 unit 을 한 번 더 붙이지 않는다(1,816원원 금지).
        self.assertNotIn("원원", " ".join(lines))


class ShareCardRenderTest(unittest.TestCase):
    """실제 PNG 를 그려 크기·신선도 지문을 확인한다."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._image_dir = config.IMAGE_DIR
        self._data = config.DATA_DIR
        self._db = config.DB_PATH
        config.IMAGE_DIR = Path(self.tmp.name) / "images"
        config.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
        config.DATA_DIR = Path(self.tmp.name)
        config.DB_PATH = Path(self.tmp.name) / "test.db"
        db.init_db()

    def tearDown(self) -> None:
        config.IMAGE_DIR = self._image_dir
        config.DATA_DIR = self._data
        config.DB_PATH = self._db

    def test_render_is_1200x630(self) -> None:
        post = _post(id=9001, card={"one_line": "서울전자통신, 신주 8,094,713주 발행"})
        path = thumbnail.render(post)
        self.assertEqual(thumbnail.size_of(path), (1200, 630))

    def test_digest_changes_when_text_changes(self) -> None:
        before = _post(id=9002)
        after = dict(before, title="서울전자통신 주요사항보고서(유상증자결정) — 정정")
        self.assertNotEqual(collector.share_card_digest(before), collector.share_card_digest(after))

    def test_refresh_only_redraws_changed_cards(self) -> None:
        conn = db.connect()
        post_id, created = db.insert_post(conn, _post())
        self.assertTrue(created)
        state = Path(self.tmp.name) / "share_cards_state.json"
        first = collector.refresh_share_cards(conn, limit=5, days=30, state_path=state)
        self.assertEqual(first["refreshed"], 1)
        again = collector.refresh_share_cards(conn, limit=5, days=30, state_path=state)
        self.assertEqual(again["refreshed"], 0)
        self.assertEqual(again["skipped"], 1)
        # 제목이 바뀌면(급변 단계 갱신·정정) 다음 실행이 그 카드만 다시 그린다.
        conn.execute("UPDATE posts SET title = ? WHERE id = ?",
                     ("서울전자통신 주요사항보고서(유상증자결정) — 정정", int(post_id)))
        conn.commit()
        third = collector.refresh_share_cards(conn, limit=5, days=30, state_path=state)
        self.assertEqual(third["refreshed"], 1)
        conn.close()

    def test_refresh_share_card_single_post(self) -> None:
        conn = db.connect()
        post_id, created = db.insert_post(conn, _post())
        self.assertTrue(created)
        self.assertTrue(collector.refresh_share_card(conn, int(post_id)))
        self.assertTrue((config.IMAGE_DIR / f"{post_id}.png").exists())
        conn.close()


class ShareAttributionTest(unittest.TestCase):
    def test_share_utm_is_its_own_channel(self) -> None:
        self.assertEqual(db.classify_source("", "share"), "링크 공유")
        self.assertEqual(db.classify_source("", "share_x"), "링크 공유")
        # 레퍼러가 있으면 그 채널이 우선한다(텔레그램에서 열면 텔레그램).
        self.assertEqual(db.classify_source("https://t.me/Clare_PerpDEX", "share"), "텔레그램")

    def test_pages_carry_share_utm_and_links(self) -> None:
        index = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        post = (config.PUBLIC_DIR / "post.html").read_text(encoding="utf-8")
        self.assertIn('u.searchParams.set("utm_source", "share")', index)
        self.assertIn('u.searchParams.set("utm_source", "share")', post)
        self.assertIn("t.me/share/url", post)
        self.assertIn("twitter.com/intent/tweet", post)


class SitemapTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._db = config.DB_PATH
        self._image_dir = config.IMAGE_DIR
        config.DB_PATH = Path(self.tmp.name) / "test.db"
        config.IMAGE_DIR = Path(self.tmp.name) / "images"
        db.init_db()

    def tearDown(self) -> None:
        config.DB_PATH = self._db
        config.IMAGE_DIR = self._image_dir

    def test_sitemap_goes_beyond_200_posts_and_lists_images(self) -> None:
        conn = db.connect()
        for i in range(230):
            db.insert_post(conn, _post(title=f"속보 {i}", source_hash=f"sitemap-{i}-{time.time_ns()}"))
        conn.close()
        xml = server.build_sitemap(base="https://www.claredex.com")
        # v96 — 기본 4개(/, signup, calculator, briefing) + 공시 허브 7개(/disclosure + 6유형)
        self.assertEqual(xml.count("<loc>"), 4 + 7 + 230)
        for slug in ("rights", "contract", "buyback", "earnings", "control", "risk"):
            self.assertIn(f"https://www.claredex.com/disclosure/{slug}</loc>", xml)
        self.assertIn("sitemap-image/1.1", xml)
        self.assertIn("<image:loc>", xml)


class SignupReturnTest(unittest.TestCase):
    def test_post_page_links_carry_next(self) -> None:
        post = (config.PUBLIC_DIR / "post.html").read_text(encoding="utf-8")
        self.assertIn('searchParams.set("next", here)', post)

    def test_signup_has_return_button_and_only_internal_next(self) -> None:
        signup = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        self.assertIn('id="returnToPost"', signup)
        self.assertIn('raw.startsWith("/")', signup)
        self.assertIn('raw.startsWith("//")', signup)

    def test_detail_cta_carries_next(self) -> None:
        index = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('function nextParam(post)', index)
        self.assertIn('"/p/" + post.id', index)


class ChannelAnalyticsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._db = config.DB_PATH
        config.DB_PATH = Path(self.tmp.name) / "test.db"
        db.init_db()

    def tearDown(self) -> None:
        config.DB_PATH = self._db

    def test_analytics_reports_revisit_and_interest_without_data(self) -> None:
        conn = db.connect()
        data = db.visitor_analytics(conn, days=14)
        self.assertIn("revisit", data)
        self.assertEqual(data["revisit"]["rate"], 0.0)
        self.assertIn("interest", data)
        self.assertEqual(data["interest"]["pro_waitlist"], 0)
        self.assertEqual(data["sources"], [])
        conn.close()

    def test_analytics_counts_returning_visitor_and_channel_rate(self) -> None:
        conn = db.connect()
        today = config.now_kst().date().isoformat()
        yesterday = (config.now_kst().date() - __import__("datetime").timedelta(days=1)).isoformat()
        rows = [
            # 같은 사람이 이틀에 걸쳐 두 세션 → 재방문 1명
            dict(visitor_id="v001", session_id="s001", utm="share", when=yesterday + "T10:00:00+09:00"),
            dict(visitor_id="v001", session_id="s002", utm="share", when=today + "T10:00:00+09:00"),
            # 한 번만 온 사람 → 재방문 아님
            dict(visitor_id="v002", session_id="s003", utm="", when=today + "T11:00:00+09:00"),
        ]
        for row in rows:
            db.record_visitor_event(
                conn, visitor_id=row["visitor_id"], session_id=row["session_id"],
                stage="landing", path="/", utm_source=row["utm"], when=row["when"])
        data = db.visitor_analytics(conn, days=14)
        self.assertEqual(data["revisit"]["visitors"], 2)
        self.assertEqual(data["revisit"]["returning"], 1)
        self.assertEqual(data["revisit"]["rate"], 50.0)
        share = [s for s in data["sources"] if s["channel"] == "링크 공유"][0]
        self.assertEqual(share["revisit_rate_7d"], 100.0)
        self.assertEqual(share["visitors_7d"], 1)
        self.assertIn("conversion", share)
        conn.close()


class AdminPayloadShapeTest(unittest.TestCase):
    def test_admin_console_renders_channel_table(self) -> None:
        console = (config.PUBLIC_DIR / "admin" / "console.html").read_text(encoding="utf-8")
        app = (config.PUBLIC_DIR / "admin" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="channelRows"', console)
        self.assertIn("채널별 가입률 · 7일 재방문", console)
        self.assertIn("function renderChannelTable", app)
        self.assertIn("revisit_rate_7d", app)


if __name__ == "__main__":
    unittest.main()

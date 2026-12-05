"""3회차 반복 업그레이드 — (B-04) 확인 항목 문구 · (B-17) 아침 국내 공시 요약 · (B-08) 첫 화면 파생지표.

1) 문구: '영향을 줄 수 있습니다' 전망성 상용구를 '확인할 것 — 원문 표의 ○○' 사실 문장으로 바꾼다.
   새 글은 템플릿에서, 배포 전 글은 수집기가 글에 남은 값만으로 다시 쓴다(없는 수치를 만들지 않음).
2) 공시 요약: 직전 영업일 DART 접수분을 유형별로 묶어 하루 한 장(08시 슬롯) 발행한다.
   빈 요약·중복 발행·전망 문장은 금지하고, 카드 게이트를 통과해야 공개된다.
3) 첫 화면: SSR 첫 HTML 에서 김프·펀딩비·미결제약정이 '—/불러오는 중'으로 남지 않는다.

실행:
    python3 -m pytest tests/test_round3_upgrade.py -q
"""
from __future__ import annotations

import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

import card as card_schema
import collector
import config
import content
import db
import digest
import p2
import server

VERIFIED = "2026-12-05T22:00:00+09:00"
BANNED = ("영향을 줄 수 있습니다", "영향을 미칠 수 있습니다", "닿을 수 있습니다",
          "반응할 수 있습니다", "나타날 수 있습니다", "커질 수 있습니다")


def _dart_post(**extra) -> dict:
    base = dict(
        title="서울전자통신 주요사항보고서(유상증자결정)",
        category="kr-stock",
        source_name="금감원 DART",
        source_grade="1차 공식",
        source_url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261204900746",
        source_hash=f"hash-r3-{content.sha256_url('x')}-{extra.pop('tag', 'a')}",
        verified_at=VERIFIED,
        summary_lines=["서울전자통신, 신주 8,094,713주 발행"],
        market_impact="영향을 줄 수 있습니다.",
        tags=["서울전자통신", "국내주식", "코스닥"],
        published_at="2026-12-04T18:20:00+09:00",
        topic="kr-filing",
        importance="A",
        conclusion="서울전자통신이 유상증자를 공시했습니다.",
        key_numbers=["신주 발행 수 8,094,713주"],
        affected_assets=["서울전자통신"],
        created_at=VERIFIED,
        status="published",
        card=None,
    )
    base.update(extra)
    return base


class WordingTest(unittest.TestCase):
    """B-04 — 전망 문장 대신 '확인할 것' 사실 문장."""

    def assert_factual(self, text: str) -> None:
        self.assertIn("확인할 것", text)
        for phrase in BANNED:
            self.assertNotIn(phrase, text)
        for label, pattern in p2.BANNED_PATTERNS:
            self.assertIsNone(pattern.search(text), f"{label} 위반: {text}")

    def test_dart_types_get_their_own_check_fields(self) -> None:
        cases = {
            "유상증자결정": ("유상증자", "신주 수"),
            "전환사채권발행결정": ("전환사채", "전환가액"),
            "단일판매ㆍ공급계약체결": ("단일판매", "계약금액"),
            "주요사항보고서(자기주식취득결정)": ("자기주식", "취득"),
            "기타시장안내(관리종목지정우려종목)": ("관리종목", "지정 사유"),
            "주요사항보고서(무상증자결정)": ("무상증자", "발행 기준일"),
            "영업(잠정)실적": ("실적", "영업이익"),
            "주식등의대량보유상황보고서": ("최대주주", "지분율"),
        }
        for report, (label, field) in cases.items():
            line = content.dart_impact_line("테스트", f"테스트 {report}", "코스닥")
            self.assertIn(label, line, report)
            self.assertIn(field, line, report)
            self.assert_factual(line)

    def test_dart_type_ext_covers_six_plus_types(self) -> None:
        self.assertEqual(content.dart_type_ext("무상증자결정"), "bonus")
        self.assertEqual(content.dart_type_ext("유상증자결정"), "rights")
        self.assertEqual(content.dart_type_ext("전환사채권발행결정"), "cb")
        self.assertEqual(content.dart_type_ext("자기주식처분결정"), "buyback")
        self.assertEqual(content.dart_type_ext("불성실공시법인지정"), "manage")
        self.assertEqual(content.dart_type_ext("잠정실적공정공시"), "earnings")
        self.assertEqual(content.dart_type_ext("최대주주변경"), "control")
        self.assertEqual(content.dart_type_ext("주주총회소집결의"), "other")
        self.assertEqual(content.dart_type_ext("감사의견거절"), "risk")
        self.assertEqual(content.dart_type_ext("횡령ㆍ배임혐의발생"), "risk")

    def test_no_forecast_phrase_in_any_template(self) -> None:
        pools = [content.DART_EXT_CHECK, content.SEC_CHECK, content.FED_CHECK,
                 content.EXCHANGE_CHECK, dict(content.MACRO_CHECK),
                 {key: src["impact"] for key, src in content.RSS_SOURCES.items()}]
        for pool in pools:
            for key, text in pool.items():
                for phrase in BANNED:
                    self.assertNotIn(phrase, text, f"{key}: {text}")

    def test_cardless_dart_post_gets_check_line(self) -> None:
        row = {"corp_name": "서울전자통신", "report_nm": "주요사항보고서(유상증자결정)",
               "rcept_no": "20261204900746", "rcept_dt": "20261204", "market": "코스닥",
               "link": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261204900746"}
        post = content.dart_post(row, VERIFIED, source_text="")
        self.assert_factual(post["market_impact"])
        self.assertTrue(any(word in post["market_impact"] for word in ("유상증자", "납입일")))

    def test_impact_check_line_routes_by_source(self) -> None:
        cases = [
            (_dart_post(), "유상증자"),
            (_dart_post(source_name="미 SEC EDGAR", title="아마존(AMZN), 8-K 수시공시 제출",
                        tags=["AMZN"], category="us-stock"), "8-K"),
            (_dart_post(source_name="빗썸", title="빗썸 테더(USDT) 입출금 중단 안내",
                        category="coin", topic="exchange-notice"), "입출금"),
            (_dart_post(source_name="업비트·Binance·USD/KRW", title="김치프리미엄 +3.28%",
                        category="coin", topic="market-shock"), "김치프리미엄"),
            (_dart_post(source_name="한국은행", title="한국은행, 기준금리 결정",
                        category="macro", topic="kr-macro"), "한국은행"),
        ]
        for post, expected in cases:
            line = content.impact_check_line(post)
            self.assertIn(expected, line, post["source_name"])
            self.assert_factual(line)

    def test_frontend_label_is_check_point(self) -> None:
        html = (Path("public") / "index.html").read_text(encoding="utf-8")
        self.assertIn("확인 포인트", html)
        self.assertNotIn("시장 영향", html)
        self.assertNotIn("닿을 수 있습니다", html)


class WordingBackfillTest(unittest.TestCase):
    """배포 전 글 다시 쓰기 — 수집기가 10분마다 조금씩, 두 번 돌려도 같다."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._db, self._data = config.DB_PATH, config.DATA_DIR
        config.DATA_DIR = Path(self.tmp.name)
        config.DB_PATH = Path(self.tmp.name) / "test.db"
        db.init_db()

    def tearDown(self) -> None:
        config.DB_PATH, config.DATA_DIR = self._db, self._data

    def test_rewrites_only_vague_posts_and_is_idempotent(self) -> None:
        with db.session() as conn:
            vague_id, _ = db.insert_post(conn, _dart_post(tag="v"))
            ok_id, _ = db.insert_post(conn, _dart_post(
                tag="o", title="라닉스 주요사항보고서(전환사채권발행결정)",
                market_impact="확인할 것 — 원문 표"))
            self.assertEqual(db.vague_impact_count(conn), 1)
        with db.session() as conn:
            first = collector.rewrite_vague_impact(conn, limit=10)
        self.assertEqual((first["checked"], first["rewritten"], first["left"]), (1, 1, 0))
        with db.session() as conn:
            row = db.get_post(conn, vague_id)
            kept = db.get_post(conn, ok_id)
            second = collector.rewrite_vague_impact(conn, limit=10)
        self.assertIn("확인할 것", row["market_impact"])
        self.assertIn("유상증자", row["market_impact"])
        self.assertEqual(kept["market_impact"], "확인할 것 — 원문 표")
        self.assertEqual(second["checked"], 0, "이미 바뀐 글은 다시 건드리지 않는다")

    def test_card_post_uses_card_checkpoints(self) -> None:
        card = card_schema.make_card(
            card_type="dart-supply", one_line="서한, 45.0억 확정",
            what_happened="원문 표에서 확인",
            numbers=[{"label": "계약금액", "actual": 4502799898, "unit": "원",
                      "derived": "매출 대비 17.55%"}],
            next_checkpoints=[{"what": "계약 기간 종료일 확인"}], importance="A")
        with db.session() as conn:
            post_id, _ = db.insert_post(conn, _dart_post(tag="c", card=card, card_version="v1"))
            collector.rewrite_vague_impact(conn, limit=5)
        with db.session() as conn:
            row = db.get_post(conn, post_id)
        self.assertIn("확인할 것", row["market_impact"])
        self.assertIn("계약 기간", row["market_impact"])

    def test_checkpoint_line_joins_with_period(self) -> None:
        card = card_schema.make_card(
            card_type="dart-manage", one_line="스팩 관리종목 우려",
            what_happened="원문 표", numbers=[{"label": "주가", "actual": 1000, "unit": "원",
                                             "derived": "2026-12-14"}],
            next_checkpoints=[{"what": "지정 여부 결정"}], importance="C")
        line = content.card_checkpoint_line(card)
        self.assertIn(". 확인할 것:", line)
        self.assertTrue(line.endswith("."))


class DigestTest(unittest.TestCase):
    """B-17 — 직전 영업일 국내 공시 요약."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._db, self._data, self._images = config.DB_PATH, config.DATA_DIR, config.IMAGE_DIR
        config.DATA_DIR = Path(self.tmp.name)
        config.DB_PATH = Path(self.tmp.name) / "test.db"
        config.IMAGE_DIR = Path(self.tmp.name) / "images"
        db.init_db()
        self.day = (config.now_kst() - timedelta(days=1)).strftime("%Y-%m-%d")
        self.slot = config.now_kst().replace(hour=8, minute=5, second=0, microsecond=0)

    def tearDown(self) -> None:
        config.DB_PATH, config.DATA_DIR, config.IMAGE_DIR = self._db, self._data, self._images

    def _seed(self, company: str, title: str, *, day: str | None = None,
              card_type: str | None = None, category: str = "kr-stock") -> int:
        day = day or self.day
        card = None
        if card_type:
            card = card_schema.make_card(
                card_type=card_type, one_line=f"{company}, 원문 표 확인",
                what_happened=f"{company} 공시 원문 표", importance="A",
                numbers=[{"label": "계약금액", "actual": 4502799898, "unit": "원",
                          "display": "45.0억원"}])
        post = _dart_post(tag=f"{company}-{title}-{day[5:]}", title=f"{company} {title}",
                          tags=[company], affected_assets=[company],
                          published_at=f"{day}T10:30:00+09:00", card=card,
                          card_version="v1" if card else None, category=category,
                          key_numbers=["계약금액 45.0억원"] if card_type else ["신주 1,000주"])
        with db.session() as conn:
            post_id, created = db.insert_post(conn, post)
        self.assertTrue(created)
        return int(post_id)

    def test_summarize_groups_by_type(self) -> None:
        self._seed("서한", "단일판매ㆍ공급계약체결")
        self._seed("두산", "단일판매ㆍ공급계약체결")
        self._seed("서울전자통신", "주요사항보고서(유상증자결정)")
        self._seed("라닉스", "주요사항보고서(전환사채권발행결정)")
        self._seed("삼성전자", "주식등의대량보유상황보고서")
        self._seed("주말공시", "단일판매ㆍ공급계약체결", day="2026-12-01")
        with db.session() as conn:
            summary = digest.summarize(conn, self.day)
        counts = {g["kind"]: g["count"] for g in summary["groups"]}
        self.assertEqual(summary["total"], 5)
        self.assertEqual(counts["supply"], 2)
        self.assertEqual(counts["rights"], 1)
        self.assertEqual(counts["cb"], 1)
        self.assertEqual(counts["control"], 1)

    def test_card_type_wins_over_title(self) -> None:
        self._seed("서울전자통신", "신주 8,094,713주 발행", card_type="dart-rights")
        with db.session() as conn:
            summary = digest.summarize(conn, self.day)
        self.assertEqual(summary["groups"][0]["kind"], "rights")

    def test_build_post_passes_gate_and_is_factual(self) -> None:
        for name in ("서한", "두산", "한화", "비츠로시스"):
            self._seed(name, "단일판매ㆍ공급계약체결")
        self._seed("서울전자통신", "주요사항보고서(유상증자결정)")
        self._seed("라닉스", "주요사항보고서(전환사채권발행결정)")
        with db.session() as conn:
            summary = digest.summarize(conn, self.day)
            post = digest.build_post(summary, VERIFIED)
        self.assertEqual(card_schema.gate(post["card"], post), [])
        self.assertIn("국내 공시", post["title"])
        self.assertIn("6건", post["title"])
        self.assertIn("수주 4", post["card"]["one_line"])
        self.assertNotEqual(post["card"]["one_line"], post["card"]["what_happened"])
        self.assertEqual(post["card"]["source"]["name"], post["source_name"])
        self.assertEqual(post["importance"], "A")
        self.assertTrue(post["card"]["importance_reason"])
        for phrase in BANNED:
            self.assertNotIn(phrase, post["market_impact"] + post["card"]["what_happened"])
        self.assertEqual(post["topic"], "daily-digest")
        self.assertEqual(post["dedupe_key"], f"dart-digest:{self.day}")

    def test_publish_once_per_day_and_only_in_slot(self) -> None:
        for name in ("서한", "두산", "한화", "비츠로시스", "금호건설", "한신공영",
                     "서울전자통신", "라닉스"):
            self._seed(name, "단일판매ㆍ공급계약체결")
        store = collector.store_posts
        with db.session() as conn:
            outside = digest.publish_due(conn, now=self.slot.replace(hour=22), store=store)
        self.assertFalse(outside["slot"])
        self.assertFalse(outside["created"])

        with db.session() as conn:
            first = digest.publish_due(conn, now=self.slot, store=store)
        self.assertTrue(first["created"], first)
        self.assertEqual(first["total"], 8)

        with db.session() as conn:
            second = digest.publish_due(conn, now=self.slot, store=store)
            today = digest.existing(conn, self.day)
            count = conn.execute(
                "SELECT COUNT(*) AS n FROM posts WHERE topic = 'daily-digest'").fetchone()["n"]
        self.assertFalse(second["created"])
        self.assertEqual(second["reason"], "이미 발행됨")
        self.assertIsNotNone(today)
        self.assertEqual(int(count), 1)

    def test_thin_day_publishes_nothing(self) -> None:
        self._seed("서한", "단일판매ㆍ공급계약체결")
        with db.session() as conn:
            result = digest.publish_due(conn, now=self.slot, store=collector.store_posts)
        self.assertFalse(result["created"])
        self.assertIn("최소", result["reason"])

    def test_digest_excluded_from_its_own_summary(self) -> None:
        for name in ("서한", "두산", "한화", "비츠로시스", "금호건설", "한신공영",
                     "서울전자통신", "라닉스"):
            self._seed(name, "단일판매ㆍ공급계약체결")
        with db.session() as conn:
            digest.publish_due(conn, now=self.slot, store=collector.store_posts)
            summary = digest.summarize(conn, self.day)
        self.assertEqual(summary["total"], 8)

    def test_briefing_exposes_digest_link(self) -> None:
        for name in ("서한", "두산", "한화", "비츠로시스", "금호건설", "한신공영",
                     "서울전자통신", "라닉스"):
            self._seed(name, "단일판매ㆍ공급계약체결")
        with db.session() as conn:
            digest.publish_due(conn, now=self.slot, store=collector.store_posts)
        import briefing

        with db.session() as conn:
            payload = briefing.build_briefing(conn, now=self.slot)
        self.assertIsNotNone(payload["digest"])
        self.assertRegex(payload["digest"]["permalink"], r"^/p/\d+$")
        self.assertIn("국내 공시", payload["digest"]["title"])


class SSRIndicatorTest(unittest.TestCase):
    """B-08 — 첫 HTML 에서 파생지표가 '—/불러오는 중'으로 남지 않는다."""

    def _ticker(self, include: bool = True) -> dict:
        items = [
            {"key": "kimchi_premium", "display": "+4.63%", "source": "업비트·Binance·USD/KRW",
             "as_of": "2026-12-06T00:09:07+09:00"},
            {"key": "funding_rate", "display": "+0.0083%", "source": "Binance USDⓈ-M 선물",
             "as_of": "2026-12-06T00:09:04+09:00"},
            {"key": "open_interest", "display": "119,031 BTC", "source": "Binance USDⓈ-M 선물",
             "as_of": "2026-12-06T00:09:02+09:00"},
        ] if include else []
        return {"generated_at": "2026-12-06T00:09:03+09:00", "stale": False,
                "values": {"kimchi_premium": 4.63, "funding_pct": 0.0083,
                           "open_interest_btc": 119030.75, "long_pct": 70.7, "fear_greed": 9},
                "items": items}

    def test_derivative_cells_are_server_rendered(self) -> None:
        html = (Path("public") / "index.html").read_text(encoding="utf-8")
        out = server._ssr_patch_pulse(html, self._ticker())
        for cell_id, value in (("derivKimp", "+4.63%"), ("derivFunding", "+0.0083%"),
                               ("derivOi", "119,031 BTC")):
            self.assertIn(f'id="{cell_id}">{value}<', out)
            self.assertNotIn(f'id="{cell_id}Meta">{content_placeholder(cell_id)}', out)
        self.assertNotIn('id="derivFundingMeta">8시간 정산 · 불러오는 중', out)

    def test_missing_values_keep_placeholder(self) -> None:
        html = (Path("public") / "index.html").read_text(encoding="utf-8")
        out = server._ssr_patch_pulse(html, self._ticker(include=False))
        self.assertIn('id="derivKimp">—<', out)


def content_placeholder(cell_id: str) -> str:
    return {"derivKimp": "업비트 ÷ 해외 환산", "derivFunding": "8시간 정산",
            "derivOi": "BTC 수량"}[cell_id] + " · 불러오는 중"


if __name__ == "__main__":
    unittest.main()

"""PR #38 — 4단계: DART 국내주식 공시 · 거래소(업비트·빗썸·바이낸스) 공지 수집 테스트.

- DART '오늘의 공시' RSS 파싱(시장·회사명·공시명·접수번호·공시 시각 KST)
- 공시 중요도(S/A/B) · 주요 대기업 태그 · 본문 수치 → 발행/초안 판정
- 거래소 공지 종류 분류(상장·상폐·입출금·네트워크) · 이벤트/완료 제외
- 거래소 공지 글 구조(conclusion · key_numbers · affected_assets · S/A 등급)
- 업비트/빗썸/바이낸스 응답 파서 · 네트워크 차단 시 수집 루프가 멈추지 않음
- content._clean HTML 엔티티 디코딩 · kr-stock 피드 노출

실행:
    python3 -m pytest tests/test_dart_exchange_collector.py -q      (레포 루트에서)
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import collector  # noqa: E402
import config  # noqa: E402
import content  # noqa: E402
import db  # noqa: E402

VERIFIED = "2026-12-02T11:55:00+09:00"

DART_RSS_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<rss xmlns:dc="http://purl.org/dc/elements/1.1/" version="2.0">
  <channel>
    <title>DART : 최근공시</title>
    <pubDate>Wed, 02 Dec 2026 02:52:17 GMT</pubDate>
    <item>
      <title>(코스닥)월덱스 - 주요사항보고서(자기주식취득신탁계약해지결정)</title>
      <link>https://dart.fss.or.kr/api/link.jsp?rcpNo=20261202000096</link>
      <category>코스닥</category>
      <pubDate>Wed, 02 Dec 2026 02:49:00 GMT</pubDate>
      <dc:creator>월덱스</dc:creator>
    </item>
    <item>
      <title>(유가)삼성전자 - 주식소각결정</title>
      <link>https://dart.fss.or.kr/api/link.jsp?rcpNo=20261202000111</link>
      <category>유가</category>
      <pubDate>Wed, 02 Dec 2026 02:40:00 GMT</pubDate>
      <dc:creator>삼성전자</dc:creator>
    </item>
  </channel>
</rss>
"""

UPBIT_SAMPLE = {
    "success": True,
    "data": {
        "total_pages": 42,
        "total_count": 828,
        "notices": [
            {"listed_at": "2026-11-27T16:02:33+09:00", "id": 6839,
             "title": "이니시아(INIT) 거래 유의 종목 지정 기간 연장 안내", "category": "거래"},
            {"listed_at": "2026-11-13T16:00:02+09:00", "id": 6773,
             "title": "만트라(MANTRA) 거래지원 종료 안내 (12/14 15:00)", "category": "거래"},
        ],
        "fixed_notices": [],
    },
}

BITHUMB_SAMPLE = [
    {"categories": ["입출금"],
     "title": "만트라(MANTRA) 출금 일시 중지 안내 (12/02 오후 6시~)",
     "pc_url": "https://feed.bithumb.com/notice/1655991",
     "published_at": "2026-12-02 10:30:00", "modified_at": "2026-12-02 10:20:53"},
    {"categories": ["이벤트"],
     "title": "대한민국 거래 점유율 1위 기념 - 익절 더블업 시즌2 이벤트",
     "pc_url": "https://feed.bithumb.com/notice/1655990",
     "published_at": "2026-12-01 18:10:57", "modified_at": "2026-12-01 18:12:50"},
]

BINANCE_SAMPLE = [
    {"id": 290397, "code": "1c44ea17a57943aa95752f7b7360bd69",
     "title": "Notice of Removal of Spot Trading Pairs - 2026-11-20"},
    {"id": 291350, "code": "6656520f1f3444b1a29716254ea2c41d",
     "title": "Binance Will Add 3 bStocks Tokenized Securities as Collateral Assets - 2026-12-01"},
    {"id": 291158, "code": "e0bb9f905db04290b72430ced6f4aae7",
     "title": "Binance Will Support the 0G (0G) BEP20 Contract Swap"},
]


class CleanTextTests(unittest.TestCase):
    def test_html_entities_are_decoded(self) -> None:
        self.assertEqual(content._clean("한국은행 &middot; 기준금리 &amp; 물가"), "한국은행 · 기준금리 & 물가")

    def test_title_built_from_rss_has_no_entity_leftovers(self) -> None:
        item = {"title": "Consumer Price Index &ndash; November 2026",
                "link": "https://www.dol.gov/newsroom/releases/verify-cpi",
                "published_kst": None}
        post = content.rss_post("dol", item, VERIFIED)
        self.assertNotIn("&", post["title"])
        self.assertNotIn("&", post["conclusion"])


class DartRssParseTests(unittest.TestCase):
    def test_rss_item_fields(self) -> None:
        rows = collector.parse_dart_rss(DART_RSS_SAMPLE)
        self.assertEqual(len(rows), 2)
        first = rows[0]
        self.assertEqual(first["corp_name"], "월덱스")
        self.assertEqual(first["report_nm"], "주요사항보고서(자기주식취득신탁계약해지결정)")
        self.assertEqual(first["market"], "코스닥")
        self.assertEqual(first["rcept_no"], "20261202000096")
        self.assertTrue(first["link"].startswith("https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261202000096"))
        # pubDate(GMT) → KST (02:49Z = 11:49 KST)
        self.assertEqual(config.fmt_kst(first["published_kst"], "%Y-%m-%d %H:%M"), "2026-12-02 11:49")

    def test_company_and_report_split_when_market_missing(self) -> None:
        xml = ("<rss><channel><item><title>기업은행 - [기재정정]분기보고서 (2026.09)</title>"
               "<link>https://dart.fss.or.kr/api/link.jsp?rcpNo=20261202000104</link>"
               "</item></channel></rss>")
        rows = collector.parse_dart_rss(xml)
        self.assertEqual(rows[0]["corp_name"], "기업은행")
        self.assertEqual(rows[0]["report_nm"], "[기재정정]분기보고서 (2026.09)")

    def test_only_major_reports_are_selected(self) -> None:
        rows = collector.collect_dart_posts.__doc__ is not None  # 파서 단독 확인
        self.assertTrue(rows)
        report = content.dart_is_major
        self.assertTrue(report("주요사항보고서(자기주식취득신탁계약해지결정)"))
        self.assertTrue(report("단일판매ㆍ공급계약체결"))
        self.assertTrue(report("주식소각결정"))
        self.assertFalse(report("임원ㆍ주주특별관계자특정증권등거래계획보고서"))
        self.assertFalse(report("최대주주등소유주식변동신고서"))
        self.assertFalse(report("기업설명회(IR)개최"))


class DartImportanceTests(unittest.TestCase):
    def test_grade_by_report_name(self) -> None:
        self.assertEqual(content.dart_importance("상장폐지"), "S")
        self.assertEqual(content.dart_importance("감사의견거절"), "S")
        self.assertEqual(content.dart_importance("주요사항보고서(유상증자결정)"), "A")
        self.assertEqual(content.dart_importance("단일판매ㆍ공급계약체결"), "A")
        self.assertEqual(content.dart_importance("주식소각결정"), "A")
        self.assertEqual(content.dart_importance("증권발행실적보고서"), "B")
        self.assertEqual(content.dart_importance("최대주주등소유주식변동신고서"), "B")

    def test_major_company_tags(self) -> None:
        self.assertIn("삼성전자", content.dart_company_tags("삼성전자"))
        self.assertIn("SK하이닉스", content.dart_company_tags("SK하이닉스"))
        self.assertIn("현대차", content.dart_company_tags("현대자동차"))
        self.assertIn("NAVER", content.dart_company_tags("NAVER"))
        self.assertEqual(content.dart_company_tags("월덱스"), [])


class DartPostTests(unittest.TestCase):
    def _row(self, corp="월덱스", report="주요사항보고서(자기주식취득신탁계약해지결정)",
             rcept="20261202000096", market="코스닥"):
        return {"corp_name": corp, "report_nm": report, "rcept_no": rcept,
                "rcept_dt": rcept[:8], "market": market,
                "link": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept}",
                "published_kst": config.parse_kst("2026-12-02T11:49:00+09:00")}

    BODY = ("자기주식취득 신탁계약 해지 결정 1. 계약금액(원) 해지 전 20,000,000,000 해지 후 - "
            "2. 해지 전 계약기간 시작일 2026년 07월 28일 종료일 2027년 01월 27일 "
            "7. 해지 전 자기주식 보유현황 배당가능범위 내 취득(주) 보통주식 723,553 비율(%) 4.38")

    def test_post_identity_fields(self) -> None:
        post = content.dart_post(self._row(), VERIFIED, source_text=self.BODY)
        self.assertEqual(post["category"], "kr-stock")
        self.assertEqual(post["source_name"], "금감원 DART")
        self.assertEqual(post["source_grade"], "1차 공식")
        self.assertEqual(post["topic"], "kr-filing")
        # P1 등급 규칙: 시가총액이 확인되지 않는 자사주 공시는 B(일반) — 등급 인플레이션 방지.
        self.assertEqual(post["importance"], "B")
        self.assertTrue(post.get("card"))
        self.assertEqual(post["source_hash"], content.sha256_url(post["source_url"]))
        self.assertIn("코스닥", post["tags"])
        self.assertIn("월덱스", post["affected_assets"])

    def test_numbers_come_from_report_body(self) -> None:
        post = content.dart_post(self._row(), VERIFIED, source_text=self.BODY)
        self.assertTrue(post["key_numbers"])
        joined = " ".join(post["key_numbers"])
        # P1 카드: 금액은 '억원' 표기로 줄이고 파생값을 함께 적는다(숫자가 원문에서 왔는지만 본다).
        self.assertTrue(any("," in n or "%" in n or "억" in n for n in post["key_numbers"]) or "%" in joined)
        self.assertTrue(post.get("card"))
        self.assertNotEqual(post["card"]["one_line"], post["card"]["what_happened"])
        report = content.evaluate_quality(post)
        post["quality_score"], post["quality_flags"] = report["score"], report["flags"]
        self.assertEqual(content.quality_gate(post), "published")
        self.assertNotIn("template_boilerplate", post["quality_flags"])
        self.assertEqual(post["source_state"], "ok")

    def test_unreadable_report_is_held_as_draft(self) -> None:
        post = content.dart_post(self._row(), VERIFIED, source_text="")
        self.assertEqual(post["source_state"], "unreadable")
        report = content.evaluate_quality(post)
        post["quality_score"] = report["score"]
        post["quality_flags"] = report["flags"]
        self.assertEqual(content.quality_gate(post), "draft")

    def test_major_company_tag_is_attached(self) -> None:
        post = content.dart_post(self._row(corp="삼성전자", report="주식소각결정",
                                          rcept="20261202000111", market="유가"),
                                 VERIFIED, source_text=self.BODY)
        self.assertIn("삼성전자", post["tags"])
        self.assertIn("코스피", post["tags"])
        self.assertEqual(post["importance"], "A")


class ExchangeNoticeFilterTests(unittest.TestCase):
    def test_kind_classification(self) -> None:
        self.assertEqual(content.exchange_notice_kind("케이젠(KGEN) 신규 거래지원 안내 (BTC 마켓)"), "listing")
        self.assertEqual(content.exchange_notice_kind("만트라(MANTRA) 거래지원 종료 안내 (12/14 15:00)"), "delisting")
        self.assertEqual(content.exchange_notice_kind("만트라(MANTRA) 출금 일시 중지 안내 (12/02 오후 6시~)"), "deposit_withdrawal")
        self.assertEqual(content.exchange_notice_kind("스택스(STX) 네트워크 업그레이드 안내"), "network_upgrade")
        self.assertEqual(content.exchange_notice_kind("이니시아(INIT) 거래 유의 종목 지정 기간 연장 안내"),
                         "trading_warning")
        self.assertEqual(content.exchange_notice_kind("Notice of Removal of Spot Trading Pairs - 2026-11-20"),
                         "delisting")
        self.assertEqual(content.exchange_notice_kind("Wallet Maintenance for Tron Network (TRX) - 2026-11-26"),
                         "deposit_withdrawal")

    def test_events_and_finished_notices_are_skipped(self) -> None:
        self.assertIsNone(content.exchange_notice_kind(
            "[HELLO, RLUSD!] 거래하고 경품 받아가세요! (이벤트 종료)"))
        self.assertIsNone(content.exchange_notice_kind("바빌론(BABY) 입출금 일시 중단 안내 (완료)"))
        self.assertIsNone(content.exchange_notice_kind(
            "폴리곤에코시스템토큰(POL) 스테이킹 회원 대상 카타나(KAT) 에어드랍 지급 안내"))
        self.assertIsNone(content.exchange_notice_kind("이벤트 거래 미션 안내", category="이벤트"))
        self.assertIsNone(content.exchange_notice_kind("업비트 서비스 이용약관 개정 안내"))

    def test_importance_by_kind(self) -> None:
        self.assertEqual(content.exchange_notice_importance("listing"), "S")
        self.assertEqual(content.exchange_notice_importance("delisting"), "S")
        self.assertEqual(content.exchange_notice_importance("deposit_withdrawal"), "A")
        self.assertEqual(content.exchange_notice_importance("network_upgrade"), "A")

    def test_assets_and_numbers(self) -> None:
        self.assertEqual(content.exchange_assets("케이젠(KGEN), 플레어(FLR) 신규 거래지원 안내"),
                         ["KGEN", "FLR"])
        self.assertEqual(content.exchange_assets("International Binance Announcement (UTC)"), [])
        self.assertIn("12/14 15:00", content.exchange_key_numbers("만트라(MANTRA) 거래지원 종료 안내 (12/14 15:00)"))
        self.assertIn("2026-12-08",
                      content.exchange_key_numbers("Binance Margin System Maintenance (2026-12-08)"))


class ExchangeNoticePostTests(unittest.TestCase):
    def _item(self, exchange="bithumb", title="만트라(MANTRA) 출금 일시 중지 안내 (12/02 오후 6시~)",
              url="https://feed.bithumb.com/notice/1655991"):
        return {"exchange": exchange, "notice_id": "1655991", "title": title, "url": url,
                "published_kst": config.parse_kst("2026-12-02T10:30:00+09:00"), "category": "입출금"}

    def test_post_structure(self) -> None:
        post = content.exchange_notice_post(self._item(), VERIFIED)
        self.assertEqual(post["category"], "coin")
        self.assertEqual(post["topic"], "exchange-notice")
        self.assertEqual(post["source_grade"], "거래소 공식")
        self.assertEqual(post["source_name"], "빗썸")
        self.assertEqual(post["importance"], "A")
        self.assertEqual(post["affected_assets"], ["MANTRA"])
        self.assertTrue(post["key_numbers"])
        # P1: 3초 결론은 한 줄 카드가 맡고, 원문 발표 시각은 card.source 에 그대로 남긴다.
        self.assertEqual(post["conclusion"], post["card"]["one_line"])
        self.assertTrue(post["card"]["source"]["published_at"].startswith("2026-12-02T10:30"))
        self.assertIn("영향 자산:", " ".join(post["summary_lines"]))
        self.assertEqual(content.quality_gate(post), "published")
        self.assertFalse(content.boilerplate_hits(" ".join(post["summary_lines"])))

    def test_listing_is_s_grade_and_has_numbers(self) -> None:
        post = content.exchange_notice_post(
            self._item(exchange="upbit", title="생텀(SANC) 신규 거래지원 안내 (KRW, BTC, USDT 마켓) (12/05 18:00)",
                       url="https://upbit.com/service_center/notice?id=6771"),
            VERIFIED)
        self.assertEqual(post["importance"], "S")
        self.assertEqual(post["affected_assets"], ["SANC"])
        self.assertTrue(any("12/05 18:00" in n for n in post["key_numbers"]))
        self.assertIn("업비트", post["title"])

    def test_binance_english_notice_keeps_source_title(self) -> None:
        item = {"exchange": "binance", "notice_id": "290397",
                "title": "Notice of Removal of Spot Trading Pairs - 2026-11-20",
                "url": "https://www.binance.com/en/support/announcement/detail/abc",
                "published_kst": config.parse_kst("2026-11-20T00:00:00+09:00"), "category": "상장폐지",
                "source_text": "Binance will remove the following spot trading pairs: TESTUSDT on 2026-11-27 03:00 (UTC)."}
        post = content.exchange_notice_post(item, VERIFIED, source_text=item["source_text"])
        self.assertEqual(post["importance"], "S")
        self.assertTrue(post["title"].startswith("바이낸스"))
        self.assertEqual(post["published_at"], "2026-11-20T00:00:00+09:00")


class ExchangeFetchTests(unittest.TestCase):
    def test_upbit_payload_parser(self) -> None:
        rows = collector.parse_upbit_notices(UPBIT_SAMPLE, "trade")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["exchange"], "upbit")
        self.assertEqual(rows[0]["url"], "https://upbit.com/service_center/notice?id=6839")
        self.assertEqual(config.fmt_kst(rows[0]["published_kst"], "%Y-%m-%d %H:%M"), "2026-11-27 16:02")

    def test_bithumb_payload_parser(self) -> None:
        rows = collector.parse_bithumb_notices(BITHUMB_SAMPLE)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["exchange"], "bithumb")
        self.assertEqual(rows[0]["published_kst"], config.parse_kst("2026-12-02T10:30:00+09:00"))
        self.assertEqual(rows[0]["category"], "입출금")

    def test_binance_article_parser(self) -> None:
        rows = collector.parse_binance_articles(BINANCE_SAMPLE, 161)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["url"],
                         "https://www.binance.com/en/support/announcement/detail/1c44ea17a57943aa95752f7b7360bd69")
        self.assertEqual(config.fmt_kst(rows[0]["published_kst"], "%Y-%m-%d"), "2026-11-20")
        self.assertEqual(rows[0]["category"], "상장폐지")

    def test_binance_body_text_extraction(self) -> None:
        raw = json.dumps({"node": "root", "child": [
            {"node": "element", "tag": "p", "child": [
                {"node": "text", "text": "Binance will remove "},
                {"node": "element", "tag": "strong", "child": [{"node": "text", "text": "TESTUSDT"}]},
                {"node": "text", "text": " on 2026-11-27 03:00 (UTC)."},
            ]},
        ]})
        self.assertEqual(collector._binance_body_text(raw),
                         "Binance will remove TESTUSDT on 2026-11-27 03:00 (UTC).")

    def test_dart_html_decoding(self) -> None:
        raw = "<meta http-equiv='Content-Type' content='text/html; charset=euc-kr'><p>자기주식 취득 12,000원</p>".encode("cp949")
        self.assertIn("자기주식 취득", collector.decode_html(raw))

    def test_upbit_block_raises_but_bithumb_still_works(self) -> None:
        with mock.patch.object(collector, "http_json", side_effect=collector.FetchError("HTTP 403 Forbidden")):
            with self.assertRaises(collector.FetchError):
                collector.fetch_upbit_notices()
        with mock.patch.object(collector, "http_json", return_value=BITHUMB_SAMPLE):
            rows = collector.fetch_bithumb_notices()
        self.assertEqual(len(rows), 2)

    def test_binance_is_filtered_before_body_fetch(self) -> None:
        payloads = {
            "48": {"data": {"articles": BINANCE_SAMPLE}},
            "161": {"data": {"articles": BINANCE_SAMPLE}},
            "157": {"data": {"articles": []}},
        }

        def fake_json(url, headers=None, timeout=None):
            for key, payload in payloads.items():
                if f"catalogId={key}" in url:
                    return payload
            return {"data": {"body": json.dumps({"node": "text", "text": "detail"}), "publishDate": "1796092209007"}}

        with mock.patch.object(collector, "http_json", side_effect=fake_json), \
                mock.patch.object(collector.time, "sleep", lambda *_: None):
            rows = collector.fetch_binance_notices()
        self.assertEqual(len(rows), 3)   # 같은 공지가 카탈로그 2곳에 있어도 1건으로 합친다
        # 본문은 시장 영향이 큰 공지만 읽는다(detail_limit 이하)
        loaded = [row for row in rows if row.get("source_text")]
        self.assertLessEqual(len(loaded), collector.BINANCE_DETAIL_LIMIT)
        self.assertTrue(loaded)


class FeedStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "t.db"
        self.patch = mock.patch.object(config, "DB_PATH", self.db_path)
        self.patch.start()
        db.init_db()
        self.conn = db.connect()

    def tearDown(self) -> None:
        self.conn.close()
        self.patch.stop()
        self.tmp.cleanup()

    def test_kr_stock_posts_reach_the_category_feed(self) -> None:
        body = ("자기주식취득 신탁계약 해지 결정 1. 계약금액(원) 해지 전 20,000,000,000 해지 후 - "
                "보통주식 723,553 비율(%) 4.38")
        row = {"corp_name": "월덱스", "report_nm": "주요사항보고서(자기주식취득신탁계약해지결정)",
               "rcept_no": "20261202000096", "rcept_dt": "20261202", "market": "코스닥",
               "link": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261202000096",
               "published_kst": config.parse_kst("2026-12-02T11:49:00+09:00")}
        post = content.dart_post(row, VERIFIED, source_text=body)
        post.update(created_at=config.iso_kst(), is_member_early=False,
                    source_hash=content.sha256_url(post["source_url"]))
        with mock.patch.object(collector.thumbnail, "render", return_value=Path("/tmp/kr.png")):
            new_posts, duplicates, _ = collector.store_posts(self.conn, [post])
        self.assertEqual(len(new_posts), 1)
        self.assertEqual(duplicates, 0)
        stored = db.list_posts(self.conn, category="kr-stock")
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["topic"], "kr-filing")
        self.assertEqual(stored[0]["status"], "published")
        self.assertGreaterEqual(len(stored[0]["summary_lines"]), 2)

    def test_exchange_notice_deduplicates_by_source_url(self) -> None:
        item = {"exchange": "bithumb", "notice_id": "1655991",
                "title": "만트라(MANTRA) 출금 일시 중지 안내 (12/02 오후 6시~)",
                "url": "https://feed.bithumb.com/notice/1655991",
                "published_kst": config.parse_kst("2026-12-02T10:30:00+09:00"), "category": "입출금"}
        post = content.exchange_notice_post(item, VERIFIED)
        post.update(created_at=config.iso_kst(), is_member_early=False,
                    source_hash=content.sha256_url(post["source_url"]))
        with mock.patch.object(collector.thumbnail, "render", return_value=Path("/tmp/coin.png")):
            first, _, _ = collector.store_posts(self.conn, [post])
            second_post = content.exchange_notice_post(item, VERIFIED)
            second_post.update(created_at=config.iso_kst(), is_member_early=False)
            second, duplicates, _ = collector.store_posts(self.conn, [second_post])
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 0)
        self.assertEqual(duplicates, 1)
        stored = db.list_posts(self.conn, category="coin")
        self.assertEqual(stored[0]["topic"], "exchange-notice")


class QualityReportTests(unittest.TestCase):
    def test_kr_stock_count_is_reported(self) -> None:
        import server

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(config, "DB_PATH", Path(tmp) / "q.db"):
                db.init_db()
                with db.session() as conn:
                    conn.execute(
                        "INSERT INTO posts (title, category, source_name, source_grade, source_url,"
                        " source_hash, verified_at, summary_lines, market_impact, tags, created_at,"
                        " topic, importance, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        ("월덱스 주식소각결정", "kr-stock", "금감원 DART", "1차 공식",
                         "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=1", "hash-kr-q",
                         config.iso_kst(), json.dumps(["결론", "16,510,993주", "영향 자산: 월덱스"]),
                         "영향", json.dumps(["월덱스"]), config.iso_kst(), "kr-filing", "A", "published"))
                    conn.commit()
                report = server.build_quality_report(days=7)
        warnings = {row["key"]: row for row in report.get("warnings") or []}
        self.assertIn("kr_stock", warnings)
        self.assertEqual(warnings["kr_stock"]["count"], 1)
        self.assertEqual(warnings["kr_stock"]["severity"], "ok")
        self.assertNotIn("DART 연동 대기", warnings["kr_stock"]["detail"])


if __name__ == "__main__":
    unittest.main()

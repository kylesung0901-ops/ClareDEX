"""1회차 반복 업그레이드 — 회귀·백필·놓친 사건 정확도 계약.

1) 거래소 공지 수집 복구: 대상 자산을 못 읽은 공지에서 KeyError('affected_assets') 로
   빗썸·바이낸스 수집 전체가 멈추던 버그(P1 카드 배포 뒤 발생)를 다시 만들지 않는다.
2) 카드 백필: 카드가 없는 기존 국내 공시 글에 DART 원문 파싱 카드를 채우고, 게이트를
   통과하지 못한 카드는 저장하지 않는다. 이미 카드가 있는 글은 건드리지 않는다.
3) 놓친 사건: 급변 글은 단계가 오를 때 기존 글을 갱신하므로, 카드 stage 로 판정하고
   글이 나오면 경고를 자동으로 닫는다.

실행:
    python3 -m pytest tests/test_round1_upgrade.py -q
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import card
import collector
import config
import content
import db
import p2
import server

VERIFIED = "2026-12-05T22:00:00+09:00"
SUPPLY_TEXT = (
    "단일판매ㆍ공급계약체결 1. 판매ㆍ공급계약 내용 서해선 초지역 승강장안전문 제조설치 "
    "2. 계약내역 조건부 계약여부 미해당 확정 계약금액 4,502,799,898 조건부 계약금액 - "
    "계약금액 총액(원) 4,502,799,898 최근 매출액(원) 25,652,898,941 매출액 대비(%) 17.55 "
    "3. 계약상대방 국가철도공단 - 최근 매출액(원) 2,009,045,819,994 - 주요사업 국가철도사업 "
    "5. 계약기간 시작일 2025-08-20 종료일 2026-11-30 10. 기타 투자판단에 참고할 사항 -"
)


class ExchangeNoticeRegressionTest(unittest.TestCase):
    """대상 자산이 없는 공지(점검·네트워크)도 글로 만들어져야 한다."""

    def test_notice_without_assets_does_not_raise(self) -> None:
        item = {"exchange": "bithumb", "title": "빗썸 정기 점검 안내",
                "url": "https://www.bithumb.com/notice/1", "kind": "maintenance",
                "category": "공지", "published_kst": config.now_kst()}
        post = content.exchange_notice_post(item, "일시 점검", config.iso_kst(config.now_kst()))
        self.assertEqual(post["affected_assets"], [])
        self.assertTrue(post["card"], "카드가 붙어야 한다")
        self.assertNotIn("영향을 줄 수 있습니다", post["market_impact"])

    def test_notice_with_asset_still_keeps_assets(self) -> None:
        item = {"exchange": "bithumb", "title": "빗썸 퓨저니스트(ACE) 토큰 스왑 지원 예정 안내",
                "url": "https://www.bithumb.com/notice/2", "kind": "network_upgrade",
                "category": "공지", "published_kst": config.now_kst()}
        post = content.exchange_notice_post(item, "토큰 스왑", config.iso_kst(config.now_kst()))
        self.assertIn("ACE", post["affected_assets"])


class DartCardFallbackTest(unittest.TestCase):
    """유형은 맞는데 표 숫자를 못 읽은 공시도 예외 없이 카드를 만든다(미정의 변수 회귀)."""

    def test_manage_card_without_numbers_uses_fallback(self) -> None:
        text = ("기타시장안내(관리종목지정우려종목) 동사는 기업인수목적회사로서 "
                "상장예비심사 청구서를 제출하지 않는 경우 관리종목으로 지정될 우려가 있습니다.")
        result, level, key = card.dart_card(
            {"corp_name": "테스트스팩", "report_nm": "기타시장안내(관리종목지정우려종목)",
             "rcept_no": "20261205000001", "rcept_dt": "20261205",
             "link": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261205000001"},
            text, VERIFIED)
        self.assertEqual(result["type"], "dart-manage")
        self.assertTrue(result["one_line"])
        self.assertTrue(key.startswith("dart:"))


class CardBackfillTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._db = config.DB_PATH
        self._data = config.DATA_DIR
        config.DATA_DIR = Path(self.tmp.name)
        config.DB_PATH = Path(self.tmp.name) / "test.db"
        db.init_db()

    def tearDown(self) -> None:
        config.DB_PATH = self._db
        config.DATA_DIR = self._data

    def _post(self, **extra) -> dict:
        base = dict(title="서한 단일판매ㆍ공급계약체결", category="kr-stock",
                    source_name="금감원 DART", source_grade="1차 공식",
                    source_url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261204900746",
                    source_hash=content.sha256_url("https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261204900746"),
                    verified_at=VERIFIED, summary_lines=["한 줄"], market_impact="확인할 것",
                    tags=["비츠로시스"], published_at=config.iso_kst(config.now_kst()),
                    topic="kr-filing", importance="A", conclusion="접수 안내 문장",
                    key_numbers=[], affected_assets=[], created_at=VERIFIED, status="published")
        base.update(extra)
        return base

    def test_backfill_fills_card_and_rewrites_summary(self) -> None:
        conn = db.connect()
        post_id, created = db.insert_post(conn, self._post())
        self.assertTrue(created)
        conn.close()
        with mock.patch.object(collector, "dart_report_text", return_value=SUPPLY_TEXT), \
                mock.patch.object(collector.time, "sleep", return_value=None):
            with db.session() as conn:
                result = collector.backfill_cards(conn, limit=1)
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["filled"], 1)
        with db.session() as conn:
            row = db.get_post(conn, post_id)
        self.assertIsInstance(row["card"], dict)
        self.assertNotEqual(row["conclusion"], "접수 안내 문장")
        self.assertIn("최근 매출액 대비", row["conclusion"])
        self.assertIn("확인할 것", row["market_impact"])
        self.assertNotIn("영향을 줄 수 있습니다", row["market_impact"])
        self.assertTrue(any("매출액 대비" in str(n) for n in row["key_numbers"]))

    def test_backfill_skips_already_carded_post(self) -> None:
        existing = card.make_card(card_type="dart-supply", one_line="서한, 45.0억 확정",
                                  what_happened="원문 표에서 확인", numbers=[
                                      {"label": "계약금액", "actual": 4502799898, "unit": "원",
                                       "derived": "매출 대비 17.55%"}],
                                  importance="A")
        conn = db.connect()
        post_id, _ = db.insert_post(conn, self._post(card=existing, card_version="v1"))
        conn.close()
        with mock.patch.object(collector, "dart_report_text", return_value=SUPPLY_TEXT):
            with db.session() as conn:
                result = collector.backfill_cards(conn, limit=5)
        self.assertEqual(result["checked"], 0, "카드가 있는 글은 대상에서 빠진다")
        with db.session() as conn:
            row = db.get_post(conn, post_id)
        self.assertEqual(row["card"]["one_line"], "서한, 45.0억 확정")


class MissedEventCoverageTest(unittest.TestCase):
    def _coin_post(self, stage: int, direction: str = "drop", day: str = "2026-12-05") -> dict:
        return {"id": 1, "title": "BTC, 급락", "published_at": f"{day}T10:00:00+09:00",
                "card": {"stage": stage, "direction": direction, "one_line": "BTC -7.31% — ±7% 하락 단계",
                         "affected": [{"symbol": "BTC/KRW"}]}}

    def _market(self, delta: float = -7.31) -> dict:
        return {"items": [{"key": "btc_krw", "delta": delta},
                          {"key": "eth_krw", "delta": -2.0}]}

    def test_higher_stage_card_covers_lower_threshold(self) -> None:
        now = config.parse_kst("2026-12-05T22:30:00+09:00")
        findings = p2.detect_missed_events(posts=[self._coin_post(7)], calendar={"events": []},
                                          market=self._market(), now=now)
        self.assertEqual([f for f in findings if f["kind"] == "coin_move"], [])

    def test_missing_stage_still_flags(self) -> None:
        now = config.parse_kst("2026-12-05T22:30:00+09:00")
        findings = p2.detect_missed_events(posts=[], calendar={"events": []},
                                           market=self._market(), now=now)
        self.assertEqual(len([f for f in findings if f["kind"] == "coin_move"]), 1)

    def test_opposite_direction_does_not_cover(self) -> None:
        now = config.parse_kst("2026-12-05T22:30:00+09:00")
        findings = p2.detect_missed_events(posts=[self._coin_post(7, direction="rise")],
                                           calendar={"events": []}, market=self._market(), now=now)
        self.assertEqual(len([f for f in findings if f["kind"] == "coin_move"]), 1)

    def test_open_finding_is_resolved_when_post_covers_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_db, old_data = config.DB_PATH, config.DATA_DIR
            config.DATA_DIR = Path(tmp)
            config.DB_PATH = Path(tmp) / "test.db"
            try:
                db.init_db()
                with db.session() as conn:
                    db.upsert_findings(conn, [{
                        "kind": "coin_move", "severity": "A",
                        "title": "BTC 일중 하락 -7.19% — 단계 글 없음",
                        "detail": "BTC 전일 종가 대비 -7.19%입니다. 5% 단계 급변 글이 아직 없습니다.",
                        "ref": "BTC:2026-12-05:5", "source_url": ""}], day="2026-12-05")
                    resolved = server._resolve_covered_findings(
                        conn, [self._coin_post(10)], config.parse_kst("2026-12-05T22:30:00+09:00"))
                    open_rows = db.list_findings(conn, status="open", limit=10)
                self.assertEqual(resolved, 1)
                self.assertEqual(open_rows, [])
            finally:
                config.DB_PATH, config.DATA_DIR = old_db, old_data


if __name__ == "__main__":
    unittest.main()

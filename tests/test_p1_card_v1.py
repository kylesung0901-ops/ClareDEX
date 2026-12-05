"""P1 — 정보 카드 v1: 카드 스키마 · DART 5유형 파서 · SEC 파서 · 등급 규칙 · 품질 게이트 8종 · 매크로 결과 글.

실행:
    python3 -m pytest tests/test_p1_card_v1.py -q      (레포 루트에서)
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import card
import config
import content
import db
import macro_results
import server

VERIFIED = "2026-12-05T17:50:00+09:00"

# 실제 DART 원문(2026-12-04 접수)에서 표 부분을 그대로 가져온 표본이다.
SUPPLY_TEXT = (
    "단일판매ㆍ공급계약체결 1. 판매ㆍ공급계약 내용 서해선 초지역 승강장안전문 제조설치 "
    "2. 계약내역 조건부 계약여부 미해당 확정 계약금액 4,502,799,898 조건부 계약금액 - "
    "계약금액 총액(원) 4,502,799,898 최근 매출액(원) 25,652,898,941 매출액 대비(%) 17.55 "
    "3. 계약상대방 국가철도공단 - 최근 매출액(원) 2,009,045,819,994 - 주요사업 국가철도사업 "
    "5. 계약기간 시작일 2025-08-20 종료일 2026-11-30 10. 기타 투자판단에 참고할 사항 -"
)
RIGHTS_TEXT = (
    "유상증자 결정 1. 신주의 종류와 수 보통주식 (주) 8,094,713 기타주식 (주) - "
    "2. 1주당 액면가액 (원) 500 3. 증자전 발행주식총수 (주) 보통주식 (주) 13,917,769 "
    "4. 자금조달의 목적 시설자금 (원) - 운영자금 (원) 14,699,998,808 "
    "5. 증자방식 제3자배정증자 6. 신주 발행가액 보통주식 (원) 1,816 "
    "7. 기준주가 보통주식 (원) 2,017 7-2. 기준주가에 대한 할인율 또는 할증율 (%) -10 "
    "9. 납입일 2027년 03월 02일 12. 신주의 상장 예정일 2027년 04월 16일"
)
CB_TEXT = (
    "전환사채권 발행결정 1. 사채의 종류 회차 5 종류 무기명식 이권부 무보증 사모 전환사채 "
    "2. 사채의 권면(전자등록)총액 (원) 2,000,000,000 3. 자금조달의 목적 운영자금 (원) 2,000,000,000 "
    "4. 사채의 이율 표면이자율 (%) 0.0 만기이자율 (%) 5.0 5. 사채만기일 2030년 12월 15일 "
    "9. 전환에 관한 사항 전환비율 (%) 100 전환가액 (원/주) 1,439 주식수 1,389,854 "
    "주식총수 대비 비율(%) 9.11 전환청구기간 시작일 2027년 12월 15일 종료일 2030년 11월 15일 "
    "시가하락에 따른 전환가액 조정 최저 조정가액 (원) 1,008"
)
BUYBACK_TEXT = (
    "자기주식 처분 결정 1. 처분예정주식(주) 보통주식 5,560 기타주식 - "
    "2. 처분 대상 주식가격(원) 보통주식 66,700 3. 처분예정금액(원) 보통주식 370,852,000 "
    "4. 처분예정기간 시작일 2026년 12월 04일 종료일 2026년 12월 08일 "
    "5. 처분목적 스톡그랜트(RSU) 지급에 따른 자기주식의 교부 "
    "9. 처분 전 자기주식 보유현황 배당가능이익 범위 내 취득(주) 보통주식 510,330 비율(%) 4.75"
)
MANAGE_TEXT = (
    "기타시장안내(관리종목지정우려종목) 동사는 기업인수목적회사로서 존립기한 만기 6개월 전까지 "
    "상장예비심사 청구서를 제출하지 않는 경우 관리종목으로 지정될 우려가 있습니다. "
    "1. 상장예비심사 청구서 제출기한 : 2026년 12월 13일 - 관리종목 지정일(예정) : 2026년 12월 14일 "
    "3. 기타 : 관리종목 지정일로부터 1개월 이내에 동 사유를 해소하지 못하는 경우 상장폐지 기준에 해당"
)
UNFAITHFUL_TEXT = (
    "불성실공시법인지정예고 1. 불성실공시법인 지정예고내역 불성실공시 유형 공시변경 "
    "내용 전환사채 납입기일 6개월 이상 변경 원공시일 2026-03-10 공시일 2026-10-08 "
    "지정예고일 2026-12-04 2. 불성실공시법인지정여부 결정시한 2026-12-30 "
    "3. 최근 1년간 불성실공시법인 부과벌점 3.0"
)
SEC_8K_TEXT = (
    "ITEM 8.01. OTHER EVENTS. On December 4, 2026, Amazon.com, Inc. (the Company) completed its "
    "previously announced private unregistered offering of $13,000,000,000 aggregate principal amount "
    "of its 0.75% convertible senior notes due 2030 (the Notes). The estimated net proceeds from the "
    "offering were approximately $12.960 billion, after deducting initial purchasers discounts."
)
SEC_EXHIBIT = "at an initial conversion rate of 2.9306 shares of Common Stock per $1,000 principal amount of Notes"
SEC_PR_TEXT = ("The Securities and Exchange Commission today announced that The Nasdaq Stock Market LLC "
               "will pay an $8 million civil penalty to settle the SEC's charge.")


def _row(corp: str, report: str, rcept: str, market: str = "코스닥") -> dict:
    return {"corp_name": corp, "report_nm": report, "rcept_no": rcept, "rcept_dt": rcept[:8],
            "market": market, "link": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept}",
            "published_kst": config.parse_kst("2026-12-04T16:29:00+09:00")}


class DartParserTests(unittest.TestCase):
    def test_supply_contract_uses_company_revenue_not_counterparty(self) -> None:
        facts = card.parse_dart("단일판매ㆍ공급계약체결", SUPPLY_TEXT)
        self.assertEqual(facts["amount"], 4_502_799_898)
        # 계약상대방(국가철도공단)의 매출액 2조가 아니라 회사 매출액 256.5억을 써야 한다.
        self.assertEqual(facts["revenue"], 25_652_898_941)
        self.assertAlmostEqual(facts["revenue_pct"], 17.55, places=2)
        self.assertEqual(facts["start"], "2025-08-20")
        self.assertEqual(facts["end"], "2026-11-30")

    def test_rights_dilution_and_discount(self) -> None:
        facts = card.parse_dart("주요사항보고서(유상증자결정)", RIGHTS_TEXT)
        self.assertEqual(facts["new_shares"], 8_094_713)
        self.assertEqual(facts["pre_shares"], 13_917_769)
        self.assertAlmostEqual(facts["dilution_pct"], 58.16, places=2)
        self.assertEqual(facts["issue_price"], 1816)
        self.assertEqual(facts["payment_date"], "2027-03-02")

    def test_cb_refixing_floor_and_dilution(self) -> None:
        facts = card.parse_dart("주요사항보고서(전환사채권발행결정)", CB_TEXT)
        self.assertEqual(facts["amount"], 2_000_000_000)
        self.assertEqual(facts["conversion_price"], 1439)
        self.assertEqual(facts["refixing_floor"], 1008)
        self.assertAlmostEqual(facts["floor_ratio"], 70.0, places=1)
        self.assertAlmostEqual(facts["dilution_pct"], 9.11, places=2)

    def test_buyback_held_ratio_and_purpose(self) -> None:
        facts = card.parse_dart("주요사항보고서(자기주식처분결정)", BUYBACK_TEXT)
        self.assertEqual(facts["shares"], 5560)
        self.assertEqual(facts["amount"], 370_852_000)
        self.assertAlmostEqual(facts["held_ratio"], 4.75, places=2)
        self.assertIn("스톡그랜트", facts["purpose"])

    def test_management_and_unfaithful(self) -> None:
        manage = card.parse_dart("기타시장안내(관리종목지정우려종목)", MANAGE_TEXT)
        self.assertTrue(manage["spac_warning"])
        self.assertEqual(manage["stop_date"], "2026-12-14")
        unfaithful = card.parse_dart("불성실공시법인지정예고", UNFAITHFUL_TEXT)
        self.assertEqual(unfaithful["penalty"], 3.0)
        self.assertEqual(unfaithful["decision_deadline"], "2026-12-30")

    def test_correction_without_amount_change_is_c(self) -> None:
        text = ("[기재정정]단일판매ㆍ공급계약체결 정정사항 정정항목 정정전 정정후 "
                "2. 계약내역 - - 확정 계약금액 4,502,799,898 4,502,799,898 "
                "계약금액 총액(원) 4,502,799,898 4,502,799,898 매출액 대비(%) 17.55 17.55")
        card_dict, level, _key = card.dart_card(
            _row("정정회사", "[기재정정]단일판매ㆍ공급계약체결", "20261204000001"), text, VERIFIED)
        self.assertEqual(level, "C")
        self.assertIn("바뀌지 않은", card_dict["importance_reason"])

    def test_correction_with_amount_change_keeps_grade(self) -> None:
        text = ("[기재정정]단일판매ㆍ공급계약체결 정정사항 정정항목 정정전 정정후 "
                "2. 계약내역 - - 확정 계약금액 5,198,675,542 4,502,799,898 "
                "계약금액 총액(원) 4,502,799,898 최근 매출액(원) 25,652,898,941 매출액 대비(%) 17.55 "
                "3. 계약상대방 국가철도공단")
        _card_dict, level, _key = card.dart_card(
            _row("비츠로시스", "[기재정정]단일판매ㆍ공급계약체결", "20261204900746"), text, VERIFIED)
        self.assertEqual(level, "A")

    def test_dedupe_key_same_company_type_day_amount(self) -> None:
        a = card.dedupe_key("001", "단일판매ㆍ공급계약체결", "20261204", 4_502_799_898.0)
        b = card.dedupe_key("001", "단일판매ㆍ공급계약체결", "20261204", 4_502_799_898.0)
        c = card.dedupe_key("001", "단일판매ㆍ공급계약체결", "20261204", 5_000_000_000.0)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)


class GradeRuleTests(unittest.TestCase):
    def test_supply_thresholds(self) -> None:
        self.assertEqual(card.grade_dart("dart-supply", {"revenue_pct": 60})[0], "S")
        self.assertEqual(card.grade_dart("dart-supply", {"revenue_pct": 20})[0], "A")
        self.assertEqual(card.grade_dart("dart-supply", {"revenue_pct": 5})[0], "B")

    def test_dilution_needs_ten_percent_market_cap_for_s(self) -> None:
        self.assertEqual(card.grade_dart("dart-rights", {"dilution_pct": 58, "market_cap_pct": 12})[0], "S")
        self.assertEqual(card.grade_dart("dart-rights", {"dilution_pct": 58})[0], "A")

    def test_spac_management_warning_is_c(self) -> None:
        self.assertEqual(card.grade_dart("dart-manage", {"spac_warning": True})[0], "C")

    def test_coin_stages(self) -> None:
        self.assertEqual(card.coin_stage(-2.9), 0)
        self.assertEqual(card.coin_stage(-3.1), 3)
        self.assertEqual(card.coin_stage(-5.5), 5)
        self.assertEqual(card.coin_stage(-7.2), 7)
        self.assertEqual(card.coin_stage(-11.0), 10)
        self.assertEqual(card.next_stage(5), 7)

    def test_importance_violation_detected(self) -> None:
        card_dict = card.make_card(
            card_type="dart-supply", one_line="회사, 계약 1,000억 확정 (매출 대비 20%)",
            what_happened="회사의 공시에서 계약금액 1,000억을 확인했습니다.",
            numbers=[{"label": "계약금액", "actual": 1e11, "unit": "원"}],
            importance="S", importance_reason="크게 봤습니다.",
            rule_facts={"expected": "A"})
        codes = [v["code"] for v in card.gate(card_dict, {"source_name": "금감원 DART"})]
        self.assertIn("importance_rule_violation", codes)


class QualityGateTests(unittest.TestCase):
    def _card(self, **overrides) -> dict:
        base = dict(card_type="dart-supply",
                    one_line="서한, 1,642.8억 계약 확정 (매출 대비 38.2%)",
                    what_happened="서한의 공시에서 계약금액 164,283,791,700원을 확인했습니다.",
                    numbers=[{"label": "계약금액", "actual": 164_283_791_700, "unit": "원",
                              "derived": "최근 매출액 대비 38.2%"}],
                    context=["계약기간 12.0개월"],
                    importance="A", importance_reason="매출 대비 38.2%로 10~50% 구간입니다.",
                    rule_facts={"expected": "A"})
        base.update(overrides)
        return card.make_card(**base)

    def test_clean_card_passes(self) -> None:
        self.assertEqual(card.gate(self._card(), {"source_name": "금감원 DART"}), [])

    def test_eight_blocking_conditions(self) -> None:
        cases = {
            "one_line_equals_what_happened": self._card(
                one_line="서한의 공시에서 계약금액 164,283,791,700원을 확인했습니다."),
            "english_verbatim": self._card(
                one_line="Amazon completed its previously announced private unregistered offering of $13 billion"),
            "banned_impact_phrase": self._card(context=["계약 규모가 향후 매출에 영향을 줄 수 있습니다."]),
            "directional_claim": self._card(context=["이 계약은 호재로 해석될 수 있습니다."]),
            "raw_source_chunk": self._card(context=[
                "계약내역 조건부 계약여부 미해당 확정 계약금액 계약금액 총액 최근 매출액 매출액 대비 "
                "계약상대방 국가철도공단 주요사업 국가철도사업 회사와의 관계 회사와 최근 3년간 동종계약 이행여부 "
                "판매 공급지역 국내 계약기간 시작일 종료일 주요 계약조건 계급 선급금 유무 대금지급 조건 판매 공급방식"]), 
            "source_name_mismatch": self._card(context=["미 연준의 금융규제 발표입니다."]),
        }
        for expected, card_dict in cases.items():
            codes = [v["code"] for v in card.gate(card_dict, {"source_name": "금감원 DART"})]
            self.assertIn(expected, codes, expected)

        empty = card.make_card(card_type="dart-supply", one_line="회사, 계약 확정 (매출 대비 20%)",
                               what_happened="회사의 공시입니다.", numbers=[],
                               importance="A", importance_reason="근거", rule_facts={"expected": "A"})
        self.assertIn("numbers_empty", [v["code"] for v in card.gate(empty, {"source_name": "금감원 DART"})])

        no_reason = self._card(importance_reason="")
        self.assertIn("importance_rule_violation",
                      [v["code"] for v in card.gate(no_reason, {"source_name": "금감원 DART"})])

    def test_gate_ignores_clean_legacy_numbers(self) -> None:
        card_dict = self._card()
        self.assertTrue(card.passes(card_dict, {"source_name": "금감원 DART"}))


class SecParserTests(unittest.TestCase):
    def test_convertible_notes_and_session(self) -> None:
        company = {"ticker": "AMZN", "name": "Amazon.com, Inc.", "name_ko": "아마존",
                   "cik": "1018724", "sector": "소비재"}
        filing = {"form": "8-K", "items": "8.01,9.01", "filingDate": "2026-12-04",
                  "acceptanceDateTime": "2026-12-04T22:05:07.000Z",
                  "accessionNumber": "0001104659-26-134848",
                  "index_url": "https://www.sec.gov/Archives/edgar/data/1018724/x-index.htm"}
        card_dict, level = card.sec_card(company, filing, SEC_8K_TEXT, SEC_EXHIBIT, VERIFIED)
        self.assertIn("13.00B", card_dict["one_line"])
        self.assertEqual(card_dict["numbers"][0]["actual"], 13_000_000_000)
        self.assertEqual(card_dict["numbers"][2]["actual"], round(1000 / 2.9306, 2))
        self.assertEqual(card_dict["us_session"], "시간외")     # 17:05 ET
        self.assertIn(level, ("A", "B"))

    def test_press_release_penalty(self) -> None:
        company = {"ticker": "SEC", "name": "SEC", "name_ko": "미 증권거래위원회", "cik": "0"}
        filing = {"form": "", "items": "", "filingDate": "2026-12-04",
                  "acceptanceDateTime": "", "accessionNumber": ""}
        card_dict, _level = card.sec_card(company, filing, SEC_PR_TEXT, "", VERIFIED)
        self.assertEqual(card_dict["numbers"][0]["actual"], 8_000_000)

    def test_us_session_boundaries(self) -> None:
        self.assertEqual(card.us_session(datetime(2026, 12, 4, 8, 0)), "장전")
        self.assertEqual(card.us_session(datetime(2026, 12, 4, 11, 0)), "장중")
        self.assertEqual(card.us_session(datetime(2026, 12, 4, 17, 5)), "시간외")
        self.assertEqual(card.us_session(datetime(2026, 12, 4, 22, 0)), "장외")


class CoinCardTests(unittest.TestCase):
    def _signal(self, observed: float) -> dict:
        return {"rule": {"id": "btc_drop", "kind": "price", "symbol": "BTC", "threshold": -3.0,
                         "move": "급락", "op": "<="},
                "item": {"value": 69_634_000, "display": "69,634,000원",
                         "as_of": "2026-12-05T00:15:33+09:00", "source": "업비트",
                         "source_url": "https://api.upbit.com/v1/ticker?markets=KRW-BTC"},
                "observed": observed,
                "values": {"btc_krw": 69_634_000, "btc_prev_close": 71_900_000,
                           "btc_high_24h": 72_500_000, "btc_low_24h": 68_900_000,
                           "funding_pct": -0.0081, "open_interest_btc": 82_000,
                           "kimchi_premium": -0.42, "long_pct": 48.2}}

    def test_card_has_stage_and_derivatives(self) -> None:
        card_dict, level, info = card.coin_shock_card(
            self._signal(-7.4), published_iso="2026-12-05T00:15:33+09:00", verified_at=VERIFIED)
        self.assertEqual(info["stage"], 7)
        self.assertEqual(level, "S")
        labels = [n["label"] for n in card_dict["numbers"]]
        for label in ("현재가", "24시간 고가·저가", "BTC 펀딩비", "미결제약정", "김치프리미엄", "롱 계정 비율"):
            self.assertIn(label, labels)
        self.assertIn("±7%", card_dict["one_line"])

    def test_drop_history_needs_ten_samples(self) -> None:
        self.assertIsNone(card.coin_drop_history([1.0] * 9))
        history = card.coin_drop_history([-1.0, 0.5, -2.0, 3.0, -1.5, 0.2, 1.1, -0.4, 2.2, -3.0])
        self.assertEqual(history["n"], 10)
        self.assertEqual(history["up"], 5)
        self.assertIn("과거", history["disclaimer"])


class MacroResultTests(unittest.TestCase):
    def _bls(self):
        return {
            "CES0000000001": [
                {"year": "2026", "period": "M11", "periodName": "November", "value": "159209",
                 "footnotes": [{"code": "P"}]},
                {"year": "2026", "period": "M10", "periodName": "October", "value": "159215",
                 "footnotes": [{"code": "P"}]},
                {"year": "2026", "period": "M09", "periodName": "September", "value": "159071"},
            ],
            "LNS14000000": [
                {"year": "2026", "period": "M11", "periodName": "November", "value": "4.4"},
                {"year": "2026", "period": "M10", "periodName": "October", "value": "4.3"},
            ],
            "CES0500000003": [
                {"year": "2026", "period": "M11", "periodName": "November", "value": "37.12"},
                {"year": "2026", "period": "M10", "periodName": "October", "value": "37.05"},
            ],
        }

    def test_jobs_result_numbers(self) -> None:
        with mock.patch.object(macro_results, "fetch_bls", return_value=self._bls()):
            data = macro_results.build_jobs_result()
        self.assertEqual(data["headline"]["value"], -6.0)
        self.assertEqual(data["previous"]["headline"], 144.0)
        unemployment = next(o for o in data["others"] if o["key"] == "unemployment")
        self.assertEqual(unemployment["value"], 4.4)

    def test_result_post_links_event_and_history(self) -> None:
        event = {"id": "bls-emp-2026-11", "title": "미 11월 고용보고서",
                 "org": "미 노동통계국(BLS)", "datetime_kst": "2026-12-04T22:30:00+09:00",
                 "importance": "S", "watch": "고용보고서",
                 "source_url": "https://www.bls.gov/schedule/news_release/empsit.htm"}
        with mock.patch.object(macro_results, "fetch_bls", return_value=self._bls()), \
                mock.patch.object(macro_results, "_next_events", return_value=[]), \
                mock.patch.object(macro_results, "_history_for", return_value={
                    "basis": "과거 고용보고서 발표 8회 뒤 BTC 변동", "n": 8, "period": "2026-04~11",
                    "metric": "BTC 1시간 변동", "median": -0.36, "min": -2.49, "max": 0.56,
                    "up": 2, "down": 6, "formula": "공개 1분봉", "disclaimer": card.HISTORY_DISCLAIMER}):
            data = macro_results.build_jobs_result()
            post, level = macro_results.build_result_post(event, data, VERIFIED, history=None)
        self.assertEqual(post["event_id"], "bls-emp-2026-11")
        self.assertEqual(level, "S")
        self.assertEqual(post["conclusion"], post["card"]["one_line"])
        self.assertNotEqual(post["card"]["one_line"], post["card"]["what_happened"])
        self.assertEqual(post["card"]["numbers"][0]["actual"], -6.0)

    def test_collect_skips_existing_event(self) -> None:
        event = {"id": "bls-emp-2026-11", "title": "미 11월 고용보고서", "importance": "S",
                 "datetime_kst": "2026-12-04T22:30:00+09:00", "watch": "고용보고서"}
        fake_post = {"id": 1, "event_id": "bls-emp-2026-11"}
        with mock.patch.object(config, "load_calendar", return_value={"events": [event]}), \
                mock.patch.object(db, "find_post_by_event", return_value=fake_post), \
                mock.patch.object(macro_results, "build_jobs_result") as builder:
            posts = macro_results.collect(mock.MagicMock(), VERIFIED,
                                          now=config.parse_kst("2026-12-05T00:00:00+09:00"))
        self.assertEqual(posts, [])
        builder.assert_not_called()


class CardStorageTests(unittest.TestCase):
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
        base = dict(title="서한 단일판매ㆍ공급계약체결", category="kr-stock", source_name="금감원 DART",
                    source_grade="1차 공식", source_url="https://dart.fss.or.kr/x",
                    source_hash=content.sha256_url("https://dart.fss.or.kr/x"), verified_at=VERIFIED,
                    summary_lines=["한 줄"], market_impact="확인할 것", tags=["서한"],
                    published_at="2026-12-04T16:29:00+09:00", topic="kr-filing", importance="A",
                    conclusion="한 줄 결론", key_numbers=[], affected_assets=[],
                    created_at=VERIFIED, status="published")
        base.update(extra)
        return base

    def test_card_round_trips_with_event_id_and_dedupe(self) -> None:
        card_dict = card.make_card(
            card_type="dart-supply", one_line="서한, 1,642.8억 계약 확정 (매출 대비 38.2%)",
            what_happened="서한의 공시에서 계약금액을 확인했습니다.",
            numbers=[{"label": "계약금액", "actual": 164_283_791_700, "unit": "원",
                      "derived": "매출 대비 38.2%"}],
            importance="A", importance_reason="매출 대비 38.2%", rule_facts={"expected": "A"})
        post_id, created = db.insert_post(db.connect(), self._post(
            card=card_dict, card_version="v1", dedupe_key="dart:001:단일판매:20261204:164283791700",
            event_id="evt-1"))
        self.assertTrue(created)
        with db.session() as conn:
            row = db.get_post(conn, post_id)
        self.assertEqual(row["card"]["one_line"], card_dict["one_line"])
        self.assertEqual(row["event_id"], "evt-1")
        # 같은 dedupe_key 는 다시 들어가지 않는다.
        _pid, created_again = db.insert_post(db.connect(), self._post(
            source_url="https://dart.fss.or.kr/y", source_hash=content.sha256_url("https://dart.fss.or.kr/y"),
            card=card_dict, dedupe_key="dart:001:단일판매:20261204:164283791700"))
        self.assertFalse(created_again)


class PostPageCardTests(unittest.TestCase):
    def test_ssr_renders_card_sections_and_og_image(self) -> None:
        card_dict = card.make_card(
            card_type="dart-supply", one_line="서한, 1,642.8억 계약 확정 (매출 대비 38.2%)",
            what_happened="서한의 공시에서 계약금액 164,283,791,700원을 확인했습니다.",
            numbers=[{"label": "계약금액", "actual": 164_283_791_700, "unit": "원",
                      "derived": "최근 매출액 대비 38.2%", "source_field": "계약금액 총액(원)"}],
            context=["계약기간 12.0개월"],
            history={"basis": "과거 같은 유형 공시 12회", "n": 12, "period": "2025-12~2026-12",
                     "metric": "다음 거래일 변동", "median": 0.4, "min": -3.1, "max": 4.2,
                     "up": 7, "down": 5, "formula": "종가 기준", "disclaimer": card.HISTORY_DISCLAIMER},
            next_checkpoints=[{"when_kst": "2026-11-30", "what": "계약 종료일"}],
            source={"name": "금감원 DART", "url": "https://dart.fss.or.kr/x", "grade": "1차 공식",
                    "published_at": "2026-12-04T16:29:00+09:00", "verified_at": VERIFIED},
            confidence="확정", confidence_reason="원문 표 3칸 파싱",
            importance="A", importance_reason="매출 대비 38.2%",
            rule_facts={"expected": "A"})
        post = {"id": 42, "title": "서한 단일판매ㆍ공급계약체결", "category": "kr-stock",
                "source_name": "금감원 DART", "source_grade": "1차 공식",
                "source_url": "https://dart.fss.or.kr/x", "verified_at": VERIFIED,
                "published_at": "2026-12-04T16:29:00+09:00", "summary_lines": [],
                "key_numbers": [], "affected_assets": ["서한"], "importance": "A",
                "conclusion": card_dict["one_line"], "card": card_dict,
                "image_path": "/images/posts/42.png",
                "recap": [{"offset_minutes": 10, "btc_usd": 61000.0, "status": "recorded"}]}
        html = server.build_post_page(post)
        self.assertIn("숫자 해석", html)
        self.assertIn("계약금액 총액(원)", html)
        self.assertIn("과거 기록", html)
        self.assertIn(card.HISTORY_DISCLAIMER, html)
        self.assertIn("다음 확인 시점", html)
        self.assertIn("신뢰도 확정", html)
        self.assertIn("발표 후 복기", html)
        self.assertIn("/images/posts/42.png", html)

    def test_public_card_hides_rule_facts(self) -> None:
        published = server._public_card({"one_line": "x", "rule_facts": {"expected": "A"}})
        self.assertNotIn("rule_facts", published)


class AdminQualityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._db = config.DB_PATH
        self._data = config.DATA_DIR
        config.DATA_DIR = Path(self.tmp.name)
        config.DB_PATH = Path(self.tmp.name) / "admin.db"
        db.init_db()
        good = card.make_card(
            card_type="dart-supply", one_line="서한, 1,642.8억 계약 확정 (매출 대비 38.2%)",
            what_happened="서한의 공시에서 계약금액을 확인했습니다.",
            numbers=[{"label": "계약금액", "actual": 1e11, "unit": "원", "derived": "매출 대비 38.2%"}],
            importance="A", importance_reason="매출 대비 38.2%", rule_facts={"expected": "A"})
        bad = card.make_card(
            card_type="dart-supply", one_line="공시가 떴습니다", what_happened="공시가 떴습니다",
            numbers=[], importance="S", importance_reason="", rule_facts={"expected": "B"})
        with db.session() as conn:
            for idx, card_dict in enumerate((good, bad), start=1):
                db.insert_post(conn, {
                    "title": f"글 {idx}", "category": "kr-stock", "source_name": "금감원 DART",
                    "source_grade": "1차 공식", "source_url": f"https://dart.fss.or.kr/{idx}",
                    "source_hash": content.sha256_url(f"https://dart.fss.or.kr/{idx}"),
                    "verified_at": VERIFIED, "summary_lines": ["x"], "market_impact": "x",
                    "tags": [], "published_at": "2026-12-05T10:00:00+09:00", "topic": "kr-filing",
                    "importance": card_dict["importance"], "conclusion": card_dict["one_line"],
                    "key_numbers": [], "affected_assets": [], "created_at": VERIFIED,
                    "status": "published", "card": card_dict, "card_version": "v1"})

    def tearDown(self) -> None:
        config.DB_PATH = self._db
        config.DATA_DIR = self._data

    def test_pass_rate_and_failure_reasons(self) -> None:
        quality = server.admin_card_quality(7)
        self.assertEqual(quality["total"], 2)
        self.assertEqual(quality["passed"], 1)
        self.assertEqual(quality["failed"], 1)
        codes = {item["code"] for item in quality["top_failures"]}
        self.assertIn("one_line_equals_what_happened", codes)
        self.assertIn("numbers_empty", codes)
        self.assertEqual(quality["importance_dist"].get("S"), 1)


if __name__ == "__main__":
    unittest.main()

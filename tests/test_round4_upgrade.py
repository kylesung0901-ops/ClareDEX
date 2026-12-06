"""4회차 반복 업그레이드 — 카드 백필 대기열 · 원문 영어 줄 제거 · CTA 클릭 계측.

1) 카드 백필: 대기열 맨 앞의 '카드로 만들 수 없는 유형' 이 매 실행마다 다시 잡혀
   뒤쪽 글까지 내려가지 못하던 문제(live `filled 0 / checked 5 · skip 5` 고정)를 고친다.
2) 원문 영어: 3줄 요약·핵심 수치에 영어 원문 문장이 섞이지 않는다. 영어뿐인 본문은
   '원문 표기 수치' 한 줄로 바꾸고, 발행 판단(수치 유무)은 예전 기준을 유지한다.
3) CTA 계측: 홈·상세·브리핑의 모든 가입 링크가 버튼 이름을 남기고, 브리핑 추적기가
   defer 로딩 뒤에도 살아 있다.

실행:
    python3 -m pytest tests/test_round4_upgrade.py -q
"""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

import card
import collector
import config
import content
import db

VERIFIED = "2026-12-06T21:00:00+09:00"

SUPPLY_TEXT = (
    "단일판매ㆍ공급계약체결 1. 판매ㆍ공급계약 내용 서해선 초지역 승강장안전문 제조설치 "
    "2. 계약내역 조건부 계약여부 미해당 확정 계약금액 4,502,799,898 조건부 계약금액 - "
    "계약금액 총액(원) 4,502,799,898 최근 매출액(원) 25,652,898,941 매출액 대비(%) 17.55 "
    "3. 계약상대방 국가철도공단 - 최근 매출액(원) 2,009,045,819,994 - 주요사업 국가철도사업 "
    "5. 계약기간 시작일 2025-08-20 종료일 2026-11-30 10. 기타 투자판단에 참고할 사항 -"
)

ENGLISH_8K = (
    "Item 1.01 Entry into a Material Definitive Agreement. On December 4, 2026, Amazon.com, Inc. "
    "(the “Company”) completed its previously announced private unregistered offering of "
    "$13,000,000,000 aggregate principal amount of its 0.75% convertible senior notes due 2030 "
    "(the “Notes”). The estimated net proceeds from the offering were approximately "
    "$12.960 billion, after deducting initial purchasers’ discounts."
)


class _DbCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._db, self._data = config.DB_PATH, config.DATA_DIR
        config.DB_PATH = Path(self.tmp.name) / "r4.db"
        config.DATA_DIR = Path(self.tmp.name)
        with db.session() as conn:
            db.init_db(conn)

    def tearDown(self) -> None:
        config.DB_PATH, config.DATA_DIR = self._db, self._data
        self.tmp.cleanup()


def _dart_post(post_id: int, title: str, rcept: str, day: str = "2026-12-04") -> dict:
    url = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept}"
    corp = title.split(" ")[0]
    return {
        "title": title, "category": "kr-stock", "source_name": "금감원 DART",
        "source_grade": "1차 공식", "source_url": url, "source_hash": content.sha256_url(url + str(post_id)),
        "verified_at": f"{day}T17:30:00+09:00",
        "summary_lines": ["한 줄 요약", "영향 자산: 국내주식"],
        "market_impact": "확인할 것 — 원문 표 확인.",
        "tags": [corp, "국내주식", "공시"], "published_at": f"{day}T17:30:00+09:00",
        "topic": "kr-filing", "importance": "A", "conclusion": "접수 안내 문장",
        "key_numbers": [], "affected_assets": [corp], "created_at": f"{day}T17:30:00+09:00",
        "status": "published",
    }


class CardBackfillQueueTest(_DbCase):
    """카드로 만들 수 없는 최신 글이 대기열 앞을 막지 않는다."""

    def _seed(self) -> None:
        # 최신 5건은 카드 지원 유형이 아니다(회사분할·소송·전환청구권 행사·신종자본증권·투자유의).
        newest = [
            ("금양 [기재정정]주요사항보고서(회사분할결정)", "20261204000600", "2026-12-04T17:14:00+09:00"),
            ("육일씨엔에쓰 주요사항보고서(소송등의제기)", "20261204000631", "2026-12-04T17:28:00+09:00"),
            ("한진 전환청구권ㆍ신주인수권ㆍ교환청구권행사", "20261204800825", "2026-12-04T17:33:00+09:00"),
            ("KB금융 주요사항보고서(상각형조건부자본증권발행결정)", "20261204000652", "2026-12-04T18:00:00+09:00"),
            ("삼성물산 주요사항보고서(타법인주식및출자증권취득결정)", "20261204800785", "2026-12-04T17:23:00+09:00"),
        ]
        with db.session() as conn:
            for title, rcept, when in newest:
                post = _dart_post(0, title, rcept)
                post["published_at"] = when
                db.insert_post(conn, post)
            # 그 아래에 카드로 만들 수 있는 공급계약 글 하나.
            older = _dart_post(0, "비츠로시스 [기재정정]단일판매ㆍ공급계약체결", "20261204900746")
            older["published_at"] = "2026-12-04T16:30:00+09:00"
            post_id, _ = db.insert_post(conn, older)
        self.supported_id = post_id

    def test_queue_moves_past_unsupported_head(self) -> None:
        self._seed()
        state_path = Path(self.tmp.name) / "backfill_state.json"
        with mock.patch.object(collector, "dart_report_text", return_value=SUPPLY_TEXT), \
                mock.patch.object(collector.time, "sleep", return_value=None):
            with db.session() as conn:
                first = collector.backfill_cards(conn, limit=5, state_path=state_path)
            with db.session() as conn:
                second = collector.backfill_cards(conn, limit=5, state_path=state_path)
        self.assertEqual(first["checked"], 5)
        self.assertEqual(first["filled"], 0, "카드 지원 유형이 아닌 글은 그대로 건너뛴다")
        self.assertEqual(first["skipped"], 5)
        self.assertIn("unsupported_type", first["reasons"])
        self.assertEqual(second["checked"], 1, "두 번째 실행은 막힌 5건을 건너뛰고 아래 글로 내려간다")
        self.assertEqual(second["filled"], 1)
        with db.session() as conn:
            row = db.get_post(conn, self.supported_id)
        self.assertIsInstance(row["card"], dict)
        self.assertIn("확인할 것", row["market_impact"])

    def test_skip_state_is_persisted_and_expires(self) -> None:
        self._seed()
        state_path = Path(self.tmp.name) / "backfill_state.json"
        with mock.patch.object(collector, "dart_report_text", return_value=SUPPLY_TEXT), \
                mock.patch.object(collector.time, "sleep", return_value=None):
            with db.session() as conn:
                collector.backfill_cards(conn, limit=5, state_path=state_path)
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(len(saved), 5)
        self.assertTrue(all(v["reason"] == "unsupported_type" for v in saved.values()))
        self.assertEqual(sorted(collector._backfill_excluded_ids(saved)), sorted(int(k) for k in saved))
        old = {k: {"reason": v["reason"], "at": "2020-01-01T00:00:00+09:00"} for k, v in saved.items()}
        self.assertEqual(collector._backfill_excluded_ids(old), [],
                         "한 달이 지난 기록은 다시 시도한다")

    def test_gate_failure_retries_after_three_days(self) -> None:
        now = config.now_kst()
        fresh = {"7": {"reason": "gate:numbers_empty", "at": config.iso_kst(now - timedelta(hours=10))}}
        stale = {"7": {"reason": "gate:numbers_empty", "at": config.iso_kst(now - timedelta(hours=80))}}
        self.assertEqual(collector._backfill_excluded_ids(fresh), [7])
        self.assertEqual(collector._backfill_excluded_ids(stale), [])

    def test_state_file_lives_next_to_db(self) -> None:
        path = collector._backfill_state_path()
        self.assertEqual(path.name, collector.CARD_BACKFILL_STATE_NAME)
        self.assertEqual(path.parent, Path(config.DB_PATH).parent)

    def test_candidates_honour_exclude_ids(self) -> None:
        self._seed()
        with db.session() as conn:
            all_rows = db.card_backfill_candidates(conn, days=10, limit=10)
            excluded = [int(row["id"]) for row in all_rows[:5]]
            rest = db.card_backfill_candidates(conn, days=10, limit=10, exclude_ids=excluded)
            pending = db.card_backfill_pending(conn, days=10, exclude_ids=excluded)
        self.assertEqual(len(all_rows), 6)
        self.assertEqual([int(r["id"]) for r in rest], [self.supported_id])
        self.assertEqual(pending, 1)


class EnglishSummaryTest(_DbCase):
    """원문 영어 문장은 3줄 요약·핵심 수치에 남기지 않는다."""

    def test_fact_sentences_drop_english(self) -> None:
        self.assertEqual(content.fact_sentences(ENGLISH_8K, 2), [])
        korean = content.fact_sentences(SUPPLY_TEXT, 2)
        self.assertTrue(korean and all(content.HANGUL_CHAR_RE.search(line) for line in korean))

    def test_figure_line_keeps_only_numbers(self) -> None:
        line = content.english_figure_line(ENGLISH_8K)
        self.assertTrue(line.startswith("원문 표기 수치 —"))
        self.assertIn("$13,000,000,000", line)
        self.assertIn("0.75%", line)
        self.assertNotIn("completed", line)

    def test_fact_or_figure_falls_back_to_numbers(self) -> None:
        lines = content.fact_or_figure(ENGLISH_8K, 2)
        self.assertEqual(len(lines), 1)
        self.assertIn("원문 표기 수치", lines[0])

    def test_sec_post_summary_has_no_english(self) -> None:
        company = {"cik": "1018724", "name": "Amazon.com, Inc.", "name_ko": "아마존",
                   "ticker": "AMZN", "sector": "이커머스"}
        filing = {"form": "8-K", "items": "1.01,2.03", "filingDate": "2026-12-04",
                  "reportDate": "2026-12-04", "acceptanceDateTime": "2026-12-04T22:05:00Z",
                  "accessionNumber": "0001018724-26-000123", "index_url": "https://www.sec.gov/x"}
        with mock.patch.object(content.card_schema, "sec_card", return_value=(None, None)):
            post = content.sec_post(company, filing, VERIFIED, ENGLISH_8K)
        for line in post["summary_lines"] + post["key_numbers"]:
            self.assertFalse(db.is_english_fact_line(line), line)
        self.assertIn("원문 표기 수치", " ".join(post["summary_lines"] + post["key_numbers"]))
        self.assertEqual(content.quality_gate(post), "published",
                         "영어 본문이어도 수치가 있으면 예전처럼 발행한다")

    def test_stored_post_rewrite_is_idempotent(self) -> None:
        post = _dart_post(0, "아마존(AMZN), 8-K 수시공시 제출", "20261204000652")
        post.update({"category": "us-stock", "source_name": "미 SEC EDGAR",
                     "summary_lines": ["아마존(AMZN)이 8-K를 제출했습니다.",
                                       "(the “Company”) completed its private offering of $13,000,000,000.",
                                       "영향 자산: AMZN"],
                     "key_numbers": ["(the “Company”) completed its offering of $13,000,000,000."],
                     "published_at": config.iso_kst(config.now_kst())})
        with db.session() as conn:
            post_id, _ = db.insert_post(conn, post)
        with db.session() as conn:
            first = collector.rewrite_english_facts(conn)
            second = collector.rewrite_english_facts(conn)
            row = db.get_post(conn, post_id)
        self.assertEqual(first["rewritten"], 1)
        self.assertEqual(second["rewritten"], 0, "두 번째 실행은 고칠 글이 없다(멱등)")
        self.assertFalse(any(db.is_english_fact_line(line)
                             for line in row["summary_lines"] + row["key_numbers"]))
        self.assertTrue(any("원문 표기 수치" in line for line in row["summary_lines"]), row["summary_lines"])


class CtaTapTest(unittest.TestCase):
    """모든 가입 링크가 버튼 이름을 남기고, 공통 집계가 세 페이지에서 산다."""

    PAGES = ("index.html", "post.html", "briefing.html", "signup.html")

    def _page(self, name: str) -> str:
        return (config.PUBLIC_DIR / name).read_text(encoding="utf-8")

    def test_every_signup_link_is_named(self) -> None:
        missing: list[str] = []
        for page in self.PAGES:
            for tag in re.findall(r"<a\b[^>]*signup\.html[^>]*>", self._page(page)):
                if "data-cta" not in tag:
                    missing.append(f"{page}: {tag[:70]}")
        self.assertEqual(missing, [])

    def test_track_js_installs_click_tracking(self) -> None:
        track_js = (config.PUBLIC_DIR / "assets" / "track.js").read_text(encoding="utf-8")
        self.assertIn("function watchClicks", track_js)
        self.assertIn("function ctaIdFor", track_js)
        self.assertIn("watchClicks()", track_js)
        self.assertIn('params.get("cta_id") || params.get("from")', track_js)

    def test_briefing_tracker_survives_defer(self) -> None:
        brief = self._page("briefing.html")
        self.assertNotIn("var T = window.ClareDEXTrack || null", brief)
        self.assertIn("function tracker()", brief)
        self.assertIn("pendingTrack", brief, "파싱 시점에 보낸 이벤트는 담아 뒀다가 보낸다")
        self.assertIn("sendTrack", brief)

    def test_new_cta_labels_exist(self) -> None:
        for key in ("header_signup", "footer_signup", "featured_cta", "convert_bar",
                    "post_signup", "briefing_signup", "signup_alert_preset"):
            self.assertTrue(db.CTA_LABELS.get(key), key)
            self.assertTrue(db._CTA_ID_RE.match(key), key)

    def test_derived_ids_are_valid(self) -> None:
        for key in ("header_signup", "post_signup"):
            self.assertEqual(db.normalize_cta_id("cta_click", key), key)
        self.assertEqual(db.normalize_cta_id("cta_click", "무료 가입하기"), "cta_other")


class CardBackfillLiveShapeTest(_DbCase):
    """과거 백필이 실제로 카드를 만들 수 있는지 — 공급계약 원문 표 1건."""

    def test_supply_contract_card_is_created(self) -> None:
        with db.session() as conn:
            post_id, _ = db.insert_post(
                conn, _dart_post(0, "비츠로시스 [기재정정]단일판매ㆍ공급계약체결", "20261204900746"))
        with mock.patch.object(collector, "dart_report_text", return_value=SUPPLY_TEXT), \
                mock.patch.object(collector.time, "sleep", return_value=None):
            with db.session() as conn:
                result = collector.backfill_cards(conn, limit=1,
                                                  state_path=Path(self.tmp.name) / "s.json")
        self.assertEqual(result["filled"], 1)
        with db.session() as conn:
            row = db.get_post(conn, post_id)
        self.assertEqual(row["card_version"], card.CARD_VERSION if hasattr(card, "CARD_VERSION") else row["card_version"])
        self.assertTrue(any("매출액 대비" in str(n) for n in row["key_numbers"]))


class ShockStageUpgradeTest(_DbCase):
    """같은 날 같은 방향 급변 글은 단계가 올라가면 새 글 대신 그 글을 갱신한다.

    라이브 증상(2026-12-06): BTC +8.37% 인데 화면의 급변 글은 12:30 의 +3.71% 그대로였다.
    찾기 키는 규칙 id(`btc_surge`)로 만들어지는데 확인 코드는 방향 이름(`rise`)을 써서
    상승 글을 영영 못 찾았고, 새 글은 같은 source_hash 로 중복 처리돼 버려졌다.
    """

    def _shock_post(self, direction_suffix: str, stage: int, day: str = "2026-12-06") -> int:
        url = ("https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH"
               f"#claredex-shock-{day}-btc_{direction_suffix}")
        post = _dart_post(0, f"BTC, 전일 종가 대비 +3.71% 급등", f"2026120400{stage}")
        post.update({
            "category": "coin", "source_name": "업비트", "source_url": url,
            "source_hash": content.sha256_url(url), "topic": "market-shock",
            "title": f"BTC, 전일 종가 대비 +3.71% 급등 (61,560,000원)",
            "published_at": f"{day}T12:30:00+09:00",
            "card": {"one_line": f"BTC +3.71% — ±{stage}% 상승 단계", "stage": stage,
                     "direction": "rise", "affected": [{"symbol": "BTC/KRW"}]},
            "affected_assets": ["BTC"],
        })
        with db.session() as conn:
            post_id, _ = db.insert_post(conn, post)
        return post_id

    def test_rise_uses_surge_key(self) -> None:
        post_id = self._shock_post("surge", 3)
        with db.session() as conn:
            found = db.find_shock_post(conn, "2026-12-06", "BTC", "rise")
            other = db.find_shock_post(conn, "2026-12-06", "BTC", "drop")
            missing = db.find_shock_post(conn, "2026-12-05", "BTC", "rise")
        self.assertIsNotNone(found, "상승(rise)은 surge 키 글을 찾아야 한다")
        self.assertEqual(int(found["id"]), post_id)
        self.assertIsNone(other, "반대 방향 글은 덮지 않는다")
        self.assertIsNone(missing)

    def test_drop_still_matches(self) -> None:
        post_id = self._shock_post("drop", 7)
        with db.session() as conn:
            found = db.find_shock_post(conn, "2026-12-06", "BTC", "drop")
        self.assertIsNotNone(found)
        self.assertEqual(int(found["id"]), post_id)

    def test_stage_upgrade_updates_same_post(self) -> None:
        post_id = self._shock_post("surge", 3)
        with db.session() as conn:
            found = db.find_shock_post(conn, "2026-12-06", "BTC", "rise")
            old_stage = int((found.get("card") or {}).get("stage") or 0)
            new_stage = card.coin_stage(8.37)
            self.assertGreater(new_stage, old_stage)
            db.update_shock_post(conn, post_id, title="BTC, 전일 종가 대비 +8.37% 급등 (64,327,000원)",
                                 conclusion="BTC +8.37% — ±7% 상승 단계",
                                 summary_lines=["BTC +8.37%"], key_numbers=[],
                                 market_impact="확인할 것", importance="S",
                                 card={"one_line": "BTC +8.37% — ±7% 상승 단계", "stage": new_stage,
                                       "direction": "rise"},
                                 tags=["BTC"], published_at="2026-12-06T21:50:00+09:00")
            row = db.get_post(conn, post_id)
        self.assertIn("+8.37%", row["title"])
        self.assertEqual(row["card"]["stage"], 7)

"""5회차 반복 업그레이드 — 내 포지션 시장관점 진단 · 주말 공시 요약 공백 · 같은 공시 두 글.

1) 포지션 진단: 입력값·시장값으로만 위험 숫자를 계산하고, 생성 문장은 금지어 필터를 통과한다.
   비가입자 응답에는 체크포인트 본문이 담기지 않는다.
2) 업로드: 8MB·JPG/PNG/WEBP, 개인 식별 값은 버리고 마스킹한다. 원본 이미지는 저장하지 않는다.
3) 공시 요약(B-21): 마지막 요약 이후 접수분을 누적해 주말·월요일 아침 공백을 없앤다.
4) 같은 공시 두 글(B-20): 접수문과 카드문이 겹치면 카드문 하나만 남긴다(삭제 아님, 숨김).

실행:
    python3 -m pytest tests/test_round5_upgrade.py -q
"""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import config
import content
import db
import digest
import position_diag

VERIFIED = "2026-12-06T22:00:00+09:00"

MARKET = {
    "items": [
        {"key": "btc_krw", "label": "BTC/KRW", "value": 64_000_000, "display": "64,000,000원",
         "delta": -7.1, "delta_unit": "%", "source": "업비트",
         "source_url": "https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH",
         "as_of": "2026-12-06T22:00:00+09:00"},
        {"key": "kimchi_premium", "label": "김치프리미엄", "value": 4.0, "display": "+4.00%",
         "source": "업비트·Binance.US·USD/KRW", "as_of": "2026-12-06T22:00:00+09:00"},
        {"key": "long_short", "label": "BTC 롱/숏", "value": 2.52, "display": "72 : 28",
         "source": "OKX 계정 비율", "as_of": "2026-12-06T21:00:00+09:00"},
        {"key": "funding_rate", "label": "BTC 펀딩비", "value": -0.0092, "display": "-0.0092%",
         "source": "OKX BTC-USDT 무기한", "as_of": "2026-12-06T22:00:00+09:00",
         "next_at": "2026-12-07T01:00:00+09:00"},
        {"key": "open_interest", "label": "BTC 미결제약정", "value": 31332.84, "display": "31,333 BTC",
         "source": "OKX BTC-USDT 무기한", "as_of": "2026-12-06T22:00:00+09:00"},
    ],
    "values": {"btc_prev_close": 68_900_000, "btc_high_24h": 69_500_000,
               "btc_low_24h": 63_000_000, "funding_pct": -0.0092,
               "open_interest_btc": 31332.84, "long_pct": 71.6},
}

FIELDS = {"exchange": "업비트", "symbol": "BTC", "side": "long", "entry": 68_000_000,
          "current": 64_000_000, "leverage": 10, "margin": 1_000_000, "pnl": -600_000,
          "liq": 61_200_000}


class _DbCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._db, self._data = config.DB_PATH, config.DATA_DIR
        config.DB_PATH = Path(self.tmp.name) / "r5.db"
        config.DATA_DIR = Path(self.tmp.name)
        with db.session() as conn:
            db.init_db(conn)

    def tearDown(self) -> None:
        config.DB_PATH, config.DATA_DIR = self._db, self._data
        self.tmp.cleanup()


class RiskMathTest(unittest.TestCase):
    def test_long_distance_leverage_and_pnl(self) -> None:
        built = position_diag.build_result(FIELDS, MARKET)
        risk = built["risk"]
        self.assertAlmostEqual(risk["liq_distance_pct"], (64_000_000 - 61_200_000) / 64_000_000 * 100)
        self.assertAlmostEqual(risk["effective_leverage"], 10.0)
        self.assertEqual(risk["notional"], 10_000_000)
        self.assertAlmostEqual(risk["pnl_pct"], -60.0)      # -600,000 ÷ 1,000,000
        self.assertEqual(risk["liq_source"], "입력값")
        self.assertFalse(risk["liq_side_mismatch"])
        self.assertIsNotNone(risk["liq_vs_range"])

    def test_short_direction_and_calculated_liq(self) -> None:
        fields = {"exchange": "바이낸스", "symbol": "ETH", "side": "short", "entry": 100.0,
                  "current": 105.0, "leverage": 10.0, "margin": 100.0}
        built = position_diag.build_result(fields, {"items": [], "values": {}})
        risk = built["risk"]
        self.assertAlmostEqual(risk["liq"], 110.0)
        self.assertEqual(risk["liq_source"], "계산값(수수료·유지증거금 제외)")
        self.assertGreater(risk["liq_distance_pct"], 0)
        self.assertAlmostEqual(risk["pnl_pct"], -50.0)

    def test_wrong_side_liq_is_flagged(self) -> None:
        fields = dict(FIELDS, side="long", liq=70_000_000)  # 롱인데 청산가가 위
        built = position_diag.build_result(fields, MARKET)
        self.assertTrue(built["risk"]["liq_side_mismatch"])


class ComplianceAndPrivacyTest(unittest.TestCase):
    def test_generated_checkpoints_have_no_banned_words(self) -> None:
        built = position_diag.build_result(FIELDS, MARKET)
        cps = position_diag.build_checkpoints(built["fields"], built["risk"], built["snap"],
                                              None, built["events"])
        text = json.dumps(cps, ensure_ascii=False)
        self.assertEqual(position_diag.banned_hits(text), [])
        self.assertIn("핵심포인트", cps["title"])
        self.assertTrue(cps["scenarios"])

    def test_disclaimer_is_not_flagged(self) -> None:
        self.assertEqual(position_diag.check_display_copy(position_diag.DISCLAIMER), [])

    def test_public_result_never_carries_checkpoints(self) -> None:
        built = position_diag.build_result(FIELDS, MARKET)
        public = position_diag.public_result("token_1234567890abcd", FIELDS, built["risk"],
                                             built["snap"], None, built["events"], VERIFIED, "manual")
        self.assertNotIn("checkpoints", public)
        blob = json.dumps(public, ensure_ascii=False)
        self.assertNotIn("청산가 방향", blob)
        self.assertNotIn("scenarios", public)
        self.assertIn("핵심포인트", public["locked"]["title"])
        self.assertIn("휴대폰 인증(10초)", public["locked"]["cta"])

    def test_market_map_links_position_to_market_in_three_lines(self) -> None:
        built = position_diag.build_result(FIELDS, MARKET)
        mp = position_diag.build_market_map(FIELDS, built["risk"], built["snap"])
        self.assertIsNotNone(mp)
        self.assertEqual(mp["title"], "내 포지션 기준 시장 지도")
        self.assertEqual([line["no"] for line in mp["lines"]], ["01", "02", "03"])
        joined = " ".join(line["text"] for line in mp["lines"])
        self.assertIn("10.00배", joined)
        self.assertIn("10.16%", joined)
        self.assertIn("72%", joined)
        self.assertIn("+4.00%", joined)
        self.assertEqual(position_diag.banned_hits(json.dumps(mp, ensure_ascii=False)), [])

    def test_market_map_falls_back_when_market_is_empty(self) -> None:
        bare = {"exchange": "바이낸스", "symbol": "ETH", "side": "short", "entry": 3000.0,
                "current": 3100.0, "leverage": 10.0, "margin": 1000.0}
        built = position_diag.build_result(bare, {"items": [], "values": {}})
        mp = position_diag.build_market_map(bare, built["risk"], built["snap"])
        self.assertIsNotNone(mp)
        self.assertGreaterEqual(len(mp["lines"]), 2)
        labels = [line["label"] for line in mp["lines"]]
        self.assertEqual(len(labels), len(set(labels)), "같은 줄이 두 번 들어가지 않는다")
        too_thin = {"symbol": "XRP", "side": "long", "current": 100.0}
        thin = position_diag.build_result(too_thin, {"items": [], "values": {}})
        self.assertIsNone(position_diag.build_market_map(too_thin, thin["risk"], thin["snap"]))

    def test_checkpoint_teaser_uses_free_numbers_not_body(self) -> None:
        built = position_diag.build_result(FIELDS, MARKET)
        post_events = [{"title": "BTC, 전일 종가 대비 -7.09% 급락", "verified_at": VERIFIED}]
        teaser = position_diag.build_checkpoint_teaser(FIELDS, built["risk"], built["snap"], post_events)
        self.assertEqual(len(teaser["lines"]), 3)
        self.assertIn("모르고 버티면", teaser["head"])
        joined = " ".join(teaser["lines"])
        self.assertIn("72", joined)
        self.assertIn("+4.00%", joined)
        self.assertNotIn("BTC, 전일 종가", joined, "같은 종목 글 제목을 일정으로 쓰지 않는다")
        self.assertNotIn("청산 거리는", joined)
        self.assertEqual(position_diag.banned_hits(joined + teaser["head"]), [])

    def test_public_result_carries_map_and_teaser_without_body(self) -> None:
        built = position_diag.build_result(FIELDS, MARKET)
        public = position_diag.public_result("token_abcdefghijklmnop", FIELDS, built["risk"],
                                             built["snap"], None, built["events"], VERIFIED, "manual")
        self.assertIsNotNone(public["market_map"])
        self.assertEqual(len(public["locked"]["teaser"]), 3)
        blob = json.dumps(public, ensure_ascii=False)
        self.assertNotIn("청산 거리는", blob)
        self.assertNotIn("과거 사례이며 미래를 예측하지 않습니다", blob)
        self.assertEqual(position_diag.banned_hits(blob), [])

    def test_clean_extraction_drops_identity_fields(self) -> None:
        fields, masked = position_diag.clean_extraction({
            "symbol": "BTC", "side": "long", "entry": "64,000,000", "current": "63,000,000",
            "leverage": "10", "margin": "1,000,000", "liq": "59,000,000",
            "uid": "abc12345", "account": "123-456-789", "balance": 99_999_999,
            "order_id": "ORD-2026-...", "name": "홍길동",
        })
        self.assertEqual(set(fields), {"symbol", "side", "entry", "current", "leverage",
                                       "margin", "liq", "market_type"})
        for key in ("uid", "account", "balance", "order_id", "name"):
            self.assertNotIn(key, fields)

    def test_mask_pii(self) -> None:
        text, count = position_diag.mask_pii("010-1234-5678 foo@bar.com 1234567890123")
        self.assertGreaterEqual(count, 3)
        self.assertNotIn("010-1234-5678", text)
        self.assertNotIn("foo@bar.com", text)

    def test_privacy_prepare_strips_metadata_and_resizes(self) -> None:
        import io
        from PIL import Image
        src = io.BytesIO()
        Image.new("RGB", (2400, 1200), "#101010").save(src, "PNG")
        prepared, mime = position_diag.privacy_prepare_image(src.getvalue(), "image/png")
        self.assertEqual(mime, "image/jpeg")
        with Image.open(io.BytesIO(prepared)) as img:
            self.assertLessEqual(max(img.size), 1600)
            self.assertEqual(img.info.get("exif"), None)

    def test_sniff_mime_rejects_other_files(self) -> None:
        self.assertEqual(position_diag.sniff_mime(b"\xff\xd8\xff\xe0" + b"0" * 20), "image/jpeg")
        self.assertEqual(position_diag.sniff_mime(b"GIF89a" + b"0" * 20), "")
        self.assertEqual(position_diag.MAX_IMAGE_BYTES, 8 * 1024 * 1024)

    def test_vision_without_key_is_unavailable(self) -> None:
        import os
        saved = {name: os.environ.pop(name, None) for name in
                 ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY")}
        try:
            result = position_diag.extract_with_vision(b"x", "image/png")
        finally:
            for name, value in saved.items():
                if value is not None:
                    os.environ[name] = value
        self.assertFalse(result["available"])
        self.assertEqual(result["error"], "vision_key_missing")


class DiagStoreTest(_DbCase):
    def test_store_count_and_purge(self) -> None:
        built = position_diag.build_result(FIELDS, MARKET)
        with db.session() as conn:
            token = position_diag.new_token()
            position_diag.store_diag(conn, token, FIELDS, built, "pos_head_a", "manual", False)
            self.assertEqual(db.position_today_count(conn), 1)
            row = db.get_position_diag(conn, token)
            self.assertEqual(row["symbol"], "BTC")
            self.assertNotIn("image", row["payload"])
            card_path = config.PUBLIC_DIR / "images" / "position" / f"{token}.png"
            card_path.parent.mkdir(parents=True, exist_ok=True)
            card_path.write_bytes(b"png")
        # 8일 전 행은 purge 에서 지운다.
        with db.session() as conn:
            old = (config.now_kst() - timedelta(days=8)).isoformat()
            conn.execute("UPDATE position_diags SET created_at = ?", (old,))
            conn.commit()
            self.assertGreaterEqual(db.purge_position_diags(conn, 7), 1)
            self.assertIsNone(db.get_position_diag(conn, token))
            self.assertFalse(card_path.exists())

    def test_admin_stats_funnel_and_headline(self) -> None:
        with db.session() as conn:
            for stage, sid in (("position_headline_view", "session1"), ("position_start", "session1"),
                               ("position_result", "session1"), ("position_unlock", "session1")):
                db.record_visitor_event(conn, visitor_id="visitor1", session_id=sid, stage=stage,
                                        path="/", detail_title="pos_head_a")
            row = db.position_admin_stats(conn, days=14)
            self.assertEqual(row["total"], 0)
            funnel = {item["stage"]: item for item in row["funnel"]}
            self.assertEqual(funnel["position_start"]["sessions"], 1)
            self.assertEqual(funnel["position_unlock"]["events"], 1)
            self.assertEqual(row["headline"][0]["variant"], "pos_head_a")
            self.assertEqual(row["headline"][0]["views"], 1)


def _fake_store(conn, posts, max_new=None):
    """카드 이미지를 실제 디렉터리에 쓰지 않는 테스트용 저장기."""
    new_posts, duplicates = [], 0
    for post in posts:
        post.setdefault("created_at", config.iso_kst())
        post.setdefault("status", "published")
        post_id, created = db.insert_post(conn, post)
        if created:
            new_posts.append(db.get_post(conn, int(post_id)))
        else:
            duplicates += 1
    return new_posts, duplicates, []


def _dart(company: str, title: str, day: str, card: dict | None = None, tag: str = "") -> dict:
    url = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={company}{day}{tag}"
    return {"title": title, "category": "kr-stock", "source_name": "금감원 DART",
            "source_grade": "1차 공식", "source_url": url,
            "source_hash": content.sha256_url(url), "verified_at": f"{day}T10:30:00+09:00",
            "summary_lines": ["한 줄"], "market_impact": "확인할 것 — 원문 표 확인.",
            "tags": [company, "국내주식"], "published_at": f"{day}T10:30:00+09:00",
            "topic": "kr-filing", "importance": "A", "conclusion": "접수 안내",
            "key_numbers": [], "affected_assets": [company], "created_at": f"{day}T10:30:00+09:00",
            "status": "published", "card": card, "card_version": "v1" if card else None}


class DigestWindowTest(_DbCase):
    """B-21 — 마지막 요약 이후 접수분을 누적해 주말 공백을 없앤다."""

    def _seed(self, company: str, day: str, tag: str) -> int:
        with db.session() as conn:
            post_id, created = db.insert_post(conn, _dart(company, f"{company} 단일판매ㆍ공급계약체결",
                                                          day, tag=tag))
        self.assertTrue(created)
        return int(post_id)

    def test_weekend_window_accumulates_after_last_digest(self) -> None:
        friday = "2026-12-04"
        self._seed("서한", friday, "fri")
        self._seed("두산", "2026-12-05", "sat1")
        self._seed("한화", "2026-12-05", "sat2")
        self._seed("라닉스", "2026-12-06", "sun1")
        with db.session() as conn:
            conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url,"
                " source_hash, verified_at, summary_lines, market_impact, tags, created_at,"
                " published_at, topic, importance, status, dedupe_key)"
                " VALUES ('12월 4일 국내 공시 요약 — 1건','kr-stock','금감원 DART','1차 공식',"
                " 'https://dart.fss.or.kr/','hash-digest-fri',?, '[]','—','[]',?,?,"
                " 'daily-digest','A','published','dart-digest:2026-12-04')",
                (VERIFIED, VERIFIED, VERIFIED))
            conn.commit()
            now = datetime(2026, 12, 7, 8, 5, tzinfo=config.KST)
            self.assertEqual(digest.window(conn, now), ("2026-12-05", "2026-12-06"))
            result = digest.publish_due(conn, now=now, store=_fake_store)
            self.assertTrue(result["created"], result)
            self.assertEqual(result["total"], 3)
            row = db.get_post(conn, result["post_id"])
        self.assertIn("12월 5~6일", row["title"])
        self.assertIn("3건", row["title"])
        self.assertEqual(row["dedupe_key"], "dart-digest:2026-12-05_2026-12-06")

    def test_single_day_threshold_still_blocks_thin_digest(self) -> None:
        self._seed("서한", "2026-12-05", "only")
        with db.session() as conn:
            now = datetime(2026, 12, 6, 8, 5, tzinfo=config.KST)
            result = digest.publish_due(conn, now=now, store=_fake_store)
        self.assertFalse(result["created"])
        self.assertIn("최소", result["reason"])


class DartDuplicateTest(_DbCase):
    """B-20 — 같은 사건의 접수문·카드문이 두 글으로 남지 않는다."""

    def test_card_post_wins_over_receipt_post(self) -> None:
        day = "2026-12-04"
        card = content.card_schema.make_card(
            card_type="dart-rights", one_line="서울전자통신, 232억 유상증자",
            what_happened="원문 표", importance="A",
            numbers=[{"label": "신주", "actual": 1, "unit": "주"}])
        with db.session() as conn:
            first, made1 = db.insert_post(conn, _dart("서울전자통신", "서울전자통신 유상증자결정",
                                                      day, tag="a"))
            second, made2 = db.insert_post(conn, _dart("서울전자통신", "서울전자통신, 232억 유상증자 결정",
                                                       day, card=card, tag="b"))
        self.assertTrue(made1)
        self.assertTrue(made2, "카드문이 나중에 오면 카드문을 저장하고 접수문은 숨긴다")
        self.assertIsNotNone(second)
        with db.session() as conn:
            receipt = db.get_post(conn, int(first))
            carded = db.get_post(conn, int(second))
        self.assertEqual(receipt["status"], "hidden")
        self.assertEqual(carded["status"], "published")

    def test_maintenance_hides_old_receipt_post(self) -> None:
        day = "2026-12-04"
        card = content.card_schema.make_card(
            card_type="dart-rights", one_line="서울전자통신, 232억 유상증자",
            what_happened="원문 표", importance="A",
            numbers=[{"label": "신주", "actual": 1, "unit": "주"}])
        with db.session() as conn:
            # 예전에 이미 두 글이 저장된 상태를 만든다(중복 방지 이전 데이터).
            receipt, _ = db.insert_post(conn, _dart("서울전자통신", "서울전자통신 유상증자결정",
                                                    day, tag="a"))
            carded = _dart("서울전자통신", "서울전자통신, 232억 유상증자 결정", day, card=card, tag="b")
            conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url,"
                " source_hash, verified_at, summary_lines, market_impact, tags, created_at,"
                " published_at, topic, importance, status, affected_assets, card)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (carded["title"], carded["category"], carded["source_name"], carded["source_grade"],
                 carded["source_url"], carded["source_hash"], carded["verified_at"], "[]",
                 carded["market_impact"], "[]", carded["created_at"], carded["published_at"],
                 carded["topic"], "A", "published", json.dumps(["서울전자통신"], ensure_ascii=False),
                 json.dumps(card, ensure_ascii=False)))
            conn.commit()
            result = db.dedupe_dart_posts(conn)
            receipt_row = db.get_post(conn, int(receipt))
        self.assertEqual(result["hidden"], 1)
        self.assertEqual(receipt_row["status"], "hidden")


if __name__ == "__main__":
    unittest.main()

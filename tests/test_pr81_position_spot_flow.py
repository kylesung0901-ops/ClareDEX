"""v68 — 포지션 진단: 현물/선물 분류 · 업로드 완료 표시 · 현재가 자동 입력 · 관점 확인 순서도.

사용자 지시(2026-12-07):
- 올린 캡처가 선물이면 레버리지·청산가를 읽어 선물로, 아니면 현물로 자동 분류해 그대로 계산한다.
- 현물은 레버리지·청산가를 묻지 않고 1.00배·청산 없음으로 계산한다.
- 현재가는 실시간 시세로 채우고, 사용자가 고친 값은 덮지 않는다.
- 비가입자에게는 핵심포인트·순서도 본문을 0바이트로 내려주고, 휴대폰 OTP 가입 CTA 로 잇는다.

실행:
    python3 -m pytest tests/test_pr81_position_spot_flow.py -q
"""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

import config
import db
import position_diag
import server

VERIFIED = "2026-12-07T00:10:00+09:00"

MARKET = {
    "items": [
        {"key": "btc_krw", "label": "BTC/KRW", "value": 64_000_000, "display": "64,000,000원",
         "delta": -7.1, "delta_unit": "%", "source": "업비트",
         "source_url": "https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH",
         "as_of": VERIFIED},
        {"key": "btc_usd", "label": "BTC/USD", "value": 45_000.0, "display": "$45,000",
         "source": "Binance", "as_of": VERIFIED},
        {"key": "usdkrw", "label": "USD/KRW", "value": 1_420.0, "display": "1,420.0원",
         "source": "exchangerate-api", "as_of": VERIFIED},
        {"key": "kimchi_premium", "label": "김치프리미엄", "value": 4.0, "display": "+4.00%",
         "source": "업비트·Binance.US·USD/KRW", "as_of": VERIFIED},
        {"key": "long_short", "label": "BTC 롱/숏", "value": 2.52, "display": "72 : 28",
         "source": "OKX 계정 비율", "as_of": VERIFIED},
        {"key": "funding_rate", "label": "BTC 펀딩비", "value": -0.0092, "display": "-0.0092%",
         "source": "OKX BTC-USDT 무기한", "as_of": VERIFIED, "next_at": "2026-12-07T09:00:00+09:00"},
    ],
    "values": {"btc_prev_close": 68_900_000, "btc_high_24h": 69_500_000,
               "btc_low_24h": 63_000_000, "funding_pct": -0.0092,
               "open_interest_btc": 31332.84, "long_pct": 71.6},
}

SPOT = {"exchange": "업비트", "symbol": "BTC", "market_type": "spot", "entry": 68_000_000,
        "current": 64_000_000, "size": 0.1}
FUT = {"exchange": "업비트", "symbol": "BTC", "market_type": "futures", "side": "long",
       "entry": 68_000_000, "current": 64_000_000, "leverage": 10, "margin": 1_000_000,
       "liq": 61_200_000}


class MarketTypeDetectionTest(unittest.TestCase):
    def test_vision_prompt_asks_for_market_type(self) -> None:
        prompt = position_diag.VISION_PROMPT
        self.assertIn("market_type", prompt)
        self.assertIn("futures", prompt)
        self.assertIn("spot", prompt)
        self.assertIn("Liq. Price", prompt)

    def test_leverage_and_liquidation_become_futures(self) -> None:
        fields, _ = position_diag.clean_extraction(
            {"symbol": "BTC", "side": "long", "leverage": "40", "liq": "59,000,000",
             "entry": "64,000,000", "current": "63,200,000", "margin": "1,000,000"})
        self.assertEqual(fields["market_type"], "futures")
        self.assertEqual(fields["side"], "long")
        self.assertEqual(fields["leverage"], 40.0)

    def test_explicit_spot_drops_futures_fields(self) -> None:
        fields, _ = position_diag.clean_extraction(
            {"symbol": "ETH", "market_type": "spot", "entry": "3,000,000", "current": "2,900,000",
             "size": "0.5", "leverage": "10", "liq": "2,700,000", "side": "long", "margin": "500000"})
        self.assertEqual(fields["market_type"], "spot")
        for key in ("leverage", "liq", "side", "margin"):
            self.assertNotIn(key, fields)
        self.assertEqual(fields["size"], 0.5)
        self.assertEqual(fields["entry"], 3_000_000.0)

    def test_ready_and_missing_fields_differ_by_market(self) -> None:
        self.assertTrue(position_diag.ready_for_analysis(
            {"symbol": "BTC", "current": 1, "market_type": "futures", "leverage": 10}))
        self.assertFalse(position_diag.ready_for_analysis(
            {"symbol": "BTC", "current": 1, "market_type": "futures"}))
        self.assertTrue(position_diag.ready_for_analysis(
            {"symbol": "BTC", "current": 1, "entry": 2, "market_type": "spot"}))
        self.assertEqual(position_diag.missing_fields(
            {"symbol": "BTC", "current": 1, "market_type": "spot"}), ["entry"])
        self.assertEqual(position_diag.missing_fields(
            {"symbol": "BTC", "current": 1, "market_type": "futures", "leverage": 5}), ["side"])

    def test_futures_without_market_type_keeps_old_behaviour(self) -> None:
        fields, _ = position_diag.clean_extraction({"symbol": "BTC", "side": "short", "leverage": 5})
        self.assertEqual(fields["market_type"], "futures")
        self.assertEqual(fields["side"], "short")


class SpotRiskTest(unittest.TestCase):
    def test_spot_is_one_x_and_has_no_liquidation(self) -> None:
        built = position_diag.build_result(SPOT, MARKET)
        risk = built["risk"]
        self.assertEqual(risk["market_type"], "spot")
        self.assertEqual(risk["market_label"], "현물")
        self.assertEqual(risk["effective_leverage"], 1.0)
        self.assertIsNone(risk["liq"])
        self.assertIsNone(risk["liq_distance_pct"])
        self.assertIsNone(risk["liq_source"])
        self.assertFalse(risk["liq_side_mismatch"])
        self.assertAlmostEqual(risk["pnl_pct"], (64_000_000 - 68_000_000) / 68_000_000 * 100)
        self.assertEqual(risk["notional"], 6_800_000.0)
        self.assertEqual(risk["qty"], 0.1)
        self.assertEqual(risk["evaluated_value"], 6_400_000.0)
        self.assertEqual(round(risk["range_position_pct"], 1), 15.4)

    def test_spot_uses_invested_when_quantity_is_missing(self) -> None:
        fields = dict(SPOT, size=None, invested=3_000_000)
        risk = position_diag.build_result(fields, MARKET)["risk"]
        self.assertEqual(risk["notional"], 3_000_000.0)
        self.assertAlmostEqual(risk["qty"], 3_000_000 / 68_000_000)
        self.assertEqual(risk["effective_leverage"], 1.0)

    def test_futures_numbers_are_unchanged(self) -> None:
        risk = position_diag.build_result(FUT, MARKET)["risk"]
        self.assertEqual(risk["market_label"], "선물 롱")
        self.assertAlmostEqual(risk["effective_leverage"], 10.0)
        self.assertAlmostEqual(risk["liq_distance_pct"], (64_000_000 - 61_200_000) / 64_000_000 * 100)
        self.assertFalse(risk["liq_side_mismatch"])


class SpotCopyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.built = position_diag.build_result(SPOT, MARKET)
        self.risk = self.built["risk"]
        self.snap = self.built["snap"]

    def test_spot_map_has_no_liquidation_and_passes_filter(self) -> None:
        mp = position_diag.build_market_map(SPOT, self.risk, self.snap)
        self.assertIsNotNone(mp)
        self.assertEqual(mp["sub"], "BTC 현물 · 내 숫자로 본 3줄")
        joined = " ".join(line["text"] for line in mp["lines"])
        self.assertIn("평균단가", joined)
        self.assertIn("-5.88%", joined)
        self.assertNotIn("청산선까지 거리", joined)
        self.assertIn("청산이 없습니다", mp["foot"])
        self.assertEqual(position_diag.banned_hits(json.dumps(mp, ensure_ascii=False)), [])

    def test_spot_checkpoints_are_about_average_price_not_liquidation(self) -> None:
        cps = position_diag.build_checkpoints(SPOT, self.risk, self.snap, None, [])
        labels = [group["label"] for group in cps["scenarios"]]
        self.assertIn("평균단가 대비 지금 자리", labels)
        self.assertIn("보유 숫자 점검", labels)
        self.assertNotIn("청산가 방향(하락) 시나리오", labels)
        text = json.dumps(cps, ensure_ascii=False)
        self.assertIn("강제청산이 없습니다", text)
        self.assertIn("보유 수량", text)
        self.assertEqual(position_diag.banned_hits(text), [])

    def test_spot_teaser_keeps_three_lines(self) -> None:
        teaser = position_diag.build_checkpoint_teaser(SPOT, self.risk, self.snap)
        self.assertEqual(len(teaser["lines"]), 3)
        self.assertIn("평균단가", teaser["lines"][0])
        self.assertIn("모르고 버티면", teaser["head"])
        self.assertNotIn("청산가", teaser["lines"][0])
        self.assertEqual(position_diag.banned_hits("\n".join(teaser["lines"]) + teaser["head"]), [])


class FlowchartTest(unittest.TestCase):
    def _flow(self, fields):
        built = position_diag.build_result(fields, MARKET)
        return position_diag.build_flowchart(fields, built["risk"], built["snap"], [])

    def test_futures_flowchart_has_four_steps_and_both_branches(self) -> None:
        fc = self._flow(FUT)
        self.assertEqual(fc["title"], "관점 확인 순서도")
        self.assertEqual([step["no"] for step in fc["steps"]], ["01", "02", "03", "04"])
        last = fc["steps"][-1]
        self.assertEqual(len(last["branches"]), 2)
        self.assertIn("상승 시", last["branches"][0]["label"])
        self.assertIn("하락 시", last["branches"][1]["label"])
        self.assertIn("청산가까지", json.dumps(fc["steps"][0], ensure_ascii=False))
        self.assertIn("선물 롱", fc["sub"])
        self.assertEqual(position_diag.banned_hits(json.dumps(fc, ensure_ascii=False)), [])

    def test_spot_flowchart_uses_average_price_and_still_branches(self) -> None:
        fc = self._flow(SPOT)
        blob = json.dumps(fc, ensure_ascii=False)
        self.assertEqual(fc["market_type"], "spot")
        self.assertIn("현물", fc["sub"])
        self.assertIn("평균단가", blob)
        self.assertIn("상승 시", blob)
        self.assertIn("하락 시", blob)
        self.assertNotIn("청산가까지", blob)
        self.assertEqual(position_diag.banned_hits(blob), [])

    def test_flowchart_never_carries_order_words(self) -> None:
        for fields in (SPOT, FUT):
            fc = self._flow(fields)
            text = " ".join([step["text"] for step in fc["steps"]] +
                            [v for step in fc["steps"] for v in step.get("values", [])] +
                            [b["text"] for step in fc["steps"] for b in step.get("branches", [])])
            for word in ("매수", "매도", "손절", "물타기", "확실", "보장"):
                self.assertNotIn(word, text)

    def test_branch_direction_follows_position_side(self) -> None:
        long_fc = self._flow(FUT)
        up, down = long_fc["steps"][-1]["branches"]
        self.assertIn("늘어나는", up["text"], "롱은 상승 시 청산 거리가 멀어진다")
        self.assertIn("줄어드는", down["text"], "롱은 하락 시 청산 거리가 줄어든다")
        short_fields = {"exchange": "바이낸스", "symbol": "BTC", "market_type": "futures",
                        "side": "short", "entry": 60_000_000, "current": 58_000_000,
                        "leverage": 10, "liq": 66_000_000}
        short_fc = self._flow(short_fields)
        up, down = short_fc["steps"][-1]["branches"]
        self.assertIn("줄어드는", up["text"], "숏은 상승 시 청산 거리가 줄어든다")
        self.assertIn("늘어나는", down["text"], "숏은 하락 시 청산 거리가 멀어진다")


class PublicGatingTest(unittest.TestCase):
    def test_public_result_never_has_flowchart_for_either_market(self) -> None:
        for fields in (SPOT, FUT):
            built = position_diag.build_result(fields, MARKET)
            public = position_diag.public_result("token_1234567890abcd", fields, built["risk"],
                                                 built["snap"], None, [], VERIFIED, "manual")
            self.assertNotIn("flowchart", public)
            blob = json.dumps(public, ensure_ascii=False)
            self.assertNotIn("현재 위치 · 변동폭", blob)
            self.assertNotIn("같은 숫자도 방향에 따라", blob)
            self.assertNotIn("steps", public)
        self.assertIn("휴대폰 인증(10초)", public["locked"]["cta"])
        self.assertEqual(public["locked"]["flowchart_title"], "관점 확인 순서도")

    def test_public_position_names_market_exactly(self) -> None:
        spot = position_diag.build_result(SPOT, MARKET)
        fut = position_diag.build_result(FUT, MARKET)
        spot_public = position_diag.public_result("t1", SPOT, spot["risk"], spot["snap"], None, [], VERIFIED, "manual")
        fut_public = position_diag.public_result("t2", FUT, fut["risk"], fut["snap"], None, [], VERIFIED, "manual")
        self.assertEqual(spot_public["position"]["market_label"], "현물")
        self.assertEqual(fut_public["position"]["market_label"], "선물 롱")

    def test_server_attaches_flowchart_only_for_members(self) -> None:
        src = (config.BASE_DIR / "server.py").read_text(encoding="utf-8")
        hits = [m.start() for m in re.finditer(r'public\["flowchart"\] =', src)]
        self.assertEqual(len(hits), 2, "analyze·결과 조회 두 경로에만 붙는다")
        for pos in hits:
            self.assertIn("if member:", src[max(0, pos - 400):pos])
        self.assertIn('"/api/market/quote"', src)


class QuotePriceTest(unittest.TestCase):
    def setUp(self) -> None:
        position_diag._QUOTE_CACHE.clear()
        self._sources = position_diag._quote_sources

    def tearDown(self) -> None:
        position_diag._quote_sources = self._sources
        position_diag._QUOTE_CACHE.clear()

    def test_exchange_quote_fills_price(self) -> None:
        def fake(symbol):
            return {"price": 45_000.0, "currency": "USDT", "source": "Binance", "source_url": ""}
        position_diag._quote_sources = lambda exchange: [fake]
        quote = position_diag.quote_price("btcusdt", "바이낸스", "futures", MARKET)
        self.assertTrue(quote["ok"])
        self.assertEqual(quote["symbol"], "BTC")
        self.assertEqual(quote["price"], 45_000.0)
        self.assertEqual(quote["currency"], "USDT")
        self.assertEqual(quote["source"], "Binance")

    def test_cache_prevents_second_external_call(self) -> None:
        calls = {"n": 0}

        def fake(symbol):
            calls["n"] += 1
            return {"price": 1.5, "currency": "USDT", "source": "OKX", "source_url": ""}
        position_diag._quote_sources = lambda exchange: [fake]
        position_diag.quote_price("SOL", "OKX", "futures", MARKET)
        position_diag.quote_price("SOL", "OKX", "futures", MARKET)
        self.assertEqual(calls["n"], 1)

    def test_fallback_uses_market_cache_and_marks_conversion(self) -> None:
        def boom(symbol):
            raise RuntimeError("blocked")
        position_diag._quote_sources = lambda exchange: [boom]
        quote = position_diag.quote_price("BTC", "업비트", "spot", MARKET)
        self.assertTrue(quote["ok"])
        self.assertEqual(quote["price"], 64_000_000.0)
        self.assertIn("캐시", quote["source"])
        usdt = position_diag.quote_price("BTC", "바이낸스", "futures", MARKET)
        self.assertTrue(usdt["ok"])
        self.assertEqual(usdt["price"], 45_000.0)

    def test_unavailable_does_not_invent_a_price(self) -> None:
        def boom(symbol):
            raise RuntimeError("blocked")
        position_diag._quote_sources = lambda exchange: [boom]
        quote = position_diag.quote_price("XRP", "바이낸스", "futures", {"items": [], "values": {}})
        self.assertFalse(quote["ok"])
        self.assertNotIn("price", quote)
        self.assertEqual(quote["code"], "quote_unavailable")

    def test_market_label_helper(self) -> None:
        self.assertEqual(position_diag.market_label("spot", "long"), "현물")
        self.assertEqual(position_diag.market_label("futures", "short"), "선물 숏")
        self.assertEqual(position_diag.market_label(None, None), "선물 롱")


class CounterTest(unittest.TestCase):
    """진단 배지 — 실제 누적 건수만, 10건 미만은 숨김. 무작위·가짜 숫자 없음."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._db, self._data = config.DB_PATH, config.DATA_DIR
        config.DB_PATH = Path(self.tmp.name) / "counter.db"
        config.DATA_DIR = Path(self.tmp.name)
        with db.session() as conn:
            db.init_db(conn)

    def tearDown(self) -> None:
        config.DB_PATH, config.DATA_DIR = self._db, self._data
        self.tmp.cleanup()

    def _store(self, count: int) -> None:
        built = position_diag.build_result(SPOT, MARKET)
        with db.session() as conn:
            for index in range(count):
                token = f"tok{index:02d}" + "x" * 18
                position_diag.store_diag(conn, token, SPOT, built, "pos_head_a", "manual", False)

    def test_under_ten_is_hidden(self) -> None:
        self._store(9)
        with db.session() as conn:
            self.assertEqual(db.position_total_count(conn), 9)
        self.assertEqual(server._ssr_position_count({"position": {"total": 9}}), "")
        self.assertEqual(server._ssr_position_count({"position": {"today": 3}}), "")

    def test_ten_or_more_shows_cumulative_total(self) -> None:
        self._store(10)
        with db.session() as conn:
            self.assertEqual(db.position_total_count(conn), 10)
        block = server._ssr_position_count({"position": {"total": 10}})
        self.assertIn("누적 10건 진단 완료", block)
        self.assertIn('data-position-total="10"', block)
        self.assertNotIn("오늘", block)

    def test_total_is_actual_stores_and_survives_row_purge(self) -> None:
        self._store(12)
        with db.session() as conn:
            conn.execute("DELETE FROM position_diags")
            conn.commit()
            self.assertEqual(db.position_today_count(conn), 0)
            self.assertEqual(db.position_total_count(conn), 12,
                             "7일 삭제와 무관하게 실제 실행 누적을 유지한다")
            self.assertIn("누적 12건", server._ssr_position_count({"position": {"total": 12}}))


class UiContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.html = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        self.js = (config.PUBLIC_DIR / "assets" / "position.js").read_text(encoding="utf-8")
        self.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")

    def test_upload_completion_is_prominent(self) -> None:
        for needle in ('id="posUploadStatus"', "이미지 업로드 완료", 'id="posUploadFile"',
                       "아래 동의 체크박스를 누르면 바로 분석합니다", 'id="posUploadThumb"'):
            self.assertIn(needle, self.html)
        self.assertIn("showUploadStatus(file)", self.js)
        self.assertIn("state.pendingFile = file", self.js)
        self.assertIn("fmtSize(file.size)", self.js)
        self.assertIn(".pos-upload-status", self.css)

    def test_spot_futures_toggle_and_fields(self) -> None:
        self.assertIn('id="posTypeSpot"', self.html)
        self.assertIn('id="posTypeFutures"', self.html)
        self.assertIn("선물(레버리지)", self.html)
        # 사진 업로드·직접 입력보다 먼저 시장을 고른다.
        self.assertLess(self.html.index('id="posTypeBar"'), self.html.index('id="posDrop"'))
        self.assertLess(self.html.index('id="posTypeBar"'), self.html.index('id="posManualOpen"'))
        self.assertLess(self.html.index('id="posTypeBar"'), self.html.index('id="posForm"'))
        self.assertEqual(len(re.findall(r'class="pos-field" data-market="futures"', self.html)), 5,
                         "포지션·레버리지·증거금·미실현손익·청산가")
        self.assertEqual(len(re.findall(r'class="pos-field" data-market="spot"', self.html)), 2,
                         "보유 수량·투자금")
        self.assertIn("매수 평균가", self.js)
        self.assertIn("setMarket", self.js)
        self.assertIn("수익률·자리 확인", self.js)

    def test_current_price_is_auto_filled_and_editable(self) -> None:
        for needle in ('id="posCurrent"', 'id="posCurrentNote"', 'id="posCurrentRefresh"',
                       'id="posAutoBadge"'):
            self.assertIn(needle, self.html)
        self.assertIn("/api/market/quote", self.js)
        self.assertIn("state.currentTouched", self.js)
        self.assertIn("시세로", self.js)

    def test_locked_area_holds_long_blur_and_flowchart_preview(self) -> None:
        start = self.html.index('id="posLocked"')
        end = self.html.index('id="posCheckpoints"')
        chunk = self.html[start:end]
        self.assertGreaterEqual(chunk.count("<p>") + chunk.count('<p class="pos-blur-title"'), 12,
                                "모자이크 블록을 훨씬 길게")
        self.assertEqual(len(re.findall(r'<div class="pos-blur-node[ "]', chunk)), 4,
                         "순서도 4단계 미리보기")
        self.assertIn("관점 확인 순서도 — 4단계", chunk)
        self.assertIn(".pos-blur-flow", self.css)

    def test_cta_points_to_phone_otp_signup(self) -> None:
        self.assertIn("휴대폰 인증(10초)으로 내 포지션 진단 전체 열기", self.html)
        # v69: 포지션 맥락을 가입 화면이 이어받도록 from=position 을 함께 넘긴다
        self.assertIn('href="signup.html?from=position&amp;cta_id=position_unlock"', self.html)
        self.assertIn('"signup.html?from=position&next=" + encodeURIComponent("/?diag=" + state.token)',
                      self.js)
        self.assertIn("renderCheckpoints(result.checkpoints, false, result.flowchart, spot)", self.js)
        self.assertIn("renderFlowchart(flowchart)", self.js)

    def test_asset_version_is_v68(self) -> None:
        self.assertIn("position.js?v=20261212v91", self.html)
        self.assertIn("style.css?v=20261212v91", self.html)

    def test_diagnosis_counter_is_real_not_simulated(self) -> None:
        """누적 진단 인원은 서버 DB 집계만, 10건 이상일 때만 보여 준다 — 무작위 수치 없음."""
        body = self.js[self.js.index("function showCount"):self.js.index("function msg")]
        self.assertNotIn("Math.random", body)
        self.assertIn("data-position-total", body)
        self.assertIn("total >= 10", body)
        server_src = (config.BASE_DIR / "server.py").read_text(encoding="utf-8")
        self.assertIn("db.position_total_count(conn)", server_src)
        self.assertIn("db.POSITION_COUNT_MIN", server_src)


if __name__ == "__main__":
    unittest.main()

"""PR #51 — 실시간 시세(LIVE 바·파생지표) 3초 갱신 계약.

- 서버: /api/ticker · /api/market 의 인메모리 캐시가 2~3초로 짧아진다.
- 서버: 짧은 TTL 안에서는 바깥 API 를 다시 부르지 않고, 실패하면 마지막 정상값으로 폴백한다.
- 느리게 바뀌는 지표(펀딩비·미결제약정·롱숏·공포탐욕·환율)는 collector._slow_cached 로 묶인다.
- 화면: 탭이 보일 때만 3초마다 /api/market 을 부르고, 오르내림에 틱 하이라이트를 준다.
"""
from __future__ import annotations

import unittest
from unittest import mock

import collector
import config
import server


class TickerTtlTest(unittest.TestCase):
    def setUp(self) -> None:
        self._cache = server._ticker_cache
        self._at = server._ticker_cache_at
        self._saved = server._ticker_saved_at
        server._ticker_cache = None
        server._ticker_cache_at = 0.0

    def tearDown(self) -> None:
        server._ticker_cache = self._cache
        server._ticker_cache_at = self._at
        server._ticker_saved_at = self._saved

    def test_ttl_is_two_to_three_seconds(self) -> None:
        self.assertGreaterEqual(server.TICKER_TTL, 2.0)
        self.assertLessEqual(server.TICKER_TTL, 3.0)

    def test_short_ttl_reuses_memory_cache(self) -> None:
        calls = {"n": 0}

        def fake():
            calls["n"] += 1
            return {"ok": True, "items": [{"key": "btc_krw", "value": 1}], "values": {}}

        with mock.patch.object(collector, "collect_market", side_effect=fake), \
                mock.patch.object(collector, "save_market_cache", lambda payload: None):
            first = server.get_ticker()
            second = server.get_ticker()
            third = server.get_ticker(force=True)
        self.assertEqual(calls["n"], 2)          # TTL 안 2번째는 캐시, force 는 새로
        self.assertIs(first, second)
        self.assertIn("served_at", first)
        self.assertIn("served_at", third)

    def test_falls_back_to_last_cache_on_failure(self) -> None:
        good = {"ok": True, "items": [{"key": "btc_krw", "value": 1}], "values": {}}
        with mock.patch.object(collector, "collect_market", return_value=good), \
                mock.patch.object(collector, "save_market_cache", lambda payload: None):
            server.get_ticker(force=True)
        with mock.patch.object(collector, "collect_market", side_effect=RuntimeError("down")):
            payload = server.get_ticker(force=True)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["items"][0]["key"], "btc_krw")


class SlowMetricCacheTest(unittest.TestCase):
    def setUp(self) -> None:
        collector._SLOW_CACHE.clear()

    def tearDown(self) -> None:
        collector._SLOW_CACHE.clear()

    def test_slow_metric_is_cached_within_ttl(self) -> None:
        calls = {"n": 0}

        def fn():
            calls["n"] += 1
            return {"value": calls["n"]}

        first = collector._slow_cached("unit-test", fn, ttl=60)
        second = collector._slow_cached("unit-test", fn, ttl=60)
        self.assertEqual(first, second)
        self.assertEqual(calls["n"], 1)

    def test_slow_metric_keeps_last_good_on_failure(self) -> None:
        collector._SLOW_CACHE["unit-fail"] = (0.0, {"value": 7})
        payload = collector._slow_cached("unit-fail", mock.Mock(side_effect=RuntimeError("x")), ttl=60)
        self.assertEqual(payload, {"value": 7})


class MarketPayloadTest(unittest.TestCase):
    def test_market_payload_has_metrics_and_served_at(self) -> None:
        with mock.patch.object(collector, "collect_market", return_value={
            "ok": True, "items": [{"key": "btc_krw", "value": 1}],
            "values": {"kimchi_premium": 1.2, "funding_pct": 0.01, "long_pct": 60.0, "fear_greed": 30},
        }), mock.patch.object(collector, "save_market_cache", lambda payload: None):
            server._ticker_cache = None
            payload = server.get_market_payload()
        self.assertIn("served_at", payload)
        for key in ("kimp_pct", "funding_pct", "long_pct", "fng"):
            self.assertIn(key, payload["metrics"])


class LiveFrontendTest(unittest.TestCase):
    def setUp(self) -> None:
        self.html = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        self.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")

    def test_three_second_poll_only_when_visible(self) -> None:
        self.assertIn("const LIVE_MS = 3000;", self.html)
        self.assertIn("setInterval(pollLiveMarket, LIVE_MS);", self.html)
        self.assertIn("if (!tabVisible() || liveBusy) return;", self.html)
        self.assertIn("const data = await getJSON(API.market, null);", self.html)

    def test_tick_highlight(self) -> None:
        self.assertIn("function flashValue(", self.html)
        self.assertIn('value > prev ? "tick-up" : "tick-down"', self.html)
        self.assertIn("function hms(", self.html)
        for token in (".tick.tick-up", ".tick.tick-down", "@keyframes tickFlashUp", "@keyframes tickFlashDown",
                      ".deriv-value.tick-up", "prefers-reduced-motion"):
            self.assertIn(token, self.css)

    def test_derivative_numbers_are_flashed(self) -> None:
        for key in ('flashValue(kimpEl, "kimp"', 'flashValue(fundingEl, "funding"',
                    'flashValue(oiEl, "oi"', 'flashValue(valueEl, "fng"'):
            self.assertIn(key, self.html)


if __name__ == "__main__":
    unittest.main()

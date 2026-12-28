"""v99 — /chart 자동 파동 차트 분석 엔진 · API 영구 테스트. (v100 히트맵 · 계산기 계약 포함 · v101 실시간 계약)

이 파일이 지키는 계약(v99 · v100 · v101)
  1) chart_analysis.py — 순수 표준 라이브러리 규칙 기반 분석(예측·매매 지시 없음)
     · detect_pivots(ZigZag) · analyze_elliott_waves(1~5파·ABC·대안 셈·규칙 3가지)
     · detect_support_resistance · compute_volume_profile · compute_rvol(거래량 주목도)
     · auto_fibonacci(ATR×4 스윙 · 0.236~1.618) · detect_chart_patterns(삼각수렴·쌍바닥/쌍봉·H&S·채널/쐐기)
     · reference_zones(점선 참고 구간 · '규칙 기반 참고 구간(예측 아님)')
     · compute_kst_heatmap(KST(UTC+9) 요일×시각 변동폭·거래량 배수 · 4시간 묶음) [v100]
  2) /api/chart/klines · /api/chart/analysis — 허용 심볼·타임프레임 400, limit 60~300 클램프,
     10초 TTL 캐시(두 번째 호출은 cache), 상류 장애 시 stale 캐시, 픽스처 모드 표시
     /api/chart/heatmap — 심볼 400, limit 168~1000 클램프, 300초 TTL 캐시(env 오버라이드),
     상류 장애 시 stale 캐시·캐시 없으면 503 [v100]
     /api/chart/tickers — WebSocket 차단 환경용 2초 폴백 티커(BTC·ETH·SOL 현재가·24h 등락률, 1.5초 TTL 캐시,
     상류 장애 시 stale 캐시) [v101]
  3) /chart 라우트 200 · 금지어 0건(확정|보장|확언|타점|워뇨띠|자동매매|리딩방|레퍼럴) · 고지 포함
  4) 수수료·펀딩 손익분기 계산기(순수 프런트엔드) 입력·프리셋·출력 마크업 계약 [v100]
  5) 실시간 시세 계약 — 브라우저 WebSocket(data-stream.binance.vision) · tick-up/tick-down ·
     /api/chart/tickers 폴백 · 실시간 문구·캐시버스터 ?v=20261227v101 [v101] (v104 에서 20261228v104 로 갱신)

실행:
    python3 -m pytest tests/test_chart_analysis.py -q
"""
from __future__ import annotations

import http.server
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import chart_analysis as ca  # noqa: E402
import config  # noqa: E402

BANNED = ("확정", "보장", "확언", "타점", "워뇨띠", "자동매매", "리딩방", "레퍼럴")
BASE_MS = 1_765_000_000_000
BAR_MS = 300_000


# ------------------------------------------------------------------ 합성 캔들
def make_bars(waypoints, total=200, spread_pct=0.15, volume=100.0, volume_fn=None,
              base_ms=BASE_MS, bar_ms=BAR_MS):
    """꺾임점(waypoints=[(idx, price), ...])을 지나는 합성 캔들.

    각 꺾임점 봉은 그 가격을 정확히 고가(고점) 또는 저가(저점)로 찍는다.
    """
    wps = sorted((int(i), float(p)) for i, p in waypoints)
    half = spread_pct / 200.0

    def _is_high(k):
        prev_p = wps[k - 1][1] if k > 0 else None
        next_p = wps[k + 1][1] if k + 1 < len(wps) else None
        return (next_p is None or wps[k][1] > next_p) and (prev_p is None or wps[k][1] > prev_p)

    def _is_low(k):
        prev_p = wps[k - 1][1] if k > 0 else None
        next_p = wps[k + 1][1] if k + 1 < len(wps) else None
        return (next_p is None or wps[k][1] < next_p) and (prev_p is None or wps[k][1] < prev_p)

    closes = [0.0] * total
    first_i, first_p = wps[0]
    next_p0 = wps[1][1] if len(wps) > 1 else first_p
    for i in range(total):
        if i < first_i:
            frac = (first_i - i) / float(max(1, first_i))
            closes[i] = first_p + (next_p0 - first_p) * 0.02 * frac
        elif i <= first_i:
            closes[i] = first_p
        elif i >= wps[-1][0]:
            closes[i] = wps[-1][1]
        else:
            for (i0, p0), (i1, p1) in zip(wps, wps[1:]):
                if i0 <= i <= i1:
                    frac = (i - i0) / float(i1 - i0) if i1 > i0 else 0.0
                    closes[i] = p0 + (p1 - p0) * frac
                    break
    for k, (idx, price) in enumerate(wps):
        if _is_high(k):
            closes[idx] = price * (1 - half)
        elif _is_low(k):
            closes[idx] = price * (1 + half)
    bars = []
    for i in range(total):
        c = closes[i]
        o = closes[i - 1] if i > 0 else c
        h = max(o, c) * (1 + half)
        l = min(o, c) * (1 - half)
        v = volume_fn(i, c) if volume_fn else volume
        bars.append({"t": base_ms + i * bar_ms, "o": o, "h": h, "l": l, "c": c, "v": float(v)})
    # 첫 꺾임점 앞 구간은 꺾임점을 넘지 않게 다듬는다(앞쪽 잔파동 방지)
    for i in range(first_i):
        if _is_low(0):
            bars[i]["l"] = max(bars[i]["l"], first_p)
        elif _is_high(0):
            bars[i]["h"] = min(bars[i]["h"], first_p)
    for k, (idx, price) in enumerate(wps):
        b = bars[idx]
        if _is_high(k):
            b["h"] = price
            b["l"] = min(b["l"], price * (1 - half * 2.2))
            if idx + 1 < total:
                bars[idx + 1]["h"] = min(bars[idx + 1]["h"], price)
        elif _is_low(k):
            b["l"] = price
            b["h"] = max(b["h"], price * (1 + half * 2.2))
            if idx + 1 < total:
                bars[idx + 1]["l"] = max(bars[idx + 1]["l"], price)
    return bars


def impulse_waypoints():
    """규칙 3가지를 모두 통과하는 상승 5파 + A-B-C 조정."""
    return [
        (5, 100.0), (20, 110.0), (32, 105.5), (55, 124.0), (68, 120.5),
        (85, 132.0), (100, 126.0), (115, 129.5), (130, 122.0), (150, 122.6), (199, 122.6),
    ]


# ------------------------------------------------------------------ 1) 피벗·파동
class WaveAnalysisTest(unittest.TestCase):
    def test_auto_threshold_scales_with_volatility(self):
        calm = make_bars([(0, 100), (50, 100.5)], total=60, spread_pct=0.1)
        wild = make_bars([(0, 100), (50, 100.5)], total=60, spread_pct=3.0)
        self.assertLess(ca.auto_threshold(calm), ca.auto_threshold(wild))
        self.assertGreaterEqual(ca.auto_threshold(calm), 0.18)
        self.assertLessEqual(ca.auto_threshold(wild), 14.0)

    def test_pivots_alternate_and_hit_waypoints(self):
        bars = make_bars(impulse_waypoints(), total=200)
        pivots = ca.detect_pivots(bars)
        self.assertGreaterEqual(len(pivots), 6)
        for a, b in zip(pivots, pivots[1:]):
            self.assertNotEqual(a["type"], b["type"])
        prices = [p["price"] for p in pivots]
        self.assertAlmostEqual(min(prices[:7]), 100.0, delta=0.3)
        self.assertAlmostEqual(max(p for p in prices if p < 140), 132.0, delta=0.3)

    def test_valid_impulse_and_abc_primary(self):
        bars = make_bars(impulse_waypoints(), total=200)
        res = ca.analyze_elliott_waves(bars)
        self.assertEqual(res["status"], "ok")
        primary = res["primary"]
        self.assertIsNotNone(primary)
        self.assertEqual(primary["direction"], "up")
        labels = [p["label"] for p in primary["points"]]
        for lab in ("(1)", "(2)", "(3)", "(4)", "(5)", "(A)", "(B)", "(C)"):
            self.assertIn(lab, labels)
        self.assertAlmostEqual(primary["metrics"]["wave2_retrace_pct"], 45.0, delta=1.5)
        self.assertAlmostEqual(primary["metrics"]["wave3_vs_wave1"], 1.85, delta=0.12)
        rules = {c["rule"]: c for c in primary["checks"]}
        self.assertEqual(rules["2파 되돌림 100% 미만 (1파 시작점 미침범)"]["status"], "pass")
        self.assertEqual(rules["3파가 1·5파 중 최단파 아님"]["status"], "pass")
        self.assertEqual(rules["4파가 1파 구간과 겹치지 않음"]["status"], "pass")
        self.assertIn("B파 되돌림 100% 미만 (A파 출발점 미초과)", rules)
        self.assertIn("C파 크기 (A파 대비 배수)", rules)
        self.assertAlmostEqual(rules["C파 크기 (A파 대비 배수)"]["value"], 1.25, delta=0.1)
        self.assertTrue(any("2·4파 교대" in c["rule"] and c["status"] == "info" for c in primary["checks"]))
        self.assertTrue(any("평균 거래량" in c["rule"] and c["status"] == "info" for c in primary["checks"]))
        self.assertIn("참고", ca.DISCLAIMER)

    def test_rule2_wave2_breaks_start_rejected(self):
        wps = [(5, 100.0), (20, 110.0), (32, 99.0), (55, 124.0), (68, 120.5), (85, 132.0),
               (110, 131.0), (199, 131.0)]
        res = ca.analyze_elliott_waves(make_bars(wps, total=200))
        self.assertEqual(res["status"], "no_valid_wave")
        self.assertIsNone(res["primary"])

    def test_rule3_longest_shortest_wave3_rejected(self):
        wps = [(5, 100.0), (20, 115.0), (32, 110.0), (42, 120.0), (52, 117.0), (72, 135.0),
               (95, 134.0), (199, 134.0)]
        res = ca.analyze_elliott_waves(make_bars(wps, total=200))
        self.assertEqual(res["status"], "no_valid_wave")

    def test_rule4_wave4_overlap_rejected(self):
        wps = [(5, 100.0), (20, 110.0), (32, 104.5), (55, 126.0), (68, 108.5), (85, 130.0),
               (110, 129.0), (199, 129.0)]
        res = ca.analyze_elliott_waves(make_bars(wps, total=200))
        self.assertEqual(res["status"], "no_valid_wave")

    def test_insufficient_bars_and_still_returns_sr_vp(self):
        bars = make_bars([(2, 100.0), (10, 104.0), (18, 101.0), (25, 106.0)], total=26)
        waves = ca.analyze_elliott_waves(bars)
        self.assertEqual(waves["status"], "insufficient")
        out = ca.analyze_chart(bars, "BTCUSDT", "15m")
        self.assertEqual(out["status"], "insufficient")
        self.assertIn("support_resistance", out)
        self.assertIn("volume_profile", out)
        self.assertEqual(out["wave"]["primary"], None)

    def test_alternative_count_when_two_degrees_valid(self):
        # 파동 3파 안에 작은 스윙을 하나 넣어, 임계치 사다리(0.8×)에서 다른 셈이 잡히게 한다.
        wps = [(5, 100.0), (20, 110.0), (32, 105.5), (40, 118.0), (46, 115.0), (55, 124.0),
               (68, 120.5), (85, 132.0), (100, 126.0), (115, 129.5), (130, 122.0),
               (150, 122.6), (199, 122.6)]
        res = ca.analyze_elliott_waves(make_bars(wps, total=200))
        self.assertEqual(res["status"], "ok")
        self.assertIsNotNone(res["primary"])
        self.assertIsNotNone(res["alternative"])
        self.assertNotEqual(res["alternative"]["points"], res["primary"]["points"])
        self.assertIn("degree_note", res["alternative"])
        self.assertIn("degree_note", res["primary"])

    def test_down_impulse_direction(self):
        wps = [(5, 132.0), (20, 122.0), (32, 126.5), (55, 108.0), (68, 111.5), (85, 100.0),
               (100, 106.0), (115, 102.5), (130, 110.0), (150, 109.4), (199, 109.4)]
        res = ca.analyze_elliott_waves(make_bars(wps, total=200))
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["primary"]["direction"], "down")
        rules = {c["rule"]: c for c in res["primary"]["checks"]}
        self.assertEqual(rules["4파가 1파 구간과 겹치지 않음"]["status"], "pass")


# ------------------------------------------------------------------ 2) 지지·저항 · 매물대 · RVOL
class LevelsAndVolumeTest(unittest.TestCase):
    def test_support_resistance_clusters(self):
        wps = [(10, 120.0), (22, 100.0), (34, 120.0), (46, 100.0), (58, 120.0), (70, 100.0),
               (82, 120.0), (94, 100.0), (110, 110.0), (140, 110.0), (199, 110.0)]
        bars = make_bars(wps, total=200)
        cur = bars[-1]["c"]
        sr = ca.detect_support_resistance(bars, cur)
        all_levels = sr["resistances"] + sr["supports"]
        self.assertTrue(sr["resistances"], "저항 레벨이 있어야 한다")
        self.assertTrue(sr["supports"], "지지 레벨이 있어야 한다")
        top_r = max(sr["resistances"], key=lambda x: x["touches"])
        top_s = max(sr["supports"], key=lambda x: x["touches"])
        self.assertAlmostEqual(top_r["price"], 120.0, delta=1.5)
        self.assertGreaterEqual(top_r["touches"], 2)
        self.assertGreater(top_r["pct_from_price"], 0)
        self.assertAlmostEqual(top_s["price"], 100.0, delta=1.5)
        self.assertGreaterEqual(top_s["touches"], 2)
        self.assertLess(top_s["pct_from_price"], 0)
        for lv in all_levels:
            self.assertLessEqual(len(sr["resistances"]), 3)
            self.assertLessEqual(len(sr["supports"]), 3)
            self.assertEqual(lv["kind"], "resistance" if lv["pct_from_price"] > 0 else "support")

    def test_volume_profile_top_share(self):
        def vol_fn(i, c):
            return 1000.0 if 98.0 <= c <= 102.0 else 10.0
        bars = make_bars([(0, 100.0), (100, 100.0), (150, 130.0), (199, 130.0)], total=200,
                         spread_pct=0.4, volume_fn=vol_fn)
        vp = ca.compute_volume_profile(bars, 0, 0.30)
        self.assertGreaterEqual(len(vp["bands"]), 1)
        self.assertGreaterEqual(vp["share_covered"], 0.30)
        top = max(vp["bands"], key=lambda b: b["volume_share"])
        self.assertLessEqual(top["low"], 102.5)
        self.assertGreaterEqual(top["high"], 97.5)
        self.assertGreaterEqual(top["bin_count"], 1)
        for band in vp["bands"]:
            self.assertLessEqual(band["low"], band["high"])
            self.assertGreater(band["volume_share"], 0)
        self.assertIsNotNone(vp["poc"])
        self.assertEqual(vp["bar_count"], 200)
        # start_idx 를 옮기면 그 구간만 본다
        sub = ca.compute_volume_profile(bars, start_idx=100, share=0.30)
        self.assertEqual(sub["bar_count"], 100)

    def test_rvol_labels_and_moving_average(self):
        def vol_fn(i, c):
            if i >= 197:
                return 260.0
            return 100.0 if i < 197 else 260.0
        bars = make_bars([(0, 100.0), (100, 101.0), (199, 102.0)], total=200, volume_fn=vol_fn)
        rv = ca.compute_rvol(bars, 20)
        self.assertTrue(rv["ok"])
        self.assertEqual(len(rv["ma"]), 200)
        self.assertGreater(rv["rvol_last3"], 2.2)
        self.assertEqual(rv["level"], "surge")
        self.assertIn("거래량 집중", rv["label"])
        self.assertTrue(rv["label"].startswith(f"{rv['rvol_last3']:.1f}×"))

        quiet = make_bars([(0, 100.0), (100, 101.0), (199, 102.0)], total=200,
                          volume_fn=lambda i, c: 30.0 if i >= 197 else 100.0)
        rvq = ca.compute_rvol(quiet, 20)
        self.assertEqual(rvq["level"], "quiet")
        self.assertIn("한산", rvq["label"])

        normal = make_bars([(0, 100.0), (199, 101.0)], total=200,
                           volume_fn=lambda i, c: 100.0 if i < 197 else 120.0)
        rvn = ca.compute_rvol(normal, 20)
        self.assertEqual(rvn["level"], "normal")
        self.assertIn("보통", rvn["label"])


# ------------------------------------------------------------------ 3) 큰 스윙 피보나치
class FibonacciTest(unittest.TestCase):
    def test_atr_swing_and_levels_up(self):
        bars = make_bars([(10, 100.0), (60, 200.0), (90, 150.0), (199, 150.0)], total=200, spread_pct=0.2)
        fib = ca.auto_fibonacci(bars, atr_mult=4.0, period=14, lookback=300)
        self.assertEqual(fib["status"], "ok")
        sw = fib["swing"]
        self.assertEqual(sw["direction"], "up")
        self.assertAlmostEqual(sw["low"]["price"], 100.0, delta=0.5)
        self.assertAlmostEqual(sw["high"]["price"], 200.0, delta=0.5)
        self.assertEqual(sw["low"]["idx"], 10)
        self.assertEqual(sw["high"]["idx"], 60)
        self.assertEqual(sw["bars"], 50)
        self.assertIsNotNone(sw["low"]["time"])
        # ATR 기준
        self.assertEqual(fib["atr"]["mult"], 4.0)
        self.assertEqual(fib["atr"]["period"], 14)
        self.assertGreater(fib["atr"]["value"], 0)
        self.assertGreater(fib["atr"]["swing_threshold_pct"], 0)
        self.assertIn("ATR", fib["criteria"])
        # 레벨: 0.382 · 0.5 · 0.618 · 1.0 · 확장 1.618
        lv = {round(l["ratio"], 3): l["price"] for l in fib["levels"]}
        self.assertAlmostEqual(lv[0.0], 200.0, delta=0.5)
        self.assertAlmostEqual(lv[0.236], 200 - 100 * 0.236, delta=0.6)
        self.assertAlmostEqual(lv[0.382], 200 - 100 * 0.382, delta=0.6)
        self.assertAlmostEqual(lv[0.5], 150.0, delta=0.6)
        self.assertAlmostEqual(lv[0.618], 200 - 100 * 0.618, delta=0.6)
        self.assertAlmostEqual(lv[0.786], 200 - 100 * 0.786, delta=0.6)
        self.assertAlmostEqual(lv[1.0], 100.0, delta=0.5)
        self.assertAlmostEqual(lv[1.618], 100 + 100 * 1.618, delta=0.6)
        kinds = {round(l["ratio"], 3): l["kind"] for l in fib["levels"]}
        self.assertEqual(kinds[1.618], "extension")
        self.assertEqual(kinds[0.618], "retracement")
        self.assertIn("0.5", fib["key_levels"])
        self.assertIn("0.618", fib["key_levels"])
        self.assertAlmostEqual(fib["current_retrace_pct"], 50.0, delta=1.5)

    def test_atr_swing_and_levels_down(self):
        bars = make_bars([(10, 200.0), (60, 100.0), (90, 150.0), (199, 150.0)], total=200, spread_pct=0.2)
        fib = ca.auto_fibonacci(bars)
        self.assertEqual(fib["status"], "ok")
        self.assertEqual(fib["swing"]["direction"], "down")
        lv = {round(l["ratio"], 3): l["price"] for l in fib["levels"]}
        # 하락 스윙: 0% = 저점(100), 100% = 고점(200), 0.5 = 150, 확장 1.618 = 200 - 100*1.618
        self.assertAlmostEqual(lv[0.0], 100.0, delta=0.5)
        self.assertAlmostEqual(lv[0.5], 150.0, delta=0.6)
        self.assertAlmostEqual(lv[1.0], 200.0, delta=0.5)
        self.assertAlmostEqual(lv[1.618], 200 - 100 * 1.618, delta=0.6)

    def test_fibonacci_lookback_uses_up_to_300_bars(self):
        # 400봉 중 최근 300봉만 본다: 0~99봉의 50·300 극값은 선택되지 않아야 한다.
        wps = [(2, 300.0), (50, 50.0), (120, 150.0), (250, 120.0), (330, 180.0), (399, 160.0)]
        bars = make_bars(wps, total=400, spread_pct=0.2)
        fib = ca.auto_fibonacci(bars, lookback=300)
        self.assertEqual(fib["status"], "ok")
        self.assertEqual(fib["swing"]["lookback_bars"], 300)
        self.assertGreaterEqual(fib["swing"]["low"]["idx"], 100)
        self.assertGreaterEqual(fib["swing"]["high"]["idx"], 100)

    def test_fibonacci_insufficient(self):
        fib = ca.auto_fibonacci(make_bars([(0, 100.0), (9, 101.0)], total=10))
        self.assertEqual(fib["status"], "insufficient")
        self.assertEqual(fib["levels"], [])


# ------------------------------------------------------------------ 4) 차트 패턴
class ChartPatternsTest(unittest.TestCase):
    def _kinds(self, bars):
        res = ca.detect_chart_patterns(bars)
        return res, [p["kind"] for p in res["patterns"]]

    def test_symmetric_triangle(self):
        wps = [(10, 102.0), (30, 118.0), (50, 104.0), (70, 116.0), (90, 106.0), (110, 114.0),
               (130, 108.0), (150, 109.6), (159, 109.6)]
        bars = make_bars(wps, total=160)
        res, kinds = self._kinds(bars)
        self.assertEqual(res["status"], "ok")
        self.assertIn("symmetric_triangle", kinds)
        pat = next(p for p in res["patterns"] if p["kind"] == "symmetric_triangle")
        self.assertEqual(pat["kind_label"], "삼각수렴 (대칭)")
        self.assertEqual(len(pat["lines"]), 2)
        self.assertEqual(len(pat["polygon"]), 4)
        self.assertGreaterEqual(len(pat["labels"]), 4)
        self.assertEqual(pat["labels"][0]["text"], "A")
        self.assertGreater(pat["confidence"], 0)
        self.assertTrue(any("추세선" in c["rule"] for c in pat["checks"]))
        self.assertTrue(any("수렴·평행" in c["rule"] for c in pat["checks"]))

    def test_ascending_triangle(self):
        wps = [(10, 102.0), (30, 118.0), (50, 104.0), (70, 118.2), (90, 107.0), (110, 118.0),
               (130, 110.0), (150, 114.0), (159, 115.0)]
        bars = make_bars(wps, total=160)
        res, kinds = self._kinds(bars)
        self.assertEqual(res["status"], "ok")
        self.assertIn("ascending_triangle", kinds)

    def test_descending_triangle(self):
        wps = [(10, 104.0), (30, 120.0), (50, 102.0), (70, 115.0), (90, 102.15), (110, 110.0),
               (130, 102.3), (145, 105.2), (159, 105.0)]
        bars = make_bars(wps, total=160)
        res, kinds = self._kinds(bars)
        self.assertEqual(res["status"], "ok")
        self.assertIn("descending_triangle", kinds, kinds)

    def test_double_bottom(self):
        wps = [(10, 110.0), (30, 100.0), (50, 108.0), (70, 100.3), (85, 106.0), (100, 104.0),
               (119, 104.5)]
        bars = make_bars(wps, total=120)
        res, kinds = self._kinds(bars)
        self.assertEqual(res["status"], "ok")
        self.assertIn("double_bottom", kinds)
        pat = next(p for p in res["patterns"] if p["kind"] == "double_bottom")
        self.assertEqual(pat["kind_label"], "쌍바닥")
        self.assertAlmostEqual(pat["error_pct"], 0.3, delta=0.15)
        self.assertIsNotNone(pat["neckline"])
        self.assertAlmostEqual(pat["neckline"]["level"], 108.0, delta=0.4)
        self.assertEqual(len(pat["points"]), 3)
        self.assertTrue(any("오차" in c["rule"] for c in pat["checks"]))

    def test_double_top(self):
        wps = [(10, 100.0), (30, 112.0), (50, 104.0), (70, 111.7), (85, 106.0), (100, 108.0),
               (119, 107.5)]
        bars = make_bars(wps, total=120)
        res, kinds = self._kinds(bars)
        self.assertIn("double_top", kinds)
        pat = next(p for p in res["patterns"] if p["kind"] == "double_top")
        self.assertEqual(pat["kind_label"], "쌍봉")
        self.assertLess(pat["error_pct"], 0.6)
        self.assertIsNotNone(pat["neckline"])

    def test_head_and_shoulders(self):
        wps = [(10, 112.0), (25, 105.0), (45, 120.0), (65, 105.5), (85, 111.5), (105, 108.0),
               (119, 108.0)]
        bars = make_bars(wps, total=120)
        res, kinds = self._kinds(bars)
        self.assertEqual(res["status"], "ok")
        self.assertIn("head_and_shoulders", kinds)
        pat = next(p for p in res["patterns"] if p["kind"] == "head_and_shoulders")
        self.assertEqual(pat["kind_label"], "헤드앤숄더")
        self.assertEqual(len(pat["points"]), 5)
        self.assertEqual([lb["text"] for lb in pat["labels"]], ["좌어깨", "머리", "우어깨"])
        self.assertIsNotNone(pat["neckline"])
        self.assertTrue(any("머리" in c["rule"] for c in pat["checks"]))
        self.assertTrue(any("어깨 대칭" in c["rule"] for c in pat["checks"]))

    def test_inverse_head_and_shoulders(self):
        wps = [(10, 100.0), (25, 107.0), (45, 90.0), (65, 106.5), (85, 100.5), (105, 103.0),
               (119, 103.0)]
        bars = make_bars(wps, total=120)
        res, kinds = self._kinds(bars)
        self.assertIn("inverse_head_and_shoulders", kinds)

    def test_channel_and_wedge(self):
        # 평행 하락 채널: 고점·저점이 같은 기울기로 내려간다.
        wps = [(10, 120.0), (30, 110.0), (50, 118.0), (70, 108.0), (90, 116.0), (110, 106.0),
               (130, 114.0), (145, 104.0), (159, 105.0)]
        bars = make_bars(wps, total=160)
        res, kinds = self._kinds(bars)
        self.assertEqual(res["status"], "ok")
        self.assertTrue(any(k in ("channel_down", "falling_wedge") for k in kinds), kinds)
        pat = res["patterns"][0]
        self.assertEqual(len(pat["lines"]), 2)
        self.assertEqual(len(pat["polygon"]), 4)

    def test_no_pattern_message(self):
        # 거의 직선으로 오르는 구간 — 피벗이 부족해 패턴이 잡히지 않는다.
        bars = make_bars([(0, 100.0), (59, 101.0)], total=60, spread_pct=0.1)
        res = ca.detect_chart_patterns(bars)
        self.assertEqual(res["status"], "none")
        self.assertEqual(res["patterns"], [])
        self.assertEqual(res["message"], "현재 구간 뚜렷한 패턴 없음")

    def test_patterns_carry_disclaimer_and_checks(self):
        wps = [(10, 110.0), (30, 100.0), (50, 108.0), (70, 100.3), (85, 106.0), (100, 104.0),
               (119, 104.5)]
        res = ca.detect_chart_patterns(make_bars(wps, total=120))
        self.assertEqual(res["status"], "ok")
        self.assertIn("예측하지 않습니다", res["disclaimer"])
        for pat in res["patterns"]:
            self.assertTrue(pat["checks"])
            self.assertTrue(pat["summary"])
            self.assertGreater(pat["confidence"], 0)
            self.assertLessEqual(pat["confidence"], 100)


# ------------------------------------------------------------------ 5) 점선 참고 구간 · 묶음 응답
class ReferenceZoneAndChartTest(unittest.TestCase):
    def test_reference_zones_marked_not_prediction(self):
        bars = make_bars(impulse_waypoints(), total=200)
        out = ca.analyze_chart(bars, "BTCUSDT", "15m")
        zones = out["reference_zones"]
        self.assertGreaterEqual(len(zones), 1)
        for zn in zones:
            self.assertEqual(zn["note"], "규칙 기반 참고 구간(예측 아님)")
            self.assertLessEqual(zn["low"], zn["high"])
            self.assertGreater(zn["high"] - zn["low"], 0)
        # A파 참고 구간 = 5파의 38.2~61.8% 되돌림
        a_zone = zones[0]
        self.assertIn("A파 참고 구간", a_zone["name"])
        self.assertAlmostEqual(a_zone["high"], 132 - 11.5 * 0.382, delta=0.9)
        self.assertAlmostEqual(a_zone["low"], 132 - 11.5 * 0.618, delta=0.9)

    def test_reference_zone_anchor_aligns_with_sr(self):
        wave = {"points": [
            {"label": "", "idx": 10, "price": 100.0, "type": "low"},
            {"label": "(1)", "idx": 20, "price": 110.0, "type": "high"},
            {"label": "(2)", "idx": 30, "price": 105.0, "type": "low"},
            {"label": "(3)", "idx": 40, "price": 120.0, "type": "high"},
            {"label": "(4)", "idx": 50, "price": 115.0, "type": "low"},
            {"label": "(5)", "idx": 60, "price": 130.0, "type": "high"},
        ]}
        # A파 참고 구간(5파 15의 38.2~61.8% = 124.27 ~ 120.73), 중앙 122.5 에 지지를 둔다
        sr = {"resistances": [], "supports": [{"price": 122.5, "touches": 3}]}
        zones = ca.reference_zones(wave, sr, None)
        self.assertEqual(len(zones), 1)
        self.assertIn("지지", zones[0]["anchor"])

    def test_analyze_chart_payload_shape(self):
        out = ca.analyze_chart(make_bars(impulse_waypoints(), total=200), "BTCUSDT", "15m")
        for key in ("status", "wave", "checks", "support_resistance", "volume_profile",
                    "volume_attention", "fibonacci", "patterns", "reference_zones",
                    "disclaimer", "method_note", "current_price", "change_pct"):
            self.assertIn(key, out)
        self.assertEqual(out["wave"]["status"], "ok")
        self.assertEqual(out["fibonacci"]["status"], "ok")
        self.assertEqual(out["volume_attention"]["ok"], True)
        self.assertEqual(out["disclaimer"], ca.DISCLAIMER)
        self.assertIn("예측", out["disclaimer"])

    def test_no_valid_wave_still_returns_levels_fib_patterns(self):
        wps = [(5, 100.0), (20, 110.0), (32, 104.5), (55, 126.0), (68, 108.5), (85, 130.0),
               (110, 129.0), (199, 129.0)]
        out = ca.analyze_chart(make_bars(wps, total=200), "ETHUSDT", "1h")
        self.assertEqual(out["status"], "no_valid_wave")
        self.assertIsNone(out["wave"]["primary"])
        self.assertIn("지지·저항", out["status_message"])
        self.assertEqual(out["fibonacci"]["status"], "ok")
        self.assertIn("support_resistance", out)
        self.assertGreater(len(out["volume_profile"]["bands"]), 0)


# ------------------------------------------------------------------ 5.5) KST 히트맵 (v100)
HOUR_MS = 3_600_000
KST_TZ = timezone(timedelta(hours=9))


def _hourly_bars(kst_start: datetime, count: int, range_pct: float = 0.4, volume: float = 100.0) -> list[dict]:
    """KST 시작 시각부터 1시간 간격 합성 캔들. (고가-저가)/시가*100 = range_pct."""
    start_ms = int(kst_start.timestamp() * 1000)
    bars = []
    for i in range(count):
        bars.append({
            "t": start_ms + i * HOUR_MS,
            "o": 100.0,
            "h": 100.0 + range_pct / 2.0,
            "l": 100.0 - range_pct / 2.0,
            "c": 100.0,
            "v": float(volume),
        })
    return bars


class HeatmapTest(unittest.TestCase):
    def setUp(self):
        # 2026-01-05는 월요일 (KST)
        self.mon1 = datetime(2026, 1, 5, 0, 0, tzinfo=KST_TZ)
        self.mon2 = datetime(2026, 1, 12, 0, 0, tzinfo=KST_TZ)
        self.tue = datetime(2026, 1, 6, 0, 0, tzinfo=KST_TZ)
        self.bars = (
            _hourly_bars(self.mon1, 24, range_pct=0.4, volume=100.0)
            + _hourly_bars(self.mon2, 24, range_pct=0.6, volume=200.0)
            + _hourly_bars(self.tue, 24, range_pct=1.0, volume=300.0)
        )

    def test_kst_weekday_hour_cells_and_rvol(self):
        out = ca.compute_kst_heatmap(self.bars)
        cells = out["cells"]
        self.assertEqual(len(cells), 7 * 24)
        self.assertEqual(out["count"] if "count" in out else out["overall"]["count"], 72)
        self.assertAlmostEqual(out["overall"]["days"], 3.0, delta=0.01)
        self.assertAlmostEqual(out["overall"]["avg_vol_pct"], (0.4 + 0.6 + 1.0) / 3.0, delta=0.001)
        # 월 00시: 두 번(0.4% · 100, 0.6% · 200) → 평균 0.5%, 평균 거래량 150 = 전체 평균 200 대비 0.75×
        mon0 = cells[0 * 24 + 0]
        self.assertEqual(mon0["d"], 0)
        self.assertEqual(mon0["h"], 0)
        self.assertEqual(mon0["weekday"], "월")
        self.assertEqual(mon0["n"], 2)
        self.assertAlmostEqual(mon0["vol_pct"], 0.5, delta=0.001)
        self.assertAlmostEqual(mon0["rvol"], 0.75, delta=0.01)
        self.assertTrue(mon0["low_sample"])  # 표본 2 < 3
        # 화 00시: 1회(1.0% · 300) → 1.5×
        tue0 = cells[1 * 24 + 0]
        self.assertEqual(tue0["weekday"], "화")
        self.assertEqual(tue0["n"], 1)
        self.assertAlmostEqual(tue0["vol_pct"], 1.0, delta=0.001)
        self.assertAlmostEqual(tue0["rvol"], 1.5, delta=0.01)
        # 표본 없는 칸은 None · n 0
        empty = cells[2 * 24 + 12]
        self.assertEqual(empty["n"], 0)
        self.assertEqual(empty["vol_pct"], None)
        self.assertEqual(empty["rvol"], None)
        self.assertEqual(sum(c["n"] for c in cells), 72)
        # hours[0] = 월 00시 2봉 + 화 00시 1봉 → (0.4+0.6+1.0)/3, 평균 거래량 200 = 1.0×
        h0 = out["hours"][0]
        self.assertEqual(h0["h"], 0)
        self.assertEqual(h0["n"], 3)
        self.assertAlmostEqual(h0["vol_pct"], (0.4 + 0.6 + 1.0) / 3.0, delta=0.001)
        self.assertAlmostEqual(h0["rvol"], 1.0, delta=0.01)
        self.assertFalse(h0["low_sample"])
        self.assertEqual(len(out["hours"]), 24)
        self.assertEqual(len(out["weekdays"]), 7)

    def test_kst_four_hour_blocks(self):
        out = ca.compute_kst_heatmap(self.bars)
        blocks = out["blocks"]
        self.assertEqual(len(blocks), 6)
        self.assertEqual(blocks[0]["label"], "00–03")
        self.assertEqual(blocks[0]["start_hour"], 0)
        self.assertEqual(blocks[0]["end_hour"], 3)
        self.assertEqual(blocks[-1]["label"], "20–23")
        mon_b0 = blocks[0]["days"][0]
        self.assertEqual(mon_b0["weekday"], "월")
        self.assertEqual(mon_b0["n"], 8)  # 월요일 00~03시 × 두 주 = 8봉
        self.assertAlmostEqual(mon_b0["vol_pct"], 0.5, delta=0.001)
        self.assertAlmostEqual(mon_b0["rvol"], 0.75, delta=0.01)
        tue_b0 = blocks[0]["days"][1]
        self.assertEqual(tue_b0["n"], 4)
        self.assertAlmostEqual(tue_b0["vol_pct"], 1.0, delta=0.001)
        self.assertAlmostEqual(tue_b0["rvol"], 1.5, delta=0.01)
        self.assertEqual(blocks[0]["days"][2]["n"], 0)

    def test_kst_is_utc_plus_9(self):
        # UTC 일요일 15시 = KST 월요일 00시
        utc_start = datetime(2026, 1, 4, 15, 0, tzinfo=timezone.utc)
        bars = _hourly_bars(utc_start, 1, range_pct=0.8, volume=50.0)
        out = ca.compute_kst_heatmap(bars)
        cell = out["cells"][0]  # 월 00시
        self.assertEqual(cell["weekday"], "월")
        self.assertEqual(cell["h"], 0)
        self.assertEqual(cell["n"], 1)
        self.assertAlmostEqual(cell["vol_pct"], 0.8, delta=0.001)

    def test_heatmap_empty_and_invalid_bars(self):
        out = ca.compute_kst_heatmap([])
        self.assertEqual(out["overall"]["count"], 0)
        self.assertEqual(len(out["cells"]), 168)
        self.assertTrue(all(c["n"] == 0 for c in out["cells"]))
        self.assertIsNone(out["overall"]["avg_vol_pct"])
        self.assertIsNone(out["overall"]["vol_pct_max"])
        self.assertEqual(out["disclaimer"], ca.HEATMAP_DISCLAIMER)
        self.assertIn("예측하지 않습니다", out["disclaimer"])
        # 시각 없는 봉·시가 0 봉은 건너뛰고, 고가<저가 봉은 정렬해서 계산
        bars = [
            {"t": None, "o": 100, "h": 101, "l": 99, "c": 100, "v": 10},
            {"t": int(self.mon1.timestamp() * 1000), "o": 0, "h": 1, "l": 0.5, "c": 1, "v": 10},
            {"t": int(self.mon1.timestamp() * 1000), "o": 100, "h": 99, "l": 101, "c": 100, "v": 10},
        ]
        out2 = ca.compute_kst_heatmap(bars)
        self.assertEqual(out2["overall"]["count"], 1)
        self.assertAlmostEqual(out2["cells"][0]["vol_pct"], 2.0, delta=0.001)

    def test_heatmap_constants(self):
        self.assertEqual(ca.WEEKDAY_KR, ("월", "화", "수", "목", "금", "토", "일"))
        self.assertIn("참고 통계", ca.HEATMAP_DISCLAIMER)
        self.assertNotIn("예측한다", ca.HEATMAP_DISCLAIMER)


# ------------------------------------------------------------------ 6) 금지어 · 정적 계약
class StaticContractTest(unittest.TestCase):
    def test_banned_words_zero_in_chart_files(self):
        for name in ("chart_analysis.py", "public/chart.html", "public/assets/chart.js", "public/assets/chart.css"):
            text = (ROOT / name).read_text(encoding="utf-8")
            for word in BANNED:
                self.assertNotIn(word, text, f"{name}: {word}")

    def test_chart_page_compliance_and_links(self):
        html = (ROOT / "public/chart.html").read_text(encoding="utf-8")
        for notice in ("유사투자자문업자로 정식 금융투자업자가 아닙니다",
                       "개별 투자 상담과 자금 운용을 하지 않습니다",
                       "투자 원금 손실이 발생할 수 있으며 손실은 투자자에게 귀속됩니다",
                       "웨일파트너스", "724-44-01394"):
            self.assertIn(notice, html)
        self.assertIn("/signup.html?utm_source=chart&amp;utm_content=elliott_chart", html)
        for token in ('data-symbol="BTCUSDT"', 'data-symbol="ETHUSDT"', 'data-symbol="SOLUSDT"',
                      'data-interval="1m"', 'data-interval="1d"',
                      'data-mode="all"', 'data-mode="wave"', 'data-mode="fibo"', 'data-mode="pattern"',
                      'id="evidenceModal"', 'data-evidence-tab="wave"', 'data-evidence-tab="fibo"',
                      'data-evidence-tab="pattern"', 'data-evidence-tab="levels"',
                      'id="sumRvol"', 'id="evidenceRvol"', "/assets/chart.js", "/assets/chart.css",
                      'href="/chart" aria-current="page"'):
            self.assertIn(token, html, token)

    def test_index_nav_has_chart_link(self):
        index = (ROOT / "public/index.html").read_text(encoding="utf-8")
        self.assertIn('href="/chart" id="navChart">차트</a>', index)

    def test_chart_js_contract_tokens(self):
        js = (ROOT / "public/assets/chart.js").read_text(encoding="utf-8")
        for token in ("/api/chart/klines", "/api/chart/analysis", "/api/chart/heatmap", "/api/chart/tickers",
                      "wss://data-stream.binance.vision/stream?streams=", "miniTicker", "@kline_",
                      "__CHART_RT__", "tick-up", "tick-down", "is-fresh", "rtOnQueryChange", "pagehide",
                      "pointerdown", "pointermove",
                      "wheel", "drawFibonacci", "drawPattern", "drawReferenceZones",
                      "__CHART_DIAG__", "참고 구간(예측 아님)",
                      "renderHeatmapFull", "renderHeatmapBlocks", "updateHeatmapNow", "updateFeeCalc",
                      "feeBeLong", "feeBeShort", "feeCmpBars", "hm-now", "hm-cell"):
            self.assertIn(token, js, token)

    def test_chart_v101_realtime_copy_and_cachebuster(self):
        html = (ROOT / "public/chart.html").read_text(encoding="utf-8")
        self.assertIn("가격·캔들은 실시간으로 움직이고", html)
        self.assertNotIn("지금 화면의 숫자는", html)
        self.assertIn("/assets/chart.js?v=20261228v104", html)
        self.assertIn("/assets/chart.css?v=20261228v104", html)
        css = (ROOT / "public/assets/chart.css").read_text(encoding="utf-8")
        for token in (".tick-up", ".tick-down", "chartTickUp", "chartTickDown", ".is-fallback", "chartLivePing"):
            self.assertIn(token, css, token)

    def test_chart_extra_sections_contract(self):
        html = (ROOT / "public/chart.html").read_text(encoding="utf-8")
        for token in ('id="heatmapCard"', 'id="hmGrid"', 'id="hmBlocks"', 'id="hmScroll"',
                      'data-hm-metric="vol"', 'data-hm-metric="rvol"',
                      'data-hm-view="full"', 'data-hm-view="blocks"',
                      'id="hmNowLine"', 'id="hmReadout"', 'id="hmLegendBar"',
                      "최근 실데이터 기반 참고 통계이며 미래 변동성을 예측하지 않습니다.",
                      'id="feeCard"', 'id="feePrice"', 'id="feeNotional"', 'id="feeLevRange"', 'id="feeLevNum"',
                      'data-fee-preset="taker"', 'data-fee-preset="maker"',
                      'data-fee-preset="hf-maker"', 'data-fee-preset="hf-taker"',
                      'data-rate="0.05"', 'data-rate="0.02"', 'data-rate="-0.025"', 'data-rate="0.075"',
                      'id="feeEntryPct"', 'id="feeExitPct"', 'id="feeHours"', 'id="feeFundingPct"',
                      'id="feeFeeTotal"', 'id="feeFundTotal"', 'id="feeBePct"',
                      'id="feeBeLong"', 'id="feeBeShort"', 'id="feeCmpBars"', 'id="feeCmpDiff"',
                      "입력 요율 기준 단순 시뮬레이션이며 실제 거래소·등급별 조건과 다를 수 있습니다."):
            self.assertIn(token, html, token)

    def test_chart_analysis_is_stdlib_only(self):
        src = (ROOT / "chart_analysis.py").read_text(encoding="utf-8")
        self.assertNotIn("import numpy", src)
        self.assertNotIn("import pandas", src)
        self.assertIn("import math", src)


# ------------------------------------------------------------------ 7) API (픽스처 업스트림)
def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _kline_rows(waypoints=None, total=200):
    bars = make_bars(waypoints or impulse_waypoints(), total=total)
    rows = []
    for i, b in enumerate(bars):
        rows.append([b["t"], f"{b['o']:.6f}", f"{b['h']:.6f}", f"{b['l']:.6f}", f"{b['c']:.6f}",
                     f"{b['v']:.6f}", b["t"] + BAR_MS - 1, "0", 10, "0", "0", "0"])
    return rows


class ChartApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="chart-api-")
        cls.db_path = Path(cls.tmp.name) / "claredex.db"
        env = dict(os.environ, CLAREDEX_DB_PATH=str(cls.db_path))
        subprocess.run([sys.executable, "-c", "import db; db.init_db()"], cwd=str(ROOT), env=env,
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        cls.fixture_hits = {"count": 0}
        cls.fixture_state = {"fail": False}
        triangle_wps = [(10, 102.0), (30, 118.0), (50, 104.0), (70, 116.0), (90, 106.0), (110, 114.0),
                        (130, 108.0), (150, 109.6), (159, 109.6)]
        double_wps = [(10, 110.0), (30, 100.0), (50, 108.0), (70, 100.3), (85, 106.0), (100, 104.0),
                      (119, 104.5)]
        rows_by_symbol = {
            "BTCUSDT": _kline_rows(impulse_waypoints(), total=200),
            "ETHUSDT": _kline_rows(triangle_wps, total=160),
            "SOLUSDT": _kline_rows(double_wps, total=120),
        }

        class FixtureHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                cls.fixture_hits["count"] += 1
                if cls.fixture_state["fail"]:
                    self.send_response(500)
                    self.end_headers()
                    self.wfile.write(b"fail")
                    return
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path.endswith("/ticker"):
                    # v101 — 2초 폴백 티커 픽스처(바이낸스 24hr ticker 응답 모양)
                    tick_rows = []
                    for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
                        full_t = rows_by_symbol[sym]
                        tick_rows.append({"symbol": sym, "lastPrice": str(full_t[-1][4]),
                                          "openPrice": str(full_t[0][1]), "priceChangePercent": "0.00"})
                    body = json.dumps(tick_rows).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                sym = (qs.get("symbol") or ["BTCUSDT"])[0]
                full = rows_by_symbol.get(sym) or rows_by_symbol["BTCUSDT"]
                # limit 만큼 뒤에서 잘라 돌려준다(실제 바이낸스처럼)
                try:
                    lim = int((qs.get("limit") or ["200"])[0])
                except ValueError:
                    lim = 200
                body = json.dumps(full[-lim:]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):  # noqa: D401
                return

        cls.fixture_port = _free_port()
        cls.fixture_server = http.server.ThreadingHTTPServer(("127.0.0.1", cls.fixture_port), FixtureHandler)
        cls.fixture_thread = threading.Thread(target=cls.fixture_server.serve_forever, daemon=True)
        cls.fixture_thread.start()

        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(env, ADMIN_PASSWORD="chart-test-pw", CLAREDEX_EVENT_REMINDERS="0",
                   CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0", CLAREDEX_SESSION_SECRET="chart-test-secret",
                   CLAREDEX_CHART_KLINE_URL=f"http://127.0.0.1:{cls.fixture_port}/klines",
                   CLAREDEX_CHART_TICKER_URL=f"http://127.0.0.1:{cls.fixture_port}/ticker",
                   CLAREDEX_CHART_KLINE_TTL="0.6", CLAREDEX_CHART_HEATMAP_TTL="0.6",
                   CLAREDEX_CHART_TICKER_TTL="0.6")
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(240):
            if cls.proc.poll() is not None:
                break
            try:
                urllib.request.urlopen(cls.base + "/api/health", timeout=1.5)
                cls.ready = True
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=8)
        except Exception:  # noqa: BLE001
            cls.proc.kill()
        cls.fixture_server.shutdown()
        cls.fixture_server.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        if not self.ready:
            self.skipTest("서버가 뜨지 않았습니다")

    def _call(self, path):
        req = urllib.request.Request(self.base + path, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as res:
                return res.status, json.loads(res.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read() or b"{}")
            except Exception:  # noqa: BLE001
                return exc.code, {}

    def test_invalid_symbol_and_interval_400(self):
        st, data = self._call("/api/chart/klines?symbol=DOGEUSDT&interval=15m")
        self.assertEqual(st, 400)
        self.assertEqual(data.get("code"), "invalid_symbol")
        self.assertEqual(data.get("allowed"), ["BTCUSDT", "ETHUSDT", "SOLUSDT"])
        st, data = self._call("/api/chart/analysis?symbol=BTCUSDT&interval=2m")
        self.assertEqual(st, 400)
        self.assertEqual(data.get("code"), "invalid_interval")
        self.assertEqual(data.get("allowed"), ["1m", "5m", "15m", "30m", "1h", "4h", "1d"])

    def test_limit_clamped_60_to_300(self):
        st, hi = self._call("/api/chart/klines?symbol=BTCUSDT&interval=15m&limit=999")
        self.assertEqual(st, 200)
        self.assertEqual(hi["limit"], 300)
        self.assertEqual(hi["count"], 200)  # 픽스처는 200봉만 준다
        st, lo = self._call("/api/chart/klines?symbol=ETHUSDT&interval=1h&limit=5")
        self.assertEqual(st, 200)
        self.assertEqual(lo["limit"], 60)
        self.assertEqual(lo["count"], 60)
        st, dflt = self._call("/api/chart/klines?symbol=SOLUSDT&interval=1d&limit=abc")
        self.assertEqual(st, 200)
        self.assertEqual(dflt["limit"], 200)

    def test_klines_payload_and_cache(self):
        before = self.fixture_hits["count"]
        st, data = self._call("/api/chart/klines?symbol=BTCUSDT&interval=30m&limit=150")
        self.assertEqual(st, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["symbol"], "BTCUSDT")
        self.assertEqual(data["interval"], "30m")
        self.assertEqual(len(data["bars"]), 150)
        bar = data["bars"][-1]
        for key in ("t", "o", "h", "l", "c", "v"):
            self.assertIn(key, bar)
        self.assertIn("as_of", data)
        self.assertTrue(data["as_of"].endswith("+09:00"))
        self.assertIs(data["stale"], False)
        self.assertEqual(data["feed"], "fixture")
        self.assertIn("픽스처", data["source"])
        self.assertEqual(data["price"], round(bar["c"], 8))
        self.assertEqual(data["poll_seconds"], 12)
        self.assertEqual(data["cache_ttl_seconds"], 0.6)
        # 두 번째 호출은 캐시로 — 업스트림 호출이 늘지 않는다
        hits_after_first = self.fixture_hits["count"]
        st2, data2 = self._call("/api/chart/klines?symbol=BTCUSDT&interval=30m&limit=150")
        self.assertEqual(st2, 200)
        self.assertEqual(data2["served_from"], "cache")
        self.assertEqual(self.fixture_hits["count"], hits_after_first)

    def test_analysis_payload(self):
        st, data = self._call("/api/chart/analysis?symbol=BTCUSDT&interval=5m&limit=200")
        self.assertEqual(st, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["symbol"], "BTCUSDT")
        self.assertEqual(data["feed"], "fixture")
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["wave"]["primary"]["direction"], "up")
        self.assertIsNotNone(data["wave"]["alternative"])
        self.assertEqual(data["fibonacci"]["status"], "ok")
        self.assertEqual(len(data["fibonacci"]["levels"]), 8)
        self.assertEqual(data["volume_attention"]["ok"], True)
        self.assertTrue(data["volume_attention"]["ma"])
        self.assertIn("참고", data["disclaimer"])
        self.assertEqual(data["as_of"][-6:], "+09:00")
        # 패턴은 ETH(삼각수렴)·SOL(쌍바닥) 픽스처에서 확인
        st2, tri = self._call("/api/chart/analysis?symbol=ETHUSDT&interval=1h&limit=160")
        self.assertEqual(st2, 200)
        self.assertEqual(tri["patterns"]["status"], "ok")
        self.assertIn("symmetric_triangle", [p["kind"] for p in tri["patterns"]["patterns"]])
        st3, dbl = self._call("/api/chart/analysis?symbol=SOLUSDT&interval=4h&limit=120")
        self.assertEqual(st3, 200)
        self.assertIn("double_bottom", [p["kind"] for p in dbl["patterns"]["patterns"]])

    def test_stale_cache_when_upstream_fails(self):
        st, first = self._call("/api/chart/klines?symbol=SOLUSDT&interval=4h&limit=120")
        self.assertEqual(st, 200)
        self.assertIs(first["stale"], False)
        self.fixture_state["fail"] = True
        try:
            time.sleep(0.75)  # TTL(0.6초) 만료
            st, second = self._call("/api/chart/klines?symbol=SOLUSDT&interval=4h&limit=120")
            self.assertEqual(st, 200)
            self.assertIs(second["stale"], True)
            self.assertEqual(second["served_from"], "stale_cache")
            self.assertEqual(len(second["bars"]), 120)
            self.assertIn("지연", second.get("note", ""))
            # 캐시가 없는 조합은 503
            st, missing = self._call("/api/chart/klines?symbol=ETHUSDT&interval=1m&limit=80")
            self.assertEqual(st, 503)
            self.assertEqual(missing.get("code"), "upstream_unavailable")
        finally:
            cls_state_reset(self)

    def test_heatmap_api_payload_and_cache(self):
        before = self.fixture_hits["count"]
        st, data = self._call("/api/chart/heatmap?symbol=BTCUSDT")
        self.assertEqual(st, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["symbol"], "BTCUSDT")
        self.assertEqual(data["interval"], "1h")
        self.assertEqual(data["feed"], "fixture")
        self.assertEqual(data["served_from"], "live")
        self.assertIs(data["stale"], False)
        self.assertEqual(data["cache_ttl_seconds"], 0.6)
        self.assertEqual(data["limit"], 720)
        self.assertEqual(data["count"], 200)
        self.assertEqual(len(data["cells"]), 168)
        self.assertEqual(len(data["hours"]), 24)
        self.assertEqual(len(data["weekdays"]), 7)
        self.assertEqual(len(data["blocks"]), 6)
        self.assertEqual(len(data["blocks"][0]["days"]), 7)
        self.assertEqual(data["disclaimer"], ca.HEATMAP_DISCLAIMER)
        self.assertIn("예측하지 않습니다", data["disclaimer"])
        self.assertIn("current_kst", data)
        self.assertIn("weekday", data["current_kst"])
        self.assertIn("hour", data["current_kst"])
        self.assertIn("label", data["current_kst"])
        self.assertTrue(data["as_of"].endswith("+09:00"))
        # 셀 표본 합 = 전체 봉 수, 셀 rvol 가중평균 ≈ 1.0
        self.assertEqual(sum(c["n"] for c in data["cells"]), data["count"])
        wsum = sum(c["rvol"] * c["n"] for c in data["cells"] if c["n"] and c["rvol"] is not None)
        self.assertAlmostEqual(wsum / data["count"], 1.0, delta=0.02)
        self.assertGreater(self.fixture_hits["count"], before)
        # 두 번째 호출은 캐시로 — 업스트림 호출이 늘지 않는다
        hits_after = self.fixture_hits["count"]
        st2, data2 = self._call("/api/chart/heatmap?symbol=BTCUSDT")
        self.assertEqual(st2, 200)
        self.assertEqual(data2["served_from"], "cache")
        self.assertEqual(self.fixture_hits["count"], hits_after)

    def test_heatmap_invalid_symbol_400_and_limit_clamp(self):
        st, data = self._call("/api/chart/heatmap?symbol=DOGEUSDT")
        self.assertEqual(st, 400)
        self.assertEqual(data.get("code"), "invalid_symbol")
        self.assertEqual(data.get("allowed"), ["BTCUSDT", "ETHUSDT", "SOLUSDT"])
        st, lo = self._call("/api/chart/heatmap?symbol=ETHUSDT&limit=5")
        self.assertEqual(st, 200)
        self.assertEqual(lo["limit"], 168)
        self.assertEqual(lo["count"], 160)  # 픽스처 ETH 는 160봉
        st, hi = self._call("/api/chart/heatmap?symbol=ETHUSDT&limit=99999")
        self.assertEqual(st, 200)
        self.assertEqual(hi["limit"], 1000)
        st, bad = self._call("/api/chart/heatmap?symbol=ETHUSDT&limit=abc")
        self.assertEqual(st, 200)
        self.assertEqual(bad["limit"], 720)

    def test_heatmap_stale_cache_and_503(self):
        st, first = self._call("/api/chart/heatmap?symbol=SOLUSDT")
        self.assertEqual(st, 200)
        self.assertIs(first["stale"], False)
        self.fixture_state["fail"] = True
        try:
            time.sleep(0.75)  # TTL(0.6초) 만료
            st, second = self._call("/api/chart/heatmap?symbol=SOLUSDT")
            self.assertEqual(st, 200)
            self.assertIs(second["stale"], True)
            self.assertEqual(second["served_from"], "stale_cache")
            self.assertEqual(len(second["cells"]), 168)
            self.assertIn("지연", second.get("note", ""))
            # 캐시가 없는 조합은 503
            st, missing = self._call("/api/chart/heatmap?symbol=ETHUSDT&limit=500")
            self.assertEqual(st, 503)
            self.assertEqual(missing.get("code"), "upstream_unavailable")
        finally:
            cls_state_reset(self)

    def test_tickers_api_payload_and_cache(self):
        # v101 — WebSocket 차단 환경용 2초 폴백 티커(공개 티커 1회 호출 · 1.5초 TTL 캐시)
        before = self.fixture_hits["count"]
        st, data = self._call("/api/chart/tickers")
        self.assertEqual(st, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["feed"], "fixture")
        self.assertIn("픽스처", data["source"])
        self.assertIs(data["stale"], False)
        self.assertEqual(data["poll_seconds"], 2)
        self.assertEqual(data["cache_ttl_seconds"], 0.6)
        self.assertTrue(data["as_of"].endswith("+09:00"))
        self.assertEqual([t["symbol"] for t in data["tickers"]], ["BTCUSDT", "ETHUSDT", "SOLUSDT"])
        for t in data["tickers"]:
            self.assertGreater(t["price"], 0)
            self.assertIsNotNone(t["change_pct"])
        self.assertGreater(self.fixture_hits["count"], before)
        # 두 번째 호출은 캐시로 — 업스트림 호출이 늘지 않는다
        hits_after = self.fixture_hits["count"]
        st2, data2 = self._call("/api/chart/tickers")
        self.assertEqual(st2, 200)
        self.assertEqual(data2["served_from"], "cache")
        self.assertEqual(self.fixture_hits["count"], hits_after)
        # 상류 장애 → stale 캐시로 버틴다
        self.fixture_state["fail"] = True
        try:
            time.sleep(0.75)
            st3, data3 = self._call("/api/chart/tickers")
            self.assertEqual(st3, 200)
            self.assertIs(data3["stale"], True)
            self.assertEqual(data3["served_from"], "stale_cache")
            self.assertIn("지연", data3.get("note", ""))
            self.assertEqual(len(data3["tickers"]), 3)
        finally:
            cls_state_reset(self)

    def test_chart_routes_and_compliance(self):
        for path in ("/chart", "/chart/", "/chart.html"):
            with urllib.request.urlopen(self.base + path, timeout=10) as res:
                body = res.read().decode("utf-8", "replace")
                self.assertEqual(res.status, 200)
                self.assertIn("/assets/chart.js", body)
                self.assertIn("유사투자자문업자로 정식 금융투자업자가 아닙니다", body)
        # sitemap 에 /chart 포함
        with urllib.request.urlopen(self.base + "/sitemap.xml", timeout=10) as res:
            xml = res.read().decode("utf-8", "replace")
            self.assertIn("/chart</loc>", xml)


def cls_state_reset(testcase):
    testcase.fixture_state["fail"] = False


if __name__ == "__main__":
    unittest.main()

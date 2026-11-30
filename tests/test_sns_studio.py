"""sns_studio 테스트 — 쓰레드 7일 로테이션·금지어·릴스 스크립트/렌더링.

실행:
    python3 tests/test_sns_studio.py
    python3 -m unittest tests.test_sns_studio -v      (레포 루트에서)

네트워크·이미지 생성 없이 돈다(릴스 렌더는 추상 배경 + 짧은 길이).
"""
from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import sns_studio  # noqa: E402

SAMPLE_MARKET = {
    "generated_at": "2026-11-30T09:00:00+09:00",
    "values": {
        "btc_krw": 79_924_000.0,
        "btc_usd": 59_113.95,
        "usdkrw": 1334.28,
        "kimp_pct": 1.33,
        "fng": 19.0,
        "long_pct": 76.4,
    },
    "fng_history": [12, 10, 11],
    "btc_history": [83_531_000, 81_500_000, 80_000_000],
    "posts": [
        {"title": "마이크로스트래티지(MSTR), 8-K 수시공시 제출 (2026-11-30)",
         "published_at": "2026-11-30T22:00:14+09:00"},
        {"title": "한국은행, [보도자료] 2026년 10월중 거주자외화예금 동향",
         "published_at": "2026-11-30T12:00:00+09:00"},
    ],
    "events": [
        {"title": "미 11월 고용보고서(실업률·비농업 고용)", "org": "미 노동통계국(BLS)",
         "datetime_kst": "2026-12-04T22:30:00+09:00", "importance": "S"},
        {"title": "FOMC 회의 결과 발표 (12/8~9)", "org": "미 연방준비제도(Fed)",
         "datetime_kst": "2026-12-10T04:00:00+09:00", "importance": "S"},
        {"title": "미 11월 소비자물가지수(CPI)", "org": "미 노동통계국(BLS)",
         "datetime_kst": "2026-12-10T22:30:00+09:00", "importance": "S"},
    ],
}

MONDAY = date(2026, 11, 30)


class MarketNormalizeTest(unittest.TestCase):
    def test_api_market_shape(self):
        m = sns_studio.normalize_market(SAMPLE_MARKET)
        self.assertAlmostEqual(m["btc_krw"], 79_924_000.0)
        self.assertAlmostEqual(m["kimp_pct"], 1.33)
        self.assertAlmostEqual(m["fng"], 19.0)
        self.assertAlmostEqual(m["long_pct"], 76.4)
        self.assertAlmostEqual(m["short_pct"], 23.6)
        self.assertEqual(m["fng_band"], "극단적 공포")

    def test_ticker_style_and_plain_keys(self):
        ticker = {"items": [{"key": "kimchi_premium", "value": 0.74},
                            {"key": "fear_greed", "value": 12},
                            {"key": "long_short", "value": 2.48}],
                  "values": {"btc_krw": 83_531_000}}
        m = sns_studio.normalize_market(ticker)
        self.assertAlmostEqual(m["kimp_pct"], 0.74)
        self.assertAlmostEqual(m["fng"], 12)
        self.assertAlmostEqual(m["long_pct"], 71.3, places=1)
        plain = sns_studio.normalize_market({"btc_krw": 1, "kimp": 0.5, "fear_greed": 30,
                                             "long_ratio": 2.0})
        self.assertAlmostEqual(plain["kimp_pct"], 0.5)
        self.assertAlmostEqual(plain["fng"], 30)
        self.assertAlmostEqual(plain["long_pct"], 66.7, places=1)

    def test_empty_market_does_not_crash(self):
        m = sns_studio.normalize_market({})
        self.assertIsNone(m["btc_krw"])
        self.assertEqual(m["fng_band"], "")
        post = sns_studio.generate_threads_post(MONDAY, {})
        self.assertTrue(post["text"].strip())
        self.assertEqual(sns_studio.check_threads_text(post["text"]), [])

    def test_fng_streak(self):
        m = sns_studio.normalize_market(SAMPLE_MARKET)
        self.assertEqual(sns_studio._fng_streak(m), 4)
        warm = sns_studio.normalize_market({**SAMPLE_MARKET, "fng_history": [40, 35]})
        self.assertIsNone(sns_studio._fng_streak(warm))


class ThreadsRotationTest(unittest.TestCase):
    def test_seven_days_seven_formats(self):
        week = sns_studio.generate_threads_week(MONDAY, SAMPLE_MARKET)
        self.assertEqual(len(week), 7)
        ids = [p["format_id"] for p in week]
        self.assertEqual(ids, ["fact_reversal", "number_card", "coin_pov", "breaking_three",
                               "debate", "data_compare", "next_week"])
        self.assertEqual(len(set(ids)), 7)
        self.assertEqual([p["weekday"] for p in week], ["월", "화", "수", "목", "금", "토", "일"])
        for i, post in enumerate(week):
            self.assertEqual(post["date"], (MONDAY + timedelta(days=i)).isoformat())

    def test_rotation_is_weekday_not_week(self):
        # 8일 뒤(다음 주 월요일)는 다시 같은 포맷이어야 한다
        a = sns_studio.generate_threads_post(MONDAY, SAMPLE_MARKET)
        b = sns_studio.generate_threads_post(MONDAY + timedelta(days=7), SAMPLE_MARKET)
        self.assertEqual(a["format_id"], b["format_id"])

    def test_no_banned_phrases_any_day(self):
        for post in sns_studio.generate_threads_week(MONDAY, SAMPLE_MARKET):
            hits = sns_studio.check_threads_text(post["text"])
            self.assertEqual(hits, [], f"{post['date']} {post['format_name']} → {hits}")
            self.assertNotIn("※", post["text"])
            self.assertNotIn("재료", post["text"])
            self.assertLessEqual(post["char_count"], 500)
            self.assertGreaterEqual(post["char_count"], 40)
            self.assertNotIn("\n\n\n", post["text"])

    def test_banned_list_covers_user_complaints(self):
        for phrase in ("재료로는", "재료에 확인되는", "도움 됐다면", "정보 제공 목적",
                       "투자 권유"):
            self.assertIn(phrase, sns_studio.BANNED_PHRASES)

    def test_market_numbers_appear(self):
        posts = {p["format_id"]: p for p in sns_studio.generate_threads_week(MONDAY, SAMPLE_MARKET)}
        self.assertIn("19", posts["number_card"]["text"])
        self.assertIn("+1.33%", posts["number_card"]["text"])
        self.assertIn("76", posts["number_card"]["text"])
        self.assertIn("7,992만원", posts["fact_reversal"]["text"])
        self.assertIn("12 → 10 → 11 → 19", posts["data_compare"]["text"])

    def test_breaking_three_without_posts(self):
        payload = {k: v for k, v in SAMPLE_MARKET.items() if k != "posts"}
        post = sns_studio.generate_threads_post(date(2026, 12, 3), payload)
        self.assertIn("3줄", post["text"])
        self.assertIn("공포탐욕", post["text"])
        self.assertNotIn("None", post["text"])

    def test_next_week_checklist_uses_calendar(self):
        post = sns_studio.generate_threads_post(date(2026, 12, 6), SAMPLE_MARKET)
        self.assertIn("□", post["text"])
        self.assertIn("12/10(목)", post["text"])
        self.assertIn("FOMC", post["text"])

    def test_headline_compression(self):
        self.assertEqual(sns_studio._headline("마이크로스트래티지(MSTR), 8-K 수시공시 제출 (2026-11-30)"),
                         "마이크로스트래티지(MSTR), 8-K 수시공시 제출")
        self.assertEqual(sns_studio._headline("한국은행, [보도자료] 10월 동향"),
                         "한국은행, 10월 동향")


class ReelsScriptTest(unittest.TestCase):
    def setUp(self):
        self.script = sns_studio.build_reels_script(MONDAY, SAMPLE_MARKET)

    def test_structure(self):
        self.assertIn("\n", self.script["hook"])
        self.assertTrue(self.script["hook"].startswith("월요일"))
        self.assertEqual(len(self.script["scenes"]), 3)
        for scene in self.script["scenes"]:
            self.assertGreater(len(scene["prompt"]), 40)
            self.assertIn("no text", scene["prompt"])
            self.assertLessEqual(len(scene["caption"]), 24)

    def test_punchline_uses_live_data(self):
        self.assertIn("공포탐욕 19", self.script["punch_data"])
        self.assertIn("롱 76%", self.script["punch_data"])
        self.assertIn("김프 +1.33%", self.script["punch_data"])
        self.assertIn("아무도 안 팔았", self.script["punch_line"])
        self.assertIn("claredex.com", self.script["caption"])
        self.assertIn("#클레어덱스", self.script["caption"])

    def test_weekday_themes_differ(self):
        hooks = {sns_studio.build_reels_script(MONDAY + timedelta(days=i), SAMPLE_MARKET)["hook"]
                 for i in range(7)}
        self.assertEqual(len(hooks), 7)

    def test_no_banned_phrases(self):
        blob = json.dumps(self.script, ensure_ascii=False)
        self.assertEqual(sns_studio.check_threads_text(blob), [])


class ReelsRenderTest(unittest.TestCase):
    def test_ffmpeg_present(self):
        self.assertTrue(Path(sns_studio.ffmpeg_path()).exists())

    def test_render_short_mp4(self):
        with tempfile.TemporaryDirectory(prefix="sns-test-") as tmp:
            out = Path(tmp) / "clip.mp4"
            thumb = Path(tmp) / "clip_thumb.png"
            info = sns_studio.generate_reels_video(
                out, market_data=SAMPLE_MARKET, date=MONDAY,
                size=(270, 480), fps=10, duration=1.6,
                generate_images=False, thumbnail_path=thumb,
            )
            self.assertTrue(out.exists())
            self.assertGreater(out.stat().st_size, 5_000)
            self.assertTrue(thumb.exists())
            self.assertTrue(info["ok"])
            self.assertEqual((info["width"], info["height"]), (270, 480))
            self.assertEqual(info["video_codec"], "h264")
            self.assertEqual(info["audio_codec"], "aac")
            self.assertAlmostEqual(info["duration"], 1.6, delta=0.4)
            frame = sns_studio.extract_frame(out, 0.5, Path(tmp) / "frame.png")
            self.assertTrue(frame.exists())

    def test_thumbnail_has_punchline(self):
        """썸네일은 펀치라인이 올라온 뒤 프레임이어야 한다 (하단 영역이 비어 있지 않음)."""
        from PIL import Image

        with tempfile.TemporaryDirectory(prefix="sns-test-") as tmp:
            out = Path(tmp) / "clip.mp4"
            info = sns_studio.generate_reels_video(
                out, market_data=SAMPLE_MARKET, date=MONDAY,
                size=(270, 480), fps=10, duration=3.0, generate_images=False,
                thumbnail_path=Path(tmp) / "thumb.png",
            )
            img = Image.open(info["thumbnail"]).convert("RGB")
            w, h = img.size
            bottom = img.crop((0, int(h * 0.78), w, h))
            colors = bottom.getcolors(maxcolors=100000) or []
            bright = sum(count for count, color in colors if sum(color) > 300)
            self.assertGreater(bright, 200, "하단 펀치라인 영역이 비어 있습니다")


if __name__ == "__main__":
    unittest.main(verbosity=2)

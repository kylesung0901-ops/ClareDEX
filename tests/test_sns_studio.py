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
        self.assertEqual(len(self.script["scenes"]), 3)
        self.assertTrue(self.script["template_id"])
        # 0·2컷=움직이는 밈, 1컷=실제 지표 패널(사용자 지적: 정적 카드 대신 실제 숫자 줌인)
        for index, scene in enumerate(self.script["scenes"]):
            self.assertLessEqual(len(scene["caption"]), 24)
            for label in scene["labels"]:
                self.assertTrue(label["text"])
                self.assertIn(label["pos"], ("tl", "tc", "tr", "ml", "mc", "mr", "bl", "bc", "br"))
            if index == 1:
                self.assertTrue(scene.get("panel"), "가운데 컷은 실제 지표 패널이어야 합니다")
                self.assertFalse(scene.get("chart_path"), "정적 요약 카드를 쓰지 않습니다")
            else:
                self.assertIn("no text", scene["prompt"])

    def test_template_pool_is_rich(self):
        ids = [t["id"] for t in sns_studio.REELS_TEMPLATES]
        self.assertGreaterEqual(len(ids), 12)
        self.assertEqual(len(ids), len(set(ids)))
        hooks = {t["hook"] for t in sns_studio.REELS_TEMPLATES}
        self.assertEqual(len(hooks), len(ids), "템플릿마다 후킹이 달라야 합니다")
        for tpl in sns_studio.REELS_TEMPLATES:
            self.assertLessEqual(len(tpl["hook"]), 2, tpl["id"])
            self.assertEqual(len(tpl["scenes"]), 3, tpl["id"])
            for scene in tpl["scenes"]:
                self.assertTrue(scene["meme_ids"], tpl["id"])
                self.assertTrue(scene["caption"])
                self.assertLessEqual(len(scene["caption"]), 24)

    def test_punchline_uses_live_data(self):
        self.assertIn("공포탐욕 19", self.script["punch_data"])
        self.assertIn("롱 76%", self.script["punch_data"])
        self.assertIn("김프 +1.33%", self.script["punch_data"])
        self.assertIn("아무도 안 팔았", self.script["punch_line"])
        self.assertIn("claredex.com", self.script["caption"])
        self.assertIn("#클레어덱스", self.script["caption"])

    def test_same_day_runs_never_repeat_a_template(self):
        """같은 날 세 번 돌려도 템플릿이 겹치지 않는다 (사용자 지적: 똑같은 영상 3개)."""
        recent: list[str] = []
        seen: list[str] = []
        for run in range(6):
            script = sns_studio.build_reels_script(MONDAY, SAMPLE_MARKET,
                                                   recent_templates=recent, seed=f"run{run}")
            self.assertNotIn(script["template_id"], recent, "최근 템플릿이 다시 나왔습니다")
            recent.append(script["template_id"])
            seen.append(script["template_id"])
        self.assertEqual(len(seen), len(set(seen)))

    def test_rotation_wraps_after_whole_pool(self):
        ids = sns_studio.template_ids()
        script = sns_studio.build_reels_script(MONDAY, SAMPLE_MARKET, recent_templates=ids)
        self.assertIn(script["template_id"], ids)
        self.assertTrue(script["hook"])

    def test_market_context_prefers_fear_template(self):
        fear_market = json.loads(json.dumps(SAMPLE_MARKET))
        fear_market["values"]["fng"] = 9.0
        fear_market["values"]["long_pct"] = 71.0
        picked = {sns_studio.build_reels_script(MONDAY + timedelta(days=i), fear_market,
                                                recent_templates=[])["template_id"]
                  for i in range(4)}
        self.assertTrue(picked & {"fear_buy", "account_night", "loss_cut_30min"}, picked)

    def test_meme_ids_come_from_library_and_rotate(self):
        import meme_library

        library = meme_library.load_assets()
        self.assertGreaterEqual(len(library), 8, "밈 자산이 없습니다 — tools/fetch_memes.py")
        script = sns_studio.build_reels_script(MONDAY, SAMPLE_MARKET)
        used = [s["meme_id"] for s in script["scenes"] if s["meme_id"]]
        self.assertEqual(len(used), 2, "밈 2컷 + 지표 패널 1컷")
        self.assertEqual(len(set(used)), 2, "한 릴스 안에서 같은 밈을 두 번 쓰지 않는다")
        known = {a.id for a in library}
        self.assertTrue(set(used) <= known, used)
        again = sns_studio.build_reels_script(MONDAY, SAMPLE_MARKET,
                                              recent_templates=[script["template_id"]],
                                              recent_memes=used)
        self.assertNotEqual(again["template_id"], script["template_id"])

    def test_no_banned_phrases(self):
        blob = json.dumps(self.script, ensure_ascii=False, default=str)
        self.assertEqual(sns_studio.check_threads_text(blob), [])

    def test_giphy_query_per_scene(self):
        import giphy_clips

        self.assertEqual(giphy_clips.query_for_tags(["panic"]), "panic")
        self.assertEqual(giphy_clips.query_for_tags(["fear", "fng"]), "scared")
        self.assertTrue(self.script["scenes"][0]["giphy_query"])
        self.assertTrue(self.script["scenes"][2]["giphy_query"])
        self.assertFalse(self.script["scenes"][1]["giphy_query"], "가운데 컷은 지표 패널")


class ReelsLayoutTest(unittest.TestCase):
    def test_safe_zones(self):
        for size in ((1080, 1920), (540, 960)):
            w, h = size
            layout = sns_studio.reels_layout(size)
            self.assertGreaterEqual(layout["hook_top"], int(h * 0.135))
            self.assertLessEqual(layout["hook_bottom"], layout["top_h"])
            self.assertLessEqual(layout["punch_bottom_limit"], h - int(h * 0.10))
            self.assertEqual(layout["scene_h"], w)
            self.assertGreater(layout["punch_bottom_limit"] - layout["punch_top"], 40)

    def test_hook_never_overflows_band(self):
        from PIL import Image, ImageDraw

        for size in ((1080, 1920), (540, 960)):
            w, h = size
            layout = sns_studio.reels_layout(size)
            band = layout["hook_bottom"] - layout["hook_top"]
            canvas = Image.new("RGB", size)
            draw = ImageDraw.Draw(canvas)
            for script in ({"hook": "한 줄"}, {"hook": "아주 긴 후킹 문장을\n두 줄로 나눠도\n세 줄이 되어도"},
                           {"hook": "\n".join(["아주 긴 문장 " * 3] * 3)}):
                lines, font, total = sns_studio._hook_block(script, w, band, draw)
                self.assertTrue(lines)
                self.assertLessEqual(total, band, script["hook"])
                self.assertLessEqual(len(lines), 5)

    def test_punch_block_fits_above_bottom_bar(self):
        from PIL import Image, ImageDraw

        w, h = 1080, 1920
        layout = sns_studio.reels_layout((w, h))
        draw = ImageDraw.Draw(Image.new("RGB", (w, h)))
        available = layout["punch_bottom_limit"] - layout["punch_top"] - 8
        script = {"punch_data": "공포탐욕 12 · 롱 76% · 김프 +1.33%",
                  "punch_line": "무서운데 아직 아무도 안 팔았습니다",
                  "brand": "claredex.com · @claredex_kr"}
        block = sns_studio._punch_block(script, w, available, draw)
        self.assertLessEqual(block["total"], available)


class IndicatorPanelTest(unittest.TestCase):
    """릴스 가운데 컷 — 정적 요약 카드 대신 실제 지표 패널 + 줌인 + 빨간 밑줄."""

    SERIES = [83_531_000, 82_800_000, 82_100_000, 81_500_000, 80_600_000,
              80_000_000, 79_500_000, 78_900_000]

    def _panel(self, tmp: Path, **kwargs) -> dict:
        market = json.loads(json.dumps(SAMPLE_MARKET))
        market["values"]["btc_delta_pct"] = -4.06
        market["items"] = [{"key": "btc_krw", "value": 79_924_000.0, "delta": -4.06},
                           {"key": "fear_greed", "value": 19.0},
                           {"key": "kimchi_premium", "value": 1.33}]
        return sns_studio.render_indicator_panel(
            market, headline="비트코인, 전일 대비 4%대 급락",
            out_path=tmp / "panel.png", series=self.SERIES, fetch=False, **kwargs)

    def test_panel_draws_real_values_and_marks_the_key_number(self):
        from PIL import Image

        with tempfile.TemporaryDirectory(prefix="panel-") as tmp:
            panel = self._panel(Path(tmp))
            with Image.open(panel["path"]) as image:
                size = image.size
        self.assertEqual(size, (1080, 1080))
        self.assertTrue(panel["highlight"], "빨간 밑줄을 그을 핵심 숫자 좌표가 필요합니다")
        self.assertEqual(panel["highlight"]["w"] > 100, True)
        self.assertEqual([t["label"] for t in panel["tiles"]],
                         ["공포탐욕", "김치프리미엄", "롱 / 숏"])
        self.assertIn("7,992", panel["caption"])  # 실수치 그대로(7,992만원)
        self.assertEqual(len(panel["series"]), len(self.SERIES))

    def _sources(self, tmp: Path, script: dict):
        from PIL import Image

        blank = tmp / "blank.png"
        Image.new("RGB", (270, 270), (20, 22, 28)).save(blank, "PNG")
        sources = []
        for scene in script["scenes"]:
            if scene.get("panel_path"):
                sources.append(sns_studio._MediaSource(
                    {"kind": "image", "path": scene["panel_path"], "fit": "panel"}, scene))
            else:
                sources.append(sns_studio._MediaSource({"kind": "image", "path": str(blank),
                                                        "fit": "cover"}, scene))
        return sources

    @staticmethod
    def _longest_red_run(frame, top: int, bottom: int) -> int:
        """한 줄에서 이어지는 빨간 픽셀의 최장 길이 — 빨간 밑줄을 찾는 데 쓴다."""
        img = frame.convert("RGB")
        w, h = img.size
        best = 0
        for y in range(max(0, top), min(h, bottom)):
            run = 0
            for x in range(w):
                r, g, b = img.getpixel((x, y))
                if r > 200 and g < 90 and b < 90:
                    run += 1
                    best = max(best, run)
                else:
                    run = 0
        return best

    def test_red_underline_is_drawn_over_the_panel_number(self):
        with tempfile.TemporaryDirectory(prefix="panel-") as tmp:
            tmp_path = Path(tmp)
            script = sns_studio.build_reels_script(MONDAY, self._market())
            panel = sns_studio.indicator_scene(self._market(), headline="비트코인 급락",
                                               out_dir=tmp_path, stem="p", fetch=False)
            script["scenes"][1].update(panel)
            script["duration"] = 3.0
            sources = self._sources(tmp_path, script)
            fonts = {"bold": sns_studio._font(18), "base": sns_studio._font(14)}
            layout = sns_studio.reels_layout((270, 480))
            before = sns_studio._render_frame(1.12, script, sources, 3.0, (270, 480), fonts,
                                              punch_at=2.0)
            after = sns_studio._render_frame(1.95, script, sources, 3.0, (270, 480), fonts,
                                             punch_at=2.0)
            scene_top, scene_bottom = layout["top_h"], layout["top_h"] + layout["scene_h"]
            early_run = self._longest_red_run(before, scene_top, scene_bottom)
            late_run = self._longest_red_run(after, scene_top, scene_bottom)
        self.assertLess(early_run, 25, f"밑줄 긋기 전에는 긴 빨간 줄이 없어야 합니다 ({early_run})")
        self.assertGreater(late_run, 45, f"핵심 숫자 아래 빨간 밑줄이 그어져야 합니다 ({late_run})")

    def _market(self) -> dict:
        market = json.loads(json.dumps(SAMPLE_MARKET))
        market["values"]["btc_delta_pct"] = -4.06
        market["items"] = [{"key": "btc_krw", "value": 79_924_000.0, "delta": -4.06},
                           {"key": "fear_greed", "value": 19.0},
                           {"key": "kimchi_premium", "value": 1.33}]
        return market

    def test_panel_zooms_in_toward_the_number(self):
        with tempfile.TemporaryDirectory(prefix="panel-") as tmp:
            tmp_path = Path(tmp)
            script = sns_studio.build_reels_script(MONDAY, self._market())
            script["scenes"][1].update(sns_studio.indicator_scene(
                self._market(), headline="비트코인 급락", out_dir=tmp_path, stem="z", fetch=False))
            sources = self._sources(tmp_path, script)
            panel_source = sources[1]
            panel_source.frame(0.02, 3.0, 270)
            first = panel_source.last_box
            panel_source.frame(2.9, 3.0, 270)
            last = panel_source.last_box
        self.assertIsNotNone(first)
        self.assertIsNotNone(last)
        self.assertLess(last[2], first[2] - 1, "시간이 흐르면 더 좁게(확대) 잘라야 합니다")
        self.assertGreater(last[3], 0)


class NarrationTest(unittest.TestCase):
    """일레븐랩스 나레이션 — 키가 있으면 음성을 깔고, 없거나 실패하면 비트만 쓴다."""

    def test_narration_text_drops_links_and_hashtags(self):
        text = sns_studio.narration_text(
            {"hook": "공포탐욕 6\n아직 안 팔았습니다", "punch_data": "공포탐욕 6 · 김프 +3.5%",
             "punch_line": "숫자는 3초마다 바뀝니다 #코인",
             "caption": "https://www.claredex.com/?utm_source=instagram"})
        self.assertNotIn("http", text)
        self.assertNotIn("#", text)
        self.assertIn("공포탐욕 6", text)
        self.assertIn("아직 안 팔았습니다", text)

    def test_without_key_voice_is_off(self):
        with mock.patch.dict(os.environ, {"ELEVENLABS_API_KEY": ""}, clear=False):
            result = sns_studio.elevenlabs_voice("안녕", "/tmp/never.mp3")
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "off")
        self.assertEqual(result["reason"], "no_api_key")

    def test_voice_request_writes_audio_and_reports_voice(self):
        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b"ID3" + b"0" * 4000

        def fake_urlopen(request, timeout=0):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.headers)
            captured["body"] = json.loads(request.data.decode("utf-8"))
            return FakeResponse()

        with tempfile.TemporaryDirectory(prefix="voice-") as tmp, \
                mock.patch.object(sns_studio.urllib.request, "urlopen", fake_urlopen):
            out = Path(tmp) / "voice.mp3"
            result = sns_studio.elevenlabs_voice("오늘의 지표입니다", out, key="k-1",
                                                 voice_id="v-9")
            self.assertTrue(out.exists())
        self.assertTrue(result["ok"], result)
        self.assertIn("/v1/text-to-speech/v-9", captured["url"])
        self.assertEqual(captured["body"]["text"], "오늘의 지표입니다")
        self.assertEqual(result["voice_id"], "v-9")

    def test_narration_mix_keeps_audio_alive(self):
        with tempfile.TemporaryDirectory(prefix="voice-") as tmp:
            tmp_path = Path(tmp)
            beat = sns_studio._synthesize_beat(tmp_path / "beat.wav", 2.0, punch_at=1.2)
            voice = sns_studio._synthesize_beat(tmp_path / "voice.wav", 1.2, punch_at=0.5)
            mixed = sns_studio._mix_narration(beat, voice, tmp_path / "mix.wav", 2.0)
            self.assertIsNotNone(mixed)
            self.assertTrue(Path(mixed).exists())
            self.assertGreater(Path(mixed).stat().st_size, 1000)


class ReelsRenderTest(unittest.TestCase):
    def test_ffmpeg_present(self):
        self.assertTrue(Path(sns_studio.ffmpeg_path()).exists())

    def test_render_short_mp4(self):
        with tempfile.TemporaryDirectory(prefix="sns-test-") as tmp:
            out = Path(tmp) / "clip.mp4"
            thumb = Path(tmp) / "clip_thumb.png"
            info = sns_studio.generate_reels_video(
                out, market_data=SAMPLE_MARKET, date=MONDAY,
                size=(270, 480), fps=10, duration=1.6, giphy=False,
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

    def test_audio_is_not_silent(self):
        """인스타에서 🔇 로 보이는 '무음 릴스' 방지 — 실제 음량을 숫자로 확인한다."""
        with tempfile.TemporaryDirectory(prefix="sns-test-") as tmp:
            out = Path(tmp) / "clip.mp4"
            info = sns_studio.generate_reels_video(
                out, market_data=SAMPLE_MARKET, date=MONDAY,
                size=(270, 480), fps=10, duration=2.0, giphy=False,
                generate_images=False, thumbnail_path=Path(tmp) / "t.png",
            )
            levels = info.get("audio_levels") or {}
            self.assertEqual(info["audio_codec"], "aac")
            self.assertTrue(info.get("audio_ok"), levels)
            self.assertGreater(levels.get("max_db", -99), -6)
            self.assertGreater(levels.get("mean_db", -99), -30)

    def test_thumbnail_has_punchline(self):
        """썸네일은 펀치라인이 올라온 뒤 프레임이어야 한다 (하단 영역이 비어 있지 않음)."""
        from PIL import Image

        with tempfile.TemporaryDirectory(prefix="sns-test-") as tmp:
            out = Path(tmp) / "clip.mp4"
            info = sns_studio.generate_reels_video(
                out, market_data=SAMPLE_MARKET, date=MONDAY,
                size=(270, 480), fps=10, duration=3.0, giphy=False,
                generate_images=False, thumbnail_path=Path(tmp) / "thumb.png",
            )
            img = Image.open(info["thumbnail"]).convert("RGB")
            w, h = img.size
            bottom = img.crop((0, int(h * 0.78), w, h))
            colors = bottom.getcolors(maxcolors=100000) or []
            bright = sum(count for count, color in colors if sum(color) > 300)
            self.assertGreater(bright, 200, "하단 펀치라인 영역이 비어 있습니다")

    def test_hook_pixels_live_below_instagram_header(self):
        """상단 후킹이 y>=0.135h 아래에서 시작하고, 그 위(헤더 자리)에는 글자가 없다."""
        from PIL import Image

        with tempfile.TemporaryDirectory(prefix="sns-test-") as tmp:
            out = Path(tmp) / "clip.mp4"
            info = sns_studio.generate_reels_video(
                out, market_data=SAMPLE_MARKET, date=MONDAY,
                size=(270, 480), fps=10, duration=1.6, giphy=False,
                generate_images=False, thumbnail_path=Path(tmp) / "thumb.png",
            )
            frame = sns_studio.extract_frame(out, 0.2, Path(tmp) / "first.png")
            img = Image.open(frame).convert("RGB")
            w, h = img.size
            header = img.crop((0, 0, w, int(h * 0.135)))
            bright = sum(count for count, color in (header.getcolors(maxcolors=100000) or [])
                         if sum(color) > 330)
            self.assertLess(bright, 60, "인스타 헤더 자리에 후킹이 올라가 있습니다")
            band = img.crop((0, int(h * 0.135), w, int(h * 0.27)))
            bright_band = sum(count for count, color in (band.getcolors(maxcolors=100000) or [])
                              if sum(color) > 330)
            self.assertGreater(bright_band, 100, "후킹이 세이프존 안에 보이지 않습니다")


class MemeLibraryTest(unittest.TestCase):
    def test_library_is_populated(self):
        import meme_library

        assets = meme_library.load_assets()
        self.assertGreaterEqual(len(assets), 8)
        self.assertEqual(len({a.id for a in assets}), len(assets))
        for asset in assets[:5]:
            self.assertTrue(asset.path.is_file())
            self.assertIn(asset.kind, ("image", "video"))
            self.assertIn(asset.fit, ("cover", "contain"))

    def test_pick_avoids_recent(self):
        import meme_library

        assets = meme_library.load_assets()
        first = meme_library.pick(assets, seed="a")
        self.assertIsNotNone(first)
        second = meme_library.pick(assets, seed="a", exclude=[first.id])
        self.assertNotEqual(first.id, second.id)

    def test_fallback_cards_render(self):
        import tempfile as tf

        import meme_library

        with tf.TemporaryDirectory() as tmp:
            cards = meme_library.ensure_fallback(Path(tmp), count=3)
            self.assertEqual(len(cards), 3)
            from PIL import Image

            with Image.open(cards[0].path) as img:
                self.assertEqual(img.size, (1080, 1080))


class GiphyClipTest(unittest.TestCase):
    def test_query_mapping(self):
        import giphy_clips

        self.assertEqual(giphy_clips.query_for_tags(["panic"]), "panic")
        self.assertEqual(giphy_clips.query_for_tags(["crying", "sad"]), "crying")
        self.assertEqual(giphy_clips.query_for_tags(["nope"]), giphy_clips.DEFAULT_QUERY)

    def test_cached_clips_are_valid(self):
        """캐시된 GIPHY 클립은 진짜 MP4 여야 한다(HTML 오류 페이지 금지)."""
        import giphy_clips

        clips = giphy_clips.cached_clips()
        if not clips:
            self.skipTest("GIPHY 캐시 없음 (오프라인)")
        for clip in clips[:4]:
            self.assertTrue(clip.path.is_file())
            self.assertGreater(clip.path.stat().st_size, 20_000)
            with open(clip.path, "rb") as fh:
                self.assertIn(b"ftyp", fh.read(12))
            self.assertGreater(clip.duration, 0.3)

    def test_frames_extract_from_cached_clip(self):
        import giphy_clips

        clips = giphy_clips.cached_clips()
        if not clips:
            self.skipTest("GIPHY 캐시 없음 (오프라인)")
        meta = giphy_clips.extract_frames(clips[0], fps=10, size=360)
        self.assertIsNotNone(meta)
        self.assertGreater(meta["count"], 3)
        self.assertTrue(Path(meta["dir"]).is_dir())


if __name__ == "__main__":
    unittest.main(verbosity=2)

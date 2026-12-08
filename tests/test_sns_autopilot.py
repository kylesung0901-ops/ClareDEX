"""sns_autopilot 테스트 — 급속보 전용 3채널 발행 (2026-12-04 개편).

    python3 -m pytest -q tests/test_sns_autopilot.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import sns_autopilot as sa  # noqa: E402
import sns_breaking as sb  # noqa: E402
import sns_studio  # noqa: E402

DAY = config.now_kst().date()
NOW = datetime(DAY.year, DAY.month, DAY.day, 17, 52, tzinfo=config.KST)

MARKET = {"values": {"btc_krw": 69_045_000.0, "kimchi_premium": 3.2, "fear_greed": 6},
          "items": [{"key": "btc_krw", "value": 69_045_000.0, "delta": -8.53},
                    {"key": "kimchi_premium", "value": 3.2},
                    {"key": "fear_greed", "value": 6}]}

ALL_READY = {"threads": {"ready": True, "missing": []},
             "telegram": {"ready": True, "missing": []},
             "instagram": {"ready": True, "missing": []}}


def signal(delta: float = -8.53) -> dict:
    return {"kind": "price", "symbol": "BTC", "topic": "btc_move", "importance": "S",
            "headline": f"비트코인 {abs(delta):.2f}% 급락", "observed": delta,
            "price": 69_045_000.0, "values": MARKET["values"],
            "at": config.iso_kst(NOW), "key": f"breaking:btc_move:{DAY.isoformat()}",
            "item": {"key": "btc_krw", "value": 69_045_000.0, "delta": delta}}


class StubPublishers:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def threads(self, text, **kwargs):
        self.calls.append(("threads", {"text": text, **kwargs}))
        return {"ok": True, "status": "published", "post_id": "t1"}

    def telegram(self, text, **kwargs):
        self.calls.append(("telegram", {"text": text, **kwargs}))
        return {"ok": True, "status": "published", "message_id": 1}

    def instagram(self, path, caption):
        self.calls.append(("instagram", {"path": path, "caption": caption}))
        return {"ok": True, "status": "published", "media_id": "ig1"}


class RunTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="claredex-autopilot-")
        self.root = Path(self.tmp.name)
        self.state = self.root / "autopilot.json"
        self.media = self.root / "media"
        self.media.mkdir()
        self._env = {k: os.environ.get(k) for k in ("SNS_BREAKING_MEDIA_DIR",)}
        os.environ["SNS_BREAKING_MEDIA_DIR"] = str(self.media)

    def tearDown(self) -> None:
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def run_breaking(self, *, publishers=None, dry_run=False, state_path=None, **kwargs):
        stubs = publishers or StubPublishers()
        with mock.patch.object(sa, "readiness", return_value=ALL_READY):
            result = sa.run(breaking=True, market=MARKET, posts=[], now=NOW,
                            signal=signal(), state_path=state_path or self.state,
                            publish_map={"threads": stubs.threads,
                                         "telegram": stubs.telegram,
                                         "instagram": stubs.instagram},
                            render_video=lambda *a, **k: {"ok": False, "status": "skipped"},
                            visual_fetch=False, dry_run=dry_run, **kwargs)
        return result, stubs

    def test_no_breaking_means_no_publish(self) -> None:
        stubs = StubPublishers()
        with mock.patch.object(sa, "readiness", return_value=ALL_READY):
            result = sa.run(breaking=False, market={"values": {}, "items": []}, posts=[],
                            now=NOW, state_path=self.state,
                            publish_map={"threads": stubs.threads})
        self.assertEqual(result["status"], "skipped")
        self.assertIn(result["reason"], ("no_breaking_signal", "breaking_only"))
        self.assertEqual(stubs.calls, [])

    def test_breaking_publishes_three_channels_with_new_graphic(self) -> None:
        result, stubs = self.run_breaking()
        self.assertEqual(result["status"], "published", result.get("summary"))
        self.assertEqual({c[0] for c in stubs.calls}, {"threads", "telegram"})
        self.assertIn("instagram", result["channels"])
        image = result["image"]
        self.assertTrue(Path(image["path"]).is_file())
        self.assertTrue(image["path"].endswith(".png"))
        # 본문(답글 제외)에는 주소·해시태그·브랜드가 없다 — 링크는 v75 답글 CTA 한 줄로만 간다
        main_calls = [p for _, p in stubs.calls if not p.get("reply_to")]
        self.assertEqual(len(main_calls), 2)
        for payload in main_calls:
            text = payload["text"]
            self.assertNotIn("claredex.com", text)
            self.assertNotIn("#", text)
            self.assertNotIn("클레어덱스", text)
            self.assertLessEqual(len(text.splitlines()), 4)
        # 쓰레드 답글 1건에만 utm 링크가 붙는다
        replies = [p for _, p in stubs.calls if p.get("reply_to")]
        self.assertEqual(len(replies), 1)
        self.assertIn("utm_source=threads", replies[0]["text"])
        self.assertIn("utm_medium=social", replies[0]["text"])
        # 사진은 공개 URL 이 만들어질 때만 함께 넘긴다(여기서는 임시 폴더라 빈 값).
        self.assertEqual(result["image"]["url"], "")
        state = sa.load_state(self.state)
        self.assertIn(signal()["key"], state["posted_keys"])

    def test_same_event_is_not_posted_twice(self) -> None:
        self.run_breaking()
        result, stubs = self.run_breaking()
        self.assertEqual(result["reason"], "duplicate_event")
        self.assertEqual(stubs.calls, [])

    def test_dry_run_touches_nothing(self) -> None:
        result, stubs = self.run_breaking(dry_run=True)
        self.assertEqual(result["status"], "dry_run")
        self.assertEqual(stubs.calls, [])
        self.assertFalse(self.state.exists())
        self.assertTrue(str(result["texts"]["threads"]["text"]).strip())
        self.assertTrue(Path(result["image"]["path"]).is_file())

    def test_missing_credentials_skips_without_state(self) -> None:
        with mock.patch.object(sa, "readiness", return_value={
                "threads": {"ready": False, "missing": ["THREADS_ACCESS_TOKEN"]},
                "telegram": {"ready": False, "missing": ["TELEGRAM_BOT_TOKEN"]},
                "instagram": {"ready": False, "missing": ["INSTAGRAM_ACCESS_TOKEN"]}}):
            result = sa.run(breaking=True, market=MARKET, posts=[], now=NOW,
                            signal=signal(), state_path=self.state, visual_fetch=False)
        self.assertEqual(result["reason"], "no_credentials")
        self.assertFalse(self.state.exists())


class CopyTest(unittest.TestCase):
    def test_breaking_copy_is_three_or_four_plain_lines(self) -> None:
        content = sa.build_content(signal(), MARKET, DAY)
        text = content["threads"]["text"]
        lines = [line for line in text.splitlines() if line.strip()]
        self.assertTrue(3 <= len(lines) <= 4, lines)
        self.assertEqual(content["threads"]["problems"], [])
        self.assertEqual(content["telegram"]["problems"], [])
        self.assertIn("-8.53%", text)
        self.assertIn("급락", text)

    def test_copy_never_carries_links_or_brand(self) -> None:
        for sig in (signal(), {"kind": "kimp", "observed": 5.4, "price": 69_000_000,
                              "values": {"fear_greed": 6}, "headline": "김프 +5.4%"}):
            copy = sb.build_copy(sig, now=NOW, stats={})
            self.assertEqual(sb.check_copy(copy["threads"]), [])
            self.assertLessEqual(len(copy["lines"]), 4)

    def test_meme_title_uses_the_real_number(self) -> None:
        titles, accent, color = sa.meme_title(signal(-8.53))
        self.assertIn("-8.53", titles[0])
        self.assertEqual(accent, "-8.53%")
        self.assertEqual(color, "red")
        titles, accent, _ = sa.meme_title({"kind": "price", "symbol": "ETH", "observed": 6.2})
        self.assertIn("+6.20", titles[0])
        self.assertEqual(accent, "+6.20%")


class ReelsScriptTest(unittest.TestCase):
    def test_breaks_into_the_three_reference_shape(self) -> None:
        script = sa.prepare_reels_script(signal(), MARKET, DAY,
                                         copy=sa.build_content(signal(), MARKET, DAY))
        self.assertLessEqual(len(script["title_lines"]), 2)
        self.assertIn("8.53", " ".join(script["title_lines"]))
        self.assertIn(script["audio_preset"], sns_studio.AUDIO_PRESETS)
        self.assertEqual(len(script["scenes"]), 3)
        for scene in script["scenes"]:
            self.assertTrue(scene["giphy_query"], scene)
            self.assertFalse(scene.get("panel") or scene.get("panel_path"))
        first = script["scenes"][0]
        self.assertTrue(any(label.get("style") == "accent" for label in first["labels"]))
        self.assertTrue(all(scene.get("caption") for scene in script["scenes"]))

    def test_caption_is_the_breaking_copy_without_links(self) -> None:
        script = sa.prepare_reels_script(signal(), MARKET, DAY,
                                         copy=sa.build_content(signal(), MARKET, DAY))
        self.assertNotIn("claredex.com", script["caption"])
        self.assertNotIn("#", script["caption"])
        self.assertTrue(script["caption"].strip())


class PublishTest(unittest.TestCase):
    def test_threads_posts_image_when_url_is_given(self) -> None:
        captured: dict = {}

        def opener(method, url, params=None, **kwargs):
            if method == "GET":
                return {"id": "u1"}
            captured.update(params or {})
            return {"id": "post1"}

        result = sa.publish_threads("본문", token="t", user_id="u1", opener=opener,
                                    image_url="https://www.claredex.com/media/breaking/x.png")
        self.assertTrue(result["ok"])
        self.assertEqual(captured.get("media_type"), "IMAGE")
        self.assertTrue(captured.get("image_url"))

    def test_telegram_uses_photo_with_caption(self) -> None:
        captured: dict = {}

        def opener(method, url, params=None, **kwargs):
            captured.update({"url": url, "params": params or {}})
            return {"ok": True, "result": {"message_id": 5}}

        result = sa.publish_telegram("본문", token="t", chat_id="@c", opener=opener,
                                     photo_url="https://www.claredex.com/media/breaking/x.png")
        self.assertTrue(result["ok"])
        self.assertIn("sendPhoto", captured["url"])
        self.assertTrue(captured["params"].get("caption").startswith("본문"))
        # 2026-12-07 사용자 요청: 텔레그램에는 사실 글만 — 면책 문구를 붙이지 않는다.
        self.assertNotIn("유사투자자문업자", captured["params"].get("caption"))
        self.assertEqual(captured["params"].get("caption"), "본문")

    def test_telegram_without_photo_uses_message(self) -> None:
        captured: dict = {}

        def opener(method, url, params=None, **kwargs):
            captured.update({"url": url, "params": params or {}})
            return {"ok": True, "result": {"message_id": 6}}

        sa.publish_telegram("본문", token="t", chat_id="@c", opener=opener)
        self.assertIn("sendMessage", captured["url"])


class CandleFallbackTest(unittest.TestCase):
    def test_bithumb_is_used_when_upbit_is_blocked(self) -> None:
        rows = [{"t": str(i), "open": 100.0 + i, "high": 101.0 + i, "low": 99.0 + i,
                 "close": 100.5 + i} for i in range(5)]
        with mock.patch.object(sb, "_fetch_upbit", side_effect=RuntimeError("403")), \
                mock.patch.object(sb, "_fetch_bithumb", return_value=rows), \
                mock.patch.object(sb.config, "now_kst", return_value=NOW):
            got = sb.candles("BTC", fetch=True, cache_path=Path(self.tmp.name) / "c.json")
        self.assertEqual(len(got), 5)
        self.assertTrue(sb._series_stats(got)["delta_pct"] > 0)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="claredex-candles-")

    def tearDown(self) -> None:
        self.tmp.cleanup()


class StudioSourceTest(unittest.TestCase):
    def test_no_static_card_or_panel_in_script(self) -> None:
        script = sns_studio.build_reels_script(DAY, MARKET)
        self.assertFalse(any(scene.get("panel") for scene in script["scenes"]))
        self.assertNotIn("ON-CHAIN BRIEF", str(script))

    def test_insights_collector_publishing_is_disabled(self) -> None:
        import insights_collector as ic

        result = ic.check_and_publish(now=NOW)
        self.assertFalse(result["published"])
        self.assertEqual(result["status"], "disabled")
        self.assertFalse(hasattr(ic, "render_insight_chart"))


if __name__ == "__main__":
    unittest.main()

"""글로벌(영어) 텔레그램 미러 테스트 — 영어 글만·한글 이미지 차단·한국 전용 지표 차단.

    python3 -m pytest -q tests/test_telegram_global_mirror.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sns_autopilot as sa  # noqa: E402
import config  # noqa: E402
import telegram_global as tg  # noqa: E402

KOREAN = "🔴 비트코인 -8.53% 급락\n지금 69,045,000원 · 17:52 기준\n최근 24시간 최저를 새로 썼습니다"
ENGLISH = ("🔴 Bitcoin plunges -8.53%\nNow KRW 69,045,000 · as of 17:52\n"
           "A new 24-hour low was set")

ENV_KEYS = ("TELEGRAM_GLOBAL_BOT_TOKEN", "TELEGRAM_GLOBAL_CHAT_ID",
            "TELEGRAM_GLOBAL_THREAD_ID", "TELEGRAM_GLOBAL_DRY_RUN",
            "TELEGRAM_GLOBAL_TRANSLATE_MODEL", "GEMINI_API_KEY", "GOOGLE_API_KEY",
            "OPENAI_API_KEY")

PHOTO_URL = "https://www.claredex.com/media/breaking/x.png"
# 한국 전용 지표가 든 글 — 해외 독자는 모르는 값이라 글로벌에는 통째로 안 보낸다.
KIMP_KOREAN = "🔴 김치프리미엄 +1.93%\n업비트 김프가 3일 만에 최고\n국내가가 해외보다 비쌉니다"
KIMP_ENGLISH = "🔴 Kimchi premium +1.93%\nUpbit premium hits a 3-day high"


class EnvCase(unittest.TestCase):
    """환경변수 원복 — 테스트 사이에 값이 새지 않게."""

    def setUp(self) -> None:
        self._saved = {key: os.environ.get(key) for key in ENV_KEYS}
        for key in ENV_KEYS:
            os.environ.pop(key, None)

    def tearDown(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class ConfigTest(EnvCase):
    def test_off_without_bot_token(self) -> None:
        self.assertFalse(tg.configured())
        self.assertEqual(tg.chat_id(), "@claredex_global")

    def test_chat_id_defaults_to_the_global_group(self) -> None:
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "1:abc"
        self.assertTrue(tg.configured())
        self.assertEqual(tg.chat_id(), "@claredex_global")
        os.environ["TELEGRAM_GLOBAL_CHAT_ID"] = "@claredex_global"
        self.assertEqual(tg.chat_id(), "@claredex_global")

    def test_thread_id_is_used_only_when_it_is_a_positive_number(self) -> None:
        self.assertIsNone(tg.thread_id())
        for raw, expected in (("4", 4), (" 4 ", 4), ("abc", None), ("", None), ("0", None)):
            os.environ["TELEGRAM_GLOBAL_THREAD_ID"] = raw
            self.assertEqual(tg.thread_id(), expected, raw)

    def test_status_never_exposes_the_token(self) -> None:
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "999:SECRET-TOKEN"
        os.environ["TELEGRAM_GLOBAL_THREAD_ID"] = "4"
        dumped = json.dumps(tg.status(), ensure_ascii=False)
        self.assertNotIn("SECRET-TOKEN", dumped)
        self.assertEqual(tg.status()["thread_id"], 4)


class TranslateTest(EnvCase):
    def test_already_english_is_passed_through_without_a_model_call(self) -> None:
        result = tg.translate_to_english("Bitcoin -8.53% now")
        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "passthrough")

    def test_injected_translator_is_used(self) -> None:
        result = tg.translate_to_english(KOREAN, translate_fn=lambda text: ENGLISH)
        self.assertTrue(result["ok"])
        self.assertEqual(result["text"], ENGLISH)

    def test_no_translator_key_means_no_mirror(self) -> None:
        result = tg.translate_to_english(KOREAN)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "translator_unavailable")

    def test_korean_left_in_the_output_is_rejected(self) -> None:
        result = tg.translate_to_english(KOREAN, translate_fn=lambda text: "🔴 Bitcoin -8.53% 급락")
        self.assertFalse(result["ok"])
        self.assertIn("korean_remaining", result["error"])

    def test_gemini_payload_carries_the_rules_and_the_model(self) -> None:
        os.environ["GEMINI_API_KEY"] = "g-key"
        captured: dict = {}

        def http_json(url, payload, headers=None, timeout=0):
            captured.update({"url": url, "payload": payload})
            return {"candidates": [{"content": {"parts": [{"text": "```\n" + ENGLISH + "\n```"}]}}]}

        result = tg.translate_to_english(KOREAN, http_json_fn=http_json)
        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "gemini")
        self.assertEqual(result["text"], ENGLISH)          # 코드블록은 걷어낸다
        self.assertIn("gemini-2.5-flash", captured["url"])
        self.assertIn("Korean post:", json.dumps(captured["payload"], ensure_ascii=False))
        self.assertIn("No Korean characters", captured["payload"]["contents"][0]["parts"][0]["text"])

    def test_openai_is_used_when_gemini_fails(self) -> None:
        os.environ["GEMINI_API_KEY"] = "g-key"
        os.environ["OPENAI_API_KEY"] = "o-key"

        def http_json(url, payload, headers=None, timeout=0):
            if "generativelanguage" in url:
                raise RuntimeError("quota")
            return {"choices": [{"message": {"content": ENGLISH}}]}

        result = tg.translate_to_english(KOREAN, http_json_fn=http_json)
        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "openai")
        self.assertIn("quota", result["errors"][0])


class FilterRulesTest(EnvCase):
    """필터 기준 자체 — 이미지 언어는 모르면 차단, 한국 전용 지표는 표기별로 잡는다."""

    def test_only_an_explicit_english_image_counts_as_english(self) -> None:
        for lang in ("en", "EN", " en-us ", "en_us", "english"):
            self.assertTrue(tg.english_photo_lang(lang), lang)
        for lang in (None, "", "ko", "kr", "korean", "zh", "ja", "mixed"):
            self.assertFalse(tg.english_photo_lang(lang), lang)

    def test_korea_only_metric_notations(self) -> None:
        for text in ("김치프리미엄 +1.93%", "김치 프리미엄 2.1%", "김프 1.9%",
                     "Kimchi premium +1.93%", "kimchi_premium", "KIMP 1.9%"):
            self.assertTrue(tg.korea_only_topic(text), text)
        for text in ("비트코인 -8.53% 급락", "Bitcoin plunges -8.53%", "업비트 원화 거래량", ""):
            self.assertFalse(tg.korea_only_topic(text), text)


class MirrorTest(EnvCase):
    def setUp(self) -> None:
        super().setUp()
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "42:g-token"

    def test_not_configured_does_nothing(self) -> None:
        os.environ.pop("TELEGRAM_GLOBAL_BOT_TOKEN")
        with mock.patch.object(tg, "post_json") as post:
            result = tg.mirror(KOREAN, photo_url=PHOTO_URL)
        self.assertEqual(result["reason"], "not_configured")
        post.assert_not_called()

    def test_english_image_and_english_caption_with_topic_id(self) -> None:
        os.environ["TELEGRAM_GLOBAL_THREAD_ID"] = "4"
        captured: dict = {}

        def post_fn(url, payload, timeout=0):
            captured.update({"url": url, "payload": payload})
            return {"ok": True, "result": {"message_id": 77, "chat": {"username": "claredex_global"}}}

        result = tg.mirror(KOREAN, photo_url=PHOTO_URL, photo_lang="en",
                           translate_fn=lambda text: ENGLISH, post_fn=post_fn)
        self.assertTrue(result["ok"], result)
        self.assertIn("/bot42:g-token/sendPhoto", captured["url"])
        self.assertEqual(captured["payload"]["photo"], PHOTO_URL)   # 영문 이미지일 때만 사진
        self.assertEqual(captured["payload"]["caption"], ENGLISH)   # 글은 영어
        self.assertEqual(captured["payload"]["message_thread_id"], 4)
        self.assertEqual(result["message_id"], 77)
        self.assertNotIn("photo_dropped", result)

    def test_korean_image_is_never_uploaded(self) -> None:
        """한국어 차트(photo_lang 없음·"ko")는 글로벌에 사진으로 가지 않는다 — 글만 영어로."""
        for lang in (None, "ko", "zh"):
            captured: dict = {}
            result = tg.mirror(KOREAN, photo_url=PHOTO_URL, photo_lang=lang,
                               translate_fn=lambda text: ENGLISH,
                               post_fn=lambda url, payload, timeout=0:
                               captured.update({"url": url, "payload": payload}) or {"ok": True})
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["photo_dropped"], "korean_image_filtered")
            self.assertIn("/sendMessage", captured["url"])
            self.assertNotIn("photo", captured["payload"])
            self.assertEqual(captured["payload"]["text"], ENGLISH)

    def test_korean_image_file_is_never_uploaded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "breaking.png"
            path.write_bytes(b"\x89PNG-korean-chart")
            with mock.patch.object(tg, "post_multipart") as upload:
                result = tg.mirror(KOREAN, photo_path=str(path), photo_lang="ko",
                                   translate_fn=lambda text: ENGLISH,
                                   post_fn=lambda url, payload, timeout=0:
                                   {"ok": True, "result": {"message_id": 5}})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["photo_dropped"], "korean_image_filtered")
        upload.assert_not_called()

    def test_korea_only_topic_is_skipped_before_translating(self) -> None:
        with mock.patch.object(tg, "post_json") as post:
            with mock.patch.object(tg, "translate_to_english") as translate:
                result = tg.mirror(KIMP_KOREAN, photo_url=PHOTO_URL, translate_fn=lambda t: KIMP_ENGLISH)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "korea_only_topic_filtered")
        self.assertEqual(result["stage"], "source")
        post.assert_not_called()
        translate.assert_not_called()

    def test_korea_only_topic_in_the_translation_is_skipped(self) -> None:
        with mock.patch.object(tg, "post_json") as post:
            result = tg.mirror(KOREAN, photo_url=PHOTO_URL, photo_lang="en",
                               translate_fn=lambda text: KIMP_ENGLISH)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "korea_only_topic_filtered")
        self.assertEqual(result["stage"], "translation")
        post.assert_not_called()

    def test_no_thread_id_means_no_message_thread_id_key(self) -> None:
        captured: dict = {}
        tg.mirror(KOREAN, photo_url=PHOTO_URL, photo_lang="en", translate_fn=lambda text: ENGLISH,
                  post_fn=lambda url, payload, timeout=0: captured.update(payload) or {"ok": True})
        self.assertNotIn("message_thread_id", captured)

    def test_photo_file_upload_keeps_the_english_image(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "breaking-en.png"
            path.write_bytes(b"\x89PNG-fake-bytes")
            captured: dict = {}

            def post_file(url, payload, files, timeout=0):
                captured.update({"url": url, "payload": payload, "files": files})
                return {"ok": True, "result": {"message_id": 78}}

            result = tg.mirror(KOREAN, photo_path=str(path), photo_lang="en",
                               translate_fn=lambda text: ENGLISH, post_file_fn=post_file)
        self.assertTrue(result["ok"], result)
        self.assertIn("/sendPhoto", captured["url"])
        name, data, mime = captured["files"]["photo"]
        self.assertEqual(data, b"\x89PNG-fake-bytes")
        self.assertEqual(mime, "image/png")
        self.assertEqual(captured["payload"]["caption"], ENGLISH)

    def test_url_failure_falls_back_to_the_same_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "breaking.png"
            path.write_bytes(b"png")

            def post_fn(url, payload, timeout=0):
                return {"ok": False, "description": "wrong file identifier"}

            def post_file(url, payload, files, timeout=0):
                return {"ok": True, "result": {"message_id": 79}}

            result = tg.mirror(KOREAN, photo_url=PHOTO_URL, photo_path=str(path), photo_lang="en",
                               translate_fn=lambda text: ENGLISH,
                               post_fn=post_fn, post_file_fn=post_file)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["fallback"], "file_upload")

    def test_caption_is_trimmed_to_the_1024_limit(self) -> None:
        long_english = " ".join(["Bitcoin plunged in the last 24 hours"] * 60)
        self.assertGreater(len(long_english), tg.CAPTION_LIMIT)
        captured: dict = {}
        result = tg.mirror(KOREAN, photo_url=PHOTO_URL, photo_lang="en",
                           translate_fn=lambda text: long_english,
                           post_fn=lambda url, payload, timeout=0: captured.update(payload) or {"ok": True})
        self.assertTrue(result["truncated"])
        self.assertLessEqual(len(captured["caption"]), tg.CAPTION_LIMIT)
        self.assertTrue(captured["caption"].endswith("…"))

    def test_text_only_post_uses_send_message(self) -> None:
        captured: dict = {}
        result = tg.mirror(KOREAN, translate_fn=lambda text: ENGLISH,
                           post_fn=lambda url, payload, timeout=0:
                           captured.update({"url": url, "payload": payload}) or {"ok": True})
        self.assertTrue(result["ok"])
        self.assertIn("/sendMessage", captured["url"])
        self.assertEqual(captured["payload"]["text"], ENGLISH)

    def test_translation_failure_sends_nothing(self) -> None:
        with mock.patch.object(tg, "post_json") as post:
            result = tg.mirror(KOREAN, photo_url=PHOTO_URL, photo_lang="en",
                               translate_fn=lambda text: "한국어 그대로")
        self.assertEqual(result["reason"], "translate_failed")
        post.assert_not_called()

    def test_dry_run_does_not_send(self) -> None:
        os.environ["TELEGRAM_GLOBAL_DRY_RUN"] = "1"
        with mock.patch.object(tg, "post_json") as post:
            result = tg.mirror(KOREAN, photo_url=PHOTO_URL, photo_lang="en",
                               translate_fn=lambda text: ENGLISH)
        self.assertEqual(result["reason"], "dry_run")
        post.assert_not_called()


class KoreanLaneUnaffectedTest(EnvCase):
    """글로벌 미러의 어떤 실패도 한국어 채널 발송 결과를 바꾸지 않는다."""

    def opener(self, url_sink: dict):
        def opener(method, url, params=None, **kwargs):
            url_sink.update({"url": url, "params": params or {}})
            return {"ok": True, "result": {"message_id": 5, "chat": {"username": "Clare_PerpDEX"}}}
        return opener

    def test_korean_post_is_published_and_mirrored_in_english_only(self) -> None:
        """한국어 채널은 사진+한국어 그대로, 글로벌은 한글 사진 없이 영어 글만."""
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "42:g-token"
        sent: dict = {}

        def post_fn(url, payload, timeout=0):
            sent.update({"url": url, "payload": payload})
            return {"ok": True, "result": {"message_id": 90}}

        korean: dict = {}
        with mock.patch.object(tg, "translate_to_english",
                               return_value={"ok": True, "text": ENGLISH, "provider": "test"}):
            with mock.patch.object(tg, "post_json", post_fn):
                result = sa.publish_telegram(KOREAN, token="t", chat_id="@Clare_PerpDEX",
                                             opener=self.opener(korean), photo_url=PHOTO_URL,
                                             photo_lang="ko")
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "published")
        self.assertEqual(korean["params"]["caption"], KOREAN)          # 한국어는 사진+한국어 그대로
        self.assertIn("/sendMessage", sent["url"])                     # 글로벌은 글만
        self.assertNotIn("photo", sent["payload"])                     # 한글 이미지는 안 올라간다
        self.assertEqual(sent["payload"]["text"], ENGLISH)             # 글로벌은 영어만
        self.assertEqual(result["global"]["photo_dropped"], "korean_image_filtered")
        self.assertTrue(result["global"]["ok"])

    def test_kimp_post_goes_to_korean_channel_only(self) -> None:
        """김치프리미엄 글 — 한국어 채널은 그대로, 글로벌에는 아무것도 안 간다."""
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "42:g-token"
        korean: dict = {}
        with mock.patch.object(tg, "post_json") as global_post:
            result = sa.publish_telegram(KIMP_KOREAN, token="t", chat_id="@Clare_PerpDEX",
                                         opener=self.opener(korean), photo_url=PHOTO_URL,
                                         photo_lang="ko")
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "published")
        self.assertEqual(korean["params"]["caption"], KIMP_KOREAN)
        global_post.assert_not_called()
        self.assertEqual(result["global"]["reason"], "korea_only_topic_filtered")

    def test_mirror_failure_keeps_the_korean_result(self) -> None:
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "42:g-token"
        with mock.patch.object(sa.telegram_global, "mirror", side_effect=RuntimeError("boom")):
            result = sa.publish_telegram(KOREAN, token="t", chat_id="@Clare_PerpDEX",
                                         opener=self.opener({}), photo_url=PHOTO_URL)
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "published")
        self.assertEqual(result["global"]["reason"], "mirror_error")

    def test_global_unconfigured_skips_without_touching_the_korean_post(self) -> None:
        with mock.patch.object(tg, "post_json") as post:
            result = sa.publish_telegram(KOREAN, token="t", chat_id="@Clare_PerpDEX",
                                         opener=self.opener({}), photo_url=PHOTO_URL)
        self.assertTrue(result["ok"])
        self.assertEqual(result["global"]["reason"], "not_configured")
        post.assert_not_called()

    def test_korean_failure_does_not_call_the_mirror(self) -> None:
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "42:g-token"

        def opener(method, url, params=None, **kwargs):
            raise RuntimeError("telegram down")

        with mock.patch.object(sa.telegram_global, "mirror") as mirror:
            result = sa.publish_telegram(KOREAN, token="t", chat_id="@Clare_PerpDEX",
                                         opener=opener, photo_url=PHOTO_URL)
        self.assertFalse(result["ok"])
        mirror.assert_not_called()
        self.assertNotIn("global", result)


class StatusTest(EnvCase):
    def test_status_lists_the_mirror_without_tokens(self) -> None:
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "42:g-token"
        os.environ["TELEGRAM_GLOBAL_THREAD_ID"] = "4"
        os.environ["GEMINI_API_KEY"] = "g-key"
        info = sa.status()
        self.assertTrue(info["global_mirror"]["configured"])
        self.assertEqual(info["global_mirror"]["thread_id"], 4)
        self.assertEqual(info["global_mirror"]["translator"], "gemini")
        self.assertNotIn("g-token", json.dumps(info, ensure_ascii=False))


class RunPassesPhotoLangTest(EnvCase):
    """발행 경로(run)가 차트 언어를 실제로 넘기는지 — 한국어 차트면 글로벌에 사진을 안 보낸다."""

    def test_run_passes_the_korean_chart_language_to_the_telegram_publisher(self) -> None:
        import sns_breaking

        now = config.now_kst()
        market = {"values": {"btc_krw": 69_045_000, "kimp_pct": 3.22, "fng": 6},
                  "items": [{"key": "btc_krw", "value": 69_045_000, "delta": -8.53},
                            {"key": "kimchi_premium", "value": 3.22},
                            {"key": "fear_greed", "value": 6}]}
        signal = sns_breaking.detect(market, [], now)
        self.assertIsNotNone(signal)
        captured: dict = {}

        def telegram(text, **kwargs):
            captured.update(kwargs)
            return {"ok": True, "status": "published", "message_id": 1}

        with tempfile.TemporaryDirectory(prefix="claredex-global-") as tmp:
            media = Path(tmp) / "media"
            media.mkdir()
            saved_media = os.environ.get("SNS_BREAKING_MEDIA_DIR")
            os.environ["SNS_BREAKING_MEDIA_DIR"] = str(media)
            ready = sa.readiness
            sa.readiness = lambda: {"threads": {"ready": False, "missing": ["THREADS_ACCESS_TOKEN"]},
                                    "telegram": {"ready": True, "missing": []},
                                    "instagram": {"ready": False, "missing": ["IG_USER_ID"]}}
            try:
                with mock.patch.object(sns_breaking, "public_media_url", lambda path: PHOTO_URL):
                    sa.run(breaking=True, market=market, posts=[], now=now,
                           state_path=Path(tmp) / "state.json", signal=signal, use_lock=False,
                           publish_map={"telegram": telegram}, visual_fetch=False,
                           render_video=lambda *a, **k: {"ok": False, "status": "skipped"})
            finally:
                sa.readiness = ready
                if saved_media is None:
                    os.environ.pop("SNS_BREAKING_MEDIA_DIR", None)
                else:
                    os.environ["SNS_BREAKING_MEDIA_DIR"] = saved_media
        self.assertTrue(captured.get("photo_url"), captured)
        self.assertEqual(captured.get("photo_lang"), "ko")     # 한국어 차트 = 글로벌에 사진 금지


if __name__ == "__main__":
    unittest.main()

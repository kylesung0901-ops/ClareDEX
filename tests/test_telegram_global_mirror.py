"""글로벌(영어) 텔레그램 미러 테스트 — 같은 이미지 · 영어 번역 · message_thread_id.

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
import telegram_global as tg  # noqa: E402

KOREAN = "🔴 비트코인 -8.53% 급락\n지금 69,045,000원 · 17:52 기준\n최근 24시간 최저를 새로 썼습니다"
ENGLISH = ("🔴 Bitcoin plunges -8.53%\nNow KRW 69,045,000 · as of 17:52\n"
           "A new 24-hour low was set")

ENV_KEYS = ("TELEGRAM_GLOBAL_BOT_TOKEN", "TELEGRAM_GLOBAL_CHAT_ID",
            "TELEGRAM_GLOBAL_THREAD_ID", "TELEGRAM_GLOBAL_DRY_RUN",
            "TELEGRAM_GLOBAL_TRANSLATE_MODEL", "GEMINI_API_KEY", "GOOGLE_API_KEY",
            "OPENAI_API_KEY")

PHOTO_URL = "https://www.claredex.com/media/breaking/x.png"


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

    def test_same_photo_and_english_caption_with_topic_id(self) -> None:
        os.environ["TELEGRAM_GLOBAL_THREAD_ID"] = "4"
        captured: dict = {}

        def post_fn(url, payload, timeout=0):
            captured.update({"url": url, "payload": payload})
            return {"ok": True, "result": {"message_id": 77, "chat": {"username": "claredex_global"}}}

        result = tg.mirror(KOREAN, photo_url=PHOTO_URL, translate_fn=lambda text: ENGLISH,
                           post_fn=post_fn)
        self.assertTrue(result["ok"], result)
        self.assertIn("/bot42:g-token/sendPhoto", captured["url"])
        self.assertEqual(captured["payload"]["photo"], PHOTO_URL)   # 이미지는 그대로
        self.assertEqual(captured["payload"]["caption"], ENGLISH)   # 글만 영어
        self.assertEqual(captured["payload"]["message_thread_id"], 4)
        self.assertEqual(result["message_id"], 77)

    def test_no_thread_id_means_no_message_thread_id_key(self) -> None:
        captured: dict = {}
        tg.mirror(KOREAN, photo_url=PHOTO_URL, translate_fn=lambda text: ENGLISH,
                  post_fn=lambda url, payload, timeout=0: captured.update(payload) or {"ok": True})
        self.assertNotIn("message_thread_id", captured)

    def test_photo_file_upload_keeps_the_same_image(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "breaking.png"
            path.write_bytes(b"\x89PNG-fake-bytes")
            captured: dict = {}

            def post_file(url, payload, files, timeout=0):
                captured.update({"url": url, "payload": payload, "files": files})
                return {"ok": True, "result": {"message_id": 78}}

            result = tg.mirror(KOREAN, photo_path=str(path),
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

            result = tg.mirror(KOREAN, photo_url=PHOTO_URL, photo_path=str(path),
                               translate_fn=lambda text: ENGLISH,
                               post_fn=post_fn, post_file_fn=post_file)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["fallback"], "file_upload")

    def test_caption_is_trimmed_to_the_1024_limit(self) -> None:
        long_english = " ".join(["Bitcoin plunged in the last 24 hours"] * 60)
        self.assertGreater(len(long_english), tg.CAPTION_LIMIT)
        captured: dict = {}
        result = tg.mirror(KOREAN, photo_url=PHOTO_URL, translate_fn=lambda text: long_english,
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
            result = tg.mirror(KOREAN, photo_url=PHOTO_URL,
                               translate_fn=lambda text: "한국어 그대로")
        self.assertEqual(result["reason"], "translate_failed")
        post.assert_not_called()

    def test_dry_run_does_not_send(self) -> None:
        os.environ["TELEGRAM_GLOBAL_DRY_RUN"] = "1"
        with mock.patch.object(tg, "post_json") as post:
            result = tg.mirror(KOREAN, photo_url=PHOTO_URL, translate_fn=lambda text: ENGLISH)
        self.assertEqual(result["reason"], "dry_run")
        post.assert_not_called()


class KoreanLaneUnaffectedTest(EnvCase):
    """글로벌 미러의 어떤 실패도 한국어 채널 발송 결과를 바꾸지 않는다."""

    def opener(self, url_sink: dict):
        def opener(method, url, params=None, **kwargs):
            url_sink.update({"url": url, "params": params or {}})
            return {"ok": True, "result": {"message_id": 5, "chat": {"username": "Clare_PerpDEX"}}}
        return opener

    def test_korean_post_is_published_and_mirrored_with_the_same_image(self) -> None:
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
                                             opener=self.opener(korean), photo_url=PHOTO_URL)
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "published")
        self.assertEqual(korean["params"]["caption"], KOREAN)          # 한국어는 그대로
        self.assertEqual(sent["payload"]["caption"], ENGLISH)          # 글로벌만 영어
        self.assertEqual(sent["payload"]["photo"], PHOTO_URL)          # 같은 이미지
        self.assertTrue(result["global"]["ok"])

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


if __name__ == "__main__":
    unittest.main()

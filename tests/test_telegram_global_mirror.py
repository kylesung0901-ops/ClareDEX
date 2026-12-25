"""글로벌(영어) 텔레그램 미러 테스트 — 이미지 그대로 · 모든 글을 영어로 번역 미러링.

2026-12-24 사용자 지시로 2026-12-10 규칙('한글 이미지 차단 · 김치프리미엄 글 차단')을 대체했다:
  "2번 해결해줘 / 한국 클레어덱스 텔레그램 글 올라오는거 바로 미러링해서 / 이미지는 그대로 사용 /
   그리고 해당 내용은 가독성있게 영어로 바로 번역해서 / 실시간으로 올라가야 돼"
  → 이 파일에서 구 규칙(photo_dropped=korean_image_filtered · korea_only_topic_filtered ·
     김프 조각 제거 strip)을 검증하던 항목은 새 규칙(사진 유지 · 김프 글도 번역 미러)으로 바꿨다.

    python3 -m pytest -q tests/test_telegram_global_mirror.py
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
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
            "OPENAI_API_KEY", "TELEGRAM_GLOBAL_RELAY", "TELEGRAM_GLOBAL_RELAY_STATE",
            "TELEGRAM_GLOBAL_RELAY_LOCK")

PHOTO_URL = "https://www.claredex.com/media/breaking/x.png"
# 김치프리미엄 글 — 2026-12-24 지시 이후엔 차단하지 않고 번역해 그대로 미러링한다.
KIMP_KOREAN = "🔴 김치프리미엄 +1.93%\n업비트 김프가 3일 만에 최고\n국내가가 해외보다 비쌉니다"
KIMP_ENGLISH = "🔴 Kimchi premium +1.93%\nUpbit premium hits a 3-day high"

# 실제 sns_breaking.build_copy 가격 속보 모양 — 마지막 부가 지표 줄에 김프가 공포탐욕과 함께 붙는다.
BREAKING_WITH_KIMP_CONTEXT = (
    "🟢 비트코인 +5.59% 급등\n"
    "지금 69,045,000원 · 17:52 기준\n"
    "최근 24시간 최고를 새로 썼습니다\n"
    "김치프리미엄 +1.08% · 공포탐욕 10")
BREAKING_ENGLISH_WITHOUT_KIMP = (
    "🟢 Bitcoin +5.59% surge\n"
    "Now KRW 69,045,000 · as of 17:52\n"
    "A new 24-hour high was set\n"
    "Fear & Greed 10")
BREAKING_ENGLISH_WITH_KIMP = (
    "🟢 Bitcoin +5.59% surge\n"
    "Now KRW 69,045,000 · as of 17:52\n"
    "A new 24-hour high was set\n"
    "Kimchi premium +1.08% · Fear & Greed 10")
KIMP_TOPIC_COPY = (
    "🔴 김치프리미엄 +5.10% — 국내가 프리미엄\n"
    "업비트 비트코인 69,045,000원 · 해외 환산 65,695,000원\n"
    "같은 시각 국내가가 3,350,000원 높습니다\n"
    "공포탐욕 10")


class EnvCase(unittest.TestCase):
    """환경변수 원복 — 테스트 사이에 값이 새지 않게.

    relay 상태 파일은 항상 임시 디렉터리로 돌려 `mark_mirrored` 훅이 저장소 data/ 를 더럽히지 않게 한다.
    """

    def setUp(self) -> None:
        self._saved = {key: os.environ.get(key) for key in ENV_KEYS}
        for key in ENV_KEYS:
            os.environ.pop(key, None)
        self._tmp_state_dir = tempfile.TemporaryDirectory(prefix="claredex-global-state-")
        os.environ["TELEGRAM_GLOBAL_RELAY_STATE"] = str(
            Path(self._tmp_state_dir.name) / "telegram_global_relay_state.json")
        os.environ["TELEGRAM_GLOBAL_RELAY_LOCK"] = str(
            Path(self._tmp_state_dir.name) / "telegram_global_relay.lock")
        self._saved_thinking_flag = tg._THINKING_CONFIG_SUPPORTED
        tg._THINKING_CONFIG_SUPPORTED = None

    def tearDown(self) -> None:
        tg._THINKING_CONFIG_SUPPORTED = self._saved_thinking_flag
        self._tmp_state_dir.cleanup()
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
        # 2026-12-25 — gemini-2.5-flash-lite 404 대응으로 기본 모델을 gemini-3.5-flash-lite 로 올렸다.
        self.assertIn("gemini-3.5-flash-lite", captured["url"])
        self.assertNotIn("gemini-2.5-flash-lite", captured["url"])
        self.assertIn("Korean post:", json.dumps(captured["payload"], ensure_ascii=False))
        self.assertIn("No Korean characters", captured["payload"]["contents"][0]["parts"][0]["text"])

    def test_default_model_is_gemini_35_flash_lite_with_25_flash_fallback(self) -> None:
        self.assertEqual(tg.DEFAULT_MODEL, "gemini-3.5-flash-lite")
        self.assertEqual(tg.FALLBACK_MODELS, ("gemini-2.5-flash",))
        os.environ["GEMINI_API_KEY"] = "g-key"
        captured: dict = {}

        def http_json(url, payload, headers=None, timeout=0):
            captured.update({"url": url, "payload": payload})
            return {"candidates": [{"content": {"parts": [{"text": ENGLISH}]}}]}

        result = tg.translate_to_english(KOREAN, http_json_fn=http_json)
        self.assertTrue(result["ok"])
        self.assertIn("/models/gemini-3.5-flash-lite:generateContent", captured["url"])
        self.assertEqual(tg.status()["model"], "gemini-3.5-flash-lite")
        self.assertEqual(tg.status()["fallback_models"], ["gemini-2.5-flash"])

    def test_primary_model_404_falls_back_to_gemini_25_flash(self) -> None:
        """2026-12-25 — 기본 모델이 404 면 즉시 gemini-2.5-flash 로 자동 재시도해 번역한다."""
        os.environ["GEMINI_API_KEY"] = "g-secret-key"
        urls: list[str] = []

        def http_json(url, payload, headers=None, timeout=0):
            urls.append(url)
            if "gemini-3.5-flash-lite" in url:
                raise urllib.error.HTTPError(
                    url, 404, "Not Found", {},
                    io.BytesIO(b"This model models/gemini-3.5-flash-lite is no longer available"))
            return {"candidates": [{"content": {"parts": [{"text": ENGLISH}]}}]}

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            result = tg.translate_to_english(KOREAN, http_json_fn=http_json)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["provider"], "gemini")
        self.assertEqual(result["text"], ENGLISH)
        self.assertEqual(len(urls), 2)
        self.assertIn("/models/gemini-3.5-flash-lite:generateContent", urls[0])
        self.assertIn("/models/gemini-2.5-flash:generateContent", urls[1])
        warning = stderr.getvalue()
        self.assertIn("WARNING", warning)                 # 도커 로그에서 바로 보이는 한 줄 warning
        self.assertIn("gemini-3.5-flash-lite", warning)
        self.assertIn("404", warning)
        self.assertIn("gemini-2.5-flash", warning)
        self.assertNotIn("g-secret-key", warning)          # 비밀값 출력 금지

    def test_429_on_primary_falls_back_and_env_fallback_is_not_tried_twice(self) -> None:
        os.environ["GEMINI_API_KEY"] = "g-key"
        urls: list[str] = []

        def http_json(url, payload, headers=None, timeout=0):
            urls.append(url)
            if "gemini-3.5-flash-lite" in url:
                raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, io.BytesIO(b"quota"))
            return {"candidates": [{"content": {"parts": [{"text": ENGLISH}]}}]}

        with contextlib.redirect_stderr(io.StringIO()):
            result = tg.translate_to_english(KOREAN, http_json_fn=http_json)
        self.assertTrue(result["ok"], result)
        self.assertEqual(len(urls), 2)
        self.assertIn("gemini-2.5-flash", urls[1])

        # env 로 폴백 모델을 직접 지정해도 같은 모델을 두 번 부르지 않는다.
        os.environ["TELEGRAM_GLOBAL_TRANSLATE_MODEL"] = "gemini-2.5-flash"
        urls.clear()
        with contextlib.redirect_stderr(io.StringIO()):
            again = tg.translate_to_english(KOREAN, http_json_fn=http_json)
        self.assertTrue(again["ok"], again)
        self.assertEqual(len(urls), 1)
        self.assertIn("gemini-2.5-flash", urls[0])

    def test_thinking_config_400_retries_once_then_falls_back_to_gemini_25_flash(self) -> None:
        """thinkingConfig 거부(400) → 필드 제거 후 1회 재시도 → 그래도 실패하면 폴백 모델."""
        os.environ["GEMINI_API_KEY"] = "g-key"
        calls: list[tuple[str, bool]] = []

        def http_json(url, payload, headers=None, timeout=0):
            has_thinking = "thinkingConfig" in (payload.get("generationConfig") or {})
            calls.append((url, has_thinking))
            if "gemini-3.5-flash-lite" in url:
                raise urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(b"invalid request"))
            return {"candidates": [{"content": {"parts": [{"text": ENGLISH}]}}]}

        with contextlib.redirect_stderr(io.StringIO()):
            result = tg.translate_to_english(KOREAN, http_json_fn=http_json)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["provider"], "gemini")
        self.assertEqual(result["text"], ENGLISH)
        self.assertEqual(len(calls), 3)
        self.assertIn("gemini-3.5-flash-lite", calls[0][0])
        self.assertTrue(calls[0][1])                        # thinkingConfig 포함 1회
        self.assertIn("gemini-3.5-flash-lite", calls[1][0])
        self.assertFalse(calls[1][1])                       # 필드 제거 후 재시도 1회
        self.assertIn("gemini-2.5-flash", calls[2][0])      # 그래도 실패 → 폴백 모델

    def test_retired_flash_lite_is_not_left_as_a_code_default(self) -> None:
        root = Path(__file__).resolve().parent.parent
        os.environ["GEMINI_API_KEY"] = "g-key"
        self.assertNotIn("gemini-2.5-flash-lite", {tg.DEFAULT_MODEL, tg.model(), *tg.FALLBACK_MODELS})
        self.assertEqual(tg.gemini_models(), ("gemini-3.5-flash-lite", "gemini-2.5-flash"))
        source = (root / "telegram_global.py").read_text(encoding="utf-8")
        self.assertNotIn('DEFAULT_MODEL = "gemini-2.5-flash-lite"', source)
        env_example = (root / ".env.example").read_text(encoding="utf-8")
        self.assertIn("# TELEGRAM_GLOBAL_TRANSLATE_MODEL=gemini-3.5-flash-lite", env_example)
        self.assertNotIn("TELEGRAM_GLOBAL_TRANSLATE_MODEL=gemini-2.5-flash-lite", env_example)

    def test_generation_config_minimises_thinking_and_output(self) -> None:
        os.environ["GEMINI_API_KEY"] = "g-key"
        payloads: list[dict] = []

        def http_json(url, payload, headers=None, timeout=0):
            payloads.append(payload)
            return {"candidates": [{"content": {"parts": [{"text": ENGLISH}]}}]}

        tg.translate_to_english(KOREAN, http_json_fn=http_json)
        config = payloads[-1]["generationConfig"]
        self.assertEqual(config["thinkingConfig"], {"thinkingBudget": 0})   # thinking 토큰 비용 0
        self.assertEqual(config["temperature"], 0.1)
        self.assertEqual(config["maxOutputTokens"], 512)                    # 짧은 속보는 최소 출력

        long_korean = KOREAN + "\n" + ("추가 문장입니다. " * 120)
        tg.translate_to_english(long_korean, http_json_fn=http_json)
        self.assertEqual(payloads[-1]["generationConfig"]["maxOutputTokens"], 2048)

    def test_thinking_config_rejection_drops_the_field_once_and_remembers_it(self) -> None:
        os.environ["GEMINI_API_KEY"] = "g-key"
        calls: list[dict] = []

        def http_json(url, payload, headers=None, timeout=0):
            calls.append(payload)
            if "thinkingConfig" in (payload.get("generationConfig") or {}):
                raise urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(b"unknown field"))
            return {"candidates": [{"content": {"parts": [{"text": ENGLISH}]}}]}

        first = tg.translate_to_english(KOREAN, http_json_fn=http_json)
        self.assertTrue(first["ok"], first)
        self.assertEqual(len(calls), 2)          # thinkingConfig 포함 1회 → 거부 → 뺀 요청 1회
        self.assertNotIn("thinkingConfig", calls[1]["generationConfig"])
        self.assertEqual(calls[1]["generationConfig"]["maxOutputTokens"], 512)
        self.assertEqual(calls[1]["generationConfig"]["temperature"], 0.1)

        # 이후 호출은 처음부터 thinkingConfig 없이 한 번만 — 같은 거부를 반복하지 않는다.
        second = tg.translate_to_english(KOREAN, http_json_fn=http_json)
        self.assertTrue(second["ok"], second)
        self.assertEqual(len(calls), 3)
        self.assertNotIn("thinkingConfig", calls[2]["generationConfig"])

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


class RuleChangeTest(EnvCase):
    """2026-12-24 사용자 지시 — 2026-12-10 규칙(한글 이미지·김치프리미엄 차단)을 대체한다."""

    def test_status_reflects_the_new_rule(self) -> None:
        info = tg.status()
        self.assertTrue(info["keep_images"])
        self.assertFalse(info["korea_only_topic_filter"])

    def test_retired_filter_helpers_are_gone(self) -> None:
        # 구 12-10 필터는 최신 지시로 걷어냈다 — 다시 살아나지 않게 확인한다.
        for name in ("english_photo_lang", "korea_only_topic", "strip_korea_only_terms"):
            self.assertFalse(hasattr(tg, name), name)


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
        self.assertEqual(captured["payload"]["photo"], PHOTO_URL)   # 이미지는 그대로
        self.assertEqual(captured["payload"]["caption"], ENGLISH)   # 글은 영어
        self.assertEqual(captured["payload"]["message_thread_id"], 4)
        self.assertEqual(result["message_id"], 77)
        self.assertNotIn("photo_dropped", result)

    def test_photo_is_kept_without_photo_lang(self) -> None:
        """2026-12-24 지시 — photo_lang 이 없어도("ko"·모르는 값) 사진을 떼지 않고 그대로 sendPhoto."""
        for lang in (None, "ko", "zh"):
            captured: dict = {}
            result = tg.mirror(KOREAN, photo_url=PHOTO_URL, photo_lang=lang,
                               translate_fn=lambda text: ENGLISH,
                               post_fn=lambda url, payload, timeout=0:
                               captured.update({"url": url, "payload": payload})
                               or {"ok": True, "result": {"message_id": 7}})
            self.assertTrue(result["ok"], result)
            self.assertNotIn("photo_dropped", result)
            self.assertIn("/sendPhoto", captured["url"])
            self.assertEqual(captured["payload"]["photo"], PHOTO_URL)
            self.assertEqual(captured["payload"]["caption"], ENGLISH)

    def test_photo_file_is_uploaded_without_photo_lang(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "breaking.png"
            path.write_bytes(b"\x89PNG-korean-chart")
            captured: dict = {}

            def post_file(url, payload, files, timeout=0):
                captured.update({"url": url, "payload": payload, "files": files})
                return {"ok": True, "result": {"message_id": 5}}

            result = tg.mirror(KOREAN, photo_path=str(path), photo_lang="ko",
                               translate_fn=lambda text: ENGLISH, post_file_fn=post_file)
        self.assertTrue(result["ok"], result)
        self.assertNotIn("photo_dropped", result)
        self.assertIn("/sendPhoto", captured["url"])
        self.assertEqual(captured["files"]["photo"][1], b"\x89PNG-korean-chart")
        self.assertEqual(captured["payload"]["caption"], ENGLISH)

    def test_kimp_topic_is_translated_and_mirrored_with_the_photo(self) -> None:
        """김치프리미엄 글도 차단하지 않고 번역해 이미지 그대로 미러링한다(2026-12-24)."""
        captured: dict = {}

        def post_fn(url, payload, timeout=0):
            captured.update({"url": url, "payload": payload})
            return {"ok": True, "result": {"message_id": 81}}

        result = tg.mirror(KIMP_KOREAN, photo_url=PHOTO_URL, translate_fn=lambda t: KIMP_ENGLISH,
                           post_fn=post_fn)
        self.assertTrue(result["ok"], result)
        self.assertIn("/sendPhoto", captured["url"])
        self.assertEqual(captured["payload"]["photo"], PHOTO_URL)
        self.assertEqual(captured["payload"]["caption"], KIMP_ENGLISH)

    def test_kimp_in_the_translation_is_not_filtered(self) -> None:
        captured: dict = {}
        result = tg.mirror(KOREAN, photo_url=PHOTO_URL, translate_fn=lambda text: KIMP_ENGLISH,
                           post_fn=lambda url, payload, timeout=0:
                           captured.update({"url": url, "payload": payload})
                           or {"ok": True, "result": {"message_id": 82}})
        self.assertTrue(result["ok"], result)
        self.assertEqual(captured["payload"]["caption"], KIMP_ENGLISH)
        self.assertIn("/sendPhoto", captured["url"])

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


class KimpPostMirroredTest(EnvCase):
    """2026-12-24 지시 — 김치프리미엄 글도 차단하지 않고 이미지 그대로 영어로 번역해 미러링한다.

    (2026-12-10 의 korea_only_topic 차단과 12-24 오전의 '김프 조각만 제거(strip)' 규칙은
     "한국 클레어덱스 텔레그램 글 올라오는거 바로 미러링해서 … 그대로 번역해서" 지시로 retired.)
    """

    def setUp(self) -> None:
        super().setUp()
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "42:g-token"

    def test_kimp_topic_post_is_translated_intact_with_the_photo(self) -> None:
        seen: dict = {}
        captured: dict = {}

        def translate(text):
            seen["source"] = text
            return KIMP_ENGLISH

        def post_fn(url, payload, timeout=0):
            captured.update({"url": url, "payload": payload})
            return {"ok": True, "result": {"message_id": 91}}

        result = tg.mirror(KIMP_KOREAN, photo_url=PHOTO_URL, translate_fn=translate, post_fn=post_fn)
        self.assertTrue(result["ok"], result)
        self.assertEqual(seen["source"], KIMP_KOREAN)                # 원문 그대로 번역에 넘긴다
        self.assertIn("/sendPhoto", captured["url"])
        self.assertEqual(captured["payload"]["photo"], PHOTO_URL)      # 이미지는 그대로
        self.assertEqual(captured["payload"]["caption"], KIMP_ENGLISH)
        self.assertNotIn("photo_dropped", result)
        self.assertEqual(result["message_id"], 91)

    def test_breaking_post_with_kimp_context_line_is_sent_intact(self) -> None:
        """급등락 속보 끝줄의 김프 지표도 떼지 않고 번역문 그대로 보낸다."""
        seen: dict = {}
        captured: dict = {}

        def translate(text):
            seen["source"] = text
            return BREAKING_ENGLISH_WITH_KIMP

        def post_fn(url, payload, timeout=0):
            captured.update({"url": url, "payload": payload})
            return {"ok": True, "result": {"message_id": 92}}

        result = tg.mirror(BREAKING_WITH_KIMP_CONTEXT, photo_url=PHOTO_URL,
                           translate_fn=translate, post_fn=post_fn)
        self.assertTrue(result["ok"], result)
        self.assertIn("김치프리미엄 +1.08% · 공포탐욕 10", seen["source"])
        self.assertIn("/sendPhoto", captured["url"])
        self.assertEqual(captured["payload"]["caption"], BREAKING_ENGLISH_WITH_KIMP)
        self.assertNotIn("stripped_korea_only", result)

    def test_real_sns_breaking_build_copy_is_mirrored_intact(self) -> None:
        """실제 build_copy 가격 속보 모양 — 김프 지표 줄까지 그대로 번역해 발송되는 회귀 테스트."""
        import sns_breaking

        now = config.now_kst()
        signal = {"kind": "price", "symbol": "BTC", "observed": 5.59, "price": 69_045_000,
                  "values": {"kimchi_premium": 1.08, "fear_greed": 10},
                  "headline": "비트코인 +5.59% 급등"}
        copy = sns_breaking.build_copy(signal, now=now, stats={"new_high": True})
        self.assertIn("김치프리미엄 +1.08% · 공포탐욕 10", copy["telegram"])
        sent: dict = {}
        result = tg.mirror(
            copy["telegram"],
            translate_fn=lambda text: BREAKING_ENGLISH_WITH_KIMP,
            post_fn=lambda url, payload, timeout=0:
            sent.update(payload) or {"ok": True, "result": {"message_id": 93}})
        self.assertTrue(result["ok"], result)
        self.assertEqual(sent["text"], BREAKING_ENGLISH_WITH_KIMP)


class KoreanLaneUnaffectedTest(EnvCase):
    """글로벌 미러의 어떤 실패도 한국어 채널 발송 결과를 바꾸지 않는다."""

    def opener(self, url_sink: dict):
        def opener(method, url, params=None, **kwargs):
            url_sink.update({"url": url, "params": params or {}})
            return {"ok": True, "result": {"message_id": 5, "chat": {"username": "Clare_PerpDEX"}}}
        return opener

    def test_korean_post_is_published_and_mirrored_with_the_same_photo(self) -> None:
        """한국어 채널은 사진+한국어 그대로, 글로벌은 같은 사진+영어 번역으로 미러링한다(2026-12-24)."""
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
        self.assertIn("/sendPhoto", sent["url"])                       # 글로벌도 사진 그대로
        self.assertEqual(sent["payload"]["photo"], PHOTO_URL)          # 이미지는 그대로
        self.assertEqual(sent["payload"]["caption"], ENGLISH)          # 글로벌 글은 영어만
        self.assertNotIn("photo_dropped", result["global"])
        self.assertTrue(result["global"]["ok"])

    def test_kimp_post_is_also_mirrored_in_english(self) -> None:
        """김치프리미엄 글 — 한국어 채널은 그대로, 글로벌에도 번역문이 사진과 함께 가는 새 규칙."""
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "42:g-token"
        korean: dict = {}
        global_sent: dict = {}

        def global_post(url, payload, timeout=0):
            global_sent.update({"url": url, "payload": payload})
            return {"ok": True, "result": {"message_id": 94}}

        with mock.patch.object(tg, "translate_to_english",
                               return_value={"ok": True, "text": KIMP_ENGLISH, "provider": "test"}):
            with mock.patch.object(tg, "post_json", global_post):
                result = sa.publish_telegram(KIMP_KOREAN, token="t", chat_id="@Clare_PerpDEX",
                                             opener=self.opener(korean), photo_url=PHOTO_URL,
                                             photo_lang="ko")
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "published")
        self.assertEqual(korean["params"]["caption"], KIMP_KOREAN)
        self.assertIn("/sendPhoto", global_sent["url"])
        self.assertEqual(global_sent["payload"]["photo"], PHOTO_URL)
        self.assertEqual(global_sent["payload"]["caption"], KIMP_ENGLISH)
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

    def test_korean_channel_keeps_the_kimp_line_and_global_gets_the_full_english(self) -> None:
        """한국어 채널 본문은 김치프리미엄 그대로 — 글로벌도 김프 지표까지 번역해 그대로 보낸다."""
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "42:g-token"
        korean: dict = {}
        global_sent: dict = {}

        def global_post(url, payload, timeout=0):
            global_sent.update({"url": url, "payload": payload})
            return {"ok": True, "result": {"message_id": 93}}

        with mock.patch.object(tg, "translate_to_english",
                               return_value={"ok": True, "text": BREAKING_ENGLISH_WITH_KIMP,
                                             "provider": "test"}):
            with mock.patch.object(tg, "post_json", global_post):
                result = sa.publish_telegram(BREAKING_WITH_KIMP_CONTEXT, token="t",
                                             chat_id="@Clare_PerpDEX", opener=self.opener(korean),
                                             photo_url=PHOTO_URL, photo_lang="ko")
        self.assertTrue(result["ok"])
        self.assertEqual(korean["params"]["caption"], BREAKING_WITH_KIMP_CONTEXT)
        self.assertIn("김치프리미엄 +1.08% · 공포탐욕 10", korean["params"]["caption"])
        self.assertIn("/sendPhoto", global_sent["url"])
        self.assertEqual(global_sent["payload"]["photo"], PHOTO_URL)
        self.assertEqual(global_sent["payload"]["caption"], BREAKING_ENGLISH_WITH_KIMP)
        self.assertNotIn("stripped_korea_only", result["global"])
        self.assertNotIn("photo_dropped", result["global"])


class StatusTest(EnvCase):
    def test_status_lists_the_mirror_without_tokens(self) -> None:
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "42:g-token"
        os.environ["TELEGRAM_GLOBAL_THREAD_ID"] = "4"
        os.environ["GEMINI_API_KEY"] = "g-key"
        info = sa.status()
        self.assertTrue(info["global_mirror"]["configured"])
        self.assertEqual(info["global_mirror"]["thread_id"], 4)
        self.assertEqual(info["global_mirror"]["translator"], "gemini")
        self.assertTrue(info["global_mirror"]["keep_images"])
        self.assertFalse(info["global_mirror"]["korea_only_topic_filter"])
        self.assertNotIn("g-token", json.dumps(info, ensure_ascii=False))


class RunPassesPhotoLangTest(EnvCase):
    """발행 경로(run)가 차트 언어를 넘기는지 — 이제 글로벌은 그 언어와 무관하게 이미지를 그대로 올린다."""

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
        self.assertEqual(captured.get("photo_lang"), "ko")     # 인자는 넘기지만 미러는 이미지 그대로(2026-12-24)


class HistoryGlobalSummaryTest(EnvCase):
    """발행 이력(state.history)에 글로벌 미러 요약을 남겨 서버에서 바로 추적한다."""

    def test_run_history_records_the_global_summary(self) -> None:
        import sns_breaking

        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "42:g-token"
        now = config.now_kst()
        market = {"values": {"btc_krw": 69_045_000, "kimp_pct": 1.08, "fng": 10},
                  "items": [{"key": "btc_krw", "value": 69_045_000, "delta": 5.59},
                            {"key": "kimchi_premium", "value": 1.08},
                            {"key": "fear_greed", "value": 10}]}
        signal = sns_breaking.detect(market, [], now)
        self.assertIsNotNone(signal)
        self.assertEqual(signal["kind"], "price")

        korean: dict = {}
        global_sent: dict = {}

        def opener(method, url, params=None, **kwargs):
            korean.update({"url": url, "params": params or {}})
            return {"ok": True, "result": {"message_id": 5, "chat": {"username": "Clare_PerpDEX"}}}

        def global_post(url, payload, timeout=0):
            global_sent.update({"url": url, "payload": payload})
            return {"ok": True, "result": {"message_id": 94}}

        def telegram(text, **kwargs):
            return sa.publish_telegram(text, token="t", chat_id="@Clare_PerpDEX",
                                       opener=opener, **kwargs)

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
                    with mock.patch.object(tg, "translate_to_english",
                                           return_value={"ok": True,
                                                         "text": BREAKING_ENGLISH_WITHOUT_KIMP,
                                                         "provider": "test"}):
                        with mock.patch.object(tg, "post_json", global_post):
                            sa.run(breaking=True, market=market, posts=[], now=now,
                                   state_path=Path(tmp) / "state.json", signal=signal, use_lock=False,
                                   publish_map={"telegram": telegram}, visual_fetch=False,
                                   render_video=lambda *a, **k: {"ok": False, "status": "skipped"})
                state = sa.load_state(Path(tmp) / "state.json")
            finally:
                sa.readiness = ready
                if saved_media is None:
                    os.environ.pop("SNS_BREAKING_MEDIA_DIR", None)
                else:
                    os.environ["SNS_BREAKING_MEDIA_DIR"] = saved_media
        entry = (state.get("history") or [])[-1]
        self.assertIn("김치프리미엄 +1.08% · 공포탐욕 10", korean["params"]["caption"])
        # 2026-12-24 — 글로벌은 같은 사진을 그대로 달고 영어 번역 캡션으로 나간다.
        self.assertIn("/sendPhoto", global_sent["url"])
        self.assertEqual(global_sent["payload"]["photo"], PHOTO_URL)
        self.assertEqual(global_sent["payload"]["caption"], BREAKING_ENGLISH_WITHOUT_KIMP)
        self.assertEqual(entry["global"], {"ok": True, "status": "sent", "reason": "",
                                           "message_id": 94, "photo_dropped": "",
                                           "stripped_korea_only": ""})
        self.assertNotIn("g-token", json.dumps(state, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()

"""글로벌 텔레그램 실시간 미러(telegram_global_relay) 테스트.

    python3 -m pytest -q tests/test_telegram_global_relay.py

2026-12-24 사용자 지시 — 한국 채널(@Clare_PerpDEX) channel_post 를 실시간으로 받아 이미지(원본
file_id) 그대로, 본문은 가독성 있게 영어로 번역해 @claredex_global 토픽 4 로 미러링한다.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sns_autopilot as sa  # noqa: E402
import telegram_global as tg  # noqa: E402
import telegram_global_relay as relay  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 24, 18, 30, tzinfo=KST)
KOREAN = "🔴 비트코인 -8.53% 급락\n지금 69,045,000원 · 17:52 기준\n최근 24시간 최저를 새로 썼습니다"
ENGLISH = ("🔴 Bitcoin plunges -8.53%\nNow KRW 69,045,000 · as of 17:52\n"
           "A new 24-hour low was set")
PHOTO = [
    {"file_id": "small-file-id", "width": 90, "height": 50, "file_size": 100},
    {"file_id": "big-file-id", "width": 1280, "height": 720, "file_size": 9000},
]
PHOTO_URL = "https://www.claredex.com/media/breaking/x.png"

ENV_KEYS = (
    "TELEGRAM_GLOBAL_BOT_TOKEN", "TELEGRAM_CHANNEL_ID", "TELEGRAM_GLOBAL_CHAT_ID",
    "TELEGRAM_GLOBAL_THREAD_ID", "TELEGRAM_GLOBAL_DRY_RUN", "TELEGRAM_GLOBAL_RELAY",
    "TELEGRAM_GLOBAL_TRANSLATE_MODEL", "TELEGRAM_GLOBAL_RELAY_STATE",
    "TELEGRAM_GLOBAL_RELAY_LOCK", "TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY", "GOOGLE_API_KEY",
    "OPENAI_API_KEY",
)


def make_update(update_id: int, message_id: int, *, text=None, caption=None, date=None,
                photo=None, video=None, animation=None, document=None,
                username="Clare_PerpDEX", chat_id=-1001234567890) -> dict:
    message: dict = {
        "message_id": message_id,
        "date": int(NOW.timestamp()) - 30 if date is None else int(date),
        "chat": {"id": chat_id, "username": username, "type": "channel"},
    }
    if text is not None:
        message["text"] = text
    if caption is not None:
        message["caption"] = caption
    if photo is not None:
        message["photo"] = photo
    if video is not None:
        message["video"] = video
    if animation is not None:
        message["animation"] = animation
    if document is not None:
        message["document"] = document
    return {"update_id": update_id, "channel_post": message}


class RelayCase(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = {key: os.environ.get(key) for key in ENV_KEYS}
        for key in ENV_KEYS:
            os.environ.pop(key, None)
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-relay-")
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "42:g-token"
        os.environ["TELEGRAM_CHANNEL_ID"] = "@Clare_PerpDEX"
        os.environ["TELEGRAM_GLOBAL_CHAT_ID"] = "@claredex_global"
        os.environ["TELEGRAM_GLOBAL_THREAD_ID"] = "4"
        os.environ["TELEGRAM_GLOBAL_RELAY_STATE"] = str(Path(self._tmp.name) / "state.json")
        os.environ["TELEGRAM_GLOBAL_RELAY_LOCK"] = str(Path(self._tmp.name) / "relay.lock")
        self._saved_bg_thread = relay._BACKGROUND_THREAD
        relay._BACKGROUND_THREAD = None

    def tearDown(self) -> None:
        relay._BACKGROUND_THREAD = self._saved_bg_thread
        self._tmp.cleanup()
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def sender(self):
        calls: list[dict] = []

        def post_fn(url, payload, timeout=0):
            calls.append({"url": url, "payload": payload})
            return {"ok": True, "result": {"message_id": 900 + len(calls),
                                           "chat": {"username": "claredex_global"}}}

        return calls, post_fn


class ChannelPostMirrorTest(RelayCase):
    def test_photo_post_keeps_the_original_file_id_and_gets_english_caption(self) -> None:
        calls, post_fn = self.sender()
        state = relay.empty_state()
        update = make_update(10, 101, caption=KOREAN, photo=PHOTO, username="clare_perpdex")
        result = relay.process_update(update, state, now=NOW,
                                      translate_fn=lambda text: ENGLISH, post_fn=post_fn)
        self.assertEqual(result["status"], "forwarded", result)
        self.assertEqual(result["media"], "photo")
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0]["url"].endswith("/bot42:g-token/sendPhoto"))
        payload = calls[0]["payload"]
        self.assertEqual(payload["photo"], "big-file-id")          # 가장 고화질 원본 file_id 그대로
        self.assertEqual(payload["caption"], ENGLISH)              # 본문은 영어 번역
        self.assertEqual(payload["chat_id"], "@claredex_global")
        self.assertEqual(payload["message_thread_id"], 4)          # 토픽 4
        self.assertEqual(state["last_update_id"], 10)
        self.assertIn(101, state["forwarded_message_ids"])
        self.assertEqual(relay.text_hash(KOREAN), state["mirrored"][-1]["h"])

    def test_text_post_uses_send_message_with_english_translation(self) -> None:
        calls, post_fn = self.sender()
        state = relay.empty_state()
        result = relay.process_update(make_update(11, 102, text=KOREAN), state, now=NOW,
                                      translate_fn=lambda text: ENGLISH, post_fn=post_fn)
        self.assertEqual(result["status"], "forwarded", result)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0]["url"].endswith("/sendMessage"))
        payload = calls[0]["payload"]
        self.assertEqual(payload["text"], ENGLISH)
        self.assertEqual(payload["message_thread_id"], 4)
        self.assertEqual(payload["chat_id"], "@claredex_global")

    def test_photo_without_caption_is_forwarded_without_translation(self) -> None:
        calls, post_fn = self.sender()
        state = relay.empty_state()
        result = relay.process_update(make_update(12, 103, photo=PHOTO), state, now=NOW,
                                      translate_fn=lambda text: (_ for _ in ()).throw(
                                          AssertionError("no text -> no translation call")),
                                      post_fn=post_fn)
        self.assertEqual(result["status"], "forwarded", result)
        self.assertEqual(calls[0]["payload"]["photo"], "big-file-id")
        self.assertNotIn("caption", calls[0]["payload"])

    def test_video_animation_document_keep_the_original_file_id(self) -> None:
        cases = (
            ("video", {"file_id": "vid-1", "width": 1280, "height": 720}, "/sendVideo", "video"),
            ("animation", {"file_id": "anim-1"}, "/sendAnimation", "animation"),
            ("document", {"file_id": "doc-1", "file_name": "report.pdf"}, "/sendDocument", "document"),
        )
        for index, (kind, media, suffix, field) in enumerate(cases):
            calls, post_fn = self.sender()
            state = relay.empty_state()
            update = make_update(20 + index, 200 + index, caption=KOREAN, **{kind: media})
            result = relay.process_update(update, state, now=NOW,
                                          translate_fn=lambda text: ENGLISH, post_fn=post_fn)
            self.assertEqual(result["status"], "forwarded", (kind, result))
            self.assertTrue(calls[0]["url"].endswith(suffix), (kind, calls[0]["url"]))
            self.assertEqual(calls[0]["payload"][field], media["file_id"], kind)
            self.assertEqual(calls[0]["payload"]["caption"], ENGLISH, kind)
            self.assertEqual(calls[0]["payload"]["message_thread_id"], 4, kind)

    def test_long_caption_sends_trimmed_media_caption_then_the_full_translation(self) -> None:
        long_english = ENGLISH + " " + " ".join(["Bitcoin traded lower in the last 24 hours"] * 40)
        self.assertGreater(len(long_english), tg.CAPTION_LIMIT)
        long_korean = KOREAN + " " + "추가 문장 " * 60
        calls, post_fn = self.sender()
        state = relay.empty_state()
        result = relay.process_update(make_update(30, 301, caption=long_korean, photo=PHOTO),
                                      state, now=NOW,
                                      translate_fn=lambda text: long_english, post_fn=post_fn)
        self.assertEqual(result["status"], "forwarded", result)
        self.assertTrue(result["overflow"])
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0]["url"].endswith("/sendPhoto"))
        caption = calls[0]["payload"]["caption"]
        self.assertLessEqual(len(caption), tg.CAPTION_LIMIT)
        self.assertTrue(caption.endswith("…"))
        self.assertEqual(calls[0]["payload"]["photo"], "big-file-id")
        self.assertTrue(calls[1]["url"].endswith("/sendMessage"))
        self.assertEqual(calls[1]["payload"]["text"], long_english)   # 전체 번역문
        self.assertEqual(calls[1]["payload"]["message_thread_id"], 4)

    def test_very_long_text_is_split_into_4096_chunks(self) -> None:
        long_english = " ".join([f"Line {i} Bitcoin moved sharply in the last hour." for i in range(160)])
        self.assertGreater(len(long_english), tg.MESSAGE_LIMIT)
        calls, post_fn = self.sender()
        state = relay.empty_state()
        text_korean = "\n".join([KOREAN] * 30)
        result = relay.process_update(make_update(31, 302, text=text_korean), state, now=NOW,
                                      translate_fn=lambda text: long_english, post_fn=post_fn)
        self.assertEqual(result["status"], "forwarded", result)
        self.assertGreaterEqual(len(calls), 2)
        for call in calls:
            self.assertTrue(call["url"].endswith("/sendMessage"))
            self.assertLessEqual(len(call["payload"]["text"]), tg.MESSAGE_LIMIT)
        joined = " ".join(call["payload"]["text"] for call in calls)
        self.assertEqual(" ".join(joined.split()), " ".join(long_english.split()))

    def test_file_id_rejection_falls_back_to_downloading_and_uploading(self) -> None:
        posted: list[dict] = []
        uploads: list[dict] = []

        def post_fn(url, payload, timeout=0):
            posted.append({"url": url, "payload": payload})
            return {"ok": False, "description": "wrong file identifier/HTTP URL specified"}

        def post_file_fn(url, payload, files, timeout=0):
            uploads.append({"url": url, "payload": payload, "files": files})
            return {"ok": True, "result": {"message_id": 777}}

        state = relay.empty_state()
        result = relay.process_update(
            make_update(32, 303, caption=KOREAN, photo=PHOTO), state, now=NOW,
            translate_fn=lambda text: ENGLISH, post_fn=post_fn, post_file_fn=post_file_fn,
            fetch_file_fn=lambda file_id: ("photo.jpg", b"jpeg-bytes"))
        self.assertEqual(result["status"], "forwarded", result)
        self.assertEqual(result["fallback"], "file_upload")
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0]["payload"]["photo"], "big-file-id")
        self.assertEqual(len(uploads), 1)
        self.assertTrue(uploads[0]["url"].endswith("/sendPhoto"))
        self.assertEqual(uploads[0]["files"]["photo"], ("photo.jpg", b"jpeg-bytes", "image/jpeg"))
        self.assertEqual(uploads[0]["payload"]["caption"], ENGLISH)

    def test_translation_failure_never_posts_korean(self) -> None:
        calls, post_fn = self.sender()
        state = relay.empty_state()
        result = relay.process_update(make_update(33, 304, text=KOREAN), state, now=NOW,
                                      translate_fn=lambda text: "한국어 그대로", post_fn=post_fn)
        self.assertEqual(result["status"], "failed", result)
        self.assertEqual(result["reason"], "translate_failed")
        self.assertEqual(calls, [])
        self.assertEqual(state["last_update_id"], 33)        # 다음 글을 위해 offset 은 전진

    def test_exception_inside_one_update_is_isolated(self) -> None:
        state = relay.empty_state()
        result = relay.process_update({"update_id": 34, "channel_post": "broken"}, state, now=NOW)
        self.assertEqual(result["status"], "ignored", result)
        self.assertEqual(state["last_update_id"], 34)


class DedupAndFilterTest(RelayCase):
    def test_same_message_id_is_forwarded_only_once(self) -> None:
        calls, post_fn = self.sender()
        state = relay.empty_state()
        update = make_update(40, 401, text=KOREAN)
        first = relay.process_update(update, state, now=NOW, translate_fn=lambda t: ENGLISH, post_fn=post_fn)
        second = relay.process_update(update, state, now=NOW, translate_fn=lambda t: ENGLISH, post_fn=post_fn)
        self.assertEqual(first["status"], "forwarded")
        self.assertEqual(second["status"], "duplicate")
        self.assertEqual(second["reason"], "duplicate_message_id")
        self.assertEqual(len(calls), 1)

    def test_mark_mirrored_from_sns_autopilot_blocks_the_relay_duplicate(self) -> None:
        calls, post_fn = self.sender()
        marked = relay.mark_mirrored(KOREAN, now=NOW.timestamp())
        self.assertTrue(marked["ok"])
        state = relay.load_state()
        result = relay.process_update(make_update(41, 402, caption=KOREAN, photo=PHOTO), state,
                                      now=NOW + timedelta(minutes=3),
                                      translate_fn=lambda t: ENGLISH, post_fn=post_fn)
        self.assertEqual(result["status"], "duplicate", result)
        self.assertEqual(result["reason"], "already_mirrored")
        self.assertEqual(calls, [])

    def test_mark_mirrored_matches_the_first_40_characters_too(self) -> None:
        relay.mark_mirrored(KOREAN, now=NOW.timestamp())
        state = relay.load_state()
        # 앞부분 40자가 같고 끝만 조금 다른 글도 같은 글로 본다.
        variant = KOREAN + " (추가)"
        self.assertEqual(relay.text_prefix(variant), relay.text_prefix(KOREAN))
        calls, post_fn = self.sender()
        result = relay.process_update(make_update(42, 403, text=variant), state, now=NOW,
                                      translate_fn=lambda t: ENGLISH, post_fn=post_fn)
        self.assertEqual(result["status"], "duplicate", result)
        self.assertEqual(calls, [])

    def test_mark_mirrored_expires_after_ten_minutes(self) -> None:
        relay.mark_mirrored(KOREAN, now=NOW.timestamp())
        calls, post_fn = self.sender()
        state = relay.load_state()
        result = relay.process_update(make_update(43, 404, text=KOREAN), state,
                                      now=NOW + timedelta(minutes=11),
                                      translate_fn=lambda t: ENGLISH, post_fn=post_fn)
        self.assertEqual(result["status"], "forwarded", result)
        self.assertEqual(len(calls), 1)

    def test_sns_autopilot_publish_telegram_marks_the_mirrored_text(self) -> None:
        global_calls: list[dict] = []

        def global_post(url, payload, timeout=0):
            global_calls.append({"url": url, "payload": payload})
            return {"ok": True, "result": {"message_id": 94}}

        def opener(method, url, params=None, **kwargs):
            return {"ok": True, "result": {"message_id": 5, "chat": {"username": "Clare_PerpDEX"}}}

        with mock.patch.object(tg, "translate_to_english",
                               return_value={"ok": True, "text": ENGLISH, "provider": "test"}):
            with mock.patch.object(tg, "post_json", global_post):
                published = sa.publish_telegram(KOREAN, token="t", chat_id="@Clare_PerpDEX",
                                                opener=opener, photo_url=PHOTO_URL, photo_lang="ko")
        self.assertTrue(published["ok"])
        self.assertTrue(published["global"]["ok"])
        self.assertTrue(global_calls)
        state = relay.load_state()
        self.assertTrue(state["mirrored"])
        self.assertEqual(state["mirrored"][-1]["h"], relay.text_hash(KOREAN))
        # 이어서 한국 채널 channel_post 가 relay 로 들어와도 중복으로 건너뛴다.
        calls, post_fn = self.sender()
        result = relay.process_update(make_update(44, 405, caption=KOREAN, photo=PHOTO),
                                      relay.load_state(), now=NOW,
                                      translate_fn=lambda t: ENGLISH, post_fn=post_fn)
        self.assertEqual(result["status"], "duplicate", result)
        self.assertEqual(calls, [])

    def test_other_channel_is_ignored(self) -> None:
        calls, post_fn = self.sender()
        state = relay.empty_state()
        result = relay.process_update(make_update(50, 501, text=KOREAN, username="other_channel"),
                                      state, now=NOW, translate_fn=lambda t: ENGLISH, post_fn=post_fn)
        self.assertEqual(result["status"], "ignored", result)
        self.assertEqual(result["reason"], "other_channel")
        self.assertEqual(calls, [])
        self.assertEqual(state["last_update_id"], 50)

    def test_numeric_channel_id_also_matches(self) -> None:
        os.environ["TELEGRAM_CHANNEL_ID"] = "-1001234567890"
        calls, post_fn = self.sender()
        state = relay.empty_state()
        result = relay.process_update(make_update(51, 502, text=KOREAN, username="whatever"),
                                      state, now=NOW, translate_fn=lambda t: ENGLISH, post_fn=post_fn)
        self.assertEqual(result["status"], "forwarded", result)

    def test_backlog_older_than_24_hours_is_skipped_but_offset_advances(self) -> None:
        calls, post_fn = self.sender()
        state = relay.empty_state()
        old = make_update(60, 601, text=KOREAN, date=NOW.timestamp() - 25 * 3600)
        result = relay.process_update(old, state, now=NOW, translate_fn=lambda t: ENGLISH,
                                      post_fn=post_fn)
        self.assertEqual(result["status"], "skipped", result)
        self.assertEqual(result["reason"], "stale_backlog")
        self.assertEqual(calls, [])
        self.assertEqual(state["last_update_id"], 60)       # 폭주 방지 — offset 은 전진

        recent = make_update(61, 602, text=KOREAN, date=NOW.timestamp() - 23 * 3600)
        result = relay.process_update(recent, state, now=NOW, translate_fn=lambda t: ENGLISH,
                                      post_fn=post_fn)
        self.assertEqual(result["status"], "forwarded", result)

    def test_post_without_text_or_media_is_skipped(self) -> None:
        state = relay.empty_state()
        result = relay.process_update(make_update(62, 603), state, now=NOW)
        self.assertEqual(result["status"], "skipped", result)
        self.assertEqual(result["reason"], "no_content")


class PollingTest(RelayCase):
    def test_poll_once_processes_updates_saves_state_and_advances_offset(self) -> None:
        seen_offsets: list = []
        calls, post_fn = self.sender()
        second_korean = "🟢 이더리움 +4.10% 급등\n지금 4,120,000원 · 18:20 기준\n최근 24시간 최고를 새로 썼습니다"
        pending = [[make_update(100, 1001, caption=KOREAN, photo=PHOTO),
                    make_update(101, 1002, text=second_korean)]]

        def updates_fn(offset, *, timeout=0, post_fn=None):
            seen_offsets.append(offset)
            return {"ok": True, "result": pending.pop(0) if pending else []}

        first = relay.poll_once(now=NOW, updates_fn=updates_fn, translate_fn=lambda t: ENGLISH,
                                post_fn=post_fn)
        self.assertTrue(first["ok"], first)
        self.assertIsNone(seen_offsets[0])                   # 첫 기동 — offset 없이
        self.assertEqual([item["status"] for item in first["results"]], ["forwarded", "forwarded"])
        saved = relay.load_state()
        self.assertEqual(saved["last_update_id"], 101)
        self.assertEqual(saved["forwarded_message_ids"], [1001, 1002])
        self.assertTrue(Path(os.environ["TELEGRAM_GLOBAL_RELAY_STATE"]).exists())

        second = relay.poll_once(now=NOW, updates_fn=updates_fn, translate_fn=lambda t: ENGLISH,
                                 post_fn=post_fn)
        self.assertTrue(second["ok"])
        self.assertEqual(seen_offsets[1], 102)               # 다음 폴은 last_update_id+1

    def test_poll_failure_returns_error_without_raising(self) -> None:
        def updates_fn(offset, *, timeout=0, post_fn=None):
            return {"ok": False, "description": "409 Conflict: terminated by other getUpdates"}

        result = relay.poll_once(now=NOW, updates_fn=updates_fn)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "poll_failed")
        self.assertIn("409", result["error"])

    def test_run_forever_backs_off_on_failures_and_stops_at_max_polls(self) -> None:
        polls: list[int] = []

        def updates_fn_fail(offset, *, timeout=0, post_fn=None):
            polls.append(1)
            return {"ok": False, "error": "network down"}

        sleeps: list[float] = []
        with mock.patch.object(relay, "get_updates", updates_fn_fail):
            result = relay.run_forever(max_polls=3, sleep_fn=sleeps.append, poll_kwargs={})
        self.assertEqual(result["polls"], 3)
        self.assertEqual(result["errors"], 3)
        self.assertFalse(result["ok"])
        # 지수 백오프 1 → 2초로 잠들고 마지막 실패 뒤에는 max_polls 로 종료
        self.assertEqual(sleeps, [1.0, 2.0])

    def test_lock_allows_only_one_poller_process(self) -> None:
        first = relay._acquire_process_lock()
        self.assertIsNotNone(first)
        try:
            self.assertTrue(relay.lock_held_by_other())
            result = relay.run_forever(max_polls=1, sleep_fn=lambda seconds: None)
            self.assertEqual(result["status"], "locked")
            self.assertFalse(result["ok"])
        finally:
            relay._release_process_lock(first)
        self.assertFalse(relay.lock_held_by_other())

    def test_run_forever_polls_and_counts_forwarded(self) -> None:
        calls, post_fn = self.sender()
        pending = [[make_update(200, 2001, text=KOREAN)], []]

        def updates_fn(offset, *, timeout=0, post_fn=None):
            return {"ok": True, "result": pending.pop(0) if pending else []}

        with mock.patch.object(relay, "get_updates", updates_fn):
            result = relay.run_forever(max_polls=2, sleep_fn=lambda seconds: None,
                                       poll_kwargs={"translate_fn": lambda t: ENGLISH,
                                                    "post_fn": post_fn})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["polls"], 2)
        self.assertEqual(result["forwarded"], 1)


class StartupTest(RelayCase):
    def test_relay_disabled_or_not_ready_does_not_start(self) -> None:
        self.assertTrue(relay.relay_ready())
        os.environ["TELEGRAM_GLOBAL_RELAY"] = "0"
        self.assertFalse(relay.relay_ready())
        self.assertIsNone(relay.start_background())
        os.environ.pop("TELEGRAM_GLOBAL_RELAY")
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = ""
        self.assertFalse(relay.relay_ready())
        self.assertIsNone(relay.start_background())

    def test_dry_run_does_not_start_polling(self) -> None:
        os.environ["TELEGRAM_GLOBAL_DRY_RUN"] = "1"
        self.assertFalse(relay.relay_ready())
        self.assertIsNone(relay.start_background())

    def test_start_background_is_a_single_daemon_thread(self) -> None:
        release = threading.Event()
        started: list[int] = []

        def fake_run(**kwargs):
            started.append(1)
            release.wait(timeout=5)
            return {"ok": True, "status": "stopped"}

        with mock.patch.object(relay, "run_forever", fake_run):
            first = relay.start_background()
            second = relay.start_background()
            self.assertIsNotNone(first)
            self.assertIs(first, second)                   # 중복 기동 방지
            self.assertTrue(first.daemon)
            release.set()
            first.join(timeout=5)
        self.assertEqual(len(started), 1)

    def test_status_hides_tokens(self) -> None:
        # status() 는 현재 시각으로 10분 TTL 을 정리한다 — 고정 과거 시각(NOW)을 쓰면 언젠가 만료된다.
        relay.mark_mirrored(KOREAN)
        info = relay.status()
        dumped = json.dumps(info, ensure_ascii=False)
        self.assertNotIn("g-token", dumped)
        self.assertTrue(info["ready"])
        self.assertEqual(info["thread_id"], 4)
        self.assertEqual(info["source_channel"], "@Clare_PerpDEX")
        self.assertEqual(info["recent_mirrored"], 1)

    def test_cli_check_prints_without_token(self) -> None:
        os.environ["GEMINI_API_KEY"] = "g-key"
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = relay.main(["check"])
        output = buffer.getvalue()
        self.assertEqual(code, 0)
        self.assertNotIn("g-token", output)
        self.assertIn("@Clare_PerpDEX", output)
        self.assertIn("gemini-3.5-flash-lite", output)
        self.assertIn("gemini-2.5-flash", output)


class LoggingTest(RelayCase):
    """2026-12-25 — 데몬 기동·getUpdates 오류·번역 실패를 도커 로그에 즉시 남긴다(토큰 제외)."""

    def test_start_background_logs_startup_with_model_and_no_token(self) -> None:
        release = threading.Event()

        def fake_run(**kwargs):
            release.wait(timeout=5)
            return {"ok": True, "status": "stopped"}

        buffer = io.StringIO()
        with mock.patch.object(relay, "run_forever", fake_run):
            with contextlib.redirect_stdout(buffer):
                thread = relay.start_background()
                release.set()
                thread.join(timeout=5)
        output = buffer.getvalue()
        self.assertIn("실시간 미러 데몬 시작", output)
        self.assertIn("@Clare_PerpDEX", output)
        self.assertIn("gemini-3.5-flash-lite", output)
        self.assertIn("gemini-2.5-flash", output)
        self.assertNotIn("g-token", output)

    def test_get_updates_error_is_logged_with_hint_and_no_token(self) -> None:
        def updates_fn(offset, *, timeout=0, post_fn=None):
            return {"ok": False, "error": "HTTP Error 409: Conflict (token 42:g-token)"}

        buffer = io.StringIO()
        with mock.patch.object(relay, "get_updates", updates_fn):
            with contextlib.redirect_stdout(buffer):
                relay.run_forever(max_polls=1, sleep_fn=lambda seconds: None, poll_kwargs={})
        output = buffer.getvalue()
        self.assertIn("getUpdates 오류", output)
        self.assertIn("409", output)
        self.assertIn("다른 폴러", output)
        self.assertNotIn("g-token", output)

    def test_translate_failed_logs_the_reason_without_raising(self) -> None:
        calls, post_fn = self.sender()
        state = relay.empty_state()
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            result = relay.process_update(make_update(70, 701, text=KOREAN), state, now=NOW,
                                          translate_fn=lambda text: "한국어 그대로", post_fn=post_fn)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "translate_failed")
        output = buffer.getvalue()
        self.assertIn("번역 실패", output)
        self.assertIn("translate_failed", output)
        self.assertIn("korean_remaining", output)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()

"""온체인 인사이트 파이프라인 테스트 — 2소스 수집 · 출처 비공개 · 중복 방지 · 발행 · 릴스.

실행:
    python3 tests/test_insights_collector.py
    python3 -m unittest tests.test_insights_collector -v      (레포 루트에서)

네트워크 없이 돈다(HTTP 는 고정 픽스처, GIPHY·ffmpeg 은 쓰지 않거나 짧게만).
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import insights_collector as ic  # noqa: E402
import sns_autopilot as sa  # noqa: E402
import sns_studio  # noqa: E402

NOW = datetime(2026, 12, 1, 14, 0, tzinfo=config.KST)
MARKET = {"values": {"btc_krw": 79_924_000.0, "kimp_pct": 4.21, "fng": 12.0, "long_pct": 71.0},
          "items": []}

# 원문에는 출처·작성자·링크가 잔뜩 들어 있다 — 발행 문구에는 하나도 남으면 안 된다.
DIRTY_BODY = (
    "Bitcoin Supply in Loss MA7d surging to 54.76%. Its highest level since the December 2018 "
    "capitulation — as BTC trades near its yearly lows around $59.9k. "
    "More in Morning Brief #311 on https://axeladlerjr.com/miner-revenue/ (Axel Adler Jr., "
    "CryptoQuant Verified Author, @adlerinsight on Substack). 크립토퀀트 퀵테이크 원문 참고."
)

NOTES_JSON = {
    "items": [
        {"entity_key": "c-1", "type": "comment", "context": {"timestamp": "2026-12-01T02:00:00.000Z"},
         "comment": {"id": 111, "date": "2026-12-01T02:00:00.000Z", "body": DIRTY_BODY,
                     "attachments": [{"type": "image",
                                      "imageUrl": "https://substack-post-media.s3.amazonaws.com/x.png"}]}},
        {"entity_key": "c-2", "type": "comment", "context": {"timestamp": "2026-11-30T02:00:00.000Z"},
         "comment": {"id": 222, "date": "2026-11-30T02:00:00.000Z", "body": "short", "attachments": []}},
    ]
}

QUICKTAKE_HTML = """
<ul class="bg-layer-1">
<li class="border-border-subtle border-b p-4 last:border-b-0">
<p class="text-12r text-text-secondary mb-1">Someone<time class="ml-2" dateTime="2026-12-01T04:11:51.085Z">2026-12-01</time></p>
<a class="block" href="/ko/insights/quicktake/6b0e490753e00349d2219850-Binance-Stablecoin-Reserve-Contraction">
<h2 class="text-16m text-text-primary mb-1">Binance Stablecoin Reserve Contraction Nearly Halves</h2></a>
<p class="text-15r text-text-primary line-clamp-3">Binance&#x27;s 30-day stablecoin reserve change improved from
-$10.96 billion on November 7 to -$5.54 billion, marking a 49.45% reduction in 23 days.…</p>
</li>
<li class="border-border-subtle border-b p-4 last:border-b-0">
<p class="text-12r text-text-secondary mb-1">Other<time class="ml-2" dateTime="2026-11-30T20:59:46.832Z">2026-11-30</time></p>
<a class="block" href="/ko/insights/quicktake/6b0de3c295404f64aada6b56-More-than-half-underwater">
<h2 class="text-16m text-text-primary mb-1">More than half of the Bitcoin network is currently underwater</h2></a>
<p class="text-15r text-text-primary line-clamp-3">Bitcoin Supply in Loss MA7d surging to 54.76%. This marks the third time.</p>
</li>
</ul>
"""

RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss><channel><item>
<title><![CDATA[Weekly Engine #123]]></title>
<link>https://adlerinsight.substack.com/p/weekly-engine-123</link>
<pubDate>Mon, 30 Nov 2026 09:39:08 GMT</pubDate>
<description><![CDATA[<p>Hot inflation, a US bank failure and new tariffs.</p>]]></description>
<enclosure url="https://substack-post-media.s3.amazonaws.com/cover.png" type="image/png"/>
</item></channel></rss>"""

def insight(ident: str = "q-1", *, published: datetime | None = None, body: str = DIRTY_BODY,
            title: str = "More than half of the Bitcoin network is currently underwater") -> ic.Insight:
    stamp = (published or NOW) - timedelta(minutes=30)
    return ic.Insight(id=ident, source="quicktake", title=title, body=body,
                      published_at=stamp.isoformat(timespec="seconds"))


@contextlib.contextmanager
def temp_env(**values):
    keys = ("INSIGHTS_SEEN_FILE", "INSIGHTS_CACHE_FILE", "INSIGHTS_FRESH_HOURS",
            "INSIGHTS_MEDIA_DIR", "INSIGHTS_MIN_SCORE", "INSIGHTS_DAILY_LIMIT",
            "INSIGHTS_COOLDOWN_HOURS", "SNS_AUTOPILOT_STATE_FILE", "SNS_SCHEDULE_STATE_FILE",
            "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "CLAREDEX_PUBLIC_BASE_URL")
    saved = {key: os.environ.get(key) for key in keys}
    try:
        for key in keys:
            os.environ.pop(key, None)
        for key, value in values.items():
            os.environ[key] = str(value)
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class SanitizerTest(unittest.TestCase):
    def test_detects_every_banned_source_token(self):
        leaks = ic.source_leaks(DIRTY_BODY)
        for token in ("adler", "axel", "substack", "cryptoquant", "크립토퀀트"):
            self.assertTrue(any(token in leak.lower() for leak in leaks), (token, leaks))
        self.assertTrue(any("http" in leak for leak in leaks))

    def test_strips_sources_and_keeps_our_brand(self):
        cleaned = ic.strip_source_mentions(DIRTY_BODY + " 실시간 지표는 claredex.com")
        self.assertEqual(ic.source_leaks(cleaned), [])
        self.assertIn("claredex.com", cleaned)
        self.assertIn("54.76%", cleaned)

    def test_every_published_text_is_clean(self):
        summary = ic.summarize(insight(), MARKET)
        texts = [ic.build_threads_text(summary), ic.build_telegram_caption(summary),
                 summary["title"], " ".join(summary["hook_lines"]), " ".join(summary["lines"]),
                 summary["takeaway"]]
        for text in texts:
            self.assertEqual(ic.source_leaks(text), [], text)

    def test_reels_caption_and_hook_are_clean(self):
        item = insight()
        item.summary = ic.summarize(item, MARKET)
        script = sns_studio.build_insight_reels_script(item.as_dict(), date(2026, 12, 1), MARKET)
        self.assertEqual(ic.source_leaks(script["caption"]), [])
        self.assertEqual(ic.source_leaks(script["hook"]), [])
        for scene in script["scenes"]:
            self.assertEqual(ic.source_leaks(scene["caption"]), [])


class FetchTest(unittest.TestCase):
    def test_notes_api_parse(self):
        with mock.patch.object(ic, "_http_get_text", return_value=json.dumps(NOTES_JSON)):
            items = ic._substack_notes(10)
        self.assertEqual(len(items), 1)                     # 짧은 본문은 버린다
        self.assertEqual(items[0].source, "notes")
        self.assertFalse(hasattr(items[0], "image_url"))     # 원문 차트 URL 은 아예 담지 않는다
        self.assertEqual(items[0].published_at, "2026-12-01T11:00:00+09:00")

    def test_feed_parse(self):
        with mock.patch.object(ic, "_http_get_text", return_value=RSS_XML):
            items = ic._substack_feed(5)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Weekly Engine #123")
        self.assertFalse(hasattr(items[0], "image_url"))

    def test_quicktake_list_html_parse(self):
        items = ic._parse_quicktake_list(QUICKTAKE_HTML)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].source, "quicktake")
        self.assertIn("Stablecoin", items[0].title)
        self.assertIn("/ko/insights/quicktake/", items[0].url)
        self.assertNotIn("…", items[1].body)
        self.assertEqual(items[0].published_at, "2026-12-01T13:11:51+09:00")
        self.assertEqual(len({item.id for item in items}), 2)

    def test_quicktake_falls_back_to_reader_when_blocked(self):
        def boom(*args, **kwargs):
            raise ic.urllib.error.HTTPError("u", 403, "Forbidden", {}, None)

        reader_text = ("*   Someone 2026-12-01\n\n## [Headline](https://cryptoquant.com/ko/insights/"
                       "quicktake/6b0e490753e00349d2219850-abc)\nReserve change improved 49.45%.\n")
        calls = {"n": 0}

        def fake_get(url, **kwargs):
            calls["n"] += 1
            if "r.jina.ai" in url:
                return reader_text
            return boom()

        with mock.patch.object(ic, "_http_get_text", side_effect=fake_get):
            items = ic.fetch_quicktake(allow_browser=False, allow_reader=True)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Headline")
        self.assertEqual(calls["n"], 2)

    def test_fetch_all_dedupes_and_sorts(self):
        older = insight("q-old", published=NOW - timedelta(hours=3))
        newer = insight("q-new", published=NOW - timedelta(minutes=5))
        with mock.patch.object(ic, "fetch_substack", return_value=[older]), \
                mock.patch.object(ic, "fetch_quicktake", return_value=[newer, older]):
            items, errors = ic.fetch_all()
        self.assertEqual([item.id for item in items], ["q-new", "q-old"])
        self.assertEqual(errors, [])


class SummaryTest(unittest.TestCase):
    def test_extracts_numbers_into_korean_lines(self):
        summary = ic.summarize(insight(), MARKET)
        self.assertIn("54.76%", summary["title"])
        self.assertIn("2018년 12월 이후 최고", " ".join(summary["lines"] + summary["hook_lines"]))
        self.assertLessEqual(len(summary["lines"]), 3)
        self.assertLessEqual(len(summary["hook_lines"]), 3)
        self.assertEqual(summary["engine"], "template")

    def test_money_and_period_formatting(self):
        body = ("Stablecoin reserve change improved from -$10.96 billion on November 7 to "
                "-$5.54 billion, marking a 49.45% reduction.")
        summary = ic.summarize(insight(body=body, title="Stablecoin"), MARKET)
        joined = " ".join([summary["title"]] + summary["lines"])
        self.assertIn("억 달러", joined)
        self.assertIn("49.45%", joined)

    def test_text_without_numbers_still_makes_a_line(self):
        summary = ic.summarize(insight(body="Hot inflation, a US bank failure and new tariffs, "
                                            "all in one week. Bitcoin has spent 18 straight days in "
                                            "Extreme Fear.", title="Weekly note"), MARKET)
        self.assertTrue(summary["title"])
        self.assertTrue(summary["lines"])
        self.assertIn("18일째", " ".join(summary["lines"]))

    def test_llm_summary_is_sanitized(self):
        fake = {"title": "손실 구간 54.76%", "hook_lines": ["손실 구간 54.76%", "2018년 이후 최고",
                                                          "내 계좌도 물렸습니다"],
                "lines": ["손실 구간 54.76% — 2018년 12월 이후 최고", "BTC 5만9,900달러"],
                "takeaway": "투매가 끝나가는 자리 — CryptoQuant"}
        with temp_env(ANTHROPIC_API_KEY="k"), \
                mock.patch.object(ic, "_llm_summary", return_value={**fake, "engine": "llm:anthropic"}):
            summary = ic.summarize(insight(), MARKET)
        self.assertEqual(summary["engine"], "llm:anthropic")
        self.assertEqual(ic.source_leaks(json.dumps(summary, ensure_ascii=False)), [])

    def test_threads_and_caption_limits(self):
        long = insight(body=DIRTY_BODY * 6)
        summary = ic.summarize(long, MARKET)
        self.assertLessEqual(len(ic.build_threads_text(summary)), ic.TEXT_LIMIT_THREADS)
        self.assertLessEqual(len(ic.build_telegram_caption(summary)), ic.CAPTION_LIMIT_TELEGRAM)


class LlmPromptTest(unittest.TestCase):
    """LLM 프롬프트 — JSON 예시의 중괄호가 .format() 을 깨뜨리지 않아야 한다.

    실제로 VPS 에서 GEMINI_API_KEY 가 있는 상태로 `publish` 가
    KeyError: '"title"' 로 죽었다(프롬프트의 {"title": ...} 를 format 필드로 읽음).
    """

    def _gemini_response(self, payload: dict) -> dict:
        return {"candidates": [{"content": {"parts": [{"text": json.dumps(payload, ensure_ascii=False)}]}}]}

    def test_gemini_prompt_formats_and_parses(self):
        payload = {"title": "손실 구간 54.76%", "hook_lines": ["손실 구간 54.76%", "2018년 이후 최고",
                                                             "내 계좌도 물렸습니다"],
                   "lines": ["손실 구간 54.76% — 2018년 12월 이후 최고", "BTC 5만9,900달러"],
                   "takeaway": "투매가 끝나가는 자리"}
        seen: dict = {}

        def fake_post(url, body, headers, timeout=40.0):
            seen["url"] = url
            seen["prompt"] = body["contents"][0]["parts"][0]["text"]
            return self._gemini_response(payload)

        with temp_env(GEMINI_API_KEY="test-key"), mock.patch.object(ic, "_post_json", side_effect=fake_post):
            summary = ic._llm_summary(insight().as_dict())

        self.assertIsNotNone(summary)
        self.assertEqual(summary["engine"], "llm:gemini")
        self.assertEqual(summary["lines"][0], payload["lines"][0])
        self.assertIn("generativelanguage.googleapis.com", seen["url"])
        # JSON 예시의 중괄호가 살아 있고, 제목·본문이 실제 값으로 치환됐다
        self.assertIn('"hook_lines"', seen["prompt"])
        self.assertIn("제목:", seen["prompt"])
        self.assertIn("본문:", seen["prompt"])
        self.assertNotIn("{title}", seen["prompt"])
        self.assertNotIn("{body}", seen["prompt"])

    def test_prompt_survives_braces_in_body(self):
        with temp_env(GEMINI_API_KEY="test-key"):
            prompt = ic.LLM_PROMPT.format(title="제목 {중괄호}", body="본문 {a} {b} {0}")
        self.assertIn("본문 {a} {b} {0}", prompt)
        self.assertIn('"takeaway"', prompt)

    def test_llm_summary_without_key_is_none(self):
        with temp_env():
            self.assertIsNone(ic._llm_summary(insight().as_dict()))

    def test_network_failure_falls_back_to_template(self):
        with temp_env(GEMINI_API_KEY="test-key"), \
                mock.patch.object(ic, "_post_json", side_effect=OSError("boom")):
            self.assertIsNone(ic._llm_summary(insight().as_dict()))
            summary = ic.summarize(insight(), MARKET)
        self.assertEqual(summary["engine"], "template")


class ChartRenderTest(unittest.TestCase):
    """카드(1080×1080) — 원문 차트를 쓰지 않고 우리가 직접 그린다."""

    def test_renders_1080_square_png(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp:
            item = insight()
            summary = ic.summarize(item, MARKET)
            path = ic.render_insight_chart(item.as_dict(), summary,
                                           Path(tmp) / "card.png", MARKET)
            self.assertTrue(path.exists())
            self.assertGreater(path.stat().st_size, 20_000)
            from PIL import Image

            with Image.open(path) as image:
                self.assertEqual(image.format, "PNG")
                self.assertEqual(image.size, (1080, 1080))

    def test_card_texts_have_zero_source_leaks(self):
        item = insight()
        summary = ic.summarize(item, MARKET)
        spec = ic.insight_chart_spec(item.as_dict(), summary, MARKET)
        joined = "\n".join(ic.chart_strings(spec))
        self.assertEqual(ic.source_leaks(joined), [], joined)
        self.assertIn("54.76%", joined)
        self.assertNotIn("http", joined)

    def test_chart_kind_follows_the_numbers(self):
        pair_body = ("Stablecoin reserve change improved from -$10.96 billion on November 7 to "
                     "-$5.54 billion on November 30, marking a 49.45% reduction in 23 days.")
        pair = ic.insight_chart_spec(insight(title="Reserve", body=pair_body).as_dict(),
                                     ic.summarize(insight(title="Reserve", body=pair_body), MARKET),
                                     MARKET)
        self.assertEqual(pair["kind"], "compare")
        self.assertEqual([bar["text"] for bar in pair["bars"]], ["-109.6억 달러", "-55.4억 달러"])
        self.assertEqual(pair["delta_word"], "축소")

        single = insight()
        gauge = ic.insight_chart_spec(single.as_dict(), ic.summarize(single, MARKET), MARKET)
        self.assertEqual(gauge["kind"], "gauge")
        self.assertAlmostEqual(gauge["pct"], 54.76, places=2)

    def test_no_external_chart_is_downloaded_or_written(self):
        html = ('<article><p class="text-15r">Bitcoin Supply in Loss MA7d surging to 54.76%.</p>'
                '</article><meta property="og:image" content="https://img.cryptoquant.com/x.png">')
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp:
            media = Path(tmp) / "media"
            with mock.patch.object(ic, "_detail_html", return_value=html), \
                    mock.patch.object(ic, "_http_get",
                                      side_effect=AssertionError("외부 이미지를 내려받으면 안 됩니다")), \
                    temp_env(INSIGHTS_MEDIA_DIR=media):
                item = insight()
                item.url = "https://cryptoquant.com/ko/insights/quicktake/x"
                prepared = ic.prepare(item, market=MARKET)
            files = sorted(path.name for path in media.iterdir())
            self.assertEqual(files, [f"{ic._slug(item)}.png"], files)
            self.assertTrue(prepared.image_path.endswith(".png"))
            self.assertTrue(ic.media_url(prepared.image_path).startswith(
                config.PUBLIC_BASE_URL.rstrip("/") + "/media/insights/"))

    def test_prepare_replaces_legacy_jpg_with_our_card(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp:
            legacy = Path(tmp) / "old.jpg"
            legacy.write_bytes(b"external chart")
            item = insight()
            item.image_path = str(legacy)
            with temp_env(INSIGHTS_MEDIA_DIR=Path(tmp) / "media"):
                prepared = ic.prepare(item, market=MARKET)
            self.assertTrue(prepared.image_path.endswith(".png"), prepared.image_path)


class SeenStateTest(unittest.TestCase):
    def test_seen_roundtrip_and_cap(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp:
            path = Path(tmp) / "seen.json"
            state = ic.load_seen(path)
            self.assertEqual(state["ids"], [])
            state["ids"] = ["a", "b", "a"]
            ic.save_seen(state, path)
            loaded = ic.load_seen(path)
            self.assertEqual(loaded["ids"], ["a", "b"])


class PublishHarness(unittest.TestCase):
    """발행 테스트 공통 — 네트워크 없이 가짜 발행기를 쓰고 상태 파일은 임시 폴더에 둔다."""

    def _run(self, items, tmp, *, publishers=None, max_publish=1, now=None, force=False):
        os.environ["INSIGHTS_MEDIA_DIR"] = str(Path(tmp) / "media")
        os.environ["SNS_AUTOPILOT_STATE_FILE"] = str(Path(tmp) / "sns_state.json")
        calls = []

        def fetch():
            return list(items), []

        def telegram(text, photo_url=None):
            calls.append(("telegram", text, photo_url))
            return {"ok": True, "status": "published", "message_id": 1}

        def threads(text, image_url=None):
            calls.append(("threads", text, image_url))
            return {"ok": True, "status": "published", "post_id": "t-1"}

        result = ic.check_and_publish(
            market=MARKET, now=now or NOW, state_path=Path(tmp) / "seen.json",
            cache_path=Path(tmp) / "cache.json", fetch=fetch, chart=True,
            publishers=publishers or {"telegram": telegram, "threads": threads},
            max_publish=max_publish, force=force)
        return result, calls

    @staticmethod
    def _sns_state(tmp, *, today: list[str], count: int = 0, last: str | None = None) -> Path:
        """sns_autopilot 상태 파일 — 오늘 올린 텔레그램·쓰레드 묶음을 흉내 낸다."""
        path = Path(tmp) / "sns_state.json"
        data = {"version": 1, "date": NOW.date().isoformat(), "count": max(count, len(today)),
                "last_post_at": last,
                "posted_keys": [],
                "history": [{"at": stamp, "channels": {"threads": "published",
                                                        "telegram": "published",
                                                        "instagram": "published"}}
                            for stamp in today]}
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    @staticmethod
    def _seen_state(tmp, *, today: list[str], last: str | None = None) -> Path:
        path = Path(tmp) / "seen.json"
        state = ic.load_seen(path)
        state["history"] = [{"at": stamp, "id": f"q-{i}", "title": "t",
                             "channels": {"telegram": "published", "threads": "published"}}
                            for i, stamp in enumerate(today)]
        state["last_publish"] = last or (today[-1] if today else None)
        ic.save_seen(state, path)
        return path


class PublishTest(PublishHarness):

    def test_publishes_the_most_important_once_then_dedupes(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, temp_env():
            first = insight("q-new", published=NOW - timedelta(minutes=10))
            second = insight("q-old", published=NOW - timedelta(hours=2),
                             body=("Exchange netflow turned negative as whales moved 9.7K BTC "
                                   "to exchanges while BTC held $59,350."))
            result, calls = self._run([first, second], tmp, force=True)
            self.assertTrue(result["published"], result)
            self.assertEqual([call[0] for call in calls], ["telegram", "threads"])
            self.assertIn("54.76%", calls[0][1])
            self.assertTrue(calls[0][2].endswith(".png"))
            self.assertEqual(calls[1][2], calls[0][2])

            # 같은 ID 는 두 번 올리지 않는다. 남은 신선한 건(q-old)은 다음 실행에서 한 번.
            again, calls2 = self._run([first, second], tmp, force=True)
            self.assertEqual(again["insight"]["id"], "q-old")
            self.assertEqual(len(calls2), 2)
            third, calls3 = self._run([first, second], tmp, force=True)
            self.assertFalse(third["published"])
            self.assertEqual(third["reason"], "no_new_insight")
            self.assertEqual(calls3, [])

    def test_one_publish_per_run_then_next_run_takes_the_other(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, temp_env():
            a = insight("q-a", published=NOW - timedelta(minutes=5))
            b = insight("q-b", published=NOW - timedelta(minutes=50),
                        body=("Exchange netflow turned negative as whales moved 9.7K BTC "
                              "to exchanges while BTC held $59,350."))
            first, calls = self._run([a, b], tmp, force=True)
            self.assertTrue(first["published"])
            self.assertEqual(first["insight"]["id"], "q-a")
            second, calls2 = self._run([a, b], tmp, force=True)
            self.assertTrue(second["published"])
            self.assertEqual(second["insight"]["id"], "q-b")
            self.assertEqual(len(calls), 2)
            self.assertEqual(len(calls2), 2)

    def test_stale_backlog_is_skipped_silently(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp:
            old = insight("q-stale", published=NOW - timedelta(hours=ic.fresh_hours() + 5))
            result, calls = self._run([old], tmp)
            self.assertFalse(result["published"])
            self.assertEqual(calls, [])
            self.assertIn("q-stale", ic.load_seen(Path(tmp) / "seen.json")["ids"])

    def test_source_leak_blocks_publishing(self):
        """정리 단계를 통과해 출처가 남는 최악의 경우에도 그 글은 내보내지 않는다."""
        dirty_summary = {"title": "크립토퀀트 분석", "hook_lines": ["크립토퀀트"], "lines": ["Axel"],
                         "takeaway": "Quicktake"}
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, \
                mock.patch.object(ic, "_llm_summary", return_value=dirty_summary), \
                mock.patch.object(ic, "strip_source_mentions", side_effect=lambda text: str(text)):
            item = insight("q-dirty", published=NOW - timedelta(minutes=5))
            result, calls = self._run([item], tmp)
        self.assertFalse(result["published"])
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(calls, [])

    def test_channel_failure_keeps_insight_for_retry(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp:
            item = insight("q-retry", published=NOW - timedelta(minutes=5))

            def failing(text, photo_url=None):
                return {"ok": False, "status": "error", "error": "boom"}

            result, _ = self._run([item], tmp, publishers={"telegram": failing, "threads": failing})
            self.assertFalse(result["published"])
            self.assertEqual(result["status"], "failed")

    def test_missing_credentials_keep_insight_for_later(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, temp_env():
            item = insight("q-nocred", published=NOW - timedelta(minutes=5))
            publishers = {
                "telegram": lambda text, photo_url=None: {"ok": False, "status": "skipped",
                                                          "missing": ["TELEGRAM_BOT_TOKEN"]},
                "threads": lambda text, image_url=None: {"ok": False, "status": "skipped",
                                                         "missing": ["THREADS_ACCESS_TOKEN"]},
            }
            result = ic.check_and_publish(market=MARKET, now=NOW, state_path=Path(tmp) / "seen.json",
                                          cache_path=Path(tmp) / "cache.json",
                                          fetch=lambda: ([item], []), chart=False,
                                          publishers=publishers)
            self.assertEqual(result["status"], "skipped")
            self.assertEqual(result["reason"], "no_credentials")
            self.assertFalse((Path(tmp) / "seen.json").exists())
            retry = ic.check_and_publish(market=MARKET, now=NOW, state_path=Path(tmp) / "seen.json",
                                         cache_path=Path(tmp) / "cache.json",
                                         fetch=lambda: ([item], []), chart=False,
                                         publishers=publishers)
            self.assertEqual(retry["new"], 1)          # 자격증명이 생기면 바로 이 글이 올라간다

    def test_dry_run_publishes_nothing_and_keeps_state(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, temp_env():
            item = insight("q-dry", published=NOW - timedelta(minutes=5))
            result = ic.check_and_publish(market=MARKET, now=NOW, dry_run=True,
                                          state_path=Path(tmp) / "seen.json",
                                          cache_path=Path(tmp) / "cache.json",
                                          fetch=lambda: ([item], []), chart=False)
            self.assertEqual(result["status"], "dry_run")
            self.assertIn("claredex.com", result["texts"]["threads"])
            self.assertIn("📊", result["texts"]["telegram"])
            self.assertFalse((Path(tmp) / "seen.json").exists())

    def test_cache_is_written_for_reels(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, temp_env():
            item = insight("q-cache", published=NOW - timedelta(minutes=5))
            ic.check_and_publish(market=MARKET, now=NOW, dry_run=True,
                                 state_path=Path(tmp) / "seen.json",
                                 cache_path=Path(tmp) / "cache.json",
                                 fetch=lambda: ([item], []), chart=False)
            cached = ic.load_cache(Path(tmp) / "cache.json")
            self.assertEqual([entry.id for entry in cached], ["q-cache"])


class ImportanceFilterTest(PublishHarness):
    """진짜 중요한 정보만 — 점수 미달 글은 발행하지 않고, 가장 높은 점수가 이긴다."""

    QUIET = ("Quiet weekend for me. Charts look fine, nothing much to report honestly. "
             "I will just keep watching and see what happens next week.")
    MEDIUM = ("Exchange netflow turned negative as whales moved 9.7K BTC to exchanges "
              "while BTC held $59,350.")

    def test_score_rewards_market_keywords_numbers_and_extremes(self):
        strong_score, strong_reasons = ic.score_insight(insight("q-strong"))
        quiet_score, _ = ic.score_insight(insight("q-quiet", body=self.QUIET))
        medium_score, _ = ic.score_insight(insight("q-medium", body=self.MEDIUM))
        self.assertGreaterEqual(strong_score, ic.INSIGHTS_MIN_SCORE_DEFAULT)
        self.assertGreaterEqual(medium_score, ic.INSIGHTS_MIN_SCORE_DEFAULT)
        self.assertLess(quiet_score, ic.INSIGHTS_MIN_SCORE_DEFAULT)
        self.assertGreater(strong_score, medium_score)
        self.assertTrue(any("핵심 키워드" in reason for reason in strong_reasons))
        self.assertTrue(any("10%" in reason or "큰 폭" in reason for reason in strong_reasons))

    def test_short_chatter_gets_no_score(self):
        score, reasons = ic.score_insight(insight("q-gm", body="gm") )
        self.assertLess(score, ic.INSIGHTS_MIN_SCORE_DEFAULT)
        self.assertTrue(any("짧음" in reason for reason in reasons))

    def test_score_uses_summary_when_given(self):
        item = insight("q-summary", body="Something happened today, word on the street says so anyway, "
                                             "and people keep talking about it all afternoon long.")
        summary = {"title": "고래 순유입 -12.4%", "lines": ["거래소 보유량 2.1M BTC"],
                   "hook_lines": ["청산 1.2억 달러"]}
        plain, _ = ic.score_insight(item)
        scored, _ = ic.score_insight(item, summary)
        self.assertGreater(scored, plain)

    def test_low_importance_is_filtered_and_recorded_as_seen(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, temp_env():
            item = insight("q-quiet", published=NOW - timedelta(minutes=5), body=self.QUIET)
            result, calls = self._run([item], tmp)
            self.assertFalse(result["published"])
            self.assertEqual(result["reason"], "low_importance")
            self.assertEqual(calls, [])
            # 다시 평가하지 않도록 '본 것'으로 남는다 — 다음 실행은 새 글이 없다고 답한다.
            self.assertIn("q-quiet", ic.load_seen(Path(tmp) / "seen.json")["ids"])
            again, _ = self._run([item], tmp)
            self.assertEqual(again["reason"], "no_new_insight")

    def test_low_importance_leaves_state_untouched_on_dry_run(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, temp_env():
            item = insight("q-quiet", published=NOW - timedelta(minutes=5), body=self.QUIET)
            result = ic.check_and_publish(market=MARKET, now=NOW, dry_run=True,
                                          state_path=Path(tmp) / "seen.json",
                                          cache_path=Path(tmp) / "cache.json",
                                          fetch=lambda: ([item], []), chart=False)
            self.assertEqual(result["reason"], "low_importance")
            self.assertFalse((Path(tmp) / "seen.json").exists())

    def test_most_important_candidate_wins_over_the_newest(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, temp_env():
            strong_old = insight("q-strong", published=NOW - timedelta(hours=3))
            medium_new = insight("q-medium", published=NOW - timedelta(minutes=5), body=self.MEDIUM)
            result, _ = self._run([medium_new, strong_old], tmp)
            self.assertTrue(result["published"])
            self.assertEqual(result["insight"]["id"], "q-strong")
            self.assertGreater(result["insight"]["score"], 3)
            self.assertEqual([row["id"] for row in result["scores"]], ["q-medium", "q-strong"])

    def test_threshold_is_configurable(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, \
                temp_env(INSIGHTS_MIN_SCORE="11"):
            result, calls = self._run([insight("q-strong", published=NOW - timedelta(minutes=5))], tmp)
            self.assertEqual(result["reason"], "low_importance")
            self.assertEqual(calls, [])


class DailyLimitTest(PublishHarness):
    """하루 2건 상한 · 4시간 쿨다운 — sns_autopilot 텔레그램·쓰레드와 합산한다."""

    MEDIUM = ImportanceFilterTest.MEDIUM

    def test_third_post_in_a_day_is_blocked(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, temp_env():
            self._seen_state(tmp, today=[config.iso_kst(NOW - timedelta(hours=9)),
                                         config.iso_kst(NOW - timedelta(hours=5))])
            result, calls = self._run([insight("q-strong", published=NOW - timedelta(minutes=5))], tmp)
            self.assertFalse(result["published"])
            self.assertEqual(result["reason"], "daily_limit")
            self.assertEqual(result["today_count"], 2)
            self.assertEqual(calls, [])

    def test_cooldown_blocks_until_four_hours(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, temp_env():
            self._seen_state(tmp, today=[config.iso_kst(NOW - timedelta(hours=1))])
            early, calls = self._run([insight("q-strong", published=NOW - timedelta(minutes=5))], tmp)
            self.assertEqual(early["reason"], "cooldown")
            self.assertAlmostEqual(early["cooldown_left_s"], 3 * 3600, delta=5)
            self.assertEqual(calls, [])
            # 4시간이 지나면 같은 글이 그대로 올라간다(상한 2건 중 2번째).
            later, calls2 = self._run([insight("q-strong", published=NOW - timedelta(minutes=5))],
                                      tmp, now=NOW + timedelta(hours=3, minutes=5))
            self.assertTrue(later["published"], later)
            self.assertEqual(len(calls2), 2)

    def test_autopilot_telegram_post_eats_into_the_same_two(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, temp_env():
            self._seen_state(tmp, today=[config.iso_kst(NOW - timedelta(hours=8))])
            self._sns_state(tmp, today=[config.iso_kst(NOW - timedelta(hours=5))])
            result, calls = self._run([insight("q-strong", published=NOW - timedelta(minutes=5))], tmp)
            self.assertEqual(result["reason"], "daily_limit")
            self.assertEqual(result["today_count"], 2)
            self.assertEqual(calls, [])

    def test_autopilot_post_alone_still_leaves_one_slot(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, temp_env():
            self._sns_state(tmp, today=[config.iso_kst(NOW - timedelta(hours=5))])
            result, calls = self._run([insight("q-strong", published=NOW - timedelta(minutes=5))], tmp)
            self.assertTrue(result["published"], result)
            self.assertEqual(result["today_count"], 1)
            self.assertEqual(len(calls), 2)

    def test_instagram_only_publish_does_not_use_the_telegram_quota(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, temp_env():
            path = Path(tmp) / "sns_state.json"
            path.write_text(json.dumps({
                "date": NOW.date().isoformat(), "count": 1,
                "last_post_at": config.iso_kst(NOW - timedelta(hours=5)),
                "history": [{"at": config.iso_kst(NOW - timedelta(hours=5)),
                             "channels": {"threads": "skipped", "telegram": "skipped",
                                          "instagram": "published"}}]}), encoding="utf-8")
            result, _ = self._run([insight("q-strong", published=NOW - timedelta(minutes=5))], tmp)
            self.assertEqual(result["today_count"], 0)
            self.assertTrue(result["published"], result)

    def test_force_bypasses_limit_and_cooldown(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, temp_env():
            self._seen_state(tmp, today=[config.iso_kst(NOW - timedelta(hours=2)),
                                         config.iso_kst(NOW - timedelta(minutes=30))])
            blocked, calls = self._run([insight("q-strong", published=NOW - timedelta(minutes=5))], tmp)
            self.assertEqual(blocked["reason"], "daily_limit")
            self.assertEqual(calls, [])
            forced, calls2 = self._run([insight("q-strong", published=NOW - timedelta(minutes=5))],
                                       tmp, force=True)
            self.assertTrue(forced["published"], forced)
            self.assertEqual(len(calls2), 2)

    def test_limit_is_configurable_by_env(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp, \
                temp_env(INSIGHTS_DAILY_LIMIT="3", INSIGHTS_COOLDOWN_HOURS="0"):
            self._seen_state(tmp, today=[config.iso_kst(NOW - timedelta(hours=9)),
                                         config.iso_kst(NOW - timedelta(hours=5))])
            result, _ = self._run([insight("q-strong", published=NOW - timedelta(minutes=5))], tmp)
            self.assertTrue(result["published"], result)


class ChannelPayloadTest(unittest.TestCase):
    def test_telegram_uses_send_photo_with_caption(self):
        calls = []

        def opener(method, url, params=None, **kwargs):
            calls.append((method, url, dict(params or {})))
            return {"ok": True, "result": {"message_id": 9, "chat": {"username": "chan"}}}

        result = sa.publish_telegram("요약", token="t", chat_id="-100",
                                     photo_url="https://www.claredex.com/media/insights/x.jpg",
                                     opener=opener)
        self.assertTrue(result["ok"])
        self.assertTrue(result["photo"])
        self.assertIn("/sendPhoto", calls[0][1])
        self.assertEqual(calls[0][2]["photo"], "https://www.claredex.com/media/insights/x.jpg")
        self.assertEqual(calls[0][2]["caption"], "요약")

    def test_telegram_falls_back_to_message_without_image(self):
        calls = []

        def opener(method, url, params=None, **kwargs):
            calls.append(url)
            return {"ok": True, "result": {"message_id": 9}}

        sa.publish_telegram("요약", token="t", chat_id="-100", opener=opener)
        self.assertIn("/sendMessage", calls[0])

    def test_threads_image_media_type(self):
        calls = []

        def opener(method, url, params=None, **kwargs):
            calls.append((url, dict(params or {})))
            if url.endswith("/threads"):
                return {"id": "container-1"}
            return {"id": "post-1"}

        result = sa.publish_threads("글", token="t", user_id="1",
                                    image_url="https://www.claredex.com/media/insights/x.jpg",
                                    opener=opener)
        self.assertTrue(result["ok"])
        params = calls[0][1]
        self.assertEqual(params["media_type"], "IMAGE")
        self.assertEqual(params["image_url"], "https://www.claredex.com/media/insights/x.jpg")

    def test_threads_text_when_no_image(self):
        calls = []

        def opener(method, url, params=None, **kwargs):
            calls.append(dict(params or {}))
            return {"id": "post-1"}

        sa.publish_threads("글", token="t", user_id="1", opener=opener)
        self.assertEqual(calls[0]["media_type"], "TEXT")


class ReelsTest(unittest.TestCase):
    def _chart(self, tmp: Path) -> Path:
        from PIL import Image

        path = tmp / "chart.png"
        Image.new("RGB", (1080, 1080), (30, 32, 40)).save(path, "PNG")
        return path

    def test_script_is_three_cuts_with_indicator_panel_in_the_middle(self):
        with tempfile.TemporaryDirectory(prefix="insight-reel-") as tmp:
            chart = self._chart(Path(tmp))
            item = insight()
            item.image_path = str(chart)
            item.summary = ic.summarize(item, MARKET)
            script = sns_studio.build_insight_reels_script(item.as_dict(), date(2026, 12, 1), MARKET)
        self.assertEqual(script["template_id"], sns_studio.INSIGHT_TEMPLATE_ID)
        self.assertEqual(len(script["scenes"]), 3)
        # 정적 요약 카드는 쓰지 않는다 — 가운데 컷은 실제 지표 패널
        self.assertNotIn("chart_path", script["scenes"][1])
        self.assertFalse(any(scene.get("chart_path") for scene in script["scenes"]))
        self.assertTrue(script["scenes"][1]["panel"], "가운데 컷은 실수치 지표 패널")
        self.assertEqual([label["text"] for label in script["scenes"][0]["labels"]], ["내 계좌"])
        self.assertEqual([label["text"] for label in script["scenes"][2]["labels"]], ["나"])
        self.assertTrue(script["scenes"][0]["giphy_query"])
        self.assertTrue(script["scenes"][2]["giphy_query"])
        self.assertEqual(script["scenes"][1]["giphy_query"], "")
        self.assertGreaterEqual(script["punch_at"], 5.0)
        self.assertEqual(script["caption"].count("claredex.com"), 1, "주소는 글당 한 번만")

    def test_autopilot_prefers_insight_script(self):
        with tempfile.TemporaryDirectory(prefix="insight-reel-") as tmp, \
                temp_env(INSIGHTS_MEDIA_DIR=Path(tmp) / "media"):
            item = insight()
            item.summary = ic.summarize(item, MARKET)
            script = sa.prepare_reels_script(None, MARKET, date(2026, 12, 1),
                                             insight=item.as_dict())
        self.assertEqual(script["template_id"], sns_studio.INSIGHT_TEMPLATE_ID)
        self.assertEqual(script["insight_id"], item.id)
        self.assertEqual(len(script["hook"].split("\n")), 3)
        self.assertFalse(any(scene.get("chart_path") for scene in script["scenes"]))
        self.assertTrue(script["scenes"][1]["panel"]["headline"])

    def test_render_uses_indicator_panel_as_middle_scene(self):
        with tempfile.TemporaryDirectory(prefix="insight-reel-") as tmp:
            item = insight()
            item.summary = ic.summarize(item, MARKET)
            script = sns_studio.build_insight_reels_script(item.as_dict(), date(2026, 12, 1), MARKET)
            out = Path(tmp) / "reel.mp4"
            info = sns_studio.generate_reels_video(
                out, script=script, market_data=MARKET, size=(270, 480), fps=10,
                duration=3.0, giphy=False, generate_images=False, panel_fetch=False,
                voice=False, thumbnail_path=Path(tmp) / "thumb.png")
            self.assertTrue(info["ok"], info)
            self.assertEqual(info["scene_sources"], ["fallback", "indicator", "fallback"])
            self.assertEqual(info["image_source"], "indicator")
            self.assertTrue(info["panels"], "지표 패널 PNG 가 실제로 그려져야 합니다")
            self.assertTrue(Path(info["panels"][0]).is_file())
            self.assertFalse(info["charts"], "정적 요약 카드는 쓰지 않습니다")

    def test_freshest_for_reels_skips_recent_ids(self):
        with tempfile.TemporaryDirectory(prefix="insights-") as tmp:
            cache = Path(tmp) / "cache.json"
            a = insight("q-a", published=NOW - timedelta(minutes=5))
            b = insight("q-b", published=NOW - timedelta(minutes=40))
            ic.save_cache([a, b], cache, NOW)
            picked = ic.freshest_for_reels(recent_ids=["q-a"], cache_path=cache, chart=False)
            self.assertEqual(picked["id"], "q-b")
            none = ic.freshest_for_reels(recent_ids=["q-a", "q-b"], cache_path=cache, chart=False)
            self.assertIsNone(none)

    def test_insight_script_keeps_recent_giphy_exclusions(self):
        """인사이트 릴스도 이미 쓴 GIPHY 클립을 다시 쓰지 않는다(대본에 제외 목록을 실어 보낸다)."""
        with tempfile.TemporaryDirectory(prefix="insight-reel-") as tmp:
            chart = self._chart(Path(tmp))
            item = insight()
            item.image_path = str(chart)
            item.summary = ic.summarize(item, MARKET)
            script = sns_studio.build_insight_reels_script(
                item.as_dict(), date(2026, 12, 1), MARKET, recent_giphy=["clip-1", "clip-2"])
        self.assertEqual(script["recent_giphy_ids"], ["clip-1", "clip-2"])
        # 1·3컷은 GIPHY 움직이는 밈, 2컷은 실수치 지표 패널(정적 카드 아님)
        self.assertTrue(script["scenes"][0]["giphy_query"])
        self.assertTrue(script["scenes"][2]["giphy_query"])
        self.assertEqual(script["scenes"][1]["giphy_query"], "")
        self.assertTrue(script["scenes"][1]["panel"])
        self.assertNotIn("chart_path", script["scenes"][1])

    def test_autopilot_passes_recent_giphy_into_insight_reels(self):
        with tempfile.TemporaryDirectory(prefix="insight-reel-") as tmp, \
                temp_env(INSIGHTS_MEDIA_DIR=Path(tmp) / "media"):
            item = insight()
            item.summary = ic.summarize(item, MARKET)
            script = sa.prepare_reels_script(None, MARKET, date(2026, 12, 1),
                                             recent_giphy=["clip-9"], insight=item.as_dict())
        self.assertEqual(script["recent_giphy_ids"], ["clip-9"])
        self.assertEqual(script["template_id"], sns_studio.INSIGHT_TEMPLATE_ID)
        self.assertEqual(len(script["scenes"]), 3)

    def test_reels_renderer_uses_giphy_clips_by_default(self):
        import inspect

        params = inspect.signature(sns_studio.generate_reels_video).parameters
        self.assertIs(params["giphy"].default, True)
        self.assertIn("GIPHY", sns_studio.generate_reels_video.__doc__ or "")

    def test_giphy_clips_fill_the_meme_cuts_before_anything_else(self):
        """GIPHY 클립이 있으면 1·3컷은 GIPHY, 2컷은 실제 지표 패널 — AI 이미지·정지 밈이 앞서지 않는다."""
        with tempfile.TemporaryDirectory(prefix="insight-giphy-") as tmp:
            chart = self._chart(Path(tmp))
            clip = self._chart(Path(tmp)).with_name("clip.png")
            from PIL import Image

            Image.new("RGB", (270, 480), (80, 20, 20)).save(clip, "PNG")
            item = insight()
            item.image_path = str(chart)
            item.summary = ic.summarize(item, MARKET)
            script = sns_studio.build_insight_reels_script(item.as_dict(), date(2026, 12, 1), MARKET)
            fakes = [{"kind": "image", "source": "giphy", "path": str(clip), "fit": "cover",
                      "giphy_id": "g-1"}, {"kind": "", "source": "none"},
                     {"kind": "image", "source": "giphy", "path": str(clip), "fit": "cover",
                      "giphy_id": "g-2"}]
            with mock.patch.object(sns_studio, "_giphy_sources", return_value=fakes):
                info = sns_studio.generate_reels_video(
                    Path(tmp) / "reel.mp4", script=script, market_data=MARKET,
                    size=(270, 480), fps=10, duration=3.0, generate_images=False,
                    panel_fetch=False, voice=False,
                    thumbnail_path=Path(tmp) / "thumb.png")
        self.assertTrue(info["ok"], info)
        self.assertEqual(info["scene_sources"], ["giphy", "indicator", "giphy"])


class GateTest(unittest.TestCase):
    """발행 게이트 — 슬롯이 닫혔거나 오늘 이미 다룬 지표면 인사이트도 나가지 않는다."""

    def _pubs(self, calls):
        def published(text, *args, **kwargs):
            calls.append(text)
            return {"ok": True, "status": "published", "post_id": "1", "message_id": 1}

        return {"telegram": published, "threads": published}

    def test_gate_closed_skips_before_any_fetch(self):
        with temp_env(), tempfile.TemporaryDirectory(prefix="gate-") as tmp:
            called: list[int] = []

            def fetch():
                called.append(1)
                return [insight()], []

            result = ic.check_and_publish(
                now=NOW, market=MARKET, state_path=Path(tmp) / "seen.json",
                cache_path=Path(tmp) / "cache.json", fetch=fetch, chart=False,
                publishers=self._pubs([]),
                gate={"mode": "wait", "reason": "after_hours",
                      "summary": "20:00 이후 — 일반 발행하지 않는다"})
        self.assertEqual(result["reason"], "after_hours")
        self.assertEqual(called, [], "게이트가 닫혔으면 수집도 하지 않는다")
        self.assertFalse(result["published"])

    def test_repeat_topic_skips_publication(self):
        import sns_schedule

        calls: list[str] = []
        summary = {"title": "공포탐욕 12 — 극단적 공포", "lines": ["12 · 극단적 공포", "롱 71%"],
                   "takeaway": "", "hook_lines": [], "engine": "test"}
        with temp_env(), tempfile.TemporaryDirectory(prefix="gate-") as tmp:
            sched = Path(tmp) / "schedule.json"
            os.environ["SNS_SCHEDULE_STATE_FILE"] = str(sched)
            sns_schedule.record(NOW, owner="autopilot", kind="general", slot=0, topic="fng",
                                channels={"threads": "published"}, path=sched)
            with mock.patch.object(ic, "summarize", return_value=summary):
                result = ic.check_and_publish(
                    now=NOW, market=MARKET, state_path=Path(tmp) / "seen.json",
                    cache_path=Path(tmp) / "cache.json", fetch=lambda: ([insight()], []),
                    chart=False, publishers=self._pubs(calls),
                    gate={"mode": "general", "reason": "slot_open", "summary": "슬롯 열림",
                          "state_file": str(sched), "topic_used": ["fng"]})
        self.assertEqual(result["reason"], "repeat_topic")
        self.assertFalse(result["published"])
        self.assertEqual(calls, [], "같은 지표는 하루 두 번 말하지 않는다")

    def test_open_slot_publishes_and_keeps_one_site_link(self):
        calls: list[str] = []
        with temp_env(), tempfile.TemporaryDirectory(prefix="gate-") as tmp:
            result = ic.check_and_publish(
                now=NOW, market=MARKET, state_path=Path(tmp) / "seen.json",
                cache_path=Path(tmp) / "cache.json", fetch=lambda: ([insight()], []),
                chart=False, publishers=self._pubs(calls),
                gate={"mode": "general", "reason": "slot_open", "summary": "슬롯 열림"})
        self.assertTrue(result["published"], result)
        self.assertTrue(calls)
        for text in calls:
            self.assertEqual(text.count("claredex.com"), 1, text)
            self.assertTrue(text.splitlines()[-1].startswith("https://www.claredex.com/"))


class WiringTest(unittest.TestCase):
    def test_collector_runs_insight_check_every_cycle(self):
        """collector 는 게이트(`sns_schedule.run_cycle`) 하나로 두 모듈을 한 번에 돌린다."""
        source = (ROOT / "collector.py").read_text(encoding="utf-8")
        self.assertIn("sns_schedule.run_cycle", source)
        self.assertIn("SNS_INSIGHTS_ENABLED", source)
        schedule = (ROOT / "sns_schedule.py").read_text(encoding="utf-8")
        self.assertIn("insights_collector.check_and_publish", schedule)
        self.assertIn("sns_autopilot.run", schedule)
        self.assertLess(schedule.index("insights_collector.check_and_publish"),
                        schedule.index("sns_autopilot.run"))

    def test_autopilot_state_keeps_recent_insight_ids(self):
        state = sa.empty_state()
        self.assertIn("recent_insight_ids", state)

    def test_dockerfile_copies_insight_module(self):
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("insights_collector.py", dockerfile)
        self.assertIn("/app/public/media/insights", dockerfile)


if __name__ == "__main__":
    unittest.main(verbosity=2)

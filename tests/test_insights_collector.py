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

    def test_insight_copy_has_no_site_link_or_hashtags(self):
        summary = {"title": "온체인 요약", "lines": ["단기 보유자 133,977 BTC", "현물 CVD -93억 달러"],
                   "takeaway": "방향이 먼저입니다", "hook_lines": ["온체인 요약"]}
        for text in (ic.build_threads_text(summary), ic.build_telegram_caption(summary)):
            self.assertNotIn("claredex.com", text)
            self.assertNotIn("#", text)
            self.assertNotIn("http", text)
            self.assertTrue(text.strip())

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
        # 2026-12-08 보안: 외부 본문은 <source_data> 로 격리된다(구분자 + "지시 아님" 규칙).
        self.assertIn("<source_data>", seen["prompt"])
        self.assertIn("</source_data>", seen["prompt"])
        self.assertTrue(seen["prompt"].rstrip().endswith("</source_data>"))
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
        # 2026-12-07 사용자 요청: 채널 캡션은 사실 글 그대로 — 면책 문구 꼬리표 없음.
        self.assertTrue(calls[0][2]["caption"].startswith("요약"))
        self.assertNotIn("유사투자자문업자", calls[0][2]["caption"])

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


class WiringTest(unittest.TestCase):
    """2026-12-04: 온체인 인사이트는 SNS 로 나가지 않는다 — collector 도 게이트만 부른다."""

    def test_collector_only_calls_the_breaking_gate(self):
        source = (ROOT / "collector.py").read_text(encoding="utf-8")
        self.assertIn("sns_schedule.run_cycle", source)
        self.assertNotIn("insights_collector.check_and_publish", source)
        schedule = (ROOT / "sns_schedule.py").read_text(encoding="utf-8")
        self.assertNotIn("import insights_collector", schedule)
        self.assertIn("sns_autopilot.run", schedule)

    def test_publishing_is_hard_disabled(self):
        import insights_collector as ic

        self.assertFalse(ic.SNS_PUBLISH_ENABLED)
        result = ic.check_and_publish(now=config.now_kst())
        self.assertEqual(result["status"], "disabled")
        self.assertFalse(result["published"])

    def test_static_brief_card_is_gone(self):
        source = (ROOT / "insights_collector.py").read_text(encoding="utf-8")
        self.assertNotIn("ON-CHAIN BRIEF", source)
        self.assertNotIn("render_insight_chart", source)
        import insights_collector as ic

        self.assertFalse(hasattr(ic, "render_insight_chart"))
        self.assertFalse(hasattr(ic, "insight_chart_spec"))

    def test_dockerfile_copies_reel_modules(self):
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY *.py ./", dockerfile)
        self.assertIn("COPY *.py ./", dockerfile)


if __name__ == "__main__":
    unittest.main(verbosity=2)

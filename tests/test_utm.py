"""SNS·블로그 링크 UTM 부착 테스트 (PR #34).

- utm.tag_url: 우리 사이트 주소에만 utm_source·utm_medium 을 붙이고, 이미 있으면 유지한다.
- 발행 모듈(텔레그램·쓰레드·인스타그램·네이버 블로그)이 실제로 태그된 링크를 내보내는지 확인한다.

실행:
    python3 tests/test_utm.py
    python3 -m pytest tests/test_utm.py -q      (레포 루트에서)
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import insights_collector as ic  # noqa: E402
import naver_drafts  # noqa: E402
import sns_autopilot  # noqa: E402
import sns_studio  # noqa: E402
import utm  # noqa: E402


class TagUrlTest(unittest.TestCase):
    def test_site_url_gets_source_and_medium(self) -> None:
        tagged = utm.tag_url("https://www.claredex.com/", "telegram")
        self.assertIn("utm_source=telegram", tagged)
        self.assertIn("utm_medium=social", tagged)
        self.assertTrue(tagged.startswith("https://www.claredex.com/"))

    def test_existing_query_and_fragment_survive(self) -> None:
        tagged = utm.tag_url("https://claredex.com/?alert=kimp_high#post-3", "threads")
        self.assertIn("alert=kimp_high", tagged)
        self.assertIn("utm_source=threads", tagged)
        self.assertTrue(tagged.endswith("#post-3"))

    def test_existing_utm_source_is_kept(self) -> None:
        original = "https://www.claredex.com/?utm_source=newsletter&utm_campaign=dec"
        self.assertEqual(utm.tag_url(original, "telegram"), original)

    def test_external_and_relative_urls_are_untouched(self) -> None:
        self.assertEqual(utm.tag_url("https://www.sec.gov/Archives/x.htm", "telegram"),
                         "https://www.sec.gov/Archives/x.htm")
        self.assertEqual(utm.tag_url("/signup.html", "threads"), "/signup.html")
        self.assertEqual(utm.tag_url("", "threads"), "")

    def test_medium_can_be_changed_and_is_not_duplicated(self) -> None:
        tagged = utm.tag_url("https://www.claredex.com/a", "naver_blog", medium="blog")
        self.assertIn("utm_medium=blog", tagged)
        self.assertEqual(tagged.count("utm_medium"), 1)

    def test_site_link_builds_absolute_tagged_url(self) -> None:
        link = utm.site_link("instagram", path="/?from=reels")
        self.assertTrue(link.startswith("https://"))
        self.assertIn("claredex.com", link)
        self.assertIn("from=reels", link)
        self.assertIn("utm_source=instagram", link)

    def test_source_for_normalises_channel_names(self) -> None:
        self.assertEqual(utm.source_for("Telegram"), "telegram")
        self.assertEqual(utm.source_for("threads"), "threads")
        self.assertEqual(utm.source_for("naver_blog"), "naver_blog")


class PublisherTaggingTest(unittest.TestCase):
    """외부 채널로 나가는 글에 실제로 utm_source 가 붙었는지."""

    def test_sns_autopilot_threads_and_telegram(self) -> None:
        content = sns_autopilot.build_content(
            {"headline": "테스트 속보", "url": "https://www.sec.gov/Archives/edgar/x.htm"},
            None, None)
        self.assertIn("utm_source=threads", content["threads"]["text"])
        self.assertIn("utm_source=telegram", content["telegram"]["text"])
        # 원문 링크는 그대로 남고, 우리 사이트 유입 링크가 한 줄 더 붙는다
        self.assertIn("https://www.sec.gov/Archives/edgar/x.htm", content["telegram"]["text"])

    def test_sns_autopilot_own_url_is_tagged_in_place(self) -> None:
        content = sns_autopilot.build_content(
            {"headline": "테스트 속보", "url": "https://www.claredex.com/"}, None, None)
        self.assertIn("utm_source=telegram", content["telegram"]["text"])
        self.assertEqual(content["telegram"]["text"].count("utm_source=telegram"), 1)

    def test_sns_studio_threads_post_and_reels_caption(self) -> None:
        post = sns_studio.generate_threads_post()
        self.assertIn("utm_source=threads", post["text"])
        self.assertLessEqual(len(post["text"]), 500)  # Threads 본문 상한
        reels = sns_studio.build_reels_script()
        self.assertIn("utm_source=instagram", reels.get("caption") or "")
        insight = {"id": "ins-1", "title": "온체인 요약", "lines": ["a", "b"], "takeaway": "결론"}
        reels2 = sns_studio.build_insight_reels_script(insight, summary=insight)
        self.assertIn("utm_source=instagram", reels2.get("caption") or "")

    def test_insights_collector_threads_and_telegram(self) -> None:
        summary = {"title": "온체인 요약", "lines": ["a", "b"], "takeaway": "결론"}
        self.assertIn("utm_source=threads", ic.build_threads_text(summary))
        self.assertIn("utm_source=telegram", ic.build_telegram_caption(summary))

    def test_naver_draft_links_are_tagged(self) -> None:
        post = {
            "id": 1, "title": "테스트 공시", "category": "coin", "topic": "filing",
            "source_name": "SEC", "source_grade": "S", "source_url": "https://www.sec.gov/x",
            "summary_lines": ["한 줄", "두 줄"], "market_impact": "영향",
            "verified_at": "2026-12-01T09:00:00+09:00", "published_at": None,
            "image_path": "/images/x.png",
        }
        draft = naver_drafts.build_draft(post, [])
        self.assertIn("utm_source=naver_blog", draft["body_html"])
        self.assertIn("utm_source=naver_blog", draft["body_text"])

    def test_wrong_channel_is_not_mixed_in(self) -> None:
        content = sns_autopilot.build_content(
            {"headline": "테스트", "url": config.WEB_URL}, None, None)
        self.assertNotIn("utm_source=instagram", content["threads"]["text"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
